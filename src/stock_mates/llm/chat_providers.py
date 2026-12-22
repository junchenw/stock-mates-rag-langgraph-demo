"""Report chat providers (#1179): what genuinely differs between providers, keyed by provider name.

A report model is chosen by data: its profile (``model_profiles.json``) names its provider (``capacity.provider``),
and that provider's entry here names the API key setting and says whether a call records the exact wire body
digest; workbench/lifecycle.py builds each provider's client under the same name. No entry names a model, so a new model on an existing provider is a
profile entry and ``STOCK_MATES_LLM_MODEL=<provider>/<model id>``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


def _anthropic_wire_body(model, messages, controls):
    from stock_mates.llm.anthropic_messages import wire_body
    return wire_body(model, messages, controls)


@dataclass(frozen=True)
class ChatProvider:
    api_key_setting: str
    # The exact request body a call's wire digest covers; None records no digest (LiteLLM owns OpenAI's body).
    wire_body: Callable | None
    # (host, path) of the provider's chat request, the first paid request of a report run: the zero-spend coverage sweep
    # stops there (#1181). Anthropic's is anthropic_messages.API_URL; OpenAI's is LiteLLM's chat completions route.
    planner_endpoint: tuple[str, str]


CHAT_PROVIDERS = {
    'openai': ChatProvider('openai_api_key', None, ('api.openai.com', '/v1/chat/completions')),
    'anthropic': ChatProvider('anthropic_api_key', _anthropic_wire_body, ('api.anthropic.com', '/v1/messages')),
}


def _report_profile(model):
    from stock_mates.llm.model_profiles import profile
    item = profile(model)
    if item is None or item.backend_policy is None or item.capacity.provider not in CHAT_PROVIDERS:
        raise ValueError('report_model_metadata_unavailable')
    return item


def report_provider(model):
    """(provider name, entry) for a report model; refuses a model without a report profile."""
    name = _report_profile(model).capacity.provider
    return name, CHAT_PROVIDERS[name]


def policy_provider(policy):
    """The provider entry of the report profile a backend policy names; refuses an unknown policy."""
    from stock_mates.llm.model_profiles import profile_for_policy
    item = profile_for_policy(policy)
    if item is None:
        raise ValueError('report_backend_policy_unknown')
    return report_provider(item.id)[1]
