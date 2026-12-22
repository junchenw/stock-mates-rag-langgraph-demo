from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.models import Sec8KEventRow, SecFilingMetadataRow


_CIK_RE = re.compile(r"^[0-9]{1,10}$")


def normalize_cik(value: str) -> str:
    digits = value.strip()
    if not _CIK_RE.fullmatch(digits):
        raise ValueError("cik must be numeric")
    return digits.zfill(10)


def resolve_symbol_to_cik(session: Session, symbol: str) -> str | None:
    """Resolve a ticker to a CIK using only persisted local evidence."""

    normalized = symbol.strip().upper()
    if not normalized:
        return None

    metadata_cik = session.scalar(
        select(SecFilingMetadataRow.cik)
        .where(SecFilingMetadataRow.symbol_alias == normalized)
        .order_by(SecFilingMetadataRow.acceptance_time.desc())
        .limit(1)
    )
    if metadata_cik:
        return normalize_cik(metadata_cik)

    event_cik = session.scalar(
        select(Sec8KEventRow.cik)
        .where(Sec8KEventRow.symbol_alias == normalized)
        .order_by(Sec8KEventRow.acceptance_time.desc())
        .limit(1)
    )
    if event_cik:
        return normalize_cik(event_cik)

    try:
        identity = CompanyIdentityRepository(session).latest(normalized)
    except ValueError:
        return None
    return None if identity is None else normalize_cik(identity.cik)
