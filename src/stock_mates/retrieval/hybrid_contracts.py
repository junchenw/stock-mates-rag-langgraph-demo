"""Import-light contracts for the optional lexical+dense hybrid baseline."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import field_validator, model_validator

from stock_mates.evaluation.contracts import EvaluationMeasurementV1
from stock_mates.retrieval.dense_contracts import FrozenDenseModel, digest
from stock_mates.retrieval.hybrid_fusion import (
    DENSE_STRATEGY,
    EVAL_RRF_K_VALUES,
    HYBRID_STRATEGY,
    LEXICAL_STRATEGY,
    RrfKV1,
    fuse_equal_weight_rrf_v1,
    hybrid_strategy_id_for_rrf_k,
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _sha256(value: str) -> str:
    if _SHA256_RE.fullmatch(value) is None:
        raise ValueError("hybrid digest invalid")
    return value


class HybridStrategyProfileV1(FrozenDenseModel):
    schema_version: Literal["hybrid-strategy-profile.v1"] = (
        "hybrid-strategy-profile.v1"
    )
    strategy_id: Literal["lexical-dense-equal-rrf-k60.v1"] = HYBRID_STRATEGY
    lexical_weight: Literal[1] = 1
    dense_weight: Literal[1] = 1
    rrf_k: Literal[60] = 60
    input_ranking_depth: Literal[10] = 10
    output_ranking_depth: Literal[10] = 10
    deduplication_key: Literal["authoritative-chunk-id"] = (
        "authoritative-chunk-id"
    )
    tie_breaker: Literal["chunk-id-ascending"] = "chunk-id-ascending"


INITIAL_HYBRID_PROFILE = HybridStrategyProfileV1()


class HybridComponentRankingV1(FrozenDenseModel):
    schema_version: Literal["hybrid-component-ranking.v1"] = (
        "hybrid-component-ranking.v1"
    )
    kind: Literal["ranking", "unavailable"]
    strategy_id: str
    scope_digest: str
    ranking: tuple[str, ...] = ()
    lineage_digest: str
    coverage_complete: bool
    availability_code: str
    query_latency: EvaluationMeasurementV1 | None = None
    query_cost: EvaluationMeasurementV1 | None = None

    _digests = field_validator("scope_digest", "lineage_digest")(_sha256)

    @model_validator(mode="after")
    def _shape(self):
        if (
            not self.strategy_id
            or not self.scope_digest
            or not self.lineage_digest
            or not self.availability_code
        ):
            raise ValueError("hybrid_component_identity_invalid")
        if len(self.ranking) > 10 or len(self.ranking) != len(set(self.ranking)):
            raise ValueError("hybrid_component_ranking_invalid")
        if any(not chunk_id for chunk_id in self.ranking):
            raise ValueError("hybrid_component_ranking_invalid")
        if self.kind == "ranking":
            if not self.coverage_complete or self.availability_code != "ok":
                raise ValueError("hybrid_component_availability_invalid")
        elif self.ranking or self.coverage_complete or self.availability_code == "ok":
            raise ValueError("hybrid_component_availability_invalid")
        return self


class HybridEvidencePackageV1(FrozenDenseModel):
    schema_version: Literal["hybrid-evidence-package.v1"] = (
        "hybrid-evidence-package.v1"
    )
    strategy_id: Literal["lexical-dense-equal-rrf-k60.v1"] = HYBRID_STRATEGY
    lexical_strategy_id: Literal["existing-variant-rrf-k60.v1"] = LEXICAL_STRATEGY
    dense_strategy_id: Literal["dense-objective-cosine-rrf60.v1"] = DENSE_STRATEGY
    profile: HybridStrategyProfileV1 = INITIAL_HYBRID_PROFILE
    scope_digest: str
    lexical_lineage_digest: str
    dense_lineage_digest: str
    lexical_ranking: tuple[str, ...]
    dense_ranking: tuple[str, ...]
    lexical_query_latency: EvaluationMeasurementV1 | None = None
    lexical_query_cost: EvaluationMeasurementV1 | None = None
    dense_query_latency: EvaluationMeasurementV1 | None = None
    dense_query_cost: EvaluationMeasurementV1 | None = None
    top_10_chunk_ids: tuple[str, ...]
    top_5_chunk_ids: tuple[str, ...]
    package_digest: str

    _digests = field_validator(
        "scope_digest",
        "lexical_lineage_digest",
        "dense_lineage_digest",
        "package_digest",
    )(_sha256)

    @model_validator(mode="after")
    def _integrity(self):
        if (
            len(self.lexical_ranking) > 10
            or len(self.dense_ranking) > 10
            or len(self.lexical_ranking) != len(set(self.lexical_ranking))
            or len(self.dense_ranking) != len(set(self.dense_ranking))
            or self.top_10_chunk_ids
            != fuse_equal_weight_rrf_v1(self.lexical_ranking, self.dense_ranking)
            or self.top_5_chunk_ids != self.top_10_chunk_ids[:5]
        ):
            raise ValueError("hybrid_evidence_ranking_invalid")
        expected = digest(
            "hybrid-evidence-package.v1",
            self.model_dump(mode="json", exclude={"package_digest"}),
        )
        if self.package_digest != expected:
            raise ValueError("hybrid_evidence_digest_invalid")
        return self


class HybridRankingResultV1(FrozenDenseModel):
    kind: Literal["ranking"] = "ranking"
    evidence: HybridEvidencePackageV1


class HybridObjectiveQuestionEvidenceV1(FrozenDenseModel):
    schema_version: Literal["hybrid-objective-question-evidence.v1"] = (
        "hybrid-objective-question-evidence.v1"
    )
    strategy_id: Literal[
        "lexical-dense-objective-question-equal-rrf-k60.v1"
    ] = "lexical-dense-objective-question-equal-rrf-k60.v1"
    lexical_strategy_id: Literal["existing-variant-rrf-k60.v1"] = LEXICAL_STRATEGY
    dense_strategy_id: Literal[
        "dense-objective-question-cosine-rrf60.v1"
    ] = "dense-objective-question-cosine-rrf60.v1"
    lexical_weight: Literal[1] = 1
    dense_weight: Literal[1] = 1
    rrf_k: Literal[60] = 60
    scope_digest: str
    lexical_lineage_digest: str
    dense_lineage_digest: str
    lexical_ranking: tuple[str, ...]
    dense_ranking: tuple[str, ...]
    lexical_query_latency: EvaluationMeasurementV1 | None = None
    lexical_query_cost: EvaluationMeasurementV1 | None = None
    dense_query_latency: EvaluationMeasurementV1 | None = None
    dense_query_cost: EvaluationMeasurementV1 | None = None
    top_10_chunk_ids: tuple[str, ...]
    top_5_chunk_ids: tuple[str, ...]
    package_digest: str

    _digests = field_validator(
        "scope_digest", "lexical_lineage_digest", "dense_lineage_digest",
        "package_digest",
    )(_sha256)

    @model_validator(mode="after")
    def _integrity(self):
        if (
            len(self.lexical_ranking) > 10
            or len(self.dense_ranking) > 10
            or len(self.lexical_ranking) != len(set(self.lexical_ranking))
            or len(self.dense_ranking) != len(set(self.dense_ranking))
            or self.top_10_chunk_ids
            != fuse_equal_weight_rrf_v1(self.lexical_ranking, self.dense_ranking)
            or self.top_5_chunk_ids != self.top_10_chunk_ids[:5]
        ):
            raise ValueError("hybrid_objective_question_evidence_ranking_invalid")
        if self.package_digest != digest(
            "hybrid-objective-question-evidence.v1",
            self.model_dump(mode="json", exclude={"package_digest"}),
        ):
            raise ValueError("hybrid_objective_question_evidence_digest_invalid")
        return self


class HybridObjectiveQuestionRankingResultV1(FrozenDenseModel):
    kind: Literal["ranking"] = "ranking"
    evidence: HybridObjectiveQuestionEvidenceV1


class HybridUnavailableResultV1(FrozenDenseModel):
    kind: Literal["unavailable"] = "unavailable"
    code: str
    component: Literal["lexical", "dense", "both"]
    scope_digest: str | None = None
    components: tuple[HybridComponentRankingV1, ...]
    evidence_digest: str

    _evidence_digest = field_validator("evidence_digest")(_sha256)

    @model_validator(mode="after")
    def _integrity(self):
        if self.scope_digest is not None:
            _sha256(self.scope_digest)
        strategies = tuple(item.strategy_id for item in self.components)
        if len(strategies) != len(set(strategies)):
            raise ValueError("hybrid_unavailable_components_invalid")
        expected = digest(
            "hybrid-unavailable-result.v1",
            self.model_dump(mode="json", exclude={"evidence_digest"}),
        )
        if self.evidence_digest != expected:
            raise ValueError("hybrid_unavailable_digest_invalid")
        return self
