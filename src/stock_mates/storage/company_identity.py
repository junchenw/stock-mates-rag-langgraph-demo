from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stock_mates.data.schemas import CompanyIdentity
from stock_mates.storage.models import CompanyIdentityV1Row, CompanyListHiddenRow


def _comparable(identity: CompanyIdentity) -> dict[str, object]:
    payload = identity.model_dump(mode="json")
    payload["metadata"].pop("fetched_at", None)
    return payload


class CompanyIdentityRepository:
    """Append-only verified company identities, read independently of generated reports."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _latest_row(self, symbol: str) -> CompanyIdentityV1Row | None:
        return self.session.scalar(
            select(CompanyIdentityV1Row)
            .where(CompanyIdentityV1Row.symbol == symbol.strip().upper())
            .order_by(CompanyIdentityV1Row.id.desc())
            .limit(1)
        )

    def latest_rows(self, symbols: list[str]) -> dict[str, CompanyIdentityV1Row]:
        """Newest stored row per symbol; callers validate the identity JSON."""
        newest = (
            select(func.max(CompanyIdentityV1Row.id))
            .where(CompanyIdentityV1Row.symbol.in_(symbols))
            .group_by(CompanyIdentityV1Row.symbol)
        )
        rows = self.session.scalars(select(CompanyIdentityV1Row).where(CompanyIdentityV1Row.id.in_(newest)))
        return {row.symbol: row for row in rows}

    def list_latest_rows(self, *, limit: int, offset: int) -> tuple[list[CompanyIdentityV1Row], int]:
        # Removed companies stay stored and reachable by symbol; only the list leaves them out (#1404).
        newest = (
            select(func.max(CompanyIdentityV1Row.id))
            .where(CompanyIdentityV1Row.symbol.not_in(select(CompanyListHiddenRow.symbol)))
            .group_by(CompanyIdentityV1Row.symbol)
        )
        total = self.session.scalar(select(func.count()).select_from(newest.subquery()))
        rows = self.session.scalars(
            select(CompanyIdentityV1Row)
            .where(CompanyIdentityV1Row.id.in_(newest))
            .order_by(CompanyIdentityV1Row.symbol)
            .limit(limit)
            .offset(offset)
        )
        return list(rows), int(total or 0)

    def latest(self, symbol: str) -> CompanyIdentity | None:
        row = self._latest_row(symbol)
        return None if row is None else CompanyIdentity.model_validate_json(row.identity_json)

    def save(self, identity: CompanyIdentity) -> None:
        row = self._latest_row(identity.symbol)
        if row is not None:
            try:
                if _comparable(CompanyIdentity.model_validate_json(row.identity_json)) == _comparable(identity):
                    return
            except ValueError:
                pass
        self.session.add(
            CompanyIdentityV1Row(
                symbol=identity.symbol,
                cik=identity.cik,
                identity_json=json.dumps(identity.model_dump(mode="json"), sort_keys=True),
            )
        )
        self.session.flush()
