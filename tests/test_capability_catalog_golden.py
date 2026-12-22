from __future__ import annotations

import json
from datetime import date

from stock_mates.retrieval.catalog import build_static_registry
from stock_mates.retrieval.contracts import (
    BindingKind,
    PlanningRole,
    PolicyDecision,
    PolicyReviewStatus,
    SemanticCapabilityId,
)
from stock_mates.retrieval.schema_catalog import NormalizedSchemaId


EXPECTED_CAPABILITY_IDS = tuple(sorted(item.value for item in SemanticCapabilityId))

EXPECTED_BINDINGS = {
    "alpha-vantage.daily-price": ("alpha_vantage", "market.historical_ohlcv.daily", "daily_price.v1", "fallback"),
    "bls.macro-indicators": ("bls", "macro.indicators", "macro_indicator.v2", "authoritative"),
    "finnhub.company-news": ("finnhub", "news.company", "news_item.v1", "preferred"),
    "finnhub.current-quote": ("finnhub", "market.current_quote", "current_quote.v1", "preferred"),
    "finnhub.daily-price": ("finnhub", "market.historical_ohlcv.daily", "daily_price.v1", "preferred"),
    "sec-edgar.company-identity": ("sec_edgar", "company.identity", "company_identity.v1", "authoritative"),
    "sec-edgar.fundamental-metric": ("sec_edgar", "company.fundamentals", "fundamental_metric.v1", "authoritative"),
    "sec-edgar.filing": ("sec_edgar", "regulatory.sec_filings", "sec_filing.v1", "authoritative"),
    "stock-mates.technical-indicators": ("stock_mates", "analysis.technical_indicators", "technical_snapshot.v1", "derived"),
    "tiingo.company-news": ("tiingo", "news.company", "news_item.v1", "fallback"),
    "tiingo.daily-price": ("tiingo", "market.historical_ohlcv.daily", "daily_price.v1", "fallback"),
    "us-treasury.par-yield-curve": ("us_treasury", "macro.interest_rates", "macro_indicator.v1", "authoritative"),
    "yfinance.company-news": ("yfinance", "news.company", "news_item.v1", "fallback"),
    "yfinance.current-quote": ("yfinance", "market.current_quote", "current_quote.v1", "fallback"),
    "yfinance.daily-price": ("yfinance", "market.historical_ohlcv.daily", "daily_price.v1", "fallback"),
}


def test_shipped_static_catalog_matches_reviewed_golden_contract() -> None:
    registry = build_static_registry()

    assert tuple(item.capability_id.value for item in registry.capabilities) == EXPECTED_CAPABILITY_IDS
    assert {
        item.binding_id: (
            item.provider_id,
            item.capability_id.value,
            item.output_schema_id.value,
            item.planning_role.value,
        )
        for item in registry.bindings
    } == EXPECTED_BINDINGS

    technical = next(
        item for item in registry.bindings if item.binding_id == "stock-mates.technical-indicators"
    )
    assert technical.binding_kind is BindingKind.LOCAL_DERIVED
    assert technical.planning_role is PlanningRole.DERIVED
    assert technical.prerequisite_capability_ids == (
        SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
    )
    assert technical.derivation_id == "stock_mates.technical_indicators"
    assert technical.derivation_version == "1"

    bls = next(
        item for item in registry.bindings if item.binding_id == "bls.macro-indicators"
    )
    assert bls.support_level.value == "implemented"
    assert bls.credential_setting_names == ("bls_api_key",)
    assert bls.enablement_setting_name == "bls_macro_report_enabled"
    capabilities = {item.capability_id: item for item in registry.capabilities}
    assert (
        capabilities[SemanticCapabilityId.MACROECONOMIC_INDICATORS].output_schema_id
        is NormalizedSchemaId.MACRO_INDICATOR_V2
    )
    assert (
        capabilities[SemanticCapabilityId.INTEREST_RATES].output_schema_id
        is NormalizedSchemaId.MACRO_INDICATOR_V1
    )

    assert not registry.transports
    assert all(item.binding_kind is not BindingKind.MCP_TOOL for item in registry.bindings)
    serialized = json.dumps(
        {
            "capabilities": [item.model_dump(mode="json") for item in registry.capabilities],
            "bindings": [item.model_dump(mode="json") for item in registry.bindings],
            "policies": [item.model_dump(mode="json") for item in registry.source_policies],
        },
        sort_keys=True,
    ).lower()
    assert not any(marker in serialized for marker in ("bearer ", "authorization", "token=", "secret="))


def test_reviewed_government_policies_have_storage_permission() -> None:
    policies = {item.policy_id: item for item in build_static_registry().source_policies}
    sec = policies.pop("sec-edgar.public-data")
    bls = policies.pop("bls.public-data")
    tiingo_news = policies.pop("tiingo.news-data")
    treasury = policies.pop("us-treasury.interest-rate-data")

    assert sec.policy_review_status is PolicyReviewStatus.REVIEWED
    assert sec.policy_reviewed_at == date(2026, 7, 17)
    assert sec.policy_review_version == "3"
    assert sec.storage is PolicyDecision.ALLOWED
    assert sec.internal_analysis is PolicyDecision.ALLOWED
    assert sec.derived_report_text is PolicyDecision.ALLOWED
    assert sec.raw_redistribution is PolicyDecision.PROHIBITED
    assert sec.outbound_export is PolicyDecision.PROHIBITED
    assert sec.terms_reference == "https://www.sec.gov/about/developer-resources"
    assert sec.license_reference == "https://www.sec.gov/about/webmaster-frequently-asked-questions"

    assert bls.policy_review_status is PolicyReviewStatus.REVIEWED
    assert bls.policy_reviewed_at == date(2026, 7, 29)
    assert bls.policy_review_version == "2"
    assert bls.storage is PolicyDecision.ALLOWED
    assert bls.internal_analysis is PolicyDecision.ALLOWED
    assert bls.derived_report_text is PolicyDecision.ALLOWED
    assert bls.raw_redistribution is PolicyDecision.PROHIBITED
    assert bls.outbound_export is PolicyDecision.PROHIBITED
    assert bls.terms_reference == "https://www.bls.gov/developers/termsOfService.htm"
    assert bls.license_reference == "https://www.bls.gov/opub/copyright-information.htm"

    assert tiingo_news.policy_review_status is PolicyReviewStatus.REVIEWED
    assert tiingo_news.policy_reviewed_at == date(2026, 7, 29)
    assert tiingo_news.policy_review_version == "2"
    assert tiingo_news.storage is PolicyDecision.ALLOWED
    assert tiingo_news.internal_analysis is PolicyDecision.PROHIBITED
    assert tiingo_news.derived_report_text is PolicyDecision.REQUIRES_REVIEW
    assert tiingo_news.raw_redistribution is PolicyDecision.PROHIBITED
    assert tiingo_news.outbound_export is PolicyDecision.PROHIBITED
    assert tiingo_news.terms_reference == "https://www.tiingo.com/about/terms"
    assert tiingo_news.license_reference == "https://www.tiingo.com/documentation/news"

    assert treasury.policy_review_status is PolicyReviewStatus.REVIEWED
    assert treasury.policy_reviewed_at == date(2026, 7, 30)
    assert treasury.policy_review_version == "1"
    assert treasury.storage is PolicyDecision.ALLOWED
    assert treasury.internal_analysis is PolicyDecision.ALLOWED
    assert treasury.derived_report_text is PolicyDecision.ALLOWED
    assert treasury.raw_redistribution is PolicyDecision.PROHIBITED
    assert treasury.outbound_export is PolicyDecision.PROHIBITED

    assert all(item.policy_review_status is PolicyReviewStatus.UNREVIEWED for item in policies.values())
    assert all(item.policy_reviewed_at is None for item in policies.values())
    assert all(item.policy_review_version == "1" for item in policies.values())
    assert all(item.storage is PolicyDecision.REQUIRES_REVIEW for item in policies.values())
