"""report-notes-scope.v16 (#1545): 10-K (and 10-K/A) narrative eligibility from the filing's own inline-XBRL tags.
Untagged annual text before the financial part (the first financial tag, chained back over the auditor's and
management's report titles) is eligible narrative; everything from there on keeps the heading rules. Synthetic filings
in the real inline-XBRL shape (hidden ix:header, ixt:num-dot-decimal facts, colspan captions, text-block
continuations). No corpus access, no names or amounts."""
from hashlib import sha256
from types import SimpleNamespace

import pytest

from tests.test_report_notes_scope_xbrl import COVER, DISCUSSION, NOTES, STATEMENT, has
from tests.test_report_section_map import CUTOFF, chunked
from tests.test_report_source_first import _filing

POLICY = 'report-notes-scope.v16'


def header(form):
    return ('<div style="display:none"><ix:header><ix:hidden><ix:nonNumeric name="dei:DocumentType" contextRef="c0">'
            f'{form}</ix:nonNumeric></ix:hidden><ix:resources><xbrli:context id="c0"></xbrli:context></ix:resources>'
            '</ix:header></div>')


NARRATIVE = ('<p>Our company designs and sells products to customers in every major region of the world.</p>'
             '<p>Competition in our markets is intense and new entrants could reduce our share over time.</p>'
             + DISCUSSION)
MANAGEMENT = ('<p>Management’s Report on Internal Control over Financial Reporting</p>'
              '<p>Management is responsible for establishing and maintaining adequate internal control over '
              'financial reporting for the company.</p>')
AUDITOR = ('<p>Report of Independent Registered Public Accounting Firm</p>'
           '<p>In our opinion, the consolidated financial statements present fairly, in all material respects, the '
           'financial position of the company.</p>'
           '<p>We conducted our audits in accordance with the standards of the Public Company Accounting Oversight '
           'Board.</p>')
FINANCIAL = MANAGEMENT + AUDITOR + STATEMENT + NOTES
ICFR_OPINION = ('<p>Report of Independent Registered Public Accounting Firm</p>'
                '<p>Opinion on internal control: in our opinion, the company maintained, in all material respects, '
                'effective internal control over financial reporting.</p>')
EXHIBITS = ('<h2>Item 15. Exhibits and Financial Statement Schedules</h2>'
            '<p>The exhibit index lists every document filed with this annual report on its own page.</p>')
GATED = ('In our opinion', 'Management is responsible', 'We conducted our audits', 'Estimates and judgments',
         'See accompanying notes', 'Page 9', 'exhibit index', 'Opinion on internal control', 'Director padding')
TITLE = 'Report of Independent Registered Public Accounting Firm'


def padding(count, word='Director'):
    return ''.join(f'<p>{word} padding paragraph number {i} describes governance matters at some length.</p>'
                   for i in range(count))


def annual(body, *, form='10-K'):
    return chunked(_filing(form, '0000999001-26-000001', 1, header(form) + COVER + body), size=200)


def scoped(source, policy=POLICY):
    from stock_mates.research.report_planner_led import _topic_chunks_from_window
    return {c.chunk_id: c.body for c in _topic_chunks_from_window((source,), report_scope_policy=policy)}


def eligible(source):
    return set(scoped(source).values())


def v15(source):
    """The v15 result for a 10-K: v16 on the same source with no tagged ranges (v15 ignored 10-K tags)."""
    return eligible(SimpleNamespace(**{**vars(source), 'xbrl_tagged_ranges': ()}))


def start(source):
    """The block where the financial part starts: the first block of the last tagged range, which runs to the end."""
    ranges = source.xbrl_tagged_ranges
    assert ranges[-1][1] == len(source.document.blocks) - 1
    return source.document.blocks[ranges[-1][0]].content


LAYOUTS = {
    # A running "Table of Contents" heading puts the whole annual under a contents path.
    'contents-path': '<h2>Table of Contents</h2>' + NARRATIVE + '<h2>Item 8. Financial Statements</h2>' + FINANCIAL,
    # An integrated layout that never prints its Item headings in the body.
    'integrated': '<h2>Our business</h2>' + NARRATIVE + '<h2>Financial statements</h2>' + FINANCIAL,
    # The usual layout: v16 keeps everything v15 already admits.
    'items': ('<h2>Item 1. Business</h2>' + NARRATIVE + '<h2>Item 7. Management’s Discussion and Analysis</h2>'
              + DISCUSSION + '<h2>Item 8. Financial Statements</h2>' + FINANCIAL),
}


@pytest.mark.parametrize('layout', sorted(LAYOUTS))
def test_untagged_annual_text_before_the_financial_part_is_eligible_and_the_reports_stay_out(layout):
    source = annual(LAYOUTS[layout] + EXHIBITS)
    old, new = v15(source), eligible(source)
    assert old <= new
    assert has(new, 'Revenue rose') and has(new, 'revolving credit facility') and has(new, 'Competition')
    for text in GATED:
        assert not has(new - old, text), text
    # The financial part starts at management's report, the first of the chained titles before the first tag.
    assert start(source).startswith('Management’s Report on Internal Control')


def test_a_whole_filing_contents_path_was_lost_and_is_recovered():
    source = annual(LAYOUTS['contents-path'])
    assert not has(v15(source), 'Revenue rose') and has(eligible(source), 'Revenue rose')


def test_an_internal_control_audit_report_in_item_9a_with_statements_appended_stays_out():
    # The statements sit at the end; Item 9A prints the internal-control audit report more than 400 blocks before
    # them, beyond the title window, so the earliest heading-or-paragraph title sets the start.
    body = ('<h2>Item 7. Management’s Discussion and Analysis</h2>' + NARRATIVE
            + '<h2>Item 8. Financial Statements</h2><p>The financial statements begin on page F-1 of this annual '
              'report.</p><h2>Item 9A. Controls and Procedures</h2>' + ICFR_OPINION
            + '<h2>Item 10. Directors, Executive Officers and Corporate Governance</h2>' + padding(410)
            + EXHIBITS + AUDITOR + STATEMENT + NOTES)
    source = annual(body)
    old, new = v15(source), eligible(source)
    assert old <= new and has(new, 'Revenue rose')
    contents = [b.content for b in source.document.blocks]
    assert source.xbrl_tagged_ranges[-1][0] == contents.index(TITLE)  # the Item 9A title, not the appended one
    assert contents.count(TITLE) == 2
    for text in GATED:
        assert not has(new - old, text), text


def test_a_contents_table_title_entry_far_from_the_statements_does_not_move_the_start():
    body = (f'<table><tr><td>{TITLE}</td></tr><tr><td>Consolidated Statements of Operations</td></tr></table>'
            '<h2>Table of Contents</h2>' + NARRATIVE + padding(410, 'Business') + FINANCIAL)
    source = annual(body)
    assert start(source).startswith('Management’s Report on Internal Control')
    new, old = eligible(source), v15(source)
    assert old <= new and has(new - old, 'Business padding') and has(new - old, 'Revenue rose')


def test_the_title_window_is_400_blocks():
    def built(count):
        source = annual(f'<table><tr><td>{TITLE}</td></tr></table>' + padding(count, 'Business') + FINANCIAL)
        contents = [b.content for b in source.document.blocks]
        management = next(i for i, c in enumerate(contents) if (c or '').startswith('Management’s Report on Internal'))
        return source, management - contents.index(TITLE)
    _, gap = built(300)
    at, gap_at = built(300 + 400 - gap)
    beyond, gap_beyond = built(300 + 401 - gap)
    assert (gap_at, gap_beyond) == (400, 401)
    assert start(at) == TITLE and start(beyond).startswith('Management’s Report on Internal Control')


def test_a_title_cell_within_the_window_chains_and_a_title_with_a_page_number_never_counts():
    near = f'<table><tr><td>{TITLE}</td></tr></table>' + '<h2>Table of Contents</h2>' + NARRATIVE + FINANCIAL
    assert start(annual(near)) == TITLE
    paged = f'<p>{TITLE} 45</p>' + '<h2>Table of Contents</h2>' + NARRATIVE + FINANCIAL
    assert start(annual(paged)).startswith('Management’s Report on Internal Control')


def test_an_annual_with_text_blocks_but_no_financial_tag_recovers_nothing():
    cyber = ('<ix:nonNumeric name="cyd:CybersecurityRiskManagementProcessesIntegratedTextBlock" contextRef="c0">'
             '<p>We assess cybersecurity risks through a program aligned with recognised industry frameworks.</p>'
             '</ix:nonNumeric>')
    source = annual('<h2>Table of Contents</h2>' + NARRATIVE + cyber)
    assert source.xbrl_tagged_ranges == ((0, len(source.document.blocks) - 1),)
    assert eligible(source) == v15(source)


def test_an_annual_with_no_text_block_keeps_the_heading_rules():
    source = annual('<h2>Table of Contents</h2>' + NARRATIVE + AUDITOR + STATEMENT)
    assert source.xbrl_tagged_ranges == ()
    assert eligible(source) == v15(source)


def test_an_amended_annual_follows_the_same_rule():
    source = annual(LAYOUTS['contents-path'], form='10-K/A')
    old, new = v15(source), eligible(source)
    assert old <= new and has(new, 'Revenue rose')
    for text in GATED:
        assert not has(new - old, text), text


def test_quarterly_ranges_ignore_report_titles():
    from stock_mates.retrieval.sec_structural_extraction import xbrl_tagged_ranges
    from tests.test_report_notes_scope_xbrl import quarter
    source = quarter(COVER + '<h3>Item 1. Financial Statements</h3>' + AUDITOR + STATEMENT + NOTES + DISCUSSION)
    ranges = xbrl_tagged_ranges(source.snapshot.content, source.document, annual=False)
    tagged = {source.document.blocks[i].content for a, b in ranges for i in range(a, b + 1)}
    assert not has(tagged, 'In our opinion') and not has(tagged, 'Revenue rose')
    # The same filing read as an annual tags from the auditor's title on: the flag is what keeps 10-Qs at v15.
    annual_ranges = xbrl_tagged_ranges(source.snapshot.content, source.document, annual=True)
    tagged = {source.document.blocks[i].content for a, b in annual_ranges for i in range(a, b + 1)}
    assert annual_ranges != ranges and has(tagged, 'In our opinion') and has(tagged, 'Revenue rose')


def test_a_10k_source_without_ranges_refuses():
    source = annual(LAYOUTS['integrated'])
    stripped = SimpleNamespace(**{k: v for k, v in vars(source).items() if k != 'xbrl_tagged_ranges'})
    with pytest.raises(ValueError, match='report_xbrl_ranges_missing'):
        scoped(stripped)


# --- receipt sources -------------------------------------------------------------------------------------------

def _records(source):
    from stock_mates.research.report_planner_led_receipt import retain_sources
    return retain_sources((source,))


def _views(records):
    from stock_mates.research.report_planner_led_receipt import source_views
    return source_views(records, cik=records[0]['metadata']['cik'], cutoff=CUTOFF)


def test_receipt_sources_carry_annual_ranges_and_replay_the_same_eligibility():
    import json
    source = annual(LAYOUTS['contents-path'])
    records = json.loads(json.dumps(_records(source)))
    assert records[0]['xbrl_tagged_ranges'] == [list(r) for r in source.xbrl_tagged_ranges]
    view = _views(records)[0]
    assert view.xbrl_tagged_ranges == source.xbrl_tagged_ranges
    assert scoped(view) == scoped(source) != scoped(SimpleNamespace(**{**vars(source), 'xbrl_tagged_ranges': ()}))


def test_annual_receipt_ranges_empty_missing_and_malformed():
    source = annual(LAYOUTS['integrated'])
    records = _records(source)
    records[0]['xbrl_tagged_ranges'] = []
    assert _views(records)[0].xbrl_tagged_ranges == ()
    del records[0]['xbrl_tagged_ranges']
    view = _views(records)[0]  # opens (a v15 receipt's annual has no key), but eligibility refuses
    with pytest.raises(ValueError, match='report_xbrl_ranges_missing'):
        scoped(view)
    for bad in ('x', [[2, 1]], [[0, 10 ** 6]], [[True, 2]]):
        records[0]['xbrl_tagged_ranges'] = bad
        with pytest.raises(ValueError, match='planner_receipt_source_invalid'):
            _views(records)
    stripped = SimpleNamespace(**{k: v for k, v in vars(source).items() if k != 'xbrl_tagged_ranges'})
    with pytest.raises(ValueError, match='report_xbrl_ranges_missing'):
        _records(stripped)


def test_a_v15_receipt_whose_annual_lacks_ranges_opens_read_only_with_the_older_policy_note(tmp_path):
    """D1: a receipt sealed under v15 (its 10-K source has no ranges) opens on its open checks alone, names the
    older scope policy and never replays eligibility."""
    pytest.importorskip('stock_mates.workbench.app')  # the CLI-only demo copy has no Workbench app
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from tests.test_report_adaptive_sections import run_adaptive
    from tests.test_report_receipt_open import _get, _reseal
    receipts._VERIFIED_FILES.clear()
    receipt, _, directory = run_adaptive(tmp_path)
    path = next(directory.glob('*.json'))
    conversation = receipt.record['saved_report']['conversation_id']
    store = receipts.source_store(directory)

    def to_v15(record):
        refs = []
        for ref in record['source_refs']:
            obj = store.get(ref)
            if obj['metadata']['form'].removesuffix('/A') == '10-K':
                del obj['xbrl_tagged_ranges']
                raw = canonical_json_bytes_v1(obj)
                ref = sha256(raw).hexdigest()
                store.put(ref, raw)
            refs.append(ref)
        assert refs != record['source_refs']
        record['source_refs'] = refs
        record['report_scope_policy'] = 'report-notes-scope.v15'
    _reseal(path, to_v15)
    receipts._VERIFIED_FILES.clear()
    opened = receipts.PlannerReceiptReader(directory)(conversation)
    assert ('report_scope_policy', 'report-notes-scope.v15', POLICY) in opened.policy_differences
    detail = _get(tmp_path, conversation)
    assert detail.older_policy is True and detail.report_view is not None
