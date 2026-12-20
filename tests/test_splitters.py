from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, build_splitter, resolve_config
from mcp_knowledge_hub.core.splitting import TokenCounter
from mcp_knowledge_hub.plugins.loaders import Loader

PROFILE = Path(__file__).resolve().parents[1] / "examples/config/test.yaml"


class CodePoints:
    fingerprint = "code-points/1"
    max_input_tokens = 1024
    max_chars_per_token = 1

    def count(self, text: str, *, add_special_tokens: bool) -> int:
        return len(text) + (2 if add_special_tokens else 0)


def configured(
    provider: str,
    *,
    transform="metadata_enrichment",
    counter: TokenCounter | None = None,
    **options,
):
    config = resolve_config(
        PROFILE,
        environ={},
        cli={
            "ingestion": {
                "splitter": {"provider": provider, **options},
                "transform": transform,
            }
        },
    )
    return build_splitter(config, counter or CodePoints())


def load(root: Path, raw: str, name: str = "guide.md"):
    (root / name).write_bytes(raw.encode())
    return Loader(collection_id="demo", source_root=root).load(name)[1]


def test_both_strategies_bind_ac03_ranges_to_version_and_chunk_set(
    tmp_path: Path, ac03_markdown: str
):
    version = load(tmp_path, ac03_markdown)
    recursive = configured("recursive").split(version)
    structured = configured("structure_aware").split(version)
    assert recursive.id != structured.id
    assert recursive.splitter_fingerprint != structured.splitter_fingerprint
    for result in (recursive, structured):
        assert result.document_version_id == version.id
        assert len({chunk.id for chunk in result.chunks}) == len(result.chunks)
        parts = []
        for chunk in result.chunks:
            assert chunk.chunk_set_id == result.id
            parts.extend(chunk.verify_source(version))
        assert parts == [
            "# 指南\n",
            "## Café\n",
            "中文🙂 日本語\n",
            "````md\n# code\n```\n````\n",
            "after\n",
            "### Deep\n",
            "## Next\n",
            "# End\n",
        ]
        assert [c.metadata["heading_path"] for c in result.chunks] == [
            ("指南",),
            ("指南", "Café"),
            ("指南", "Café", "Deep"),
            ("指南", "Next"),
            ("End",),
        ]
    assert len(structured.chunks[1].source_ranges) == 4


@pytest.mark.parametrize("provider", ["recursive", "structure_aware"])
def test_title_enrichment_is_reproducible_and_only_changes_retrieval(
    tmp_path: Path, provider: str
):
    version = load(tmp_path, "# 指南\n## Café\n正文🙂")
    splitter = configured(provider)
    enriched = splitter.split(version)
    plain = configured(provider, transform="none").split(version)
    assert enriched == splitter.split(version)
    assert plain.id != enriched.id
    assert all(c.original_text == c.retrieval_text for c in plain.chunks)
    last = enriched.chunks[-1]
    assert last.retrieval_text.startswith("指南")
    assert "Café" in last.retrieval_text
    assert last.retrieval_text.endswith("正文🙂")
    assert last.verify_source(version) == ("## Café\n", "正文🙂")


@pytest.mark.parametrize("provider", ["recursive", "structure_aware"])
def test_default_token_window_covers_an_unbroken_block_with_overlap(
    tmp_path: Path, provider: str
):
    version = load(tmp_path, "語" * 20000, "long.txt")
    result = configured(provider).split(version)
    assert result.chunks[0].source_ranges[0].end == 510
    end = 0
    for chunk in result.chunks:
        (span,) = chunk.source_ranges
        assert span.start == max(0, end - 64)
        assert end < span.end
        assert len(chunk.retrieval_text) + 2 <= 512
        chunk.verify_source(version)
        end = span.end
    assert end == 20000


def test_recursive_keeps_paragraphs_then_sentences_before_falling_back_to_characters(
    tmp_path: Path,
):
    version = load(tmp_path, "前言。\n\n一句。再一句！尾巴很长很长很长", "guide.txt")
    chunks = configured("recursive", chunk_size=10, overlap=0).split(version).chunks
    assert [c.original_text for c in chunks] == [
        "前言。\n",
        "一句。再一句！",
        "尾巴很长很长很长",
    ]


class Weighted(CodePoints):
    fingerprint = "weighted/1"
    max_input_tokens = 10

    def count(self, text: str, *, add_special_tokens: bool) -> int:
        return super().count(text, add_special_tokens=add_special_tokens) + text.count(
            "🙂"
        )


@pytest.mark.parametrize("provider", ["recursive", "structure_aware"])
def test_near_limit_overlap_yields_new_body_under_model_limit(
    tmp_path: Path, provider: str
):
    version = load(tmp_path, "# 茶\n" + "🙂" * 100)
    result = configured(provider, counter=Weighted(), chunk_size=12, overlap=11).split(
        version
    )
    end = 0
    for chunk in result.chunks:
        chunk.verify_source(version)
        assert chunk.source_ranges[0].start <= end < chunk.source_ranges[-1].end
        end = chunk.source_ranges[-1].end
        if not chunk.original_text.startswith("#"):
            assert chunk.retrieval_text == "茶\n" + chunk.original_text
        assert Weighted().count(chunk.retrieval_text, add_special_tokens=True) <= 10
    assert end == 104


@pytest.mark.parametrize(
    "options",
    [
        {"overlap": -1},
        {"chunk_size": 3, "overlap": 3},
        {"chunk_size": 3, "overlap": 4},
        {"unit": "bytes"},
    ],
)
def test_reject_invalid_window_before_splitting(options: dict):
    with pytest.raises(ConfigError, match="ingestion.splitter"):
        configured("recursive", **options)


@pytest.mark.parametrize(
    "provider, transform",
    [
        ("unknown", "none"),
        ("recursive", "unknown"),
    ],
)
def test_unknown_strategy_or_enrichment_cannot_silently_change_results(
    provider: str, transform: str
):
    with pytest.raises(ConfigError, match="ingestion"):
        configured(provider, transform=transform)


@pytest.mark.parametrize("provider", ["recursive", "structure_aware"])
def test_title_and_special_tokens_cannot_consume_the_entire_budget(
    tmp_path: Path, provider: str
):
    version = load(tmp_path, "# Title\nsecret")
    splitter = configured(provider, chunk_size=8, overlap=7)
    with pytest.raises(ValueError, match="split.*body.*budget") as error:
        splitter.split(version)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    ("kind", "header", "body"),
    [
        ("code", "```py\n", "answer = 42\n" * 6 + "```\n"),
        ("table", "|A|B|\n", "|---|---|\n" + "|中|🙂|\n" * 8),
    ],
)
def test_oversized_structures_repeat_context_only_for_retrieval(
    tmp_path: Path, kind: str, header: str, body: str
):
    version = load(tmp_path, "# Guide\n" + header + body)
    result = configured("structure_aware", chunk_size=35, overlap=0).split(version)
    (heading, *pieces) = result.chunks
    assert heading.original_text == "# Guide\n"
    assert len(pieces) > 1
    assert "".join(c.original_text for c in pieces) == header + body
    for chunk in pieces:
        assert chunk.metadata["split_reason"] == f"{kind}_exceeds_token_budget"
        assert chunk.retrieval_text.startswith("Guide\n" + header)
        assert len(chunk.retrieval_text) + 2 <= 35
        chunk.verify_source(version)


@pytest.mark.parametrize("provider", ["recursive", "structure_aware"])
def test_keeps_whole_paragraph_overlap_when_next_paragraph_fits(
    tmp_path: Path, provider: str
):
    version = load(tmp_path, "abcd\n\nef\n\nghij\n", "guide.txt")
    chunks = configured(provider, chunk_size=10, overlap=3).split(version).chunks
    assert [c.verify_source(version) for c in chunks] == [
        ("abcd\n", "ef\n"),
        ("ef\n", "ghij\n"),
    ]


def test_structure_keeps_fitting_code_whole_and_stops_at_same_named_section(
    tmp_path: Path,
):
    code = "```\na=b\n```\n"
    version = load(tmp_path, "# A\nintro\n" + code + "# A\nnext")
    chunks = (
        configured("structure_aware", chunk_size=17, overlap=14).split(version).chunks
    )
    assert [c.original_text for c in chunks] == ["# A\nintro\n", code, "# A\nnext"]
    assert all("split_reason" not in c.metadata for c in chunks)
    assert chunks[1].retrieval_text == "A\n" + code


def test_overlapping_code_never_replays_the_opening_fence_as_body(tmp_path: Path):
    version = load(tmp_path, "```py\n" + "abc\n" * 8 + "```\n")
    chunks = (
        configured("structure_aware", chunk_size=19, overlap=16).split(version).chunks
    )
    assert all(c.source_ranges[0].start >= 6 for c in chunks[1:])
    assert all(c.retrieval_text.startswith("```py\n") for c in chunks)


@pytest.mark.parametrize("field", ["chunk_set_id", "document_version_id"])
def test_reject_mixed_chunk_set_when_restoring_configured_output(
    tmp_path: Path, field: str
):
    result = configured("recursive").split(load(tmp_path, "source"))
    payload = result.model_dump()
    payload["chunks"][0][field] = "other"
    with pytest.raises(ValueError, match="another set or version"):
        type(result).model_validate(payload)


@pytest.mark.parametrize(
    ("provider", "text", "expected"),
    [
        ("structure_aware", "```py\n" + "abc\n" * 8 + "```\n", "abc\n"),
        ("recursive", "What? Yes! " * 6, "What?"),
    ],
)
def test_overlap_leaves_room_for_whole_lines_or_sentences(
    tmp_path: Path, provider: str, text: str, expected: str
):
    version = load(tmp_path, text)
    result = configured(provider, chunk_size=19, overlap=16).split(version)
    assert all(c.original_text.endswith(("\n", "?", "!", "! ")) for c in result.chunks)
    assert any(expected in c.original_text for c in result.chunks)


def test_indented_code_with_literal_backticks_can_use_small_budget(tmp_path: Path):
    version = load(tmp_path, "    print('```1234567890')\n    print(2)\n")
    chunks = (
        configured("structure_aware", chunk_size=16, overlap=0).split(version).chunks
    )
    assert "".join(c.original_text for c in chunks) == version.normalized_text
    assert all(c.retrieval_text.startswith("code\n") for c in chunks[1:])


class EmojiPairs:
    fingerprint = "emoji-pairs/1"
    max_input_tokens = 1024

    def count(self, text: str, *, add_special_tokens: bool) -> int:
        tokens = text.replace("❤️", "x").replace("❤", "xx")
        return CodePoints().count(tokens, add_special_tokens=add_special_tokens)


class BoundedEmojiPairs(EmojiPairs):
    max_chars_per_token = 2


@pytest.mark.parametrize("provider", ["recursive", "structure_aware"])
@pytest.mark.parametrize("counter", [EmojiPairs(), BoundedEmojiPairs()])
def test_longer_prefix_can_fit_after_token_merge(
    tmp_path: Path, provider: str, counter: TokenCounter
):
    version = load(tmp_path, "❤️x")
    chunks = (
        configured(provider, counter=counter, chunk_size=3, overlap=0)
        .split(version)
        .chunks
    )
    assert [c.original_text for c in chunks] == ["❤️", "x"]


def test_reject_duplicate_chunk_id_in_restored_set(tmp_path: Path):
    result = configured("recursive").split(load(tmp_path, "# A\n# B"))
    payload = result.model_dump()
    first, second = payload["chunks"]
    second["id"] = first["id"]
    with pytest.raises(ValueError, match="duplicate chunk ID"):
        type(result).model_validate(payload)


class MeteredCodePoints(CodePoints):
    characters = 0

    def count(self, text: str, *, add_special_tokens: bool) -> int:
        self.characters += len(text)
        return super().count(text, add_special_tokens=add_special_tokens)


@pytest.mark.parametrize("provider", ["recursive", "structure_aware"])
def test_no_body_budget_has_linear_counting_cost(tmp_path: Path, provider: str):
    def work(size: int) -> int:
        version = load(tmp_path, "# Title\n" + "語" * size)
        meter = MeteredCodePoints()
        splitter = configured(provider, counter=meter, chunk_size=8, overlap=7)
        with pytest.raises(ValueError, match="split.*body.*budget"):
            splitter.split(version)
        return meter.characters

    small, large = work(2000), work(4000)
    assert 0 < large <= 2 * small
