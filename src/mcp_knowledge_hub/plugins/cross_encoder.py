from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..application.reranking import Score
from ..contracts.embedding import ModelUnavailable
from ..infrastructure.model_files import CROSS_ENCODER


@contextmanager
def load(cache: Path) -> Iterator[Score]:
    if CROSS_ENCODER.required(cache):
        raise ModelUnavailable

    import numpy as np
    from onnxruntime import InferenceSession
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(cache / CROSS_ENCODER.tokenizer.name))
    tokenizer.enable_padding()
    tokenizer.enable_truncation(max_length=512)
    session = InferenceSession(
        str(cache / CROSS_ENCODER.weights.name), providers=["CPUExecutionProvider"]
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
