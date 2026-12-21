import urllib.request
from dataclasses import dataclass
from hashlib import file_digest
from http.client import HTTPException
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile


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


@dataclass(frozen=True)
class ModelFiles:
    key: str
    name: str
    revision: str
    tokenizer: Artifact
    weights: Artifact

    @property
    def files(self) -> tuple[Artifact, Artifact]:
        return self.tokenizer, self.weights

    def cache_path(self, root: Path | None = None) -> Path:
        base = root or Path.home() / ".cache" / "mcp-knowledge-hub"
        return base.expanduser().absolute() / self.name / self.revision

    def required(self, cache: Path) -> list[Artifact]:
        return [item for item in self.files if not item.valid(cache / item.name)]

    def unavailable(self, items: list[Artifact]) -> str:
        names = ", ".join(item.name for item in items)
        command = "knowledge-hub prepare-model"
        if self.key != "bge":
            command += f" --model {self.key}"
        return (
            f"Missing or invalid: {names}. Run {command} --download "
            "on a connected machine. On the offline machine run "
            f"{command} (add --cache-dir with the configured cache root if set), "
            "then copy the full revision directory to the displayed cache."
        )

    def download(self, cache: Path, item: Artifact) -> None:
        target = cache / item.name
        target.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/{self.name}/resolve/{self.revision}/{item.name}"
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


BGE_FILES = ModelFiles(
    key="bge",
    name="Xenova/bge-small-zh-v1.5",
    revision="75c43b069aac4d136ba6bc1122f995fedcfd2781",
    tokenizer=Artifact(
        "tokenizer.json",
        439_125,
        "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    ),
    weights=Artifact(
        "onnx/model.onnx",
        94_851_877,
        "69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a",
    ),
)


CROSS_ENCODER = ModelFiles(
    key="cross-encoder",
    name="cross-encoder/ms-marco-MiniLM-L6-v2",
    revision="233902d25c440f23af6f7d6e94d2946bac0bee0a",
    tokenizer=Artifact(
        "tokenizer.json",
        711396,
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
    weights=Artifact(
        "onnx/model.onnx",
        91011230,
        "5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a",
    ),
)

MODELS = {model.key: model for model in (BGE_FILES, CROSS_ENCODER)}
