from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from stock_mates.data.schemas import MacroIndicatorObservation, ProviderMetadata
from stock_mates.retrieval.contracts import (
    BindingKind,
    DataGranularity,
    DataRequest,
    PlanningRole,
    ProviderBinding,
    SemanticCapabilityId,
    SupportLevel,
)
from stock_mates.retrieval.schema_catalog import NormalizedSchemaId


def test_macro_indicator_v1_contract_does_not_gain_v2_fields() -> None:
    fetched_at = datetime(2026, 7, 29, 1, 2, 3, tzinfo=timezone.utc)
    base = {
        "series_id": "CUSR0000SA0",
        "observation_date": date(2026, 6, 1),
        "value": Decimal("328.192"),
        "metadata": ProviderMetadata(provider="bls", fetched_at=fetched_at),
    }

    observation = MacroIndicatorObservation(**base)

    assert "release_status" not in type(observation).model_fields
    assert "footnotes" not in type(observation).model_fields
    assert observation.model_dump(mode="json") == {
        "series_id": "CUSR0000SA0",
        "observation_date": "2026-06-01",
        "value": "328.192",
        "title": None,
        "units": None,
        "frequency": None,
        "metadata": {
            "provider": "bls",
            "source": None,
            "source_url": None,
            "fetched_at": "2026-07-29T01:02:03Z",
        },
    }


def test_data_request_normalizes_symbol_and_uses_explicit_units() -> None:
    request = DataRequest(
        request_id="request-001",
        capability_id=SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
        symbol=" aapl ",
        as_of_date=date(2026, 7, 11),
        lookback_days=365,
        freshness_seconds=86_400,
        item_limit=400,
    )

    assert request.symbol == "AAPL"
    assert request.granularity is DataGranularity.DAILY
    assert request.as_of_date == date(2026, 7, 11)


@pytest.mark.parametrize(
    ("field", "value"),
    [("lookback_days", 0), ("freshness_seconds", 0), ("item_limit", 0), ("item_limit", 1001)],
)
def test_data_request_rejects_unsafe_constraint_bounds(field: str, value: int) -> None:
    values = {
        "request_id": "request-001",
        "capability_id": SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
        "symbol": "AAPL",
        field: value,
    }
    with pytest.raises(ValidationError):
        DataRequest.model_validate(values)


def test_daily_ohlcv_request_rejects_intraday_granularity_and_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="daily"):
        DataRequest(
            request_id="request-001",
            capability_id=SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
            symbol="AAPL",
            granularity=DataGranularity.INTRADAY,
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        DataRequest.model_validate(
            {
                "request_id": "request-001",
                "capability_id": "market.current_quote",
                "symbol": "AAPL",
                "exchange": "NASDAQ",
            }
        )


def test_local_derived_binding_requires_prerequisite_derivation_and_limitations() -> None:
    binding = ProviderBinding(
        provider_id="stock_mates",
        binding_id="stock_mates.technical-indicators",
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
    )

    assert binding.prerequisite_capability_ids == (
        SemanticCapabilityId.HISTORICAL_OHLCV_DAILY,
    )

    invalid = binding.model_dump()
    invalid["prerequisite_capability_ids"] = ()
    with pytest.raises(ValidationError, match="prerequisite"):
        ProviderBinding.model_validate(invalid)


def test_binding_identity_is_independent_from_provider_and_capability() -> None:
    common = {
        "provider_id": "finnhub",
        "capability_id": SemanticCapabilityId.CURRENT_QUOTE,
        "binding_kind": BindingKind.DIRECT_HTTP,
        "support_level": SupportLevel.IMPLEMENTED,
        "planning_role": PlanningRole.PREFERRED,
        "output_schema_id": NormalizedSchemaId.CURRENT_QUOTE_V1,
        "priority": 10,
        "source_policy_id": "finnhub.market-data",
    }
    first = ProviderBinding(binding_id="finnhub.current-quote", **common)
    second = ProviderBinding(binding_id="finnhub.current-quote-v2", **common)

    assert first.provider_id == second.provider_id == "finnhub"
    assert first.capability_id == second.capability_id
    assert first.binding_id != second.binding_id


def test_binding_rejects_secret_values_in_configuration_metadata() -> None:
    values = {
        "provider_id": "finnhub",
        "binding_id": "finnhub.current-quote",
        "capability_id": SemanticCapabilityId.CURRENT_QUOTE,
        "binding_kind": BindingKind.DIRECT_HTTP,
        "support_level": SupportLevel.IMPLEMENTED,
        "planning_role": PlanningRole.PREFERRED,
        "output_schema_id": NormalizedSchemaId.CURRENT_QUOTE_V1,
        "priority": 10,
        "source_policy_id": "finnhub.market-data",
    }

    with pytest.raises(ValidationError, match="setting name"):
        ProviderBinding(
            **values,
            credential_setting_names=("live-secret-value",),
        )

    with pytest.raises(ValidationError, match="setting name"):
        ProviderBinding(
            **values,
            enablement_setting_name="true",
        )
