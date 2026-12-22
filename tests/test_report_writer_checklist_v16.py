"""#1432 B (owner item 4): report-writer-specifics.v16, the smallest checklist change for the #1398 gate-2 first-draft
failures. Under numeric v10 a bare cell of a scale-declared table has no verbatim form, so the checklist stops inviting
"$X million" for it; a table's comparison period is named by its own heading; a per-share amount keeps its $ and sign;
an uncited limitation holds no digit. Numeric v11 and dates v2 no longer refuse the scale and month-end forms it warns
about (owner decision "N2/D1 B-only"); the checklist keeps them as writing guidance (guards below)."""
import pytest

from tests.synthetic_money import V16_CHECK_CASES


def test_v16_checklist_states_the_three_rules_and_drops_the_scale_word_invitation():
    from stock_mates.research import report_pool_direct_writer as writer
    assert writer.WRITER_SPECIFICS_POLICY == 'report-writer-specifics.v17'
    checklist = writer.NUMERIC_CHECKLIST
    assert 'never write a table cell as an amount without the scale word' not in checklist
    assert 'never write such a cell as an amount, with or without a scale word' in checklist
    assert "keep a per-share amount's $ and sign as printed" in checklist
    assert "a table's comparison period by the table's own heading" in checklist
    assert 'other than a per-share amount' in checklist
    assert 'A limitation that cites no passage holds no count or amount' in checklist


@pytest.mark.parametrize('claim,evidence,rules', V16_CHECK_CASES)
def test_the_checks_beside_the_checklist(claim, evidence, rules):
    """Guard: v16 is wording only; numeric v11 and dates v2 accept what the checklist recommends and refuse only an
    invented day among the forms it warns about."""
    from stock_mates.research.report_claim_checks import date_violations, numeric_violations_v11
    rows = [{'body': evidence, 'context': ''}]
    found = [*numeric_violations_v11(claim, evidence), *date_violations(claim, rows)]
    assert sorted({v['rule'] for v in found}) == rules


def test_an_uncited_limitation_keeps_a_period_and_loses_a_count():
    from stock_mates.research.report_claim_checks import numeric_violations_v11
    assert numeric_violations_v11('The filings reviewed cover the period ended June 30, 2026.', '') == []
    assert numeric_violations_v11('Three filings were reviewed: 3 of them quarterly.', '')
