"""#1176-#1178: one current profile per model (no older versions): pool budget, writer cap, report values,
pricing, tariff, reservations and capacity. #1227: every report model has a pool group and writer cap."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
from decimal import Decimal

import pytest

from tests.model_selection import GPT_STAGE, models
from tests.model_selection import pool_configuration
from stock_mates.research.canonical import canonical_json_bytes_v1

HAIKU = {'model': 'claude-haiku-5-5', 'effort': 'medium', 'service_tier': 'standard'}
# The current profiles, pinned so a value change is a deliberate edit of this test (#1178: no older versions are kept).
# #1289 removed each report model's library group (#1180); the other values are unchanged.
# #1292 moved the planner's view budget, reply bound and section-plan cap into one planner group.
# #1394 added the view's own tokens per byte to the planner group.
PINNED = {'claude-haiku-5-5': 'dc4976bdfce9818f0683d0c2310658cbaf27380c529cbce6bbc8dcddf14fdaef',
          'gpt-5.6-luna': 'bcd218fb609f45a11b52289ee4b589f840768671953ecb0321532105180986bb',
          'gpt-6-luna': '79007e575b96afca16179d4bb4edc5c820c74e93282508b31d2ffb239443e834'}
MOVED = ('framing_tokens', 'planner', 'writer_timeout_seconds',
         'writer_completion_cap', 'stage_efforts', 'allowed_efforts')


def _options(paragraphs, configuration):
    from tests.test_report_source_first import _filing
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    body = ''.join('<p>' + str(i) + ' ' + ('Contract &quot;qualifier&quot; \\ condition. ' * 100) + '</p>'
                   for i in range(paragraphs))
    sources = (_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2>' + body),)
    return dict(sources=sources, cutoff='2026-10-09T00:00:00.000000Z', configuration=configuration,
                numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
                report_scope_policy=notes_policy, writer_variant='report-section-writer.adaptive.v2',
                repair_policy=writer.NUMERIC_REPAIR_POLICY)


def _haiku(parameters=None):
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration, writer_parameters
    return pool_configuration(planner=HAIKU, writer=HAIKU, **(parameters or writer_parameters('claude-haiku-5-5')))


def _without(monkeypatch, field, model='claude-haiku-5-5'):
    """The model's profile with one moved value absent."""
    from stock_mates.llm import model_profiles
    stripped = model_profiles.profile(model).model_copy(update={field: None})
    monkeypatch.setattr(model_profiles, '_profiles', lambda: {**model_profiles._load(), model: stripped})


def _with(monkeypatch, model, **update):
    from stock_mates.llm import model_profiles
    changed = model_profiles.profile(model).model_copy(update=update)
    monkeypatch.setattr(model_profiles, '_profiles', lambda: {**model_profiles._load(), model: changed})
    return changed


def _accept(model, size):
    """The planner's reply checks for a reply of `size` bytes from `model` (only the output bound can fail)."""
    from types import SimpleNamespace
    from stock_mates.research.report_planner_led_runtime import _accept_planner
    from stock_mates.research.report_pool_direct_writer import chat_identity
    provider, name, route = chat_identity(model)
    response = SimpleNamespace(usage_metadata={'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
        provider=provider, model=name, route=route, provider_attempt_count=1, refusal=False, finish_reason='stop',
        text='x' * size)
    configuration = SimpleNamespace(planner=SimpleNamespace(model=model, service_tier='standard'))
    return _accept_planner(response, 'standard', model, configuration=configuration, input_reservation=1 << 30,
                           output_reservation=8192)


def _planner_output_refused(model, size):
    try:
        _accept(model, size)
    except Exception as error:
        return str(error) == 'report_planner_output_capacity'
    return False


def _planner_limit_probe(model):
    """Reaches the planner's output bound; any later failure of the stub request is not the check under test."""
    try:
        _accept(model, 1)
    except ValueError as error:
        if str(error) == 'model_profile_value_missing':
            raise
    except Exception:
        pass


GPT_METADATA = {'context_tokens': 1050000, 'max_output_tokens': 128000, 'long_input_threshold': 272000,
                'input_usd_per_million': '0.10', 'cache_write_usd_per_million': '0.125', 'output_usd_per_million': '0.50',
                'cache_read_usd_per_million': '0.01',
                'long_input_multiplier': '2', 'long_output_multiplier': '1.5',
                'source': 'https://developers.openai.com/api/docs/models/gpt-6-luna', 'observed_date': '2026-10-22',
                'tiers': ['default']}
HAIKU_METADATA = {'context_tokens': 1000000, 'max_output_tokens': 128000, 'long_input_threshold': 100000,
                  'input_usd_per_million': '0.10', 'cache_write_usd_per_million': '0.125', 'output_usd_per_million': '0.50',
                'cache_read_usd_per_million': '0.01',
                  'long_input_multiplier': '5', 'long_output_multiplier': '5',
                  'source': 'https://platform.claude.com/docs/en/about-claude/pricing', 'observed_date': '2026-11-07',
                  'tiers': ['standard']}
# #1227 T1: GPT's tariff steps at its 272,000-token long-input threshold, like Haiku's.
# #1260: each tier also carries the uncached-input and cache-read rates; input stays the cache-write upper bound.
GPT_TARIFF = {'tiers': [
    {'max_prompt_tokens': 272000, 'input_micro_usd_per_million': 125000, 'output_micro_usd_per_million': 500000,
     'uncached_input_micro_usd_per_million': 100000, 'cache_read_micro_usd_per_million': 10000},
    {'max_prompt_tokens': None, 'input_micro_usd_per_million': 250000, 'output_micro_usd_per_million': 750000,
     'uncached_input_micro_usd_per_million': 200000, 'cache_read_micro_usd_per_million': 20000}]}
HAIKU_TARIFF = {'tiers': [
    {'max_prompt_tokens': 100000, 'input_micro_usd_per_million': 125000, 'output_micro_usd_per_million': 500000,
     'uncached_input_micro_usd_per_million': 100000, 'cache_read_micro_usd_per_million': 10000},
    {'max_prompt_tokens': None, 'input_micro_usd_per_million': 625000, 'output_micro_usd_per_million': 2500000,
     'uncached_input_micro_usd_per_million': 500000, 'cache_read_micro_usd_per_million': 50000}]}
# #1227: the per-call report cost ceilings (ceiling A, today's worst-case call); reservations are derived.
GPT_CEILING, HAIKU_CEILING = 221216, 814560
# The deleted llm/capacity.py _OVERRIDES rows and _BYTE_BOUND_ROUTES, as data.
GPT_CAPACITY = {'provider': 'openai', 'total_context': 1050000, 'max_output': 128000, 'max_input': 922000,
                'metadata_identity': 'openai-model-capacity.gpt-6-luna.2026-10-18.v1',
                'source': 'https://developers.openai.com/api/docs/models/gpt-6-luna', 'verified_on': '2026-10-18',
                'counter': 'utf8-byte-upper-bound.v1'}
HAIKU_CAPACITY = {'provider': 'anthropic', 'total_context': 1000000, 'max_output': 128000, 'max_input': 872000,
                  'metadata_identity': 'anthropic-model-capacity.claude-haiku-5-5.2026-11-07.v1',
                  'source': 'https://platform.claude.com/docs/en/models/haiku-5-5/overview', 'verified_on': '2026-11-07',
                  'counter': 'utf8-byte-upper-bound.v1'}
LUNA_56_CAPACITY = {'provider': 'openai', 'total_context': 1050000, 'max_output': 128000, 'max_input': None,
                    'metadata_identity': 'openai-model-capacity.gpt-5.6-luna.2026-10-06.v1',
                    'source': 'https://developers.openai.com/api/docs/models/gpt-5.6-luna', 'verified_on': '2026-10-06',
                    'counter': None}
# #1179: the deleted lifecycle backend branch, CURRENT_BACKEND_POLICIES and the LiteLLM gpt-6-luna effort literal.
# #1292: one planner group (view budget, reply bound, one completion cap per stage).
PLANNER = {'reply_limit_bytes': 32768, 'completion_caps': {'research': 8192, 'structure': 32768}}
GPT_VALUES = dict(framing_tokens=128, planner={**PLANNER, 'view_token_budget': 36000, 'view_tokens_per_byte': Decimal('0.26')},
                  writer_timeout_seconds=180, backend_policy='report-llm-backend.openai.v1', service_tier='default',
                  stage_efforts={'planner': 'medium', 'writer': 'medium'},
                  allowed_efforts=('none', 'low', 'medium', 'high', 'xhigh', 'max'),
                  litellm_forwarded_efforts=('low', 'medium'))
HAIKU_VALUES = dict(framing_tokens=4864, planner={**PLANNER, 'view_token_budget': 48000, 'view_tokens_per_byte': Decimal('0.50')},
                    writer_timeout_seconds=900, writer_completion_cap=128000,
                    stage_efforts={'planner': 'medium', 'writer': 'medium'},
                    allowed_efforts=('low', 'medium', 'high', 'max'),
                    backend_policy='report-llm-backend.anthropic.v1', service_tier='standard', prompt_cache_ttl='5m')


def test_current_profiles_are_pinned():
    from stock_mates.llm import model_profiles
    raw = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))
    assert raw['schema'] == 'stock-mates-model-profiles.v2'
    assert {p['id']: sha256(canonical_json_bytes_v1(p)).hexdigest() for p in raw['profiles']} == PINNED


def test_profile_values_equal_the_constants_they_replace():
    from decimal import Decimal
    from stock_mates.llm.model_profiles import profile
    dump = lambda model: profile(model).model_dump(exclude_none=True, exclude={'id'})  # noqa: E731
    # #1227: GPT's pool group (272,000 step, 0.26 ceiling, 20,000 overhead; docs/development/evaluation.md) and its
    # unchanged 32,768 writer cap.
    assert dump('gpt-6-luna') == {**GPT_VALUES, 'price_step_input_tokens': 272000, 'pool_token_budget': 246000,
                                  'tokens_per_byte_ceiling': Decimal('0.26'), 'answer_tokens_per_byte_ceiling': Decimal('0.26'),
                                  'request_overhead_tokens': 20000,
                                  'writer_completion_cap': 32768, 'capacity': GPT_CAPACITY,
                                  'report_metadata': GPT_METADATA, 'tariff': GPT_TARIFF,
                                  'report_call_cost_ceiling_micro_usd': GPT_CEILING}
    assert dump('claude-haiku-5-5') == {
        **HAIKU_VALUES, 'price_step_input_tokens': 100000, 'pool_token_budget': 74000,
        'tokens_per_byte_ceiling': Decimal('0.36'), 'answer_tokens_per_byte_ceiling': Decimal('0.37'),
        'request_overhead_tokens': 24000, 'capacity': HAIKU_CAPACITY,
        'report_metadata': HAIKU_METADATA, 'tariff': HAIKU_TARIFF,
        'report_call_cost_ceiling_micro_usd': HAIKU_CEILING}
    # gpt-5.6-luna is a capacity-only route (frozen evaluations), not a report model.
    assert dump('gpt-5.6-luna') == {'capacity': {k: v for k, v in LUNA_56_CAPACITY.items() if v is not None}}
    assert profile('unknown-model') is None


def test_report_metadata_is_recorded_exactly_as_before():
    from stock_mates.research import report_pool_direct_writer as writer
    record = writer.configuration_record(_haiku())
    assert record['model_metadata']['writer'] == record['model_metadata']['planner'] == HAIKU_METADATA
    gpt = writer.configuration_record(pool_configuration())['model_metadata']
    assert gpt['writer'] == gpt['planner'] == GPT_METADATA
    # The stored record is a plain copy: the price strings stay strings and changing it changes nothing.
    gpt['writer']['tiers'].append('x')
    assert writer.model_metadata('gpt-6-luna') == GPT_METADATA


def test_pricing_comes_from_the_profile(monkeypatch):
    from stock_mates.llm.model_profiles import profile_for_policy
    from stock_mates.research import report_planner_led_receipt as receipts
    policies = {'report-llm-backend.openai.v1': ('gpt-6-luna', GPT_TARIFF),
                'report-llm-backend.anthropic.v1': ('claude-haiku-5-5', HAIKU_TARIFF)}
    assert not hasattr(receipts, 'BACKEND_POLICIES') and not hasattr(receipts, 'CURRENT_BACKEND_POLICIES')
    for name, (model, tariff) in policies.items():
        assert profile_for_policy(name).id == model
        assert receipts.policy_tariff(name) == tariff
    assert receipts.call_cost(100000, 1000, 'report-llm-backend.anthropic.v1') == (100000 * 125000 + 1000 * 500000 + 999999) // 1000000
    _with(monkeypatch, 'claude-haiku-5-5', tariff={'tiers': [
        {'max_prompt_tokens': None, 'input_micro_usd_per_million': 1000000, 'output_micro_usd_per_million': 0}]})
    assert receipts.call_cost(100000, 1000, 'report-llm-backend.anthropic.v1') == 100000
    with pytest.raises(ValueError, match='^report_backend_policy_unknown$'):
        receipts.call_cost(1, 1, None)


def test_capacity_and_byte_bound_come_from_the_profile(monkeypatch):
    from dataclasses import asdict
    from stock_mates.llm.capacity import CapacityUnavailable, resolve_capacity
    from stock_mates.llm.model_profiles import profile
    for provider, model, row in (('openai', 'gpt-6-luna', GPT_CAPACITY), ('anthropic', 'claude-haiku-5-5', HAIKU_CAPACITY),
                                 ('openai', 'gpt-5.6-luna', LUNA_56_CAPACITY)):
        expected = {k: v for k, v in row.items() if k not in {'counter'}}
        assert asdict(resolve_capacity(provider, model)) == {**expected, 'model': model}
        assert profile(model).capacity.counter == row['counter']
    # A route whose provider differs from the profile's is not that profile's capacity.
    with pytest.raises(CapacityUnavailable):
        resolve_capacity('anthropic', 'gpt-6-luna')
    from stock_mates.llm.model_profiles import ProfileCapacity
    _with(monkeypatch, 'gpt-6-luna', capacity=ProfileCapacity(**{**GPT_CAPACITY, 'max_input': 900000, 'counter': None,
                                                'metadata_identity': 'openai-model-capacity.gpt-6-luna.test.v1'}))
    assert resolve_capacity('openai', 'gpt-6-luna').max_input == 900000
    assert profile('gpt-6-luna').capacity.counter is None


def test_haiku_profile_budget_is_in_haiku_tokens_under_the_price_step():
    from stock_mates.llm.model_profiles import profile
    haiku = profile('claude-haiku-5-5')
    assert (haiku.pool_token_budget, haiku.price_step_input_tokens) == (74000, 100000)
    assert (haiku.writer_completion_cap, haiku.writer_timeout_seconds) == (128000, 900)
    assert haiku.pool_byte_budget == 205555  # floor(74,000 / 0.36 tokens per writer-visible byte, #1219)
    assert haiku.pool_token_budget + haiku.request_overhead_tokens < haiku.price_step_input_tokens


def test_the_answer_ceiling_moves_only_the_answer_limit_and_covers_the_measured_maximum():
    from decimal import Decimal
    from stock_mates.llm.model_profiles import ModelProfile, profile
    from stock_mates.research.report_pool_direct_writer import answer_byte_limit
    haiku = profile('claude-haiku-5-5')
    # Report requests: the pool and planner view stay at the 0.36 ceiling, whatever the answer ceiling is.
    assert (haiku.pool_byte_budget, haiku.planner_view_bytes) == (205555, haiku.planner_view_bytes)
    raised = ModelProfile.model_validate({**_haiku_entry(), 'answer_tokens_per_byte_ceiling': '0.50'})
    assert (raised.pool_byte_budget, raised.planner_view_bytes) == (haiku.pool_byte_budget, haiku.planner_view_bytes)
    # #1260: 192 Haiku answer requests reached 0.3681 tokens per byte at up to 254,637 bytes; all stay admitted.
    assert haiku.answer_tokens_per_byte_ceiling >= Decimal('0.3681')
    assert answer_byte_limit('claude-haiku-5-5') == 257124 >= 254637


def _haiku_entry(**update):
    from stock_mates.llm.model_profiles import profile
    return {**profile('claude-haiku-5-5').model_dump(mode='json', exclude_none=True), **update}


def test_a_profile_over_its_price_step_is_refused():
    from pydantic import ValidationError
    from stock_mates.llm.model_profiles import ModelProfile
    entry = _haiku_entry(pool_token_budget=76000, tokens_per_byte_ceiling='0.40')
    with pytest.raises(ValidationError, match='model_profile_over_price_step'):
        ModelProfile.model_validate(entry)
    assert ModelProfile.model_validate({**entry, 'pool_token_budget': 74000}).pool_byte_budget == 185000


def test_a_profile_writer_cap_needs_its_timeout():
    from pydantic import ValidationError
    from stock_mates.llm.model_profiles import ModelProfile
    entry = _haiku_entry()
    assert ModelProfile.model_validate(entry)
    with pytest.raises(ValidationError, match='model_profile_writer_parameters_invalid'):
        ModelProfile.model_validate({k: v for k, v in entry.items() if k != 'writer_timeout_seconds'})
    # #1227: a report model without a cap refuses; it never falls back to a fixed v1 cap.
    with pytest.raises(ValidationError, match='model_profile_pool_invalid'):
        ModelProfile.model_validate({k: v for k, v in entry.items() if k != 'writer_completion_cap'})


def test_pricing_and_capacity_validators_refuse_inconsistent_data():
    from pydantic import ValidationError
    from stock_mates.llm.model_profiles import ModelProfile, profile
    haiku = profile('claude-haiku-5-5').model_dump(mode='json', exclude_none=True)
    assert ModelProfile.model_validate(haiku)
    bad = [
        ({'report_metadata': {**HAIKU_METADATA, 'context_tokens': 999999}}, 'model_profile_capacity_invalid'),
        ({'report_metadata': {**HAIKU_METADATA, 'max_output_tokens': 64000}}, 'model_profile_capacity_invalid'),
        ({'report_metadata': {**HAIKU_METADATA, 'long_input_threshold': 90000}}, 'model_profile_price_step_invalid'),
        ({'tariff': {'tiers': [{**HAIKU_TARIFF['tiers'][0], 'max_prompt_tokens': 90000}, HAIKU_TARIFF['tiers'][1]]}},
         'model_profile_price_step_invalid'),
        ({'capacity': {**HAIKU_CAPACITY, 'counter': 'tiktoken'}}, 'counter'),
    ]
    for change, code in bad:
        with pytest.raises(ValidationError, match=code):
            ModelProfile.model_validate({**haiku, **change})
    # GPT's tiers (#1227 T1) and its declared step both sit at its 272,000 long-input threshold.
    gpt = profile('gpt-6-luna').model_dump(mode='json', exclude_none=True)
    assert ModelProfile.model_validate(gpt)
    with pytest.raises(ValidationError, match='model_profile_price_step_invalid'):
        ModelProfile.model_validate({**gpt, 'price_step_input_tokens': 271999})


def test_adding_a_model_budget_is_a_data_change(monkeypatch):
    from decimal import Decimal
    from stock_mates.research import report_pool_direct_writer as writer
    _with(monkeypatch, 'gpt-6-luna', pool_token_budget=100000, tokens_per_byte_ceiling=Decimal('0.5'))
    assert writer.capacity_policy_for(pool_configuration()) == writer.ADAPTIVE_CAPACITY_POLICY
    _, capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,
                                                **_options(60, pool_configuration()))
    assert (capacity['pool_byte_limit'], capacity['model_profile']) == (200000, 'gpt-6-luna')


def test_v3_writer_parameters_follow_the_profile_not_the_provider(monkeypatch):
    # #1179: v3 is the writer cap a profile declares, on any provider. #1227: GPT declares 32,768, its former v1 cap.
    from stock_mates.research import report_pool_direct_writer as writer
    record = writer.configuration_record(pool_configuration(parameter_policy=writer.PARAMETERS_V3,
                                                            max_completion_tokens=32768))
    assert record['configuration']['max_completion_tokens'] == 32768
    _with(monkeypatch, 'gpt-6-luna', writer_completion_cap=65536, writer_timeout_seconds=300)
    gpt = pool_configuration(**writer.writer_parameters('gpt-6-luna'))
    assert gpt.max_completion_tokens == 65536
    assert writer.configuration_record(gpt)['configuration']['max_completion_tokens'] == 65536


def test_writer_parameters_v2_are_deleted():
    from stock_mates.research import report_pool_direct_writer as writer
    assert not hasattr(writer, 'PARAMETERS_V2') and not hasattr(writer, 'HAIKU_PARAMETERS_V2')
    assert not hasattr(writer, 'PARAMETERS') and not hasattr(writer, 'WRITER_CAPS')  # #1227 deleted v1
    v2 = pool_configuration(planner=HAIKU, writer=HAIKU, parameter_policy='report-pool-direct-writer-parameters.v2',
                                        max_completion_tokens=65536)
    with pytest.raises(ValueError, match='^report_writer_parameters_invalid$'):
        writer.configuration_record(v2)


@pytest.mark.parametrize('model,paragraphs,expected', [
    # Capacity v3 (#1224) reserves no growth over the eligible inventory, so GPT's request-room limit no longer falls as
    # the inventory grows (v2: 213,005 at 190 and 425,425 at 60 paragraphs). Its untrimmed 60-paragraph forecast is
    # the whole inventory plus the fixed extras, unchanged. Haiku's 205,555-byte budget binds; its forecast is that
    # budget plus framing and extras (v2 added the growth reserve: 771,220 and 558,800).
    # #1290: up to ten topic and twenty-six need ranks per worst-case row (was eight and fifteen): 585,347 at 60.
    # #1292: the research context reserve (2 x 12,288, was 2 x 8,192 for the brief) and the structure request's
    # prompt, schema and one reserved repair; GPT's request-bound pool falls from 521,883, Haiku's budget still binds.
    # #1314: "six" for "four" in the structure prompt (twice) shortens the reserved structure request: GPT +2 bytes.
    # #1318: two more coverage areas in the structure prompt and map schema lengthen the reserved structure request:
    # GPT -2,132 bytes; Haiku's budget still binds.
    # #1349: the base is the section request itself (its schema and suffix counted once, exactly, instead of the
    # pre-section request plus twice the section schema and suffix): the fixed extras fall 4,551 bytes. GPT's
    # request-room pool rises by that much (480,468 -> 485,019, about +1,200 tokens under its 272K step); Haiku's
    # 205,555-byte budget still binds, so no Haiku request grows and only its forecast falls.
    # #1322: the shared repair line names the limit each check broke and grows 102 bytes, reserved twice in the
    # structure request: GPT's request-room pool falls 204 bytes; Haiku's budget still binds.
    # #1397: the numeric v9 writer prompt is 874 bytes shorter (reserved twice less nothing: the prompt is the base);
    # GPT's request-room pool rises 874 bytes, Haiku's budget still binds (pool unchanged).
    # #1398: +196 bytes (the figure-line sentence less the claim schema's count): GPT's pool falls as much; Haiku's
    # budget still binds (pool unchanged).
    # #1432: +160 bytes (the writer suffix's exact-section sentence): GPT's pool falls as much; Haiku's budget binds.
    # #1432 numeric v10: +1 byte (its policy label): GPT's pool falls as much; Haiku's budget still binds.
    # #1465 8+6: fourteen topic ranks per worst-case row (was ten): GPT's untrimmed 60-paragraph forecast +12,960
    # bytes; both pool limits are unchanged (GPT's request room and Haiku's budget bind).
    ('gpt-6-luna', 190, (745474, 485332)), ('gpt-6-luna', 60, (607663, 485332)),
    ('claude-haiku-5-5', 190, (465705, 205555)), ('claude-haiku-5-5', 60, (465705, 205555))])
def test_capacity_forecast_is_pinned_for_every_profile(model, paragraphs, expected):
    from stock_mates.research import report_pool_direct_writer as writer
    stage = {**GPT_STAGE, 'model': model, 'service_tier': 'standard' if model == 'claude-haiku-5-5' else 'default'}
    configuration = pool_configuration(planner=stage, writer=stage)
    forecast, capacity = writer.pool_capacity_forecast(capacity_policy=writer.capacity_policy_for(configuration),
                                                       **_options(paragraphs, configuration))
    assert (forecast, capacity) == (expected[0], {'capacity_policy': 'report-adaptive-capacity.v3',
                                                  'pool_byte_limit': expected[1], 'guidance_headroom_bytes': 4096,
                                                  'model_profile': model})


@pytest.mark.parametrize('configuration', [pool_configuration, _haiku])
def test_every_model_runs_only_under_capacity_v2(configuration):
    from stock_mates.research import report_pool_direct_writer as writer
    configuration = configuration()
    assert writer.capacity_policy_for(configuration) == writer.ADAPTIVE_CAPACITY_POLICY
    # Capacity v1 is retired (#1227): no model runs under it.
    with pytest.raises(ValueError, match='^report_capacity_invalid$'):
        writer.pool_capacity_forecast(capacity_policy='report-adaptive-capacity.v1', **_options(60, configuration))


def test_capacity_policy_and_profile_must_agree():
    from stock_mates.research import report_pool_direct_writer as writer
    haiku, gpt = _haiku(), pool_configuration()
    for label in ('claude-haiku-5-5.v3', 'gpt-6-luna'):
        with pytest.raises(ValueError, match='report_capacity_invalid'):
            writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, model_profile=label,
                                          **_options(60, haiku))
    base = dict(planner_request_bytes=1, writer_request_bytes=1, receipt_bytes=1, configuration=haiku,
                source_closure_bytes=1, largest_source_object_bytes=1, section_plan_request_bytes=1,
                guidance_headroom_bytes=4096)
    admitted = writer.pool_preflight(**base, capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, pool_byte_limit=205555,
                                     model_profile='claude-haiku-5-5')
    assert (admitted['policy'], admitted['model_profile']) == ('report-adaptive-capacity.v3', 'claude-haiku-5-5')
    assert admitted['writer_reservation_tokens'] == 786432 + 4864 + 128000 == 919296
    # A v3 configuration is only ever admitted with its profile (#1227: GPT's too).
    with pytest.raises(ValueError, match='report_writer_parameters_invalid'):
        writer.pool_preflight(**base, capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, pool_byte_limit=1000)
    gpt_admitted = writer.pool_preflight(**{**base, 'configuration': gpt}, capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,
                                         pool_byte_limit=1000, model_profile='gpt-6-luna')
    assert gpt_admitted['model_profile'] == 'gpt-6-luna'
    assert gpt_admitted['writer_reservation_tokens'] == 786432 + 128 + 32768
    for bad in (dict(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, pool_byte_limit=205556, model_profile='claude-haiku-5-5'),
                dict(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, pool_byte_limit=1000, model_profile='claude-haiku-5-5.v3'),
                dict(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, pool_byte_limit=1000, model_profile=None),
                dict(capacity_policy='report-adaptive-capacity.v1', pool_byte_limit=1000, model_profile='claude-haiku-5-5')):
        with pytest.raises(ValueError, match='report_capacity_invalid|report_writer_parameters_invalid'):
            writer.pool_preflight(**base, **bad)
    with pytest.raises(ValueError, match='report_capacity_invalid'):
        writer.pool_preflight(**{**base, 'configuration': gpt}, capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,
                              pool_byte_limit=1000, model_profile='claude-haiku-5-5')


def _resealed(receipt, change):
    from stock_mates.research.report_planner_led_receipt import seal_record
    record = deepcopy(receipt.record)
    change(record)
    return receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})


def test_haiku_receipt_records_the_profile_and_replays(tmp_path):
    from stock_mates.research import report_planner_led_receipt as receipts
    from tests.test_report_planner_led_runtime import HaikuClient, run_v2
    receipt, _, _ = run_v2(tmp_path, HaikuClient(), configuration=_haiku())
    capacity = receipt.record['capacity']
    assert (capacity['policy'], capacity['model_profile']) == ('report-adaptive-capacity.v3', 'claude-haiku-5-5')
    assert receipt.record['planner_events'][0]['capacity_admission'] == capacity
    assert 0 < capacity['pool_byte_limit'] <= 205555
    receipts.verify_planner_receipt(receipt)

    def capacity_change(field, value):
        def change(record):
            if value is None:
                del record['capacity'][field]
            else:
                record['capacity'][field] = value
            record['planner_events'][0]['capacity_admission'] = deepcopy(record['capacity'])
        return change
    with pytest.raises(ValueError, match='planner_receipt_retired'):
        receipts.verify_planner_receipt(_resealed(receipt, capacity_change('policy', 'report-adaptive-capacity.v1')))


@pytest.mark.parametrize('change', [
    # Shapes only older code wrote (#1178 keeps no compatibility for them): named retired, never replayed.
    lambda r: r.pop('llm_backend_policy'),
    lambda r: r['capacity'].update(model_profile='claude-haiku-5-5.v3'),
    lambda r: r['capacity'].pop('model_profile'),
    lambda r: r['writer_stage']['configuration'].update(parameter_policy='report-pool-direct-writer-parameters.v2',
                                                        max_completion_tokens=65536)])
def test_receipts_from_older_versions_are_retired(tmp_path, change):
    from stock_mates.research import report_planner_led_receipt as receipts
    from tests.test_report_planner_led_runtime import HaikuClient, run_v2
    receipt, _, _ = run_v2(tmp_path, HaikuClient(), configuration=_haiku())
    with pytest.raises(receipts.RetiredReceiptError, match='^planner_receipt_retired$'):
        receipts.verify_planner_receipt(_resealed(receipt, change))


def test_a_fresh_gpt_receipt_replays_and_an_unnamed_backend_is_retired(tmp_path):
    from stock_mates.research import report_planner_led_receipt as receipts
    from tests.test_report_planner_led_runtime import run_v2
    receipt, _, _ = run_v2(tmp_path)
    record = receipt.record
    assert record['llm_backend_policy'] == 'report-llm-backend.openai.v1' and record['tariff'] == GPT_TARIFF
    assert record['writer_stage']['configuration']['parameter_policy'] == 'report-pool-direct-writer-parameters.v3'
    assert (record['capacity']['policy'], record['capacity']['model_profile']) == ('report-adaptive-capacity.v3',
                                                                                 'gpt-6-luna')
    receipts.verify_planner_receipt(receipt)
    with pytest.raises(receipts.RetiredReceiptError, match='^planner_receipt_retired$'):
        receipts.verify_planner_receipt(_resealed(receipt, lambda r: r.pop('llm_backend_policy')))


@pytest.mark.parametrize('document', [
    {'schema': 'stock-mates-model-profiles.v1', 'profiles': []},
    {'schema': 'stock-mates-model-profiles.v2', 'profiles': [], 'extra': 1},
    'duplicate', 'versioned'])
def test_an_invalid_profile_file_fails_closed(tmp_path, monkeypatch, document):
    from stock_mates.llm import model_profiles
    entry = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))['profiles'][0]
    if document == 'duplicate':
        document = {'schema': model_profiles.SCHEMA, 'profiles': [entry, entry]}
    elif document == 'versioned':
        document = {'schema': model_profiles.SCHEMA, 'profiles': [{**entry, 'version': 2}]}
    path = tmp_path / 'model_profiles.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    monkeypatch.setattr(model_profiles, 'PATH', path)
    model_profiles._load.cache_clear()
    try:
        with pytest.raises(ValueError, match='model_profiles_invalid'):
            model_profiles.profile('claude-haiku-5-5')
    finally:
        model_profiles._load.cache_clear()


def test_framing_planner_limit_and_timeouts_read_the_profile():
    from types import SimpleNamespace
    from stock_mates.config import Settings
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.workbench import lifecycle
    assert [writer.framing_tokens(m) for m in ('gpt-6-luna', 'claude-haiku-5-5')] == [128, 4864]
    # #1292, #1299: the largest admitted structure call (the writer request limit at the structure cap) prices within
    # the per-call ceiling, so its recorded reservation does too.
    from stock_mates.llm import model_profiles
    for model, policy, total in (('gpt-6-luna', 'report-llm-backend.openai.v1', 786432 + 128),
                                 ('claude-haiku-5-5', 'report-llm-backend.anthropic.v1', 786432 + 4864)):
        assert receipts.call_cost(total, 32768, policy) <= model_profiles.profile(model).report_call_cost_ceiling_micro_usd
    assert [lifecycle._writer_timeout(m) for m in ('gpt-6-luna', 'claude-haiku-5-5')] == [180.0, 900.0]
    stages = lifecycle._chat_backend_stages(Settings(_env_file=None, **models('anthropic/claude-haiku-5-5')))
    assert stages == {s: {'model': 'claude-haiku-5-5', 'effort': 'medium', 'service_tier': 'standard'}
                      for s in ('planner', 'writer')}
    for model in ('gpt-6-luna', 'claude-haiku-5-5'):
        assert _planner_output_refused(model, 32769) and not _planner_output_refused(model, 32768)
    with pytest.raises(ValueError, match='^report_model_metadata_unavailable$'):
        writer.framing_tokens('gpt-5.6-luna')  # a capacity-only profile is not a report model


def test_a_missing_moved_value_refuses_instead_of_falling_back(monkeypatch):
    from types import SimpleNamespace
    from stock_mates.config import Settings
    from stock_mates.llm.anthropic_messages import wire_body
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.workbench import lifecycle
    from tests.test_llm_anthropic_messages import MESSAGES, controls
    from stock_mates.llm import model_profiles
    policy = 'report-llm-backend.anthropic.v1'
    calls = {
        'framing_tokens': (lambda: writer.framing_tokens('claude-haiku-5-5'), 'model_profile_value_missing'),
        'planner': (lambda: _planner_limit_probe('claude-haiku-5-5'), 'model_profile_value_missing'),
        'writer_timeout_seconds': (lambda: lifecycle._writer_timeout('claude-haiku-5-5'), 'model_profile_value_missing'),
        # The silent fallback of #1177 2a: a cap-less profile ran under parameters v1 and 32,768.
        'writer_completion_cap': (lambda: writer.writer_parameters('claude-haiku-5-5'), 'report_writer_parameters_invalid'),
        'stage_efforts': (lambda: lifecycle._chat_backend_stages(Settings(_env_file=None, **models('anthropic/claude-haiku-5-5'))),
                          'model_profile_value_missing'),
        'allowed_efforts': (lambda: wire_body('claude-haiku-5-5', MESSAGES, controls()), 'anthropic_effort_unsupported'),
        'report_metadata': (lambda: writer.model_metadata('claude-haiku-5-5'), 'report_model_metadata_unavailable'),
        'tariff': (lambda: receipts.call_cost(1, 1, policy), 'model_profile_value_missing'),
        'report_call_cost_ceiling_micro_usd': (lambda: model_profiles.profile_value('claude-haiku-5-5', 'request_limit_bytes'),
                                               'model_profile_value_missing'),
    }
    for field, (call, code) in calls.items():
        call()  # the profile serves it
        with monkeypatch.context() as patch:
            _without(patch, field)
            with pytest.raises(ValueError, match=f'^{code}$'):
                call()
    with pytest.raises(ValueError, match='^report_writer_parameters_invalid$'):
        writer.writer_parameters('unprofiled-model')  # no profile cap, no v3
    with pytest.raises(ValueError, match='^report_model_metadata_unavailable$'):
        writer.framing_tokens('unprofiled-model')


def test_profile_validators_refuse_partial_and_inconsistent_data():
    from pydantic import ValidationError
    from stock_mates.llm.model_profiles import ModelProfile
    pool = {'price_step_input_tokens': 100000, 'pool_token_budget': 74000, 'tokens_per_byte_ceiling': '0.40',
            'request_overhead_tokens': 24000}
    base = {'id': 'm'}
    assert ModelProfile.model_validate(base).pool_token_budget is None  # a non-report profile carries none
    for field in pool:
        with pytest.raises(ValidationError, match='model_profile_pool_invalid'):
            ModelProfile.model_validate({**base, **{k: v for k, v in pool.items() if k != field}})
    efforts = {'stage_efforts': {'planner': 'low', 'writer': 'high'}, 'allowed_efforts': ['low', 'high']}
    assert ModelProfile.model_validate({**base, **efforts})
    for bad in ({'stage_efforts': efforts['stage_efforts']}, {'allowed_efforts': ['low']},
                {**efforts, 'allowed_efforts': ['low']}, {**efforts, 'stage_efforts': {'planner': 'low'}}):
        with pytest.raises(ValidationError, match='model_profile_efforts_invalid'):
            ModelProfile.model_validate({**base, **bad})
    from stock_mates.llm import model_profiles
    haiku = next(p for p in json.loads(model_profiles.PATH.read_text())['profiles'] if p['id'] == 'claude-haiku-5-5')
    caps = {'research': 8192, 'structure': haiku['writer_completion_cap']}
    assert ModelProfile.model_validate({**haiku, 'planner': {**haiku['planner'], 'completion_caps': caps}})
    with pytest.raises(ValidationError, match='model_profile_planner_invalid'):
        ModelProfile.model_validate({**haiku, 'planner': {**haiku['planner'],
                                                          'completion_caps': {**caps, 'structure': caps['structure'] + 1}}})


def test_a_second_model_is_added_purely_as_data(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from stock_mates.llm import model_profiles
    from stock_mates.llm.anthropic_messages import wire_body
    from stock_mates.llm.capacity import resolve_capacity
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.workbench import lifecycle
    from tests.test_llm_anthropic_messages import MESSAGES, controls
    raw = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))
    raw['profiles'].append({'id': 'second-model', 'framing_tokens': 77,
        'planner': {'view_token_budget': 30000, 'view_tokens_per_byte': '0.36', 'reply_limit_bytes': 4096,
                    'completion_caps': {'research': 8192, 'structure': 20000}},
        'writer_timeout_seconds': 250,
        'writer_completion_cap': 50000, 'stage_efforts': {'planner': 'low', 'writer': 'high'},
        'allowed_efforts': ['low', 'high'],
        'capacity': {**HAIKU_CAPACITY, 'total_context': 500000, 'max_output': 64000, 'max_input': 436000,
                     'metadata_identity': 'anthropic-model-capacity.second-model.test.v1'},
        'report_metadata': {**HAIKU_METADATA, 'context_tokens': 500000, 'max_output_tokens': 64000},
        'tariff': HAIKU_TARIFF, 'report_call_cost_ceiling_micro_usd': 300000,
        'price_step_input_tokens': 100000, 'pool_token_budget': 60000, 'tokens_per_byte_ceiling': '0.40',
        'answer_tokens_per_byte_ceiling': '0.40', 'request_overhead_tokens': 20000,
        'backend_policy': 'report-llm-backend.second.v1', 'service_tier': 'standard'})
    path = tmp_path / 'model_profiles.json'
    path.write_text(json.dumps(raw), encoding='utf-8')
    monkeypatch.setattr(model_profiles, 'PATH', path)
    model_profiles._load.cache_clear()
    try:
        assert writer.framing_tokens('second-model') == 77
        # #1227: its request limit follows from its own ceiling: (L + 77) x 0.625 + 50,000 x 2.5 <= 300,000.
        assert model_profiles.profile('second-model').request_limit_bytes == 279923
        assert receipts.call_cost(279923 + 77, 20000, 'report-llm-backend.second.v1') <= 300000
        assert writer.writer_parameters('second-model') == {
            'parameter_policy': writer.PARAMETERS_V3, 'max_completion_tokens': 50000, 'request_bound_bytes': 279923}
        assert lifecycle._writer_timeout('second-model') == 250.0
        assert _planner_output_refused('second-model', 4097) and not _planner_output_refused('second-model', 4096)
        wire_body('second-model', MESSAGES, controls(reasoning_effort='high'))
        for effort in ('medium', 'max'):
            with pytest.raises(ValueError, match='^anthropic_effort_unsupported$'):
                wire_body('second-model', MESSAGES, controls(reasoning_effort=effort))
        assert writer.capacity_policy_for(pool_configuration(writer={**GPT_STAGE, 'model': 'second-model'})) == \
            writer.ADAPTIVE_CAPACITY_POLICY  # the one capacity path (#1227)
        assert writer.model_metadata('second-model')['context_tokens'] == 500000
        assert receipts.call_cost(1000000, 1000000, 'report-llm-backend.second.v1') == 3125000
        # Its tariff's long tier: a call of 262,144 + 77 in and 8,192 out, past the model's price step.
        assert receipts.call_cost(262144 + 77, 8192, 'report-llm-backend.second.v1') == 184369
        assert resolve_capacity('anthropic', 'second-model').max_input == 436000
        assert model_profiles.profile('second-model').capacity.counter == 'utf8-byte-upper-bound.v1'
    finally:
        model_profiles._load.cache_clear()
