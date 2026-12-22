from typing import Literal, Protocol, Self

from pydantic import NonNegativeFloat, NonNegativeInt, PositiveInt, model_validator

from .base import Contract, FrozenMap
from .dataset import Annotation, ChunkTarget, DatasetIssue
from .documents import Excerpt


class RankedHit(Excerpt):
    chunks: tuple[ChunkTarget, ...] = ()


class StageResult(Contract):
    hits: tuple[RankedHit, ...]


type EvaluationStatus = Literal["success", "degraded", "error", "skipped", "timeout"]
COMPLETED_STATUSES = frozenset(("success", "degraded"))


class EvaluationSample(Contract):
    case_id: str
    query: str
    annotation: Annotation
    stages: FrozenMap[StageResult]
    status: EvaluationStatus = "success"
    answer_decision: Literal["abstain", "answered"] | None = None
    answer: str | None = None
    latency_ms: NonNegativeFloat | None = None


class LatencyConditions(Contract):
    cache: str = "unknown"
    warmup: NonNegativeInt | None = None
    concurrency: PositiveInt | None = None


class EvaluationBatch(Contract):
    dataset_hash: str
    snapshot_id: str
    issues: tuple[DatasetIssue, ...] = ()
    samples: tuple[EvaluationSample, ...]
    conditions: LatencyConditions = LatencyConditions()

    @model_validator(mode="after")
    def unique_cases(self) -> Self:
        if len({sample.case_id for sample in self.samples}) != len(self.samples):
            raise ValueError("duplicate case_id")
        return self


class MetricResult(Contract):
    stage: str
    value: float | None
    unit: str = "ratio"
    higher_is_better: bool = True
    status: Literal["success", "skipped", "error"]
    reason: str | None = None
    n_valid: NonNegativeInt
    case_values: FrozenMap[float]
    evidence_threshold: float | None = None
    conditions: LatencyConditions | None = None

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if self.status == "success":
            if self.value is None or (self.n_valid == 0 and self.unit != "count"):
                raise ValueError("missing valid measurement")
        elif self.value is not None or not self.reason or self.n_valid:
            raise ValueError("unavailable metric needs a reason and no score")
        if self.case_values and len(self.case_values) != self.n_valid:
            raise ValueError("case values do not match n_valid")
        return self


class BaseEvaluator(Protocol):
    def required_fields(self) -> set[str]: ...
    def supported_stages(self) -> set[str]: ...
    async def evaluate(self, batch: EvaluationBatch) -> dict[str, MetricResult]: ...
