from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class LLMMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str
    # #1260: the length of the content's stable prefix, a provider-neutral caching hint. Never dumped, so no wire,
    # byte counter or digest sees it; only an adapter whose model profile enables caching reads it.
    cache_prefix_chars: int | None = Field(default=None, exclude=True, strict=True)


class LLMCompletionControls(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_completion_tokens: int = Field(gt=0)
    reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"]
    response_format: dict[str, Any]


class LLMResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    provider: str
    model: str
    route: str
    usage_metadata: dict[str, Any] | None = None
    finish_reason: Literal[
        "stop", "length", "content_filter", "tool_calls", "unknown"
    ] = "unknown"
    refusal: bool = False
    provider_attempt_count: int | None = Field(default=None, ge=0, strict=True)
