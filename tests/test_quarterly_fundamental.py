from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from stock_mates.data.schemas import (
    ProviderMetadata,
    QuarterlyFundamentalMetric,
)
from stock_mates.financials import resolve_sec_fundamental_policy
from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.storage.db import (
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.quarterly_fundamental import (
    QuarterlyFundamentalRepository,
)


def _metric(
    *,
    observation_kind: str = "direct_quarter",
    fiscal_year: int = 2026,
    fiscal_period: str = "Q1",
    value: str = "100",
    fetched_at: datetime = datetime(2026, 8, 1, 8, 0),
    form_type: str = "10-Q",
    frame: str | None = None,
    start_date: date = date(2025, 10, 1),
    end_date: date = date(2025, 12, 30),
    filed_date: date = date(2026, 2, 1),
    accession_number: str = "0000999001-26-000001",
    metric: str = "revenues",
    tag: str = "Revenues",
    inclusive_duration_days: int | None = None,
) -> QuarterlyFundamentalMetric:
    duration = (end_date - start_date).days + 1
    return QuarterlyFundamentalMetric(
        symbol="AAPL",
        cik="0000999001",
        metric=metric,
        taxonomy="us-gaap",
        tag=tag,
        label="Revenue",
        value=Decimal(value),
        unit="USD",
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        form_type=form_type,
        filed_date=filed_date,
        start_date=start_date,
        end_date=end_date,
        accession_number=accession_number,
        frame=frame,
        metadata=ProviderMetadata(
            provider="sec_edgar",
            source="SEC companyfacts",
            source_url=(
                "https://data.sec.gov/api/xbrl/companyfacts/"
                "CIK0000999001.json"
            ),
            fetched_at=fetched_at,
        ),
        observation_kind=observation_kind,
        inclusive_duration_days=(
            duration if inclusive_duration_days is None else inclusive_duration_days
        ),
    )


def _q3_ytd_metric(**updates: object) -> QuarterlyFundamentalMetric:
    values: dict[str, object] = {
        "observation_kind": "q3_ytd",
        "fiscal_period": "Q3",
        "start_date": date(2025, 10, 1),
        "end_date": date(2026, 6, 30),
        "filed_date": date(2026, 8, 1),
        "accession_number": "0000999001-26-000003",
    }
    values.update(updates)
    return _metric(**values)


def _repository(tmp_path):
    engine = create_engine_for_path(tmp_path / "quarterly.sqlite3")
    init_database(engine)
    session = create_session_factory(engine)()
    return session, QuarterlyFundamentalRepository(session)


def test_typed_contract_requires_classified_duration_and_q3_ytd_shape() -> None:
    direct = _metric()
    assert direct.observation_kind == "direct_quarter"
    assert direct.inclusive_duration_days == 91

    ytd = _q3_ytd_metric()
    assert ytd.observation_kind == "q3_ytd"
    assert ytd.fiscal_year == 2026
    assert ytd.inclusive_duration_days == 273

    with pytest.raises(ValueError, match="duration"):
        _metric(inclusive_duration_days=90)

    with pytest.raises(ValueError, match="Q3 year-to-date"):
        _metric(
            observation_kind="q3_ytd",
            fiscal_period="Q2",
            start_date=date(2025, 10, 1),
            end_date=date(2026, 6, 30),
        )


def test_repository_reuses_exact_observation_without_fetch_time_identity(
    tmp_path,
) -> None:
    session, repository = _repository(tmp_path)
    first = repository.save(
        _metric(fetched_at=datetime(2026, 8, 1, 8, 0)),
        source_policy=resolve_sec_fundamental_policy(),
    )
    repeated = repository.save(
        _metric(fetched_at=datetime(2026, 8, 2, 9, 0)),
        source_policy=resolve_sec_fundamental_policy(),
    )
    session.commit()

    assert repeated.observation_id == first.observation_id
    assert repeated.first_fetched_at == datetime(2026, 8, 1, 8, 0)
    assert '"fetched_at"' not in first.observation_json
    assert first.observation_kind == "direct_quarter"
    assert first.fiscal_year == 2026
    assert first.fiscal_period == "Q1"
    assert first.inclusive_duration_days == 91


def test_repository_treats_sec_frame_as_optional_provenance(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = resolve_sec_fundamental_policy()
    first = repository.save(
        _metric(frame="CY2026Q2"),
        source_policy=policy,
    )
    repeated = repository.save(
        _metric(frame="CY2026Q3", fetched_at=datetime(2026, 8, 2, 9, 0)),
        source_policy=policy,
    )
    session.commit()

    assert repeated.observation_id == first.observation_id
    assert len(repository.list_for_symbol("AAPL")) == 1
    assert first.observation_json.count('"frame"') == 1


def test_repository_persists_direct_and_q3_ytd_as_distinct_raw_observations(
    tmp_path,
) -> None:
    session, repository = _repository(tmp_path)
    policy = resolve_sec_fundamental_policy()
    direct = repository.save(_metric(), source_policy=policy)
    ytd = repository.save(_q3_ytd_metric(), source_policy=policy)
    session.commit()

    rows = repository.list_for_symbol("aapl")
    assert {row.observation_id for row in rows} == {
        direct.observation_id,
        ytd.observation_id,
    }
    assert {(row.observation_kind, row.fiscal_period) for row in rows} == {
        ("direct_quarter", "Q1"),
        ("q3_ytd", "Q3"),
    }


def test_repository_rejects_equal_ranked_fact_conflict(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = resolve_sec_fundamental_policy()
    repository.save(_metric(value="100"), source_policy=policy)

    with pytest.raises(ValueError, match="conflict"):
        repository.save(
            _metric(value="101", accession_number="0000999001-26-000099"),
            source_policy=policy,
        )


@pytest.mark.parametrize(
    "replacement",
    (
        {"fiscal_year": 2025},
        {"fiscal_period": "Q2"},
    ),
)
def test_repository_rejects_equal_ranked_classification_conflict(
    tmp_path,
    replacement: dict[str, object],
) -> None:
    session, repository = _repository(tmp_path)
    policy = resolve_sec_fundamental_policy()
    repository.save(_metric(value="100"), source_policy=policy)

    with pytest.raises(ValueError, match="conflict"):
        repository.save(
            _metric(value="100", accession_number="0000999001-26-000099", **replacement),
            source_policy=policy,
        )


@pytest.mark.parametrize(
    ("field", "replacement"),
    (
        ("observation_kind", "q3_ytd"),
        ("fiscal_year", 2025),
        ("fiscal_period", "Q2"),
        ("inclusive_duration_days", 90),
        ("period_start", date(2025, 10, 2)),
        ("period_end", date(2025, 12, 29)),
        ("filed_date", date(2026, 2, 2)),
        ("accession_number", "tampered-accession"),
        ("source_policy_id", "tampered-policy"),
    ),
)
def test_exact_load_verifies_classification_and_lineage_columns(
    tmp_path,
    field: str,
    replacement: object,
) -> None:
    session, repository = _repository(tmp_path)
    row = repository.save(
        _metric(), source_policy=resolve_sec_fundamental_policy()
    )
    session.commit()
    setattr(row, field, replacement)
    session.commit()

    with pytest.raises(ValueError, match="integrity failed"):
        repository.load_exact((row.observation_id,))


def test_repository_rejects_blocked_policy(tmp_path) -> None:
    _, repository = _repository(tmp_path)
    blocked = resolve_sec_fundamental_policy().model_copy(
        update={"storage": PolicyDecision.PROHIBITED}
    )

    with pytest.raises(ValueError, match="not permitted"):
        repository.save(_metric(), source_policy=blocked)


def test_sec_quarterly_observation_is_saved_and_listed(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "pipeline.sqlite3")
    init_database(engine)
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        QuarterlyFundamentalRepository(session).save(
            _metric(), source_policy=resolve_sec_fundamental_policy()
        )
        session.commit()
        rows = QuarterlyFundamentalRepository(session).list_for_symbol("AAPL")

    assert len(rows) == 1
    assert rows[0].metric == "revenues"
    assert rows[0].observation_kind == "direct_quarter"
    assert rows[0].fiscal_year == 2026


def test_exact_load_refuses_duplicate_or_unknown_ids(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    row = repository.save(_metric(), source_policy=resolve_sec_fundamental_policy())
    session.commit()
    for ids in ((row.observation_id, row.observation_id), ("unknown-observation",)):
        with pytest.raises(ValueError, match="integrity failed"):
            repository.load_exact(ids)
