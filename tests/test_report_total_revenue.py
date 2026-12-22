from datetime import date
import json
from pathlib import Path

import pytest


CONTRACTS = 'RevenueFromContractWithCustomerExcludingAssessedTax'
CUTOFF = '2026-09-01T00:00:00.000000Z'
TARGET = {'period_start': '2026-04-01', 'period_end': '2026-06-30'}


def revenue_records(tmp_path, facts, **period):
    """Synthetic verified rows; no companyfacts acquisition or historical rescore."""
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from tests.test_quarterly_fundamental import _metric
    engine = create_engine_for_path(tmp_path / 'revenue.sqlite3')
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            rows = []
            for tag, value in facts:
                fields = dict(fiscal_period='Q2',
                    start_date=date(2026, 4, 1), end_date=date(2026, 6, 30),
                    filed_date=date(2026, 8, 10), accession_number='0009990001-26-000062')
                fields.update(period)
                item = _metric(tag=tag, value=value, **fields)
                item = item.model_copy(update={'symbol': 'EXMP', 'cik': '0009990001',
                    'metadata': item.metadata.model_copy(update={
                        'source_url': 'https://data.sec.gov/api/xbrl/companyfacts/CIK0009990001.json'})})
                rows.append(QuarterlyFundamentalRepository(session).save(item,
                    source_policy=resolve_sec_fundamental_policy()))
            return retain_scoped_observations(rows, issuer='EXMP', cik='0009990001', cutoff=CUTOFF)
    finally:
        engine.dispose()


def test_contracts_only_issuer_reports_revenue_without_inferred_total(tmp_path):
    from stock_mates.research.report_planner_led_writer import target_financials
    from stock_mates.research.report_source_first_financial import TOTAL_REVENUE_POLICY, financial_citation_id, verify_scoped_observations
    records = revenue_records(tmp_path, [(CONTRACTS, '128450000')])
    row, = verify_scoped_observations(records, issuer='EXMP', cik='0009990001', cutoff=CUTOFF)
    result = target_financials(records, issuer='EXMP', cik='0009990001', cutoff=CUTOFF,
        target=TARGET, revenue_policy=TOTAL_REVENUE_POLICY)
    assert result['selected']['revenues'] == row.observation_id
    assert (row.tag, result['evidence'][0]['value']) == (CONTRACTS, '128450000')
    assert result['lines'] == [
        'Reported revenue for FY2026 Q2: 128450000 USD. '
        f'[{financial_citation_id(row)}] This is revenue from contracts with customers, excluding assessed tax.']


@pytest.mark.parametrize('facts,tag,value,label', [
    ([('Revenues', '1000')], 'Revenues', '1000', 'Revenue'),
    ([(CONTRACTS, '36915000000'), ('Revenues', '36915000000')],
     'Revenues', '36915000000', 'Revenue'),
    # ADM-shaped regression control only; not a re-fetched ADM observation.
    ([(CONTRACTS, '800'), ('Revenues', '1000')], 'Revenues', '1000', 'Revenue'),
    ([('RevenuesNetOfInterestExpense', '700')],
     'RevenuesNetOfInterestExpense', '700', 'Revenue, net of interest expense'),
    ([(CONTRACTS, '800'), ('RevenuesNetOfInterestExpense', '900')],
     'RevenuesNetOfInterestExpense', '900', 'Revenue, net of interest expense'),
    ([], None, None, None),
    ([('SalesRevenueNet', '500')], None, None, None),
], ids=['revenues-only', 'contracts-equal', 'adm-shaped-control', 'net-interest-only',
        'contracts-and-net-interest', 'none', 'unsupported'])
def test_v2_exact_concept_value_and_full_line(tmp_path, facts, tag, value, label):
    from stock_mates.research.report_planner_led_writer import target_financials, compose_report
    from stock_mates.research.report_source_first_financial import financial_citation_id, verify_scoped_observations
    records = revenue_records(tmp_path, facts)
    result = target_financials(records, issuer='EXMP', cik='0009990001', cutoff=CUTOFF,
        target=TARGET, revenue_policy='report-total-revenue.v2')
    if tag is None:
        assert result['selected']['revenues'] is None
        assert result['evidence'] == result['lines'] == []
        assert result['limitations'][0] == 'financial_target_unavailable:revenues:2026-04-01:2026-06-30'
        report = compose_report(generated={'claims': [], 'limitations': []}, financials=result,
            package={'limitations': [], 'gaps': [], 'omissions': [], 'unreviewed_sections': [], 'label': 'pool_direct'})
        assert 'Verified revenues is unavailable for 2026-04-01 through 2026-06-30.' in report['limitations']
    else:
        row = next(r for r in verify_scoped_observations(records, issuer='EXMP', cik='0009990001', cutoff=CUTOFF)
                   if r.observation_id == result['selected']['revenues'])
        assert row.tag == tag
        assert result['evidence'][0]['value'] == value
        assert result['lines'] == [f'Reported {label} for FY2026 Q2: {value} USD. [{financial_citation_id(row)}]']


def test_v2_period_binding_precedes_concept_priority_and_input_order(tmp_path):
    from stock_mates.research.report_planner_led_writer import target_financials
    from stock_mates.research.report_source_first_financial import financial_citation_id, verify_scoped_observations
    groups = [
        ([(CONTRACTS, '800')], {}),
        ([('Revenues', '1000')], {'filed_date': date(2026, 8, 1)}),
        ([('Revenues', '9999')], {'start_date': date(2025, 4, 1),
            'end_date': date(2025, 6, 30), 'fiscal_year': 2025}),
        ([('Revenues', '8888')], {'observation_kind': 'q3_ytd', 'start_date': date(2025, 1, 1),
            'end_date': date(2025, 9, 30), 'fiscal_year': 2025, 'fiscal_period': 'Q3'}),
        ([('Revenues', '7777')], {'start_date': date(2026, 1, 1),
            'end_date': date(2026, 3, 31), 'fiscal_period': 'Q1'}),
        ([('Revenues', '6666')], {'filed_date': date(2026, 9, 2)}),
    ]
    records = []
    for index, (facts, period) in enumerate(groups):
        directory = tmp_path / str(index)
        directory.mkdir()
        records.extend(revenue_records(directory, facts, **period))
    # Retention itself excludes the post-cutoff fact.
    assert all(json.loads(r['observation_json'])['value'] != '6666' for r in records)
    records.sort(key=lambda r: (r['metric'], r['period_end'], r['filed_date'], r['observation_id']))
    arguments = dict(issuer='EXMP', cik='0009990001', cutoff=CUTOFF, target=TARGET,
                     revenue_policy='report-total-revenue.v2')
    result = target_financials(records, **arguments)
    row = next(r for r in verify_scoped_observations(tuple(records), issuer='EXMP', cik='0009990001', cutoff=CUTOFF)
               if r.observation_id == result['selected']['revenues'])
    assert (row.tag, result['evidence'][0]['value']) == ('Revenues', '1000')
    assert result['lines'] == [f'Reported Revenue for FY2026 Q2: 1000 USD. [{financial_citation_id(row)}]']
    # Acquisition order cannot affect canonical retention or selection.
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    rows = verify_scoped_observations(tuple(records), issuer='EXMP', cik='0009990001', cutoff=CUTOFF)
    reordered = retain_scoped_observations(tuple(reversed(rows)), issuer='EXMP', cik='0009990001', cutoff=CUTOFF)
    assert target_financials(reordered, **arguments) == result


def test_revenue_receipt_reopens_byte_identically(tmp_path):
    import subprocess
    import sys
    from stock_mates.research import report_source_first_financial as financial
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from tests.test_report_financial_labels import native_receipt, CUTOFF as caption_cutoff
    receipt, _, directory = native_receipt(tmp_path, revenue_facts=[(CONTRACTS, '128450000')])
    record = json.loads(json.dumps(receipt.record))
    path = next(directory.glob('*.json'))
    row = next(r for r in financial.verify_scoped_observations(tuple(record['financial_observations']),
        issuer='AAPL', cik='0000999001', cutoff=caption_cutoff) if r.metric == 'revenues')
    expected = ('Reported revenue for FY2026 Q2: '
                f'128450000 USD. [{financial.financial_citation_id(row)}] '
                'This is revenue from contracts with customers, excluding assessed tax.')
    assert record['report']['financials']['lines'][0] == expected
    frozen = canonical_json_bytes_v1({'saved_report': record['saved_report']})
    before = path.read_bytes()
    for marker in ('report-total-revenue.v1', 'unknown'):
        tampered = json.loads(json.dumps(record))
        tampered['financial_revenue_policy'] = marker
        with pytest.raises(ValueError, match='planner_receipt_retired'):
            verify_planner_receipt(receipt.model_copy(update={'record': tampered, 'receipt_digest': seal_record(tampered)}))
    for suffix in ('', '-wal', '-shm'):
        (tmp_path / ('native.sqlite3' + suffix)).unlink(missing_ok=True)
    child = '''import ssl,socket,sys,importlib.abc
import pytest_socket
pytest_socket.disable_socket()
def denied(*a,**k):raise AssertionError('source/provider access forbidden')
socket.socket=denied;socket.getaddrinfo=denied
class Guard(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,*args):
  if fullname.split('.')[0] in ('sqlite3','_sqlite3','lancedb','openai','litellm'):denied()
sys.meta_path.insert(0,Guard())
from pathlib import Path
from stock_mates.research.report_planner_led_receipt import load_planner_receipt
from stock_mates.research.canonical import canonical_json_bytes_v1
from stock_mates.research.report_planner_led_receipt import reopen_planner_receipt
from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
ApplicationDocumentIndexV3Repository.__init__=denied
p=Path(sys.argv[1]);before=p.read_bytes();r=load_planner_receipt(p)
assert reopen_planner_receipt(p.parent,r.record['saved_report']['conversation_id']).record==r.sealed().record
assert canonical_json_bytes_v1(r.sealed().model_dump(mode='json'))==before==p.read_bytes()
assert canonical_json_bytes_v1({'saved_report':r.record['saved_report']})==sys.stdin.buffer.read()
'''
    completed = subprocess.run([sys.executable, '-B', '-c', child, str(path)], input=frozen, capture_output=True)
    assert completed.returncode == 0, completed.stderr.decode()
    assert path.read_bytes() == before


@pytest.mark.parametrize('total_tag',['Revenues','RevenuesNetOfInterestExpense',None])
def test_adm_revenue_prefers_total_and_labels_component(tmp_path,total_tag):
    from stock_mates.storage.db import create_engine_for_path,create_session_factory,init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from stock_mates.research.report_planner_led_writer import target_financials
    from stock_mates.research.report_planner_led_receipt import native_saved_report
    from stock_mates.research.report_planner_led import factor_candidates
    from tests.test_quarterly_fundamental import _metric
    engine=create_engine_for_path(tmp_path/'adm.sqlite3');init_database(engine)
    cutoff='2026-09-01T00:00:00.000000Z'
    try:
        with create_session_factory(engine)()as session:
            rows=[]
            for tag,value,metric,day in [
                ('RevenueFromContractWithCustomerExcludingAssessedTax','800','revenues',2),
                ('NetIncomeLoss','30','net_income',1),
                *([(total_tag,'1000','revenues',1)]if total_tag else []),
            ]:
                item=_metric(tag=tag,value=value,metric=metric,fiscal_period='Q2',
                    start_date=date(2026,4,1),end_date=date(2026,6,30),filed_date=date(2026,8,day))
                item=item.model_copy(update={'symbol':'ADM','cik':'0000007084',
                    'metadata':item.metadata.model_copy(update={
                        'source_url':'https://data.sec.gov/api/xbrl/companyfacts/CIK0000007084.json'})})
                rows.append(QuarterlyFundamentalRepository(session).save(item,
                    source_policy=resolve_sec_fundamental_policy()))
            records=retain_scoped_observations(rows,issuer='ADM',cik='0000007084',cutoff=cutoff)
        financial=target_financials(records,issuer='ADM',cik='0000007084',cutoff=cutoff,
            target={'period_start':'2026-04-01','period_end':'2026-06-30'},
            revenue_policy='report-total-revenue.v2')
        empty=dict(selected={},lines=[],evidence=[],limitations=[])
        financial.update(key_metrics=empty,comparatives=empty,segments=empty,
            annual=dict(empty,comparisons=dict(lines=[],evidence=[])))
        record={'issuer':'ADM','cik':'0000007084','cutoff':cutoff,'request':{'question':'Report'},
            'financial_revenue_policy':'report-total-revenue.v2',
            'financial_observations':records,'package':{'passages':factor_candidates([])},
            'report':{'claims':[],'limitations':[],'financials':financial,'answer_text':'\n'.join(financial['lines'])}}
        root=native_saved_report(record)['root_answer']
        cite=next(c for c in root['citations']if c['evidence']['metric']=='revenues')
        claim=next(c for c in root['claims']if cite['citation_id']in c['citation_ids'])
        answer=claim['text']
        if total_tag:
            assert '1000 USD' in answer and '800 USD' not in answer
        else:
            assert '800 USD' in answer
            assert 'this is revenue from contracts with customers, excluding assessed tax.' in answer.lower()
    finally:engine.dispose()


def test_table_introduction_notices_are_counted_once():
    from stock_mates.research.report_planner_led_writer import compose_report,TABLE_INTRO_COUNT_POLICY
    package={'limitations':['table_intro_unavailable:P1','table_intro_unavailable:P2',
        'table_intro_unavailable:P1','Another limitation.'],'gaps':[],'omissions':[],
        'unreviewed_sections':[],'label':'pool_direct'}
    financial={'lines':[],'selected':{},'target':{}}
    result=compose_report(generated={'claims':[],'limitations':[]},package=package,
        financials=financial,limitation_policy=TABLE_INTRO_COUNT_POLICY)
    notices=[s for s in result['limitations']if 'structural table introduction' in s.lower()]
    assert len(notices)==1 and '2 passages' in notices[0]
    assert 'P1' not in result['answer_text'] and 'Another limitation.' in result['answer_text']
