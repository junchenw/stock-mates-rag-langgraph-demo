from __future__ import annotations

import importlib.util
from datetime import datetime, timezone


from stock_mates.config import Settings
from stock_mates.retrieval.catalog import build_static_registry


CAPTURED_AT = datetime(2026, 7, 25, tzinfo=timezone.utc)


def test_fred_provider_and_handler_modules_are_removed() -> None:
    assert importlib.util.find_spec("stock_mates.data.providers.fred_provider") is None
    assert importlib.util.find_spec("stock_mates.retrieval.fred_binding_handlers") is None


def test_fred_configuration_and_catalog_surfaces_are_removed() -> None:
    registry = build_static_registry()

    assert "fred_api_key" not in Settings.model_fields
    assert all(binding.provider_id != "fred" for binding in registry.bindings)
    assert all(policy.policy_id != "fred.macro-data" for policy in registry.source_policies)
