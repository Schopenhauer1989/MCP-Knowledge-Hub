import json
from collections.abc import Iterator
from hashlib import sha256
from io import StringIO
from pathlib import Path
from unicodedata import normalize

import markdown_it

from mcp_knowledge_hub.contracts import (
    Document,
    DocumentBlock,
    DocumentVersion,
    TextRange,
)


def _identity(*parts: str) -> str:
    return sha256(json.dumps(parts).encode()).hexdigest()


def _paragraphs(text: str) -> Iterator[DocumentBlock]:
    start = None
    offset = 0
    for line in StringIO(text):
        if line.strip():
            if start is None:
                start = offset
        elif start is not None:
            yield DocumentBlock(
                block_id=str(start),
                kind="paragraph",
                range=TextRange(start=start, end=offset),
            )
            start = None
        offset += len(line)
    if start is not None:
        yield DocumentBlock(
            block_id=str(start),
            kind="paragraph",
            range=TextRange(start=start, end=offset),
        )


def _markdown(text: str) -> Iterator[DocumentBlock]:
    offsets = [0]
    for line in StringIO(text):
        offsets.append(offsets[-1] + len(line))
    headings: list[tuple[int, str]] = []
    tokens = (
        markdown_it.MarkdownIt("commonmark")
        .disable(["inline", "reference"])
        .parse(text)
    )
    for index, token in enumerate(tokens):
        if token.level != 0 or token.map is None:
            continue
        first, after = token.map
        kind = "paragraph"
        if token.type == "heading_open":
            level = int(token.tag[1:])
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, tokens[index + 1].content))
            kind = "heading"
        elif token.type in {"fence", "code_block"}:
            kind = "code"
        yield DocumentBlock(
            block_id=str(offsets[first]),
            kind=kind,
            range=TextRange(start=offsets[first], end=offsets[after]),
            heading_path=tuple(title for _, title in headings),
        )


class Loader:
    def __init__(self, *, collection_id: str, source_root: Path):
        self.collection_id = collection_id
        self.root = source_root.resolve(strict=True)

    def load(self, source: str | Path) -> tuple[Document, DocumentVersion]:
        relative = Path(source)
        if relative.anchor or ".." in relative.parts:
            raise ValueError("expected a relative path within the source root")
        path = (self.root / relative).resolve(strict=True)
        if not path.is_relative_to(self.root):
            raise ValueError("file outside source root")
        key = relative.as_posix()
        suffix = relative.suffix.lower()
        if suffix in {".md", ".markdown"}:
            parser = f"markdown/1+markdown-it-py/{markdown_it.__version__}"
            parse = _markdown
        elif suffix == ".txt":
            parser = "txt/1"
            parse = _paragraphs
        else:
            raise ValueError("unsupported document format")
        raw = path.read_bytes()
        source_id = _identity(str(self.root))
        document = Document(
            id=_identity(self.collection_id, source_id, key),
            collection_id=self.collection_id,
            source_id=source_id,
            source_key=key,
        )
        text = normalize(
            "NFC", raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        )
        file_hash = sha256(raw).hexdigest()
        version = DocumentVersion(
            id=_identity(document.id, file_hash, parser),
            document_id=document.id,
            file_hash=file_hash,
            parser_fingerprint=parser,
            normalized_text=text,
            normalized_text_hash=sha256(text.encode()).hexdigest(),
            blocks=tuple(parse(text)),
        )
        return document, version
