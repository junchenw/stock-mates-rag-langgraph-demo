from __future__ import annotations


from stock_mates.research.contracts import (
    PolicyApprovedKnowledgeScopeV2,
    build_policy_approved_knowledge_scope,
)
from stock_mates.research.policy import (
    QuestionCapabilityV1,
    QuestionPolicyDecisionV1,
    QuestionRouteDispositionV1,
    QuestionRouteReasonCodeV1,
)


def _narrative_decision() -> QuestionPolicyDecisionV1:
    return QuestionPolicyDecisionV1(
        disposition=QuestionRouteDispositionV1.READY,
        capabilities=(QuestionCapabilityV1.SEC_NARRATIVE_RESEARCH,),
        reason_code=QuestionRouteReasonCodeV1.SEC_NARRATIVE_RESEARCH_FALLBACK,
    )


def _need(objective: str, period: str) -> AtomicInformationNeed:
    return build_atomic_information_need(
        objective=objective,
        semantic_kind="narrative",
        concepts=("revenue",),
        time_expressions=(period,),
    )


def _scope(
    understanding: QuestionUnderstanding,
    *,
    answer_form: str = "narrative",
    periods: tuple[str, ...] = ("fy2025",),
) -> PolicyApprovedKnowledgeScopeV2:
    return build_policy_approved_knowledge_scope_v2(
        question_understanding_digest=understanding.understanding_digest,
        policy_decision=_narrative_decision(),
        subject_id="0000999001",
        source_ids=("sec-edgar",),
        allowed_filing_forms=("10-K", "10-Q"),
        cutoff_at="2026-08-31T00:00:00.000000Z",
        allowed_answer_form=answer_form,
        source_policy_id="sec-grounded-research",
        source_policy_review_version="v1",
        source_policy_digest="2" * 64,
        period_expressions=periods,
    )


def test_v1_scope_serialization_and_digest_remain_unchanged() -> None:
    scope = build_policy_approved_knowledge_scope(
        policy_decision=_narrative_decision(),
        subject_id="0000999001",
        source_ids=("sec-edgar",),
        allowed_filing_forms=("10-K", "10-Q"),
        period_expressions=("fy2025",),
        cutoff_at="2026-08-31T00:00:00.000000Z",
        allowed_answer_form="narrative",
        source_policy_id="sec-grounded-research",
        source_policy_review_version="v1",
        source_policy_digest="2" * 64,
    )

    assert scope.schema_version == "policy-approved-knowledge-scope.v1"
    assert scope.scope_digest == (
        "ed2072e7bde43de3767e76f2379dec7e7f59b363f0a042e83c1eb449719beba0"
    )
