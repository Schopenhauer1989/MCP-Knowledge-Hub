from asyncio import CancelledError as AsyncCancelledError
from collections.abc import Callable
from concurrent.futures import CancelledError
from dataclasses import dataclass
from functools import partial

from ..contracts import (
    ContractError,
    ExecutionContext,
    Resources,
    Stage,
    StageData,
    StageDescription,
)


@dataclass(frozen=True)
class StageBinding:
    description: StageDescription
    create: Callable[[], Stage]
    resources: Resources


def _validated(value: object) -> StageData | None:
    if isinstance(value, StageData):
        try:
            return StageData.model_validate(value)
        except ValueError:
            return None
    return None


Result = StageData | ContractError
StageObserver = Callable[[StageDescription, Callable[[], Result]], Result]


class StageRunner:
    def __init__(self, stages: tuple[StageBinding, ...]):
        self._stages = stages

    def run(
        self,
        data: StageData,
        context: ExecutionContext,
        *,
        observe: StageObserver | None = None,
    ) -> Result:
        name = "runner"

        def fail(code: str, message: str) -> ContractError:
            return ContractError(
                stage=name,
                code=code,
                trace_id=context.trace_id,
                safe_message=message,
                retryable=False,
            )

        def cancelled() -> ContractError:
            return fail("CANCELLED", "execution cancelled")

        current = _validated(data)
        if current is None:
            return fail("INVALID_INPUT", "expected StageData with JSON fields")
        if not self._stages and context.cancellation.is_set():
            return cancelled()

        def execute(stage: StageBinding, current: StageData) -> Result:
            info = stage.description
            if context.cancellation.is_set():
                return cancelled()
            missing = set(info.requires) - current.fields.keys()
            if missing:
                return fail(
                    "MISSING_INPUT", f"missing input: {', '.join(sorted(missing))}"
                )
            try:
                result = stage.create().run(current, context, stage.resources)
            except (AsyncCancelledError, CancelledError):
                context.cancellation.set()
                return cancelled()
            except Exception:
                if context.cancellation.is_set():
                    return cancelled()
                return fail("STAGE_FAILED", "stage execution failed")
            if context.cancellation.is_set():
                return cancelled()
            output = _validated(result)
            if output is None:
                return fail("INVALID_OUTPUT", "expected StageData with JSON fields")
            missing = set(info.produces) - output.fields.keys()
            if missing:
                return fail(
                    "MISSING_OUTPUT", f"missing output: {', '.join(sorted(missing))}"
                )
            if output.fields.keys() - set(info.produces):
                return fail("INVALID_OUTPUT", "undeclared output fields")
            return StageData(fields={**current.fields, **output.fields})

        for stage in self._stages:
            name = stage.description.name
            operation = partial(execute, stage, current)
            result = observe(stage.description, operation) if observe else operation()
            if isinstance(result, ContractError):
                return result
            current = result
        return current
