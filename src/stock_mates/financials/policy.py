from __future__ import annotations

from stock_mates.retrieval.catalog import build_static_registry
from stock_mates.retrieval.contracts import SourcePolicy


def resolve_sec_fundamental_policy() -> SourcePolicy:
    registry = build_static_registry()
    binding = next(
        (
            item
            for item in registry.bindings
            if item.binding_id == "sec-edgar.fundamental-metric"
            and item.provider_id == "sec_edgar"
        ),
        None,
    )
    if binding is None:
        raise ValueError("SEC fundamental source policy is unavailable.")
    policy = next(
        (
            item
            for item in registry.source_policies
            if item.policy_id == binding.source_policy_id
        ),
        None,
    )
    if policy is None:
        raise ValueError("SEC fundamental source policy is unavailable.")
    return policy
