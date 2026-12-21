from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from ..contracts import ContractError, ExecutionContext
from ..contracts.storage import VectorStoreError

_workers = ThreadPoolExecutor(thread_name_prefix="retrieval")


@dataclass(frozen=True)
class Route:
    provider: str
    top_k: int
    timeout_ms: int
    required: bool


@dataclass(frozen=True)
class RetrievalPolicy:
    routes: tuple[Route, ...]
    execution: Literal["parallel", "serial"]
    minimum: int
    strict: bool


class Deadline:
    def __init__(self, route: Route, context: ExecutionContext):
        self.route = route
        self.context = ExecutionContext(
            trace_id=context.trace_id, snapshot_id=context.snapshot_id
        )
        self.end = monotonic() + route.timeout_ms / 1000

    def run[T](self, operation: Callable[[], T]) -> T | ContractError:
        future = _workers.submit(operation)
        try:
            return future.result(timeout=max(0, self.end - monotonic()))
        except TimeoutError:
            self.context.cancellation.set()
            future.cancel()
            return ContractError(
                code="TIMEOUT",
                stage=self.route.provider,
                trace_id=self.context.trace_id,
                retryable=True,
                safe_message="Retrieval route timed out",
            )
        except NotImplementedError:
            return ContractError(
                code="FILTER_UNSUPPORTED",
                stage=self.route.provider,
                trace_id=self.context.trace_id,
                retryable=False,
                safe_message="Cannot restrict candidate domain",
            )
        except VectorStoreError as exc:
            return exc.error
        except Exception:
            return ContractError(
                code="STORE_FAILURE",
                stage=self.route.provider,
                trace_id=self.context.trace_id,
                retryable=False,
                safe_message="Cannot query published index",
            )
