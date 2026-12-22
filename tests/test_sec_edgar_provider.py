from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import inspect
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from stock_mates.config import Settings
from stock_mates.data.exceptions import (
    ProviderAuthError,
    ProviderDataValidationError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)
from stock_mates.data.providers.sec_edgar_provider import (
    SEC_DISCOVERY_FORM_FAMILY,
    SEC_MAX_FILINGS_PER_SYMBOL,
    SecEdgarProvider,
    select_sec_filings_with_form_aware_budget,
)
from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import (
    PolicyDecision,
    PolicyReviewStatus,
    SourcePolicy,
    build_static_registry,
)
from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import DocumentSnapshotRow


SEC_USER_AGENT = "Stock Mates test contact"


def make_settings(*, sec_user_agent: str | None = SEC_USER_AGENT) -> Settings:
    return Settings(
        sec_user_agent=sec_user_agent,
        provider_max_retries=0,
        _env_file=None,
    )


def sec_policy(**updates: object) -> SourcePolicy:
    policy = next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )
    return policy.model_copy(update=updates)


def ten_k_filing(**updates: object) -> SecFiling:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "cik": "0000999001",
        "form_type": "10-K",
        "accession_number": "0000999001-26-000003",
        "filing_date": date(2026, 2, 1),
        "acceptance_datetime": datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        "primary_document": "a10k.htm",
        "metadata": ProviderMetadata(provider="sec_edgar", source="fixture"),
    }
    values.update(updates)
    return SecFiling(**values)


def ten_q_filing(**updates: object) -> SecFiling:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "cik": "0000999001",
        "form_type": "10-Q",
        "accession_number": "0000999001-26-000004",
        "filing_date": date(2026, 5, 2),
        "report_date": date(2026, 3, 28),
        "acceptance_datetime": datetime(2026, 5, 2, 10, 30, tzinfo=timezone.utc),
        "primary_document": "a10q.htm",
        "metadata": ProviderMetadata(provider="sec_edgar", source="fixture"),
    }
    values.update(updates)
    return SecFiling(**values)


def ticker_payload() -> dict[str, dict[str, object]]:
    return {
        "0": {
            "cik_str": 999001,
            "ticker": "AAPL",
            "title": "Apple Inc.",
            "exchange": "Nasdaq",
        },
        "1": {
            "cik_str": 999002,
            "ticker": "MSFT",
            "title": "Microsoft Corporation",
            "exchange": "Nasdaq",
        },
    }


def submissions_payload() -> dict[str, object]:
    return {
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "exchanges": ["Nasdaq"],
        "sic": "3571",
        "sicDescription": "Electronic Computers",
        "entityType": "operating",
        "fiscalYearEnd": "0927",
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000999001-26-000003",
                    "0000999001-26-000002",
                    "0000999001-26-000001",
                    "0000999001-26-000004",
                ],
                "filingDate": ["2026-02-01", "2026-02-01", "2026-01-15", "2026-03-01"],
                "reportDate": ["2025-12-31", "2025-12-31", "2025-09-30", "2026-02-15"],
                "acceptanceDateTime": [
                    "2026-02-01T10:30:00.000Z",
                    "2026-02-01T12:30:00.000Z",
                    "2026-01-15T09:00:00.000Z",
                    "2026-03-01T08:00:00.000Z",
                ],
                "form": ["10-K", "10-Q", "8-K", "S-1"],
                "primaryDocument": ["a10k.htm", "a10q.htm", "a8k.htm", "s1.htm"],
                "primaryDocDescription": [
                    "10-K filing",
                    "10-Q filing",
                    "8-K filing",
                    "Registration statement",
                ],
            }
        },
    }


def companyfacts_payload() -> dict[str, object]:
    return {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "label": "Revenues",
                    "units": {
                        "USD": [
                            {
                                "val": 265595000000,
                                "fy": 2018,
                                "fp": "FY",
                                "form": "10-K",
                                "filed": "2018-11-05",
                                "start": "2017-10-01",
                                "end": "2018-09-29",
                                "accn": "old",
                            }
                        ]
                    },
                },
                "SalesRevenueNet": {
                    "label": "Sales Revenue Net",
                    "units": {
                        "USD": [
                            {
                                "val": "123456789.01",
                                "fy": 2026,
                                "fp": "Q1",
                                "form": "10-Q",
                                "filed": "2026-02-01",
                                "start": "2025-10-01",
                                "end": "2026-01-31",
                                "accn": "new",
                                "frame": "CY2026Q1",
                            },
                        ]
                    },
                },
                "NetIncomeLoss": {
                    "label": "Net Income",
                    "units": {"USD": [{"val": "456.78", "filed": "2026-02-01"}]},
                },
                "Assets": {
                    "label": "Assets",
                    "units": {"USD": [{"val": "1000", "filed": "2026-02-01"}]},
                },
                "Liabilities": {
                    "label": "Liabilities",
                    "units": {"USD": [{"val": "400", "filed": "2026-02-01"}]},
                },
                "StockholdersEquity": {
                    "label": "Equity",
                    "units": {"USD": [{"val": "600", "filed": "2026-02-01"}]},
                },
                "CashAndCashEquivalentsAtCarryingValue": {
                    "label": "Cash",
                    "units": {"USD": [{"val": "200", "filed": "2026-02-01"}]},
                },
            },
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "label": "Shares Outstanding",
                    "units": {"shares": [{"val": "15000000", "filed": "2026-02-01"}]},
                }
            },
        }
    }


def make_success_transport(requests: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=submissions_payload())
        if request.url.path == "/api/xbrl/companyfacts/CIK0000999001.json":
            return httpx.Response(200, json=companyfacts_payload())
        return httpx.Response(404, json={"error": "unexpected"})

    return httpx.MockTransport(handler)


def test_missing_sec_user_agent_disables_provider_without_http_calls() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    provider = SecEdgarProvider(
        make_settings(sec_user_agent=None),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    result = provider.fetch(["AAPL"])

    assert provider.enabled is False
    assert result.status.state == "skipped"
    assert result.company_identities == []
    assert result.sec_filings == []
    assert result.fundamental_metrics == []
    assert called is False

    provider.close()


def test_fetch_returns_identity_sorted_filings_and_selected_fundamentals() -> None:
    requests: list[httpx.Request] = []
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=make_success_transport(requests),
    )

    result = provider.fetch(["aapl"])

    assert result.status.state == "success"
    assert len(requests) == 3
    assert requests[0].headers["user-agent"] == SEC_USER_AGENT
    assert requests[0].headers["accept-encoding"] == "gzip, deflate"

    identity = result.company_identities[0]
    assert identity.symbol == "AAPL"
    assert identity.cik == "0000999001"
    assert identity.company_name == "Apple Inc."
    assert identity.tickers == ["AAPL"]
    assert identity.exchanges == ["Nasdaq"]
    assert identity.sic == "3571"
    assert SEC_USER_AGENT not in (identity.metadata.source_url or "")

    assert [filing.form_type for filing in result.sec_filings] == ["10-Q", "10-K", "8-K"]
    assert [filing.accession_number for filing in result.sec_filings] == [
        "0000999001-26-000002",
        "0000999001-26-000003",
        "0000999001-26-000001",
    ]
    assert result.sec_filings[0].filing_date == date(2026, 2, 1)
    assert result.sec_filings[0].primary_document == "a10q.htm"

    metrics = {metric.metric: metric for metric in result.fundamental_metrics}
    assert set(metrics) == {
        "revenues",
        "net_income",
        "assets",
        "liabilities",
        "equity",
        "cash",
        "shares_outstanding",
    }
    assert metrics["revenues"].value == Decimal("123456789.01")
    assert metrics["revenues"].tag == "SalesRevenueNet"
    assert metrics["revenues"].fiscal_year == 2026
    assert metrics["revenues"].fiscal_period == "Q1"
    assert metrics["revenues"].filed_date == date(2026, 2, 1)
    assert metrics["revenues"].start_date == date(2025, 10, 1)
    assert metrics["revenues"].end_date == date(2026, 1, 31)
    assert metrics["revenues"].form_type == "10-Q"
    assert metrics["revenues"].accession_number == "new"
    assert metrics["revenues"].frame == "CY2026Q1"
    assert isinstance(metrics["shares_outstanding"].value, Decimal)
    assert SEC_USER_AGENT not in str(result.status)

    provider.close()


def test_fetch_retains_all_eligible_full_year_companyfacts_including_amendments() -> None:
    payload = companyfacts_payload()
    payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"] = [
        {
            "val": "100",
            "fy": 2023,
            "fp": "FY",
            "form": "10-K",
            "filed": "2023-11-01",
            "start": "2022-10-02",
            "end": "2023-09-30",
            "accn": "annual-original",
        },
        {
            "val": "101",
            "fy": 2023,
            "fp": "FY",
            "form": "10-K/A",
            "filed": "2023-11-15",
            "start": "2022-10-02",
            "end": "2023-09-30",
            "accn": "annual-amended",
        },
        {
            "val": "90",
            "fy": 2022,
            "fp": "FY",
            "form": "10-K",
            "filed": "2022-11-01",
            "start": "2021-11-06",
            "end": "2022-10-01",
            "accn": "duration-330",
        },
        {
            "val": "80",
            "fy": 2021,
            "fp": "FY",
            "form": "10-K",
            "filed": "2021-11-01",
            "start": "2020-08-28",
            "end": "2021-10-01",
            "accn": "duration-400",
        },
        {
            "val": "70",
            "fy": 2020,
            "fp": "FY",
            "form": "10-K",
            "filed": "2020-11-01",
            "start": "2019-11-09",
            "end": "2020-10-02",
            "accn": "duration-329",
        },
        {
            "val": "60",
            "fy": 2019,
            "fp": "FY",
            "form": "10-K",
            "filed": "2019-11-01",
            "start": "2018-08-27",
            "end": "2019-10-01",
            "accn": "duration-401",
        },
        {
            "val": "25",
            "fy": 2024,
            "fp": "Q1",
            "form": "10-Q",
            "filed": "2024-02-01",
            "start": "2023-10-01",
            "end": "2023-12-30",
            "accn": "quarterly",
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=submissions_payload())
        return httpx.Response(200, json=payload)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    result = provider.fetch(["AAPL"])

    assert [
        metric.accession_number for metric in result.annual_fundamental_metrics
    ] == [
        "annual-original",
        "annual-amended",
        "duration-330",
        "duration-400",
    ]
    provider.close()


def test_fetch_retains_topic606_and_non_contract_annual_evidence_only() -> None:
    payload = companyfacts_payload()
    annual_fact = {
        "val": "100",
        "fy": 2025,
        "fp": "FY",
        "form": "10-K",
        "filed": "2026-02-01",
        "start": "2025-01-01",
        "end": "2025-12-31",
        "accn": "annual-topic606",
    }
    for tag in (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "RevenueNotFromContractWithCustomerExcludingInterestIncome",
    ):
        payload["facts"]["us-gaap"][tag] = {
            "label": tag,
            "units": {"USD": [annual_fact | {"accn": tag}]},
        }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=submissions_payload())
        return httpx.Response(200, json=payload)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    result = provider.fetch(["AAPL"])

    assert {(metric.metric, metric.tag) for metric in result.annual_fundamental_metrics} >= {
        (
            "revenues",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
        ),
        (
            "revenues",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
        ),
        (
            "non_contract_revenue",
            "RevenueNotFromContractWithCustomerExcludingInterestIncome",
        ),
    }
    latest_revenue = next(
        metric for metric in result.fundamental_metrics if metric.metric == "revenues"
    )
    assert latest_revenue.tag == "SalesRevenueNet"
    provider.close()


def test_fetch_classifies_direct_q3_and_q3_ytd_from_one_companyfacts_accession() -> None:
    payload = companyfacts_payload()
    payload["facts"]["us-gaap"]["SalesRevenueNet"]["units"]["USD"] = [
        {
            "val": "30",
            "fy": 2026,
            "fp": "Q3",
            "form": "10-Q",
            "filed": "2026-05-01",
            "start": "2026-01-01",
            "end": "2026-03-31",
            "accn": "same-q3-accession",
            "frame": "CY2026Q2",
        },
        {
            "val": "90",
            "fy": 2026,
            "fp": "Q3",
            "form": "10-Q",
            "filed": "2026-05-01",
            "start": "2025-07-01",
            "end": "2026-03-31",
            "accn": "same-q3-accession",
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=submissions_payload())
        return httpx.Response(200, json=payload)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    result = provider.fetch(["AAPL"])
    revenue_rows = [
        metric
        for metric in result.quarterly_fundamental_metrics
        if metric.metric == "revenues" and metric.tag == "SalesRevenueNet"
    ]

    assert {(item.observation_kind, item.inclusive_duration_days) for item in revenue_rows} == {
        ("direct_quarter", 90),
        ("q3_ytd", 274),
    }
    assert all(item.fiscal_year == 2026 for item in revenue_rows)
    assert all(item.fiscal_period == "Q3" for item in revenue_rows)
    assert {item.frame for item in revenue_rows} == {"CY2026Q2", None}
    provider.close()


def test_ticker_to_cik_lookup_is_cached_per_provider_instance() -> None:
    requests: list[httpx.Request] = []
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=make_success_transport(requests),
    )

    provider.fetch(["AAPL"])
    provider.fetch(["AAPL"])

    ticker_requests = [request for request in requests if request.url.path == "/files/company_tickers.json"]
    assert len(ticker_requests) == 1

    provider.close()


def test_unknown_ticker_does_not_call_submissions_or_companyfacts() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        return httpx.Response(500)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    result = provider.fetch(["ZZZZ"])

    assert result.status.state == "success"
    assert result.status.message == "No SEC CIKs found for requested symbols."
    assert result.company_identities == []
    assert result.sec_filings == []
    assert result.fundamental_metrics == []
    assert [request.url.path for request in requests] == ["/files/company_tickers.json"]

    provider.close()


def test_absent_optional_facts_are_skipped() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=submissions_payload())
        if request.url.path == "/api/xbrl/companyfacts/CIK0000999001.json":
            return httpx.Response(200, json={"facts": {"us-gaap": {}, "dei": {}}})
        return httpx.Response(404)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    result = provider.fetch(["AAPL"])

    assert result.status.state == "success"
    assert result.fundamental_metrics == []

    provider.close()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"0": "not a dict"},
        {"0": {"cik_str": None, "ticker": "AAPL", "title": "Apple Inc."}},
        {"0": {"cik_str": "not-numeric", "ticker": "AAPL", "title": "Apple Inc."}},
        {"0": {"cik_str": 999001, "ticker": "", "title": "Apple Inc."}},
        {"0": {"cik_str": 999001, "ticker": "AAPL", "title": ""}},
    ],
)
def test_malformed_ticker_payload_raises_validation_error(payload: Any) -> None:
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
    )

    with pytest.raises(ProviderDataValidationError):
        provider.fetch(["AAPL"])

    provider.close()


def test_inconsistent_submission_arrays_raise_validation_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            payload = submissions_payload()
            recent = payload["filings"]["recent"]  # type: ignore[index]
            recent["form"] = ["10-K"]  # type: ignore[index]
            return httpx.Response(200, json=payload)
        return httpx.Response(200, json=companyfacts_payload())

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ProviderDataValidationError):
        provider.fetch(["AAPL"])

    provider.close()


@pytest.mark.parametrize(
    "companyfacts",
    [
        {},
        {"facts": []},
        {"facts": {"us-gaap": []}},
        {"facts": {"us-gaap": {"Revenues": []}}},
        {"facts": {"us-gaap": {"Revenues": {"units": []}}}},
        {"facts": {"us-gaap": {"Revenues": {"units": {"USD": "not a list"}}}}},
        {"facts": {"us-gaap": {"Revenues": {"units": {"USD": ["not a dict"]}}}}},
        {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [{"val": "not-decimal"}]}}}}},
    ],
)
def test_malformed_selected_companyfacts_raise_validation_error(companyfacts: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=submissions_payload())
        return httpx.Response(200, json=companyfacts)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ProviderDataValidationError):
        provider.fetch(["AAPL"])

    provider.close()


def test_auth_error_from_http_client_is_not_swallowed_or_leaky() -> None:
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(401, text=f"raw body {SEC_USER_AGENT}")
        ),
    )

    with pytest.raises(ProviderAuthError) as exc_info:
        provider.fetch(["AAPL"])

    assert exc_info.value.provider == "sec_edgar"
    assert SEC_USER_AGENT not in str(exc_info.value)

    provider.close()


def test_rate_limit_error_from_http_client_is_not_swallowed() -> None:
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(lambda request: httpx.Response(429, text="rate limited")),
    )

    with pytest.raises(ProviderRateLimitError) as exc_info:
        provider.fetch(["AAPL"])

    assert exc_info.value.provider == "sec_edgar"
    assert exc_info.value.retryable is True

    provider.close()


def test_unavailable_error_from_http_client_is_not_swallowed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ProviderUnavailableError) as exc_info:
        provider.fetch(["AAPL"])

    assert exc_info.value.provider == "sec_edgar"
    assert exc_info.value.retryable is True

    provider.close()


def test_sec_provider_acquisition_boundary_has_no_storage_adapter_parameters() -> None:
    constructor = inspect.signature(SecEdgarProvider).parameters
    acquisition = inspect.signature(SecEdgarProvider.acquire_primary_filing_snapshot).parameters

    assert "session" not in constructor
    assert "repository" not in constructor
    assert "session" not in acquisition
    assert "repository" not in acquisition


def test_generic_primary_acquisition_boundary_has_no_storage_adapter_parameters() -> None:
    acquisition = inspect.signature(
        SecEdgarProvider.acquire_primary_filing_snapshot
    ).parameters

    assert "session" not in acquisition
    assert "repository" not in acquisition


@pytest.mark.parametrize("form", ["10-K", "10-Q", "8-K", "8-K/A", "DEF 14A"])
def test_generic_primary_acquisition_supports_only_registered_forms(form: str) -> None:
    safe_name = form.lower().replace("/", "").replace(" ", "")
    filing = ten_k_filing(
        form_type=form,
        report_date=None,
        primary_document=f"{safe_name}.htm",
    )
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text="<html>Primary filing.</html>",
        )

    provider = SecEdgarProvider(
        make_settings(), request_delay_seconds=0, transport=httpx.MockTransport(handler)
    )
    snapshot = provider.acquire_primary_filing_snapshot(
        filing,
        source_policy=sec_policy(),
        captured_at=datetime(2026, 7, 24, tzinfo=timezone.utc),
    )

    assert len(requests) == 1
    assert snapshot.document_id.endswith(f":{form.lower()}:primary")
    assert snapshot.media_type == "text/html"
    provider.close()


@pytest.mark.parametrize("form", ["10-K/A", "10-Q/A", "6-K", "4", "13F-HR"])
def test_generic_primary_acquisition_rejects_unregistered_forms_before_http(
    form: str,
) -> None:
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(lambda request: pytest.fail("HTTP must not run")),
    )

    with pytest.raises(ProviderDataValidationError):
        provider.acquire_primary_filing_snapshot(
            ten_k_filing(form_type=form),
            source_policy=sec_policy(),
            captured_at=datetime(2026, 7, 24, tzinfo=timezone.utc),
        )

    provider.close()


def test_primary_snapshot_uses_exact_identity_and_archive_path() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, headers={"Content-Type": "text/html; charset=utf-8"}, content=b"<html>Risk.</html>")

    provider = SecEdgarProvider(make_settings(), request_delay_seconds=0, transport=httpx.MockTransport(handler))
    snapshot = provider.acquire_primary_filing_snapshot(
        ten_k_filing(), source_policy=sec_policy(),
        captured_at=datetime(2026, 7, 17, 3, 4, 5, tzinfo=timezone.utc),
    )

    assert requests[0].url == httpx.URL("https://www.sec.gov/Archives/edgar/data/999001/000099900126000003/a10k.htm")
    assert requests[0].headers["user-agent"] == SEC_USER_AGENT
    assert snapshot.source_id == "sec-edgar"
    assert snapshot.subject_type == "cik"
    assert snapshot.subject_id == "0000999001"
    assert snapshot.document_id == "sec-edgar:0000999001:0000999001-26-000003:10-k:primary"
    assert snapshot.source_version_id == "0000999001-26-000003"
    assert snapshot.published_at == "2026-02-01T10:30:00.000000Z"
    assert snapshot.captured_at == "2026-07-17T03:04:05.000000Z"
    assert snapshot.media_type == "text/html"
    assert snapshot.source_url == str(requests[0].url)
    assert snapshot.source_policy.policy_review_version == "3"
    assert snapshot.source_policy.storage is PolicyDecision.ALLOWED
    provider.close()


def test_primary_acquisition_resolves_the_shared_document_byte_limit(monkeypatch) -> None:
    monkeypatch.setattr("stock_mates.retrieval.documents.MAX_DOCUMENT_UTF8_BYTES", 32)
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Type": "text/html", "Content-Length": "33"},
                content=b"x" * 33,
            )
        ),
    )

    with pytest.raises(ProviderDataValidationError):
        provider.acquire_primary_filing_snapshot(
            ten_k_filing(), source_policy=sec_policy(),
            captured_at=datetime(2026, 7, 17, 3, 4, 5, tzinfo=timezone.utc),
        )

    provider.close()


def test_primary_snapshot_uses_exact_identity_for_a_quarterly_filing() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            content=b"<html>Quarterly narrative.</html>",
        )

    provider = SecEdgarProvider(
        make_settings(), request_delay_seconds=0, transport=httpx.MockTransport(handler)
    )
    snapshot = provider.acquire_primary_filing_snapshot(
        ten_q_filing(),
        source_policy=sec_policy(),
        captured_at=datetime(2026, 7, 17, 3, 4, 5, tzinfo=timezone.utc),
    )

    assert requests[0].url == httpx.URL(
        "https://www.sec.gov/Archives/edgar/data/999001/000099900126000004/a10q.htm"
    )
    assert snapshot.source_id == "sec-edgar"
    assert snapshot.subject_type == "cik"
    assert snapshot.subject_id == "0000999001"
    assert snapshot.document_id == "sec-edgar:0000999001:0000999001-26-000004:10-q:primary"
    assert snapshot.source_version_id == "0000999001-26-000004"
    assert snapshot.published_at == "2026-05-02T10:30:00.000000Z"
    provider.close()


def test_primary_snapshot_requires_reviewed_storage_policy_before_http() -> None:
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(lambda request: pytest.fail("HTTP must not run")),
    )

    with pytest.raises(ProviderDataValidationError):
        provider.acquire_primary_filing_snapshot(
            ten_q_filing(),
            source_policy=sec_policy(storage=PolicyDecision.REQUIRES_REVIEW),
            captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        )
    provider.close()


@pytest.mark.parametrize("filename", ["dir/a10k.htm", "dir\\a10k.htm", "..", "a%2fk.htm", "a.htm?x=1", "a.htm#x", "a\x00.htm"])
def test_primary_snapshot_rejects_unsafe_primary_document_before_http(filename: str) -> None:
    provider = SecEdgarProvider(
        make_settings(), request_delay_seconds=0,
        transport=httpx.MockTransport(lambda request: pytest.fail("HTTP must not run")),
    )
    with pytest.raises(ProviderDataValidationError):
        provider.acquire_primary_filing_snapshot(
            ten_k_filing(primary_document=filename), source_policy=sec_policy(),
            captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        )
    provider.close()


@pytest.mark.parametrize("filing", [
    ten_k_filing(cik="0"), ten_k_filing(form_type="10-K/A"),
    ten_k_filing(accession_number="000099900126000003"),
    ten_k_filing(acceptance_datetime=None),
])
def test_primary_snapshot_rejects_invalid_identity_before_http(filing: SecFiling) -> None:
    provider = SecEdgarProvider(
        make_settings(), request_delay_seconds=0,
        transport=httpx.MockTransport(lambda request: pytest.fail("HTTP must not run")),
    )
    with pytest.raises(ProviderDataValidationError):
        provider.acquire_primary_filing_snapshot(
            filing, source_policy=sec_policy(),
            captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        )
    provider.close()


@pytest.mark.parametrize("policy", [
    sec_policy(policy_id="other.public-data"),
    sec_policy(policy_review_status=PolicyReviewStatus.UNREVIEWED, policy_reviewed_at=None),
    sec_policy(storage=PolicyDecision.REQUIRES_REVIEW),
])
def test_primary_snapshot_requires_caller_supplied_reviewed_storage_policy(policy: SourcePolicy) -> None:
    provider = SecEdgarProvider(
        make_settings(), request_delay_seconds=0,
        transport=httpx.MockTransport(lambda request: pytest.fail("HTTP must not run")),
    )
    with pytest.raises(ProviderDataValidationError):
        provider.acquire_primary_filing_snapshot(
            ten_k_filing(), source_policy=policy,
            captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        )
    provider.close()


def test_every_sec_retry_attempt_observes_injected_serial_throttle() -> None:
    now = 0.0
    sleeps: list[float] = []
    request_times: list[float] = []
    calls = 0

    def monotonic() -> float:
        return now

    def sleeper(delay: float) -> None:
        nonlocal now
        sleeps.append(delay)
        now += delay

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        request_times.append(now)
        if calls < 3:
            return httpx.Response(500, text=f"secret retry body {SEC_USER_AGENT}")
        return httpx.Response(200, headers={"Content-Type": "text/html"}, text="<html>ok</html>")

    settings = make_settings().model_copy(update={"provider_max_retries": 2})
    provider = SecEdgarProvider(
        settings, request_delay_seconds=0.11, transport=httpx.MockTransport(handler),
        monotonic=monotonic, sleeper=sleeper,
    )
    provider.acquire_primary_filing_snapshot(
        ten_k_filing(), source_policy=sec_policy(),
        captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
    )

    assert request_times == pytest.approx([0.0, 0.11, 0.22])
    assert sleeps == pytest.approx([0.11, 0.11])
    provider.close()


def test_acquired_snapshot_save_flushes_without_commit_and_caller_can_rollback(tmp_path) -> None:
    provider = SecEdgarProvider(
        make_settings(), request_delay_seconds=0,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"Content-Type": "text/html"}, text="<html>evidence</html>"
            )
        ),
    )
    snapshot = provider.acquire_primary_filing_snapshot(
        ten_k_filing(), source_policy=sec_policy(),
        captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
    )
    engine = create_engine_for_path(tmp_path / "sec-documents.db")
    init_database(engine)
    session = create_session_factory(engine)()

    DocumentSnapshotRepository(session).save(snapshot)
    assert session.scalar(select(func.count()).select_from(DocumentSnapshotRow)) == 1
    session.rollback()
    assert session.scalar(select(func.count()).select_from(DocumentSnapshotRow)) == 0

    session.close()
    engine.dispose()
    provider.close()


def test_acquisition_failure_logs_and_exception_exclude_body_document_and_user_agent(caplog) -> None:
    caplog.set_level("DEBUG")
    fragment = "private document fragment"
    provider = SecEdgarProvider(
        make_settings(), request_delay_seconds=0,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(500, text=f"{fragment} {SEC_USER_AGENT}")
        ),
    )

    with pytest.raises(ProviderUnavailableError) as error:
        provider.acquire_primary_filing_snapshot(
            ten_k_filing(), source_policy=sec_policy(),
            captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        )

    output = f"{error.value}\n{caplog.text}"
    assert fragment not in output
    assert SEC_USER_AGENT not in output
    provider.close()


def ownership_proxy_submissions_payload() -> dict[str, object]:
    return {
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "exchanges": ["Nasdaq"],
        "sic": "3571",
        "sicDescription": "Electronic Computers",
        "entityType": "operating",
        "fiscalYearEnd": "0927",
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000999001-26-000010",
                    "0000999001-26-000011",
                    "0000999001-26-000012",
                    "0000999001-26-000013",
                    "0000999001-26-000014",
                    "0000999001-26-000015",
                    "0000999001-26-000016",
                    "0000999001-26-000017",
                    "0000999001-26-000018",
                ],
                "filingDate": [
                    "2026-03-01",
                    "2026-03-02",
                    "2026-03-03",
                    "2026-03-04",
                    "2026-03-05",
                    "2026-03-06",
                    "2026-03-07",
                    "2026-03-08",
                    "2026-03-09",
                ],
                "reportDate": [
                    "2025-12-31",
                    "2026-02-28",
                    "2025-12-31",
                    "2026-02-01",
                    "2026-02-15",
                    "2026-01-15",
                    "2026-01-01",
                    "2026-03-01",
                    "2026-03-01",
                ],
                "acceptanceDateTime": [
                    "2026-03-01T10:00:00.000Z",
                    "2026-03-02T10:00:00.000Z",
                    "2026-03-03T10:00:00.000Z",
                    "2026-03-04T10:00:00.000Z",
                    "2026-03-05T10:00:00.000Z",
                    "2026-03-06T10:00:00.000Z",
                    "2026-03-07T10:00:00.000Z",
                    "2026-03-08T10:00:00.000Z",
                    "2026-03-09T10:00:00.000Z",
                ],
                "form": [
                    "DEF 14A",
                    "4",
                    "13F-HR",
                    "SC 13D",
                    "SC 13G",
                    "S-1",
                    "4/A",
                    "SCHEDULE 13D",
                    "SCHEDULE 13G",
                ],
                "primaryDocument": [
                    "def14a.htm",
                    "form4.xml",
                    "infotable.xml",
                    "sc13d.xml",
                    "sc13g.xml",
                    "s1.htm",
                    "form4a.xml",
                    "primary_doc.xml",
                    "primary_doc.xml",
                ],
                "primaryDocDescription": [
                    "Proxy statement",
                    "Form 4",
                    "13F holdings",
                    "SC 13D",
                    "SC 13G",
                    "Registration",
                    "Form 4 amendment",
                    "SCHEDULE 13D",
                    "SCHEDULE 13G",
                ],
            }
        },
    }


def test_fetch_discovers_ownership_and_proxy_forms_and_filters_deferred() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=ownership_proxy_submissions_payload())
        if request.url.path == "/api/xbrl/companyfacts/CIK0000999001.json":
            return httpx.Response(200, json=companyfacts_payload())
        return httpx.Response(404, json={"error": "unexpected"})

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )

    result = provider.fetch(["AAPL"])

    assert result.status.state == "success"
    assert [filing.form_type for filing in result.sec_filings] == [
        "SCHEDULE 13G",
        "SCHEDULE 13D",
        "SC 13G",
        "SC 13D",
        "13F-HR",
        "4",
        "DEF 14A",
    ]
    assert "S-1" not in {filing.form_type for filing in result.sec_filings}
    assert "4/A" not in {filing.form_type for filing in result.sec_filings}
    provider.close()


def _discovery_filing(
    *,
    form_type: str,
    accession_number: str,
    filing_date: date,
    acceptance_hour: int = 10,
) -> SecFiling:
    return SecFiling(
        symbol="AAPL",
        cik="0000999001",
        form_type=form_type,
        accession_number=accession_number,
        filing_date=filing_date,
        report_date=filing_date,
        acceptance_datetime=datetime(
            filing_date.year,
            filing_date.month,
            filing_date.day,
            acceptance_hour,
            0,
            tzinfo=timezone.utc,
        ),
        primary_document="primary.htm",
        metadata=ProviderMetadata(provider="sec_edgar", source="fixture"),
    )


def test_form_aware_budget_keeps_sparse_forms_when_form4_dominates() -> None:
    form4_filings = [
        _discovery_filing(
            form_type="4",
            accession_number=f"0000999001-26-{index:06d}",
            filing_date=date(2026, 6, 30 - index),
        )
        for index in range(25)
    ]
    sparse = [
        _discovery_filing(
            form_type="DEF 14A",
            accession_number="0000999001-26-000100",
            filing_date=date(2026, 1, 15),
        ),
        _discovery_filing(
            form_type="10-K",
            accession_number="0000999001-26-000101",
            filing_date=date(2025, 11, 1),
        ),
        _discovery_filing(
            form_type="13F-HR",
            accession_number="0000999001-26-000102",
            filing_date=date(2026, 2, 14),
        ),
        _discovery_filing(
            form_type="SCHEDULE 13G",
            accession_number="0000999001-26-000103",
            filing_date=date(2026, 3, 1),
        ),
    ]
    selected = select_sec_filings_with_form_aware_budget(form4_filings + sparse)

    assert len(selected) == SEC_MAX_FILINGS_PER_SYMBOL
    forms = {filing.form_type for filing in selected}
    assert "DEF 14A" in forms
    assert "10-K" in forms
    assert "13F-HR" in forms
    assert "SCHEDULE 13G" in forms
    assert "4" in forms
    # Pure recency would keep only Form 4 (all newer than sparse rows).
    assert forms != {"4"}
    assert selected == sorted(
        selected,
        key=lambda filing: (
            filing.filing_date,
            filing.acceptance_datetime.timestamp()
            if filing.acceptance_datetime is not None
            else float("-inf"),
        ),
        reverse=True,
    )


def test_form_aware_budget_groups_schedule_and_legacy_13dg_as_one_family() -> None:
    assert SEC_DISCOVERY_FORM_FAMILY["SC 13D"] == SEC_DISCOVERY_FORM_FAMILY["SCHEDULE 13D"]
    assert SEC_DISCOVERY_FORM_FAMILY["SC 13G"] == SEC_DISCOVERY_FORM_FAMILY["SCHEDULE 13G"]

    filings = [
        _discovery_filing(
            form_type="SCHEDULE 13G",
            accession_number="0000999001-26-000201",
            filing_date=date(2026, 5, 2),
        ),
        _discovery_filing(
            form_type="SC 13G",
            accession_number="0000999001-26-000200",
            filing_date=date(2026, 4, 1),
        ),
        *[
            _discovery_filing(
                form_type="4",
                accession_number=f"0000999001-26-{300 + index:06d}",
                filing_date=date(2026, 7, 1 + index),
            )
            for index in range(25)
        ],
    ]
    selected = select_sec_filings_with_form_aware_budget(filings, max_filings=5)

    assert len(selected) == 5
    # One reserved SC 13D/G slot uses the newest family member; fill may add
    # the older SC 13G if capacity remains after Form 4 fill.
    assert "SCHEDULE 13G" in {filing.form_type for filing in selected}


def test_normalize_symbols_accepts_bare_string_as_single_ticker() -> None:
    provider = SecEdgarProvider(make_settings(), request_delay_seconds=0)
    assert provider._normalize_symbols("EXQT") == ["EXQT"]
    assert provider._normalize_symbols(" exqt ") == ["EXQT"]
    assert provider._normalize_symbols(["AAPL", "EXQT"]) == ["AAPL", "EXQT"]


def test_fetch_form_aware_budget_preserves_def_14a_under_form4_pressure() -> None:
    # 24 newer Form 4 rows plus one older DEF 14A. Pure recency under the
    # shared cap would drop the proxy; form-aware reservation must keep it.
    form4_dates = [f"2026-06-{day:02d}" for day in range(1, 25)]
    accession_numbers = [f"0000999001-26-{index:06d}" for index in range(1, 25)] + [
        "0000999001-26-000100"
    ]
    filing_dates = form4_dates + ["2026-01-15"]
    forms = ["4"] * 24 + ["DEF 14A"]
    primary_documents = ["form4.xml"] * 24 + ["def14a.htm"]
    payload = {
        "cik": "0000999001",
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "exchanges": ["Nasdaq"],
        "sic": "3571",
        "sicDescription": "Electronic Computers",
        "entityType": "operating",
        "fiscalYearEnd": "0927",
        "filings": {
            "recent": {
                "accessionNumber": accession_numbers,
                "filingDate": filing_dates,
                "reportDate": filing_dates,
                "acceptanceDateTime": [
                    f"{day}T10:00:00.000Z" for day in filing_dates
                ],
                "form": forms,
                "primaryDocument": primary_documents,
                "primaryDocDescription": ["Form 4"] * 24 + ["Proxy statement"],
            }
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=payload)
        if request.url.path == "/api/xbrl/companyfacts/CIK0000999001.json":
            return httpx.Response(200, json=companyfacts_payload())
        return httpx.Response(404)

    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )
    result = provider.fetch(["AAPL"])

    assert result.status.state == "success"
    assert len(result.sec_filings) == SEC_MAX_FILINGS_PER_SYMBOL
    assert "DEF 14A" in {filing.form_type for filing in result.sec_filings}
    assert {filing.form_type for filing in result.sec_filings} == {"4", "DEF 14A"}
    provider.close()


def test_acquire_def_14a_primary_snapshot_uses_space_bearing_identity() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text="<html><body>Proxy statement.</body></html>",
        )

    filing = ten_k_filing(
        form_type="DEF 14A",
        primary_document="def14a.htm",
        report_date=None,
    )
    provider = SecEdgarProvider(
        make_settings(),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )
    snapshot = provider.acquire_primary_filing_snapshot(
        filing,
        source_policy=sec_policy(),
        captured_at=datetime(2026, 7, 25, tzinfo=timezone.utc),
    )

    assert requests[0].url == httpx.URL(
        "https://www.sec.gov/Archives/edgar/data/999001/000099900126000003/def14a.htm"
    )
    assert snapshot.document_id == (
        "sec-edgar:0000999001:0000999001-26-000003:def 14a:primary"
    )
    assert snapshot.media_type == "text/html"
    provider.close()


@pytest.mark.parametrize('failure',['500','429','timeout','transport',None])
def test_freshness_inventory_single_request_despite_global_retries(failure):
    from stock_mates.research.report_pool_freshness import fetch_filing_inventory
    calls=[]
    def handle(request):
        calls.append(request)
        assert request.url.host=='data.sec.gov'
        assert request.headers['user-agent']==SEC_USER_AGENT
        if failure=='timeout':raise httpx.ReadTimeout('private detail')
        if failure=='transport':raise httpx.ConnectError('private detail')
        if failure:return httpx.Response(int(failure))
        payload=submissions_payload();payload['cik']='999001'
        # All six narrative forms survive without the historical 20/25 cap.
        recent=payload['filings']['recent']
        forms=['10-K','10-K/A','10-Q','10-Q/A','8-K','8-K/A']*5+['4']
        for k in recent:
            recent[k]=[recent[k][0]]*len(forms)
        recent['form']=forms
        recent['accessionNumber']=[f'0000999001-26-{i:06}' for i in range(len(forms))]
        return httpx.Response(200,json=payload)
    settings=Settings(_env_file=None,sec_user_agent=SEC_USER_AGENT,provider_max_retries=5)
    provider=SecEdgarProvider(settings,transport=httpx.MockTransport(handle))
    try:
        result=fetch_filing_inventory(provider.fetch_recent_filing_inventory,cik='0000999001')
        assert len(calls)==1
        assert calls[0].extensions['timeout']==dict(connect=10.0,read=10.0,write=10.0,pool=10.0)
        assert result['status']==('unavailable' if failure else 'available')
        # The provider lists 8-Ks; reports check 10-K/10-Q rows only (#1145).
        if not failure:assert len(result['entries'])==20
    finally:provider.close()


@pytest.mark.parametrize('fault',['disabled','malformed','subject','capacity'])
def test_inventory_configuration_and_response_failures_are_unknown_without_extra_requests(fault):
    from stock_mates.research.report_pool_freshness import fetch_filing_inventory
    calls=[]
    def handler(request):
        calls.append(request)
        payload=submissions_payload();payload['cik']='999001'
        if fault=='malformed':payload['filings']['recent']['form']=[]
        if fault=='subject':payload['cik']='1'
        if fault=='capacity':
            recent=payload['filings']['recent']
            for k in recent:recent[k]=[recent[k][0]]*257
        return httpx.Response(200,json=payload)
    provider=SecEdgarProvider(make_settings(sec_user_agent=None if fault=='disabled' else SEC_USER_AGENT),
                              transport=httpx.MockTransport(handler))
    try:
        value=fetch_filing_inventory(provider.fetch_recent_filing_inventory,cik='0000999001')
        assert value['status']=='unavailable' and len(calls)==(0 if fault=='disabled' else 1)
        assert value['reason']=={'disabled':'provider_disabled','malformed':'response_invalid',
                               'subject':'subject_mismatch','capacity':'inventory_capacity'}[fault]
    finally:provider.close()


def test_recent_filing_metadata_adds_primary_document_and_report_date_in_one_request():
    calls = []

    def handle(request):
        calls.append(request)
        payload = submissions_payload()
        payload['cik'] = '999001'
        return httpx.Response(200, json=payload)

    settings = Settings(_env_file=None, sec_user_agent=SEC_USER_AGENT, provider_max_retries=5)
    provider = SecEdgarProvider(settings, transport=httpx.MockTransport(handle))
    try:
        v1 = provider.fetch_recent_filing_inventory('0000999001')
        value = provider.fetch_recent_filing_metadata('0000999001')
        assert len(calls) == 2
        assert value['status'] == 'available' and value['cik'] == '0000999001'
        assert [r['accession'] for r in value['entries']] == [r['accession'] for r in v1['entries']]
        assert all(set(r) == {'form', 'accession', 'filing_date', 'acceptance_time',
                              'report_date', 'primary_document'} for r in value['entries'])
        by_acc = {r['accession']: r for r in value['entries']}
        assert by_acc['0000999001-26-000002']['primary_document'] == 'a10q.htm'
        assert by_acc['0000999001-26-000002']['report_date'] == '2025-12-31'
        # v1 entries stay exactly four keys and the other fields are identical.
        assert all(set(r) == {'form', 'accession', 'filing_date', 'acceptance_time'} for r in v1['entries'])
        assert {k: v for k, v in value.items() if k != 'entries'} == {k: v for k, v in v1.items() if k != 'entries'}
    finally:
        provider.close()


@pytest.mark.parametrize('fault', ['disabled', 'subject', 'report_date'])
def test_recent_filing_metadata_failures_raise_like_v1(fault):
    from stock_mates.data.exceptions import FilingInventoryError
    calls = []

    def handler(request):
        calls.append(request)
        payload = submissions_payload()
        payload['cik'] = '1' if fault == 'subject' else '999001'
        if fault == 'report_date':
            payload['filings']['recent']['reportDate'][0] = 'not-a-date'
        return httpx.Response(200, json=payload)

    provider = SecEdgarProvider(make_settings(sec_user_agent=None if fault == 'disabled' else SEC_USER_AGENT),
                                transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(FilingInventoryError):
            provider.fetch_recent_filing_metadata('0000999001')
        assert len(calls) == (0 if fault == 'disabled' else 1)
    finally:
        provider.close()


def test_recent_filing_metadata_returns_a_list_over_the_inventory_cap_that_the_inventory_still_refuses():
    # #1140: the caller narrows the metadata list to the filings it uses; the report-time inventory keeps its cap.
    from stock_mates.data.exceptions import FilingInventoryError

    def handler(request):
        payload = submissions_payload()
        payload['cik'] = '999001'
        recent = payload['filings']['recent']
        for k in recent:
            recent[k] = [recent[k][0]] * 257
        return httpx.Response(200, json=payload)

    provider = SecEdgarProvider(make_settings(sec_user_agent=SEC_USER_AGENT), transport=httpx.MockTransport(handler))
    try:
        assert len(provider.fetch_recent_filing_metadata('0000999001')['entries']) == 257
        with pytest.raises(FilingInventoryError, match='^inventory_capacity$'):
            provider.fetch_recent_filing_inventory('0000999001')
    finally:
        provider.close()
