"""Native supported-path proof: fake HTTP Core, never the counted transport."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from stock_mates.config import Settings
from stock_mates.llm import LiteLLMClient, LLMProviderError
from stock_mates.llm.schemas import LLMCompletionControls, LLMMessage, LLMResponse


@pytest.fixture
def native(monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm
    from litellm._service_logger import ServiceLogging

    # Suppress background observability only; retain SDK dispatch and retries.
    monkeypatch.setattr(ServiceLogging, "service_success_hook", lambda *a, **k: None)
    monkeypatch.setattr(ServiceLogging, "service_failure_hook", lambda *a, **k: None)
    monkeypatch.setattr(litellm.utils.executor, "submit", lambda *a, **k: None)
    monkeypatch.setattr("time.sleep", lambda *a: None)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "OPENAI_BASE_URL", "OPENAI_API_BASE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(litellm, "client_session", None)
    monkeypatch.setattr(litellm, "cache", None)
    from litellm.llms.openai.openai import OpenAIChatCompletion

    # Isolate cache across tests; native acquisition/cache code still executes.
    from litellm import in_memory_llm_clients_cache
    monkeypatch.setattr(in_memory_llm_clients_cache, "cache_dict", {})
    state = SimpleNamespace(requests=[], statuses=[200], clients=[])
    original = OpenAIChatCompletion._get_openai_client

    def retain(*args, **kwargs):
        sdk = original(*args, **kwargs)
        state.clients.append(sdk._client)
        return sdk

    monkeypatch.setattr(OpenAIChatCompletion, "_get_openai_client", retain)

    def send(pool, request):
        state.requests.append(json.loads(b"".join(request.stream)))
        status = state.statuses.pop(0) if len(state.statuses) > 1 else state.statuses[0]
        if isinstance(status, Exception):
            raise status
        body = (
            {"error": {"message": "synthetic failure", "type": "rate_limit_error"}}
            if status != 200 else
            {"id": "synthetic", "object": "chat.completion", "created": 0,
             "model": "gpt-5.6-luna", "choices": [{"index": 0,
             "message": {"role": "assistant", "content": "{}"}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}}
        )
        return httpcore.Response(status, headers=[(b"content-type", b"application/json")],
                                 content=json.dumps(body).encode())

    monkeypatch.setattr(httpcore.ConnectionPool, "handle_request", send)
    state.client = LiteLLMClient(Settings(_env_file=None, openai_api_key="synthetic-only"), model="gpt-5.6-luna", timeout_seconds=60.0)
    yield state
    for client in state.clients:
        client.close()


MESSAGES = [LLMMessage(role="user", content="synthetic input")]


@pytest.mark.parametrize("model", ["gpt-6-luna", "openai/gpt-6-luna"])
@pytest.mark.parametrize("effort", ["low", "medium"])
@pytest.mark.parametrize("format_type", ["json_object", "json_schema"])
def test_gpt6_structured_controls_reach_native_http(native, model, effort, format_type):
    response_format = {"type": format_type}
    if format_type == "json_schema":
        response_format["json_schema"] = {
            "name": "synthetic", "strict": True,
            "schema": {"type": "object", "properties": {},
                       "required": [], "additionalProperties": False},
        }
    client = LiteLLMClient(Settings(_env_file=None, openai_api_key="synthetic-only"), model=model, timeout_seconds=60.0, max_retries=0)
    controls = LLMCompletionControls(
        max_completion_tokens=99, reasoning_effort=effort,
        response_format=response_format,
    )

    response = client.complete(MESSAGES, controls=controls)

    assert response.text == "{}"
    assert response.provider_attempt_count == 1
    assert client.max_retries == 0
    assert native.requests == [{
        "model": "gpt-6-luna", "messages": [message.model_dump() for message in MESSAGES],
        "max_completion_tokens": 99, "reasoning_effort": effort,
        "response_format": response_format,
    }]

    # Subsequent requests retain their own controls; the override is not global.
    client.complete(MESSAGES)
    native.client.complete(MESSAGES, controls=controls)
    assert "reasoning_effort" not in native.requests[1]
    assert native.requests[2]["model"] == "gpt-5.6-luna"
    assert native.requests[2]["reasoning_effort"] == effort
    assert all("allowed_openai_params" not in body for body in native.requests)


def test_gpt6_rejected_controls_do_not_dispatch(native):
    client = LiteLLMClient(Settings(_env_file=None, openai_api_key="synthetic-only"), model="gpt-4o", timeout_seconds=60.0, max_retries=0)
    controls = LLMCompletionControls(
        max_completion_tokens=99, reasoning_effort="high",
        response_format={"type": "json_object"},
    )
    with pytest.raises(LLMProviderError) as error:
        client.complete(MESSAGES, controls=controls)
    assert error.value.context.exception_type == "UnsupportedParamsError"
    assert native.requests == []


def test_gpt6_provider_failure_keeps_single_attempt_and_safe_context(native):
    native.statuses = [429]
    client = LiteLLMClient(Settings(_env_file=None, openai_api_key="synthetic-only"), model="gpt-6-luna", timeout_seconds=60.0, max_retries=0)
    with pytest.raises(LLMProviderError) as error:
        client.complete(MESSAGES, controls=LLMCompletionControls(
            max_completion_tokens=99, reasoning_effort="low",
            response_format={"type": "json_object"},
        ))
    assert error.value.provider_attempt_count == 1
    assert error.value.context.category == "rate_limit"
    assert error.value.context.http_status == 429
    assert "synthetic failure" not in str(error.value)
    assert len(native.requests) == 1


@pytest.mark.parametrize("statuses", [[200], [429, 200], [500, 200]])
def test_native_success_counts_each_dispatch(native, statuses):
    native.statuses = statuses.copy()
    response = native.client.complete(MESSAGES)
    assert response.provider_attempt_count == len(native.requests) == len(statuses)
    assert all(type(client._transport) is httpx.HTTPTransport for client in native.clients)


@pytest.mark.parametrize("failure", [401, 429, 500, httpcore.ConnectError("synthetic"),
                                     httpcore.ReadTimeout("synthetic")])
def test_native_terminal_error_retains_dispatched_attempts(native, failure):
    native.statuses = [failure]
    with pytest.raises(LLMProviderError) as error:
        native.client.complete(MESSAGES)
    assert error.value.provider_attempt_count == len(native.requests)
    assert len(native.requests) >= 1
    if failure == 429:
        assert len(native.requests) > 1


def test_cached_client_and_repeated_installation_count_once(native):
    for _ in range(3):
        assert native.client.complete(MESSAGES).provider_attempt_count == 1
    assert len(native.requests) == 3
    assert len({id(client) for client in native.clients}) == 1


def test_concurrent_calls_have_independent_counts(native):
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: native.client.complete(MESSAGES), range(4)))
    assert [r.provider_attempt_count for r in results] == [1, 1, 1, 1]
    assert len(native.requests) == 4


def test_native_request_kwargs_unchanged(native, monkeypatch):
    import litellm
    from stock_mates.llm import _provider_attempts

    captured = []
    original = litellm.completion

    def spy(**kwargs):
        captured.append(kwargs.copy())
        return original(**kwargs)

    monkeypatch.setattr(litellm, "completion", spy)
    controls = LLMCompletionControls(max_completion_tokens=99, reasoning_effort="low",
                                    response_format={"type": "json_object"})
    for control in (None, controls):
        enabled = native.client.complete(MESSAGES, controls=control)
        with monkeypatch.context() as disabled:
            disabled.setattr(_provider_attempts, "_VERIFIED_VERSIONS", {"httpx": "unsupported"})
            unavailable = native.client.complete(MESSAGES, controls=control)
        assert enabled.provider_attempt_count == 1
        assert unavailable.provider_attempt_count is None
        assert captured[-2] == captured[-1]
        assert native.requests[-2] == native.requests[-1]
        assert "temperature" not in captured[-1] and "top_p" not in captured[-1]
        assert "max_retries" not in captured[-1]


@pytest.mark.parametrize("mode", ["raise", "invalid_stream", "benign", "custom_transport"])
def test_unverified_hooks_and_custom_transport_remain_unavailable(native, monkeypatch, mode):
    import litellm

    events = []
    client = httpx.Client(trust_env=False)
    if mode == "custom_transport":
        client.close()
        client = httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(401, json={"error": {"message": "synthetic"}})))
    else:
        def first(request):
            events.append("first")

        def second(request):
            events.append("second")
            if mode == "raise":
                raise RuntimeError("synthetic hook abort")
            if mode == "invalid_stream":
                request.stream = httpx.AsyncByteStream()

        client.event_hooks["request"] = [first, second]
    monkeypatch.setattr(litellm, "client_session", client)
    try:
        response = native.client.complete(MESSAGES)
        count = response.provider_attempt_count
    except LLMProviderError as error:
        count = error.provider_attempt_count
    assert count is None
    if mode in ("raise", "invalid_stream"):
        assert native.requests == []
    if mode != "custom_transport":
        assert events and events == ["first", "second"] * (len(events) // 2)
        assert client.event_hooks["request"] == [first, second]
    client.close()


def test_malformed_response_retains_count(native, monkeypatch):
    monkeypatch.setattr(httpcore.ConnectionPool, "handle_request", lambda *a:
                        httpcore.Response(200, headers=[(b"content-type", b"application/json")],
                                          content=b'{"choices":[]}'))
    with pytest.raises(LLMProviderError) as error:
        native.client.complete(MESSAGES)
    assert error.value.provider_attempt_count == 1


@pytest.mark.parametrize("value", [-1, True, 1.2, "1"])
def test_attempt_counts_are_strict(value):
    with pytest.raises(ValueError):
        LLMResponse(text="{}", provider="openai", model="test", route="openai/test",
                    provider_attempt_count=value)
    with pytest.raises(ValueError):
        LLMProviderError("synthetic", provider_attempt_count=value)


def test_nested_calls_do_not_increment_the_outer_observation(native, monkeypatch):
    original = httpcore.ConnectionPool.handle_request
    inner = []

    def nested(pool, request):
        if not inner:
            inner.append(None)
            inner[0] = native.client.complete(MESSAGES)
        return original(pool, request)

    monkeypatch.setattr(httpcore.ConnectionPool, "handle_request", nested)
    outer = native.client.complete(MESSAGES)
    assert outer.provider_attempt_count == inner[0].provider_attempt_count == 1
    assert len(native.requests) == 2


def test_unknown_transport_retries_are_not_certified(native, monkeypatch):
    import litellm

    client = httpx.Client(transport=httpx.HTTPTransport(retries=1))
    monkeypatch.setattr(litellm, "client_session", client)
    assert native.client.complete(MESSAGES).provider_attempt_count is None
    assert len(native.requests) == 1
    assert client._transport._pool._retries == 1


def test_mounted_native_transport_is_counted(native, monkeypatch):
    import litellm

    mounted = httpx.HTTPTransport()
    client = httpx.Client(mounts={"https://api.openai.com": mounted}, trust_env=False)
    monkeypatch.setattr(litellm, "client_session", client)
    native.statuses = [429, 200]
    assert native.client.complete(MESSAGES).provider_attempt_count == len(native.requests) == 2
    assert client._transport_for_url(httpx.URL("https://api.openai.com/v1/chat/completions")) is mounted


def test_existing_response_hook_failure_does_not_invent_coverage(native, monkeypatch):
    import litellm

    def abort(response):
        raise RuntimeError("synthetic response hook")

    client = httpx.Client(event_hooks={"response": [abort]}, trust_env=False)
    monkeypatch.setattr(litellm, "client_session", client)
    with pytest.raises(LLMProviderError) as error:
        native.client.complete(MESSAGES)
    assert len(native.requests) >= 1
    assert error.value.provider_attempt_count is None
    assert client.event_hooks["response"] == [abort]


def test_replaced_dispatch_is_unavailable_even_when_wraps_copies_attributes(native):
    from functools import wraps

    assert native.client.complete(MESSAGES).provider_attempt_count == 1
    transport = native.clients[-1]._transport
    original = transport.handle_request

    @wraps(original)
    def replacement(request):
        return original(request)

    transport.handle_request = replacement
    assert native.client.complete(MESSAGES).provider_attempt_count is None
    assert len(native.requests) == 2


def test_missing_acquisition_bridge_does_not_infer_one(tmp_path, request, monkeypatch):
    import os
    import signal
    import subprocess
    import sys

    child_flag = "STOCK_MATES_TEST_MISSING_BRIDGE_CHILD"
    if os.environ.get(child_flag) != "1":
        # Another test may legitimately have installed the process-wide bridge.
        # Prove the absent-bridge composition in a new interpreter, without a
        # production reset API or an assumption about the preceding test order.
        command = [sys.executable, "-B", "-m", "pytest",
            "tests/test_llm_provider_attempts.py::test_missing_acquisition_bridge_does_not_infer_one",
            "-q", "-p", "no:cacheprovider", "--disable-socket",
            "--basetemp", str(tmp_path / "clean-bridge")]
        process = subprocess.Popen(command, env={**os.environ, child_flag: "1"},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            start_new_session=True)
        try:
            output, _ = process.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            pytest.fail("clean bridge test process exceeded its timeout")
        assert process.returncode == 0, output
        return

    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    from litellm.llms.openai.openai import OpenAIChatCompletion
    from stock_mates.llm import _provider_attempts

    assert not getattr(OpenAIChatCompletion._get_openai_client,
                       "_stock_mates_attempt_bridge", False)
    native = request.getfixturevalue("native")
    monkeypatch.setattr(_provider_attempts, "install_openai_attempt_bridge", lambda: None)
    assert native.client.complete(MESSAGES).provider_attempt_count is None
    assert len(native.requests) == 1


def test_failure_does_not_leak_into_next_call(native):
    native.statuses = [429]
    with pytest.raises(LLMProviderError) as error:
        native.client.complete(MESSAGES)
    previous = error.value.provider_attempt_count
    assert previous == len(native.requests) and previous > 1
    native.statuses = [200]
    assert native.client.complete(MESSAGES).provider_attempt_count == 1
    assert error.value.provider_attempt_count == previous
