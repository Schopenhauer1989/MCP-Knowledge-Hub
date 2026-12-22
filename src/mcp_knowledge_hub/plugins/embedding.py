import math
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from ..contracts import (
    ContractError,
    EmbeddingSpace,
    EmbeddingVector,
    ExecutionContext,
    Resources,
)
from ..contracts.embedding import ModelUnavailable
from ..infrastructure.model_files import BGE_FILES

if TYPE_CHECKING:
    from onnxruntime import InferenceSession
    from tokenizers import Tokenizer

type Batch = tuple[str, ...]
type Encode = Callable[[Batch, int], list[list[float]]]


class _InvalidOutput(Exception):
    pass


class _TooLong(Exception):
    pass


FIXED = EmbeddingSpace(
    provider="fake",
    model="fixed-vector",
    revision="fixture-v1",
    preprocessing="utf8-sha256",
    dimension=32,
)
BGE = EmbeddingSpace(
    provider="local",
    model=BGE_FILES.name,
    revision=BGE_FILES.revision,
    preprocessing="tokenizer.json+specials/cls/no-prefix",
    dimension=512,
)


@contextmanager
def load_fixed() -> Iterator[Encode]:
    def encode(batch: Batch, limit: int) -> list[list[float]]:
        if any(len(text) > limit for text in batch):
            raise _TooLong
        return [
            [byte - 127.5 for byte in sha256(text.encode()).digest()] for text in batch
        ]

    yield encode


@contextmanager
def load_bge(cache: Path) -> Iterator[Encode]:
    if missing := BGE_FILES.required(cache):
        raise ModelUnavailable(BGE_FILES.unavailable(missing))

    from onnxruntime import InferenceSession
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(cache / BGE_FILES.tokenizer.name))
    session = InferenceSession(
        str(cache / BGE_FILES.weights.name), providers=["CPUExecutionProvider"]
    )

    yield bge_encoder(tokenizer, session)


def bge_encoder(tokenizer: "Tokenizer", session: "InferenceSession") -> Encode:
    import numpy as np

    tokenizer.enable_padding()

    def encode(batch: Batch, limit: int) -> list[list[float]]:
        tokens = tokenizer.encode_batch(list(batch))
        if len(tokens[0]) > limit:
            raise _TooLong
        inputs = {
            "input_ids": np.asarray([t.ids for t in tokens], dtype=np.int64),
            "attention_mask": np.asarray(
                [t.attention_mask for t in tokens], dtype=np.int64
            ),
            "token_type_ids": np.asarray([t.type_ids for t in tokens], dtype=np.int64),
        }
        hidden = np.asarray(session.run(["last_hidden_state"], inputs)[0])
        if hidden.ndim != 3 or hidden.shape[:2] != inputs["input_ids"].shape:
            raise _InvalidOutput
        return hidden[:, 0, :].tolist()

    return encode


@dataclass(frozen=True)
class Embedding:
    space: EmbeddingSpace
    batch_size: int
    resources: Resources
    load: Callable[[], AbstractContextManager[Encode]]

    max_input_tokens: int = 512
    tokenizer_path: Path | None = None

    def embed_documents(
        self,
        texts: Sequence[str],
        context: ExecutionContext,
        *,
        expected_space: EmbeddingSpace | None = None,
    ) -> tuple[EmbeddingVector, ...] | ContractError:
        return self._encode(texts, context, "embed_documents", expected_space)

    def embed_query(
        self,
        text: str,
        context: ExecutionContext,
        *,
        expected_space: EmbeddingSpace | None = None,
    ) -> EmbeddingVector | ContractError:
        result = self._encode((text,), context, "embed_query", expected_space)
        return result if isinstance(result, ContractError) else result[0]

    def _encode(
        self,
        texts: Sequence[str],
        context: ExecutionContext,
        stage: str,
        expected_space: EmbeddingSpace | None,
    ) -> tuple[EmbeddingVector, ...] | ContractError:
        def fail(code: str, message: str, *, retryable: bool = False) -> ContractError:
            return ContractError(
                code=code,
                stage=stage,
                trace_id=context.trace_id,
                retryable=retryable,
                safe_message=message,
            )

        def cancelled() -> ContractError:
            return fail("CANCELLED", "Execution cancelled")

        if expected_space is not None:
            if error := self.space.check_index(expected_space, stage, context.trace_id):
                return error
        if context.cancellation.is_set():
            return cancelled()
        if (
            not isinstance(texts, Sequence)
            or isinstance(texts, (str, bytes))
            or any(not isinstance(text, str) for text in texts)
        ):
            return fail("INVALID_INPUT", "Expected a sequence of text strings")
        if not texts:
            return ()
        vectors = []
        try:
            with self.resources.use(
                self.load,
                model=self.space.model,
                version=self.space.revision,
                device="cpu",
            ) as encode:
                for batch in batched(texts, self.batch_size, strict=False):
                    if context.cancellation.is_set():
                        return cancelled()
                    for row in encode(batch, self.max_input_tokens):
                        if len(row) != self.space.dimension:
                            return fail(
                                "DIMENSION_MISMATCH",
                                "Output differs from declared dimension",
                            )
                        norm = math.hypot(*row)
                        if not norm or not math.isfinite(norm):
                            raise _InvalidOutput
                        vectors.append(
                            EmbeddingVector(
                                space=self.space, values=tuple(v / norm for v in row)
                            )
                        )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                return fail("RATE_LIMITED", "Embedding rate limited", retryable=True)
            if exc.response.is_server_error:
                return fail(
                    "SERVICE_UNAVAILABLE",
                    "Embedding service unavailable",
                    retryable=True,
                )
            return fail("REQUEST_REJECTED", "Embedding request rejected")
        except httpx.TimeoutException:
            return fail("TIMEOUT", "Embedding timed out", retryable=True)
        except httpx.HTTPError:
            return fail(
                "CONNECTION_FAILED", "Embedding connection failed", retryable=True
            )
        except _InvalidOutput:
            return fail("INVALID_OUTPUT", "Invalid embedding shape or vector norm")
        except _TooLong:
            return fail(
                "INPUT_TOO_LONG", f"Input exceeds {self.max_input_tokens} tokens"
            )
        except ModelUnavailable as exc:
            return fail("MODEL_UNAVAILABLE", str(exc))
        except Exception:
            return fail("MODEL_UNAVAILABLE", "Cannot load or run embedding model")
        if context.cancellation.is_set():
            return cancelled()
        return tuple(vectors)

    @property
    def fingerprint(self) -> str:
        return BGE_FILES.tokenizer.sha256 if self.tokenizer_path else "codepoints/1"

    @cached_property
    def tokenizer(self) -> "Tokenizer | None":
        if self.tokenizer_path is None:
            return None
        from tokenizers import Tokenizer

        if not BGE_FILES.tokenizer.valid(self.tokenizer_path):
            raise ModelUnavailable(BGE_FILES.unavailable([BGE_FILES.tokenizer]))
        tokenizer = Tokenizer.from_file(str(self.tokenizer_path))
        tokenizer.no_truncation()
        tokenizer.no_padding()
        return tokenizer

    def count(self, text: str, *, add_special_tokens: bool) -> int:
        if self.tokenizer is None:
            return len(text)
        return len(self.tokenizer.encode(text, add_special_tokens=add_special_tokens))

    def fit_prefix(self, text: str, max_tokens: int) -> tuple[int, int]:
        if self.tokenizer is None:
            length = min(max_tokens, len(text))
            return length, length
        encoded = self.tokenizer.encode(text, add_special_tokens=False)
        if len(encoded) <= max_tokens:
            return len(text), len(encoded)
        for _, end in reversed(encoded.offsets[:max_tokens]):
            cost = self.count(text[:end], add_special_tokens=False)
            if cost <= max_tokens:
                return end, cost
        return 0, 0


class _Row(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    index: int
    embedding: list[float]


class _Response(BaseModel):
    model: str
    data: list[_Row]
    error: None = None


def remote_embedding(
    model: str,
    revision: str,
    dimension: int,
    endpoint: str,
    key: str,
    resources: Resources,
    transport: httpx.BaseTransport | None,
) -> Embedding:
    url = endpoint.rstrip("/") + "/embeddings"
    space = EmbeddingSpace(
        provider="remote",
        model=model,
        revision=revision,
        preprocessing=f"remote/no-prefix/{sha256(url.encode()).hexdigest()}",
        dimension=dimension,
    )

    @contextmanager
    def load() -> Iterator[Encode]:
        with httpx.Client(
            transport=transport,
            headers={"Authorization": f"Bearer {key}"},
            trust_env=False,
        ) as client:

            def encode(batch: Batch, limit: int) -> list[list[float]]:
                if any(len(text) > limit for text in batch):
                    raise _TooLong
                response = client.post(url, json={"model": model, "input": batch})
                response.raise_for_status()
                try:
                    result = _Response.model_validate_json(response.content)
                except ValidationError:
                    raise _InvalidOutput from None
                rows = sorted(result.data, key=lambda row: row.index)
                if result.model != model or [row.index for row in rows] != list(
                    range(len(batch))
                ):
                    raise _InvalidOutput
                return [row.embedding for row in rows]

            yield encode

    return Embedding(space, 8, resources, load)
