"""Derived figure lines (#1395): formulas, periods, signs and missing inputs on synthetic filings only."""
from datetime import date

import pytest

from tests.test_report_key_metrics import CIK, ISSUER, parsed
from tests.synthetic_money import COMPACT_MONEY_CASES, FREE_CASH_FLOW_COMPACT, FREE_CASH_FLOW_RAW, RENDERED_COMPACT_AMOUNT, RENDERED_RAW_AMOUNT

CUTOFF = '2026-11-15T00:00:00.000000Z'
FILING = '0000999001-26-000010'
PRIOR_FILING = '0000999001-25-000010'
Q3 = {'period_start': '2026-07-01', 'period_end': '2026-09-30'}


def fact(metric='revenues', value='1000', *, kind='direct_quarter', start=date(2026, 7, 1), end=date(2026, 9, 30),
         period='Q3', year=2026, accession=FILING, filed=date(2026, 10, 30)):
    tag = 'Revenues' if metric == 'revenues' else 'NetIncomeLoss'
    return dict(metric=metric, tag=tag, value=value, fiscal_year=year, fiscal_period=period, start_date=start,
                end_date=end, filed_date=filed, accession_number=accession, observation_kind=kind)


def quarter_facts(*, revenue=('1000', '800'), income=('200', '150'), ytd=(('2700', '2400'), ('540', '480'))):
    """A Q3 10-Q: three months and nine months, each with the same filing's prior-year column."""
    out = [fact(value=revenue[0]), fact(value=revenue[1], start=date(2025, 7, 1), end=date(2025, 9, 30)),
           fact('net_income', income[0]), fact('net_income', income[1], start=date(2025, 7, 1), end=date(2025, 9, 30))]
    if ytd is not None:
        for metric, (now, then) in zip(('revenues', 'net_income'), ytd):
            out += [fact(metric, now, kind='q3_ytd', start=date(2026, 1, 1)),
                    fact(metric, then, kind='q3_ytd', start=date(2025, 1, 1), end=date(2025, 9, 30))]
    return out


def key(metric, value, *, tag=None, start='2026-01-01', end='2026-09-30', fp='Q3', accn=FILING):
    updates = dict(val=value, start=start, end=end, fp=fp, accn=accn, filed='2026-10-30')
    if tag:
        updates['tag'] = tag
    return metric, updates


KEYS = (key('operating_income', 450), key('gross_profit', 1200, tag='GrossProfit'),
        key('operating_cash_flow', 600), key('capital_expenditures', 100))


def statement_sources(keys, label='Operating income'):
    """One synthetic filing per operating-income key whose statement prints it under ``label`` (#1605)."""
    from tests.test_report_key_metric_presentation import STATEMENT, source
    return tuple(source([(STATEMENT, [(label, str(abs(u['val'])), '0', '-' if u['val'] < 0 else '')])],
                        accession=u['accn'], start=u['start'], end=u['end'])
                 for metric, u in keys if metric == 'operating_income')


def records_for(tmp_path, facts, keys, target=Q3, sources=None):
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_key_metrics import retain_key_metric_observations
    from stock_mates.research.report_source_first_financial import retain_scoped_observations
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    from tests.test_quarterly_fundamental import _metric
    engine = create_engine_for_path(tmp_path / 'derived.sqlite3')
    init_database(engine)
    try:
        with create_session_factory(engine)() as session:
            policy = resolve_sec_fundamental_policy()
            rows = [QuarterlyFundamentalRepository(session).save(_metric(**f), source_policy=policy) for f in facts]
            records = retain_scoped_observations(rows, issuer=ISSUER, cik=CIK, cutoff=CUTOFF)
            repository = QuarterlyKeyMetricRepository(session)
            for metric, updates in keys:
                for value in parsed(metric, **updates):
                    repository.save(value, source_policy=policy)
            session.commit()
            key_rows = repository.list_for_symbol(ISSUER)
            key_records = retain_key_metric_observations(key_rows, sources=statement_sources(keys) if sources is None else sources, issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target,
                                                         financial_records=records)
            return records, key_records
    finally:
        engine.dispose()


def derived(tmp_path, facts=None, keys=KEYS, *, sic='3571', per_share=None, quarter_omitted=False, target=Q3,
            sources=None):
    from stock_mates.research.report_derived_metrics import select_derived_metrics
    from stock_mates.research.report_financial_comparatives import select_financial_comparatives
    from stock_mates.research.report_key_metrics import select_key_metrics
    from stock_mates.research.report_planner_led_writer import target_financials
    from stock_mates.research.report_source_first_financial import TOTAL_REVENUE_POLICY
    records, key_records = records_for(tmp_path, quarter_facts() if facts is None else facts, keys, target, sources)
    financial = target_financials(records, issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target,
                                  revenue_policy=TOTAL_REVENUE_POLICY)
    financial['key_metrics'] = select_key_metrics(key_records, issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=target,
                                                  financial_records=records, industry_sic=sic)
    financial['comparatives'] = select_financial_comparatives(records, issuer=ISSUER, cik=CIK, cutoff=CUTOFF,
        selected=financial['selected'], policy='report-financial-comparatives.v1')
    return select_derived_metrics(financial, financial_records=records, key_metric_records=key_records,
                                  segment_observations={'per_share': per_share or {}}, issuer=ISSUER, cik=CIK,
                                  cutoff=CUTOFF, industry_sic=sic, quarter_omitted=quarter_omitted)


def values(block):
    return {(e['metric'], e['basis']): e['value'] for e in block['evidence']}


def test_q3_filing_gives_every_quarter_and_year_to_date_figure(tmp_path):
    block = derived(tmp_path)
    assert values(block) == {
        ('net_margin', 'quarter'): '20.0', ('revenues_yoy', 'quarter'): '25.00',
        ('net_income_yoy', 'quarter'): '33.33', ('gross_profit_margin', 'year_to_date'): '44.4',
        ('operating_income_margin', 'year_to_date'): '16.7', ('net_margin', 'year_to_date'): '20.0',
        ('free_cash_flow', 'year_to_date'): '500', ('revenues_ytd_yoy', 'year_to_date'): '12.50',
        ('net_income_ytd_yoy', 'year_to_date'): '12.50'}
    assert block['trimmed'] == 0
    # Each line cites only itself and states its inputs and both periods.
    # #1458 item 4: a change line reads from the prior-year value to the current one, each with its own period.
    yoy = next(line for line in block['lines'] if line.startswith('Calculated year-over-year change in revenue ('))
    assert yoy == ('Calculated year-over-year change in revenue (FY2026 Q3 filing): 25.00%, from 800 USD in the three '
                   'months ended September 30, 2025 to 1000 USD in the three months ended September 30, 2026. '
                   f"[{block['evidence'][1]['citation_id']}]")
    fcf = next(line for line in block['lines'] if 'free cash flow' in line)
    assert 'the nine months ended September 30, 2026' in fcf and '600 USD less 100 USD' in fcf
    # The only gap is the missing per-share part.
    assert block['limitations'] == ['Derived figures not calculated for the quarter ended September 30, 2026: '
                                    'diluted share change (per-share figures are unavailable).']


def test_every_calculation_binds_sealed_inputs(tmp_path):
    from stock_mates.research.canonical import canonical_json_digest_v1
    from stock_mates.research.report_derived_metrics import CALCULATION_VERSION
    for item in derived(tmp_path)['evidence']:
        assert item['inputs'] and all('observation_id' in i and 'observation_digest' in i for i in item['inputs'])
        body = {k: item[k] for k in ('calculation_version', 'metric', 'basis', 'result', 'unit', 'period_start',
                                     'period_end', 'accession', 'inputs')}
        assert item['citation_id'] == item['calculation_id'] == canonical_json_digest_v1(CALCULATION_VERSION, body)


def test_q2_states_the_missing_six_month_figures(tmp_path):
    facts = [dict(f, fiscal_period='Q2', start_date=f['start_date'].replace(month=4),
                  end_date=f['end_date'].replace(month=6, day=30)) for f in quarter_facts(ytd=None)]
    target = {'period_start': '2026-04-01', 'period_end': '2026-06-30'}
    keys = (key('operating_cash_flow', 600, end='2026-06-30', fp='Q2'),
            key('capital_expenditures', 100, end='2026-06-30', fp='Q2'))
    block = derived(tmp_path, facts, keys, target=target)
    assert {m for m, _ in values(block)} == {'net_margin', 'revenues_yoy', 'net_income_yoy'}
    assert 'year-to-date margins and free cash flow (no six-month revenue is retained)' in block['limitations'][0]


def test_q1_year_to_date_is_the_quarter_and_net_margin_is_not_repeated(tmp_path):
    facts = [dict(f, fiscal_period='Q1', start_date=f['start_date'].replace(month=1),
                  end_date=f['end_date'].replace(month=3, day=31)) for f in quarter_facts(ytd=None)]
    target = {'period_start': '2026-01-01', 'period_end': '2026-03-31'}
    keys = (key('operating_income', 150, end='2026-03-31', fp='Q1'),
            key('operating_cash_flow', 600, end='2026-03-31', fp='Q1'),
            key('capital_expenditures', 100, end='2026-03-31', fp='Q1'))
    block = derived(tmp_path, facts, keys, target=target)
    assert values(block) == {('net_margin', 'quarter'): '20.0', ('revenues_yoy', 'quarter'): '25.00',
                             ('net_income_yoy', 'quarter'): '33.33',
                             ('operating_income_margin', 'year_to_date'): '15.0',
                             ('free_cash_flow', 'year_to_date'): '500'}
    assert 'gross margin (gross profit is unavailable)' in block['limitations'][0]


def test_restated_prior_year_uses_the_latest_filings_own_column(tmp_path):
    # The prior-year 10-Q reported 700; the current filing presents the period as 800 (restated): 800 is used.
    facts = [*quarter_facts(), fact(value='700', start=date(2025, 7, 1), end=date(2025, 9, 30), year=2025,
                                    accession=PRIOR_FILING, filed=date(2025, 10, 30))]
    block = derived(tmp_path, facts)
    assert values(block)[('revenues_yoy', 'quarter')] == '25.00'


def test_no_same_filing_prior_column_is_a_gap_not_another_filing(tmp_path):
    facts = [f for f in quarter_facts() if not (f['metric'] == 'revenues' and f['observation_kind'] == 'direct_quarter'
                                                and f['end_date'].year == 2025)]
    facts.append(fact(value='700', start=date(2025, 7, 1), end=date(2025, 9, 30), year=2025, accession=PRIOR_FILING,
                      filed=date(2025, 10, 30)))
    block = derived(tmp_path, facts)
    assert ('revenues_yoy', 'quarter') not in values(block)
    assert 'revenue year-over-year change (no same-filing prior-year figure)' in block['limitations'][0]


def test_losses_give_negative_margins_and_no_growth_from_a_loss(tmp_path):
    facts = quarter_facts(income=('-50', '-20'), ytd=(('2700', '2400'), ('-90', '30')))
    keys = (key('operating_income', -270), *KEYS[1:])
    block = derived(tmp_path, facts, keys)
    got = values(block)
    assert got[('net_margin', 'quarter')] == '-5.0' and got[('operating_income_margin', 'year_to_date')] == '-10.0'
    assert ('net_income_yoy', 'quarter') not in got and ('net_income_ytd_yoy', 'year_to_date') not in got
    assert 'net income year-over-year change (a value is not positive)' in block['limitations'][0]


def test_banks_and_insurers_get_no_operating_margins_or_free_cash_flow(tmp_path):
    block = derived(tmp_path, sic='6021')
    got = values(block)
    assert not {m for m, _ in got} & {'gross_profit_margin', 'operating_income_margin', 'free_cash_flow'}
    assert got[('net_margin', 'quarter')] == '20.0'
    assert block['limitations'][0] == ('Gross, operating and segment margins and free cash flow are not calculated '
                                       'for banks, brokers or insurers.')


def test_fiscal_year_without_retained_key_metrics_gives_net_margin_and_no_key_metric_gaps():
    from types import SimpleNamespace
    from stock_mates.research.report_derived_metrics import _annual_part
    revenue = SimpleNamespace(observation_id='r', observation_digest='dr', observation_json='{"value": "4000"}',
                              accession_number=FILING, tag='Revenues', period_start=date(2025, 1, 1),
                              period_end=date(2025, 12, 31), metric='revenues')
    income = SimpleNamespace(**{**vars(revenue), 'observation_id': 'n', 'observation_digest': 'dn',
                                'observation_json': '{"value": "500"}', 'metric': 'net_income', 'tag': 'NetIncomeLoss'})
    label, block = _annual_part({'annual': {'selected': {'revenues': {'current': 'r'}, 'net_income': {'current': 'n'}}}},
                                {'r': revenue, 'n': income}, (), None, False, {})
    assert label == 'the fiscal year ended December 31, 2025'
    assert [e['value'] for e in block.evidence] == ['12.5']
    assert block.gaps == ['diluted share change (per-share figures are unavailable)']


def test_unknown_industry_still_calculates(tmp_path):
    assert ('free_cash_flow', 'year_to_date') in values(derived(tmp_path, sic=None))


def test_inputs_from_another_filing_are_never_combined(tmp_path):
    keys = (key('gross_profit', 1200, tag='GrossProfit', accn='0000999001-26-000099'), *KEYS[2:])
    block = derived(tmp_path, keys=keys)
    assert ('gross_profit_margin', 'year_to_date') not in values(block)
    assert 'gross margin (gross profit is unavailable)' in block['limitations'][0]


def test_negative_capital_expenditure_is_a_gap(tmp_path):
    keys = (*KEYS[:3], key('capital_expenditures', -100))
    block = derived(tmp_path, keys=keys)
    assert ('free_cash_flow', 'year_to_date') not in values(block)
    assert 'free cash flow (capital expenditure is negative)' in block['limitations'][0]


def test_zero_revenue_gives_no_margin(tmp_path):
    block = derived(tmp_path, quarter_facts(revenue=('0', '800')))
    assert ('net_margin', 'quarter') not in values(block)


def test_omitted_quarter_shows_no_quarter_figures(tmp_path):
    assert derived(tmp_path, quarter_omitted=True)['lines'] == []


def per_share(value, prior, *, concept='WeightedAverageNumberOfDilutedSharesOutstanding'):
    def record(n, v, start, end):
        return dict(record_id=f'{n:064x}', concept=concept, measure='share_count', value=v, period_start=start,
                    period_end=end, accession=FILING)
    return {'quarter': {'status': 'retained', 'records': [record(1, value, '2026-07-01', '2026-09-30'),
                                                          record(2, prior, '2025-07-01', '2025-09-30')]}}


def test_diluted_share_change_uses_the_same_filings_prior_column(tmp_path):
    block = derived(tmp_path, per_share=per_share('990', '1000'))
    item = next(e for e in block['evidence'] if e['metric'] == 'diluted_share_change')
    assert item['value'] == '-1.00' and [i['record_id'] for i in item['inputs']] == [f'{1:064x}', f'{2:064x}']
    # A fall still names the prior-year value first: the order never depends on the sign (#1458 item 4).
    assert ('-1.00%, from 1000 shares in the three months ended September 30, 2025 to 990 shares in the three months '
            'ended September 30, 2026.') in block['lines'][block['evidence'].index(item)]


def test_a_diluted_figure_presented_twice_with_one_value_is_one_operand(tmp_path):
    shares = per_share('990', '1000')
    twice = dict(shares['quarter']['records'][0], record_id=f'{3:064x}')
    shares['quarter']['records'].append(twice)
    item = next(e for e in derived(tmp_path, per_share=shares)['evidence'] if e['metric'] == 'diluted_share_change')
    assert item['value'] == '-1.00' and item['inputs'][0]['record_id'] == f'{1:064x}'


def test_basic_shares_are_not_diluted_shares(tmp_path):
    block = derived(tmp_path, per_share=per_share('990', '1000', concept='WeightedAverageNumberOfSharesOutstandingBasic'))
    assert 'diluted share change (diluted shares are unavailable)' in block['limitations'][0]


def test_the_block_stays_within_its_byte_cap_and_trims_least_important_first():
    from stock_mates.research.report_derived_metrics import MAX_DERIVED_BYTES, _capped, _sent_rows
    lines = [f'Calculated figure {n} ' + 'x' * 300 + f' [{n:064x}]' for n in range(20)]
    groups = ['quarter'] * 5 + ['year_to_date'] * 5 + ['fiscal_year'] * 5 + ['segment'] * 5
    result = _capped(dict(lines=list(lines), evidence=[{'group': g, 'n': n} for n, g in enumerate(groups)],
                          limitations=[], trimmed=0))
    assert _sent_rows(result['lines']) <= MAX_DERIVED_BYTES
    assert [e['group'] for e in result['evidence']][:5] == ['quarter'] * 5
    assert all(e['group'] != 'segment' for e in result['evidence'])
    assert result['limitations'] == [f"{result['trimmed']} derived figure line(s) are not shown: derived figures "
                                     'are kept within 4,096 bytes.']


def test_segment_margin_per_member_from_shown_segment_lines():
    from stock_mates.research.report_derived_metrics import _segment_part

    def item(member, measure, value, n):
        return dict(metric=f'segment:{measure}:{member}', measure=measure, member=member, member_label='Devices',
                    value=value, period_start='2026-07-01', period_end='2026-09-30', accession=FILING,
                    record_id=f'{n:064x}', role='current')
    label, block = _segment_part({'evidence': [item('a:DevicesMember', 'revenue', '400', 1),
                                               item('a:DevicesMember', 'operating_income', '100', 2)]}, 'quarter')
    assert [e['value'] for e in block.evidence] == ['25.0'] and block.evidence[0]['member'] == 'a:DevicesMember'
    assert 'Calculated segment operating margin, Devices for the three months ended September 30, 2026' in block.lines[0]


def test_policy_is_single_version():
    from stock_mates.research import report_derived_metrics as derived_module
    assert derived_module.POLICIES == {'report-derived-metrics.v2'}
    with pytest.raises(ValueError, match='financial_derived_policy_invalid'):
        derived_module._check('report-derived-metrics.v0')


@pytest.mark.parametrize('value,unit,expected', [
    *COMPACT_MONEY_CASES, ('1200000000', 'shares', '1.20B shares')])
def test_cli_scaled_amounts_match_the_web(value, unit, expected):
    # The same cases as web/src/shared/format/compactNumber.test.ts.
    from stock_mates.workbench.cli.render import compact_value
    assert compact_value(value, unit) == expected


def test_cli_figure_text_scales_raw_amounts_only():
    from stock_mates.workbench.cli.render import compact_figure_text
    digest = '1234567' + 'a' * 57
    net, gross, less = FREE_CASH_FLOW_RAW
    line = (f'Calculated free cash flow for the nine months ended September 30, 2026: {net} USD, from '
            f'{gross} USD less {less} USD; 999 USD; 21700000000 shares; 12.5%. [{digest}]')
    net, gross, less = FREE_CASH_FLOW_COMPACT
    assert compact_figure_text(line) == (
        f'Calculated free cash flow for the nine months ended September 30, 2026: {net}, from {gross} less {less}; '
        f'999 USD; 21.7B shares; 12.5%. [{digest}]')


def test_every_printed_figure_in_a_rendered_report_uses_scaled_units(tmp_path):
    import re
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    from stock_mates.workbench.cli.render import compact_figure_text, load_report, render_markdown
    from tests.test_report_adaptive_sections import run_adaptive
    receipt, _, directory = run_adaptive(tmp_path)
    view, answer, _ = load_report(PlannerReceiptReader(directory), receipt.record['saved_report']['conversation_id'])
    for output in view.outputs:  # the large amounts a real report line carries
        object.__setattr__(output, 'display_text', output.display_text.replace(' 999 USD', f' {RENDERED_RAW_AMOUNT} USD'))
    body = render_markdown(view, answer).split('## Sources')[0]
    assert RENDERED_COMPACT_AMOUNT in body and not re.search(r'\d{7,}(?:\.\d+)? (?:USD|shares)\b', body)
    assert compact_figure_text(body) == body


def _held(tmp_path, sources):
    """Key metrics and derived figures of the default Q3 filing with the given operating-income sources (#1605)."""
    from stock_mates.research.report_key_metrics import select_key_metrics
    records, key_records = records_for(tmp_path, quarter_facts(), KEYS, Q3, sources)
    metrics = select_key_metrics(key_records, issuer=ISSUER, cik=CIK, cutoff=CUTOFF, target=Q3,
                                 financial_records=records, industry_sic='3571')
    return metrics, derived(tmp_path / 'derived', sources=sources)


def test_a_conflicting_operating_income_is_a_stated_note_and_never_an_operand(tmp_path):
    """The original finding's shape for a non-finance issuer: the tagged value is labelled as another measure."""
    metrics, block = _held(tmp_path, statement_sources(KEYS, label='Total consolidated adjusted earnings'))
    assert metrics['selected']['operating_income'] is None
    assert not any('operating income' in line for line in metrics['lines'])
    assert not any(e['metric'] == 'operating_income' for e in metrics['evidence'])
    assert ("Operating income is not shown for fiscal year-to-date ending 2026-09-30: the value tagged as operating "
            "income (loss) is labelled 'Total consolidated adjusted earnings' in the filing.") in metrics['limitations']
    assert ('operating_income_margin', 'year_to_date') not in values(block)
    assert ('gross_profit_margin', 'year_to_date') in values(block)  # other operands are unaffected
    gaps = ' '.join(block['limitations'])
    assert ("year-to-date operating margin (the value tagged as operating income is labelled 'Total consolidated "
            "adjusted earnings' in the filing)") in gaps
    assert 'operating income is unavailable' not in gaps


def test_an_unverified_operating_income_is_shown_marked_and_never_an_operand(tmp_path):
    metrics, block = _held(tmp_path, ())  # the filing is not among the report's sources
    [item] = [e for e in metrics['evidence'] if e['metric'] == 'operating_income']
    assert item['presentation'] == {'state': 'unverified', 'reason': 'document_not_in_sources'}
    assert any(line.startswith('Reported operating income (loss),') for line in metrics['lines'])
    assert not any('operating income' in v.lower() for v in metrics['limitations'])  # never stated as absent
    assert ('operating_income_margin', 'year_to_date') not in values(block)
    gaps = ' '.join(block['limitations'])
    assert "year-to-date operating margin (operating income not checked against the filing's presentation)" in gaps
    assert 'operating income is unavailable' not in gaps


def test_a_verified_operating_income_is_an_operand_and_its_evidence_says_so(tmp_path):
    metrics, block = _held(tmp_path, None)
    [item] = [e for e in metrics['evidence'] if e['metric'] == 'operating_income']
    assert item['presentation'] == {'state': 'verified', 'reason': None}
    assert values(block)[('operating_income_margin', 'year_to_date')] == '16.7'
