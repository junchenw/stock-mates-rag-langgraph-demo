"""The versioned projection of a verified report's root answer (integrated-research-answer.v1, the only one since
#1349 retired the grounded-answer and whole-filing-summary formats)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class IntegratedResearchCitationView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation_type: Literal["integrated_research"] = "integrated_research"
    citation_id: str
    access_class: Literal[
        "structured_observations", "ranked_documents", "complete_document_coverage"
    ]
    need_id: str
    evidence: dict


class IntegratedResearchClaimView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str
    text: str
    citation_ids: list[str]


class IntegratedResearchAnswerSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer_id: str
    schema_version: Literal["integrated-research-answer.v1"] = (
        "integrated-research-answer.v1"
    )
    symbol: str
    question: str
    status: str
    recorded_at: str
    limitation_count: int
    citation_count: int


class IntegratedResearchAnswerDetail(IntegratedResearchAnswerSummary):
    answer_text: str
    subject_id: str
    citations: list[IntegratedResearchCitationView]
    claims: list[IntegratedResearchClaimView]
    limitations: list[str]
    artifact_digest: str
