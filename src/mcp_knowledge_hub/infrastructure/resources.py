from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass
from threading import Lock
from typing import Any, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class ResourceScope:
    pool: ResourcePool
    workspace: str
    configuration: str

    @contextmanager
    def use(
        self,
        load: Callable[[], AbstractContextManager[T]],
        *,
        model: str,
        version: str,
        device: str,
    ) -> Iterator[T]:
        with self.pool._use(
            (self.workspace, self.configuration, model, version, device), load
        ) as value:
            yield value


class _Slot:
    def __init__(self):
        self.lock = Lock()
        self.stack = ExitStack()
        self.value: Any = None
        self.loaded = False

    def close(self) -> None:
        with self.lock:
            self.stack.close()
            self.value = None


class ResourcePool(AbstractContextManager["ResourcePool"]):
    def __init__(self):
        self._slots: dict[tuple[str, ...], _Slot] = {}
        self._guard = Lock()
        self._stack = ExitStack()
        self._closed = False

    def scope(self, *, workspace: str, configuration: str) -> ResourceScope:
        return ResourceScope(self, workspace, configuration)

    @contextmanager
    def _use(
        self, key: tuple[str, ...], load: Callable[[], AbstractContextManager[T]]
    ) -> Iterator[T]:
        with self._guard:
            if self._closed:
                raise RuntimeError("resource pool closed")
            if key not in self._slots:
                self._slots[key] = _Slot()
                self._stack.callback(self._slots[key].close)
            slot = self._slots[key]
        with slot.lock:
            if self._closed:
                raise RuntimeError("resource pool closed")
            if not slot.loaded:
                slot.value = slot.stack.enter_context(load())
                slot.loaded = True
            yield slot.value

    def close(self) -> None:
        with self._guard:
            if self._closed:
                return
            self._closed = True
            self._slots.clear()
        self._stack.close()

    def __exit__(self, *args: object) -> None:
        self.close()
