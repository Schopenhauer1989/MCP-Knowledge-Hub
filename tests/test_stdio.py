import json
import os
import select
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import yaml

from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE
from tests.redaction import SENTINEL, assert_redacted


def configure(root: Path, allowed=("demo",), **context):
    profile = yaml.safe_load(DEFAULT_PROFILE)
    profile["workspace"] = "data"
    profile["features"]["mcp"] = True
    profile["mcp"] = {"expose_ask": True}
    profile["providers"]["vector_store"]["isolated"]["provider"] = "chroma"
    profile["retrieval"].update(allowed_collections=list(allowed), context=context)
    (root / "config.yaml").write_text(yaml.safe_dump(profile))


class Client:
    def __init__(self, process):
        self.process = process
        self.sequence = 0

    def send(self, method, **params):
        self.sequence += 1
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        notification = method.startswith("notifications/")
        if not notification:
            message["id"] = self.sequence
        print(json.dumps(message), file=self.process.stdin, flush=True)
        return not notification

    def request(self, method, **params):
        if not self.send(method, **params):
            return {}
        assert select.select([self.process.stdout], [], [], 20)[0], method
        line = self.process.stdout.readline()
        assert line, self.process.stderr.read()
        response = json.loads(line)
        assert_redacted(response)
        assert response["jsonrpc"] == "2.0" and response["id"] == self.sequence
        return response["result"]

    def call(self, name, *, error=None, **arguments):
        result = self.request("tools/call", name=name, arguments=arguments)
        assert result["isError"] == bool(error), result
        data = result["structuredContent"]
        assert json.loads(result["content"][0]["text"]) == data
        if error:
            assert data["code"] == error
        return data


@contextmanager
def adapter(root, *options, expect_crash=False):
    with subprocess.Popen(
        ["knowledge-hub", "mcp", *options],
        cwd=root,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        assert process.stdin and process.stdout and process.stderr
        try:
            yield process
        except BaseException:
            if process.poll() is None:
                process.terminate()
            raise
        finally:
            process.stdin.close()
            process.wait(timeout=10)
        errors = process.stderr.read()
        assert_redacted(errors)
        assert (process.returncode != 0) == expect_crash, errors
        assert process.stdout.read() == ""


def initialize(process):
    client = Client(process)
    client.request(
        "initialize",
        protocolVersion="2025-06-18",
        capabilities={},
        clientInfo={"name": "trial", "version": "1"},
    )
    client.request("notifications/initialized")
    return client


@contextmanager
def stdio(root, *options, expect_crash=False):
    with adapter(root, *options, expect_crash=expect_crash) as process:
        yield initialize(process)


def test_stdio_discovers_only_read_tools_even_with_expose_ask(tmp_path):
    configure(tmp_path)
    with stdio(tmp_path) as client:
        tools = client.request("tools/list")["tools"]
        assert sorted(t["name"] for t in tools) == [
            "get_chunk",
            "get_document_metadata",
            "get_related_chunks",
            "list_collections",
            "list_documents",
            "read_document",
            "search_knowledge",
        ]
        assert all(t["annotations"]["readOnlyHint"] for t in tools)


def publish(root, collection="demo", **files):
    source = root / collection
    source.mkdir(exist_ok=True)
    for name, text in files.items():
        (source / f"{name}.txt").write_text(text)
    report = subprocess.check_output(
        ["knowledge-hub", "ingest", collection, "--collection", collection],
        cwd=root,
        text=True,
    )
    return json.loads(report)["generation"]


def test_browse_only_authorized_published_versions(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="use me", notes="another")
    publish(tmp_path, "private", hidden=SENTINEL)
    with stdio(tmp_path) as client:
        assert client.call("list_collections") == {
            "collections": ["demo"],
            "cursor": None,
        }
        first = client.call("list_documents", collection="demo", limit=1)
        assert len(first["documents"]) == 1 and first["cursor"]
        last = client.call("list_documents", collection="demo", cursor=first["cursor"])
        assert last["cursor"] is None
        docs = first["documents"] + last["documents"]
        assert sorted(d["title"] for d in docs) == ["guide.txt", "notes.txt"]
        for doc in docs:
            meta = client.call("get_document_metadata", document_id=doc["document_id"])
            assert meta["document_version_id"] == doc["document_version_id"]
            assert meta["source"]["file"] == doc["title"]
            assert meta["status"] == "published" and not meta["pages_available"]
        client.call("list_documents", collection="private", error="ACCESS_DENIED")
        client.call(
            "list_documents", collection="demo", limit=101, error="INVALID_ARGUMENT"
        )
        for key in ("path", "api_key", "plugin", "command"):
            data = client.call(
                "list_collections",
                error="INVALID_ARGUMENT",
                **{key: str(tmp_path / SENTINEL)},
            )
            assert_redacted(data, sentinels=(SENTINEL, str(tmp_path)))
        client.call("ingest", error="UNKNOWN_TOOL")
    assert_redacted((tmp_path / "data/core.jsonl").read_text())


def test_search_carries_root_and_exact_visible_ranges_within_policy(tmp_path):
    configure(tmp_path, top_k=1, max_tokens=200)
    text = "重试" * 120
    snapshot = publish(tmp_path, guide=text, notes="noise")
    with stdio(tmp_path) as client:

        def search(**args):
            return client.call(
                "search_knowledge", query="重试", collection="demo", **args
            )

        result = search(filters={"source_key": "guide.txt"}, max_tokens=500)
        assert result["snapshot_id"] == snapshot and result["trace_id"]
        assert result["status"] == "success" and not result["degraded"]
        assert result["truncated"] and "trace" not in result
        (hit,) = result["results"]
        assert hit["rank"] == 1 and hit["source"]["file"] == "guide.txt"
        assert hit["text"] == text[:200] and hit["source_ranges"] == [[0, 200]]
        compact = search(mode="compact", filters={"document_id": hit["document_id"]})
        (excerpt,) = compact["results"]
        assert excerpt["truncated"] and compact["truncated"]
        assert 0 < len(excerpt["text"]) < len(hit["text"])
        assert excerpt["source_ranges"] == [[0, len(excerpt["text"])]]
        for key in ("chunk_id", "document_version_id", "source", "collection"):
            assert excerpt[key] == hit[key]
        assert excerpt["evidence_id"] and hit["evidence_id"]
        assert len(search(top_k=50)["results"]) == 1
        assert (
            search(max_tokens=2, filters={"chunk_id": hit["chunk_id"]})["results"][0][
                "text"
            ]
            == "重试"
        )
        assert search(filters={"source_key": "absent"})["results"] == []
        search(filters={"path": "/private"}, error="INVALID_ARGUMENT")
        client.call(
            "search_knowledge", collection="private", query="x", error="ACCESS_DENIED"
        )
    trace = json.loads(
        subprocess.check_output(
            ["knowledge-hub", "trace", "show", result["trace_id"]], cwd=tmp_path
        )
    )
    assert trace["events"]


def test_readback_is_bounded_versioned_and_rechecks_access(tmp_path):
    configure(tmp_path)
    text = "0123456789" * 900
    publish(tmp_path, guide=text)
    with stdio(tmp_path) as client:
        hit = client.call("search_knowledge", query="012", collection="demo")[
            "results"
        ][0]
        ref = {"collection": "demo", "chunk_id": hit["chunk_id"]}
        version = {
            "document_id": hit["document_id"],
            "document_version_id": hit["document_version_id"],
        }
        original = client.call("get_chunk", **ref)
        assert original["document_version_id"] == version["document_version_id"]
        start, end = original["source_ranges"][0]
        assert original["text"] == text[start:end]
        nearby = client.call("get_related_chunks", **ref, window=1)["results"]
        assert original in nearby and 2 <= len(nearby) <= 3
        for item in nearby:
            assert item["document_version_id"] == version["document_version_id"]
            assert item["source"]["file"] == "guide.txt"
            assert item["text"] == "".join(text[a:b] for a, b in item["source_ranges"])
        client.call("get_related_chunks", **ref, window=100, error="INVALID_ARGUMENT")
        page = client.call("read_document", **version, start=9, end=9000)
        assert page["truncated"] and page["text"] == text[9:4105]
        assert page["source_ranges"] == [[9, 4105]]
        client.call(
            "read_document", **version, start=8, end=1, error="INVALID_ARGUMENT"
        )
        client.call(
            "get_chunk",
            collection="demo",
            chunk_id="stale",
            error="EVIDENCE_UNAVAILABLE",
        )
        configure(tmp_path, allowed=())
        client.call("get_chunk", **ref, error="ACCESS_DENIED")
        client.call("get_related_chunks", **ref, error="ACCESS_DENIED")
        client.call(
            "read_document", **version, start=0, end=5, error="EVIDENCE_UNAVAILABLE"
        )
        assert client.call("list_collections")["collections"] == []
        with stdio(tmp_path) as new_client:
            assert status(tmp_path)["clients"] == 2
            new_client.call("get_chunk", **ref, error="ACCESS_DENIED")
    configure(tmp_path)
    publish(tmp_path, guide="replacement")
    with stdio(tmp_path) as client:
        client.call("get_chunk", **ref, error="EVIDENCE_UNAVAILABLE")
        client.call(
            "read_document", **version, start=0, end=5, error="EVIDENCE_UNAVAILABLE"
        )


def status(root):
    return json.loads(
        subprocess.check_output(["knowledge-hub", "core-status"], cwd=root, timeout=10)
    )


def test_stdio_started_during_ingest_reads_the_new_snapshot(tmp_path):
    configure(tmp_path)
    (tmp_path / "guide.txt").write_text("fresh evidence")
    pause = """
import sys
from mcp_knowledge_hub.interfaces.cli import main

def wait_for_client(event):
    if event.stage == "batch" and event.kind == "start":
        print("ingesting", file=sys.stderr, flush=True)
        sys.stdin.readline()

raise SystemExit(main(subscribers=(wait_for_client,)))
"""
    with subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            pause,
            "ingest",
            "guide.txt",
            "--collection",
            "demo",
        ],
        cwd=tmp_path,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as ingest:
        assert ingest.stderr and select.select([ingest.stderr], [], [], 15)[0]
        assert ingest.stderr.readline().strip() == "ingesting"
        with adapter(tmp_path) as process:
            assert process.stderr and select.select([process.stderr], [], [], 8)[0]
            assert process.stderr.readline().strip() == "CORE_WAITING_FOR_WORKSPACE"
            output, errors = ingest.communicate(input="continue\n", timeout=15)
            assert ingest.returncode == 0, errors
            client = initialize(process)
            assert client.call("list_collections")["collections"] == ["demo"]
            result = client.call("search_knowledge", collection="demo", query="fresh")
            assert result["snapshot_id"] == json.loads(output)["generation"]
            assert result["results"][0]["text"] == "fresh evidence"


def test_concurrent_adapters_share_one_owner_until_last_disconnect(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    configure(tmp_path)
    snapshot = publish(tmp_path, guide="shared evidence")
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)

    def query(client):
        return client.call("search_knowledge", collection="demo", query="shared")

    first, second = ExitStack(), ExitStack()
    with second, ThreadPoolExecutor() as pool:
        with first:
            connecting = pool.submit(first.enter_context, stdio(tmp_path))
            b = second.enter_context(stdio(alias, "--transport", "stdio"))
            a = connecting.result()
            left, right = pool.map(query, (a, b))
            assert left["snapshot_id"] == right["snapshot_id"] == snapshot
            assert left["trace_id"] != right["trace_id"]
            owner = status(tmp_path)
            assert owner["clients"] == 2 and owner["status"] == "ready"
            assert owner["pid"] not in (a.process.pid, b.process.pid)
            conflict = subprocess.run(
                ["knowledge-hub", "ingest", "demo"], cwd=tmp_path, capture_output=True
            )
            assert conflict.returncode != 0
        assert query(b)["snapshot_id"] == snapshot
        item = b.call(
            "get_chunk", collection="demo", chunk_id=left["results"][0]["chunk_id"]
        )
        assert item["text"] == "shared evidence"
        assert status(tmp_path)["clients"] == 1
        with stdio(tmp_path) as c:
            assert query(c)["snapshot_id"] == snapshot
            assert status(tmp_path)["pid"] == owner["pid"]
    log = (tmp_path / "data/core.jsonl").read_text()
    events = [json.loads(line)["event"] for line in log.splitlines()]
    assert events.count("workspace_opened") == events.count("model_loaded") == 1
    assert_redacted(log, sentinels=("shared evidence", str(tmp_path)))
    assert status(tmp_path)["status"] == "stopped"
    with stdio(tmp_path) as restarted:
        assert query(restarted)["snapshot_id"] == snapshot


def test_connection_pins_identity_and_version_and_diagnoses_readiness(tmp_path):
    configure(tmp_path)
    with stdio(tmp_path) as client:
        info = status(tmp_path)
        for option, value, code in (
            ("--workspace-id", "wrong", "WORKSPACE_MISMATCH"),
            ("--interface-version", "obsolete", "INTERFACE_MISMATCH"),
        ):
            denied = subprocess.run(
                ["knowledge-hub", "mcp", option, value],
                cwd=tmp_path,
                text=True,
                input="",
                capture_output=True,
                timeout=10,
            )
            assert denied.returncode != 0 and not denied.stdout
            assert denied.stderr.strip() == code
        with stdio(
            tmp_path,
            "--workspace-id",
            info["workspace_id"],
            "--interface-version",
            info["interface_version"],
        ):
            assert status(tmp_path)["pid"] == info["pid"]
        client.call(
            "search_knowledge", query="test", collection="demo", error="NO_SNAPSHOT"
        )
    waiting = subprocess.run(
        ["knowledge-hub", "mcp", "--ready-timeout-ms", "1"],
        cwd=tmp_path,
        text=True,
        input="",
        capture_output=True,
        timeout=10,
    )
    assert waiting.returncode != 0 and not waiting.stdout
    assert waiting.stderr.strip() == "CORE_READY_TIMEOUT"
    with stdio(tmp_path):
        assert status(tmp_path)["status"] == "ready"


def wait_for_active(root, expected):
    deadline = time.monotonic() + 10
    while True:
        info = status(root)
        if info["active_requests"] == expected:
            return info
        assert time.monotonic() < deadline, info


@contextmanager
def stalled_trace_output(root):
    events = root / "data/events.jsonl"
    events.unlink()
    os.mkfifo(events)
    try:
        yield
    finally:
        reader = os.open(events, os.O_RDONLY | os.O_NONBLOCK)
        events.unlink()
        os.close(reader)


def test_disconnect_keeps_capacity_reserved_until_cancelled_calls_finish(tmp_path):
    configure(tmp_path)
    publish(tmp_path, guide="side by side")
    with stdio(tmp_path) as peer:
        info = wait_for_active(tmp_path, 0)
        limit = info["request_limit"]
        assert limit > 0
        with stalled_trace_output(tmp_path):
            with stdio(tmp_path) as leaving:
                for _ in range(limit):
                    leaving.send(
                        "tools/call",
                        name="search_knowledge",
                        arguments={"collection": "demo", "query": "side"},
                    )
                wait_for_active(tmp_path, limit)
                assert peer.call("list_collections", error="CORE_BUSY")["retryable"]
            after = status(tmp_path)
            assert after["clients"] == 1 and after["active_requests"] == limit
            assert peer.call("list_collections", error="CORE_BUSY")["retryable"]
        wait_for_active(tmp_path, 0)
        result = peer.call("search_knowledge", collection="demo", query="side")
        assert result["results"][0]["text"] == "side by side"
        log = (tmp_path / "data/core.jsonl").read_text()
        assert log.count("request_cancelled") == limit


def test_reconnect_after_owner_crash_keeps_snapshot_and_reports_degraded_route(
    tmp_path,
):
    import signal

    configure(tmp_path)
    snapshot = publish(tmp_path, guide="retained text")
    profile = tmp_path / "config.yaml"
    data = yaml.safe_load(profile.read_text())
    del data["retrieval"]["routes"]
    profile.write_text(yaml.safe_dump(data))
    with stdio(tmp_path, expect_crash=True) as victim:
        old = status(tmp_path)["pid"]
        os.kill(old, signal.SIGKILL)
        victim.process.wait(timeout=10)
    with stdio(tmp_path) as client:
        result = client.call("search_knowledge", collection="demo", query="retained")
        assert result["status"] == "degraded" and result["degraded"]
        assert result["snapshot_id"] == snapshot and result["results"]
        assert status(tmp_path)["pid"] != old


def test_sdk_clients_query_and_recover_local_model_evidence(tmp_path, local_model):
    import asyncio
    from contextlib import asynccontextmanager

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    profile = yaml.safe_load(local_model.read_text())
    profile.update(
        observability={"backend": "jsonl"}, retrieval={"allowed_collections": ["demo"]}
    )
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(profile))
    snapshot = publish(
        tmp_path, guide="演示服务发生超时时最多重试两次。若权限不足，直接返回错误。"
    )
    command = StdioServerParameters(command="knowledge-hub", args=["mcp"], cwd=tmp_path)

    @asynccontextmanager
    async def connected():
        async with stdio_client(command) as streams, ClientSession(*streams) as client:
            await client.initialize()
            yield client

    async def query(client: ClientSession):
        reply = await client.call_tool(
            "search_knowledge",
            {"collection": "demo", "query": "演示服务发生超时时最多重试几次？"},
        )
        data = reply.structuredContent
        assert not reply.isError and data and data["status"] == "success"
        assert data["snapshot_id"] == snapshot
        return data

    async def compare():
        async with connected() as first:
            async with connected() as second:
                assert len((await second.list_tools()).tools) == 7
                left, right = await asyncio.gather(query(first), query(second))
                assert left["trace_id"] != right["trace_id"]
                assert left["results"] == right["results"]
            hit = right["results"][0]
            reply = await first.call_tool(
                "get_chunk", {"collection": "demo", "chunk_id": hit["chunk_id"]}
            )
            item = reply.structuredContent
            assert item and item["document_version_id"] == hit["document_version_id"]
            assert "最多重试两次" in item["text"]

    asyncio.run(compare())
    log = (tmp_path / profile["workspace"] / "core.jsonl").read_text()
    assert log.count("model_loaded") == log.count("workspace_opened") == 1
