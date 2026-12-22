"""Native adaptive lifecycle over synthetic evidence, with no provider access."""
from copy import deepcopy
from tests.plan_replies import as_context
import json
from pathlib import Path

import pytest
from tests.model_selection import pool_configuration
from tests.report_run_helpers import generate_report

from tests.test_report_pool_direct import direct
from tests.test_report_section_plan import plan_value, candidate_output
from tests.test_report_pool_direct_product import product_fixture
from stock_mates.research.report_coverage import AREAS
from tests.synthetic_money import UNCITED_REVENUE_CLAIM, UNCITED_REVENUE_TOKEN

VARIANT = 'report-section-writer.adaptive.v2'


def adaptive_plan(*, wire=False):
    value = plan_value()
    for section, core in zip(value['sections'], [('summary', 'economics'), ('drivers',), ('risks',)]):
        section['core'] = list(core)
        if wire:
            section.pop('main_question')
    return value


def with_coverage(value, schema):
    """Add a default required-area map when the request schema asks for one (#1109): the summary
    names the first section's first question and every other area is a gap."""
    if 'coverage' in schema['properties'] and 'coverage' not in value:
        first = value['sections'][0]['questions'][0]['id']
        value = {**value, 'coverage': {area: ({'status': 'planned', 'question_ids': [first]} if area == 'summary'
                                              else {'status': 'gap', 'question_ids': []})
                                       for area in AREAS}}
    return value


@pytest.mark.parametrize('variant,numeric', [(VARIANT, 'v7'), ('report-section-writer.v1', 'v8'),
    ('report-section-writer.compact.v1', 'v8'), ('report-section-writer.single-question.v1', 'v8')])
def test_variant_numeric_binding(variant, numeric):
    from stock_mates.research.report_pool_direct_writer import validate_variant
    context, package = direct()
    with pytest.raises(ValueError, match='writer_variant_invalid'):
        validate_variant(variant, adaptive_plan() if variant == VARIANT else plan_value(), context=context, package=package,
            status_policy='report-status-freshness.v1', numeric_policy='numeric-claim-policy.' + numeric)


def test_adaptive_composition_preserves_questions_kinds_and_gaps():
    from stock_mates.research.report_planner_led_writer import compose_section_report
    context, package = direct(); output = candidate_output()
    output['limitations'] = ['Narrative sources remain limited.']
    report = compose_section_report(generated=output, package=package,
        financials=dict(lines=['Verified financial line.'], evidence=[], selected={}, target={}),
        report_plan=adaptive_plan(), context=context, metric_needs={})
    assert 'How does the business operate? — writer-declared gap' in report['answer_text']
    assert 'Fact: Enterprise software contracts.' in report['answer_text']
    assert 'No validated claims; evidence gap remains.' in report['answer_text']
    assert 'Narrative evidence only' in report['limitations'][0]


def run_adaptive(tmp_path, *, status='answered', fault=None, output=None, plan=None, day=10, via_post=False,
                 variant=None, writer_outputs=None, producer_options=None, source=None, client=None):
    from datetime import datetime, timezone
    from tests.test_report_pool_direct_product import product_fixture
    from tests.test_report_planner_led_runtime import AdaptiveClient, V2
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports

    engine, factory, build, directory, _ = product_fixture(tmp_path, source=source)
    client = client or AdaptiveClient(status=status, fault=fault, output=output, plan=plan, writer_outputs=writer_outputs)
    try:
        producer = ProductPlannerLedReports(session_factory=factory, client=client, receipt_directory=directory,
            repository_root=Path(__file__).resolve().parents[1], build_id=build, report_section_policy=variant or V2,
            **{'configuration': pool_configuration(), **(producer_options or {})})
        if via_post:
            from stock_mates.workbench.dependencies import WorkbenchDependencies
            from stock_mates.workbench.app import create_app
            from tests.test_workbench_api import _endpoint
            deps = WorkbenchDependencies(session_factory=factory, engine=engine, planner_led_runner=producer, clock=lambda: datetime(2026, 10, day, tzinfo=timezone.utc))
            app = create_app(deps, serve_spa=False, enabled_features=frozenset({'qa'}))
            generate_report(app, 'AAPL')
        return producer.generate('AAPL', clock=lambda: datetime(2026, 10, day, tzinfo=timezone.utc)), client, directory
    finally:
        engine.dispose()


@pytest.mark.parametrize('status', ['answered', 'partial', 'conflicting', 'gap'])
def test_native_adaptive_lifecycle(tmp_path, status):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt, load_planner_receipt, native_saved_report
    receipt, client, directory = run_adaptive(tmp_path, status=status)
    record = receipt.record
    assert record['report_section_policy'] == 'report-section-writer.adaptive.v2'
    assert record['plan']['structure']['plan'] == adaptive_plan()
    # #1290, #1292: the planner's research and structure calls, then the writer.
    assert record['accounting']['calls'] == 4 and len(client.calls) == 3 and len(client.analysis_calls) == 1
    assert record['saved_report'] == native_saved_report(record)
    assert 'writer-declared ' + status in record['report']['answer_text']
    assert record['report']['claims'][0]['kind'] == 'fact'
    assert record['report']['claims'][0]['temporal'] == 'current_status'
    assert verify_planner_receipt(receipt) == load_planner_receipt(next(directory.glob('*.json')))
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    view = planner_led_report_view(receipt)
    assert view.schema_version == 'company-report-view.v2'
    assert [s.section_id for s in view.sections] == ['economics', 'drivers', 'risks']
    assert view.sections[0].questions[0].question == 'How does the business operate?'
    assert view.sections[0].questions[0].declared_status == status
    assert view.outputs[0].kind == 'fact' and view.outputs[0].temporal == 'current_status'
    assert {o.obligation_id: o.status for o in view.obligations} == dict(summary='mapped_supported',
        economics='mapped_supported', performance='not_planned', drivers='omitted',
        competition='not_planned', risks='omitted', revenue='mapped_supported', net_income='mapped_supported')
    assert all(o.section_id is None for o in view.outputs[1:])


def test_adaptive_capacity_failure_precedes_dispatch(tmp_path, monkeypatch):
    from stock_mates.research import report_planner
    monkeypatch.setattr(report_planner, 'structure_forecast_extra', lambda *_: 786433)
    with pytest.raises(ValueError, match='report_structure_plan_capacity'):
        run_adaptive(tmp_path)
    from tests.test_report_pool_direct_product import report_entries
    assert not report_entries(tmp_path / 'receipts')


def test_native_adaptive_records_prospective_capacity(tmp_path):
    receipt, _, directory = run_adaptive(tmp_path)
    capacity = receipt.record['capacity']
    assert (capacity['policy'], capacity['model_profile']) == ('report-adaptive-capacity.v3', 'gpt-6-luna')
    assert capacity['guidance_headroom_bytes'] == 4096
    assert 0 < capacity['pool_byte_limit'] <= 655360
    assert capacity['section_plan_request_bytes'] <= 786432
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    verify_planner_receipt(receipt)


@pytest.mark.parametrize('field,value', [('policy','unknown'),('pool_byte_limit',655360),
    ('pool_byte_limit',True),('guidance_headroom_bytes',0),('guidance_headroom_bytes',8192)])
def test_adaptive_capacity_metadata_recomputed_on_replay(tmp_path,field,value):
    from stock_mates.research.report_planner_led_receipt import seal_record,verify_planner_receipt
    receipt,_,_=run_adaptive(tmp_path)
    record=deepcopy(receipt.record)
    record['capacity'][field]=value
    record['planner_events'][0]['capacity_admission']=deepcopy(record['capacity'])
    changed=receipt.model_copy(update={'record':record,'receipt_digest':seal_record(record)})
    with pytest.raises(ValueError,match='planner_receipt_retired' if (field,value)==('policy','unknown') else 'planner_receipt_integrity_failed'):
        verify_planner_receipt(changed)


def test_adaptive_reduced_pool_bounds_complete_repair_and_reserved_guidance(monkeypatch):
    from tests.test_report_source_first import _filing
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_planner import structure_request
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from tests.test_report_section_plan import AS_OF
    # Unique bodies force selection; repeated escaping exercises physical JSON growth.
    paragraphs=''.join('<p>'+str(i)+' '+('Contract &quot;qualifier&quot; \\ condition. '*100)+'</p>' for i in range(190))
    sources=(_filing('10-K','0000999001-26-000001',1,'<h2>Item 1. Business</h2>'+paragraphs),)
    config=pool_configuration();cutoff='2026-10-09T00:00:00.000000Z'
    options=dict(sources=sources,cutoff=cutoff,configuration=config,numeric_policy='numeric-claim-policy.v11',
        status_policy='report-status-freshness.v1',report_scope_policy=notes_policy,writer_variant='report-section-writer.adaptive.v2',
        repair_policy=writer.NUMERIC_REPAIR_POLICY)
    forecast,capacity=writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,**options)
    # #1224: capacity v3 reserves no growth, so the pool is counted as production counts it (v9 visible bytes).
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY
    pool=build_candidate_pool(sources=sources,cutoff=cutoff,rankings={},report_scope_policy=notes_policy,
        byte_limit=capacity['pool_byte_limit'],priority_policy=POOL_PRIORITY_POLICY)
    assert pool['omitted'] and pool['expanded']
    assert pool['visible_bytes']<=capacity['pool_byte_limit']<655360
    from tests.test_report_planner_led_runtime import prepared
    _,brief,_=prepared()
    package=writer.pool_package(pool=pool,plan=brief,structure=packing_structure(sources))
    arguments=dict(context=as_context(brief,package),package=package,configuration=config,numeric_policy='numeric-claim-policy.v11',
        status_policy='report-status-freshness.v1',writer_variant='report-section-writer.adaptive.v2',report_plan=adaptive_plan(),
        repair_policy=writer.NUMERIC_REPAIR_POLICY)
    # Isolate the capped diagnostics boundary while exercising the real outer envelope.
    diagnostics={'text':'"'*((writer.NUMERIC_REPAIR_LIMIT-11)//2)+'x'}
    assert len(canonical_json_bytes_v1(diagnostics))==writer.NUMERIC_REPAIR_LIMIT
    monkeypatch.setattr(writer,'numeric_repair_items',lambda *a,**k:diagnostics)
    for repair in (None,'writer_numeric_invalid'):
        messages,controls,raw=writer.pool_writer_request(**arguments,repair_code=repair,
            initial_response='synthetic' if repair else None)
        # Future guidance is deliberately worst-case JSON escaping, absent from product prompts.
        messages=(messages[0].model_copy(update={'content':messages[0].content+'"'*4096}),*messages[1:])
        reserved=writer.configured_request_bytes(messages,controls,config.writer)
        assert len(raw)<len(reserved)<=forecast<=786432
    plan_raw=writer.configured_request_bytes(*structure_request(as_context(brief,package),package,AS_OF,config),config.planner)
    assert len(plan_raw)<=786432


@pytest.mark.parametrize('variant', [None, 'report-section-writer.adaptive.v1'])
def test_the_writer_request_and_parse_need_the_section_variant(variant):
    """#1349: the product sends only report_section_writer_v1; the pre-section request and parse are gone."""
    from stock_mates.research import report_pool_direct_writer as writer
    brief, package = direct()
    common = dict(context=as_context(brief, package), package=package, numeric_policy='numeric-claim-policy.v11',
                  status_policy='report-status-freshness.v1', writer_variant=variant)
    with pytest.raises(ValueError, match='writer_variant_invalid'):
        writer.pool_writer_request(configuration=pool_configuration(), **common)
    with pytest.raises(ValueError, match='writer_variant_invalid'):
        writer.parse_pool_writer('{}', **common)
    assert not hasattr(writer, 'WriterOutput') and 'business or risks' not in writer.POOL_PROMPT


@pytest.mark.parametrize('specifics', [False, True])
@pytest.mark.parametrize('stage', ['GPT_STAGE', 'HAIKU_STAGE'])
def test_the_forecast_bounds_real_section_requests_on_every_report_profile(monkeypatch, stage, specifics):
    """#1349: the forecast's base is the section request itself. A pool at the forecast limit still yields the
    initial request, every guided full regeneration and the numeric patch within the bound, with and without the
    specifics, period and as-of guidance, and the bound stays within the profile's request limit."""
    import tests.model_selection as selection
    from tests.test_report_source_first import _filing
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_planner import structure_forecast_extra
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.llm.model_profiles import profile
    from tests.test_report_planner_led_runtime import prepared
    from tests.test_report_section_plan import AS_OF
    named = getattr(selection, stage)
    guidance = dict(specifics_policy=writer.WRITER_SPECIFICS_POLICY, as_of=AS_OF) if specifics else {}
    config = pool_configuration(planner=named, writer=named)
    paragraphs = ''.join('<p>' + str(i) + ' ' + ('Contract &quot;qualifier&quot; \\ condition. ' * 100) + '</p>'
                         for i in range(190))
    sources = (_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2>' + paragraphs),)
    cutoff = '2026-10-09T00:00:00.000000Z'
    options = dict(sources=sources, cutoff=cutoff, configuration=config, numeric_policy='numeric-claim-policy.v11',
                   status_policy='report-status-freshness.v1', report_scope_policy=notes_policy,
                   writer_variant=VARIANT, repair_policy=writer.NUMERIC_REPAIR_POLICY)
    forecast, capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, **options,
        **{k: v for k, v in guidance.items() if k != 'as_of'})
    item = profile(named['model'])
    assert capacity['pool_byte_limit'] <= item.pool_byte_budget
    assert forecast + structure_forecast_extra() <= item.request_limit_bytes
    pool = build_candidate_pool(sources=sources, cutoff=cutoff, rankings={}, report_scope_policy=notes_policy,
                                byte_limit=capacity['pool_byte_limit'], priority_policy=POOL_PRIORITY_POLICY)
    _, brief, _ = prepared()
    package = writer.pool_package(pool=pool, plan=brief, structure=packing_structure(sources))
    diagnostics = {'text': '"' * ((writer.NUMERIC_REPAIR_LIMIT - 11) // 2) + 'x'}
    monkeypatch.setattr(writer, 'numeric_repair_items', lambda *a, **k: diagnostics)
    requests = [{}, *({'repair_code': code, 'repair_guidance_policy': writer.REPAIR_GUIDANCE_POLICY}
                      for code in writer.REPAIR_CODES if code != 'writer_numeric_invalid'),  # numeric: patched
                {'repair_code': 'writer_numeric_invalid', 'initial_response': 'synthetic'}]
    for request in requests:
        _, _, raw = writer.pool_writer_request(
            context=as_context(brief, package), package=package, configuration=config, report_plan=adaptive_plan(),
            numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1', writer_variant=VARIANT,
            repair_policy=writer.NUMERIC_REPAIR_POLICY, **guidance, **request)
        assert len(raw) <= forecast


@pytest.mark.parametrize('arm', ['foundation', 'topics', ''])
def test_the_runner_runs_only_the_foundation_topics_arm(tmp_path, arm):
    """#1349: the foundation-only arm is gone; any other arm is a configuration error."""
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportRunner
    from tests.test_whole_filing_coverage import _issuer_identity
    directory = tmp_path / 'receipts'; directory.mkdir()
    with pytest.raises(ValueError, match='^planner_runner_configuration_invalid$'):
        PlannerLedReportRunner(session_factory=None, client=None, receipt_directory=directory,
            repository_root=Path(__file__).resolve().parents[1], build_id='a'*64, arm=arm,
            issuer_identities={'AAPL': _issuer_identity()}, cutoff='', target={}, report_section_policy=VARIANT,
            configuration=pool_configuration())


def test_section_policy_requires_notes_scope_and_key_metrics(tmp_path):
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportRunner, _writer_stages
    from tests.test_whole_filing_coverage import _issuer_identity
    directory = tmp_path / 'receipts'; directory.mkdir()
    with pytest.raises(ValueError, match='report_section_policy_invalid'):
        PlannerLedReportRunner(session_factory=None, client=None, receipt_directory=directory,
            repository_root=Path(__file__).resolve().parents[1], build_id='a'*64,
            issuer_identities={'AAPL': _issuer_identity()}, cutoff='', target={}, report_section_policy=VARIANT, configuration=pool_configuration())
    with pytest.raises(ValueError, match='report_section_policy_invalid'):
        _writer_stages(issuer='AAPL', cik='', cutoff='', target={}, plan={}, plan_receipt={}, pool={}, sources=(),
            retrieval=None, root=None, planner_events=[], client=None, receipt_path=None, repository_root=None,
            report_scope_policy=None, report_section_policy=VARIANT,
            capacity_policy='report-adaptive-capacity.v3')


def test_adaptive_v2_is_the_only_section_contract(monkeypatch):
    from stock_mates.config import Settings
    # #1052: adaptive v2 is the only producer; blank selects it and retired values fail closed.
    v2 = 'report-section-writer.adaptive.v2'
    assert Settings(_env_file=None).report_section_contract == v2
    assert Settings(_env_file=None, report_section_contract=' ').report_section_contract == v2
    with monkeypatch.context() as environment:
        environment.setenv('STOCK_MATES_REPORT_SECTION_CONTRACT', '')
        assert Settings(_env_file=None).report_section_contract == v2
        for value in ('none', 'report-section-writer.adaptive.v1'):
            environment.setenv('STOCK_MATES_REPORT_SECTION_CONTRACT', value)
            with pytest.raises(ValueError, match='report_section_contract_retired'):
                Settings(_env_file=None)
    for value in ('none', 'report-section-writer.adaptive.v1'):
        with pytest.raises(ValueError, match='report_section_contract_retired.*report-section-writer.adaptive.v2'):
            Settings(_env_file=None, report_section_contract=value)
    for value in ('unknown', None, 'None', 'report-section-writer.adaptive.v3'):
        with pytest.raises(ValueError, match='report-section-writer.adaptive.v2'):
            Settings(_env_file=None, report_section_contract=value)


def test_numeric_withholding_leaves_visible_section_gap(tmp_path):
    output = candidate_output()
    output['claims'].append({**output['claims'][0], 'section': 'risks', 'text': UNCITED_REVENUE_CLAIM})
    receipt, _, _ = run_adaptive(tmp_path, output=output)
    assert len(receipt.record['writer_attempts']) == 2
    assert len(receipt.record['withholding']['items']) == 1
    assert UNCITED_REVENUE_TOKEN not in receipt.record['report']['answer_text']
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    view = planner_led_report_view(receipt)
    assert view.sections[-1].output_ids == ()
    assert 'Material risks\nNo validated claims; evidence gap remains.' in receipt.record['report']['answer_text']


def test_plan_section_named_financial_does_not_capture_financial_lines(tmp_path):
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    plan = adaptive_plan(wire=True); plan['sections'][0]['id'] = 'financial'
    output = candidate_output(); output['claims'][0].update(section='financial', kind='outlook', temporal='not_time_sensitive')
    output['resolutions'][0]['section_id'] = 'financial'
    receipt, _, _ = run_adaptive(tmp_path, plan=plan, output=output)
    view = planner_led_report_view(receipt)
    assert len(view.sections[0].output_ids) == 1
    assert view.outputs[0].section_id == 'financial' and view.outputs[0].kind == 'outlook'
    assert view.outputs[0].temporal == 'not_time_sensitive'
    assert all(o.section_id is None for o in view.outputs[1:])


def test_structure_request_bound_checked_before_journaling(tmp_path):
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable, _planner_call
    from stock_mates.research.report_planner import structure_request
    from stock_mates.research.report_pool_direct_writer import configured_request_bytes
    from tests.test_report_planner_led_runtime import Client
    from tests.test_report_section_plan import AS_OF
    context, package = direct(); config = pool_configuration(); client = Client()
    messages, controls = structure_request(context, package, AS_OF, config)
    raw = configured_request_bytes(messages, controls, config.planner)
    journal = tmp_path / 'run.json.planner.jsonl'
    with pytest.raises(PlannerLedReportUnavailable, match='^report_structure_plan_capacity$'):
        _planner_call(messages=messages, controls=controls, client=client, journal_path=journal, configuration=config,
                      capacity={}, ordinal=1, resume=None, clock=lambda: 1, step='structure', input_limit=len(raw) - 1,
                      capacity_code='report_structure_plan_capacity')
    assert client.calls == [] and not journal.exists()


V2 = 'report-section-writer.adaptive.v2'


@pytest.mark.parametrize('field,value', [
    ('id', 'x'*17), ('title', 'x'*49), ('question_id', 'x'*21), ('row', 'P123456'), ('row_count', 7),
    ('need', 'P1'), ('need_count', 9)],
    ids=['section_id', 'title', 'question_id', 'row', 'row_count', 'need', 'need_count'])
def test_v2_plan_structural_budgets_reject_excess(field, value):
    from stock_mates.research.report_planner import StructureReply
    from tests.test_report_section_plan import coverage_wire
    plan = coverage_wire(); section = plan['sections'][0]
    if field in {'id', 'title'}: section[field] = value
    elif field == 'question_id': section['questions'][0]['id'] = value
    elif field == 'row': section['rows'] = [value]
    elif field == 'row_count': section['rows'] = [f'P{i}' for i in range(1, value + 1)]
    elif field == 'need': section['needs'] = [value]
    else: section['needs'] = [f'T{i}' for i in range(1, value + 1)]
    StructureReply.model_validate(coverage_wire())
    with pytest.raises(ValueError): StructureReply.model_validate(plan)


def test_coverage_forecast_requires_a_capacity_policy():
    """#1129: the capacity forecast reserves the rewrite growth (coverage v3) and the period guidance plus as-of
    block (specifics v11); without a capacity policy it refuses."""
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from tests.test_report_source_first import _filing
    sources = (_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2><p>Pumps.</p>'),)
    options = dict(sources=sources, cutoff='2026-10-09T00:00:00.000000Z', configuration=pool_configuration(),
                   numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
                   report_scope_policy=notes_policy, writer_variant='report-section-writer.adaptive.v2',
                   capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, repair_policy=writer.NUMERIC_REPAIR_POLICY)
    writer.pool_capacity_forecast(**options, coverage_policy='report-section-coverage.v6',
                                  specifics_policy='report-writer-specifics.v17')
    with pytest.raises(ValueError, match='report_capacity_invalid'):
        writer.pool_capacity_forecast(**{**options, 'capacity_policy': None}, coverage_policy='report-section-coverage.v6',
                                      specifics_policy='report-writer-specifics.v17')


def test_specifics_v11_carries_the_as_of_block_and_period_guidance_in_every_writer_request():
    """#1129 Q15/Q20: the initial and the patch request carry the block and the guidance."""
    import json as _json
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_section_plan import AS_OF, candidate_output
    from tests.test_report_writer_completeness import writer_args, repair_input
    args = {**writer_args(), 'configuration': pool_configuration(),
            'repair_policy': writer.NUMERIC_REPAIR_POLICY}
    v11 = writer.pool_writer_request(**args, specifics_policy='report-writer-specifics.v17', as_of=AS_OF)
    assert _json.loads(v11[0][1].content)['report_as_of'] == AS_OF and writer.PERIOD_GUIDANCE in v11[0][0].content
    patch = writer.pool_writer_request(**args, specifics_policy='report-writer-specifics.v17', as_of=AS_OF,
                                       repair_code='writer_numeric_invalid', initial_response=_json.dumps(repair_input()))
    assert _json.loads(patch[0][1].content)['report_as_of'] == AS_OF and writer.PERIOD_GUIDANCE in patch[0][0].content
    with pytest.raises(ValueError, match='report_as_of_invalid'):
        writer.pool_writer_request(**args, specifics_policy='report-writer-specifics.v17', as_of=None)
