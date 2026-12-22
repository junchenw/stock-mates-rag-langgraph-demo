"""Primary-filing listing for tests that seed a corpus and need its newest filing (#1205)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.research.resolve import normalize_cik
from stock_mates.storage.models import SecPrimaryFilingMetadataV2Row


def list_research_filings(
    session: Session,
    *,
    cik: str,
    limit: int = 3,
    require_latest_10k: bool = False,
) -> list[SecPrimaryFilingMetadataV2Row]:
    rows = list_eligible_primary_filings(session, cik=cik, limit=limit)
    if not require_latest_10k or any(row.form in {"10-K", "10-K/A"} for row in rows):
        return rows
    annual = session.scalar(
        select(SecPrimaryFilingMetadataV2Row)
        .where(
            SecPrimaryFilingMetadataV2Row.cik == normalize_cik(cik),
            SecPrimaryFilingMetadataV2Row.form.in_(("10-K", "10-K/A")),
        )
        .order_by(SecPrimaryFilingMetadataV2Row.acceptance_time.desc())
        .limit(1)
    )
    if annual is None:
        return rows
    selected = [*rows[: max(limit - 1, 0)], annual]
    selected.sort(key=lambda row: row.acceptance_time, reverse=True)
    return selected


def list_eligible_primary_filings(
    session: Session,
    *,
    cik: str,
    limit: int = 3,
) -> list[SecPrimaryFilingMetadataV2Row]:
    normalized = normalize_cik(cik)
    rows = session.scalars(
        select(SecPrimaryFilingMetadataV2Row)
        .where(SecPrimaryFilingMetadataV2Row.cik == normalized)
        .order_by(SecPrimaryFilingMetadataV2Row.acceptance_time.desc())
        .limit(limit)
    ).all()
    return list(rows)
