"""Optional implementation of the equal-weight lexical+dense baseline."""
from __future__ import annotations

from stock_mates.retrieval.dense_contracts import digest
from stock_mates.retrieval.hybrid_contracts import (
    DENSE_STRATEGY,
    HYBRID_STRATEGY,
    INITIAL_HYBRID_PROFILE,
    LEXICAL_STRATEGY,
    HybridComponentRankingV1,
    HybridEvidencePackageV1,
    HybridObjectiveQuestionEvidenceV1,
    HybridObjectiveQuestionRankingResultV1,
    HybridRankingResultV1,
    HybridStrategyProfileV1,
    HybridUnavailableResultV1,
    fuse_equal_weight_rrf_v1,
)
from stock_mates.retrieval.hybrid_fusion import (
    EVAL_RRF_K_VALUES,
    RrfKV1,
    hybrid_strategy_id_for_rrf_k,
)


def build_hybrid_evidence_package_v1(
    lexical: HybridComponentRankingV1,
    dense: HybridComponentRankingV1,
) -> HybridEvidencePackageV1:
    values = {
        "scope_digest": lexical.scope_digest,
        "lexical_lineage_digest": lexical.lineage_digest,
        "dense_lineage_digest": dense.lineage_digest,
        "lexical_ranking": lexical.ranking,
        "dense_ranking": dense.ranking,
        "lexical_query_latency": lexical.query_latency,
        "lexical_query_cost": lexical.query_cost,
        "dense_query_latency": dense.query_latency,
        "dense_query_cost": dense.query_cost,
        "top_10_chunk_ids": fuse_equal_weight_rrf_v1(
            lexical.ranking, dense.ranking
        ),
    }
    values["top_5_chunk_ids"] = values["top_10_chunk_ids"][:5]
    provisional = HybridEvidencePackageV1.model_construct(
        **values, package_digest="0" * 64
    )
    return HybridEvidencePackageV1(
        **values,
        package_digest=digest(
            "hybrid-evidence-package.v1",
            provisional.model_dump(mode="json", exclude={"package_digest"}),
        ),
    )


def build_hybrid_objective_question_evidence_v1(
    lexical: HybridComponentRankingV1,
    dense: HybridComponentRankingV1,
) -> HybridObjectiveQuestionEvidenceV1:
    values = {
        "scope_digest": lexical.scope_digest,
        "lexical_lineage_digest": lexical.lineage_digest,
        "dense_lineage_digest": dense.lineage_digest,
        "lexical_ranking": lexical.ranking,
        "dense_ranking": dense.ranking,
        "lexical_query_latency": lexical.query_latency,
        "lexical_query_cost": lexical.query_cost,
        "dense_query_latency": dense.query_latency,
        "dense_query_cost": dense.query_cost,
        "top_10_chunk_ids": fuse_equal_weight_rrf_v1(
            lexical.ranking, dense.ranking
        ),
    }
    values["top_5_chunk_ids"] = values["top_10_chunk_ids"][:5]
    provisional = HybridObjectiveQuestionEvidenceV1.model_construct(
        **values, package_digest="0" * 64
    )
    return HybridObjectiveQuestionEvidenceV1(
        **values,
        package_digest=digest(
            "hybrid-objective-question-evidence.v1",
            provisional.model_dump(mode="json", exclude={"package_digest"}),
        ),
    )


def build_hybrid_unavailable_result_v1(
    *,
    code: str,
    component: str,
    scope_digest: str | None,
    components: tuple[HybridComponentRankingV1, ...] = (),
) -> HybridUnavailableResultV1:
    components = tuple(
        HybridComponentRankingV1.model_validate(component) for component in components
    )
    values = {
        "code": code,
        "component": component,
        "scope_digest": scope_digest,
        "components": components,
    }
    provisional = HybridUnavailableResultV1.model_construct(
        **values, evidence_digest="0" * 64
    )
    return HybridUnavailableResultV1(
        **values,
        evidence_digest=digest(
            "hybrid-unavailable-result.v1",
            provisional.model_dump(mode="json", exclude={"evidence_digest"}),
        ),
    )


__all__ = [
    "DENSE_STRATEGY",
    "EVAL_RRF_K_VALUES",
    "HYBRID_STRATEGY",
    "INITIAL_HYBRID_PROFILE",
    "LEXICAL_STRATEGY",
    "RrfKV1",
    "HybridComponentRankingV1",
    "HybridEvidencePackageV1",
    "HybridObjectiveQuestionEvidenceV1",
    "HybridObjectiveQuestionRankingResultV1",
    "HybridRankingResultV1",
    "HybridStrategyProfileV1",
    "HybridUnavailableResultV1",
    "build_hybrid_evidence_package_v1",
    "build_hybrid_objective_question_evidence_v1",
    "build_hybrid_unavailable_result_v1",
    "fuse_equal_weight_rrf_v1",
    "hybrid_strategy_id_for_rrf_k",
]
