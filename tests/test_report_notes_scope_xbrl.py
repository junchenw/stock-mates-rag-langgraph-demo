"""report-notes-scope.v15 (#1543): 10-Q narrative eligibility from the filing's own inline-XBRL tags, over synthetic
filings in the real inline-XBRL shape (hidden ix:header, ixt:num-dot-decimal facts, colspan captions, text-block
continuations). No corpus access, no names or amounts. v16 (#1545) keeps every 10-Q case here unchanged and extends the
rule to 10-Ks (`test_report_notes_scope_xbrl_annual`)."""
from types import SimpleNamespace

import pytest

from tests.test_report_section_map import ANNUAL, CUTOFF, chunked
from tests.test_report_source_first import _filing

POLICY = 'report-notes-scope.v16'
HEADER = ('<div style="display:none"><ix:header><ix:hidden><ix:nonNumeric name="dei:DocumentType" contextRef="c0">'
          '10-Q</ix:nonNumeric></ix:hidden><ix:resources><xbrli:context id="c0"></xbrli:context></ix:resources>'
          '</ix:header></div>')
COVER = ('<table><tr><td colspan="3">Commission file number</td><td><ix:nonNumeric name="dei:EntityFileNumber" '
         'contextRef="c0">000-00000</ix:nonNumeric></td></tr></table>')
STATEMENT = ('<h3>Condensed Consolidated Statements of Operations</h3><table><tr><td colspan="3">Net revenue</td>'
             '<td><ix:nonFraction name="us-gaap:Revenues" contextRef="c1" unitRef="usd" decimals="-6" scale="6" '
             'format="ixt:num-dot-decimal">1,000</ix:nonFraction></td></tr></table>'
             '<p>See accompanying notes to the condensed consolidated financial statements as a whole.</p>')
NOTES = ('<p>Notes to Condensed Consolidated Financial Statements</p>'
         '<ix:nonNumeric name="us-gaap:SignificantAccountingPoliciesTextBlock" contextRef="c1" continuedAt="k1">'
         '<p>Note 1 – Basis of Presentation</p><p>' + 'The interim statements follow the annual policies here. ' * 3
         + '</p></ix:nonNumeric><p>Page 9 of the quarterly filing document furniture line.</p>'
         '<ix:continuation id="k1"><p>' + 'Estimates and judgments in the interim period were consistent. ' * 3
         + '</p></ix:continuation>')
DISCUSSION = ('<p>Revenue rose twelve percent in the quarter on higher demand across every reported region.</p>'
              '<p>Our revolving credit facility remains available for our liquidity needs over the next year.</p>')
TAIL = ('<h2>PART II. OTHER INFORMATION</h2><h3>Item 1. Legal Proceedings</h3>'
        '<p>We are party to ordinary litigation arising in the normal course of our business operations.</p>'
        '<h3>Item 6. Exhibits</h3><p>The exhibit index lists every document filed with this quarterly report.</p>')


def quarter(body, *, header=HEADER):
    return chunked(_filing('10-Q', '0000999001-26-000002', 2, header + body), size=200)


def tagged_filing(middle):
    """Statements and notes under Item 1, then ``middle`` (the discussion in some heading layout), then Part II."""
    return quarter(COVER + '<h2>PART I. FINANCIAL INFORMATION</h2><h3>Item 1. Financial Statements</h3>' + STATEMENT
                   + NOTES + middle + TAIL)


def eligible(source, policy=POLICY):
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    return {c.body for c in eligible_topic_chunks((ANNUAL, source), cutoff=CUTOFF, report_scope_policy=policy)
            if c.snapshot_id == source.metadata.snapshot_id}


def v14(source):
    """The v14 result: v15 on the same source with no tagged ranges (the v14 rule exactly)."""
    return eligible(SimpleNamespace(**{**vars(source), 'xbrl_tagged_ranges': ()}))


def has(texts, phrase):
    return any(phrase in (t or '') for t in texts)


# --- the ranges -------------------------------------------------------------------------------------------------

def test_ranges_cover_text_blocks_continuations_fact_tables_and_the_statement_region():
    from stock_mates.retrieval.sec_structural_extraction import xbrl_tagged_ranges
    source = tagged_filing('<h3>Item 2. Management’s Discussion and Analysis</h3>' + DISCUSSION)
    blocks = source.document.blocks
    ranges = xbrl_tagged_ranges(source.snapshot.content, source.document, annual=False)
    assert ranges == source.xbrl_tagged_ranges
    tagged = {blocks[i].content for start, end in ranges for i in range(start, end + 1)}
    assert has(tagged, 'Basis of Presentation') and has(tagged, 'Estimates and judgments')  # text block + continuation
    assert has(tagged, 'Net revenue') and has(tagged, 'Commission file number')  # fact tables (cover facts included)
    assert has(tagged, 'See accompanying notes')  # the statement region, up to the first text block
    assert has(tagged, 'Page 9')  # a line between two parts of one continuation chain stays with its note
    assert not has(tagged, 'Revenue rose') and not has(tagged, 'Legal Proceedings')
    flat = [i for r in ranges for i in r]
    assert flat == sorted(flat) and all(b[0] > a[1] + 1 for a, b in zip(ranges, ranges[1:]))


def test_a_filing_with_no_text_block_has_no_ranges_and_keeps_v14_exactly():
    source = quarter(COVER + '<h2>PART I</h2><h3>Item 1. Financial Statements</h3>' + STATEMENT
                     + '<p>Overview of the quarter</p>' + DISCUSSION + TAIL)
    assert source.xbrl_tagged_ranges == ()
    assert eligible(source) == v14(source)


# --- the causes ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('middle', [
    # a: the Item 2 title is not parsed as a heading, so the discussion inherits Item 1.
    '<p>Results of operations</p>' + DISCUSSION,
    # d: a running "Table of Contents" back-link parsed as a heading puts the discussion under a contents path.
    '<h3>Item 2. Management’s Discussion and Analysis</h3><h4>Table of Contents</h4>' + DISCUSSION,
], ids=['unparsed-item-2', 'running-contents-link'])
def test_untagged_discussion_lost_by_headings_is_eligible_and_notes_stay_out(middle):
    source = tagged_filing(middle)
    old, new = v14(source), eligible(source)
    assert not has(old, 'Revenue rose') and has(new, 'Revenue rose') and has(new, 'revolving credit facility')
    assert old <= new
    for text in ('Estimates and judgments', 'See accompanying notes', 'Page 9', 'exhibit index'):
        assert not has(new - old, text)


def test_no_part_i_headings_at_all():
    # b: no Item headings parsed anywhere before Part II.
    source = quarter(COVER + STATEMENT + NOTES + '<p>Overview of the quarter</p>' + DISCUSSION + TAIL)
    old, new = v14(source), eligible(source)
    assert has(new, 'Revenue rose') and old <= new
    assert not has(new - old, 'Estimates and judgments') and not has(new - old, 'exhibit index')


def test_short_chunks_and_navigation_stay_out():
    source = tagged_filing('<p>Results of operations</p>' + DISCUSSION
                           + '<table><tr><td>Short untagged line</td><td>here</td></tr></table>'
                           + '<table><tr><td>Item 2</td><td>Discussion and analysis of the quarter</td><td>4</td></tr>'
                             '<tr><td>Item 6</td><td>Exhibits filed with the quarterly report</td><td>9</td></tr>'
                             '</table>')
    added = eligible(source) - v14(source)
    assert has(added, 'Revenue rose')
    assert not has(added, 'Short untagged line') and not has(added, 'exhibit index')


def test_a_10q_source_without_ranges_refuses():
    source = tagged_filing(DISCUSSION)
    stripped = SimpleNamespace(**{k: v for k, v in vars(source).items() if k != 'xbrl_tagged_ranges'})
    with pytest.raises(ValueError, match='report_xbrl_ranges_missing'):
        eligible(stripped)


def test_an_annual_without_inline_xbrl_has_no_ranges_and_keeps_the_heading_rules():
    # v16 (#1545): 10-Ks read tags too; one with no text block keeps the heading rules exactly.
    assert ANNUAL.xbrl_tagged_ranges == ()
    tagged = SimpleNamespace(**{**vars(ANNUAL), 'xbrl_tagged_ranges': ((0, len(ANNUAL.document.blocks) - 1),)})
    assert scoped(ANNUAL) == scoped(tagged) != []


# --- receipt sources -------------------------------------------------------------------------------------------

def scoped(source):
    """Chunk ids the notes scope admits for one source (the receipt replay's path, no snapshot needed)."""
    from stock_mates.research.report_planner_led import _topic_chunks_from_window
    return [c.chunk_id for c in _topic_chunks_from_window((source,), report_scope_policy=POLICY)]


def _records(source):
    from stock_mates.research.report_planner_led_receipt import retain_sources
    return retain_sources((ANNUAL, source))


def _views(records):
    from stock_mates.research.report_planner_led_receipt import source_views
    return source_views(records, cik=ANNUAL.metadata.cik, cutoff=CUTOFF)


def test_receipt_sources_carry_ranges_and_replay_the_same_eligibility():
    import json
    source = tagged_filing('<p>Results of operations</p>' + DISCUSSION)
    records = json.loads(json.dumps(_records(source)))
    assert records[0]['xbrl_tagged_ranges'] == []  # v16: the annual (no inline XBRL here) carries empty ranges
    assert records[1]['xbrl_tagged_ranges'] == [list(r) for r in source.xbrl_tagged_ranges]
    views = _views(records)
    assert views[1].xbrl_tagged_ranges == source.xbrl_tagged_ranges
    assert scoped(views[1]) == scoped(source) != scoped(SimpleNamespace(**{**vars(source), 'xbrl_tagged_ranges': ()}))


def test_receipt_source_with_empty_ranges_differs_from_missing():
    source = tagged_filing(DISCUSSION)
    records = _records(source)
    records[1]['xbrl_tagged_ranges'] = []
    assert _views(records)[1].xbrl_tagged_ranges == ()
    del records[1]['xbrl_tagged_ranges']
    view = _views(records)[1]  # opens (an older receipt has no key), but eligibility refuses
    with pytest.raises(ValueError, match='report_xbrl_ranges_missing'):
        scoped(view)


@pytest.mark.parametrize('ranges', [
    'x', [[1]], [[1, 2, 3]], [[2, 1]], [[3, 4], [1, 2]], [[1, 3], [3, 5]], [[1, 2], [3, 4]], [[-1, 2]],
    [[0, 10 ** 6]], [[True, 2]], [[1.0, 2]], [['1', 2]],
], ids=['type', 'short', 'long', 'reversed', 'unsorted', 'overlap', 'adjacent', 'negative', 'outside', 'bool',
        'float', 'string'])
def test_malformed_receipt_ranges_refuse(ranges):
    records = _records(tagged_filing(DISCUSSION))
    records[1]['xbrl_tagged_ranges'] = ranges
    with pytest.raises(ValueError, match='planner_receipt_source_invalid'):
        _views(records)


def test_receipt_ranges_on_another_form_refuse_and_a_10q_without_ranges_cannot_be_retained():
    from stock_mates.research.report_planner_led_receipt import retain_sources
    current = _filing('8-K', '0000999001-26-000003', 3, '<p>Results of operations for the quarter as announced.</p>')
    records = retain_sources((ANNUAL, current))
    assert 'xbrl_tagged_ranges' not in records[1]
    records[1]['xbrl_tagged_ranges'] = []
    with pytest.raises(ValueError, match='planner_receipt_source_invalid'):
        _views(records)
    source = tagged_filing(DISCUSSION)
    stripped = SimpleNamespace(**{k: v for k, v in vars(source).items() if k != 'xbrl_tagged_ranges'})
    with pytest.raises(ValueError, match='report_xbrl_ranges_missing'):
        retain_sources((stripped,))
