from pydantic import Field

from .base import Contract
from .embedding import EmbeddingSpace
from .execution import ContractError


class VectorHit(Contract):
    chunk_id: str
    score: float


class DenseIndexRef(Contract):
    collection_id: str = Field(min_length=1)
    generation: str = Field(min_length=1)
    build_fingerprint: str = Field(min_length=1)
    space: EmbeddingSpace
    index_ref: str = Field(min_length=1)


class VectorStoreError(RuntimeError):
    def __init__(self, error: ContractError):
        self.error = error
        super().__init__(error.safe_message)
