"""#1463 (writer-claim-withholding.v5): the meaning checks M1 direction, M2 period, M3 attribution and M4 contradicted
limitation read the report's figure items by structure and route a finding into the single item patch.

Every company, segment and number here is invented."""
import json

import pytest

from stock_mates.research.report_claim_semantics import (
    claim_findings, figure_facts, limitation_findings, repair_figures, violations)
from tests.synthetic_money import (
    MEANING_NINE_MONTH_AMOUNT, MEANING_PRIOR_REVENUE, MEANING_REVENUE, MEANING_SEGMENT_REVENUE)


def _line(text, cid):
    return f'{text} [{cid}]'


def financial():
    """A Q3 report's figure blocks in their sealed shapes: quarter lines, key metrics, derived lines and segments."""
    derived = [
        dict(metric='diluted_share_change', basis='quarter', unit='percent', value='1.35', result='1.35',
             period_start='2026-07-01', period_end='2026-09-30', accession='A1', citation_id='d1', calculation_id='d1',
             inputs=[dict(record_id='r-now', role='current', value='5250000000'),
                     dict(record_id='r-then', role='prior', value='5180000000')]),
        dict(metric='revenues_yoy', basis='quarter', unit='percent', value='-2.50', result='-2.50',
             period_start='2026-07-01', period_end='2026-09-30', accession='A1', citation_id='d2', calculation_id='d2',
             inputs=[dict(observation_id='o-rev', observation_digest='x', role='current', value='39000000000'),
                     dict(observation_id='o-rev-prior', observation_digest='y', role='prior', value='40000000000')]),
        dict(metric='segment_operating_income_margin', basis='segment', unit='percent', value='31.4', result='31.4',
             period_start='2026-07-01', period_end='2026-09-30', accession='A1', citation_id='d3', calculation_id='d3',
             inputs=[dict(record_id='s-alpha-oi', role='numerator', value='7850000000'),
                     dict(record_id='s-alpha-rev', role='denominator', value='25000000000')]),
    ]
    segments = [
        dict(metric='segment:revenue:acme:AlphaCloudMember', member_label='Alpha Cloud', record_id='s-alpha-rev',
             period_start='2026-07-01', period_end='2026-09-30', value='25000000000', citation_id='g1'),
        dict(metric='segment:operating_income:acme:AlphaCloudMember', member_label='Alpha Cloud',
             record_id='s-alpha-oi', period_start='2026-07-01', period_end='2026-09-30', value='7850000000',
             citation_id='g2'),
        dict(metric='segment:revenue:acme:BetaDevicesMember', member_label='Beta Devices', record_id='s-beta-rev',
             period_start='2026-07-01', period_end='2026-09-30', value='14000000000', citation_id='g3'),
    ]
    key = [dict(metric='share_repurchases', period_start='2026-01-01', period_end='2026-09-30', value='0',
                citation_id='k1', observation_id='o-buy'),
           dict(metric='cash_and_equivalents', period_start=None, period_end='2026-09-30', value='11222000000',
                citation_id='k2', observation_id='o-cash')]
    quarter = [dict(metric='revenues', period_start='2026-07-01', period_end='2026-09-30', value='39000000000',
                    citation_id='q1', observation_id='o-rev'),
               dict(metric='net_income', period_start='2026-07-01', period_end='2026-09-30', value='6100000000',
                    citation_id='q2', observation_id='o-ni')]
    return {'evidence': quarter, 'lines': [_line('Revenue.', 'q1'), _line('Net income.', 'q2')],
            'key_metrics': {'evidence': key, 'lines': [_line('Repurchases.', 'k1'), _line('Cash.', 'k2')]},
            'derived': {'evidence': derived, 'lines': [_line('Calculated share change.', 'd1'),
                                                       _line('Calculated revenue change.', 'd2'),
                                                       _line('Calculated segment margin.', 'd3')]},
            'segments': {'evidence': segments, 'lines': [_line('Segment.', g['citation_id']) for g in segments]}}


@pytest.fixture
def facts():
    from stock_mates.research.report_derived_metrics import writer_figure_rows
    fin = financial()
    return figure_facts(fin, citable={r['ID'] for r in writer_figure_rows(fin)})


def _alias(facts, metric):
    return next(f['alias'] for f in facts if f['metric'] == metric)


def rules(text, facts, cites=()):
    return [f['rule'] for f in claim_findings(text, facts, cites)]


def test_facts_read_structure_and_mark_only_derived_rows_citable(facts):
    by_metric = {f['metric']: f for f in facts}
    assert by_metric['diluted_share_change']['change'] == {'current': '5250000000', 'prior': '5180000000'}
    assert by_metric['segment_operating_income_margin']['entity'] == 'Alpha Cloud'
    assert by_metric['segment:revenue:acme:BetaDevicesMember']['entity'] == 'Beta Devices'
    assert by_metric['share_repurchases']['months'] == 9 and by_metric['cash_and_equivalents']['months'] == 0
    assert {f['metric'] for f in facts if f['citable']} == {'diluted_share_change', 'revenues_yoy',
                                                           'segment_operating_income_margin'}


# ---------------------------------------------------------------- M1 direction

def test_m1_the_backwards_share_change_paraphrase(facts):
    """The #1458 item 4 shape: a positive change paraphrased from the current value to the prior one."""
    f = _alias(facts, 'diluted_share_change')
    text = (f'Diluted weighted-average shares for the three months ended September 30, 2026 changed 1.35% year over '
            f'year, from 5250000000 shares to 5180000000 shares for the three months ended September 30, 2025 [{f}].')
    assert rules(text, facts, [f]) == ['M1']
    good = text.replace('from 5250000000 shares to 5180000000', 'from 5180000000 shares to 5250000000')
    assert rules(good, facts, [f]) == []
    # The v1 wording copied verbatim ("from <current> and <prior>") states no order and is not a finding.
    assert rules(f'The change was 1.35%, from 5250000000 shares and 5180000000 shares [{f}].', facts, [f]) == []


def test_m1_scaled_amounts_from_current_to_prior(facts):
    assert rules(f'Revenue went from {MEANING_REVENUE} to {MEANING_PRIOR_REVENUE} in the quarter ended '
                 'September 30, 2026.',
                 facts) == ['M1']
    assert rules(f'Revenue went from {MEANING_PRIOR_REVENUE} to {MEANING_REVENUE}.', facts) == []


def test_a_direction_word_against_the_sign_is_left_to_n6(facts):
    """M1(b) is not enforced (owner D3): a rise word beside a negative change is N6's class, not duplicated here."""
    f = _alias(facts, 'revenues_yoy')
    assert rules(f'Revenue increased 2.50% year over year [{f}].', facts, [f]) == []


@pytest.mark.parametrize('text', [
    f'Revenue was {MEANING_REVENUE} for the nine months ended September 30, 2026 [P3].',
    f'Beta Devices revenue was {MEANING_SEGMENT_REVENUE} for the three months ended September 30, 2026 [P5].',
])
def test_period_and_attribution_are_not_enforced(facts, text):
    """The pre-registered 100-claim sample held no real period or attribution error (#1463), so neither fires."""
    assert rules(text, facts, ['P3', 'P5']) == []


# ---------------------------------------------------------------- M4 limitations

def test_m4_a_limitation_the_figure_lines_contradict(facts):
    """The #1458 item 5 shape: repurchase payments called unavailable although a key-metric item states them."""
    text = ('Share repurchase cash payments for the nine-month period were not supplied in the passages reviewed, '
            'so that amount is not reported.')
    found = limitation_findings(text, facts)
    assert [f['rule'] for f in found] == ['M4'] and found[0]['figure'] == _alias(facts, 'share_repurchases')
    # Another period than the item's is no contradiction.
    assert limitation_findings(text.replace('nine-month', 'three-month'), facts) == []


@pytest.mark.parametrize('text', [
    'Share repurchase payments by segment for the nine months were not supplied.',
    'Cash and cash equivalents by geography were not disclosed.',
    'Cash and cash equivalents across the business were not disclosed.',
    'Cash and cash equivalents held in other countries were not disclosed.',
    'Business unit cash and cash equivalents were not disclosed.',
    'The timing of payments for repurchase of common stock was not disclosed.',
    'Share repurchases for the nine months ended September 30, 2025 were not supplied.',
    'Prior-year share repurchases were not provided.',
    'Share repurchases are described qualitatively; segment revenue was not disclosed.',
])
def test_m4_never_fires_on_breakdowns_other_periods_or_other_clauses(facts, text):
    assert limitation_findings(text, facts) == [], text


def test_m4_matches_the_named_end_date(facts):
    text = 'Share repurchases for the nine months ended September 30, 2026 were not supplied.'
    assert [f['rule'] for f in limitation_findings(text, facts)] == ['M4']
    cash = 'Cash and cash equivalents as of September 30, 2026 were not supplied.'
    assert [f['rule'] for f in limitation_findings(cash, facts)] == ['M4']
    assert limitation_findings(cash.replace('September 30, 2026', 'December 31, 2025'), facts) == []


def test_m4_a_claim_counts_only_when_one_sentence_states_the_measure(facts):
    no_item = [f for f in facts if f['metric'] != 'share_repurchases']
    text = 'Share repurchase payments for the nine months were not supplied.'
    split = (f'Share repurchases continued under the program. Revenue was {MEANING_REVENUE} in the nine months ended '
             'September 30, 2026 [P8].')
    assert limitation_findings(text, no_item, [split]) == []


def test_m4_a_qualified_measure_never_matches_the_total(facts):
    oi = dict(alias='F99', citable=False, path=['key_metrics'], kind='usd', metric='operating_income', value='5',
              start='2026-01-01', end='2026-09-30', months=9, entity=None,
              names=['operating income', 'operating income (loss)'])
    with_total = [*facts, oi]
    assert [f['rule'] for f in limitation_findings('Operating income for the nine months was not supplied.',
                                                   with_total)] == ['M4']
    for text in ('Segment operating income for the nine months was not supplied.',
                 'Alpha Cloud operating income for the nine months was not supplied.',
                 'Program operating income for the nine months was not stated.'):
        assert limitation_findings(text, with_total) == [], text
    claim = (f'Segment operating income was {MEANING_NINE_MONTH_AMOUNT} in the nine months ended '
             'September 30, 2026 [P8].')
    assert limitation_findings('Operating income for the nine months was not supplied.', facts, [claim]) == []


@pytest.mark.parametrize('text', [
    'No supplied passage gives numeric guidance for share repurchases, so no outlook is stated.',
    'Geographic revenue figures are not stated in the supplied passages.',
    'Share repurchases are described qualitatively.',
    # The unseen-set false positives (#1463 replay run 1): scope statements about the appended figure lines.
    'Verified structured financial values, including net income and share repurchases, are appended by code and are '
    'not stated in this narrative; no conclusion is drawn about their absence.',
    'Monetary amounts are not stated in the narrative claims, so share repurchases are described qualitatively; '
    'verified structured financial lines are appended separately by code.',
])
def test_m4_never_fires_on_outlooks_generic_nouns_or_no_absence(facts, text):
    assert limitation_findings(text, facts, [f'Revenue was {MEANING_REVENUE} [P1].']) == []


def test_m4_a_retained_claim_contradicts_a_limitation_only_for_its_period(facts):
    no_item = [f for f in facts if f['metric'] != 'share_repurchases']
    text = 'Share repurchase payments for the nine months were not supplied.'
    nine = f'Share repurchases were {MEANING_NINE_MONTH_AMOUNT} in the nine months ended September 30, 2026 [P8].'
    three = f'Share repurchases were {MEANING_NINE_MONTH_AMOUNT} in the three months ended September 30, 2026 [P8].'
    assert [f['rule'] for f in limitation_findings(text, no_item, [nine])] == ['M4']
    assert limitation_findings(text, no_item, [three]) == []


# ---------------------------------------------------------------- repair detail

def test_repair_detail_is_structural_and_never_names_an_uncitable_row(facts):
    s = _alias(facts, 'diluted_share_change')
    text = f'Shares changed 1.35%, from 5250000000 shares to 5180000000 shares [{s}].'
    detail = repair_figures(claim_findings(text, facts, [s]), facts)
    assert detail == [dict(rule='M1', reason='direction_contradicts_figure_line',
                           flagged='5250000000 shares / 5180000000 shares', figure_id=s,
                           measure='diluted share change', value='1.35', period_start='2026-07-01',
                           period_end='2026-09-30', prior_value='5180000000', current_value='5250000000',
                           signed_change='1.35')]
    limitation = 'Share repurchase payments for the nine months were not supplied.'
    (entry,) = repair_figures(limitation_findings(limitation, facts), facts)
    assert 'figure_id' not in entry and entry['measure'] == 'payments for repurchase of common stock'
    assert entry['value'] == '0' and entry['period_end'] == '2026-09-30'
    assert violations(claim_findings(text, facts, [s])) == [dict(rule='M1', reason='direction_contradicts_figure_line')]


def test_no_facts_means_no_finding():
    assert claim_findings(f'Revenue went from {MEANING_REVENUE} to {MEANING_PRIOR_REVENUE}.', []) == []
    assert limitation_findings('Share repurchases were not supplied.', []) == []


# ---------------------------------------------------------------- writer package and request

def test_the_facts_reach_the_checks_but_never_the_writer():
    from stock_mates.research.report_planner_led import factor_candidates
    from stock_mates.research.report_pool_direct_writer import visible_pool, writer_package
    package = {'passages': factor_candidates([])}
    with_facts = writer_package(package, financial())
    assert with_facts['figure_facts'] and 'figure_facts' not in visible_pool(with_facts)
    assert visible_pool(with_facts) == visible_pool({k: v for k, v in with_facts.items() if k != 'figure_facts'})
    # A report with key-metric lines and no derived lines still gets its facts.
    key_only = {k: v for k, v in financial().items() if k != 'derived'}
    assert 'figure_lines' not in writer_package(package, key_only)
    assert {f['metric'] for f in writer_package(package, key_only)['figure_facts']} >= {'share_repurchases'}


def test_writer_request_bytes_ignore_the_facts(tmp_path):
    from tests.test_report_adaptive_sections import run_adaptive
    from stock_mates.research.report_pool_direct_writer import writer_package
    receipt, client, _ = run_adaptive(tmp_path)
    record = receipt.record
    package = writer_package(record['package'], record['report']['financials'])
    assert package['figure_facts']
    writer_calls = [c for c in client.calls if 'report_plan' in c]
    assert writer_calls and all('figure_facts' not in json.dumps(c) for c in client.calls)


def test_withheld_notice_names_meaning_checks():
    from stock_mates.research.report_planner_led_writer import withheld_notice
    numeric = [dict(violations=[dict(rule='N3', reason='x')])]
    meaning = [dict(violations=[dict(rule='M1', reason='direction_contradicts_figure_line')], partial=True)]
    assert withheld_notice(numeric) == '1 claim(s) withheld by numeric policy'
    assert withheld_notice(meaning) == '1 claim(s) shortened by numeric and meaning checks'


# ---------------------------------------------------------------- routing through the product

def _with_repurchases(monkeypatch):
    """The product's facts plus a key-metric repurchase item the writer cannot cite (the #1458 item 5 shape)."""
    from stock_mates.research import report_claim_semantics
    real = report_claim_semantics.figure_facts

    def facts(financial, citable=()):
        return [*real(financial, citable), dict(alias='F90', citable=False, path=['key_metrics'], kind='usd',
                metric='share_repurchases', value='0', start='2026-01-01', end='2026-09-30', months=9, entity=None,
                names=['payments for repurchase of common stock', 'share repurchases'])]
    monkeypatch.setattr(report_claim_semantics, 'figure_facts', facts)


def test_a_contradicted_limitation_is_patched_then_dropped_and_replays(tmp_path, monkeypatch):
    from tests.test_report_adaptive_sections import run_adaptive
    from tests.test_report_section_plan import candidate_output
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    _with_repurchases(monkeypatch)
    limitation = 'Share repurchase payments for the nine-month period were not supplied in the passages reviewed.'
    output = candidate_output()
    output['limitations'] = [limitation]
    receipt, client, _ = run_adaptive(tmp_path, output=output)
    record = receipt.record
    # The first draft fails on M4 alone and goes to the single item patch, which carries the structural detail and
    # never names the uncitable row.
    assert record['writer_attempts'][0]['validation'] == 'writer_numeric_invalid'
    patch = next(c for c in client.calls if 'numeric_repair' in c)['numeric_repair']['items']
    (item,) = [i for i in patch if i['kind'] == 'limitation']
    assert [v['rule'] for v in item['violations']] == ['M4']
    assert 'absent_tokens' not in item and 'sentences' not in item
    assert item['figures'][0]['measure'] == 'payments for repurchase of common stock'
    assert 'figure_id' not in item['figures'][0] and 'F90' not in json.dumps(item)
    # Unrepaired, it is dropped: never published.
    assert not any(limitation in text for text in record['report']['limitations'])
    assert [v['rule'] for i in record['withholding']['items'] for v in i['violations']] == ['M4']
    assert record['withholding']['policy'] == 'writer-claim-withholding.v6'
    verify_planner_receipt(receipt)


def test_an_uncontradicted_limitation_is_kept(tmp_path, monkeypatch):
    from tests.test_report_adaptive_sections import run_adaptive
    from tests.test_report_section_plan import candidate_output
    _with_repurchases(monkeypatch)
    limitation = 'Dividend payments for the nine-month period were not supplied in the passages reviewed.'
    output = candidate_output()
    output['limitations'] = [limitation]
    receipt, _, _ = run_adaptive(tmp_path, output=output)
    assert receipt.record['writer_attempts'][0]['validation'] == 'accepted'
    assert any(limitation in text for text in receipt.record['report']['limitations'])


def test_an_extension_with_a_meaning_error_reverts(facts):
    from types import SimpleNamespace
    from stock_mates.research.report_pool_direct_writer import _extension_valid
    s = _alias(facts, 'diluted_share_change')
    old = dict(text=f'Diluted shares changed 1.35% year over year [{s}].', citation_ids=[s])
    from stock_mates.research.report_planner_led import factor_candidates
    package = {'passages': factor_candidates([]), 'figure_facts': facts,
               'figure_lines': [{'ID': s, 'text': 'Calculated year-over-year change in diluted weighted-average shares '
                                 '(FY2026 Q3 filing): 1.35%, from 5180000000 shares in the three months ended '
                                 'September 30, 2025 to 5250000000 shares in the three months ended September 30, '
                                 '2026.'}]}
    clean = SimpleNamespace(text=old['text'] + f' The change compares diluted weighted-average shares [{s}].',
                            citation_ids=[s])
    wrong = SimpleNamespace(text=old['text'] + f' They went from 5250000000 shares to 5180000000 shares [{s}].',
                            citation_ids=[s])
    reverse = SimpleNamespace(text=old['text'] + f' They went from 5180000000 shares to 5250000000 shares [{s}].',
                              citation_ids=[s])
    assert _extension_valid(old, reverse, package) is True
    assert _extension_valid(old, clean, package) is True
    assert _extension_valid(old, wrong, package) is False
