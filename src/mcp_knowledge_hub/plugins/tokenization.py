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


def _revision(name: str, dictionary: Path) -> str:
    with dictionary.open("rb") as source:
        return f"{version(name)}:{file_digest(source, 'sha256').hexdigest()}"


def load_tokenizer(name: str) -> MixedTokenizer:
    try:
        if name == "jieba":
            jieba = import_module("jieba")
            path = Path(str(files(jieba) / "dict.txt"))
            engine = jieba.Tokenizer(str(path))
            with TemporaryDirectory() as cache:
                engine.tmp_dir = cache
                engine.initialize()
            return MixedTokenizer(
                name,
                name,
                _revision(name, path),
                lambda run: engine.cut(run, HMM=False),
            )
        if name == "sudachipy":
            sudachi = import_module("sudachipy")
            core = import_module("sudachidict_core")
            path = Path(str(files(core) / "resources" / "system.dic"))
            tokenizer = sudachi.Dictionary(dict=str(path)).tokenizer()
            return MixedTokenizer(
                name,
                name,
                _revision(name, path),
                lambda run: (item.surface() for item in tokenizer.tokenize(run)),
            )
    except (ModuleNotFoundError, FileNotFoundError):
        logging.getLogger(__name__).warning("%s unavailable, using cjk_mixed", name)
    return MixedTokenizer(name)
