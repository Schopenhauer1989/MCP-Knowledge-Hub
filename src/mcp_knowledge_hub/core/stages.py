from dataclasses import dataclass

from ..contracts import (
    ContractError,
    ExecutionContext,
    Resources,
    Stage,
    StageData,
    StageDescription,
    StageParams,
)


@dataclass(frozen=True)
class StageBinding:
    description: StageDescription
    implementation: type[Stage]
    params: StageParams
    resources: Resources

    def create(self) -> Stage:
        return self.implementation(self.params.model_copy(deep=True))


class StageRunner:
    def __init__(self, stages: tuple[StageBinding, ...]):
        self._stages = stages

    def run(
        self, data: StageData, context: ExecutionContext
    ) -> StageData | ContractError:
        name = "runner"

        def fail(code: str, message: str) -> ContractError:
            return ContractError(
                stage=name,
                code=code,
                trace_id=context.trace_id,
                safe_message=message,
                retryable=False,
            )

        if not isinstance(data, StageData):
            return fail("INVALID_INPUT", "expected StageData")
        try:
            data = StageData.model_validate(data)
        except ValueError:
            return fail("INVALID_INPUT", "expected JSON fields")
        for stage in self._stages:
            info = stage.description
            name = info.name
            if context.cancellation.is_set():
                return fail("CANCELLED", "execution cancelled")
            missing = set(info.requires) - data.fields.keys()
            if missing:
                return fail(
                    "MISSING_INPUT", f"missing input: {', '.join(sorted(missing))}"
                )
            try:
                output = stage.create().run(data, context, stage.resources)
            except Exception:
                return fail("STAGE_FAILED", "stage execution failed")
            if context.cancellation.is_set():
                return fail("CANCELLED", "execution cancelled")
            if not isinstance(output, StageData):
                return fail("INVALID_OUTPUT", "expected StageData")
            try:
                output = StageData.model_validate(output)
            except ValueError:
                return fail("INVALID_OUTPUT", "expected JSON fields")
            missing = set(info.produces) - output.fields.keys()
            if missing:
                return fail(
                    "MISSING_OUTPUT", f"missing output: {', '.join(sorted(missing))}"
                )
            data = StageData(fields={**data.fields, **output.fields})
        return data
