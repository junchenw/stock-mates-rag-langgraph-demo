"""#1432 A: the writer is told that a claim's section is one structure-plan section id exactly, never a question id.

About 4.8% of stored first drafts put claims under a question id (or its stem) of a section with two or more
questions, which raises writer_schema_invalid and, since the one repair is blind, fails about 1.2% of runs.
The fix is the section sentence in WRITER_SUFFIX (report-writer-specifics.v16); the validator stays fail-closed.
"""
import json

import pytest

from tests.model_selection import pool_configuration
from tests.plan_replies import as_context
from tests.test_report_pool_direct import direct
from tests.test_report_section_plan import AS_OF, V2, adaptive_value, candidate_output, validate_report_plan

SECTION_SENTENCE = ("Set each claim's section to one report_plan.sections id exactly; a question id is not a section "
                    "id, and a claim answering a question goes in that question's section. Never add sections.")


def _args():
    brief, package = direct()
    plan = validate_report_plan(adaptive_value(), package=package, writer_variant=V2)
    return dict(context=as_context(brief, package), package=package, status_policy='report-status-freshness.v1',
                numeric_policy='numeric-claim-policy.v11', writer_variant=V2, report_plan=plan)


def test_v15_suffix_states_the_exact_section_rule_and_drops_the_loose_wording():
    from stock_mates.research import report_pool_direct_writer as writer
    assert writer.WRITER_SPECIFICS_POLICY == 'report-writer-specifics.v17'
    assert SECTION_SENTENCE in writer.WRITER_SUFFIX
    assert 'Place each claim in a plan section' not in writer.WRITER_SUFFIX


@pytest.mark.parametrize('kind', ['draft', 'regeneration', 'patch'])
def test_every_writer_request_carries_the_section_rule_beside_the_plan_section_ids(kind):
    """The same suffix goes out on the first draft, the blind full regeneration and the numeric patch; the payload's
    report_plan carries the section ids the sentence points at."""
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_writer_completeness import REPAIR, repair_input
    args = {**_args(), 'configuration': pool_configuration(), 'repair_policy': REPAIR, 'as_of': AS_OF,
            'specifics_policy': writer.WRITER_SPECIFICS_POLICY}
    options = {'draft': {}, 'regeneration': {'repair_code': 'writer_schema_invalid'},
               'patch': {'repair_code': 'writer_numeric_invalid', 'initial_response': json.dumps(repair_input())}}[kind]
    messages, _controls, _raw = writer.pool_writer_request(**args, **options)
    assert SECTION_SENTENCE in messages[0].content
    assert [s['id'] for s in json.loads(messages[1].content)['report_plan']['sections']] == [
        s['id'] for s in args['report_plan']['sections']]


@pytest.mark.parametrize('section', ['economics-q', 'drivers-q', 'risk', 'performance'])
def test_a_claim_under_a_question_id_or_an_invented_section_is_still_refused(section):
    """Guard: the wording is the fix; the validator still refuses a section the plan lacks (no remapping in code)."""
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    value = candidate_output()
    assert parse_pool_writer(json.dumps(value), **_args())['claims'][0]['section'] == 'economics'
    value['claims'][0]['section'] = section
    with pytest.raises(ValueError, match='^writer_schema_invalid$'):
        parse_pool_writer(json.dumps(value), **_args())
