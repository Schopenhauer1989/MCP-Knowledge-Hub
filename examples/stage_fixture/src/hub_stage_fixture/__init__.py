from contextlib import contextmanager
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

    def capabilities(self) -> tuple[str, ...]:
        return ("uppercase",) if self.params.model == "upper" else ()

    params_type = AppendParams
    requires = ("text",)
    produces = ("text",)
    display_schema = {"type": "object", "properties": {"text": {"type": "string"}}}

    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData:
        Append.calls += 1
        text = f"{data.fields['text']}{self.params.suffix}"
        return StageData(
            fields={"text": text.upper() if self.params.model == "upper" else text}
        )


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


class Broken(Append):
    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> Any:
        if self.params.suffix == "sdk":
            return object()
        if self.params.suffix == "missing":
            return StageData(fields={})
        if self.params.suffix == "nested":
            return StageData.model_construct(fields={"text": object()})
        raise RuntimeError("SECRET-SENTINEL")


class Cancel(Append):
    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData:
        context.cancellation.set()
        return super().run(data, context, resources)


class Loaded(Append):
    produces = ("text", "requests", "trace")
    opened: ClassVar[int] = 0
    closed: ClassVar[int] = 0
    requests = 0

    @staticmethod
    @contextmanager
    def load():
        Loaded.opened += 1
        try:
            yield str
        finally:
            Loaded.closed += 1

    def run(
        self, data: StageData, context: ExecutionContext, resources: Resources
    ) -> StageData:
        self.requests += 1
        with resources.use(
            self.load, model=self.params.model, version="v1", device="cpu"
        ) as render:
            return StageData(
                fields={
                    "text": render(data.fields["text"]) + self.params.suffix,
                    "requests": self.requests,
                    "trace": context.trace_id,
                }
            )
