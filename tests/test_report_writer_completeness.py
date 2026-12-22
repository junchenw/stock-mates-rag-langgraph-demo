"""Prospective writer wiring and preservation, never semantic model grades."""
from copy import deepcopy
from hashlib import sha256
from tests.plan_replies import as_context
import json

import pytest


def writer_profile_limit(model='gpt-6-luna'):
    from stock_mates.llm.model_profiles import profile
    return profile(model).request_limit_bytes

from tests.model_selection import pool_configuration
from tests.test_report_adaptive_sections import adaptive_plan, run_adaptive
from tests.test_report_pool_direct import direct
from tests.test_report_section_plan import candidate_output
from tests.test_llm_provider_attempts import native
from tests.synthetic_money import SMALL_AMOUNT, UNCITED_REVENUE_CLAIM, UNCITED_REVENUE_TOKEN

V1 = 'report-section-writer.adaptive.v1'  # retired: only receipts and settings that name it are tested
V2 = 'report-section-writer.adaptive.v2'
REPAIR = 'report-numeric-repair.v12'

# Captured at unchanged 4f627416 before specifics-policy product edits. All
# inputs come from the existing synthetic fixture helpers, with no corpus read.
# #1219 recaptured: pool priority v9's lean writer rows are the only change to these requests.
# #1290 recaptured: the plan's topics JSON (no excluded list or local IDs) is the only change.
# #1292 recaptured: the research context replaces the brief (and its prompt wording), the writer suffix names the
# context as organization only, and the specifics guidance names the plan's rows.
# #1398 recaptured: the claim schema states no count, and the pool prompt names F# figure lines.
# #1432 recaptured: the writer suffix's section sentence (a claim's section is one plan section id, never a question id).
# #1432 recaptured again: the pool prompt's numeric policy label is v10. Numeric v11 recaptured: the label is v11, and
# the repair requests carry repair guidance v4 (no N5 sentence).
SPECIFICS_DISABLED_GOLDENS = {
    V2: {
        'initial': '1840b88d75c03e1b0e9bd838b8444a7b12e7fa10150869a059aaf5ca13b1ffb9',
        'writer_schema_invalid': '32113f63efe1c5a90c83244b35c98ae670ee85198c4e2b0f4b3e46430359eeea',
        'writer_citation_invalid': 'f57c01b764bedcc158aaed95a1bf970d2e4393457765d58811288be969fae8d7',
        'writer_topic_invalid': 'af5b0ca16bbddbaf38c9287027651fb23715a0b61b3dd309cdb14a1cb769d2c3',
        'writer_numeric_invalid': '575fd6783de2355e1dd17e5fcd62f2930bd26f06b49610ac64e4597da2d06472',
        'writer_safety_invalid': '84dae341cd6286b9b80d7932e25731cac8b9c2babd4dc1fd667f613cf0606b94',
    },
}
SPECIFICS_CAPACITY_GOLDEN = (260835, {  # #1216: +125 bytes, the reserved must-keep gap tokens; #1219: lean rows
    # #1290: +84 bytes, two more reserved topic IDs (up to ten plan topics)
    # #1465 8+6: +108 bytes, four more reserved topic IDs (up to fourteen plan topics); the pool limit is unchanged
    # #1292: the research context reserve (+8,192) and the structure request's forecast (GPT's request room shrinks)
    'capacity_policy': 'report-adaptive-capacity.v3',  # #1224: v2's growth term was 0 for this inventory, so v3 leaves it
    # #1314: +2 bytes, a shorter structure prompt ("six" rows, was "four")
    # #1318: -2,132 bytes, two more coverage areas in the structure prompt and map schema
    # #1349: -4,551 bytes, the base is the section request (schema and suffix counted once); the pool rises as much
    # #1322: -204 bytes, the longer shared repair line, reserved twice in the structure request's forecast
    # #1397: -874 bytes, the shorter numeric v9 writer prompt; GPT's request-room pool rises as much
    # #1398: +196 bytes, the pool prompt's figure-line sentence less the claim schema's count; GPT's pool falls as much
    # #1432: +160 bytes, the writer suffix's exact-section sentence; GPT's pool falls as much
    # #1432: +1 byte, the numeric v10 policy label; GPT's pool falls as much
    'pool_byte_limit': 485332, 'guidance_headroom_bytes': 4096, 'model_profile': 'gpt-6-luna',
})


def writer_args(variant=V2):
    brief, package = direct()
    return dict(context=as_context(brief,package), package=package, report_plan=adaptive_plan(), writer_variant=variant,
                status_policy='report-status-freshness.v1', numeric_policy='numeric-claim-policy.v11')


def test_specifics_policy_guidance_is_bounded_and_flags_are_versioned():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.canonical import canonical_json_bytes_v1
    assert writer.WRITER_SPECIFICS_POLICY == 'report-writer-specifics.v17'
    assert 0 < len(writer.SPECIFICS_GUIDANCE.encode('utf-8')) <= 4096
    assert len(canonical_json_bytes_v1(writer.SPECIFICS_GUIDANCE)) - 2 <= 8192
    assert writer.ADAPTIVE_V2_SPECIFICS_POLICY == writer.WRITER_SPECIFICS_POLICY


@pytest.mark.parametrize('variant', [V2])
def test_specifics_disabled_requests_keep_frozen_bytes(variant):
    from stock_mates.research import report_pool_direct_writer as writer
    args = writer_args(variant)
    expected = SPECIFICS_DISABLED_GOLDENS[variant]
    for code in (None, *writer.REPAIR_CODES):
        options = dict(configuration=pool_configuration(), repair_code=code)
        if code:
            options['repair_guidance_policy'] = writer.REPAIR_GUIDANCE_POLICY
        absent = writer.pool_writer_request(**args, **options)[2]
        disabled = writer.pool_writer_request(**args, **options, specifics_policy=None)[2]
        assert absent == disabled
        assert sha256(disabled).hexdigest() == expected[code or 'initial']


def test_specifics_guidance_once_for_initial_and_all_regenerations_but_never_numeric_patch():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from tests.test_report_section_plan import AS_OF
    config = pool_configuration()
    policy = writer.WRITER_SPECIFICS_POLICY
    guidance = writer.SPECIFICS_GUIDANCE
    serialized_guidance = len(canonical_json_bytes_v1(guidance)) - 2
    for code in (None, *writer.REPAIR_CODES):
        options = dict(configuration=config, repair_code=code,
            repair_guidance_policy=writer.REPAIR_GUIDANCE_POLICY if code else None)
        before, old_controls, old_raw = writer.pool_writer_request(**writer_args(), **options)
        messages, controls, raw = writer.pool_writer_request(**writer_args(), **options,
            specifics_policy=policy, as_of=AS_OF)
        # v11 also carries the as-of block, the period guidance and the numeric checklist.
        assert controls == old_controls
        assert {k: v for k, v in json.loads(messages[1].content).items()
                if k not in ('report_as_of', 'report_depth')} == json.loads(before[1].content)
        assert messages[0].content.startswith(before[0].content)
        assert messages[0].content.endswith(writer.NUMERIC_CHECKLIST)
        assert messages[0].content.count(guidance) == 1
        assert len(raw) - len(old_raw) >= serialized_guidance
        assert raw == writer.configured_request_bytes(messages, controls, config.writer)
        assert len(raw) <= writer_profile_limit()
    args = {**repair_options(), 'writer_variant': V2}
    options = dict(configuration=config, repair_code='writer_numeric_invalid', initial_response=json.dumps(repair_input()))
    before = writer.pool_writer_request(**args, **options)
    messages, controls, raw = writer.pool_writer_request(**args, **options, specifics_policy=policy, as_of=AS_OF)
    # The patch keeps the as-of block and period guidance; it never carries the specifics guidance or checklist.
    assert controls == before[1]
    assert guidance not in messages[0].content and writer.NUMERIC_CHECKLIST not in messages[0].content


def test_specifics_forecasts_preserve_baseline_and_existing_capacity_reserve():
    from tests.test_report_planner_led_runtime import prepared
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.canonical import canonical_json_bytes_v1
    source, _, _ = prepared()
    options = dict(sources=(source,), cutoff='2026-10-09T00:00:00.000000Z', configuration=pool_configuration(),
        numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
        report_scope_policy='report-notes-scope.v16', writer_variant=V2, repair_policy=REPAIR)
    actual = writer.pool_capacity_forecast(**options, capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, specifics_policy=None)
    assert canonical_json_bytes_v1(list(actual)) == canonical_json_bytes_v1(list(SPECIFICS_CAPACITY_GOLDEN))


@pytest.mark.parametrize('variant,policy', [(None, 'report-writer-specifics.v17'),
    ('report-section-writer.v1', 'report-writer-specifics.v17'),
    (V2, 'unknown'), (V2, False), (V2, ['report-writer-specifics.v1'])])
def test_specifics_unknown_policy_and_nonadaptive_contract_fail_closed(variant, policy):
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_planner_led_runtime import prepared
    from tests.test_report_section_plan import plan_value
    args = writer_args(variant) if variant else dict(zip(('context', 'package'), direct()))
    if variant == 'report-section-writer.v1':
        args.update(report_plan=plan_value(), numeric_policy='numeric-claim-policy.v7')
    with pytest.raises(ValueError, match='writer_specifics_policy_invalid'):
        writer.pool_writer_request(**args, configuration=pool_configuration(), specifics_policy=policy)
    source, _, _ = prepared()
    options = dict(sources=(source,), cutoff='2026-10-09T00:00:00.000000Z', configuration=pool_configuration(),
        writer_variant=variant, numeric_policy=args.get('numeric_policy'), status_policy=args.get('status_policy'))
    if variant == V2:
        with pytest.raises(ValueError, match='writer_specifics_policy_invalid'):
            writer.pool_capacity_forecast(**options, specifics_policy=policy,
                capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,
                report_scope_policy='report-notes-scope.v16', repair_policy=REPAIR)


@pytest.mark.parametrize('patch', [False, True])
def test_specifics_guidance_complete_request_exact_capacity_boundary(patch):
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_section_plan import AS_OF
    args = writer_args()
    args['package']['limitations'] = ['']
    options = dict(configuration=pool_configuration(), specifics_policy=writer.WRITER_SPECIFICS_POLICY, as_of=AS_OF)
    if patch:
        args['repair_policy'] = repair_options()['repair_policy']
        options.update(repair_code='writer_numeric_invalid', initial_response=json.dumps(repair_input()))
    size = len(writer.pool_writer_request(**args, **options)[2])
    args['package']['limitations'][0] = 'x' * (writer_profile_limit() - size)
    assert len(writer.pool_writer_request(**args, **options)[2]) == writer_profile_limit()
    args['package']['limitations'][0] += 'x'
    with pytest.raises(ValueError, match='pool_exceeds_writer_capacity'):
        writer.pool_writer_request(**args, **options)


def test_specifics_receipt_field_tampering_fails_even_when_resealed(tmp_path):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError, seal_record, verify_planner_receipt
    receipt, _, _ = run_adaptive(tmp_path, variant=V2)
    assert receipt.record['writer_specifics_policy'] == writer.WRITER_SPECIFICS_POLICY
    # A missing or older value is retired, never read (#1185).
    for value in (None, 'unknown', 'remove'):
        record = deepcopy(receipt.record)
        if value == 'remove':
            record.pop('writer_specifics_policy')
        else:
            record['writer_specifics_policy'] = value
        changed = receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
        with pytest.raises(RetiredReceiptError, match='planner_receipt_retired'):
            verify_planner_receipt(changed)


@pytest.mark.parametrize('fault,code', [
    ('schema', 'writer_schema_invalid'), ('citation', 'writer_citation_invalid'),
    ('numeric', 'writer_numeric_invalid'), ('safety', 'writer_safety_invalid'),
])
def test_v2_preserves_existing_deterministic_rejections(fault, code):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    value = candidate_output(); claim = value['claims'][0]
    if fault == 'schema': claim['kind'] = 'invented'
    if fault == 'citation': claim.update(text='Enterprise software contracts. [P999]', citation_ids=['P999'])
    if fault == 'numeric': claim['text'] = UNCITED_REVENUE_CLAIM
    if fault == 'safety': claim['text'] = 'Buy the stock now. [P1]'
    with pytest.raises(ValueError, match=code):
        parse_pool_writer(json.dumps(value), **writer_args())


def test_v2_explicit_selection_and_unknown_contract_fail_closed():
    from stock_mates.config import Settings
    from stock_mates.research.report_pool_direct_writer import pool_writer_request, PoolDirectConfiguration
    assert Settings(_env_file=None).report_section_contract == V2
    with pytest.raises(ValueError, match='report_section_contract_retired'): Settings(_env_file=None, report_section_contract=V1)
    assert Settings(_env_file=None, report_section_contract=V2).report_section_contract == V2
    with pytest.raises(ValueError): Settings(_env_file=None, report_section_contract=V2 + '.unknown')
    args = writer_args(); args['writer_variant'] = V2 + '.unknown'
    with pytest.raises(ValueError, match='writer_variant_invalid'):
        pool_writer_request(**args, configuration=pool_configuration())


@pytest.mark.parametrize('repair', [None, 'writer_numeric_invalid'])
def test_v2_complete_request_exact_capacity_boundary(repair):
    from stock_mates.research.report_pool_direct_writer import pool_writer_request, PoolDirectConfiguration
    args = writer_args(); args['package']['limitations'] = ['']
    options = dict(configuration=pool_configuration(), repair_code=repair)
    size = len(pool_writer_request(**args, **options)[2])
    args['package']['limitations'] = ['x' * (786432 - size)]
    assert len(pool_writer_request(**args, **options)[2]) == 786432
    args['package']['limitations'][0] += 'x'
    with pytest.raises(ValueError, match='pool_exceeds_writer_capacity'):
        pool_writer_request(**args, **options)


@pytest.mark.parametrize('field,value,error', [
    ('numeric_policy', 'numeric-claim-policy.v7', 'writer_numeric_policy_invalid'),
    ('status_policy', None, 'writer_variant_invalid'),
])
def test_v2_requires_numeric_and_temporal_contracts(field, value, error):
    from stock_mates.research.report_pool_direct_writer import pool_writer_request, PoolDirectConfiguration
    args = writer_args(); args[field] = value
    with pytest.raises(ValueError, match=error):
        pool_writer_request(**args, configuration=pool_configuration())


# Hand-authored semantic relationships for preservation tests and trial preparation.
# These outputs are supplied by mocks; only the later approved trial can grade generation.
COMPONENT_CASES = [
    ('roles', 'Atlas serves orbital payload missions; Swift serves suborbital customer tests.'),
    ('transaction', 'The proposed Beacon transaction requires shareholder, antitrust and communications approvals before closing.'),
    ('attention', 'The company depends on its chief executive, whose divided attention across outside commitments could delay decisions.'),
    ('competition', 'Named competitors include Cedar and Larch; price and reliability affect competition.'),
    ('mechanism', 'Under fixed-price contracts, actual costs can exceed the agreed price and reduce margins.'),
]


@pytest.mark.parametrize('case,text', COMPONENT_CASES)
def test_v2_preserves_supplied_components_through_repair_and_source_free_reopen(tmp_path, monkeypatch, case, text):
    import subprocess
    import sys
    from tests import test_report_planner_led_runtime as fixtures
    from tests.test_report_source_first import _filing, _v6_annual
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    source = _v6_annual(_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>' + text + '</p>'))
    monkeypatch.setattr(fixtures, 'prepared', lambda: (source, None, None))
    good = candidate_output(); good['claims'][0]['text'] = text + ' [P1]'
    bad = deepcopy(good); bad['claims'].append({**bad['claims'][0], 'text': UNCITED_REVENUE_CLAIM})
    receipt, _, directory = run_adaptive(tmp_path, variant=V2, writer_outputs=[bad, good])
    record = receipt.record
    assert record['report_section_policy'] == V2
    assert [a['validation'] for a in record['writer_attempts']] == ['writer_numeric_invalid', 'accepted']
    assert record['accounting']['calls'] == 5  # #1290: one planner call; #1490: the analysis call
    assert text in record['report']['answer_text']
    view = planner_led_report_view(receipt).model_dump(mode='json')
    assert text in json.dumps(view)
    assert record['report']['claims'][0]['citation_ids'] == ['P1']
    assert record['report']['claims'][0]['kind'] == 'fact'
    code = '''import ssl,socket,sqlite3,sys,json
def denied(*a,**k):raise AssertionError('source access forbidden')
socket.socket=denied;socket.getaddrinfo=denied;sqlite3.connect=denied
from stock_mates.llm import LiteLLMClient
LiteLLMClient.complete=denied
from stock_mates.research.report_planner_led_receipt import load_planner_receipt
from stock_mates.research.planner_led_report_view import planner_led_report_view
print(json.dumps(planner_led_report_view(load_planner_receipt(sys.argv[1])).model_dump(mode='json')))
'''
    child = subprocess.run([sys.executable, '-B', '-c', code, str(next(directory.glob('*.json')))],
                           capture_output=True, text=True, check=True)
    assert json.loads(child.stdout) == view


def test_v2_gap_and_withholding_stay_visible(tmp_path):
    value = candidate_output()
    value['claims'].append({**value['claims'][0], 'section': 'risks', 'text': UNCITED_REVENUE_CLAIM})
    receipt, _, _ = run_adaptive(tmp_path, variant=V2, status='gap', output=value)
    assert len(receipt.record['withholding']['items']) == 1
    assert len(receipt.record['writer_attempts']) == 2
    assert UNCITED_REVENUE_TOKEN not in receipt.record['report']['answer_text']
    assert 'Material risks\nNo validated claims; evidence gap remains.' in receipt.record['report']['answer_text']
    assert 'writer-declared gap' in receipt.record['report']['answer_text']


@pytest.mark.parametrize('case,text', COMPONENT_CASES)
def test_v2_missing_support_preserves_declared_gap_without_invented_components(tmp_path, case, text):
    value = candidate_output()
    value['limitations'] = ['The supplied narrative evidence does not establish the requested relationship.']
    receipt, _, _ = run_adaptive(tmp_path, variant=V2, status='gap', output=value)
    report = receipt.record['report']
    assert text not in report['answer_text']
    assert 'does not establish the requested relationship' in report['answer_text']
    assert all(r['status'] == 'gap' for r in report['resolutions'])
    assert 'writer-declared gap' in report['answer_text']


def test_v2_exhausted_repair_saves_no_report(tmp_path):
    value = candidate_output(); value['claims'][0]['kind'] = 'invented'
    with pytest.raises(ValueError, match='writer_schema_invalid'):
        run_adaptive(tmp_path, variant=V2, writer_outputs=[deepcopy(value), deepcopy(value)])
    directory = tmp_path / 'receipts'
    assert not list(directory.glob('*.json'))
    journal = next(directory.glob('*.writer.jsonl'))
    events = [json.loads(line) for line in journal.read_text().splitlines()]
    assert [e['ordinal'] for e in events if e['outcome'] == 'returned_unvalidated'] == [0, 1]


@pytest.mark.parametrize('fault', ['policy', 'request_digest', 'capacity'])
def test_v2_receipt_binds_selected_prompt_and_capacity(tmp_path, fault):
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    receipt, _, _ = run_adaptive(tmp_path, variant=V2)
    record = deepcopy(receipt.record)
    if fault == 'policy': record['report_section_policy'] = V1
    if fault == 'request_digest': record['writer_attempts'][0]['request_digest'] = '0' * 64
    if fault == 'capacity': record['capacity']['writer_request_bytes'] -= 1
    changed = receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
    # Relabelling to adaptive v1 names a retired family (#1052), not a readable v1 receipt.
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError
    with pytest.raises(RetiredReceiptError if fault == 'policy' else ValueError,
                       match='planner_receipt_retired' if fault == 'policy' else 'planner_receipt_integrity_failed'):
        verify_planner_receipt(changed)


def test_v2_capacity_failure_precedes_dispatch(tmp_path, monkeypatch):
    from stock_mates.research import report_pool_direct_writer
    monkeypatch.setattr(report_pool_direct_writer, 'variant_forecast_extra', lambda: 786433)
    with pytest.raises(ValueError, match='pool_exceeds_writer_capacity'):
        run_adaptive(tmp_path, variant=V2)
    from tests.test_report_pool_direct_product import report_entries
    assert not report_entries(tmp_path / 'receipts')







def repair_input():
    value = candidate_output()
    value['claims'].append({**value['claims'][0], 'section': 'risks',
        'text': UNCITED_REVENUE_CLAIM})
    value['limitations'] = ['Evidence is bounded.']
    return value


def repair_options():
    return {**writer_args(), 'repair_policy': REPAIR}


@pytest.mark.parametrize('kind', ['claim', 'limitation'])
@pytest.mark.parametrize('partial', [False, True])
def test_numeric_patch_citation_drop_withholds_original(kind, partial):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    args = repair_options()
    rows = expand_candidates(args['package']['passages'])
    args['package']['passages'] = factor_candidates([*rows, {**rows[0], 'id': 'P2', 'chunk_id': 'second'}])
    initial = repair_input()
    if kind == 'claim':
        initial['claims'][1].update(text='There are 999 customers. [P1] [P2]', citation_ids=['P1', 'P2'])
        ordinal = 2
    else:
        initial['claims'] = initial['claims'][:1]
        initial['limitations'] = ['There are 999 customers. [P1] [P2]']
        ordinal = 1
    patch = dict(items=[dict(kind=kind, ordinal=ordinal,
        text='Rejected replacement.' + (' [P1]' if partial else ''), citation_ids=['P1'] if partial else [])])
    result = parse_pool_writer(json.dumps(patch), **args, initial_response=json.dumps(initial), allow_withholding=True)
    withheld = result['withholding']['items']
    assert len(withheld) == 1 and withheld[0]['ordinal'] == ordinal
    assert withheld[0]['violations'][-1] == dict(rule='citation', reason='repair_original_citation_dropped')
    assert result['claims'] == initial['claims'][:1]
    assert 'Rejected replacement.' not in json.dumps(result)
    assert '999 customers' not in json.dumps({k: v for k, v in result.items() if k != 'withholding'})


@pytest.mark.parametrize('fault,code', [('duplicate_alias', 'writer_citation_invalid'),
    ('unknown_alias', 'writer_citation_invalid'), ('mismatch', 'writer_citation_invalid'),
    ('unsafe', 'writer_safety_invalid'), ('empty', 'writer_schema_invalid')])
def test_citation_drop_cannot_hide_other_invalidity(fault, code):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    args = repair_options()
    rows = expand_candidates(args['package']['passages'])
    args['package']['passages'] = factor_candidates([*rows, {**rows[0], 'id': 'P2', 'chunk_id': 'second'}])
    initial = repair_input()
    initial['claims'][1].update(text='There are 999 customers. [P1] [P2]', citation_ids=['P1', 'P2'])
    item = dict(kind='claim', ordinal=2, text='Replacement.', citation_ids=[])
    if fault == 'duplicate_alias': item.update(text='Replacement. [P1]', citation_ids=['P1', 'P1'])
    if fault == 'unknown_alias': item.update(text='Replacement. [P999]', citation_ids=['P999'])
    if fault == 'mismatch': item['text'] += ' [P1]'
    if fault == 'unsafe': item['text'] = 'Buy the stock now.'
    if fault == 'empty': item['text'] = ''
    with pytest.raises(ValueError, match=code):
        parse_pool_writer(json.dumps(dict(items=[item])), **args,
            initial_response=json.dumps(initial), allow_withholding=True)


@pytest.mark.parametrize('count', [1, 3, 4])
def test_numeric_and_citation_withholding_share_cap(count):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    initial = repair_input()
    initial['claims'] += [deepcopy(initial['claims'][1]) for _ in range(max(0, count-2))]
    items = [dict(kind='claim', ordinal=2, text='Citation lost.', citation_ids=[])]
    if count > 1:
        initial['limitations'] = ['There are 999 customers. [P1]']
        items += [dict(kind='limitation', ordinal=1, text=None, citation_ids=[])]
    items += [dict(kind='claim', ordinal=i+3, text=None, citation_ids=[]) for i in range(max(0, count-2))]
    args = {**repair_options(),
        'initial_response': json.dumps(initial), 'allow_withholding': True}
    if count == 4:
        with pytest.raises(ValueError, match='writer_numeric_invalid'): parse_pool_writer(json.dumps(dict(items=items)), **args)
    else:
        result = parse_pool_writer(json.dumps(dict(items=items)), **args)
        assert len(result['withholding']['items']) == count
        assert result['claims'] == initial['claims'][:1]
        assert result['resolutions'][2]['status'] == 'gap'


def test_numeric_patch_preserves_valid_items_and_only_requests_rejections():
    from stock_mates.research.report_pool_direct_writer import (
        pool_writer_request, parse_pool_writer, PoolDirectConfiguration,
    )
    initial = repair_input()
    args = repair_options()
    messages, controls, raw = pool_writer_request(**args, configuration=pool_configuration(),
        repair_code='writer_numeric_invalid', initial_response=json.dumps(initial))
    payload = json.loads(messages[-1].content)
    assert [i['ordinal'] for i in payload['numeric_repair']['items']] == [2]
    assert initial['claims'][0]['text'] not in messages[-1].content
    assert controls.response_format['json_schema']['name'] == 'report_numeric_repair_v1'
    patch = {'items': [{'kind': 'claim', 'ordinal': 2, 'text': 'Contracts face demand risk. [P1]',
        'citation_ids': ['P1']}]}
    result = parse_pool_writer(json.dumps(patch), **args, initial_response=json.dumps(initial), allow_withholding=True)
    assert result['claims'][0] == initial['claims'][0]
    assert result['limitations'] == initial['limitations']
    assert result['claims'][1]['text'] == 'Contracts face demand risk. [P1]'
    assert result['withholding']['items'] == []


@pytest.mark.parametrize('fault,code', [
    ('missing', 'writer_schema_invalid'), ('duplicate', 'writer_schema_invalid'),
    ('unknown_alias', 'writer_citation_invalid'), ('unsafe', 'writer_safety_invalid'),
])
def test_numeric_patch_fails_closed(fault, code):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    initial = repair_input()
    patch = {'items': [{'kind': 'claim', 'ordinal': 2, 'text': 'Contracts face demand risk. [P1]',
        'citation_ids': ['P1']}]}
    if fault == 'missing': patch['items'] = []
    if fault == 'duplicate': patch['items'] *= 2
    if fault == 'unknown_alias': patch['items'][0].update(text='Risk. [P1] [P999]', citation_ids=['P1', 'P999'])
    if fault == 'unsafe': patch['items'][0]['text'] = 'Buy the stock now. [P1]'
    with pytest.raises(ValueError, match=code):
        parse_pool_writer(json.dumps(patch), **repair_options(), initial_response=json.dumps(initial), allow_withholding=True)


# report-numeric-repair.v12 (#1397 E3): a patch that omits flagged items or returns unrequested ones no longer fails
# the whole run. Omitted items keep their rejected originals, which are re-checked and withheld under the cap;
# unrequested items are ignored and recorded. Retained failure: a flagged claim returned under kind "limitation".
@pytest.mark.parametrize('shape', ['other_valid_ordinal', 'wrong_kind', 'unknown_ordinal'])
def test_numeric_patch_omitted_item_is_withheld_and_unrequested_item_ignored(shape):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    initial = repair_input()
    stray = {'other_valid_ordinal': ('claim', 1), 'wrong_kind': ('limitation', 2), 'unknown_ordinal': ('claim', 9)}[shape]
    patch = {'items': [{'kind': stray[0], 'ordinal': stray[1], 'text': 'Replacement text. [P1]', 'citation_ids': ['P1']}]}
    result = parse_pool_writer(json.dumps(patch), **repair_options(), initial_response=json.dumps(initial),
                               allow_withholding=True)
    withheld = result['withholding']['items']
    assert [w['ordinal'] for w in withheld] == [2]
    assert withheld[0]['violations'][-1] == dict(rule='repair', reason='repair_item_omitted')
    assert result['withholding']['repair_ignored'] == [dict(kind=stray[0], ordinal=stray[1],
                                                            reason='repair_item_unrequested')]
    assert result['claims'] == initial['claims'][:1]  # the passing claim is never replaced by an unrequested item
    assert 'Replacement text.' not in json.dumps(result)
    assert UNCITED_REVENUE_CLAIM not in json.dumps({k: v for k, v in result.items() if k != 'withholding'})


def test_numeric_patch_omitted_citation_item_is_withheld_not_a_citation_failure():
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    initial = repair_input()
    initial['claims'][1].update(text='Contracts face demand risk. [P7]', citation_ids=['P1'])  # a marker defect
    result = parse_pool_writer(json.dumps({'items': [{'kind': 'claim', 'ordinal': 1, 'text': 'x [P1]',
                                                      'citation_ids': ['P1']}]}), **repair_options(),
                               initial_response=json.dumps(initial), allow_withholding=True)
    assert [w['ordinal'] for w in result['withholding']['items']] == [2]
    assert result['withholding']['items'][0]['violations'][-1] == dict(rule='repair', reason='repair_item_omitted')
    assert result['claims'] == initial['claims'][:1]


def test_numeric_patch_omitted_items_count_toward_the_cap():
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    initial = repair_input(); initial['claims'] += [deepcopy(initial['claims'][1]) for _ in range(3)]
    patch = {'items': [{'kind': 'claim', 'ordinal': 1, 'text': 'x [P1]', 'citation_ids': ['P1']}]}
    with pytest.raises(ValueError, match='writer_numeric_invalid'):
        parse_pool_writer(json.dumps(patch), **repair_options(), initial_response=json.dumps(initial),
                          allow_withholding=True)


@pytest.mark.parametrize('count', [1, 3, 4])
def test_numeric_patch_withholding_counts_original_items_and_exhausts_limit(count):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    initial = repair_input(); initial['claims'] += [deepcopy(initial['claims'][1]) for _ in range(count-1)]
    patch = {'items': [{'kind': 'claim', 'ordinal': i+2, 'text': None, 'citation_ids': []} for i in range(count)]}
    if count > 3:
        with pytest.raises(ValueError, match='writer_numeric_invalid'):
            parse_pool_writer(json.dumps(patch), **repair_options(), initial_response=json.dumps(initial), allow_withholding=True)
    else:
        result = parse_pool_writer(json.dumps(patch), **repair_options(), initial_response=json.dumps(initial), allow_withholding=True)
        assert len(result['withholding']['items']) == count
        assert result['claims'] == initial['claims'][:1]
        assert result['resolutions'][2]['status'] == 'gap'


def test_adaptive_numeric_repair_records_policy_without_second_setting(tmp_path):
    receipt, _, _ = run_adaptive(tmp_path / 'v2', variant=V2)
    assert receipt.record['repair_policy'] == 'report-numeric-repair.v12'  # the #1163 default


@pytest.mark.parametrize('variant', [V2])
def test_numeric_patch_native_repair_preserves_valid_claim_and_replays(tmp_path, variant):
    from stock_mates.research.report_planner_led_receipt import (
        RetiredReceiptError, load_planner_receipt, seal_record, verify_planner_receipt)
    initial = repair_input()
    patch = {'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []}]}
    receipt, client, directory = run_adaptive(tmp_path, variant=variant, writer_outputs=[initial, patch])
    assert receipt.record['repair_policy'] == 'report-numeric-repair.v12'
    assert len(receipt.record['withholding']['items']) == 1
    assert receipt.record['report']['claims'][0]['citation_ids'] == ['P1']
    assert 'Enterprise software contracts.' in receipt.record['report']['claims'][0]['text']
    assert len(client.calls) == 4  # #1290: one planner call
    assert load_planner_receipt(next(directory.glob('*.json'))) == receipt
    for fault in ['missing_policy', 'unknown_policy', 'initial_response', 'patch_ordinal']:
        record = deepcopy(receipt.record)
        if fault == 'missing_policy': record.pop('repair_policy')
        if fault == 'unknown_policy': record['repair_policy'] += '.unknown'
        if fault == 'initial_response': record['writer_attempts'][0]['response'] = record['writer_attempts'][0]['response'].replace(UNCITED_REVENUE_TOKEN, UNCITED_REVENUE_TOKEN + '0')
        if fault == 'patch_ordinal':
            value = json.loads(record['writer_attempts'][1]['response']); value['items'][0]['ordinal'] = 1
            record['writer_attempts'][1]['response'] = json.dumps(value)
        changed = receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
        # A missing or unknown repair policy is retired (#1185); every other field still fails integrity.
        error, code = ((RetiredReceiptError, 'planner_receipt_retired') if fault in ('missing_policy', 'unknown_policy')
                       else (ValueError, 'planner_receipt_integrity_failed'))
        with pytest.raises(error, match=code): verify_planner_receipt(changed)


def test_numeric_repair_receipt_reason_and_policy_tampering(tmp_path):
    from stock_mates.research.report_planner_led_receipt import (
        RetiredReceiptError, load_planner_receipt, seal_record, verify_planner_receipt)
    patch = dict(items=[dict(kind='claim', ordinal=2, text='Dropped citation replacement.', citation_ids=[])])
    receipt, _, directory = run_adaptive(tmp_path, writer_outputs=[repair_input(), patch])
    assert receipt.record['repair_policy'] == REPAIR
    assert load_planner_receipt(next(directory.glob('*.json'))) == receipt
    for fault in ['policy_relabel', 'reason', 'metadata']:
        record = deepcopy(receipt.record)
        item = record['withholding']['items'][0]
        if fault == 'policy_relabel':
            record['repair_policy'] = 'report-numeric-repair.v2'
        if fault == 'reason': item['violations'][-1]['reason'] = 'invented'
        if fault == 'metadata': item['ordinal'] += 1
        changed = receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
        # An older policy value is retired (#1185); every other field still fails integrity.
        error, code = ((RetiredReceiptError, 'planner_receipt_retired') if fault == 'policy_relabel'
                       else (ValueError, 'planner_receipt_integrity_failed'))
        with pytest.raises(error, match=code):
            verify_planner_receipt(changed)


def test_numeric_patch_limitation_repair_and_schema_safety_precedence():
    from stock_mates.research.report_pool_direct_writer import pool_writer_request, parse_pool_writer, PoolDirectConfiguration
    initial = candidate_output(); initial['limitations'] = ['There are 999 customers. [P1]']
    patch = {'items': [{'kind': 'limitation', 'ordinal': 1, 'text': 'Evidence remains bounded. [P1]', 'citation_ids': ['P1']}]}
    result = parse_pool_writer(json.dumps(patch), **repair_options(), initial_response=json.dumps(initial), allow_withholding=True)
    assert result['claims'] == initial['claims']
    assert result['limitations'] == ['Evidence remains bounded. [P1]']
    bad = deepcopy(initial); bad['claims'][0]['text'] = 'Buy the stock now. [P1]'
    with pytest.raises(ValueError, match='writer_safety_invalid'):
        pool_writer_request(**repair_options(), configuration=pool_configuration(), repair_code='writer_numeric_invalid', initial_response=json.dumps(bad))
    # A per-item citation defect is a citation item of the patch (a #984 delta), not a refusal.
    bad = deepcopy(initial); bad['claims'][0]['citation_ids'] = ['P999']
    messages = pool_writer_request(**repair_options(), configuration=pool_configuration(), repair_code='writer_numeric_invalid',
                                   initial_response=json.dumps(bad))[0]
    assert {(i['kind'], i['ordinal'], i['violations'][0]['rule']) for i in json.loads(messages[1].content)['numeric_repair']['items']} == {
        ('claim', 1, 'citation'), ('limitation', 1, 'N3')}


def test_numeric_patch_complete_request_exact_capacity_and_unknown_policy():
    from stock_mates.research.report_pool_direct_writer import pool_writer_request, PoolDirectConfiguration
    args = repair_options(); args['package']['limitations'] = ['']
    options = dict(configuration=pool_configuration(), repair_code='writer_numeric_invalid', initial_response=json.dumps(repair_input()))
    raw = pool_writer_request(**args, **options)[2]
    args['package']['limitations'][0] = 'x' * (786432 - len(raw))
    assert len(pool_writer_request(**args, **options)[2]) == 786432
    args['package']['limitations'][0] += 'x'
    with pytest.raises(ValueError, match='pool_exceeds_writer_capacity'): pool_writer_request(**args, **options)
    args['repair_policy'] += '.unknown'
    with pytest.raises(ValueError, match='writer_repair_code_invalid'): pool_writer_request(**args, **options)


def numeric_repair_fixture_rows():
    """Exposed hand-labelled controls; semantic labels are not parser results."""
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    examples = [
        ('adm-preference-surrogate', 'Competitive substitution may affect demand.', 'Changing customer preferences may affect demand.',
         'Substitution and changing customer preferences may affect demand.', None, 'supported', 0, 0, None),
        ('afl-products-surrogate', 'U.S. short-term disability renewal is age-qualified.', 'U.S. products include critical care, hospital indemnity, dental and life with product qualifications.',
         'U.S. products include disability, critical care, hospital indemnity, dental and life with product qualifications.', None, 'supported', 0, 0, None),
        ('disability-positive', 'Short-term disability renewal is age-qualified.', 'Short-term disability renewal is age-qualified.',
         'Short-term disability renewal is age-qualified.', None, 'supported', 0, 0, None),
        ('paraphrase', 'Customers enter software contracts.', 'Customers enter software contracts.',
         'Customers enter software contracts.', 'Customers contract for software. [P1] [P2]', 'supported', 0, 0, None),
        ('narrowing', 'Contracts renew annually.', 'Contracts renew annually.',
         'Contracts renew annually.', 'Contracts renew. [P1] [P2]', 'narrow', 0, 0, None),
        ('gap', 'Evidence does not establish customer counts.', 'Evidence does not establish customer counts.',
         'Evidence is bounded.', None, 'gap', 1, 1, None),
        ('citation-drop', 'Contracts renew annually.', 'Contracts renew annually.',
         'Contracts renew annually.', 'Contracts renew. [P1]', 'supported', 0, 0, 'writer_citation_invalid'),
        ('unsupported-widening', 'Contracts renew annually.', 'Contracts renew annually.',
         'Contracts renew annually.', 'All customers renew automatically without cancellation. [P1] [P2]', 'unsupported', 0, 0, None),
    ]
    rows = []
    for name, body1, body2, valid, replacement, label, old_count, new_count, error in examples:
        args = writer_args(); occurrences = expand_candidates(args['package']['passages'])
        base = occurrences[0]
        args['package']['passages'] = factor_candidates([
            {**base, 'id': 'P1', 'body': body1, 'context': ''},
            {**base, 'id': 'P2', 'chunk_id': 'synthetic-second', 'body': body2, 'context': ''},
        ])
        initial = repair_input(); initial['claims'][0].update(text=valid+' [P1] [P2]', citation_ids=['P1', 'P2'])
        initial['claims'][1].update(text='There are 999 customers. [P1] [P2]', citation_ids=['P1', 'P2'])
        historical = deepcopy(initial)
        if name in {'adm-preference-surrogate', 'afl-products-surrogate'}:
            historical['claims'][0].update(text=valid+' [P1]', citation_ids=['P1'])
        text = replacement if replacement is not None else (None if name == 'gap' else 'The cited evidence describes demand. [P1] [P2]')
        if text is not None:
            citations = ['P1'] if name == 'citation-drop' else ['P1', 'P2']
            historical['claims'][1].update(text=text, citation_ids=citations)
        else: citations = []
        patch = dict(items=[dict(kind='claim', ordinal=2, text=text, citation_ids=citations)])
        rows.append(dict(case=name, split='development', arguments=args, initial=initial, historical=historical,
            patch=patch, semantic_label=label, expected_historical_withheld=old_count,
            expected_v1_withheld=new_count, expected_v1_failure=error))
    return rows


@pytest.mark.parametrize('case', numeric_repair_fixture_rows(), ids=lambda r: r['case'])
def test_numeric_repair_labelled_comparison(case):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    old = parse_pool_writer(json.dumps(case['historical']), **case['arguments'], allow_withholding=True)
    assert len(old['withholding']['items']) == case['expected_historical_withheld']
    args = {**case['arguments'], 'repair_policy': REPAIR,
            'initial_response': json.dumps(case['initial']), 'allow_withholding': True}
    result = parse_pool_writer(json.dumps(case['patch']), **args)
    assert len(result['withholding']['items']) == (1 if case['case']=='citation-drop' else case['expected_v1_withheld'])
    assert result['claims'][0] == case['initial']['claims'][0]
    # Unsupported widening deliberately remains a semantic failure label
    # even though numeric/citation closure accepts this supplied response.
    if case['semantic_label'] == 'unsupported': assert 'without cancellation' in result['claims'][1]['text']


# --- #977 component retention: specifics v3 and the deterministic status check -------------

FIGURE_PASSAGE = ('Segment sales grew 7.5% in the third quarter of 2026, driven by higher volume and '
                  'partially offset by lower prices, and the company expects demand to remain firm.')
V11 = 'report-writer-specifics.v17'  # the only version: #1101's digit-name hint on #1147's numeric checklist on #1129's guidance


def figure_source(text=FIGURE_PASSAGE):
    from tests.test_report_source_first import _filing, _v6_annual
    return _v6_annual(_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2><p>' + text + '</p>'))


def figure_package(text=FIGURE_PASSAGE):
    from tests.test_report_planner_led import request
    from tests.plan_replies import plan_record
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_pool_direct_writer import pool_package
    source = figure_source(text)
    brief = plan_record()
    pool = build_candidate_pool(sources=(source,), cutoff=request().requested_at,
                                rankings={'T1': [source.chunks[0].chunk_id]}, retain_inputs=True, byte_limit=655360)
    return brief, pool_package(pool=pool,plan=brief, structure=packing_structure((source,)))


def drivers_output(text, status='answered'):
    value = candidate_output()
    value['claims'][0].update(section='drivers', text=text)
    for resolution in value['resolutions']:
        resolution['status'] = status
    return value


def test_component_retention_check_flags_omitted_figure_and_passes_carried_figure():
    from stock_mates.research.report_component_retention import POLICY, retention_findings
    _, package = figure_package()
    plan = adaptive_plan()
    omitted = retention_findings(drivers_output('Segment sales grew in the latest quarter. [P1]'), package=package, report_plan=plan)
    # 'Company drivers' carries the quantity cue; the economics and risks titles and questions do not.
    assert omitted == {'policy': POLICY, 'sections': [{'section_id': 'drivers', 'aliases': ['P1'], 'uncarried_tokens': ['7.5'],
                                                       'question_ids': ['drivers-q'], 'checked_status': 'partial'}]}
    assert POLICY == 'report-component-retention.v1'
    carried = retention_findings(drivers_output('Segment sales grew 7.5% in the third quarter of 2026. [P1]'), package=package, report_plan=plan)
    assert carried == {'policy': POLICY, 'sections': []}
    # A figure carried by any claim of the report counts; a partial declaration is never adjusted.
    elsewhere = drivers_output('Segment sales grew in the latest quarter. [P1]')
    elsewhere['claims'].append({**elsewhere['claims'][0], 'section': 'economics', 'text': 'Growth of 7.5% was reported. [P1]'})
    assert retention_findings(elsewhere, package=package, report_plan=plan)['sections'] == []
    declared = retention_findings(drivers_output('Segment sales grew in the latest quarter. [P1]', status='partial'), package=package, report_plan=plan)
    assert declared['sections'] == []


def test_component_retention_native_receipt_records_check_replays_and_tamper_fails(tmp_path, monkeypatch):
    import subprocess
    import sys
    from tests import test_report_planner_led_runtime as fixtures
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt, load_planner_receipt
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    monkeypatch.setattr(fixtures, 'prepared', lambda: (figure_source(), None, None))
    receipt, _, directory = run_adaptive(tmp_path, variant=V2, output=drivers_output('Segment sales grew in the latest quarter. [P1]'))
    record = receipt.record
    assert record['writer_specifics_policy'] == V11
    assert record['component_retention'] == {'policy': 'report-component-retention.v1', 'sections': [
        {'section_id': 'drivers', 'aliases': ['P1'], 'uncarried_tokens': ['7.5'], 'question_ids': ['drivers-q'], 'checked_status': 'partial'}]}
    # The writer's declarations are untouched; the check renders beside them.
    assert all(r['status'] == 'answered' for r in record['report']['resolutions'])
    text = record['report']['answer_text']
    assert 'How does the business operate? — writer-declared answered; component check: partial (cited figures not written)' in text
    assert text.count('component check') == 1 and text.count('— writer-declared answered') == 3
    view = planner_led_report_view(receipt)
    assert {q.declared_status for s in view.sections for q in s.questions} == {'answered'}
    assert verify_planner_receipt(receipt) == receipt
    path = next(directory.glob('*.json'))
    assert load_planner_receipt(path) == receipt
    code = '''import ssl,socket,sqlite3,sys,json
def denied(*a,**k):raise AssertionError('source access forbidden')
socket.socket=socket.getaddrinfo=sqlite3.connect=sqlite3.dbapi2.connect=denied
from stock_mates.llm import LiteLLMClient
LiteLLMClient.complete=denied
from stock_mates.research.report_planner_led_receipt import load_planner_receipt
print(json.dumps(load_planner_receipt(sys.argv[1]).record['component_retention']))
'''
    child = subprocess.run([sys.executable, '-B', '-c', code, str(path)], capture_output=True, text=True, check=True)
    assert json.loads(child.stdout) == record['component_retention']
    for fault in ('token', 'status', 'remove'):
        changed = deepcopy(record)
        if fault == 'token': changed['component_retention']['sections'][0]['uncarried_tokens'] = ['9.9']
        if fault == 'status': changed['component_retention']['sections'] = []
        if fault == 'remove': changed.pop('component_retention')
        tampered = receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)})
        with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
            verify_planner_receipt(tampered)


# --- #984 writer versus numeric policy: specifics v4, numeric repair v3, withholding v2 -------

FIGURE_CLAIM = 'Segment sales grew 7.5% in the third quarter of 2026. [P1]'


def conflict_args():
    """Two passages: P1 states no figure, P2 states the figure the claim carries."""
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    args = writer_args()
    base = expand_candidates(args['package']['passages'])[0]
    args['package']['passages'] = factor_candidates([
        {**base, 'id': 'P1', 'body': 'Enterprise software contracts renew annually.', 'context': ''},
        {**base, 'id': 'P2', 'chunk_id': 'synthetic-second', 'body': FIGURE_PASSAGE, 'context': ''}])
    return args


def conflict_initial(*extra):
    value = candidate_output()
    value['claims'].append({**value['claims'][0], 'section': 'drivers', 'text': FIGURE_CLAIM})
    value['claims'].extend(extra)
    value['limitations'] = ['Evidence is bounded.']
    return value


def scope_claim(citation_ids, text='This narrative covers the supplied excerpts only.'):
    return {**candidate_output()['claims'][0], 'section': 'risks', 'text': text, 'citation_ids': citation_ids}


def patch_of(*items):
    return json.dumps({'items': [dict(kind='claim', ordinal=o, text=t, citation_ids=c) for o, t, c in items]})


@pytest.mark.parametrize('decision', ['cite_stating_passage', 'withhold'])
def test_numeric_policy_conflict_wrong_passage_figure_repaired_or_withheld(decision):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer, numeric_repair_items
    args = conflict_args(); initial = json.dumps(conflict_initial())
    with pytest.raises(ValueError, match='writer_numeric_invalid'):
        parse_pool_writer(initial, **args, repair_policy=REPAIR)
    item, = numeric_repair_items(initial, **args, repair_policy=REPAIR)['items']
    # The diagnostics name the failing sentence and the token its cited passage lacks.
    assert (item['ordinal'], item['sentences'], item['absent_tokens']) == (2, [FIGURE_CLAIM[:-5]], ['7.5%'])
    patch = (patch_of((2, FIGURE_CLAIM[:-5] + ' [P1] [P2]', ['P1', 'P2'])) if decision == 'cite_stating_passage'
             else patch_of((2, None, [])))
    result = parse_pool_writer(patch, **args, repair_policy=REPAIR, initial_response=initial, allow_withholding=True)
    assert result['withholding']['policy'] == 'writer-claim-withholding.v6'
    if decision == 'cite_stating_passage':
        assert result['withholding']['items'] == [] and result['claims'][1]['citation_ids'] == ['P1', 'P2']
    else:
        assert [i['ordinal'] for i in result['withholding']['items']] == [2] and len(result['claims']) == 1


def test_numeric_policy_conflict_citation_defect_routes_to_the_single_patch():
    from stock_mates.research import report_pool_direct_writer as writer
    args = conflict_args()
    initial = json.dumps(conflict_initial(scope_claim([''])))
    # The recorded initial validation keeps its meaning.
    with pytest.raises(ValueError, match='writer_citation_invalid'):
        writer.parse_pool_writer(initial, **args, repair_policy=REPAIR)
    assert writer.numeric_patch_route('writer_citation_invalid', repair_policy=REPAIR, initial_response=initial, **args)
    assert not writer.numeric_patch_route('writer_schema_invalid', repair_policy=REPAIR, initial_response=initial, **args)
    options = dict(configuration=pool_configuration(), repair_code='writer_citation_invalid', initial_response=initial,
                   repair_guidance_policy=writer.REPAIR_GUIDANCE_POLICY)
    messages, controls, _ = writer.pool_writer_request(**args, **options, repair_policy=REPAIR)
    assert controls.response_format['json_schema']['name'] == 'report_numeric_repair_v1'
    assert messages[0].content.endswith(writer.NUMERIC_PATCH_SUFFIX + writer.NUMERIC_PATCH_DATES)
    items = json.loads(messages[1].content)['numeric_repair']['items']
    assert [(i['ordinal'], i['violations']) for i in items] == [
        (2, [{'rule': 'N3', 'reason': 'numeric_token_not_in_cited_evidence'}]),
        (3, [{'rule': 'citation', 'reason': 'claim_citation_markers_invalid'}])]
    assert 'sentences' not in items[1]
    with pytest.raises(ValueError, match='writer_repair_code_invalid'):  # a patch request names its repair policy
        writer.pool_writer_request(**args, **options)
    patch = patch_of((2, FIGURE_CLAIM[:-5] + ' [P2]', ['P1', 'P2']), (3, None, []))
    with pytest.raises(ValueError, match='writer_citation_invalid'):  # the patch kept no marker for P1
        writer.parse_pool_writer(patch, **args, repair_policy=REPAIR, initial_response=initial, allow_withholding=True)
    patch = patch_of((2, FIGURE_CLAIM[:-5] + ' [P1] [P2]', ['P1', 'P2']), (3, None, []))
    result = writer.parse_pool_writer(patch, **args, repair_policy=REPAIR, initial_response=initial, allow_withholding=True)
    assert len(result['claims']) == 2 and result['withholding']['items'] == [
        {'ordinal': 3, 'section': 'risks', 'text': scope_claim([''])['text'],
         'violations': [{'rule': 'citation', 'reason': 'claim_citation_markers_invalid'}]}]
    # A statement with no valid original citation can only be withheld, never given new citations.
    invented = patch_of((2, None, []), (3, scope_claim([''])['text'] + ' [P1]', ['P1']))
    with pytest.raises(ValueError, match='writer_citation_invalid'):
        writer.parse_pool_writer(invented, **args, repair_policy=REPAIR, initial_response=initial, allow_withholding=True)


@pytest.mark.parametrize('case', ['unknown_alias', 'kept_valid_alias', 'dropped_valid_alias', 'duplicate', 'limitation',
                                  'topic_too', 'unsafe', 'uninspected_position', 'v2_flag'])
def test_numeric_policy_conflict_citation_item_edge_cases(case):
    from stock_mates.research import report_pool_direct_writer as writer
    args = conflict_args()
    route = lambda text: writer.numeric_patch_route('writer_citation_invalid', repair_policy=REPAIR, initial_response=text, **args)
    parse = lambda patch, text: writer.parse_pool_writer(patch, **args, repair_policy=REPAIR, initial_response=text, allow_withholding=True)
    if case == 'unknown_alias':
        initial = json.dumps(conflict_initial(scope_claim(['P9'], 'A scope note. [P9]')))
        assert route(initial)  # no KeyError on the unknown alias's evidence
        assert parse(patch_of((2, None, []), (3, None, [])), initial)['withholding']['items'][1]['ordinal'] == 3
    if case in {'kept_valid_alias', 'dropped_valid_alias', 'duplicate'}:
        initial = json.dumps(conflict_initial(scope_claim(['P1'], 'Contracts renew annually.')))
        assert route(initial)
        text, ids = {'kept_valid_alias': ('Contracts renew annually. [P1]', ['P1']),
                     'dropped_valid_alias': ('Contracts renew annually. [P2]', ['P2']),
                     'duplicate': ('Contracts renew annually. [P1]', ['P1', 'P1'])}[case]
        patch = patch_of((2, None, []), (3, text, ids))
        if case == 'kept_valid_alias':
            assert parse(patch, initial)['claims'][-1]['text'] == text
        else:
            with pytest.raises(ValueError, match='writer_citation_invalid'): parse(patch, initial)
    if case == 'limitation':
        value = conflict_initial(); value['limitations'] = ['Evidence is bounded. [P9]']
        initial = json.dumps(value)
        items = writer.numeric_repair_items(initial, **args, repair_policy=REPAIR)['items']
        assert [(i['kind'], i['violations'][0]['rule']) for i in items] == [('claim', 'N3'), ('limitation', 'citation')]
    if case == 'topic_too':
        initial = json.dumps(conflict_initial({**scope_claim(['']), 'topic_ids': ['T99']}))
        with pytest.raises(ValueError, match='writer_topic_invalid'):
            writer.numeric_repair_items(initial, **args, repair_policy=REPAIR)
        assert not route(initial)  # regenerates as before
    if case == 'unsafe':
        assert not route(json.dumps(conflict_initial(scope_claim([''], 'Buy the stock now.'))))
    if case == 'uninspected_position':
        initial = json.dumps(conflict_initial(scope_claim([''])))
        with pytest.raises(ValueError, match='writer_citation_invalid'):
            writer.parse_pool_writer(initial, **args, repair_policy=REPAIR, allow_withholding=True, citation_items=frozenset())
        assert len(writer.parse_pool_writer(initial, **args, repair_policy=REPAIR, allow_withholding=True,
                                            citation_items=frozenset({('claim', 3)}))['withholding']['items']) == 2
    if case == 'v2_flag':
        with pytest.raises(ValueError, match='writer_repair_code_invalid'):  # collect only inspects, never admits
            writer.parse_pool_writer(json.dumps(conflict_initial(scope_claim(['']))), **args, repair_policy=REPAIR,
                                     allow_withholding=True, citation_items='collect')
        with pytest.raises(ValueError, match='writer_repair_code_invalid'):
            writer.validate_numeric_repair_policy(REPAIR, 'report-section-writer.v1')


def test_numeric_policy_conflict_withholding_cap_scales_with_item_count():
    from stock_mates.research.report_planner_led_writer import withholding_cap
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    assert [withholding_cap('writer-claim-withholding.v6', n) for n in (1, 24, 25, 32, 33, 39, 40, 41, 48, 49)] == [3, 3, 4, 4, 5, 5, 5, 6, 6, 7]
    args = writer_args()

    def output(total, bad):
        value = candidate_output()
        good = value['claims'][0]
        value['claims'] = [deepcopy(good) for _ in range(total - bad)] + [
            {**good, 'section': 'risks', 'text': UNCITED_REVENUE_CLAIM} for _ in range(bad)]
        return json.dumps(value)
    assert len(parse_pool_writer(output(39, 4), **args, repair_policy=REPAIR, allow_withholding=True)['withholding']['items']) == 4
    assert len(parse_pool_writer(output(39, 5), **args, repair_policy=REPAIR, allow_withholding=True)['withholding']['items']) == 5
    for total, bad in [(39, 6), (24, 4)]:
        with pytest.raises(ValueError, match='writer_numeric_invalid'):
            parse_pool_writer(output(total, bad), **args, repair_policy=REPAIR, allow_withholding=True)
    # The policy name is bound even when nothing is withheld, at the initial attempt.
    assert parse_pool_writer(output(3, 0), **args, repair_policy=REPAIR)['withholding'] == {
        'policy': 'writer-claim-withholding.v6', 'items': [], 'dates': 'report-claim-dates.v2'}


def test_numeric_patch_suffix_and_repair_guidance_stay_inside_the_reserves():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.canonical import canonical_json_bytes_v1
    # The patch suffix stays inside the fixed 4,096-byte instruction reserve; the repair guidance is frozen (v4: v3
    # without the N5 sentence).
    assert len(canonical_json_bytes_v1(writer.NUMERIC_PATCH_SUFFIX)) - 2 <= 4096 - 1024
    assert len(writer.REPAIR_GUIDANCE.encode()) < 512  # the framing reserve's stated bound
    assert sha256(writer.REPAIR_GUIDANCE.encode()).hexdigest() == 'b7505f16421bba1f008847fc575e73b696b163a4d3372596161807c004b92082'


def test_specifics_guidance_contract_and_numeric_forms():
    from stock_mates.research import report_pool_direct_writer as writer
    # #1292: the guidance names the plan's rows (was "its evidence_needs cite", 4,095 bytes, a01a5bf6...).
    # #1397: v12 drops the scale-word ban and the bare-year sentence rule (was 4,085 bytes, f07bba36...).
    assert len(writer.SPECIFICS_GUIDANCE.encode()) == 4019 <= writer.ADAPTIVE_GUIDANCE_HEADROOM_BYTES
    assert sha256(writer.SPECIFICS_GUIDANCE.encode()).hexdigest() == 'ed6169e81f60bbea7582fb5c6aad582c6230df3f4eeb645bbad5aa12c0ba76af'
    assert writer.specifics_guidance(V11, V2) == writer.SPECIFICS_GUIDANCE
    with pytest.raises(ValueError, match='writer_specifics_policy_invalid'):
        writer.specifics_guidance(V11, 'report-section-writer.v1')
    assert writer.ADAPTIVE_REPAIR_POLICIES == {V2: 'report-numeric-repair.v12'}
    assert 'scale word and sign' in writer.NUMERIC_PATCH_SUFFIX and '<full date>' not in writer.NUMERIC_PATCH_SUFFIX
    allowed = ['In the third quarter of 2026, segment sales grew 7.5%.', 'In fiscal 2025, sales grew 3%.',
               'For the six months ended June 30, 2026, sales grew 4%.',
               'For the nine months ended September 30, 2026, operating revenue grew 5.0%.',
               'The annual report says revenue grew 4%.', 'The company began the strategy in 2012.']
    forbidden = ['In the first nine months of 2026, organic revenue increased 5.8%.',
                 'For the third quarter and year-to-date periods of 2026, segment organic revenue increased 8.2% and 5.8%.',
                 'For the periods ended June 30, 2026 and 2025, the filing presents free cash flow.',
                 'The 2025 annual report says revenue grew 4%.', 'The September 2026 quarterly report says revenue grew 4%.']
    # v8 forbade the second list; numeric v9 (#1397) accepts both when the cited text states the same numbers.
    assert [s for s in allowed + forbidden if writer.numeric_violations_v11(s, s)] == []


@pytest.mark.parametrize('route', ['numeric', 'citation', 'accepted'])
def test_numeric_policy_conflict_native_receipt_binds_policies_and_tamper_fails(tmp_path, route):
    from stock_mates.research.report_planner_led_receipt import (
        RetiredReceiptError, load_planner_receipt, seal_record, verify_planner_receipt)
    outputs = {'numeric': [repair_input(), {'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []}]}],
               'citation': [{**repair_input(), 'claims': [*repair_input()['claims'], scope_claim(['P1'])]},
                            {'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []},
                                       {'kind': 'claim', 'ordinal': 3, 'text': None, 'citation_ids': []}]}],
               'accepted': [candidate_output()]}[route]
    receipt, client, directory = run_adaptive(tmp_path, variant=V2, writer_outputs=outputs)
    record = receipt.record
    assert (record['repair_policy'], record['writer_specifics_policy']) == (REPAIR, V11)
    assert record['withholding']['policy'] == 'writer-claim-withholding.v6' and 'component_retention' in record
    assert [a['validation'] for a in record['writer_attempts']] == {
        'numeric': ['writer_numeric_invalid', 'accepted'], 'citation': ['writer_citation_invalid', 'accepted'],
        'accepted': ['accepted']}[route]
    if route == 'citation':
        assert [i['violations'][0]['rule'] == 'citation' for i in record['withholding']['items']] == [False, True]
        assert 'numeric_repair' in client.calls[-1]  # one patch, not a whole-report regeneration
    assert load_planner_receipt(next(directory.glob('*.json'))) == receipt
    faults = ['repair_relabel', 'withholding_relabel'] + (['reason'] if route != 'accepted' else [])
    for fault in faults:
        changed = deepcopy(record)
        if fault == 'repair_relabel': changed['repair_policy'] = 'report-numeric-repair.v2'
        if fault == 'withholding_relabel': changed['withholding']['policy'] = 'writer-claim-withholding.v1'
        if fault == 'reason': changed['withholding']['items'][-1]['violations'][-1]['reason'] = 'invented'
        tampered = receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)})
        # An older repair or withholding policy is retired (#1185); every other field still fails integrity.
        error, code = ((RetiredReceiptError, 'planner_receipt_retired') if fault != 'reason'
                       else (ValueError, 'planner_receipt_integrity_failed'))
        with pytest.raises(error, match=code): verify_planner_receipt(tampered)


# --- #984 phase 2: the claim-grounding period labels ------------

# A body that opens with a block whose period heading lies before the passage, as in the #984 layout.
LAYOUT = ('U.S. production was up 385,000 barrels per day, or 23 percent, driven by acquisitions.\n\n'
          'Three Month Periods Ended June 30, 2026 and 2025\n\n'
          'International production was up 292,000 barrels per day, or 17 percent.\n\n'
          'Six Month Periods Ended June 30, 2026 and 2025\n\n'
          'International production was up 206,000 barrels per day, or 12 percent.')


def grounding_row(body, heading_path=(), context=''):
    return {'body': body, 'heading_path': list(heading_path), 'context': context}


def drivers_claim(text, citation_ids=('P1',)):
    return {**candidate_output()['claims'][0], 'section': 'drivers', 'text': text, 'citation_ids': list(citation_ids)}


@pytest.mark.parametrize('text,rows,fires', [
    # The pre-heading block has no stated period; the passage's later headings govern later blocks.
    ('For the second quarter of 2026, U.S. production rose 23 percent.', [LAYOUT], True),
    ('U.S. production rose 23 percent.', [LAYOUT], False),
    ('For the second quarter of 2026, international production rose 17 percent.', [LAYOUT], False),
    ('For the third quarter of 2026, international production rose 12 percent.', [LAYOUT], True),
    # A same-sentence period governs its figures; a nine-month figure is not a quarter.
    ('In the third quarter of 2026, segment sales grew 8.8%.',
     ['In the fiscal nine months of 2026, segment sales grew 8.8%.'], True),
    # A paragraph's lead sentence governs the sentences after it.
    ('In the third quarter of 2026, U.S. sales grew 11.1%.',
     ['In the fiscal third quarter of 2026, segment sales grew 7.7%. U.S. sales grew 11.1%.'], False),
    # Without body headings, the heading path governs.
    ('In the third quarter of 2026, segment sales grew 7.7%.', [('Segment sales grew 7.7%.', ['Q3 2026 sales'])], False),
    # A figure-less sentence must match some period its cited bodies state.
    ('In the third quarter of 2026, sales rose on volume.', ['In the fiscal nine months of 2026, sales rose on volume.'], True),
    # A sentence without its own label continues the claim's previous one.
    ('For the second quarter of 2026, results were mixed. U.S. production rose 23 percent.', [LAYOUT], True),
])
def test_numeric_policy_grounding_period_label_rules(text, rows, fires):
    from stock_mates.research.report_claim_grounding import grounding_findings, grounding_violations
    built = [grounding_row(*r) if isinstance(r, tuple) else grounding_row(r) for r in rows]
    assert bool(grounding_findings(text, built)) == fires
    assert grounding_violations(text, built) == ([{'rule': 'G1', 'reason': 'period_label_not_governing'}] if fires else [])


# --- #1384: caveat sentences and a lead block's own period --------------------------------------------------------

QUARTER = 'In the third quarter of 2026, segment sales rose on stronger volume and pricing.'
BOTH = 'In the third quarter and the nine months of 2026, segment sales rose on stronger volume and pricing.'
PERCENT = 'In the third quarter of 2026, segment sales grew 8.8%.'
LEAD_TAIL = '\n\nNine Months Ended September 30, 2026 and 2025\n\nBacklog conversion and contract timing lifted nine-month sales.'
ALIGNED = 'segment sales rose on higher launch cadence driven by volume, pricing and new customer contracts.'
LEAD_Q = 'For the three months ended September 30, 2026, ' + ALIGNED + LEAD_TAIL
LEAD_QN = 'For the three months and nine months ended September 30, 2026, ' + ALIGNED + LEAD_TAIL
LEAD_NONE = 'Over the period, ' + ALIGNED + LEAD_TAIL
# A passing fiscal-year mention gives the lead that one kind (#1384's accepted residual: a fiscal-year label clears).
LEAD_Y = 'Unlike the fiscal year ended December 31, 2025, ' + ALIGNED + LEAD_TAIL


@pytest.mark.parametrize('text,rows,fires', [
    # A caveat names the period the evidence lacks; it is not a period claim.
    ('The supplied passages do not give segment sales for fiscal year 2025.', [QUARTER], False),
    ('The filings do not include a nine-month total.', [QUARTER], False),
    ('These are interim results, not fiscal 2025 amounts.', [QUARTER], False),
    ('This is a reported quarterly amount, not a forecast for the full year.', [QUARTER], False),
    ('These are not fiscal 2025 full-year amounts, so they should not be read as the answer.', [QUARTER], False),
    ('The full-year figure is not covered.', [QUARTER], False),
    ('So the full-year figure cannot be determined.', [QUARTER], False),
    # A contrast keeps the affirmed period and clears the negated one.
    ('Segment sales rose in the third quarter of 2026, not the nine months.', [QUARTER], False),
    # Accepted gap: a negated coverage verb clears its whole span up to a comma, so a reported claim it frames clears.
    ('The filings do not state that segment sales rose in the nine months of 2026.', [QUARTER], False),
    # Affirmative period claims, negated or beside a caveat, still fire.
    ('Segment sales did not increase in the nine months of 2026.', [QUARTER], True),
    ('Segment sales were not higher for the nine months of 2026.', [QUARTER], True),
    ('The filings did not show a decline, with segment sales rising in the nine months of 2026.', [QUARTER], True),
    ('In the nine months of 2026, the filings do not state the cause.', [QUARTER], True),
    ('The passages do not state the cause, and segment sales rose in the nine months of 2026.', [QUARTER], True),
    ('Statements did not show growth in the nine months of 2026.', [QUARTER], True),
    ('The reports do not state growth for the nine months of 2026.', [QUARTER], True),
    # A sentence with a percent figure keeps its literal label.
    ('The filings do not state that the 8.8% growth was for the nine months.', [PERCENT], True),
    # The sentence after a caveat continues the last claimed label, so it is checked as before the caveat.
    ('For the third quarter of 2026, segment sales rose. The passages do not give fiscal 2025 sales. '
     'Segment sales rose on stronger volume and pricing.', [QUARTER], False),
    ('For the nine months of 2026, segment sales rose. The passages do not give fiscal 2025 sales.', [QUARTER], True),
    # Clear-only: the exemption never adds a finding; the literal label grounds here, the stripped one would not.
    ('The filings do not cover the third quarter, so full-year results remain open.', [BOTH], False),
    # A lead block (before the first period heading) is governed by the one period it states itself.
    ('In the third quarter of 2026, ' + ALIGNED, [LEAD_Q], False),
    ('In the nine months of 2026, ' + ALIGNED, [LEAD_Q], True),
    ('In the third quarter of 2026, ' + ALIGNED, [LEAD_QN], True),
    ('In the third quarter of 2026, ' + ALIGNED, [LEAD_NONE], True),
    ('In the third quarter of 2026, ' + ALIGNED, [LEAD_Y], True),
    ('In fiscal year 2025, ' + ALIGNED, [LEAD_Y], False),
])
def test_grounding_caveats_and_lead_periods_1384(text, rows, fires):
    from stock_mates.research.report_claim_grounding import grounding_findings
    assert bool(grounding_findings(text, [grounding_row(r) for r in rows])) == fires


def test_numeric_policy_grounding_records_are_refused(tmp_path):
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    receipt, _, _ = run_adaptive(tmp_path, variant=V2, writer_outputs=[repair_input(),
        {'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []}]}])
    assert receipt.record['repair_policy'] == 'report-numeric-repair.v12' and 'grounding' not in receipt.record['withholding']
    for fault in ('grounding', 'reason'):
        changed = deepcopy(receipt.record)
        if fault == 'grounding': changed['withholding']['grounding'] = 'report-claim-grounding.v1'
        if fault == 'reason': changed['withholding']['items'][0]['violations'].append({'rule': 'G1', 'reason': 'period_label_not_governing'})
        tampered = receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)})
        with pytest.raises(ValueError, match='planner_receipt_integrity_failed'): verify_planner_receipt(tampered)


# #1147: the specifics numeric checklist must teach only what numeric v8 and D1 accept.
CHECKLIST_EVIDENCE = [{'body': 'Services revenue increased 33% and 41% in the quarter and nine months ended '
                       'September 30, 2026, and fiscal 2026. The awards cliff-vest after three years.', 'context': ''}]
CHECKLIST_COMPLIANT = (
    'In the quarter ended September 30, 2026, services revenue increased 33%. [P1]',
    'For the nine months ended September 30, 2026, services revenue increased 41%. [P1]',
    'In fiscal 2026, services revenue increased 33%. [P1]',
    'The annual report says legal costs could rise. [P1]',
    'The Compensation Committee approved non-recurring equity awards. The awards cliff-vest after three years. [P1]',
)
# #1397: v12's checklist names periods as the passage does and never works out a comparison date. The forms v11's
# checklist banned (a filing year, a month-year or a number word beside a monetary word) are no longer rules; a full
# date the cited text does not state still fails D1.
# Worked-out comparison dates the checklist warns against: dates v1 refused them; v2 checks no month-end.
CHECKLIST_MONTH_END_DATES = (
    'For the nine months ended September 30, 2025, services revenue increased 41%. [P1]',
    'In the quarter ended June 30, 2026, services revenue increased 33%. [P1]',
)


def _check(text):
    from stock_mates.research.report_claim_checks import numeric_violations_v11
    from stock_mates.research.report_claim_dates import date_violations
    evidence = CHECKLIST_EVIDENCE[0]['body']
    return numeric_violations_v11(text, evidence) + date_violations(text, CHECKLIST_EVIDENCE)


@pytest.mark.parametrize('text', CHECKLIST_COMPLIANT)
def test_checklist_compliant_forms_pass_numeric_v9_and_dates(text):
    assert _check(text) == []


@pytest.mark.parametrize('text', CHECKLIST_MONTH_END_DATES)
def test_a_worked_out_month_end_comparison_date_passes_dates_v2(text):
    assert _check(text) == []
    assert [v['rule'] for v in _check(text.replace(' 30, ', ' 3, '))] == ['D1']  # an invented day still fails


def test_specifics_v11_adds_the_checklist_to_initial_and_regeneration_requests_only():
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_section_plan import AS_OF
    args = {**writer_args(), 'configuration': pool_configuration(),
            'repair_policy': REPAIR, 'as_of': AS_OF}
    assert writer.ADAPTIVE_V2_SPECIFICS_POLICY == writer.WRITER_SPECIFICS_POLICY == 'report-writer-specifics.v17'
    initial = writer.pool_writer_request(**args, specifics_policy='report-writer-specifics.v17')
    assert initial[0][0].content.endswith(writer.NUMERIC_CHECKLIST)
    regenerate = writer.pool_writer_request(**args, specifics_policy='report-writer-specifics.v17',
                                            repair_code='writer_schema_invalid')
    assert regenerate[0][0].content.endswith(writer.NUMERIC_CHECKLIST)
    patch = writer.pool_writer_request(**args, specifics_policy='report-writer-specifics.v17', repair_code='writer_numeric_invalid',
                                       initial_response=json.dumps(repair_input()))
    assert writer.NUMERIC_CHECKLIST not in patch[0][0].content


def test_specifics_v11_reserves_the_checklist_and_the_digit_name_hint_in_the_capacity_forecast():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from tests.test_report_source_first import _filing
    sources = (_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2><p>Pumps.</p>'),)
    options = dict(sources=sources, cutoff='2026-10-09T00:00:00.000000Z', configuration=pool_configuration(),
                   numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
                   report_scope_policy=notes_policy, writer_variant=V2, coverage_policy='report-section-coverage.v6',
                   repair_policy=REPAIR)
    adaptive = dict(options, capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY)
    old, old_capacity = writer.pool_capacity_forecast(**adaptive, specifics_policy=None)
    new, new_capacity = writer.pool_capacity_forecast(**adaptive, specifics_policy='report-writer-specifics.v17')
    # Without specifics, nothing of v11 is reserved: the checklist and the digit-name hint (#1101, for every issuer) add
    # their reserves beside the period guidance and as-of block.
    # #1398 (specifics v14): the figure lines and the depth block are reserved on their own beside them.
    reserve = (writer.PERIOD_RESERVE_BYTES + writer.CHECKLIST_RESERVE_BYTES + writer.DIGIT_RESERVE_BYTES
               + writer.FIGURE_RESERVE_BYTES + writer.DEPTH_RESERVE_BYTES)
    assert new - old == reserve
    assert old_capacity['pool_byte_limit'] - new_capacity['pool_byte_limit'] == reserve


def test_coverage_v3_reserves_its_rewrite_growth_in_the_capacity_forecast():
    # #1129: coverage's period rewrite can grow the plan; its growth is reserved twice, like the plan itself.
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_coverage import REWRITE_GROWTH_BYTES
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from tests.test_report_source_first import _filing
    sources = (_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2><p>Pumps.</p>'),)
    options = dict(sources=sources, cutoff='2026-10-09T00:00:00.000000Z', configuration=pool_configuration(),
                   numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
                   report_scope_policy=notes_policy, writer_variant=V2, repair_policy=REPAIR,
                   specifics_policy='report-writer-specifics.v17', capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY)
    plain, plain_capacity = writer.pool_capacity_forecast(**options, coverage_policy=None)
    covered, covered_capacity = writer.pool_capacity_forecast(**options, coverage_policy='report-section-coverage.v6')
    assert covered - plain == 2 * REWRITE_GROWTH_BYTES
    # #1292: the structure request always carries the area map, so its forecast does not depend on the policy.
    assert plain_capacity['pool_byte_limit'] - covered_capacity['pool_byte_limit'] == 2 * REWRITE_GROWTH_BYTES


def _dollar_check(text, evidence):
    # A stand-in numeric check: any sentence carrying a dollar sign fails.
    return [{'rule': 'N2', 'reason': 'stub'}] if '$' in text else []


@pytest.mark.parametrize('text,kept', [
    # #1163: a definite follower of a dropped sentence is a fragment ("The approval was made …").
    (f'The committee approved awards worth {SMALL_AMOUNT} on June 24 [P1]. The approval was made on June 24 [P1].', None),
    (f'The grants are restricted units [P1]. The grants vest on a {SMALL_AMOUNT} condition [P1]. '
     'The condition applies to three calendar years [P1].', None),
    # A self-contained sentence after a dropped one, and a definite sentence after a kept one, stay.
    (f'Surgery sales declined 1% [P1]. Vision sales were {SMALL_AMOUNT} [P1]. In the quarter, Orthopaedics sales grew 3% [P1].',
     'Surgery sales declined 1% [P1]. In the quarter, Orthopaedics sales grew 3% [P1].'),
    (f'Sales grew 5% [P1]. The increase reflects demand [P1]. Costs were {SMALL_AMOUNT} [P1].',
     'Sales grew 5% [P1]. The increase reflects demand [P1].'),
])
def test_withholding_v4_never_keeps_a_definite_follower_of_a_dropped_sentence(text, kept):
    from stock_mates.research.report_planner_led_writer import WITHHOLDING_POLICY, sentence_partial
    assert WITHHOLDING_POLICY == 'writer-claim-withholding.v6'
    partial = sentence_partial(text, ['P1'], '', _dollar_check)
    assert (partial and partial[0]) == kept


def test_repair_v9_names_its_policy_in_the_patch_and_the_withholding_cap_scales():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led_writer import WITHHOLDING_POLICY, withholding_cap
    assert [withholding_cap(WITHHOLDING_POLICY, n) for n in (1, 25, 49)] == [3, 4, 7]
    assert writer.NUMERIC_REPAIR_POLICY == REPAIR and writer.ADAPTIVE_REPAIR_POLICIES == {V2: REPAIR}
    assert writer.NUMERIC_REPAIR_POLICIES == {REPAIR}
    options = dict(configuration=pool_configuration(), repair_code='writer_numeric_invalid',
                   initial_response=json.dumps(repair_input()))
    patch = writer.pool_writer_request(**writer_args(), **options, repair_policy=REPAIR)
    # The patch payload names its policy once.
    assert json.loads(patch[0][1].content)['numeric_repair']['policy'] == REPAIR
    assert patch[0][1].content.count(REPAIR) == 1
