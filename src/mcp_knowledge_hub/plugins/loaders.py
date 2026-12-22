import json
import unicodedata
from collections.abc import Iterator
from hashlib import file_digest, sha256
from io import StringIO
from itertools import groupby
from pathlib import Path
from unicodedata import normalize

import markdown_it
from markdown_it.tree import SyntaxTreeNode

from mcp_knowledge_hub.contracts import (
    Document,
    DocumentBlock,
    DocumentVersion,
    TextRange,
)
from mcp_knowledge_hub.contracts.execution import SkipReason


def _identity(*parts: str) -> str:
    return sha256(json.dumps(parts).encode()).hexdigest()


def _paragraphs(text: str) -> Iterator[DocumentBlock]:
    offset = 0
    for blank, lines in groupby(StringIO(text), str.isspace):
        start = offset
        offset += sum(map(len, lines))
        if not blank:
            yield DocumentBlock(
                block_id=str(start),
                kind="paragraph",
                range=TextRange(start=start, end=offset),
            )


def _markdown(text: str) -> Iterator[DocumentBlock]:
    offsets = [0]
    for line in StringIO(text):
        offsets.append(offsets[-1] + len(line))
    tokens = (
        markdown_it.MarkdownIt("commonmark", {"inline_definitions": True})
        .enable("table")
        .disable("inline")
        .parse(text)
    )
    yield from _markdown_blocks(SyntaxTreeNode(tokens), offsets, [])


def _markdown_blocks(
    parent: SyntaxTreeNode, offsets: list[int], headings: list[tuple[int, str]]
) -> Iterator[DocumentBlock]:
    for node in parent.children:
        if node.type in {"blockquote", "bullet_list", "ordered_list", "list_item"}:
            yield from _markdown_blocks(node, offsets, headings.copy())
            continue
        if node.map is None:
            continue
        first, after = node.map
        kind = "paragraph"
        if node.type == "heading":
            level = int(node.tag[1:])
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, node[0].content))
            kind = "heading"
        elif node.type in {"fence", "code_block"}:
            kind = "code"
        elif node.type == "table":
            kind = "table"
        yield DocumentBlock(
            block_id=str(offsets[first]),
            kind=kind,
            range=TextRange(start=offsets[first], end=offsets[after]),
            heading_path=tuple(title for _, title in headings),
            code_fence=node.markup + node.info if node.type == "fence" else None,
        )


def _scan_error(error: OSError) -> None:
    raise error


MARKDOWN = {".md", ".markdown"}
SUPPORTED = MARKDOWN | {".txt"}


class Loader:
    def __init__(self, *, collection_id: str, source_root: Path):
        self.collection_id = collection_id
        self.root = source_root.resolve(strict=True)

    def discover(self) -> Iterator[tuple[Path, SkipReason | None]]:
        for directory, subdirs, files in self.root.walk(on_error=_scan_error):
            subdirs.sort()
            for name in sorted(files):
                path = directory / name
                reason: SkipReason | None = None
                if path.is_symlink():
                    reason = "symlink"
                elif path.suffix.lower() not in SUPPORTED:
                    reason = "unsupported_format"
                elif not path.is_file():
                    reason = "not_file"
                yield path.relative_to(self.root), reason

    def identify(self, source: Path) -> Document:
        source_id = _identity(str(self.root))
        return Document(
            id=_identity(self.collection_id, source_id, source.as_posix()),
            collection_id=self.collection_id,
            source_id=source_id,
            source_key=source.as_posix(),
        )

    def _input(self, source: str | Path):
        relative = Path(source)
        if relative.anchor or ".." in relative.parts:
            raise ValueError("expected a relative path within the source root")
        path = (self.root / relative).resolve(strict=True)
        if not path.is_relative_to(self.root):
            raise ValueError("file outside source root")
        suffix = relative.suffix.lower()
        if suffix in MARKDOWN:
            parser_fingerprint = f"markdown/3+markdown-it-py/{markdown_it.__version__}"
            parse_blocks = _markdown
        elif suffix == ".txt":
            parser_fingerprint = "txt/1"
            parse_blocks = _paragraphs
        else:
            raise ValueError("unsupported document format")
        parser_fingerprint += f"+ucd/{unicodedata.unidata_version}"
        return self.identify(relative), path, parser_fingerprint, parse_blocks

    def version_id(self, source: Path) -> str:
        document, path, fingerprint, _ = self._input(source)
        with path.open("rb") as stream:
            return _identity(
                document.id, file_digest(stream, "sha256").hexdigest(), fingerprint
            )

    def load(self, source: str | Path) -> tuple[Document, DocumentVersion]:
        document, path, parser_fingerprint, parse_blocks = self._input(source)
        raw = path.read_bytes()
        text = normalize(
            "NFC", raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        )
        file_hash = sha256(raw).hexdigest()
        version = DocumentVersion(
            id=_identity(document.id, file_hash, parser_fingerprint),
            document_id=document.id,
            file_hash=file_hash,
            parser_fingerprint=parser_fingerprint,
            normalized_text=text,
            normalized_text_hash=sha256(text.encode()).hexdigest(),
            blocks=tuple(parse_blocks(text)),
        )
        return document, version
