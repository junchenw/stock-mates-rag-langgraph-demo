from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from stock_mates.research.contracts import build_policy_approved_knowledge_scope
from stock_mates.research.policy import (
    QuestionCapabilityV1,
    QuestionPolicyDecisionV1,
    QuestionRouteDispositionV1,
    QuestionRouteReasonCodeV1,
)


def _need(objective: str, *, concept: str) -> AtomicInformationNeed:
    return build_atomic_information_need(
        objective=objective,
        semantic_kind="operating_driver",
        concepts=(concept,),
        aliases=(),
        requested_metrics=("revenue",),
        requested_comparisons=("year_over_year",),
        time_expressions=("FY2025",),
        filing_hints=("10-K",),
        section_hints=("MD&A",),
        limitations=("SEC filings only",),
    )


def test_approved_scope_rejects_ready_non_narrative_policy() -> None:
    decision = QuestionPolicyDecisionV1(
        disposition=QuestionRouteDispositionV1.READY,
        capabilities=(QuestionCapabilityV1.FINANCIAL_CALCULATION,),
        reason_code=QuestionRouteReasonCodeV1.FINANCIAL_CALCULATION_SELECTED,
    )

    with pytest.raises(ValidationError, match="not ready SEC narrative research"):
        build_policy_approved_knowledge_scope(
            policy_decision=decision,
            subject_id="0000999001",
            source_ids=("sec-edgar",),
            allowed_filing_forms=("10-K",),
            cutoff_at="2026-08-26T00:00:00.000000Z",
            allowed_answer_form="evidence_backed_narrative",
            source_policy_id="sec-grounded-research",
            source_policy_review_version="v1",
            source_policy_digest="3" * 64,
        )


def test_contract_source_avoids_forbidden_runtime_dependencies() -> None:
    source = Path("src/stock_mates/research/contracts.py").read_text(encoding="utf-8")

    assert "stock_mates.evaluation" not in source
    assert "stock_mates.storage" not in source
    assert "LLMClient" not in source
    assert "default=str" not in source
