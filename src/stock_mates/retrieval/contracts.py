from __future__ import annotations

import re
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stock_mates.retrieval.schema_catalog import NormalizedSchemaId


class SemanticCapabilityId(StrEnum):
    COMPANY_IDENTITY = "company.identity"
    CURRENT_QUOTE = "market.current_quote"
    HISTORICAL_OHLCV_DAILY = "market.historical_ohlcv.daily"
    TECHNICAL_INDICATORS = "analysis.technical_indicators"
    FUNDAMENTALS = "company.fundamentals"
    SEC_FILINGS = "regulatory.sec_filings"
    COMPANY_NEWS = "news.company"
    SECTOR_CONTEXT = "context.sector"
    INDUSTRY_CONTEXT = "context.industry"
    PEER_CONTEXT = "context.peers"
    MARKET_BENCHMARK_CONTEXT = "context.market_benchmark"
    MACROECONOMIC_INDICATORS = "macro.indicators"
    INTEREST_RATES = "macro.interest_rates"
    CURRENCIES = "market.currencies"
    COMMODITIES = "market.commodities"
    EARNINGS_CYCLE = "company.earnings_cycle"
    EVENTS_CATALYSTS = "news.events_catalysts"
    REGULATORY_CONTEXT = "context.regulatory"
    GEOPOLITICAL_CONTEXT = "context.geopolitical"
    RESEARCH_TECHNOLOGY_CONTEXT = "research.technology"
    SOCIAL_SENTIMENT_CONTEXT = "social.sentiment"
    GOVERNMENT_CONTRACT_CONTEXT = "government.contracts"
    SPACE_CONTEXT = "government.space"


class BindingKind(StrEnum):
    DIRECT_HTTP = "direct_http"
    PYTHON_LIBRARY = "python_library"
    LOCAL_DERIVED = "local_derived"
    MCP_TOOL = "mcp_tool"


class SupportLevel(StrEnum):
    IMPLEMENTED = "implemented"
    CONDITIONAL = "conditional"
    RESERVED = "reserved"
    UNSUPPORTED = "unsupported"


class PlanningRole(StrEnum):
    AUTHORITATIVE = "authoritative"
    PREFERRED = "preferred"
    FALLBACK = "fallback"
    SUPPLEMENTAL = "supplemental"
    DERIVED = "derived"


class DataGranularity(StrEnum):
    DAILY = "daily"
    INTRADAY = "intraday"


class BindingEligibilityStatus(StrEnum):
    ELIGIBLE = "eligible"
    DISABLED = "disabled"
    UNCONFIGURED = "unconfigured"
    NOT_IMPLEMENTED = "not_implemented"
    POLICY_BLOCKED = "policy_blocked"


class LookupDisposition(StrEnum):
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"
    CANDIDATES = "candidates"


class PolicyDecision(StrEnum):
    ALLOWED = "allowed"
    PROHIBITED = "prohibited"
    UNKNOWN = "unknown"
    REQUIRES_REVIEW = "requires_review"


class PolicyReviewStatus(StrEnum):
    UNREVIEWED = "unreviewed"
    IN_REVIEW = "in_review"
    REVIEWED = "reviewed"


class TransportKind(StrEnum):
    STDIO = "stdio"
    STREAMABLE_HTTP = "streamable_http"
    LEGACY_SSE = "legacy_sse"


def _validate_identifier(value: str, *, label: str) -> str:
    normalized = value.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*", normalized):
        raise ValueError(f"{label} must be a stable lowercase identifier")
    return normalized


class DataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: str
    capability_id: SemanticCapabilityId
    symbol: str | None = None
    market: str | None = None
    instrument_type: str | None = None
    as_of_date: date | None = None
    lookback_days: int | None = Field(default=None, gt=0, le=3650)
    freshness_seconds: int | None = Field(default=None, gt=0, le=31_536_000)
    item_limit: int | None = Field(default=None, gt=0, le=1000)
    granularity: DataGranularity = DataGranularity.DAILY

    @field_validator("request_id")
    @classmethod
    def _validate_request_id(cls, value: str) -> str:
        return _validate_identifier(value, label="request_id")

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("symbol must not be blank")
        return normalized

    @model_validator(mode="after")
    def _validate_daily_ohlcv(self) -> DataRequest:
        if (
            self.capability_id is SemanticCapabilityId.HISTORICAL_OHLCV_DAILY
            and self.granularity is not DataGranularity.DAILY
        ):
            raise ValueError("daily historical OHLCV requests require daily granularity")
        return self


class SemanticCapability(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    capability_id: SemanticCapabilityId
    category: str
    input_contract_id: str
    support_level: SupportLevel = SupportLevel.IMPLEMENTED
    output_schema_id: NormalizedSchemaId | None = None
    output_schema_version: int | None = Field(default=None, gt=0)
    evidence_role: str

    @field_validator("category", "input_contract_id", "evidence_role")
    @classmethod
    def _validate_text_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return _validate_identifier(value, label=field_name)

    @model_validator(mode="after")
    def _validate_schema_version(self) -> SemanticCapability:
        if self.support_level in {SupportLevel.IMPLEMENTED, SupportLevel.CONDITIONAL}:
            if self.output_schema_id is None or self.output_schema_version is None:
                raise ValueError("implemented capability requires an output schema and version")
        if self.output_schema_id is None and self.output_schema_version is None:
            return self
        if self.output_schema_id is None or self.output_schema_version is None:
            raise ValueError("output schema ID and version must be declared together")
        expected_suffix = f".v{self.output_schema_version}"
        if not self.output_schema_id.value.endswith(expected_suffix):
            raise ValueError("output schema version does not match schema ID")
        return self


class SourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    policy_id: str
    ultimate_source: str
    source_quality: str
    evidence_role: str
    terms_reference: str | None = None
    license_reference: str | None = None
    policy_review_status: PolicyReviewStatus
    policy_reviewed_at: date | None = None
    policy_review_version: str
    internal_analysis: PolicyDecision
    derived_report_text: PolicyDecision
    storage: PolicyDecision
    raw_redistribution: PolicyDecision
    outbound_export: PolicyDecision

    @field_validator("policy_id", "source_quality", "evidence_role")
    @classmethod
    def _validate_policy_ids(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return _validate_identifier(value, label=field_name)

    @field_validator("ultimate_source", "terms_reference", "license_reference")
    @classmethod
    def _reject_secret_metadata(cls, value: str | None) -> str | None:
        if value is not None and re.search(
            r"(?i)(authorization|bearer\s|token=|api[_-]?key=|secret=)", value
        ):
            raise ValueError("source-policy metadata must not contain secret values")
        return value

    @model_validator(mode="after")
    def _validate_review_metadata(self) -> SourcePolicy:
        if self.policy_review_status is PolicyReviewStatus.REVIEWED and not self.policy_reviewed_at:
            raise ValueError("reviewed source policy requires policy_reviewed_at")
        if self.policy_review_status is not PolicyReviewStatus.REVIEWED and self.policy_reviewed_at:
            raise ValueError("unreviewed source policy cannot claim a review date")
        return self

    @property
    def allows_raw_redistribution(self) -> bool:
        return self.raw_redistribution is PolicyDecision.ALLOWED

    @property
    def allows_outbound_export(self) -> bool:
        return self.outbound_export is PolicyDecision.ALLOWED


class ConnectionTransport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transport_id: str
    provider_id: str
    kind: TransportKind
    public_endpoint_origin: str | None = None
    approved: bool = False

    @field_validator("transport_id", "provider_id")
    @classmethod
    def _validate_transport_ids(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return _validate_identifier(value, label=field_name)

    @field_validator("public_endpoint_origin")
    @classmethod
    def _validate_public_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "?" in value or "#" in value or re.search(
            r"(?i)(authorization|bearer|token|api[_-]?key|secret)", value
        ):
            raise ValueError("transport endpoint must not contain secret metadata")
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", value):
            raise ValueError("transport endpoint must be a public HTTPS origin")
        return value


class BindingEligibility(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    binding_id: str
    status: BindingEligibilityStatus
    reason: str | None = None

    @field_validator("binding_id")
    @classmethod
    def _validate_binding_id(cls, value: str) -> str:
        return _validate_identifier(value, label="binding_id")


class CapabilityLookupResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    capability_id: SemanticCapabilityId
    disposition: LookupDisposition
    candidates: tuple[ProviderBinding, ...] = ()
    gaps: tuple[str, ...] = ()


class ProviderBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str
    binding_id: str
    capability_id: SemanticCapabilityId
    binding_kind: BindingKind
    support_level: SupportLevel
    planning_role: PlanningRole
    output_schema_id: NormalizedSchemaId
    prerequisite_capability_ids: tuple[SemanticCapabilityId, ...] = ()
    derivation_id: str | None = None
    derivation_version: str | None = None
    limitations: tuple[str, ...] = ()
    priority: int = Field(ge=0)
    source_policy_id: str
    credential_setting_names: tuple[str, ...] = ()
    enablement_setting_name: str | None = None
    transport_id: str | None = None

    @field_validator("provider_id", "binding_id", "source_policy_id", "derivation_id")
    @classmethod
    def _validate_ids(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return _validate_identifier(value, label=field_name)

    @field_validator("credential_setting_names")
    @classmethod
    def _validate_credential_setting_names(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        pattern = re.compile(
            r"[a-z][a-z0-9_]*(?:api_key|access_token|user_agent|client_id|client_secret)"
        )
        if any(not pattern.fullmatch(value) for value in values):
            raise ValueError("credential metadata must contain setting names only")
        return values

    @field_validator("enablement_setting_name")
    @classmethod
    def _validate_enablement_setting_name(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[a-z][a-z0-9_]*_enabled", value):
            raise ValueError("enablement metadata must contain a setting name")
        return value

    @model_validator(mode="after")
    def _validate_binding_shape(self) -> ProviderBinding:
        if self.support_level is SupportLevel.CONDITIONAL and not self.limitations:
            raise ValueError("conditional bindings require limitations")
        if self.binding_kind is BindingKind.LOCAL_DERIVED:
            if not self.prerequisite_capability_ids:
                raise ValueError("local-derived bindings require a prerequisite capability")
            if not self.derivation_id or not self.derivation_version:
                raise ValueError("local-derived bindings require derivation ID and version")
            if not self.limitations:
                raise ValueError("local-derived bindings require input limitations")
        elif self.derivation_id or self.derivation_version or self.prerequisite_capability_ids:
            raise ValueError("only local-derived bindings may declare derivation metadata")
        if self.binding_kind is BindingKind.MCP_TOOL and not self.transport_id:
            raise ValueError("MCP bindings require a transport ID")
        if self.binding_kind is not BindingKind.MCP_TOOL and self.transport_id:
            raise ValueError("only MCP bindings may reference a transport")
        return self
