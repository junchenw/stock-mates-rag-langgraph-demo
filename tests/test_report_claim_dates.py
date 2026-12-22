"""report-claim-dates.v2 (D1, owner decision "N2/D1 B-only"): a claim may not state a calendar day its cited
passages never write. v1 (#1115) checked every full date and was right on 1 of 79 sampled hits; v2 keeps the one
shape that caught real errors at more than one issuer, an invented non-month-end day."""
import json

import pytest

Q = dict(body='Quarterly report body.', context='', form='10-Q', report_date='2026-06-30')
EIGHT_K = dict(body='Current report body.', context='', form='8-K', report_date='2026-06-30')
WEEKS = dict(body='Quarterly report body.', context='', form='10-Q', report_date='2026-08-28')  # a 52/53-week filer


def row(body, form='10-K', report_date='2025-12-31'):
    return dict(body=body, context='', form=form, report_date=report_date)


CASES = [
    # A day of the month the cited text states, in any form and with or without its year, is supported.
    ('On July 2, 2026, the court ruled.', [row('On July 2, 2026, the court ruled.')], True),
    ('On July 2, 2026, the court ruled.', [row('On July 2 the court ruled.')], True),
    ('On July 2, 2026, the court ruled.', [row('On 2 July the court ruled.')], True),
    ('On July 2, 2026, the court ruled.', [row('On July 2nd the court ruled.')], True),
    ('On July 2, 2026, the court ruled.', [row('On Jul. 2 the court ruled.')], True),
    ('On July 2, 2026, the court ruled.', [row('Ruling dated 2026-07-02.')], True),
    ('On July 2, 2026, the court ruled.', [row('Ruling dated 7/2/2026.')], True),
    ('On Sept. 14, 2026, the court ruled.', [row('On September 14 the court ruled.')], True),
    ('On 14 September 2026, the court ruled.', [row('On Sept 14 the court ruled.')], True),
    # An invented day fails: the month alone, another day or another month is no support.
    ('On July 2, 2026, the court ruled.', [row('In July 2026 the court ruled.')], False),
    ('On July 2, 2026, the court ruled.', [row('The Q2 July 2026 update said the court ruled.')], False),
    ('On July 2, 2026, the court ruled.', [row('On July 20, 2026, the court ruled.')], False),
    ('On July 2, 2026, the court ruled.', [row('On June 2, 2026, the court ruled.')], False),
    ('As of February 13, 2026, the roster listed two officers.', [row('The roster lists two officers.')], False),
    ('The later quarterly report states approval was received on July 9, 2026.', [Q], False),
    # A date that is no calendar date always fails.
    ('As of September 31, 2026, cash rose.', [row('As of September 31, 2026, cash rose.')], False),
    ('As of June 31, 2026, cash rose.', [row('Cash rose.')], False),
    # A month-end is not checked: period ends, comparison periods and status dates pass (v1's 78 false positives).
    ('As of June 30, 2026, cash rose.', [row('Cash rose.')], True),
    ('For the three months ended June 30, 2026, compared with the three months ended June 30, 2025, revenue rose.',
     [Q], True),
    ('The June 30, 2026 Form 8-K describes a recast.', [Q], True),
    ('As of February 28, 2026, cash rose.', [row('Cash rose.')], True),
    ('As of February 29, 2028, cash rose.', [row('Cash rose.')], True),
    ('As of February 28, 2028, cash rose.', [row('Cash rose.')], False),
    # A 52/53-week fiscal calendar: a cited filing's period end, and that date less 52 or 53 weeks, pass.
    ('As of August 28, 2026, recurring revenue grew.', [WEEKS], True),
    ('The rate was lower in the three months ended August 29, 2025.', [WEEKS], True),
    ('The rate was lower in the three months ended August 22, 2025.', [WEEKS], True),
    ('The rate was lower in the three months ended August 28, 2025.', [WEEKS], False),
    ('On June 1, 2026, the plan began.', [EIGHT_K], False),
    # Not checked: month-year, quarter and fiscal labels.
    ('Since February 2014 and in the third quarter of 2026 and fiscal 2026, sales grew.', [row('Sales grew.')], True),
]


@pytest.mark.parametrize('text,rows,grounded', CASES)
def test_claim_dates_fail_only_on_an_invented_day(text, rows, grounded):
    from stock_mates.research.report_claim_dates import POLICY, date_findings, date_violations
    assert POLICY == 'report-claim-dates.v2'
    assert (not date_findings(text + ' [P1]', rows)) is grounded
    assert date_violations(text, rows) == ([] if grounded else [{'rule': 'D1', 'reason': 'claim_date_not_in_cited_text'}])


def test_findings_name_each_invented_day_in_sentence_order():
    from stock_mates.research.report_claim_dates import date_findings
    text = 'Revenue rose as of June 30, 2026. The court ruled on July 2, 2026 and on September 31, 2026. [P1]'
    assert date_findings(text, [row('Revenue rose.')]) == [
        {'sentence': 'The court ruled on July 2, 2026 and on September 31, 2026.', 'date': '2026-07-02'},
        {'sentence': 'The court ruled on July 2, 2026 and on September 31, 2026.', 'date': 'September 31, 2026'}]


def test_repair_withholds_or_shortens_date_claims():
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    from stock_mates.research.report_pool_direct_writer import (
        parse_pool_writer, numeric_repair_items, _extension_valid, NumericRepairItem,
        NUMERIC_REPAIR_POLICY)
    from tests.test_report_section_plan import candidate_output
    from tests.test_report_writer_completeness import writer_args
    args = writer_args()
    base = expand_candidates(args['package']['passages'])[0]
    body = 'Enterprise software contracts renew annually. As of the date of this Form 10-Q, the brand had no products.'
    args['package']['passages'] = factor_candidates([{**base, 'id': 'P1', 'body': body, 'context': '',
                                                     'form': '10-Q', 'report_date': '2026-06-30'}])
    initial = candidate_output()
    dated = 'On July 2, 2026, the brand had no products.'
    initial['limitations'] = [f'{dated} [P1]']  # limitations keep the plain numeric check
    initial['claims'] += [{**initial['claims'][0], 'text': f'{dated} [P1]'},
                          {**initial['claims'][0], 'text': f'Enterprise software contracts renew annually. {dated} [P1]'}]
    text = json.dumps(initial)
    with pytest.raises(ValueError, match='writer_numeric_invalid'):
        parse_pool_writer(text, **args, repair_policy=NUMERIC_REPAIR_POLICY)
    items = numeric_repair_items(text, **args, repair_policy=NUMERIC_REPAIR_POLICY)['items']
    dates = [i for i in items if i['violations'][0]['rule'] == 'D1']
    assert [i['ordinal'] for i in dates] == [2, 3]
    assert all(i['dates'] == [{'sentence': dated, 'date': '2026-07-02'}] and 'grounding' not in i and 'absent_tokens' not in i
               for i in dates)
    patch = json.dumps({'items': [*({'kind': i['kind'], 'ordinal': i['ordinal'], 'text': None, 'citation_ids': []}
                                    for i in items if i['ordinal'] != 3),
                                  {'kind': 'claim', 'ordinal': 3, 'text': initial['claims'][2]['text'], 'citation_ids': ['P1']}]})
    result = parse_pool_writer(patch, **args, repair_policy=NUMERIC_REPAIR_POLICY, initial_response=text, allow_withholding=True)
    assert result['withholding']['dates'] == 'report-claim-dates.v2' and result['limitations'] == [f'{dated} [P1]']
    assert [c['text'] for c in result['claims']][-1] == 'Enterprise software contracts renew annually. [P1]'
    assert sorted((i['ordinal'], bool(i.get('partial'))) for i in result['withholding']['items']
                  if i['violations'][-1]['rule'] == 'D1') == [(2, False), (3, True)]
    # An audit extension may not add an ungrounded date.
    old = {**initial['claims'][0], 'text': 'Enterprise software contracts renew annually. [P1]'}
    extended = NumericRepairItem(kind='claim', ordinal=1, text=f'Enterprise software contracts renew annually. {dated} [P1]',
                                 citation_ids=['P1'])
    assert not _extension_valid(old, extended, args['package'], repair_policy=NUMERIC_REPAIR_POLICY)


def test_the_report_as_of_block_never_grounds_a_claim():
    """#1129 Q15: the payload's as-of date and figures period are not evidence; only cited passages ground a date."""
    from stock_mates.research.report_claim_dates import date_violations
    rows = [row('The company reports two segments.', form='10-Q', report_date='2026-09-30')]
    assert date_violations('As of October 9, 2026, the company reports two segments.', rows) == [
        {'rule': 'D1', 'reason': 'claim_date_not_in_cited_text'}]
    assert date_violations('On October 9, 2026, the company reported two segments.', [EIGHT_K]) == [
        {'rule': 'D1', 'reason': 'claim_date_not_in_cited_text'}]
