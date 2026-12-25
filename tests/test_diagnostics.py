import json
import os
import socket
import subprocess
import sys
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
import yaml

from tests.redaction import assert_redacted


def run_cli(root: Path, *args, status=0, **env):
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
    if args[0] in {"doctor", "diagnostics"}:
        assert_redacted(
            result.stdout, result.stderr, sentinels=("sentinel", "Authorization")
        )
    else:
        assert_redacted(result.stderr, sentinels=("sentinel",))
    assert result.returncode == status, (result.stdout, result.stderr)
    assert "socket." not in result.stderr
    return result


def invoke(root: Path, *args, **env):
    return json.loads(run_cli(root, *args, **env).stdout)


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


def test_demo_rejects_invalid_selections_before_checking_cache(tmp_path: Path):
    for options, expected in (
        (["--lang", "fr"], "--lang"),
        (["--dataset", "other"], "--dataset"),
        (["--fixture", "micro", "--dataset", "git"], "--fixture"),
        (["--lang", "en", "--fixture", "micro"], "--fixture"),
    ):
        result = run_cli(tmp_path, "demo", *options, status=2, HOME=str(tmp_path))
        assert (
            "usage:" in result.stderr and expected in result.stderr.split("error:")[-1]
        )
        assert not result.stdout


@pytest.mark.parametrize("lang", ["en", "zh-CN", "ja", "all"])
@pytest.mark.parametrize("dataset", ["git", "kubernetes"])
def test_demo_replays_localized_sources(
    tmp_path: Path, local_model: Path, dataset: str, lang: str
):
    if dataset == "git":
        pages, page = 59, "git-diff.md"
        expected = {
            "en": ("Show only staged", "git diff --staged"),
            "zh-CN": ("仅显示已暂存", "git diff --staged"),
            "ja": (
                "ステージ済み (追加済みだが未コミット) の変更のみを表示する",
                "git diff --staged",
            ),
        }
    else:
        pages, page = 20, "controllers/statefulset.md"
        expected = {
            "en": (
                "Stable, unique network identifiers.",
                "Stable, persistent storage.",
                "across Pod (re)scheduling",
            ),
            "zh-CN": (
                "稳定的、唯一的网络标识符。",
                "稳定的、持久的存储。",
                "Pod 调度或重调度",
            ),
            "ja": (
                "安定した一意のネットワーク識別子",
                "安定した永続ストレージ",
                "または再スケジュール",
            ),
        }
    profile = tmp_path / "config.yaml"
    profile.write_bytes(local_model.read_bytes())
    environment = dict(
        XDG_DATA_HOME=str(tmp_path), MKH__PROFILE="cloud", MKH__WORKSPACE=str(tmp_path)
    )
    runs = []
    if dataset == "git" and lang == "en":
        runs.append(invoke(tmp_path, "demo", **environment))
    runs.append(
        invoke(tmp_path, "demo", "--dataset", dataset, "--lang", lang, **environment)
    )
    assert len({run["workspace"] for run in runs}) == len(runs)
    assert profile.read_bytes() == local_model.read_bytes()
    languages = set(expected) if lang == "all" else {lang}
    for run in runs:
        assert run["ingest"]["status"] == "published"
        assert run["ingest"]["loaded"] == pages * len(languages)
        workspace = Path(run["workspace"])
        assert workspace.is_relative_to(tmp_path)
        entry = run["evaluation"]
        assert entry["command"] == "knowledge-hub evaluate --showcase tuning"
        assert entry["dataset"] == dataset and entry["lang"] == lang
        questions, manifest = Path(entry["questions"]), Path(entry["manifest"])
        assert questions.parent == manifest.parent == workspace
        rows = [json.loads(line) for line in questions.read_text().splitlines()]
        assert len(rows) == len({row["id"] for row in rows}) == 90
        tags = [dict(t.split(":", 1) for t in row["tags"]) for row in rows]
        assert {t["dataset"] for t in tags} == {dataset}
        assert Counter((t["lang"], t["split"], t["type"]) for t in tags) == {
            (language, split, kind): quota
            for language in expected
            for split, quota in (("tuning", 4), ("acceptance", 2))
            for kind in ("exact", "natural", "contrast", "multi", "unanswerable")
        }
        assert len({(t["topic"], t["split"]) for t in tags}) == len(
            {t["topic"] for t in tags}
        )
        aliases = json.loads(manifest.read_text())
        assert set(aliases) == {
            span["document_version_id"] for row in rows for span in row["evidence"]
        }
        assert all(key == value["relative_path"] for key, value in aliases.items())
        assert len({answer["query"] for answer in run["answers"]}) == len(languages)
        assert {answer["source_key"] for answer in run["answers"]} == {
            f"{language}/{page}" for language in languages
        }
        for answer in run["answers"]:
            language = answer["source_key"].split("/")[0]
            evidence = answer["evidence"]
            for text in expected[language]:
                assert text in evidence["text"]
            corpus = Path(__file__).parents[1] / "src/mcp_knowledge_hub/showcase"
            source = (corpus / dataset / answer["source_key"]).read_text()
            assert_replay(workspace, answer, source)


def assert_replay(workspace: Path, answer: dict, source: str, *, first=False):
    evidence = answer["evidence"]
    assert evidence["text"] == "".join(
        source[span["start"] : span["end"]] for span in evidence["source_ranges"]
    )
    assert invoke(workspace, "read", evidence["evidence_id"]) == evidence
    trace = invoke(workspace, "trace", "show", answer["trace_id"])
    assert trace["status"] == "success"
    assert trace["trace_id"] == answer["trace_id"]
    context = next(e["context"] for e in trace["events"] if "context" in e)
    references = [hit["reference"] for hit in context["hits"] if "reference" in hit]
    if first:
        assert references[0]["evidence_id"] == evidence["evidence_id"]
    assert {
        "evidence_id": evidence["evidence_id"],
        "document_version_id": evidence["document_version_id"],
        "source_ranges": [
            {key: value for key, value in span.items() if value is not None}
            for span in evidence["source_ranges"]
        ],
    } in references


def test_offline_micro_demo_replays_both_sources_and_preserves_user_collection(
    tmp_path: Path, local_model: Path
):
    profile = tmp_path / "config.yaml"
    profile.write_bytes(local_model.read_bytes())
    (tmp_path / "user.md").write_text("私人重试配置")
    collection = ("--collection", "demo")
    invoke(tmp_path, "ingest", "user.md", *collection)
    search = ("search", "重试", *collection)
    before = invoke(tmp_path, *search)
    corpus = Path(__file__).parents[1] / "examples/corpus"
    workspaces = set()
    for _ in range(2):
        result = invoke(
            tmp_path,
            "demo",
            "--fixture",
            "micro",
            XDG_DATA_HOME=str(tmp_path),
            MKH__PROFILE="cloud",
        )
        workspace = Path(result["workspace"])
        assert workspace.is_relative_to(tmp_path)
        assert workspace not in workspaces
        workspaces.add(workspace)
        assert invoke(workspace, "doctor")["profile"] == "demo"
        assert result["ingest"]["loaded"] == 2
        for answer, (name, expected) in zip(
            result["answers"],
            [
                ("guide.md", "演示服务发生超时时最多重试两次。"),
                ("ops.md", "连续三次探测失败后触发告警。"),
            ],
            strict=True,
        ):
            evidence = answer["evidence"]
            source = (corpus / name).read_text()
            assert expected in evidence["text"]
            assert_replay(workspace, answer, source, first=True)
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
    assert_redacted(tested.stdout, tested.stderr, sentinels=("sentinel",))
    assert tested.returncode == 1
    assert json.loads(tested.stdout)["api"]["code"] == "API_FAILED"
    assert len(requests) == 1
    assert requests[0][0] == "/v1/chat/completions"
    assert requests[0][1]["messages"] == [{"role": "user", "content": "Reply with OK."}]


def test_export_previews_scope_and_requires_confirmation(tmp_path: Path):
    invoke(tmp_path, "init")
    target = tmp_path / "support.json"
    args = ("diagnostics", "export", "--output", str(target))
    preview = invoke(tmp_path, *args)
    assert not target.exists()
    assert set(preview["scope"]) == {
        "versions",
        "system",
        "components",
        "errors",
        "traces",
        "evaluation",
    }
    assert "--confirm" in preview["hint"]


def test_confirmed_export_drops_private_labels_and_refuses_overwrite(tmp_path: Path):
    invoke(tmp_path, "init")
    profile = tmp_path / "config.yaml"
    profile.write_text(profile.read_text().replace("fixed", "label-sentinel"))
    target = tmp_path / "secret-sentinel.json"
    args = ("diagnostics", "export", "--output", str(target), "--confirm")
    result = invoke(tmp_path, *args)
    assert result["written"]
    body = target.read_text()
    assert_redacted(body, sentinels=("sentinel", str(tmp_path)))
    data = json.loads(body)
    assert set(data) == set(invoke(tmp_path, "diagnostics", "export")["scope"])
    assert data["versions"]["knowledge-hub"] and data["system"]
    assert data["components"] == {"embedding": "fake", "vector_store": "memory"}
    failed = invoke(tmp_path, *args, status=2)
    assert failed == {"code": "OUTPUT_EXISTS"}
    assert body == target.read_text()


def test_export_separates_degraded_evaluation_and_failed_trace(tmp_path: Path):
    examples = Path(__file__).parents[1] / "examples"
    invoke(tmp_path, "init")
    profile = tmp_path / "config.yaml"
    config = yaml.safe_load(profile.read_text())
    config["providers"]["vector_store"]["isolated"]["provider"] = "chroma"
    module = yaml.safe_load((examples / "rerank.yaml").read_text())
    for name in ("active", "providers", "models"):
        config[name].update(module[name])
    config["retrieval"]["reranker"] = {"enabled": True, "on_error": "fallback"}
    profile.write_text(yaml.safe_dump(config))
    (tmp_path / "private.txt").write_text("body-sentinel")
    invoke(tmp_path, "ingest", "private.txt")
    invoke(tmp_path, "ingest", "missing-sentinel.txt", status=1)
    cases = tmp_path / "cases.jsonl"
    cases.write_text(
        json.dumps(
            {
                "id": "label-sentinel",
                "query": "query-sentinel",
                "answerable": False,
                "tags": ["tag-sentinel"],
            }
        )
    )
    report = invoke(tmp_path, "evaluate", "--dataset", str(cases), HOME=str(tmp_path))
    assert report["cases"]["label-sentinel"]["status"] == "degraded"
    report["cases"]["label-sentinel"]["reason"] = "Authorization: Bearer hint-sentinel"
    (tmp_path / "report.json").write_text(json.dumps(report))
    invoke(tmp_path, "diagnostics", "export", "--report", "report.json", "--confirm")
    raw = (tmp_path / "diagnostics.json").read_text()
    assert_redacted(raw, sentinels=("sentinel", "Authorization", str(tmp_path)))
    summary = json.loads(raw)
    assert summary["evaluation"] == {"degraded": 1}
    assert summary["traces"]["degraded"] == 1
    assert summary["traces"]["failed"] == 2
    assert summary["traces"]["published"] == 2
    assert "success" not in summary["traces"]
    assert summary["errors"]


def test_diagnostic_failures_do_not_echo_config_labels_or_request_metadata(
    tmp_path: Path,
):
    invoke(tmp_path, "init")
    profile = tmp_path / "config.yaml"
    profile.write_text(profile.read_text().replace("fixed", "sk-label-sentinel"))
    invoke(tmp_path, "doctor")
    profile.write_text(
        profile.read_text() + '"Authorization: Bearer header-sentinel": hint-sentinel\n'
    )
    for args in (("doctor",), ("diagnostics", "export", "--confirm")):
        invoke(tmp_path, *args, status=2)
    assert not (tmp_path / "diagnostics.json").exists()


def test_doctor_redacts_plugin_warning_labels(tmp_path: Path):
    invoke(tmp_path, "init")
    fixture = Path(__file__).parents[1] / "examples/stage_fixture/plugins.yaml"
    module = yaml.safe_load(fixture.read_text())
    plugin = module["plugins"][0]
    plugin["params"]["model"] = "upper"
    plugin["optional_capabilities"] = {"Authorization: Bearer header-sentinel": "skip"}
    with (tmp_path / "config.yaml").open("a") as stream:
        yaml.safe_dump(module, stream)
    invoke(tmp_path, "doctor")
