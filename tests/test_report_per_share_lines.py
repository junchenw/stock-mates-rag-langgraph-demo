"""Per-share lines from the filing's own inline XBRL, selected by presentation (#1267, segment lines v3)."""
from types import SimpleNamespace

import pytest

from stock_mates.research import report_segment_lines as segments
from stock_mates.research.canonical import canonical_json_digest_v1
from tests.test_report_langgraph import _NS
from tests.test_report_source_first import _filing

CIK, CUTOFF = '0000999001', '2026-12-31T00:00:00.000000Z'
Q_ACC, K_ACC = '0000999001-26-000002', '0000999001-26-000001'
QUARTER, YTD, PRIOR_Q = ('2026-04-01', '2026-06-30'), ('2026-01-01', '2026-06-30'), ('2025-04-01', '2025-06-30')
FY = ('2025-01-01', '2025-12-31')
PERIODS = {'q': QUARTER, 'ytd': YTD, 'prior': PRIOR_Q, 'fy': FY}
UNITS = ('<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
         '<xbrli:unit id="usdps"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure>'
         '</xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure>'
         '</xbrli:unitDenominator></xbrli:divide></xbrli:unit>'
         '<xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>')
# The face income statement rows (label, concept, unit, scale, text by period); EPS three ways and three share counts
# so the per-period caps (3 per-share, 2 share-count) leave one of each out.
STATEMENT = [
    ('Revenue', 'us-gaap:Revenues', 'usd', '6', '1,250'),
    ('Basic earnings per share', 'us-gaap:EarningsPerShareBasic', 'usdps', '0', '1.30'),
    ('Diluted earnings per share', 'us-gaap:EarningsPerShareDiluted', 'usdps', '0', '(1.25'),
    ('Dividends declared per share', 'us-gaap:CommonStockDividendsPerShareDeclared', 'usdps', '0', '0.25'),
    ('Continuing operations, diluted', 'us-gaap:IncomeLossFromContinuingOperationsPerDilutedShare', 'usdps', '0',
     '1.20'),
    ('Weighted-average shares, basic', 'us-gaap:WeightedAverageNumberOfSharesOutstandingBasic', 'shares', '6', '960'),
    ('Weighted-average shares, diluted', 'us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding', 'shares', '6',
     '970'),
    ('Shares used, other', 'us-gaap:WeightedAverageNumberOfShareOutstandingBasicAndDiluted', 'shares', '6', '965'),
]


def _context(cid, period, dims=''):
    segment = f'<xbrli:segment>{dims}</xbrli:segment>' if dims else ''
    return (f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">{CIK}'
            f'</xbrli:identifier>{segment}</xbrli:entity><xbrli:period><xbrli:startDate>{period[0]}</xbrli:startDate>'
            f'<xbrli:endDate>{period[1]}</xbrli:endDate></xbrli:period></xbrli:context>')


def _fact(concept, context, unit, scale, text):
    sign = ' sign="-"' if text.startswith('(') else ''
    fact = (f'<ix:nonFraction name="{concept}" contextRef="{context}" unitRef="{unit}" decimals="2" scale="{scale}"'
            f'{sign} format="ixt:num-dot-decimal">{text.strip("(")}</ix:nonFraction>')
    return f'({fact})' if sign else fact


def statement_xbrl(columns=('q', 'ytd', 'prior'), rows=STATEMENT, extra='', hidden=''):
    """A real-shaped 10-Q: hidden ix:header, a colspan caption row, '$' cells, num-dot-decimal facts."""
    contexts = ''.join(_context(c, PERIODS[c]) for c in ('q', 'ytd', 'prior', 'fy'))
    contexts += _context('q-class', QUARTER, '<xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">'
                         'us-gaap:CommonClassBMember</xbrldi:explicitMember>')
    head = '<tr><td></td>' + ''.join(f'<td colspan="2">Period {c}</td>' for c in columns) + '</tr>'
    body = ''.join(f'<tr><td>{label}</td>' + ''.join(f'<td>$</td><td>{_fact(concept, c, unit, scale, text)}</td>'
                                                       for c in columns) + '</tr>'
                   for label, concept, unit, scale, text in rows)
    return (f'<div {_NS}><div style="display:none"><ix:header><ix:hidden>{hidden}</ix:hidden><ix:resources>'
            f'{contexts}{UNITS}</ix:resources></ix:header></div>'
            f'<h3>Condensed Consolidated Statements of Operations</h3><table>{head}{body}</table>{extra}</div>')


FINANCIAL = dict(target=dict(period_start=QUARTER[0], period_end=QUARTER[1]),
                 evidence=[dict(metric='revenues', accession=Q_ACC)],
                 annual=dict(selected={'revenues': {'current': 'a1'}},
                             evidence=[dict(observation_id='a1', metric='revenues', accession=K_ACC,
                                            period_start=FY[0], period_end=FY[1])]))


def _source(form, accession, day, html):
    filing = _filing(form, accession, day, html)
    return SimpleNamespace(metadata=filing.metadata, snapshot=filing.snapshot, document=filing.document)


def _run(quarter_html, annual_html=None, financial=FINANCIAL):
    sources = [_source('10-Q', Q_ACC, 2, quarter_html)]
    if annual_html is not None:
        sources.append(_source('10-K', K_ACC, 1, annual_html))
    kept = segments.retain_segment_observations(sources, financial=financial, cik=CIK, cutoff=CUTOFF,
                                                policy=segments.POLICY)
    return sources, kept, segments.select_segment_lines(kept, financial=financial, cutoff=CUTOFF,
                                                        policy=segments.POLICY)


def test_three_periods_capped_lines_and_one_limitation():
    """The quarter, its year-to-date and the older 10-K's fiscal year each show 3 per-share and 2 share-count lines."""
    _, kept, selected = _run(statement_xbrl(), statement_xbrl(columns=('fy',)))
    block = selected['quarter']
    per_share = [e for e in block['evidence'] if e['axis'] == 'none']
    assert len(per_share) == 15 and len(block['lines']) == len(block['evidence'])
    assert [e['basis'] for e in per_share] == ['quarter'] * 5 + ['year_to_date'] * 5 + ['fiscal_year'] * 5
    assert [e['concept'] for e in per_share[:5]] == [
        'EarningsPerShareBasic', 'EarningsPerShareDiluted', 'CommonStockDividendsPerShareDeclared',
        'WeightedAverageNumberOfSharesOutstandingBasic', 'WeightedAverageNumberOfDilutedSharesOutstanding']
    lines = '\n'.join(block['lines'])
    assert ('Reported earnings per share diluted (EarningsPerShareDiluted), for the three months ended June 30, 2026: '
            '-1.25 USD per share.') in lines
    assert 'for the six months ended June 30, 2026 (fiscal year-to-date): 1.30 USD per share.' in lines
    assert 'for the fiscal year ended December 31, 2025 (annual report): 970000000 shares.' in lines
    assert 'PRIOR' not in lines and 'April 1, 2025' not in lines  # no prior-year comparatives
    capped = [v for v in block['limitations'] if 'per-share' in v]
    assert capped == ['6 more per-share or share-count figure(s) presented on the financial statements are not shown: '
                      'each period shows at most 3 per-share and 2 share-count lines.']
    assert kept['per_share']['quarter']['status'] == kept['per_share']['fiscal_year']['status'] == 'retained'


def test_a_second_year_to_date_period_is_counted_not_shown(monkeypatch):
    """#1402 (v5): the quarter shows at most one year-to-date period, so the quarter block keeps 15 lines in all; the
    longer one (sorted first) is kept and the other period's facts are counted in one limitation."""
    nine = ('2025-10-01', '2026-06-30')  # 272 days: a second year-to-date span ending with the quarter
    monkeypatch.setitem(PERIODS, 'ytd9', nine)
    html = statement_xbrl(columns=('q', 'ytd9', 'ytd'), hidden=_context('ytd9', nine))
    _, kept, selected = _run(html, statement_xbrl(columns=('fy',)))
    block = selected['quarter']
    per_share = [e for e in block['evidence'] if e['axis'] == 'none']
    assert len(per_share) == 15
    assert [e['basis'] for e in per_share] == ['quarter'] * 5 + ['year_to_date'] * 5 + ['fiscal_year'] * 5
    assert {(e['period_start'], e['period_end']) for e in per_share if e['basis'] == 'year_to_date'} == {nine}
    assert [v for v in block['limitations'] if 'year-to-date' in v] == [
        '7 more per-share or share-count figure(s) for another year-to-date period are not shown: the quarter '
        'shows at most one year-to-date period.']


def test_fiscal_year_block_shows_only_the_fiscal_year():
    """When the 10-K is newer than the quarter, the fiscal-year block carries only the fiscal-year lines."""
    newer = dict(FINANCIAL, annual=dict(selected={'revenues': {'current': 'a1'}}, evidence=[dict(
        observation_id='a1', metric='revenues', accession=K_ACC, period_start='2025-10-01', period_end='2026-09-30')]))
    contexts = {'fy': ('2025-10-01', '2026-09-30')}
    html = statement_xbrl(columns=('fy',)).replace(f'<xbrli:startDate>{FY[0]}', f'<xbrli:startDate>{contexts["fy"][0]}')
    html = html.replace(f'<xbrli:endDate>{FY[1]}', f'<xbrli:endDate>{contexts["fy"][1]}')
    _, _, selected = _run(statement_xbrl(), html, financial=newer)
    fiscal = [e for e in selected['fiscal_year']['evidence'] if e['axis'] == 'none']
    assert len(fiscal) == 5 and {e['basis'] for e in fiscal} == {'fiscal_year'}
    assert {e['basis'] for e in selected['quarter']['evidence'] if e['axis'] == 'none'} == {
        'quarter', 'year_to_date', 'fiscal_year'}


SPARSE = ('<h3>Management discussion</h3><table><tr><td>EPS</td><td>{fact}</td><td>9.99</td><td>8.88</td>'
          '<td>7.77</td><td>6.66</td></tr></table>')
# name -> (html, expected concepts for the quarter period)
EXCLUDED = {
    'dimensional fact': statement_xbrl(rows=[('Class B EPS', 'us-gaap:EarningsPerShareBasic', 'usdps', '0', '1.30')])
        .replace('contextRef="q"', 'contextRef="q-class"').replace('contextRef="ytd"', 'contextRef="q-class"')
        .replace('contextRef="prior"', 'contextRef="q-class"'),
    'extension concept': statement_xbrl(rows=[('Adjusted EPS', 'ex:AdjustedEarningsPerShare', 'usdps', '0', '1.40')]),
    'USD unit': statement_xbrl(rows=STATEMENT[:1]),
    'hidden fact': statement_xbrl(rows=[], hidden=_fact('us-gaap:EarningsPerShareBasic', 'q', 'usdps', '0', '1.30')),
    'sparse table': statement_xbrl(rows=[]).replace('</table>', '</table>' + SPARSE.format(
        fact=_fact('us-gaap:EarningsPerShareBasic', 'q', 'usdps', '0', '1.30')), 1),
    'other format': statement_xbrl(rows=STATEMENT[1:2]).replace('ixt:num-dot-decimal', 'ixt:num-comma-decimal'),
}


@pytest.mark.parametrize('name', EXCLUDED)
def test_facts_outside_the_presentation_rule_give_no_line(name):
    _, _, selected = _run(EXCLUDED[name])
    assert not [e for e in selected['quarter']['evidence'] if e['axis'] == 'none']


def test_only_the_first_presentation_counts():
    """A note table repeating the statement's EPS adds nothing; its own first-presented facts would."""
    note = ('<h3>Note 9. Earnings per share</h3><table><tr><td>Diluted</td><td>'
            + _fact('us-gaap:EarningsPerShareDiluted', 'q', 'usdps', '0', '1.25') + '</td></tr></table>')
    _, _, selected = _run(statement_xbrl(columns=('q',), rows=STATEMENT[2:3], extra=note))
    (evidence,) = [e for e in selected['quarter']['evidence'] if e['axis'] == 'none']
    assert evidence['value'] == '-1.25'  # the statement's (first) fact, not the note's


def test_a_later_dense_note_table_adds_no_per_share_line():
    """Only the first table presenting a period's per-share facts counts: a dense share-based compensation note
    with its own per-share price adds nothing."""
    note = ('<h3>Note 11. Share-based compensation</h3><table><tr><td>Weighted-average exercise price</td><td>'
            + _fact('us-gaap:ShareBasedCompensationArrangementsByShareBasedPaymentAwardOptionsExercisesInPeriod'
                    'WeightedAverageExercisePrice', 'q', 'usdps', '0', '41.10') + '</td></tr></table>')
    _, _, selected = _run(statement_xbrl(columns=('q',), rows=STATEMENT[1:3], extra=note))
    assert [e['concept'] for e in selected['quarter']['evidence'] if e['axis'] == 'none'] == [
        'EarningsPerShareBasic', 'EarningsPerShareDiluted']
    _, _, alone = _run(statement_xbrl(columns=('q',), rows=[], extra=note))
    assert len([e for e in alone['quarter']['evidence'] if e['axis'] == 'none']) == 1  # the first table, when alone


def test_no_annual_lines_means_no_fiscal_year_lines():
    financial = dict(FINANCIAL, annual=dict(selected={}, evidence=[]))
    _, kept, selected = _run(statement_xbrl(), financial=financial)
    assert kept['per_share']['fiscal_year'] == {'status': 'source_unavailable', 'records': []}
    assert {e['basis'] for e in selected['quarter']['evidence'] if e['axis'] == 'none'} == {'quarter', 'year_to_date'}


def test_record_cap_gives_one_unavailable_line(monkeypatch):
    monkeypatch.setattr(segments, 'MAX_PER_SHARE_RECORDS', 3)
    _, kept, selected = _run(statement_xbrl())
    assert kept['per_share']['quarter']['status'] == 'over_limit'
    assert 'Verified per-share lines are unavailable for the latest quarter: the filing exceeds the per-share record ' \
           'limit.' in selected['quarter']['limitations']


def _reseal(record, **fields):
    body = {k: v for k, v in {**record, **fields}.items() if k != 'record_id'}
    return {'record_id': canonical_json_digest_v1('report-per-share-observation.v1', body), **body}


@pytest.mark.parametrize('change', ['value', 'period', 'measure', 'duplicate', 'cell'])
def test_replay_refuses_changed_per_share_records(change):
    sources, kept, _ = _run(statement_xbrl(), statement_xbrl(columns=('fy',)))
    records = kept['per_share']['quarter']['records']
    first = records[0]
    bad = {'value': lambda: [_reseal(first, value='9.99'), *records[1:]],
           'period': lambda: [_reseal(first, period_start=PRIOR_Q[0], period_end=PRIOR_Q[1]), *records[1:]],
           'measure': lambda: [_reseal(first, measure='share_count' if first['measure'] == 'per_share'
                                       else 'per_share'), *records[1:]],
           'duplicate': lambda: [*records, _reseal(first, fact_path=[*first['fact_path'], 0])],
           'cell': lambda: [_reseal(first, text='4.44', value='4.44'), *records[1:]]}[change]()
    bad = sorted(bad, key=lambda r: r['record_id'])
    changed = {**kept, 'per_share': {**kept['per_share'], 'quarter': {'status': 'retained', 'records': bad}}}
    with pytest.raises(ValueError, match='financial_segment_records_invalid'):
        segments.verify_segment_observations(changed, sources=sources, financial=FINANCIAL, cik=CIK,
                                             cutoff=CUTOFF, policy=segments.POLICY)
    segments.verify_segment_observations(kept, sources=sources, financial=FINANCIAL, cik=CIK, cutoff=CUTOFF,
                                         policy=segments.POLICY)


def test_unsafe_concept_names_give_no_label_and_bound_covers_the_part():
    assert segments.concept_label('EarningsPerShareDiluted') == 'earnings per share diluted'
    assert segments.concept_label('BuySharesNow') is None
    assert segments.segment_receipt_bound() >= 2 * segments.MAX_PER_SHARE_RECORDS * segments.MAX_RECORD_BYTES * 6
    assert segments.POLICIES == {'report-segment-lines.v6'}


def test_the_prior_year_diluted_share_column_is_retained_as_an_operand_and_never_printed():
    # v6 (#1395): only diluted weighted-average shares keep the same filing's prior-year column.
    _, kept, selected = _run(statement_xbrl(), statement_xbrl(columns=('fy',)))
    prior = [r for r in kept['per_share']['quarter']['records'] if (r['period_start'], r['period_end']) == PRIOR_Q]
    assert [(r['concept'], r['value']) for r in prior] == [('WeightedAverageNumberOfDilutedSharesOutstanding',
                                                           '970000000')]
    block = selected['quarter']
    assert prior[0]['record_id'] not in {e['record_id'] for e in block['evidence']}
    assert 'April 1, 2025' not in '\n'.join(block['lines'])
    segments.verify_segment_observations(kept, sources=_run(statement_xbrl(), statement_xbrl(columns=('fy',)))[0],
                                         financial=FINANCIAL, cik=CIK, cutoff=CUTOFF, policy=segments.POLICY)


def test_gross_profit_is_ingested_as_a_year_to_date_key_metric():
    from decimal import Decimal
    from tests.test_report_key_metrics import parsed
    values = parsed('gross_profit', tag='GrossProfit')
    assert [(v.metric, v.observation_kind, v.value) for v in values] == [('gross_profit', 'ytd', Decimal(456))]
