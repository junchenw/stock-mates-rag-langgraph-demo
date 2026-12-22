"""Pick-driven figure lines (#1286, segment lines v4): one picked inventory figure prints its own fact, capped, deduped
against existing lines and placed under the section that cites it; synthetic filings, no network."""
from tests.plan_replies import as_context
import copy
import json
from types import SimpleNamespace

import pytest

from stock_mates.research import report_filing_inventory as inv
from stock_mates.research import report_segment_lines as segments
from tests.test_report_filing_inventory import CIK, CUTOFF, annual_html, filing

DEVICES = 'ex:DevicesSegmentMember'
SEGMENT_DIMS = '<xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">{}</xbrldi:explicitMember>'
CONS = ('<xbrldi:explicitMember dimension="srt:ConsolidationItemsAxis">us-gaap:OperatingSegmentsMember'
        '</xbrldi:explicitMember>')
PURE = ('<xbrli:unit id="pure"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>')


def _html(extra_rows='', units=''):
    html = annual_html(second_member=DEVICES)
    if units:
        html = html.replace('</ix:resources>', units + '</ix:resources>')
    if extra_rows:
        html = html.replace('<h3>Consolidated Balance Sheets</h3><table>',
                            '<h3>Consolidated Balance Sheets</h3><table>' + extra_rows)
    return html


def _window(html=None):
    source = filing(html=html if html is not None else _html())
    return [source], inv.window_inventory([source], cutoff=CUTOFF)


def _figure(inventory, concept, members=(), period='fiscal_year'):
    for f in inventory['filings']:
        for p in f['periods']:
            for x in p['figures']:
                if x['concept'] == concept and p['type'] == period and [m[1] for m in x['members']] == list(members):
                    return x['id']
    raise AssertionError(concept)


def _picks(inventory, *ids, priorities=None):
    priorities = priorities or ['medium'] * len(ids)
    return {'inventory': inventory, 'text_picks': [], 'metric_picks': [
        {'id': i, 'kind': 'metric', 'objective': 'What the figure shows', 'priority': p}
        for i, p in zip(ids, priorities)]}


FINANCIAL = {'evidence': [], 'lines': []}
NO_HELD = {'facts': frozenset(), 'filings': frozenset()}


def _run(sources, picks, financial=FINANCIAL):
    part = segments.retain_picked(sources, picks=picks, cik=CIK, cutoff=CUTOFF)
    block = segments.select_picked_lines(part, picks=picks, financial=financial, sources=sources, held=NO_HELD)
    return part, block


def _retained(source):
    return SimpleNamespace(metadata=source.metadata, document=source.document, chunks=source.chunks)


# ---------------------------------------------------------------- lines

def test_a_picked_metric_prints_one_line_with_the_filings_own_value():
    sources, inventory = _window()
    _part, block = _run(sources, _picks(inventory, _figure(inventory, 'us-gaap:Revenues')))
    assert len(block['lines']) == len(block['evidence']) == 1 and block['printed'] == [block['evidence'][0]['figure_id']]
    line, item = block['lines'][0], block['evidence'][0]
    assert ': 4321000000 USD.' in line and 'for the fiscal year ended December 27, 2025' in line
    assert line.endswith(f"[{item['citation_id']}]") and line.startswith('Reported revenues (us-gaap:Revenues)')
    # The fields figure reach and the citation map read.
    assert {k: item[k] for k in ('value', 'unit', 'period_start', 'period_end', 'accession', 'concept')} == {
        'value': '4321000000', 'unit': 'USD', 'period_start': '2025-01-01', 'period_end': '2025-12-27',
        'accession': sources[0].metadata.accession, 'concept': 'us-gaap:Revenues'}
    assert item['chunk_ids'] and block['limitations'] == []


def test_a_breakdown_member_prints_only_that_member():
    sources, inventory = _window()
    _part, block = _run(sources, _picks(inventory, _figure(inventory, 'us-gaap:Revenues', [DEVICES])))
    [line] = block['lines']
    assert 'business segments: Devices' in line and ': 2222000000 USD.' in line and '1111' not in line
    assert block['evidence'][0]['members'] == [['us-gaap:StatementBusinessSegmentsAxis', DEVICES]]


def test_an_instant_figure_is_stated_as_of_its_date():
    sources, inventory = _window()
    _part, block = _run(sources, _picks(inventory, _figure(inventory, 'us-gaap:Assets', period='instant')))
    [line] = block['lines']
    assert 'as of December 27, 2025' in line and ': 8765000000 USD.' in line
    assert block['evidence'][0]['period_start'] is None


def test_a_unit_with_no_line_gets_a_stated_reason_and_no_amount():
    row = ('<tr><td>Effective tax rate</td><td><ix:nonFraction name="us-gaap:EffectiveIncomeTaxRateContinuingOperations"'
           ' contextRef="fy" unitRef="pure" decimals="3" format="ixt:num-dot-decimal">0.21</ix:nonFraction></td></tr>')
    sources, inventory = _window(_html(row, PURE))
    rate = _figure(inventory, 'us-gaap:EffectiveIncomeTaxRateContinuingOperations')
    part, block = _run(sources, _picks(inventory, rate))
    assert block['lines'] == [] and part['records'] == []
    assert part['refused'] == [{'figure_id': rate, 'reason': 'unit_not_printed'}]
    assert block['limitations'] == ['1 picked figure(s) are not printed as lines: their unit is not a currency, '
                                    'per-share or share amount.']


def test_conflicting_values_for_one_shape_fail_closed():
    row = ('<tr><td>Assets again</td><td>$</td><td><ix:nonFraction name="us-gaap:Assets" contextRef="end" '
           'unitRef="usd" decimals="-6" scale="6" format="ixt:num-dot-decimal">8,766</ix:nonFraction></td></tr>')
    sources, inventory = _window(_html(row))
    assets = _figure(inventory, 'us-gaap:Assets', period='instant')
    part, block = _run(sources, _picks(inventory, assets))
    assert block['lines'] == [] and part['refused'] == [{'figure_id': assets, 'reason': 'conflicting'}]


@pytest.mark.parametrize('existing', ['key_metric', 'headline'])
def test_a_fact_an_existing_line_prints_is_skipped_outside_the_cap(monkeypatch, existing):
    """A key-metric row names its concept in `tag` and is matched on it; the headline quarter and annual rows
    (financial_evidence) name only a metric, so they are matched by filing, period, members and amount."""
    monkeypatch.setattr(segments, 'MAX_PICK_LINES', 1)
    sources, inventory = _window()
    accession = sources[0].metadata.accession
    row = {'accession': accession, 'period_start': '2025-01-01', 'period_end': '2025-12-27'}
    if existing == 'key_metric':
        financial = {'evidence': [], 'lines': [], 'key_metrics': {'evidence': [
            {**row, 'tag': 'Revenues', 'value': '4321000000'}]}}
    else:  # financial_evidence's own shape: a metric name, a numeric value, no concept or tag
        financial = {'lines': [], 'evidence': [{**row, 'metric': 'revenues', 'value': 4321000000, 'unit': 'USD',
                                                'fiscal_year': 2025, 'fiscal_period': 'FY', 'form': '10-K'}]}
    picks = _picks(inventory, _figure(inventory, 'us-gaap:Revenues'), _figure(inventory, 'us-gaap:Assets', period='instant'))
    _part, block = _run(sources, picks, financial)
    assert len(block['lines']) == 1 and 'us-gaap:Assets' in block['lines'][0] and block['limitations'] == []


def _companion_window():
    """The Devices segment fact also tagged ConsolidationItemsAxis=OperatingSegmentsMember (common since ASU 2023-07)."""
    html = _html().replace(SEGMENT_DIMS.format(DEVICES), SEGMENT_DIMS.format(DEVICES) + CONS)
    sources, inventory = _window(html)
    devices = next(x['id'] for f in inventory['filings'] for p in f['periods'] for x in p['figures']
                   if len(x['members']) == 2)
    return sources, inventory, devices


def test_an_operating_segments_companion_prints_as_the_segment_member():
    sources, inventory, devices = _companion_window()
    _part, block = _run(sources, _picks(inventory, devices))
    [line] = block['lines']
    assert 'business segments: Devices (us-gaap:Revenues)' in line and 'Operating' not in line
    assert block['limitations'] == []


@pytest.mark.parametrize('companion', ['none', 'operating_segments'])
def test_a_member_an_existing_segment_line_prints_is_skipped(companion):
    """A segment line stores its axis and member, and the operating-segments companion only as a flag (#1001); the
    inventory figure of the same fact carries every axis-member pair, so the companion pair must count too."""
    if companion == 'none':
        sources, inventory = _window()
        devices = _figure(inventory, 'us-gaap:Revenues', [DEVICES])
    else:
        sources, inventory, devices = _companion_window()
    financial = {'lines': [], 'evidence': [], 'segments': {'evidence': [
        {'axis': 'us-gaap:StatementBusinessSegmentsAxis', 'member': DEVICES, 'companion': companion,
         'concept': 'Revenues',  # segment evidence carries its local concept
         'accession': sources[0].metadata.accession, 'period_start': '2025-01-01', 'period_end': '2025-12-27',
         'value': '2222000000'}]}}
    _part, block = _run(sources, _picks(inventory, devices), financial)
    assert block['lines'] == [] and block['limitations'] == []
    # #1292: a fact an existing line prints is printed by code, so the research context never names it a gap.
    assert block['printed'] == [devices]


def test_two_concepts_with_one_amount_both_print():
    """Basic and diluted EPS are often equal; two picks of different concepts are two facts, never deduped."""
    row = ('<tr><td>Total revenue</td><td>$</td><td><ix:nonFraction '
           'name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="fy" unitRef="usd" '
           'decimals="-6" scale="6" format="ixt:num-dot-decimal">4,321</ix:nonFraction></td></tr>')
    sources, inventory = _window(_html(row))
    picks = _picks(inventory, _figure(inventory, 'us-gaap:Revenues'),
                   _figure(inventory, 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax'))
    _part, block = _run(sources, picks)
    assert len(block['lines']) == 2


def test_an_existing_line_of_another_concept_with_the_same_amount_does_not_skip():
    """A key-metric or per-share row names its concept (key metrics in `tag`; their `concept` is a display label),
    so only that concept is skipped; a headline row names none and is matched by amount."""
    sources, inventory = _window()
    row = {'accession': sources[0].metadata.accession, 'period_start': '2025-01-01', 'period_end': '2025-12-27',
           'value': '4321000000'}
    financial = {'lines': [], 'evidence': [], 'key_metrics': {'evidence': [
        {**row, 'tag': 'GrossProfit', 'concept': 'Revenue'}]}}
    _part, block = _run(sources, _picks(inventory, _figure(inventory, 'us-gaap:Revenues')), financial)
    assert len(block['lines']) == 1


def test_a_companion_beside_another_axis_is_not_hidden():
    """The operating-segments companion is hidden only beside the segment axis; elsewhere its member has no safe
    label, so the pick is refused as unsafe rather than shown as a plain breakdown."""
    record = {'concept': 'us-gaap:Revenues', 'members': [list(segments._COMPANION),
                                                         ['srt:ProductOrServiceAxis', 'ex:SupportMember']],
              'period_type': 'fiscal_year', 'period_end': '2025-12-27', 'form': '10-K', 'value': '1', 'unit': 'USD',
              'record_id': 'r' * 64}
    assert segments._picked_line(record) is None
    record['members'] = [list(segments._COMPANION), ['us-gaap:StatementBusinessSegmentsAxis', DEVICES]]
    assert 'business segments: Devices' in segments._picked_line(record)[0]


def test_a_same_period_figure_with_another_amount_still_prints():
    sources, inventory = _window()
    financial = {'lines': [], 'evidence': [{'metric': 'revenues', 'value': 1, 'accession': sources[0].metadata.accession,
                                            'period_start': '2025-01-01', 'period_end': '2025-12-27'}]}
    _part, block = _run(sources, _picks(inventory, _figure(inventory, 'us-gaap:Revenues')), financial)
    assert len(block['lines']) == 1


def test_the_cap_keeps_high_priority_first_and_counts_the_rest(monkeypatch):
    monkeypatch.setattr(segments, 'MAX_PICK_LINES', 1)
    sources, inventory = _window()
    picks = _picks(inventory, _figure(inventory, 'us-gaap:Revenues'), _figure(inventory, 'us-gaap:Assets', period='instant'),
                   priorities=['low', 'high'])
    _part, block = _run(sources, picks)
    assert len(block['lines']) == 1 and 'us-gaap:Assets' in block['lines'][0]
    assert block['limitations'] == ['1 more picked figure line(s) are omitted: a report prints at most 1.']


def test_text_picks_and_no_picks_print_nothing():
    sources, inventory = _window()
    note = inventory['filings'][0]['notes'][0]['id']
    picks = {'inventory': inventory, 'metric_picks': [],
             'text_picks': [{'id': note, 'kind': 'note', 'objective': 'x', 'priority': 'high'}]}
    part, block = _run(sources, picks)
    assert block == {'selected': {}, 'lines': [], 'evidence': [], 'limitations': [], 'printed': []} and part['records'] == []
    none = segments.retain_picked(sources, picks=None, cik=CIK, cutoff=CUTOFF)
    assert none == {'status': 'no_picks', 'records': [], 'refused': []}


# ---------------------------------------------------------------- replay

def test_replay_verifies_picked_records_without_snapshots():
    sources, inventory = _window()
    picks = _picks(inventory, _figure(inventory, 'us-gaap:Revenues', [DEVICES]))
    part, block = _run(sources, picks)
    retained = [_retained(s) for s in sources]
    segments.verify_picked(part, sources=retained, picks=picks, cik=CIK, cutoff=CUTOFF)
    assert segments.select_picked_lines(part, picks=picks, financial=FINANCIAL, sources=retained, held=NO_HELD) == block


@pytest.mark.parametrize('change', ['value', 'text', 'scale', 'sign', 'fact_path', 'figure_id', 'not_picked', 'extra',
                                    'member'])
def test_replay_refuses_a_changed_picked_record(change):
    sources, inventory = _window()
    devices = _figure(inventory, 'us-gaap:Revenues', [DEVICES])
    picks = _picks(inventory, devices)
    part, _block = _run(sources, picks)
    bad = copy.deepcopy(part)
    record = bad['records'][0]
    if change == 'value':
        record['value'] = '2222000001'
    elif change == 'text':
        record['text'] = '2,223'
    elif change == 'scale':
        record['scale'] = '3'
    elif change == 'sign':
        record['sign'] = '-'
    elif change == 'fact_path':
        record['fact_path'] = record['fact_path'][:-3] + [0, 0, 0]
    elif change == 'figure_id':
        record['figure_id'] = _figure(inventory, 'us-gaap:Revenues', ['ex:CloudSegmentMember'])
    elif change == 'not_picked':
        picks = _picks(inventory, _figure(inventory, 'us-gaap:Assets', period='instant'))
    elif change == 'extra':
        bad['records'].append(dict(record))
    else:
        record['members'] = [['us-gaap:StatementBusinessSegmentsAxis', 'ex:CloudSegmentMember']]
    if change not in ('not_picked', 'extra'):
        body = {k: v for k, v in record.items() if k != 'record_id'}
        record['record_id'] = segments.canonical_json_digest_v1(segments._PICKED_RECORD, body)
    with pytest.raises(ValueError, match='financial_segment_records_invalid'):
        segments.verify_picked(bad, sources=[_retained(s) for s in sources], picks=picks, cik=CIK, cutoff=CUTOFF)


def test_a_record_replaced_by_a_refusal_verifies_but_prints_no_line():
    """Replay cannot re-read the snapshot, so a record swapped for a no_fact or conflicting refusal verifies; it fails
    safe: the line is gone and the limitation says why (the stated limit of source-free replay)."""
    sources, inventory = _window()
    assets = _figure(inventory, 'us-gaap:Assets', period='instant')
    picks = _picks(inventory, assets)
    part, _block = _run(sources, picks)
    swapped = {**part, 'records': [], 'refused': [{'figure_id': assets, 'reason': 'no_fact'}]}
    retained = [_retained(s) for s in sources]
    segments.verify_picked(swapped, sources=retained, picks=picks, cik=CIK, cutoff=CUTOFF)
    block = segments.select_picked_lines(swapped, picks=picks, financial=FINANCIAL, sources=retained, held=NO_HELD)
    assert block['lines'] == [] and block['limitations'] == [
        '1 picked figure(s) are not printed as lines: no verified fact was found.']


def test_the_segment_receipt_bound_covers_the_picked_part():
    assert segments.POLICY == 'report-segment-lines.v6' and segments.POLICIES == {segments.POLICY}
    assert segments.segment_receipt_bound() >= (
        2 * 2 * segments.MAX_RECORDS + 2 * segments.MAX_PER_SHARE_RECORDS + segments.MAX_PICKED_RECORDS) \
        * segments.MAX_RECORD_BYTES * 6


# ---------------------------------------------------------------- placement

def _compose(picked=None):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    from stock_mates.research.report_planner_led_writer import compose_section_report
    from tests.test_report_pool_direct import direct
    from tests.test_report_section_plan import V2, adaptive_value, candidate_output
    brief, package = direct()
    context = as_context(brief, package)
    context = {**context, 'needs': [*context['needs'], {'id': 'T2', 'kind': 'metric', 'text': 'Gross profit',
                                                        'entry': 'GrossProfit'}],
               'evidence': {**context['evidence'], 'T2': []}, 'printed': ['T2']}
    plan = adaptive_value()
    plan['sections'][1]['needs'] = ['T2']  # #1292: the metric need f1's line is placed by
    generated = parse_pool_writer(json.dumps(candidate_output()), context=context, package=package,
                                  status_policy='report-status-freshness.v1', numeric_policy='numeric-claim-policy.v11',
                                  writer_variant=V2, report_plan=plan, allow_withholding=True)
    financial = dict(lines=['Verified financial line.'], evidence=[], selected={}, target={})
    if picked is not None:
        financial['picked'] = picked
    return compose_section_report(generated=generated, package=package, financials=financial, report_plan=plan,
                                  context=context, metric_needs={'f1': 'T2', 'f9': 'T9'}), plan, package


def _picked(figure_id='f1', text='Reported gross profit (us-gaap:GrossProfit): 5 USD. [cid1]'):
    return {'selected': {figure_id: 'r1'}, 'lines': [text], 'printed': [figure_id],
            'evidence': [{'citation_id': 'cid1', 'chunk_ids': [], 'figure_id': figure_id}], 'limitations': []}


def test_a_pick_line_prints_under_the_first_section_listing_its_metric_need():
    base, plan, package = _compose()
    first = next(s for s in plan['sections'] if 'T2' in s['needs'])
    report, _plan, _package = _compose(_picked('f1'))
    text = report['answer_text']
    block = text.split(first['title'] + '\n', 1)[1].split('\n\n', 1)[0]
    assert 'Reported gross profit' in block and 'Picked figures' not in text
    assert text.replace('\nReported gross profit (us-gaap:GrossProfit): 5 USD. [cid1]', '') == base['answer_text']


def test_a_pick_line_no_section_lists_goes_in_one_trailing_group():
    base, _plan, _package = _compose()
    report, _plan, _package = _compose(_picked('f9'))
    head, tail = report['answer_text'].split('\n\nCoverage and limitations\n', 1)
    assert head.endswith('\n\nPicked figures\nReported gross profit (us-gaap:GrossProfit): 5 USD. [cid1]')
    assert base['answer_text'].split('\n\nCoverage and limitations\n', 1)[1] == tail


def test_no_picked_lines_leaves_the_report_unchanged():
    base, _plan, _package = _compose()
    empty, _plan, _package = _compose({'selected': {}, 'lines': [], 'evidence': [], 'limitations': [], 'printed': []})
    assert empty['answer_text'] == base['answer_text'] and empty['limitations'] == base['limitations']
