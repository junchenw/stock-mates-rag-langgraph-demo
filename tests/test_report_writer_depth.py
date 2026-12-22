"""report-writer-depth.v1 (#1398, owner D3 C): no claim limit of any number. The writer reads a soft depth target that
code derives from the research context and the structure plan; nothing is cut against it. The composed report records
the covered needs no delivered claim covers, with one visible line only for core sections. Replaces writer-claim-cap.v2."""
from copy import deepcopy
import json
import string

import pytest

from tests.plan_replies import as_context
from tests.test_report_pool_direct import direct
from tests.test_report_section_plan import AS_OF, V2, adaptive_value, candidate_output
from tests.synthetic_money import UNCITED_REVENUE_CLAIM

ARGS = dict(status_policy='report-status-freshness.v1', numeric_policy='numeric-claim-policy.v11', writer_variant=V2)
SECTIONS = ('economics', 'drivers', 'risks')


def tag(index):
    return string.ascii_lowercase[index // 26] + string.ascii_lowercase[index % 26]


def draft(counts):
    """A defect-free draft with the given claim count per plan section, in plan order; each claim is distinct."""
    value = candidate_output()
    base = value['claims'][0]
    value['claims'] = [{**base, 'section': section, 'text': f'Enterprise software contracts, note {tag(n)}. [P1]'}
                       for n, section in enumerate(s for s, k in zip(SECTIONS, counts) for _ in range(k))]
    for resolution in value['resolutions']:
        resolution['status'] = 'answered'
    return value


def arguments(**extra):
    brief, package = direct()
    return dict(context=as_context(brief, package), package=package, report_plan=adaptive_value(), **ARGS, **extra)


def parse(value, **options):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    return parse_pool_writer(json.dumps(value), **arguments(), **options)


@pytest.mark.parametrize('counts', [(30, 20, 16), (60, 50, 34)])  # 66 and 144 claims
def test_a_long_draft_is_delivered_in_full_with_no_cut(counts):
    value = draft(counts)
    result = parse(value)
    assert result['claims'] == value['claims'] and 'claim_cap' not in result['withholding']
    assert {r['status'] for r in result['resolutions']} == {'answered'}


def test_a_defect_in_any_claim_keeps_its_native_code():
    value = draft((60, 10, 10))
    value['claims'][69]['citation_ids'] = ['P999']
    with pytest.raises(ValueError, match='^writer_citation_invalid$'):
        parse(value)


def test_the_visible_limit_still_applies():
    from stock_mates.research.report_pool_direct_writer import VISIBLE_LIMIT, parse_pool_writer
    text = json.dumps(draft((30, 20, 16)))
    with pytest.raises(ValueError, match='^writer_schema_invalid$'):
        parse_pool_writer(text[:-1] + ' ' * VISIBLE_LIMIT + '}', **arguments())


def test_a_numeric_patch_reaches_claims_past_the_old_limit_and_ignores_ordinals_outside_the_draft():
    from stock_mates.research.report_pool_direct_writer import NUMERIC_REPAIR_POLICY, numeric_repair_items, parse_pool_writer
    value = draft((40, 20, 20))
    value['claims'][69]['text'] = UNCITED_REVENUE_CLAIM
    text = json.dumps(value)
    args = arguments(repair_policy=NUMERIC_REPAIR_POLICY)
    with pytest.raises(ValueError, match='^writer_numeric_invalid$'):
        parse_pool_writer(text, **args)
    assert 70 in {i['ordinal'] for i in numeric_repair_items(text, **args)['items']}
    patch = json.dumps({'items': [{'kind': 'claim', 'ordinal': 70, 'text': None, 'citation_ids': []},
                                  {'kind': 'claim', 'ordinal': 81, 'text': None, 'citation_ids': []}]})
    result = parse_pool_writer(patch, initial_response=text, allow_withholding=True, **args)
    assert [i['ordinal'] for i in result['withholding']['items']] == [70]
    assert [i['ordinal'] for i in result['withholding']['repair_ignored']] == [81]
    assert len(result['claims']) == 79


def test_no_schema_states_a_claim_count():
    from stock_mates.llm.anthropic_messages import transform_schema
    from stock_mates.research.report_pool_direct_writer import NumericRepairOutput, SectionWriterOutput
    claims = SectionWriterOutput.model_json_schema()['properties']['claims']
    assert 'maxItems' not in claims and claims['minItems'] == 1
    assert '64' not in json.dumps(transform_schema(SectionWriterOutput.model_json_schema())['properties']['claims'])
    repair = NumericRepairOutput.model_json_schema()
    assert 'maxItems' not in repair['properties']['items']
    assert 'maximum' not in repair['$defs']['NumericRepairItem']['properties']['ordinal']


def _request(**extra):
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.model_selection import pool_configuration
    messages, _, _ = writer.pool_writer_request(**arguments(), configuration=pool_configuration(),
        specifics_policy=writer.WRITER_SPECIFICS_POLICY, as_of=AS_OF, repair_policy=writer.NUMERIC_REPAIR_POLICY, **extra)
    return messages


def test_every_writer_request_carries_the_soft_depth_target():
    from stock_mates.research import report_pool_direct_writer as writer
    context, plan = arguments()['context'], adaptive_value()
    covered = writer.covered_needs(context, plan)
    planned = [n for s in plan['sections'] for n in s['needs']]
    assert covered and covered == [n for n in dict.fromkeys(planned) if context['evidence'].get(n)]
    expected = {'report_type': 'quarterly', 'covered_needs': len(covered), 'target_claims': 4 * len(covered),
                'meaning': writer.DEPTH_MEANING}
    initial = _request()
    assert json.loads(initial[-1].content)['report_depth'] == expected
    assert 'report_depth.target_claims is a soft whole-report target' in initial[0].content and '64 claims' not in initial[0].content
    patch = _request(repair_code='writer_numeric_invalid', initial_response=json.dumps(_numeric_draft()))
    assert json.loads(patch[-1].content)['report_depth'] == expected
    annual = {**AS_OF, 'newest_periodic_filing': {'form': '10-K', 'period_end': '2025-12-31'}}
    assert writer.report_depth(context, plan, annual)['report_type'] == 'annual'
    assert writer.report_depth(context, plan, {**AS_OF, 'newest_periodic_filing': None})['report_type'] is None


def _numeric_draft():
    value = candidate_output()
    value['claims'][0]['text'] = UNCITED_REVENUE_CLAIM
    return value


def test_the_forecast_reserves_the_depth_block():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.canonical import canonical_json_bytes_v1
    block = writer.report_depth(arguments()['context'], adaptive_value(), AS_OF)
    assert 2 * len(canonical_json_bytes_v1({**block, 'covered_needs': 999, 'target_claims': 3996})) <= writer.DEPTH_RESERVE_BYTES


def _plan_with(high):
    plan = deepcopy(adaptive_value())
    for section in plan['sections']:
        if section['id'] == 'risks':
            section['priority'] = 'high' if high else 'medium'
            section['needs'] = ['T1', 'T2']
    return plan


def test_the_depth_record_lists_covered_needs_without_a_claim_and_shows_a_line_only_for_high_priority_sections():
    from stock_mates.research.report_planner import StructureSection
    from stock_mates.research.report_pool_direct_writer import depth_record, not_covered_line
    context = deepcopy(arguments()['context'])
    context['needs'] += [dict(context['needs'][0], id='T2'), dict(context['needs'][0], id='T3')]
    context['evidence'].update(T2=['P1'], T3=['P1'])  # T3: evidence the structure plan placed in no section
    generated = {'claims': draft((2, 2, 0))['claims']}  # every claim names T1 only
    for high in (True, False):
        plan = _plan_with(high)
        risks = next(s for s in plan['sections'] if s['id'] == 'risks')
        StructureSection.model_validate({k: v for k, v in risks.items() if k in StructureSection.model_fields})  # schema-admitted
        record = depth_record(generated, context, plan)
        assert record['claims'] == 4 and record['covered_needs'] == ['T1', 'T2']
        assert record['without_claim'] == [{'need': 'T2', 'section': 'risks', 'priority': 'high' if high else 'medium'}]
        assert record['unplaced_with_evidence'] == ['T3']
        line = not_covered_line(record, plan)
        if high:
            assert line == ('Not covered in depth: the filings hold evidence for planned topics in '
                            f"{risks['title']}, but no validated claim covers them.")
        else:
            assert line is None
    claimed = {'claims': [{**generated['claims'][0], 'topic_ids': ['T2']}, *generated['claims']]}
    assert depth_record(claimed, context, _plan_with(True))['without_claim'] == []


def test_the_graph_delivers_a_long_report_and_its_receipt_replays_the_depth_record(tmp_path):
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from tests.test_report_planner_led_runtime import AdaptiveClient, run_v2
    client = AdaptiveClient(writer_outputs=[draft((30, 20, 16))])
    receipt, _, _ = run_v2(tmp_path, client)
    record = receipt.record
    assert [a['validation'] for a in record['writer_attempts']] == ['accepted']
    assert len(record['report']['claims']) == 66 and 'claim_cap' not in record['withholding']
    depth = record['report']['depth']
    assert depth['policy'] == 'report-writer-depth.v1' and depth['claims'] == 66
    assert verify_planner_receipt(receipt) == receipt
    changed = deepcopy(record)
    changed['report']['depth']['without_claim'] = []
    changed['report']['depth']['claims'] = 65
    with pytest.raises(ValueError):
        verify_planner_receipt(receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)}))


def test_v14_states_the_target_as_a_whole_report_target_not_a_per_need_quota():
    """#1398 v14: the gate-1 head writer read "about four claims for each planned need" as a quota, tagged one need per
    claim and piled depth on a few needs; v14 asks for breadth first and every answered need in topic_ids."""
    from stock_mates.research import report_pool_direct_writer as writer
    g = writer.SPECIFICS_GUIDANCE
    assert writer.WRITER_SPECIFICS_POLICY == 'report-writer-specifics.v17'
    assert 'not a quota per need' in g and 'about four claims for each planned need' not in g
    assert 'First give each planned need with evidence one claim, high-priority sections first, then add depth.' in g
    assert 'In topic_ids list every planned need a claim answers.' in g
    assert len(g.encode()) <= writer.ADAPTIVE_GUIDANCE_HEADROOM_BYTES
