"""Local exact-route capacity metadata; never download or borrow model limits."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from importlib.metadata import version
import json
from pathlib import Path


class CapacityUnavailable(ValueError):
    pass


@dataclass(frozen=True)
class ModelCapacity:
    provider: str
    model: str
    total_context: int
    max_output: int
    max_input: int | None
    metadata_identity: str
    source: str
    verified_on: str


def _profile_capacity(provider, model):
    """The model profile's sourced capacity row for exactly this route (#1178), or None."""
    from stock_mates.llm.model_profiles import profile
    item = profile(model)
    row = item.capacity if item is not None else None
    return row if row is not None and row.provider == provider else None


def resolve_capacity(provider, model):
    row = _profile_capacity(provider, model)
    if row is not None:
        return ModelCapacity(provider, model, row.total_context, row.max_output, row.max_input,
                             row.metadata_identity, row.source, row.verified_on)
    # Only explicitly named total/output semantics are sufficient. LiteLLM's
    # ambiguous max_tokens is never interpreted as a total context window.
    import importlib.util
    spec = importlib.util.find_spec("litellm")
    path = Path(spec.origin).parent / "model_prices_and_context_window_backup.json"
    metadata = json.loads(path.read_text(encoding="utf-8")).get(f"{provider}/{model}")
    if metadata is None:
        metadata = json.loads(path.read_text(encoding="utf-8")).get(model)
    if (not metadata or metadata.get("litellm_provider") != provider
            or not isinstance(metadata.get("max_total_tokens"), int)
            or not isinstance(metadata.get("max_output_tokens"), int)):
        raise CapacityUnavailable("Exact model capacity semantics unavailable; configure sourced metadata for this route.")
    return ModelCapacity(provider, model, metadata["max_total_tokens"], metadata["max_output_tokens"],
        metadata.get("max_input_tokens"), "litellm:" + version("litellm") + ":" + hashlib.sha256(path.read_bytes()).hexdigest(),
        "installed:litellm/model_prices_and_context_window_backup.json", "installed")
