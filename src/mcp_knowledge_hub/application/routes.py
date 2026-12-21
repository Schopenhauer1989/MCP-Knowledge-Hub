from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import BoundedSemaphore
from time import monotonic
from typing import Literal

from ..contracts import ContractError, ExecutionContext
from ..contracts.storage import VectorStoreError

type RouteName = Literal["dense", "bm25"]
_CAPACITY = 4
_slots = {name: BoundedSemaphore(_CAPACITY) for name in ("dense", "bm25")}
_workers = ThreadPoolExecutor(
    max_workers=len(_slots) * _CAPACITY, thread_name_prefix="retrieval"
)


@dataclass(frozen=True)
class Route:
    provider: RouteName
    top_k: int
    timeout_ms: int
    required: bool


@dataclass(frozen=True)
class RetrievalPolicy:
    routes: tuple[Route, ...]
    execution: Literal["parallel", "serial"]
    min_successful_routes: int
    strict_routes: bool


class Deadline:
    def __init__(self, route: Route, context: ExecutionContext):
        self.route = route
        self.context = ExecutionContext(
            trace_id=context.trace_id, snapshot_id=context.snapshot_id
        )
        self.end = monotonic() + route.timeout_ms / 1000

    def run[T](self, operation: Callable[[], T]) -> T | ContractError:
        slot = _slots[self.route.provider]
        try:
            remaining = self.end - monotonic()
            if remaining <= 0 or not slot.acquire(timeout=remaining):
                raise TimeoutError
            try:
                future = _workers.submit(operation)
            except BaseException:
                slot.release()
                raise
            future.add_done_callback(lambda _: slot.release())
            result = future.result(timeout=max(0, self.end - monotonic()))
            if monotonic() > self.end:
                raise TimeoutError
            return result
        except TimeoutError:
            self.context.cancellation.set()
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
