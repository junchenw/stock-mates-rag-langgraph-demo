"""report-pool-priority.v15 (#1394 M3): a window whose 10-K has an Item 8 but admits no note says so. The notes reach
neither the planner, the pool, the writer nor Q&A, so the report names the loss instead of a generic exclusion."""
from tests.test_report_notes_scope import P, v7_source
from tests.test_report_pool_debt_reach import _ANNUAL_NOTES, _annual, _pool


def _statements_only():
    """A 10-K whose Item 8 holds statement prose but no numbered note the notes grammar admits."""
    return v7_source(P('Consolidated balance sheets.') + P('The statements continue with more detail.'))


def test_a_ten_k_with_admitted_notes_has_no_annual_notes_limitation():
    pool = _pool((_annual(_ANNUAL_NOTES),))
    assert 'annual_notes_unavailable' not in pool['limitations']


def test_a_ten_k_item_8_without_an_admitted_note_carries_the_limitation_once():
    from stock_mates.research.report_notes_scope import admitted_notes
    source = _statements_only()
    assert admitted_notes(source) == []
    pool = _pool((source,))
    assert pool['limitations'].count('annual_notes_unavailable') == 1


def test_a_ten_k_without_an_item_8_carries_no_annual_notes_limitation():
    source = v7_source(P('Business only.'), head='<h2>Item 1. Business</h2>')
    assert 'annual_notes_unavailable' not in _pool((source,))['limitations']


def test_receipt_replay_rebuilds_the_limitation():
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    from tests.test_report_notes_scope import CUTOFF, V8
    source = _statements_only()
    _rows, limits, *_ = replay_pool_inputs((source,), cutoff=CUTOFF, rankings={}, report_scope_policy=V8)
    assert limits == ['annual_notes_unavailable']


def test_the_report_explains_the_limitation_in_plain_words():
    from stock_mates.research.report_planner_led_writer import compose_report
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    package = {'limitations': ['annual_notes_unavailable'], 'gaps': [], 'omissions': [], 'unreviewed_sections': [],
               'label': 'pool_direct'}
    lines = compose_report(generated={'limitations': [], 'claims': []}, package=package,
                           financials={'lines': [], 'selected': {}})['limitations']
    line = next(line for line in lines if 'notes to the financial statements' in line)
    assert line.startswith("Evidence gap: the annual report's notes to the financial statements could not be read")
    # The writer reads the package token and the reader the line; both are count-free (numeric N3).
    assert not numeric_violations_v8('annual_notes_unavailable') and not numeric_violations_v8(line)
