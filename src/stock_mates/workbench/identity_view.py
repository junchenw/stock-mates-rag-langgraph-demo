"""Verified company identity as the Workbench views read it; shared by the company-scoped features."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from stock_mates.data.providers.sec_edgar_provider import SEC_SUBMISSIONS_URL
from stock_mates.data.schemas import CompanyIdentity
from stock_mates.storage.models import CompanyIdentityV1Row
from stock_mates.workbench.errors import WorkbenchError


class CompanyIdentityState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["verified", "unavailable", "invalid"]
    reason: str | None = None
    cik: str | None = None
    company_name: str | None = None
    exchanges: list[str] = Field(default_factory=list)
    sic: str | None = None
    sic_description: str | None = None
    fiscal_year_end: str | None = None


_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,15}$")


def normalize_symbol(symbol: str, *, code: str = "company_symbol_invalid") -> str:
    normalized = symbol.strip().upper()
    if not _SYMBOL_PATTERN.fullmatch(normalized):
        raise WorkbenchError(status_code=422, code=code, message=("Symbol is invalid. Use 1 to 16 letters, numbers, dots or dashes, starting with a letter or number."))
    return normalized


def read_identity(
    symbol: str, row: CompanyIdentityV1Row | None
) -> tuple[CompanyIdentity | None, CompanyIdentityState]:
    """The stored identity when it validates and carries SEC Submissions provenance; otherwise a stated state."""
    if row is None:
        return None, CompanyIdentityState(status="unavailable", reason="company_identity_unavailable")
    try:
        identity = CompanyIdentity.model_validate_json(row.identity_json)
    except (ValidationError, ValueError):
        return None, CompanyIdentityState(status="invalid", reason="company_identity_invalid")
    if identity.symbol != symbol or row.symbol != symbol or identity.cik != row.cik:
        return None, CompanyIdentityState(status="invalid", reason="sec_identity_mismatch")
    if (
        identity.metadata.provider != "sec_edgar"
        or identity.metadata.source != "SEC submissions company metadata"
        or identity.metadata.source_url != SEC_SUBMISSIONS_URL.format(cik=identity.cik)
    ):
        return None, CompanyIdentityState(status="invalid", reason="sec_provenance_invalid")
    return identity, CompanyIdentityState(
        status="verified",
        cik=identity.cik,
        company_name=identity.company_name,
        exchanges=list(identity.exchanges),
        sic=identity.sic,
        sic_description=identity.sic_description,
        fiscal_year_end=identity.fiscal_year_end,
    )
