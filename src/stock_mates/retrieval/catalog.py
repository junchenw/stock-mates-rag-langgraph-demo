from __future__ import annotations

from datetime import date

from stock_mates.retrieval.contracts import (
    BindingKind,
    PlanningRole,
    PolicyDecision,
    PolicyReviewStatus,
    ProviderBinding,
    SemanticCapability,
    SemanticCapabilityId,
    SourcePolicy,
    SupportLevel,
)
from stock_mates.retrieval.registry import CapabilityRegistry
from stock_mates.retrieval.schema_catalog import NormalizedSchemaId


_CAPABILITY_SCHEMAS: dict[
    SemanticCapabilityId,
    tuple[NormalizedSchemaId, SupportLevel],
] = {
    SemanticCapabilityId.COMPANY_IDENTITY: (
        NormalizedSchemaId.COMPANY_IDENTITY_V1,
        SupportLevel.CONDITIONAL,
    ),
    SemanticCapabilityId.CURRENT_QUOTE: (
        NormalizedSchemaId.CURRENT_QUOTE_V1,
        SupportLevel.IMPLEMENTED,
    ),
    SemanticCapabilityId.HISTORICAL_OHLCV_DAILY: (
        NormalizedSchemaId.DAILY_PRICE_V1,
        SupportLevel.CONDITIONAL,
    ),
    SemanticCapabilityId.TECHNICAL_INDICATORS: (
        NormalizedSchemaId.TECHNICAL_SNAPSHOT_V1,
        SupportLevel.CONDITIONAL,
    ),
    SemanticCapabilityId.FUNDAMENTALS: (
        NormalizedSchemaId.FUNDAMENTAL_METRIC_V1,
        SupportLevel.CONDITIONAL,
    ),
    SemanticCapabilityId.SEC_FILINGS: (
        NormalizedSchemaId.SEC_FILING_V1,
        SupportLevel.CONDITIONAL,
    ),
    SemanticCapabilityId.COMPANY_NEWS: (
        NormalizedSchemaId.NEWS_ITEM_V1,
        SupportLevel.IMPLEMENTED,
    ),
    SemanticCapabilityId.MACROECONOMIC_INDICATORS: (
        NormalizedSchemaId.MACRO_INDICATOR_V2,
        SupportLevel.CONDITIONAL,
    ),
    SemanticCapabilityId.INTEREST_RATES: (
        NormalizedSchemaId.MACRO_INDICATOR_V1,
        SupportLevel.CONDITIONAL,
    ),
}


def build_static_registry() -> CapabilityRegistry:
    capabilities = tuple(_capability(capability_id) for capability_id in SemanticCapabilityId)
    policies = _source_policies()
    bindings = _bindings()
    return CapabilityRegistry(
        capabilities=capabilities,
        bindings=bindings,
        source_policies=policies,
    )


def _capability(capability_id: SemanticCapabilityId) -> SemanticCapability:
    configured = _CAPABILITY_SCHEMAS.get(capability_id)
    if configured is None:
        return SemanticCapability(
            capability_id=capability_id,
            category=capability_id.value.split(".", 1)[0],
            input_contract_id="planning-context.v1",
            support_level=SupportLevel.UNSUPPORTED,
            evidence_role="reserved",
        )
    schema_id, support_level = configured
    if capability_id is SemanticCapabilityId.HISTORICAL_OHLCV_DAILY:
        input_contract_id = "instrument-symbol-date-range.v1"
    elif capability_id in {
        SemanticCapabilityId.MACROECONOMIC_INDICATORS,
        SemanticCapabilityId.INTEREST_RATES,
    }:
        input_contract_id = "macro-series-date-range.v1"
    else:
        input_contract_id = "instrument-symbol.v1"
    return SemanticCapability(
        capability_id=capability_id,
        category=capability_id.value.split(".", 1)[0],
        input_contract_id=input_contract_id,
        support_level=support_level,
        output_schema_id=schema_id,
        output_schema_version=int(schema_id.value.rsplit(".v", 1)[1]),
        evidence_role=(
            "derived"
            if capability_id is SemanticCapabilityId.TECHNICAL_INDICATORS
            else "observed"
        ),
    )


def _source_policies() -> tuple[SourcePolicy, ...]:
    return (
        _source_policy("alpha-vantage.market-data", "Alpha Vantage", "commercial_provider", "supplemental"),
        _bls_source_policy(),
        _source_policy("finnhub.market-data", "Finnhub", "commercial_provider", "supplemental"),
        _sec_source_policy(),
        _source_policy("stock-mates.local-derived", "Stock Mates deterministic analysis", "local_derived", "derived", local=True),
        _source_policy("tiingo.market-data", "Tiingo", "commercial_provider", "supplemental"),
        _tiingo_news_source_policy(),
        _treasury_source_policy(),
        _source_policy("yfinance.market-data", "Yahoo Finance via yfinance", "library_fallback", "supplemental"),
    )


def _source_policy(
    policy_id: str,
    ultimate_source: str,
    source_quality: str,
    evidence_role: str,
    *,
    local: bool = False,
) -> SourcePolicy:
    return SourcePolicy(
        policy_id=policy_id,
        ultimate_source=ultimate_source,
        source_quality=source_quality,
        evidence_role=evidence_role,
        terms_reference=None,
        license_reference=None,
        policy_review_status=PolicyReviewStatus.UNREVIEWED,
        policy_reviewed_at=None,
        policy_review_version="1",
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=(PolicyDecision.ALLOWED if local else PolicyDecision.REQUIRES_REVIEW),
        storage=PolicyDecision.REQUIRES_REVIEW,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )


def _sec_source_policy() -> SourcePolicy:
    return SourcePolicy(
        policy_id="sec-edgar.public-data",
        ultimate_source="SEC EDGAR",
        source_quality="government_primary",
        evidence_role="primary",
        terms_reference="https://www.sec.gov/about/developer-resources",
        license_reference="https://www.sec.gov/about/webmaster-frequently-asked-questions",
        policy_review_status=PolicyReviewStatus.REVIEWED,
        policy_reviewed_at=date(2026, 7, 17),
        policy_review_version="3",
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=PolicyDecision.ALLOWED,
        storage=PolicyDecision.ALLOWED,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )


def _bls_source_policy() -> SourcePolicy:
    return SourcePolicy(
        policy_id="bls.public-data",
        ultimate_source="U.S. Bureau of Labor Statistics",
        source_quality="government_primary",
        evidence_role="primary",
        terms_reference="https://www.bls.gov/developers/termsOfService.htm",
        license_reference="https://www.bls.gov/opub/copyright-information.htm",
        policy_review_status=PolicyReviewStatus.REVIEWED,
        policy_reviewed_at=date(2026, 7, 29),
        policy_review_version="2",
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=PolicyDecision.ALLOWED,
        storage=PolicyDecision.ALLOWED,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )


def _tiingo_news_source_policy() -> SourcePolicy:
    return SourcePolicy(
        policy_id="tiingo.news-data",
        ultimate_source="Tiingo News (commercial news aggregation)",
        source_quality="commercial_provider",
        evidence_role="supplemental",
        terms_reference="https://www.tiingo.com/about/terms",
        license_reference="https://www.tiingo.com/documentation/news",
        policy_review_status=PolicyReviewStatus.REVIEWED,
        policy_reviewed_at=date(2026, 7, 29),
        policy_review_version="2",
        internal_analysis=PolicyDecision.PROHIBITED,
        derived_report_text=PolicyDecision.REQUIRES_REVIEW,
        storage=PolicyDecision.ALLOWED,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )


def _treasury_source_policy() -> SourcePolicy:
    return SourcePolicy(
        policy_id="us-treasury.interest-rate-data",
        ultimate_source="U.S. Department of the Treasury",
        source_quality="government_primary",
        evidence_role="primary",
        terms_reference=(
            "https://home.treasury.gov/treasury-daily-interest-rate-xml-feed"
        ),
        license_reference="https://home.treasury.gov/subfooter/site-policies-and-notices",
        policy_review_status=PolicyReviewStatus.REVIEWED,
        policy_reviewed_at=date(2026, 7, 30),
        policy_review_version="1",
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=PolicyDecision.ALLOWED,
        storage=PolicyDecision.ALLOWED,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )


def _bindings() -> tuple[ProviderBinding, ...]:
    return (
        ProviderBinding(
            provider_id="bls",
            binding_id="bls.macro-indicators",
            capability_id=SemanticCapabilityId.MACROECONOMIC_INDICATORS,
            binding_kind=BindingKind.DIRECT_HTTP,
            support_level=SupportLevel.IMPLEMENTED,
            planning_role=PlanningRole.AUTHORITATIVE,
            output_schema_id=NormalizedSchemaId.MACRO_INDICATOR_V2,
            limitations=(
                "Curated BLS monthly macro series only; this binding does not "
                "provide interest-rate observations.",
            ),
            priority=10,
            source_policy_id="bls.public-data",
            credential_setting_names=("bls_api_key",),
            enablement_setting_name="bls_macro_report_enabled",
        ),
        ProviderBinding(
            provider_id="us_treasury",
            binding_id="us-treasury.par-yield-curve",
            capability_id=SemanticCapabilityId.INTEREST_RATES,
            binding_kind=BindingKind.DIRECT_HTTP,
            support_level=SupportLevel.IMPLEMENTED,
            planning_role=PlanningRole.AUTHORITATIVE,
            output_schema_id=NormalizedSchemaId.MACRO_INDICATOR_V1,
            limitations=(
                "Latest complete same-date 2-Year and 10-Year Treasury par "
                "yields only; observations older than 14 days fail closed.",
            ),
            priority=10,
            source_policy_id="us-treasury.interest-rate-data",
            enablement_setting_name="treasury_rates_report_enabled",
        ),
        _binding(
            "finnhub",
            "finnhub.current-quote",
            SemanticCapabilityId.CURRENT_QUOTE,
            NormalizedSchemaId.CURRENT_QUOTE_V1,
            PlanningRole.PREFERRED,
            10,
            "finnhub.market-data",
            credential="finnhub_api_key",
        ),
        _binding(
            "finnhub",
            "finnhub.daily-price",
            SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
            NormalizedSchemaId.DAILY_PRICE_V1,
            PlanningRole.PREFERRED,
            10,
            "finnhub.market-data",
            credential="finnhub_api_key",
            conditional="Historical candle entitlement or endpoint availability may be absent.",
        ),
        _binding(
            "finnhub",
            "finnhub.company-news",
            SemanticCapabilityId.COMPANY_NEWS,
            NormalizedSchemaId.NEWS_ITEM_V1,
            PlanningRole.PREFERRED,
            10,
            "finnhub.market-data",
            credential="finnhub_api_key",
        ),
        _binding(
            "alpha_vantage",
            "alpha-vantage.daily-price",
            SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
            NormalizedSchemaId.DAILY_PRICE_V1,
            PlanningRole.FALLBACK,
            20,
            "alpha-vantage.market-data",
            credential="alpha_vantage_api_key",
            conditional="Adjusted history may require entitlement and compact history may be short.",
        ),
        _binding(
            "tiingo",
            "tiingo.daily-price",
            SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
            NormalizedSchemaId.DAILY_PRICE_V1,
            PlanningRole.FALLBACK,
            30,
            "tiingo.market-data",
            credential="tiingo_api_key",
        ),
        _binding(
            "tiingo",
            "tiingo.company-news",
            SemanticCapabilityId.COMPANY_NEWS,
            NormalizedSchemaId.NEWS_ITEM_V1,
            PlanningRole.FALLBACK,
            25,
            "tiingo.news-data",
            credential="tiingo_api_key",
            conditional="Tiingo News entitlement may be plan-limited and distinct from EOD price access.",
        ),
        _binding(
            "yfinance",
            "yfinance.current-quote",
            SemanticCapabilityId.CURRENT_QUOTE,
            NormalizedSchemaId.CURRENT_QUOTE_V1,
            PlanningRole.FALLBACK,
            40,
            "yfinance.market-data",
            enablement="yfinance_enabled",
        ),
        _binding(
            "yfinance",
            "yfinance.daily-price",
            SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
            NormalizedSchemaId.DAILY_PRICE_V1,
            PlanningRole.FALLBACK,
            40,
            "yfinance.market-data",
            enablement="yfinance_enabled",
        ),
        _binding(
            "yfinance",
            "yfinance.company-news",
            SemanticCapabilityId.COMPANY_NEWS,
            NormalizedSchemaId.NEWS_ITEM_V1,
            PlanningRole.FALLBACK,
            40,
            "yfinance.market-data",
            enablement="yfinance_enabled",
        ),
        _binding(
            "sec_edgar",
            "sec-edgar.company-identity",
            SemanticCapabilityId.COMPANY_IDENTITY,
            NormalizedSchemaId.COMPANY_IDENTITY_V1,
            PlanningRole.AUTHORITATIVE,
            10,
            "sec-edgar.public-data",
            credential="sec_user_agent",
            conditional="Coverage is limited to supported US public-company identifiers.",
        ),
        _binding(
            "sec_edgar",
            "sec-edgar.filing",
            SemanticCapabilityId.SEC_FILINGS,
            NormalizedSchemaId.SEC_FILING_V1,
            PlanningRole.AUTHORITATIVE,
            10,
            "sec-edgar.public-data",
            credential="sec_user_agent",
            conditional="Coverage depends on a resolvable SEC company identity.",
        ),
        _binding(
            "sec_edgar",
            "sec-edgar.fundamental-metric",
            SemanticCapabilityId.FUNDAMENTALS,
            NormalizedSchemaId.FUNDAMENTAL_METRIC_V1,
            PlanningRole.AUTHORITATIVE,
            10,
            "sec-edgar.public-data",
            credential="sec_user_agent",
            conditional="Only the repository's selected SEC Company Facts metrics are normalized.",
        ),
        ProviderBinding(
            provider_id="stock_mates",
            binding_id="stock-mates.technical-indicators",
            capability_id=SemanticCapabilityId.TECHNICAL_INDICATORS,
            binding_kind=BindingKind.LOCAL_DERIVED,
            support_level=SupportLevel.CONDITIONAL,
            planning_role=PlanningRole.DERIVED,
            output_schema_id=NormalizedSchemaId.TECHNICAL_SNAPSHOT_V1,
            prerequisite_capability_ids=(SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,),
            derivation_id="stock_mates.technical_indicators",
            derivation_version="1",
            limitations=("Insufficient OHLCV history leaves longer-window indicators unavailable.",),
            priority=100,
            source_policy_id="stock-mates.local-derived",
        ),
    )


def _binding(
    provider_id: str,
    binding_id: str,
    capability_id: SemanticCapabilityId,
    output_schema_id: NormalizedSchemaId,
    planning_role: PlanningRole,
    priority: int,
    source_policy_id: str,
    *,
    credential: str | None = None,
    enablement: str | None = None,
    conditional: str | None = None,
) -> ProviderBinding:
    return ProviderBinding(
        provider_id=provider_id,
        binding_id=binding_id,
        capability_id=capability_id,
        binding_kind=BindingKind.DIRECT_HTTP if provider_id != "yfinance" else BindingKind.PYTHON_LIBRARY,
        support_level=SupportLevel.CONDITIONAL if conditional else SupportLevel.IMPLEMENTED,
        planning_role=planning_role,
        output_schema_id=output_schema_id,
        limitations=(conditional,) if conditional else (),
        priority=priority,
        source_policy_id=source_policy_id,
        credential_setting_names=(credential,) if credential else (),
        enablement_setting_name=enablement,
    )
