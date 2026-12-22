from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from stock_mates.retrieval.contracts import (
    BindingEligibility,
    BindingEligibilityStatus,
    BindingKind,
    ConnectionTransport,
    DataRequest,
    LookupDisposition,
    PlanningRole,
    PolicyDecision,
    PolicyReviewStatus,
    ProviderBinding,
    SemanticCapability,
    SemanticCapabilityId,
    SourcePolicy,
    SupportLevel,
    TransportKind,
)
from stock_mates.retrieval.registry import CapabilityRegistry
from stock_mates.retrieval.schema_catalog import NormalizedSchemaId


def _policy() -> SourcePolicy:
    return SourcePolicy(
        policy_id="test.market-data",
        ultimate_source="Test source",
        source_quality="test_fixture",
        evidence_role="primary",
        terms_reference="https://example.test/terms",
        license_reference=None,
        policy_review_status=PolicyReviewStatus.UNREVIEWED,
        policy_reviewed_at=None,
        policy_review_version="1",
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=PolicyDecision.REQUIRES_REVIEW,
        storage=PolicyDecision.REQUIRES_REVIEW,
        raw_redistribution=PolicyDecision.UNKNOWN,
        outbound_export=PolicyDecision.UNKNOWN,
    )


def _capability(
    capability_id: SemanticCapabilityId = SemanticCapabilityId.CURRENT_QUOTE,
    output_schema_id: NormalizedSchemaId = NormalizedSchemaId.CURRENT_QUOTE_V1,
) -> SemanticCapability:
    return SemanticCapability(
        capability_id=capability_id,
        category="market",
        input_contract_id="instrument-symbol.v1",
        output_schema_id=output_schema_id,
        output_schema_version=1,
        evidence_role="observed",
    )


def _binding(
    *,
    binding_id: str = "test.current-quote",
    provider_id: str = "test",
    capability_id: SemanticCapabilityId = SemanticCapabilityId.CURRENT_QUOTE,
    output_schema_id: NormalizedSchemaId = NormalizedSchemaId.CURRENT_QUOTE_V1,
    priority: int = 10,
) -> ProviderBinding:
    return ProviderBinding(
        provider_id=provider_id,
        binding_id=binding_id,
        capability_id=capability_id,
        binding_kind=BindingKind.DIRECT_HTTP,
        support_level=SupportLevel.IMPLEMENTED,
        planning_role=PlanningRole.PREFERRED,
        output_schema_id=output_schema_id,
        priority=priority,
        source_policy_id="test.market-data",
    )


def test_registry_rejects_duplicate_binding_ids_and_ambiguous_priority_collisions() -> None:
    binding = _binding()
    with pytest.raises(ValueError, match="Duplicate binding ID"):
        CapabilityRegistry(
            capabilities=(_capability(),),
            bindings=(binding, binding),
            source_policies=(_policy(),),
        )

    with pytest.raises(ValueError, match="Ambiguous binding priority"):
        CapabilityRegistry(
            capabilities=(_capability(),),
            bindings=(
                binding,
                _binding(
                    binding_id="alternate.current-quote",
                    provider_id="alternate",
                ),
            ),
            source_policies=(_policy(),),
        )

    with pytest.raises(ValueError, match="Ambiguous binding priority"):
        CapabilityRegistry(
            capabilities=(_capability(),),
            bindings=(binding, _binding(binding_id="test.current-quote-v2")),
            source_policies=(_policy(),),
        )


def test_registry_allows_distinct_bindings_for_same_provider_and_capability() -> None:
    registry = CapabilityRegistry(
        capabilities=(_capability(),),
        bindings=(
            _binding(),
            _binding(binding_id="test.current-quote-v2", priority=20),
        ),
        source_policies=(_policy(),),
    )

    assert [item.binding_id for item in registry.bindings] == [
        "test.current-quote",
        "test.current-quote-v2",
    ]

    with pytest.raises(AttributeError):
        registry.bindings = ()


def test_registry_rejects_binding_schema_mismatch() -> None:
    with pytest.raises(ValueError, match="output schema"):
        CapabilityRegistry(
            capabilities=(_capability(),),
            bindings=(
                _binding(output_schema_id=NormalizedSchemaId.DAILY_PRICE_V1),
            ),
            source_policies=(_policy(),),
        )


def test_lookup_distinguishes_unknown_unsupported_unavailable_and_candidates() -> None:
    registry = CapabilityRegistry(
        capabilities=(
            _capability(),
            _capability(
                SemanticCapabilityId.PEER_CONTEXT,
                NormalizedSchemaId.COMPANY_IDENTITY_V1,
            ),
        ),
        bindings=(_binding(),),
        source_policies=(_policy(),),
    )

    with pytest.raises(ValueError, match="Unknown semantic capability"):
        registry.lookup("unknown.capability")

    unsupported = registry.lookup(SemanticCapabilityId.PEER_CONTEXT)
    assert unsupported.disposition is LookupDisposition.UNSUPPORTED
    assert unsupported.candidates == ()

    unavailable = registry.lookup(
        SemanticCapabilityId.CURRENT_QUOTE,
        eligibility=(
            BindingEligibility(
                binding_id="test.current-quote",
                status=BindingEligibilityStatus.UNCONFIGURED,
                reason="Required configuration is missing.",
            ),
        ),
    )
    assert unavailable.disposition is LookupDisposition.UNAVAILABLE
    assert unavailable.candidates == ()

    candidates = registry.lookup(
        DataRequest(
            request_id="request-001",
            capability_id=SemanticCapabilityId.CURRENT_QUOTE,
            symbol="AAPL",
            as_of_date=date(2026, 7, 11),
        ),
        eligibility=(
            BindingEligibility(
                binding_id="test.current-quote",
                status=BindingEligibilityStatus.ELIGIBLE,
            ),
        ),
    )
    assert candidates.disposition is LookupDisposition.CANDIDATES
    assert [item.binding_id for item in candidates.candidates] == ["test.current-quote"]


def test_source_policy_unknown_rights_fail_closed_without_conflating_report_text() -> None:
    policy = _policy()

    assert policy.allows_raw_redistribution is False
    assert policy.allows_outbound_export is False
    assert policy.internal_analysis is PolicyDecision.ALLOWED
    assert policy.derived_report_text is PolicyDecision.REQUIRES_REVIEW


def test_transport_contract_is_inert_and_rejects_secret_metadata() -> None:
    transport = ConnectionTransport(
        transport_id="example.streamable-http",
        provider_id="example",
        kind=TransportKind.STREAMABLE_HTTP,
        public_endpoint_origin="https://mcp.example.test",
        approved=False,
    )
    assert "token" not in transport.model_dump_json().lower()

    with pytest.raises(ValidationError, match="secret"):
        ConnectionTransport(
            transport_id="example.streamable-http",
            provider_id="example",
            kind=TransportKind.STREAMABLE_HTTP,
            public_endpoint_origin="https://mcp.example.test?token=secret",
            approved=False,
        )
