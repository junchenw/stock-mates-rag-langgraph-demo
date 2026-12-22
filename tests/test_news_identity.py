from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from stock_mates.storage.news_identity import (
    NEWS_IDENTITY_VERSION,
    build_news_identity,
)


def test_news_identity_normalizes_equivalent_provider_item_values() -> None:
    first = build_news_identity(
        provider="  Finnhub  ",
        symbol=" aapl ",
        source="  Reute\u0301rs  Wire ",
        headline="  Caf\u00e9   earnings update  ",
        published_at=datetime(2026, 7, 16, 8, 30, 15, 123456, tzinfo=UTC),
        source_url="HTTPS://EXAMPLE.COM:443/story?q=1#section",
    )
    second = build_news_identity(
        provider="finnhub",
        symbol="AAPL",
        source="REUT\u00c9RS wire",
        headline="Caf\u00e9 earnings update",
        published_at=datetime(
            2026,
            7,
            16,
            18,
            30,
            15,
            123456,
            tzinfo=timezone(timedelta(hours=10)),
        ),
        source_url="https://example.com/story?q=1",
    )

    assert first.version == NEWS_IDENTITY_VERSION == "news-item-identity.v1"
    assert first.digest == second.digest
    assert first.canonical_fields == second.canonical_fields


def test_news_identity_treats_naive_time_as_utc_and_blank_url_as_null() -> None:
    values = {
        "provider": "fixture",
        "symbol": "AAPL",
        "source": "Fixture",
        "headline": "Headline",
    }
    naive = build_news_identity(
        **values,
        published_at=datetime(2026, 7, 16, 8, 0),
        source_url="   ",
    )
    aware = build_news_identity(
        **values,
        published_at=datetime(2026, 7, 16, 8, 0, tzinfo=UTC),
        source_url=None,
    )

    assert naive.digest == aware.digest
    assert naive.canonical_fields["published_at"] == "2026-07-16T08:00:00.000000Z"
    assert naive.canonical_fields["source_url"] is None


def test_news_identity_preserves_exact_case_path_and_query_order_differences() -> None:
    values = {
        "provider": "fixture",
        "symbol": "AAPL",
        "source": "Fixture",
        "headline": "Headline",
        "published_at": None,
    }
    baseline = build_news_identity(
        **values,
        source_url="https://example.com/Story?a=1&b=2",
    )
    path_case = build_news_identity(
        **values,
        source_url="https://example.com/story?a=1&b=2",
    )
    query_order = build_news_identity(
        **values,
        source_url="https://example.com/Story?b=2&a=1",
    )
    headline_case = build_news_identity(
        **{**values, "headline": "headline"},
        source_url="https://example.com/Story?a=1&b=2",
    )

    assert len(
        {baseline.digest, path_case.digest, query_order.digest, headline_case.digest}
    ) == 4
