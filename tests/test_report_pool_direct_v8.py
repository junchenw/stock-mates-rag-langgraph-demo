"""Numeric v8 (kept for the structure-plan text and the component audit) and the writer under v9 (#1397): the
forms v8 refused as amounts are accepted when copied verbatim from the cited text."""
from tests.plan_replies import as_context
import json

import pytest

from tests.section_writer import parse as section_parse, section

from tests.model_selection import pool_configuration
from stock_mates.research import report_pool_direct_writer as writer
from tests.test_report_planner_led_writer import output, package
from tests.synthetic_money import AMOUNT_BESIDE_YEAR, YEAR_SHAPED_AMOUNT

WRITER_NUMERIC = 'numeric-claim-policy.v11'  # the writer's numeric policy (#1397 moved the writer from v8 to v9)
POSITIVE = [
    'About 49% of revenue in 2025.',
    'About 49% of 2025 revenue.',
    'About 49 percentage points of revenue in 2025.',
    'About 49 basis points of revenue in 2025.',
    'About 49 percent of the 2025 total revenue.',
    'About 49% of revenue in 2025 compared with prior results.',
]
NEGATIVE = [
    (f'Revenue was {AMOUNT_BESIDE_YEAR} in 2025.', 'N1'),
    ('49% of revenue, or USD 49, in 2025.', 'N2'),
    ('49% of 2025 revenue, or 3 billion.', 'N2'),
    *[(f'About 49% of revenue in 2025 {scale}.', 'N2') for scale in ('bn', 'mn', 'MM', 'k')],
    (f'49% of revenue, or {YEAR_SHAPED_AMOUNT}.', 'N2'),
    *[(f'49% of revenue in 2025 {currency}.', 'N2')
      for currency in ('dollars', 'bucks', 'grand', 'quid', 'rand', 'Rs.', 'won', 'cash')],
    ('Revenue was 2025, up 49%.', 'N2'),
    ('Revenue grew 49% by 2025.', 'N2'),
    ('Fees rose 49% to 2025 fees.', 'N2'),
    ('Cash rose 49% to 2025 cash.', 'N2'),
    ('3x 2025 revenue.', 'N2'),
    ('About 49% of revenue in 2025, with 3 customers.', 'N2'),
    ('About 49% of revenue in 2025, or 0.49 of sales.', 'N2'),
    ('About 49% of revenue in 2025, with three customers.', 'N2'),
]


def check(text, evidence=None):
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    return numeric_violations_v8(text, text if evidence is None else evidence)


def parse(text, evidence=None, policy=WRITER_NUMERIC):
    return section_parse(output(text + ' [P1]'),
        context={'needs': [{'id': 'T1'}]},
        package=package(text if evidence is None else evidence), numeric_policy=policy)


@pytest.mark.parametrize('text', POSITIVE)
def test_percent_year_reproduction(text):
    assert check(text) == []
    assert parse(text)['claims']


def test_explicit_fiscal_percent_parity():
    text = '49 percent of revenue in fiscal 2025.'
    assert check(text) == []
    assert parse(text)['claims']


@pytest.mark.parametrize('text,rule', NEGATIVE)
def test_monetary_controls(text, rule):
    assert rule in {v['rule'] for v in check(text)}
    assert parse(text)['claims']  # v9 (owner decision D5): a verbatim copy of the cited text is accepted


@pytest.mark.parametrize('text,evidence', [
    ('49% of 2025 revenue.', '2025 revenue.'),
    ('49% of 2025 revenue.', '49% of revenue.'),
])
def test_cited_percent_and_attributive_year_require_tokens(text, evidence):
    assert 'N3' in {v['rule'] for v in check(text, evidence)}
    with pytest.raises(ValueError, match='^writer_numeric_invalid$'):
        parse(text, evidence)


def test_temporal_year_does_not_require_evidence():
    text = 'About 49% of revenue in 2025.'
    assert check(text, 'About 49% of revenue.') == []
    assert parse(text, 'About 49% of revenue.')['claims']


def test_frozen_tables_and_percent_appended_amounts():
    from tests.test_report_pool_direct_v7 import PROBES, VERB_PROBES, V5_MONETARY, R4
    from tests.test_report_pool_direct_v7_addendum import MONETARY, TEMPORAL
    v4 = ['The fee was USD at least 2026.', 'The fee was USD at most 2026.',
          'The fee was USD up to 2026.', 'The company paid 2026.',
          'The price amounted to 2026.', 'The fee was $ FY1800.',
          'The fee was $ FY2100.', 'five million dollars',
          'The fee was USD twenty.', 'The fee was USD 2026.']
    texts = [text for text, _ in PROBES + VERB_PROBES] + MONETARY + TEMPORAL + V5_MONETARY + R4 + v4
    for text in TEMPORAL:
        assert check(text) == [], text
    for text in MONETARY + V5_MONETARY + R4 + v4:
        assert 'N2' in {v['rule'] for v in check(text)}, text
    for text in texts:
        if text in MONETARY + V5_MONETARY + R4 + v4 or text in [t for t, accepted in PROBES + VERB_PROBES if not accepted]:
            variant = text.rstrip('.') + ', up 49%.'
            assert 'N2' in {v['rule'] for v in check(variant)}, variant


def test_request_policy_and_guidance_seams():
    from tests.test_report_pool_direct import direct
    brief, supplied = direct()
    kwargs = dict(context=as_context(brief,supplied), package=supplied, configuration=pool_configuration(),
                  **{k: v for k, v in section().items() if k != 'numeric_policy'})
    messages, _, _ = writer.pool_writer_request(**kwargs, numeric_policy=WRITER_NUMERIC)
    assert 'percentage points' in messages[0].content and 'scale word' in messages[0].content
    messages, _, _ = writer.pool_writer_request(**kwargs, numeric_policy=WRITER_NUMERIC)
    assert 'repair_guidance' not in json.loads(messages[-1].content)
    # #1185: numeric v7 and repair guidance v1 are retired; #1397: v8 is retired for the writer.
    for policy in ('unknown', 'numeric-claim-policy.v7', 'numeric-claim-policy.v8'):
        with pytest.raises(ValueError, match='^writer_numeric_policy_invalid$'):
            writer.pool_writer_request(**kwargs, numeric_policy=policy)
        with pytest.raises(ValueError, match='^writer_numeric_policy_invalid$'):
            parse('Qualitative source.', policy=policy)
    with pytest.raises(ValueError, match='^writer_repair_code_invalid$'):
        writer.pool_writer_request(**kwargs, numeric_policy=WRITER_NUMERIC, repair_code='writer_numeric_invalid',
                                   repair_guidance_policy='report-writer-repair-guidance.v2')
    _, _, legacy = writer.pool_writer_request(**kwargs, numeric_policy=WRITER_NUMERIC, repair_code='writer_numeric_invalid')
    messages, _, guided = writer.pool_writer_request(**kwargs, numeric_policy=WRITER_NUMERIC,
        repair_code='writer_numeric_invalid', repair_guidance_policy=writer.REPAIR_GUIDANCE_POLICY)
    assert 0 < len(guided) - len(legacy) <= 512
    assert json.loads(messages[-1].content)['repair_guidance'] == writer.REPAIR_GUIDANCE
    with pytest.raises(ValueError, match='^writer_repair_code_invalid$'):
        writer.pool_writer_request(**kwargs, numeric_policy=WRITER_NUMERIC,
            repair_guidance_policy=writer.REPAIR_GUIDANCE_POLICY)


def test_percent_year_default_report_saves_gets_and_reopens_source_free(tmp_path, monkeypatch):
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    from tests.test_report_adaptive_sections import run_adaptive
    from tests.test_report_section_plan import candidate_output
    from tests.test_report_source_first import _filing, _v6_annual
    from tests.test_report_pool_direct_v7_addendum import fresh_reopen
    source = _v6_annual(_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>About 49% of revenue.</p>'))
    text = 'About 49% of revenue in 2025'
    output = candidate_output()
    output['claims'][0]['text'] = text + ' [P1]'
    receipt, _, directory = run_adaptive(tmp_path, output=output, source=source)
    before = next(directory.glob('*.json')).read_bytes()
    assert writer.NUMERIC_POLICY == receipt.record['numeric_policy'] == WRITER_NUMERIC
    assert len(receipt.record['writer_attempts']) == 1
    assert receipt.record['withholding']['items'] == []
    assert receipt.record['status_freshness']
    answer = receipt.record['saved_report']['root_answer']
    assert text + ' [P1]' in answer['answer_text']
    lines = receipt.record['report']['financials']['lines']
    assert len(lines) == 2
    assert all(line in answer['answer_text'] for line in lines)
    cited = {c['citation_id'] for c in answer['citations']}
    assert 'P1' in cited
    assert {c['citation_id'] for c in receipt.record['report']['financials']['evidence']} <= cited
    assert planner_led_report_view(receipt).schema_version == 'company-report-view.v2'
    assert load_planner_receipt(next(directory.glob('*.json'))) == receipt
    fresh_reopen(directory, receipt.receipt_digest)
    assert next(directory.glob('*.json')).read_bytes() == before
