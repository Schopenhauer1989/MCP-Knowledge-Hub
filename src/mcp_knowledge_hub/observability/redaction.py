import re
from hashlib import sha256

_CREDENTIAL = re.compile(
    r"authorization|bearer|api[-_ ]?key|secret|password|token|^sk[-_]|^gh[pousr]_",
    re.IGNORECASE,
)


def identifier(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value) and not _CREDENTIAL.search(value):
        return value
    return "redacted-" + sha256(value.encode("utf-8", "replace")).hexdigest()[:24]


def query_preview(text: str) -> str | None:
    if _CREDENTIAL.search(text) or re.search(
        r"[^\w ，。！？、？]|[a-zA-Z0-9_]{12}", text
    ):
        return None
    return text
