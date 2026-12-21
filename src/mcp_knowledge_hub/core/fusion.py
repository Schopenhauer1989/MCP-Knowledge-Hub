from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from ..contracts import Candidate


@dataclass(frozen=True)
class _RouteHit:
    rank: int
    score: float
    contribution: Fraction


@dataclass(frozen=True)
class ReciprocalRankFusion:
    rank_constant: int
    top_k: int

    def fuse(
        self,
        routes: Mapping[str, Sequence[Candidate]],
        limit: int | None = None,
        *,
        observe: Callable[[tuple[Candidate, ...], int], None] | None = None,
    ) -> tuple[Candidate, ...]:
        matches: dict[str, dict[str, _RouteHit]] = defaultdict(dict)
        for route, hits in routes.items():
            for hit in hits:
                by_route = matches[hit.chunk_id]
                previous = by_route.get(route)
                rank = hit.route_ranks[route]
                if previous is None or rank < previous.rank:
                    by_route[route] = _RouteHit(
                        rank, hit.scores[route], Fraction(1, self.rank_constant + rank)
                    )

        ordered = []
        for chunk_id, hits in matches.items():
            total = sum(hit.contribution for hit in hits.values())
            best_rank = min(hit.rank for hit in hits.values())
            ordered.append((-total, best_rank, chunk_id))

        result = []
        for rank, (negative_total, _, chunk_id) in enumerate(sorted(ordered), 1):
            hits = matches[chunk_id]
            contributions = {
                route: float(hit.contribution) for route, hit in hits.items()
            }
            result.append(
                Candidate(
                    chunk_id=chunk_id,
                    route_ranks={route: hit.rank for route, hit in hits.items()},
                    scores={route: hit.score for route, hit in hits.items()},
                    stage_rank=rank,
                    extensions={
                        "rrf": {
                            "score": float(-negative_total),
                            "contributions": contributions,
                        }
                    },
                )
            )
        ranked = tuple(result)
        count = self.top_k if limit is None else max(0, min(limit, self.top_k))
        if observe is not None:
            observe(ranked, count)
        return ranked[:count]
