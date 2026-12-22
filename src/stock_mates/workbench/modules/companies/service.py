from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.data.schemas import CompanyIdentity
from stock_mates.report_preparation_store import PreparationStoreError, read_selection
from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.models import (
    AnnualFundamentalObservationRow,
    CompanyIdentityV1Row,
    QuarterlyFundamentalObservationRow,
    QuarterlyKeyMetricObservationRow,
)
from stock_mates.workbench.identity_view import normalize_symbol, read_identity
from stock_mates.workbench.modules.companies.models import (
    CompanyPreparationState,
    CompanyReportState,
    CompanySummary,
    ResearchReportReference,
)

def supported_reports(items: list[dict]) -> list[dict]:
    """Receipts whose format is current; others are retired formats."""
    return [item for item in items if item["eligibility"] != "unsupported_schema"]


def latest_report_reference(items: list[dict]) -> ResearchReportReference | None:
    current = supported_reports(items)
    if not current:
        return None
    newest = max(current, key=lambda item: (item["generated_at"] or "", item["report_ref"]))
    return ResearchReportReference(
        report_ref=newest["report_ref"],
        generated_at=newest["generated_at"],
        evidence_cutoff=newest["evidence_cutoff"],
    )


class CompanyService:
    def __init__(
        self,
        session: Session,
        receipt_reader: object | None = None,
        external_root: Path | None = None,
        report_generation_configured: bool = False,
    ) -> None:
        self._session = session
        self._identities = CompanyIdentityRepository(session)
        self._receipt_reader = receipt_reader
        self._external_root = external_root
        self._generation_configured = report_generation_configured

    def list(self, *, limit: int, offset: int) -> tuple[list[CompanySummary], int]:
        rows, total = self._identities.list_latest_rows(limit=limit, offset=offset)
        by_symbol = {row.symbol: row for row in rows}
        summaries = self._summaries([row.symbol for row in rows], by_symbol)
        return [summaries[row.symbol] for row in rows], total

    def get(self, symbol: str) -> CompanySummary:
        return self.summaries([normalize_symbol(symbol)])[symbol.strip().upper()]

    def summaries(self, symbols: list[str]) -> dict[str, CompanySummary]:
        return self._summaries(symbols, self._identities.latest_rows(symbols) if symbols else {})

    def _summaries(
        self, symbols: list[str], rows: dict[str, CompanyIdentityV1Row]
    ) -> dict[str, CompanySummary]:
        if not symbols:
            return {}
        identities = {symbol: read_identity(symbol, rows.get(symbol)) for symbol in symbols}
        reports = self._reports(symbols, {symbol: identities[symbol][0] for symbol in symbols})
        stored = self._stored_financials(symbols)
        return {
            symbol: CompanySummary(
                symbol=symbol,
                identity=identities[symbol][1],
                reports=reports[symbol],
                preparation=self._preparation(identities[symbol][0]),
                financial_observations="present" if symbol in stored else "absent",
                report_generation_configured=self._generation_configured,
            )
            for symbol in symbols
        }

    def _reports(
        self, symbols: list[str], identities: dict[str, CompanyIdentity | None]
    ) -> dict[str, CompanyReportState]:
        catalog = getattr(self._receipt_reader, "catalog_many", None)
        if catalog is None:
            return {symbol: CompanyReportState(status="not_configured") for symbol in symbols}
        found, failed, ciks = catalog(symbols)
        result: dict[str, CompanyReportState] = {}
        for symbol in symbols:
            if symbol in failed:
                result[symbol] = CompanyReportState(status="integrity_failed")
                continue
            identity = identities[symbol]
            # A receipt names its issuer's CIK; a reused ticker must not inherit another issuer's reports.
            items = [
                item for reference, item in found.get(symbol, {}).items()
                if identity is None or ciks[symbol].get(reference) == identity.cik
            ]
            current = len(supported_reports(items))
            retired = len(items) - current
            result[symbol] = CompanyReportState(
                status="available" if current else "retired_only" if retired else "none",
                report_count=current,
                retired_report_count=retired,
                latest=latest_report_reference(items),
            )
        return result

    def _preparation(self, identity: CompanyIdentity | None) -> CompanyPreparationState:
        if self._external_root is None:
            return CompanyPreparationState(status="not_configured")
        if identity is None:
            return CompanyPreparationState(status="none")
        try:
            selection = read_selection(self._external_root, identity.cik)
        except PreparationStoreError:
            return CompanyPreparationState(status="invalid")
        if selection is None:
            return CompanyPreparationState(status="none")
        return CompanyPreparationState(
            status="prepared", cutoff=selection.cutoff, published_at=selection.published_at
        )

    def _stored_financials(self, symbols: list[str]) -> set[str]:
        found: set[str] = set()
        for model in (
            AnnualFundamentalObservationRow,
            QuarterlyFundamentalObservationRow,
            QuarterlyKeyMetricObservationRow,
        ):
            found.update(self._session.scalars(select(model.symbol).where(model.symbol.in_(symbols)).distinct()))
        return found
