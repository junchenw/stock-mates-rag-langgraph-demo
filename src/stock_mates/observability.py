from __future__ import annotations

from collections.abc import Mapping
from typing import Any


# #1260: cache reads and writes are subsets of prompt_tokens; an absent write count is unknown, not zero.
_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "cache_read_tokens", "cache_write_tokens")


def safe_usage_metadata(usage: Mapping[str, Any] | None) -> dict[str, int] | None:
    if usage is None:
        return None
    values = {
        field: value
        for field in _USAGE_FIELDS
        if isinstance((value := usage.get(field)), int) and not isinstance(value, bool)
    }
    return values or None
