from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any, ClassVar, Generic, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict

from .base import Contract, FrozenJson, FrozenMap
from .execution import ExecutionContext


class StageData(Contract):
    model_config = ConfigDict(revalidate_instances="always")
    fields: FrozenMap[FrozenJson]


class StageDescription(Contract):
    category: str
    name: str
    version: str
    params_schema: FrozenMap[FrozenJson]
    display_schema: FrozenMap[FrozenJson]
    requires: tuple[str, ...]
    produces: tuple[str, ...]
    capabilities: tuple[str, ...] = ()


class StageParams(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False
    )


P = TypeVar("P", bound=StageParams)


T = TypeVar("T")


class Resources(Protocol):
    def use(
        self,
        load: Callable[[], AbstractContextManager[T]],
        *,
        model: str,
        version: str,
        device: str,
    ) -> AbstractContextManager[T]: ...


class Stage(ABC, Generic[P]):
    params_type: ClassVar[type[StageParams]] = StageParams
    requires: ClassVar[tuple[str, ...]]
    produces: ClassVar[tuple[str, ...]]
    display_schema: ClassVar[dict[str, Any]]

    def __init__(self, params: P):
        self.params = params

    def capabilities(self) -> tuple[str, ...]:
        return ()

    @abstractmethod
    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData: ...
