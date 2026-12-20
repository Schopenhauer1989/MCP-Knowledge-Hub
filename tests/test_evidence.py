from hashlib import sha256
from unicodedata import normalize

import pytest

from mcp_knowledge_hub.contracts import (
    Candidate,
    Chunk,
    ContextItem,
    Document,
    DocumentBlock,
    DocumentVersion,
    Query,
    QueryResult,
    SourceRange,
    TextRange,
)

RAW = "中文🙂\r\n省略\r\n日本語e\u0301！"
TEXT = "中文🙂\n省略\n日本語é！"


@pytest.fixture
def version() -> DocumentVersion:
    return DocumentVersion(
        id="v1",
        document_id="doc",
        file_hash=sha256(RAW.encode()).hexdigest(),
        parser_fingerprint="fixture/1",
        normalized_text=TEXT,
        normalized_text_hash=sha256(TEXT.encode()).hexdigest(),
        blocks=(
            DocumentBlock(
                block_id="a", kind="paragraph", range=TextRange(start=0, end=3)
            ),
            DocumentBlock(
                block_id="b", kind="paragraph", range=TextRange(start=4, end=6)
            ),
            DocumentBlock(
                block_id="c", kind="paragraph", range=TextRange(start=7, end=12)
            ),
        ),
    )


def test_version_preserves_source_and_normalized_block_coordinates(
    version: DocumentVersion,
):
    document = Document(
        id="doc", collection_id="demo", source_id="root", source_key="guide.md"
    )
    assert Document.model_validate_json(document.model_dump_json()) == document
    restored = DocumentVersion.model_validate_json(version.model_dump_json())
    assert restored == version
    assert restored.document_id == document.id
    assert restored.normalized_text == normalize("NFC", RAW.replace("\r\n", "\n"))
    assert [
        block.range.read(restored.normalized_text) for block in restored.blocks
    ] == [
        "中文🙂",
        "省略",
        "日本語é！",
    ]


@pytest.mark.parametrize(
    ("start", "end"), [(-1, 2), (4, 3), (2, 2), (0, 13), (True, 2)]
)
def test_bad_coordinates_cannot_be_read(start: int, end: int):
    with pytest.raises(ValueError):
        TextRange(start=start, end=end).read(TEXT)


@pytest.mark.parametrize("bad_text", [RAW, TEXT.replace("é", "e\u0301"), TEXT[:-1]])
def test_version_requires_normalized_text_and_in_bounds_blocks(
    version: DocumentVersion, bad_text: str
):
    data = version.model_dump()
    data.update(
        normalized_text=bad_text,
        normalized_text_hash=sha256(bad_text.encode()).hexdigest(),
    )
    with pytest.raises(ValueError):
        DocumentVersion.model_validate(data)


def test_version_rejects_text_with_stale_hash(version: DocumentVersion):
    with pytest.raises(ValueError):
        DocumentVersion.model_validate(
            {**version.model_dump(), "normalized_text": TEXT + "!"}
        )


@pytest.fixture
def chunk() -> Chunk:
    return Chunk(
        id="chunk1",
        chunk_set_id="set1",
        document_version_id="v1",
        source_ranges=(
            SourceRange(block_id="a", start=0, end=3),
            SourceRange(block_id="c", start=7, end=12),
        ),
        original_text="中文🙂日本語é！",
        retrieval_text="增强标题\n中文🙂日本語é！",
        metadata={"lang": "multi"},
    )


@pytest.fixture
def context() -> ContextItem:
    return ContextItem(
        evidence_id="v1:e1",
        collection_id="demo",
        document_version_id="v1",
        title="指南",
        chunk_ids=("chunk1",),
        source_ranges=(
            SourceRange(block_id="a", start=0, end=3),
            SourceRange(block_id="c", start=7, end=11),
        ),
        text="中文🙂日本語é",
        truncated=True,
    )


def test_query_keeps_route_scores_and_exact_visible_ranges(
    version: DocumentVersion, chunk: Chunk, context: ContextItem
):
    query = Query(text="查找", collection_id="demo", snapshot_id="s1")
    candidate = Candidate(
        chunk_id=chunk.id,
        route_ranks={"dense": 1, "bm25": 3},
        scores={"dense": 0.81, "bm25": 4.2},
        stage_rank=1,
        extensions={"ranker": {"boost": 0.2}},
    )
    result = QueryResult(
        trace_id="trace1",
        snapshot_id=query.snapshot_id,
        status="success",
        candidates=(candidate,),
        context=(context,),
        warnings=("budget",),
    )
    assert Query.model_validate_json(query.model_dump_json()) == query
    restored_chunk = Chunk.model_validate_json(chunk.model_dump_json())
    assert restored_chunk == chunk
    assert restored_chunk.verify_source(version) == ("中文🙂", "日本語é！")
    restored = QueryResult.model_validate_json(result.model_dump_json())
    assert restored == result
    assert restored.snapshot_id == "s1"
    assert restored.candidates[0].scores == {"dense": 0.81, "bm25": 4.2}
    item = restored.context[0]
    assert item.collection_id == query.collection_id
    assert item.chunk_ids == (restored.candidates[0].chunk_id,)
    assert item.verify_source(version) == ("中文🙂", "日本語é")
    assert item.text == "中文🙂日本語é"


@pytest.mark.parametrize(
    "changes",
    [
        {"document_version_id": "v2"},
        {
            "source_ranges": [{"block_id": "missing", "start": 0, "end": 3}],
            "text": "中文🙂",
        },
        {
            "source_ranges": [{"block_id": "a", "start": 0, "end": 5}],
            "text": "中文🙂\n省",
        },
        {
            "source_ranges": [{"block_id": "c", "start": 7, "end": 13}],
            "text": "日本語é！",
        },
        {"source_ranges": [], "text": ""},
        {"text": "中文🙂\n省略\n日本語é"},
        {"text": "增强标题\n中文🙂日本語é"},
        {"text": "中文🙂日本語é！"},
    ],
)
def test_citation_must_match_the_version_block_and_visible_text(
    version: DocumentVersion, context: ContextItem, changes: dict[str, object]
):
    with pytest.raises(ValueError):
        ContextItem.model_validate({**context.model_dump(), **changes}).verify_source(
            version
        )


def test_ambiguous_block_id_is_rejected(version: DocumentVersion):
    with pytest.raises(ValueError):
        DocumentVersion.model_validate(
            {**version.model_dump(), "blocks": version.blocks * 2}
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"document_version_id": "v2"},
        {"collection_id": "other"},
    ],
)
def test_one_evidence_id_cannot_cite_two_sources(
    context: ContextItem, changes: dict[str, str]
):
    with pytest.raises(ValueError, match="evidence_id refers to multiple sources"):
        QueryResult.model_validate(
            {
                "trace_id": "t1",
                "snapshot_id": "s1",
                "status": "success",
                "candidates": [],
                "context": [context.model_dump(), {**context.model_dump(), **changes}],
            }
        )
