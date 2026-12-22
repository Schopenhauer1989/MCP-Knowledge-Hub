import json
import os
import subprocess
import sys
from pathlib import Path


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
