from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from stock_mates.storage.models import (
    ResearchWatchlistEntry,
    ResearchWatchlistReviewState,
)


class WatchlistRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, symbol: str) -> ResearchWatchlistEntry | None:
        return self._session.get(ResearchWatchlistEntry, symbol)

    def insert_if_absent(
        self,
        *,
        symbol: str,
        added_at_utc: datetime,
    ) -> tuple[ResearchWatchlistEntry, bool]:
        statement = (
            sqlite_insert(ResearchWatchlistEntry)
            .values(symbol=symbol, added_at_utc=added_at_utc)
            .on_conflict_do_nothing(index_elements=[ResearchWatchlistEntry.symbol])
        )
        result = self._session.execute(statement)
        row = self.get(symbol)
        if row is None:
            raise RuntimeError("Watchlist persistence failed.")
        return row, result.rowcount == 1

    def delete(self, symbol: str) -> None:
        self._session.execute(
            delete(ResearchWatchlistEntry).where(
                ResearchWatchlistEntry.symbol == symbol
            )
        )

    def list(
        self,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[ResearchWatchlistEntry], int]:
        total = self._session.scalar(
            select(func.count()).select_from(ResearchWatchlistEntry)
        )
        statement = (
            select(ResearchWatchlistEntry)
            .order_by(
                ResearchWatchlistEntry.added_at_utc.desc(),
                ResearchWatchlistEntry.symbol.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.scalars(statement)), int(total or 0)


class WatchlistReviewRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, symbol: str) -> ResearchWatchlistReviewState | None:
        return self._session.get(ResearchWatchlistReviewState, symbol)

    def upsert(self, *, symbol: str, report_token: str) -> None:
        statement = (
            sqlite_insert(ResearchWatchlistReviewState)
            .values(
                symbol=symbol,
                reviewed_report_token=report_token,
                reviewed_report_id=None,
            )
            .on_conflict_do_update(
                index_elements=[ResearchWatchlistReviewState.symbol],
                set_={
                    "reviewed_report_token": report_token,
                    "reviewed_report_id": None,
                },
            )
        )
        self._session.execute(statement)

    def delete(self, symbol: str) -> None:
        self._session.execute(
            delete(ResearchWatchlistReviewState).where(
                ResearchWatchlistReviewState.symbol == symbol
            )
        )
