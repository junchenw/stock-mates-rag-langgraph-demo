"""Made-up money amounts for tests (#1379, owner decision G-b).

This is the only test file that may carry dollar amounts: the CLI-only demo export fails on a `$` followed by a digit
anywhere else it ships. Every amount here is invented, and each was checked against the retained development filing
text, which contains none of them, except PROMOTED_AMOUNT: a rounding promotion always reads one-point-zero of the
next scale. Reports show cost and usage as tokens, never dollars; these amounts test how money in filings and claims
is checked, parsed and formatted.

The numeric v9 and v10 probes and the v16 checklist guards at the end are the exception to that check: they are
generic made-up amounts (1.2 billion, 45 million, per-share and table cells) that test how currency, scale and sign
are read, and they describe no issuer. So are the meaning-check amounts (#1463): round amounts of an invented
figure fixture, three of which retained filings also print by coincidence.
"""

# An uncited revenue amount: the numeric checks must catch it, and it must not reach the saved report.
UNCITED_REVENUE = '$283.6 million'
UNCITED_REVENUE_TOKEN = UNCITED_REVENUE.split()[0]
UNCITED_REVENUE_SENTENCE = f'Revenue was {UNCITED_REVENUE}.'
UNCITED_REVENUE_CLAIM = f'{UNCITED_REVENUE_SENTENCE} [P1]'
MONEY_SECTION_TITLE = f'Revenue of {UNCITED_REVENUE}'

METRIC_AMOUNT = '$137.9 million'  # a key-metric claim that carries money
VERBATIM_DEBT_SENTENCE = 'Debt was $146.3 million.'  # a claim equal to its passage
NET_SALES_AMOUNT = '$8.37 billion'  # money beside a cited percentage
SPACED_LOSS_AMOUNT = '$ 6.73 million'  # a notes-table amount with a space after the sign
SMALL_AMOUNT = '$6.47'  # a money token inside a claim sentence
TABLE_CELL_AMOUNT = '$13.71'  # a table cell that must survive chunking
FURNITURE_ROW_AMOUNT = '$17.86'  # a figure that keeps a footer-shaped row from being page furniture
AMOUNT_BESIDE_YEAR = '$47.36'  # money next to a year in one sentence
YEAR_SHAPED_AMOUNT = '$2031'  # money written like a year

# The CLI money formatter (render.compact_value): (raw value, unit, compact text), mirrored by the web's tests.
PROMOTED_AMOUNT = '$1.00B'  # 999.95 million rounds half-up into the next scale
COMPACT_MONEY_CASES = (
    ('2345000000000', 'USD', '$2.35T'),
    ('7364000000', 'USD', '$7.36B'),  # below ten units: two decimals, so at least three significant figures
    ('9996000000', 'USD', '$10.0B'),
    ('9994000', 'USD', '$9.99M'),  # rounding reaches ten: back to one decimal
    ('-3400000', 'USD', '−$3.40M'),
    ('84567890123', 'USD', '$84.6B'),
    ('437150000', 'USD', '$437.2M'),
    ('999950000', 'USD', PROMOTED_AMOUNT),
    ('638350000', 'USD', '$638.4M'),
    ('-723900000', 'USD', '−$723.9M'),
)
# A derived free-cash-flow line, raw and compact: 861.3 million less 638.4 million.
FREE_CASH_FLOW_RAW = ('222900000', '861300000', '638400000')
FREE_CASH_FLOW_COMPACT = ('$222.9M', '$861.3M', '$638.4M')
RENDERED_RAW_AMOUNT, RENDERED_COMPACT_AMOUNT = '286700000', '$286.7M'  # injected into a rendered report line

# Numeric v9 probes (#1397, test_report_claim_checks): (claim, cited text, rules v11 reports), in V9_CASES order.
# v11 drops v9/v10's N5, so currency, scale and sign mismatches pass; a number the cited text never states fails N3.
V9_MONEY_CASES = {
    'verbatim_millions': ('Revenue was $1,234 million in the quarter. [P1]', 'Revenue of $1,234 million rose 5% in the quarter.', []),
    'verbatim_billions': ('Backlog reached $4.5 billion. [P1]', 'backlog of $4.5 billion at quarter end', []),
    'currency_vs_share_count': ('Revenue was $500 million. [P1]', 'The company repurchased 500 million shares.', []),
    'scale_vs_percent': ('Revenue grew to $1.2B. [P1]', 'Revenue grew 1.2% in the year.', ['N3']),
    'billion_vs_million': ('Sales were $1.2 billion. [P1]', 'Sales were $1.2 million.', []),
    'b_equals_billion': ('Sales were $1.2B. [P1]', 'Sales were $1.2 billion.', []),
    'euro_vs_dollar': ('Sales were €1.2 billion. [P1]', 'Sales were $1.2 billion.', []),
    'negative_vs_income': ('The segment lost $(45) million. [P1]', 'Segment income was $45 million.', []),
    'income_vs_negative': ('The company recorded income of $45 million. [P1]', 'Other expense was $(45) million.', []),
    'loss_matches_negative': ('The company recorded a loss of $45 million. [P1]', 'Other expense was $(45) million.', []),
    'loss_matches_paren_negative': ('The company recorded a loss of $45 million. [P1]', 'Other expense was ($45) million.', []),
    'shares_vs_notes': ('The company issued 500 million shares. [P1]', 'The company issued $500 million of notes.', []),
    'bare_vs_currency': ('Proceeds were 45 in the quarter. [P1]', 'Proceeds were $45 in the quarter.', ['N3']),
    'stores_beside_cash': ('The company has 45 stores. [P1]', 'It has 45 stores and $45 of cash.', []),
    'per_share_spaced': ('The dividend rate is $4.44 per share. [P1]', '(In millions, except per share) The dividend rate is $ 4.44 per share.', []),
    'exercise_price_spaced': ('Options had an exercise price of $12.50 per share. [P1]', 'in thousands; options priced at $ 12.50 per share', []),
    'dollar_vs_peso': ('Sales were $1.2 billion. [P1]', 'Sales were \u20b11.2 billion.', []),
    'cad_vs_dollar': ('Sales were 1.2 billion Canadian dollars. [P1]', 'Sales were $1.2 billion.', []),
    'per_share_vs_table': ('Revenue was $1,234 per share. [P1]', '(In millions) Revenue $ 1,234', []),
    'capital_billion_vs_million': ('Sales were $1.2 Billion. [P1]', 'Sales were $1.2 million.', []),
    'bare_amount_in_millions_table': ('Revenue was $1,234. [P1]', '(In millions) Revenue $ 1,234 $ 1,100', []),
    'millions_amount_in_millions_table': ('Revenue was $1,234 million. [P1]', '(In millions) Revenue $ 1,234 $ 1,100', []),
    'absent_amount_in_millions_table': ('Revenue was $9,876. [P1]', '(In millions) Revenue $ 1,234 $ 1,100', ['N3']),
    # v11 N3 probes in the same list: a cited percentage states no amount, and a cited currency amount supports the
    # same scaled amount written without its currency.
    'currency_vs_cited_percent': ('Operating income was $12 in the period. [P1]', '(In millions) operating margin rose 12% in the period', ['N3']),
    'scaled_vs_cited_currency': ('Revenue was 12 million in the period. [P1]', 'Revenue was $12 million in the period', []),
}
V9_FINDINGS_CLAIM, V9_FINDINGS_PASSAGE = 'Sales were $1.2 billion and rose 7%. [P1]', 'Sales were $1.2 million and rose 5%.'
V8_VERBATIM_SENTENCE = 'Revenue was $5 million.'  # numeric v8 still flags a verbatim amount (N2)
SCALE_BILLION_SENTENCE, SCALE_MILLION_SENTENCE = 'Sales were $1.2 billion.', 'Sales were $1.2 million.'

# Meaning-check amounts (#1463, test_report_claim_semantics and test_report_analysis): the invented figure fixture's
# quarter revenue, prior-year revenue and segment revenue, and a nine-month amount, as a claim writes them.
MEANING_REVENUE = '$39.0 billion'
MEANING_PRIOR_REVENUE = '$40.0 billion'
MEANING_SEGMENT_REVENUE = '$25.0 billion'
MEANING_NINE_MONTH_AMOUNT = '$2.10 billion'

# Numeric v10 probes (#1432 B, test_report_numeric_v10): (claim, cited text, rules v11 reports). Generic made-up
# per-share and table amounts that test how a tab-split cell, its sign and a per-share label are read. v10 refused
# the mismatches under N5, which v11 drops: they now pass.
V10_HEADING = '\nHEADING\t(in millions, except per share data)'
V10_PER_SHARE_ROW = 'Net loss per share-basic and diluted\t$\t( 0.47 )\t$\t( 0.19 )' + V10_HEADING
V10_EPS_TABLE = 'Revenue\t$\t28,410\t$\t27,950\nDiluted earnings per share\t$\t1.83\t$\t1.41' + V10_HEADING
V10_FEE_PASSAGE = ('Membership\n\nOur annual fee is $85 for each household.\n\n'
                   'Members at year end were as follows (in thousands):\n\nPaid members\t61,200\t58,900\n'
                   'Fees\t$\t4,830\t$\t4,610')

V10_MONEY_CASES = [
    # (a) the tab-split parenthesised per-share cell is a negative dollar amount; "per share" before it counts.
    ('Net loss per share, basic and diluted, was $(0.47) for the quarter. [P1]', V10_PER_SHARE_ROW, []),
    ('Net loss per share was $(0.47) for the quarter and $(0.19) a year earlier. [P1]', V10_PER_SHARE_ROW, []),
    ('Diluted earnings per share were $1.83 in the quarter. [P1]', V10_EPS_TABLE, []),
    # ...and what it must still match: the currency (R1), the sign, the row (a per-share phrase is no scale escape).
    ('Net loss per share was (0.47) for the quarter. [P1]', V10_PER_SHARE_ROW, []),
    ('Earnings per share were $0.47 for the quarter. [P1]', V10_PER_SHARE_ROW, []),
    ('Earnings per share rose and revenue was $28,410 in the quarter. [P1]', V10_EPS_TABLE, []),
    ('Earnings per share and revenue of $28,410 rose. [P1]',
     '(In millions, except per share data) Revenue $ 28,410 $ 27,950 Diluted earnings per share $ 1.83', []),
    ('Earnings per share and revenue of $28,410 rose. [P1]',
     '(In millions, except share and per share data) Revenue $ 28,410 $ 27,950', []),
    ('Diluted earnings per share were $1.41 in the quarter. [P1]',
     'Revenue\t$\t1.41\t$\t27,950\nDiluted earnings per share\t$\t1.83' + V10_HEADING, []),
    # A share count is not per-share because its row label ends in "per share"; a bare spaced cell keeps v9's reading.
    ('Shares used to compute diluted net income per share were 406.6 in the quarter. [P1]',
     'Shares used to compute diluted net income per share\t406.6\t401.2' + V10_HEADING, []),
    ('Other items were (141) in the period. [P1]', 'Other items\t( 141 )\t( 120 )' + V10_HEADING, []),
    ('Net loss per share was $(0.47) for the quarter. [P1]',
     'Weighted average shares used in per share amounts\t$\t( 0.47 )' + V10_HEADING, []),
    ('Shares used in computing net loss per share were $406.6 in the quarter. [P1]',
     'Net loss per share\t$\t406.6' + V10_HEADING, []),
    # A row label is the text before a tab-split row's first cell, never a flattened prose prefix.
    ('Earnings per share and net income of $5,000 rose. [P1]',
     'Net Income Per Share Overview. The table follows (in millions). Net income $ 5,000 $ 4,000', []),
    # A spaced parenthesis without a currency sign keeps v9's reading, scale and percent words after it included.
    ('Other charges were 5 million in the year. [P1]', 'Other charges ( 5 ) million in the year.', []),
    ('The rate was 12% in the year. [P1]', 'The rate was ( 12 ) percent in the year.', ['N3']),
    # A declaration anywhere in the cited text still covers it, prose before a later table caption included.
    ('The annual fee is $85 for each household. [P1]', V10_FEE_PASSAGE, []),
    ('Fees were $4,830 in the year. [P1]', V10_FEE_PASSAGE, []),
    ('Net sales were $91,450 in the year. [P1]', 'Net sales increased 8% to $91,450, driven by volume.' + V10_HEADING,
     []),
    # Unchanged by v10 (decision 4A): a scale-table cell written with the scale word is not verbatim.
    ('Fees were $4,830 million in the year. [P1]', V10_FEE_PASSAGE, []),
]

# Writer checklist v16 guards (#1432 B, test_report_writer_checklist_v16): (claim, cited text, rules v11 and the date
# check v2 report). Made-up table amounts that test the forms the checklist warns about and recommends.
V16_TABLE = 'Fees\t$\t4,830\t$\t4,610\nHEADING\t(in millions)'
V16_PRIOR = 'Revenue fell in the three months ended June 30, 2026 compared with the same period of the prior year.'
V16_HEADED = 'Three months ended June 30, 2026 and 2025\nRevenue\t$\t1,250\t$\t1,310\nHEADING\t(in millions)'
V16_CHECK_CASES = [
    # Warned against by rules (3) and (5), refused by numeric v10 (N5) and dates v1, accepted by v11 and dates v2.
    ('Fees were $4,830 million in the year. [P1]', V16_TABLE, []),
    ('Fees were $4,830 in the year. [P1]', V16_TABLE, []),
    ('Revenue for the three months ended June 30, 2025 was lower. [P1]', V16_PRIOR, []),
    ('Revenue for the three months ended June 3, 2025 was lower. [P1]', V16_PRIOR, ['D1']),
    # Accepted, as the checklist recommends.
    ('Fees rose to $1.2 million in the year. [P1]', 'Fees rose to $1.2 million in the year.\n' + V16_TABLE, []),
    ('Revenue was lower in the three months ended June 30, 2026 and 2025. [P1]', V16_HEADED, []),
    ('Revenue was lower in the same period of the prior year. [P1]', V16_PRIOR, []),
]

# Plain made-up amounts for the scale tests (#1567, #1571, structural headings): invented and shared, so no test file
# types a dollar sign beside a digit. Each name is its digits.
AMT_100 = '$100'
AMT_111_222 = '$111,222'
AMT_1_000 = '$1,000'
AMT_1_234 = '$1,234'
AMT_1_5 = '$1.5'
AMT_25 = '$25'
AMT_2_10 = '$2.10'
AMT_2_345 = '$2,345'
AMT_2_468 = '$2,468'
AMT_3_210 = '$3,210'
AMT_450 = '$450'
AMT_4_321 = '$4,321'
AMT_5 = '$5'
AMT_56 = '$56'
AMT_6_543 = '$6,543'
AMT_9_876 = '$9,876'

# Highlight-rule tests (#1555): made-up free cash flow inputs; the amounts only show how rounding is displayed.
AMT_1100_0 = '$1100.0'
AMT_120_0 = '$120.0'
AMT_1_00 = '$1.00'
AMT_1_50 = '$1.50'
AMT_1_88 = '$1.88'
AMT_2_50 = '$2.50'
AMT_5_52 = '$5.52'
AMT_5_544 = '$5.544'
AMT_7_40 = '$7.40'
AMT_7_426 = '$7.426'
AMT_980_0 = '$980.0'
