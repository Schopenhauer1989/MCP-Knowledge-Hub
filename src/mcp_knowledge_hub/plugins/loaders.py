import json
import platform
import unicodedata
from collections.abc import Callable, Iterator
from hashlib import file_digest, sha256
from io import BytesIO, StringIO
from itertools import groupby
from pathlib import Path

import markdown_it
import pypdf
from markdown_it.tree import SyntaxTreeNode

from mcp_knowledge_hub.contracts import (
    Document,
    DocumentBlock,
    DocumentVersion,
    TextRange,
)
from mcp_knowledge_hub.contracts.documents import NoTextLayer
from mcp_knowledge_hub.contracts.execution import SkipReason

from .static_html import HEADINGS, StaticHTML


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


def _markdown(raw: bytes) -> tuple[str, tuple[DocumentBlock, ...]]:
    text = _normalize(raw.decode("utf-8"))
    offsets = [0]
    for line in StringIO(text):
        offsets.append(offsets[-1] + len(line))
    tokens = (
        markdown_it.MarkdownIt("commonmark", {"inline_definitions": True})
        .enable("table")
        .disable("inline")
        .parse(text)
    )
    return text, tuple(_markdown_blocks(SyntaxTreeNode(tokens), offsets, []))


def _heading(headings: list[tuple[int, str]], level: int, title: str) -> None:
    while headings and headings[-1][0] >= level:
        headings.pop()
    headings.append((level, title))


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
            _heading(headings, int(node.tag[1:]), node[0].content)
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


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def _pdf(raw: bytes) -> tuple[str, tuple[DocumentBlock, ...]]:
    if not raw.startswith(b"%PDF-"):
        raise ValueError("Missing PDF header")
    reader = pypdf.PdfReader(BytesIO(raw))
    pages = []
    blocks = []
    start = 0
    for number, page in enumerate(reader.pages, 1):
        text = _normalize(page.extract_text())
        pages.append(text)
        end = start + len(text)
        if text.strip():
            blocks.append(
                DocumentBlock(
                    block_id=str(start),
                    kind="paragraph",
                    range=TextRange(start=start, end=end),
                    page=number,
                )
            )
        start = end + 1
    if not blocks:
        raise NoTextLayer
    return "\n".join(pages), tuple(blocks)


def _text(raw: bytes) -> tuple[str, tuple[DocumentBlock, ...]]:
    text = _normalize(raw.decode("utf-8"))
    return text, tuple(_paragraphs(text))


def _html(raw: bytes) -> tuple[str, tuple[DocumentBlock, ...]]:
    parser = StaticHTML()
    parser.feed(raw.decode("utf-8-sig"))
    parser.close()
    parts = []
    blocks = []
    headings = []
    start = 0
    for tag, body in parser.blocks:
        text = _normalize(body)
        kind = "code" if tag == "pre" else "paragraph"
        if tag in HEADINGS:
            _heading(headings, int(tag[1:]), text)
            kind = "heading"
        parts.append(text + "\n")
        end = start + len(text) + 1
        blocks.append(
            DocumentBlock(
                block_id=str(start),
                kind=kind,
                range=TextRange(start=start, end=end),
                heading_path=tuple(title for _, title in headings),
            )
        )
        start = end
    return "".join(parts), tuple(blocks)


HTML = (f"html/1+html.parser/{platform.python_version()}", _html)
MARKDOWN = (f"markdown/3+markdown-it-py/{markdown_it.__version__}", _markdown)
PARSERS = {
    ".html": HTML,
    ".htm": HTML,
    ".md": MARKDOWN,
    ".markdown": MARKDOWN,
    ".txt": ("txt/1", _text),
    ".pdf": (f"pdf/1+pypdf/{pypdf.__version__}", _pdf),
}


class Loader:
    def __init__(
        self,
        *,
        collection_id: str,
        source_root: Path,
        source_identity: Path | None = None,
        revocation_count: Callable[[str], int] | None = None,
    ):
        self.revocation_count = revocation_count
        self.collection_id = collection_id
        self.root = source_root.resolve(strict=True)
        self.source_id = _identity(str(source_identity or self.root))

    def discover(self) -> Iterator[tuple[Path, SkipReason | None]]:
        for directory, subdirs, files in self.root.walk(on_error=_scan_error):
            subdirs.sort()
            for name in sorted(files):
                path = directory / name
                reason: SkipReason | None = None
                if path.is_symlink():
                    reason = "symlink"
                elif path.suffix.lower() not in PARSERS:
                    reason = "unsupported_format"
                elif not path.is_file():
                    reason = "not_file"
                yield path.relative_to(self.root), reason

    def identify(self, source: Path) -> Document:
        return Document(
            id=_identity(self.collection_id, self.source_id, source.as_posix()),
            collection_id=self.collection_id,
            source_id=self.source_id,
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
        if suffix not in PARSERS:
            raise ValueError("unsupported document format")
        parser_fingerprint, parse = PARSERS[suffix]
        parser_fingerprint += f"+ucd/{unicodedata.unidata_version}"
        return self.identify(relative), path, parser_fingerprint, parse

    def _version(self, document: Document, file_hash: str, fingerprint: str) -> str:
        parts = (document.id, file_hash, fingerprint)
        if self.revocation_count and (count := self.revocation_count(document.id)):
            return _identity(*parts, str(count))
        return _identity(*parts)

    def version_id(self, source: Path) -> str:
        document, path, fingerprint, _ = self._input(source)
        with path.open("rb") as stream:
            return self._version(
                document, file_digest(stream, "sha256").hexdigest(), fingerprint
            )

    def load(self, source: str | Path) -> tuple[Document, DocumentVersion]:
        document, _, parse = self.read(source)
        return document, parse()

    def read(
        self, source: str | Path
    ) -> tuple[Document, str, Callable[[], DocumentVersion]]:
        document, path, parser_fingerprint, parse = self._input(source)
        raw = path.read_bytes()
        file_hash = sha256(raw).hexdigest()
        version_id = self._version(document, file_hash, parser_fingerprint)

        def parse_version() -> DocumentVersion:
            text, blocks = parse(raw)
            return DocumentVersion(
                id=version_id,
                document_id=document.id,
                file_hash=file_hash,
                parser_fingerprint=parser_fingerprint,
                normalized_text=text,
                normalized_text_hash=sha256(text.encode()).hexdigest(),
                blocks=blocks,
            )

        return document, version_id, parse_version
