"""The structure stage's plan (#1292) and the section writer's contracts over synthetic frozen evidence."""
from copy import deepcopy
from tests.plan_replies import as_context
import json
import re

import pytest

from tests.model_selection import pool_configuration
from tests.test_report_pool_direct import direct
from tests.synthetic_money import MONEY_SECTION_TITLE, UNCITED_REVENUE_CLAIM, UNCITED_REVENUE_TOKEN


def plan_value():
    return {'sections': [dict(id=name, title=title, main_question='How does the business operate?',
        priority='high', needs=['T1'], rows=['P1'], expected_depth='brief',
        questions=[dict(id=name+'-q', question='How does the business operate?')])
        for name, title in [('economics','Business economics'),('drivers','Company drivers'),('risks','Material risks')]]}


def maximum_compact_plan():
    # Escaped quotes reach the prompt's per-field byte budgets at half the character limits.
    return {'sections':[dict(id='s'+chr(97+i)+'x'*14,title='"'*24,main_question='"'*56,
        priority='medium',expected_depth='standard',
        needs=[f'T{n}' for n in range(10+4*i,18+4*i)],rows=['P99996','P99997','P99998','P99999'],
        questions=[dict(id='q'+chr(97+i)+chr(97+j)+'x'*17,question='"'*56) for j in range(3)]) for i in range(8)]}


V2 = 'report-section-writer.adaptive.v2'


def _context():
    return direct()[0]


def parse_section_plan(text, *, package, period_month='September', period_noun='quarter', **_):
    """The structure stage's parse of one reply (report_planner.validate_structure) against the fixture context."""
    from stock_mates.research.report_planner import validate_structure
    return validate_structure(text, package=package, context=_context(), period_month=period_month,
                              period_noun=period_noun)


def validate_report_plan(value, *, package, rewrite_allowance=False, **_):
    """The derived plan's checks (report_planner.check_plan); report_structure_plan_invalid on any reason."""
    from stock_mates.research.report_planner import check_plan, context_need_ids
    value, reasons = check_plan(json.loads(json.dumps(value)), package=package, need_ids=context_need_ids(_context()),
                                rewrite_allowance=rewrite_allowance)
    if reasons:
        raise ValueError('report_structure_plan_invalid')
    return value


def validate_variant(variant, plan, *, package, status_policy, numeric_policy):
    from stock_mates.research.report_pool_direct_writer import validate_variant as writer_check
    return writer_check(variant, plan, context=_context(), package=package, status_policy=status_policy,
                        numeric_policy=numeric_policy)


def adaptive_value():
    """plan_value() with adaptive v2 core ids; the only readable section contract (#1052)."""
    value = plan_value()
    for section, core in zip(value['sections'], [('summary', 'economics'), ('drivers',), ('risks',)]):
        section['core'] = list(core)
    return value


def candidate_output():
    return dict(claims=[dict(section='economics',kind='fact',temporal='current_status',
        text='Enterprise software contracts. [P1]',citation_ids=['P1'],topic_ids=['T1'])],limitations=[],
        resolutions=[dict(section_id=s['id'],question_id=s['questions'][0]['id'],status='gap') for s in plan_value()['sections']])


def test_plan_and_writer_share_frozen_passages_and_status_contract():
    from stock_mates.research.report_pool_direct_writer import pool_writer_request, parse_pool_writer, PoolDirectConfiguration
    brief,package=direct(); plan=validate_report_plan(adaptive_value(),package=package,writer_variant=V2)
    args=dict(context=as_context(brief,package),package=package,status_policy='report-status-freshness.v1',numeric_policy='numeric-claim-policy.v11',
              writer_variant=V2,report_plan=plan)
    messages,controls,raw=pool_writer_request(configuration=pool_configuration(),**args)
    payload=json.loads(messages[-1].content)
    assert payload['report_plan']==plan
    assert 'Declare temporal' in messages[0].content
    parsed=parse_pool_writer(json.dumps(candidate_output()),**args)
    assert parsed['resolutions']==candidate_output()['resolutions']
    assert parsed['claims'][0]['section']=='economics'
    assert controls.max_completion_tokens==32768 and len(raw)<786432


@pytest.mark.parametrize('fault',['sections','duplicate','questions','unknown_citation','money','unsafe','overflow'])
def test_plan_rejects_invalid_or_unsupported_content(fault):
    _,package=direct(); value=adaptive_value()
    if fault=='sections':value['sections']=value['sections'][:2]
    if fault=='duplicate':value['sections'][1]['id']=value['sections'][0]['id']
    if fault=='questions':value['sections'][0]['questions']*=4
    if fault=='unknown_citation':value['sections'][0]['rows']=['P999']
    if fault=='money':value['sections'][0]['title']=MONEY_SECTION_TITLE
    if fault=='unsafe':
        value['sections'][0]['main_question']=value['sections'][0]['questions'][0]['question']='Buy the stock now.'
    if fault=='overflow':value['sections'][0]['title']='x'*8192
    assert validate_report_plan(adaptive_value(),package=package,writer_variant=V2)
    with pytest.raises(ValueError,match='report_structure_plan_invalid'):validate_report_plan(value,package=package,writer_variant=V2)


@pytest.mark.parametrize('fault',['section','missing_resolution','duplicate_resolution','free_text','temporal'])
def test_section_writer_rejects_bad_ids_and_resolutions(fault):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    brief,package=direct(); value=candidate_output()
    if fault=='section':value['claims'][0]['section']='invented'
    if fault=='missing_resolution':value['resolutions'].pop()
    if fault=='duplicate_resolution':value['resolutions'].append(value['resolutions'][0])
    if fault=='free_text':value['resolutions'][0]['explanation']='An unsupported statement'
    if fault=='temporal':value['claims'][0].pop('temporal')
    with pytest.raises(ValueError,match='writer_schema_invalid'):
        parse_pool_writer(json.dumps(value),context=as_context(brief,package),package=package,status_policy='report-status-freshness.v1',numeric_policy='numeric-claim-policy.v11',
                          writer_variant=V2,report_plan=adaptive_value())


def test_numeric_repair_can_leave_a_visible_section_gap():
    from stock_mates.research.report_planner_led_writer import compose_section_report
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    brief,package=direct(); value=candidate_output()
    value['claims'].append({**value['claims'][0],'section':'risks','text':UNCITED_REVENUE_CLAIM})
    generated=parse_pool_writer(json.dumps(value),context=as_context(brief,package),package=package,status_policy='report-status-freshness.v1',numeric_policy='numeric-claim-policy.v11',
        writer_variant=V2,report_plan=adaptive_value(),allow_withholding=True)
    assert len(generated['withholding']['items'])==1
    financial=dict(lines=['Verified financial line.'],evidence=[],selected={},target={})
    report=compose_section_report(generated=generated,package=package,financials=financial,report_plan=adaptive_value(),
                                  context=as_context(brief,package),metric_needs={})
    assert 'Material risks' in report['answer_text'] and 'No validated claims' in report['answer_text']
    assert 'Verified financial line.' in report['answer_text'] and UNCITED_REVENUE_TOKEN not in report['answer_text']


def test_candidate_prompt_uses_plan_section_names_consistently():
    from stock_mates.research.report_pool_direct_writer import pool_writer_request,PoolDirectConfiguration
    brief,package=direct()
    messages,_,_=pool_writer_request(context=as_context(brief,package),package=package,configuration=pool_configuration(),
        status_policy='report-status-freshness.v1',numeric_policy='numeric-claim-policy.v11',writer_variant=V2,report_plan=adaptive_value())
    assert 'claims in business or risks' not in messages[0].content
    assert 'claims in the supplied report_plan sections' in messages[0].content


def test_plan_prose_cannot_render_unknown_citations():
    _,package=direct();value=adaptive_value()
    value['sections'][0]['title']='Business economics [P999]'
    with pytest.raises(ValueError,match='report_structure_plan_invalid'):validate_report_plan(value,package=package,writer_variant=V2)


def test_unsafe_plan_regression_depends_on_safety_predicate(monkeypatch):
    from stock_mates.research import prompts
    _,package=direct();value=adaptive_value()
    value['sections'][0]['main_question']=value['sections'][0]['questions'][0]['question']='Buy the stock now.'
    with pytest.raises(ValueError,match='report_structure_plan_invalid'):
        validate_report_plan(value,package=package,writer_variant=V2)
    monkeypatch.setattr(prompts,'answer_has_safety_issues',lambda text:False)
    assert validate_report_plan(value,package=package,writer_variant=V2)==value


COVERAGE = 'report-section-coverage.v6'
AREAS = ('summary', 'economics', 'performance', 'liquidity', 'competition', 'risks', 'legal', 'outlook')


def coverage_wire(**areas):
    from tests.test_report_adaptive_sections import adaptive_plan
    value = adaptive_plan(wire=True)
    value['coverage'] = {a: {'status': 'gap', 'question_ids': []} for a in AREAS}
    value['coverage']['summary'] = {'status': 'planned', 'question_ids': ['risks-q']}
    value['coverage'].update(areas)
    return value


@pytest.mark.parametrize('case', ['valid', 'unknown_id', 'planned_without_ids', 'gap_with_ids', 'summary_gap',
                                  'duplicate_id', 'three_ids', 'missing_area', 'missing_economics',
                                  'missing_competition', 'competition_planned_without_ids'])
def test_coverage_map_contract_reorders_summary_first(case):
    """#1109: the map names 1-2 plan question IDs per planned area, gaps name none, the summary is always
    planned and its section moves first; anything else rejects the reply (report_structure_plan_invalid)."""
    _, package = direct()
    value = coverage_wire(legal={'status': 'planned', 'question_ids': ['drivers-q', 'economics-q']})
    policy, month = COVERAGE, 'September'
    if case == 'unknown_id': value['coverage']['legal']['question_ids'] = ['nope-q']
    if case == 'planned_without_ids': value['coverage']['legal']['question_ids'] = []
    if case == 'gap_with_ids': value['coverage']['outlook'] = {'status': 'gap', 'question_ids': ['risks-q']}
    if case == 'summary_gap': value['coverage']['summary'] = {'status': 'gap', 'question_ids': []}
    if case == 'duplicate_id': value['coverage']['legal']['question_ids'] = ['risks-q', 'risks-q']
    if case == 'three_ids': value['coverage']['legal']['question_ids'] = ['risks-q', 'drivers-q', 'economics-q']
    if case == 'missing_area': del value['coverage']['outlook']
    if case == 'missing_economics': del value['coverage']['economics']  # #1318
    if case == 'missing_competition': del value['coverage']['competition']
    if case == 'competition_planned_without_ids': value['coverage']['competition'] = {'status': 'planned', 'question_ids': []}
    if case != 'valid':
        with pytest.raises(ValueError, match='report_structure_plan_invalid'):
            parse_section_plan(json.dumps(value), package=package, writer_variant=V2, coverage_policy=policy,
                               period_month=month)
        return
    plan, coverage = parse_section_plan(json.dumps(value), package=package, writer_variant=V2, coverage_policy=policy,
                                        period_month=month)
    assert [s['id'] for s in plan['sections']] == ['risks', 'economics', 'drivers']
    assert coverage['legal'] == {'status': 'planned', 'question_ids': ['drivers-q', 'economics-q']}
    assert 'coverage' not in plan


def test_coverage_record_and_lines_are_attributed():
    from stock_mates.research.report_coverage import coverage_record, coverage_lines
    _, package = direct()
    plan, coverage = parse_section_plan(json.dumps(coverage_wire(legal={'status': 'planned', 'question_ids': ['drivers-q']})),
                                        package=package, writer_variant=V2, coverage_policy=COVERAGE,
                                        period_month='September')
    output = candidate_output()
    generated = {'claims': [dict(c, section='risks') for c in output['claims']], 'limitations': [],
                 'resolutions': [dict(section_id=s['id'], question_id=s['questions'][0]['id'],
                                      status='partial' if s['id'] == 'drivers' else 'answered') for s in plan['sections']]}
    record = coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, area_classes={})
    areas = {a['area']: a for a in record['areas']}
    assert record['policy'] == COVERAGE and list(areas) == list(AREAS)
    assert areas['summary']['section_claims'] == len(output['claims']) and areas['summary']['cited_forms'] == ['10-K']
    assert areas['legal'] == dict(area='legal', status='planned', question_ids=['drivers-q'], sections=['drivers'],
                                  writer_resolutions=['partial'], section_claims=0, cited_forms=[],
                                  evidence_rows={'count': 0, 'forms': []}, cited_by={'count': 0, 'forms': []})
    lines = dict(zip(AREAS, coverage_lines(record)))
    assert lines['summary'].startswith('Required coverage, Research summary: 1 planned question, the writer declared it answered; '
                               'its sections hold') and lines['summary'].endswith('citing the annual report.')
    # v6 (#1464): planned, but the pool held none of the legal rule's rows, so the line says so.
    assert lines['legal'] == ('Required coverage, Legal and regulatory matters: 1 planned question, the writer declared it partial; '
                        'its sections hold no validated claims. Evidence gap: the evidence pool held no passage the '
                        'legal area rule selects.')
    # The gap line states only what code counted (the earlier line only repeated the planner's gap).
    assert lines['outlook'] == ('Required coverage, Filing-stated outlook: the section planner planned no question for it, '
                        'and no validated claim is marked as an outlook statement.')


def test_maximal_coverage_plan_fits_the_response_limit():
    from stock_mates.research.report_planner import StructureReply, STRUCTURE_BYTES, STRUCTURE_ROWS
    secs = [{'id': ('s%d' % i).ljust(16, 'x'), 'title': 'T' * 48, 'priority': 'medium',
             'needs': [f'T{n}' for n in range(29, 37)], 'rows': [f'P{99999 - r}' for r in range(STRUCTURE_ROWS)],
             'expected_depth': 'standard', 'core': ['competition', 'performance'],
             'questions': [{'id': ('q%d%d' % (i, j)).ljust(20, 'y'), 'question': 'Q' * 112} for j in range(3)]}
            for i in range(8)]
    value = {'sections': secs, 'coverage': {a: {'status': 'planned', 'question_ids': ['q00'.ljust(20, 'y')] * 2}
                                            for a in AREAS}}
    StructureReply.model_validate(value)
    assert len(json.dumps(value, separators=(',', ':')).encode()) <= STRUCTURE_BYTES


@pytest.mark.parametrize('coverage,specifics,safety,valid', [
    (COVERAGE, 'report-writer-specifics.v17', 'report-writer-safety.v4', True),
    (None, 'report-writer-specifics.v17', 'report-writer-safety.v4', False),
    (COVERAGE, 'report-writer-specifics.v17', None, False),
    (COVERAGE, 'report-writer-specifics.v17', 'report-writer-safety.v2', False),
    (COVERAGE, 'report-writer-specifics.v17', 'report-writer-safety.v3', False),
    (COVERAGE, 'report-writer-specifics.v8', 'report-writer-safety.v4', False),
    ('report-section-coverage.v9', 'report-writer-specifics.v17', 'report-writer-safety.v4', False),
    ('report-section-coverage.v3', 'report-writer-specifics.v17', 'report-writer-safety.v4', False)])
def test_coverage_policy_triple(coverage, specifics, safety, valid):
    from stock_mates.research.report_coverage import validate_policy_triple
    if valid:
        validate_policy_triple(coverage, specifics, safety)
    else:
        with pytest.raises(ValueError, match='report_coverage_policy_invalid'):
            validate_policy_triple(coverage, specifics, safety)


@pytest.mark.parametrize('case', ['cited', 'rows_only', 'neither', 'no_class'])
def test_coverage_gap_lines_state_only_counted_facts(case):
    """#1109 slice 2: a gap line names the planner's gap plus exactly what code counted: pool rows of
    the area's class and the validated claims citing them (or, without a class, the claim rule)."""
    from stock_mates.research.report_coverage import coverage_record, coverage_lines
    from stock_mates.research.report_planner_led import expand_candidates
    _, package = direct()
    plan, coverage = parse_section_plan(json.dumps(coverage_wire()), package=package, writer_variant=V2,
                                        coverage_policy=COVERAGE, period_month='September')
    output = candidate_output()
    claims = [dict(c, section='risks') for c in output['claims']]
    passages = expand_candidates(package['passages'])
    cited = {i for c in claims for i in c['citation_ids']}
    pick = next(p for p in passages if p['id'] in cited) if case in ('cited', 'rows_only') else None
    if case == 'rows_only':
        claims = [c for c in claims if pick['id'] not in c['citation_ids']]
    classes = {pick['chunk_id']: 'legal'} if pick else {}
    generated = {'claims': claims, 'limitations': [],
                 'resolutions': [dict(section_id=s['id'], question_id=q['id'], status='answered')
                                 for s in plan['sections'] for q in s['questions']]}
    record = coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, policy=COVERAGE,
                             area_classes=classes)
    lines = dict(zip(AREAS, coverage_lines(record)))
    head = 'Required coverage, Legal and regulatory matters: the section planner planned no question for it'
    if case == 'cited':
        n = sum(1 for c in claims if pick['id'] in c['citation_ids'])
        assert lines['legal'].startswith(f"{head}; {n} validated claim") and 'passages the legal area rule selects (the annual report)' in lines['legal']
        # Forms come only from the area-class citations, never from the claim's other citations.
        legal = next(a for a in record['areas'] if a['area'] == 'legal')
        assert legal['cited_by']['forms'] == [pick['form']]
    elif case == 'rows_only':
        assert lines['legal'] == (f'{head}; the evidence pool held 1 passage the legal area rule selects '
                                  '(the annual report), and no validated claim cites them.')
    elif case == 'neither':
        assert lines['legal'].startswith(f'{head}, and the evidence pool held no passage the legal area rule selects (')
    else:
        assert lines['outlook'] == ('Required coverage, Filing-stated outlook: the section planner planned no question '
                                    'for it, and no validated claim is marked as an outlook statement.')
    with pytest.raises(ValueError):
        coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, policy=COVERAGE)


def test_economics_and_competition_are_validated_areas_tied_to_cored_sections():
    """#1318: business economics and competitive position are required areas like the others (a planned question or a
    visible gap). Their claims are those in sections the plan files under that core ID, as for performance."""
    from stock_mates.research.report_coverage import coverage_record, coverage_lines, LABELS
    _, package = direct()
    value = coverage_wire(economics={'status': 'planned', 'question_ids': ['economics-q']})
    plan, coverage = parse_section_plan(json.dumps(value), package=package, writer_variant=V2, coverage_policy=COVERAGE,
                                        period_month='September')
    assert coverage['economics'] == {'status': 'planned', 'question_ids': ['economics-q']}
    assert coverage['competition'] == {'status': 'gap', 'question_ids': []}
    claims = [dict(c, section='economics') for c in candidate_output()['claims']]
    generated = {'claims': claims, 'limitations': [],
                 'resolutions': [dict(section_id=s['id'], question_id=q['id'], status='answered')
                                 for s in plan['sections'] for q in s['questions']]}
    record = coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, area_classes={})
    areas = {a['area']: a for a in record['areas']}
    assert [a['area'] for a in record['areas']] == list(AREAS)
    assert areas['economics']['cited_by']['count'] == len(claims) and areas['economics']['evidence_rows'] is None
    assert areas['competition']['cited_by'] == {'count': 0, 'forms': []}
    lines = dict(zip(AREAS, coverage_lines(record)))
    assert LABELS['economics'] == 'Business economics' and LABELS['competition'] == 'Competitive position'
    assert lines['economics'].startswith('Required coverage, Business economics: 1 planned question, the writer '
                                         'declared it answered; its sections hold')
    assert lines['competition'] == ('Required coverage, Competitive position: the section planner planned no question '
                                    'for it, and no validated claim sits in a section the plan files under '
                                    'competition.')
    # A competition gap with claims in a competition-cored section counts them, as performance does.
    plan = {**plan, 'sections': [{**s, 'core': ['competition']} if s['id'] == 'economics' else s
                                 for s in plan['sections']]}
    record = coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, area_classes={})
    line = dict(zip(AREAS, coverage_lines(record)))['competition']
    assert line.startswith('Required coverage, Competitive position: the section planner planned no question for it; '
                           f'{len(claims)} validated claim') and 'files under competition (' in line


def test_structure_prompt_defines_economics_and_competition_coverage():
    """#1318: the required-area sentence names both areas and what addresses them; a label alone is not coverage."""
    from stock_mates.research.report_planner import STRUCTURE
    text = ' '.join(STRUCTURE.split())
    required = text[text.index('Required coverage areas'):]
    assert 'economics (' in required and 'competition (' in required
    assert 'addresses economics' in required and 'addresses competition' in required


def test_coverage_cited_forms_come_only_from_area_class_citations():
    """A claim citing a legal-class annual passage and an unclassed quarterly passage names only the annual report."""
    from stock_mates.research.report_coverage import coverage_record, coverage_lines
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    _, package = direct()
    rows = expand_candidates(package['passages'])
    first = rows[0]
    quarterly = {**first, 'id': 'P99', 'chunk_id': 'q' * 64, 'form': '10-Q'}
    package = {**package, 'passages': factor_candidates([*rows, quarterly])}
    plan, coverage = parse_section_plan(json.dumps(coverage_wire()), package=package, writer_variant=V2,
                                        coverage_policy=COVERAGE, period_month='September')
    claim = dict(candidate_output()['claims'][0], section='risks', citation_ids=[first['id'], 'P99'])
    generated = {'claims': [claim], 'limitations': [],
                 'resolutions': [dict(section_id=s['id'], question_id=q['id'], status='answered')
                                 for s in plan['sections'] for q in s['questions']]}
    record = coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, policy=COVERAGE,
                             area_classes={first['chunk_id']: 'legal'})
    legal = next(a for a in record['areas'] if a['area'] == 'legal')
    assert legal['cited_by'] == {'count': 1, 'forms': [first['form']]} and first['form'] == '10-K'
    line = dict(zip(AREAS, coverage_lines(record)))['legal']
    assert line.endswith('1 validated claim cites passages the legal area rule selects (the annual report).')


COVERAGE_V3 = COVERAGE
AS_OF = {'date': '2026-10-09', 'meaning': 'report as-of date (evidence cutoff); not a reporting period and not evidence',
         'newest_periodic_filing': {'form': '10-Q', 'period_end': '2026-09-30'}, 'verified_figures_period_end': '2026-06-30'}


@pytest.mark.parametrize('text,expected', [
    ('Latest quarter performance', 'Quarter ended in September performance'),
    ('What drove the latest quarter results?', 'What drove the quarter ended in September results?'),
    ("How did the most recent quarter's margins move?", "How did the quarter ended in September's margins move?"),
    ('Current-quarter demand and the latest fiscal quarter', 'Quarter ended in September demand and the quarter ended in September'),
    ('Latest quarterly report themes', 'Latest quarterly report themes'),
    ('Fiscal year results', 'Fiscal year results'),
    # Q17: a fixed modifier between, and "period" as well as "quarter".
    ('Latest supplied quarter\u2019s revenue mix', 'Quarter ended in September\u2019s revenue mix'),
    ('Latest supplied quarter and half-year revenue', 'Quarter ended in September and half-year revenue'),
    ('Latest-period operating performance', 'Period ended in September operating performance'),
    ('How did the most recently reported quarter compare?', 'How did the quarter ended in September compare?'),
    ('The current fiscal period', 'The period ended in September'),
    ('Recent quarters and quarterly trends', 'Recent quarters and quarterly trends'),
    # Q21 A: a modifier then another noun; annual, 10-K and fiscal-year phrases stay.
    ('Latest reported performance', 'Quarter ended in September performance'),
    ('What do the latest supplied results show?', 'What do the quarter ended in September results show?'),
    ('Most recently reported margins', 'Quarter ended in September margins'),
    ('Current available liquidity', 'Quarter ended in September liquidity'),
    ('Latest reported quarterly results', 'Quarter ended in September results'),
    ('Latest reported quarter results', 'Quarter ended in September results'),
    ('Latest reported annual results', 'Latest reported annual results'),
    ('The latest supplied 10-K risk factors', 'The latest supplied 10-K risk factors'),
    ('The latest reported Form 10-K', 'The latest reported Form 10-K'),
    ('Latest reported fiscal year', 'Latest reported fiscal year'),
    ('Latest filed results', 'Latest filed results'),
    # Q22 A: "disclosed", and a bare adjective before period-sense nouns only.
    ('Company profile, latest disclosed results and risks', 'Company profile, quarter ended in September results and risks'),
    ('Business, latest results and position', 'Business, quarter ended in September results and position'),
    ('Latest performance', 'Quarter ended in September performance'),
    ('Current margins and trends', 'Quarter ended in September margins and trends'),
    ('What does the latest filing state?', 'What does the latest filing state?'),
    ('Recent performance', 'Recent performance'),
    ('Latest annual results', 'Latest annual results'),
])
def test_coverage_v3_rewrites_period_phrases(text, expected):
    from stock_mates.research.report_coverage import rewrite_period_text, REWRITTEN, REWRITE_GROWTH
    assert rewrite_period_text(text, 'September') == expected
    # Every occurrence grows by at most the allowance the internal check discounts.
    assert len(expected) - len(text) <= REWRITE_GROWTH * len(REWRITTEN.findall(expected))
    # Idempotent: replay of an already rewritten text changes nothing.
    assert rewrite_period_text(expected, 'September') == expected


def test_coverage_v3_latest_results_name_the_fiscal_year_when_the_newest_filing_is_a_10k():
    """Annual path: "latest results" are the 10-K's fiscal year, never a quarter; quarter phrases keep their noun."""
    from stock_mates.research.report_coverage import rewrite_period_text, period_noun, REWRITTEN, REWRITE_GROWTH
    assert period_noun([{'form': '10-Q', 'report_date': '2025-06-28'}, {'form': '10-K', 'report_date': '2025-09-27'}]) == 'year'
    assert period_noun([{'form': '10-K', 'report_date': '2025-12-31'}, {'form': '10-Q', 'report_date': '2026-09-30'}]) == 'quarter'
    for text, expected in [('Business, latest results and position', 'Business, year ended in December results and position'),
                           ('Latest reported performance', 'Year ended in December performance'),
                           ('Latest quarter performance', 'Quarter ended in December performance'),
                           ('Latest annual results', 'Latest annual results')]:
        got = rewrite_period_text(text, 'December', 'year')
        assert got == expected and len(got) - len(text) <= REWRITE_GROWTH * max(1, len(REWRITTEN.findall(got)))


def test_coverage_v3_period_month_is_the_newest_original_filing():
    from stock_mates.research.report_coverage import period_month
    assert period_month([{'form': '10-K', 'report_date': '2025-12-31'}, {'form': '10-Q', 'report_date': '2026-09-30'},
                         {'form': '10-Q', 'report_date': '2026-06-30'}]) == 'September'
    # A 10-K newer than every 10-Q: its last quarter ends in its year-end month.
    assert period_month([{'form': '10-Q', 'report_date': '2025-06-28'}, {'form': '10-K', 'report_date': '2025-09-27'}]) == 'September'
    with pytest.raises(ValueError, match='report_plan_invalid'):
        period_month([])


def v3_wire():
    value = coverage_wire()
    section = value['sections'][0]
    section['title'] = 'Latest quarter performance'
    # 108 characters: the rewrite takes it to 120, past the 112 wire limit.
    section['questions'][0]['question'] = ('What drove the latest quarter results and how did the company describe '
                                           'its demand outlook in the filing?')
    return value


def test_coverage_v3_rewrites_at_parse_and_the_writer_accepts_the_longer_plan():
    _, package = direct()
    wire = v3_wire()
    assert len(wire['sections'][0]['questions'][0]['question']) <= 112
    plan, _ = parse_section_plan(json.dumps(wire), package=package, writer_variant=V2, coverage_policy=COVERAGE_V3,
                                 period_month='September')
    section = next(s for s in plan['sections'] if s['title'].startswith('Quarter ended'))
    assert section['title'] == 'Quarter ended in September performance'
    assert len(section['main_question']) > 112 and section['main_question'] == section['questions'][0]['question']
    assert validate_variant(V2, plan, package=package, status_policy='report-status-freshness.v1',
                            numeric_policy='numeric-claim-policy.v11') == plan
    # Without the allowance the strict internal limits still apply (v2 and every other caller unchanged).
    with pytest.raises(ValueError, match='report_structure_plan_invalid'):
        validate_report_plan(plan, package=package, writer_variant=V2)
    # The allowance never admits text longer than the rewrite can produce.
    padded = deepcopy(plan)
    padded['sections'][0]['title'] = 'Quarter ended in September ' + 'x' * 42  # 69 - 20 > 48
    with pytest.raises(ValueError, match='report_structure_plan_invalid'):
        validate_report_plan(padded, package=package, writer_variant=V2, rewrite_allowance=True)


@pytest.mark.parametrize('month,noun', [('May', 'quarter'), ('March', 'year'), ('May', 'year'), ('September', 'quarter')])
def test_coverage_v3_short_months_never_reject_a_plan_at_the_wire_limit(month, noun):
    """Review blocker: the length allowance holds for every month and noun, including a bare title."""
    _, package = direct()
    wire = coverage_wire()
    section = wire['sections'][0]
    section['title'] = 'Latest quarter'
    question = 'What drove the latest results and the latest period, and how did the company describe demand?'
    section['questions'][0]['question'] = (question + ' ' + 'y' * 112)[:112]
    plan, _ = parse_section_plan(json.dumps(wire), package=package, writer_variant=V2, coverage_policy=COVERAGE_V3,
                                 period_month=month, period_noun=noun)
    rewritten = next(s for s in plan['sections'] if s['id'] == section['id'])
    assert rewritten['title'] == f'Quarter ended in {month}' and 'atest' not in json.dumps(rewritten)
    assert validate_variant(V2, plan, package=package, status_policy='report-status-freshness.v1',
                            numeric_policy='numeric-claim-policy.v11') == plan


def test_coverage_v3_needs_its_month():
    _, package = direct()
    wire = v3_wire()
    wire['sections'][0]['questions'][0]['question'] = 'What drove the latest quarter results?'
    for policy, month in ((COVERAGE_V3, None),):
        with pytest.raises(ValueError, match='report_structure_plan_invalid'):
            parse_section_plan(json.dumps(wire), package=package, writer_variant=V2, coverage_policy=policy,
                               period_month=month)


def test_coverage_v3_structure_payload_carries_the_report_as_of_date():
    """#1129 Q15: the structure request carries the as-of block; the block is validated."""
    from stock_mates.research import report_planner as rp
    from stock_mates.research.report_pool_direct_writer import AS_OF_RESERVE_BYTES
    context, package = direct()
    config = pool_configuration()
    messages, _ = rp.structure_request(context, package, AS_OF, config)
    assert json.loads(messages[1].content)['report_as_of'] == AS_OF
    assert 'report_as_of' in messages[0].content and 'never write the latest' in messages[0].content
    # Q22 A: the area wording never suggests latest results or a latest period.
    assert 'latest results' not in rp.STRUCTURE and 'latest-period' not in rp.STRUCTURE
    assert AS_OF_RESERVE_BYTES >= 2 * len(json.dumps(AS_OF))
    for as_of in (None, {**AS_OF, 'date': '2026-10-09T00:00:00Z'}, {**AS_OF, 'extra': 1}):
        with pytest.raises(ValueError):
            rp.structure_request(context, package, as_of, config)


def test_as_of_block_states_the_newest_filing_and_the_figures_period():
    from stock_mates.research.report_pool_direct_writer import as_of_payload
    filings = [{'form': '10-K', 'report_date': '2025-12-31'}, {'form': '10-Q', 'report_date': '2026-09-30'},
               {'form': '10-Q', 'report_date': '2026-06-30'}]
    stale = as_of_payload('2026-10-09T00:00:00.000000Z', filings, {'period_start': '2026-04-01', 'period_end': '2026-06-30'})
    assert stale == AS_OF
    assert as_of_payload('2026-10-09T00:00:00.000000Z', filings, None)['verified_figures_period_end'] is None
    assert as_of_payload('2026-10-09T00:00:00.000000Z', [], None)['newest_periodic_filing'] is None


def test_coverage_v3_record_keeps_its_policy():
    from stock_mates.research.report_coverage import coverage_record, coverage_lines
    _, package = direct()
    plan, coverage = parse_section_plan(json.dumps(coverage_wire()), package=package, writer_variant=V2,
                                        coverage_policy=COVERAGE_V3, period_month='September')
    output = candidate_output()
    generated = {'claims': [dict(c, section='risks') for c in output['claims']], 'limitations': [],
                 'resolutions': [dict(section_id=s['id'], question_id=s['questions'][0]['id'], status='answered')
                                 for s in plan['sections']]}
    record = coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, policy=COVERAGE_V3,
                             area_classes={})
    assert record['policy'] == COVERAGE_V3 and all('cited_by' in a for a in record['areas'])
    lines = coverage_lines(record)
    assert any('the evidence pool held no passage' in line for line in lines)
    # Q19: v3 renames the code-written performance label.
    assert any(line.startswith('Required coverage, Performance in the periods covered:') for line in lines)
    assert not any('Latest-period' in line for line in lines)


# ---------------------------------------------------------------- the research context at the writer (#1292)

def _writer_args(context, package):
    return dict(context=context, package=package, status_policy='report-status-freshness.v1',
                numeric_policy='numeric-claim-policy.v11', writer_variant=V2, report_plan=adaptive_value())


def _rich_context():
    context, package = direct()
    context = deepcopy(context)
    context['needs'].append({'id': 'T2', 'kind': 'metric', 'text': 'Quarter revenue', 'entry': 'Revenues'})
    context['evidence']['T2'] = []
    context['printed'] = ['T2']
    context['company'] = {'business': [{'text': 'Revenue grew 47 percent to a record.', 'form': '10-K'}]}
    return context, package


def test_the_writer_reads_the_structure_stages_context_less_the_company_view():
    from stock_mates.research.report_planner import structure_request, writer_context
    from stock_mates.research.report_pool_direct_writer import pool_writer_request
    context, package = _rich_context()
    structure, _ = structure_request(context, package, AS_OF, pool_configuration())
    writer, _, _ = pool_writer_request(configuration=pool_configuration(), **_writer_args(writer_context(context), package),
                                       specifics_policy='report-writer-specifics.v17', as_of=AS_OF,
                                       writer_safety_policy='report-writer-safety.v4')
    from stock_mates.research.canonical import canonical_json_bytes_v1
    sent = [canonical_json_bytes_v1(json.loads(m[1].content)['CONTEXT_ONLY_NOT_EVIDENCE']) for m in (structure, writer)]
    assert sent[0] == canonical_json_bytes_v1(context)
    assert sent[1] == canonical_json_bytes_v1({k: v for k, v in context.items() if k != 'company'})
    assert 'Revenue grew 47 percent' not in writer[1].content
    assert 'brief' not in json.loads(writer[1].content)
    assert 'organization only, never as evidence' in writer[0].content


@pytest.mark.parametrize('claim,code', [
    # A number only the context states is never supported: the numeric rule reads cited passages only.
    ({'text': 'Revenue grew 47 percent. [P1]'}, 'writer_numeric_invalid'),
    # A need ID is not a citation: only passage aliases are.
    ({'text': 'Quarter revenue is printed below. [T2]', 'citation_ids': ['T2']}, 'writer_citation_invalid'),
    ({'topic_ids': ['T9']}, 'writer_topic_invalid'),
])
def test_context_text_and_need_ids_never_support_or_widen_a_claim(claim, code):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    context, package = _rich_context()
    value = candidate_output()
    value['claims'][0].update(claim)
    with pytest.raises(ValueError, match=f'^{code}$'):
        parse_pool_writer(json.dumps(value), **_writer_args(context, package))


def test_a_claim_may_name_any_need_id_of_the_context_including_a_pick_need():
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    context, package = _rich_context()
    value = candidate_output()
    value['claims'][0]['topic_ids'] = ['T1', 'T2']
    assert parse_pool_writer(json.dumps(value), **_writer_args(context, package))['claims'][0]['topic_ids'] == ['T1', 'T2']


def test_pick_lines_go_under_the_first_section_listing_their_metric_need_else_trail():
    from stock_mates.research.report_planner_led_writer import pick_line_sections
    plan = adaptive_value()
    plan['sections'][1]['needs'] = ['T4']
    plan['sections'][2]['needs'] = ['T4']
    picked = {'lines': ['Line A.', 'Line B.'], 'evidence': [{'figure_id': 'f1'}, {'figure_id': 'f2'}]}
    placed = pick_line_sections(picked, report_plan=plan, metric_needs={'f1': 'T4', 'f2': 'T5'})
    assert placed == {'drivers': ['Line A.'], None: ['Line B.']}
    assert pick_line_sections({'lines': [], 'evidence': []}, report_plan=plan, metric_needs={}) == {}


@pytest.mark.parametrize('case', ['no_rows_no_claims', 'no_rows_with_claims', 'rows_no_claims'])
def test_v6_planned_area_names_an_empty_rule_only_when_it_holds_no_claim(case):
    """#1464: a planned class-backed area whose sections hold no validated claim and whose pool held none of its rule
    rows says so; an area answered from other rows, or one whose rule found rows, prints nothing more (no false gap)."""
    from stock_mates.research.report_coverage import coverage_record, coverage_lines
    from stock_mates.research.report_planner_led import expand_candidates
    _, package = direct()
    value = coverage_wire(legal={'status': 'planned', 'question_ids': ['drivers-q']})
    plan, coverage = parse_section_plan(json.dumps(value), package=package, writer_variant=V2, coverage_policy=COVERAGE,
                                        period_month='September')
    passages = expand_candidates(package['passages'])
    classes = {passages[0]['chunk_id']: 'legal'} if case == 'rows_no_claims' else {}
    claims = ([dict(c, section='drivers') for c in candidate_output()['claims']]
              if case == 'no_rows_with_claims' else [])
    generated = {'claims': claims, 'limitations': [],
                 'resolutions': [dict(section_id=s['id'], question_id=q['id'], status='answered')
                                 for s in plan['sections'] for q in s['questions']]}
    record = coverage_record(coverage=coverage, plan=plan, generated=generated, package=package, area_classes=classes)
    line = dict(zip(AREAS, coverage_lines(record)))['legal']
    gap = ' Evidence gap: the evidence pool held no passage the legal area rule selects.'
    assert line.endswith(gap) is (case == 'no_rows_no_claims')
    assert 'Evidence gap' not in line or case == 'no_rows_no_claims'
