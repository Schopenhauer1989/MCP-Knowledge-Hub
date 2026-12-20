from hashlib import sha256
from pathlib import Path

import pytest

from mcp_knowledge_hub.contracts import SourceRange
from mcp_knowledge_hub.plugins.loaders import Loader


def test_revision_preserves_document_and_old_coordinates(tmp_path: Path):
    loader = Loader(collection_id="demo", source_root=tmp_path)
    file = tmp_path / "guide.txt"
    file.write_bytes(b"first")
    document, first = loader.load(file.name)
    assert loader.load(file.name) == (document, first)
    file.write_bytes(b"second")
    revised, second = loader.load(file.name)
    assert revised == document
    assert document.collection_id == "demo"
    assert document.source_key == "guide.txt"
    assert first.document_id == second.document_id == document.id
    assert first.id != second.id
    assert first.file_hash == sha256(b"first").hexdigest()
    assert second.file_hash == sha256(b"second").hexdigest()
    assert first.parser_fingerprint == second.parser_fingerprint == "txt/1"
    span = SourceRange(block_id=first.blocks[0].block_id, start=0, end=5)
    assert first.read_ranges((span,)) == ("first",)


def test_normalize_before_assigning_code_point_ranges(tmp_path: Path):
    raw = "  中文🙂\r\n日本語 Cafe\u0301!  \r\n".encode()
    expected = "  中文🙂\n日本語 Café!  \n"
    file = tmp_path / "guide.txt"
    file.write_bytes(raw)
    loader = Loader(collection_id="demo", source_root=tmp_path)
    _, version = loader.load(file.name)
    assert version.file_hash == sha256(raw).hexdigest()
    assert version.normalized_text == expected
    assert version.normalized_text_hash == sha256(expected.encode()).hexdigest()
    (block,) = version.blocks
    assert (block.range.start, block.range.end) == (0, 18)
    assert version.read_ranges(
        (
            SourceRange(block_id=block.block_id, start=2, end=5),
            SourceRange(block_id=block.block_id, start=10, end=18),
        )
    ) == ("中文🙂", "Café!  \n")
    file.write_bytes(expected.encode())
    _, rewritten = loader.load(file.name)
    assert rewritten.normalized_text_hash == version.normalized_text_hash
    assert rewritten.id != version.id


def test_txt_paragraphs_are_literal_and_ranges_cannot_cross_blocks(tmp_path: Path):
    (tmp_path / "notes.txt").write_bytes(b"# title\r\r  \r```\nend")
    _, version = Loader(collection_id="demo", source_root=tmp_path).load("notes.txt")
    first, second = version.blocks
    assert first.kind == second.kind == "paragraph"
    assert first.heading_path == second.heading_path == ()
    assert version.read_ranges(
        (
            SourceRange(block_id=first.block_id, start=0, end=7),
            SourceRange(block_id=second.block_id, start=12, end=19),
        )
    ) == ("# title", "```\nend")
    for invalid in (
        SourceRange(block_id="unknown", start=0, end=1),
        SourceRange(block_id=first.block_id, start=0, end=12),
        SourceRange(block_id=second.block_id, start=7, end=14),
    ):
        with pytest.raises(ValueError):
            version.read_ranges((invalid,))


def test_markdown_structure_and_source_coordinates(tmp_path: Path):
    raw = (
        "# 指南\r\n## Cafe\u0301\r\n中文🙂 日本語\r\n\r\n"
        "````md\r\n# code\r\n```\r\n````\r\n"
        "after\r\n### Deep\r\n## Next\r\n# End\r\n"
    )
    (tmp_path / "guide.md").write_bytes(raw.encode())
    _, version = Loader(collection_id="demo", source_root=tmp_path).load("guide.md")
    chapter = ("指南", "Café")
    assert [(b.kind, b.heading_path) for b in version.blocks] == [
        ("heading", ("指南",)),
        ("heading", chapter),
        ("paragraph", chapter),
        ("code", chapter),
        ("paragraph", chapter),
        ("heading", (*chapter, "Deep")),
        ("heading", ("指南", "Next")),
        ("heading", ("End",)),
    ]
    ranges = tuple(
        SourceRange(block_id=b.block_id, start=b.range.start, end=b.range.end)
        for b in version.blocks
    )
    assert version.read_ranges(ranges) == (
        "# 指南\n",
        "## Café\n",
        "中文🙂 日本語\n",
        "````md\n# code\n```\n````\n",
        "after\n",
        "### Deep\n",
        "## Next\n",
        "# End\n",
    )


@pytest.mark.parametrize("name", ["empty.txt", "empty.md"])
def test_empty_source_has_no_block_or_readable_range(tmp_path: Path, name: str):
    (tmp_path / name).touch()
    _, version = Loader(collection_id="demo", source_root=tmp_path).load(name)
    assert version.normalized_text == ""
    assert version.blocks == ()
    with pytest.raises(ValueError):
        version.read_ranges((SourceRange(block_id="0", start=0, end=1),))


def test_source_key_is_relative_to_its_own_root(tmp_path: Path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "guide.md").write_bytes(b"text")
    (tmp_path / "guide.md").write_bytes(b"text")
    loader = Loader(collection_id="demo", source_root=root)
    outer = Loader(collection_id="demo", source_root=tmp_path)
    a, first = loader.load("guide.md")
    b, second = outer.load("guide.md")
    c, third = outer.load("source/guide.md")
    assert a.source_id != b.source_id == c.source_id
    assert c.source_key == "source/guide.md"
    assert len({a.id, b.id, c.id}) == len({first.id, second.id, third.id}) == 3
    for invalid in ("../guide.md", root / "guide.md"):
        with pytest.raises(ValueError):
            loader.load(invalid)


def test_unsupported_source_cannot_be_versioned_as_plain_text(tmp_path: Path):
    (tmp_path / "page.html").write_bytes(b"<p>text</p>")
    with pytest.raises(ValueError, match="unsupported"):
        Loader(collection_id="demo", source_root=tmp_path).load("page.html")
