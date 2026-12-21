import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from hashlib import file_digest, sha256
from importlib import import_module
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize

_RUNS = re.compile(
    r"([ぁ-ゖァ-ヺー々〆〇㐀-䶿一-鿿豈-﫿\U00020000-\U0002FA1F\U00030000-\U000323AF]+)"
    r"|[a-zA-Z0-9_]+(?:\+\+|#)?"
)


def _bigrams(run: str) -> Iterable[str]:
    return (run[i : i + 2] for i in range(max(1, len(run) - 1)))


@dataclass(frozen=True)
class MixedTokenizer:
    requested: str
    effective: str = "cjk_mixed"
    revision: str = "1"
    segment: Callable[[str], Iterable[str]] = _bigrams

    @property
    def fingerprint(self) -> str:
        identity = f"mixed-v1:{self.requested}:{self.effective}:{self.revision}"
        return sha256(identity.encode()).hexdigest()

    def tokenize(self, text: str) -> tuple[str, ...]:
        terms: list[str] = []
        for match in _RUNS.finditer(normalize("NFKC", text)):
            if run := match[1]:
                terms.extend(self.segment(run))
            else:
                terms.append(match[0].casefold())
        return tuple(terms)


class TokenizerUnavailable(ValueError):
    pass


def _jieba() -> tuple[Path, Callable[[str], Iterable[str]]]:
    jieba = import_module("jieba")
    path = Path(str(files(jieba) / "dict.txt"))
    engine = jieba.Tokenizer(str(path))
    with TemporaryDirectory() as cache:
        engine.tmp_dir = cache
        engine.initialize()
    return path, lambda run: engine.cut(run, HMM=False)


def _sudachipy() -> tuple[Path, Callable[[str], Iterable[str]]]:
    sudachi = import_module("sudachipy")
    core = import_module("sudachidict_core")
    path = Path(str(files(core) / "resources" / "system.dic"))
    tokenizer = sudachi.Dictionary(dict=str(path)).tokenizer()
    return path, lambda run: (item.surface() for item in tokenizer.tokenize(run))


def load_tokenizer(name: str, *, fallback: str | None) -> MixedTokenizer:
    if name == "cjk_mixed":
        return MixedTokenizer(name)
    loader = {"jieba": _jieba, "sudachipy": _sudachipy}.get(name)
    if loader is None:
        raise TokenizerUnavailable("unsupported BM25 tokenizer")
    try:
        dictionary, segment = loader()
    except ModuleNotFoundError as exc:
        if exc.name not in (name, "sudachidict_core"):
            raise
        if fallback != "cjk_mixed":
            raise TokenizerUnavailable(
                f"missing optional dependency {exc.name}"
            ) from None
        logging.getLogger(__name__).warning("%s unavailable, using cjk_mixed", exc.name)
        return MixedTokenizer(name)
    with dictionary.open("rb") as source:
        revision = f"{version(name)}:{file_digest(source, 'sha256').hexdigest()}"
    return MixedTokenizer(name, name, revision, segment)
