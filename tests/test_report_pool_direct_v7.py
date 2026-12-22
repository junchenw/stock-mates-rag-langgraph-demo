"""Frozen prospective numeric outcomes; historical policy meanings stay separate."""

import pytest

from tests.section_writer import parse as section_parse

from tests.test_report_planner_led_writer import output, package



# Frozen v5 and v6 bypass tables, kept after their parsers were retired (#1052).
V5_MONETARY=['The fee was USD, exactly 2026.','The asset was purchased for 2026.','The company agreed to 2026 $.','Compensation was 2026.','A loss of 2026 was recorded.','USD exactly 2026.',
 'The fee was USD precisely 2026.','The consideration, after adjustments, was exactly FY2026 Q2.',
 'Income was approximately 2026-04-01.','The salary was Item 7.',
 'The dividend was Form 10-Q.','Proceeds were 0000999003-26-000123.',
 'USD exactly twenty.','Compensation was twenty.',
 'In 2026, all employees received compensation of 2026.',
 'In 2026, the fee was USD exactly 2026.']
R4=['Compensation was, in aggregate, 2026.','Revenue was, in total, 2026.','Compensation equaled 2026.','Revenue came in at 2026.','Revenue rose to 2026.','The price was set at 2026.','Total compensation: 2026.']


# The independent review's 23 probes, with expectations fixed before v7 code.
# Evidence contains the sentence in this table; N1/N2 still reject amounts.
PROBES = [
    ('Compensation was set at 2026.', False),
    ('USD roughly, 2026.', False),
    ('The fee was USD, exactly 2026.', False),
    ('Revenue came in at 2026.', False),
    ('Total compensation: 2026.', False),
    ('Compensation increased in fiscal 2026.', True),
    ('Revenue increased during the second quarter of 2026.', True),
    ('The company expects revenue growth by 2027.', False),
    ('Revenue increased in FY2026 Q2.', True),
    ('Compensation increased in 2026.', True),
    ('Revenue increased in the fiscal year ended June 30, 2026.', True),
    ('Compensation increased during the year ended December 31, 2026.', True),
    ('Cash was used to acquire 3 businesses.', True),
    ('The company used cash to acquire 3 businesses.', True),
    ('Revenue increased as 3 new customers joined.', True),
    ('Revenue growth was driven by 3 acquisitions.', True),
    ('Revenue mix diversified while 120 missions were launched.', True),
    ('The company raised 120 cattle.', True),
    ('KZT supplied 120 processors.', True),
    ('The fee was 2026 dollars.', False),
    ('The company paid USD, roughly, 2026.', False),
    ('The fee was set at 2026.', False),
    ('Compensation equaled twenty.', False),
    ('fiscal 2026', True),
    ('fiscal year ended June 30, 2026', True),
    ('year ended December 31, 2026', True),
    ('second quarter of 2026', True),
    ('acquire 3 businesses', True),
]


# Review addendum: inherited amount-bearing verbs must survive year stripping.
VERB_PROBES = [
    ('The company paid 2026.', False),
    ('The company spent 2026.', False),
    ('The company charged 2026.', False),
    ('The company paid FY2026.', False),
    ('The company paid 2026 employees.', True),
    ('The company paid in fiscal 2026.', True),
]


@pytest.mark.parametrize('noun', ['employees', 'customers'])
@pytest.mark.parametrize('cited', [False, True])
def test_year_shaped_count_requires_cited_numeric_token(noun, cited):
    text = f'The company has 2026 {noun}.'
    args = dict(context={'needs': [{'id': 'T1'}]},
                package=package(text if cited else 'No count supplied.'))
    if cited:
        assert section_parse(output(text + ' [P1]'), **args)['claims']
    else:
        with pytest.raises(ValueError, match='writer_numeric_invalid'):
            section_parse(output(text + ' [P1]'), **args)


def test_v7_rejects_all_retained_v4_v5_v6_bypass_cases():
    v4 = ['The fee was USD at least 2026.', 'The fee was USD at most 2026.',
          'The fee was USD up to 2026.', 'The company paid 2026.',
          'The price amounted to 2026.', 'The fee was $ FY1800.',
          'The fee was $ FY2100.', 'five million dollars',
          'The fee was USD twenty.', 'The fee was USD 2026.']
    # #1397: numeric v8 still refuses them; the writer (v9) accepts a verbatim copy of its cited text.
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    for text in v4 + V5_MONETARY + R4:
        assert numeric_violations_v8(text, text), text


@pytest.mark.parametrize('limitation', ['', '   ', 'x' * 2001])
def test_a_blank_or_overlong_writer_limitation_is_a_schema_failure(limitation):
    with pytest.raises(ValueError, match='^writer_schema_invalid$'):
        section_parse(output('Qualitative source. [P1]', limitations=[limitation]),
                      context={'needs': [{'id': 'T1'}]}, package=package())


@pytest.mark.parametrize('duplicate', ['root', 'claim'])
def test_pool_writer_rejects_duplicate_json_keys(duplicate):
    raw = output('Qualitative source. [P1]')
    if duplicate == 'root':
        raw = raw[:-1] + ', "claims": []}'
    else:
        raw = raw.replace('"text":', '"text":"Hidden assertion", "text":')
    with pytest.raises(ValueError, match='writer_schema_invalid'):
        section_parse(raw, context={'needs': [{'id': 'T1'}]}, package=package())
