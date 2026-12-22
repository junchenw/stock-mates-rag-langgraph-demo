"""The saved report journey a planner-led receipt embeds (research-journey.v2, #1349: the report alone)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SavedResearchJourneyV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["research-journey.v2"]
    conversation_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    root_answer_id: str
    root_artifact_digest: str
    symbol: str
    subject_id: str
    evidence_cutoff: str
    root_answer: dict
    journey_digest: str
