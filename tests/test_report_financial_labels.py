"""Canonical financial concept labels on quarter lines (#875); filing captions are not shown (#1107).

Synthetic filings and zero network only.
"""
from datetime import date, datetime, timezone
import json

import pytest

from tests.model_selection import models
from stock_mates.research.report_planner_led_writer import target_financials

CUTOFF = '2026-10-09T00:00:00.000000Z'
TARGET = {'period_start': '2026-04-01', 'period_end': '2026-06-30'}
CANONICAL = 'Net income (loss) attributable to parent'
REVENUE_POLICY = 'report-total-revenue.v2'
# Real inline-XBRL shape (#1107): the header sits in hidden markup, facts carry a transformation format
# and the caption cell spans columns. Under the retired caption policy this never bound.
REAL_SHAPE = dict(hidden_header=True, caption_attrs='colspan="3"',
                  fact_attrs='xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12" '
                             'format="ixt:num-dot-decimal"')
RETIRED_NOTICE = 'The filing caption could not be verified safely'


def filing(caption='Net loss attributable to Apple', *, fact='30', sign='-',
           tag='g:NetIncomeLoss', extra='', unit='iso:USD',
           start='2026-04-01', end='2026-06-30', entity='0000999001',
           namespace='http://fasb.org/us-gaap/2025', fact_attrs='', caption_attrs='',
           accepted_at=None, accession='0000999001-26-000001', context_id='q', hidden_header=False):
    from tests.test_whole_filing_coverage import _filing_fixture
    header = f'''<ix:header><ix:resources>
        <x:context id="{context_id}"><x:entity><x:identifier scheme="http://www.sec.gov/CIK">{entity}</x:identifier></x:entity>
          <x:period><x:startDate>{start}</x:startDate><x:endDate>{end}</x:endDate></x:period></x:context>
        <x:unit id="usd"><x:measure>{unit}</x:measure></x:unit>
      </ix:resources></ix:header>'''
    if hidden_header:
        header = f'<div style="display:none">{header}</div>'
    html = f'''<html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
        xmlns:x="http://www.xbrl.org/2003/instance"
        xmlns:g="{namespace}" xmlns:iso="http://www.xbrl.org/2003/iso4217">
      <head><title>Synthetic filing</title></head><body>
      {header}
      <h2>Part I</h2><h2>Item 1. Financial statements</h2>
      <table><tr><th>Caption</th><th>Quarter</th></tr>
        <tr><th {caption_attrs}>{caption}</th><td><ix:nonFraction name="{tag}" contextRef="{context_id}" unitRef="usd" sign="{sign}" {fact_attrs}>{fact}</ix:nonFraction></td></tr>
      </table>{extra}<h2>Item 2. Management discussion</h2><p>Enterprise software contracts.</p>
      </body></html>'''
    return _filing_fixture(form='10-Q', accession=accession,
        accepted_at=accepted_at or datetime(2026, 8, 1, tzinfo=timezone.utc),
        report_date=date(2026, 6, 30), content=html)


def observations(tmp_path, *, tag='NetIncomeLoss', metric='net_income', value='-30'):
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from tests.test_quarterly_fundamental import _metric
    engine = create_engine_for_path(tmp_path / 'facts.sqlite3')
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            row = QuarterlyFundamentalRepository(session).save(_metric(
                metric=metric, tag=tag, value=value, fiscal_period='Q2',
                start_date=date(2026, 4, 1), end_date=date(2026, 6, 30),
                filed_date=date(2026, 8, 1)), source_policy=resolve_sec_fundamental_policy())
            return retain_scoped_observations((row,), issuer='AAPL', cik='0000999001', cutoff=CUTOFF)
    finally:
        engine.dispose()


def render(records, **kwargs):
    return target_financials(records, issuer='AAPL', cik='0000999001', cutoff=CUTOFF, target=TARGET, **kwargs)


# Golden lines, captured from the retired caption path's canonical fallback before its deletion (#1107):
# the quarter line text stays byte-identical. Contract revenue keeps the total-revenue v2 wording.
GOLDEN = [
    ('Revenues', 'revenues', 'Reported Revenue for FY2026 Q2: -30 USD. [{}]'),
    ('RevenuesNetOfInterestExpense', 'revenues', 'Reported Revenue, net of interest expense for FY2026 Q2: -30 USD. [{}]'),
    ('RevenueFromContractWithCustomerExcludingAssessedTax', 'revenues',
     'Reported revenue for FY2026 Q2: -30 USD. [{}] This is revenue from contracts with customers, excluding assessed tax.'),
    ('NetIncomeLoss', 'net_income', 'Reported ' + CANONICAL + ' for FY2026 Q2: -30 USD. [{}]'),
]


@pytest.mark.parametrize('tag,metric,line', GOLDEN, ids=[g[0] for g in GOLDEN])
def test_quarter_lines_keep_the_canonical_wording(tmp_path, tag, metric, line):
    from stock_mates.research.report_source_first_financial import financial_citation_id, verify_scoped_observations
    records = observations(tmp_path, tag=tag, metric=metric)
    row, = verify_scoped_observations(records, issuer='AAPL', cik='0000999001', cutoff=CUTOFF)
    result = render(records, revenue_policy=REVENUE_POLICY)
    assert result['lines'] == [line.format(financial_citation_id(row))]
    assert not {'captions', 'caption_limitations'} & set(result)


@pytest.mark.parametrize('tag,label', [
    ('SalesRevenueNet', 'Sales revenue, net'),
    ('RevenueFromContractWithCustomerIncludingAssessedTax', 'Revenue from contracts with customers, including assessed tax'),
])
def test_other_canonical_concept_labels(tag, label):
    from stock_mates.research.report_source_first_financial import CANONICAL_LABELS
    assert CANONICAL_LABELS[tag] == label


def native_fixture(tmp_path, *, source_kwargs=None, revenue_facts=()):
    """Real native persistence/index loader, with a synthetic annual and quarter."""
    import sqlite3
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from tests.test_quarterly_fundamental import _metric
    from tests.test_report_source_first import _filing
    sources = (_filing('10-K', '0000999001-25-000099', 1,
        '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>'), filing(**(source_kwargs or {})))
    chunks = tuple(c for s in sources for c in s.chunks)
    build = build_document_index_metadata_v3(chunks=chunks, sqlite_version=sqlite3.sqlite_version)
    path = tmp_path / 'native.sqlite3'
    engine = create_engine_for_path(path)
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            for source in sources:
                DocumentSnapshotRepository(session).save(source.snapshot)
                SecPrimaryFilingMetadataV2Repository(session).save(source.metadata)
            ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).publish(
                build=build, structural_documents=tuple(s.document for s in sources), chunks=chunks, route_bindings=())
            QuarterlyFundamentalRepository(session).save(_metric(metric='net_income', tag='NetIncomeLoss', value='-30',
                fiscal_period='Q2', start_date=date(2026, 4, 1), end_date=date(2026, 6, 30), filed_date=date(2026, 8, 1)),
                source_policy=resolve_sec_fundamental_policy())
            for tag, value in revenue_facts:
                QuarterlyFundamentalRepository(session).save(_metric(metric='revenues', tag=tag, value=value,
                    fiscal_period='Q2', start_date=date(2026, 4, 1), end_date=date(2026, 6, 30), filed_date=date(2026, 8, 1)),
                    source_policy=resolve_sec_fundamental_policy())
            session.commit()
    finally:
        engine.dispose()
    return path, build.build_id


def native_receipt(tmp_path, *, source_kwargs=None, revenue_facts=()):
    from tests.test_report_planner_led_runtime import run_v2
    database = native_fixture(tmp_path, source_kwargs=source_kwargs, revenue_facts=revenue_facts)
    return run_v2(tmp_path, database=database, cutoff=CUTOFF, target=TARGET)


def _resealed(receipt, change):
    from stock_mates.research.report_planner_led_receipt import seal_record, native_saved_report
    record = json.loads(json.dumps(receipt.record))
    change(record)
    record['saved_report'] = native_saved_report(record)
    return receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})


def _add_caption_policy(record):
    record['financial_caption_policy'] = 'report-financial-captions.v1'


def _add_caption_records(record):
    record['report']['financials']['captions'] = []
    record['report']['financials']['caption_limitations'] = []


def _add_caption_nodes(record):
    record['sources'][-1]['caption_nodes'] = {'nodes': []}


def _with_policy(change):
    return lambda record: (_add_caption_policy(record), change(record))


@pytest.mark.parametrize('change', [_add_caption_policy, _with_policy(_add_caption_records),
                                    _with_policy(_add_caption_nodes)], ids=['policy', 'records', 'nodes'])
def test_receipts_under_the_caption_policy_are_retired(tmp_path, change):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    receipt, _, _ = native_receipt(tmp_path)
    with pytest.raises(ValueError, match='^planner_receipt_retired$'):
        verify_planner_receipt(_resealed(receipt, change))


@pytest.mark.parametrize('change', [_add_caption_records, _add_caption_nodes], ids=['records', 'nodes'])
def test_caption_fields_without_the_policy_fail_integrity(tmp_path, change):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    receipt, _, _ = native_receipt(tmp_path)
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(_resealed(receipt, change))


def test_resealed_quarter_line_label_edit_fails_replay(tmp_path):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    receipt, _, _ = native_receipt(tmp_path)

    def relabel(record):
        old = record['report']['financials']['lines'][0]
        new = old.replace(CANONICAL, 'Net loss attributable to Apple')
        assert new != old
        record['report']['financials']['lines'][0] = new
        record['report']['answer_text'] = record['report']['answer_text'].replace(old, new)
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(_resealed(receipt, relabel))


@pytest.mark.parametrize('tag,label', [('Revenues', 'Revenue'),
                                       ('RevenuesNetOfInterestExpense', 'Revenue, net of interest expense')])
def test_replayed_revenue_claims_keep_the_canonical_label(tmp_path, tag, label):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    receipt, _, _ = native_receipt(tmp_path, revenue_facts=[(tag, '234066000')])
    verify_planner_receipt(receipt)
    # Derived lines (#1395) quote the revenue as an input; the label rule is for the reported lines.
    claims = [c['text'] for c in receipt.record['saved_report']['root_answer']['claims']
              if '234066000 USD' in c['text'] and not c['text'].startswith('Calculated ')]
    assert claims and all(c.startswith(f'Reported {label} for FY2026 Q2: 234066000 USD. [') for c in claims)


def test_quarter_claim_is_canonical_numeric_support(tmp_path):
    receipt, _, directory = native_receipt(tmp_path)
    saved = receipt.record['saved_report']['root_answer']
    claim = next(c for c in saved['claims'] if '-30 USD' in c['text'])
    assert claim['text'].startswith('Reported ' + CANONICAL + ' for FY2026 Q2: -30 USD. [')
    assert claim['citation_ids'] and any(c['citation_id'] in claim['citation_ids']
                                         for c in saved['citations'])
