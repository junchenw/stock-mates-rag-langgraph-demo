"""Narrow ranked-document facade over resolved authority; no model execution."""
from __future__ import annotations

from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from stock_mates.research.bindings import ResolvedCorpusBindingV1


def rank_hybrid_documents(
    *, lexical, dense, eligible_candidate_identities,
    dense_strategy_id="dense-objective-cosine-rrf60.v1",
):
    """Fuse two complete, same-scope top-ten rankings without fallback."""
    from pydantic import ValidationError

    from stock_mates.retrieval.hybrid import (
        DENSE_STRATEGY,
        LEXICAL_STRATEGY,
        HybridComponentRankingV1,
        HybridObjectiveQuestionRankingResultV1,
        HybridRankingResultV1,
        build_hybrid_objective_question_evidence_v1,
        build_hybrid_evidence_package_v1,
        build_hybrid_unavailable_result_v1,
    )

    components = []
    try:
        lexical = HybridComponentRankingV1.model_validate(lexical)
        components.append(lexical)
    except (ValidationError, TypeError, ValueError, AttributeError):
        lexical = None
    try:
        dense = HybridComponentRankingV1.model_validate(dense)
        components.append(dense)
    except (ValidationError, TypeError, ValueError, AttributeError):
        dense = None
    if lexical is None or dense is None:
        return build_hybrid_unavailable_result_v1(
            code="hybrid_component_invalid",
            component="both",
            scope_digest=None,
            components=tuple(components),
        )
    if lexical.strategy_id != LEXICAL_STRATEGY:
        return build_hybrid_unavailable_result_v1(
            code="hybrid_lexical_strategy_incompatible",
            component="lexical",
            scope_digest=lexical.scope_digest,
            components=(lexical, dense),
        )
    if dense.strategy_id != dense_strategy_id:
        return build_hybrid_unavailable_result_v1(
            code="hybrid_dense_strategy_incompatible",
            component="dense",
            scope_digest=dense.scope_digest,
            components=(lexical, dense),
        )
    if lexical.scope_digest != dense.scope_digest:
        return build_hybrid_unavailable_result_v1(
            code="hybrid_scope_incompatible",
            component="both",
            scope_digest=None,
            components=(lexical, dense),
        )
    if lexical.kind != "ranking":
        return build_hybrid_unavailable_result_v1(
            code="hybrid_lexical_unavailable",
            component="lexical",
            scope_digest=lexical.scope_digest,
            components=(lexical, dense),
        )
    if dense.kind != "ranking":
        return build_hybrid_unavailable_result_v1(
            code="hybrid_dense_unavailable",
            component="dense",
            scope_digest=dense.scope_digest,
            components=(lexical, dense),
        )
    eligible_candidate_identities = tuple(eligible_candidate_identities)
    eligible = set(eligible_candidate_identities)
    if (
        len(eligible) != len(eligible_candidate_identities)
        or any(chunk_id not in eligible for chunk_id in (*lexical.ranking, *dense.ranking))
    ):
        return build_hybrid_unavailable_result_v1(
            code="hybrid_candidate_scope_invalid",
            component="both",
            scope_digest=lexical.scope_digest,
            components=(lexical, dense),
        )
    if dense_strategy_id == DENSE_STRATEGY:
        return HybridRankingResultV1(
            evidence=build_hybrid_evidence_package_v1(lexical, dense)
        )
    if dense_strategy_id == "dense-objective-question-cosine-rrf60.v1":
        return HybridObjectiveQuestionRankingResultV1(
            evidence=build_hybrid_objective_question_evidence_v1(lexical, dense)
        )
    return build_hybrid_unavailable_result_v1(
        code="hybrid_dense_strategy_incompatible",
        component="dense",
        scope_digest=dense.scope_digest,
        components=(lexical, dense),
    )
