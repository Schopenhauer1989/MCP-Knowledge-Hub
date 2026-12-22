from typing import Literal, Protocol

from pydantic import NonNegativeFloat, NonNegativeInt, PositiveInt

from .base import Contract, FrozenMap
from .dataset import Annotation, ChunkTarget, DatasetIssue
from .documents import Excerpt


class RankedHit(Excerpt):
    chunks: tuple[ChunkTarget, ...] = ()


class StageResult(Contract):
    hits: tuple[RankedHit, ...]


class EvaluationSample(Contract):
    case_id: str
    query: str
    annotation: Annotation
    stages: FrozenMap[StageResult]
    status: Literal["success", "degraded", "error", "skipped", "timeout"] = "success"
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


class MetricResult(Contract):
    stage: str
    value: float | None
    unit: str = "ratio"
    higher_is_better: bool = True
    status: Literal["success", "skipped", "error"]
    reason: str | None = None
    n_valid: int
    case_values: FrozenMap[float]
    evidence_threshold: float | None = None
    conditions: LatencyConditions | None = None


class BaseEvaluator(Protocol):
    def required_fields(self) -> set[str]: ...
    def supported_stages(self) -> set[str]: ...
    async def evaluate(self, batch: EvaluationBatch) -> dict[str, MetricResult]: ...
