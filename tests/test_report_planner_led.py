"""Planner-led report primitives: real admission and zero-network evidence paths."""
from tests.plan_replies import as_context
import json

import pytest
from tests.section_writer import parse as section_parse

from tests.model_selection import OPENAI_PROFILE
from tests.model_selection import pool_configuration
from stock_mates.research.contracts import build_narrative_request_context
from stock_mates.retrieval.hybrid import HybridComponentRankingV1
from tests.test_report_source_first import _filing, _v6_annual


def planner_only_capacity():
    # The adaptive capacity admission has no pre-adaptive path (#1185): the policy and its pool bound are required.
    return {'writer_request_bytes':0, 'receipt_bytes':0, 'source_closure_bytes':1, 'largest_source_object_bytes':1,
            'section_plan_request_bytes':0, 'capacity_policy':'report-adaptive-capacity.v3', 'pool_byte_limit':1000,
            'guidance_headroom_bytes':4096, 'model_profile':'gpt-6-luna'}


def configured():
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    return pool_configuration()


def request():
    return build_narrative_request_context(
        request_id='fixture-report', symbol='AAPL',
        question='Explain the business and its material risks using relevant evidence.',
        requested_at='2026-01-04T00:00:00.000000Z')


def component(ranking, *, dense=False, scope='a'*64):
    return HybridComponentRankingV1(
        kind='ranking', strategy_id=('dense-objective-cosine-rrf60.v1' if dense else
                                    'existing-variant-rrf-k60.v1'),
        scope_digest=scope, ranking=tuple(ranking), lineage_digest='b'*64,
        coverage_complete=True, availability_code='ok')


def test_topic_scope_preserves_annual_beyond_three_newer_filings_and_excludes_finance():
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Core contracts.</p>'
        '<h2>Item 7. Management Discussion</h2><p>Operating trends.</p>'
        '<h2>Item 8. Financial Statements</h2><p>Excluded notes.</p>'
        '<h2>Item 15. Exhibits</h2><p>Excluded exhibits.</p>'))
    events=tuple(_filing('10-Q',f'0000999001-26-00000{i}',i,
        '<h1>Part I</h1><h2>Item 1. Financial Statements</h2><p>Excluded estimates.</p>'
        '<h2>Item 2. Management Discussion</h2><p>Contract update.</p>')for i in (2,3,4))
    chunks=eligible_topic_chunks((annual,*events),cutoff=request().requested_at)
    text=' '.join(c.body for c in chunks)
    assert 'Core contracts.' in text and 'Operating trends.' in text
    assert 'Excluded' not in text
    assert len({c.snapshot_id for c in chunks})==4


def test_annual_layout_table_items_preserve_native_chunks_and_exclusions():
    from stock_mates.research.report_planner_led import (
        build_candidate_pool, eligible_topic_chunks, expand_candidates,
    )
    from stock_mates.research.report_source_first import select_scoped_chunks

    annual=_filing('10-K','0000999001-26-000001',1,
        '<h2>TABLE OF CONTENTS</h2><table><tr><td>Item 1.</td>'
        '<td>Business</td><td>3</td></tr></table><p>Navigation only.</p>'
        '<div>PART I</div><table><tr><td>Item 1.</td><td>BUSINESS</td></tr></table>'
        '<p>Core customer contracts.</p>'
        '<table><tr><td>Item 1A.</td><td>RISK FACTORS</td></tr></table>'
        '<p>Issuer supply risk.</p>'
        '<div>PART I</div><table><tr><td>Item 1B.</td><td>STAFF COMMENTS</td></tr></table>'
        '<p>No staff comments.</p><div>PART II</div>'
        '<table><tr><td>Item 8.</td><td>FINANCIAL STATEMENTS</td></tr></table>'
        '<p>Excluded statement note.</p><div>PART IV</div>'
        '<table><tr><td>Item 15.</td><td>EXHIBITS</td></tr></table>'
        '<p>Excluded exhibit.</p>')
    # The exhaustive historical scope retains its existing fail-closed meaning.
    with pytest.raises(ValueError,match='annual_sections_unavailable'):
        select_scoped_chunks((annual,),cutoff=request().requested_at,verify_parents=False)
    chunks=eligible_topic_chunks((annual,),cutoff=request().requested_at)
    text=' '.join(c.body for c in chunks)
    assert 'Core customer contracts.' in text and 'Issuer supply risk.' in text
    assert 'Excluded' not in text and 'Navigation only.' not in text
    assert all(c in annual.chunks for c in chunks)
    pool=build_candidate_pool(sources=(annual,),cutoff=request().requested_at,rankings={},
                              retain_inputs=True, byte_limit=655360)
    foundation=' '.join(r['body'] for r in expand_candidates(pool['factored']))
    assert 'Core customer contracts.' in foundation and 'Issuer supply risk.' in foundation
    assert 'No staff comments.' not in foundation and 'Excluded' not in foundation
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    replayed,*_=replay_pool_inputs((annual,),cutoff=request().requested_at,
                                  rankings={})
    assert sorted(replayed,key=lambda r:r['chunk_id'])==sorted(
        pool['inputs'],key=lambda r:r['chunk_id'])


@pytest.mark.parametrize('last_row',[
    '<tr><td>Item 1.</td><td>REPEATED BUSINESS</td></tr>',
    '<tr><td>Item 8.</td><td>FINANCIAL STATEMENTS</td><td>42</td></tr>',
])
def test_annual_layout_ambiguous_item_rows_still_fail_closed(last_row):
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    annual=_filing('10-K','0000999001-26-000001',1,
        '<div>PART I</div><table><tr><td>Item 1.</td><td>BUSINESS</td></tr></table>'
        '<p>Business detail.</p><table><tr><td>Item 1A.</td><td>RISK FACTORS</td>'
        '</tr></table><p>Risk detail.</p><table>'+last_row+'</table>')
    with pytest.raises(ValueError,match='annual_sections_unavailable'):
        eligible_topic_chunks((annual,),cutoff=request().requested_at)


@pytest.mark.parametrize('boundary', [
    'header_cell', 'list_item', 'overlong_paragraph', 'bullet_paragraph',
    'bullet_cell', 'plural_paragraph', 'plural_cell', 'no_space',
    'plural_no_space', 'numbered',
])
def test_unsupported_recovered_item_boundary_cannot_admit_staff_comments(boundary):
    from types import SimpleNamespace
    from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_heading, _annual_layout_html

    heading = _annual_layout_heading('Item 1B. Unresolved Staff Comments')
    replacement = {
        'header_cell': heading.replace('<td', '<th').replace('</td>', '</th>'),
        'list_item': '<ul><li>Item 1B. Unresolved Staff Comments</li></ul>',
        'overlong_paragraph': '<p>Item 1B. ' + 'X' * 257 + '</p>',
        'bullet_paragraph': '<p>\u2022 Item 1B. Unresolved Staff Comments</p>',
        'bullet_cell': _annual_layout_heading('\u2022 Item 1B. Unresolved Staff Comments'),
        'plural_paragraph': '<p>Items 1B. Unresolved Staff Comments</p>',
        'plural_cell': _annual_layout_heading('Items 1B. Unresolved Staff Comments'),
        'no_space': _annual_layout_heading('Item1B. Unresolved Staff Comments'),
        'plural_no_space': _annual_layout_heading('Items1B. Unresolved Staff Comments'),
        'numbered': _annual_layout_heading('1. Item 1B. Unresolved Staff Comments'),
    }[boundary]
    original = _filing('10-K', '0000999001-26-000001', 1,
                       _annual_layout_html().replace(heading, replacement))
    historical = original.document
    document = extract_sec_structural_document(original.snapshot, recover_annual_item_headings=True)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=original.snapshot.source_policy)
    annual = _v6_annual(SimpleNamespace(snapshot=original.snapshot, metadata=original.metadata,
                                      document=document, chunks=chunks))
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert document.model_dump_json() == historical.model_dump_json()


@pytest.mark.parametrize(('navigation', 'page_format'), [
    ('toc_pages', '{}'), ('toc_descriptions', '{}'), ('unlabelled_pages', '{}'),
    ('unlabelled_pages', 'Page {} of 100'), ('unlabelled_pages', 'p. {}'),
    ('unlabelled_pages', 'F-{}'), ('unlabelled_pages', 'Page: {}'),
])
def test_recovery_never_turns_a_table_of_contents_into_annual_evidence(navigation, page_format):
    from types import SimpleNamespace
    from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_heading

    content = '' if navigation == 'unlabelled_pages' else '<h2>Table of Contents</h2>'
    content += _annual_layout_heading('PART I')
    for label, page in [('Item 1. Business', '3'), ('Item 1A. Risk Factors', '7'),
                        ('Item 1B. Unresolved Staff Comments', '13')]:
        content += _annual_layout_heading(label) + '<p>' + page_format.format(page) + '</p>'
        if navigation == 'toc_descriptions':
            content += '<p>Navigation description for the linked section.</p>'
    original = _filing('10-K', '0000999001-26-000001', 1,
                       '<html><body>' + content + '</body></html>')
    document = extract_sec_structural_document(original.snapshot, recover_annual_item_headings=True)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=original.snapshot.source_policy)
    annual = _v6_annual(SimpleNamespace(snapshot=original.snapshot, metadata=original.metadata,
                                      document=document, chunks=chunks))
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert document.model_dump_json() == original.document.model_dump_json()


def test_existing_split_item_scope_keeps_v1_bytes_with_later_combined_tables():
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
    from tests.test_sec_structural_extraction import _annual_layout_html

    annual = _filing('10-K', '0000999001-26-000001', 1,
        '<html><body><div>PART I</div>'
        '<table><tr><td>Item 1.</td><td>BUSINESS</td></tr></table>'
        '<p>Existing business overview.</p>'
        '<table><tr><td>Item 1A.</td><td>RISK FACTORS</td></tr></table>'
        '<p>Existing risk factors.</p>' + _annual_layout_html() + '</body></html>')
    assert eligible_topic_chunks((annual,), cutoff=request().requested_at)
    recovered = extract_sec_structural_document(annual.snapshot, recover_annual_item_headings=True)
    assert recovered.model_dump_json() == annual.document.model_dump_json()


def _verified_recovered_annual(content):
    from types import SimpleNamespace
    from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3

    original = _filing('10-K', '0000999001-26-000001', 1, content)
    document = extract_sec_structural_document(original.snapshot, recover_annual_item_headings=True)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=original.snapshot.source_policy)
    annual = _v6_annual(SimpleNamespace(snapshot=original.snapshot, metadata=original.metadata,
                                      document=document, chunks=chunks))
    return original, annual


@pytest.mark.parametrize('boundary', [
    '<b>It</b><b>em 1B. Unresolved Staff Comments</b>',
    '<span>It</span><span>em 1B. Unresolved Staff Comments</span>',
    '<strong>I</strong><span>t</span><b>e</b><em>m 1B. Unresolved Staff Comments</em>',
    '<section><b>It</b><span>em 1B. Unresolved Staff Comments</span></section>',
    '<div><b>It</b><span>em 1B. Unresolved Staff Comments</span></div>',
    '<p><b>It</b><span>em 1B. Unresolved Staff Comments</span></p>',
    '<b><span>It</span></b><span><em>em 1B. Unresolved Staff Comments</em></span>',
    '<b>It</b>em 1B. Unresolved Staff Comments',
    '<span>It</span><span>em 1B. ' + 'Long caption ' * 40 + '</span>',
    '<b>It</b>' + '<span></span>' * 7 + '<b>em 1B. Unresolved Staff Comments</b>',
    '<mark>It</mark><mark>em 1B. Unresolved Staff Comments</mark>',
    '<b>It</b><wbr><b>em 1B. Unresolved Staff Comments</b>',
    '<b><span>It</span><span>em 1B. Unresolved Staff Comments</span><br></b>',
    '<b><span>It</span><span>em 1B. Unresolved Staff Comments</span><span hidden>Hidden.</span></b>',
    'It<span>em 1B. Unresolved Staff Comments</span>',
    '<b>' + '(a)' * 700 + 'It</b><span>em 1B. Unresolved Staff Comments</span>',
    '<b>' + '(iii)' * 410 + 'It</b><span>em 1B. Unresolved Staff Comments</span>',
    '<b>' + '(example)' * 700 + 'It</b><span>em 1B. Unresolved Staff Comments</span>',
    '<ins>It</ins><ins>em 1B. Unresolved Staff Comments</ins>',
    '<del>It</del><del>em 1B. Unresolved Staff Comments</del>',
    '<label>It</label><label>em 1B. Unresolved Staff Comments</label>',
    '<tt>It</tt><tt>em 1B. Unresolved Staff Comments</tt>',
    '<big>It</big><big>em 1B. Unresolved Staff Comments</big>',
    '<ix:nonnumeric>It</ix:nonnumeric><ix:nonnumeric>em 1B. Unresolved Staff Comments</ix:nonnumeric>',
])
def test_recovery_refuses_adjacent_inline_boundary_fragments(boundary):
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_heading, _annual_layout_html

    original, annual = _verified_recovered_annual(_annual_layout_html().replace(
        _annual_layout_heading('Item 1B. Unresolved Staff Comments'), boundary))
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert annual.document.model_dump_json() == original.document.model_dump_json()
    assert annual.chunks == original.chunks


@pytest.mark.parametrize('extra', [
    '<p>It</p><p>em 1B denotes a separate example.</p>',
    '<div>It</div><div>em 1B denotes a separate example.</div>',
    '<span>It</span><p>A separate paragraph intervenes.</p><span>em 1B denotes an example.</span>',
    '<span>It</span><b><p></p></b><span>em 1B denotes an example.</span>',
    '<span>It</span><span hidden>Excluded intervening content.</span><span>em 1B denotes an example.</span>',
    '<span>Our enterprise </span><b>software contracts.</b>',
    '<b>' + '(a)' * 128 + ' ordinary prose.</b><span>Additional business details.</span>',
    '<span>' + 'Ordinary business narrative. ' * 128 + '</span><b>More customer details.</b>',
    '<span>Our ordinary business narrative refers to ' + ' ' * 256 + 'It</span><b>em 1B for details.</b>',
    '<b>Our enterprise </b>' + '<span></span>' * 128 + '<b>software contracts.</b>',
])
def test_fragment_boundary_scan_preserves_separate_blocks_and_normal_inline_content(extra):
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_html

    original, annual = _verified_recovered_annual(_annual_layout_html().replace(
        '<p>Enterprise software contracts.</p>', '<p>Enterprise software contracts.</p>' + extra))
    selected = select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert annual.document.extractor_version == 'sec-structural-visible-extractor.v2'
    body = ' '.join(chunk.body for chunk in selected)
    assert 'Enterprise software contracts.' in body
    assert 'Supply concentration creates material risk.' in body
    assert 'Excluded staff comments.' not in body
    assert [(b.content, b.source_location) for b in annual.document.blocks] == [
        (b.content, b.source_location) for b in original.document.blocks]


@pytest.mark.parametrize('label', [
    'Item #1B.', 'Item No. 1B.', 'Item: 1B.', '(a) Item 1B.',
    '[iv] Item 1B.', 'b) Item 1B.', '(2) (a) Item 1B.',
    'Item number 1B.', 'Item — 1 B.', 'Items : 1B.',
    '(a) Item&nbsp;No.&nbsp;1B.', '<span>Item</span> # <b>1B.</b>',
    '(a) — Item 1B.', 'a: Item 1B.',
    'a] Item 1B.', 'A — Item 1B.', '<span>It</span><span>em 1B.</span>',
])
@pytest.mark.parametrize('layout', ['table', 'paragraph'])
def test_recovery_refuses_uncertain_boundary_variants(label, layout):
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_heading, _annual_layout_html

    text = label + ' Unresolved Staff Comments'
    replacement = (_annual_layout_heading(text) if layout == 'table' else '<p>' + text + '</p>')
    original, annual = _verified_recovered_annual(_annual_layout_html().replace(
        _annual_layout_heading('Item 1B. Unresolved Staff Comments'), replacement))
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert annual.document.model_dump_json() == original.document.model_dump_json()
    assert annual.chunks == original.chunks


@pytest.mark.parametrize(('title', 'body'), [
    ('<h1>Contents</h1>', 'Navigation description for the linked section.'),
    ('<h2>CONTENTS:</h2>', 'Navigation description for the linked section.'),
    ('<h1><span>Table of</span> <b>Contents</b> (continued)</h1>', 'Issuer business and risks.'),
    ('<h2>Contents — Annual Report</h2>', 'Issuer business and risks.'),
    ('', 'See page 3'), ('', 'Pages 3 and 20'), ('', 'Page 3 (continued)'),
    ('', 'See <span>pages</span> 3, 7 &amp; 20.'), ('', 'pp. iii–iv (continued).'),
    ('', 'Refer to page 3 for additional details.'),
    ('', 'See the following page for further information.'),
    ('', '<a href="#business">Enterprise software contracts.</a>'),
    ('', 'Business overview'), ('', 'Next section.'),
    ('', 'Click here for additional information.'),
    ('', 'Navigate to the appropriate section.'),
    ('', 'Business overview on folio iii.'),
    ('', 'For additional information, follow the link.'),
    ('', '<span>Cl</span><span>ick here for additional information.</span>'),
])
def test_recovery_requires_positive_body_evidence_outside_navigation(title, body):
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_heading

    content = title + _annual_layout_heading('PART I')
    for label in ('Item 1. Business', 'Item 1A. Risk Factors', 'Item 1B. Unresolved Staff Comments'):
        content += _annual_layout_heading(label) + '<p>' + body + '</p>'
    original, annual = _verified_recovered_annual('<html><body>' + content + '</body></html>')
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert annual.document.model_dump_json() == original.document.model_dump_json()
    assert annual.chunks == original.chunks


@pytest.mark.parametrize('boundary', [
    '<table><tr><td>Item #</td><td>1B. Unresolved Staff Comments</td></tr></table>',
    '<table><tr><td>Item No.</td><td>1B.</td><td>Unresolved Staff Comments</td></tr></table>',
    '<p><b>Item</b></p><p>1B. Unresolved Staff Comments</p>',
])
def test_recovery_refuses_boundary_labels_split_across_blocks(boundary):
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_heading, _annual_layout_html

    original, annual = _verified_recovered_annual(_annual_layout_html().replace(
        _annual_layout_heading('Item 1B. Unresolved Staff Comments'), boundary))
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert annual.document.model_dump_json() == original.document.model_dump_json()


@pytest.mark.parametrize('position', ['before', 'inside'])
def test_recovery_preserves_unclassified_contents_labels(position):
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_heading, _annual_layout_html

    content = _annual_layout_html()
    navigation = _annual_layout_heading('Contents')
    marker = _annual_layout_heading(
        'PART I' if position == 'before' else 'Item\u00a01A.\u00a0Risk Factors')
    # A table title is not a native heading; its prose is still navigation.
    content = content.replace(marker, navigation + marker)
    original, annual = _verified_recovered_annual(content)
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert annual.document.model_dump_json() == original.document.model_dump_json()


@pytest.mark.parametrize('change', [
    'spacing', 'inline_markup', 'list_body', 'table_body', 'cross_reference', 'repeated_enumerators',
    'native_toc', 'native_contents',
    'linked_contents',
])
def test_recovery_valid_controls_preserve_scope_and_locations(change):
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_sec_structural_extraction import _annual_layout_html

    content = _annual_layout_html()
    if change == 'spacing':
        content = content.replace('Item', 'ITEM').replace('1B.', '1B.\n\t')
    elif change == 'inline_markup':
        content = content.replace('Item 1B.', '<b>Item</b> <span>1B.</span>')
    elif change == 'list_body':
        content = content.replace('<p>', '<ul><li>').replace('</p>', '</li></ul>')
    elif change == 'table_body':
        content = content.replace('<p>', '<table><tr><td>').replace('</p>', '</td></tr></table>')
    elif change == 'cross_reference':
        content = content.replace('Enterprise software contracts.',
                                  'Our enterprise software contracts are discussed in Item 1B.')
    elif change == 'repeated_enumerators':
        content = content.replace('<body>', '<body><p>' + '(a)' * 128 + ' ordinary prose.</p>')
    elif change in {'native_toc', 'native_contents'}:
        from tests.test_sec_structural_extraction import _annual_layout_heading
        title = 'Table of Contents' if change == 'native_toc' else 'Contents'
        navigation = '<h1>Annual Report</h1><h2>Overview</h2><h3>' + title + '</h3>'
        for label in ('PART I', 'Item 1. Business', 'Item 1A. Risk Factors',
                      'Item 1B. Unresolved Staff Comments'):
            navigation += _annual_layout_heading(label) + '<p>See page 3.</p>'
        content = content.replace('<body>', '<body>' + navigation + '<h3>Filing body</h3>')
    elif change == 'linked_contents':
        from tests.test_sec_structural_extraction import _annual_layout_heading
        navigation = '<div><a href="#contents">Table of Contents</a></div>'
        for label in ('PART I', 'PART II'):
            marker = _annual_layout_heading(label)
            content = content.replace(marker, navigation + marker)
    original, annual = _verified_recovered_annual(content)
    selected = select_scoped_chunks((annual,), cutoff=request().requested_at)
    assert [chunk.body for chunk in selected] == [
        ('Our enterprise software contracts are discussed in Item 1B.'
         if change == 'cross_reference' else 'Enterprise software contracts.'),
        'Supply concentration creates material risk.',
    ]
    assert annual.document.extractor_version == 'sec-structural-visible-extractor.v2'
    assert [(b.content, b.source_location) for b in annual.document.blocks] == [
        (b.content, b.source_location) for b in original.document.blocks]


def test_hybrid_is_common_scope_and_all_topics_fallback_together():
    from stock_mates.research.report_planner_led import fuse_topic_rankings
    lexical={'T1':component(('c1','c2')),'T2':component(('c2','c3'))}
    dense={'T1':component(('c3','c1'),dense=True),'T2':component(('c3','c2'),dense=True)}
    result=fuse_topic_rankings(lexical=lexical,dense=dense,eligible_ids=('c1','c2','c3'))
    assert result['mode']=='hybrid'
    from stock_mates.retrieval.hybrid import fuse_equal_weight_rrf_v1
    assert result['rankings']['T1']==list(fuse_equal_weight_rrf_v1(('c1','c2'),('c3','c1')))
    dense['T2']=component(('c3',),dense=True,scope='c'*64)
    fallback=fuse_topic_rankings(lexical=lexical,dense=dense,eligible_ids=('c1','c2','c3'))
    assert fallback['mode']=='lexical_fallback'
    assert fallback['rankings']=={'T1':['c1','c2'],'T2':['c2','c3']}
    assert fallback['unavailable_code']=='hybrid_scope_incompatible'
    assert fallback['components']['T1']['dense']


def test_malformed_lexical_ranking_is_never_returned_as_fallback():
    from stock_mates.research.report_planner_led import fuse_topic_rankings
    with pytest.raises(ValueError,match='topic_lexical_scope_invalid'):
        fuse_topic_rankings(lexical={'T1':component(('outside',))},dense=None,
                            eligible_ids=('c1',))


def test_factoring_keeps_distinct_native_occurrences_and_checks_expansion():
    from stock_mates.research.report_planner_led import factor_candidates,expand_candidates
    one=_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Recurring supply risks.</p>').chunks[0]
    two=_filing('10-Q','0000999001-26-000002',2,
        '<h2>Item 1A. Risks</h2><p>Recurring supply risks.</p>').chunks[0]
    rows=[{'id':'c1','chunk_id':one.chunk_id,'body':one.body,'context':one.context,
           'form':'10-K','topics':['T1']},
          {'id':'c2','chunk_id':two.chunk_id,'body':two.body,'context':two.context,
           'form':'10-Q','topics':['T1','T2']}]
    factored=factor_candidates(rows)
    assert len(factored['bodies'])==1
    assert len(factored['occurrences'])==2
    assert expand_candidates(factored)==rows
    assert rows[0]['chunk_id']!=rows[1]['chunk_id']
    factored['bodies'][next(iter(factored['bodies']))]='Changed source.'
    with pytest.raises(ValueError,match='candidate_factoring_integrity'):
        expand_candidates(factored)


def test_pool_merges_routes_only_and_retains_topic_ranks():
    from stock_mates.research.report_planner_led import build_candidate_pool
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Core contracts.</p>'
        '<h2>Item 7. Discussion</h2><p>Material changes.</p>'))
    first,second=annual.chunks
    pool=build_candidate_pool(sources=(annual,),cutoff=request().requested_at,
                             rankings={'T1':[second.chunk_id,first.chunk_id],
                                       'T2':[first.chunk_id]}, byte_limit=655360)
    rows=pool['expanded']
    assert len(rows)==2
    assert next(x for x in rows if x['chunk_id']==first.chunk_id)['topic_ranks']=={'T1':2,'T2':1}
    assert {x['form'] for x in rows}=={'10-K'}
    assert pool['serialized_bytes']<=655360
    assert pool['omitted']==[]
    with pytest.raises(ValueError,match='topic_candidate_outside_scope'):
        build_candidate_pool(sources=(annual,),cutoff=request().requested_at,
                             rankings={'T1':['unbound']}, byte_limit=655360)


def test_pool_limit_is_serialized_bytes_and_accounts_for_omissions():
    from stock_mates.research.report_planner_led import build_candidate_pool
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Core contracts.</p>'))
    full=build_candidate_pool(sources=(annual,),cutoff=request().requested_at,rankings={}, byte_limit=655360)
    limited=build_candidate_pool(sources=(annual,),cutoff=request().requested_at,rankings={},
                                byte_limit=full['serialized_bytes']-1)
    assert limited['expanded']==[]
    assert len(limited['omitted'])==1
    assert 'candidate_pool_truncated' in limited['limitations']


def test_dense_scope_uses_one_real_embedding_batch_and_objective_only(tmp_path, caplog):
    from stock_mates.research.report_planner_led_runtime import retrieve_report_topics
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from tests.test_dense_retrieval import product_fixture, adapter, response, native_binding
    session, _kwargs, _request, root, directory, _index, rendered = product_fixture(tmp_path)
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    repo=ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection)
    calls=[]
    def transport(r):
        calls.append(json.loads(r.content))
        return response(r)
    embeddings=adapter(transport)
    binding=native_binding(root,rendered,directory)
    config=DenseProductConfiguration(embeddings,{root.subject_id:binding})
    plan={'plan_digest':'b'*64,'topics':[{'id':'T1','objective':'Explain supply contracts'},
                                        {'id':'T2','objective':'Explain material supplier risks'}]}
    try:
        result=retrieve_report_topics(root=root,symbol='AAPL',eligible_ids=tuple(c.chunk_id for c in root.candidates),
                                      plan=plan,index_repository=repo,dense_configuration=config)
        assert result['mode']=='hybrid'
        assert len(calls)==1
        assert calls[0]['input']==[t['objective']for t in plan['topics']]
        assert len(result['embedding_accounting'])==1
        assert result['embedding_accounting'][0]['provider_attempt_count']==1
        assert result['index_digest']==binding[1]
        assert result['components']['T1']['lexical']['scope_digest']==result['components']['T1']['dense']['scope_digest']
        # #1121: an adapter on another embedding profile is refused before any dispatch,
        # never turned into a lexical fallback.
        from tests.model_selection import VOYAGE_PROFILE as LOCAL_PROFILE
        embeddings.profile=LOCAL_PROFILE
        import logging
        caplog.set_level(logging.WARNING,logger='stock_mates.research.report_planner_led_runtime')
        with pytest.raises(ValueError,match='^report_embedding_binding_invalid$') as refused:
            retrieve_report_topics(root=root,symbol='AAPL',eligible_ids=tuple(c.chunk_id for c in root.candidates),
                                   plan=plan,index_repository=repo,dense_configuration=config)
        assert len(calls)==1
        assert refused.value.message in [r.getMessage() for r in caplog.records]
        # #1181: the refusal names both models and the fix; it never queries the index with another model.
        assert refused.value.message==('search index built with openai/text-embedding-3-small; selected '
            'local/voyage-4-nano; rebuild the index (Generate Report prepares one for the selected model)')
    finally:
        embeddings.close()
        session.close()
        session.bind.dispose()


def test_a_configured_dense_failure_refuses_after_retaining_charged_accounting(tmp_path):
    """Topic retrieval v2 (#1394 M8): with a dense configuration a failed query refuses the report; it never runs
    lexical-only. A run given no dense configuration (the only lexical mode; the product always gives one) still
    ranks every topic lexically."""
    import httpx
    from stock_mates.research.report_planner_led_runtime import retrieve_report_topics
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from tests.test_dense_retrieval import product_fixture, adapter, native_binding
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    session,_kwargs,_request,root,directory,_index,rendered=product_fixture(tmp_path)
    calls=[]
    def fail(r):
        calls.append(r)
        return httpx.Response(503,json={'error':{'message':'synthetic'}})
    embeddings=adapter(fail)
    config=DenseProductConfiguration(embeddings,{root.subject_id:native_binding(root,rendered,directory)})
    try:
        from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
        def run(configuration, accounting):
            return retrieve_report_topics(root=root,symbol='AAPL',eligible_ids=tuple(c.chunk_id for c in root.candidates),
                plan={'plan_digest':'b'*64,'topics':[{'id':'T1','objective':'Explain supplier risks'}]},
                index_repository=ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection),
                dense_configuration=configuration,accounting_sink=accounting.append)
        accounting=[]
        with pytest.raises(PlannerLedReportUnavailable,match='^report_dense_retrieval_unavailable$'):
            run(config,accounting)
        assert len(calls)==1
        assert [a.outcome for a in accounting]==['failed']  # the charged attempt still reaches the accounting
        result=run(None,[])
        assert result['mode']=='lexical_fallback' and result['unavailable_code']=='dense_index_unavailable'
        assert result['rankings']['T1']==result['components']['T1']['lexical']['ranking']
    finally:
        embeddings.close()
        session.close()
        session.bind.dispose()


def test_planner_prompt_is_producer_scoped_and_strict_on_native_wire(native):
    from stock_mates.research.report_planner import CORE, RESEARCH, research_request
    configuration = configured()
    messages,controls=research_request(request(), None, None, configuration)
    assert messages[0].content==CORE+RESEARCH
    assert controls.max_completion_tokens==8192
    native.client.complete(messages,controls=controls)
    wire=native.requests[-1]
    assert wire['response_format']['json_schema']['strict'] is True
    assert 'request_cutoff' not in json.loads(messages[-1].content)
    assert controls.reasoning_effort==configuration.planner.effort

from tests.test_llm_provider_attempts import native  # noqa: F401


def test_pool_binds_amendment_and_native_table_kind():
    from stock_mates.research.report_planner_led import build_candidate_pool
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Core contracts.</p>'))
    amendment=_filing('10-K/A','0000999001-26-000002',2,
        '<h2>Item 1. Business</h2><p>Corrected contract terms.</p>')
    pool=build_candidate_pool(sources=(annual,amendment),cutoff=request().requested_at,rankings={}, byte_limit=655360)
    assert all(row['body_kind']=='narrative' for row in pool['expanded'])
    original=next(row for row in pool['expanded'] if row['form']=='10-K')
    assert original['amendments'][0]['amendment_accession']==amendment.metadata.accession


def test_factoring_rejects_duplicate_aliases_even_with_distinct_chunks():
    from stock_mates.research.report_planner_led import factor_candidates, expand_candidates
    rows=[{'id':'c1','chunk_id':'first','body':'same','context':'one'},
          {'id':'c1','chunk_id':'second','body':'same','context':'two'}]
    with pytest.raises(ValueError,match='candidate_factoring_integrity'):
        expand_candidates(factor_candidates(rows))


def test_empty_or_mismatched_dense_topics_falls_back_for_every_topic():
    from stock_mates.research.report_planner_led import fuse_topic_rankings
    lexical={'T1':component(('c1',)),'T2':component(('c2',))}
    result=fuse_topic_rankings(lexical=lexical,dense={'T1':component(('c2',),dense=True)},
                              eligible_ids=('c1','c2'))
    assert result['mode']=='lexical_fallback'
    assert result['rankings']=={'T1':['c1'],'T2':['c2']}


@pytest.mark.parametrize('hybrid', [False, True])
def test_topic_fusion_reopens_without_index_or_embedding_adapter(tmp_path, hybrid):
    import subprocess
    import sys
    from stock_mates.research.report_planner_led_runtime import retrieve_report_topics
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from tests.test_dense_retrieval import product_fixture, adapter, native_binding
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    session,_kwargs,_request,root,directory,_index,rendered=product_fixture(tmp_path)
    embeddings=adapter()
    plan={'plan_digest':'b'*64,'topics':[{'id':'T1','objective':'Explain supplier risks'}]}
    try:
        result=retrieve_report_topics(root=root,symbol='AAPL',
            eligible_ids=tuple(c.chunk_id for c in root.candidates),plan=plan,
            index_repository=ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection),
            dense_configuration=DenseProductConfiguration(embeddings,
                {root.subject_id:native_binding(root,rendered,directory)}) if hybrid else None)
        retained={'root':root.model_dump(mode='json'),'plan':plan,'result':result}
        path=tmp_path/'rankings.json'
        path.write_text(json.dumps(retained))
        # Reopen after removing the fixture sources and both dense index files.
        embeddings.close()
        session.close()
        session.bind.dispose()
        (tmp_path/'research.sqlite3').unlink()
        (directory/'vectors.npy').unlink()
        (directory/'manifest.json').unlink()
        script=('import json,sys,pytest_socket; pytest_socket.disable_socket(); '
                'from stock_mates.research.report_planner_led import replay_report_topic_rankings; '
                'from tests.model_selection import OPENAI_PROFILE; '
                'p=json.load(open(sys.argv[1])); '
                'r=replay_report_topic_rankings(root=p["root"],plan=p["plan"],record=p["result"],profile=OPENAI_PROFILE); '
                'assert r==p["result"]["rankings"]; print("source-free replay verified")')
        reopened=subprocess.run([sys.executable,'-B','-c',script,str(path)],
                                check=True,capture_output=True,text=True)
        assert reopened.stdout.strip()=='source-free replay verified'
        from stock_mates.research.report_planner_led import replay_report_topic_rankings
        result['rankings']['T1']=['outside']
        with pytest.raises(ValueError,match='topic_replay_integrity'):
            replay_report_topic_rankings(root=root,plan=plan,record=result,profile=OPENAI_PROFILE)
    finally:
        embeddings.close()
        session.close()
        session.bind.dispose()


def _plan_report(client, path, envelopes=None):
    from stock_mates.research import report_planner
    from stock_mates.research.report_planner_led_runtime import plan_report
    inventory = {'policy': 'report-filing-inventory.v2', 'filings': []}
    return plan_report(request=request(), company_context=None, inventory=inventory,
                       view=report_planner.inventory_view(inventory, budget_bytes=1 << 20), client=client,
                       journal_path=path, configuration=configured(),
                       prospective_envelopes=envelopes or planner_only_capacity())


def test_planner_dispatch_is_single_use_and_journals_failed_output(tmp_path):
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    from stock_mates.llm.schemas import LLMResponse
    path=tmp_path/'attempt.jsonl'
    class Client:
        calls=0
        returned_model='gpt-6-luna'
        returned_service_tier='default'
        def complete(self,messages,*,controls):
            self.calls+=1
            assert path.exists()
            assert json.loads(path.read_text().splitlines()[2*(self.calls-1)])['outcome']=='reserved'
            return LLMResponse(text='{"outer":{}}',provider='openai',model='gpt-6-luna',
                route='openai/gpt-6-luna',finish_reason='stop',provider_attempt_count=1,
                usage_metadata={'prompt_tokens':20,'completion_tokens':10,'total_tokens':30})
    client=Client()
    with pytest.raises(PlannerLedReportUnavailable,match='^report_research_plan_invalid$'):
        _plan_report(client, path)
    assert client.calls==2  # the one repair
    events=[json.loads(line)for line in path.read_text().splitlines()]
    assert events[-1]['response']=='{"outer":{}}'
    assert events[-1]['usage_metadata']['total_tokens']==30
    with pytest.raises(FileExistsError):
        _plan_report(client, path)
    assert client.calls==2


def test_planner_transport_failure_reserves_unknown_usage_without_retry(tmp_path):
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    path=tmp_path/'failed.jsonl'
    class Client:
        calls=0
        def complete(self,*args,**kwargs):
            self.calls+=1
            raise RuntimeError('private diagnostic')
    client=Client()
    with pytest.raises(PlannerLedReportUnavailable,match='report_planner_unavailable'):
        _plan_report(client, path)
    assert client.calls==1
    raw=path.read_text()
    assert 'provider_exception_usage_unknown' in raw
    assert 'private diagnostic' not in raw


def test_planner_usage_assumption_violation_stops_with_journal(tmp_path):
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    from stock_mates.llm.schemas import LLMResponse
    from tests.plan_replies import plan_reply
    class Client:
        returned_model='gpt-6-luna'
        returned_service_tier='default'
        def complete(self,*args,**kwargs):
            return LLMResponse(text=plan_reply(),provider='openai',model='gpt-6-luna',
                route='openai/gpt-6-luna',finish_reason='stop',provider_attempt_count=1,
                usage_metadata={'prompt_tokens':1000000,'completion_tokens':10,'total_tokens':1000010})
    with pytest.raises(PlannerLedReportUnavailable,match='capacity_assumption_violated'):
        _plan_report(Client(), tmp_path/'capacity.jsonl')


def test_pool_refuses_an_empty_envelope_that_already_exceeds_its_bound():
    from stock_mates.research.report_planner_led import build_candidate_pool
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Core contracts.</p>'))
    with pytest.raises(ValueError,match='candidate_pool_limit_invalid'):
        build_candidate_pool(sources=(annual,),cutoff=request().requested_at,rankings={},byte_limit=1)


@pytest.mark.parametrize('label',['Exhibit 9.1','Exhibit 99.1'])
def test_exhibits_never_enter_through_topic_or_foundation_routes(label):
    from stock_mates.research.report_planner_led import eligible_topic_chunks,build_candidate_pool
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Core contracts.</p>'))
    event=_filing('8-K','0000999001-26-000002',2,
        f'<h2>Item 8.01 Other Events</h2><p>Contract update.</p><h3>{label}</h3><p>Excluded exhibit contents.</p>')
    sources=(annual,event)
    assert all('Excluded exhibit'not in c.body for c in eligible_topic_chunks(sources,cutoff=request().requested_at))
    pool=build_candidate_pool(sources=sources,cutoff=request().requested_at,rankings={}, byte_limit=655360)
    assert all('Excluded exhibit'not in c['body']for c in pool['expanded'])


def test_an_8k_source_never_enters_the_pool_or_its_replay():
    """#1145: reports use 10-K and 10-Q only, even when a stored build still holds an 8-K."""
    from stock_mates.research.report_planner_led import build_candidate_pool,eligible_topic_chunks
    from stock_mates.research.report_planner_led_receipt import replay_window
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,'<h2>Item 1. Business</h2><p>Core contracts.</p>'))
    event=_filing('8-K','0000999001-26-000002',2,'<h2>Item 8.01 Other Events</h2><p>Facility update.</p>')
    sources=(annual,event)
    assert {c.snapshot_id for c in eligible_topic_chunks(sources,cutoff=request().requested_at)}=={annual.metadata.snapshot_id}
    pool=build_candidate_pool(sources=sources,cutoff=request().requested_at,rankings={}, byte_limit=655360)
    assert all('Facility update' not in c['body'] for c in pool['expanded'])
    assert replay_window(sources)[0]==[annual]


def test_ambiguous_quarterly_item_one_fails_closed_but_part_two_legal_is_retained():
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Core contracts.</p>'))
    ambiguous=_v6_annual(_filing('10-Q','0000999001-26-000002',2,
        '<h2>Item 1. Financial Statements</h2><p>Excluded financial statement.</p>'))
    legal=_v6_annual(_filing('10-Q','0000999001-26-000003',3,
        '<h2>Part II</h2><h3>Item 1. Legal Proceedings</h3><p>Included legal development.</p>'))
    text=' '.join(c.body for c in eligible_topic_chunks((annual,ambiguous,legal),cutoff=request().requested_at))
    assert 'Excluded financial statement.'not in text
    assert 'Included legal development.'in text


def test_pool_resolves_amendment_against_pre_anchor_original_without_admitting_it():
    from stock_mates.research.report_planner_led import eligible_topic_chunks,build_candidate_pool
    prior=_v6_annual(_filing('10-Q','0000999001-26-000001',1,
        '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Prior quarter risks.</p>'))
    annual=_v6_annual(_filing('10-K','0000999001-26-000002',2,
        '<h2>Item 1. Business</h2><p>Annual business.</p>'))
    amendment=_filing('10-Q/A','0000999001-26-000003',3,
        '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Corrected prior risks.</p>')
    sources=(prior,annual,amendment)
    assert any(c.snapshot_id==amendment.metadata.snapshot_id for c in eligible_topic_chunks(sources,cutoff=request().requested_at))
    pool=build_candidate_pool(sources=sources,cutoff=request().requested_at,rankings={}, byte_limit=655360)
    assert all(c['snapshot_id']!=prior.metadata.snapshot_id for c in pool['expanded'])
    amended=next(c for c in pool['expanded']if c['snapshot_id']==amendment.metadata.snapshot_id)
    assert amended['amendments'][0]['original_accession']==prior.metadata.accession


@pytest.mark.parametrize('attempt_count',[1,2])
def test_native_exception_keeps_known_usage_and_physical_attempt_count(tmp_path,attempt_count):
    from stock_mates.llm import LLMProviderError
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    class Client:
        def complete(self,*args,**kwargs):
            error=LLMProviderError('private detail',provider_attempt_count=attempt_count)
            error.usage_metadata={'prompt_tokens':100,'completion_tokens':20,'total_tokens':120}
            raise error
    path=tmp_path/'native-error.jsonl'
    with pytest.raises(PlannerLedReportUnavailable):
        _plan_report(Client(), path)
    event=json.loads(path.read_text().splitlines()[-1])
    assert event['provider_attempt_count']==attempt_count
    assert event['usage_metadata']=={'prompt_tokens':100,'completion_tokens':20,'total_tokens':120}
    assert event['outcome']=='provider_exception_usage_known'
    assert 'private detail'not in path.read_text()


def test_planner_checks_prospective_later_envelopes_before_dispatch(tmp_path):
    class Forbidden:
        def complete(self,*args,**kwargs):pytest.fail('known later overflow dispatched planner')
    with pytest.raises(ValueError,match='pool_exceeds_writer_capacity'):
        _plan_report(Forbidden(), tmp_path/'unused.jsonl',
                     {**planner_only_capacity(),'writer_request_bytes':786433,'receipt_bytes':1})
    assert not (tmp_path/'unused.jsonl').exists()


@pytest.mark.parametrize('hybrid', [False, True])
@pytest.mark.parametrize('change', ['identity', 'objective', 'concepts', 'code_needs'])
def test_replay_binds_full_plan_for_both_modes(tmp_path, hybrid, change):
    import copy
    from stock_mates.research.report_planner_led_runtime import retrieve_report_topics
    from stock_mates.research.report_planner_led import replay_report_topic_rankings
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from tests.test_dense_retrieval import product_fixture, adapter, native_binding
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    session, _, _, root, directory, _index, rendered = product_fixture(tmp_path)
    embeddings = adapter()
    plan = {'plan_digest':'b'*64, 'topics':[{'id':'T1',
            'objective':'Explain supplier risks', 'concepts':['suppliers']}], 'code_needs':[]}
    try:
        record = retrieve_report_topics(root=root, symbol='AAPL',
            eligible_ids=tuple(c.chunk_id for c in root.candidates), plan=plan,
            index_repository=ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection),
            dense_configuration=(DenseProductConfiguration(embeddings,
                {root.subject_id:native_binding(root,rendered,directory)}) if hybrid else None))
        assert replay_report_topic_rankings(root=root, plan=plan, record=record, profile=OPENAI_PROFILE)==record['rankings']
        if hybrid and change=='identity':
            # #1121: retained queries must carry the receipt policy's embedding profile.
            from tests.model_selection import VOYAGE_PROFILE as LOCAL_PROFILE
            with pytest.raises(ValueError, match='topic_replay_integrity'):
                replay_report_topic_rankings(root=root, plan=plan, record=record, profile=LOCAL_PROFILE)
        changed = copy.deepcopy(plan)
        if change=='identity': changed['plan_digest']='c'*64
        elif change=='objective': changed['topics'][0]['objective']='Explain customer risks'
        elif change=='concepts': changed['topics'][0]['concepts']=['customers']
        else: changed['code_needs']=[{'id':'C1','objective':'Who leads the company?'}]
        with pytest.raises(ValueError, match='topic_replay_integrity'):
            replay_report_topic_rankings(root=root, plan=changed, record=record, profile=OPENAI_PROFILE)
    finally:
        embeddings.close(); session.close(); session.bind.dispose()


@pytest.mark.parametrize('parent', ['valid', 'missing', 'wrong_period', 'corrupt'])
def test_sqlite_planner_loader_retains_only_needed_amendment_provenance(tmp_path, parent):
    import sqlite3
    from types import SimpleNamespace
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository
    from stock_mates.storage.models import SecPrimaryFilingMetadataV2Row
    from stock_mates.research.report_planner_led_runtime import load_planner_led_sources
    from stock_mates.research.report_planner_led import build_candidate_pool
    from tests.test_whole_filing_coverage import _issuer_identity
    prior=_v6_annual(_filing('10-Q','0000999001-26-000001',1,
        '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Prior quarter risks.</p>'))
    if parent=='wrong_period':
        from datetime import date, datetime, timezone
        from tests.test_whole_filing_coverage import _filing_fixture
        prior=_v6_annual(_filing_fixture(form='10-Q',accession='0000999001-26-000001',
            accepted_at=datetime(2026,1,1,tzinfo=timezone.utc),report_date=date(2025,9,30),
            content='<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Prior quarter risks.</p>'))
    annual=_v6_annual(_filing('10-K','0000999001-26-000002',2,
        '<h2>Item 1. Business</h2><p>Annual business.</p>'))
    amendment=_filing('10-Q/A','0000999001-26-000003',3,
        '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Corrected prior risks.</p>')
    sources=(annual,amendment) if parent=='missing' else (prior,annual,amendment)
    engine=create_engine_for_path(tmp_path/'source.sqlite3'); init_database(engine)
    chunks=tuple(c for s in sources for c in s.chunks)
    build=build_document_index_metadata_v3(chunks=chunks,sqlite_version=sqlite3.sqlite_version)
    try:
        with create_session_factory(engine)() as session:
            for source in sources:
                DocumentSnapshotRepository(session).save(source.snapshot)
                SecPrimaryFilingMetadataV2Repository(session).save(source.metadata)
            ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).publish(
                build=build,structural_documents=tuple(s.document for s in sources),chunks=chunks,route_bindings=())
            session.commit()
            if parent=='corrupt':
                from sqlalchemy import update
                values={'snapshot_digest':'f'*64}
                session.execute(update(SecPrimaryFilingMetadataV2Row).where(
                    SecPrimaryFilingMetadataV2Row.snapshot_id==prior.metadata.snapshot_id).values(**values))
                session.commit()
            runner=SimpleNamespace(issuer_identities={'AAPL':_issuer_identity()},
                                   build_id=build.build_id,cutoff=request().requested_at)
            if parent=='corrupt':
                from stock_mates.retrieval.sec_primary_filing import SecPrimaryFilingMetadataError
                with pytest.raises(SecPrimaryFilingMetadataError): load_planner_led_sources(runner,session,'AAPL')
                return
            loaded,_=load_planner_led_sources(runner,session,'AAPL')
            pool=build_candidate_pool(sources=loaded,cutoff=request().requested_at,rankings={}, byte_limit=655360)
            assert all(r['snapshot_id']!=prior.metadata.snapshot_id for r in pool['expanded'])
            if parent=='valid':
                assert any(r['form']=='10-Q/A' for r in pool['expanded'])
                assert pool['limitations']==[]
                amended=next(r for r in pool['expanded'] if r['form']=='10-Q/A')
                assert amended['amendments'][0]['original_snapshot_id']==prior.metadata.snapshot_id
            else:
                assert pool['limitations']==['amendment_unresolved_annual_snapshot']
                assert {r['form'] for r in pool['expanded']}=={'10-K'}
    finally: engine.dispose()


def _pool_row(key, form, report_date, accepted, heading, size=900):
    # Equal-sized rows make the byte limit a row count: each id costs the same.
    return {'chunk_id':key*64,'body':key*size,'context':key.upper()*40,'snapshot_id':key*8,
            'snapshot_digest':key*64,'body_kind':'text','amendments':[],'section_id':key*16,
            'heading_path':list(heading),'form':form,'accession':key*20,'report_date':report_date,
            'acceptance_time':accepted,'topic_ranks':{},'foundation':True}


def _latest_quarter_rows():
    mdna=('Part I','Item 2. Management Discussion')
    return [_pool_row('a','10-K','2025-12-31','2026-02-13T00:00:00.000000Z',('Part I','Item 1. Business')),
            *[_pool_row(k,'10-Q','2026-03-31','2026-05-07T00:00:00.000000Z',mdna) for k in 'bc'],
            *[_pool_row(k,'10-Q','2026-06-30','2026-08-06T00:00:00.000000Z',mdna) for k in 'de'],
            *[_pool_row(k,'10-Q','2026-09-30','2026-10-28T00:00:00.000000Z',mdna) for k in 'fg']]


def _rows_limit(rows):
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_planner_led import factor_candidates
    return len(canonical_json_bytes_v1(factor_candidates(
        [{**row,'id':f'c{i}'} for i,row in enumerate(rows,1)])))


def _visible_limit(rows, total=9, structure=None):
    # v9 (#1219): the admission count, the lean rows' upper bounds in the writer request.
    from stock_mates.research.report_planner_led import writer_row_bound_bytes
    return 1+sum(writer_row_bound_bytes(row, structure or {}, total)+1 for row in rows)


def test_latest_quarter_priority_keeps_latest_10q_and_drops_older():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    rows=_latest_quarter_rows()
    limit=_rows_limit(rows[:5])
    old=bound_candidate_rows(rows,byte_limit=limit)
    assert [r['chunk_id'][0] for r in old['expanded']]==list('abcde')
    assert [r['chunk_id'][0] for r in old['omitted']]==list('fg')
    new=bound_candidate_rows(rows,byte_limit=_visible_limit(rows[:5]),priority_policy=POOL_PRIORITY_POLICY,
                             must_keep={},structure={},debt_rows=frozenset())
    # The oldest quarter is dropped; the rest keeps the v1 layout and numbering.
    assert [r['chunk_id'][0] for r in new['expanded']]==list('adefg')
    assert [r['id'] for r in new['expanded']]==['c1','c2','c3','c4','c5']
    assert [r['chunk_id'][0] for r in new['omitted']]==list('bc')
    assert new['serialized_bytes']==old['serialized_bytes']<=limit
    assert new['visible_bytes']<=_visible_limit(rows[:5])
    assert new['limitations']==['candidate_pool_truncated']


def test_latest_quarter_priority_orders_by_period_not_late_amendment():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    rows=_latest_quarter_rows()
    # A 10-Q/A for the oldest quarter accepted after the latest 10-Q does not outrank it.
    rows[1]={**rows[1],'form':'10-Q/A','acceptance_time':'2026-10-30T00:00:00.000000Z'}
    new=bound_candidate_rows(rows,byte_limit=_visible_limit(rows[:5]),priority_policy=POOL_PRIORITY_POLICY,must_keep={},structure={},debt_rows=frozenset())
    assert {r['chunk_id'][0] for r in new['expanded']}==set('adefg')


def test_latest_quarter_priority_ranks_a_missing_period_as_oldest():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    rows=_latest_quarter_rows()
    # candidate_row stores str(report_date), so an absent period arrives as 'None'.
    rows[5],rows[6]=({**row,'report_date':'None'} for row in rows[5:7])
    new=bound_candidate_rows(rows,byte_limit=_visible_limit(rows[:5]),priority_policy=POOL_PRIORITY_POLICY,must_keep={},structure={},debt_rows=frozenset())
    assert {r['chunk_id'][0] for r in new['omitted']}==set('fg')


def test_latest_quarter_priority_untruncated_pool_equals_v1():
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    rows=_latest_quarter_rows()
    old=bound_candidate_rows(rows,byte_limit=_rows_limit(rows))
    new=bound_candidate_rows(rows,byte_limit=_visible_limit(rows),priority_policy=POOL_PRIORITY_POLICY,must_keep={},
                             structure={},debt_rows=frozenset())
    new.pop('visible_bytes')
    assert old['omitted']==[] and canonical_json_bytes_v1(new)==canonical_json_bytes_v1(old)


def test_latest_quarter_priority_default_is_v1_and_rejects_unknown_policy():
    from stock_mates.research.report_planner_led import bound_candidate_rows
    rows=_latest_quarter_rows()
    limit=_rows_limit(rows[:5])
    assert bound_candidate_rows(rows,byte_limit=limit,priority_policy=None)==bound_candidate_rows(rows,byte_limit=limit)
    with pytest.raises(ValueError,match='candidate_pool_policy_invalid'):
        bound_candidate_rows(rows,byte_limit=limit,priority_policy='report-pool-priority.v11')


def test_latest_quarter_priority_receipt_binds_policy(tmp_path, monkeypatch):
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from tests.test_report_adaptive_sections import run_adaptive
    policy='report-pool-priority.v16'
    receipt,_,_=run_adaptive(tmp_path/'v2',variant='report-section-writer.adaptive.v2')
    assert receipt.record['pool_priority_policy']==policy
    assert receipt.record['report_coverage']['policy']=='report-section-coverage.v6'
    seen=[]
    real=receipts.bound_candidate_rows
    def spy(*args,**kwargs):
        seen.append(kwargs.get('priority_policy'))
        return real(*args,**kwargs)
    monkeypatch.setattr(receipts,'bound_candidate_rows',spy)
    assert verify_planner_receipt(receipt)==receipt and seen==[policy]
    def resealed(source,**changes):
        record={**source.record,**changes}
        if record['pool_priority_policy'] is None:del record['pool_priority_policy']
        return source.model_copy(update={'record':record,'receipt_digest':seal_record(record)})
    # A receipt without the key (the original order) is retired, never replayed.
    with pytest.raises(ValueError,match='planner_receipt_retired'):
        verify_planner_receipt(resealed(receipt,pool_priority_policy=None))
    with pytest.raises(ValueError):
        verify_planner_receipt(resealed(receipt,pool_priority_policy='report-pool-priority.v11'))


def test_writer_safety_receipt_binds_policy(tmp_path):
    """#1005: only adaptive v2 records writer safety. A coverage receipt (#1109) binds safety v3: dropping or
    relabelling it retires the receipt."""
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from tests.test_report_adaptive_sections import run_adaptive
    coverage,_,_=run_adaptive(tmp_path/'coverage',variant='report-section-writer.adaptive.v2')
    assert coverage.record['writer_safety_policy']=='report-writer-safety.v4' and 'report_coverage' in coverage.record
    for value in (None,'report-writer-safety.v2','report-writer-safety.v3'):
        record={**coverage.record,'writer_safety_policy':value}
        if value is None:del record['writer_safety_policy']
        with pytest.raises(ValueError, match='planner_receipt_retired'):
            verify_planner_receipt(coverage.model_copy(update={'record':record,'receipt_digest':seal_record(record)}))


ADAPTIVE='report-section-writer.adaptive.v2'
ANNUAL='report-financial-annual-lines.v1'  # key metrics v4 are recorded only beside the annual financial lines


@pytest.mark.parametrize('section,policy,error',[
    # Routes other than adaptive v2 are refused before any writer-safety binding (#1052).
    (None,'report-writer-safety.v2','report_section_policy_invalid'),
    ('report-section-writer.adaptive.v1','report-writer-safety.v2','report_section_policy_invalid'),
    ('report-section-writer.adaptive.v2','report-writer-safety.v9','writer_safety_policy_invalid')])
def test_writer_safety_producer_refuses_unmapped_route(section,policy,error):
    from stock_mates.research.report_key_metrics import POLICY as key_metric_policy
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from stock_mates.research.report_planner_led_runtime import _writer_stages
    blank=dict.fromkeys(('issuer','cik','cutoff','target','plan','pool','sources','retrieval','root',
                         'planner_events','client','plan_receipt','receipt_path','repository_root'))
    with pytest.raises(ValueError,match='^'+error+'$'):
        _writer_stages(**blank,capacity_policy='report-adaptive-capacity.v3',
            report_section_policy=section,report_scope_policy=notes_policy if section else None,
            financial_key_metric_policy=key_metric_policy if section==ADAPTIVE else None,
            financial_annual_policy=ANNUAL if section==ADAPTIVE else None,writer_safety_policy=policy)


@pytest.mark.parametrize('section,policy,error',[
    # The unmapped (pre-adaptive) route is itself refused (#1052).
    (None,'report-pool-priority.v2','report_section_policy_invalid'),
    ('report-section-writer.adaptive.v2','report-pool-priority.v11','pool_priority_policy_invalid')])
def test_latest_quarter_priority_producer_refuses_unmapped_route(section,policy,error):
    from stock_mates.research.report_key_metrics import POLICY as key_metric_policy
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from stock_mates.research.report_planner_led_runtime import _writer_stages
    blank=dict.fromkeys(('issuer','cik','cutoff','target','plan','pool','sources','retrieval','root',
                         'planner_events','client','plan_receipt','receipt_path','repository_root'))
    with pytest.raises(ValueError,match='^'+error+'$'):
        _writer_stages(**blank,capacity_policy='report-adaptive-capacity.v3',
            pool_priority_policy=policy,report_section_policy=section,
            report_scope_policy=notes_policy if section else None,
            financial_key_metric_policy=key_metric_policy if section==ADAPTIVE else None,
            financial_annual_policy=ANNUAL if section==ADAPTIVE else None)


def test_latest_quarter_priority_truncated_receipt_verifies_and_binds_key(tmp_path, monkeypatch):
    """Distinct quarterly periods make the recorded priority policy load-bearing."""
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt, seal_record, verify_planner_receipt
    from stock_mates.research.report_planner_led import bound_candidate_rows
    from tests.test_report_adaptive_sections import run_adaptive
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,'<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>'))
    from datetime import date, datetime, timezone
    from tests.test_whole_filing_coverage import _filing_fixture
    quarters=tuple(_filing_fixture(form='10-Q',accession=f'0000999001-26-00000{day}',
        accepted_at=datetime(2026,month+1,day,tzinfo=timezone.utc),report_date=date(2026,month,30 if month in (6,9) else 31),
        content='<h2>Part I</h2><h3>Item 2. Management Discussion and Analysis</h3>'
        f'<p>{" ".join(f"Quarter {day} revenue grew {n} percent while margins narrowed." for n in range(60))}</p>')
        for day,month in ((2,3),(3,6),(4,9)))
    sources=(annual,*quarters)
    full=build_candidate_pool(sources=sources,cutoff='2026-10-10T00:00:00.000000Z',rankings={},priority_policy='report-pool-priority.v16', byte_limit=655360)
    assert full['omitted']==[]
    latest={c.chunk_id for c in quarters[-1].chunks}
    oldest={c.chunk_id for c in quarters[0].chunks}
    row=max(len(r['body'])+len(r['context']) for r in full['expanded'] if r['chunk_id'] in latest)
    limit=full['visible_bytes']-row//2
    real=writer.pool_capacity_forecast
    def lowered(**arguments):
        bound,capacity=real(**arguments)
        return bound,({**capacity,'pool_byte_limit':limit} if capacity else capacity)
    # The same seam serves the producer and the verifier, as the real limit does.
    monkeypatch.setattr(writer,'pool_capacity_forecast',lowered)
    receipt,_,directory=run_adaptive(tmp_path,variant='report-section-writer.adaptive.v2',source=sources)
    record=receipt.record
    assert record['pool_priority_policy']=='report-pool-priority.v16'
    pooled={r['chunk_id'] for r in record['pool']['expanded']}
    omitted={r['chunk_id'] for r in record['pool']['omitted']}
    assert latest<=pooled and omitted and omitted<=oldest
    original=bound_candidate_rows(record['pool_inputs'],byte_limit=limit)
    assert {r['chunk_id'] for r in original['omitted']}&latest  # v1 would have dropped the latest quarter
    assert load_planner_receipt(next(directory.glob('*.json')))==receipt
    stripped={k:v for k,v in record.items() if k!='pool_priority_policy'}
    with pytest.raises(ValueError):
        verify_planner_receipt(receipt.model_copy(update={'record':stripped,'receipt_digest':seal_record(stripped)}))


def test_pool_promotes_latest_quarter_narrative_before_annual_foundation():
    from stock_mates.research.report_planner_led import bound_candidate_rows
    rows=_latest_quarter_rows()
    risk=_pool_row('h','10-Q','2026-09-30','2026-10-28T00:00:00.000000Z',('Part II','Item 1A. Risk Factors'))
    ranked={**rows[1],'topic_ranks':{'T1':1}}
    rows=[rows[0],ranked,rows[3],rows[5],risk]
    limit=_visible_limit([ranked,rows[3],risk])
    new=bound_candidate_rows(rows,byte_limit=limit,priority_policy='report-pool-priority.v16',must_keep={},structure={},debt_rows=frozenset())
    assert {r['chunk_id'][0] for r in new['expanded']}=={'b','f','h'}
    assert [r['id'] for r in new['expanded']]==['c1','c2','c3']
    assert new['visible_bytes']<=limit


def test_pool_late_amendment_keeps_period_semantics():
    from stock_mates.research.report_planner_led import bound_candidate_rows
    rows=_latest_quarter_rows()
    rows[1]={**rows[1],'form':'10-Q/A','acceptance_time':'2026-10-30T00:00:00.000000Z'}
    new=bound_candidate_rows(rows,byte_limit=_visible_limit(rows[:3]),priority_policy='report-pool-priority.v16',must_keep={},structure={},debt_rows=frozenset())
    assert {'f','g'} <= {r['chunk_id'][0] for r in new['expanded']}


def test_pool_uses_verified_foundation_when_part_heading_is_inherited_or_missing():
    from stock_mates.research.report_planner_led import build_candidate_pool,bound_candidate_rows
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Annual business foundation remains.</p>'))
    quarter=_filing('10-Q','0000999001-26-000002',2,
        '<h2>Part I</h2><h3>Item 2. Management Discussion and Analysis</h3><p>Latest operating narrative.</p>'
        '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Latest risk narrative.</p>')
    full=build_candidate_pool(sources=(annual,quarter),cutoff='2026-10-10T00:00:00.000000Z',rankings={},retain_inputs=True, byte_limit=655360)
    rows=full['inputs'];latest=[r for r in rows if r['form']=='10-Q' and r['foundation']]
    assert len(latest)==2
    limit=_visible_limit(latest)
    selected=bound_candidate_rows(rows,byte_limit=limit,priority_policy='report-pool-priority.v16',must_keep={},structure={},debt_rows=frozenset())
    assert {r['chunk_id'] for r in selected['expanded']}=={r['chunk_id'] for r in latest}
    # Retained #967 rows can have no Part in the path. Eligibility was already verified upstream.
    stripped=[{**r,'heading_path':[h for h in r['heading_path'] if 'part ' not in h.lower()]} for r in rows]
    # v9 (#1219): a HEADING line no longer in the path stays in the lean row, so the limit is re-counted.
    limit=_visible_limit([r for r in stripped if r['form']=='10-Q' and r['foundation']])
    selected=bound_candidate_rows(stripped,byte_limit=limit,priority_policy='report-pool-priority.v16',must_keep={},structure={},debt_rows=frozenset())
    assert {r['chunk_id'] for r in selected['expanded']}=={r['chunk_id'] for r in latest}


@pytest.mark.parametrize('with_risk',[False,True])
def test_pool_admits_native_source_order_within_promoted_foundation(with_risk):
    from stock_mates.research.report_planner_led import bound_candidate_rows
    accepted='2026-10-28T00:00:00.000000Z'
    mda=('Part I','Item 2. Management Discussion')
    first=_pool_row('f','10-Q','2026-09-30',accepted,mda)
    second=_pool_row('b','10-Q','2026-09-30',accepted,mda)
    ranked_promoted={**_pool_row('e','10-Q','2026-09-30',accepted,mda),'topic_ranks':{'T1':2}}
    ranked_first={**_pool_row('d','10-K','2025-12-31',accepted,('Item 1. Business',)),'topic_ranks':{'T1':1}}
    annual=_pool_row('a','10-K','2025-12-31',accepted,('Item 1. Business',))
    risk=_pool_row('c','10-Q','2026-09-30',accepted,('Part II','Item 1A. Risk Factors'))
    rows=[first,ranked_promoted,annual,*([risk] if with_risk else []),ranked_first,second]
    # v16 (#1481): the MD&A stream keeps source order (f, then e, then b); the risk stream's first row (c) joins the
    # floor ahead of the MD&A stream's second row (e).
    second_in=risk if with_risk else ranked_promoted
    limit=_visible_limit([ranked_first,second_in,first])
    result=bound_candidate_rows(rows,byte_limit=limit,priority_policy='report-pool-priority.v16',must_keep={},structure={},debt_rows=frozenset())
    assert [r['chunk_id'][0] for r in result['expanded']]==['d','c' if with_risk else 'e','f']
    assert [r['id'] for r in result['expanded']]==['c1','c2','c3']
    assert result['omitted'] and result['visible_bytes']<=limit
    # Admission priority cannot reorder the final canonical, untruncated bytes.
    legacy=bound_candidate_rows(rows,byte_limit=_rows_limit(rows))
    assert not legacy['omitted']
    current=bound_candidate_rows(rows,byte_limit=_visible_limit(rows),priority_policy='report-pool-priority.v16',
                                 must_keep={},structure={},debt_rows=frozenset())
    assert current.pop('visible_bytes')<=_visible_limit(rows) and current==legacy


def test_pool_native_admission_survives_source_free_receipt_reopen(tmp_path,monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led import build_candidate_pool,bound_candidate_rows
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt,seal_record,verify_planner_receipt
    from tests.test_report_adaptive_sections import run_adaptive
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>'))
    quarter=_filing('10-Q','0000999001-26-000002',2,
        '<h2>Part I</h2><h3>Item 2. Management Discussion and Analysis</h3>'
        '<p>'+('Operations improved while margins narrowed. '*20)+'</p>'
        # v16 (#1481): a second MD&A row, so the MD&A stream's source order is what a permutation can change.
        '<h4>Backlog</h4><p>Backlog grew in the quarter.</p>'
        '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3>'
        '<p>'+('Supply concentration creates material risk. '*20)+'</p>')
    full=build_candidate_pool(sources=(annual,quarter),cutoff='2026-10-10T00:00:00.000000Z',rankings={},retain_inputs=True, byte_limit=655360)
    rows=full['inputs'];mda,_backlog,risk=[r for r in rows if r['form']=='10-Q']
    assert 'Item 2.' in mda['heading_path'][-1] and 'Item 1A.' in risk['heading_path'][-1]
    limit=_visible_limit([r for r in rows if r['form']=='10-K']+[mda])
    real=writer.pool_capacity_forecast
    def lowered(**arguments):
        bound,capacity=real(**arguments)
        return bound,({**capacity,'pool_byte_limit':limit} if capacity else capacity)
    monkeypatch.setattr(writer,'pool_capacity_forecast',lowered)
    # #1465: the area code needs would rank both 10-Q rows; this test is about rows no topic ranks.
    from stock_mates.research import report_planner
    monkeypatch.setattr(report_planner,'code_needs',lambda _context:[])
    receipt,_,directory=run_adaptive(tmp_path,variant='report-section-writer.adaptive.v2',source=(annual,quarter))
    record=receipt.record
    assert record['pool_priority_policy']=='report-pool-priority.v16'  # the only version (#1219: v8's order, lean rows)
    assert not next(r for r in record['pool_inputs'] if r['chunk_id']==mda['chunk_id'])['topic_ranks']
    kept={r['chunk_id'] for r in record['pool']['expanded']}
    assert mda['chunk_id'] in kept and risk['chunk_id'] not in kept
    assert record['pool']['visible_bytes']<=limit
    assert load_planner_receipt(next(directory.glob('*.json')))==receipt
    # Repacking an arbitrary permutation cannot replace verified native order.
    reordered=list(reversed(record['pool_inputs']))
    changed=bound_candidate_rows(reordered,byte_limit=limit,priority_policy='report-pool-priority.v16',must_keep={},structure={},debt_rows=frozenset())
    assert changed!=record['pool']
    tampered={**record,'pool_inputs':reordered,'pool':changed}
    with pytest.raises(ValueError):
        verify_planner_receipt(receipt.model_copy(update={'record':tampered,'receipt_digest':seal_record(tampered)}))


def test_pool_admits_mdna_percent_tables_after_topic_rows():
    """#1091: the latest filing's MD&A percent tables are admitted; topic rows still come first."""
    from stock_mates.research.report_planner_led import bound_candidate_rows, build_candidate_pool
    from tests.test_report_langgraph import ANNUAL_NEWER_HTML
    annual = _v6_annual(_filing('10-K', '0000999001-26-000001', 1, ANNUAL_NEWER_HTML))
    cutoff = '2026-10-10T00:00:00.000000Z'
    policy = 'report-pool-priority.v16'
    pool = build_candidate_pool(sources=(annual,), cutoff=cutoff, rankings={}, retain_inputs=True,
                                report_scope_policy='report-notes-scope.v16', priority_policy=policy, byte_limit=655360)
    added = [r for r in pool['expanded'] if not r['foundation']]
    assert sorted(r['body'].split('\t')[0] for r in added) == ['Gross margin percentage', 'Segment']  # no headcount
    rows = pool['inputs']
    ranked = {**next(r for r in rows if r['foundation']), 'topic_ranks': {'T1': 1}}
    rows = [ranked if r['chunk_id'] == ranked['chunk_id'] else r for r in rows]
    figure = next(r for r in rows if not r['foundation'])
    pool = bound_candidate_rows(rows, byte_limit=_visible_limit([ranked, figure]), priority_policy=policy,must_keep={},structure={},debt_rows=frozenset())
    assert {r['chunk_id'] for r in pool['expanded']} == {ranked['chunk_id'], figure['chunk_id']}
    # A later 10-Q makes it the latest periodic filing: its Item 2 is ambiguous by Part, so nothing is added.
    quarter = _filing('10-Q', '0000999001-26-000002', 2, '<h2>Part II</h2><h3>Item 2. Unregistered Sales</h3>'
                      '<table><tr><td>Shares</td><td>3%</td></tr></table>')
    later = build_candidate_pool(sources=(annual, quarter), cutoff=cutoff, rankings={}, report_scope_policy='report-notes-scope.v16',
                                 priority_policy=policy, byte_limit=655360)
    assert all(r['foundation'] for r in later['expanded'])


def test_pool_v6_area_rows_caps_and_part_ii_item_1_promotion():
    """#1109 slice 2: v6 admits Item 3, MD&A liquidity and litigation-note rows (capped) and promotes the
    latest 10-Q's Part II Item 1."""
    from types import SimpleNamespace
    from stock_mates.research.report_planner_led import (
        area_row_kinds, figure_row_ids, bound_candidate_rows, factor_candidates, canonical_json_bytes_v1)
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from tests.test_report_source_first import _filing
    html = ('<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 3. Legal Proceedings</h2><p>See the legal note.</p>'
            '<h2>Item 7. Management’s Discussion and Analysis</h2>'
            + ''.join(f'<p>Liquidity item {i}: our credit facility is available.</p>' for i in range(9))
            + '<p>Revenue grew.</p><h2>Item 8. Financial Statements</h2><p>A class action lawsuit is pending against the company today.</p>'
            '<p>Inventory is valued at the lower of cost and net realizable value.</p>')
    source = _filing('10-K', '0000999001-26-000001', 1, html)
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=64)})
    kinds = area_row_kinds((source,), {c.chunk_id for c in source.chunks})
    body = {c.chunk_id: c.body for c in source.chunks}
    assert sorted(kinds.values()).count('liquidity') == 8 and list(kinds.values()).count('item3') == 1
    assert [body[k] for k, v in kinds.items() if v == 'legal_note'] == ['A class action lawsuit is pending against the company today.']
    assert not any('Revenue grew' in body[k] or 'Inventory' in body[k] for k in kinds)
    eligible = {c.chunk_id for c in source.chunks}
    assert set(kinds) <= set(figure_row_ids((source,), eligible, 'report-pool-priority.v16'))

    def row(chunk_id, form, heading, body, report_date):
        return {'chunk_id': chunk_id, 'body': body, 'context': '', 'snapshot_id': 's' + chunk_id, 'snapshot_digest': 'd',
                'body_kind': 'narrative', 'amendments': [], 'section_id': 'x' + chunk_id, 'heading_path': [heading],
                'form': form, 'accession': 'a' + chunk_id, 'report_date': report_date,
                'acceptance_time': '2026-01-01T00:00:00.000000Z', 'topic_ranks': {}, 'foundation': True}
    rows = [row('k', '10-K', 'Item 1. Business', 'Annual business text. ' * 20, '2025-12-31'),
            row('q', '10-Q', 'Item 1. Legal Proceedings', 'Quarterly legal text. ' * 20, '2026-03-31')]
    limit = len(canonical_json_bytes_v1(factor_candidates([{**rows[1], 'id': 'c1'}]))) + 64
    def kept(candidates):
        return [r['chunk_id'] for r in bound_candidate_rows(candidates, byte_limit=limit,
                                                           priority_policy='report-pool-priority.v16',must_keep={},structure={},debt_rows=frozenset())['expanded']]
    assert kept(rows) == ['q']
    # v6 orders the capped area rows ahead of the latest-quarter MD&A foundation inside the promoted tier.
    mdna = row('m', '10-Q', 'Item 2. Management’s Discussion and Analysis', 'Quarterly results text. ' * 20, '2026-03-31')
    area = {**row('a', '10-K', 'Item 3. Legal Proceedings', 'Annual legal text. ' * 20, '2025-12-31'), 'foundation': False}
    assert kept([mdna, area]) == ['a']
    # ... and so does the latest 10-Q's Part II Item 1 (foundation; heading-path Item 1).
    legal = row('l', '10-Q', 'Item 1. Legal Proceedings', 'Quarterly legal text. ' * 20, '2026-03-31')
    assert kept([mdna, legal]) == ['l']


def test_coverage_area_classes_and_quarter_area_rows():
    """#1109 slice 2: risk factors (10-K Item 1A, 10-Q Part II Item 1A) and the latest 10-Q's Part II Item 1 are
    coverage classes; 10-Q Part I Item 2 liquidity and Part I Item 1 litigation passages are area rows."""
    from types import SimpleNamespace
    from stock_mates.research.report_planner_led import coverage_area_classes, area_kind
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from tests.test_report_source_first import _filing

    def chunked(form, accession, day, html):
        s = _filing(form, accession, day, html)
        return SimpleNamespace(**{**vars(s), 'chunks': chunk_sec_structural_document_v3(
            document=s.document, source_policy=s.snapshot.source_policy, max_body_utf8_bytes=72)})
    annual = chunked('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2><p>Core business.</p>'
                     '<h2>Item 1A. Risk Factors</h2><p>Supply risk could hurt results.</p>')
    quarter = chunked('10-Q', '0000999001-26-000002', 2, '<h2>Part II</h2><h3>Item 1. Legal Proceedings</h3>'
                      '<p>See the legal note.</p><h3>Item 1A. Risk Factors</h3><p>No material changes to risks.</p>')
    body = {c.chunk_id: c.body for s in (annual, quarter) for c in s.chunks}
    by = {}
    for key, area in coverage_area_classes((annual, quarter), note_window=(annual, quarter), report_scope_policy=None).items():
        by.setdefault(area, []).append(body[key])
    assert any('Supply risk' in b for b in by['risks']) and any('No material changes' in b for b in by['risks'])
    assert by['legal'] == ['See the legal note.'] and 'liquidity' not in by
    # Without a newer 10-Q, the annual alone has no Part II Item 1 legal row.
    assert 'legal' not in coverage_area_classes((annual,), note_window=(annual,), report_scope_policy=None).values()
    assert area_kind('10-Q', ('i', '2'), 'Commercial paper remains available.') == 'liquidity'
    assert area_kind('10-Q', ('i', '1'), 'A class action lawsuit is pending.') == 'legal_note'
    assert area_kind('10-Q', ('ii', '1'), 'A class action lawsuit is pending.') is None
    assert area_kind('10-Q', ('i', '2'), 'Revenue grew.') is None


# --- report-pool-priority.v8 (#1216), kept by v9 (#1219): the latest periodic filing's figure, liquidity and legal rows are
# admitted first, and a trimmed must-keep kind is named in an evidence-gap line ---

NOTES_SCOPE = 'report-notes-scope.v16'
V8_CUTOFF = '2026-10-10T00:00:00.000000Z'


def _v8_para(text, n):
    return '<p>' + ' '.join([text] * n) + '</p>'


def _v8_sources():
    annual = _v6_annual(_filing('10-K', '0000999001-26-000001', 1, '<h2>Item 1. Business</h2>'
                                + _v8_para('Enterprise software contracts renew each year.', 40)))
    quarter = _filing('10-Q', '0000999001-26-000002', 2,
                      '<h2>Part I</h2><h3>Item 2. Management Discussion and Analysis</h3>'
                      + _v8_para('Revenue grew 12 percent in the quarter.', 30)
                      + '<h4>Liquidity and Capital Resources</h4>'
                      + _v8_para('Cash and the credit facility fund operations.', 20))
    return annual, quarter


def _v8_pool(sources, **options):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    return build_candidate_pool(sources=sources, cutoff=V8_CUTOFF, report_scope_policy=NOTES_SCOPE,
                                priority_policy=POOL_PRIORITY_POLICY, **{'rankings': {}, 'byte_limit': 655360, **options})


def _v8_rows():
    sources = _v8_sources()
    rows = _v8_pool(sources, retain_inputs=True)['inputs']
    annual = next(r for r in rows if r['form'] == '10-K')
    figure, liquidity = (next(r for r in rows if r['form'] == '10-Q' and text in r['body'])
                         for text in ('Revenue grew', 'credit facility'))
    return sources, annual, figure, liquidity


def test_pool_v8_must_keep_rows_survive_while_topic_rows_are_trimmed():
    """(a) At a limit that fits the latest quarter's figure and liquidity rows but not the topic row too, v8 keeps
    them and trims the topic row; v7 admitted the topic row first and dropped the newest-quarter rows."""
    sources, annual, figure, liquidity = _v8_rows()
    topic = {**annual, 'topic_ranks': {'T1': 1}}
    limit = _visible_limit([figure, liquidity])
    assert limit < _visible_limit([topic, figure]) and _visible_limit([topic]) <= limit
    pool = _v8_pool(sources, rankings={'T1': [annual['chunk_id']]}, byte_limit=limit)
    assert {r['chunk_id'] for r in pool['expanded']} == {figure['chunk_id'], liquidity['chunk_id']}
    assert [(o['chunk_id'], o['kind']) for o in pool['omitted']] == [(annual['chunk_id'], None)]
    # A trimmed topic row is disclosed only by the one generic line.
    assert pool['limitations'] == ['candidate_pool_truncated']
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY
    assert POOL_PRIORITY_POLICY == 'report-pool-priority.v16'


@pytest.mark.parametrize('dropped,token', [('figure', 'candidate_pool_omitted:figure:10-Q'),
                                           ('liquidity', 'candidate_pool_omitted:liquidity:10-Q')])
def test_pool_v8_trimmed_must_keep_row_records_its_kind_and_gap_line(dropped, token):
    """(b, c) Must-keep rows alone over the limit: the trimmed row records its kind, the limitations name the kind
    after the generic line, and the report renders an evidence-gap line without a count."""
    from stock_mates.research.report_planner_led_writer import compose_report
    sources, annual, figure, liquidity = _v8_rows()
    kept = liquidity if dropped == 'figure' else figure
    pool = _v8_pool(sources, byte_limit=_visible_limit([kept]))
    assert [r['chunk_id'] for r in pool['expanded']] == [kept['chunk_id']]
    kinds = {o['chunk_id']: o['kind'] for o in pool['omitted']}
    assert kinds[(figure if dropped == 'figure' else liquidity)['chunk_id']] == dropped
    assert kinds[annual['chunk_id']] is None
    assert pool['limitations'] == ['candidate_pool_truncated', token]
    package = {'limitations': pool['limitations'], 'gaps': [], 'omissions': [], 'unreviewed_sections': [],
               'label': 'pool_direct'}
    report = compose_report(generated={'limitations': [], 'claims': []}, package=package,
                            financials={'lines': [], 'selected': {}})
    subject = {'figure': 'reported figures', 'liquidity': 'liquidity'}[dropped]
    line = (f'Evidence gap: the pool byte limit omitted {dropped} passages of the latest 10-Q; '
            f'the report may understate {subject}.')
    assert report['limitations'][:2] == ['The candidate pool omitted passages at its byte limit.', line]


def test_pool_v8_both_must_keep_kinds_trimmed_are_named_in_fixed_order():
    from stock_mates.research.report_planner_led import factor_candidates, canonical_json_bytes_v1
    sources, *_ = _v8_rows()
    pool = _v8_pool(sources, byte_limit=len(canonical_json_bytes_v1(factor_candidates([]))))
    assert pool['expanded'] == []
    assert pool['limitations'] == ['candidate_pool_truncated', 'candidate_pool_omitted:figure:10-Q',
                                   'candidate_pool_omitted:liquidity:10-Q']


def test_pool_v8_untrimmed_pool_is_unchanged_by_must_keep_order():
    """(d) Admission order never reaches the listing: an untrimmed pool equals the original-order pool."""
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_planner_led import bound_candidate_rows
    sources, annual, *_ = _v8_rows()
    full = _v8_pool(sources, rankings={'T1': [annual['chunk_id']]}, retain_inputs=True)
    assert full['omitted'] == []
    original = bound_candidate_rows(full['inputs'], byte_limit=full['serialized_bytes'])
    assert canonical_json_bytes_v1({k: v for k, v in full.items() if k not in {'inputs', 'visible_bytes'}}) == (
        canonical_json_bytes_v1(original))


def test_pool_v8_must_keep_kinds_take_the_latest_10q_only():
    """(e) Native 10-Q: figure and liquidity rows of the latest 10-Q; the older 10-K's rows are not must-keep."""
    from stock_mates.research.report_planner_led import must_keep_kinds, _window, _topic_chunks_from_window
    sources, annual, figure, liquidity = _v8_rows()
    chosen = _window(sources, V8_CUTOFF, NOTES_SCOPE)[0]
    eligible = {c.chunk_id for c in _topic_chunks_from_window(chosen, report_scope_policy=NOTES_SCOPE, note_window=sources)}
    assert must_keep_kinds(chosen, eligible, NOTES_SCOPE) == {figure['chunk_id']: 'figure', liquidity['chunk_id']: 'liquidity'}


def test_pool_v8_must_keep_legal_rows_of_a_10q_include_notes_and_part_ii_item_1():
    """(e) A contents-led 10-Q's admitted litigation note (#1215) and its Part II Item 1 are legal must-keep rows."""
    from stock_mates.research.report_planner_led import must_keep_kinds, _window, _topic_chunks_from_window
    from tests.test_report_notes_scope import replay_quarter, _HEAD, P
    annual = _filing('10-K', '0000999001-26-000001', 1, _HEAD + P('Annual anchor.'))
    quarter = replay_quarter()
    sources = (annual, quarter)
    chosen = _window(sources, V8_CUTOFF, NOTES_SCOPE)[0]
    eligible = {c.chunk_id for c in _topic_chunks_from_window(chosen, report_scope_policy=NOTES_SCOPE, note_window=sources)}
    kinds = must_keep_kinds(chosen, eligible, NOTES_SCOPE)
    body = {c.chunk_id: c.body for c in quarter.chunks}
    legal = ' '.join(body[k] for k, v in kinds.items() if v == 'legal')
    assert 'Replay litigation text' in legal and 'Legal proceedings text' in legal
    assert set(kinds) <= set(body)


def test_pool_v8_must_keep_kinds_of_an_annual_latest_filing():
    """(e) Native 10-K (also the annual-only fallback): Item 3, MD&A liquidity and litigation notes are must-keep."""
    from types import SimpleNamespace
    from stock_mates.research.report_planner_led import must_keep_kinds, area_row_kinds
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    html = ('<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 3. Legal Proceedings</h2><p>See the legal note.</p>'
            '<h2>Item 7. Management’s Discussion and Analysis</h2><p>Our credit facility is available.</p>'
            '<h2>Item 8. Financial Statements</h2><p>A class action lawsuit is pending against the company today.</p>')
    source = _filing('10-K', '0000999001-26-000001', 1, html)
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=64)})
    eligible = {c.chunk_id for c in source.chunks}
    areas = area_row_kinds((source,), eligible)
    kinds = must_keep_kinds((source,), eligible)
    assert set(areas) <= set(kinds)
    assert sorted(kinds[k] for k in areas) == ['legal', 'legal', 'liquidity']


def test_pool_v8_topic_rank_tie_admits_the_newest_filing_first():
    """(i) Two topic rows at equal rank and one row of room: the newer filing's row is admitted."""
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    older = {**_pool_row('a', '10-K', '2025-12-31', '2026-02-13T00:00:00.000000Z', ('Item 1. Business',)),
             'topic_ranks': {'T1': 1}}
    newer = {**_pool_row('b', '10-Q', '2026-09-30', '2026-10-28T00:00:00.000000Z', ('Part I', 'Item 2. MD&A')),
             'topic_ranks': {'T2': 1}}
    pool = bound_candidate_rows([older, newer], byte_limit=_visible_limit([newer]), priority_policy=POOL_PRIORITY_POLICY,
                                must_keep={},structure={},debt_rows=frozenset())
    assert [r['chunk_id'][0] for r in pool['expanded']] == ['b']


def test_pool_v8_requires_a_valid_must_keep_map():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    rows = _latest_quarter_rows()
    for value in (None, {rows[0]['chunk_id']: 'other'}):
        with pytest.raises(ValueError, match='candidate_pool_must_keep_invalid'):
            bound_candidate_rows(rows, byte_limit=_visible_limit(rows), priority_policy=POOL_PRIORITY_POLICY, must_keep=value,structure={},debt_rows=frozenset())


def test_pool_v8_gap_tokens_and_lines_pass_the_numeric_guard_and_writer_echo():
    """(h) Tokens and rendered lines carry no count, so N3 passes them and a writer may echo them."""
    import json
    from stock_mates.research.report_planner_led_writer import compose_report
    from stock_mates.research.report_pool_direct_writer import numeric_violations_v11, pool_package
    from stock_mates.research.report_planner_led_packing import packing_structure
    from tests.test_report_pool_freshness import prepared
    from tests.test_report_planner_led_writer import output
    tokens = [f'candidate_pool_omitted:{k}:{f}' for k in ('figure', 'liquidity', 'legal') for f in ('10-K', '10-Q')]
    lines = compose_report(generated={'limitations': [], 'claims': []},
                           package={'limitations': tokens, 'gaps': [], 'omissions': [], 'unreviewed_sections': [],
                                    'label': 'pool_direct'}, financials={'lines': [], 'selected': {}})['limitations']
    lines = [line for line in lines if line.startswith('Evidence gap:')]
    assert len(lines) == 6
    assert all(not numeric_violations_v11(text) for text in (*tokens, *lines))
    source, brief, pool = prepared()
    package = pool_package(pool={**pool, 'limitations': [*pool['limitations'], *tokens]}, plan=brief,
                           structure=packing_structure((source,)))
    data = json.loads(output('Enterprise software contracts. [P1]'))
    data['limitations'] = lines
    assert section_parse(json.dumps(data), context=as_context(brief,package), package=package)['limitations'] == lines


def test_pool_v8_trimmed_receipt_reproduces_kinds_and_gap_line_and_rejects_tampering(tmp_path, monkeypatch):
    """(f) A v8 run trimmed at a lowered limit verifies source-free: verify recomputes the must-keep kinds, so a
    tampered kind or gap token fails, and the saved report carries the evidence-gap line."""
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt, seal_record, verify_planner_receipt
    from tests.test_report_adaptive_sections import run_adaptive
    sources, annual, figure, liquidity = _v8_rows()
    limit = _visible_limit([figure])
    real = writer.pool_capacity_forecast
    def lowered(**arguments):
        bound, capacity = real(**arguments)
        return bound, ({**capacity, 'pool_byte_limit': limit} if capacity else capacity)
    monkeypatch.setattr(writer, 'pool_capacity_forecast', lowered)
    receipt, _, directory = run_adaptive(tmp_path, variant='report-section-writer.adaptive.v2', source=sources)
    record = receipt.record
    assert record['pool_priority_policy'] == 'report-pool-priority.v16'
    assert [r['chunk_id'] for r in record['pool']['expanded']] == [figure['chunk_id']]
    kinds = {o['chunk_id']: o['kind'] for o in record['pool']['omitted']}
    assert kinds[liquidity['chunk_id']] == 'liquidity' and kinds[annual['chunk_id']] is None
    assert record['pool']['limitations'][-2:] == ['candidate_pool_truncated', 'candidate_pool_omitted:liquidity:10-Q']
    assert ('Evidence gap: the pool byte limit omitted liquidity passages of the latest 10-Q; '
            'the report may understate liquidity.') in record['report']['limitations']
    assert load_planner_receipt(next(directory.glob('*.json'))) == receipt
    pool = record['pool']
    for changed in ({**pool, 'omitted': [{**o, 'kind': None} for o in pool['omitted']]},
                    {**pool, 'limitations': pool['limitations'][:-1]}):
        tampered = {**record, 'pool': changed}
        with pytest.raises(ValueError):
            verify_planner_receipt(receipt.model_copy(update={'record': tampered, 'receipt_digest': seal_record(tampered)}))


def test_pool_v8_forecast_reserves_every_gap_token(monkeypatch):
    """(g) The worst-case writer forecast reserves the three must-keep gap tokens at their longest form, so the
    forecast stays an upper bound for any trimmed pool."""
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_adaptive_sections import pool_configuration
    seen = []
    real = writer.pool_package
    def spy(**arguments):
        seen.append(list(arguments['pool']['limitations']))
        return real(**arguments)
    monkeypatch.setattr(writer, 'pool_package', spy)
    sources, *_ = _v8_rows()
    writer._pool_writer_forecast_components(sources=sources, cutoff=V8_CUTOFF, configuration=pool_configuration(),
                                            report_scope_policy=NOTES_SCOPE)
    assert {f'candidate_pool_omitted:{k}:10-Q/A' for k in ('figure', 'liquidity', 'legal')} <= set(seen[0])


# #844: the scope window is computed once per run and handed to its three consumers.
def _window_fixture():
    from tests.test_report_notes_scope import CUTOFF, POLICY, note_source
    return (note_source(),), CUTOFF, POLICY


def _count_window(monkeypatch):
    from stock_mates.research import report_planner_led as module
    calls = []
    real = module._window
    monkeypatch.setattr(module, '_window', lambda *a, **k: calls.append(a) or real(*a, **k))
    return calls


def test_a_passed_window_gives_the_same_chunks_pool_and_coverage_classes_without_recomputing(monkeypatch):
    from stock_mates.research.report_planner_led import (
        _window, _time, build_candidate_pool, coverage_area_classes, eligible_topic_chunks, topic_scope)
    sources, cutoff, policy = _window_fixture()
    window = _window(sources, cutoff, policy)
    own = eligible_topic_chunks(sources, cutoff=cutoff, report_scope_policy=policy)
    ranks = {'T1': [c.chunk_id for c in topic_scope(own)][:3]}
    note_window = tuple(s for s in sources if _time(s.metadata.acceptance_time) <= _time(cutoff))
    expected_pool = build_candidate_pool(sources=sources, cutoff=cutoff, rankings=ranks, retain_inputs=True,
                                         report_scope_policy=policy, byte_limit=655360)
    expected_classes = coverage_area_classes(window[0], note_window=note_window, report_scope_policy=policy)
    calls = _count_window(monkeypatch)
    assert eligible_topic_chunks(sources, cutoff=cutoff, report_scope_policy=policy, window=window) == own
    assert build_candidate_pool(sources=sources, cutoff=cutoff, rankings=ranks, retain_inputs=True,
                                report_scope_policy=policy, byte_limit=655360, window=window) == expected_pool
    assert calls == []
    eligible_topic_chunks(sources, cutoff=cutoff, report_scope_policy=policy)
    build_candidate_pool(sources=sources, cutoff=cutoff, rankings=ranks, byte_limit=655360, report_scope_policy=policy)
    assert len(calls) == 2  # without a window each computes its own, as before


def test_window_failure_codes_are_unchanged_when_no_window_is_passed():
    from stock_mates.research.report_planner_led import _window, eligible_topic_chunks
    from tests.test_report_notes_scope import CUTOFF, POLICY
    for call in (lambda: _window((), CUTOFF, POLICY),
                 lambda: eligible_topic_chunks((), cutoff=CUTOFF, report_scope_policy=POLICY)):
        with pytest.raises(ValueError, match='^annual_anchor_unavailable$'):
            call()
