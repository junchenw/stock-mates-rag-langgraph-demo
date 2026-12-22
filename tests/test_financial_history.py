from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from stock_mates.data.schemas import FundamentalMetric, ProviderMetadata
from stock_mates.retrieval.catalog import build_static_registry
from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.storage.db import (
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.fundamental_history import AnnualFundamentalRepository


def _policy():
    return next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )


def _metric(
    *,
    fetched_at: datetime,
    value: str = "100",
    tag: str = "Revenues",
    fiscal_year: int = 2025,
    start_date: date = date(2024, 10, 1),
    end_date: date = date(2025, 9, 30),
    filed_date: date = date(2025, 11, 1),
    form_type: str = "10-K",
    accession_number: str = "0000999001-25-000001",
    metric: str = "revenues",
    unit: str = "USD",
) -> FundamentalMetric:
    return FundamentalMetric(
        symbol="AAPL",
        cik="0000999001",
        metric=metric,
        taxonomy="us-gaap",
        tag=tag,
        label="Revenue",
        value=Decimal(value),
        unit=unit,
        fiscal_year=fiscal_year,
        fiscal_period="FY",
        form_type=form_type,
        filed_date=filed_date,
        start_date=start_date,
        end_date=end_date,
        accession_number=accession_number,
        frame=f"CY{fiscal_year}",
        metadata=ProviderMetadata(
            provider="sec_edgar",
            source="SEC companyfacts",
            source_url=(
                "https://data.sec.gov/api/xbrl/companyfacts/"
                "CIK0000999001.json"
            ),
            fetched_at=fetched_at,
        ),
    )


def _repository(tmp_path):
    engine = create_engine_for_path(tmp_path / "history.sqlite3")
    init_database(engine)
    session = create_session_factory(engine)()
    return session, AnnualFundamentalRepository(session)


def test_observation_identity_excludes_fetch_time_and_persists_policy_lineage(
    tmp_path,
) -> None:
    session, repository = _repository(tmp_path)
    first = repository.save(
        _metric(fetched_at=datetime(2026, 8, 1, 8, 0)),
        source_policy=_policy(),
    )
    repeated = repository.save(
        _metric(fetched_at=datetime(2026, 8, 2, 9, 30)),
        source_policy=_policy(),
    )
    session.commit()

    assert repeated.observation_id == first.observation_id
    assert len(repository.list_for_symbol("AAPL")) == 1
    assert first.first_fetched_at == datetime(2026, 8, 1, 8, 0)
    assert '"fetched_at"' not in first.observation_json
    assert '"policy_id":"sec-edgar.public-data"' in first.source_policy_json
    assert '"policy_review_version":"3"' in first.source_policy_json
    assert len(first.source_policy_digest) == 64


def test_policy_version_is_part_of_observation_identity(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    metric = _metric(fetched_at=datetime(2026, 8, 1, 8, 0))
    first = repository.save(metric, source_policy=_policy())
    changed_policy = _policy().model_copy(update={"policy_review_version": "4"})
    second = repository.save(metric, source_policy=changed_policy)
    session.commit()

    assert second.observation_id != first.observation_id
    assert len(repository.list_for_symbol("AAPL")) == 2


def test_repository_rejects_policy_that_does_not_allow_storage(tmp_path) -> None:
    _, repository = _repository(tmp_path)
    blocked_policy = _policy().model_copy(
        update={"storage": PolicyDecision.PROHIBITED}
    )

    with pytest.raises(ValueError, match="not permitted"):
        repository.save(
            _metric(fetched_at=datetime(2026, 8, 1, 8, 0)),
            source_policy=blocked_policy,
        )


def test_repository_revalidates_annual_shape_and_sec_provenance(tmp_path) -> None:
    _, repository = _repository(tmp_path)
    fetched_at = datetime(2026, 8, 1, 8, 0)
    valid = _metric(fetched_at=fetched_at)
    invalid_metrics = (
        valid.model_copy(update={"form_type": "10-Q"}),
        valid.model_copy(update={"start_date": date(2024, 11, 6)}),
        valid.model_copy(update={"tag": "UnsupportedRevenueTag"}),
        valid.model_copy(
            update={
                "metadata": valid.metadata.model_copy(
                    update={"source": "unapproved source"}
                )
            }
        ),
    )

    for metric in invalid_metrics:
        with pytest.raises(ValueError, match="invalid"):
            repository.save(metric, source_policy=_policy())


def test_shared_series_calculator_owns_exact_changes(tmp_path) -> None:
    from stock_mates.financials.comparisons import build_annual_financial_series

    session, repository = _repository(tmp_path)
    for fiscal_year, value in ((2025, "90.004"), (2024, "80")):
        repository.save(
            _metric(
                fetched_at=datetime(2026, 8, 1, 8, 0),
                fiscal_year=fiscal_year,
                value=value,
                start_date=date(fiscal_year - 1, 10, 1),
                end_date=date(fiscal_year, 9, 30),
                filed_date=date(fiscal_year, 11, 1),
                accession_number=f"revenue-{fiscal_year}",
            ),
            source_policy=_policy(),
        )
    session.commit()

    rows = repository.selected_for_symbol(
        "AAPL", metric="revenues", source_policy=_policy()
    )
    series = build_annual_financial_series(rows)

    assert series.calculation_version == "annual-financial-comparison.v1"
    assert series.observations[0].value == "90.004"
    assert series.comparisons[0].current_observation_id == rows[0].observation_id
    assert series.comparisons[0].prior_observation_id == rows[1].observation_id
    assert series.comparisons[0].absolute_change == "10.004"
    assert series.comparisons[0].percentage_change == "12.51"


@pytest.mark.parametrize(
    ("field", "replacement"),
    (
        ("cik", "0000000001"),
        ("taxonomy", "ifrs-full"),
        ("period_start", date(2024, 10, 2)),
        ("period_end", date(2025, 9, 29)),
        ("filed_date", date(2025, 11, 2)),
        ("accession_number", "tampered-accession"),
        ("form_type", "10-K/A"),
        ("source_policy_id", "tampered-policy"),
        ("source_policy_review_version", "999"),
    ),
)
def test_exact_observation_load_verifies_every_duplicated_column(
    tmp_path,
    field: str,
    replacement: object,
) -> None:
    session, repository = _repository(tmp_path)
    row = repository.save(
        _metric(fetched_at=datetime(2026, 8, 1, 8, 0)),
        source_policy=_policy(),
    )
    session.commit()
    observation_id = row.observation_id
    setattr(row, field, replacement)
    session.commit()

    with pytest.raises(ValueError, match="integrity failed"):
        repository.load_exact((observation_id,))


def test_selected_history_pins_one_tag_and_prefers_latest_amendment(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    fetched_at = datetime(2026, 8, 1, 8, 0)
    policy = _policy()
    for year, value in ((2025, "100"), (2024, "90"), (2023, "80"), (2022, "70")):
        repository.save(
            _metric(
                fetched_at=fetched_at,
                value=value,
                fiscal_year=year,
                start_date=date(year - 1, 10, 1),
                end_date=date(year, 9, 30),
                filed_date=date(year, 11, 1),
                accession_number=f"revenues-{year}",
            ),
            source_policy=policy,
        )
    repository.save(
        _metric(
            fetched_at=fetched_at,
            value="101",
            fiscal_year=2025,
            filed_date=date(2025, 11, 15),
            form_type="10-K/A",
            accession_number="revenues-2025-amended",
        ),
        source_policy=policy,
    )
    for year, value in ((2025, "101"), (2024, "90")):
        repository.save(
            _metric(
                fetched_at=fetched_at,
                value=value,
                tag="SalesRevenueNet",
                fiscal_year=year,
                start_date=date(year - 1, 10, 1),
                end_date=date(year, 9, 30),
                filed_date=date(year, 11, 2),
                accession_number=f"sales-revenue-{year}",
            ),
            source_policy=policy,
        )
    session.commit()

    selected = repository.selected_for_symbol(
        "AAPL", metric="revenues", source_policy=policy, limit=3
    )

    assert [row.tag for row in selected] == ["Revenues"] * 3
    assert [row.period_end for row in selected] == [
        date(2025, 9, 30),
        date(2024, 9, 30),
        date(2023, 9, 30),
    ]
    assert selected[0].accession_number == "revenues-2025-amended"


def test_revenue_selection_uses_newest_period_before_coverage(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    fetched_at = datetime(2026, 8, 1, 8, 0)
    for year in range(2015, 2025):
        repository.save(
            _metric(
                fetched_at=fetched_at,
                tag="SalesRevenueNet",
                fiscal_year=year,
                start_date=date(year - 1, 1, 1),
                end_date=date(year - 1, 12, 31),
                filed_date=date(year, 2, 1),
                accession_number=f"legacy-{year}",
            ),
            source_policy=policy,
        )
    for year in (2025, 2026):
        repository.save(
            _metric(
                fetched_at=fetched_at,
                tag="RevenueFromContractWithCustomerExcludingAssessedTax",
                fiscal_year=year,
                start_date=date(year - 1, 1, 1),
                end_date=date(year - 1, 12, 31),
                filed_date=date(year, 2, 1),
                accession_number=f"topic606-{year}",
            ),
            source_policy=policy,
        )
    session.commit()

    selection = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy, limit=3
    )

    assert [row.tag for row in selection.rows] == [
        "RevenueFromContractWithCustomerExcludingAssessedTax"
    ] * 2
    assert selection.rows[0].period_end == date(2025, 12, 31)
    assert selection.warning == "annual_revenue_topic606_fallback"


def test_revenue_selection_preserves_legacy_total_at_newest_period(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    fetched_at = datetime(2026, 8, 1, 8, 0)
    for tag, values in (
        ("Revenues", ("120", "100")),
        ("RevenueFromContractWithCustomerExcludingAssessedTax", ("80", "70")),
    ):
        for year, value in zip((2025, 2024), values, strict=True):
            repository.save(
                _metric(
                    fetched_at=fetched_at,
                    tag=tag,
                    value=value,
                    fiscal_year=year,
                    start_date=date(year - 1, 1, 1),
                    end_date=date(year - 1, 12, 31),
                    filed_date=date(year, 2, 1),
                    accession_number=f"{tag}-{year}",
                ),
                source_policy=policy,
            )
    session.commit()

    selection = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )

    assert [row.tag for row in selection.rows] == ["Revenues", "Revenues"]
    assert selection.warning is None


def test_unequal_overlapping_legacy_totals_fail_closed(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    for tag, value in (("Revenues", "100"), ("SalesRevenueNet", "99")):
        repository.save(
            _metric(
                fetched_at=datetime(2026, 8, 1, 8, 0),
                tag=tag,
                value=value,
                accession_number=tag,
            ),
            source_policy=policy,
        )
    session.commit()

    selection = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )

    assert selection.rows == []
    assert selection.warning == "annual_revenue_tag_conflict"


def test_topic606_selects_coverage_then_excluding_tax_on_tie(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    fetched_at = datetime(2026, 8, 1, 8, 0)
    excluding = "RevenueFromContractWithCustomerExcludingAssessedTax"
    including = "RevenueFromContractWithCustomerIncludingAssessedTax"
    for tag, years in ((excluding, (2025, 2024)), (including, (2025, 2024))):
        for year in years:
            repository.save(
                _metric(
                    fetched_at=fetched_at,
                    tag=tag,
                    value=str(year),
                    fiscal_year=year,
                    start_date=date(year - 1, 1, 1),
                    end_date=date(year - 1, 12, 31),
                    filed_date=date(year, 2, 1),
                    accession_number=f"{tag}-{year}",
                ),
                source_policy=policy,
            )
    session.commit()

    tied = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )
    assert {row.tag for row in tied.rows} == {excluding}

    repository.save(
        _metric(
            fetched_at=fetched_at,
            tag=including,
            value="2023",
            fiscal_year=2023,
            start_date=date(2022, 1, 1),
            end_date=date(2022, 12, 31),
            filed_date=date(2023, 2, 1),
            accession_number="including-2023",
        ),
        source_policy=policy,
    )
    session.commit()

    greater_coverage = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )
    assert {row.tag for row in greater_coverage.rows} == {including}


def test_topic606_fallback_requires_equal_legacy_overlap(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    fetched_at = datetime(2026, 8, 1, 8, 0)
    for tag, year, value in (
        ("Revenues", 2024, "100"),
        ("RevenueFromContractWithCustomerExcludingAssessedTax", 2024, "99"),
        ("RevenueFromContractWithCustomerExcludingAssessedTax", 2025, "120"),
    ):
        repository.save(
            _metric(
                fetched_at=fetched_at,
                tag=tag,
                value=value,
                fiscal_year=year,
                start_date=date(year - 1, 1, 1),
                end_date=date(year - 1, 12, 31),
                filed_date=date(year, 2, 1),
                accession_number=f"{tag}-{year}",
            ),
            source_policy=policy,
        )
    session.commit()

    selection = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )

    assert selection.rows == []
    assert selection.warning == "annual_revenue_tag_conflict"


def test_topic606_including_excluding_basis_ambiguity_fails_closed(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    fetched_at = datetime(2026, 8, 1, 8, 0)
    for tag, value in (
        ("RevenueFromContractWithCustomerExcludingAssessedTax", "100"),
        ("RevenueFromContractWithCustomerIncludingAssessedTax", "101"),
    ):
        repository.save(
            _metric(
                fetched_at=fetched_at,
                tag=tag,
                value=value,
                accession_number=tag,
            ),
            source_policy=policy,
        )
    session.commit()

    selection = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )

    assert selection.rows == []
    assert selection.warning == "annual_revenue_tag_conflict"


def test_explicit_non_contract_revenue_vetoes_topic606_fallback(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    fetched_at = datetime(2026, 8, 1, 8, 0)
    repository.save(
        _metric(
            fetched_at=fetched_at,
            tag="RevenueFromContractWithCustomerExcludingAssessedTax",
            value="100",
            accession_number="contract",
        ),
        source_policy=policy,
    )
    repository.save(
        _metric(
            fetched_at=fetched_at,
            metric="non_contract_revenue",
            tag="RevenueNotFromContractWithCustomerExcludingInterestIncome",
            value="5",
            accession_number="non-contract",
        ),
        source_policy=policy,
    )
    session.commit()

    selection = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )

    assert selection.rows == []
    assert selection.warning == "annual_revenue_tag_conflict"


def test_same_tag_period_unresolved_disagreement_fails_closed(tmp_path) -> None:
    session, repository = _repository(tmp_path)
    policy = _policy()
    fetched_at = datetime(2026, 8, 1, 8, 0)
    for value in ("100", "101"):
        repository.save(
            _metric(fetched_at=fetched_at, value=value),
            source_policy=policy,
        )
    session.commit()

    selection = repository.select_for_symbol(
        "AAPL", metric="revenues", source_policy=policy
    )

    assert selection.rows == []
    assert selection.warning == "annual_revenue_tag_conflict"


def test_incompatible_unit_is_rejected_before_revenue_comparison(tmp_path) -> None:
    _, repository = _repository(tmp_path)

    with pytest.raises(ValueError, match="invalid"):
        repository.save(
            _metric(
                fetched_at=datetime(2026, 8, 1, 8, 0),
                tag="RevenueFromContractWithCustomerExcludingAssessedTax",
                unit="EUR",
            ),
            source_policy=_policy(),
        )


@pytest.mark.parametrize(
    ("field", "replacement"),
    (
        ("observation_json", '{"value":"999"}'),
        ("source_policy_json", '{"policy_id":"tampered"}'),
    ),
)
def test_selected_history_rejects_tampered_observation_or_policy_lineage(
    tmp_path,
    field: str,
    replacement: str,
) -> None:
    session, repository = _repository(tmp_path)
    row = repository.save(
        _metric(fetched_at=datetime(2026, 8, 1, 8, 0)),
        source_policy=_policy(),
    )
    setattr(row, field, replacement)
    session.commit()

    with pytest.raises(ValueError, match="integrity"):
        repository.selected_for_symbol(
            "AAPL",
            metric="revenues",
            source_policy=_policy(),
        )
