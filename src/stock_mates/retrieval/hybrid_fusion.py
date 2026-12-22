"""Import-light equal-weight lexical+dense RRF fusion."""
from __future__ import annotations

from fractions import Fraction
from typing import Literal


HYBRID_STRATEGY = "lexical-dense-equal-rrf-k60.v1"
LEXICAL_STRATEGY = "existing-variant-rrf-k60.v1"
DENSE_STRATEGY = "dense-objective-cosine-rrf60.v1"

RrfKV1 = Literal[10, 30, 60, 100]
EVAL_RRF_K_VALUES: tuple[RrfKV1, ...] = (10, 30, 60, 100)


def hybrid_strategy_id_for_rrf_k(rrf_k: RrfKV1) -> str:
    return f"lexical-dense-equal-rrf-k{rrf_k}.v1"


def fuse_equal_weight_rrf_v1(
    lexical_ranking: tuple[str, ...],
    dense_ranking: tuple[str, ...],
    *,
    rrf_k: RrfKV1 = 60,
) -> tuple[str, ...]:
    if rrf_k not in EVAL_RRF_K_VALUES:
        raise ValueError("hybrid_rrf_k_unsupported")
    scores: dict[str, Fraction] = {}
    for ranking in (lexical_ranking, dense_ranking):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, Fraction()) + Fraction(
                1, rrf_k + rank
            )
    return tuple(sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:10])


__all__ = [
    "DENSE_STRATEGY",
    "EVAL_RRF_K_VALUES",
    "HYBRID_STRATEGY",
    "LEXICAL_STRATEGY",
    "RrfKV1",
    "fuse_equal_weight_rrf_v1",
    "hybrid_strategy_id_for_rrf_k",
]
