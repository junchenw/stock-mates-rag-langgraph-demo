from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator


class QuestionCapabilityV1(StrEnum):
    FINANCIAL_CALCULATION = "financial_calculation"
    SEC_FILING_SUMMARY = "sec_filing_summary"
    SEC_NARRATIVE_RESEARCH = "sec_narrative_research"


class QuestionRouteDispositionV1(StrEnum):
    READY = "ready"
    CLARIFICATION_REQUIRED = "clarification_required"
    CAPABILITY_UNAVAILABLE = "capability_unavailable"


class QuestionRouteReasonCodeV1(StrEnum):
    FINANCIAL_CALCULATION_SELECTED = "question_financial_calculation_selected"
    SEC_FILING_SUMMARY_SELECTED = "question_sec_filing_summary_selected"
    SEC_NARRATIVE_RESEARCH_FALLBACK = "question_sec_narrative_research_fallback"
    FILING_FORM_REQUIRED = "question_filing_form_required"
    MULTIPLE_CAPABILITIES = "question_multiple_capabilities"
    FINANCIAL_SELECTOR_INVALID = "question_financial_selector_invalid"
    NEWS_CAPABILITY_UNAVAILABLE = "question_news_capability_unavailable"
    SOCIAL_CAPABILITY_UNAVAILABLE = "question_social_capability_unavailable"
    MACRO_CAPABILITY_UNAVAILABLE = "question_macro_capability_unavailable"
    SEC_FORM_CAPABILITY_UNAVAILABLE = "question_sec_form_capability_unavailable"
    QUESTION_UNDERSTANDING_CONTROL_INVALID = "question_understanding_control_invalid"
    QUESTION_UNDERSTANDING_EXECUTION_AUTHORITY_REJECTED = (
        "question_understanding_execution_authority_rejected"
    )
    QUESTION_UNDERSTANDING_UNSAFE = "question_understanding_unsafe"


class QuestionPolicyDecisionV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["question-policy-decision.v1"] = "question-policy-decision.v1"
    disposition: QuestionRouteDispositionV1
    capabilities: tuple[QuestionCapabilityV1, ...]
    reason_code: QuestionRouteReasonCodeV1

    @model_validator(mode="after")
    def _validate_shape(self) -> "QuestionPolicyDecisionV1":
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("capabilities must be unique")
        if self.disposition is QuestionRouteDispositionV1.READY:
            if len(self.capabilities) != 1:
                raise ValueError("ready decision requires one capability")
        elif self.disposition is QuestionRouteDispositionV1.CAPABILITY_UNAVAILABLE:
            if self.capabilities:
                raise ValueError("unavailable decision cannot carry capabilities")
        return self
