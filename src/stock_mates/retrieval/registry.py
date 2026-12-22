from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from stock_mates.retrieval.contracts import (
    BindingEligibility,
    BindingEligibilityStatus,
    CapabilityLookupResult,
    ConnectionTransport,
    DataRequest,
    LookupDisposition,
    ProviderBinding,
    SemanticCapability,
    SemanticCapabilityId,
    SourcePolicy,
    SupportLevel,
)


@dataclass(frozen=True, init=False)
class CapabilityRegistry:
    capabilities: tuple[SemanticCapability, ...]
    bindings: tuple[ProviderBinding, ...]
    source_policies: tuple[SourcePolicy, ...]
    transports: tuple[ConnectionTransport, ...]

    def __init__(
        self,
        *,
        capabilities: Iterable[SemanticCapability],
        bindings: Iterable[ProviderBinding],
        source_policies: Iterable[SourcePolicy],
        transports: Iterable[ConnectionTransport] = (),
    ) -> None:
        object.__setattr__(
            self,
            "capabilities",
            tuple(sorted(capabilities, key=lambda item: item.capability_id.value)),
        )
        object.__setattr__(
            self,
            "bindings",
            tuple(
            sorted(
                bindings,
                key=lambda item: (
                    item.capability_id.value,
                    item.priority,
                    item.provider_id,
                    item.binding_id,
                ),
            )
        )
        )
        object.__setattr__(
            self,
            "source_policies",
            tuple(sorted(source_policies, key=lambda item: item.policy_id)),
        )
        object.__setattr__(
            self,
            "transports",
            tuple(sorted(transports, key=lambda item: item.transport_id)),
        )
        self._validate()

    def _validate(self) -> None:
        capabilities = _unique_by_id(
            self.capabilities,
            attribute="capability_id",
            label="semantic capability ID",
        )
        policies = _unique_by_id(
            self.source_policies,
            attribute="policy_id",
            label="source policy ID",
        )
        transports = _unique_by_id(
            self.transports,
            attribute="transport_id",
            label="transport ID",
        )
        _unique_by_id(self.bindings, attribute="binding_id", label="binding ID")

        priority_keys: set[tuple[object, ...]] = set()
        for binding in self.bindings:
            capability = capabilities.get(binding.capability_id)
            if capability is None:
                raise ValueError(f"Unknown capability for binding {binding.binding_id}")
            if capability.output_schema_id is None or binding.output_schema_id is not capability.output_schema_id:
                raise ValueError(f"Binding {binding.binding_id} output schema does not match capability")
            if binding.source_policy_id not in policies:
                raise ValueError(f"Unknown source policy for binding {binding.binding_id}")
            if binding.transport_id and binding.transport_id not in transports:
                raise ValueError(f"Unknown transport for binding {binding.binding_id}")
            collision_key = (
                binding.capability_id,
                binding.planning_role,
                binding.priority,
            )
            if collision_key in priority_keys:
                raise ValueError(
                    f"Ambiguous binding priority for {binding.provider_id} and {binding.capability_id}"
                )
            priority_keys.add(collision_key)

    def lookup(
        self,
        request: DataRequest | SemanticCapabilityId | str,
        *,
        eligibility: Iterable[BindingEligibility] = (),
    ) -> CapabilityLookupResult:
        capability_id = _coerce_capability_id(request)
        known_capabilities = {item.capability_id for item in self.capabilities}
        if capability_id not in known_capabilities:
            raise ValueError(f"Unknown semantic capability: {capability_id}")

        bindings = tuple(
            item
            for item in self.bindings
            if item.capability_id is capability_id
            and item.support_level in {SupportLevel.IMPLEMENTED, SupportLevel.CONDITIONAL}
        )
        if not bindings:
            return CapabilityLookupResult(
                capability_id=capability_id,
                disposition=LookupDisposition.UNSUPPORTED,
                gaps=("No implemented binding is declared for this capability.",),
            )

        eligibility_items = tuple(eligibility)
        if not eligibility_items:
            return CapabilityLookupResult(
                capability_id=capability_id,
                disposition=LookupDisposition.CANDIDATES,
                candidates=bindings,
            )

        statuses = {item.binding_id: item for item in eligibility_items}
        candidates = tuple(
            binding
            for binding in bindings
            if statuses.get(binding.binding_id)
            and statuses[binding.binding_id].status is BindingEligibilityStatus.ELIGIBLE
        )
        if not candidates:
            return CapabilityLookupResult(
                capability_id=capability_id,
                disposition=LookupDisposition.UNAVAILABLE,
                gaps=("No declared binding is configuration-eligible.",),
            )
        return CapabilityLookupResult(
            capability_id=capability_id,
            disposition=LookupDisposition.CANDIDATES,
            candidates=candidates,
        )


def _unique_by_id(
    values: Iterable[object],
    *,
    attribute: str,
    label: str,
) -> dict[object, object]:
    result: dict[object, object] = {}
    for value in values:
        identifier = getattr(value, attribute)
        if identifier in result:
            raise ValueError(f"Duplicate {label}: {identifier}")
        result[identifier] = value
    return result


def _coerce_capability_id(
    request: DataRequest | SemanticCapabilityId | str,
) -> SemanticCapabilityId:
    if isinstance(request, DataRequest):
        return request.capability_id
    if isinstance(request, SemanticCapabilityId):
        return request
    try:
        return SemanticCapabilityId(request)
    except ValueError as exc:
        raise ValueError(f"Unknown semantic capability: {request}") from exc
