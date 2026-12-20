from asyncio import CancelledError
from contextlib import contextmanager
from functools import partial
from typing import Any, ClassVar, Literal

from mcp_knowledge_hub.contracts import (
    ExecutionContext,
    Resources,
    Stage,
    StageData,
    StageParams,
)


class AppendParams(StageParams):
    suffix: str
    model: Literal["plain", "upper"] = "plain"


class Append(Stage[AppendParams]):
    calls: ClassVar[int] = 0

    params_type = AppendParams
    requires = ("text",)
    produces = ("text",)
    display_schema = {"type": "object", "properties": {"text": {"type": "string"}}}

    def capabilities(self) -> tuple[str, ...]:
        return ("uppercase",) if self.params.model == "upper" else ()

    @staticmethod
    def renderer(model: str):
        return str.upper if model == "upper" else str

    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData:
        Append.calls += 1
        text = f"{data.fields['text']}{self.params.suffix}"
        return StageData(fields={"text": self.renderer(self.params.model)(text)})


async def async_run(self, data, context, resources):
    return data


AsyncRun = type("AsyncRun", (Append,), {"run": async_run})
MissingRun = type("MissingRun", (Append,), {"run": None})
ShortRun = type("ShortRun", (Append,), {"run": lambda self, data: data})


class Incomplete(Stage[AppendParams]):
    params_type = AppendParams


class Seed(Stage[StageParams]):
    requires = ("query",)
    produces = ("text",)
    display_schema = Append.display_schema

    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData:
        return StageData(fields={"text": data.fields["query"]})


class _FaultStage(Append):
    def capabilities(self) -> tuple[str, ...]:
        return ()


class Broken(_FaultStage):
    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> Any:
        if self.params.suffix == "sdk":
            return object()
        if self.params.suffix == "missing":
            return StageData(fields={})
        if self.params.suffix == "undeclared":
            return StageData(fields={"text": "x", "other": "overwritten"})
        if self.params.suffix == "nested":
            return StageData.model_construct(fields={"text": object()})
        raise RuntimeError("SECRET-SENTINEL")


class Cancel(_FaultStage):
    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData:
        if self.params.suffix == "cancelled_error":
            raise CancelledError
        context.cancellation.set()
        if self.params.suffix == "raise":
            raise RuntimeError("cancelled")
        return super().run(data, context, resources)


class Loaded(Append):
    produces = ("text", "requests", "trace")
    opened: ClassVar[int] = 0
    closed: ClassVar[int] = 0
    requests = 0

    @staticmethod
    @contextmanager
    def load(model: str):
        Loaded.opened += 1
        try:
            yield Append.renderer(model)
        finally:
            Loaded.closed += 1

    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData:
        self.requests += 1
        with resources.use(
            partial(self.load, self.params.model),
            model=self.params.model,
            version="v1",
            device="cpu",
        ) as render:
            return StageData(
                fields={
                    "text": render(f"{data.fields['text']}{self.params.suffix}"),
                    "requests": self.requests,
                    "trace": context.trace_id,
                }
            )
