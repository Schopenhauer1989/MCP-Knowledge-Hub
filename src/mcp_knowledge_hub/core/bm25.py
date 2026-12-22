import math
from collections import Counter, defaultdict
from collections.abc import Iterable
from functools import cached_property
from heapq import nsmallest
from typing import Protocol, Self

from ..contracts import Candidate, Chunk
from ..contracts.base import Contract, FrozenMap


class Tokenizer(Protocol):
    @property
    def fingerprint(self) -> str: ...

    def tokenize(self, text: str) -> tuple[str, ...]: ...


class InvertedIndex(Contract):
    fingerprint: str
    lengths: FrozenMap[int]
    postings: FrozenMap[FrozenMap[int]]

    def frequencies(self, chunks: Iterable[Chunk]) -> dict[str, Counter[str]]:
        retained = {chunk.retrieval_text: chunk.id for chunk in chunks}
        counts = {key: Counter[str]() for key in retained.values()}
        for term, postings in self.postings.items():
            for key, frequency in postings.items():
                if key in counts:
                    counts[key][term] = frequency
        return {text: counts[key] for text, key in retained.items()}

    @classmethod
    def build(
        cls,
        chunks: Iterable[Chunk],
        tokenizer: Tokenizer,
        reuse: dict[str, Counter[str]] | None = None,
    ) -> tuple[Self, int]:
        cache = reuse if reuse is not None else {}
        tokenized = 0
        fingerprint = tokenizer.fingerprint
        lengths: dict[str, int] = {}
        postings: dict[str, dict[str, int]] = defaultdict(dict)
        for chunk in chunks:
            if chunk.id in lengths:
                raise ValueError("duplicate chunk ID")
            text = chunk.retrieval_text
            if text not in cache:
                cache[text] = Counter(tokenizer.tokenize(text))
                tokenized += 1
            frequencies = cache[text]
            lengths[chunk.id] = frequencies.total()
            for term, frequency in frequencies.items():
                postings[term][chunk.id] = frequency
        return cls(
            fingerprint=fingerprint, lengths=lengths, postings=postings
        ), tokenized

    @cached_property
    def average_length(self) -> float:
        return sum(self.lengths.values()) / len(self.lengths) if self.lengths else 0.0

    def rank(
        self, terms: tuple[str, ...], limit: int, domain: frozenset[str] | None = None
    ) -> tuple[Candidate, ...]:
        k1, b = 1.2, 0.75
        count = len(self.lengths)
        average = self.average_length
        scores: dict[str, float] = defaultdict(float)
        for term in dict.fromkeys(terms):
            matches = self.postings.get(term, {})
            idf = math.log1p((count - len(matches) + 0.5) / (len(matches) + 0.5))
            for key, frequency in matches.items():
                if domain is not None and key not in domain:
                    continue
                norm = k1 * (1 - b + b * self.lengths[key] / average)
                scores[key] += idf * frequency * (k1 + 1) / (frequency + norm)
        ordered = nsmallest(limit, scores, key=lambda key: (-scores[key], key))
        return tuple(
            Candidate(
                chunk_id=key,
                route_ranks={"bm25": rank},
                scores={"bm25": scores[key]},
                stage_rank=rank,
            )
            for rank, key in enumerate(ordered, 1)
        )
