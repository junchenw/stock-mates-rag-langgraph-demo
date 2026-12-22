"""Direct Anthropic Messages client for Claude Haiku 5.5 (#1120); default-off.

Installed httpx only: zero retries, no environment proxies, no redirects, and an exact
per-thread physical attempt count. Requests are a deterministic translation of the
existing provider-neutral messages and completion controls; local validation of the
caller's schema stays authoritative for every limit Anthropic does not enforce.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from collections.abc import Sequence

import httpx

from stock_mates.llm.client import (
    LLMConfigurationError, LLMProviderError, _category_from_http_status, _provider_error,
)
from stock_mates.llm.schemas import LLMCompletionControls, LLMMessage, LLMResponse

CLIENT_IDENTITY = 'anthropic-messages-client.v1'
API_URL = 'https://api.anthropic.com/v1/messages'
API_VERSION = '2023-06-01'
_TIERS = {'standard': 'standard_only'}
# Limits Anthropic rejects: moved into the field description (SDK convention), never enforced remotely.
_MOVED = ('minLength', 'maxLength', 'maxItems', 'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum', 'multipleOf')
_KEPT = frozenset({'type', 'properties', 'required', 'additionalProperties', 'items', 'enum', 'const', 'anyOf', 'allOf',
                   '$ref', '$defs', 'definitions', 'default', 'format', 'pattern', 'title', 'description', 'minItems'})
_MAX_OPTIONAL, _MAX_UNIONS = 24, 16
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/\-]{0,127}')
_STOPS = {'end_turn': 'stop', 'max_tokens': 'length', 'refusal': 'content_filter'}


class SchemaUnsupported(ValueError):
    """The schema would exceed Anthropic's structured-output limits or uses an unknown keyword."""


def transform_schema(schema):
    """Deterministic copy within Anthropic's documented JSON-schema subset (anthropic-schema-transform.v1)."""
    counts = {'optional': 0, 'unions': 0}

    def node(value):
        if not isinstance(value, dict):
            raise SchemaUnsupported('schema_node_invalid')
        unknown = set(value) - _KEPT - set(_MOVED)
        if unknown:
            raise SchemaUnsupported('schema_keyword_unsupported')
        if 'additionalProperties' in value and value['additionalProperties'] is not False:
            raise SchemaUnsupported('schema_additional_properties_unsupported')
        moved = {key: value[key] for key in value if key in _MOVED}
        out = {}
        for key, item in value.items():
            if key in _MOVED:
                continue
            if key in ('properties', '$defs', 'definitions'):
                out[key] = {name: node(child) for name, child in item.items()}
            elif key == 'items':
                out[key] = node(item)
            elif key in ('anyOf', 'allOf'):
                out[key] = [node(child) for child in item]
            else:
                out[key] = copy.deepcopy(item)
        if isinstance(value.get('minItems'), int) and value['minItems'] > 1:
            moved = {'minItems': value['minItems'], **moved}
            out['minItems'] = 1
        if 'properties' in value:
            counts['optional'] += len(set(value['properties']) - set(value.get('required', ())))
        if 'anyOf' in value or isinstance(value.get('type'), list):
            counts['unions'] += 1
        if moved:
            note = '{' + ', '.join(f'{key}: {json.dumps(item)}' for key, item in moved.items()) + '}'
            out['description'] = f"{out['description']}\n\n{note}" if out.get('description') else note
        return out

    result = node(schema)
    if counts['optional'] > _MAX_OPTIONAL or counts['unions'] > _MAX_UNIONS:
        raise SchemaUnsupported('schema_complexity_exceeded')
    _refuse_recursion(result)
    return result


def _refuse_recursion(schema):
    definitions = {**schema.get('definitions', {}), **schema.get('$defs', {})}

    def refs(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == '$ref':
                    if not isinstance(item, str) or not re.fullmatch(r'#/(?:\$defs|definitions)/[^/]+', item):
                        raise SchemaUnsupported('schema_reference_unsupported')
                    yield item.rsplit('/', 1)[1]
                else:
                    yield from refs(item)
        elif isinstance(value, list):
            for item in value:
                yield from refs(item)
    graph = {name: set(refs(body)) for name, body in definitions.items()}
    state = {}

    def visit(name, stack=()):
        if name not in graph:
            raise SchemaUnsupported('schema_reference_unsupported')
        if name in stack:
            raise SchemaUnsupported('schema_recursive')
        if state.get(name):
            return
        for child in graph[name]:
            visit(child, (*stack, name))
        state[name] = True
    for name in set(refs({k: v for k, v in schema.items() if k not in ('$defs', 'definitions')})) | set(graph):
        visit(name)


def wire_body(model, messages: Sequence[LLMMessage], controls) -> bytes:
    """The exact request body for one Messages call; ValueError when the request is unsupported."""
    if not isinstance(controls, LLMCompletionControls):
        raise ValueError('anthropic_controls_unsupported')
    roles = [message.role for message in messages]
    if not roles or roles[0] != 'system' or 'system' in roles[1:] or len(roles) < 2 or roles[-1] != 'user':
        raise ValueError('anthropic_messages_unsupported')
    if any(a == b for a, b in zip(roles[1:], roles[2:])):
        raise ValueError('anthropic_messages_unsupported')
    from stock_mates.llm.model_profiles import profile as model_profile
    profile = model_profile(model)
    if profile is None or controls.reasoning_effort not in (profile.allowed_efforts or ()):
        raise ValueError('anthropic_effort_unsupported')
    tier = _TIERS.get(getattr(controls, 'service_tier', 'standard'))
    response_format = controls.response_format
    spec = response_format.get('json_schema') if isinstance(response_format, dict) else None
    if (tier is None or response_format.get('type') != 'json_schema' or not isinstance(spec, dict)
            or spec.get('strict') is not True or not isinstance(spec.get('schema'), dict)):
        raise ValueError('anthropic_format_unsupported')
    body = {'model': model, 'max_tokens': controls.max_completion_tokens, 'system': messages[0].content,
            'messages': [{'role': message.role, 'content': _content(message, profile.prompt_cache_ttl)}
                         for message in messages[1:]],
            'thinking': {'type': 'adaptive'}, 'service_tier': tier,
            'output_config': {'effort': controls.reasoning_effort,
                              'format': {'type': 'json_schema', 'schema': transform_schema(spec['schema'])}}}
    return json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def _content(message, ttl):
    """The message content: a string, or (#1260) two text blocks with a 5-minute breakpoint on the stable prefix when
    the profile caches and the message carries a hint. Prefix order is tools, system, then messages, and a write
    happens only at a breakpoint (platform.claude.com/docs/en/build-with-claude/prompt-caching)."""
    cut = message.cache_prefix_chars
    if ttl is None or cut is None:
        return message.content
    if ttl != '5m' or type(cut) is not int or not 0 < cut < len(message.content):
        raise ValueError('anthropic_cache_hint_invalid')
    return [{'type': 'text', 'text': message.content[:cut], 'cache_control': {'type': 'ephemeral'}},
            {'type': 'text', 'text': message.content[cut:]}]


class AnthropicMessagesClient:
    """Implements the LLMClient surface the report and Library stages bind to."""

    def __init__(self, settings, *, model, timeout_seconds, transport: httpx.BaseTransport | None = None):
        secret = getattr(settings, 'anthropic_api_key', None)
        key = secret.get_secret_value().strip() if secret is not None else ''
        if not key:
            raise LLMConfigurationError('STOCK_MATES_ANTHROPIC_API_KEY is required for the anthropic LLM backend.')
        self._model, self._timeout = model, float(timeout_seconds)
        self._state = threading.local()
        owner = self
        delegate = transport or httpx.HTTPTransport(retries=0)

        class CountingTransport(httpx.BaseTransport):
            def handle_request(self, request):
                from stock_mates.llm._provider_attempts import active_dispatch_guard
                guard = active_dispatch_guard()
                if guard is not None:
                    guard(request)
                owner._state.attempts = getattr(owner._state, 'attempts', 0) + 1
                return delegate.handle_request(request)

            def close(self):
                delegate.close()

        self._http = httpx.Client(transport=CountingTransport(), timeout=self._timeout, follow_redirects=False,
                                  trust_env=False, headers={'x-api-key': key, 'anthropic-version': API_VERSION,
                                                            'content-type': 'application/json'})

    provider = property(lambda self: 'anthropic')
    model = property(lambda self: self._model)
    route = property(lambda self: 'anthropic/' + self._model)
    max_retries = property(lambda self: 0)
    client_identity = property(lambda self: CLIENT_IDENTITY)
    timeout_seconds = property(lambda self: self._timeout)
    returned_model = property(lambda self: getattr(self._state, 'model', None))
    returned_service_tier = property(lambda self: getattr(self._state, 'service_tier', None))

    def close(self):
        self._http.close()

    def wire_body(self, messages, controls):
        return wire_body(self._model, messages, controls)

    def complete(self, messages: Sequence[LLMMessage], *, controls=None, reasoning_effort=None) -> LLMResponse:
        self._state.model = self._state.service_tier = None
        self._state.attempts = 0
        try:
            if reasoning_effort is not None and reasoning_effort != getattr(controls, 'reasoning_effort', None):
                raise ValueError('anthropic_effort_conflict')
            raw = wire_body(self._model, messages, controls)
        except ValueError:
            raise LLMProviderError('Anthropic request unsupported.', category='bad_request', provider_attempt_count=0) from None
        try:
            response = self._http.post(API_URL, content=raw)
        except httpx.TimeoutException:
            raise self._failure('timeout', 'TimeoutException') from None
        except httpx.RequestError:
            raise self._failure('connection', 'RequestError') from None
        attempts = self._state.attempts
        request_id = response.headers.get('request-id')
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if response.status_code != 200:
            error = payload.get('error') if isinstance(payload, dict) else None
            raise self._failure(_category_from_http_status(response.status_code) or 'unknown', 'HTTPStatusError',
                                http_status=response.status_code, request_id=request_id,
                                code=error.get('type') if isinstance(error, dict) else None)
        usage = _usage(payload.get('usage') if isinstance(payload, dict) else None)
        try:
            if not isinstance(payload, dict) or payload.get('type') != 'message' or payload.get('role') != 'assistant':
                raise ValueError
            model = payload.get('model')
            self._state.model = model if isinstance(model, str) and _MODEL.fullmatch(model) else None
            raw_usage = payload.get('usage')
            tier = raw_usage.get('service_tier') if isinstance(raw_usage, dict) else None
            self._state.service_tier = tier if tier == 'standard' else None
            content = payload.get('content')
            if not isinstance(content, list) or not all(isinstance(block, dict) for block in content):
                raise ValueError
            # Select by type: thinking blocks (and their signatures) are dropped, never stored.
            texts = [block for block in content if block.get('type') == 'text']
            other = [block for block in content if block.get('type') not in ('text', 'thinking', 'redacted_thinking')]
            stop = payload.get('stop_reason')
            if stop not in _STOPS:
                raise ValueError
            if not texts and stop in ('refusal', 'max_tokens'):
                # A refusal, or thinking that used the whole cap, may carry no text: still named.
                texts = [{'type': 'text', 'text': ''}]
            if len(texts) != 1 or other or not isinstance(texts[0].get('text'), str):
                raise ValueError
        except ValueError:
            error = LLMProviderError('Anthropic response unusable.', category='malformed_response',
                                     provider_request_id=request_id, provider_attempt_count=attempts)
            error.usage_metadata = usage
            raise error from None
        return LLMResponse(text=texts[0]['text'], provider='anthropic', model=self._model, route=self.route,
                           usage_metadata=usage, finish_reason=_STOPS[stop], refusal=stop == 'refusal',
                           provider_attempt_count=attempts)

    def _failure(self, category, exception_type, *, http_status=None, request_id=None, code=None):
        """The existing typed provider errors (sanitized context), with this call's exact attempt count."""
        error = _provider_error('anthropic', category=category, exception_type=exception_type, http_status=http_status,
                                provider_error_code=code, provider_request_id=request_id)
        error.provider_attempt_count = self._state.attempts
        return error


def _usage(raw):
    """input + cache writes + cache reads as prompt tokens, with the read and write counts (#1260); anything malformed
    is unknown (None)."""
    if not isinstance(raw, dict):
        return None
    values = [raw.get('input_tokens'), raw.get('output_tokens'),
              raw.get('cache_creation_input_tokens') or 0, raw.get('cache_read_input_tokens') or 0]
    if any(type(value) is not int or value < 0 for value in values):
        return None
    prompt = values[0] + values[2] + values[3]
    return {'prompt_tokens': prompt, 'completion_tokens': values[1], 'total_tokens': prompt + values[1],
            'cache_read_tokens': values[3], 'cache_write_tokens': values[2]}
