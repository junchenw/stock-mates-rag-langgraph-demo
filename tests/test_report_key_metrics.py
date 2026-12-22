"""Bounded key-metric ingestion, persistence, selection and replay; synthetic only."""
from datetime import date
from tests.plan_replies import as_context
import json

import pytest
from tests.section_writer import parse as section_parse
from tests.model_selection import models
from tests.synthetic_money import METRIC_AMOUNT


ISSUER = 'AAPL'
CIK = '0000999001'
CUTOFF = '2026-10-09T00:00:00.000000Z'
TARGET = {'period_start': '2026-07-01', 'period_end': '2026-09-30'}
METRICS = ('operating_cash_flow', 'capital_expenditures', 'cash_and_equivalents',
           'remaining_performance_obligations')
# #1098: report-key-metrics.v4's added company-level facts (first tag of two-tag metrics).
NEW_TAGS = {
    'operating_income': 'OperatingIncomeLoss',
    'research_and_development': 'ResearchAndDevelopmentExpense',
    'selling_general_and_administrative': 'SellingGeneralAndAdministrativeExpense',
    'share_repurchases': 'PaymentsForRepurchaseOfCommonStock', 'dividends_paid': 'PaymentsOfDividendsCommonStock',
    'long_term_debt': 'LongTermDebt', 'long_term_debt_current': 'LongTermDebtCurrent',
    'long_term_debt_noncurrent': 'LongTermDebtNoncurrent', 'current_marketable_securities': 'MarketableSecuritiesCurrent',
}
NEW_METRICS = tuple(NEW_TAGS)
NET_GAP = 1  # #1110: each shown block adds one net cash / net debt line or gap
# #1110 / #1196: short-term borrowing and current-debt facts; net-debt components, shown only when the figure uses them.
GATE_TAGS = {'commercial_paper': 'CommercialPaper', 'short_term_borrowings': 'ShortTermBorrowings',
             'other_short_term_borrowings': 'OtherShortTermBorrowings', 'debt_current': 'DebtCurrent'}


def key_metric_companyfacts(*, metric='operating_cash_flow', **updates):
    """Hand-authored USD Companyfacts shapes; contains no retained provider data."""
    tags = {
        'operating_cash_flow': 'NetCashProvidedByUsedInOperatingActivities',
        'capital_expenditures': 'PaymentsToAcquirePropertyPlantAndEquipment',
        'cash_and_equivalents': 'CashAndCashEquivalentsAtCarryingValue',
        'remaining_performance_obligations': 'RevenueRemainingPerformanceObligation',
        **NEW_TAGS, **GATE_TAGS, 'gross_profit': 'GrossProfit',
    }
    from stock_mates.data.providers.sec_edgar_provider import KEY_METRIC_DURATIONS
    row = dict(val={'operating_cash_flow': -123, 'operating_income': -77}.get(metric, 456),
        end='2026-09-30', fy=2026, fp='Q3', form='10-Q', filed='2026-10-02',
        accn='0000999001-26-000003')
    if metric in KEY_METRIC_DURATIONS:
        row['start'] = '2026-01-01'
    unit = updates.pop('unit', 'USD')
    tag = updates.pop('tag', tags[metric])
    row.update(updates)
    return {'facts': {'us-gaap': {tag: {'units': {unit: [row]}}}}}


def parsed(metric=METRICS[0], **updates):
    from stock_mates.config import Settings
    from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider, TickerEntry
    provider = SecEdgarProvider(Settings(_env_file=None, sec_user_agent='Synthetic test contact@example.test'))
    try:
        assert hasattr(provider, '_parse_key_metric_companyfacts'), 'key-metric ingestion is missing'
        return provider._parse_key_metric_companyfacts(
            TickerEntry(symbol=ISSUER, cik=CIK, company_name='Synthetic', exchange=None),
            key_metric_companyfacts(metric=metric, **updates))
    finally:
        provider.close()


def rows_for(tmp_path, specs):
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    engine = create_engine_for_path(tmp_path / 'key.sqlite3')
    init_database(engine)
    with create_session_factory(engine)() as session:
        repository = QuarterlyKeyMetricRepository(session)
        for metric, updates in specs:
            for value in parsed(metric, **updates):
                repository.save(value, source_policy=resolve_sec_fundamental_policy())
        session.commit()
        rows = repository.list_for_symbol(ISSUER)
    engine.dispose()
    return rows


def selection(tmp_path, specs, target=TARGET):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    rows = rows_for(tmp_path, specs)
    scoped = retain_key_metric_observations(rows, sources=(), issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target)
    return select_key_metrics(scoped, industry_sic=None, issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target)


FY_FILING = dict(fy=2026, fp='FY', form='10-K', end='2026-09-30', filed='2026-10-30')


@pytest.mark.parametrize('annual', [False, True])
@pytest.mark.parametrize('metric', (*METRICS, *NEW_METRICS))
def test_exact_tags_preserve_as_filed_value_and_shape(metric, annual):
    # #1096: a 10-K's fiscal-year facts keep the same shapes, with a full-year YTD; #1098 adds ten metrics.
    from decimal import Decimal
    from stock_mates.data.providers.sec_edgar_provider import KEY_METRIC_DURATIONS
    duration = metric in KEY_METRIC_DURATIONS
    values = parsed(metric, **(dict(FY_FILING, **({'start': '2025-10-01'} if duration else {})) if annual else {}))
    assert len(values) == 1
    value = values[0]
    assert value.value == Decimal(str({'operating_cash_flow': -123, 'operating_income': -77}.get(metric, 456)))
    assert value.unit == 'USD'
    assert value.observation_kind == ('ytd' if duration else 'instant')
    assert (value.start_date is None) == (not duration)


@pytest.mark.parametrize('metric,updates', [
    ('operating_income', {'unit': 'USD/shares'}),
    ('operating_income', {'start': '2026-07-01'}),  # a 10-Q's three-month Q3 fact is not YTD
    ('dividends_paid', {'tag': 'PaymentsOfDividendsMinorityInterest'}),
])
def test_v4_ingestion_rejects_wrong_units_three_month_facts_and_tags(metric, updates):
    assert parsed(metric, **updates) == []


def test_v4_two_tag_metrics_store_each_tag():
    assert [m.tag for m in parsed('dividends_paid', tag='PaymentsOfDividends')] == ['PaymentsOfDividends']
    assert [m.tag for m in parsed('current_marketable_securities', tag='ShortTermInvestments')] == ['ShortTermInvestments']


@pytest.mark.parametrize('updates', [
    {'unit': 'EUR'}, {'start': '2026-07-01'}, {'fp': 'Q4'}, {'form': '10-K'},
    {'start': '2026-01-01', 'end': '2025-12-31'},
    {'tag': 'PaymentsToAcquireProductiveAssets'},
    dict(FY_FILING, start='2026-04-01'), dict(FY_FILING, start='2025-10-01', form='10-Q'),
    dict(FY_FILING, start='2025-10-01', fp='Q4'),
])
def test_ingestion_rejects_nonpolicy_shapes_and_tags(updates):
    assert parsed('capital_expenditures', **updates) == []


def test_restricted_cash_total_never_substitutes():
    assert parsed('cash_and_equivalents', tag='CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents') == []


def test_four_lines_have_own_periods_and_complete_lineage(tmp_path):
    result = selection(tmp_path, [(metric, {}) for metric in METRICS])
    assert len(result['lines']) == len(result['evidence']) == 4
    assert list(result['selected']) == [*METRICS, *NEW_METRICS]
    assert 'fiscal year-to-date 2026-01-01 through 2026-09-30' in result['lines'][0]
    assert '-123 USD' in result['lines'][0]
    assert 'as of 2026-09-30' in result['lines'][2]
    assert len(result['limitations']) == len(NEW_METRICS) + NET_GAP
    assert not any(metric.replace('_', ' ') in line for metric in METRICS for line in result['limitations'])
    for evidence in result['evidence']:
        assert evidence['issuer'] == ISSUER and evidence['cik'] == CIK
        assert evidence['status'] == 'actual' and evidence['currency'] == 'USD'
        assert evidence['comparability_limit'] and evidence['tag']
        assert evidence['observation_id'] and evidence['observation_digest'] and evidence['source_policy_digest']
        assert evidence['form'] == '10-Q' and evidence['accession'] == '0000999001-26-000003'


@pytest.mark.parametrize('metric,updates,reason', [
    ('capital_expenditures', {'val': -1}, 'sign_invalid'),
    ('cash_and_equivalents', {'val': -1}, 'sign_invalid'),
    ('remaining_performance_obligations', {'val': -1}, 'sign_invalid'),
    ('operating_cash_flow', {'filed': '2026-10-10'}, 'unavailable'),
    ('operating_cash_flow', {'end': '2026-09-29'}, 'unavailable'),
    ('operating_cash_flow', {'unit': 'EUR'}, 'unavailable'),
])
def test_invalid_candidates_are_explicit_period_bound_gaps(tmp_path, metric, updates, reason):
    result = selection(tmp_path, [(metric, updates)])
    assert result['selected'][metric] is None
    assert any(metric.replace('_', ' ') in line and reason in line and '2026-09-30' in line
               for line in result['limitations'])
    if updates.get('filed') == '2026-10-10':
        assert len(result['later_observation_ids']) == 1


def test_empty_rows_give_one_gap_per_metric(tmp_path):
    result = selection(tmp_path, [])
    assert result['lines'] == [] and result['evidence'] == []
    assert len(result['limitations']) == len(METRICS) + len(NEW_METRICS) + NET_GAP


@pytest.mark.parametrize('metric', METRICS[:2])
@pytest.mark.parametrize('start', ['2025-12-31', '2026-01-02'])
def test_q1_ytd_requires_target_start(tmp_path, metric, start):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    target = {'period_start': '2026-01-01', 'period_end': '2026-03-31'}
    rows = rows_for(tmp_path, [(metric, {'start': start, 'end': '2026-03-31', 'fp': 'Q1'})])
    assert len(rows) == 1
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF)
    scoped = retain_key_metric_observations(rows, sources=(), target=target, **kwargs)
    assert scoped == ()
    result = select_key_metrics(scoped, industry_sic=None, target=target, **kwargs)
    assert result['selected'][metric] is None
    assert result['lines'] == [] and len(result['limitations']) == len(METRICS) + len(NEW_METRICS) + NET_GAP


@pytest.mark.parametrize('fp,end,start', [('Q1','2026-03-31','2026-01-01'),
    ('Q2','2026-06-30','2026-01-01'), ('Q3','2026-09-30','2026-01-01')])
def test_ytd_band_uses_own_fiscal_period(tmp_path, fp, end, start):
    result = selection(tmp_path, [('operating_cash_flow', {'fp': fp, 'start': start, 'end': end})],
        target={'period_start': {'Q1':'2026-01-01','Q2':'2026-04-01','Q3':'2026-07-01'}[fp], 'period_end': end})
    assert result['selected']['operating_cash_flow'] is not None


def test_conflicts_persist_idempotently_and_render_gap(tmp_path):
    result = selection(tmp_path, [('operating_cash_flow', {}), ('operating_cash_flow', {'val': -124}),
        ('operating_cash_flow', {})])
    assert result['selected']['operating_cash_flow'] is None
    assert any('conflicting' in line for line in result['limitations'])


def test_amendment_wins_before_filing_date(tmp_path):
    result = selection(tmp_path, [('operating_cash_flow', {'val': -100, 'filed':'2026-10-08'}),
        ('operating_cash_flow', {'val': -200, 'form':'10-Q/A', 'filed':'2026-10-07'})])
    assert '-200 USD' in result['lines'][0]


def test_comparatives_and_later_restated_comparatives_never_bind(tmp_path):
    result = selection(tmp_path, [('operating_cash_flow', {}),
        ('operating_cash_flow', {'val': -999, 'fy':2027, 'start':'2026-01-01'}),
        ('operating_cash_flow', {'val': -500, 'fy':2027, 'start':'2027-01-01', 'end':'2027-09-30'}),
        ('cash_and_equivalents', {'val':999, 'end':'2025-12-31'}),
        ('cash_and_equivalents', {})])
    assert '-123 USD' in result['lines'][0] and '-999 USD' not in str(result['lines'])
    assert any('456 USD' in line for line in result['lines'])


def test_rows_of_the_retired_diluted_eps_metric_are_never_read(tmp_path):
    """#1267: key metrics v8 drops diluted EPS; a stored row from before is kept but not listed or verified."""
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    engine = create_engine_for_path(tmp_path / 'retired.sqlite3'); init_database(engine)
    with create_session_factory(engine)() as session:
        repository = QuarterlyKeyMetricRepository(session)
        (value,) = parsed()
        row = repository.save(value, source_policy=resolve_sec_fundamental_policy())
        session.commit()
        row.metric = 'diluted_eps'  # as an earlier version stored it; it would fail verification if read
        session.commit()
        assert repository.list_for_symbol(ISSUER) == []
        assert repository.list_for_symbol_and_policy(ISSUER, source_policy=resolve_sec_fundamental_policy()) == []
    engine.dispose()
    assert parsed('operating_income', tag='EarningsPerShareDiluted', unit='USD/shares') == []


def test_repository_preserves_conflicts_and_policy_integrity(tmp_path):
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    engine = create_engine_for_path(tmp_path/'pipeline.sqlite3'); init_database(engine)
    with create_session_factory(engine)() as session:
        values = [*parsed(), *parsed(val=-124)]
        repository = QuarterlyKeyMetricRepository(session)
        for value in values:
            repository.save(value, source_policy=resolve_sec_fundamental_policy())
        session.commit()
        rows = repository.list_for_symbol(ISSUER)
        assert len(rows) == 2
        rows[0].unit = 'EUR'
        with pytest.raises(ValueError, match='integrity'):
            repository.list_for_symbol(ISSUER)
    engine.dispose()


def test_incompatible_key_metric_table_fails_closed(tmp_path):
    from stock_mates.storage.db import create_engine_for_path, init_database
    from stock_mates.storage.db import DocumentStorageSchemaError
    engine = create_engine_for_path(tmp_path/'bad.sqlite3')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE quarterly_key_metric_observation (observation_id TEXT PRIMARY KEY)')
    with pytest.raises(DocumentStorageSchemaError, match='incompatible'):
        init_database(engine)
    engine.dispose()


def test_nonfinite_companyfacts_fails_provider_validation():
    from stock_mates.data.exceptions import ProviderDataValidationError
    with pytest.raises(ProviderDataValidationError):
        parsed(val='NaN')


@pytest.mark.parametrize('metric', ['operating_cash_flow', 'remaining_performance_obligations'])
def test_narrative_monetary_amount_still_withheld_under_numeric_v8(metric):
    from tests.test_report_pool_direct import direct
    from tests.test_report_planner_led_writer import output
    brief, package = direct()
    text = metric.replace('_', ' ') + f' was {METRIC_AMOUNT}. [P1]'
    with pytest.raises(ValueError, match='writer_numeric_invalid'):
        section_parse(output(text), context=as_context(brief,package), package=package,
            numeric_policy='numeric-claim-policy.v11')


def seed_key_metrics(path, *, missing=False, gate=()):
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    engine = create_engine_for_path(path)
    with create_session_factory(engine)() as session:
        for metric in (*(METRICS[:-1] if missing else METRICS), *NEW_METRICS, *gate):
            for value in parsed(metric, end='2026-06-30', fp='Q2',
                                **({'val': 5000} if metric == 'cash_and_equivalents' else {})):
                QuarterlyKeyMetricRepository(session).save(value, source_policy=resolve_sec_fundamental_policy())
        session.commit()
    engine.dispose()


@pytest.mark.parametrize('tamper', ['policy','missing_policy','missing_records','line','value','evidence','extra_obligation'])
def test_resealed_key_metric_tampering_fails(tmp_path,tamper):
    from tests.test_report_financial_labels import native_receipt
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt, seal_record
    receipt,_,_=native_receipt(tmp_path)
    assert receipt.record.get('financial_key_metric_policy')=='report-key-metrics.v11'
    record=json.loads(json.dumps(receipt.record))
    if tamper=='policy':record['financial_key_metric_policy']='unknown'
    elif tamper=='missing_policy':record.pop('financial_key_metric_policy')
    elif tamper=='missing_records':record.pop('key_metric_observations')
    elif tamper=='line':record['report']['financials']['key_metrics']['lines'].append('Invented 123 USD.')
    elif tamper=='value':record['report']['financials']['key_metrics']['selected']['cash_and_equivalents']='a'*64
    elif tamper=='evidence':record['report']['financials']['key_metrics']['evidence'].append({'value':'123'})
    else:record['report']['financials']['key_metrics']['obligation_ids']=['cash']
    # #1185: an unknown or missing policy version is retired; every other change fails integrity.
    with pytest.raises(ValueError,match='planner_receipt_retired' if 'policy' in tamper else 'planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record':record,'receipt_digest':seal_record(record)}))


def test_comparative_only_later_filing_uses_existing_financial_period_anchor(tmp_path):
    from tests.test_quarterly_fundamental import _metric
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    key_rows=rows_for(tmp_path, [('operating_cash_flow', {}),
        ('operating_cash_flow', {'val':-999,'fy':2027,'filed':'2027-10-02'})])
    cutoff='2027-10-09T00:00:00.000000Z'
    engine=create_engine_for_path(tmp_path/'anchors.sqlite3');init_database(engine)
    with create_session_factory(engine)() as session:
        anchor=QuarterlyFundamentalRepository(session).save(_metric(fiscal_year=2027,fiscal_period='Q3',
            start_date=date(2027,7,1),end_date=date(2027,9,30),filed_date=date(2027,10,2)),
            source_policy=resolve_sec_fundamental_policy())
        records=retain_scoped_observations((anchor,),issuer=ISSUER,cik=CIK,cutoff=cutoff)
    engine.dispose()
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=cutoff, target=TARGET, financial_records=records)
    scoped = retain_key_metric_observations(key_rows, sources=(), **kwargs)
    assert len(scoped) == 1
    result = select_key_metrics(scoped, industry_sic=None, **kwargs)
    assert '-123 USD' in result['lines'][0] and '-999 USD' not in str(result['lines'])
    assert result['evidence'][0]['fiscal_year']==2026


@pytest.mark.parametrize('target,valid', [
    ({'period_start':'2026-06-12','period_end':'2026-09-30'}, True),
    ({'period_start':'2026-07-24','period_end':'2026-09-30'}, False),
    ({'period_start':'2026-06-11','period_end':'2026-09-30'}, False),
    ({'period_start':'2026-10-01','period_end':'2026-12-31'}, False),
])
def test_key_metric_target_preserves_existing_target_contract(target,valid):
    from stock_mates.research.report_planner_led_writer import target_financials
    from stock_mates.research.report_key_metrics import select_key_metrics
    kwargs=dict(issuer=ISSUER,cik=CIK,cutoff=CUTOFF,target=target)
    if valid:
        target_financials((),**kwargs)
        assert len(select_key_metrics((),industry_sic=None,**kwargs)['limitations'])==len(METRICS)+len(NEW_METRICS)+NET_GAP
    else:
        with pytest.raises(ValueError):target_financials((),**kwargs)
        with pytest.raises(ValueError):select_key_metrics((),industry_sic=None,**kwargs)


def test_native_generation_and_replay_exclude_comparative_only_key_metric(tmp_path):
    from tests.test_report_financial_labels import native_fixture
    from tests.test_report_planner_led_runtime import run_v2
    from tests.test_quarterly_fundamental import _metric
    from stock_mates.storage.db import create_engine_for_path,create_session_factory
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    path,build=native_fixture(tmp_path)
    engine=create_engine_for_path(path);factory=create_session_factory(engine)
    with factory() as session:
        for value in [*parsed(end='2026-06-30',fp='Q2'),
            *parsed(val=-999,fy=2027,end='2026-06-30',fp='Q2',filed='2027-08-02')]:
            QuarterlyKeyMetricRepository(session).save(value,source_policy=resolve_sec_fundamental_policy())
        QuarterlyFundamentalRepository(session).save(_metric(fiscal_year=2027,fiscal_period='Q2',
            start_date=date(2027,4,1),end_date=date(2027,6,30),filed_date=date(2027,8,2)),
            source_policy=resolve_sec_fundamental_policy())
        session.commit()
    engine.dispose()
    receipt,_,_=run_v2(tmp_path,database=(path,build),cutoff='2027-08-09T00:00:00.000000Z',
        target={'period_start':'2026-04-01','period_end':'2026-06-30'})
    assert receipt.record['financial_key_metric_policy'] == 'report-key-metrics.v11'
    assert len(receipt.record['key_metric_observations']) == 1
    lines=receipt.record['report']['financials']['key_metrics']['lines']
    assert '-123 USD' in lines[0] and '-999 USD' not in str(lines)
    assert verify_planner_receipt(receipt)==receipt


@pytest.mark.parametrize('metric', METRICS[:2])
def test_anchors_precede_target_and_duration_filters(tmp_path, metric):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    target = {'period_start': '2026-01-01', 'period_end': '2026-03-31'}
    rows = rows_for(tmp_path, [('cash_and_equivalents', {'end': '2026-03-31', 'fp': 'Q1'}),
        (metric, {'start': '2026-01-02', 'end': '2026-04-01', 'fp': 'Q1'})])
    assert len(rows) == 2
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF)
    retained = retain_key_metric_observations(rows, sources=(), target=target, **kwargs)
    assert retained == ()
    result = select_key_metrics(retained, industry_sic=None, target=target, **kwargs)
    assert result['lines'] == [] and len(result['limitations']) == len(METRICS) + len(NEW_METRICS) + NET_GAP


def test_history_does_not_grow_retention_and_late_ids_are_target_scoped(tmp_path):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    specs = [(metric, {}) for metric in METRICS]
    specs += [('operating_cash_flow', {'filed': '2026-10-10', 'val': -999})]
    history = [('cash_and_equivalents', {'fy': year, 'end': f'{year}-09-30',
        'filed': f'{year}-10-02'}) for year in range(2000, 2026)]
    history += [('cash_and_equivalents', {'end': '2025-09-30', 'filed': '2026-10-10'})]
    rows = rows_for(tmp_path, specs + history)
    target_rows = [row for row in rows if row.period_end == date(2026, 9, 30)]
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF)
    assert len(rows) == 32
    scoped = retain_key_metric_observations(rows, sources=(), target=TARGET, **kwargs)
    assert len(scoped) == 5
    assert scoped == retain_key_metric_observations(target_rows, sources=(), target=TARGET, **kwargs)
    result = select_key_metrics(scoped, industry_sic=None, target=TARGET, **kwargs)
    assert len(result['lines']) == 4 and '-999 USD' not in str(result['lines'])
    assert result['later_observation_ids'] == sorted(row.observation_id for row in target_rows
        if row.filed_date > date(2026, 10, 9))
    assert len(result['later_observation_ids']) == 1


def test_late_target_fact_retains_id_even_when_duration_start_is_ineligible(tmp_path):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    target = {'period_start': '2026-01-01', 'period_end': '2026-03-31'}
    rows = rows_for(tmp_path, [('capital_expenditures', {'start': '2026-01-02',
        'end': '2026-03-31', 'fp': 'Q1', 'filed': '2026-10-10'})])
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target)
    retained = retain_key_metric_observations(rows, sources=(), **kwargs)
    assert len(retained) == 1
    result = select_key_metrics(retained, industry_sic=None, **kwargs)
    assert result['later_observation_ids'] == [rows[0].observation_id]
    assert all(value is None for value in result['selected'].values())


def _records(rows):
    """Every row as a retained record, unscoped: the faults below hand verification out-of-scope records."""
    from stock_mates.research.report_key_metrics import _DATES, _FIELDS, _order
    return tuple(sorted(({field: (getattr(row, field).isoformat() if field in _DATES and getattr(row, field) is not None
                                  else getattr(row, field)) for field in _FIELDS} for row in rows), key=_order))


@pytest.mark.parametrize('fault', ['off_target', 'duration', 'duplicate', 'order', 'lineage', 'unknown_policy'])
def test_retained_observations_fail_closed(tmp_path, fault):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, verify_key_metric_observations
    rows = rows_for(tmp_path, [('cash_and_equivalents', {}), ('operating_cash_flow', {}),
        ('cash_and_equivalents', {'end': '2025-12-31'}),
        ('operating_cash_flow', {'start': '2026-01-02', 'end': '2026-03-31', 'fp': 'Q1'})])
    legacy = _records(rows)
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=TARGET)
    retained = retain_key_metric_observations(rows, sources=(), **kwargs)
    if fault == 'off_target': retained = tuple(r for r in legacy if r['period_end'] == '2025-12-31')
    elif fault == 'duration':
        retained = tuple(r for r in legacy if r['fiscal_period'] == 'Q1')
        kwargs['target'] = {'period_start': '2026-01-01', 'period_end': '2026-03-31'}
    elif fault == 'duplicate': retained = retained + retained
    elif fault == 'order': retained = tuple(reversed(retained))
    elif fault == 'lineage': retained = ({**retained[0], 'observation_digest': '0'*64}, *retained[1:])
    else: kwargs['policy'] = 'unknown'
    with pytest.raises(ValueError):
        verify_key_metric_observations(retained, **kwargs)


def _annual_anchor_records(tmp_path, end):
    """One verified 10-K revenue row ending ``end``: the annual lines' period (#1096)."""
    from datetime import datetime, timedelta, timezone
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.fundamental_history import AnnualFundamentalRepository
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from tests.test_financial_history import _metric, _policy
    engine = create_engine_for_path(tmp_path / 'annual.sqlite3'); init_database(engine)
    end = date.fromisoformat(end)
    with create_session_factory(engine)() as session:
        row = AnnualFundamentalRepository(session).save(_metric(
            fetched_at=datetime(2026, 10, 5, tzinfo=timezone.utc), value='130', tag='Revenues', metric='revenues',
            fiscal_year=end.year, start_date=end.replace(year=end.year - 1) + timedelta(days=1),
            end_date=end, filed_date=date(2026, 10, 5), accession_number='0000999001-26-000009'), source_policy=_policy())
        records = retain_scoped_observations((row,), issuer=ISSUER, cik=CIK, cutoff=CUTOFF)
    engine.dispose()
    return records


ANNUAL_ROW = dict(fy=2026, fp='FY', form='10-K', end='2026-09-30', filed='2026-10-05', accn='0000999001-26-000009')
QUARTER_BEFORE = {'period_start': '2026-04-01', 'period_end': '2026-06-30'}


def _fy(metric, **updates):
    return metric, {**ANNUAL_ROW, **({'start': '2025-10-01'} if metric in METRICS[:2] else {}), **updates}


@pytest.mark.parametrize('case', ['selected', 'amendment', 'conflicting', 'sign_invalid', 'unavailable', 'quarter_newer'])
def test_fiscal_year_block_ranks_gaps_and_leaves_the_quarter_path(tmp_path, case):
    """#1096: the annual block's amendment, conflict, sign and gap rules; and a newer quarter takes the quarter path."""
    from stock_mates.research.report_key_metrics import (
        retain_key_metric_observations, select_key_metrics, verify_key_metric_observations)
    specs = [_fy(m) for m in METRICS] if case != 'unavailable' else [_fy(METRICS[0])]
    if case == 'amendment':
        # Filed before the 10-K: the amendment wins on form, not date.
        specs.append(_fy(METRICS[1], form='10-K/A', val=789, filed='2026-10-04', accn='0000999001-26-000011'))
    elif case == 'conflicting':
        specs.append(_fy(METRICS[1], val=789, accn='0000999001-26-000011'))
    elif case == 'sign_invalid':
        specs[2] = _fy(METRICS[2], val=-5)
    target = QUARTER_BEFORE
    if case == 'quarter_newer':
        # The prior 10-K's rows are stored, and the 10-Q target (ending 2026-09-30) is newer.
        target = TARGET
        specs = [_fy(m, end='2025-09-30', fy=2025, start='2024-10-01') if m in METRICS[:2]
                 else _fy(m, end='2025-09-30', fy=2025) for m in METRICS] + [(m, {}) for m in METRICS]
    rows = rows_for(tmp_path, specs)
    records = _annual_anchor_records(tmp_path, '2025-09-30' if case == 'quarter_newer' else '2026-09-30')
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target, financial_records=records)
    retained = retain_key_metric_observations(rows, sources=(), **kwargs)
    verify_key_metric_observations(retained, **kwargs)
    result = select_key_metrics(retained, industry_sic=None, **kwargs)
    if case == 'quarter_newer':
        assert len(retained) == 4 and {r['fiscal_period'] for r in retained} == {'Q3'} and 'annual' not in result
        return
    annual = result['annual']
    # Only the four metrics seeded here; the other ten are unavailable gaps.
    annual['limitations'] = [line for line in annual['limitations']
                             if any(metric.replace('_', ' ') in line for metric in METRICS)]
    assert all('(FY2026 annual report)' in line for line in annual['lines'])
    if case == 'selected':
        assert len(annual['lines']) == 4 and annual['limitations'] == []
    elif case == 'amendment':
        assert any('789 USD' in line for line in annual['lines']) and annual['limitations'] == []
    elif case == 'conflicting':
        assert annual['limitations'] == [
            'Verified fiscal-year capital expenditures is conflicting for the fiscal year ended 2026-09-30.']
    elif case == 'sign_invalid':
        assert annual['limitations'] == [
            'Verified fiscal-year cash and equivalents is sign_invalid as of the fiscal year end 2026-09-30.']
    else:
        assert annual['limitations'] == [
            'Verified fiscal-year capital expenditures is unavailable for the fiscal year ended 2026-09-30.',
            'Verified fiscal-year cash and equivalents is unavailable as of the fiscal year end 2026-09-30.',
            'Verified fiscal-year remaining performance obligations is unavailable as of the fiscal year end 2026-09-30.']
    # An ineligible fiscal-year record (another year's) added to the receipt fails verification.
    extra = _records(rows_for(tmp_path / 'extra', [_fy(METRICS[2], end='2025-09-30', val=1)]))
    with pytest.raises(ValueError, match='key_metric_scope_invalid'):
        verify_key_metric_observations(tuple(sorted((*retained, *extra), key=lambda r: (r['metric'], r['period_end'],
            r['filed_date'], r['observation_id']))), **kwargs)


@pytest.mark.parametrize('case', ['own_period', 'preference_and_signs', 'annual'])
def test_v4_rules(tmp_path, case):
    """#1098: v4 keeps a filing's own period, prefers the first tag of two-tag metrics, allows negatives only
    where signed, and covers the fiscal-year block."""
    from stock_mates.research.report_key_metrics import (
        retain_key_metric_observations, select_key_metrics, verify_key_metric_observations)
    base = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF)
    if case == 'annual':
        rows = rows_for(tmp_path, [_fy(m, **({'start': '2025-10-01'} if m in {
            'operating_income', 'research_and_development', 'selling_general_and_administrative',
            'share_repurchases', 'dividends_paid'} else {})) for m in (*METRICS, *NEW_METRICS)])
        kwargs = dict(base, target=QUARTER_BEFORE, financial_records=_annual_anchor_records(tmp_path, '2026-09-30'))
        retained = retain_key_metric_observations(rows, sources=(), **kwargs)
        annual = select_key_metrics(retained, industry_sic=None, **kwargs)['annual']
        assert len(annual['lines']) == 13 and annual['limitations'] == [
            "Net cash or net debt is not calculated as of the fiscal year end 2026-09-30: the issuer's industry "
            'classification is unavailable.']
        assert any('long-term debt, including any current portion, as of the fiscal year end 2026-09-30' in line
                   for line in annual['lines'])
        return
    old = [(m, {}) for m in METRICS]
    if case == 'preference_and_signs':
        specs = [*old, ('dividends_paid', {'val': 300}), ('dividends_paid', {'tag': 'PaymentsOfDividends', 'val': 400}),
                 ('current_marketable_securities', {'tag': 'ShortTermInvestments'}), ('share_repurchases', {'val': -5}),
                 ('operating_income', {}), ('long_term_debt', {'val': 10}),
                 ('long_term_debt', {'val': 11})]
        rows = rows_for(tmp_path, specs)
        kwargs = dict(base, target=TARGET)
        result = select_key_metrics(retain_key_metric_observations(rows, sources=(), **kwargs), industry_sic=None, **kwargs)
        lines = '\n'.join(result['lines'])
        assert 'payments of dividends on common stock, fiscal year-to-date 2026-01-01 through 2026-09-30' in lines
        assert ': 300 USD.' in lines and ': 400 USD.' not in lines
        assert 'short-term investments, as of 2026-09-30' in lines
        assert ': -77 USD.' in lines and 'per diluted share' not in lines
        assert 'Verified share repurchases is sign_invalid for fiscal year-to-date ending 2026-09-30.' in result['limitations']
        assert 'Verified long-term debt is conflicting for as of 2026-09-30.' in result['limitations']
        return
    # A later-filed new-metric row on the target end, and a stray new-tag fact in the same filing
    # dated after its period (a subsequent-event instant).
    rows = rows_for(tmp_path, [*old, ('operating_income', {'filed': '2026-10-10'}),
                               ('long_term_debt', {'end': '2026-10-31'})])
    kwargs = dict(base, target=TARGET)
    extra = retain_key_metric_observations(rows, sources=(), **kwargs)
    assert {r['metric'] for r in extra} == {*METRICS, 'operating_income'}
    verify_key_metric_observations(extra, **kwargs)
    result = select_key_metrics(extra, industry_sic=None, **kwargs)
    assert all(result['selected'][m] for m in METRICS)  # the stray fact displaced nothing
    assert result['selected']['long_term_debt'] is None and len(result['later_observation_ids']) == 1


# --- #1110 / #1196: net cash / net debt (net-debt-calculation.v2) --------------------------------
TECH_SIC = '3571'
NONE = 'No commercial paper or short-term borrowings are reported in this filing.'
LEASES = 'Lease liabilities are not included.'
AS_FILED = ('Current debt is as filed and may include other current obligations (such as current lease '
            'liabilities).')
AMENDED = dict(form='10-Q/A', accn='0000999001-26-000007', filed='2026-10-05')


def net_debt(tmp_path, specs, *, sic=TECH_SIC, target=TARGET, financial_records=()):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    rows = rows_for(tmp_path, specs)
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target, financial_records=financial_records)
    retained = retain_key_metric_observations(rows, sources=(), **kwargs)
    return select_key_metrics(retained, industry_sic=sic, **kwargs)


def _net(block):
    found = [e for e in block['evidence'] if e['metric'] == 'net_cash_net_debt']
    assert len(found) <= 1
    return found[0] if found else None


def _gaps(block):
    return [line for line in block['limitations'] if line.startswith('Net cash or net debt')]


def _component_lines(block):
    return [line for line in block['lines'] if any(
        line.startswith(f'Reported {label},') for label in (
            'commercial paper', 'short-term borrowings', 'other short-term borrowings', 'current debt'))]


FULL = [('cash_and_equivalents', {'val': 6000}), ('current_marketable_securities', {'val': 2000}),
        ('long_term_debt_current', {'val': 500}), ('long_term_debt_noncurrent', {'val': 3000})]
PAIR = 'current portion of long-term debt 500 USD plus noncurrent portion 3000 USD'
CASH_SIDE = 'from cash and cash equivalents 6000 USD plus current marketable securities 2000 USD'


def test_ingestion_stores_component_tags_as_instants():
    for metric, tag in GATE_TAGS.items():
        values = parsed(metric)
        assert [(v.tag, v.observation_kind, v.unit) for v in values] == [(tag, 'instant', 'USD')]
        assert parsed(metric, unit='EUR') == []


def test_net_cash_pair_basis_never_adds_the_overlapping_total(tmp_path):
    result = net_debt(tmp_path, [*FULL, ('long_term_debt', {'val': 9999})])
    item = _net(result)
    assert (item['label'], item['basis'], item['result'], item['value'], item['securities_included']) == (
        'net_cash', 'current_plus_noncurrent', '-4500', '4500', True)
    assert result['lines'][-1] == (
        f'Calculated net cash as of 2026-09-30 (FY2026 Q3 filing): 4500 USD, {CASH_SIDE}, less debt 3500 USD '
        f'({PAIR}). {NONE} {LEASES} [{item["citation_id"]}]')
    assert '9999' not in result['lines'][-1] and _gaps(result) == [] and _component_lines(result) == []
    operands = {e['metric']: e for e in result['evidence'] if e['metric'] != 'net_cash_net_debt'}
    assert [i['metric'] for i in item['inputs']] == [
        'cash_and_equivalents', 'current_marketable_securities', 'long_term_debt_current', 'long_term_debt_noncurrent']
    assert item['roles'] == ['cash', 'securities', 'debt', 'debt']
    assert all(i == operands[i['metric']] for i in item['inputs'])
    assert item['citation_id'] == item['calculation_id'] and item['calculation_version'] == 'net-debt-calculation.v2'
    assert item['citation_id'] not in {i['citation_id'] for i in item['inputs']}
    for evidence in item['inputs']:
        assert next(l for l in result['lines'] if f"[{evidence['citation_id']}]" in l) != result['lines'][-1]


def test_net_debt_total_basis_with_untagged_securities(tmp_path):
    item_result = net_debt(tmp_path, [('cash_and_equivalents', {'val': 100}), ('long_term_debt', {'val': 350.5})])
    item = _net(item_result)
    assert (item['label'], item['basis'], item['value'], item['securities_included']) == ('net_debt', 'total', '250.5', False)
    assert item_result['lines'][-1] == (
        'Calculated net debt as of 2026-09-30 (FY2026 Q3 filing): 250.5 USD, from cash and cash equivalents 100 USD, '
        'less debt 350.5 USD (long-term debt total, including any current portion). Current marketable securities '
        f'are not reported in this filing and are not subtracted. {NONE} {LEASES} [{item["citation_id"]}]')


@pytest.mark.parametrize('specs,expected', [
    ([('cash_and_equivalents', {'val': 70}), ('long_term_debt', {'val': 70})], ('zero', '0')),
    ([('cash_and_equivalents', {'val': 70}), ('long_term_debt', {'val': 0})], ('net_cash', '70')),
    ([('cash_and_equivalents', {'val': 0}), ('long_term_debt', {'val': 5})], ('net_debt', '5')),
    # #1196: short-term borrowings flip net cash to net debt, or land exactly on zero.
    ([*FULL, ('short_term_borrowings', {'val': 4501})], ('net_debt', '1')),
    ([*FULL, ('commercial_paper', {'val': 4500})], ('zero', '0')),
])
def test_net_debt_signs(tmp_path, specs, expected):
    result = net_debt(tmp_path, specs)
    assert (_net(result)['label'], _net(result)['value']) == expected
    if expected[0] == 'zero':
        assert ('Calculated net cash or net debt as of 2026-09-30 (FY2026 Q3 filing): 0 USD (neither net cash nor '
                'net debt),') in result['lines'][-1]


_BANKS = 'it is not calculated for banks, brokers or insurers'
_INDUSTRY = "the issuer's industry classification is unavailable"
_CASH = 'cash and cash equivalents are unavailable'
_DEBT = 'no complete long-term debt figure is available'
_SECURITIES = 'current marketable securities are not verified'
_FILINGS = 'its figures come from different filings'
_OVERLAP = 'its short-term borrowing lines overlap and cannot be added without double counting'
_RECONCILE = 'its current debt does not reconcile with its separately tagged parts'
_TOTAL_SHORT = 'its total long-term debt may already include its short-term borrowings'
_UNVERIFIED = 'its short-term borrowing or current debt figures are not verified'
TOTAL = [*FULL[:2], ('long_term_debt', {'val': 3500})]


@pytest.mark.parametrize('specs,sic,reason', [
    (FULL, '6021', _BANKS), (FULL, '6211', _BANKS), (FULL, '6331', _BANKS), (FULL, '6000', _BANKS),
    (FULL, '6499', _BANKS), (FULL, None, _INDUSTRY), (FULL, '', _INDUSTRY), (FULL, '35A1', _INDUSTRY),
    (FULL, 3571, _INDUSTRY),
    (FULL[1:], TECH_SIC, _CASH),
    (FULL[:2], TECH_SIC, _DEBT),
    ([*FULL[:3]], TECH_SIC, _DEBT),
    ([*FULL[:2], FULL[3]], TECH_SIC, _DEBT),
    ([*FULL, ('cash_and_equivalents', {'val': 7})], TECH_SIC, _CASH),
    ([*FULL, ('current_marketable_securities', {'val': 7})], TECH_SIC, _SECURITIES),
    ([FULL[0], ('current_marketable_securities', {'val': -1}), *FULL[2:]], TECH_SIC, _SECURITIES),
    ([*FULL[:2], ('long_term_debt', {'val': -1})], TECH_SIC, _DEBT),
    ([*FULL[:2], ('long_term_debt', {'val': 10}), ('long_term_debt', {'val': 11})], TECH_SIC, _DEBT),
    # Debt from a same-period 10-Q/A (it also carries an anchor metric), cash from the 10-Q.
    ([*FULL[:2], ('operating_cash_flow', AMENDED), ('long_term_debt', AMENDED)], TECH_SIC, _FILINGS),
    # #1196: short-term borrowings that total the others only when they reconcile exactly.
    ([*FULL, ('short_term_borrowings', {'val': 9}), ('commercial_paper', {'val': 5})], TECH_SIC, _OVERLAP),
    ([*FULL, ('short_term_borrowings', {'val': 3}), ('commercial_paper', {'val': 5})], TECH_SIC, _OVERLAP),
    ([*FULL, ('short_term_borrowings', {'val': 9}), ('commercial_paper', {'val': 5}),
      ('other_short_term_borrowings', {'val': 3})], TECH_SIC, _OVERLAP),
    ([*FULL, ('short_term_borrowings', {'val': 5}), ('other_short_term_borrowings', {'val': 4})], TECH_SIC, _OVERLAP),
    # Current debt below its tagged parts, or beside a total that already holds the current portion.
    ([*FULL, ('debt_current', {'val': 499})], TECH_SIC, _RECONCILE),
    ([*FULL, ('debt_current', {'val': 0})], TECH_SIC, _RECONCILE),
    ([*FULL, ('debt_current', {'val': 500}), ('commercial_paper', {'val': 5})], TECH_SIC, _RECONCILE),
    ([*TOTAL, ('debt_current', {'val': 500})], TECH_SIC, _RECONCILE),
    ([*TOTAL, ('long_term_debt_current', {'val': 500}), ('debt_current', {'val': 500})], TECH_SIC, _RECONCILE),
    # A total that may already include short-term borrowings.
    ([*TOTAL, ('short_term_borrowings', {'val': 5})], TECH_SIC, _TOTAL_SHORT),
    ([*TOTAL, ('commercial_paper', {'val': 5})], TECH_SIC, _TOTAL_SHORT),
    # Conflicting or negative components.
    ([*FULL, ('commercial_paper', {'val': 0}), ('commercial_paper', {'val': 3})], TECH_SIC, _UNVERIFIED),
    ([*FULL, ('short_term_borrowings', {'val': -5})], TECH_SIC, _UNVERIFIED),
    ([*FULL, ('debt_current', {'val': 600}), ('debt_current', {'val': 601})], TECH_SIC, _UNVERIFIED),
    # A component only in another filing for the same period (either direction), or a disagreeing one.
    ([*FULL, ('operating_cash_flow', AMENDED), ('commercial_paper', dict(AMENDED, val=5))], TECH_SIC, _FILINGS),
    ([*((m, dict(AMENDED, **u)) for m, u in FULL), ('operating_cash_flow', AMENDED), ('commercial_paper', {'val': 5})],
     TECH_SIC, _FILINGS),
    ([*FULL, ('commercial_paper', {'val': 5}), ('operating_cash_flow', AMENDED),
      ('commercial_paper', dict(AMENDED, val=6))], TECH_SIC, _FILINGS),
    ([*FULL, ('operating_cash_flow', AMENDED), ('debt_current', dict(AMENDED, val=500))], TECH_SIC, _FILINGS),
])
def test_net_debt_gaps_never_show_a_partial_figure(tmp_path, specs, sic, reason):
    result = net_debt(tmp_path, specs, sic=sic)
    assert _net(result) is None and not any(line.startswith('Calculated net') for line in result['lines'])
    assert _gaps(result) == [f'Net cash or net debt is not calculated as of 2026-09-30: {reason}.']
    assert _component_lines(result) == []  # components appear only beside a figure that uses them


CP, STB, OSTB, DC = 'commercial_paper', 'short_term_borrowings', 'other_short_term_borrowings', 'debt_current'


@pytest.mark.parametrize('extra,debt,roles,metrics,detail', [
    ([(CP, {'val': 10})], '3510', ['short_term'], [CP], f'{PAIR}, plus commercial paper 10 USD'),
    ([(STB, {'val': 10})], '3510', ['short_term'], [STB], f'{PAIR}, plus short-term borrowings 10 USD'),
    ([(OSTB, {'val': 10})], '3510', ['short_term'], [OSTB], f'{PAIR}, plus other short-term borrowings 10 USD'),
    # Siblings: commercial paper and other short-term borrowings are added together.
    ([(OSTB, {'val': 4}), (CP, {'val': 10})], '3514', ['short_term', 'short_term'], [CP, OSTB],
     f'{PAIR}, plus commercial paper 10 USD plus other short-term borrowings 4 USD'),
    # Short-term borrowings that equal the others are their total: added once.
    ([(STB, {'val': 14}), (CP, {'val': 10}), (OSTB, {'val': 4})], '3514', ['short_term', 'check', 'check'],
     [STB, CP, OSTB], f'{PAIR}, plus short-term borrowings 14 USD, which equal commercial paper 10 USD plus other '
     'short-term borrowings 4 USD'),
    ([(STB, {'val': 10}), (CP, {'val': 10})], '3510', ['short_term', 'check'], [STB, CP],
     f'{PAIR}, plus short-term borrowings 10 USD, which equal commercial paper 10 USD'),
    # A zero commercial paper tag counts as absent.
    ([(STB, {'val': 10}), (CP, {'val': 0})], '3510', ['short_term'], [STB], f'{PAIR}, plus short-term borrowings 10 USD'),
    # Current debt that equals its tagged parts is a cited check, never added.
    ([(DC, {'val': 500})], '3500', ['check'], [DC], f'{PAIR}; current debt as filed, 500 USD, equals the current portion'),
    ([(CP, {'val': 10}), (DC, {'val': 510})], '3510', ['short_term', 'check'], [CP, DC],
     f'{PAIR}, plus commercial paper 10 USD; current debt as filed, 510 USD, equals the current portion plus these '
     'borrowings'),
])
def test_short_term_borrowings_are_added_once_and_cited(tmp_path, extra, debt, roles, metrics, detail):
    result = net_debt(tmp_path, [*FULL, ('long_term_debt', {'val': 9999}), *extra])
    item = _net(result)
    assert item is not None, _gaps(result)
    assert _gaps(result) == [] and item['basis'] == 'current_plus_noncurrent'
    assert item['roles'] == ['cash', 'securities', 'debt', 'debt', *roles]
    value = format(8000 - int(debt))
    assert result['lines'][-1] == (
        f'Calculated net cash as of 2026-09-30 (FY2026 Q3 filing): {value} USD, {CASH_SIDE}, less debt {debt} USD '
        f'({detail}). {LEASES if "short_term" in roles else NONE + " " + LEASES} [{item["citation_id"]}]')
    # Every added or checking component is its own cited line, just before the figure, and in the inputs.
    components = item['inputs'][4:]
    assert [i['metric'] for i in components] == metrics
    lines = _component_lines(result)
    assert lines == result['lines'][-1 - len(components):-1]
    assert [l.split('[')[-1] for l in lines] == [i['citation_id'] + ']' for i in components]
    assert all(l.startswith('Reported ') and ', as of 2026-09-30 (FY2026 Q3 filing): ' in l for l in lines)
    assert all(e in result['evidence'] for e in components)
    assert '9999' not in result['lines'][-1]


def test_current_debt_above_its_parts_is_the_whole_current_figure_with_its_own_wording(tmp_path):
    """Q2 B: debt = current debt as filed + noncurrent portion; the line never claims leases are excluded."""
    result = net_debt(tmp_path, [*FULL, ('commercial_paper', {'val': 10}), ('debt_current', {'val': 900})])
    item = _net(result)
    assert (item['basis'], item['value'], item['label']) == ('debt_current_plus_noncurrent', '4100', 'net_cash')
    assert [i['metric'] for i in item['inputs']] == [
        'cash_and_equivalents', 'current_marketable_securities', 'debt_current', 'long_term_debt_noncurrent',
        'long_term_debt_current', 'commercial_paper']
    assert item['roles'] == ['cash', 'securities', 'debt', 'debt', 'check', 'check']
    assert result['lines'][-1] == (
        f'Calculated net cash as of 2026-09-30 (FY2026 Q3 filing): 4100 USD, {CASH_SIDE}, less debt 3900 USD '
        '(current debt as filed 900 USD plus noncurrent portion 3000 USD; current debt exceeds the current portion '
        f'of long-term debt 500 USD plus commercial paper 10 USD). {AS_FILED} [{item["citation_id"]}]')
    assert LEASES not in result['lines'][-1] and 'not included' not in result['lines'][-1]
    assert [l.split(',')[0] for l in _component_lines(result)] == ['Reported current debt', 'Reported commercial paper']
    bare = net_debt(tmp_path / 'b', [*FULL, ('debt_current', {'val': 501})])
    assert _net(bare)['value'] == '4499' and bare['lines'][-1].endswith(f'of long-term debt 500 USD). {AS_FILED} '
                                                                        f'[{_net(bare)["citation_id"]}]')
    # A reconciled short-term total is named once, with its parts, never summed beside them in the prose.
    total = net_debt(tmp_path / 't', [*FULL, ('short_term_borrowings', {'val': 14}), ('commercial_paper', {'val': 10}),
                                      ('other_short_term_borrowings', {'val': 4}), ('debt_current', {'val': 520})])
    item = _net(total)
    assert (item['basis'], item['value']) == ('debt_current_plus_noncurrent', '4480')
    assert total['lines'][-1] == (
        f'Calculated net cash as of 2026-09-30 (FY2026 Q3 filing): 4480 USD, {CASH_SIDE}, less debt 3520 USD '
        '(current debt as filed 520 USD plus noncurrent portion 3000 USD; current debt exceeds the current portion '
        'of long-term debt 500 USD plus short-term borrowings 14 USD, which equal commercial paper 10 USD plus other '
        f'short-term borrowings 4 USD). {AS_FILED} [{item["citation_id"]}]')
    # A lone short-term borrowings line, and the summed siblings, read without a "which equal" phrase.
    for name, extra, tail in (
            ('s', [('short_term_borrowings', {'val': 14})], 'plus short-term borrowings 14 USD). '),
            ('p', [('commercial_paper', {'val': 10}), ('other_short_term_borrowings', {'val': 4})],
             'plus commercial paper 10 USD plus other short-term borrowings 4 USD). ')):
        lone = net_debt(tmp_path / name, [*FULL, *extra, ('debt_current', {'val': 520})])
        assert _net(lone)['basis'] == 'debt_current_plus_noncurrent' and 'which equal' not in lone['lines'][-1]
        assert lone['lines'][-1].endswith(f'portion of long-term debt 500 USD {tail}{AS_FILED} '
                                          f'[{_net(lone)["citation_id"]}]')
    # Every other figure keeps the leases wording.
    plain = net_debt(tmp_path / 'c', [*FULL, ('commercial_paper', {'val': 10})])
    assert LEASES in plain['lines'][-1] and AS_FILED not in plain['lines'][-1]


@pytest.mark.parametrize('extra', [
    [('commercial_paper', {'val': 0})],
    [('commercial_paper', {'val': 5, 'end': '2026-06-30', 'fp': 'Q2'})],  # another period end
    [('short_term_borrowings', {'val': 5, 'accn': '0000999001-27-000001', 'filed': '2027-01-02'})],  # filed later
    # The same value in the same period's 10-Q/A agrees, so it is added once.
    [('operating_cash_flow', AMENDED), ('commercial_paper', dict(AMENDED, val=0))],
])
def test_components_ignore_zero_other_period_and_later_facts(tmp_path, extra):
    result = net_debt(tmp_path, [*FULL, *extra])
    assert _net(result)['value'] == '4500' and _gaps(result) == [] and _component_lines(result) == []
    assert NONE in result['lines'][-1]


def test_agreeing_amendment_component_is_added_once(tmp_path):
    result = net_debt(tmp_path, [*FULL, ('commercial_paper', {'val': 5}), ('operating_cash_flow', AMENDED),
                                 ('commercial_paper', dict(AMENDED, val=5))])
    item = _net(result)
    assert item['value'] == '4495' and item['roles'][-1:] == ['short_term']
    assert item['inputs'][-1]['accession'] == item['accession']


def test_bank_with_borrowings_and_absent_tags_add_no_noise(tmp_path):
    bank = net_debt(tmp_path, [*FULL, ('short_term_borrowings', {'val': 50})], sic='6021')
    assert _gaps(bank) == [f'Net cash or net debt is not calculated as of 2026-09-30: {_BANKS}.']
    assert _component_lines(bank) == [] and not any('borrowings' in l for l in bank['limitations'][:-1])
    result = net_debt(tmp_path / 'reit', FULL, sic='6798')
    assert _net(result) is not None
    assert not any(word in line for line in (*result['lines'], *result['limitations'])
                   for word in ('ommercial paper is', 'short-term borrowings is', 'current debt is'))
    assert set(result['selected']) == {*METRICS, *NEW_METRICS}


def test_no_quarter_target_has_no_net_debt_line_or_gap(tmp_path):
    from stock_mates.research.report_key_metrics import select_key_metrics
    result = select_key_metrics((), issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=None, industry_sic=TECH_SIC)
    assert result['lines'] == [] and result['limitations'] == []


def test_fiscal_year_net_debt_replaces_the_quarter_gap(tmp_path):
    from stock_mates.research.report_planner_led_writer import _with_fiscal_year_key_metrics
    records = _annual_anchor_records(tmp_path, '2026-09-30')
    result = net_debt(tmp_path, [_fy(m, val=v) for m, v in (('cash_and_equivalents', 10), ('long_term_debt', 25))],
                      target=QUARTER_BEFORE, financial_records=records)
    assert _gaps(result) == [f'Net cash or net debt is not calculated as of 2026-06-30: {_CASH}.']
    annual = result['annual']
    assert _net(annual)['value'] == '15' and _gaps(annual) == []
    assert annual['lines'][-1].startswith(
        'Calculated net debt as of the fiscal year end 2026-09-30 (FY2026 annual report): 15 USD,')
    shown = _with_fiscal_year_key_metrics({'target': QUARTER_BEFORE, 'lines': [], 'evidence': [],
        'annual': {'evidence': [{'period_end': '2026-09-30'}]}, 'key_metrics': result})['key_metrics']
    assert _gaps(shown) == [] and _net(shown) == _net(annual)
    gap = net_debt(tmp_path / 'b', [_fy('cash_and_equivalents', val=10)], target=QUARTER_BEFORE,
                   financial_records=records)['annual']
    assert _gaps(gap) == [f'Net cash or net debt is not calculated as of the fiscal year end 2026-09-30: {_DEBT}.']


def test_fiscal_year_components_are_their_own(tmp_path):
    """The annual block adds the 10-K's own fiscal-year components; a quarter component never reaches it."""
    records = _annual_anchor_records(tmp_path, '2026-09-30')
    specs = [*((m, dict(u, end='2026-06-30', fp='Q2')) for m, u in FULL),
             ('short_term_borrowings', {'val': 7, 'end': '2026-06-30', 'fp': 'Q2'}),
             *(_fy(m, **u) for m, u in FULL), _fy('commercial_paper', val=20)]
    result = net_debt(tmp_path, specs, target=QUARTER_BEFORE, financial_records=records)
    assert _net(result)['value'] == '4493' and _net(result)['inputs'][-1]['metric'] == 'short_term_borrowings'
    annual = result['annual']
    item = _net(annual)
    assert item['value'] == '4480' and [i['metric'] for i in item['inputs'][4:]] == ['commercial_paper']
    assert _component_lines(annual) == [
        'Reported commercial paper, as of the fiscal year end 2026-09-30 (FY2026 annual report): 20 USD. '
        f"[{item['inputs'][-1]['citation_id']}]"]
    assert all(i['fiscal_period'] == 'FY' for i in item['inputs'])


def test_net_debt_lines_pass_the_safety_screen(tmp_path):
    from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
    from stock_mates.research.prompts import answer_has_safety_issues
    texts = [*net_debt(tmp_path, [*FULL, ('short_term_borrowings', {'val': 14}), ('commercial_paper', {'val': 10}),
                                  ('other_short_term_borrowings', {'val': 4}), ('debt_current', {'val': 514})])['lines'],
             *net_debt(tmp_path / 'b', [*FULL, ('debt_current', {'val': 900})])['lines'][-2:],
             *net_debt(tmp_path / 'c', [*FULL, ('short_term_borrowings', {'val': 14}), ('commercial_paper', {'val': 10}),
                                        ('other_short_term_borrowings', {'val': 4}),
                                        ('debt_current', {'val': 520})])['lines'][-4:],
             *(f'Net cash or net debt is not calculated as of 2026-09-30: {r}.'
               for r in (_OVERLAP, _RECONCILE, _TOTAL_SHORT, _UNVERIFIED))]
    for text in texts:
        assert not answer_has_safety_issues(text + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)


@pytest.mark.parametrize('current_debt,roles', [
    (1368, ['short_term', 'check', 'check', 'check']),  # equal: a check
    (99999, ['debt', 'check', 'check', 'check', 'check'])])  # larger: the whole current figure, the longest line
def test_receipt_bound_covers_the_worst_case(tmp_path, current_debt, roles):
    """Both blocks, every metric and all four components used: short-term borrowings totalling commercial paper
    and other short-term borrowings, and current debt reconciling with the current portion plus them."""
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_key_metrics import (
        key_metric_receipt_bound, retain_key_metric_observations, select_key_metrics)
    ytd = {'operating_cash_flow', 'capital_expenditures', 'operating_income', 'research_and_development',
           'selling_general_and_administrative', 'share_repurchases', 'dividends_paid'}
    every = (*METRICS, *NEW_METRICS, *GATE_TAGS)
    value = {'cash_and_equivalents': 999999, 'short_term_borrowings': 912, 'debt_current': current_debt}
    specs = [*((m, {'end': '2026-06-30', 'fp': 'Q2', 'val': value.get(m, 456)}) for m in every),
             *(_fy(m, val=value.get(m, 456), **({'start': '2025-10-01'} if m in ytd else {})) for m in every)]
    rows = rows_for(tmp_path, specs)
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=QUARTER_BEFORE,
                  financial_records=_annual_anchor_records(tmp_path, '2026-09-30'))
    retained = retain_key_metric_observations(rows, sources=(), **kwargs)
    assert {r['metric'] for r in retained} >= set(GATE_TAGS)
    result = select_key_metrics(retained, industry_sic=TECH_SIC, **kwargs)
    for block in (result, result['annual']):
        assert _net(block)['roles'][-len(roles):] == roles and len(_component_lines(block)) == 4
    assert 4 * len(canonical_json_bytes_v1(result)) <= key_metric_receipt_bound(retained)


def _late_identity():
    """The product's usual shape: the identity is fetched seconds after the report's cutoff, so the context's
    planner-visible industry block withholds SIC while the recorded issuer identity keeps it (#1110)."""
    from datetime import datetime, timezone
    from tests.test_whole_filing_coverage import _issuer_identity
    identity = _issuer_identity()
    return identity.model_copy(update={'sic': TECH_SIC, 'metadata': identity.metadata.model_copy(
        update={'fetched_at': datetime(2026, 10, 9, 0, 0, 7, tzinfo=timezone.utc)})})


def _net_receipt(tmp_path, gate=()):
    from tests.test_report_financial_labels import native_fixture
    from tests.test_report_planner_led_runtime import run_v2
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    path, build = native_fixture(tmp_path)
    seed_key_metrics(path, gate=gate)
    receipt, _, _ = run_v2(tmp_path, database=(path, build), cutoff=CUTOFF, issuer_identity=_late_identity())
    verify_planner_receipt(receipt)
    context = receipt.record['company_context']['context']
    assert context['industry']['sic'] is None and context['issuer']['sic'] == TECH_SIC
    assert 'sic_observed_after_cutoff' in context['unknowns']
    return receipt


@pytest.mark.parametrize('tamper', ['result', 'label', 'basis', 'line', 'operand', 'sic', 'dropped', 'roles',
                                    'component_value', 'component_dropped', 'component_line', 'policy_v5'])
def test_resealed_net_debt_tampering_fails(tmp_path, tamper):
    """Replay recomputes the figure from the receipt's own records; every resealed edit fails or retires.
    ``result``, ``label``, ``basis``, ``roles`` and ``line`` reach the recompute itself; ``sic`` fails at the
    plan, which binds the recorded context and its identity (#1290); ``operand``, ``dropped`` and the component edits fail at
    the row digest, the recompute and the component's own line."""
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    receipt = _net_receipt(tmp_path, gate=('commercial_paper',))
    record = json.loads(json.dumps(receipt.record))
    key = record['report']['financials']['key_metrics']
    item = _net(key)
    assert item is not None and record['financial_key_metric_policy'] == 'report-key-metrics.v11'
    assert (item['value'], item['roles'][-1]) == ('4088', 'short_term')
    if tamper == 'result': item['result'] = '-1'
    elif tamper == 'label': item['label'] = 'net_debt'
    elif tamper == 'basis': item['basis'] = 'total'
    elif tamper == 'roles': item['roles'][-1] = 'check'
    elif tamper == 'line': key['lines'][-1] = key['lines'][-1].replace('net cash', 'net debt', 1)
    elif tamper == 'operand':
        cash = next(r for r in record['key_metric_observations'] if r['metric'] == 'cash_and_equivalents')
        assert '"5000"' in cash['observation_json']
        cash['observation_json'] = cash['observation_json'].replace('"5000"', '"6000"')
    elif tamper == 'sic':
        harmless = json.loads(json.dumps(record))
        harmless['company_context']['context']['issuer']['sic'] = '3572'
        with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
            verify_planner_receipt(receipt.model_copy(update={'record': harmless, 'receipt_digest': seal_record(harmless)}))
        record['company_context']['context']['issuer']['sic'] = '6021'
    elif tamper == 'dropped':
        record['key_metric_observations'] = [r for r in record['key_metric_observations']
                                             if r['metric'] != 'long_term_debt_current']
    elif tamper == 'component_value':
        paper = next(r for r in record['key_metric_observations'] if r['metric'] == 'commercial_paper')
        paper['observation_json'] = paper['observation_json'].replace('"456"', '"457"')
    elif tamper == 'component_dropped':
        record['key_metric_observations'] = [r for r in record['key_metric_observations']
                                             if r['metric'] != 'commercial_paper']
    elif tamper == 'component_line':
        index = next(i for i, l in enumerate(key['lines']) if l.startswith('Reported commercial paper,'))
        key['lines'][index] = key['lines'][index].replace(': 456 USD.', ': 465 USD.')
    else: record['financial_key_metric_policy'] = 'report-key-metrics.v5'
    with pytest.raises(ValueError, match='planner_receipt_retired' if tamper == 'policy_v5'
                       else 'planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))


@pytest.mark.parametrize('context,sic', [
    ({'issuer': {'sic': '3571'}, 'industry': {'sic': None}}, '3571'),  # observed seconds after the cutoff
    ({'issuer': {'sic': '6021'}, 'industry': {'sic': '6021'}}, '6021'),
    ({'issuer': {'sic': None}, 'industry': {'sic': None}}, None), (None, None),
])
def test_industry_code_is_the_recorded_identity_code(context, sic):
    from stock_mates.research.report_key_metrics import industry_sic
    assert industry_sic(context) == sic


def test_receipt_component_row_is_added_cited_and_replays(tmp_path):
    """#1196: a non-zero commercial paper fact is added to the figure with its own cited claim and output; the
    saved report and replay agree."""
    receipt = _net_receipt(tmp_path, gate=('commercial_paper',))
    key = receipt.record['report']['financials']['key_metrics']
    item = _net(key)
    assert _gaps(key) == [] and item['inputs'][-1]['metric'] == 'commercial_paper'
    paper = item['inputs'][-1]
    line = next(l for l in key['lines'] if f"[{paper['citation_id']}]" in l)
    assert line.startswith('Reported commercial paper, as of 2026-06-30 (FY2026 Q2 filing): 456 USD.')
    answer = receipt.record['saved_report']['root_answer']
    assert [c['citation_ids'] for c in answer['claims'] if c['claim_id'] == paper['observation_id']] == [
        [paper['citation_id']]]
    assert 'plus commercial paper 456 USD' in key['lines'][-1] and line in answer['answer_text']


# --- #1131 row 2: a total-debt gap never contradicts printed debt parts -------------------------
PARTS_ONLY = 'Verified long-term debt is not available as one total as of 2026-09-30; its current and noncurrent portions are shown as separate lines.'
TOTAL_GAP = 'Verified long-term debt is unavailable for as of 2026-09-30.'


@pytest.mark.parametrize('specs, expected, absent', [
    (FULL, PARTS_ONLY, TOTAL_GAP),
    (FULL[:3], TOTAL_GAP, PARTS_ONLY),
    ([*FULL, ('long_term_debt', {'val': 10}), ('long_term_debt', {'val': 11})],
     'Verified long-term debt is conflicting for as of 2026-09-30.', PARTS_ONLY),
])
def test_total_debt_gap_names_its_printed_parts(tmp_path, specs, expected, absent):
    result = net_debt(tmp_path, specs)
    assert expected in result['limitations'] and absent not in result['limitations']


@pytest.mark.parametrize('both', [True, False])
def test_fiscal_year_total_debt_gap_names_its_printed_parts(tmp_path, both):
    specs = [_fy(m) for m in METRICS] + [_fy('long_term_debt_current', val=500),
                                        *([_fy('long_term_debt_noncurrent', val=3000)] if both else [])]
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=QUARTER_BEFORE,
                  financial_records=_annual_anchor_records(tmp_path, '2026-09-30'))
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    retained = retain_key_metric_observations(rows_for(tmp_path, specs), sources=(), **kwargs)
    annual = select_key_metrics(retained, industry_sic=None, **kwargs)['annual']
    parts = ('Verified fiscal-year long-term debt is not available as one total as of the fiscal year end 2026-09-30; '
             'its current and noncurrent portions are shown as separate lines.')
    gap = 'Verified fiscal-year long-term debt is unavailable as of the fiscal year end 2026-09-30.'
    assert (parts in annual['limitations'], gap in annual['limitations']) == (both, not both)


@pytest.mark.parametrize('label, state', [('Operating loss', 'verified'),
                                          ('Total consolidated adjusted earnings', 'conflicting'),
                                          (None, 'unverified')])
def test_fiscal_year_operating_income_follows_its_presentation_state(tmp_path, label, state):
    """#1605 (key metrics v11) on the fiscal-year block: verified and unverified keep the line, the evidence naming the
    state; conflicting has no line, only the fiscal-year stated note, and never an absence claim."""
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    from tests.test_report_key_metric_presentation import STATEMENT, source
    rows = rows_for(tmp_path, [_fy('operating_income', start='2025-10-01')])
    sources = () if label is None else (source([(STATEMENT, [(label, '77', '0', '-')])], accession=ANNUAL_ROW['accn'],
                                               start='2025-10-01', end='2026-09-30'),)
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=QUARTER_BEFORE,
                  financial_records=_annual_anchor_records(tmp_path, '2026-09-30'))
    retained = retain_key_metric_observations(rows, sources=sources, **kwargs)
    [record] = retained
    assert record['presentation']['state'] == state
    annual = select_key_metrics(retained, industry_sic=None, **kwargs)['annual']
    lines = [x for x in annual['lines'] if 'operating income' in x]
    notes = [x for x in annual['limitations'] if 'operating income' in x.lower()]
    if state == 'conflicting':
        assert lines == [] and annual['selected']['operating_income'] is None
        assert notes == ["Fiscal-year operating income is not shown for the fiscal year ended 2026-09-30: the value "
                         "tagged as operating income (loss) is labelled 'Total consolidated adjusted earnings' in the "
                         "filing."]
    else:
        assert len(lines) == 1 and notes == []
        [item] = [e for e in annual['evidence'] if e['metric'] == 'operating_income']
        assert item['presentation'] == {'state': state,
                                        'reason': None if state == 'verified' else 'document_not_in_sources'}
