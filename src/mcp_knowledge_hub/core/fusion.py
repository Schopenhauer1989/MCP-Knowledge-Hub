from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from heapq import nsmallest

from ..contracts import Candidate


@dataclass(frozen=True)
class ReciprocalRankFusion:
    rank_constant: int
    top_k: int

    def fuse(
        self, routes: Mapping[str, Sequence[Candidate]], limit: int | None = None
    ) -> tuple[Candidate, ...]:
        matches: dict[str, dict[str, Candidate]] = defaultdict(dict)
        for route, hits in routes.items():
            for hit in hits:
                by_route = matches[hit.chunk_id]
                previous = by_route.get(route)
                if (
                    previous is None
                    or hit.route_ranks[route] < previous.route_ranks[route]
                ):
                    by_route[route] = hit

        ordered = []
        for chunk_id, hits in matches.items():
            ranks = {route: hit.route_ranks[route] for route, hit in hits.items()}
            total = sum(
                Fraction(1, self.rank_constant + rank) for rank in ranks.values()
            )
            ordered.append((-total, min(ranks.values()), chunk_id))

        count = self.top_k if limit is None else min(limit, self.top_k)
        result = []
        for rank, (negative_total, _, chunk_id) in enumerate(
            nsmallest(count, ordered), 1
        ):
            hits = matches[chunk_id]
            ranks = {r: h.route_ranks[r] for r, h in hits.items()}
            contributions = {r: 1 / (self.rank_constant + n) for r, n in ranks.items()}
            result.append(
                Candidate(
                    chunk_id=chunk_id,
                    route_ranks=ranks,
                    scores={r: h.scores[r] for r, h in hits.items()},
                    stage_rank=rank,
                    extensions={
                        "rrf": {
                            "score": float(-negative_total),
                            "contributions": contributions,
                        }
                    },
                )
            )
        return tuple(result)
