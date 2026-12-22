"""#1402 segment lines v5: a report's figure lines and research needs, as an answer request sends them, stay within
FIGURE_LINE_ALLOWANCE, trimmed at build in a fixed order with a visible limitation."""
import copy

import pytest

from stock_mates.research import report_segment_lines as segments
from stock_mates.research.report_pool_direct_writer import sent_bytes


@pytest.fixture(scope='module')
def receipt(tmp_path_factory):
    from tests.test_report_adaptive_sections import run_adaptive
    receipt, _, _ = run_adaptive(tmp_path_factory.mktemp('figure-cap'))
    return receipt


def _needs(plan):
    from stock_mates.research.report_evidence_view import research_needs
    return research_needs({'plan': plan})


def _total(financial, plan):
    lines = segments.figure_line_texts(financial)
    return sent_bytes(_needs(plan)) + sent_bytes([{'ID': f'F{n}', 'text': t} for n, t in enumerate(lines, 1)])


def _line(cid, size=40):
    return f"Reported figure {'x' * size}: 1 USD. [{cid}]"


def _financial():
    """Every figure-line block, each line with one citation; segment-block evidence marks per-share, geography and
    segment lines the way the line builders do."""
    def block(prefix, items):
        return {'lines': [_line(f'{prefix}{n}') for n, _ in enumerate(items)],
                'evidence': [{**e, 'citation_id': f'{prefix}{n}'} for n, e in enumerate(items)],
                'selected': {f'{prefix}{n}': e.get('record_id', f'id-{prefix}{n}') for n, e in enumerate(items)},
                'limitations': []}
    seg = [dict(metric='segment:revenue:a', measure='revenue', axis='seg', role='current', basis='quarter',
                record_id='s0'),
           dict(metric='segment:revenue:a', measure='revenue', axis='seg', role='prior', basis='quarter',
                record_id='s1'),
           dict(metric='geography:revenue:b', measure='revenue', axis='geo', role='current', basis='quarter',
                record_id='g0'),
           dict(metric='per_share:EPS', measure='per_share', axis='none', role='current', basis='quarter',
                record_id='p0'),
           dict(metric='per_share:EPS', measure='per_share', axis='none', role='current', basis='year_to_date',
                record_id='p1', accession='A1', period_start='2026-01-01', period_end='2026-06-30', value='9',
                concept='EarningsPerShareBasic'),
           dict(metric='per_share:EPS', measure='per_share', axis='none', role='current', basis='fiscal_year',
                record_id='p2')]
    top = block('q', [dict(metric='revenues', observation_id='o1'), dict(metric='net_income', observation_id='o2')])
    picked = block('k', [dict(figure_id='M1', record_id='k0'), dict(figure_id='M2', record_id='k1')])
    # M9's fact is printed by key metric m0, M8's by year-to-date per-share line p1 (select_picked_lines' rule).
    picked['printed'] = ['M1', 'M2', 'M9', 'M8']
    segments_block = block('s', seg)
    # Segment and geography selections map a key to {'current', 'prior'} record IDs, as _select_block writes them.
    segments_block['selected'] = {'segment:revenue:a': {'current': 's0', 'prior': 's1'},
                                  'geography:revenue:b': {'current': 'g0', 'prior': None},
                                  **{f'per_share:{n}': i for n, i in (('ytd', 'p1'), ('fy', 'p2'), ('q', 'p0'))}}
    return {**{k: top[k] for k in ('lines', 'evidence', 'selected')}, 'limitations': [],
            'key_metrics': block('m', [dict(metric='a', observation_id='m0', accession='A1', period_start='2026-04-01',
                                            period_end='2026-06-30', value='7'),
                                       dict(metric='b', observation_id='m1')]),
            'comparatives': block('c', [dict(observation_id='c0')]),
            'segments': {**segments_block, 'basis': 'quarter'},
            'picked': picked,
            'annual': {**block('a', [dict(observation_id='a0')]), 'comparisons': block('y', [dict(comparison_id='y0')])}}


PICKED = {'status': 'retained', 'records': [
    dict(figure_id='M9', accession='A1', period_start='2026-04-01', period_end='2026-06-30', members=[], value='7',
         concept='us-gaap:OperatingIncomeLoss'),
    dict(figure_id='M8', accession='A1', period_start='2026-01-01', period_end='2026-06-30', members=[], value='9',
         concept='us-gaap:EarningsPerShareBasic')]}


def _cap(financial, plan):
    return segments.cap_figure_lines(financial, plan=plan, picked=PICKED, policy=segments.POLICY)


def _plan(objective):
    return {'topics': [{'id': 'T1', 'objective': objective}], 'text_picks': [], 'metric_picks': []}


def test_figure_line_texts_are_the_report_views_figure_lines(receipt):
    from stock_mates.research.report_evidence_view import evidence_view
    view = evidence_view(receipt)
    assert view['figure_lines']
    assert segments.figure_line_texts(receipt.record['report']['financials']) == [f['text'] for f in view['figure_lines']]


def test_a_report_within_the_allowance_is_unchanged(receipt):
    financial, plan = receipt.record['report']['financials'], receipt.record['plan']
    assert _total(financial, plan) <= segments.FIGURE_LINE_ALLOWANCE
    assert _cap(financial, plan) == financial


def test_over_the_allowance_lines_go_in_the_fixed_order_with_one_limitation():
    financial = _financial()
    lines = segments.figure_line_texts(financial)
    size = sent_bytes([{'ID': f'F{n}', 'text': t} for n, t in enumerate(lines, 1)])
    # Needs that leave room for all but five lines.
    room = size - 5 * sent_bytes({'ID': 'F10', 'text': lines[0]})
    objective = 'n' * (segments.FIGURE_LINE_ALLOWANCE - room - sent_bytes(_needs(_plan(''))))
    plan = _plan(objective)
    capped = _cap(financial, plan)
    assert _total(capped, plan) <= segments.FIGURE_LINE_ALLOWANCE
    order = ('p1', 'p2', 'p0', 'g0', 's1', 's0', 'm1', 'm0', 'k1', 'k0', 'c0', 'y0', 'a0', 'q1', 'q0')
    cut = segments.figure_line_texts(capped)
    gone = [cid for cid in order if not any(f'[{cid}]' in t for t in cut)]
    n = len(gone)
    # Per-share first (year-to-date, fiscal year, quarter), then geography, then segments prior before current.
    assert 3 <= n <= 6 and gone == list(order[:n])
    assert len(cut) == len(lines) - n and set(cut) <= set(lines)
    block = capped['segments']
    assert len(block['lines']) == len(block['evidence']) == 6 - n
    kept_ids = {e['record_id'] for e in block['evidence']}
    flat = {v for value in block['selected'].values()
            for v in (value.values() if isinstance(value, dict) else [value]) if isinstance(v, str)}
    assert flat == kept_ids
    assert block['limitations'] == [segments.cap_limitation(n)]
    assert segments.cap_limitation(5) == (
        '5 verified figure line(s) are not shown: a report keeps its figure lines and research needs within '
        '24,576 bytes so every question about it fits the answering model.')
    # Untrimmed blocks keep everything; a trim keeps only the picks whose own line is still shown as printed.
    assert capped['key_metrics'] == financial['key_metrics'] and capped['annual'] == financial['annual']
    # M8 lost its printing line (p1); M9's (key metric m0) is still shown, so it stays printed.
    assert capped['picked']['printed'] == ['M1', 'M2', 'M9'] and capped['picked']['lines'] == financial['picked']['lines']
    assert financial == _financial()  # the input is not changed


def test_trimming_reaches_the_headline_lines_last():
    financial = _financial()
    plan = _plan('n' * segments.FIGURE_LINE_ALLOWANCE)
    capped = _cap(financial, plan)
    assert segments.figure_line_texts(capped) == []
    assert capped['segments']['limitations'] == [segments.cap_limitation(15)]
    assert capped['picked']['printed'] == []
    # Headline selections stay; their obligations read as unavailable beside the cap limitation.
    assert capped['selected'] == financial['selected']


def test_needs_at_the_research_context_limit_fit_the_allowance_with_no_figure_line(receipt):
    """The build guarantee: any plan whose research context fits RESEARCH_CONTEXT_BYTES sends needs that, with an
    empty figure-line list, fit the allowance, so trimming always reaches it."""
    from stock_mates.research import report_planner
    record = receipt.record
    plan, package = record['plan'], record['package']
    printed = record['report']['financials'].get('picked', {}).get('printed', [])
    rebuilt = report_planner.research_context(plan, plan['view'], package, None, printed,
                                                need_ids=report_planner.retrieved_need_ids(plan['retrieval']))
    assert rebuilt['needs'] == record['research_context']['needs']

    def padded(n, filler):
        plan2 = copy.deepcopy(plan)
        for item in (*plan2['topics'], *plan2['text_picks'], *plan2['metric_picks']):
            item['objective'] = filler * n
        return plan2

    def fits(n, filler):
        try:
            report_planner.research_context(padded(n, filler), plan['view'], package, None, printed,
                                            need_ids=report_planner.retrieved_need_ids(plan['retrieval']))
            return True
        except ValueError:
            return False
    for filler in ('"', '\\', 'x', 'é'):
        n = 1
        while fits(n * 2, filler):
            n *= 2
        lo, hi = n, n * 2
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if fits(mid, filler) else (lo, mid)
        assert sent_bytes(_needs(padded(lo, filler))) + sent_bytes([]) <= segments.FIGURE_LINE_ALLOWANCE
    assert segments.FIGURE_LINE_ALLOWANCE == 2 * report_planner.RESEARCH_CONTEXT_BYTES


def test_the_cap_needs_the_current_policy():
    with pytest.raises(ValueError, match='financial_segment_policy_invalid'):
        segments.cap_figure_lines(_financial(), plan=_plan('x'), picked=PICKED, policy='report-segment-lines.v4')


def test_a_trimmed_report_replays_opens_and_shows_the_limitation(tmp_path, monkeypatch):
    """End to end, with the allowance lowered so the fixture report must trim: the runtime trims, the receipt's full
    replay applies the same cap (removing either call fails this test), the report view opens with the shorter figure
    lines and the report's limitations count them."""
    from pathlib import Path
    from stock_mates.research.report_evidence_view import evidence_view
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt
    from tests.test_report_adaptive_sections import run_adaptive
    full, _, _ = run_adaptive(tmp_path / 'full')
    record = full.record
    lines = segments.figure_line_texts(record['report']['financials'])
    assert len(lines) >= 2
    keep = sent_bytes(_needs(record['plan'])) + sent_bytes(
        [{'ID': f'F{n}', 'text': t} for n, t in enumerate(lines[:-1], 1)])
    monkeypatch.setattr(segments, 'FIGURE_LINE_ALLOWANCE', keep)
    trimmed, _, directory = run_adaptive(tmp_path / 'trimmed')
    report = trimmed.record['report']
    cut = segments.figure_line_texts(report['financials'])
    assert 1 <= len(lines) - len(cut) and set(cut) <= set(lines)
    assert segments.cap_limitation(len(lines) - len(cut)) in report['limitations']
    path, = [p for p in Path(directory).rglob('*.json') if p.read_bytes().startswith(b'{"receipt_digest"')]
    replayed = load_planner_receipt(path)
    assert replayed.record['report'] == report
    assert [f['text'] for f in evidence_view(replayed)['figure_lines']] == cut


def test_derived_lines_go_after_picked_lines_and_before_comparatives_segment_margins_first():
    # #1395 (segment lines v6): the derived block sits inside the allowance at the budget agreed on #1412.
    financial = _financial()
    groups = [('dq', 'quarter'), ('dy', 'year_to_date'), ('df', 'fiscal_year'), ('ds', 'segment')]
    financial['derived'] = {'lines': [_line(c) for c, _ in groups], 'limitations': [], 'evidence': [
        {'citation_id': c, 'calculation_id': c, 'calculation_version': 'report-derived-calculation.v1',
         'group': g, 'inputs': []} for c, g in groups]}
    lines = segments.figure_line_texts(financial)
    assert [t.split('[')[1][:2] for t in lines][2:8] == ['m0', 'm1', 'dq', 'dy', 'df', 'ds']  # listed after key metrics
    one = sent_bytes({'ID': 'F10', 'text': lines[0]})
    size = sent_bytes([{'ID': f'F{n}', 'text': t} for n, t in enumerate(lines, 1)])
    order = ('p1', 'p2', 'p0', 'g0', 's1', 's0', 'm1', 'm0', 'k1', 'k0', 'ds', 'df', 'dy', 'dq', 'c0')
    for k in range(10, len(order) + 1):
        plan = _plan('n' * (segments.FIGURE_LINE_ALLOWANCE - (size - k * one) - sent_bytes(_needs(_plan('')))))
        cut = segments.figure_line_texts(_cap(financial, plan))
        assert [c for c in order if not any(f'[{c}]' in t for t in cut)] == list(order[:k])
