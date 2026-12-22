"""#1227 PR 2: the request limit and the pool cap are derived from each report profile's capacity, tariff and per-call
cost ceiling; no global limit or stored reservation table remains. #1299: an unknown-usage attempt reserves its own
call's recorded bound, within that ceiling.

Every test runs over each report profile in ``model_profiles.json``, so a profile added there joins these checks."""
import json
import re
import subprocess
from decimal import Decimal
from types import SimpleNamespace

import pytest

from stock_mates.llm import model_profiles
from tests.test_report_profile_uniform_capacity import REPORT_PROFILES, REPOSITORY, _configuration


def _entry(model):
    return json.loads(model_profiles.profile(model).model_dump_json())


def _price(item, prompt, completion):
    return model_profiles.price_micro_usd(item.tariff, prompt, completion)


def _fits(item, size):
    framing, cap = item.framing_tokens, item.writer_completion_cap
    return (size + framing <= item.capacity.max_input and size + framing + cap <= item.capacity.total_context
            and _price(item, size + framing, cap) <= item.report_call_cost_ceiling_micro_usd)


def _with(monkeypatch, model, **update):
    changed = model_profiles.profile(model).model_copy(update=update)
    monkeypatch.setattr(model_profiles, '_profiles', lambda: {**model_profiles._load(), model: changed})
    return changed


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_the_request_limit_is_the_largest_request_within_every_bound(model):
    item = model_profiles.profile(model)
    limit = item.request_limit_bytes
    assert _fits(item, limit) and not _fits(item, limit + 1)
    # Ceiling A (#1227): each ceiling is today's worst-case call, so both limits stay where the global was.
    assert limit == 786432


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_the_cost_ceiling_is_required_and_drives_the_limit(model):
    item = model_profiles.profile(model)
    entry = _entry(model)
    entry.pop('report_call_cost_ceiling_micro_usd')
    with pytest.raises(ValueError, match='model_profile_request_limit_invalid'):
        model_profiles.ModelProfile.model_validate(entry)
    # A ceiling that cannot afford an empty request, or the planner or other stage's bound, refuses.
    for ceiling in (_price(item, item.framing_tokens, item.writer_completion_cap) - 1,
                    _price(item, model_profiles.OTHER_STAGE_INPUT_BYTES + item.framing_tokens,
                           model_profiles.OTHER_STAGE_OUTPUT_TOKENS) - 1):
        with pytest.raises(ValueError, match='model_profile_request_limit_invalid'):
            model_profiles.ModelProfile.model_validate({**_entry(model), 'report_call_cost_ceiling_micro_usd': ceiling})
    # The limit is derived, not a constant: a lower ceiling lowers it.
    lower = model_profiles.ModelProfile.model_validate(
        {**_entry(model), 'report_call_cost_ceiling_micro_usd': item.report_call_cost_ceiling_micro_usd - 10000})
    assert lower.request_limit_bytes < item.request_limit_bytes and _fits(lower, lower.request_limit_bytes)
    with pytest.raises(ValueError, match='^model_profile_value_missing$'):
        item.model_copy(update={'report_call_cost_ceiling_micro_usd': None}).request_limit_bytes


def test_a_non_report_profile_may_not_carry_a_cost_ceiling():
    entry = next(e for e in json.loads(model_profiles.PATH.read_text(encoding='utf-8'))['profiles']
                 if e.get('backend_policy') is None)
    with pytest.raises(ValueError, match='model_profile_request_limit_invalid'):
        model_profiles.ModelProfile.model_validate({**entry, 'report_call_cost_ceiling_micro_usd': 1})


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_every_tariff_tier_is_its_metadata_rate_times_its_multiplier(model):
    item = model_profiles.profile(model)
    metadata = item.report_metadata
    million = Decimal(1000000)
    base_in, base_out = (Decimal(metadata['cache_write_usd_per_million']) * million,
                         Decimal(metadata['output_usd_per_million']) * million)
    base_uncached, base_read = (Decimal(metadata['input_usd_per_million']) * million,
                                Decimal(metadata['cache_read_usd_per_million']) * million)
    long_in = Decimal(metadata['long_input_multiplier'])
    low, high = item.tariff['tiers']
    assert low == {'max_prompt_tokens': metadata['long_input_threshold'],
                   'input_micro_usd_per_million': int(base_in), 'output_micro_usd_per_million': int(base_out),
                   'uncached_input_micro_usd_per_million': int(base_uncached),
                   'cache_read_micro_usd_per_million': int(base_read)}
    assert high == {'max_prompt_tokens': None,
                    'input_micro_usd_per_million': int(base_in * long_in),
                    'output_micro_usd_per_million': int(base_out * Decimal(metadata['long_output_multiplier'])),
                    'uncached_input_micro_usd_per_million': int(base_uncached * long_in),
                    'cache_read_micro_usd_per_million': int(base_read * long_in)}
    step = item.price_step_input_tokens
    assert _price(item, step, 1000) == (step * low['input_micro_usd_per_million']
                                        + 1000 * low['output_micro_usd_per_million'] + 999999) // 1000000
    assert _price(item, step + 1, 1000) == ((step + 1) * high['input_micro_usd_per_million']
                                            + 1000 * high['output_micro_usd_per_million'] + 999999) // 1000000


@pytest.mark.parametrize('model', REPORT_PROFILES)
@pytest.mark.parametrize('change', [
    lambda e: e['tariff']['tiers'][1].update(input_micro_usd_per_million=e['tariff']['tiers'][1]['input_micro_usd_per_million'] + 1),
    lambda e: e['tariff']['tiers'][0].update(output_micro_usd_per_million=e['tariff']['tiers'][0]['output_micro_usd_per_million'] + 1),
    lambda e: e.update(tariff={'input_micro_usd_per_million': 1, 'output_micro_usd_per_million': 1}),
    lambda e: (e['report_metadata'].update(long_output_multiplier='0.5'), e['tariff']['tiers'][1].update(
        output_micro_usd_per_million=e['tariff']['tiers'][0]['output_micro_usd_per_million'] // 2))])
def test_a_tariff_off_its_metadata_refuses(model, change):
    entry = _entry(model)
    change(entry)
    with pytest.raises(ValueError, match='model_profile_tariff_invalid'):
        model_profiles.ModelProfile.model_validate(entry)


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_stored_reservations_are_gone(model):
    from stock_mates.research import report_planner_led_receipt as receipts
    assert not hasattr(receipts, 'policy_reservations')
    assert 'reservations' not in model_profiles.ModelProfile.model_fields
    with pytest.raises(ValueError):
        model_profiles.ModelProfile.model_validate({**_entry(model), 'reservations': {'writer': 1}})


def _unknown(stage, **extra):
    return {'stage': stage, 'outcome': 'provider_exception_usage_unknown', 'provider_attempt_count': 1,
            'usage_metadata': {}, **extra}


def _bounds(item, size, out):
    return {'input_token_reservation': size + item.framing_tokens, 'output_token_reservation': out}


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_unknown_usage_is_priced_at_its_recorded_bound(model):
    """#1299: an unknown-usage attempt reserves its own call's recorded bound (request bytes + framing in, its cap
    out), not the profile's largest request; that bound never exceeds the per-call ceiling."""
    from stock_mates.research import report_planner_led_receipt as receipts
    item = model_profiles.profile(model)
    policy = receipts.backend_policy_for(_configuration(model))
    cost = lambda events: receipts.usage_accounting(events, policy=policy)['cost_micro_usd']  # noqa: E731
    limit, cap = item.request_limit_bytes, item.writer_completion_cap
    for stage, step, size, out in (('writer', None, 250000, cap), ('planner', 'structure', 250000, 32768),
                                   ('planner', 'research', 30000, model_profiles.PLANNER_STAGE_OUTPUT_TOKENS)):
        extra = {'step': step} if step else {}
        bound = _bounds(item, size, out)
        priced = _price(item, size + item.framing_tokens, out)
        assert cost([_unknown(stage, **extra, **bound)]) == priced
        assert priced < _price(item, limit + item.framing_tokens, out) <= item.report_call_cost_ceiling_micro_usd
    # The largest admitted request is still within the ceiling.
    assert cost([_unknown('writer', **_bounds(item, limit, cap))]) <= item.report_call_cost_ceiling_micro_usd


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_hidden_retries_reserve_their_recorded_bound_each(model):
    from stock_mates.research import report_planner_led_receipt as receipts
    item = model_profiles.profile(model)
    policy = receipts.backend_policy_for(_configuration(model))
    bound = _bounds(item, 100000, 32768)
    returned = {'stage': 'planner', 'step': 'structure', 'outcome': 'returned_unvalidated', 'provider_attempt_count': 3,
                'usage_metadata': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}, **bound}
    totals = receipts.usage_accounting([returned], policy=policy)
    assert totals['unknown_usage_attempts'] == 2
    assert totals['unknown_cost_reservation_micro_usd'] == 2 * _price(item, 100000 + item.framing_tokens, 32768)


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_an_attempt_without_recorded_bounds_makes_the_reservation_unknown(model):
    """Fail-closed, no fallback: an unknown-usage attempt with no recorded bound leaves the reservation (and the total)
    unknown. Known usage needs no bound, and the unknown attempt is still counted, so every caller that refuses
    unknown usage (preparation, writer accept, receipt build and verification) refuses as before."""
    from stock_mates.research import report_planner_led_receipt as receipts
    item = model_profiles.profile(model)
    policy = receipts.backend_policy_for(_configuration(model))
    known = {'stage': 'writer', 'outcome': 'returned_unvalidated', 'provider_attempt_count': 1,
             'usage_metadata': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}}
    totals = receipts.usage_accounting([known], policy=policy)
    assert totals['unknown_usage_attempts'] == 0 and totals['unknown_cost_reservation_micro_usd'] == 0
    assert totals['cost_micro_usd'] == totals['known_cost_micro_usd'] > 0
    for events in ([_unknown('writer')], [_unknown('planner', step='structure'), _unknown('writer', **_bounds(item, 1, 1))],
                   [{**known, 'provider_attempt_count': 2}],
                   [_unknown('writer', input_token_reservation=-1, output_token_reservation=1)]):
        totals = receipts.usage_accounting(events, policy=policy)
        assert totals['unknown_usage_attempts'] >= 1
        assert totals['unknown_cost_reservation_micro_usd'] is None and totals['cost_micro_usd'] is None
        assert totals['known_cost_micro_usd'] >= 0


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_the_run_store_prices_open_and_failed_calls_at_their_reservation_record(model):
    """A run's accounting takes each call's bound from its reservation record: an open call, a settled unknown-usage
    failure and a known result with hidden retries."""
    from stock_mates.research import report_admission
    from stock_mates.research import report_planner_led_receipt as receipts
    item = model_profiles.profile(model)
    configuration = _configuration(model)
    writer_bound, structure_bound = _bounds(item, 200000, item.writer_completion_cap), _bounds(item, 90000, 32768)
    open_writer = {'stage': 'writer', 'ordinal': 0, 'terminal': None,
                   'reservation': {'stage': 'writer', 'outcome': 'reserved', **writer_bound}}
    failed = {'stage': 'planner', 'ordinal': 1, 'terminal': {**_unknown('planner', step='structure'), 'latency_ms': 0},
              'reservation': {'stage': 'planner', 'step': 'structure', 'outcome': 'reserved', **structure_bound}}
    retried = {'stage': 'planner', 'ordinal': 2, 'terminal': {
        'stage': 'planner', 'outcome': 'returned_unvalidated', 'provider_attempt_count': 2,
        'usage_metadata': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}},
        'reservation': {'stage': 'planner', 'step': 'structure', 'outcome': 'reserved', **structure_bound}}
    store = object.__new__(report_admission.ReportRunStore)
    store._history = lambda run_id: []
    store.load_admission = lambda run_id: SimpleNamespace(configuration=configuration.model_dump(mode='json'))
    writer_price = _price(item, 200000 + item.framing_tokens, item.writer_completion_cap)
    structure_price = _price(item, 90000 + item.framing_tokens, 32768)
    store._effects = lambda run_id: [open_writer, failed, retried]
    totals = store.accounting('r')
    assert totals['unknown_cost_reservation_micro_usd'] == writer_price + 2 * structure_price
    assert totals['unknown_usage_attempts'] == 3 and totals['unsettled'] == [['writer', 0], ['planner', 1]]
    # #1383: the same attempts' bounds in tokens (held), and the known language-model tokens.
    assert totals['reserved_tokens'] == sum(writer_bound.values()) + 2 * sum(structure_bound.values())
    assert (totals['llm_input_tokens'], totals['output_tokens']) == (10, 5)
    # A reservation record without its bounds leaves the run's reservation unknown.
    store._effects = lambda run_id: [{**open_writer, 'reservation': {'stage': 'writer', 'outcome': 'reserved'}}]
    totals = store.accounting('r')
    assert totals['unknown_cost_reservation_micro_usd'] is None and totals['cost_micro_usd'] is None
    assert totals['reserved_tokens'] is None


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_the_pool_limit_is_the_budget_or_the_request_room(monkeypatch, model):
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_model_profile import _options
    item = model_profiles.profile(model)

    def limit():
        return writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,
                                             **_options(190, _configuration(model)))[1]['pool_byte_limit']
    actual = limit()
    _with(monkeypatch, model, pool_token_budget=10 ** 9)
    room = limit()
    assert actual == min(item.pool_byte_budget, room)
    lower = _with(monkeypatch, model, pool_token_budget=10 ** 9,
                  report_call_cost_ceiling_micro_usd=_price(item, item.request_limit_bytes - 50000 + item.framing_tokens,
                                                            item.writer_completion_cap))
    assert limit() == room - (item.request_limit_bytes - lower.request_limit_bytes)


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_preflight_admits_a_pool_up_to_the_budget_or_the_request_limit(model):
    from stock_mates.research import report_pool_direct_writer as writer
    item = model_profiles.profile(model)
    base = dict(planner_request_bytes=1, writer_request_bytes=1, receipt_bytes=1, configuration=_configuration(model),
                source_closure_bytes=1, largest_source_object_bytes=1, section_plan_request_bytes=1,
                guidance_headroom_bytes=4096, capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, model_profile=model)
    top = min(item.pool_byte_budget, item.request_limit_bytes)
    admitted = writer.pool_preflight(**base, pool_byte_limit=top)
    assert admitted['writer_reservation_tokens'] == (item.request_limit_bytes + item.framing_tokens
                                                     + item.writer_completion_cap)
    with pytest.raises(ValueError, match='^report_capacity_invalid$'):
        writer.pool_preflight(**base, pool_byte_limit=top + 1)


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_the_request_bound_is_the_profile_limit(model):
    from stock_mates.research import report_pool_direct_writer as writer
    item = model_profiles.profile(model)
    configuration = _configuration(model)
    assert writer.writer_parameters(model)['request_bound_bytes'] == item.request_limit_bytes
    assert configuration.request_bound_bytes == item.request_limit_bytes
    assert writer.PoolDirectConfiguration.model_fields['request_bound_bytes'].is_required()
    writer.admit_writer_bytes(item.request_limit_bytes, configuration)
    with pytest.raises(ValueError, match='^pool_exceeds_writer_capacity$'):
        writer.admit_writer_bytes(item.request_limit_bytes + 1, configuration)
    with pytest.raises(ValueError, match='^report_writer_parameters_invalid$'):
        writer.configuration_record(configuration.model_copy(
            update={'request_bound_bytes': item.request_limit_bytes - 1}))


def test_the_global_limits_are_gone():
    from stock_mates.research import report_planner_led, report_pool_direct_writer
    assert not hasattr(report_pool_direct_writer, 'REQUEST_LIMIT')
    assert not hasattr(report_planner_led, 'POOL_BYTE_LIMIT')
    touched = ('llm/model_profiles.py', 'research/report_pool_direct_writer.py', 'research/report_planner_led.py',
               'research/report_planner_led_receipt.py', 'research/report_planner.py')
    pattern = re.compile(r'REQUEST_LIMIT|POOL_BYTE_LIMIT|\b655_?360\b|\b786_?432\b')
    found = [(path, line) for path in touched
             for line in (REPOSITORY / 'src/stock_mates' / path).read_text(encoding='utf-8').splitlines()
             if pattern.search(line)]
    assert found == []
    tracked = subprocess.run(['git', 'ls-files', 'src/stock_mates/**/*.py'], cwd=REPOSITORY, check=True,
                             capture_output=True, text=True).stdout.split()
    assert not [p for p in tracked if re.search(r'\b(REQUEST_LIMIT|POOL_BYTE_LIMIT)\b',
                                                (REPOSITORY / p).read_text(encoding='utf-8'))]
