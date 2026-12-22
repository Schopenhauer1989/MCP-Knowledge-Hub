import json
import os
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread


def invoke(root: Path, *args, status=0, **env):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys

def audit(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        print(event, file=sys.stderr)
        raise RuntimeError(event)

sys.addaudithook(audit)
from mcp_knowledge_hub.interfaces.cli import main
sys.exit(main())
""",
            *args,
        ],
        cwd=root,
        env={**os.environ, **env},
        text=True,
        capture_output=True,
    )
    assert result.returncode == status, (result.stdout, result.stderr)
    assert "socket." not in result.stderr
    return json.loads(result.stdout)


def test_demo_with_no_cache_offers_offline_preparation(tmp_path: Path):
    plan = invoke(tmp_path, "prepare-model", HOME=str(tmp_path))
    assert plan["model"] == "Xenova/bge-small-zh-v1.5"
    assert plan["revision"] and plan["bytes"] > 0 and plan["cache"]
    result = invoke(tmp_path, "demo", status=1, HOME=str(tmp_path))
    assert result["code"] == "MODEL_UNAVAILABLE"
    message = result["safe_message"]
    assert all(name in message for name in plan["required"])
    assert "prepare-model --download" in message and "copy" in message
    assert not list(tmp_path.iterdir())


def test_offline_demo_replays_both_sources_and_preserves_user_collection(
    tmp_path: Path, local_model: Path
):
    profile = tmp_path / "config.yaml"
    profile.write_bytes(local_model.read_bytes())
    (tmp_path / "user.md").write_text("私人重试配置")
    collection = ("--collection", "demo")
    invoke(tmp_path, "ingest", "user.md", *collection)
    search = ("search", "重试", *collection)
    before = invoke(tmp_path, *search)
    for _ in range(2):
        result = invoke(
            tmp_path, "demo", XDG_DATA_HOME=str(tmp_path), MKH__PROFILE="cloud"
        )
        workspace = Path(result["workspace"])
        assert workspace.is_relative_to(tmp_path)
        assert invoke(workspace, "doctor")["profile"] == "demo"
        assert result["ingest"]["loaded"] == 2
        for answer, expected in zip(
            result["answers"],
            ["最多重试两次", "连续三次探测失败后触发告警"],
            strict=True,
        ):
            evidence = answer["evidence"]
            assert expected in evidence["text"]
            assert invoke(workspace, "read", evidence["evidence_id"]) == evidence
            trace = invoke(workspace, "trace", "show", answer["trace_id"])
            assert trace["status"] == "success"
        after = invoke(tmp_path, *search)
        assert before["context"] == after["context"]
        assert before["snapshot_id"] == after["snapshot_id"]
        assert profile.read_bytes() == local_model.read_bytes()


def test_doctor_reports_port_storage_and_cache_without_connecting(tmp_path: Path):
    profile = Path(__file__).parents[1] / "examples/config/local.yaml"
    (tmp_path / "config.yaml").write_bytes(profile.read_bytes())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = str(listener.getsockname()[1])
        busy = invoke(tmp_path, "doctor", "--port", port, HOME=str(tmp_path))
    assert busy["port"]["code"] == "PORT_UNAVAILABLE"
    assert "--port" in busy["port"]["hint"]
    assert busy["storage"]["code"] == "WRITABLE"
    assert busy["model_cache"]["embedding"]["required"]
    assert busy["workspace_id"]
    (tmp_path / "data").write_text("cannot create a workspace here")
    blocked = invoke(tmp_path, "doctor", "--port", port, HOME=str(tmp_path))
    assert blocked["workspace_id"] == busy["workspace_id"]
    assert blocked["port"]["code"] == "AVAILABLE"
    assert blocked["storage"]["code"] == "STORAGE_UNWRITABLE"
    assert "permission" in blocked["storage"]["hint"]
    assert str(tmp_path) not in json.dumps(blocked)


def test_doctor_checks_published_index_against_active_embedding(tmp_path: Path):
    invoke(tmp_path, "init")
    profile = tmp_path / "config.yaml"
    profile.write_text(
        profile.read_text().replace("provider: memory", "provider: chroma")
    )
    (tmp_path / "private.txt").write_text("private sentinel")
    invoke(tmp_path, "ingest", "private.txt")
    before = invoke(tmp_path, "doctor")
    assert before["index"] == {"code": "CONSISTENT", "collections": 1}
    local = Path(__file__).parents[1] / "examples/config/local.yaml"
    profile.write_text(local.read_text().replace("./data/local", "."))
    changed = invoke(tmp_path, "doctor", HOME=str(tmp_path))
    assert changed["index"]["code"] == "INDEX_MISMATCH"
    assert "rebuild" in changed["index"]["hint"]
    assert "private" not in json.dumps(changed)


def test_doctor_only_probes_the_selected_api_with_explicit_consent(tmp_path: Path):
    requests = []

    class Probe(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(
                (
                    self.path,
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"Authorization: Bearer secret-sentinel")

    cloud = Path(__file__).parents[1] / "examples/config/cloud.yaml"
    with HTTPServer(("127.0.0.1", 0), Probe) as server:
        settings = (
            cloud.read_text()
            .replace("llm: chat", "llm: ollama")
            .replace("11434", str(server.server_port))
        )
        (tmp_path / "config.yaml").write_text(settings)
        report = invoke(tmp_path, "doctor")
        assert report["capabilities"]["llm"]["tools"]
        assert not requests
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            tested = subprocess.run(
                ["knowledge-hub", "doctor", "--test-api", "llm"],
                cwd=tmp_path,
                capture_output=True,
                text=True,
            )
        finally:
            server.shutdown()
            thread.join()
    assert tested.returncode == 1
    assert json.loads(tested.stdout)["api"]["code"] == "API_FAILED"
    assert "sentinel" not in tested.stdout + tested.stderr
    assert len(requests) == 1
    assert requests[0][0] == "/v1/chat/completions"
    assert requests[0][1]["messages"] == [{"role": "user", "content": "Reply with OK."}]
