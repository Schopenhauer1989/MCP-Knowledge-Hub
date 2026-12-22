import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE, main
from tests.redaction import assert_redacted

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
QUESTION = "演示服务发生超时时最多重试几次？"


def configure(root: Path, *, model: Path | None = None, hybrid: bool = False):
    config = yaml.safe_load(DEFAULT_PROFILE)
    if model is not None:
        config.update(yaml.safe_load(model.read_text()))
    else:
        config["providers"]["vector_store"]["isolated"]["provider"] = "chroma"
    if hybrid:
        config.pop("retrieval", None)
    config["workspace"] = "data"
    (root / "config.yaml").write_text(yaml.safe_dump(config))


def invoke(root: Path, *args: str):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from mcp_knowledge_hub.interfaces.cli import main
status = main()
assert not any(name.split('.')[0] in ('agents', 'openai', 'mcp_knowledge_hub_agent') or
               name.startswith('mcp_knowledge_hub.agent') for name in sys.modules)
sys.exit(status)
""",
            *args,
        ],
        cwd=root,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_offline_search_pins_published_snapshot_and_ranks_guide(
    tmp_path: Path, local_model: Path
):
    configure(tmp_path, model=local_model)
    report = invoke(tmp_path, "ingest", str(EXAMPLES / "corpus/guide.md"))
    result = invoke(tmp_path, "search", QUESTION)
    assert result["snapshot_id"] == report["generation"]
    assert result["trace_id"] and result["status"] == "success"
    first = result["candidates"][0]
    assert first["route_ranks"] == {"dense": 1}
    assert 0 < first["scores"]["dense"] <= 1
    item = result["context"][0]
    assert item["chunk_ids"] == [first["chunk_id"]]
    assert item["collection_id"] == "default"
    assert item["title"] == "演示服务使用手册 / 连接"
    assert (
        item["text"]
        == "## 连接\n演示服务发生超时时最多重试两次。若权限不足，直接返回错误。\n"
    )
    assert invoke(tmp_path, "read", item["evidence_id"]) == item
    restarted = invoke(tmp_path, "read", item["evidence_id"])
    assert restarted == item
    trace = invoke(tmp_path, "trace", "show", result["trace_id"])
    assert trace["status"] == "success"
    dense = next(e["dense"] for e in trace["events"] if "dense" in e)
    assert dense["candidate_count"] == 3
    assert dense["hits"][0]["chunk_id"] == first["chunk_id"]


def test_offline_hybrid_search_filters_both_routes_across_restarts(
    tmp_path: Path, local_model: Path
):
    configure(tmp_path, model=local_model, hybrid=True)
    report = invoke(tmp_path, "ingest", str(EXAMPLES / "corpus"))
    assert report["status"] == "published" and report["loaded"] == 2

    result = invoke(tmp_path, "search", QUESTION, "--filter", "source_key=guide.md")
    assert result["status"] == "success"
    assert result["snapshot_id"] == report["generation"]
    first = result["candidates"][0]
    assert first["route_ranks"] == {"dense": 1, "bm25": 1}
    assert first["extensions"]["rrf"]["contributions"] == {
        "dense": 1 / 61,
        "bm25": 1 / 61,
    }
    assert all(
        item["title"].startswith("演示服务使用手册") for item in result["context"]
    )
    item = result["context"][0]
    assert item["chunk_ids"] == [first["chunk_id"]]
    assert "最多重试两次" in item["text"]
    assert invoke(tmp_path, "read", item["evidence_id"]) == item

    trace = invoke(tmp_path, "trace", "show", result["trace_id"])
    assert trace["status"] == "success"
    assert_redacted(trace, sentinels=(QUESTION, "guide.md"))
    assert all(e["snapshot_id"] == report["generation"] for e in trace["events"])
    for route in ("dense", "bm25"):
        start, end = [e for e in trace["events"] if e["stage"] == route]
        assert start["filter_sources"]["source_key"] == "explicit"
        assert end[route]["hits"][0]["chunk_id"] == first["chunk_id"]

    empty = invoke(tmp_path, "search", QUESTION, "--filter", "source_key=absent")
    assert empty["status"] == "success"
    assert empty["candidates"] == empty["context"] == []


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    configure(tmp_path)

    def run(*args, status=0, subscribers=()):
        monkeypatch.setattr(sys, "argv", ["knowledge-hub", *args])
        code = main(subscribers=subscribers)
        output = capsys.readouterr()
        sentinels = ("query-sentinel", "storage-sentinel", "subscriber-sentinel")
        if args[0] == "trace":
            sentinels += ("body-sentinel",)
        if status:
            sentinels += ("private-old",)
        assert_redacted(output.out, output.err, sentinels=sentinels)
        assert code == status, output
        return json.loads(output.out)

    return run


def test_cli_delivers_degraded_json_before_dense_query_returns(cli, monkeypatch):
    from contextlib import redirect_stdout
    from socket import socketpair

    from chromadb import Collection

    monkeypatch.setenv(
        "MKH__RETRIEVAL__ROUTES",
        "[{provider: dense, top_k: 3, timeout_ms: 200}, "
        "{provider: bm25, top_k: 3, timeout_ms: 3000}]",
    )
    cli("ingest", str(EXAMPLES / "corpus"))
    received = []
    reader, writer = socketpair()
    with (
        reader,
        writer,
        reader.makefile("r", encoding="utf-8") as lines,
        writer.makefile("w", encoding="utf-8") as stdout,
        redirect_stdout(stdout),
    ):
        reader.settimeout(5)

        def blocked(*args, **kwargs):
            received.append(json.loads(lines.readline()))
            raise TimeoutError

        monkeypatch.setattr(Collection, "query", blocked)
        monkeypatch.setattr(
            sys,
            "argv",
            ["knowledge-hub", "search", QUESTION, "--filter", "source_key=guide.md"],
        )
        assert main() == 0

    (result,) = received
    assert result["status"] == "degraded"
    assert result["failed_routes"] == {"dense": "TIMEOUT"}
    assert result["candidates"][0]["route_ranks"] == {"bm25": 1}
    assert "最多重试两次" in result["context"][0]["text"]


def test_ac03_read_keeps_exact_ranges_after_republish_and_checks_access(
    cli, ac03_markdown, monkeypatch
):
    path = Path("notes.md")
    path.write_bytes(ac03_markdown.encode())
    cli("ingest", path.name, "--collection", "demo")
    result = cli("search", "Café", "--collection", "demo")
    item = next(i for i in result["context"] if i["title"] == "指南 / Café")
    assert item["collection_id"] == "demo"
    assert item["document_version_id"]
    normalized = "# 指南\n## Café\n中文🙂 日本語\n\n````md\n# code\n```\n````\nafter\n"
    parts = [normalized[r["start"] : r["end"]] for r in item["source_ranges"]]
    assert parts == [
        "## Café\n",
        "中文🙂 日本語\n",
        "````md\n# code\n```\n````\n",
        "after\n",
    ]
    assert item["text"] == "".join(parts)
    path.write_text("new version")
    cli("ingest", path.name, "--collection", "demo")
    assert cli("read", item["evidence_id"]) == item
    monkeypatch.setenv("MKH__RETRIEVAL__ALLOWED_COLLECTIONS", '["default"]')
    assert cli("read", item["evidence_id"], status=1)["code"] == "ACCESS_DENIED"
    assert (
        cli("search", "Café", "--collection", "demo", status=1)["code"]
        == "ACCESS_DENIED"
    )


def test_unavailable_version_cannot_fall_forward_or_leak_cached_text(cli):
    path = Path("notes.txt")
    path.write_text("private-old")
    cli("ingest", path.name)
    item = cli("search", "notes")["context"][0]
    Path("data/artifacts").rename("removed")
    path.write_text("new")
    cli("ingest", path.name)
    for ref in (item["evidence_id"], "unknown"):
        error = cli("read", ref, status=1)
        assert error["code"] == "EVIDENCE_UNAVAILABLE"


def test_trace_show_reports_dense_ranks_without_query_or_content(cli):
    Path("notes.txt").write_text("body-sentinel")
    cli("ingest", "notes.txt")
    result = cli("search", "Authorization: Bearer query-sentinel")
    trace = cli("trace", "show", result["trace_id"])
    assert trace["status"] == "success"
    events = trace["events"]
    assert [e["stage"] for e in events if e["kind"] == "success"] == [
        "embed_query",
        "dense",
        "context",
        "root",
    ]
    assert events[-1]["kind"] == "success"
    assert all(
        e["trace_id"] == result["trace_id"]
        and e["snapshot_id"] == result["snapshot_id"]
        for e in events
    )
    assert all(e["duration_ms"] >= 0 for e in events if e["kind"] == "success")
    dense = next(e["dense"] for e in events if e.get("dense"))
    (hit,) = result["candidates"]
    assert dense["candidate_count"] == 1
    assert dense["hits"] == [
        {"chunk_id": hit["chunk_id"], "rank": 1, "score": hit["scores"]["dense"]}
    ]
    assert_redacted(
        Path("data/events.jsonl").read_text(),
        sentinels=("body-sentinel", "query-sentinel"),
    )


@pytest.mark.parametrize("outcome", ["hits", "empty", "failed"])
def test_dense_zero_hits_and_store_failure_have_distinct_terminal_events(
    cli, monkeypatch, caplog, outcome
):
    from chromadb import Collection

    failed = outcome == "failed"

    def query(*args, **kwargs):
        if failed:
            raise OSError("storage-sentinel")
        return {"ids": [[]], "distances": [[]]}

    def broken(event):
        raise RuntimeError("subscriber-sentinel")

    if outcome != "hits":
        monkeypatch.setattr(Collection, "query", query)
    cli("ingest", str(EXAMPLES / "corpus/guide.md"))
    result = cli("search", QUESTION, status=int(failed))
    trace = cli("trace", "show", result.pop("trace_id"))
    end = trace["events"][-1]
    assert end["stage"] == "root"
    assert end["kind"] == trace["status"] == ("failed" if failed else "success")
    if failed:
        assert result["code"] == "STORE_FAILURE"
    elif outcome == "hits":
        assert len(result["context"]) == 3
    else:
        assert result["candidates"] == result["context"] == []
        dense = next(e["dense"] for e in trace["events"] if "dense" in e)
        assert dense["candidate_count"] == 0 and dense["hits"] == []
        assert dense["minimum"] is dense["median"] is dense["maximum"] is None

    observed = cli("search", QUESTION, status=int(failed), subscribers=(broken,))
    incomplete = cli("trace", "show", observed.pop("trace_id"))
    assert observed == result
    assert "trace subscriber failed" in caplog.text
    assert incomplete["status"] == "incomplete"
    assert incomplete["events"][-1]["kind"] == end["kind"]
    path = Path("data/events.jsonl")
    recorded = path.read_bytes()
    monkeypatch.setenv("MKH__FEATURES__OBSERVABILITY", "false")
    disabled = cli("search", QUESTION, status=int(failed))
    disabled.pop("trace_id")
    assert disabled == result
    assert path.read_bytes() == recorded
    assert_redacted(
        recorded.decode(),
        caplog.text,
        sentinels=("storage-sentinel", "subscriber-sentinel"),
    )


def test_trace_show_survives_a_truncated_optional_log(cli):
    cli("ingest", str(EXAMPLES / "corpus/guide.md"))
    trace_id = cli("search", QUESTION)["trace_id"]
    path = Path("data/events.jsonl")
    lines = [
        line
        for line in path.read_bytes().splitlines(keepends=True)
        if json.loads(line)["trace_id"] == trace_id
    ]
    for damaged in (lines[:-1], lines[:2] + lines[3:], lines[:-1] + [lines[-1][:10]]):
        path.write_bytes(b"".join(damaged))
        assert cli("trace", "show", trace_id)["status"] == "success"
    assert cli("trace", "show", "absent", status=1)["status"] == "not_found"


def test_missing_snapshot_is_a_traced_failure(cli):
    result = cli("search", QUESTION, status=1)
    assert result["code"] == "NO_SNAPSHOT"
    trace = cli("trace", "show", result["trace_id"])
    assert trace["status"] == "failed"


def test_search_rejects_incompatible_query_encoder_before_loading_weights(
    cli, tmp_path
):
    cli("ingest", str(EXAMPLES / "corpus/guide.md"))
    configure(tmp_path, model=EXAMPLES / "config/local.yaml")
    result = cli("search", QUESTION, status=1)
    assert result["code"] == "DIMENSION_MISMATCH"
    trace = cli("trace", "show", result["trace_id"])
    assert trace["status"] == "failed"
    assert all(e["stage"] != "dense" for e in trace["events"])


def test_missing_index_reports_safe_store_error_with_trace(cli, monkeypatch):
    cli("ingest", str(EXAMPLES / "corpus/guide.md"))
    monkeypatch.setenv("MKH__PROVIDERS__VECTOR_STORE__ISOLATED__PATH", "empty")
    result = cli("search", QUESTION, status=1)
    assert result["code"] == "STORE_FAILURE"
    trace = cli("trace", "show", result["trace_id"])
    assert trace["status"] == "failed"
    assert trace["events"][-2]["stage"] == "dense"


def test_search_rejects_hit_outside_the_published_snapshot(cli, monkeypatch):
    from chromadb import Collection

    cli("ingest", str(EXAMPLES / "corpus/guide.md"))
    monkeypatch.setattr(
        Collection,
        "query",
        lambda *args, **kwargs: {"ids": [["f" * 64]], "distances": [[0.0]]},
    )
    result = cli("search", QUESTION, status=1)
    assert result["code"] == "STORE_FAILURE"
    assert cli("trace", "show", result["trace_id"])["status"] == "failed"


def test_snapshot_read_failure_has_safe_root_terminal_event(cli, monkeypatch):
    import sqlite3

    cli("ingest", str(EXAMPLES / "corpus/guide.md"))
    connect = sqlite3.connect

    def cannot_select(*args, **kwargs):
        db = connect(*args, **kwargs)
        if Path(args[0]).name != "manifest.sqlite3":
            return db
        db.set_authorizer(
            lambda action, *_: (
                sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_SELECT
                else sqlite3.SQLITE_OK
            )
        )
        return db

    monkeypatch.setattr(sqlite3, "connect", cannot_select)
    result = cli("search", QUESTION, status=1)
    assert result["code"] == "STORE_FAILURE"
    assert result["stage"] == "snapshot"
    assert cli("trace", "show", result["trace_id"])["status"] == "failed"


@pytest.mark.parametrize(
    "top_k,budget,visible,cost,reason",
    [
        (1, 20, 1, 10, "top_k"),
        (2, 10, 1, 10, "max_tokens"),
        (2, 13, 2, 13, "max_tokens"),
        (5, 20, 2, 20, None),
    ],
)
def test_trace_show_accounts_for_merged_and_clipped_evidence(
    cli, monkeypatch, top_k, budget, visible, cost, reason
):
    monkeypatch.setenv("MKH__INGESTION__SPLITTER__CHUNK_SIZE", "5")
    monkeypatch.setenv("MKH__INGESTION__SPLITTER__OVERLAP", "2")
    monkeypatch.setenv("MKH__RETRIEVAL__CONTEXT__TOP_K", str(top_k))
    monkeypatch.setenv("MKH__RETRIEVAL__CONTEXT__MAX_TOKENS", str(budget))
    Path("input").mkdir()
    text = "甲乙🙂丁戊己庚辛壬癸"
    for name in ("guide.txt", "copy.txt"):
        Path("input", name).write_text(text)
    cli("ingest", "input")
    result = cli("search", "庚辛")
    assert len(result["context"]) == visible
    assert result["tokens_used"] == cost
    assert result["context"][0]["text"] == text
    assert not result["context"][0]["truncated"]
    if budget == 13:
        clipped = result["context"][1]
        assert clipped["text"] == "甲乙🙂"
        assert clipped["truncated"]
        assert clipped["source_ranges"][0]["end"] == 3
        assert cli("read", clipped["evidence_id"]) == clipped
    trace = cli("trace", "show", result["trace_id"])
    assert text not in json.dumps(trace, ensure_ascii=False)
    event = next(
        e for e in trace["events"] if e["stage"] == "context" and e["kind"] == "success"
    )
    progress = event["context"]
    assert progress["top_k"] == top_k and progress["max_tokens"] == budget
    first, second = progress["hits"]
    assert first["chunk_ids"] == result["context"][0]["chunk_ids"]
    assert len(first["chunk_ids"]) == len(second["chunk_ids"]) == 3
    assert first["tokens_used"] == 10
    assert second["tokens_used"] == cost - 10
    assert second.get("reason") == reason
    assert second["truncated"] == (budget == 13)
    if budget == 13:
        assert len(second["omitted_chunk_ids"]) == 2
        assert set(second["omitted_chunk_ids"]) < set(second["chunk_ids"])
    assert second.get("rank") == (2 if visible == 2 else None)


def test_trace_show_follows_each_candidate_to_its_first_cutoff(cli, stub_cross_encoder):
    path = Path("config.yaml")
    data = yaml.safe_load(path.read_text())
    module = yaml.safe_load((EXAMPLES / "rerank.yaml").read_text())
    for key in ("active", "providers", "models"):
        data[key].update(module[key])
    data["retrieval"] = {
        "fusion": {"top_k": 3},
        "reranker": {"enabled": True, "top_k": 2},
        "context": {"top_k": 1},
    }
    path.write_text(yaml.safe_dump(data))
    stub_cross_encoder(lambda query, batch: [1.0, 2.0, 3.0])
    Path("input").mkdir()
    for i in range(4):
        Path(f"input/{i}.txt").write_text(f"match {i}")
    cli("ingest", "input")
    result = cli("search", "match")
    trace = cli("trace", "show", result["trace_id"])
    ends = {e["stage"]: e for e in trace["events"] if e["kind"] == "success"}
    a, b, c, d = ends["fusion"]["fusion"]
    assert d["drop_reason"] == "top_k" and d["rank"] == 4
    ranked = ends["rerank"]["rerank"]["hits"]
    assert [(h["chunk_id"], h["original_rank"], h["rank"]) for h in ranked] == [
        (c["chunk_id"], 3, 1),
        (b["chunk_id"], 2, 2),
        (a["chunk_id"], 1, 3),
    ]
    assert ranked[-1]["drop_reason"] == "top_k"
    kept, dropped = ends["context"]["context"]["hits"]
    assert kept["chunk_ids"] == [c["chunk_id"]] == result["context"][0]["chunk_ids"]
    assert dropped["chunk_ids"] == [b["chunk_id"]]
    assert dropped["reason"] == "top_k"

    def replay(chunk_id):
        return cli("trace", "show", result["trace_id"], "--chunk-id", chunk_id)

    trajectory = replay(a["chunk_id"])
    assert trajectory["first_drop"] == "rerank"
    positions = trajectory["stages"]
    assert positions["fusion"]["rank"] == 1
    assert positions["rerank"]["rank"] == 3
    assert positions["rerank"]["reason"] == "top_k"
    assert positions["rerank"]["top_k"] == 2
    assert positions["context"]["rank"] is None
    assert replay(d["chunk_id"])["first_drop"] == "fusion"
    assert replay(b["chunk_id"])["first_drop"] == "context"
    absent = replay("0" * 64)
    assert absent["first_drop"] is None
    assert all(
        v["rank"] is None and v["score"] is None for v in absent["stages"].values()
    )


def test_pdf_citations_preserve_page_and_version_offsets(cli, tmp_path: Path):
    from tests.pdf import write_pdf

    pdf = tmp_path / "guide.pdf"
    write_pdf(pdf, "Café", "", "Orbit")
    report = cli("ingest", str(pdf))
    result = cli("search", "Orbit")
    assert result["snapshot_id"] == report["generation"]
    first, third = sorted(result["context"], key=lambda item: item["text"])
    assert first["document_version_id"] == third["document_version_id"]
    for hit, page, start, end in [(first, 1, 0, 4), (third, 3, 6, 11)]:
        (span,) = hit["source_ranges"]
        assert (span["page"], span["start"], span["end"]) == (page, start, end)
        assert hit["text"] == "Café\n\nOrbit"[start:end]
        assert cli("read", hit["evidence_id"]) == hit


def test_image_only_pdf_fails_batch_without_replacing_published_version(cli, tmp_path):
    from tests.pdf import write_pdf

    corpus = tmp_path / "source"
    corpus.mkdir()
    pdf = corpus / "guide.pdf"
    write_pdf(pdf, "Orbit")
    published = cli("ingest", str(corpus))
    write_pdf(pdf, None)
    (corpus / "extra.txt").write_text("Other")
    report = cli("ingest", str(corpus), status=1)
    assert report["status"] == "failed"
    assert report["error"]["code"] == "no_text_layer"
    assert report["error"]["stage"] == "load" and not report["error"]["retryable"]
    result = cli("search", "Orbit")
    assert result["snapshot_id"] == published["generation"]
    (item,) = result["context"]
    assert cli("read", item["evidence_id"])["text"] == "Orbit"


def test_static_html_keeps_nested_headings_without_executing_or_fetching(cli):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    requests = []

    class Trap(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Trap) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        Path("article.html").write_text(
            f"""<!doctype html><html><head><title>Hidden</title>
            <link rel="stylesheet" href="{url}/style"></head>
            <body><h1>指南🙂</h1>
            <script>document.write('injected'); fetch('{url}/script')</script>
            <h2>Caf<em>e&#769;</em></h2>
            <img src="{url}/image"><p>日本語 &amp; tea</p>
            <h2>More</h2><p>Next</p></body></html>"""
        )
        worker = Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        try:
            cli("ingest", "article.html")
        finally:
            server.shutdown()
            worker.join()
    assert not requests
    result = cli("search", "tea")
    items = {item["title"]: item for item in result["context"]}
    assert {title: hit["text"] for title, hit in items.items()} == {
        "指南🙂": "指南🙂\n",
        "指南🙂 / Café": "Café\n日本語 & tea\n",
        "指南🙂 / More": "More\nNext\n",
    }
    hit = items["指南🙂 / Café"]
    assert [(r["start"], r["end"]) for r in hit["source_ranges"]] == [(4, 9), (9, 19)]
    assert cli("read", hit["evidence_id"]) == hit


def test_mixed_directory_publishes_each_format_with_its_own_citation(cli):
    from tests.pdf import write_pdf

    corpus = Path("corpus")
    corpus.mkdir()
    (corpus / "guide.md").write_text("# Heading\nAlpha")
    (corpus / "notes.txt").write_bytes(b"Bravo\r\n")
    write_pdf(corpus / "book.PDF", "Charlie")
    (corpus / "page.htm").write_text("<p>Delta<br>Echo</p>")
    report = cli("ingest", str(corpus))
    assert report["status"] == "published" and report["loaded"] == 4
    versions = set()
    for source, expected in {
        "guide.md": "# Heading\nAlpha",
        "notes.txt": "Bravo\n",
        "book.PDF": "Charlie",
        "page.htm": "Delta\nEcho\n",
    }.items():
        result = cli("search", expected, "--filter", f"source_key={source}")
        assert result["snapshot_id"] == report["generation"]
        (hit,) = result["context"]
        assert hit["text"] == expected
        assert cli("read", hit["evidence_id"]) == hit
        versions.add(hit["document_version_id"])
    assert len(versions) == 4
