"""Direct Anthropic Messages client (#1120): request mapping, schema transform, responses, errors, attempts."""
from __future__ import annotations

import json
from contextlib import contextmanager

import httpx
import pytest

from stock_mates.config import Settings
from stock_mates.llm import LLMAuthError, LLMCompletionControls, LLMMessage, LLMProviderError, LLMRateLimitError, LLMTimeoutError
from stock_mates.llm.anthropic_messages import (
    AnthropicMessagesClient, CLIENT_IDENTITY, SchemaUnsupported, transform_schema, wire_body,
)

MODEL = 'claude-haiku-5-5'
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['items'], 'properties': {
    'items': {'type': 'array', 'minItems': 3, 'maxItems': 9, 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['text', 'n'],
        'properties': {'text': {'type': 'string', 'minLength': 1, 'maxLength': 80, 'description': 'Claim.'},
                       'n': {'type': 'integer', 'minimum': 0, 'maximum': 5}}}}}}


def controls(**overrides):
    values = dict(max_completion_tokens=2048, reasoning_effort='low', response_format={
        'type': 'json_schema', 'json_schema': {'name': 'x', 'strict': True, 'schema': SCHEMA}})
    values.update(overrides)
    return LLMCompletionControls(**values)


MESSAGES = (LLMMessage(role='system', content='S'), LLMMessage(role='user', content='U'))


def reply(text='{"items":[]}', *, stop='end_turn', usage=None, model=MODEL, content=None, status=200, headers=None):
    payload = {'type': 'message', 'role': 'assistant', 'model': model, 'stop_reason': stop,
               'content': content if content is not None else [
                   {'type': 'thinking', 'thinking': '', 'signature': 'sig'}, {'type': 'text', 'text': text}],
               'usage': usage if usage is not None else {'input_tokens': 10, 'output_tokens': 4,
                   'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0, 'service_tier': 'standard'}}
    return lambda request: httpx.Response(status, json=payload, headers=headers or {})


def client(handler, **kwargs):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)
    settings = Settings(_env_file=None, anthropic_api_key='anthropic-test-key')
    return AnthropicMessagesClient(settings, model=MODEL, timeout_seconds=60, transport=httpx.MockTransport(record), **kwargs), seen


def test_request_maps_messages_controls_and_transformed_schema():
    bound, seen = client(reply())
    response = bound.complete(MESSAGES, controls=controls())
    body = json.loads(seen[0].content)
    assert seen[0].url == 'https://api.anthropic.com/v1/messages'
    assert seen[0].headers['x-api-key'] == 'anthropic-test-key' and seen[0].headers['anthropic-version'] == '2023-06-01'
    assert body == {'model': MODEL, 'max_tokens': 2048, 'system': 'S', 'messages': [{'role': 'user', 'content': 'U'}],
                    'thinking': {'type': 'adaptive'}, 'service_tier': 'standard_only',
                    'output_config': {'effort': 'low', 'format': {'type': 'json_schema', 'schema': transform_schema(SCHEMA)}}}
    assert seen[0].content == wire_body(MODEL, MESSAGES, controls())
    assert (response.provider, response.model, response.route, response.finish_reason, response.refusal) == (
        'anthropic', MODEL, 'anthropic/' + MODEL, 'stop', False)
    assert response.text == '{"items":[]}' and response.provider_attempt_count == 1
    assert response.usage_metadata == {'prompt_tokens': 10, 'completion_tokens': 4, 'total_tokens': 14,
                                       'cache_read_tokens': 0, 'cache_write_tokens': 0}
    assert (bound.returned_model, bound.returned_service_tier) == (MODEL, 'standard')
    assert (bound.provider, bound.max_retries, bound.client_identity, bound.timeout_seconds) == ('anthropic', 0, CLIENT_IDENTITY, 60)


def test_schema_transform_moves_unsupported_limits_into_descriptions():
    out = transform_schema(SCHEMA)
    items = out['properties']['items']
    text = items['items']['properties']['text']
    assert items['minItems'] == 1 and 'maxItems' not in items
    assert items['description'] == '{minItems: 3, maxItems: 9}'
    assert text == {'type': 'string', 'description': 'Claim.\n\n{minLength: 1, maxLength: 80}'}
    assert items['items']['properties']['n'] == {'type': 'integer', 'description': '{minimum: 0, maximum: 5}'}
    assert transform_schema(SCHEMA) == out and SCHEMA['properties']['items']['minItems'] == 3


def _wide(optional, unions):
    properties = {f'o{i}': {'type': 'string'} for i in range(optional)}
    properties |= {f'u{i}': {'anyOf': [{'type': 'string'}, {'type': 'null'}]} for i in range(unions)}
    required = [f'u{i}' for i in range(unions)]
    return {'type': 'object', 'additionalProperties': False, 'properties': properties, 'required': required}


@pytest.mark.parametrize('schema,ok', [
    (_wide(24, 0), True), (_wide(25, 0), False), (_wide(0, 16), True), (_wide(0, 17), False),
    ({'$defs': {'N': {'type': 'object', 'additionalProperties': False, 'required': ['next'],
                      'properties': {'next': {'$ref': '#/$defs/N'}}}}, '$ref': '#/$defs/N'}, False),
    ({'type': 'object', 'additionalProperties': False, 'properties': {}, 'patternProperties': {}}, False),
    ({'type': 'object', 'additionalProperties': True, 'properties': {}}, False),
])
def test_schema_limits_and_unknown_keywords_refuse_before_dispatch(schema, ok):
    if ok:
        transform_schema(schema)
        return
    with pytest.raises(SchemaUnsupported):
        transform_schema(schema)
    bound, seen = client(reply())
    with pytest.raises(LLMProviderError) as error:
        bound.complete(MESSAGES, controls=controls(response_format={'type': 'json_schema', 'json_schema': {
            'name': 'x', 'strict': True, 'schema': schema}}))
    assert error.value.provider_attempt_count == 0 and not seen


def test_every_report_schema_transforms():
    from stock_mates.research.report_planner import PLAN_JSON_SCHEMA
    from stock_mates.research.report_pool_direct_writer import AnswerOutput, NumericRepairOutput
    from stock_mates.research.report_pool_direct_writer import SectionWriterOutput
    schemas = [*PLAN_JSON_SCHEMA.values(), NumericRepairOutput.model_json_schema(),
               SectionWriterOutput.model_json_schema(), AnswerOutput.model_json_schema()]
    for schema in schemas:
        out = json.dumps(transform_schema(schema))
        assert not any(f'"{k}":' in out for k in ('minLength', 'maxLength', 'maxItems', 'minimum', 'maximum'))


@pytest.mark.parametrize('change', [
    dict(messages=(LLMMessage(role='user', content='U'),)),
    dict(messages=(*MESSAGES, LLMMessage(role='assistant', content='{'))),
    dict(messages=(LLMMessage(role='system', content='S'), LLMMessage(role='system', content='T'),
                   LLMMessage(role='user', content='U'))),
    dict(controls=controls(reasoning_effort='none')),
    dict(controls=controls(reasoning_effort='xhigh')),
    dict(controls=controls(response_format={'type': 'json_object'})),
    dict(controls=None),
    dict(reasoning_effort='medium'),
])
def test_unsupported_requests_refuse_without_dispatch(change):
    bound, seen = client(reply())
    kwargs = {'controls': controls(), **{k: v for k, v in change.items() if k != 'messages'}}
    with pytest.raises(LLMProviderError) as error:
        bound.complete(change.get('messages', MESSAGES), **kwargs)
    assert error.value.provider_attempt_count == 0 and not seen


def test_non_standard_service_tier_refuses():
    from stock_mates.research.report_pool_direct_writer import PoolCompletionControls
    bound, seen = client(reply())
    with pytest.raises(LLMProviderError):
        bound.complete(MESSAGES, controls=PoolCompletionControls(**controls().model_dump(), service_tier='default'))
    assert not seen
    bound.complete(MESSAGES, controls=PoolCompletionControls(**controls().model_dump(), service_tier='standard'))
    assert json.loads(seen[0].content)['service_tier'] == 'standard_only'


@pytest.mark.parametrize('stop,finish,refusal', [
    ('end_turn', 'stop', False), ('max_tokens', 'length', False), ('refusal', 'content_filter', True)])
def test_stop_reasons_map(stop, finish, refusal):
    bound, _ = client(reply(stop=stop))
    response = bound.complete(MESSAGES, controls=controls())
    assert (response.finish_reason, response.refusal) == (finish, refusal)


@pytest.mark.parametrize('stop', ['model_context_window_exceeded', 'pause_turn', 'tool_use', 'stop_sequence', 'other', None])
def test_other_stop_reasons_fail_closed_with_usage_kept(stop):
    bound, _ = client(reply(stop=stop))
    with pytest.raises(LLMProviderError) as error:
        bound.complete(MESSAGES, controls=controls())
    assert error.value.context.category == 'malformed_response'
    assert error.value.provider_attempt_count == 1
    assert error.value.usage_metadata == {'prompt_tokens': 10, 'completion_tokens': 4, 'total_tokens': 14,
                                       'cache_read_tokens': 0, 'cache_write_tokens': 0}


@pytest.mark.parametrize('content', [
    [], [{'type': 'thinking', 'thinking': '', 'signature': 's'}],
    [{'type': 'text', 'text': 'a'}, {'type': 'text', 'text': 'b'}],
    [{'type': 'tool_use', 'id': 't', 'name': 'n', 'input': {}}, {'type': 'text', 'text': 'a'}],
    [{'type': 'text', 'text': 7}],
])
def test_exactly_one_text_block_is_required(content):
    bound, _ = client(reply(content=content))
    with pytest.raises(LLMProviderError) as error:
        bound.complete(MESSAGES, controls=controls())
    assert error.value.context.category == 'malformed_response'


def test_cache_tokens_count_as_prompt_and_unknown_usage_stays_unknown():
    bound, _ = client(reply(usage={'input_tokens': 5, 'output_tokens': 2, 'cache_creation_input_tokens': 7,
                                   'cache_read_input_tokens': 11, 'service_tier': 'standard'}))
    assert bound.complete(MESSAGES, controls=controls()).usage_metadata == {
        'prompt_tokens': 23, 'completion_tokens': 2, 'total_tokens': 25, 'cache_read_tokens': 11, 'cache_write_tokens': 7}
    for usage in ({'input_tokens': 5}, {'input_tokens': -1, 'output_tokens': 2}, {'input_tokens': 5, 'output_tokens': 2,
                  'cache_read_input_tokens': 'x'}, {'input_tokens': True, 'output_tokens': 2}):
        bound, _ = client(reply(usage={**usage, 'service_tier': 'standard'}))
        assert bound.complete(MESSAGES, controls=controls()).usage_metadata is None
    bound, _ = client(reply(usage={'input_tokens': 5, 'output_tokens': 2, 'service_tier': 'priority'}))
    bound.complete(MESSAGES, controls=controls())
    assert bound.returned_service_tier is None


@pytest.mark.parametrize('status,error_type,category', [
    (400, LLMProviderError, 'bad_request'), (401, LLMAuthError, 'authentication'), (403, LLMProviderError, 'permission'),
    (404, LLMProviderError, 'not_found'), (408, LLMTimeoutError, 'timeout'), (413, LLMProviderError, 'bad_request'),
    (429, LLMRateLimitError, 'rate_limit'), (500, LLMProviderError, 'server'), (529, LLMProviderError, 'server')])
def test_http_errors_map_with_sanitized_request_id(status, error_type, category):
    def handler(request):
        return httpx.Response(status, json={'type': 'error', 'error': {'type': 'overloaded_error', 'message': 'secret prompt'}},
                              headers={'request-id': 'req_abc-123'})
    bound, seen = client(handler)
    with pytest.raises(error_type) as error:
        bound.complete(MESSAGES, controls=controls())
    context = error.value.context
    assert (context.category, context.http_status, context.provider_request_id, context.provider_error_code) == (
        category, status, 'req_abc-123', 'overloaded_error')
    assert error.value.provider_attempt_count == 1 and len(seen) == 1 and 'secret' not in str(error.value)


def test_unsafe_request_id_is_dropped_and_transport_failures_map():
    bound, _ = client(lambda r: httpx.Response(500, text='no json', headers={'request-id': 'bad id/../'}))
    with pytest.raises(LLMProviderError) as error:
        bound.complete(MESSAGES, controls=controls())
    assert error.value.context.provider_request_id is None
    for exc, kind in ((httpx.ReadTimeout('t'), LLMTimeoutError), (httpx.ConnectError('c'), LLMProviderError),
                      (httpx.DecodingError('d'), LLMProviderError)):
        def fail(request, exc=exc):
            raise exc
        bound, _ = client(fail)
        with pytest.raises(kind) as error:
            bound.complete(MESSAGES, controls=controls())
        assert error.value.provider_attempt_count == 1
    bound, _ = client(lambda r: httpx.Response(200, text='{'))
    with pytest.raises(LLMProviderError) as error:
        bound.complete(MESSAGES, controls=controls())
    assert error.value.context.category == 'malformed_response' and error.value.usage_metadata is None


def test_returned_model_is_sanitized_and_reset_per_call():
    responses = iter([reply(), reply(model='claude haiku!')])
    bound, _ = client(lambda request: next(responses)(request))
    bound.complete(MESSAGES, controls=controls())
    assert bound.returned_model == MODEL
    bound.complete(MESSAGES, controls=controls())
    assert bound.returned_model is None


@pytest.mark.parametrize('stop,finish,refusal', [('refusal', 'content_filter', True), ('max_tokens', 'length', False)])
def test_refusal_or_cap_without_text_keeps_its_named_outcome(stop, finish, refusal):
    bound, _ = client(reply(stop=stop, content=[{'type': 'thinking', 'thinking': '', 'signature': 's'}]))
    response = bound.complete(MESSAGES, controls=controls())
    assert (response.text, response.finish_reason, response.refusal) == ('', finish, refusal)


@pytest.mark.parametrize('usage', ['bad', ['x']])
def test_non_object_usage_stays_on_the_typed_path(usage):
    bound, _ = client(reply(usage=usage))
    response = bound.complete(MESSAGES, controls=controls())
    assert response.usage_metadata is None and bound.returned_service_tier is None


@contextmanager
def _guard(guard):
    # The context variable guard_provider_dispatch sets; set directly so the test avoids importing LiteLLM.
    from stock_mates.llm import _provider_attempts
    token = _provider_attempts._dispatch_guard.set(guard)
    try:
        yield
    finally:
        _provider_attempts._dispatch_guard.reset(token)


def test_dispatch_guard_sees_each_physical_send_once():
    bound, seen = client(reply())
    guarded = []
    with _guard(lambda request: guarded.append(request.content)):
        bound.complete(MESSAGES, controls=controls())
    assert guarded == [seen[0].content]

    def refuse(request):
        raise ValueError('second attempt forbidden')
    bound, seen = client(reply())
    with _guard(refuse), pytest.raises(ValueError, match='second attempt forbidden'):
        bound.complete(MESSAGES, controls=controls())
    assert not seen


def test_missing_key_is_a_configuration_error():
    from stock_mates.llm import LLMConfigurationError
    with pytest.raises(LLMConfigurationError):
        AnthropicMessagesClient(Settings(_env_file=None), model=MODEL, timeout_seconds=60)
