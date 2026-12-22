"""Company list and detail views built on verified identity, preparation and receipts."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.workbench.identity_view import CompanyIdentityState


class ResearchReportReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_ref: str
    generated_at: str
    evidence_cutoff: str


class CompanyReportState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["none", "available", "retired_only", "integrity_failed", "not_configured"]
    report_count: int = 0
    retired_report_count: int = 0
    latest: ResearchReportReference | None = None


class CompanyPreparationState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["none", "prepared", "invalid", "not_configured"]
    cutoff: str | None = None
    published_at: str | None = None


class CompanySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    identity: CompanyIdentityState
    reports: CompanyReportState
    preparation: CompanyPreparationState
    financial_observations: Literal["present", "absent"]
    # True only when this workbench can start report runs; the page disables Generate otherwise (#1400).
    report_generation_configured: bool
    # The SEC ticker check; set only on the company detail route when nothing about the company is stored.
    ticker_check: Literal["listed", "could_not_check"] | None = None
