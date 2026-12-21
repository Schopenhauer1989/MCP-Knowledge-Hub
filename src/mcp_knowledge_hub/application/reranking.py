from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError
from contextlib import AbstractContextManager
from dataclasses import dataclass
from itertools import batched
from math import isfinite
from time import monotonic
from typing import Literal

from ..contracts import Candidate, ContractError, ExecutionContext
from ..contracts.embedding import ModelUnavailable
from ..contracts.execution import RERANK_ERRORS, RerankResult
from ..observability import Span
from .deadlines import run_until

type Score = Callable[[str, tuple[str, ...]], list[float]]


class InvalidScores(Exception):
    pass


@dataclass(frozen=True)
class Reranker:
    top_k: int
    batch_size: int
    timeout_ms: int
    on_error: Literal["fail", "fallback"]
    borrow: Callable[[], AbstractContextManager[Score]] | None = None
    revision: str | None = None

    def rerank(
        self,
        query: str,
        candidates: tuple[Candidate, ...],
        *,
        texts: Mapping[str, str],
        context: ExecutionContext,
        parent: Span,
    ) -> RerankResult | ContractError:
        def execute(span: Span):
            def failure(code: str):
                if context.cancellation.is_set():
                    code = "CANCELLED"
                error = ContractError(
                    stage="rerank",
                    code=code,
                    safe_message=RERANK_ERRORS[code],
                    retryable=code == "TIMEOUT",
                    trace_id=context.trace_id,
                )
                if self.on_error == "fallback" and code != "CANCELLED":
                    return RerankResult(
                        status="degraded", candidates=candidates, error=error
                    )
                return error

            if context.cancellation.is_set():
                return failure("CANCELLED")
            if self.borrow is None:
                return RerankResult(status="skipped", candidates=candidates)
            if not candidates:
                span.record_rerank([], self.top_k)
                return RerankResult(status="success", candidates=())
            end = monotonic() + self.timeout_ms / 1000
            borrow = self.borrow

            def rank():
                ranked: list[tuple[Candidate, float]] = []
                with borrow() as score:
                    for batch in batched(candidates, self.batch_size, strict=False):
                        if context.cancellation.is_set():
                            raise CancelledError
                        if monotonic() >= end:
                            raise TimeoutError
                        scores = score(query, tuple(texts[c.chunk_id] for c in batch))
                        if len(scores) != len(batch) or not all(
                            isfinite(s) for s in scores
                        ):
                            raise InvalidScores
                        ranked.extend(zip(batch, scores, strict=True))
                ranked.sort(key=lambda pair: pair[1], reverse=True)
                return ranked

            ids = {c.chunk_id for c in candidates}
            if len(ids) != len(candidates) or not ids.issubset(texts):
                return failure("INVALID_CANDIDATES")
            try:
                ranked = run_until("rerank", end, rank)
                if context.cancellation.is_set():
                    return failure("CANCELLED")
            except CancelledError:
                return failure("CANCELLED")
            except TimeoutError:
                return failure("TIMEOUT")
            except ModelUnavailable:
                return failure("MODEL_UNAVAILABLE")
            except InvalidScores:
                return failure("INVALID_SCORES")
            except Exception:
                return failure("RERANK_FAILED")
            span.record_rerank(ranked, self.top_k)
            return RerankResult(
                status="success",
                candidates=tuple(
                    Candidate(
                        chunk_id=c.chunk_id,
                        route_ranks=c.route_ranks,
                        scores=c.scores,
                        stage_rank=rank,
                        extensions={
                            **c.extensions,
                            "rerank": {
                                "original_rank": c.stage_rank,
                                "score": score_value,
                            },
                        },
                    )
                    for rank, (c, score_value) in enumerate(ranked[: self.top_k], 1)
                ),
            )

        return parent.run("rerank", execute, component_version=self.revision)
