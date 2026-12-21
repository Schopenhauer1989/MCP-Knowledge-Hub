from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..application.reranking import Score
from ..contracts.embedding import ModelUnavailable
from ..infrastructure.bge import Artifact

MODEL = "cross-encoder/ms-marco-MiniLM-L6-v2"
REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
TOKENIZER = Artifact(
    "tokenizer.json",
    711396,
    "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
)
WEIGHTS = Artifact(
    "onnx/model.onnx",
    91011230,
    "5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a",
)


@contextmanager
def load(root: str | None) -> Iterator[Score]:
    base = (
        Path(root).expanduser()
        if root
        else Path.home() / ".cache" / "mcp-knowledge-hub"
    )
    cache = base / MODEL / REVISION
    if not all(item.valid(cache / item.name) for item in (TOKENIZER, WEIGHTS)):
        raise ModelUnavailable

    import numpy as np
    from onnxruntime import InferenceSession
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(cache / TOKENIZER.name))
    tokenizer.enable_padding()
    tokenizer.enable_truncation(max_length=512)
    session = InferenceSession(
        str(cache / WEIGHTS.name), providers=["CPUExecutionProvider"]
    )

    def score(query: str, texts: tuple[str, ...]) -> list[float]:
        tokens = tokenizer.encode_batch([(query, text) for text in texts])
        inputs = {
            "input_ids": np.asarray([t.ids for t in tokens], dtype=np.int64),
            "attention_mask": np.asarray(
                [t.attention_mask for t in tokens], dtype=np.int64
            ),
            "token_type_ids": np.asarray([t.type_ids for t in tokens], dtype=np.int64),
        }
        logits = np.asarray(session.run(["logits"], inputs)[0])
        if logits.shape != (len(texts), 1):
            raise ValueError("Expected one logit per candidate")
        return logits[:, 0].tolist()

    yield score
