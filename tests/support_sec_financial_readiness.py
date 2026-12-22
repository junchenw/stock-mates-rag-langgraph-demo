"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from sqlalchemy.orm import Session
from stock_mates.research.sec_freshness_preflight import LocalReadinessV1
from stock_mates.research.sec_freshness_preflight import SecFreshnessPreflightV1
from stock_mates.sec_financial_readiness import financial_readiness


def with_financial_readiness(
    local: LocalReadinessV1, session: Session, *, symbol: str, preflight: SecFreshnessPreflightV1,
) -> LocalReadinessV1:
    """Fill the preflight's ``financial_observations_present`` from stored rows."""
    readiness = financial_readiness(session, symbol=symbol, preflight=preflight)
    return local.model_copy(update={"financial_observations_present": readiness.ready})
