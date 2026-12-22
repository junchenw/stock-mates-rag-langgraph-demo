"""10-K printed as an integrated report: no Item heading or label in the body, only a cross-reference index that
lists each Item's printed pages, with a page number in every page footer (C05 on #1131). Kept by
report-notes-scope.v16 and tried only when the heading path and every Item label rule find nothing."""
from __future__ import annotations

import re

import pytest

from tests.test_report_annual_single_labels import LONG, annual, topic_text

POLICY = 'report-notes-scope.v16'


def footer(title, number, style='table'):
    if style == 'paragraph':  # a running label beside the number, alternating sides as on facing pages
        return f'<p>{number} 2031 ANNUAL REPORT</p>' if number % 2 else f'<p>2031 ANNUAL REPORT {number}</p>'
    return f'<table><tr><td>{title}</td><td>{number}</td></tr></table>'


def body(marker, paragraphs=4):
    return f'<h3>{marker} overview</h3>' + ''.join(f'<p>{marker} {LONG}</p>' for _ in range(paragraphs))


# Page 1 cover, 2 Business, 3-4 Risk Factors (with its caption printed on page 3), 5 MD&A, 6 statements whose
# notes also describe the business (listed for both Items 1 and 8), 7 the index itself.
PAGES = {
    1: ('Cover', '<h1>FORM 10-K</h1><p>Coverword cover page.</p>'),
    2: ('Our Business', body('Businessword')),
    3: ('Risk Factors', '<table><tr><td>Risk Factors</td><td></td></tr></table>' + body('Riskword')),
    4: ('Risk Factors', body('Riskword')),
    5: ('Management Review', body('Mdnaword')),
    6: ('Financial Statements', body('Statementword') + body('Overlapword')),
}
INDEX_ROWS = (
    ('Part I', '', ''),
    ('Item 1.', 'Business:', ''),
    ('', 'General development of business', 'Pages 2 , 6'),
    ('Item 1A.', 'Risk Factors', 'Pages 3 - 4'),
    ('Item 1B.', 'Unresolved Staff Comments', 'None'),
    ('Part II', '', ''),
    ('Item 7.', 'Management’s Discussion and Analysis', 'Page 5'),
    ('Item 8.', 'Financial Statements and Supplementary Data', 'Pages 6'),
    ('Part III', '', ''),
    ('Item 10.', 'Directors', '(a)'),
)


def index(rows=INDEX_ROWS):
    cells = ''.join('<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>' for row in rows)
    return '<h3>Form 10-K cross-reference index</h3><table><tr><td>Item Number</td><td>Item</td><td></td></tr>' \
        + cells + '</table>'


# The same filing with paragraph footers, bare page cells, footnote marks and a run-in Item 1A caption.
RUN_IN_PAGES = {**PAGES, 3: ('Risk Factors', f'<h3>Riskword summary</h3><p>RISK FACTORS. The following Riskword '
                             f'factors {LONG}</p>' + body('Riskword'))}
RUN_IN_ROWS = tuple((r[0], r[1], {'Pages 2 , 6': '2, 6', 'Pages 3 - 4': '3-4', 'None': 'Not applicable',
                                  'Page 5': '5', 'Pages 6': '6', '(a)': '7, (a)'}.get(r[2], r[2])) for r in INDEX_ROWS)


def html(pages=None, numbers=None, rows=INDEX_ROWS, style='table'):
    pages = pages or PAGES
    numbers = numbers or {n: n for n in (*pages, 7)}
    printed = ''.join(content + footer(title, numbers[n], style) for n, (title, content) in pages.items())
    return printed + index(rows) + footer('Exhibits', numbers[7], style)


def labels_by_marker(source):
    from stock_mates.research.report_source_first import annual_layout_chunk_items
    labels = annual_layout_chunk_items(source, scope_policy=POLICY)
    markers = ('Coverword', 'Businessword', 'Riskword', 'Mdnaword', 'Statementword', 'Overlapword')
    return {m: {labels.get(c.chunk_id) for c in source.chunks if m in c.body} for m in markers}


# Page column first and start pages only: each single page runs to the next listed start page. The body
# prints caption headings, and Item 7 (pages 5-5) is listed as a range.
START_PAGES = {**PAGES, 3: ('Risk Factors', '<h2>RISK FACTORS</h2>' + body('Riskword'))}
START_ROWS = (('', 'Part I', ''), ('2', 'ITEM 1', 'Business'), ('3', 'ITEM 1A.', 'Risk Factors'),
              ('', 'ITEM 1B.', 'Unresolved Staff Comments'), ('', 'Part II.', ''), ('5 - 5', 'ITEM 7', 'MD&amp;A'),
              ('6', 'ITEM 8', 'Financial Statements'), ('7', 'ITEM 10', 'Directors'), ('7', 'ITEM 15', 'Exhibits'))
LAYOUTS = {'table_footers': {}, 'paragraph_footers': dict(pages=RUN_IN_PAGES, rows=RUN_IN_ROWS, style='paragraph'),
           'start_pages': dict(pages=START_PAGES, rows=START_ROWS, style='paragraph')}


@pytest.mark.parametrize('layout', LAYOUTS)
def test_page_index_labels_items_by_printed_page(layout):
    from stock_mates.research.report_planner_led import build_candidate_pool, expand_candidates
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    from stock_mates.research.report_source_first import annual_layout_chunk_items, select_scoped_chunks
    source = annual(html(**LAYOUTS[layout]))
    cutoff = request_cutoff()
    labels = labels_by_marker(source)
    assert labels['Businessword'] == {('1',)} and labels['Riskword'] == {('1a',)}
    assert labels['Mdnaword'] == {('7',)} and labels['Coverword'] == {None}
    # A page listed for Items 1 and 8 carries both labels, so it is never foundation text.
    assert labels['Overlapword'] == ({('8',)} if layout == 'start_pages' else {('1', '8')})
    # Footers carry no label of their own: a chunk of footers alone is never Item text.
    layout_labels = annual_layout_chunk_items(source, scope_policy=POLICY)
    footer_only = [c for c in source.chunks if c.chunk_id in layout_labels
                   and re.fullmatch(r'.*\t\d+|\d+ 2031 ANNUAL REPORT|2031 ANNUAL REPORT \d+', c.body)]
    assert footer_only == []
    foundation = ' '.join(c.body for c in select_scoped_chunks(
        (source,), cutoff=cutoff, verify_parents=False, allow_annual_layout_items=True, scope_policy=POLICY))
    assert 'Businessword' in foundation and 'Riskword' in foundation
    assert not any(m in foundation for m in ('Coverword', 'Mdnaword', 'Statementword', 'Overlapword'))
    text = topic_text(source, POLICY)
    assert all(m in text for m in ('Businessword', 'Riskword', 'Mdnaword'))
    if layout == 'start_pages':
        return  # one pool round-trip per footer style keeps the test CPU flat
    assert not any(m in text for m in ('Coverword', 'Statementword', 'Overlapword'))
    pool = build_candidate_pool(sources=(source,), cutoff=cutoff, rankings={}, retain_inputs=True,
                                report_scope_policy=POLICY, byte_limit=655360)
    rows = ' '.join(r['body'] for r in expand_candidates(pool['factored']))
    assert 'Businessword' in rows and 'Mdnaword' not in rows
    replayed, *_ = replay_pool_inputs((source,), cutoff=cutoff, rankings={}, report_scope_policy=POLICY)
    assert sorted(replayed, key=lambda r: r['chunk_id']) == sorted(pool['inputs'], key=lambda r: r['chunk_id'])


def test_unmarked_selector_still_refuses_a_page_index_annual():
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        topic_text(annual(html()), None)


def request_cutoff():
    from tests.test_report_planner_led import request
    return request().requested_at


_ROWS = list(INDEX_ROWS)
CASES = {
    # A number cell that breaks the page sequence (a printed table, a skipped page): page positions are unknown.
    'skipped_page': dict(numbers={1: 1, 2: 2, 3: 3, 4: 5, 5: 6, 6: 7, 7: 8}),
    'repeated_page': dict(numbers={1: 1, 2: 2, 3: 3, 4: 3, 5: 4, 6: 5, 7: 6}),
    # Numbers printed in page headers shift every page by one, so the Item 1A caption is not on its first page.
    'header_numbers': dict(pages={**PAGES, 3: ('Risk Factors', body('Riskword')),
                                  2: ('Our Business', body('Businessword')
                                      + '<table><tr><td>Risk Factors</td><td></td></tr></table>')}),
    'no_item_1a': dict(rows=tuple(r for r in _ROWS if r[0] != 'Item 1A.')),
    'item_1a_without_pages': dict(rows=tuple(('Item 1A.', 'Risk Factors', 'None') if r[0] == 'Item 1A.' else r
                                             for r in _ROWS)),
    'items_out_of_order': dict(rows=(_ROWS[0], _ROWS[3], _ROWS[1], _ROWS[2], *_ROWS[4:])),
    'page_past_the_last_footer': dict(rows=tuple(('Item 1A.', 'Risk Factors', 'Pages 3 - 9') if r[0] == 'Item 1A.'
                                                 else r for r in _ROWS)),
    'reversed_range': dict(rows=tuple(('Item 1A.', 'Risk Factors', 'Pages 4 - 3') if r[0] == 'Item 1A.' else r
                                      for r in _ROWS)),
    'unreadable_pages': dict(rows=tuple(('Item 1A.', 'Risk Factors', 'See pages 3 to 4') if r[0] == 'Item 1A.'
                                        else r for r in _ROWS)),
    'two_footer_runs': dict(pages={**PAGES, 2: ('Our Business', body('Businessword') + ''.join(
        f'<p>Exhibit {n}</p>' for n in range(1, 8)))}),
    # Start pages: Item 1A's caption must open a block on its start page, and a start page needs a next one.
    'start_page_caption_elsewhere': dict(pages={**START_PAGES, 3: ('Risk Factors', body('Riskword')),
                                                4: ('Risk Factors', '<h2>RISK FACTORS</h2>' + body('Riskword'))},
                                         rows=START_ROWS, style='paragraph'),
    'two_page_cells': dict(rows=tuple(('3', 'Item 1A.', 'Risk Factors', '4') if r[0] == 'Item 1A.' else r
                                      for r in _ROWS)),
    # Start pages need every start: an unreadable Item 1B start, or an index that stops before Item 15 (split
    # across tables), would let Item 1A run over another Item's pages.
    'start_page_unreadable_neighbour': dict(
        pages=START_PAGES, style='paragraph',
        rows=tuple(('4 and 4', *r[1:]) if r[1] == 'ITEM 1B.' else r for r in START_ROWS)),
    'start_page_index_without_item_15': dict(pages=START_PAGES, style='paragraph', rows=START_ROWS[:-1]),
    # Blocks before a first footer numbered above 1 span unnumbered front matter and carry no label, so an
    # Item 1 printed on that first numbered page has no paragraph of its own.
    'unnumbered_front_matter': dict(
        pages={**PAGES, 1: ('Cover', body('Letterword'))}, numbers={n: n + 1 for n in range(1, 8)},
        rows=tuple(('Item 1.', 'Business:', 'Page 2') if r[0] == 'Item 1.' else
                   ('Item 1A.', 'Risk Factors', 'Pages 4 - 5') if r[0] == 'Item 1A.' else r
                   for r in _ROWS if r[0] in {'Part I', 'Item 1.', 'Item 1A.'})),
    'thin_item_1a': dict(pages={**PAGES, 3: ('Risk Factors', '<table><tr><td>Risk Factors</td><td></td></tr></table>'
                                             '<p>Riskword short.</p>'),
                                4: ('Risk Factors', '<p>Riskword short.</p>')}),
}


@pytest.mark.parametrize('case', CASES)
def test_ambiguous_page_index_refuses(case):
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        topic_text(annual(html(**CASES[case])), POLICY)


def test_page_index_never_changes_headed_or_labelled_annuals():
    from stock_mates.research.report_source_first import annual_layout_chunk_items
    headed = annual('<h2>Item 1. Business</h2>' + body('Businessword') + footer('Business', 1)
                    + '<h2>Item 1A. Risk Factors</h2>' + body('Riskword') + footer('Risk Factors', 2)
                    + index() + footer('Index', 3))
    assert annual_layout_chunk_items(headed, scope_policy=POLICY) == {}


def test_a_short_numbered_run_elsewhere_does_not_refuse():
    pages = {**PAGES, 2: ('Our Business', body('Businessword') + '<p>Phase 1</p><p>Phase 2</p>')}
    assert labels_by_marker(annual(html(pages=pages)))['Riskword'] == {('1a',)}
