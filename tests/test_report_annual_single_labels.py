"""10-K Item labels printed alone (#1126 one-cell banner tables and paragraphs, #1128 an ``Item`` word split by a
span boundary, a period separator, two-cell row labels whose caption may be empty), kept by report-notes-scope.v16."""
from __future__ import annotations

import pytest

from tests.test_report_planner_led import request
from tests.test_report_source_first import _filing

POLICY = 'report-notes-scope.v16'  # #1185: the only notes-scope version
LONG = ' '.join(['This paragraph describes recurring enterprise operations in detail.'] * 4)
CAPTIONS = {'1': 'BUSINESS', '1A': 'RISK FACTORS', '1B': 'UNRESOLVED STAFF COMMENTS', '2': 'PROPERTIES',
            '7': 'MANAGEMENT’S DISCUSSION AND ANALYSIS', '8': 'FINANCIAL STATEMENTS', '15': 'EXHIBITS'}
MARKERS = {'1': 'Businessword', '1A': 'Riskword', '1B': 'Staffword', '2': 'Propertyword', '7': 'Mdnaword',
           '8': 'Statementword',
           '15': 'Exhibitword'}
TOC = ('<table>' + ''.join(f'<tr><td>Item {i}.</td><td>{c.title()}</td><td>{n}</td></tr>'
                           for n, (i, c) in enumerate(CAPTIONS.items(), 3)) + '</table>')


def banner(text):
    return f'<table><tr><td></td><td></td></tr><tr><td colspan="2">{text}</td></tr></table>'


def paragraph(text):
    return f'<p>{text}</p>'


def split(text):
    """Extractor v1 joins adjacent inline spans with a space: ``<span>Ite</span><span>m 1.</span>`` reads ``Ite m 1.``."""
    return f'<span>{text[:3]}</span><span>{text[3:]}</span>'


def row(first, caption, *extra):
    return '<table><tr>' + ''.join(f'<td>{cell}</td>' for cell in (first, caption) + extra) + '</tr></table>'


def label(item, kind, caption=None):
    caption = caption or CAPTIONS[item]
    if kind == 'banner':
        return banner(f'ITEM {item} - {caption}')
    if kind == 'split':
        return paragraph(split(f'Item {item}. ') + f'<span>{caption.title()}</span>')
    if kind == 'row':
        # As in the retained filing, the body Item 1 row prints no caption: its caption cell is empty.
        return row(f'ITEM {item}.', '' if item == '1' else caption)
    return paragraph(f'Item {item}—{caption.title()}')


def region(item, paragraphs=5, text=LONG):
    marker = MARKERS[item]
    return f'<h3>{marker} overview</h3>' + ''.join(f'<p>{marker} {text}</p>' for _ in range(paragraphs))


# Item 2 follows 1B, so a 1B label the rule fails to see would leave a valid 1 -> 1A -> 2 start and let 1B
# text run on inside 1A: only the loose-label guard refuses those cases.
def html(kind='banner', items=('1', '1A', '1B', '2', '7', '8', '15'), *, labels=None, bodies=None, toc=TOC, part=True):
    labels, bodies = labels or {}, bodies or {}
    part = (banner('PART I') if kind == 'banner' else paragraph('PART I')) if part else ''
    # A paragraph label opens its own section, as in the retained filing, so Item text never shares its chunk.
    body = ''.join(('' if kind in {'banner', 'row'} else f'<h3>{MARKERS[item]} part</h3>') + labels.get(item, label(item, kind))
                   + bodies.get(item, region(item)) for item in items)
    return '<h1>FORM 10-K</h1><p>Coverword cover page.</p>' + toc + part + body


def annual(content):
    return _filing('10-K', '0000999001-26-000001', 1, content)


def topic_text(source, policy):
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    return ' '.join(c.body for c in eligible_topic_chunks((source,), cutoff=request().requested_at,
                                                           report_scope_policy=policy))


@pytest.mark.parametrize('kind', ['banner', 'paragraph', 'split', 'row'])
def test_single_item_labels_admit_only_item_1_and_1a(kind):
    from stock_mates.research.report_planner_led import build_candidate_pool, expand_candidates
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    from stock_mates.research.report_source_first import annual_layout_chunk_items, select_scoped_chunks
    policy = POLICY
    source = annual(html(kind))
    cutoff = request().requested_at
    # Fails before: unmarked runs keep refusing the anchor.
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        topic_text(source, None)
    foundation = ' '.join(c.body for c in select_scoped_chunks(
        (source,), cutoff=cutoff, verify_parents=False, allow_annual_layout_items=True, scope_policy=policy))
    assert 'Businessword' in foundation and 'Riskword' in foundation
    assert not any(m in foundation for m in ('Coverword', 'Staffword', 'Propertyword', 'Mdnaword', 'Statementword',
                                             'Exhibitword'))
    # Item 1B, 7 and 8 text is never labelled 1/1A.
    labels = annual_layout_chunk_items(source, scope_policy=policy)
    by_text = {m: {labels.get(c.chunk_id) for c in source.chunks if m in c.body} for m in MARKERS.values()}
    assert by_text['Staffword'] <= {('1b',)} and by_text['Propertyword'] <= {('2',)}
    assert by_text['Mdnaword'] <= {('7',)} and by_text['Statementword'] <= {('8',)}
    text = topic_text(source, policy)
    assert all(m in text for m in ('Businessword', 'Riskword', 'Mdnaword'))
    assert not any(m in text for m in ('Coverword', 'Statementword', 'Exhibitword'))
    if kind == 'row':
        return  # one pool round-trip per policy and label grammar keeps the test CPU flat
    pool = build_candidate_pool(sources=(source,), cutoff=cutoff, rankings={}, retain_inputs=True,
                                report_scope_policy=policy, byte_limit=655360)
    rows = ' '.join(r['body'] for r in expand_candidates(pool['factored']))
    assert 'Businessword' in rows and 'Staffword' not in rows and 'Mdnaword' not in rows
    replayed, *_ = replay_pool_inputs((source,), cutoff=cutoff, rankings={}, report_scope_policy=policy)
    assert sorted(replayed, key=lambda r: r['chunk_id']) == sorted(pool['inputs'], key=lambda r: r['chunk_id'])


def _without(items, *drop):
    return tuple(i for i in items if i not in drop)


ALL = ('1', '1A', '1B', '2', '7', '8', '15')
SHORT = 'Short body.'
BANNER_CASES = {
    'contents_banners_with_pages': dict(items=('1', '1A', '1B'), bodies={i: '<p>3</p>' for i in ALL}, toc=''),
    'contents_heading': dict(toc='<h2>Table of Contents</h2>', part=False),
    'contents_banners_with_descriptions': dict(items=('1', '1A', '1B'), toc='',
                                               bodies={i: '<p>Navigation description for the section.</p>' for i in ALL}),
    'contents_banners_then_body': dict(toc=''.join(banner(f'ITEM {i} - {CAPTIONS[i]}') + '<p>3</p>'
                                                   for i in ('1', '1A', '1B'))),
    'page_number_cell': dict(labels={'1A': '<table><tr><td>ITEM 1A - RISK FACTORS</td><td>15</td></tr></table>'}),
    'repeated_page_header': dict(bodies={'1A': region('1A') + banner('ITEM 1A - RISK FACTORS') + region('1A')}),
    'item_1a_then_7': dict(items=_without(ALL, '1B', '2')),
    'item_1_then_1b': dict(items=_without(ALL, '1A')),
    'thin_body': dict(bodies={'1': region('1', 1), '1A': region('1A', 1)}),
    'no_long_item_1a_paragraph': dict(bodies={'1A': region('1A', 30, SHORT)}),
    'header_cell': dict(labels={'1B': '<table><tr><th>ITEM 1B - UNRESOLVED STAFF COMMENTS</th></tr></table>'}),
    'list_item': dict(labels={'1B': '<ul><li>ITEM 1B - UNRESOLVED STAFF COMMENTS</li></ul>'}),
    'overlong_cell': dict(labels={'1B': banner('ITEM 1B - ' + 'X' * 257)}),
    'bullet_cell': dict(labels={'1B': banner('• ITEM 1B - UNRESOLVED STAFF COMMENTS')}),
    'bullet_paragraph': dict(labels={'1B': paragraph('• Item 1B. Unresolved Staff Comments')}),
    'plural_cell': dict(labels={'1B': banner('ITEMS 1B - UNRESOLVED STAFF COMMENTS')}),
    'plural_paragraph': dict(labels={'1B': paragraph('Items 1B. Unresolved Staff Comments')}),
    'unspaced_cell': dict(labels={'1B': banner('ITEM1B - UNRESOLVED STAFF COMMENTS')}),
    'numbered_cell': dict(labels={'1B': banner('1. ITEM 1B - UNRESOLVED STAFF COMMENTS')}),
    'period_cell': dict(labels={'1B': banner('ITEM 1B. UNRESOLVED STAFF COMMENTS')}),
    'part_prefixed_cell': dict(labels={'1B': banner('PART I — ITEM 1B UNRESOLVED STAFF COMMENTS')}),
    'unsupported_item_8': dict(labels={'8': banner('ITEM 8. FINANCIAL STATEMENTS')}),
    'malformed_two_cell_row': dict(labels={'1B': '<table><tr><td>Item 1B.</td><td>STAFF</td></tr></table>'}),
    'cross_reference_index_in_1a': dict(bodies={'1A': region('1A') + '<table><tr><td>Item 7.</td><td>MD&amp;A</td></tr>'
                                                '<tr><td>Item 8.</td><td>Statements</td></tr></table>' + region('1A')}),
    'one_row_contents_table': dict(toc='<table><tr><td>Item 1.</td><td>Business</td><td>3</td></tr></table>'),
    'mixed_label_kinds': dict(labels={'1B': paragraph('Item 1B—Unresolved Staff Comments')}),
}
PARAGRAPH_CASES = {
    'forward_looking_repeat': dict(bodies={'1': region('1') + paragraph('Item 1A—Risk Factors')}),
    'running_header': dict(bodies={'1A': region('1A') + paragraph('Item 1A—Risk Factors') + region('1A')}),
    'item_7_inside_1a': dict(bodies={'1A': region('1A') + paragraph('Item 7—Management’s Discussion and Analysis')
                                     + region('1A')}),
    'reference_caption': dict(labels={'7': paragraph('Item 7—Management’s Discussion and Analysis included in this report')}),
    'trailing_period': dict(labels={'1B': paragraph('Item 1B—Unresolved Staff Comments.')}),
    'wrong_separator': dict(labels={'1B': paragraph('Item 1B. Unresolved Staff Comments')}),
    'contents_heading': dict(toc='<h2>Table of Contents</h2>', part=False),
}
SPLIT_7 = paragraph(split('Item 7. ') + 'Management’s Discussion and Analysis')
# v6 period labels in the navigation shapes the v5 dash cases cover.
SPLIT_CASES = {
    'contents_labels_with_pages': dict(items=('1', '1A', '1B'), bodies={i: '<p>3</p>' for i in ALL}, toc=''),
    'contents_labels_with_descriptions': dict(items=('1', '1A', '1B'), toc='',
                                              bodies={i: '<p>Navigation description for the section.</p>' for i in ALL}),
    'contents_labels_then_body': dict(toc=''.join(label(i, 'split') + '<p>3</p>' for i in ('1', '1A', '1B'))),
    'contents_heading': dict(toc='<h2>Table of Contents</h2>', part=False),
    'item_7_inside_1a': dict(bodies={'1A': region('1A') + SPLIT_7 + region('1A')}),
    'mixed_separators': dict(labels={'1B': paragraph(split('Item 1B—') + 'Unresolved Staff Comments')}),
    'split_colon': dict(labels={'1B': paragraph(split('Item 1B: ') + 'Unresolved Staff Comments')}),
    # A decimal is never a period separator, so this is not a 1B label and the guard refuses it.
    'decimal_number': dict(labels={'1B': paragraph(split('Item 1B.01 ') + 'Unresolved Staff Comments')}),
}
# The #962 Item 1B boundary list, in row form, plus the v6 spelling and split-label forms. The guard spells the word with
# any spacing, so it is wider than the one-space label grammar.
ROW_CASES = {
    'header_cell': dict(labels={'1B': '<table><tr><th>ITEM 1B.</th><td>UNRESOLVED STAFF COMMENTS</td></tr></table>'}),
    'list_item': dict(labels={'1B': '<ul><li>ITEM 1B. UNRESOLVED STAFF COMMENTS</li></ul>'}),
    'overlong_caption': dict(labels={'1B': row('ITEM 1B.', 'X' * 257)}),
    'bullet_cell': dict(labels={'1B': row('• ITEM 1B.', 'UNRESOLVED STAFF COMMENTS')}),
    'bullet_paragraph': dict(labels={'1B': paragraph('• Item 1B. Unresolved Staff Comments')}),
    'plural_cell': dict(labels={'1B': row('ITEMS 1B.', 'UNRESOLVED STAFF COMMENTS')}),
    'unspaced_cell': dict(labels={'1B': row('ITEM1B.', 'UNRESOLVED STAFF COMMENTS')}),
    'numbered_cell': dict(labels={'1B': row('1. ITEM 1B.', 'UNRESOLVED STAFF COMMENTS')}),
    'two_spaces': dict(labels={'1B': paragraph('I t e m 1B. Unresolved Staff Comments')}),
    'split_unspaced': dict(labels={'1B': paragraph('I tem1B. Unresolved Staff Comments')}),
    'split_cells': dict(labels={'1B': row('ITEM', '1B.', 'UNRESOLVED STAFF COMMENTS')}),
    'split_paragraphs': dict(labels={'1B': paragraph('ITEM') + paragraph('1B. Unresolved Staff Comments')}),
    'page_cell': dict(labels={'1B': row('ITEM 1B.', 'UNRESOLVED STAFF COMMENTS', '29')}),
    'second_filled_row': dict(labels={'1B': '<table><tr><td>ITEM 1B.</td><td>UNRESOLVED STAFF COMMENTS</td></tr>'
                                            '<tr><td>Item 7.</td><td>MD&amp;A</td></tr></table>'}),
    'paragraph_kind': dict(labels={'1B': paragraph('Item 1B. Unresolved Staff Comments')}),
    'repeated_1a': dict(bodies={'1A': region('1A') + row('ITEM 1A.', 'RISK FACTORS') + region('1A')}),
    'item_1_then_1b': dict(items=_without(ALL, '1A')),
    'contents_rows_alone': dict(items=('1', '1A', '1B'), bodies={i: '<p>3</p>' for i in ALL}, toc=''),
}
CASES = {'banner': BANNER_CASES, 'paragraph': PARAGRAPH_CASES, 'split': SPLIT_CASES, 'row': ROW_CASES}
@pytest.mark.parametrize(('kind', 'case'), [(k, c) for k, cases in CASES.items() for c in cases])
def test_ambiguous_single_item_labels_refuse(kind, case):
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        topic_text(annual(html(kind, **CASES[kind][case])), POLICY)


@pytest.mark.parametrize(('kind', 'sentence'), [('paragraph', 'See Item 1A—Risk Factors for more on these Businessword risks.'),
                                                ('split', 'See Ite m 1A. Risk Factors for more on these Businessword risks.')])
def test_cross_reference_sentence_is_ordinary_item_text(kind, sentence):
    text = topic_text(annual(html(kind, bodies={'1': region('1') + paragraph(sentence)})), POLICY)
    assert sentence in text


def test_item_column_header_is_ordinary_item_text():
    table = row('Item', 'Location within the notes') + '<p>Businessword column table follows.</p>'
    text = topic_text(annual(html('row', bodies={'1': region('1') + table})), POLICY)
    assert 'Location within the notes' in text


def test_single_labels_never_change_headed_or_two_cell_layouts():
    from stock_mates.research.report_source_first import annual_layout_chunk_items
    headed = annual('<h2>Item 1. Business</h2><p>Core contracts.</p><h2>Item 1A. Risk Factors</h2>'
                    '<p>Supply risk.</p>' + paragraph('Item 1B—Unresolved Staff Comments') + region('1B'))
    two_cell = annual('<div>PART I</div><table><tr><td>Item 1.</td><td>BUSINESS</td></tr></table>'
                      '<p>Core customer contracts.</p><table><tr><td>Item 1A.</td><td>RISK FACTORS</td></tr></table>'
                      '<p>Issuer supply risk.</p><table><tr><td>Item 1B.</td><td>STAFF</td></tr></table>'
                      + banner('ITEM 7 - MANAGEMENT’S DISCUSSION AND ANALYSIS') + region('7'))
    for source in (headed, two_cell):
        assert annual_layout_chunk_items(source, scope_policy=POLICY) == annual_layout_chunk_items(source, scope_policy=None)
        assert topic_text(source, POLICY) == topic_text(source, None)


def test_v8_is_the_producer_and_pairs_with_coverage():
    from stock_mates.research import report_coverage as coverage
    from stock_mates.research.report_notes_scope import POLICY as SCOPE, POLICIES
    assert SCOPE == POLICY and POLICIES == {POLICY}
    coverage.validate_reach_pairing(coverage.POLICY, coverage.POOL_POLICY, SCOPE)
