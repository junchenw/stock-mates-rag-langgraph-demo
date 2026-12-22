"""Operating income checked against the issuer's presented row label (#1605): synthetic inline-XBRL filings only
(neutral labels, made-up values)."""
from datetime import date, datetime, timezone
import json
from types import SimpleNamespace

import pytest

from stock_mates.research import report_key_metric_presentation as presentation
from tests.test_report_langgraph import _NS

CIK = '0000999001'
ACCESSION = '0000999001-26-000010'
START, END = '2026-01-01', '2026-09-30'
STATEMENT = 'CONDENSED CONSOLIDATED STATEMENTS OF OPERATIONS (Unaudited)'
NOTE = 'Note 2. Segment Information'


def filing_html(tables, *, start=START, end=END, hidden=(), dims=False):
    """A hidden ix:header and one table per (title, rows); each row is (label, text[, scale[, sign]]) and its value
    cell holds an OperatingIncomeLoss fact, or plain text when text starts with '='."""
    segment = ('<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">'
               'ex:CloudSegmentMember</xbrldi:explicitMember></xbrli:segment>' if dims else '')
    context = (f'<xbrli:context id="c0"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">{CIK}'
               f'</xbrli:identifier>{segment}</xbrli:entity><xbrli:period><xbrli:startDate>{start}</xbrli:startDate>'
               f'<xbrli:endDate>{end}</xbrli:endDate></xbrli:period></xbrli:context>')

    def fact(text, scale='0', sign=''):
        sign = f' sign="{sign}"' if sign else ''
        return (f'<ix:nonFraction name="us-gaap:OperatingIncomeLoss" contextRef="c0" unitRef="usd" decimals="0" '
                f'scale="{scale}"{sign} format="ixt:num-dot-decimal">{text}</ix:nonFraction>')
    body = []
    for title, rows in tables:
        cells = ''.join(f'<tr><td>{label}</td><td>$</td><td>{row[0][1:] if row[0].startswith("=") else fact(*row)}'
                        '</td></tr>' for label, *row in rows)
        body.append(f'<p>{title}</p><table>{cells}</table>')
    return (f'<div {_NS}><div style="display:none"><ix:header><ix:hidden>{"".join(fact(*h) for h in hidden)}'
            f'</ix:hidden><ix:resources>{context}<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure>'
            f'</xbrli:unit></ix:resources></ix:header></div><h2>Part I. Financial Information</h2>{"".join(body)}</div>')


def source(tables, *, accession=ACCESSION, **kwargs):
    from tests.test_whole_filing_coverage import _filing_fixture
    filing = _filing_fixture(form='10-Q', accession=accession, accepted_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
                             content=filing_html(tables, **kwargs))
    return SimpleNamespace(metadata=filing.metadata, snapshot=filing.snapshot, document=filing.document)


def record(value='450', *, accession=ACCESSION, start=START, end=END):
    return dict(metric='operating_income', cik=CIK, accession_number=accession, period_start=start, period_end=end,
                observation_json=json.dumps({'value': value}))


def state(tables, value='450', **kwargs):
    found = presentation.presentation_record(record(value), [source(tables, **kwargs)])
    return found['state'], found['reason'], found['label']


@pytest.mark.parametrize('label', ['Operating income', 'Income from operations', 'Operating loss',
                                   'Loss from operations', 'Income (loss) from operations', '(Loss) income from operations',
                                   'Operating income (loss)', 'Operating (loss) income', 'Operating profit',
                                   'Total operating income', 'Operating income (1)',
                                   # Footnote letters, like footnote digits, are markers, not qualifiers.
                                   'Operating income (a)', 'Operating income (loss) (b)', 'Income from operations (i)',
                                   'Operating income(a)(b)'])
def test_operating_labels_on_a_statement_are_verified(label):
    assert state([(STATEMENT, [(label, '450')])]) == ('verified', None, label)


@pytest.mark.parametrize('label', [
    # Negative cases: "operat" is in each label, and none of them is operating income.
    'Operating expenses', 'Total operating expenses', 'Operating revenues', 'Operating revenue',
    'Net cash provided by operating activities', 'Operating cash flows', 'Income from continuing operations',
    'Income from discontinued operations', 'Other operating income, net',
    # Qualified or other measures.
    'Adjusted operating income', 'Segment operating income', 'Non-GAAP operating income', 'Operating income before depreciation',
    'Total consolidated adjusted earnings', 'Segment profit', 'Earnings before interest and taxes'])
def test_other_labels_conflict_wherever_they_are(label):
    assert presentation.label_kind(label) == 'other'
    assert state([(STATEMENT, [(label, '450')])]) == ('conflicting', None, label)
    assert state([(NOTE, [(label, '450')])]) == ('conflicting', None, label)


def test_a_segment_note_total_with_no_statement_line_conflicts():
    """The original finding's shape: the tagged value is a segment-reconciliation total in a note, and the
    statements print no operating-income line."""
    tables = [(STATEMENT, [('Total revenues', '=1,900'), ('Net income', '=300')]),
              (NOTE, [('Segment adjusted earnings', '=520'), ('Total consolidated adjusted earnings', '450')])]
    assert state(tables) == ('conflicting', None, 'Total consolidated adjusted earnings')


def test_a_statement_line_governs_a_note_occurrence():
    tables = [(STATEMENT, [('Operating income', '450')]), (NOTE, [('Total segment operating profit', '450')])]
    assert state(tables) == ('verified', None, 'Operating income')


def test_operating_labels_outside_a_recognised_statement_stay_verified():
    """Rule 4: with no statement occurrence, every non-generic label being an operating-income label verifies (some
    issuers' statement titles are not recognised by the look-back); one other label among them conflicts."""
    assert state([(NOTE, [('Operating income', '450')])]) == ('verified', None, 'Operating income')
    assert state([('Results', [('Operating income', '450')]), (NOTE, [('Total', '450')])]) == (
        'verified', None, 'Operating income')
    assert state([(NOTE, [('Operating income', '450')]), (NOTE, [('Segment profit', '450')])]) == (
        'conflicting', None, 'Segment profit')


def test_a_conflicting_statement_label_is_not_rescued_by_a_note():
    tables = [(STATEMENT, [('Adjusted operating income', '450')]), (NOTE, [('Operating income', '450')])]
    assert state(tables) == ('conflicting', None, 'Adjusted operating income')


@pytest.mark.parametrize('tables, kwargs, expected', [
    ([(STATEMENT, [('Total', '450')])], {}, ('unverified', 'generic_label', None)),
    ([(STATEMENT, [('', '450')])], {}, ('unverified', 'generic_label', None)),
    ([(STATEMENT, [('Operating income', '451')])], {}, ('unverified', 'not_located', None)),
    ([(STATEMENT, [('Operating income', '450')])], {'end': '2026-06-30'}, ('unverified', 'not_located', None)),
    ([(STATEMENT, [('Operating income', '450')])], {'dims': True}, ('unverified', 'not_located', None)),
    ([(STATEMENT, [('Operating income', '=450')])], {'hidden': [('450',)]}, ('unverified', 'not_located', None)),
])
def test_unchecked_values_are_unverified_never_conflicting(tables, kwargs, expected):
    assert state(tables, **kwargs) == expected


def test_scale_and_sign_are_respected():
    assert state([(STATEMENT, [('Operating loss', '4.5', '2', '-')])], value='-450') == (
        'verified', None, 'Operating loss')
    assert state([(STATEMENT, [('Operating loss', '4.5', '2')])], value='-450')[1] == 'not_located'


def test_a_document_outside_the_sources_is_unverified():
    other = source([(STATEMENT, [('Operating income', '450')])], accession='0000999001-26-000099')
    found = presentation.presentation_record(record(), [other])
    assert (found['state'], found['reason'], found['occurrences']) == ('unverified', 'document_not_in_sources', [])
    presentation.verify_presentation_record(found, record(), [other])


def test_replay_reads_the_sealed_document_and_fails_closed_on_tampering():
    tables = [(STATEMENT, [('Operating income', '450')]), (NOTE, [('Segment operating profit', '450')])]
    sources = [source(tables)]
    sealed = presentation.presentation_record(record(), sources)
    assert sealed['state'] == 'verified' and len(sealed['occurrences']) == 2
    assert presentation.verify_presentation_record(sealed, record(), sources) == sealed
    tampered = [
        {**sealed, 'state': 'conflicting'},
        {**sealed, 'label': 'Operating profit'},
        {**sealed, 'occurrences': sealed['occurrences'][1:]},
        {**sealed, 'occurrences': [{**sealed['occurrences'][0], 'label': 'Operating profit'}, sealed['occurrences'][1]]},
        {**sealed, 'occurrences': [{**sealed['occurrences'][0], 'location': 'note'}, sealed['occurrences'][1]]},
        {**sealed, 'occurrences': [{**sealed['occurrences'][0], 'text': '451'}, sealed['occurrences'][1]]},
        {**sealed, 'extra': 1},
    ]
    for item in tampered:
        with pytest.raises(ValueError, match='key_metric_presentation_invalid'):
            presentation.verify_presentation_record(item, record(), sources)
    # A label changed in the sealed document itself (the receipt's own source) also fails.
    relabelled = [source([(STATEMENT, [('Adjusted operating income', '450')]), (NOTE, [('Segment operating profit', '450')])])]
    with pytest.raises(ValueError, match='key_metric_presentation_invalid'):
        presentation.verify_presentation_record(sealed, record(), relabelled)
    # Occurrences with no sealed document fail.
    with pytest.raises(ValueError, match='key_metric_presentation_invalid'):
        presentation.verify_presentation_record(sealed, record(), [])


def test_a_receipt_seals_replays_and_never_opens_on_the_presentation_record(tmp_path, monkeypatch):
    """A-AC5/A-AC6: the record is sealed in the receipt's key-metric records, replay recomputes it from the sealed
    documents, a resealed edit fails integrity, and opening a report never reads it."""
    from datetime import date
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    from tests.test_quarterly_fundamental import _metric
    from tests.test_report_financial_labels import native_fixture
    from tests.test_report_key_metrics import parsed
    from tests.test_report_planner_led_runtime import run_v2
    path, build = native_fixture(tmp_path)
    engine = create_engine_for_path(path)
    with create_session_factory(engine)() as session:
        for value in parsed('operating_income', start='2026-01-01', end='2026-06-30', fp='Q2'):
            QuarterlyKeyMetricRepository(session).save(value, source_policy=resolve_sec_fundamental_policy())
        QuarterlyFundamentalRepository(session).save(_metric(fiscal_year=2027, fiscal_period='Q2',
            start_date=date(2027, 4, 1), end_date=date(2027, 6, 30), filed_date=date(2027, 8, 2)),
            source_policy=resolve_sec_fundamental_policy())
        session.commit()
    engine.dispose()
    receipt, _, directory = run_v2(tmp_path, database=(path, build), cutoff='2027-08-09T00:00:00.000000Z',
                                   target={'period_start': '2026-04-01', 'period_end': '2026-06-30'})
    [item] = [r for r in receipt.record['key_metric_observations'] if r['metric'] == 'operating_income']
    # The synthetic filing prints no operating-income fact, so the value is kept and marked, never absent.
    assert item['presentation']['state'] == 'unverified'
    assert item['presentation']['reason'] in ('not_located', 'document_not_in_sources')
    assert verify_planner_receipt(receipt) == receipt
    for edit in ({'state': 'verified', 'reason': None, 'label': 'Operating income'}, {'reason': 'generic_label'}):
        record = json.loads(json.dumps(receipt.record))
        [oi] = [r for r in record['key_metric_observations'] if r['metric'] == 'operating_income']
        oi['presentation'].update(edit)
        with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
            verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))
    record = json.loads(json.dumps(receipt.record))
    [oi] = [r for r in record['key_metric_observations'] if r['metric'] == 'operating_income']
    del oi['presentation']
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))

    def refuse(*args, **kwargs):
        raise AssertionError('open must not replay the presentation record')
    monkeypatch.setattr(presentation, 'verify_presentation_record', refuse)
    receipts._VERIFIED_FILES.clear()
    receipts.open_planner_receipt(next(p for p in directory.glob('*.json')))


@pytest.mark.parametrize('label, shown', [
    ('Total consolidated adjusted earnings', "is labelled 'Total consolidated adjusted earnings' in the filing"),
    ('Segment profit (see Note 2)', "is labelled 'Segment profit (see Note 2)' in the filing"),
    ('Sell shares now', 'carries another label in the filing'),  # issuer text is untrusted: an action never prints
])
def test_a_stated_note_names_the_label_only_when_it_is_safe(label, shown):
    assert presentation.labelled({'label': label}) == shown


# ---------------------------------------------------------------- pick lines (#1605 review finding 1)

def _with_quarter_column(html):
    """The same row's three-month column (context c1), as a 10-Q prints it beside the year-to-date value."""
    c1 = ('<xbrli:context id="c1"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">' + CIK +
          '</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate>'
          '<xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>')
    return html.replace('</ix:resources>', c1 + '</ix:resources>').replace(
        '>450</ix:nonFraction></td>', '>450</ix:nonFraction></td><td><ix:nonFraction name="us-gaap:OperatingIncomeLoss" '
        'contextRef="c1" unitRef="usd" decimals="0" scale="0" format="ixt:num-dot-decimal">160</ix:nonFraction></td>')


def _picked_run(tables, state_of=None, financial=None, period='nine_months', quarter_column=False, retained=True):
    """The planner picks the filing's company-level OperatingIncomeLoss figure; returns the pick-line block with the
    key-metric record's presentation computed by the shipped code (or forced to ``state_of``)."""
    from stock_mates.research import report_filing_inventory as inv
    from stock_mates.research import report_segment_lines as segments
    from stock_mates.research.report_key_metrics import held_facts
    from tests.test_whole_filing_coverage import _filing_fixture
    filing = _filing_fixture(form='10-Q', accession=ACCESSION, cik=CIK,
                             accepted_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
                             content=(_with_quarter_column if quarter_column else str)(filing_html(tables)),
                             report_date=date.fromisoformat(END))
    cutoff = '2026-11-01T00:00:00.000000Z'
    inventory = inv.window_inventory([filing], cutoff=cutoff)
    [figure] = [x for f in inventory['filings'] for p in f['periods'] for x in p['figures']
                if x['concept'] == 'us-gaap:OperatingIncomeLoss' and not x['members'] and p['type'] == period]
    picks = {'inventory': inventory, 'text_picks': [], 'metric_picks': [
        {'id': figure['id'], 'kind': 'metric', 'objective': 'Operating result', 'priority': 'high'}]}
    part = segments.retain_picked([filing], picks=picks, cik=CIK, cutoff=cutoff)
    key = record()
    sealed = presentation.presentation_record(key, [filing])
    key['presentation'] = sealed if state_of is None else {**sealed, 'state': state_of}
    block = segments.select_picked_lines(part, picks=picks, financial=financial or {'evidence': [], 'lines': []},
                                         sources=[filing], held=held_facts([key] if retained else []))
    return sealed, block


DEV21_SHAPE = [(STATEMENT, [('Total revenues', '=1,900'), ('Net income', '=300')]),
               (NOTE, [('Segment adjusted earnings', '=520'), ('Total consolidated adjusted earnings', '450')])]


def test_a_conflicting_operating_income_never_prints_as_a_pick_line():
    """The planner's pick of the tagged value would print it under the tag's standard name ("Reported operating income
    loss (us-gaap:OperatingIncomeLoss)"); v11 refuses it with a stated limitation and no absence wording."""
    sealed, block = _picked_run(DEV21_SHAPE)
    assert sealed['state'] == 'conflicting'
    assert block['lines'] == [] and block['evidence'] == [] and block['printed'] == []
    assert block['limitations'] == [
        "1 picked figure(s) are not printed as lines: the value tagged as operating income (loss) is not verified "
        "against the filing's presentation."]
    assert not any('unavailable' in x for x in block['limitations'])


def test_a_conflicting_filing_prints_no_operating_income_pick_for_another_period():
    """The development finding's pick: the three-month column of the same mislabelled row, a value the year-to-date
    key-metric record does not hold. The filing labels its tag as another measure, so no column of it prints."""
    sealed, block = _picked_run(DEV21_SHAPE, period='three_months', quarter_column=True)
    assert sealed['state'] == 'conflicting'
    assert block['lines'] == [] and len(block['limitations']) == 1
    # An unverified record holds only its own value: another period's verified statement line still prints.
    tables = [(STATEMENT, [('Operating income', '450')])]
    _sealed, other = _picked_run(tables, state_of='unverified', period='three_months', quarter_column=True)
    assert len(other['lines']) == 1 and other['limitations'] == []


@pytest.mark.parametrize('tables, prints', [
    (DEV21_SHAPE, False),                                        # another measure's label
    ([(STATEMENT, [('Total', '450')])], False),                   # generic: not checked
    ([(STATEMENT, [('Operating income (a)', '450')])], True),     # verified from its own cell
])
def test_a_pick_from_a_filing_with_no_retained_record_is_checked_from_its_own_cell(tables, prints):
    """Review finding B1: an earlier filing in the window (no retained key-metric record, so nothing is held) prints
    its operating-income pick only when its own sealed cell carries an operating-income label."""
    _sealed, block = _picked_run(tables, retained=False)
    assert len(block['lines']) == int(prints) and len(block['limitations']) == int(not prints)


def test_an_unverified_operating_income_pick_prints_only_through_its_marked_key_metric_line():
    tables = [(STATEMENT, [('Operating income', '450')])]
    _sealed, refused = _picked_run(tables, state_of='unverified')
    assert refused['lines'] == [] and len(refused['limitations']) == 1
    # Printed by its own (marked) key-metric line: the pick is deduped, as for any printed fact.
    shown = {'key_metrics': {'evidence': [{'accession': ACCESSION, 'period_start': START, 'period_end': END,
                                           'value': '450', 'tag': 'OperatingIncomeLoss'}]}}
    _sealed, deduped = _picked_run(tables, state_of='unverified', financial=shown)
    assert deduped['lines'] == [] and deduped['limitations'] == [] and len(deduped['printed']) == 1


def test_a_verified_operating_income_pick_still_prints():
    sealed, block = _picked_run([(STATEMENT, [('Operating income', '450')])])
    assert sealed['state'] == 'verified'
    assert len(block['lines']) == 1 and block['limitations'] == []
    assert block['lines'][0].startswith('Reported operating income loss (us-gaap:OperatingIncomeLoss), ')


@pytest.mark.parametrize('label, state', [('Operating loss', 'verified'), ('Segment profit', 'conflicting')])
def test_a_located_record_replays_through_a_saved_receipt(tmp_path, label, state):
    """A-AC5 through the receipt (#1605 review finding 5): the record of a fact located in the report's own filing is
    sealed in the saved receipt, replays against that receipt's sealed document, and a resealed label edit fails."""
    from datetime import date
    from stock_mates.financials import resolve_sec_fundamental_policy
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    from tests.test_quarterly_fundamental import _metric
    from tests.test_report_financial_labels import native_fixture
    from tests.test_report_key_metrics import parsed
    from tests.test_report_planner_led_runtime import run_v2
    accession = '0000999001-26-000001'  # the fixture's own 10-Q
    table = (f'<table><tr><td>{label}</td><td><ix:nonFraction name="g:OperatingIncomeLoss" contextRef="q" '
             'unitRef="usd" sign="-">77</ix:nonFraction></td></tr></table>')
    path, build = native_fixture(tmp_path, source_kwargs={'start': '2026-01-01', 'extra': table})
    engine = create_engine_for_path(path)
    with create_session_factory(engine)() as session:
        for value in parsed('operating_income', start='2026-01-01', end='2026-06-30', fp='Q2', accn=accession):
            QuarterlyKeyMetricRepository(session).save(value, source_policy=resolve_sec_fundamental_policy())
        QuarterlyFundamentalRepository(session).save(_metric(fiscal_year=2027, fiscal_period='Q2',
            start_date=date(2027, 4, 1), end_date=date(2027, 6, 30), filed_date=date(2027, 8, 2)),
            source_policy=resolve_sec_fundamental_policy())
        session.commit()
    engine.dispose()
    receipt, _, _ = run_v2(tmp_path, database=(path, build), cutoff='2027-08-09T00:00:00.000000Z',
                           target={'period_start': '2026-04-01', 'period_end': '2026-06-30'})
    [item] = [r for r in receipt.record['key_metric_observations'] if r['metric'] == 'operating_income']
    sealed = item['presentation']
    assert (sealed['state'], sealed['label'], len(sealed['occurrences'])) == (state, label, 1)
    assert verify_planner_receipt(receipt) == receipt
    record = json.loads(json.dumps(receipt.record))
    [oi] = [r for r in record['key_metric_observations'] if r['metric'] == 'operating_income']
    # Same length and state, so for the verified record (whose label the report does not print) only the presentation
    # replay can tell; the receipt's size accounting would catch a longer label.
    oi['presentation']['occurrences'][0]['label'] = oi['presentation']['label'] = label.upper()
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))
