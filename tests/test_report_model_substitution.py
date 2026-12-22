"""#1229: a new model is a data change, proved with no paid calls.

A synthetic profile (test data, never in model_profiles.json) on a fake provider (a test-only CHAT_PROVIDERS entry)
runs the whole offline report chain, and every report profile in the shipped file passes the same admission check and
rehearsal. No test here edits src/."""
from copy import deepcopy
import json

import pytest

from stock_mates.config import Settings
from stock_mates.llm import model_profiles
from stock_mates.llm.chat_providers import CHAT_PROVIDERS, ChatProvider
from tests.model_selection import models
from tests.test_report_model_profile import _options
from tests.test_report_planner_led_runtime import HaikuClient, run_v2

FAKE = 'fakeprov'
SYNTHETIC = 'synthetic-chat-1'
# Written from scratch, not copied from a shipped profile: the numbers are the test's own.
SYNTHETIC_PROFILE = {
    'id': SYNTHETIC, 'price_step_input_tokens': 150000, 'pool_token_budget': 80000,
    'tokens_per_byte_ceiling': '0.40', 'answer_tokens_per_byte_ceiling': '0.40', 'request_overhead_tokens': 20000,
    'writer_completion_cap': 40000, 'writer_timeout_seconds': 300, 'framing_tokens': 100,
    'planner': {'view_token_budget': 30000, 'view_tokens_per_byte': '0.36', 'reply_limit_bytes': 8192,
                'completion_caps': {'research': 8192, 'structure': 20000}},
    'stage_efforts': {'planner': 'low', 'writer': 'high'}, 'allowed_efforts': ['low', 'high', 'max'],
    'capacity': {'provider': FAKE, 'total_context': 600000, 'max_output': 64000, 'max_input': 536000,
                 'metadata_identity': 'fake-model-capacity.synthetic-chat-1.test.v1',
                 'source': 'https://example.invalid/synthetic-chat-1', 'verified_on': '2026-11-14',
                 'counter': 'utf8-byte-upper-bound.v1'},
    'report_metadata': {'context_tokens': 600000, 'max_output_tokens': 64000, 'long_input_threshold': 150000,
                        'input_usd_per_million': '0.15', 'cache_write_usd_per_million': '0.20',
                        'cache_read_usd_per_million': '0.02',
                        'output_usd_per_million': '1.00', 'long_input_multiplier': '2',
                        'long_output_multiplier': '2', 'source': 'https://example.invalid/synthetic-chat-1',
                        'observed_date': '2026-11-14', 'tiers': ['tier-a']},
    'tariff': {'tiers': [
        {'max_prompt_tokens': 150000, 'input_micro_usd_per_million': 200000, 'output_micro_usd_per_million': 1000000,
         'uncached_input_micro_usd_per_million': 150000, 'cache_read_micro_usd_per_million': 20000},
        {'max_prompt_tokens': None, 'input_micro_usd_per_million': 400000, 'output_micro_usd_per_million': 2000000,
         'uncached_input_micro_usd_per_million': 300000, 'cache_read_micro_usd_per_million': 40000}]},
    'report_call_cost_ceiling_micro_usd': 400000,
    'backend_policy': 'report-llm-backend.synthetic.v1', 'service_tier': 'tier-a'}
# The shipped report profiles, read from the file at collection time: a report model added later is admitted too.
SHIPPED = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))['profiles']
REPORT_IDS = [p['id'] for p in SHIPPED if p.get('framing_tokens') is not None]
# The shipped profiles that are not report models. A new one is a deliberate edit of this set; a report model added
# without its pool group and writer cap lands here or fails to load, and either fails the admission test.
NON_REPORT_IDS = {'gpt-5.6-luna'}


def _install(tmp_path, monkeypatch, entries):
    """The shipped profile file plus `entries`, and a fake provider entry; both are undone after the test."""
    raw = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))
    raw['profiles'].extend(deepcopy(entries))
    path = tmp_path / 'model_profiles.json'
    path.write_text(json.dumps(raw), encoding='utf-8')
    monkeypatch.setattr(model_profiles, 'PATH', path)
    monkeypatch.setitem(CHAT_PROVIDERS, FAKE, ChatProvider(f'{FAKE}_api_key', None, ('fake.invalid', '/chat')))
    model_profiles._load.cache_clear()


@pytest.fixture
def profiles_reset():
    yield
    model_profiles._load.cache_clear()


def _client(item):
    provider = item.capacity.provider
    return type('RehearsalClient', (HaikuClient,), dict(
        provider=provider, model=item.id, route=f'{provider}/{item.id}', returned_model=item.id,
        returned_service_tier=item.service_tier))()


def _admit_and_rehearse(tmp_path, model):
    """The zero-spend admission check and the offline rehearsal every report profile passes; returns the receipt record."""
    from stock_mates.llm.chat_providers import report_provider
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led_receipt import reopen_planner_receipt, verify_planner_receipt
    from stock_mates.research.report_planner_led_runtime import validate_planner_clients
    from stock_mates.workbench import lifecycle
    item = model_profiles.profile(model)
    provider = report_provider(model)[0]
    assert item.capacity.provider == provider
    # Admission: the profile alone yields a valid configuration, derived limits and reservations within its ceiling.
    settings = Settings(_env_file=None, **models(f'{provider}/{model}'))
    configuration = writer.PoolDirectConfiguration.model_validate(lifecycle._report_stages(settings))
    for stage in (configuration.planner, configuration.writer):  # efforts may differ per stage; model and tier do not
        assert (stage.model, stage.service_tier) == (model, item.service_tier)
    assert writer.configuration_record(configuration)
    limit = item.request_limit_bytes
    assert limit > 0
    assert writer.writer_parameters(model) == {'parameter_policy': writer.PARAMETERS_V3,
                                               'max_completion_tokens': item.writer_completion_cap,
                                               'request_bound_bytes': limit}
    ceiling = item.report_call_cost_ceiling_micro_usd
    # #1299: the largest call each stage may admit, as its reservation records it, prices within the ceiling.
    for size, out in ((model_profiles.OTHER_STAGE_INPUT_BYTES, model_profiles.PLANNER_STAGE_OUTPUT_TOKENS),
                      (limit, item.planner.completion_caps['structure']), (limit, item.writer_completion_cap)):
        bound = {'input_token_reservation': size + item.framing_tokens, 'output_token_reservation': out}
        assert 0 < receipts.stage_reservation(bound, item.backend_policy) <= ceiling
    forecast, capacity = writer.pool_capacity_forecast(
        capacity_policy=writer.capacity_policy_for(configuration), **_options(5, configuration))
    assert forecast > 0 and capacity['capacity_policy'] == writer.ADAPTIVE_CAPACITY_POLICY
    assert capacity['model_profile'] == model
    client = _client(item)
    validate_planner_clients(configuration, client, client)
    # Rehearsal: admission -> pool -> section plan -> writer -> receipt -> replay, with mocked responses.
    receipt, _, directory = run_v2(tmp_path, client, configuration=configuration)
    record = receipt.record
    assert record['llm_backend_policy'] == item.backend_policy
    assert record['tariff'] == item.tariff == receipts.policy_tariff(item.backend_policy)
    verify_planner_receipt(receipt)
    from tests.test_report_planner_led_runtime import opened
    assert reopen_planner_receipt(directory, record['saved_report']['conversation_id']) == opened(receipt)
    return record


def test_a_synthetic_profile_on_a_fake_provider_runs_the_whole_chain(tmp_path, monkeypatch, profiles_reset):
    """Acceptance 1: nothing under src/ names the model or its provider; the profile entry and provider entry are data."""
    _install(tmp_path, monkeypatch, [SYNTHETIC_PROFILE])
    assert SYNTHETIC not in {p['id'] for p in SHIPPED}  # test-only: never in the shipped file
    record = _admit_and_rehearse(tmp_path, SYNTHETIC)
    calls = [e for e in (*record['planner_events'], *record['writer_attempts'])
             if e.get('outcome') == 'returned_unvalidated']
    assert calls and all(e['model'] == SYNTHETIC and 'wire_request_digest' not in e for e in calls)
    # The writer request limit is the profile's: min(max input, context - writer cap) minus framing.
    assert model_profiles.profile(SYNTHETIC).request_limit_bytes == 536000 - 100


@pytest.mark.parametrize('field', [
    'price_step_input_tokens', 'pool_token_budget', 'tokens_per_byte_ceiling', 'answer_tokens_per_byte_ceiling',
    'request_overhead_tokens',
    'writer_completion_cap', 'writer_timeout_seconds', 'report_call_cost_ceiling_micro_usd', 'tariff',
    'report_metadata', 'capacity', 'backend_policy', 'service_tier', 'stage_efforts', 'allowed_efforts', 'planner'])
def test_a_synthetic_profile_needs_its_pool_group_writer_cap_and_ceiling(tmp_path, monkeypatch, profiles_reset, field):
    incomplete = {k: v for k, v in SYNTHETIC_PROFILE.items() if k != field}
    _install(tmp_path, monkeypatch, [incomplete])
    with pytest.raises(ValueError, match='model_profiles_invalid'):
        model_profiles.profile(SYNTHETIC)


def test_every_shipped_profile_is_a_complete_report_profile_or_a_pinned_exception():
    ids = {p['id'] for p in SHIPPED}
    assert ids == set(REPORT_IDS) | NON_REPORT_IDS
    assert REPORT_IDS  # the parametrised admission below is not vacuous
    for model in REPORT_IDS:
        item = model_profiles.profile(model)
        assert item.backend_policy and item.pool_token_budget and item.writer_completion_cap
        assert item.report_call_cost_ceiling_micro_usd


@pytest.mark.parametrize('model', REPORT_IDS)
def test_every_report_profile_passes_the_same_admission_and_rehearsal(tmp_path, model):
    _admit_and_rehearse(tmp_path, model)
