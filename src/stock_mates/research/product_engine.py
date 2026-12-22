"""Shared ready-policy decision for the report planner runtime."""

from __future__ import annotations

from stock_mates.research.policy import (
    QuestionCapabilityV1,
    QuestionPolicyDecisionV1,
    QuestionRouteDispositionV1,
    QuestionRouteReasonCodeV1,
)


def _ready_policy_decision() -> QuestionPolicyDecisionV1:
    return QuestionPolicyDecisionV1(
        disposition=QuestionRouteDispositionV1.READY,
        capabilities=(QuestionCapabilityV1.SEC_NARRATIVE_RESEARCH,),
        reason_code=QuestionRouteReasonCodeV1.SEC_NARRATIVE_RESEARCH_FALLBACK,
    )
