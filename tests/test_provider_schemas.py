from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from stock_mates.data.schemas import (
    CompanyIdentity,
    CurrentQuoteRecord,
    DailyPriceRecord,
    FundamentalMetric,
    ProviderMetadata,
    ProviderResult,
    ProviderStatus,
    SecFiling,
)


def test_provider_status_state_allows_expected_values() -> None:
    for state in ("success", "partial", "failed", "skipped"):
        status = ProviderStatus(provider="fixture", state=state)

        assert status.state == state


def test_provider_status_state_rejects_unexpected_value() -> None:
    with pytest.raises(ValidationError):
        ProviderStatus(provider="fixture", state="unknown")


def test_provider_result_default_lists_are_separate_instances() -> None:
    status = ProviderStatus(provider="fixture", state="success")
    first = ProviderResult(provider="fixture", status=status)
    second = ProviderResult(provider="fixture", status=status)

    first.daily_prices.append(
        DailyPriceRecord(
            symbol="aapl",
            trade_date=date(2026, 7, 6),
            close_price=Decimal("214.50"),
            metadata=ProviderMetadata(provider="fixture"),
        )
    )
    first.current_quotes.append(
        CurrentQuoteRecord(
            symbol="aapl",
            current_price=Decimal("214.50"),
            metadata=ProviderMetadata(provider="fixture"),
        )
    )

    assert len(first.current_quotes) == 1
    assert len(first.daily_prices) == 1
    assert second.current_quotes == []
    assert second.daily_prices == []
    assert first.news_items is not second.news_items
    assert first.company_identities is not second.company_identities
    assert first.sec_filings is not second.sec_filings
    assert first.fundamental_metrics is not second.fundamental_metrics
    assert first.quarterly_fundamental_metrics is not second.quarterly_fundamental_metrics


def test_current_quote_record_uses_decimal_price_fields() -> None:
    record = CurrentQuoteRecord(
        symbol="aapl",
        current_price="214.50",
        open_price=Decimal("210.10"),
        high_price="215.25",
        low_price="209.75",
        previous_close="213.40",
        metadata=ProviderMetadata(provider="fixture"),
    )

    assert record.symbol == "AAPL"
    assert record.current_price == Decimal("214.50")
    assert record.open_price == Decimal("210.10")
    assert record.high_price == Decimal("215.25")
    assert record.low_price == Decimal("209.75")
    assert record.previous_close == Decimal("213.40")
    assert isinstance(record.current_price, Decimal)


def test_provider_result_sec_default_lists_are_separate_instances() -> None:
    status = ProviderStatus(provider="fixture", state="success")
    first = ProviderResult(provider="fixture", status=status)
    second = ProviderResult(provider="fixture", status=status)

    first.company_identities.append(
        CompanyIdentity(
            symbol="aapl",
            cik=999001,
            company_name="Apple Inc.",
            metadata=ProviderMetadata(provider="fixture"),
        )
    )
    first.sec_filings.append(
        SecFiling(
            symbol="aapl",
            cik="999001",
            form_type="10-q",
            accession_number="0000999001-26-000001",
            filing_date=date(2026, 7, 6),
            metadata=ProviderMetadata(provider="fixture"),
        )
    )
    first.fundamental_metrics.append(
        FundamentalMetric(
            symbol="aapl",
            cik="999001",
            metric="revenues",
            taxonomy="us-gaap",
            tag="Revenues",
            value="123.45",
            unit="USD",
            metadata=ProviderMetadata(provider="fixture"),
        )
    )

    assert len(first.company_identities) == 1
    assert len(first.sec_filings) == 1
    assert len(first.fundamental_metrics) == 1
    assert second.company_identities == []
    assert second.sec_filings == []
    assert second.fundamental_metrics == []
    assert second.quarterly_fundamental_metrics == []


def test_daily_price_record_uses_decimal_price_fields() -> None:
    record = DailyPriceRecord(
        symbol="aapl",
        trade_date=date(2026, 7, 6),
        close_price="214.50",
        open_price=Decimal("210.10"),
        high_price="215.25",
        low_price="209.75",
        adjusted_close="214.40",
        metadata=ProviderMetadata(provider="fixture"),
    )

    assert record.symbol == "AAPL"
    assert record.close_price == Decimal("214.50")
    assert record.open_price == Decimal("210.10")
    assert record.high_price == Decimal("215.25")
    assert record.low_price == Decimal("209.75")
    assert record.adjusted_close == Decimal("214.40")
    assert isinstance(record.close_price, Decimal)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("close_price", Decimal("-0.01")),
        ("open_price", Decimal("-0.01")),
        ("high_price", Decimal("-0.01")),
        ("low_price", Decimal("-0.01")),
        ("adjusted_close", Decimal("-0.01")),
        ("volume", -1),
        ("close_price", Decimal("NaN")),
        ("close_price", Decimal("Infinity")),
    ],
)
def test_daily_price_record_rejects_invalid_ohlcv_values(field: str, value: object) -> None:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "trade_date": date(2026, 7, 6),
        "close_price": Decimal("214.50"),
        "metadata": ProviderMetadata(provider="fixture"),
    }
    values[field] = value

    with pytest.raises(ValidationError):
        DailyPriceRecord(**values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"high_price": Decimal("99"), "low_price": Decimal("100")},
        {"high_price": Decimal("101"), "open_price": Decimal("102")},
        {"low_price": Decimal("99"), "open_price": Decimal("98")},
        {"high_price": Decimal("101"), "close_price": Decimal("102")},
        {"low_price": Decimal("99"), "close_price": Decimal("98")},
    ],
)
def test_daily_price_record_rejects_open_or_close_outside_supplied_bounds(
    overrides: dict[str, Decimal],
) -> None:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "trade_date": date(2026, 7, 6),
        "close_price": Decimal("100"),
        "metadata": ProviderMetadata(provider="fixture"),
    }
    values.update(overrides)

    with pytest.raises(ValidationError):
        DailyPriceRecord(**values)


def test_daily_price_record_keeps_adjusted_close_independent_of_unadjusted_bounds() -> None:
    record = DailyPriceRecord(
        symbol="AAPL",
        trade_date=date(2026, 7, 6),
        open_price=Decimal("100"),
        high_price=Decimal("102"),
        low_price=Decimal("99"),
        close_price=Decimal("101"),
        adjusted_close=Decimal("80"),
        volume=0,
        metadata=ProviderMetadata(provider="fixture"),
    )

    assert record.adjusted_close == Decimal("80")


def test_sec_schemas_normalize_symbol_cik_and_form_type() -> None:
    metadata = ProviderMetadata(provider="sec_edgar")
    identity = CompanyIdentity(
        symbol="aapl",
        cik=999001,
        company_name="Apple Inc.",
        tickers=["AAPL"],
        exchanges=["Nasdaq"],
        metadata=metadata,
    )
    filing = SecFiling(
        symbol="EXMP",
        cik="9990001",
        form_type="8-k",
        accession_number="0009990001-26-000001",
        filing_date=date(2026, 7, 6),
        metadata=metadata,
    )
    metric = FundamentalMetric(
        symbol="msft",
        cik="999002",
        metric="revenues",
        taxonomy="us-gaap",
        tag="Revenues",
        value="123456789.01",
        unit="USD",
        form_type="10-q",
        metadata=metadata,
    )

    assert identity.symbol == "AAPL"
    assert identity.cik == "0000999001"
    assert filing.symbol == "EXMP"
    assert filing.cik == "0009990001"
    assert filing.form_type == "8-K"
    assert metric.symbol == "MSFT"
    assert metric.cik == "0000999002"
    assert metric.form_type == "10-Q"


def test_fundamental_metric_value_uses_decimal() -> None:
    metric = FundamentalMetric(
        symbol="aapl",
        cik="999001",
        metric="revenues",
        taxonomy="us-gaap",
        tag="Revenues",
        value="123456789.01",
        unit="USD",
        metadata=ProviderMetadata(provider="fixture"),
    )

    assert metric.value == Decimal("123456789.01")
    assert isinstance(metric.value, Decimal)
