"""#1217: honestly labelled utility-revenue and minority-interest-profit lines; synthetic only, zero network."""
from datetime import date

import pytest

from tests.test_report_key_metrics import CIK, CUTOFF, ISSUER, TARGET, rows_for

UTILITY = 'RegulatedAndUnregulatedOperatingRevenue'
PROFIT = 'ProfitLoss'
FALLBACKS = {'regulated_operating_revenue': UTILITY, 'profit_loss': PROFIT}
ANCHOR_KEY = {'cash_and_equivalents': 'CashAndCashEquivalentsAtCarryingValue'}
FY_ROW = dict(fy=2026, fp='FY', form='10-K', end='2026-09-30', filed='2026-10-05', accn='0000999001-26-000009',
              start='2025-10-01')
QUARTER_BEFORE = {'period_start': '2026-04-01', 'period_end': '2026-06-30'}


def sub(tmp_path, name):
    path = tmp_path / name
    path.mkdir()
    return path


def facts_rows(tmp_path, specs):
    """Store key-metric rows parsed from synthetic Companyfacts: (tag, unit, fact fields) per spec."""
    from stock_mates.config import Settings
    from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider, TickerEntry
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    provider = SecEdgarProvider(Settings(_env_file=None, sec_user_agent='Synthetic test contact@example.test'))
    engine = create_engine_for_path(tmp_path / 'fallback.sqlite3')
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            repository = QuarterlyKeyMetricRepository(session)
            for tag, fact in specs:
                row = dict(val=456, end='2026-09-30', start='2026-01-01', fy=2026, fp='Q3', form='10-Q',
                           filed='2026-10-02', accn='0000999001-26-000003')
                row.update(fact)
                payload = {'facts': {'us-gaap': {tag: {'units': {'USD': [row]}}}}}
                for value in provider._parse_key_metric_companyfacts(
                        TickerEntry(symbol=ISSUER, cik=CIK, company_name='Synthetic', exchange=None), payload):
                    repository.save(value, source_policy=resolve_sec_fundamental_policy())
            session.commit()
            return repository.list_for_symbol(ISSUER)
    finally:
        provider.close()
        engine.dispose()


def standard_anchor(tmp_path, metric, *, annual=False, end='2026-09-30'):
    """One verified standard revenue / net-income row for the quarter (or fiscal year) ending ``end``."""
    from tests.test_report_key_metrics import _annual_anchor_records
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from tests.test_quarterly_fundamental import _metric
    if annual:
        records = _annual_anchor_records(tmp_path, end)
        return tuple(r for r in records if r['metric'] == metric) if metric == 'revenues' else ()
    engine = create_engine_for_path(tmp_path / 'anchor.sqlite3')
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            row = QuarterlyFundamentalRepository(session).save(_metric(
                metric=metric, tag='Revenues' if metric == 'revenues' else 'NetIncomeLoss', fiscal_year=2026,
                fiscal_period='Q3', start_date=date(2026, 7, 1), end_date=date.fromisoformat(end),
                filed_date=date(2026, 10, 2)), source_policy=resolve_sec_fundamental_policy())
            return retain_scoped_observations((row,), issuer=ISSUER, cik=CIK, cutoff=CUTOFF)
    finally:
        engine.dispose()


def run(tmp_path, specs, *, target=TARGET, anchors=()):
    from stock_mates.research.report_key_metrics import retain_key_metric_observations, select_key_metrics
    rows = facts_rows(tmp_path, [(ANCHOR_KEY['cash_and_equivalents'], dict(start=None, val=5000)), *specs])
    kwargs = dict(issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target, financial_records=anchors)
    retained = retain_key_metric_observations(rows, sources=(), **kwargs)
    return retained, select_key_metrics(retained, industry_sic=None, **kwargs), kwargs


def fallback_lines(result):
    return [line for line in result['lines'] if 'regulated and unregulated' in line or 'including noncontrolling' in line]


def test_a_utility_only_revenue_gets_its_own_labelled_line(tmp_path):
    retained, result, _ = run(tmp_path, [(UTILITY, {})])
    lines = fallback_lines(result)
    assert len(lines) == 1
    assert lines[0].startswith('Reported regulated and unregulated operating revenue, fiscal year-to-date '
                               '2026-01-01 through 2026-09-30 (FY2026 Q3 filing): 456 USD. [')
    assert not any(line.startswith('Reported Revenue') or 'reported revenue' in line.lower() for line in result['lines'])
    assert result['selected']['regulated_operating_revenue'] is not None
    evidence = [e for e in result['evidence'] if e['metric'] == 'regulated_operating_revenue']
    assert evidence[0]['tag'] == UTILITY and 'not the standard revenue line' in evidence[0]['comparability_limit']
    assert 'regulated_operating_revenue' in {r['metric'] for r in retained}


def test_b_profit_loss_only_gets_its_own_line_and_net_income_stays_unavailable(tmp_path):
    from stock_mates.research.report_source_first_financial import financial_concept_evidence
    retained, result, _ = run(tmp_path, [(PROFIT, {'val': -77})])
    lines = fallback_lines(result)
    assert len(lines) == 1 and 'Reported profit (loss) including noncontrolling interests, fiscal year-to-date' in lines[0]
    assert ': -77 USD.' in lines[0]
    assert not any('net income' in line.lower() for line in result['lines'])
    item = next(e for e in result['evidence'] if e['metric'] == 'profit_loss')
    assert 'not net income attributable to the parent' in item['comparability_limit']
    concept = financial_concept_evidence(item, retained)
    assert concept['tag'] == PROFIT and concept['concept'] == 'profit (loss) including noncontrolling interests'


@pytest.mark.parametrize('metric,tag,standard', [('regulated_operating_revenue', UTILITY, 'revenues'),
                                                 ('profit_loss', PROFIT, 'net_income')])
def test_c_standard_figure_present_leaves_output_and_records_unchanged(tmp_path, metric, tag, standard):
    anchors = standard_anchor(sub(tmp_path, 'anchor'), standard)
    plain, plain_result, _ = run(sub(tmp_path, 'a'), [], anchors=anchors)
    with_fallback, result, _ = run(sub(tmp_path, 'b'), [(tag, {})], anchors=anchors)
    assert with_fallback == plain
    assert result['lines'] == plain_result['lines'] and result['evidence'] == plain_result['evidence']
    assert result['limitations'] == plain_result['limitations'] and result['selected'] == plain_result['selected']
    assert metric not in result['selected'] and fallback_lines(result) == []


def test_c_annual_standard_figure_blocks_only_its_own_fiscal_year_fallback(tmp_path):
    anchors = standard_anchor(sub(tmp_path, 'anchor'), 'revenues', annual=True)
    _, result, _ = run(sub(tmp_path, 'a'), [(PROFIT, dict(FY_ROW)), (UTILITY, dict(FY_ROW))],
                       target=QUARTER_BEFORE, anchors=anchors)
    annual = result['annual']
    assert [l for l in annual['lines'] if 'including noncontrolling' in l] != []  # no annual net income anchor
    assert not any('regulated and unregulated' in l for l in annual['lines'])  # the annual revenue anchor exists
    assert 'regulated_operating_revenue' not in annual['selected'] and 'profit_loss' in annual['selected']
    assert not any('regulated and unregulated' in l for l in annual['limitations'])


def test_c_receipt_replay_refuses_records_kept_for_an_absent_standard_figure(tmp_path):
    from stock_mates.research.report_key_metrics import verify_key_metric_observations
    retained, _, kwargs = run(sub(tmp_path, 'a'), [(UTILITY, {})])
    assert any(r['metric'] == 'regulated_operating_revenue' for r in retained)
    verify_key_metric_observations(retained, **kwargs)
    anchored = dict(kwargs, financial_records=standard_anchor(sub(tmp_path, 'b'), 'revenues'))
    with pytest.raises(ValueError, match='key_metric_scope_invalid'):
        verify_key_metric_observations(retained, **anchored)


def test_d_neither_concept_adds_no_line_limitation_or_selected_key(tmp_path):
    from tests.test_report_key_metrics import NEW_METRICS, METRICS
    retained, result, _ = run(tmp_path, [])
    assert list(result['selected']) == [*METRICS, *NEW_METRICS] and 'annual' not in result
    assert not any(m in str(result['limitations']) for m in ('regulated and unregulated', 'noncontrolling'))
    assert all(r['metric'] not in FALLBACKS for r in retained)


def test_e_quarter_ytd_and_fiscal_year_blocks_each_carry_the_line(tmp_path):
    retained, result, kwargs = run(sub(tmp_path, 'r'), [(PROFIT, dict(FY_ROW, val=900))], target=QUARTER_BEFORE,
                                   anchors=standard_anchor(sub(tmp_path, 'anchor'), 'revenues', annual=True))
    annual = [l for l in result['annual']['lines'] if 'including noncontrolling' in l]
    assert len(annual) == 1 and 'for the fiscal year 2025-10-01 through 2026-09-30 (FY2026 annual report): 900 USD' in annual[0]
    assert 'Fiscal-year total' in next(e for e in result['annual']['evidence'] if e['metric'] == 'profit_loss')[
        'comparability_limit']


def test_f_signs_and_conflicts_fail_closed_with_a_limitation_only_when_standard_is_absent(tmp_path):
    _, negative, _ = run(sub(tmp_path, 'n'), [(UTILITY, {'val': -1})])
    assert fallback_lines(negative) == [] and 'regulated_operating_revenue' not in negative['selected']
    assert ('Verified regulated and unregulated operating revenue is sign_invalid for fiscal year-to-date ending '
            '2026-09-30.') in negative['limitations']
    _, conflict, _ = run(sub(tmp_path, 'c'), [(PROFIT, {}), (PROFIT, {'val': 457})])
    assert fallback_lines(conflict) == []
    assert any('profit including noncontrolling interests is conflicting' in l for l in conflict['limitations'])
    _, loss, _ = run(sub(tmp_path, 'p'), [(PROFIT, {'val': -5})])
    assert ': -5 USD.' in fallback_lines(loss)[0]  # a loss is a valid figure


def test_g_provider_storage_and_report_declarations_agree():
    from stock_mates.data.providers import sec_edgar_provider as provider
    from stock_mates.research import report_key_metrics as report
    from stock_mates.storage import quarterly_key_metric as storage
    specs = {spec.metric: spec.tags for spec in provider.KEY_METRIC_SPECS}
    for metric, tag in FALLBACKS.items():
        assert specs[metric] == (tag,) and storage._SPECS[metric] == ((tag,), 'ytd')
        assert metric in provider.KEY_METRIC_DURATIONS and report._FALLBACKS[metric][0] == tag
    assert {m for m in report._FALLBACKS} == set(FALLBACKS)
    assert 'profit_loss' in report._SIGNED_V4 and 'regulated_operating_revenue' not in report._SIGNED_V4


def test_h_policy_v7_is_the_only_recorded_version():
    from stock_mates.research.report_key_metrics import POLICY, POLICIES, policy_for_period
    assert POLICY == 'report-key-metrics.v11' and POLICIES == {POLICY}
    assert policy_for_period('report-financial-period.v5') == POLICY


def test_ambiguous_utility_tags_are_not_mapped():
    from stock_mates.data.providers.sec_edgar_provider import KEY_METRIC_SPECS
    tags = {tag for spec in KEY_METRIC_SPECS for tag in spec.tags}
    assert {'ElectricUtilityRevenue', 'GasUtilityRevenue', 'ProfitLossIncludingPortionAttributableToNoncontrollingInterest'} & tags == set()


def test_preparation_inserts_the_new_rows_and_is_idempotent(tmp_path):
    first = facts_rows(tmp_path, [(UTILITY, {}), (PROFIT, {})])
    again = facts_rows(tmp_path, [(UTILITY, {}), (PROFIT, {})])
    assert len(first) == len(again) == 2 and {r.metric for r in first} == set(FALLBACKS)
