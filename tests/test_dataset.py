import json
from pathlib import Path

import pytest

from mcp_knowledge_hub.application.dataset import export_pending, load_dataset
from mcp_knowledge_hub.contracts.documents import Chunk, ChunkSet, SourceRange
from mcp_knowledge_hub.plugins.loaders import Loader

EXAMPLES = Path("examples")


def test_examples_resolve_aliases_to_document_versions(tmp_path: Path):
    loader = Loader(collection_id="demo", source_root=EXAMPLES / "corpus")
    versions = {name: loader.load(name)[1] for name in ("guide.md", "ops.md")}
    dataset = load_dataset(
        EXAMPLES / "cases.jsonl", versions=versions, manifest=EXAMPLES / "manifest.json"
    )

    assert not dataset.issues
    assert [case.id for case in dataset.cases] == ["q01", "q02", "q03", "q04"]
    assert dataset.aliases == {
        "demo-a-v1": versions["guide.md"].id,
        "demo-b-v1": versions["ops.md"].id,
    }
    multi = dataset.cases[1].annotation
    assert multi.answerable
    assert [(e.document_version_id, e.start, e.end) for e in multi.evidence] == [
        (versions["guide.md"].id, 19, 35),
        (versions["ops.md"].id, 19, 33),
    ]
    assert multi.tags == ("multi",)
    assert not dataset.cases[-1].annotation.answerable
    resolved = write_cases(tmp_path, multi.model_dump(mode="json"))
    assert load_dataset(resolved, versions=versions).cases[0].annotation == multi


def test_malformed_rows_and_all_occurrences_of_duplicate_ids_are_excluded(
    tmp_path: Path,
):
    path = tmp_path / "cases.jsonl"
    path.write_bytes(
        b"{\n"
        b'{"id":"missing","answerable":false}\n'
        b'{"id":"dup","query":"one","answerable":false}\n'
        b'{"id":"dup","query":"two","answerable":true}\n'
        b'{"query":"no id","answerable":false}\n'
        b'{"id":"flag","query":"bad","answerable":"false"}\n'
        b'{"id":"empty","query":"bad","answerable":true}\n'
        b'{"id":"ok","query":"good","answerable":false}\n'
        b'{"id":"bad","query":"a","query":"b","answerable":false}\n'
        b"\xff\n"
    )

    dataset = load_dataset(path, versions={})
    assert [case.id for case in dataset.cases] == ["ok"]
    assert [(i.line, i.case_id, i.reason) for i in dataset.issues] == [
        (1, None, "invalid_json"),
        (2, "missing", "query: missing"),
        (3, "dup", "duplicate_id"),
        (4, "dup", "duplicate_id"),
        (5, None, "id: missing"),
        (6, "flag", "answerable: bool_type"),
        (7, "empty", "missing_target"),
        (9, None, "invalid_json"),
        (10, None, "invalid_json"),
    ]


def write_cases(root: Path, *annotations: dict) -> Path:
    path = root / "cases.jsonl"
    path.write_text(
        "".join(
            json.dumps({"id": str(i), "query": "Q", "answerable": True, **row}) + "\n"
            for i, row in enumerate(annotations, 1)
        )
    )
    return path


def test_ranges_use_normalized_code_points_and_stale_aliases_never_follow_updates(
    tmp_path: Path,
):
    (tmp_path / "guide.md").write_bytes("e\u0301\r\n日😀".encode())
    current = Loader(collection_id="demo", source_root=tmp_path).load("guide.md")[1]

    def span(version: str, start: int, end: int, text: str | None = None) -> dict:
        return {
            "evidence": [
                {
                    "document_version_id": version,
                    "start_char": start,
                    "end_char": end,
                    "text": text,
                }
            ]
        }

    path = write_cases(
        tmp_path,
        span("demo-a-v1", 0, 1),
        span("demo-b-v1", 0, 1),
        span("unknown", 0, 1),
        span(current.id, 0, 0),
        span(current.id, -1, 3),
        span(current.id, 3, 5),
        span(current.id, 3, 4, "日"),
        span(current.id, 3, 4, "😀"),
    )
    dataset = load_dataset(
        path, versions={"guide.md": current}, manifest=EXAMPLES / "manifest.json"
    )

    assert [case.id for case in dataset.cases] == ["8"]
    assert not dataset.aliases
    assert [(i.case_id, i.status, i.reason) for i in dataset.issues] == [
        ("1", "stale", "fingerprint_mismatch"),
        ("2", "stale", "missing_source"),
        ("3", "invalid", "unknown_version"),
        ("4", "invalid", "evidence.0: expected 0 <= start < end"),
        ("5", "invalid", "evidence.0: expected 0 <= start < end"),
        ("6", "invalid", "range_out_of_bounds"),
        ("7", "invalid", "evidence_text_mismatch"),
    ]


def test_targets_keep_their_granularity_and_chunk_set_binding(tmp_path: Path):
    version = Loader(collection_id="demo", source_root=EXAMPLES / "corpus").load(
        "guide.md"
    )[1]
    chunk = Chunk(
        id="c",
        chunk_set_id="active",
        document_version_id=version.id,
        source_ranges=(
            SourceRange(block_id=version.blocks[0].block_id, start=0, end=1),
        ),
        original_text="#",
        retrieval_text="#",
    )
    chunks = ChunkSet(
        id="active",
        document_version_id=version.id,
        splitter_fingerprint="s",
        chunks=(chunk,),
    )

    def target(chunk_set: str, chunk_id: str = "c") -> dict:
        return {"relevant_chunks": [{"chunk_set_id": chunk_set, "chunk_id": chunk_id}]}

    path = write_cases(
        tmp_path,
        {"relevant_documents": ["demo-a-v1"]},
        target("active"),
        target("replaced"),
        target("active", "unknown"),
        {"relevant_chunks": [{"chunk_id": "c"}]},
        {"relevant_documents": ["unknown"]},
        {"answerable": False, **target("active")},
    )

    dataset = load_dataset(
        path,
        versions={"guide.md": version},
        manifest=EXAMPLES / "manifest.json",
        chunk_sets=[chunks],
    )
    document_case, chunk_case = dataset.cases
    assert document_case.annotation.relevant_documents == (version.id,)
    assert not document_case.annotation.evidence
    (bound,) = chunk_case.annotation.relevant_chunks
    assert (bound.chunk_set_id, bound.chunk_id) == ("active", "c")
    assert not chunk_case.annotation.relevant_documents
    assert [(i.case_id, i.status, i.reason) for i in dataset.issues] == [
        ("3", "stale", "inactive_chunk_set"),
        ("4", "invalid", "unknown_chunk"),
        ("5", "invalid", "relevant_chunks.0.chunk_set_id: missing"),
        ("6", "invalid", "unknown_version"),
        ("7", "invalid", "unexpected_target"),
    ]


def test_retriever_receives_only_the_explicit_request_when_labels_change(
    tmp_path: Path,
):
    version = Loader(collection_id="demo", source_root=EXAMPLES / "corpus").load(
        "guide.md"
    )[1]
    filters = {"source_id": "allowed"}
    path = write_cases(
        tmp_path,
        {
            "required_evidence": [
                {"document_version_id": version.id, "start_char": 0, "end_char": 1}
            ],
            "reference_answer": "ANSWER_SENTINEL",
            "tags": ["TAG_SENTINEL"],
            "manual_filters": {"source_id": "PRIVATE_SENTINEL"},
            "user_filters": filters,
        },
        {"answerable": False, "user_filters": filters},
        {"answerable": False, "user_filters": {"tags": "untrusted"}},
    )
    dataset = load_dataset(path, versions={"guide.md": version})
    positive, negative = dataset.cases
    assert positive.annotation.reference_answer == "ANSWER_SENTINEL"
    assert positive.annotation.evidence[0].document_version_id == version.id
    assert dataset.issues[0].case_id == "3"

    def retrieve(*args, **kwargs):
        return args, kwargs

    for case in (positive, negative):
        received = case.retrieve(retrieve, "demo", top_k=8, max_tokens=91)
        assert received == (
            ("Q", "demo"),
            {"filters": filters, "top_k": 8, "max_tokens": 91},
        )


def test_query_export_requires_authorization_then_manual_review(tmp_path: Path):
    path = tmp_path / "pending.jsonl"
    query = "合成问题\n带换行"
    with pytest.raises(PermissionError):
        export_pending(path, {"q": query})
    assert not path.exists()

    export_pending(path, {"q": query}, authorized=True)
    row = json.loads(path.read_text())
    assert row == {"id": "q", "query": query, "origin": "trace", "reviewed": False}
    for draft in (
        row,
        {**row, "answerable": False},
        {"id": "q", "origin": "trace", "query": query, "answerable": False},
    ):
        path.write_text(json.dumps(draft))
        pending = load_dataset(path, versions={})
        assert not pending.cases
        assert pending.issues[0].status == "pending"
    path.write_text(json.dumps({**row, "reviewed": True, "answerable": False}))
    reviewed = load_dataset(path, versions={})
    assert reviewed.cases[0].query == query


def test_dataset_version_tracks_both_cases_and_manifest(tmp_path: Path):
    path = write_cases(tmp_path, {"answerable": False})
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")

    def revision() -> str:
        return load_dataset(path, versions={}, manifest=manifest).dataset_hash

    first = revision()
    assert revision() == first
    write_cases(tmp_path, {"answerable": False, "tags": ["changed"]})
    second = revision()
    manifest.write_bytes((EXAMPLES / "manifest.json").read_bytes())
    assert len({first, second, revision()}) == 3


def test_alias_cannot_redirect_a_real_version(tmp_path: Path):
    loader = Loader(collection_id="demo", source_root=EXAMPLES / "corpus")
    versions = {name: loader.load(name)[1] for name in ("guide.md", "ops.md")}
    guide = versions["guide.md"].id
    manifest = tmp_path / "manifest.json"
    ops = json.loads((EXAMPLES / "manifest.json").read_text())["demo-b-v1"]
    manifest.write_text(json.dumps({guide: ops}))

    dataset = load_dataset(
        write_cases(tmp_path, {"relevant_documents": [guide]}),
        versions=versions,
        manifest=manifest,
    )

    assert not dataset.cases
    assert dataset.issues[0].status == "stale"
    assert dataset.issues[0].reason == "ambiguous_version"
