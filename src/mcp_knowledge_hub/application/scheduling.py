from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import BoundedSemaphore


class Busy(Exception):
    pass


class WorkspaceScheduler:
    def __init__(self):
        self._slots = BoundedSemaphore(16)
        self._worker = ThreadPoolExecutor(max_workers=1)

    def submit[T](
        self, operation: Callable[[], T], prepare: Callable[[], None] | None = None
    ) -> Future[T]:
        if not self._slots.acquire(False):
            raise Busy
        try:
            if prepare:
                prepare()
            future = self._worker.submit(operation)
        except BaseException:
            self._slots.release()
            raise
        future.add_done_callback(lambda _: self._slots.release())
        return future

    def close(self):
        self._worker.shutdown()
