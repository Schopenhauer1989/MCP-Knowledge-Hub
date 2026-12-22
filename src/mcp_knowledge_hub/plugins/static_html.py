import re
from html.parser import HTMLParser

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = HEADINGS | set(
    "address article aside blockquote dd div dl dt fieldset figcaption figure footer "
    "form header hr li main nav ol p pre section table tr ul".split()
)
_IGNORE = {"script", "style", "title", "template", "iframe", "noscript"}


class StaticHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks: list[tuple[str, str]] = []
        self._ignored: list[str] = []
        self._tag = ""
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _IGNORE:
            self._ignored.append(tag)
        elif not self._ignored:
            if tag in _BLOCKS:
                self._flush()
                self._tag = tag
            elif tag == "br":
                self._parts.append("\n")
            elif tag in {"td", "th"}:
                self._parts.append(" ")

    def handle_endtag(self, tag):
        if self._ignored:
            if self._ignored[-1] == tag:
                self._ignored.pop()
        elif tag in _BLOCKS:
            self._flush()

    def handle_data(self, data):
        if not self._ignored:
            self._parts.append(
                data if self._tag == "pre" else re.sub(r"[ \t\r\n\f]+", " ", data)
            )

    def close(self):
        super().close()
        self._flush()

    def _flush(self):
        body = "".join(self._parts)
        if self._tag != "pre":
            body = re.sub(r" +", " ", body).strip(" ")
        if body.strip():
            self.blocks.append((self._tag, body))
        self._parts.clear()
        self._tag = ""
