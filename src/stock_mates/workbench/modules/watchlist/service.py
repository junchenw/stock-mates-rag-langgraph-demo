from __future__ import annotations

import hmac
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from stock_mates.storage.models import ResearchWatchlistEntry
from stock_mates.workbench.dependencies import Clock
from stock_mates.workbench.errors import WorkbenchError
from stock_mates.workbench.modules.companies.models import CompanySummary
from stock_mates.workbench.identity_view import normalize_symbol as _normalize
from stock_mates.workbench.modules.companies.service import CompanyService
from stock_mates.workbench.modules.watchlist.identity import (
    build_report_review_token,
    is_supported_report_review_token,
)
from stock_mates.workbench.modules.watchlist.models import WatchlistMembership
from stock_mates.workbench.modules.watchlist.repository import (
    WatchlistRepository,
    WatchlistReviewRepository,
)


def normalize_symbol(symbol: str) -> str:
    return _normalize(symbol, code="watchlist_symbol_invalid")


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


class WatchlistService:
    """Watchlist membership over verified company identity; review tracks the latest Generate Report receipt."""

    def __init__(
        self,
        session: Session,
        clock: Clock,
        receipt_reader: object | None = None,
        external_root: Path | None = None,
    ) -> None:
        self._watchlist = WatchlistRepository(session)
        self._reviews = WatchlistReviewRepository(session)
        self._companies = CompanyService(session, receipt_reader, external_root)
        self._clock = clock

    def get(self, symbol: str) -> WatchlistMembership:
        normalized = normalize_symbol(symbol)
        return self._membership(normalized, self._watchlist.get(normalized))

    def list(self, *, limit: int, offset: int) -> tuple[list[WatchlistMembership], int]:
        rows, total = self._watchlist.list(limit=limit, offset=offset)
        companies = self._companies.summaries([row.symbol for row in rows])
        return [self._membership(row.symbol, row, companies[row.symbol]) for row in rows], total

    def add(self, symbol: str) -> tuple[WatchlistMembership, bool]:
        normalized = normalize_symbol(symbol)
        existing = self._watchlist.get(normalized)
        if existing is not None:
            return self._membership(normalized, existing), False
        company = self._companies.get(normalized)
        if company.identity.status != "verified":
            raise WorkbenchError(
                status_code=409,
                code="watchlist_symbol_ineligible",
                message="Generate a report for this company before adding it to the watchlist.",
            )
        row, created = self._watchlist.insert_if_absent(
            symbol=normalized,
            added_at_utc=_utc_naive(self._clock()),
        )
        if created and company.reports.latest is not None:
            self._reviews.upsert(
                symbol=normalized,
                report_token=build_report_review_token(company.reports.latest.report_ref),
            )
        return self._membership(normalized, row, company), created

    def remove(self, symbol: str) -> None:
        normalized = normalize_symbol(symbol)
        self._reviews.delete(normalized)
        self._watchlist.delete(normalized)

    def acknowledge(self, symbol: str, report_token: str) -> WatchlistMembership:
        normalized = normalize_symbol(symbol)
        entry = self._watchlist.get(normalized)
        if entry is None:
            raise WorkbenchError(
                status_code=409,
                code="watchlist_membership_required",
                message="Add this company to the watchlist before reviewing it.",
            )
        company = self._companies.get(normalized)
        latest = company.reports.latest
        if company.identity.status != "verified" or latest is None:
            raise WorkbenchError(
                status_code=409,
                code="watchlist_report_unavailable",
                message="The latest report is unavailable.",
            )
        current_token = build_report_review_token(latest.report_ref)
        if not hmac.compare_digest(report_token, current_token):
            raise WorkbenchError(
                status_code=409,
                code="watchlist_report_changed",
                message="The latest report changed. Refresh the watchlist and try again.",
            )
        self._reviews.upsert(symbol=normalized, report_token=current_token)
        return self._membership(normalized, entry, company)

    def _membership(
        self,
        symbol: str,
        entry: ResearchWatchlistEntry | None,
        company: CompanySummary | None = None,
    ) -> WatchlistMembership:
        company = company or self._companies.get(symbol)
        if company.identity.status != "verified":
            return WatchlistMembership(
                symbol=symbol,
                is_watchlisted=entry is not None,
                eligibility="orphaned" if entry is not None else "not_researched",
                added_at_utc=entry.added_at_utc if entry is not None else None,
                report_count=0,
                retired_report_count=0,
                latest_report=None,
                review_status="unavailable" if entry is not None else "not_applicable",
                latest_report_token=None,
            )
        latest = company.reports.latest
        token = build_report_review_token(latest.report_ref) if latest is not None else None
        base = dict(
            symbol=symbol,
            company_name=company.identity.company_name,
            is_watchlisted=entry is not None,
            eligibility="eligible",
            added_at_utc=entry.added_at_utc if entry is not None else None,
            report_count=company.reports.report_count,
            retired_report_count=company.reports.retired_report_count,
            latest_report=latest,
            latest_report_token=token if entry is not None else None,
        )
        if entry is None:
            return WatchlistMembership(**{**base, "latest_report_token": None}, review_status="not_applicable")
        if company.reports.status in {"integrity_failed", "not_configured"}:
            return WatchlistMembership(**{**base, "latest_report_token": None}, review_status="unavailable")
        if latest is None:
            return WatchlistMembership(**base, review_status="no_report")
        review = self._reviews.get(symbol)
        if review is None or not is_supported_report_review_token(review.reviewed_report_token):
            status = "baseline_missing"
        elif hmac.compare_digest(review.reviewed_report_token, token):
            status = "current"
        else:
            status = "updated"
        return WatchlistMembership(**base, review_status=status)
