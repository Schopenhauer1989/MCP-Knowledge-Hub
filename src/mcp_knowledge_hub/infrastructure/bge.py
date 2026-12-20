import urllib.request
from dataclasses import dataclass
from hashlib import file_digest
from http.client import HTTPException
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile

MODEL = "Xenova/bge-small-zh-v1.5"
REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"


@dataclass(frozen=True)
class Artifact:
    name: str
    size: int
    sha256: str

    def valid(self, path: Path) -> bool:
        try:
            if not path.is_file() or path.stat().st_size != self.size:
                return False
            with path.open("rb") as stream:
                return file_digest(stream, "sha256").hexdigest() == self.sha256
        except OSError:
            return False


TOKENIZER = Artifact(
    "tokenizer.json",
    439_125,
    "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
)
WEIGHTS = Artifact(
    "onnx/model.onnx",
    94_851_877,
    "69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a",
)
FILES = (TOKENIZER, WEIGHTS)


def cache_path(root: Path | None = None) -> Path:
    base = root or Path.home() / ".cache" / "mcp-knowledge-hub"
    return base.expanduser().absolute() / MODEL / REVISION


def required(cache: Path) -> list[Artifact]:
    return [item for item in FILES if not item.valid(cache / item.name)]


def unavailable(items: list[Artifact]) -> str:
    names = ", ".join(item.name for item in items)
    return (
        f"Missing or invalid: {names}. Run knowledge-hub prepare-model --download "
        "on a connected machine. On the offline machine run knowledge-hub prepare-model "
        "(add --cache-dir with the configured cache root if set), then copy the full "
        "revision directory to the displayed cache."
    )


def download(cache: Path, item: Artifact) -> None:
    target = cache / item.name
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{item.name}"
    with NamedTemporaryFile(dir=target.parent, delete_on_close=False) as temp:
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                copyfileobj(response, temp)
        except HTTPException:
            raise OSError("incomplete download") from None
        temp.close()
        path = Path(temp.name)
        if not item.valid(path):
            raise OSError("invalid model file")
        path.replace(target)
