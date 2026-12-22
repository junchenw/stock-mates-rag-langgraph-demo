from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from stock_mates.research.resolve import resolve_symbol_to_cik
from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
from stock_mates.storage.models import CompanyIdentityV1Row
from tests.test_whole_filing_coverage import _issuer_identity


@pytest.fixture
def session(tmp_path):
    engine = create_engine_for_path(tmp_path / "identity.sqlite3")
    init_database(engine)
    with create_session_factory(engine)() as opened:
        yield opened
    engine.dispose()


def _rows(session) -> int:
    return session.scalar(select(func.count()).select_from(CompanyIdentityV1Row))


def test_round_trip_and_unknown_symbol(session):
    repository = CompanyIdentityRepository(session)
    identity = _issuer_identity()
    repository.save(identity)
    assert repository.latest("aapl") == identity
    assert repository.latest("ZZZZ") is None


def test_resave_ignores_fetch_time_and_appends_real_change(session):
    repository = CompanyIdentityRepository(session)
    first = _issuer_identity()
    later = first.model_copy(update={"metadata": first.metadata.model_copy(
        update={"fetched_at": datetime(2026, 9, 1, tzinfo=timezone.utc)})})
    repository.save(first)
    repository.save(later)
    assert _rows(session) == 1
    renamed = first.model_copy(update={"company_name": "Renamed Corp."})
    repository.save(renamed)
    assert _rows(session) == 2
    assert repository.latest("AAPL").company_name == "Renamed Corp."
    repository.save(first)  # A change back is a new latest row, not a lost history.
    assert _rows(session) == 3
    assert repository.latest("AAPL").company_name == first.company_name


def test_corrupt_identity_json_raises_value_error(session):
    CompanyIdentityRepository(session).save(_issuer_identity())
    session.execute(CompanyIdentityV1Row.__table__.update().values(identity_json="{"))
    with pytest.raises(ValueError):
        CompanyIdentityRepository(session).latest("AAPL")


def test_save_then_resolve_returns_the_cik(session):
    assert resolve_symbol_to_cik(session, "AAPL") is None
    CompanyIdentityRepository(session).save(_issuer_identity())
    assert resolve_symbol_to_cik(session, "aapl") == "0000999001"


def test_rolled_back_run_stores_no_identity(session):
    CompanyIdentityRepository(session).save(_issuer_identity())
    session.rollback()
    assert resolve_symbol_to_cik(session, "AAPL") is None
