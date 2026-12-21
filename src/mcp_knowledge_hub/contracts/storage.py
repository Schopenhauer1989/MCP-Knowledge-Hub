from pydantic import Field

from .base import Contract
from .embedding import EmbeddingSpace


class VectorHit(Contract):
    chunk_id: str
    score: float


class IndexBuild(Contract):
    collection_id: str = Field(min_length=1)
    generation: str = Field(min_length=1)
    build_fingerprint: str = Field(min_length=1)
    space: EmbeddingSpace
    index_ref: str = Field(min_length=1)
