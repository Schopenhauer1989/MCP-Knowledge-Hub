from hashlib import sha256
from typing import Literal

from pydantic import PositiveInt

from .base import Contract


class EmbeddingSpace(Contract):
    model: str
    revision: str
    preprocessing: str
    dimension: PositiveInt
    normalization: Literal["l2"] = "l2"

    @property
    def id(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class EmbeddingVector(Contract):
    space: EmbeddingSpace
    values: tuple[float, ...]
