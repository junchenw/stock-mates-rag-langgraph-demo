from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from threading import local
from typing import Any, Protocol, get_args

from pydantic import SecretStr

from stock_mates.config import Settings
from stock_mates.llm._provider_attempts import observe_provider_attempts
from stock_mates.llm.schemas import LLMCompletionControls, LLMMessage, LLMResponse
from stock_mates.observability import safe_usage_metadata

logger = logging.getLogger(__name__)

_PROVIDER_ERROR_CATEGORIES = frozenset(
    {
        "authentication",
        "rate_limit",
        "timeout",
        "connection",
        "bad_request",
        "permission",
        "not_found",
        "server",
        "malformed_response",
        "unknown",
    }
)


class LLMConfigurationError(RuntimeError):
    """Raised when an LLM call is requested without usable configuration."""


@dataclass(frozen=True)
class _LLMProviderErrorContext:
    category: str
    exception_type: str | None
    http_status: int | None
    provider_error_code: str | None
    provider_request_id: str | None


class LLMProviderError(RuntimeError):
    """Raised when an LLM provider returns an unusable response or fails."""

    _default_category = "unknown"

    def __init__(
        self,
        message: str,
        *,
        category: str | None = None,
        exception_type: str | None = None,
        http_status: int | None = None,
        provider_error_code: str | None = None,
        provider_request_id: str | None = None,
        provider_attempt_count: int | None = None,
    ) -> None:
        super().__init__(message)
        if provider_attempt_count is not None and (
            type(provider_attempt_count) is not int or provider_attempt_count < 0
        ):
            raise ValueError("provider attempt count must be a nonnegative integer")
        self.provider_attempt_count = provider_attempt_count
        self.usage_metadata: dict[str, int] | None = None
        self.context = _LLMProviderErrorContext(
            category=(
                category
                if category in _PROVIDER_ERROR_CATEGORIES
                else self._default_category
            ),
            exception_type=_sanitize_exception_type(exception_type),
            http_status=_sanitize_http_status(http_status),
            provider_error_code=_sanitize_provider_error_code(provider_error_code),
            provider_request_id=_sanitize_provider_request_id(provider_request_id),
        )


class LLMAuthError(LLMProviderError):
    """Raised when the LLM provider rejects credentials."""

    _default_category = "authentication"


class LLMRateLimitError(LLMProviderError):
    """Raised when the LLM provider reports rate limiting."""

    _default_category = "rate_limit"


class LLMTimeoutError(LLMProviderError):
    """Raised when the LLM provider request times out."""

    _default_category = "timeout"


class LLMClient(Protocol):
    def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        controls: LLMCompletionControls | None = None,
        reasoning_effort: str | None = None,
    ) -> LLMResponse:
        """Return a text completion for a sequence of chat messages."""


@dataclass(frozen=True)
class _ProviderRoute:
    provider: str
    model: str
    route: str
    api_key: str
    timeout: float


# LiteLLM serves only OpenAI report and Library models; Anthropic has its own client (#1179, #1185).
_PROVIDER = 'openai'


CompletionFn = Callable[..., Any]


class LiteLLMClient:
    def __init__(
        self,
        settings: Settings,
        *,
        model: str,
        timeout_seconds: float,
        completion_fn: CompletionFn | None = None,
        max_retries: int | None = None,
    ) -> None:
        self._route = _resolve_provider_route(settings, model, timeout_seconds)
        self._completion_fn = completion_fn or _default_completion
        self._max_retries = max_retries
        self._response_state = local()

    @property
    def returned_model(self) -> str | None:
        """Provider-reported identity for this thread's last call, when supplied.

        Kept outside LLMResponse so historical serialized responses and callers
        retain their existing contract. Reset before each dispatch.
        """
        return getattr(self._response_state, 'model', None)

    @property
    def returned_service_tier(self) -> str | None:
        """Sanitized provider tier for this thread's last call, when supplied."""
        return getattr(self._response_state, 'service_tier', None)

    @property
    def provider(self) -> str:
        return self._route.provider

    @property
    def model(self) -> str:
        return self._route.model

    @property
    def route(self) -> str:
        return self._route.route

    @property
    def max_retries(self) -> int | None:
        return self._max_retries

    @property
    def client_identity(self) -> str:
        return "litellm-client.v1"

    @property
    def timeout_seconds(self) -> float:
        return self._route.timeout

    def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        controls: LLMCompletionControls | None = None,
        reasoning_effort: str | None = None,
        allow_empty_content: bool = False,
    ) -> LLMResponse:
        self._response_state.model = None
        self._response_state.service_tier = None
        if not messages:
            raise LLMProviderError("LLM request requires at least one message.")

        logger.debug(
            "llm_request provider=%s model=%s route=%s message_count=%s",
            self._route.provider,
            self._route.model,
            self._route.route,
            len(messages),
        )
        request_messages = [message.model_dump() for message in messages]
        request_kwargs: dict[str, Any] = {
            "model": self._route.route,
            "messages": request_messages,
            "timeout": self._route.timeout,
        }
        request_kwargs["api_key"] = self._route.api_key
        if self._max_retries is not None:
            request_kwargs["max_retries"] = self._max_retries
        if controls is not None:
            request_kwargs.update(controls.model_dump(mode="python"))
        if reasoning_effort is not None:
            # Explicit effort-only calls retain omitted cap/format controls.
            if reasoning_effort not in get_args(LLMCompletionControls.model_fields["reasoning_effort"].annotation):
                raise LLMProviderError("Unsupported reasoning effort.", provider_attempt_count=0)
            if controls is not None and reasoning_effort != controls.reasoning_effort:
                raise LLMProviderError("Conflicting reasoning effort controls.", provider_attempt_count=0)
            request_kwargs["reasoning_effort"] = reasoning_effort

        mapped_error: LLMProviderError | None = None
        try:
            with observe_provider_attempts(
                enabled=self._completion_fn is _default_completion
            ) as attempts:
                response = self._completion_fn(**request_kwargs)
        except Exception as exc:  # pragma: no cover - exact LiteLLM classes vary by version
            mapped_error = _map_provider_exception(self._route.provider, exc)
            logger.debug(
                "llm_error provider=%s model=%s route=%s error_type=%s",
                self._route.provider,
                self._route.model,
                self._route.route,
                mapped_error.context.exception_type or "unknown",
            )

        attempt_count = attempts.count
        if mapped_error is not None:
            mapped_error.provider_attempt_count = attempt_count
            raise mapped_error

        returned_model = _get_value(response, 'model')
        if isinstance(returned_model, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/\-]{0,127}', returned_model):
            self._response_state.model = returned_model
        tier = _get_value(response, 'service_tier')
        if isinstance(tier,str) and tier in {'auto','default','flex','priority','fast','scale','batch'}:
            self._response_state.service_tier = tier

        try:
            llm_response = _extract_response(
                response,
                provider=self._route.provider,
                model=self._route.model,
                route=self._route.route,
                allow_empty_content=allow_empty_content,
            )
        except LLMProviderError as exc:
            exc.provider_attempt_count = attempt_count
            # Response admission may fail after the provider has charged usage.
            # Retain only the same sanitized counters exposed on valid responses.
            exc.usage_metadata = safe_usage_metadata(_extract_usage_metadata(response))
            raise
        llm_response.provider_attempt_count = attempt_count
        logger.debug(
            "llm_response provider=%s model=%s route=%s usage_metadata=%s",
            self._route.provider,
            self._route.model,
            self._route.route,
            llm_response.usage_metadata,
        )
        return llm_response


def _default_completion(**kwargs: Any) -> Any:
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm

    _disable_litellm_verbose_logging(litellm)
    if kwargs.get("model", "").startswith("openai/"):
        from stock_mates.llm._provider_attempts import install_openai_attempt_bridge

        install_openai_attempt_bridge()
    # LiteLLM 1.100.4 does not recognize some models' supported effort field (GPT-6 Luna). The model profile lists
    # the efforts to forward (#1179) without dropping controls.
    if kwargs.get("reasoning_effort") in _forwarded_efforts(kwargs.get("model")):
        kwargs.setdefault("allowed_openai_params", ["reasoning_effort"])
    completion = litellm.completion

    return completion(**kwargs)


def _forwarded_efforts(route: Any) -> tuple[str, ...]:
    from stock_mates.llm.model_profiles import profile

    provider, _, model = route.partition("/") if isinstance(route, str) else ("", "", "")
    item = profile(model)
    if item is None or item.capacity is None or item.capacity.provider != provider:
        return ()
    return item.litellm_forwarded_efforts or ()


def _disable_litellm_verbose_logging(litellm_module: Any) -> None:
    for attribute, value in (
        ("set_verbose", False),
        ("json_logs", False),
        ("suppress_debug_info", True),
        ("callbacks", []),
        ("success_callback", []),
        ("failure_callback", []),
        ("input_callback", []),
    ):
        try:
            setattr(litellm_module, attribute, value)
        except Exception:
            continue
    for logger_name in ("LiteLLM", "litellm"):
        library_logger = logging.getLogger(logger_name)
        library_logger.handlers.clear()
        library_logger.setLevel(logging.WARNING)


def _resolve_provider_route(settings: Settings, model: str, timeout: float) -> _ProviderRoute:
    if not isinstance(model, str) or not model.strip():
        raise LLMConfigurationError("An LLM model is required.")
    model = model.strip()
    secret = settings.openai_api_key
    api_key = secret.get_secret_value().strip() if isinstance(secret, SecretStr) else ""
    if not api_key:
        raise LLMConfigurationError("STOCK_MATES_OPENAI_API_KEY is required for provider 'openai'.")
    return _ProviderRoute(
        provider=_PROVIDER,
        model=model,
        route=_resolve_model_route(provider=_PROVIDER, model=model, route_prefix=_PROVIDER),
        api_key=api_key,
        timeout=timeout,
    )


def _resolve_model_route(*, provider: str, model: str, route_prefix: str) -> str:
    expected_prefix = f"{route_prefix}/"
    if "/" in model:
        if model.startswith(expected_prefix):
            return model
        raise LLMConfigurationError(
            f"The LLM model for provider '{provider}' must use route prefix "
            f"'{expected_prefix}' when a provider prefix is supplied."
        )
    return f"{route_prefix}/{model}"


def _extract_response(
    response: Any,
    *,
    provider: str,
    model: str,
    route: str,
    allow_empty_content: bool = False,
) -> LLMResponse:
    choices = _get_value(response, "choices")
    if not choices and not allow_empty_content:
        raise LLMProviderError(
            "LLM provider returned no choices.", category="malformed_response"
        )

    first_choice = choices[0] if choices else None
    message = _get_value(first_choice, "message")
    if message is None and not allow_empty_content:
        raise LLMProviderError(
            "LLM provider response is missing message content.",
            category="malformed_response",
        )

    refusal = _get_value(message, "refusal") is not None
    content = _get_value(message, "content")
    if refusal and content is None:
        content = ""
    if not isinstance(content, str) or (not content.strip() and not refusal):
        empty_content = content is None or (isinstance(content, str) and not content.strip())
        if allow_empty_content and empty_content:
            # The bounded reviewer retains a blank response as inconclusive;
            # its physical ledger still requires verified attempts and usage.
            content = ""
        else:
            raise LLMProviderError(
                "LLM provider response is missing message content.",
                category="malformed_response",
            )

    raw_finish_reason = _get_value(first_choice, "finish_reason")
    finish_reason = (
        raw_finish_reason
        if raw_finish_reason in {"stop", "length", "content_filter", "tool_calls"}
        else "unknown"
    )

    return LLMResponse(
        text=content,
        provider=provider,
        model=model,
        route=route,
        usage_metadata=safe_usage_metadata(_extract_usage_metadata(response)),
        finish_reason=finish_reason,
        refusal=refusal,
    )


def _extract_usage_metadata(response: Any) -> dict[str, Any] | None:
    usage = _get_value(response, "usage")
    if usage is None:
        return None
    if isinstance(usage, dict):
        return _with_cache_reads(dict(usage))
    if hasattr(usage, "model_dump"):
        return _with_cache_reads(usage.model_dump())

    values: dict[str, Any] = {}
    for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = getattr(usage, field, None)
        if value is not None:
            values[field] = value
    return values or None


def _with_cache_reads(usage: dict[str, Any]) -> dict[str, Any]:
    """#1260: the provider's cached-read count as cache_read_tokens. Write counts are not taken through LiteLLM, so
    non-read input stays priced at the upper (cache-write) rate."""
    usage.pop("cache_write_tokens", None)
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    usage.pop("cache_read_tokens", None)
    if isinstance(cached, int) and not isinstance(cached, bool):
        usage["cache_read_tokens"] = cached
    return usage


def _get_value(value: Any, key: str) -> Any:
    if isinstance(value, dict):
        return value.get(key)
    return getattr(value, key, None)


def _map_provider_exception(provider: str, exc: Exception) -> LLMProviderError:
    exception_type = exc.__class__.__name__
    http_status = getattr(exc, "status_code", None)
    provider_error_code = getattr(exc, "code", None)
    provider_request_id = getattr(exc, "request_id", None)
    category = _category_from_http_status(http_status)
    if category is not None:
        return _provider_error(
            provider,
            category=category,
            exception_type=exception_type,
            http_status=http_status,
            provider_error_code=provider_error_code,
            provider_request_id=provider_request_id,
        )

    category = _category_from_exception_type(exception_type)
    return _provider_error(
        provider,
        category=category or "unknown",
        exception_type=exception_type,
        http_status=http_status,
        provider_error_code=provider_error_code,
        provider_request_id=provider_request_id,
    )


def _category_from_http_status(http_status: object) -> str | None:
    if isinstance(http_status, bool) or not isinstance(http_status, int):
        return None
    if http_status == 401:
        return "authentication"
    if http_status == 403:
        return "permission"
    if http_status == 404:
        return "not_found"
    if http_status == 408:
        return "timeout"
    if http_status == 429:
        return "rate_limit"
    if http_status is not None and 500 <= http_status <= 599:
        return "server"
    if http_status is not None and 400 <= http_status <= 499:
        return "bad_request"
    return None


_EXCEPTION_TYPE_CATEGORIES = {
    "authenticationerror": "authentication",
    "authenticationexception": "authentication",
    "apiauthenticationerror": "authentication",
    "ratelimiterror": "rate_limit",
    "ratelimitexception": "rate_limit",
    "apiratelimiterror": "rate_limit",
    "timeout": "timeout",
    "timeouterror": "timeout",
    "apitimeouterror": "timeout",
    "connectionerror": "connection",
    "connectionexception": "connection",
    "apiconnectionerror": "connection",
    "badrequesterror": "bad_request",
    "badrequestexception": "bad_request",
    "permissiondeniederror": "permission",
    "permissionerror": "permission",
    "forbiddenerror": "permission",
    "notfounderror": "not_found",
    "resourcenotfounderror": "not_found",
    "internalservererror": "server",
    "serviceunavailableerror": "server",
}


def _category_from_exception_type(exception_type: object) -> str | None:
    if not isinstance(exception_type, str):
        return None
    return _EXCEPTION_TYPE_CATEGORIES.get(exception_type.lower())


def _provider_error(
    provider: str,
    *,
    category: str,
    exception_type: object,
    http_status: object,
    provider_error_code: object,
    provider_request_id: object,
) -> LLMProviderError:
    context = {
        "category": category,
        "exception_type": exception_type,
        "http_status": http_status,
        "provider_error_code": provider_error_code,
        "provider_request_id": provider_request_id,
    }
    if category == "authentication":
        return LLMAuthError(f"LLM provider '{provider}' rejected credentials.", **context)
    if category == "rate_limit":
        return LLMRateLimitError(
            f"LLM provider '{provider}' reported rate limiting.", **context
        )
    if category == "timeout":
        return LLMTimeoutError(f"LLM provider '{provider}' request timed out.", **context)
    return LLMProviderError(f"LLM provider '{provider}' request failed.", **context)


_EXCEPTION_TYPE_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}\Z")
_PROVIDER_CODE_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}\Z")
_PROVIDER_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,128}\Z")


def _sanitize_exception_type(value: object) -> str | None:
    if not isinstance(value, str) or not _EXCEPTION_TYPE_PATTERN.fullmatch(value):
        return None
    return value


def _sanitize_http_status(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 100 <= value <= 599:
        return None
    return value


def _sanitize_provider_error_code(value: object) -> str | None:
    if not isinstance(value, str) or not _PROVIDER_CODE_PATTERN.fullmatch(value):
        return None
    return value


def _sanitize_provider_request_id(value: object) -> str | None:
    if not isinstance(value, str) or not _PROVIDER_REQUEST_ID_PATTERN.fullmatch(value):
        return None
    return value
