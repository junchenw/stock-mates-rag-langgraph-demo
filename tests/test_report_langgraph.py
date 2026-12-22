"""The LangGraph report driver, the only one since #1031 (#1024).

Mocked end to end; these prove execution and boundaries, never report quality.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from tests.model_selection import models, pool_configuration
from tests.test_report_planner_led_runtime import AdaptiveClient, run_v2
from tests.test_report_pool_direct_product import product_fixture

REPOSITORY = Path(__file__).resolve().parents[1]
CLOCK = lambda: datetime(2026, 10, 9, tzinfo=timezone.utc)  # noqa: E731


def invalid_then(*outputs):
    from tests.test_report_section_plan import candidate_output
    return [*outputs, candidate_output()]


@pytest.mark.parametrize('bad_writers', [1, 2])
def test_graph_repairs_a_validation_failure_at_most_once(tmp_path, bad_writers):
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    client = AdaptiveClient(writer_outputs=invalid_then(*[{}] * bad_writers))
    if bad_writers == 1:
        receipt, _, directory = run_v2(tmp_path, client)
        assert [a['validation'] for a in receipt.record['writer_attempts']] == ['writer_schema_invalid', 'accepted']
    else:
        with pytest.raises(PlannerLedReportUnavailable, match='^writer_schema_invalid$') as caught:
            run_v2(tmp_path, client)
        assert not hasattr(caught.value, '__notes__')
        directory = tmp_path / 'receipts'
        assert not list(directory.glob('*.json'))
    writer = [json.loads(line) for line in (directory / ('b' * 32 + '.json.writer.jsonl')).read_text().splitlines()]
    # A completed report adds the analysis call's pair (#1490); a refused one never reaches it.
    assert [e['outcome'] for e in writer] == ['reserved', 'returned_unvalidated'] * (3 if bad_writers == 1 else 2)
    assert [e.get('step') for e in writer[4:]] == (['analysis'] * 2 if bad_writers == 1 else [])
    assert sum('report_plan' in call and 'evidence_package' in call for call in client.calls) == 2


def test_a_third_writer_attempt_is_refused_by_the_shared_stage(tmp_path, monkeypatch):
    from stock_mates.research import report_langgraph
    monkeypatch.setattr(report_langgraph, 'MAX_WRITER_ATTEMPTS', 3)
    client = AdaptiveClient(writer_outputs=invalid_then({}, {}))
    with pytest.raises(ValueError, match='^report_writer_attempt_invalid$'):
        run_v2(tmp_path, client)
    assert sum('report_plan' in call and 'evidence_package' in call for call in client.calls) == 2


@pytest.mark.parametrize('fault,code', [
    ('transport', 'report_writer_unavailable'),
    ('usage', 'capacity_assumption_violated'),
    ('model', 'report_writer_response_invalid'),
    ('truncation', 'report_writer_truncated'),
])
def test_provider_failures_never_enter_repair(tmp_path, fault, code):
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable

    class Fault(AdaptiveClient):
        def complete(self, messages, *, controls):
            response = super().complete(messages, controls=controls)
            if not ('report_plan' in self.calls[-1] and 'evidence_package' in self.calls[-1]):
                return response
            if fault == 'transport':
                raise RuntimeError('synthetic transport failure')
            if fault == 'usage':
                return response.model_copy(update={'usage_metadata': {}})
            if fault == 'model':
                return response.model_copy(update={'model': 'wrong'})
            return response.model_copy(update={'finish_reason': 'length'})

    client = Fault()
    with pytest.raises(PlannerLedReportUnavailable) as caught:
        run_v2(tmp_path, client)
    assert str(caught.value) == code
    assert sum('evidence_package' in call and 'report_plan' in call for call in client.calls) == 1
    assert not list((tmp_path / 'receipts').glob('*.json'))
    # LangGraph's random task-id notes never reach the caller.
    assert not hasattr(caught.value, '__notes__')


@pytest.mark.parametrize('fault,code', [
    ('identity', 'report_company_identity_unavailable'),
    ('scope', 'annual_sections_unavailable'),
    ('capacity', 'report_receipt_capacity'),
])
def test_refusals_precede_every_external_call(tmp_path, monkeypatch, fault, code):
    from stock_mates.research import report_planner_led_receipt, report_planner_led_runtime as runtime
    from tests.test_report_source_first import _filing
    if fault == 'capacity':
        monkeypatch.setattr(report_planner_led_receipt, 'receipt_forecast',
                            lambda **_: report_planner_led_receipt.MAX_RECEIPT_BYTES + 1)
    source = (_filing('10-K', '0000999001-26-000001', 1,
                      '<h2>Overview</h2><p>Enterprise software contracts.</p>') if fault == 'scope' else None)
    engine, factory, build, directory, client = product_fixture(
        tmp_path, identity=fault != 'identity', source=source)
    inventory = []
    try:
        runner = runtime.ProductPlannerLedReports(
            session_factory=factory, client=client, receipt_directory=directory,
            repository_root=REPOSITORY, build_id=build,
            report_section_policy='report-section-writer.adaptive.v2',
            filing_inventory_source=lambda cik: inventory.append(cik), configuration=pool_configuration())
        with pytest.raises(ValueError) as caught:
            runner.generate('AAPL', clock=CLOCK)
        assert str(caught.value) == code
        assert client.calls == [] and not list(directory.glob('*.json'))
        if fault != 'capacity':
            assert inventory == []
        assert not hasattr(caught.value, '__notes__')
    finally:
        engine.dispose()


def test_graph_runs_on_the_caller_thread_with_its_sessions_open(tmp_path, monkeypatch):
    from stock_mates.storage import db
    caller = threading.get_ident()
    threads, opened = [], []

    class Recording(AdaptiveClient):
        def complete(self, messages, *, controls):
            threads.append(threading.get_ident())
            return super().complete(messages, controls=controls)

    create = db.create_session_factory

    def recording(engine):
        factory = create(engine)
        def session():
            opened.append(threading.get_ident())
            return factory()
        return session

    monkeypatch.setattr(db, 'create_session_factory', recording)
    receipt, client, _ = run_v2(tmp_path, Recording())
    # Preparation reads both sessions, retrieval the source index: every node ran inside them.
    assert receipt.record['accounting']['calls'] == len(client.calls) + len(client.analysis_calls) == 4  # #1290, #1490
    assert set(threads) == set(opened) == {caller}


def test_hosted_tracing_stays_off_even_when_the_host_enables_it(tmp_path, monkeypatch):
    from langchain_core.tracers.langchain import LangChainTracer
    from langgraph.graph import END, START, StateGraph
    from langsmith import tracing_context
    for name in ('LANGSMITH_TRACING', 'LANGCHAIN_TRACING_V2'):
        monkeypatch.setenv(name, 'true')
    monkeypatch.setenv('LANGSMITH_API_KEY', 'synthetic-only')
    traces = []
    original = LangChainTracer.__init__

    def trace(self, *args, **kwargs):
        traces.append(True)
        kwargs['client'] = object()
        original(self, *args, **kwargs)

    monkeypatch.setattr(LangChainTracer, '__init__', trace)
    monkeypatch.setattr(LangChainTracer, '_persist_run_single', lambda *args: None)
    monkeypatch.setattr(LangChainTracer, '_update_run_single', lambda *args: None)
    # Negative control: the same host configuration does trace an ordinary graph.
    control = StateGraph(dict)
    control.add_node('step', lambda state: {})
    control.add_edge(START, 'step'); control.add_edge('step', END)
    with tracing_context(enabled=True):
        control.compile().invoke({})
    assert traces
    traces.clear()
    with tracing_context(enabled=True):
        receipt, client, _ = run_v2(tmp_path)
    assert receipt.record['accounting']['calls'] == len(client.calls) + len(client.analysis_calls) == 4  # #1290, #1490
    assert traces == []


def test_replay_and_generation_off_startups_build_no_runner(tmp_path):
    from stock_mates.config import Settings
    from stock_mates.workbench import lifecycle
    (tmp_path / 'receipts').mkdir()
    replay = lifecycle.build_dependencies(Settings(_env_file=None, external_artifacts_root=tmp_path,
        report_receipt_directory='receipts', **models()), replay_saved_receipts=True)
    off = lifecycle.build_dependencies(Settings(_env_file=None, database_path=tmp_path / 'app.sqlite3',
        openai_api_key='synthetic-only',
        derive_external_paths=False, **models()))
    try:
        assert replay.replay_saved_receipts and replay.planner_led_runner is None
        assert off.planner_led_runner is None and off.planner_receipt_reader is None
    finally:
        replay.shutdown()
        off.shutdown()


def test_the_derived_directory_keeps_the_generation_off_fallback(tmp_path, monkeypatch):
    from stock_mates.config import Settings
    from stock_mates.workbench import lifecycle
    monkeypatch.setattr(Settings, 'report_receipt_directory_derived', property(lambda self: True))
    calls = []

    def failing(settings, **options):
        calls.append(settings.report_receipt_directory)
        raise ValueError('report_dense_configuration_required')

    monkeypatch.setattr(lifecycle, '_build_dependencies', failing)
    settings = Settings(_env_file=None, database_path=tmp_path / 'app.sqlite3', report_receipt_directory='r',
                        **models())
    with pytest.raises(ValueError, match='^report_dense_configuration_required$'):
        lifecycle.build_dependencies(settings)
    # #1070's generation-off fallback: a second, receipt-free attempt.
    assert calls == ['r', None]


GUARD = '''
import importlib.abc, sys
DENIED = {'stock_mates.research.report_planner_led_runtime', 'stock_mates.research.report_langgraph'}
class Denied(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in DENIED or fullname.split('.')[0] in {'langgraph', 'langchain_core', 'langsmith'}:
            raise AssertionError('imported executable orchestration: ' + fullname)
sys.meta_path.insert(0, Denied())
import pytest_socket
pytest_socket.disable_socket()
'''


ANNUAL_NEWER_HTML = (
    '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>'
    '<h2>Item 7. Management Discussion and Analysis</h2><p>Results discussion.</p>'
    '<table><tr><td>Segment</td><td>Change</td></tr><tr><td>Products</td><td>12%</td></tr></table>'
    '<table><tr><td>Gross margin percentage</td><td>46.9%</td></tr></table>'
    '<table><tr><td>Headcount</td><td>1,200</td></tr></table>')


_NS = ('xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" xmlns:xbrli="http://www.xbrl.org/2003/instance" '
       'xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:us-gaap="http://fasb.org/us-gaap/2025" '
       'xmlns:srt="http://fasb.org/srt/2025" xmlns:ex="http://example.com/20260930" '
       'xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:country="http://xbrl.sec.gov/country/2025" '
       'xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12"')


def segment_xbrl(facts):
    """A hidden ix:header and one visible segment table (#1001). Each fact is
    (start, end, member, concept, text, extra dimensions, hidden[, axis]); the axis defaults to segments."""
    contexts, cells, hidden = [], [], []
    for n, (start, end, member, concept, text, extra, secret, *axis) in enumerate(facts):
        axis = axis[0] if axis else 'us-gaap:StatementBusinessSegmentsAxis'
        dims = ''.join(f'<xbrldi:explicitMember dimension="{a}">{m}</xbrldi:explicitMember>'
                       for a, m in ((axis, member), *extra))
        contexts.append(f'<xbrli:context id="c{n}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">'
                        f'0000999001</xbrli:identifier><xbrli:segment>{dims}</xbrli:segment></xbrli:entity>'
                        f'<xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}'
                        f'</xbrli:endDate></xbrli:period></xbrli:context>')
        sign = ' sign="-"' if text.startswith('(') else ''
        fact = (f'<ix:nonFraction name="{concept}" contextRef="c{n}" unitRef="usd" decimals="-6" scale="6"{sign} '
                f'format="ixt:num-dot-decimal">{text.strip("(")}</ix:nonFraction>')
        cell = f'({fact})' if sign else fact
        (hidden if secret else cells).append(fact if secret else f'<tr><td>{member} {end}</td><td>$</td><td>{cell}</td></tr>')
    return (f'<div {_NS}><div style="display:none"><ix:header><ix:hidden>{"".join(hidden)}</ix:hidden>'
            f'<ix:resources>{"".join(contexts)}<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure>'
            f'</xbrli:unit></ix:resources></ix:header></div>'
            f'<h3>Note 12. Segment Information</h3><table>{"".join(cells)}</table></div>')


_CONS = (('srt:ConsolidationItemsAxis', 'us-gaap:OperatingSegmentsMember'),)
_PRODUCT = (('srt:ProductOrServiceAxis', 'ex:SupportMember'),)
_GEO = 'srt:StatementGeographicalAxis'
FY, PRIOR_FY = ('2025-10-01', '2026-09-30'), ('2024-10-01', '2025-09-30')
# Cloud tags the segment axis alone, Devices adds the operating-segments companion. Negatives: a
# product sub-split, an extension concept and a hidden fact never show; Cloud has no prior-year
# operating income, so that comparative is a counted gap.
ANNUAL_SEGMENT_HTML = ANNUAL_NEWER_HTML + segment_xbrl([
    (*FY, 'ex:CloudSegmentMember', 'us-gaap:Revenues', '1,200', (), False),
    (*PRIOR_FY, 'ex:CloudSegmentMember', 'us-gaap:Revenues', '1,000', (), False),
    (*FY, 'ex:CloudSegmentMember', 'us-gaap:OperatingIncomeLoss', '300', (), False),
    (*FY, 'ex:DevicesSegmentMember', 'us-gaap:Revenues', '800', _CONS, False),
    (*PRIOR_FY, 'ex:DevicesSegmentMember', 'us-gaap:Revenues', '700', _CONS, False),
    (*FY, 'ex:DevicesSegmentMember', 'us-gaap:OperatingIncomeLoss', '90', _CONS, False),
    (*PRIOR_FY, 'ex:DevicesSegmentMember', 'us-gaap:OperatingIncomeLoss', '(80', _CONS, False),
    (*FY, 'ex:CloudSegmentMember', 'us-gaap:Revenues', '444', _PRODUCT, False),
    (*FY, 'ex:CloudSegmentMember', 'ex:SegmentAdjustedProfit', '555', (), False),
    (*FY, 'ex:DevicesSegmentMember', 'us-gaap:GrossProfit', '666', (), True),
    # #1098 geography (segment lines v2): a region with its prior year and a country code show; an
    # area repeating the Cloud segment's revenue and a fact with a second dimension never show.
    (*FY, 'srt:AmericasMember', 'us-gaap:Revenues', '1,500', (), False, _GEO),
    (*PRIOR_FY, 'srt:AmericasMember', 'us-gaap:Revenues', '1,300', (), False, _GEO),
    (*FY, 'country:US', 'us-gaap:Revenues', '900', (), False, _GEO),
    (*FY, 'ex:CloudRegionMember', 'us-gaap:Revenues', '1,200', (), False, _GEO),
    (*FY, 'srt:EuropeMember', 'us-gaap:Revenues', '333', _CONS, False, _GEO)])




def assert_fiscal_year_segments(record, receipt, tampered, period='v3'):
    """#1001 annual path: the 10-K's fiscal-year segment lines and same-filing prior year, nothing else.
    #1098 (period v4, segment lines v2): plus the geographic revenue lines, kept apart from segments."""
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    v4 = period == 'v4'
    segments = record['report']['financials']['segments']
    text = record['report']['answer_text']
    policy = 'report-segment-lines.v6' if v4 else 'report-segment-lines.v1'
    assert record['financial_segment_policy'] == policy and segments['basis'] == 'fiscal_year'
    assert (('their prior-year comparatives, quarterly key metrics and quarterly segment and geographic lines are '
             'omitted; key metrics, segment and geographic lines are shown for the fiscal year.') if v4 else
            ('their prior-year comparatives, quarterly key metrics and quarterly segment lines are omitted; '
             'key metrics and segment lines are shown for the fiscal year.')) in text
    geo = [e for e in segments['evidence'] if e['axis'] == 'srt:StatementGeographicalAxis']
    assert sorted((e['member_label'], e['role'], e['period_end'], e['value']) for e in geo) == ([
        ('Americas', 'current', '2026-09-30', '1500000000'), ('Americas', 'prior', '2025-09-30', '1300000000'),
        ('country code US', 'current', '2026-09-30', '900000000')] if v4 else [])
    if v4:
        assert ('Reported revenue by geographic area (Revenue), Americas, for the fiscal year ended September 30, '
                '2026 (annual report): 1500000000 USD.') in text
        assert {e['metric'] for e in geo} == {'geography:revenue:srt:AmericasMember', 'geography:revenue:country:US'}
    shown = sorted((e['member_label'], e['measure'], e['role'], e['period_end'], e['value'], e['companion'])
                   for e in segments['evidence'] if e not in geo)
    assert shown == [
        ('Cloud', 'operating_income', 'current', '2026-09-30', '300000000', 'none'),
        ('Cloud', 'revenue', 'current', '2026-09-30', '1200000000', 'none'),
        ('Cloud', 'revenue', 'prior', '2025-09-30', '1000000000', 'none'),
        ('Devices', 'operating_income', 'current', '2026-09-30', '90000000', 'operating_segments'),
        ('Devices', 'operating_income', 'prior', '2025-09-30', '-80000000', 'operating_segments'),
        ('Devices', 'revenue', 'current', '2026-09-30', '800000000', 'operating_segments'),
        ('Devices', 'revenue', 'prior', '2025-09-30', '700000000', 'operating_segments')]
    assert all(line in text and 'fiscal year ended' in line and 'three months' not in line for line in segments['lines'])
    assert 'Reported segment revenue (Revenue), Cloud segment, for the fiscal year ended September 30, 2026 (annual report)' in text
    assert segments['limitations'] == [
        'Verified prior-year segment operating income for the Cloud segment is unavailable in the same filing.',
        *(['Geographic revenue lines are omitted for 1 area(s) for the fiscal year ended September 30, 2026: '
           'the same amounts are reported as segment revenue.',
           'Verified prior-year geographic revenue for country code US is unavailable in the same filing.'] if v4 else [])]
    full = record['segment_observations']
    records = full['segments'] if v4 else full
    # The exact set above excludes the product sub-split, extension-concept, hidden and two-dimension facts.
    parts = (full['segments'], full['geography']) if v4 else (full,)
    assert all(r['value'] not in {'444000000', '555000000', '666000000', '333000000'}
               for part in parts for b in part.values() for r in b['records'])
    assert set(records) == {'quarter', 'fiscal_year'} and records['quarter']['status'] == 'source_unavailable'
    claims = {c['claim_id'] for c in record['saved_report']['root_answer']['claims']}
    assert {e['record_id'] for e in segments['evidence']} <= claims
    citations = {c['citation_id']: c for c in record['saved_report']['root_answer']['citations']}
    assert {citations[e['citation_id']]['need_id'] for e in segments['evidence']} == {
        'planner-led-segment-revenue', 'planner-led-segment-operating_income', *(['planner-led-geography-revenue'] if v4 else [])}
    outputs = {o.output_id: o.periods for o in planner_led_report_view(receipt).outputs}
    assert outputs[segments['evidence'][0]['record_id']] in {('2025-10-01/2026-09-30',), ('2024-10-01/2025-09-30',)}
    from stock_mates.research.canonical import canonical_json_digest_v1
    fy = records['fiscal_year']['records']

    def resealed(**fields):
        # A reseal recomputes record ids too, so replay's source, scope and cell checks must catch it.
        body = {k: v for k, v in {**fy[0], **fields}.items() if k != 'record_id'}
        first = {'record_id': canonical_json_digest_v1('report-segment-observation.v1', body), **body}
        changed = sorted([first, *fy[1:]], key=lambda r: r['record_id'])
        part = {**records, 'fiscal_year': {'status': 'retained', 'records': changed}}
        return {'segment_observations': {**full, 'segments': part} if v4 else part}
    from stock_mates.research.report_segment_lines import _number
    number = str(int(fy[0]['text'].replace(',', '')) + 1)
    cell_value = format(_number(number, fy[0]['scale'], fy[0]['sign']), 'f')  # consistent, so only the cell check fires
    from stock_mates.research.report_planner_led_receipt import source_views
    from stock_mates.research.report_planner_led_writer import target_financials, select_annual_financials
    from stock_mates.research.report_segment_lines import verify_segment_observations
    financial = target_financials(record['financial_observations'], issuer=record['issuer'], cik=record['cik'],
        cutoff=record['cutoff'], target=record['target'], revenue_policy=record['financial_revenue_policy'])
    financial['annual'] = select_annual_financials(record['financial_observations'], issuer=record['issuer'],
        cik=record['cik'], cutoff=record['cutoff'], policy=record['financial_annual_policy'],
        revenue_policy=record['financial_revenue_policy'])
    views = source_views(record['sources'], cik=record['cik'], cutoff=record['cutoff'])
    verify_segment_observations(full, sources=views, financial=financial, cik=record['cik'],
                                cutoff=record['cutoff'], policy=policy)
    for fields in ({'value': str(int(fy[0]['value']) + 1)}, {'text': number, 'value': cell_value},
                   {'accession': '0000999001-26-000001'}, {'period_start': '2023-10-01', 'period_end': '2024-09-30'},
                   {'member': 'us-gaap:CorporateNonSegmentMember'}):
        with pytest.raises(ValueError, match='financial_segment_records_invalid'):
            verify_segment_observations(resealed(**fields)['segment_observations'], sources=views, financial=financial,
                                        cik=record['cik'], cutoff=record['cutoff'], policy=policy)
    if v4:
        # A geography record resealed with another value, or presented to the v1 verifier, fails.
        gfy = full['geography']['fiscal_year']['records']
        body = {k: v for k, v in {**gfy[0], 'value': str(int(gfy[0]['value']) + 1)}.items() if k != 'record_id'}
        bad = sorted([{'record_id': canonical_json_digest_v1('report-segment-observation.v1', body), **body}, *gfy[1:]],
                     key=lambda r: r['record_id'])
        bad_geo = {**full, 'geography': {**full['geography'], 'fiscal_year': {'status': 'retained', 'records': bad}}}
        mixed = {**full['segments'], 'fiscal_year': {'status': 'retained', 'records': sorted(
            [*fy, *gfy], key=lambda r: r['record_id'])}}
        for observations, version in ((bad_geo, policy), (mixed, 'report-segment-lines.v1')):
            with pytest.raises(ValueError, match='financial_segment_records_invalid'):
                verify_segment_observations(observations, sources=views, financial=financial, cik=record['cik'],
                                            cutoff=record['cutoff'], policy=version)
        extra = [{'financial_segment_policy': 'report-segment-lines.v1'}, {'segment_observations': bad_geo},
                 {'financial_period_policy': 'report-financial-period.v3'}]
    else:
        extra = [{'financial_period_policy': 'report-financial-period.v2'}]
    for changes in (*extra,
                    {'financial_key_metric_policy': 'report-key-metrics.v2'},
                    {'financial_segment_policy': None}, {'segment_observations': None},
                    {'segment_observations': {**records, 'fiscal_year': {'status': 'retained', 'records': fy[1:]}}},
                    resealed(value=str(int(fy[0]['value']) + 1)),  # value no longer the text
                    resealed(text=number, value=cell_value),  # text no longer the visible cell
                    resealed(accession='0000999001-26-000001'),  # another filing's identity
                    resealed(period_start='2023-10-01', period_end='2024-09-30')):  # out of scope
        with pytest.raises(ValueError):
            verify_planner_receipt(tampered(**changes))


def _row(*cells):
    return '<table><tr>' + ''.join(f'<td>{c}</td>' for c in cells) + '</tr></table>'


# A 10-Q that prints its Item headings as table rows (#1097): MD&A inherits the statement and
# note headings. Negatives: a note, a stray Item 2 cell, an MD&A-titled stray cell inside the notes,
# a TOC, a numbered list item naming a note family, an Item 3 figure and a Part II Item 2 figure.
QUARTER_TABLE_ITEMS_HTML = (
    '<h2>INDEX</h2><table><tr><td>PART I. FINANCIAL INFORMATION</td></tr>'
    '<tr><td>Item 1.</td><td>Financial Statements</td></tr>'
    '<tr><td>Item 2.</td><td>Management’s Discussion and Analysis</td></tr>'
    '<tr><td>Item 3.</td><td>Market Risk</td></tr></table>'
    '<h2>PART I. FINANCIAL INFORMATION</h2>' + _row('Item 1.', 'Financial Statements')
    + '<h3>CONSOLIDATED STATEMENTS OF CASH FLOWS</h3><p>Statement cash flow narrative.</p>'
    '<h4>Note 1 — ACCOUNTING POLICIES</h4><p>Policy note rate rose 7% in the quarter.</p>'
    + _row('Item 2.', 'Other matters') + '<p>Stray cell note rate rose 8% in the quarter.</p>'
    + _row('Item 2.', 'Management’s Discussion and Analysis')
    + '<p>Titled stray note rate rose 9% in the quarter.</p>'
    '<h4>Note 2 — STOCKHOLDERS’ EQUITY</h4><p>Equity note text.</p>'
    '<h4>Note 3 — SEGMENT INFORMATION</h4><p>Segment note text.</p>'
    + _row('Item 2.', 'Management’s Discussion and Analysis of Financial Condition and Results of Operations')
    + '<p>1. Segment information</p><p>Net sales increased 12% in the quarter.</p>'
    + _row('Net sales growth', '12%')
    + _row('Item 3.', 'Quantitative and Qualitative Disclosures About Market Risk')
    + '<p>International sales were 21% of net sales.</p>'
    + _row('Item 4.', 'Controls and Procedures') + '<p>Controls were effective.</p>'
    '<h2>PART II. OTHER INFORMATION</h2>' + _row('Item 1A.', 'Risk Factors') + '<p>Competition risk remains.</p>'
    + _row('Item 2.', 'Unregistered Sales of Equity Securities') + '<p>Repurchases were 5% of shares.</p>')


class QuarterFigureClient(AdaptiveClient):
    """Plans the pool's 10-Q percent rows for a performance section and writes one figure claim."""
    def complete(self, messages, *, controls):
        from tests.test_report_adaptive_sections import adaptive_plan
        from tests.test_report_section_plan import candidate_output
        from tests.plan_replies import is_structure_call
        if is_structure_call(controls):
            payload = json.loads(messages[1].content)
            rows = payload['evidence_package']['passages']['occurrences']
            self.figures = [r['ID'] for r in rows if r['form'] == '10-Q' and '12%' in r['body']]
            plan = adaptive_plan(wire=True)
            plan['sections'][1]['core'] = ['performance']
            plan['sections'][1]['rows'] = self.figures
            self.plan = plan
            output = candidate_output()
            output['claims'].append(dict(section='drivers', kind='fact', temporal='current_status',
                text=f'Net sales increased 12% in the quarter. [{self.figures[0]}]',
                citation_ids=[self.figures[0]], topic_ids=['T1']))
            self.output = output
        return super().complete(messages, controls=controls)


_RFC = 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax'
QUARTER_SEGMENT_XBRL = segment_xbrl([
    ('2026-04-01', '2026-06-30', 'ex:ServicesSegmentMember', _RFC, '50', (), False),
    ('2025-04-01', '2025-06-30', 'ex:ServicesSegmentMember', _RFC, '40', (), False),
    ('2026-01-01', '2026-06-30', 'ex:ServicesSegmentMember', _RFC, '95', (), False)])


def test_graph_quarter_path_admits_table_cell_mdna_figures_and_replays(tmp_path, monkeypatch):
    """#1097 on the graph: a latest 10-Q whose Item headings are table cells puts its MD&A percent
    rows in the pool (notes scope v3, pool v5) and so in a planned performance section; nothing
    outside the validated MD&A region enters; tampering either policy fails replay."""
    from copy import deepcopy
    from types import SimpleNamespace
    from stock_mates.research.report_planner_led_receipt import (
        replay_pool_inputs, seal_record, source_views, verify_planner_receipt)
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from tests.test_report_planner_led_runtime import sqlite_fixture
    from tests.test_report_source_first import _filing, _v6_annual
    annual = _v6_annual(_filing('10-K', '0000999001-26-000004', 1, ANNUAL_NEWER_HTML))
    # The 10-Q carries the target quarter's own rows' accession, so its segment facts are read (#1001).
    quarter = _filing('10-Q', '0000999001-26-000001', 2, QUARTER_TABLE_ITEMS_HTML + QUARTER_SEGMENT_XBRL)
    quarter = _v6_annual(SimpleNamespace(**{**vars(quarter), 'chunks': chunk_sec_structural_document_v3(
        document=quarter.document, source_policy=quarter.snapshot.source_policy, max_body_utf8_bytes=64)}))
    client = QuarterFigureClient()
    # #1465: the area code needs would rank the 10-Q's other rows; this test is about the MD&A figure rows alone.
    from stock_mates.research import report_planner
    monkeypatch.setattr(report_planner, 'code_needs', lambda _context: [])
    receipt, _, _ = run_v2(tmp_path, client, database=sqlite_fixture(tmp_path, source=(annual, quarter)))
    record = receipt.record
    assert (record['report_scope_policy'], record['pool_priority_policy']) == (
        'report-notes-scope.v16', 'report-pool-priority.v16')
    quarterly = [r for r in record['pool']['expanded'] if r['form'] == '10-Q']
    assert sorted(r['body'] for r in quarterly) == ['Net sales growth\t12%', 'Net sales increased 12% in the quarter.']
    assert not any(r['foundation'] or r['topic_ranks'] for r in quarterly)
    plan = record['plan']['structure']['plan']['sections'][1]
    assert plan['core'] == ['performance'] and plan['rows'] == client.figures
    assert any(c['section'] == 'drivers' and '12%' in c['text'] for c in record['report']['claims'])
    assert verify_planner_receipt(receipt) == receipt
    # #1001 quarter path: the three months and the same filing's prior-year quarter; never the YTD fact.
    segments = record['report']['financials']['segments']
    # Shipped period v4 records segment lines v2: the segment part as v1, plus a geography part (#1098);
    # this 10-Q tags no geography, which is one truthful limitation.
    assert record['financial_segment_policy'] == 'report-segment-lines.v6'
    observations = record['segment_observations']
    assert segments['basis'] == 'quarter' and all('fiscal_year' not in observations[p] for p in ('segments', 'geography'))
    # #1267: the per-share part always scopes the quarter's 10-Q and the latest 10-K.
    assert set(observations['per_share']) == {'quarter', 'fiscal_year'}
    assert observations['geography']['quarter'] == {'status': 'retained', 'records': []}
    assert ('No verified geographic revenue figures are tagged in the filing for the three months ended '
            'June 30, 2026.') in segments['limitations']
    assert sorted((e['role'], e['period_start'], e['period_end'], e['value']) for e in segments['evidence']) == [
        ('current', '2026-04-01', '2026-06-30', '50000000'), ('prior', '2025-04-01', '2025-06-30', '40000000')]
    assert segments['lines'][0] == (
        'Reported segment revenue (Revenue from contracts with customers, excluding assessed tax), Services segment, '
        f"for the three months ended June 30, 2026: 50000000 USD. [{segments['evidence'][0]['citation_id']}]")
    assert 'as the prior-year comparative in the same filing' in segments['lines'][1]
    assert all(line in record['report']['answer_text'] for line in segments['lines'])
    changed = deepcopy(record)
    changed['segment_observations']['segments']['quarter']['status'] = 'source_unavailable'
    changed['segment_observations']['segments']['quarter']['records'] = []
    with pytest.raises(ValueError):
        verify_planner_receipt(receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)}))
    sources = source_views(record['sources'], cik=record['cik'], cutoff=record['cutoff'])
    eligible = replay_pool_inputs(sources, cutoff=record['cutoff'], rankings={}, report_scope_policy=record['report_scope_policy'])[3]
    bodies = {c.chunk_id: c.body for s in sources for c in s.chunks}
    assert 'Net sales increased 12% in the quarter.' in {bodies[k] for k in eligible}
    for key, value in (('report_scope_policy', 'report-notes-scope.v2'), ('pool_priority_policy', 'report-pool-priority.v4')):
        changed = deepcopy(record); changed[key] = value
        with pytest.raises(ValueError, match='planner_receipt_retired'):
            verify_planner_receipt(receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)}))


WITHHOLDING_HTML = ('<h2>Item 1. Business</h2><p>Enterprise software contracts. Cloud revenue increased 17% in the '
                    'quarter. Suite 365 revenue increased 17%. This reflects demand.</p>')


class SentenceWithholdingClient(AdaptiveClient):
    """Writes claims whose product-name sentence fails the numeric check (v9: a figure its passage does not state),
    in the first attempt and the patch."""
    def complete(self, messages, *, controls):
        from tests.test_report_section_plan import candidate_output
        if controls.response_format['json_schema']['name'] == 'report_numeric_repair_v1':
            self.patch_request = (messages[0].content, json.loads(messages[-1].content)['numeric_repair'])
        from tests.plan_replies import is_structure_call
        if is_structure_call(controls):
            rows = json.loads(messages[1].content)['evidence_package']['passages']['occurrences']
            alias = next(r['ID'] for r in rows if '17%' in r['body'])
            def claim(text):
                return dict(section='drivers', kind='fact', temporal='current_status', text=f'{text} [{alias}]',
                            citation_ids=[alias], topic_ids=['T1'])
            # Kept with its dependent follower; a dependent sentence cut off from its predecessor, a
            # split after an initial and a claim with nothing keepable are withheld whole.
            shortened = claim('Cloud revenue increased 17% in the quarter. This reflects demand. '
                              'Suite 365 revenue increased 18%.')
            orphan = claim('Cloud revenue increased 17% in the quarter. Suite 365 revenue increased 18%. '
                           'This reflects demand.')
            split = claim('U.S. Cloud revenue increased 17% in the quarter. Suite 365 revenue increased 18%.')
            nothing = claim('Suite 365 revenue increased 18%. Suite 365 revenue increased 18% in the quarter.')
            caveat = claim('Cloud revenue increased 17% in the quarter. However, Suite 365 revenue increased 18%.')
            # #1115: a status date the passage does not state fails D1 under repair v8; its other sentence stays.
            dated = claim('Enterprise software contracts. As of June 3, 2026, cloud revenue increased 17% in the quarter.')
            # #1163: v4 never keeps a definite follower of a dropped sentence; v3 shortened it to a fragment.
            definite = claim('Suite 365 revenue increased 18%. The increase reflects demand.')
            filler = [claim('Enterprise software contracts.')] * 41  # 49 items: a withholding cap of seven
            initial = candidate_output()
            initial['claims'] += [shortened, orphan, split, nothing, caveat, dated, definite, *filler]
            self.writer_outputs = [initial, json.loads(json.dumps(initial))]
            self.alias = alias
        return super().complete(messages, controls=controls)


class MetricPickClient(QuarterFigureClient):
    """Picks the 10-Q's year-to-date Services segment revenue (a figure no existing line prints) as a metric (#1286)."""
    def complete(self, messages, *, controls):
        from tests.plan_replies import DEFAULT_PLAN_REPLY, is_plan_call
        response = super().complete(messages, controls=controls)
        if not is_plan_call(controls):
            return response
        view = json.loads(messages[1].content)['CONTEXT_ONLY_NOT_EVIDENCE']['inventory_view']
        self.metric = next(i[0] for m in view['metrics'] if m['axes'] for i in m['ids']
                           if i[2] == 'six_months' and i[3] == ['ex:ServicesSegmentMember'])
        reply = json.loads(DEFAULT_PLAN_REPLY)
        reply['metric_picks'] = [{'id': self.metric, 'objective': 'Segment revenue so far this year', 'priority': 'high'}]
        return response.model_copy(update={'text': json.dumps(reply)})


def test_a_metric_pick_prints_its_figure_line_and_the_receipt_replays(tmp_path):
    """#1286 on the graph: an accepted metric pick prints one code line from the 10-Q's own fact, outside the
    segment block; the sealed receipt replays it, the native answer cites it and the report view resolves it; a
    changed value fails replay."""
    from copy import deepcopy
    from types import SimpleNamespace
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    from stock_mates.research.report_planner_led_receipt import (
        PlannerReceipt, seal_record, verify_planner_receipt)
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from tests.test_report_planner_led_runtime import sqlite_fixture
    from tests.test_report_source_first import _filing, _v6_annual
    from datetime import date
    from tests.test_whole_filing_coverage import _filing_fixture
    annual = _v6_annual(_filing('10-K', '0000999001-26-000004', 1, ANNUAL_NEWER_HTML))
    # The inventory lists own-period facts only, so this 10-Q reports on the quarter its facts end.
    quarter = _filing_fixture(form='10-Q', accession='0000999001-26-000001',
                              accepted_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
                              content=QUARTER_TABLE_ITEMS_HTML + QUARTER_SEGMENT_XBRL, report_date=date(2026, 6, 30))
    quarter = _v6_annual(SimpleNamespace(**{**vars(quarter), 'chunks': chunk_sec_structural_document_v3(
        document=quarter.document, source_policy=quarter.snapshot.source_policy, max_body_utf8_bytes=64)}))
    client = MetricPickClient()
    receipt, _, _ = run_v2(tmp_path, client, database=sqlite_fixture(tmp_path, source=(annual, quarter)))
    record = receipt.record
    picked = record['report']['financials']['picked']
    [line] = picked['lines']
    [item] = picked['evidence']
    assert item['figure_id'] == client.metric and item['value'] == '95000000'
    assert (item['period_start'], item['period_end']) == ('2026-01-01', '2026-06-30')
    assert 'for the six months ended June 30, 2026 (Form 10-Q): 95000000 USD.' in line
    assert line in record['report']['answer_text'] and line not in record['report']['financials']['segments']['lines']
    assert verify_planner_receipt(receipt) == receipt
    answer = record['saved_report']
    assert item['citation_id'] in json.dumps(answer)
    view = planner_led_report_view(receipt)
    assert any(item['citation_id'] in o.citation_ids for o in view.outputs)
    tampered = deepcopy(record)
    tampered['segment_observations']['picked']['records'][0]['value'] = '96000000'
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(PlannerReceipt(record=tampered, receipt_digest=seal_record(tampered)))


def test_graph_withholds_only_the_failing_sentences_and_replays(tmp_path):
    """#1100 on the graph: repair v7 shortens a numeric-rejected claim to the sentences that pass
    numeric v8, keeping a dependent sentence only beside its kept predecessor (withholding applies only
    after the patch); an orphaned or failing dependent sentence, a split after an initial and a claim with
    nothing keepable are withheld whole; tampering with the policy, delivered or withheld text, or flag fails.
    #1115: under repair v8 a D1 date sentence is patched with its date detail, then dropped the same way."""
    from copy import deepcopy
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from tests.test_report_planner_led_runtime import sqlite_fixture
    from tests.test_report_source_first import _filing, _v6_annual
    source = _v6_annual(_filing('10-K', '0000999001-26-000001', 1, WITHHOLDING_HTML))
    client = SentenceWithholdingClient()
    receipt, _, _ = run_v2(tmp_path, client, database=sqlite_fixture(tmp_path, source=source))
    record = receipt.record
    assert [a['validation'] for a in record['writer_attempts']] == ['writer_numeric_invalid', 'accepted']
    assert record['repair_policy'] == 'report-numeric-repair.v12'
    withholding = record['withholding']
    assert withholding['policy'] == 'writer-claim-withholding.v6' and withholding['dates'] == 'report-claim-dates.v2'
    from stock_mates.research.report_pool_direct_writer import NUMERIC_PATCH_DATES
    suffix, repair = client.patch_request
    assert suffix.endswith(NUMERIC_PATCH_DATES)
    dated, = [i for i in repair['items'] if i['ordinal'] == 7]
    assert dated['violations'] == [{'rule': 'D1', 'reason': 'claim_date_not_in_cited_text'}]
    assert dated['dates'] == [{'sentence': 'As of June 3, 2026, cloud revenue increased 17% in the quarter.', 'date': '2026-06-03'}]
    assert not {'grounding', 'sentences', 'absent_tokens'} & set(dated)
    marker = f'[{client.alias}]'
    delivered = [c['text'] for c in record['report']['claims'] if c['section'] == 'drivers']
    kept = f'Cloud revenue increased 17% in the quarter. This reflects demand. {marker}'
    assert sum(t.startswith(kept) for t in delivered) == 1 and not any('365' in t for t in delivered)
    items = sorted((i['ordinal'], bool(i.get('partial'))) for i in withholding['items'])
    assert items == [(2, True), (3, False), (4, False), (5, False), (6, False), (7, True), (8, False)]
    partial = next(i for i in withholding['items'] if i.get('partial'))
    assert partial['text'] == f'Suite 365 revenue increased 18%. {marker}'
    assert withholding['items'][-2]['text'] == f'As of June 3, 2026, cloud revenue increased 17% in the quarter. {marker}'
    assert '5 claim(s) withheld and 2 claim(s) shortened by numeric policy' in record['report']['answer_text']
    assert not any(t.startswith('The increase reflects demand.') for t in delivered)
    assert withholding['items'][-1]['text'] == f'Suite 365 revenue increased 18%. The increase reflects demand. {marker}'
    assert not any('June 3, 2026' in t for t in delivered)
    assert verify_planner_receipt(receipt) == receipt
    def tampered(edit):
        changed = deepcopy(record); edit(changed)
        return receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)})
    def edit_delivered(r):
        claim = next(c for c in r['report']['claims'] if c['text'].startswith(kept))
        claim['text'] = claim['text'].replace('This reflects demand.', 'Suite 365 revenue increased 18%.')
    for edit in (lambda r: r.update(repair_policy='report-numeric-repair.v6'), edit_delivered,
                 lambda r: r.update(repair_policy='report-numeric-repair.v7'),
                 lambda r: r.update(repair_policy='report-numeric-repair.v8'),
                 lambda r: r.update(repair_policy='report-numeric-repair.v9'),
                 lambda r: r.update(repair_policy='report-numeric-repair.v10'),
                 lambda r: r['withholding'].pop('dates'),
                 lambda r: r['withholding']['items'][-2].update(violations=[]),
                 lambda r: next(i for i in r['withholding']['items'] if i.get('partial')).update(text='Forged.'),
                 lambda r: next(i for i in r['withholding']['items'] if i.get('partial')).pop('partial')):
        with pytest.raises(ValueError):
            verify_planner_receipt(tampered(edit))
