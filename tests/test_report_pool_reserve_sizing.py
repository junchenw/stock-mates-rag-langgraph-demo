"""report-adaptive-capacity.v3 (#1224): the pool limit reserves no growth over the eligible inventory.

Under report-pool-priority.v9 the pool byte limit counts the admitted rows' bytes in the raw writer request, every
duplicate body and its escaping included, so what can fit under the cap needs no further reserve. Every test runs under
every report profile. Deterministic and zero-network: no provider, embedding or LLM call.
"""
from tests.plan_replies import as_context
import pytest

from tests.model_selection import pool_configuration


def _report_profiles():
    from stock_mates.llm.model_profiles import _profiles
    return sorted(p.id for p in _profiles().values() if p.framing_tokens is not None)


PROFILES = _report_profiles()


def _configuration(model):
    from stock_mates.llm.model_profiles import profile
    stage = {'model': model, 'effort': 'medium', 'service_tier': profile(model).service_tier}
    return pool_configuration(planner=stage, writer=stage)


def _sources(paragraphs, *, duplicate=False):
    from tests.test_report_source_first import _filing
    # Repeated escaping exercises physical JSON growth; duplicated bodies exercise the factored count.
    body = ''.join('<p>' + ('' if duplicate else str(i) + ' ') + ('Contract &quot;qualifier&quot; \\ condition. ' * 100)
                   + '</p>' for i in range(paragraphs))
    return (_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2>' + body),)


def _options(sources, configuration, **extra):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    return dict(sources=sources, cutoff='2026-10-09T00:00:00.000000Z', configuration=configuration,
                numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
                report_scope_policy=notes_policy, writer_variant='report-section-writer.adaptive.v2',
                repair_policy=writer.NUMERIC_REPAIR_POLICY, **extra)


def _forecast(options):
    from stock_mates.research import report_pool_direct_writer as writer
    return writer.pool_capacity_forecast(capacity_policy=writer.capacity_policy_for(options['configuration']),
                                         **options)


def test_capacity_policy_is_v3():
    from stock_mates.research import report_pool_direct_writer as writer
    assert writer.ADAPTIVE_CAPACITY_POLICY == 'report-adaptive-capacity.v3'
    assert len(PROFILES) >= 2


@pytest.mark.parametrize('model', PROFILES)
def test_the_limit_does_not_shrink_with_the_eligible_inventory(model):
    """Red on capacity v2: its growth reserve summed over every eligible chunk, so a larger inventory got a smaller
    pool (GPT 425,425 → 213,005 bytes from 60 to 190 paragraphs; Haiku fell below its budget). Under v3 the limit is
    the budget or the request room after the fixed allowances, whichever is smaller."""
    from stock_mates.llm.model_profiles import profile
    budget = profile(model).pool_byte_budget
    configuration = _configuration(model)
    small = _forecast(_options(_sources(60), configuration))[1]['pool_byte_limit']
    for sources in (_sources(300), _sources(300, duplicate=True)):
        large = _forecast(_options(sources, configuration))[1]['pool_byte_limit']
        # Only the fixed framing (worst-case limitations of the larger inventory) may differ.
        assert large >= min(budget, small - 4096)
        assert large <= budget


@pytest.mark.parametrize('model', PROFILES)
def test_the_limit_stays_under_every_price_step(model):
    """Guard (passes on v2 too): no pool exceeds its profile's budget, so no request crosses a declared price step at
    the profile's own tokens-per-byte ceiling."""
    from stock_mates.llm.model_profiles import profile
    item = profile(model)
    for sources in (_sources(60), _sources(300)):
        limit = _forecast(_options(sources, _configuration(model)))[1]['pool_byte_limit']
        assert limit <= item.pool_byte_budget
        assert limit * item.tokens_per_byte_ceiling + item.request_overhead_tokens < item.price_step_input_tokens


def _pool(options, limit, topics):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    eligible = sorted(replay_pool_inputs(options['sources'], cutoff=options['cutoff'], rankings={},
                                         report_scope_policy=options['report_scope_policy'])[3])
    # Topic-ranked rows (latest_for_topics, topic hints) from the tail of the inventory, so trimming reorders aliases.
    rankings = {topic: eligible[-10 * (i + 1):len(eligible) - 10 * i] for i, topic in enumerate(topics)}
    return build_candidate_pool(sources=options['sources'], cutoff=options['cutoff'], rankings=rankings,
                                byte_limit=limit, priority_policy=POOL_PRIORITY_POLICY,
                                report_scope_policy=options['report_scope_policy'])


def _intro_structure(monkeypatch):
    """Every chunk lacks its table intro and requires the chunk before it, so a trimmed pool emits intro notices at
    priority-order aliases and the missing-dependency notice, the package bytes only a subset can add."""
    from stock_mates.research import report_planner_led_packing as packing
    original = packing.packing_structure
    def structure(sources):
        items = original(sources)
        ids = sorted(items)
        return {k: {**items[k], 'table_intro': 'table_intro_unavailable', 'requires': ids[max(i - 1, 0):i]}
                for i, k in enumerate(ids)}
    monkeypatch.setattr(packing, 'packing_structure', structure)


@pytest.mark.parametrize('model', PROFILES)
@pytest.mark.parametrize('paragraphs,duplicate,intro', [(60, False, False), (300, False, False), (300, True, False),
                                                        (300, False, True)])
def test_the_forecast_bounds_every_stage_request(monkeypatch, model, paragraphs, duplicate, intro):
    """Guard (passes on v2 too): the forecast bounds the complete writer request (with and without the repair
    guidance), the numeric patch at its largest diagnostics, and the section plan and its repair, on trimmed and
    untrimmed pools with topic rows, including intro and missing-dependency notices."""
    if intro:
        _intro_structure(monkeypatch)
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_coverage import POLICY as COVERAGE
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research import report_planner as rp
    from tests.test_report_adaptive_sections import adaptive_plan
    from tests.test_report_planner_led_runtime import prepared
    from tests.test_report_section_plan import AS_OF
    configuration = _configuration(model)
    options = _options(_sources(paragraphs, duplicate=duplicate), configuration,
                       specifics_policy=writer.WRITER_SPECIFICS_POLICY, coverage_policy=COVERAGE)
    forecast, capacity = _forecast(options)
    _, brief, _ = prepared()
    pool = _pool(options, capacity['pool_byte_limit'], [t['id'] for t in brief['topics']])
    assert pool['visible_bytes'] <= capacity['pool_byte_limit']
    if paragraphs == 300:
        assert pool['omitted']
    package = writer.pool_package(pool=pool,plan=brief, structure=packing_structure(options['sources']))
    arguments = dict(context=as_context(brief,package), package=package, configuration=configuration,
                     numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
                     writer_variant='report-section-writer.adaptive.v2', report_plan=adaptive_plan(),
                     repair_policy=writer.NUMERIC_REPAIR_POLICY, specifics_policy=writer.WRITER_SPECIFICS_POLICY,
                     as_of=AS_OF)
    diagnostics = {'text': '"' * ((writer.NUMERIC_REPAIR_LIMIT - 11) // 2) + 'x'}
    assert len(canonical_json_bytes_v1(diagnostics)) == writer.NUMERIC_REPAIR_LIMIT
    monkeypatch.setattr(writer, 'numeric_repair_items', lambda *a, **k: diagnostics)
    full, framing = writer._pool_writer_forecast_components(**{k: v for k, v in options.items() if k not in {
        'writer_variant', 'repair_policy', 'specifics_policy', 'coverage_policy', 'numeric_policy', 'status_policy'}})
    allowance = framing + forecast - min(full, capacity['pool_byte_limit'] + framing)  # framing plus the fixed extras
    if intro:
        assert any(line.startswith('table_intro_unavailable:') for line in package['limitations'])
        assert 'Structural context outside the candidate pool is unavailable.' in package['limitations']
    longest = max(writer.REPAIR_CODES, key=len)
    for repair, initial, guidance in ((longest, None, None), (longest, None, writer.REPAIR_GUIDANCE_POLICY),
                                      ('writer_numeric_invalid', 'synthetic', None)):
        messages, controls, raw = writer.pool_writer_request(**arguments, repair_code=repair, initial_response=initial,
                                                             repair_guidance_policy=guidance)
        assert len(writer.configured_request_bytes(messages, controls, configuration.writer)) <= forecast
        # The property v3 relies on: everything but the counted rows fits the fixed allowances.
        assert len(raw) - pool['visible_bytes'] <= allowance
    # #1292: the structure request and its one repair (the first reply at its bound, the most reasons) at the
    # largest research context.
    plan_bound = forecast + rp.structure_forecast_extra()
    context = as_context(brief, package)
    context = {**context, 'company': {'pad': '"' * (rp.RESEARCH_CONTEXT_BYTES // 2 - 64 - len(
        canonical_json_bytes_v1(context)) // 2)}}
    assert len(canonical_json_bytes_v1(context)) <= rp.RESEARCH_CONTEXT_BYTES
    reasons = [f'sections[{i}].questions[2].question:numeric_N3' + 'x' * 64 for i in range(rp.MAX_REASONS)]
    for repair in (None, ('"' * rp.STRUCTURE_BYTES, reasons)):
        plan = writer.configured_request_bytes(*rp.structure_request(context, package, AS_OF, configuration,
                                                                     repair=repair), configuration.planner)
        assert len(plan) <= plan_bound


@pytest.mark.parametrize('model', PROFILES)
def test_an_untrimmed_pool_is_unchanged(model):
    """Guard (passes on v2 too): a pool under its limit admits every row, so v3's larger room leaves it identical."""
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    options = _options(_sources(20), _configuration(model))
    limit = _forecast(options)[1]['pool_byte_limit']
    kwargs = dict(sources=options['sources'], cutoff=options['cutoff'], rankings={},
                  priority_policy=POOL_PRIORITY_POLICY, report_scope_policy=options['report_scope_policy'])
    pool = build_candidate_pool(**kwargs, byte_limit=limit)
    assert not pool['omitted']
    assert pool['expanded'] == build_candidate_pool(**kwargs, byte_limit=2 * limit)['expanded']


def test_a_capacity_v2_receipt_is_retired(tmp_path):
    from copy import deepcopy
    from stock_mates.research.report_planner_led_receipt import (
        RetiredReceiptError, seal_record, verify_planner_receipt)
    from tests.test_report_planner_led_runtime import run_v2
    receipt = run_v2(tmp_path)[0]
    assert receipt.record['capacity']['policy'] == 'report-adaptive-capacity.v3'
    assert verify_planner_receipt(receipt) == receipt
    record = deepcopy(receipt.record)
    record['capacity']['policy'] = 'report-adaptive-capacity.v2'
    record['planner_events'][0]['capacity_admission'] = deepcopy(record['capacity'])
    with pytest.raises(RetiredReceiptError, match='planner_receipt_retired'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))
