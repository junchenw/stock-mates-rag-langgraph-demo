from __future__ import annotations

import hashlib

import pytest
from pydantic import ValidationError

from stock_mates.retrieval import ranked_documents
from stock_mates.retrieval.hybrid import HybridEvidencePackageV1


def _digest(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _component(strategy_id: str, ranking: tuple[str, ...]) -> dict:
    return {
        "kind": "ranking",
        "strategy_id": strategy_id,
        "scope_digest": _digest("scope"),
        "ranking": ranking,
        "lineage_digest": _digest(strategy_id),
        "coverage_complete": True,
        "availability_code": "ok",
    }


def test_hybrid_facade_uses_exact_equal_weight_rrf_and_chunk_id_ties() -> None:
    result = ranked_documents.rank_hybrid_documents(
        lexical=_component("existing-variant-rrf-k60.v1", ("b", "a", "x")),
        dense=_component("dense-objective-cosine-rrf60.v1", ("c", "a", "x")),
        eligible_candidate_identities=(
            chunk_id for chunk_id in ("a", "b", "c", "x")
        ),
    )

    assert result.kind == "ranking"
    assert result.evidence.top_10_chunk_ids == ("a", "x", "b", "c")
    assert result.evidence.lexical_ranking == ("b", "a", "x")
    assert result.evidence.dense_ranking == ("c", "a", "x")
    assert result.evidence.profile.model_dump(mode="python") == {
        "schema_version": "hybrid-strategy-profile.v1",
        "strategy_id": "lexical-dense-equal-rrf-k60.v1",
        "lexical_weight": 1,
        "dense_weight": 1,
        "rrf_k": 60,
        "input_ranking_depth": 10,
        "output_ranking_depth": 10,
        "deduplication_key": "authoritative-chunk-id",
        "tie_breaker": "chunk-id-ascending",
    }


def test_hybrid_evidence_retains_top_five_when_rank_six_is_promoted() -> None:
    lexical = ("l1", "l2", "l3", "l4", "l5", "shared")
    dense = ("d1", "d2", "d3", "d4", "d5", "shared")

    result = ranked_documents.rank_hybrid_documents(
        lexical=_component("existing-variant-rrf-k60.v1", lexical),
        dense=_component("dense-objective-cosine-rrf60.v1", dense),
        eligible_candidate_identities=tuple(sorted(set((*lexical, *dense)))),
    )

    assert result.kind == "ranking"
    assert result.evidence.top_5_chunk_ids == (
        "shared", "d1", "l1", "d2", "l2"
    )


def test_hybrid_facade_records_objective_question_candidate_identity() -> None:
    from stock_mates.retrieval.hybrid_contracts import (
        HybridObjectiveQuestionRankingResultV1,
    )

    result = ranked_documents.rank_hybrid_documents(
        lexical=_component("existing-variant-rrf-k60.v1", ("b", "a")),
        dense=_component(
            "dense-objective-question-cosine-rrf60.v1", ("c", "a")
        ),
        eligible_candidate_identities=("a", "b", "c"),
        dense_strategy_id="dense-objective-question-cosine-rrf60.v1",
    )

    assert type(result) is HybridObjectiveQuestionRankingResultV1
    assert result.evidence.strategy_id == (
        "lexical-dense-objective-question-equal-rrf-k60.v1"
    )
    assert result.evidence.top_10_chunk_ids == ("a", "b", "c")


@pytest.mark.parametrize(
    ("mutation", "code", "component"),
    (
        (
            {"kind": "unavailable", "ranking": (), "coverage_complete": False,
             "availability_code": "product-control-failed"},
            "hybrid_lexical_unavailable",
            "lexical",
        ),
        (
            {"scope_digest": _digest("other-scope")},
            "hybrid_scope_incompatible",
            "both",
        ),
        (
            {"ranking": ("a", "a")},
            "hybrid_component_invalid",
            "both",
        ),
        (
            {"lineage_digest": "not-a-digest"},
            "hybrid_component_invalid",
            "both",
        ),
    ),
)
def test_hybrid_facade_returns_typed_unavailable_for_bad_components(
    mutation, code, component
) -> None:
    lexical = _component("existing-variant-rrf-k60.v1", ("a",))
    lexical.update(mutation)

    result = ranked_documents.rank_hybrid_documents(
        lexical=lexical,
        dense=_component("dense-objective-cosine-rrf60.v1", ("b",)),
        eligible_candidate_identities=("a", "b"),
    )

    assert result.kind == "unavailable"
    assert result.code == code
    assert result.component == component


def test_hybrid_facade_returns_typed_unavailable_for_an_unavailable_dense_component() -> None:
    dense = _component("dense-objective-cosine-rrf60.v1", ())
    dense.update({"kind": "unavailable", "coverage_complete": False, "availability_code": "dense-failed"})

    result = ranked_documents.rank_hybrid_documents(
        lexical=_component("existing-variant-rrf-k60.v1", ("a",)),
        dense=dense,
        eligible_candidate_identities=("a",),
    )

    assert result.kind == "unavailable"
    assert result.code == "hybrid_dense_unavailable"
    assert result.component == "dense"


def test_hybrid_evidence_rejects_rank_lineage_and_digest_tampering() -> None:
    result = ranked_documents.rank_hybrid_documents(
        lexical=_component("existing-variant-rrf-k60.v1", ("a", "c")),
        dense=_component("dense-objective-cosine-rrf60.v1", ("b", "c")),
        eligible_candidate_identities=("a", "b", "c"),
    )
    evidence = result.evidence.model_dump(mode="python")

    for field, value in (
        ("top_10_chunk_ids", ("a", "b", "c")),
        ("lexical_lineage_digest", _digest("tampered")),
    ):
        tampered = dict(evidence)
        tampered[field] = value
        with pytest.raises(ValidationError):
            HybridEvidencePackageV1.model_validate(tampered)


def test_fuse_equal_weight_rrf_parameterizes_k_and_keeps_k60_bit_identical() -> None:
    from stock_mates.retrieval.hybrid_fusion import (
        fuse_equal_weight_rrf_v1,
        hybrid_strategy_id_for_rrf_k,
    )

    lexical = ("b", "a", "x")
    dense = ("c", "a", "x")
    baseline = fuse_equal_weight_rrf_v1(lexical, dense)
    assert fuse_equal_weight_rrf_v1(lexical, dense, rrf_k=60) == baseline
    assert fuse_equal_weight_rrf_v1(lexical, dense, rrf_k=60) == ("a", "x", "b", "c")
    differing_lex = ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j")
    differing_dense = ("a", "b", "i", "c", "f")
    assert fuse_equal_weight_rrf_v1(
        differing_lex, differing_dense, rrf_k=10
    ) != fuse_equal_weight_rrf_v1(differing_lex, differing_dense, rrf_k=60)
    assert hybrid_strategy_id_for_rrf_k(10) == "lexical-dense-equal-rrf-k10.v1"
    assert hybrid_strategy_id_for_rrf_k(60) == "lexical-dense-equal-rrf-k60.v1"


def test_product_hybrid_evidence_package_still_rejects_non_60_strategy() -> None:
    from stock_mates.retrieval.hybrid_contracts import HybridStrategyProfileV1

    with pytest.raises(ValidationError):
        HybridStrategyProfileV1(rrf_k=10)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        HybridStrategyProfileV1(strategy_id="lexical-dense-equal-rrf-k10.v1")  # type: ignore[arg-type]
