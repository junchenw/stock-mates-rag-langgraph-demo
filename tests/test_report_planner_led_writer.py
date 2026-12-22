from datetime import date
import sys
import pytest


def package(body='Customer concentration was 38%.'):
    from stock_mates.research.report_planner_led import factor_candidates
    return {'passages':factor_candidates([{'id':'P1','chunk_id':'native','body':body,'context':''}]),
            'gaps':[], 'omissions':[], 'limitations':[], 'unreviewed_sections':[]}


from tests.section_writer import output  # noqa: E402,F401  (#1349: the section reply shape)


def test_explicit_financial_target_never_substitutes_latest():
    from stock_mates.research.report_planner_led_writer import target_financials
    assert target_financials((),issuer='AAPL',cik='0000999001',cutoff='2026-10-09T00:00:00.000000Z',
        target={'period_start':'2026-04-01','period_end':'2026-06-30'})['lines']==[]
    with pytest.raises(ValueError,match='financial_target_invalid'):
        target_financials((),issuer='AAPL',cik='0000999001',cutoff='2026-10-09T00:00:00.000000Z',target={})


COMPARATIVE_CUTOFF = '2026-11-15T00:00:00.000000Z'
COMPARATIVE_TARGET = {'period_start': '2026-07-01', 'period_end': '2026-09-30'}
CURRENT_FILING = '0000999001-26-000010'


def comparative_row(kind='current', **overrides):
    """One synthetic 10-Q fact; `comparative` is the prior-year column of the current filing."""
    from datetime import date
    fields = dict(metric='revenues', tag='Revenues', value='1000', fiscal_year=2026, fiscal_period='Q3',
                  start_date=date(2026, 7, 1), end_date=date(2026, 9, 30), filed_date=date(2026, 10, 30),
                  accession_number=CURRENT_FILING)
    if kind == 'comparative':
        fields.update(value='900', start_date=date(2025, 7, 1), end_date=date(2025, 9, 30))
    elif kind == 'own_prior':
        fields.update(value='900', fiscal_year=2025, start_date=date(2025, 7, 1), end_date=date(2025, 9, 30),
                      filed_date=date(2025, 10, 30), accession_number='0000999001-25-000010')
    fields.update(overrides)
    return fields


def comparative_records(tmp_path, *facts):
    """Synthetic verified rows; no companyfacts acquisition."""
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from tests.test_quarterly_fundamental import _metric
    engine = create_engine_for_path(tmp_path / 'comparative.sqlite3')
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            rows = [QuarterlyFundamentalRepository(session).save(_metric(**fact),
                    source_policy=resolve_sec_fundamental_policy()) for fact in facts]
            return retain_scoped_observations(rows, issuer='AAPL', cik='0000999001', cutoff=COMPARATIVE_CUTOFF)
    finally:
        engine.dispose()


def comparatives_of(records, policy='report-financial-comparatives.v1'):
    from stock_mates.research.report_planner_led_writer import target_financials
    from stock_mates.research.report_financial_comparatives import select_financial_comparatives
    from stock_mates.research.report_source_first_financial import TOTAL_REVENUE_POLICY
    current = target_financials(records, issuer='AAPL', cik='0000999001', cutoff=COMPARATIVE_CUTOFF,
                                target=COMPARATIVE_TARGET, revenue_policy=TOTAL_REVENUE_POLICY)
    return current, select_financial_comparatives(records, issuer='AAPL', cik='0000999001',
        cutoff=COMPARATIVE_CUTOFF, selected=current['selected'], policy=policy)


def rows_by_period(records):
    from stock_mates.research.report_source_first_financial import verify_scoped_observations
    return {(r.metric, r.accession_number, r.period_end.isoformat(), r.tag): r for r in verify_scoped_observations(
        records, issuer='AAPL', cik='0000999001', cutoff=COMPARATIVE_CUTOFF)}


def test_comparative_line_states_prior_year_value_and_period(tmp_path):
    from stock_mates.research.report_source_first_financial import financial_citation_id, financial_evidence
    records = comparative_records(tmp_path, comparative_row(), comparative_row('comparative'),
        comparative_row(metric='net_income', tag='NetIncomeLoss', value='300'),
        comparative_row('comparative', metric='net_income', tag='NetIncomeLoss', value='250'))
    rows = rows_by_period(records)
    revenue = rows[('revenues', CURRENT_FILING, '2025-09-30', 'Revenues')]
    income = rows[('net_income', CURRENT_FILING, '2025-09-30', 'NetIncomeLoss')]
    current, result = comparatives_of(records)
    assert result['lines'] == [
        'Reported Revenue for FY2025 Q3, the three months ended September 30, 2025, as the prior-year '
        f'comparative in the FY2026 Q3 filing: 900 USD. [{financial_citation_id(revenue)}]',
        'Reported Net income (loss) attributable to parent for FY2025 Q3, the three months ended '
        f'September 30, 2025, as the prior-year comparative in the FY2026 Q3 filing: 250 USD. [{financial_citation_id(income)}]']
    assert result['selected'] == {'revenues': revenue.observation_id, 'net_income': income.observation_id}
    assert result['limitations'] == []
    assert result['evidence'][0] == {**financial_evidence(revenue), 'fiscal_year': 2025, 'fiscal_period': 'Q3',
        'filing_fiscal_year': 2026, 'filing_fiscal_period': 'Q3',
        'comparative_of': current['selected']['revenues'], 'citation_id': financial_citation_id(revenue)}


@pytest.mark.parametrize('facts', [
    [comparative_row()],
    [comparative_row(), comparative_row('own_prior')],
    [comparative_row(tag='RevenueFromContractWithCustomerExcludingAssessedTax'),
     comparative_row('comparative', tag='Revenues')],
], ids=['none_in_filing', 'other_filing_only', 'other_tag_only'])
def test_missing_comparative_stays_absent(tmp_path, facts):
    _, result = comparatives_of(comparative_records(tmp_path, *facts))
    assert result['lines'] == [] and result['evidence'] == []
    assert result['selected'] == {'revenues': None, 'net_income': None}
    assert result['limitations'] == ['Verified prior-year revenue comparative is unavailable in the FY2026 Q3 filing.']


def test_missing_comparative_ytd_only_stays_absent(tmp_path):
    from datetime import date
    records = comparative_records(tmp_path, comparative_row(),
        comparative_row('comparative', observation_kind='q3_ytd', start_date=date(2025, 1, 1)))
    _, result = comparatives_of(records)
    assert result['lines'] == []
    assert result['limitations'] == ['Verified prior-year revenue comparative is unavailable in the FY2026 Q3 filing.']


def test_missing_comparative_without_current_line_adds_nothing(tmp_path):
    _, result = comparatives_of(comparative_records(tmp_path, comparative_row('own_prior')))
    assert result == {'selected': {'revenues': None, 'net_income': None}, 'lines': [], 'evidence': [], 'limitations': []}


def test_conflicting_comparative_is_withheld(tmp_path):
    from datetime import date
    records = comparative_records(tmp_path, comparative_row(), comparative_row('comparative'),
        comparative_row('comparative', value='901', start_date=date(2025, 7, 2)))
    _, result = comparatives_of(records)
    assert result['lines'] == [] and result['selected']['revenues'] is None
    assert result['limitations'] == ['Verified prior-year revenue comparative is conflicting in the FY2026 Q3 filing.']


def test_equal_comparatives_tie_break_on_lowest_observation_id(tmp_path):
    from datetime import date
    records = comparative_records(tmp_path, comparative_row(), comparative_row('comparative'),
        comparative_row('comparative', start_date=date(2025, 7, 2)))
    from stock_mates.research.report_source_first_financial import verify_scoped_observations
    candidates = [r for r in verify_scoped_observations(records, issuer='AAPL', cik='0000999001',
                  cutoff=COMPARATIVE_CUTOFF) if r.period_end.isoformat() == '2025-09-30']
    assert len(candidates) == 2
    _, result = comparatives_of(records)
    assert result['selected']['revenues'] == min(r.observation_id for r in candidates)
    assert len(result['lines']) == 1


def test_compose_without_comparatives_is_byte_identical(tmp_path):
    from stock_mates.research.report_planner_led_writer import compose_report
    records = comparative_records(tmp_path, comparative_row(), comparative_row('comparative'))
    current, result = comparatives_of(records)
    generated = {'claims': [{'section': 'business', 'text': 'Claim. [P1]', 'citation_ids': ['P1'], 'topic_ids': ['T1']}],
                 'limitations': []}
    pack = {**package(), 'label': 'pool'}
    base = compose_report(generated=generated, package=pack, financials=current)
    composed = compose_report(generated=generated, package=pack, financials={**current, 'comparatives': result})
    assert base['answer_text'].replace(current['lines'][0], current['lines'][0] + '\n' + result['lines'][0]) == composed['answer_text']
    assert composed['limitations'] == base['limitations']
    empty = {**result, 'lines': [], 'evidence': [], 'limitations': []}
    assert compose_report(generated=generated, package=pack, financials={**current, 'comparatives': empty}) == {
        **base, 'financials': {**current, 'comparatives': empty}}


def test_comparative_limitation_follows_key_metric_limitations(tmp_path):
    from stock_mates.research.report_planner_led_writer import compose_report
    current, result = comparatives_of(comparative_records(tmp_path, comparative_row()))
    generated = {'claims': [], 'limitations': []}
    composed = compose_report(generated=generated, package={**package(), 'label': 'pool'},
        financials={**current, 'key_metrics': {'lines': [], 'limitations': ['Key metric gap.']}, 'comparatives': result})
    assert composed['limitations'][:2] == ['Key metric gap.', result['limitations'][0]]


def test_comparative_policy_is_versioned(tmp_path):
    records = comparative_records(tmp_path, comparative_row(), comparative_row('comparative'))
    with pytest.raises(ValueError, match='financial_comparative_policy_invalid'):
        comparatives_of(records, policy='report-financial-comparatives.v0')


def test_unlabelled_concept_comparative_stays_absent(tmp_path, monkeypatch):
    from stock_mates.research import report_financial_comparatives as comparatives
    monkeypatch.setattr(comparatives, 'CANONICAL_LABELS', {})
    _, result = comparatives_of(comparative_records(tmp_path, comparative_row(), comparative_row('comparative')))
    assert result['lines'] == [] and result['selected']['revenues'] is None
    assert result['limitations'] == ['Verified prior-year revenue comparative is unavailable in the FY2026 Q3 filing.']


def annual_records(tmp_path, *, prior=True, income=True, current_value='120', prior_value='100',periods=None,accession='0000999001-25-000001',years=(2025,2024),filing_year=2025,frames=None):
    from datetime import date, datetime, timezone
    from tests.test_financial_history import _metric, _policy
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.fundamental_history import AnnualFundamentalRepository
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    engine = create_engine_for_path(tmp_path / 'annual.sqlite3')
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            repository = AnnualFundamentalRepository(session)
            rows = []
            for metric, tag in [('revenues','Revenues')] + ([('net_income','NetIncomeLoss')] if income else []):
                for index,(year,value) in enumerate([(years[0],current_value)] + ([(years[1],prior_value)] if prior else [])):
                    start,end=(periods[index] if periods else (date(year,1,1),date(year,12,31)))
                    rows.append(repository.save(_metric(fetched_at=datetime(2026,1,1,tzinfo=timezone.utc),
                        value=value, tag=tag, metric=metric, fiscal_year=filing_year,
                        start_date=start, end_date=end, filed_date=date(2026,1,1),accession_number=accession).model_copy(
                            update={'frame':f'CY{end.year}' if frames is None else frames[index]}),
                        source_policy=_policy()))
            return retain_scoped_observations(rows,issuer='AAPL',cik='0000999001',cutoff='2026-11-15T00:00:00.000000Z')
    finally:
        engine.dispose()


def annual_of(records):
    from stock_mates.research.report_planner_led_writer import select_annual_financials
    return select_annual_financials(records,issuer='AAPL',cik='0000999001',cutoff=COMPARATIVE_CUTOFF,
                                   policy='report-financial-annual-lines.v1')


@pytest.mark.parametrize('prior,income,current,previous,amounts,comparisons', [
    (False,True,'120','100',2,0),(True,False,'120','100',2,1),
    (True,True,'0','100',4,0),(True,True,'120','0',4,0),(True,True,'120','-100',4,0)])
def test_annual_absence_and_unsafe_percentages_stay_explicit(tmp_path,prior,income,current,previous,amounts,comparisons):
    result = annual_of(annual_records(tmp_path,prior=prior,income=income,current_value=current,prior_value=previous))
    assert len(result['lines']) == amounts and len(result['comparisons']['lines']) == comparisons
    assert result['limitations']


def test_annual_uses_latest_period_across_metrics_and_ignores_quarters(tmp_path):
    annual=annual_records(tmp_path)
    without_current_income=[r for r in annual if not (r['metric']=='net_income' and r['period_end']=='2025-12-31')]
    quarters=comparative_records(tmp_path,comparative_row())
    rows=sorted([*without_current_income,*quarters],key=lambda r:(r['metric'],r['period_end'],r['filed_date'],r['observation_id']))
    result=annual_of(rows)
    assert {r['metric'] for r in result['evidence']}=={'revenues'}
    assert result['selected']['net_income']=={'current':None,'prior':None}
    assert {r['period_end'] for r in result['evidence']}=={'2025-12-31','2024-12-31'}


def test_annual_conflicts_are_not_silently_tiebroken(tmp_path):
    rows={r['observation_id']:r for facts in (annual_records(tmp_path/'a'),annual_records(tmp_path/'b',current_value='130')) for r in facts}
    result=annual_of(sorted(rows.values(),key=lambda r:(r['metric'],r['period_end'],r['filed_date'],r['observation_id'])))
    assert result['lines']==[] and result['comparisons']['lines']==[] and result['limitations']


def test_annual_accepts_adjacent_52_and_53_week_years(tmp_path):
    from datetime import date
    result=annual_of(annual_records(tmp_path,periods=[(date(2024,12,29),date(2025,12,27)),
                                                    (date(2023,12,24),date(2024,12,28))]))
    assert len(result['lines'])==4 and len(result['comparisons']['lines'])==2
    assert all('fiscal year ended' in line for line in result['lines'])


def test_annual_never_borrows_the_prior_from_another_filing(tmp_path):
    rows=[*annual_records(tmp_path/'a',prior=False),
          *(r for r in annual_records(tmp_path/'b',accession='0000999001-25-000002') if r['period_end']=='2024-12-31')]
    result=annual_of(sorted(rows,key=lambda r:(r['metric'],r['period_end'],r['filed_date'],r['observation_id'])))
    assert len(result['lines'])==2 and not result['comparisons']['lines']


def test_annual_comparison_uses_observation_period_labels_and_keeps_filing_labels(tmp_path):
    result=annual_of(annual_records(tmp_path))
    by_id={e['observation_id']:e for e in result['evidence']}
    for comparison in result['comparisons']['evidence']:
        for source in comparison['inputs']:
            amount=by_id[source['observation_id']]
            assert (source['fiscal_year'],source['fiscal_period'])==(amount['fiscal_year'],amount['fiscal_period'])
            assert source['filing_fiscal_year']==amount['filing_fiscal_year']


def test_annual_equal_decimal_representations_are_not_conflicts(tmp_path):
    rows={r['observation_id']:r for facts in (annual_records(tmp_path/'a'),annual_records(tmp_path/'b',current_value='120.0')) for r in facts}
    result=annual_of(sorted(rows.values(),key=lambda r:(r['metric'],r['period_end'],r['filed_date'],r['observation_id'])))
    assert len(result['lines'])==4 and len(result['comparisons']['lines'])==2


@pytest.mark.parametrize('periods,frames',[
    (None,[None,None]),(None,['CY2025','CY2024Q4']),
    ([(date(2023,2,1),date(2024,1,31)),(date(2022,2,1),date(2023,1,31))],['CY2024','CY2023']),
    ([(date(2023,7,1),date(2024,6,30)),(date(2022,7,1),date(2023,6,30))],['CY2024','CY2023']),
])
def test_annual_unreliable_year_metadata_retains_unknown_year(tmp_path,periods,frames):
    result=annual_of(annual_records(tmp_path,years=(2024,2023),periods=periods,frames=frames))
    assert len(result['lines'])==4 and len(result['comparisons']['lines'])==2
    assert all(e['fiscal_year'] is None for e in result['evidence'])
    assert all(i['fiscal_year'] is None for c in result['comparisons']['evidence'] for i in c['inputs'])
    assert {e['filing_fiscal_year'] for e in result['evidence']}=={2025}
    assert all('fiscal year ended' in line for line in result['lines'])


def _period_financial(annual_end):
    block = lambda: dict(selected={'revenues': 'q-prior'}, lines=['quarter comparative'], evidence=[{'x': 1}],
                         limitations=['comparative gap'])
    return {'target': {'period_start': '2025-03-30', 'period_end': '2025-06-28'},
            'selected': {'revenues': 'q', 'net_income': 'qi'}, 'lines': ['quarter line'], 'evidence': [{'q': 1}],
            'limitations': [],
            'key_metrics': {'selected': {'cash': None}, 'lines': ['cash line'], 'evidence': [{'k': 1}],
                            'limitations': ['Verified cash is unavailable for as of 2025-06-28.',
                                            'Verified operating cash flow is conflicting for fiscal year-to-date ending 2025-06-28.']},
            'comparatives': block(),
            'annual': {'selected': {}, 'lines': ['annual line'], 'evidence': [{'period_end': annual_end}],
                       'comparisons': {'lines': ['annual yoy'], 'evidence': []}, 'limitations': []}}


def _v5_financial(annual_end, *, target=True):
    """v4's input shape (segments block) around _period_financial; no target empties the quarter blocks."""
    financial = _period_financial(annual_end)
    block = lambda name: dict(selected={}, lines=[name], evidence=[], limitations=[])
    financial['segments'] = {'quarter': block('quarter segment line'), 'fiscal_year': block('fiscal-year segment line')}
    financial['key_metrics']['annual'] = dict(selected={'cash': 'fy'}, lines=['fiscal-year cash line'],
                                              evidence=[{'fy': 1}], limitations=[])
    if not target:
        financial.update(target=None, selected={'revenues': None, 'net_income': None}, lines=[], evidence=[])
    return financial


Q = lambda end: {'form': '10-Q', 'report_date': end}
K = lambda end: {'form': '10-K', 'report_date': end}


@pytest.mark.parametrize('annual_end,target,filings,limitations', [
    # A newer 10-Q without figures: the shown quarter is named, never presented as the latest (#1129).
    ('2024-09-28', True, [K('2024-09-28'), Q('2025-06-28'), Q('2025-09-27')],
     ['No verified quarterly figures are available for the Form 10-Q for the period ended 2025-09-27; '
      'the quarterly figures shown are for the period ended 2025-06-28.']),
    ('2024-09-28', True, [Q('2025-12-27'), Q('2025-09-27'), Q('2025-06-28'), Q('2025-06-28')],
     ['No verified quarterly figures are available for the Form 10-Q filings for the periods ended 2025-09-27 '
      'and 2025-12-27; the quarterly figures shown are for the period ended 2025-06-28.']),
    ('2024-09-28', True, [K('2024-09-28'), Q('2025-06-28')], []),
    # A 52/53-week period end and its filing's calendar report date are one period, never "without figures".
    ('2024-09-28', True, [K('2024-09-30'), Q('2025-06-30')], []),
    # The quarter is omitted: the omission line names the quarter with verified figures, then the newer 10-Q.
    ('2025-09-27', True, [K('2025-09-27'), Q('2025-12-27')],
     ['The annual report for the fiscal year ended 2025-09-27 is newer than the latest quarter with verified '
      'figures (ended 2025-06-28); quarterly figures, their prior-year comparatives, quarterly key metrics and '
      'quarterly segment and geographic lines are omitted; key metrics, segment and geographic lines are shown for '
      'the fiscal year.',
      'No verified quarterly figures are available for the Form 10-Q for the period ended 2025-12-27; '
      'no quarterly figures are shown.']),
    # A newer 10-K than the fiscal-year figures shown.
    ('2024-09-28', True, [K('2025-09-27'), Q('2025-06-28')],
     ['No verified fiscal-year figures are available for the Form 10-K for the fiscal year ended 2025-09-27; '
      'the fiscal-year figures shown are for the fiscal year ended 2024-09-28.']),
    # No quarter target at all: a report from filing text, with fiscal-year lines when stored.
    ('2024-09-28', False, [K('2025-09-27'), Q('2025-12-27')],
     ['No verified quarterly figures are available; quarterly figures, key metrics and segment lines are omitted.',
      'No verified fiscal-year figures are available for the Form 10-K for the fiscal year ended 2025-09-27; '
      'the fiscal-year figures shown are for the fiscal year ended 2024-09-28.']),
], ids=['newer_10q', 'two_newer_10qs', 'current', 'week_offset_same_period', 'quarter_omitted_newer_10q',
        'newer_10k', 'no_target'])
def test_financial_period_v5_names_the_periods_without_figures(annual_end, target, filings, limitations):
    from stock_mates.research.report_planner_led_writer import (
        FINANCIAL_PERIOD_POLICY, apply_financial_period, compose_report)
    financial = _v5_financial(annual_end, target=target)
    result = apply_financial_period(financial, FINANCIAL_PERIOD_POLICY, filings=filings)
    assert result['period']['policy'] == FINANCIAL_PERIOD_POLICY
    assert result['period']['limitations'] == limitations
    if not target:
        assert result['period']['quarter_omitted'] and result['lines'] == result['evidence'] == []
        for key in ('key_metrics', 'comparatives', 'segments'):
            assert result[key]['lines'] == result[key]['evidence'] == result[key]['limitations'] == []
        assert result['annual']['lines'] == ['annual line']
    generated = {'claims': [], 'limitations': []}
    package = {'limitations': [], 'gaps': [], 'omissions': [], 'unreviewed_sections': [], 'label': 'pool'}
    text = compose_report(generated=generated, package=package, financials=result)['answer_text']
    assert all(line in text for line in limitations) and 'latest reported quarter' not in text
    shown = [line for line in limitations if 'figures shown are for the period ended' in line]
    assert all(line.endswith('period ended 2025-06-28.') for line in shown)  # never a newer period


def test_financial_period_v5_requires_filings():
    from stock_mates.research.report_planner_led_writer import (
        FINANCIAL_PERIOD_POLICY, apply_financial_period, target_financials)
    with pytest.raises(ValueError, match='financial_period_policy_invalid'):
        apply_financial_period(_v5_financial('2024-09-28'), FINANCIAL_PERIOD_POLICY)
    empty = target_financials((), issuer='AAPL', cik='0000999001', cutoff='2026-10-09T00:00:00.000000Z', target=None)
    assert empty == {'target': None, 'selected': {'revenues': None, 'net_income': None},
                     'later_observation_ids': [], 'lines': [], 'evidence': [], 'limitations': []}
