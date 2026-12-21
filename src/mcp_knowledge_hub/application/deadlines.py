from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
from time import monotonic
from typing import Literal

_CAPACITY = 4
_slots = {name: BoundedSemaphore(_CAPACITY) for name in ("dense", "bm25", "rerank")}
_workers = ThreadPoolExecutor(
    max_workers=len(_slots) * _CAPACITY, thread_name_prefix="retrieval"
)


def run_until[T](
    stage: Literal["dense", "bm25", "rerank"], end: float, operation: Callable[[], T]
) -> T:
    slot = _slots[stage]
    remaining = end - monotonic()
    if remaining <= 0 or not slot.acquire(timeout=remaining):
        raise TimeoutError
    try:
        future = _workers.submit(operation)
    except BaseException:
        slot.release()
        raise
    future.add_done_callback(lambda _: slot.release())
    result = future.result(timeout=max(0, end - monotonic()))
    if monotonic() > end:
        raise TimeoutError
    return result
