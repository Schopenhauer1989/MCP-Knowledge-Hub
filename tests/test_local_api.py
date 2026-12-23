import base64
import os
import select
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from tests.redaction import assert_redacted
from tests.test_bounded_ask import chat as chat
from tests.test_cli import enable
from tests.test_stdio import configure

TOKEN = "private-transport-token"


@contextmanager
def listening(root, *command):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with subprocess.Popen(
        ["knowledge-hub", *(command or ("start",)), "--port", str(port)],
        cwd=root,
        env={**os.environ, "HUB_MCP_TOKEN": TOKEN},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdout and select.select([process.stdout], [], [], 20)[0]
            assert process.stdout.readline().strip() == url
            with httpx.Client(
                base_url=url, headers={"Origin": url}, timeout=20
            ) as client:
                if not command:
                    client.base_url = url + "/api/v1/"
                    response = client.get("session", headers={"X-Hub-Session": "1"})
                    assert_redacted(response.headers, response.text, sentinels=(TOKEN,))
                    assert response.is_success, response.text
                yield client
        finally:
            process.terminate()
            process.wait(timeout=5)


def upload(name, text):
    return {"name": name, "content_base64": base64.b64encode(text.encode()).decode()}


def completed(client, submitted):
    assert submitted.status_code == 202, submitted.text
    job_id = submitted.json()["job_id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        response = client.get(f"jobs/{job_id}")
        assert response.is_success, response.text
        job = response.json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise TimeoutError


def test_uploads_and_repairs_limit_the_whole_json_request(tmp_path):
    configure(tmp_path)
    with listening(tmp_path) as api:
        headers = {"Content-Type": "application/json"}
        chunk = b" " * (1024 * 1024)
        oversized = api.post(
            "ingestions",
            headers=headers,
            content=iter([chunk] * 17 + [b"{}"]),
        )
        assert oversized.status_code == 413
        assert oversized.json() == {"code": "UPLOAD_TOO_LARGE"}
        repair = api.post(
            "jobs/missing/retry", headers=headers, content=chunk * 17 + b"{}"
        )
        assert repair.status_code == 413 and repair.json() == oversized.json()
        paths = api.get("openapi.json").json()["paths"]
        for path in ("ingestions", "jobs/{id}/retry"):
            responses = paths[f"/api/v1/{path}"]["post"]["responses"]
            assert responses["413"]["content"]["application/json"]["schema"] == {
                "$ref": "#/components/schemas/Error"
            }


def test_local_session_can_submit_and_follow_upload(tmp_path):
    configure(tmp_path)
    with listening(tmp_path) as client:
        job = completed(
            client,
            client.post(
                "ingestions",
                json={"collection": "demo", "files": [upload("readme.md", "Hello")]},
            ),
        )
        assert job["status"] == "succeeded", job
        assert job["ingestion"]["documents"][0]["status"] == "published"
        assert job["active_generation"] == job["ingestion"]["generation"]


def test_same_owner_and_read_only_tools_across_transports(tmp_path):
    from tests.test_stdio import publish, status, stdio

    configure(tmp_path)
    publish(tmp_path, **{"hello.txt": "transport trial"})
    with stdio(tmp_path) as client, listening(tmp_path) as api:
        diagnostics = api.get("diagnostics").json()
        assert diagnostics["pid"] == status(tmp_path)["pid"]
        with listening(tmp_path, "mcp", "--transport", "http") as remote:
            remote.headers["Accept"] = "application/json, text/event-stream"
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            assert remote.post("/mcp", json=body).status_code == 401
            remote.headers["Authorization"] = "Bearer " + TOKEN
            assert (
                remote.get(
                    "/api/v1/session", headers={"X-Hub-Session": "1"}
                ).status_code
                == 404
            )
            for key, value in [
                ("Origin", "https://evil.example"),
                ("X-Workspace-Id", "other"),
                ("MCP-Protocol-Version", "2000-01-01"),
            ]:
                assert remote.post(
                    "/mcp", json=body, headers={key: value}
                ).is_client_error
            tools = remote.post("/mcp", json=body).json()["result"]["tools"]
            assert len(tools) == 7 and tools == client.request("tools/list")["tools"]

            def check(name, error=None, **arguments):
                call = {
                    **body,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                }
                result = remote.post("/mcp", json=call).json()["result"][
                    "structuredContent"
                ]
                direct = client.call(name, error=error, **arguments)
                if "trace_id" in result:
                    for entry in [direct, result]:
                        trace = entry.pop("trace_id")
                        assert api.get(f"traces/{trace}").json()["trace_id"] == trace
                assert result == direct
                return direct

            check("ingest", "UNKNOWN_TOOL")
            check(
                "get_chunk",
                "EVIDENCE_UNAVAILABLE",
                chunk_id="missing",
                collection="demo",
            )
            hit = check("search_knowledge", query="trial", collection="demo")
            check(
                "search_knowledge",
                query="trial",
                collection="demo",
                filters={"source_key": "absent"},
            )
            configure(tmp_path, allowed=())
            check(
                "get_chunk",
                "ACCESS_DENIED",
                chunk_id=hit["results"][0]["chunk_id"],
                collection="demo",
            )
        assert client.call("list_collections")["collections"] == []
    assert (tmp_path / "data" / "core.jsonl").read_text().count("workspace_opened") == 1


def test_repair_and_preview_are_scoped_to_the_original_draft(tmp_path):
    configure(tmp_path)
    with listening(tmp_path) as api:

        def submit(*files):
            return completed(
                api, api.post("ingestions", json={"collection": "demo", "files": files})
            )

        broken = {"name": "bad.txt", "content_base64": "/w=="}
        draft = submit(upload("hello.txt", "hello"), broken)
        assert draft["status"] == "failed"
        job_id = draft["job_id"]
        preview = api.get(f"ingestions/{job_id}/preview").json()
        assert preview["publish"] == ["hello.txt"] and preview["exclude"] == ["bad.txt"]
        failed = next(
            d for d in draft["ingestion"]["documents"] if d["status"] == "failed"
        )
        retry = completed(
            api,
            api.post(
                f"jobs/{job_id}/retry",
                json={
                    "document_id": failed["document_id"],
                    "file": upload("bad.txt", "fixed"),
                },
            ),
        )
        assert retry["status"] == "succeeded", retry
        assert retry["job_id"] != job_id
        assert retry["progress"] and retry["active_generation"]
        assert (
            api.post(
                f"ingestions/{job_id}/publish",
                json={"confirmation": preview["confirmation"]},
            ).status_code
            == 409
        )
        draft = submit(upload("hello.txt", "world"), broken)
        path = f"ingestions/{draft['job_id']}"
        preview = api.get(path + "/preview").json()
        assert preview["retain"] == ["bad.txt"]
        published = completed(
            api,
            api.post(path + "/publish", json={"confirmation": preview["confirmation"]}),
        )
        assert (
            published["status"] == "succeeded"
            and published["ingestion"]["status"] == "partial"
        )
        assert published["active_generation"] != retry["active_generation"]
        refreshed = api.get(f"jobs/{job_id}").json()
        assert refreshed["active_generation"] == published["active_generation"]
        assert refreshed["status"] == "failed"
        assert api.post(f"jobs/{job_id}/retry", json={}).status_code == 409


def test_documents_keep_original_ranges_and_require_current_delete_preview(tmp_path):
    configure(tmp_path)
    with listening(tmp_path) as api:

        def replace(text):
            completed(
                api,
                api.post(
                    "ingestions",
                    json={"collection": "demo", "files": [upload("hello.txt", text)]},
                ),
            )
            [document] = api.get("documents?collection=demo").json()
            assert api.get("collections").json() == [
                {"collection": "demo", "generation": document["generation"]}
            ]
            return document

        item = replace("a\r\n😀")
        path = "documents/" + item["document_id"]
        version = {"document_version_id": item["document_version_id"]}
        detail = api.get(path, params=version).json()
        assert detail["text"] == "a\n😀"
        [chunk] = detail["chunks"]
        assert api.get("chunks/" + chunk["id"], params=version).json() == chunk
        assert chunk["source_ranges"][-1]["end"] == 3
        for missing in [version, {"confirm": True, "generation": item["generation"]}]:
            assert api.request("DELETE", path, json=missing).status_code == 422
        current = replace("new")
        assert current["document_id"] == item["document_id"]

        def delete(doc):
            return api.request(
                "DELETE",
                path,
                json={
                    "confirm": True,
                    "generation": doc["generation"],
                    "document_version_id": doc["document_version_id"],
                },
            )

        assert delete(item).status_code == 409
        assert api.get(path, params=version).status_code == 404
        assert api.get("documents").json() == [current]
        assert delete(current).is_success
        assert api.get("documents").json() == []


def test_management_policy_and_openapi_do_not_echo_inputs(tmp_path):
    configure(tmp_path)
    with listening(tmp_path) as api:
        headers = {"X-Hub-Session": "1"}
        for header in [
            {"Origin": "https://other.example"},
            {"Host": "other.example"},
            {"X-Workspace-Id": "bad"},
            {"X-Interface-Version": "old"},
        ]:
            assert api.get("session", headers={**headers, **header}).is_client_error
        assert api.get("session").status_code == 401
        for data in [
            {"provider_key": TOKEN},
            {"collection": "demo", "files": [upload("../config.yaml", "secret")]},
        ]:
            invalid = api.post("ingestions", json=data)
            assert invalid.status_code == 422 and invalid.json() == {
                "code": "INVALID_ARGUMENT"
            }
        assert (
            api.post(
                "ingestions",
                json={
                    "collection": "private",
                    "files": [upload("hello.txt", "secret")],
                },
            ).status_code
            == 403
        )
        contract = api.get("openapi.json").json()
        import json

        assert contract == json.loads(
            subprocess.check_output(
                [sys.executable, "-I", "-m", "mcp_knowledge_hub.interfaces.http"]
            )
        )
        assert (
            "hits" in contract["components"]["schemas"]["RouteProgress"]["properties"]
        )
        assert contract["info"]["version"] == "1"
        assert contract["paths"]["/api/v1/ingestions"]["post"]["responses"]["422"][
            "content"
        ]["application/json"]["schema"] == {"$ref": "#/components/schemas/Error"}
        api.cookies.clear()
        assert (
            api.get(
                "diagnostics", headers={"Authorization": "Bearer " + TOKEN}
            ).status_code
            == 401
        )
        collision = subprocess.run(
            ["knowledge-hub", "start", "--port", str(api.base_url.port)],
            cwd=tmp_path,
            capture_output=True,
            timeout=10,
        )
        assert collision.returncode == 2 and b"PORT_IN_USE" in collision.stderr


def test_dashboard_traces_and_rates_are_from_real_searches(tmp_path):
    from tests.test_stdio import publish

    configure(tmp_path)
    publish(tmp_path, guide="hello")
    with listening(tmp_path) as api:
        data = api.get("overview").json()
        assert data["count"] == 0 and data["p50_ms"] is None
        assert any(c["category"] == "embedding" for c in api.get("components").json())
        assert (
            api.post(
                "ask", json={"question": "hello", "collection": "demo"}
            ).status_code
            == 403
        )
        result = api.post(
            "search",
            json={
                "query": "hello",
                "collection": "demo",
                "rerank": False,
                "top_k": 1,
                "filters": {"source_key": "guide.txt"},
            },
        )
        assert result.is_success, result.text
        query = result.json()
        [hit] = query["context"]
        assert hit["text"] == "hello"
        traces = api.get("traces?minutes=60").json()
        assert traces[0]["trace_id"] == query["trace_id"]
        trace = api.get("traces/" + query["trace_id"]).json()
        [candidate] = trace["candidates"]
        assert candidate["chunk_id"] == hit["chunk_ids"][0]
        assert candidate["replay"]["stages"]["dense"]["rank"] == 1
        data = api.get("overview").json()
        assert data["count"] == data["success_rate"] == 1
        assert data["p50_ms"] == data["p99_ms"] == traces[0]["duration_ms"]
        configure(tmp_path, allowed=())
        assert (
            api.post(
                "search", json={"query": "hello", "collection": "demo"}
            ).status_code
            == 403
        )
        assert (
            api.get("traces/" + query["trace_id"]).json()["trace_id"]
            == query["trace_id"]
        )
        assert (
            api.get(
                "chunks/" + candidate["chunk_id"],
                params={"document_version_id": hit["document_version_id"]},
            ).status_code
            == 404
        )


def test_evaluation_uses_open_snapshot_and_retains_original_case_traces(tmp_path):
    import json

    from tests.test_stdio import publish

    configure(tmp_path)
    generation = publish(tmp_path, guide="hello")
    with listening(tmp_path) as api:
        [doc] = api.get("documents").json()
        row = {
            "id": "greeting",
            "query": "hello",
            "answerable": True,
            "evidence": [
                {
                    "document_version_id": doc["document_version_id"],
                    "start_char": 0,
                    "end_char": 5,
                }
            ],
        }

        def evaluate(k):
            job = completed(
                api,
                api.post(
                    "evaluations",
                    json={"collection": "demo", "dataset": json.dumps(row), "top_k": k},
                ),
            )
            assert job["status"] == "succeeded" and job["evaluated"] == 1, job
            report = api.get("evaluations/" + job["evaluation_id"]).json()
            assert report["snapshot_id"] == generation
            trace_id = report["cases"]["greeting"]["trace_id"]
            assert api.get("traces/" + trace_id).is_success
            assert report["cutoffs"]["context"] == k
            return report["run_id"]

        baseline = evaluate(2)
        after = evaluate(1)
        diff = api.get(
            f"evaluations/{after}/compare", params={"baseline": baseline}
        ).json()
        assert (
            diff["changed"] == ["retrieval.context.top_k"]
            and diff["incompatible"] == []
        )

    assert (tmp_path / "data" / "core.jsonl").read_text().count("model_loaded") == 1


def test_cancelled_batch_resumes_and_writes_are_serialized(tmp_path):
    from tests.test_stdio import stdio

    configure(tmp_path)
    with listening(tmp_path) as api, stdio(tmp_path) as client:

        def submit(first, last):
            return api.post(
                "ingestions",
                json={
                    "collection": "demo",
                    "files": [upload(f"{i}.txt", str(i)) for i in range(first, last)],
                },
            )

        batch = submit(0, 6)
        id = batch.json()["job_id"]
        assert api.post(f"jobs/{id}/cancel").is_success
        job = completed(api, batch)
        assert job["status"] == "cancelled" and job["ingestion"]
        assert client.call("list_collections")["collections"] == []
        retry = api.post(f"jobs/{id}/retry", json={})
        second = submit(6, 8)
        first = completed(api, retry)
        assert first["status"] == "succeeded", first
        assert len(
            client.call("list_documents", collection="demo", limit=50)["documents"]
        ) in (6, 8)
        assert (
            completed(api, second)["ingestion"]["parent"]
            == first["ingestion"]["generation"]
        )
        assert len(api.get("documents").json()) == 8


def test_http_agent_opt_in_and_search_bypass(tmp_path, chat):
    import asyncio

    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    from tests.test_stdio import publish

    calls, _, _ = chat
    publish(tmp_path, guide="Tokyo is in Japan")

    async def converse(url):
        async with (
            httpx.AsyncClient(
                headers={"Authorization": "Bearer " + TOKEN}
            ) as transport,
            streamable_http_client(url, http_client=transport) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            assert "ask_knowledge" in {
                t.name for t in (await session.list_tools()).tools
            }
            search = await session.call_tool(
                "search_knowledge", {"collection": "demo", "query": "Tokyo"}
            )
            assert not search.isError and not calls
            reply = await session.call_tool(
                "ask_knowledge", {"collection": "demo", "question": "Tokyo"}
            )
            assert (
                reply.structuredContent and reply.structuredContent["answer"] == "Tokyo"
            )
            assert len(calls) == 2

    with listening(tmp_path) as api:
        asyncio.run(converse(str(api.base_url.join("/mcp"))))
        assert (
            api.post("ask", json={"collection": "demo", "question": "Tokyo"}).json()[
                "status"
            ]
            == "complete"
        )


@contextmanager
def embedding_service(tmp_path, monkeypatch, observe):
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    import yaml

    class Embedding(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            observe(request["input"])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "model": request["model"],
                        "data": [{"index": 0, "embedding": [0, 1]}],
                    }
                ).encode()
            )

    monkeypatch.setenv("HUB_EMBED_KEY", "fixture-key")
    configure(tmp_path)
    profile = tmp_path / "config.yaml"
    config = yaml.safe_load(profile.read_text())
    with ThreadingHTTPServer(("127.0.0.1", 0), Embedding) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        config["allow_network"] = True
        config["providers"]["embedding"]["fixed"].update(
            provider="remote",
            endpoint=f"http://127.0.0.1:{server.server_port}/v1",
            dimension=2,
            api_key_env="HUB_EMBED_KEY",
        )
        config["retrieval"]["routes"][0]["timeout_ms"] = 10000
        profile.write_text(yaml.safe_dump(config))
        try:
            yield config
        finally:
            server.shutdown()


def test_transports_agree_on_timeout_and_degraded_evidence(tmp_path, monkeypatch):
    import yaml

    from tests.test_stdio import publish, stdio

    def delay(text):
        if "slow" in text:
            time.sleep(0.5)

    with embedding_service(tmp_path, monkeypatch, delay) as config:
        profile = tmp_path / "config.yaml"
        dense = config["retrieval"]["routes"][0]
        dense["timeout_ms"] = 100
        config["retrieval"]["routes"].append(
            {
                "provider": "bm25",
                "top_k": 5,
                "timeout_ms": 3000,
                "tokenizer": "cjk_mixed",
            }
        )
        profile.write_text(yaml.safe_dump(config))
        publish(tmp_path, guide="slow")
        for required in (True, False):
            dense["required"] = required
            profile.write_text(yaml.safe_dump(config))
            with listening(tmp_path) as api, stdio(tmp_path) as cli:
                args = {"query": "slow", "collection": "demo"}
                direct = cli.call(
                    "search_knowledge",
                    error="TIMEOUT" if required else None,
                    **args,
                )
                reply = api.post(
                    api.base_url.join("/mcp"),
                    headers={
                        "Authorization": "Bearer " + TOKEN,
                        "Accept": "application/json, text/event-stream",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "search_knowledge", "arguments": args},
                    },
                )
                remote = reply.json()["result"]["structuredContent"]
                for result in (direct, remote):
                    trace = api.get("traces/" + result.pop("trace_id")).json()
                    assert any(
                        e["error"] and e["error"]["code"] == "TIMEOUT"
                        for e in trace["events"]
                    )
                assert direct == remote
                if not required:
                    assert direct["status"] == "degraded" and direct["results"]


def test_simultaneous_cold_start_and_independent_shutdown(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from tests.test_stdio import publish, status, stdio

    configure(tmp_path)
    publish(tmp_path, example="readable")
    start = Barrier(3, timeout=30)
    ready = Barrier(3, timeout=30)

    def stdio_request():
        start.wait()
        with stdio(tmp_path) as client:
            ready.wait()
            assert client.call("list_collections")["collections"] == ["demo"]

    def http_request():
        start.wait()
        with listening(tmp_path, "mcp", "--transport", "http") as client:
            ready.wait()
            assert client.post("/mcp").status_code == 401

    with ThreadPoolExecutor(max_workers=2) as pool:
        direct = pool.submit(stdio_request)
        http = pool.submit(http_request)
        start.wait()
        with listening(tmp_path) as api:
            ready.wait()
            direct.result()
            http.result()
            assert api.get("diagnostics").json()["pid"] == status(tmp_path)["pid"]
            assert len(api.get("documents").json()) == 1
    assert (tmp_path / "data" / "core.jsonl").read_text().count("workspace_opened") == 1
    with stdio(tmp_path) as reopened:
        assert reopened.call("list_collections")["collections"] == ["demo"]


def test_foreign_sites_and_invalid_base64_never_start_jobs(tmp_path):
    configure(tmp_path)
    with listening(tmp_path) as api:
        assert (
            api.get("diagnostics", headers={"Sec-Fetch-Site": "cross-site"}).status_code
            == 403
        )
        for files in (
            [{"name": "one.txt", "content_base64": "?"}],
            [upload("one.txt", "1"), upload("one.txt", "2")],
        ):
            assert (
                api.post(
                    "ingestions", json={"collection": "demo", "files": files}
                ).status_code
                == 422
            )


def record_plugin(root: Path):
    enable(root, "Loaded", version="1.2")
    (root / "data").mkdir(exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
from hub_stage_fixture import Loaded
from mcp_knowledge_hub.interfaces.cli import main
Loaded.display_schema={"schema_version":"1","properties":{"requests":{
    "unit":"calls","type":"integer","label":"<img src=/unsafe>"
}}}
raise SystemExit(main())
""",
            "run",
            "sample",
        ],
        cwd=root,
        check=True,
        stdout=subprocess.DEVNULL,
    )


def test_component_metrics_retain_the_display_schema_of_their_trace(tmp_path):
    configure(tmp_path)
    record_plugin(tmp_path)
    with listening(tmp_path) as api:
        result = api.get("components")
        assert result.is_success, result.text
        stage = next(row for row in result.json() if row["name"] == "append")
        assert stage["metrics"]["requests"] == 1
        assert stage["display_schema"]["properties"]["requests"]["unit"] == "calls"
        assert api.get("traces/" + stage["trace_id"]).is_success


def test_readback_only_returns_the_authorized_visible_version(tmp_path):
    from urllib.parse import quote

    configure(tmp_path, max_tokens=3)
    with listening(tmp_path) as api:

        def replace(text):
            return completed(
                api,
                api.post(
                    "ingestions",
                    json={"collection": "demo", "files": [upload("read.txt", text)]},
                ),
            )

        replace("abcdef")
        query = api.post("search", json={"collection": "demo", "query": "abc"}).json()
        [item] = query["context"]
        trace = api.get("traces/" + query["trace_id"]).json()
        context = next(e["context"] for e in trace["events"] if e["context"])
        reference = context["hits"][0]["reference"]
        path = "evidence/" + quote(reference["evidence_id"], safe="")
        response = api.get(path)
        assert response.is_success, response.text
        assert response.json() == item
        assert response.json()["text"] == "abc" and response.json()["truncated"]
        for key in ("source_ranges", "document_version_id", "evidence_id"):
            assert response.json()[key] == reference[key]
        configure(tmp_path, allowed=(), max_tokens=3)
        assert api.get(path).status_code == 403
        configure(tmp_path, max_tokens=3)
        replace("updated")
        assert api.get(path).json() == item
        replace("newest")
        assert api.get(path).status_code == 404


@contextmanager
def blocked_retrieval(tmp_path, monkeypatch):
    from threading import Event

    from tests.test_stdio import publish

    entered, release = Event(), Event()

    def pause(text):
        if "hold" in text:
            entered.set()
            release.wait(10)

    with embedding_service(tmp_path, monkeypatch, pause) as config:
        publish(tmp_path, guide="hello")
        with listening(tmp_path) as api:
            try:
                yield api, entered, release, config
            finally:
                release.set()


def test_cancelled_queued_evaluation_never_starts_retrieval(tmp_path, monkeypatch):
    with blocked_retrieval(tmp_path, monkeypatch) as (api, entered, release, _):
        batch = {
            "collection": "demo",
            "dataset": '{"id":"sample","query":"hold","answerable":false}',
        }
        first = api.post("evaluations", json=batch)
        assert entered.wait(5)
        second = api.post("evaluations", json=batch)
        assert api.post(f"jobs/{second.json()['job_id']}/cancel").is_success
        release.set()
        assert completed(api, first)["status"] == "succeeded"
        assert completed(api, second)["status"] == "cancelled"
        assert len([t for t in api.get("traces").json() if t["stage"] == "root"]) == 1


def test_saturated_workspace_rejects_delete_while_evaluations_are_pending(
    tmp_path, monkeypatch
):
    with blocked_retrieval(tmp_path, monkeypatch) as (api, entered, release, _):
        [doc] = api.get("documents").json()
        batch = {
            "collection": "demo",
            "dataset": '{"id":"sample","query":"hold","answerable":false}',
        }
        first = api.post("evaluations", json=batch)
        assert entered.wait(5)
        queued = []
        try:
            for _ in range(64):
                reply = api.post("evaluations", json=batch)
                if reply.status_code == 429:
                    break
                queued.append(reply.json()["job_id"])
            else:
                raise AssertionError("no backpressure")
            assert reply.json() == {"code": "CORE_BUSY"}
            invalid = api.post(
                "ingestions",
                json={
                    "collection": "demo",
                    "files": [{"name": "bad", "content_base64": "!"}],
                },
            )
            assert invalid.status_code == 429 and invalid.json() == reply.json()
            deletion = api.request(
                "DELETE",
                "documents/" + doc["document_id"],
                json={
                    "generation": doc["generation"],
                    "document_version_id": doc["document_version_id"],
                    "confirm": True,
                },
                timeout=2,
            )
            assert deletion.status_code == 429 and deletion.json() == reply.json()
        finally:
            for job_id in queued:
                api.post(f"jobs/{job_id}/cancel")
            release.set()
        assert completed(api, first)["status"] == "succeeded"
        assert api.get("documents").json() == [doc]


def test_search_revoked_before_delivery_finishes_its_root_as_failed(
    tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor

    import yaml

    with (
        blocked_retrieval(tmp_path, monkeypatch) as (api, entered, release, config),
        ThreadPoolExecutor() as pool,
    ):
        pending = pool.submit(
            api.post, "search", json={"collection": "demo", "query": "hold"}
        )
        assert entered.wait(5)
        running = api.get("overview").json()
        assert running["count"] == 1 and running["success_rate"] is None
        assert running["failures"] == [] and running["p50_ms"] is None
        config["retrieval"]["allowed_collections"] = []
        (tmp_path / "config.yaml").write_text(yaml.safe_dump(config))
        release.set()
        result = pending.result().json()
        assert result["code"] == "ACCESS_DENIED" and "context" not in result
        [failure] = api.get("overview").json()["failures"]
        assert failure["trace_id"] == result["trace_id"]
        assert failure["status"] == "failed" and failure["error_code"] == "STAGE_FAILED"


def test_component_discovery_reports_declared_capabilities_without_inferred_versions(
    tmp_path, chat
):
    import yaml

    profile = tmp_path / "config.yaml"
    config = yaml.safe_load(profile.read_text())
    config["providers"]["llm"]["chat"]["capabilities"] = {"streaming": True}
    profile.write_text(yaml.safe_dump(config))
    with listening(tmp_path) as api:
        components = {row["category"]: row for row in api.get("components").json()}
        assert components["llm"]["capabilities"] == ["streaming"]
        assert components["vector_store"]["version"] is None
        assert components["vector_store"]["parameters"]["provider"] == "chroma"


def test_queued_publication_conflict_identifies_the_latest_repair(
    tmp_path, monkeypatch
):
    with blocked_retrieval(tmp_path, monkeypatch) as (api, entered, release, _):
        broken = [
            {"name": name, "content_base64": "/w=="} for name in ("a.txt", "b.txt")
        ]
        original = completed(
            api,
            api.post(
                "ingestions",
                json={
                    "collection": "demo",
                    "files": [upload("good.txt", "ok"), *broken],
                },
            ),
        )
        id = original["job_id"]
        failed = next(
            d for d in original["ingestion"]["documents"] if d["source_key"] == "a.txt"
        )
        preview = api.get(f"ingestions/{id}/preview").json()
        api.post(
            "evaluations",
            json={
                "collection": "demo",
                "dataset": '{"id":"sample","query":"hold","answerable":false}',
            },
        )
        assert entered.wait(5)
        repair = api.post(
            f"jobs/{id}/retry",
            json={
                "document_id": failed["document_id"],
                "file": upload("a.txt", "ok"),
            },
        )
        publish = api.post(
            f"ingestions/{id}/publish",
            json={"confirmation": preview["confirmation"]},
        )
        release.set()
        current = completed(api, repair)
        conflict = completed(api, publish)
        assert conflict["error_code"] == "VERSION_CONFLICT"
        assert conflict["superseded_by"] == current["job_id"]
        assert conflict["active_generation"] == original["active_generation"]
        history = api.get(f"jobs/{id}").json()
        assert history["ingestion"] == original["ingestion"]
        assert history["superseded_by"] == current["job_id"]
        assert history["active_generation"] == current["active_generation"]
        assert api.get(f"ingestions/{id}/preview").status_code == 409
        assert api.get(f"ingestions/{current['job_id']}/preview").json()["exclude"] == [
            "b.txt"
        ]


def test_document_and_chunk_recheck_collection_access_before_delivery(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from errno import ENXIO

    from tests.test_stdio import publish

    configure(tmp_path)
    publish(tmp_path, guide="private body")
    with listening(tmp_path) as api, ThreadPoolExecutor() as pool:
        [doc] = api.get("documents").json()
        version = {"document_version_id": doc["document_version_id"]}
        path = "documents/" + doc["document_id"]
        [chunk] = api.get(path, params=version).json()["chunks"]
        profile = tmp_path / "config.yaml"
        original = profile.read_bytes()
        for target in (path, "chunks/" + chunk["id"]):
            profile.unlink()
            os.mkfifo(profile)
            pending = pool.submit(api.get, target, params=version)
            deadline = time.monotonic() + 5
            while True:
                try:
                    writer = os.open(profile, os.O_WRONLY | os.O_NONBLOCK)
                    break
                except OSError as exc:
                    if exc.errno != ENXIO or time.monotonic() > deadline:
                        raise
                    time.sleep(0.01)
            with os.fdopen(writer, "wb") as previous:
                profile.unlink()
                configure(tmp_path, allowed=())
                previous.write(original)
            response = pending.result()
            assert_redacted(response.text, sentinels=("private body",))
            assert response.status_code == 403
