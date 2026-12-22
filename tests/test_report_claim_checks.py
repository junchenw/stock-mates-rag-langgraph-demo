"""#1289 PR 1, #1349: one shared module for the claim checks the writer and Q&A both call."""
import pytest

from tests.synthetic_money import (
    SCALE_BILLION_SENTENCE, SCALE_MILLION_SENTENCE, V8_VERBATIM_SENTENCE, V9_FINDINGS_CLAIM, V9_FINDINGS_PASSAGE,
    UNCITED_REVENUE_SENTENCE, V9_MONEY_CASES,
)

# #1349: four sentences the old Q&A screen passed and report mode refused, then three the report screen passed
# and the old Q&A screen refused. One screen (report-writer-safety.v4) refuses all seven in both modes.
REPORT_ONLY = ['You should buy now while the margin story holds.',
               'Investors should accumulate ahead of the next filing.',
               "Analysts' price target of the stock was raised.",
               'The shares appear undervalued relative to peers.']
QA_ONLY = ['We recommend that investors buy the stock.',
           'We recommend investors purchase shares.',
           '建议现在买入。']


def test_writer_checks_come_from_the_shared_module():
    from stock_mates.analysis import report_quality
    from stock_mates.research import report_claim_checks as checks, report_pool_direct_writer as writer
    assert writer.numeric_violations_v11 is checks.numeric_violations_v11  # #1397: the writer's numeric check
    assert writer.date_violations is checks.date_violations
    assert writer.grounding_violations is checks.grounding_violations
    # #1349: the weaker Q&A trade screen is gone; Q&A calls the writer's item screen.
    assert not hasattr(checks, 'trade_instruction')
    assert not hasattr(report_quality, '_contains_direct_trade_instruction')


@pytest.mark.parametrize('sentence', REPORT_ONLY + QA_ONLY)
def test_one_trade_screen_refuses_in_both_modes(sentence):
    from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
    from stock_mates.research.prompts import WRITER_SAFETY_POLICY, answer_has_safety_issues
    from stock_mates.research.report_claim_checks import claim_safety_issues
    report_mode = answer_has_safety_issues(sentence + ' [P1]\n\n' + CANONICAL_ENGLISH_DISCLAIMER,
                                           writer_safety_policy=WRITER_SAFETY_POLICY)
    assert report_mode and claim_safety_issues(sentence + ' [P1]') == report_mode


def test_claim_safety_issues_adds_the_disclaimer_and_keeps_the_secret_screen():
    from stock_mates.research.report_claim_checks import claim_safety_issues
    assert claim_safety_issues('Revenue grew in the quarter. [P1]') == []
    assert claim_safety_issues('The filing lists Bearer synthetic-token-value. [P1]') == ['secret_like_content']


def test_digits_outside_evidence_is_the_answer_mode_containment_rule():
    from stock_mates.research.report_claim_checks import digits_outside_evidence
    assert digits_outside_evidence('Revenue rose 12% to 4,173 units.', 'up 12% to 4,173 units') == set()
    assert digits_outside_evidence('Revenue rose 12% in 2026.', 'up 12%') == {'2026'}
    assert digits_outside_evidence('It has 3 plants.', 'It has three plants.') == {'3'}
    assert digits_outside_evidence('No figures here.', '') == set()


LINE = {'body': 'Reported Revenue for FY2026 Q3: 999 USD.', 'context': ''}  # a figure line: no heading path


def test_answer_claim_findings_copies_a_printed_amount_but_checks_its_period():
    """An answer may copy a printed figure (containment, not report mode's amount ban), and G1 grounding checks the
    period label against the cited text, figure lines included."""
    from stock_mates.research.report_claim_checks import answer_claim_findings, numeric_violations_v8
    copied = 'For FY2026 Q3, reported revenue was 999 USD. [F1]'
    assert numeric_violations_v8(copied, LINE['body'])  # report mode would withhold it
    assert answer_claim_findings(copied, [LINE]) == {'numbers': set(), 'dates': set(), 'grounding': []}
    relabelled = answer_claim_findings('For the nine months, reported revenue was 999 USD. [F1]', [LINE])
    assert relabelled['numbers'] == set() and [f['rule'] for f in relabelled['grounding']] == ['G1']


def test_answer_claim_findings_reports_numbers_and_dates_outside_the_cited_text():
    from stock_mates.research.report_claim_checks import answer_claim_findings
    found = answer_claim_findings('Revenue was 1,234 USD on March 3, 2026. [P1] [F12]', [LINE])
    assert found['numbers'] >= {'1234'} and '12' not in found['numbers'] and found['dates'] == {'2026-03-03'}


# --- numeric-claim-policy.v11 (v9 #1397, v10 #1432): verbatim containment in report mode ---------------------------
# Probes are made-up text. Each pair is (claim, the cited text, the rules v11 reports). A probe v9 and v10 refused under
# N5 (currency, scale or sign) now passes: v11 has no N5 (owner decision "N2/D1 B-only").
V9_CASES = [
    # Audit H4 probes.
    ('Units sold were approximately 1.23 million units. [P1]', 'The company sold approximately 1.23 million units.', []),
    ('Revenue decreased 12% in the quarter. [P1]', 'Revenue increased 12% in the quarter.', ['N6']),
    ('Operating margin was 12%. [P1]', 'The team grew to 12 engineers.', ['N3']),
    ('The company has 3 reportable segments. [P1]', 'The company has three reportable segments.', []),
    # Amounts copied verbatim (owner decision D5).
    V9_MONEY_CASES['verbatim_millions'],
    V9_MONEY_CASES['verbatim_billions'],
    ('Net sales were 980 million dollars. [P1]', 'net sales of 980 million dollars', []),
    ('Reported revenue was 999 USD. [P1]', 'Reported Revenue for FY2026 Q3: 999 USD.', []),
    # Currency, scale and sign must match the cited occurrence.
    V9_MONEY_CASES['currency_vs_share_count'],
    V9_MONEY_CASES['scale_vs_percent'],
    V9_MONEY_CASES['billion_vs_million'],
    V9_MONEY_CASES['b_equals_billion'],
    V9_MONEY_CASES['euro_vs_dollar'],
    V9_MONEY_CASES['negative_vs_income'],
    V9_MONEY_CASES['income_vs_negative'],
    V9_MONEY_CASES['loss_matches_negative'],
    V9_MONEY_CASES['loss_matches_paren_negative'],
    # #1397 revision R1 (filing self-check): a number whose every cited occurrence is a currency amount keeps its
    # currency, and a per-share or per-unit amount is never scaled by a table's declaration.
    V9_MONEY_CASES['shares_vs_notes'],
    V9_MONEY_CASES['bare_vs_currency'],
    V9_MONEY_CASES['stores_beside_cash'],
    V9_MONEY_CASES['per_share_spaced'],
    V9_MONEY_CASES['exercise_price_spaced'],
    # Review fixes (#1397 pre-Ready): a currency-less table cell, number-word amounts, other currencies, the cited
    # per-share occurrence, and a year beside an amount.
    ('Cost of revenue was 1,234 in the period. [P1]', '(In millions) Cost of revenue 1,234 1,100', []),
    ('The company operates 45 stores and revenue rose. [P1]', '(In millions) It operates 45 stores; revenue 1,100', []),
    ('Revenue was five billion dollars. [P1]', 'Revenue rose sharply.', ['N3']),
    ('Revenue was five billion dollars. [P1]', 'Revenue was five billion dollars.', []),
    V9_MONEY_CASES['dollar_vs_peso'],
    V9_MONEY_CASES['cad_vs_dollar'],
    ('Output was 5 million pounds of copper. [P1]', 'output of 5 million pounds of copper', []),
    ('Sales were \u00a35 million. [P1]', 'output of 5 million pounds of copper', []),
    V9_MONEY_CASES['per_share_vs_table'],
    ('Costs fell in 43 states and on a 364-day facility under Level 2. [P1]',
     '(amounts in millions) costs fell in 43 states and on a 364-day facility under Level 2', []),
    ('Cost of revenue was 1,987 in the period. [P1]', '(In millions) Cost of revenue 1,987 1,100', []),
    ('Revenue was 1,234, up from 1,100. [P1]', '(In millions) Revenue 1,234 1,100', []),
    ('Revenue was twenty-five million dollars. [P1]', 'Revenue was five million dollars.', ['N3']),
    ('Revenue was twenty-five million dollars. [P1]', 'Revenue was 25 million dollars.', []),
    ('The case (No. 25-1-16392-0) seeks an unspecified amount. [P1]',
     '(In millions) The case No. 25-1-16392-0 seeks an unspecified amount.', []),
    V9_MONEY_CASES['capital_billion_vs_million'],
    # A bare amount from a scale-declared table passes when its number is cited (v10's N5), and fails N3 when not.
    V9_MONEY_CASES['bare_amount_in_millions_table'],
    V9_MONEY_CASES['millions_amount_in_millions_table'],
    V9_MONEY_CASES['absent_amount_in_millions_table'],
    ('Cost of revenue was 9,876 in the period. [P1]', '(In millions) Cost of revenue 1,234 1,100', ['N3']),
    # A cited percentage, percentage point or basis point does not state an amount in a scale-declared table.
    V9_MONEY_CASES['currency_vs_cited_percent'],
    ('Revenue was 125 in the period. [P1]', '(In millions) Revenue 980 1,100; margin rose 125 basis points', ['N3']),
    ('Revenue was 125 in the period. [P1]', '(In millions) Revenue 980 1,100; margin rose 125 percentage points',
     ['N3']),
    # A scaled amount with no currency needs a cited currency or scale occurrence of its number (or a bare one in a
    # scale-declared table); a rate, a note number, a duration or an undeclared bare number is no support.
    ('Revenue was 12 million in the period. [P1]', 'margin rose 12 basis points in the period', ['N3']),
    ('Revenue was 12 million in the period. [P1]', 'margin rose 12% in the period', ['N3']),
    ('Revenue was 12 million in the period. [P1]', 'see Note 12 for revenue in the period', ['N3']),
    ('Revenue was 12 million in the period. [P1]', 'the contract runs for 12 years', ['N3']),
    ('Revenue was 12 million in the period. [P1]', 'Revenue 12 in the period', ['N3']),
    ('Revenue was 12 million in the period. [P1]', 'Revenue was 12 million in the period', []),
    V9_MONEY_CASES['scaled_vs_cited_currency'],
    ('Revenue was 12 million in the period. [P1]', 'Revenue was 12,000 thousand in the period', ['N3']),
    ('Revenue was 12 million in the period. [P1]', '(In millions) Revenue 12 10', []),
    # After a bare number a single letter is no scale ("Item 1B", "Rule 12b-5", "3M"); a scale word or abbreviation is.
    ('Revenue was 1 billion in the year. [P1]', 'Item 1B. Unresolved Staff Comments: none in the year', ['N3']),
    ('Revenue was 12 billion in the year. [P1]', 'filed under Rule 12b-5 in the year', ['N3']),
    ('Revenue was 3 million in the year. [P1]', 'revenue from 3M products in the year', ['N3']),
    ('Revenue was 12 million in the year. [P1]', 'Revenue ( 12 ) mn in the year', []),
    # v8 false-positive shapes (#1397 Step 0: none is an amount) now pass when the cited text states the numbers.
    ('Expenses rose 29% on the 2025 Long-Term Award. [P1]', 'expenses rose 29% due to the 2025 Long-Term Award', []),
    ('One Big Example Act could raise costs. [P1]', 'the One Big Example Act could raise costs', []),
    ('The loan facility was entered into in September 2026. [P1]', 'entered into in September 2026, the loan facility', []),
    ('Average loans rose 13% for the first nine months of 2025. [P1]', 'loans rose 13% compared with the first nine months of 2025', []),
    ('Shares moved from Level 2 to Level 1 of the hierarchy, with a gain. [P1]', 'transferred from Level 2 to Level 1; a gain', []),
    # Temporal and filing references keep v8's exemption.
    ('Revenue rose 5% in the three months ended June 30, 2026. [P1]', 'Revenue rose 5%.', []),
    ('The status is open in 2026. [P1]', 'The status is open.', []),
    # Uncited numbers still fail.
    ('Revenue rose 7% in the quarter. [P1]', 'Revenue rose 5% in the quarter.', ['N3']),
    ('Margin was 12%. [P1]', 'Margin was 12 percent.', []),
    ('Margin fell 40 basis points. [P1]', 'margin declined by 40 basis points', []),
    ('Margin fell 40 basis points. [P1]', 'margin declined by 40 percentage points', ['N3']),
]


@pytest.mark.parametrize('claim,evidence,rules', V9_CASES)
def test_numeric_v9_verbatim_containment(claim, evidence, rules):
    from stock_mates.research.report_claim_checks import numeric_violations_v11
    assert sorted({v['rule'] for v in numeric_violations_v11(claim, evidence)}) == rules


def test_numeric_v9_direction_rule_fires_only_when_every_cited_occurrence_disagrees():
    from stock_mates.research.report_claim_checks import numeric_violations_v11
    mixed = 'Revenue increased 12% in the quarter, while costs decreased 12%.'
    assert numeric_violations_v11('Costs decreased 12%. [P1]', mixed) == []
    assert numeric_violations_v11('Revenue was up 12%. [P1]', 'a 12% change in revenue') == []


def test_numeric_v9_findings_name_the_offending_quantity():
    from stock_mates.research.report_claim_checks import numeric_findings_v11
    found = numeric_findings_v11(V9_FINDINGS_CLAIM, V9_FINDINGS_PASSAGE)
    assert [(f['rule'], f['token']) for f in found] == [('N3', '7%')]  # the scale mismatch was v10's N5


def test_numeric_v8_is_unchanged_for_its_remaining_callers():
    """The structure-plan check and the cited-component audit keep v8; the writer moved to v9 (#1397)."""
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    assert {v['rule'] for v in numeric_violations_v8(f'{V8_VERBATIM_SENTENCE} [P1]', V8_VERBATIM_SENTENCE)} >= {'N2'}
    assert numeric_violations_v8('Revenue rose 5% in fiscal 2026. [P1]', 'Revenue rose 5%.') == []


def test_the_writer_parse_refuses_an_absent_amount_and_no_longer_a_scale_mismatch():
    """numeric v11: the writer's own parse refuses an amount whose number its cited passage never states (N3); a scale
    mismatch (v10's N5, 0 real errors in 155 hits) passes."""
    import pytest as _p
    from tests.section_writer import parse as section_parse
    from tests.test_report_planner_led_writer import output, package
    with _p.raises(ValueError, match='^writer_numeric_invalid$'):
        section_parse(output(f'{SCALE_BILLION_SENTENCE} [P1]'), context={'needs': [{'id': 'T1'}]},
                      package=package(UNCITED_REVENUE_SENTENCE))
    assert section_parse(output(f'{SCALE_BILLION_SENTENCE} [P1]'), context={'needs': [{'id': 'T1'}]},
                         package=package(SCALE_MILLION_SENTENCE))['claims']
    assert section_parse(output(f'{SCALE_MILLION_SENTENCE} [P1]'), context={'needs': [{'id': 'T1'}]},
                         package=package(SCALE_MILLION_SENTENCE))['claims']
