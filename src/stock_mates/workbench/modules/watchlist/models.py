from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stock_mates.workbench.modules.companies.models import ResearchReportReference


class WatchlistMembership(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    company_name: str | None = None
    is_watchlisted: bool
    eligibility: Literal["eligible", "not_researched", "orphaned"]
    added_at_utc: datetime | None
    report_count: int
    retired_report_count: int
    latest_report: ResearchReportReference | None
    review_status: Literal[
        "not_applicable",
        "unavailable",
        "no_report",
        "baseline_missing",
        "current",
        "updated",
    ]
    latest_report_token: str | None


class WatchlistReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_token: str = Field(
        pattern=r"^research-report\.v1:[0-9a-f]{64}$",
        max_length=96,
    )
