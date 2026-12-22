from __future__ import annotations

import logging

from dataclasses import FrozenInstanceError, fields
from types import SimpleNamespace

import pytest

from stock_mates.config import Settings
from stock_mates.llm import (
    LLMAuthError,
    LLMCompletionControls,
    LLMConfigurationError,
    LLMMessage,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LiteLLMClient,
)


CONFIG_ENV_KEYS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "STOCK_MATES_LLM_TIMEOUT_SECONDS",
    "STOCK_MATES_OPENAI_API_KEY",
    "STOCK_MATES_ANTHROPIC_API_KEY",
)


def make_settings(**overrides):
    values = {
        "provider_timeout_seconds": 7.5,
        "llm_timeout_seconds": 42.5,
        "openai_api_key": "openai-secret",
        "anthropic_api_key": "anthropic-secret",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def make_client(settings=None, *, model="test-model", timeout_seconds=42.5, **options):
    """The OpenAI LiteLLM client with an explicit model, as lifecycle builds it (#1185)."""
    return LiteLLMClient(settings or make_settings(), model=model, timeout_seconds=timeout_seconds, **options)


def completion_response(text: str = "model text"):
    return {
        "choices": [
            {
                "message": {
                    "content": text,
                }
            }
        ],
        "usage": {
            "prompt_tokens": 2,
            "completion_tokens": 3,
            "total_tokens": 5,
        },
    }


def test_llm_module_import_does_not_require_settings_or_credentials() -> None:
    import stock_mates.llm as llm_module

    assert llm_module.LiteLLMClient is LiteLLMClient


@pytest.mark.parametrize(
    ("provider", "expected_route", "secret_field", "expected_key"),
    [
        ("openai", "openai/test-model", "api_key", "openai-secret"),
    ],
)
def test_provider_model_route_resolution(
    provider: str,
    expected_route: str,
    secret_field: str,
    expected_key: str,
) -> None:
    calls: list[dict[str, object]] = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        return completion_response()

    client = make_client(completion_fn=fake_completion)
    response = client.complete([LLMMessage(role="user", content="hello")])

    assert response.provider == provider
    assert response.model == "test-model"
    assert response.route == expected_route
    assert calls[0]["model"] == expected_route
    assert calls[0][secret_field] == expected_key
    assert calls[0]["timeout"] == 42.5


def test_prefixed_model_route_is_accepted() -> None:
    calls: list[dict[str, object]] = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        return completion_response()

    client = make_client(model="openai/gpt-6-luna", completion_fn=fake_completion)

    client.complete([LLMMessage(role="user", content="hello")])

    assert calls[0]["model"] == "openai/gpt-6-luna"


def test_explicit_zero_retry_policy_is_forwarded_to_provider() -> None:
    calls: list[dict[str, object]] = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        return completion_response()

    client = make_client(completion_fn=fake_completion, max_retries=0
    )

    client.complete([LLMMessage(role="user", content="hello")])

    assert calls[0]["max_retries"] == 0


def test_bounded_structured_completion_controls_are_forwarded() -> None:
    calls: list[dict[str, object]] = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        return completion_response(text='{"summary":"bounded"}')

    client = make_client(completion_fn=fake_completion, max_retries=0
    )
    controls = LLMCompletionControls(
        max_completion_tokens=8192,
        reasoning_effort="low",
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "whole_filing_summary_node_output_v1",
                "strict": True,
                "schema": {"type": "object", "additionalProperties": False},
            },
        },
    )

    client.complete(
        [LLMMessage(role="user", content="hello")],
        controls=controls,
    )

    assert calls[0]["max_completion_tokens"] == 8192
    assert calls[0]["reasoning_effort"] == "low"
    assert calls[0]["response_format"] == controls.response_format


@pytest.mark.parametrize("allowed", [None, [], ["response_format"], ["reasoning_effort"]])
def test_default_completion_preserves_existing_forwarding_options(monkeypatch, allowed):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm
    from stock_mates.llm import _provider_attempts
    from stock_mates.llm.client import _default_completion

    captured = []

    def completion(**kwargs):
        captured.append(kwargs)
        return completion_response()

    monkeypatch.setattr(litellm, "completion", completion)
    monkeypatch.setattr(_provider_attempts, "install_openai_attempt_bridge", lambda: None)
    _default_completion(model="openai/gpt-6-luna", reasoning_effort="low",
                        allowed_openai_params=allowed)
    assert captured[0]["allowed_openai_params"] is allowed


def test_unexpected_model_prefix_is_rejected() -> None:
    with pytest.raises(LLMConfigurationError, match="route prefix"):
        make_client(model="anthropic/claude-haiku-5-5")


def test_missing_model_raises_only_when_client_is_constructed() -> None:
    with pytest.raises(LLMConfigurationError, match="model is required"):
        make_client(model=" ")
    with pytest.raises(TypeError):
        LiteLLMClient(make_settings(), timeout_seconds=42.5)  # no default model (#1185)


@pytest.mark.parametrize(
    ("provider", "missing_field"),
    [
        ("openai", "openai_api_key"),
    ],
)
def test_missing_cloud_credentials_raise_configuration_error(
    provider: str,
    missing_field: str,
) -> None:
    with pytest.raises(LLMConfigurationError, match=missing_field.upper()):
        make_client(make_settings(**{missing_field: None}))


def test_client_passes_stock_mates_credentials_without_unprefixed_env(monkeypatch) -> None:
    for key in CONFIG_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)

    calls: list[dict[str, object]] = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        return completion_response()

    client = make_client(completion_fn=fake_completion)
    client.complete([LLMMessage(role="system", content="hello")])

    assert calls[0]["api_key"] == "openai-secret"
    assert "OPENAI_API_KEY" not in calls[0]


def test_response_extraction_supports_attribute_objects() -> None:
    response_object = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="attribute text"),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=2, total_tokens=3),
    )

    client = make_client(completion_fn=lambda **_: response_object,
    )
    response = client.complete([LLMMessage(role="user", content="hello")])

    assert response.text == "attribute text"
    assert response.usage_metadata == {
        "prompt_tokens": 1,
        "completion_tokens": 2,
        "total_tokens": 3,
    }


def test_response_extraction_retains_only_normalized_finish_and_refusal_state() -> None:
    provider_response = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": None, "refusal": "raw refusal text"},
            }
        ],
        "usage": {
            "prompt_tokens": 2,
            "completion_tokens": 0,
            "total_tokens": 2,
        },
    }
    client = make_client(completion_fn=lambda **_: provider_response
    )

    response = client.complete([LLMMessage(role="user", content="hello")])

    assert response.text == ""
    assert response.finish_reason == "length"
    assert response.refusal is True
    assert "raw refusal text" not in response.model_dump_json()


def test_empty_choices_raise_provider_error() -> None:
    client = make_client(completion_fn=lambda **_: {"choices": []},
    )

    with pytest.raises(LLMProviderError, match="no choices") as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    assert exc_info.value.context.category == "malformed_response"


@pytest.mark.parametrize(
    "provider_response",
    [
        {"choices": [{}]},
        {"choices": [{"message": {}}]},
        {"choices": [{"message": {"content": " "}}]},
    ],
)
def test_missing_message_content_raises_provider_error(provider_response) -> None:
    client = make_client(completion_fn=lambda **_: provider_response,
    )

    with pytest.raises(LLMProviderError, match="message content") as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    assert exc_info.value.context.category == "malformed_response"


@pytest.mark.parametrize("choices", [
    [],
    [{}],
    [{"message": {}}],
    [{"message": {"content": " "}}],
])
def test_opt_in_empty_response_preserves_usage_for_review(choices) -> None:
    def completion(**kwargs):
        assert "allow_empty_content" not in kwargs
        return {
            "choices": choices,
            "usage": {"prompt_tokens": 1200, "completion_tokens": 1024},
        }

    client = make_client(completion_fn=completion,
    )

    response = client.complete(
        [LLMMessage(role="user", content="review")], allow_empty_content=True,
    )

    assert response.text == ""
    assert response.usage_metadata == {"prompt_tokens": 1200, "completion_tokens": 1024}
    assert response.refusal is False


class AuthenticationError(RuntimeError):
    pass


class RateLimitError(RuntimeError):
    pass


class ProviderBoom(RuntimeError):
    pass


class Timeout(RuntimeError):
    pass


@pytest.mark.parametrize(
    ("error_type", "category"),
    [
        (LLMAuthError, "authentication"),
        (LLMRateLimitError, "rate_limit"),
        (LLMTimeoutError, "timeout"),
    ],
)
def test_direct_compatibility_errors_default_to_their_failure_categories(
    error_type: type[LLMProviderError],
    category: str,
) -> None:
    error = error_type(
        "safe",
        exception_type="ProviderError",
        http_status=429,
        provider_error_code="rate_limit.v1",
        provider_request_id="req_01-ABC",
    )

    assert error.context.category == category
    assert error.context.exception_type == "ProviderError"
    assert error.context.http_status == 429
    assert error.context.provider_error_code == "rate_limit.v1"
    assert error.context.provider_request_id == "req_01-ABC"


class APIConnectionError(RuntimeError):
    pass


class BadRequestError(RuntimeError):
    pass


class PermissionDeniedError(RuntimeError):
    pass


class NotFoundError(RuntimeError):
    pass


class InternalServerError(RuntimeError):
    pass


class AuthorizationProblem(RuntimeError):
    pass


class ProviderStatusError(RuntimeError):
    def __init__(self, *, status_code: int) -> None:
        self.status_code = status_code


def test_provider_error_prefers_http_authentication_status_and_exposes_safe_context() -> None:
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(
            ProviderStatusError(status_code=401)
        ),
    )

    with pytest.raises(LLMAuthError) as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    assert exc_info.value.context.category == "authentication"
    assert exc_info.value.context.exception_type == "ProviderStatusError"
    assert exc_info.value.context.http_status == 401
    assert exc_info.value.context.provider_error_code is None
    assert exc_info.value.context.provider_request_id is None


@pytest.mark.parametrize(
    ("status_code", "category", "expected_error"),
    [
        (401, "authentication", LLMAuthError),
        (403, "permission", LLMProviderError),
        (404, "not_found", LLMProviderError),
        (408, "timeout", LLMTimeoutError),
        (429, "rate_limit", LLMRateLimitError),
        (500, "server", LLMProviderError),
        (599, "server", LLMProviderError),
        (400, "bad_request", LLMProviderError),
    ],
)
def test_provider_http_statuses_map_to_sanitized_categories(
    status_code: int,
    category: str,
    expected_error: type[LLMProviderError],
) -> None:
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(
            ProviderStatusError(status_code=status_code)
        ),
    )

    with pytest.raises(expected_error) as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    assert exc_info.value.context.category == category
    assert exc_info.value.context.http_status == status_code


def test_provider_http_status_precedes_exception_class_fallback() -> None:
    error = RateLimitError("raw provider failure")
    error.status_code = 401
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(error),
    )

    with pytest.raises(LLMAuthError) as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    assert exc_info.value.context.category == "authentication"


@pytest.mark.parametrize(
    ("error", "category", "expected_error"),
    [
        (AuthenticationError(), "authentication", LLMAuthError),
        (RateLimitError(), "rate_limit", LLMRateLimitError),
        (Timeout(), "timeout", LLMTimeoutError),
        (APIConnectionError(), "connection", LLMProviderError),
        (BadRequestError(), "bad_request", LLMProviderError),
        (PermissionDeniedError(), "permission", LLMProviderError),
        (NotFoundError(), "not_found", LLMProviderError),
        (InternalServerError(), "server", LLMProviderError),
        (ProviderBoom(), "unknown", LLMProviderError),
        (AuthorizationProblem(), "unknown", LLMProviderError),
    ],
)
def test_provider_exception_class_fallbacks_are_narrow_and_categorized(
    error: Exception,
    category: str,
    expected_error: type[LLMProviderError],
) -> None:
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(error),
    )

    with pytest.raises(expected_error) as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    assert exc_info.value.context.category == category
    assert exc_info.value.context.http_status is None


class ProviderDetailsError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: object = None,
        code: object = None,
        request_id: object = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.request_id = request_id


def test_provider_error_context_keeps_only_safe_bounded_provider_details() -> None:
    error = ProviderDetailsError(
        "provider body contains PROVIDER_SECRET",
        status_code=400,
        code="invalid_request.v1",
        request_id="req_01-ABC",
    )
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(error),
    )

    with pytest.raises(LLMProviderError) as exc_info:
        client.complete([LLMMessage(role="user", content="PROMPT_SECRET")])

    assert exc_info.value.context.category == "bad_request"
    assert exc_info.value.context.provider_error_code == "invalid_request.v1"
    assert exc_info.value.context.provider_request_id == "req_01-ABC"


def test_provider_error_context_has_only_immutable_required_fields() -> None:
    error = ProviderDetailsError("safe", status_code=400)
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(error),
    )

    with pytest.raises(LLMProviderError) as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    context = exc_info.value.context
    assert tuple(field.name for field in fields(context)) == (
        "category",
        "exception_type",
        "http_status",
        "provider_error_code",
        "provider_request_id",
    )
    with pytest.raises(FrozenInstanceError):
        context.category = "unknown"


def test_provider_error_context_discards_values_over_strict_length_bounds() -> None:
    oversized_error_type = type("E" + ("x" * 80), (RuntimeError,), {})
    error = oversized_error_type("safe")
    error.status_code = 400
    error.code = "c" * 65
    error.request_id = "r" * 129
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(error),
    )

    with pytest.raises(LLMProviderError) as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    context = exc_info.value.context
    assert context.exception_type is None
    assert context.provider_error_code is None
    assert context.provider_request_id is None


def test_provider_error_context_discards_unsafe_values_and_fake_secrets() -> None:
    unsafe_error_type = type("UnsafeType PROVIDER_SECRET", (RuntimeError,), {})
    error = unsafe_error_type("provider body contains PROVIDER_SECRET")
    error.status_code = 400
    error.code = "invalid PROVIDER_SECRET"
    error.request_id = "req PROVIDER_SECRET"
    error.body = "BODY_SECRET"
    error.headers = {"Authorization": "HEADER_SECRET"}
    error.prompt = "PROMPT_SECRET"
    error.credential = "CREDENTIAL_SECRET"
    error.raw_response = "RAW_RESPONSE_SECRET"
    client = make_client(completion_fn=lambda **_: (_ for _ in ()).throw(error),
    )

    with pytest.raises(LLMProviderError) as exc_info:
        client.complete([LLMMessage(role="user", content="PROMPT_SECRET")])

    context = exc_info.value.context
    assert context.exception_type is None
    assert context.provider_error_code is None
    assert context.provider_request_id is None
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    for secret in (
        "PROVIDER_SECRET",
        "BODY_SECRET",
        "HEADER_SECRET",
        "PROMPT_SECRET",
        "CREDENTIAL_SECRET",
        "RAW_RESPONSE_SECRET",
    ):
        assert secret not in str(exc_info.value)
        assert secret not in repr(exc_info.value)
        assert secret not in str(vars(exc_info.value))
        assert secret not in repr(context)


@pytest.mark.parametrize(
    ("error", "expected_error"),
    [
        (AuthenticationError("secret leaked?"), LLMAuthError),
        (RateLimitError("too many requests"), LLMRateLimitError),
        (Timeout("raw prompt should not appear"), LLMTimeoutError),
        (ProviderBoom("raw provider failure"), LLMProviderError),
    ],
)
def test_provider_errors_are_mapped_without_raw_messages(error, expected_error) -> None:
    def fake_completion(**_):
        raise error

    client = make_client(completion_fn=fake_completion)

    with pytest.raises(expected_error) as exc_info:
        client.complete([LLMMessage(role="user", content="hello")])

    assert "raw provider failure" not in str(exc_info.value)
    assert "secret leaked" not in str(exc_info.value)
    assert "raw prompt" not in str(exc_info.value)


def test_response_usage_metadata_filters_arbitrary_provider_values() -> None:
    response_object = {
        "choices": [{"message": {"content": "safe response"}}],
        "usage": {
            "prompt_tokens": 1,
            "completion_tokens": 2,
            "request_url": "https://provider.example.test/?token=secret",
            "payload": {"Authorization": "Bearer secret"},
        },
    }

    client = make_client(completion_fn=lambda **_: response_object)

    assert client.complete([LLMMessage(role="user", content="hello")]).usage_metadata == {
        "prompt_tokens": 1,
        "completion_tokens": 2,
    }


@pytest.mark.parametrize("choices", [[], [{}], [{"message": {"content": ""}, "finish_reason": "length"}]])
def test_rejected_response_retains_only_sanitized_usage(choices) -> None:
    client = make_client(completion_fn=lambda **_: {
        "choices": choices,
        "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5,
                  "payload": "synthetic private data", "request_url": "synthetic private origin"},
    })
    with pytest.raises(LLMProviderError) as error:
        client.complete([LLMMessage(role="user", content="hello")])
    assert error.value.context.category == "malformed_response"
    assert error.value.usage_metadata == {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}


def test_rejected_response_without_usage_stays_unknown() -> None:
    client = make_client(completion_fn=lambda **_: {
        "choices": [{"message": {"content": ""}, "finish_reason": "length"}],
    })
    with pytest.raises(LLMProviderError) as error:
        client.complete([LLMMessage(role="user", content="hello")])
    assert error.value.usage_metadata is None


def test_debug_logs_include_only_safe_llm_metadata(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="stock_mates.llm.client")
    prompt_secret = "FULL ANALYSIS CONTEXT JSON SECRET"
    completion_secret = "MODEL COMPLETION SECRET"
    calls: list[dict[str, object]] = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        return completion_response(
            text=(
                '{"markdown_report":"'
                + completion_secret
                + '","summary":{"research_view":"balanced"}}'
            )
        )

    client = make_client(completion_fn=fake_completion)
    client.complete(
        [
            LLMMessage(role="system", content="system prompt secret"),
            LLMMessage(
                role="user",
                content=(
                    '{"symbol":"AAPL","AnalysisContext":"'
                    + prompt_secret
                    + '","messages":"raw payload marker"}'
                ),
            ),
        ]
    )

    logs = caplog.text
    assert "llm_request" in logs
    assert "provider=openai" in logs
    assert "model=test-model" in logs
    assert "route=openai/test-model" in logs
    assert "message_count=2" in logs
    assert "usage_metadata={'prompt_tokens': 2, 'completion_tokens': 3, 'total_tokens': 5}" in logs
    for leaked in (
        "openai-secret",
        "api_key",
        "system prompt secret",
        prompt_secret,
        completion_secret,
        "AnalysisContext",
        "markdown_report",
        "raw payload marker",
        "'messages'",
    ):
        assert leaked not in logs
    assert calls[0]["api_key"] == "openai-secret"
