import math
from hashlib import sha256
from typing import Literal, Self

from pydantic import Field, PositiveInt, model_validator

from .base import Contract
from .execution import ContractError


class EmbeddingSpace(Contract):
    provider: str | None = Field(default=None, exclude_if=lambda value: value is None)
    model: str
    revision: str
    preprocessing: str
    dimension: PositiveInt
    normalization: Literal["l2"] = "l2"

    def check_index(
        self, expected: Self, stage: str, trace_id: str
    ) -> ContractError | None:
        if self == expected:
            return None
        return ContractError(
            code="DIMENSION_MISMATCH"
            if self.dimension != expected.dimension
            else "SPACE_MISMATCH",
            stage=stage,
            trace_id=trace_id,
            retryable=False,
            safe_message="Incompatible embedding space, rebuild the dense index by re-ingesting the full collection",
        )

    @property
    def id(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class EmbeddingVector(Contract):
    space: EmbeddingSpace
    values: tuple[float, ...]

    @model_validator(mode="after")
    def validate_space(self) -> Self:
        if len(self.values) != self.space.dimension:
            raise ValueError("Vector length differs from declared dimension")
        if not math.isclose(math.hypot(*self.values), 1.0, rel_tol=1e-6):
            raise ValueError("Expected an L2-normalized vector")
        return self


class ModelUnavailable(RuntimeError):
    pass
