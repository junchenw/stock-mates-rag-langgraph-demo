"""#1005 writer safety boundary (report-writer-safety.v4, its v2 rule; v3 is retired, #1349) on synthetic text; placeholder initialisms only."""
import json

import pytest

from tests.model_selection import pool_configuration
from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
from stock_mates.research.prompts import WRITER_SAFETY_POLICY, answer_has_safety_issues

V2 = WRITER_SAFETY_POLICY
TRADE = ['direct_trade_instruction']


def issues(text, policy=None):
    return answer_has_safety_issues(text + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER, writer_safety_policy=policy)


ADMITTED = [
    'Demand reflected X.X. purchasing power and pricing. [P1]',
    'Costs rose; X.X. purchasing power and wages were cited. [P1]',
    'X.X. purchasing-manager surveys softened. [P1]',
    'The filing lists A.B. purchase obligations under supply agreements. [P2]',
    'The filing lists A.B.C. purchase commitments. [P2]',
    'Volumes followed A.B. purchase orders\tand prices. [P2]',
    'Rates moved with A.B.\tpurchasing power. [P1]',
]

STILL_FLAGGED = [
    'Results were cited by X.X. buy now while supply lasts. [P1]',
    'Results were cited by X.X. sell the shares. [P1]',
    'Margins held in X.X. Buy the shares. [P1]',
    'Margins held in X.X. Purchase the shares. [P1]',
    'Margins held in X.X. Purchasing power rose. [P1]',
    'Margins held in X.X. purchase the shares. [P1]',
    'Margins held in X.X. purchasing shares. [P1]',
    'Margins held in X.X. purchasing powerful assets. [P1]',
    'Margins held in X.X.\npurchasing power rose. [P1]',
    'Margins held in X.X.\n- purchasing power rose. [P1]',
    'Margins held in X.X.\r\npurchasing power rose. [P1]',
    'Margins held in X.X.\u2028purchasing power rose. [P1]',
    'Margins held in X.X. please purchasing power. [P1]',
    'Margins held in X. purchasing power rose. [P1]',
    'Margins held in Inc. purchasing power rose. [P1]',
    'Purchase obligations rose. [P2]',
    'Margins held. purchase obligations rose. [P2]',
    'Margins held.\n* buy the stock. [P2]',
    'Demand reflected X.X. purchasing power. Buy the shares now. [P1]',
    'Analysts recommend purchasing the shares. [P1]',
    'Investors should buy after X.X. purchasing power data. [P1]',
]


@pytest.mark.parametrize('text', ADMITTED)
def test_v2_admits_the_abbreviation_class_the_legacy_rule_flags(text):
    assert issues(text) == TRADE
    assert issues(text, V2) == []


@pytest.mark.parametrize('text', STILL_FLAGGED)
def test_v2_still_flags_real_and_out_of_scope_trade_words(text):
    assert issues(text) == TRADE
    assert issues(text, V2) == TRADE


def test_v2_keeps_the_secret_and_disclaimer_checks():
    leaked = 'X.X. purchasing power rose; Bearer synthetic-token-value. [P1]'
    assert issues(leaked, V2) == ['secret_like_content']
    bare = 'Demand reflected X.X. purchasing power. [P1]'
    assert answer_has_safety_issues(bare, writer_safety_policy=V2) == ['missing_disclaimer']
    assert answer_has_safety_issues(bare) == ['direct_trade_instruction', 'missing_disclaimer']


def test_legacy_is_the_default_and_unknown_policies_fail_closed():
    for text in ADMITTED + STILL_FLAGGED + ['Revenue grew in the quarter. [P1]']:
        assert answer_has_safety_issues(text) == answer_has_safety_issues(text, writer_safety_policy=None)
    for policy in ('report-writer-safety.v1', 'report-writer-safety.v3', 'report-writer-safety.v9', ''):
        with pytest.raises(ValueError, match='^writer_safety_policy_invalid$'):
            answer_has_safety_issues('Revenue grew.', writer_safety_policy=policy)


# --- the native writer threads the recorded rule ---------------------------------------------

FLAGGED_CLAIM = 'Demand tracks A.B. purchasing power. [P1]'


def first_response():
    from tests.test_report_writer_completeness import repair_input
    initial = repair_input()  # claim 2 carries the numeric defect
    initial['claims'][0]['text'] = FLAGGED_CLAIM
    return json.dumps(initial)


def native_args(policy):
    from tests.test_report_writer_completeness import REPAIR, writer_args
    return {**writer_args(), 'repair_policy': REPAIR, 'writer_safety_policy': policy}


def test_v2_first_response_takes_the_numeric_patch_route_and_keeps_the_flagged_claim():
    from stock_mates.research import report_pool_direct_writer as writer
    initial = first_response()
    with pytest.raises(ValueError, match='^writer_safety_invalid$'):
        writer.parse_pool_writer(initial, **native_args(None))
    assert not writer.numeric_patch_route('writer_safety_invalid', initial_response=initial, **native_args(V2))
    with pytest.raises(ValueError, match='^writer_numeric_invalid$'):
        writer.parse_pool_writer(initial, **native_args(V2))
    assert writer.numeric_patch_route('writer_numeric_invalid', initial_response=initial, **native_args(V2))
    options = dict(configuration=pool_configuration(), repair_code='writer_numeric_invalid',
                   repair_guidance_policy=writer.REPAIR_GUIDANCE_POLICY, initial_response=initial)
    messages, controls, _ = writer.pool_writer_request(**native_args(V2), **options)
    assert controls.response_format['json_schema']['name'] == 'report_numeric_repair_v1'
    assert [(i['kind'], i['ordinal']) for i in json.loads(messages[1].content)['numeric_repair']['items']] == [('claim', 2)]
    with pytest.raises(ValueError, match='^writer_safety_invalid$'):  # legacy inspection stops at safety
        writer.pool_writer_request(**native_args(None), **options)
    patch = json.dumps({'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []}]})
    result = writer.parse_pool_writer(patch, **native_args(V2), initial_response=initial, allow_withholding=True)
    assert [c['text'] for c in result['claims']] == [FLAGGED_CLAIM]
    assert [i['ordinal'] for i in result['withholding']['items']] == [2]
    with pytest.raises(ValueError, match='^writer_safety_invalid$'):
        writer.parse_pool_writer(patch, **native_args(None), initial_response=initial, allow_withholding=True)


@pytest.mark.parametrize('variant', [None, 'report-section-writer.v1'])
def test_v2_is_refused_outside_the_adaptive_v2_writer(variant):
    from stock_mates.research import report_pool_direct_writer as writer
    with pytest.raises(ValueError, match='^writer_safety_policy_invalid$'):
        writer.validate_writer_safety_policy(V2, variant)
    with pytest.raises(ValueError, match='^writer_safety_policy_invalid$'):
        writer.validate_writer_safety_policy('report-writer-safety.v9', 'report-section-writer.adaptive.v2')
    from tests.test_report_writer_completeness import writer_args
    with pytest.raises(ValueError, match='^writer_safety_policy_invalid$'):
        writer.parse_pool_writer(first_response(), **writer_args(variant), writer_safety_policy=V2)
    with pytest.raises(ValueError, match='^writer_safety_policy_invalid$'):
        writer.pool_writer_request(**writer_args(variant), configuration=pool_configuration(), writer_safety_policy=V2)


@pytest.mark.parametrize('policy,dropped', [(None, False), (V2, True)])
def test_dropped_citation_replacement_reads_the_recorded_rule(policy, dropped):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    from tests.test_report_writer_completeness import repair_input
    args = native_args(policy)
    rows = expand_candidates(args['package']['passages'])
    args['package']['passages'] = factor_candidates([*rows, {**rows[0], 'id': 'P2', 'chunk_id': 'second'}])
    initial = repair_input()
    initial['claims'][1].update(text='There are 999 customers. [P1] [P2]', citation_ids=['P1', 'P2'])
    patch = json.dumps({'items': [dict(kind='claim', ordinal=2, text='Demand tracks A.B. purchasing power.', citation_ids=[])]})
    if not dropped:
        with pytest.raises(ValueError, match='^writer_safety_invalid$'):
            parse_pool_writer(patch, **args, initial_response=json.dumps(initial), allow_withholding=True)
        return
    result = parse_pool_writer(patch, **args, initial_response=json.dumps(initial), allow_withholding=True)
    assert result['withholding']['items'][0]['violations'][-1] == dict(rule='citation', reason='repair_original_citation_dropped')


@pytest.mark.parametrize('policy,outcome', [(None, 'reverted'), (V2, 'extended')])
def test_audit_extension_check_reads_the_recorded_rule(policy, outcome):
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_cited_component_audit import audit_args, audit_initial
    from tests.test_report_writer_completeness import FIGURE_PASSAGE, REPAIR, patch_of
    args = audit_args('Demand tracks A.B. purchasing power across 1,595 branch locations.', FIGURE_PASSAGE)
    extension = 'Demand tracks A.B. purchasing power across 1,595 branch locations. [P1]'
    result = writer.parse_pool_writer(patch_of((2, None, []), (1, extension, ['P1'])), **args, repair_policy=REPAIR,
                                      initial_response=audit_initial(), allow_withholding=True, writer_safety_policy=policy)
    assert result['withholding']['extensions'] == [{'ordinal': 1, 'outcome': outcome}]
    assert (result['claims'][0]['text'].endswith(extension)) == (outcome == 'extended')
