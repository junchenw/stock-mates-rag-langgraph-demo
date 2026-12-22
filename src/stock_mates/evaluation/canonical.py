"""Canonical primitives for immutable evaluation contracts."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, TypeAlias

from pydantic import BaseModel, ConfigDict


JsonPrimitiveV1: TypeAlias = str | int | bool | None
JsonValueV1: TypeAlias = (
    JsonPrimitiveV1
    | tuple["JsonValueV1", ...]
    | Mapping[str, "JsonValueV1"]
)


class FrozenEvaluationModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def canonical_json_bytes_v1(value: JsonValueV1) -> bytes:
    normalized = _normalize_json_value(value)
    return json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _normalize_json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        raise ValueError("unsupported canonical JSON value: float")
    if isinstance(value, tuple):
        return tuple(_normalize_json_value(item) for item in value)
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("canonical JSON object keys must be strings")
            normalized[key] = _normalize_json_value(item)
        return normalized
    raise ValueError(f"unsupported canonical JSON value: {type(value).__name__}")
