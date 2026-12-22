"""#1432 B (owner decision "1432 A then B", part A): numeric-claim-policy.v10, a v9 parsing fix that loosens no
matching rule. A currency amount in a tab-split parenthesised cell ("$\t( 0.47 )") reads as the negative it prints,
and "per share" written before an amount marks it per-share on both sides, unless the text before it names a share or
unit count. Not in v10: table-local scale (the filing self-check found prose amounts stated in millions with no
declaration in the chunk's headings, so a declaration still covers the whole cited text), and a scale-table cell
written as "$X million" (decision 4A). numeric-claim-policy.v11 keeps these readings and drops N5, so the
mismatches v10 refused now pass (owner decision "N2/D1 B-only"). Every passage here is made up."""
import pytest

from tests.synthetic_money import V10_MONEY_CASES as CASES


@pytest.mark.parametrize('claim,evidence,rules', CASES)
def test_numeric_v10_parsing_fixes(claim, evidence, rules):
    from stock_mates.research.report_claim_checks import numeric_violations_v11
    assert sorted({v['rule'] for v in numeric_violations_v11(claim, evidence)}) == rules


def test_the_writer_runs_numeric_v11_under_its_policy_name():
    from stock_mates.research import report_claim_checks as checks, report_pool_direct_writer as writer
    assert writer.NUMERIC_POLICY == 'numeric-claim-policy.v11'
    assert writer.numeric_violations_v11 is checks.numeric_violations_v11
    assert not hasattr(checks, 'numeric_violations_v9') and not hasattr(checks, 'numeric_findings_v9')
    assert 'numeric-claim-policy.v11: copy every number' in writer.POOL_PROMPT
    assert not hasattr(checks, 'numeric_violations_v10') and not hasattr(checks, 'numeric_findings_v10')
    assert writer.REPAIR_GUIDANCE_POLICY == 'report-writer-repair-guidance.v4' and 'N5' not in writer.REPAIR_GUIDANCE
