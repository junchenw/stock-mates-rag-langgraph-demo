"""Issue #1558: v6 10-Q MD&A packing. A short (< 1,000 B of narrative) non-segment MD&A section moves its narrative
into its nearest unpacked parent inside MD&A; the packed chunk lists every sub-heading path its blocks come from, and
pool rows and citation labels show that list. v1 documents (the switch off) chunk exactly as before."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from stock_mates.retrieval.document_index_v3 import (
    build_document_index_metadata_v3,
    chunk_sec_structural_document_v3,
    verify_document_chunks_v3,
)
from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
from tests.test_sec_structural_extraction import _body, _label, _snapshot

_S = 'Sales rose in the quarter on higher volumes. '
_PART = 'PART I. FINANCIAL INFORMATION'
_ITEM = 'Item 2. Management Discussion and Analysis'
_RESULTS = (_PART, _ITEM, 'Results of Operations')


def _html():
    return ('<html><body>'
            f'<div><span style="font-weight:700">{_PART}</span></div>'
            '<div><span style="font-weight:700">Item 1. Financial Statements</span></div>'
            + _label('Basis of Presentation') + _body('NOTES_SENTINEL short.')
            + f'<div><span style="font-weight:700">{_ITEM}</span></div>'
            + _label('Results of Operations') + _body('RESULTS_SENTINEL ' + _S * 30)
            + _label('Net Sales', italic=True) + _body('SALES_SENTINEL ' + _S)
            + _label('Pricing', italic=True, underline=True, indent='9pt') + _body('PRICING_SENTINEL ' + _S)
            + _label('Gross Margin', italic=True) + _body('MARGIN_SENTINEL ' + _S * 30)
            + _label('Segment Results', italic=True) + _body('SEGHEAD_SENTINEL ' + _S)
            + _label('Alpha Segment', italic=True, underline=True, indent='9pt') + _body('ALPHA_SENTINEL ' + _S)
            + _label('Outlook', italic=True, underline=True, indent='18pt') + _body('OUTLOOK_SENTINEL ' + _S)
            + _label('Liquidity') + _body('LIQUIDITY_SENTINEL ' + _S)
            + '<table><tr><td>Cash</td><td>12</td></tr></table>'
            + '</body></html>')


def _chunks(mda_headings):
    snapshot = _snapshot(_html())
    document = extract_sec_structural_document(snapshot, mda_headings=mda_headings)
    return document, chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)


def _paths(document):
    return {s.section_id: tuple(s.heading_path) for s in document.sections}


def _holding(chunks, sentinel):
    return next(c for c in chunks if sentinel in c.body)


def test_v1_document_chunks_are_unchanged():
    _document, chunks = _chunks(False)
    # Corpus digest of these chunks on origin/main a0609066, before packing existed.
    assert build_document_index_metadata_v3(chunks=chunks, sqlite_version='3').corpus_digest == (
        '7039b9bc624839765056dd9f1ed058c82281289b6a1a9feaf41b1cf4eeb13fa5')
    assert all(c.heading_paths is None and 'heading_paths' not in c.model_dump() for c in chunks)


def test_short_non_segment_leaves_pack_into_their_nearest_unpacked_parent():
    document, chunks = _chunks(True)
    paths = _paths(document)
    results = _holding(chunks, 'RESULTS_SENTINEL')
    # Net Sales is short and packs into Results; Pricing's parent Net Sales is packed too, so Pricing goes to Results.
    assert 'SALES_SENTINEL' in results.body and 'PRICING_SENTINEL' in results.body
    assert paths[results.section_id] == _RESULTS
    # Every sub-heading path among the chunk's blocks, in order, the parent's own included.
    assert results.heading_paths == (_RESULTS, _RESULTS + ('Net Sales',), _RESULTS + ('Net Sales', 'Pricing'))
    # Retrieval context is unchanged: it is rendered from the first block's own headings.
    assert results.context.splitlines()[0] == 'HEADING\tResults of Operations'
    # A short leaf directly under the MD&A item packs into the item's own section.
    liquidity = _holding(chunks, 'LIQUIDITY_SENTINEL')
    assert paths[liquidity.section_id] == (_PART, _ITEM)
    assert liquidity.heading_paths == ((_PART, _ITEM, 'Liquidity'),)
    verify_document_chunks_v3(document=document, chunks=chunks)


def test_a_section_at_or_over_the_limit_is_not_packed():
    document, chunks = _chunks(True)
    margin = _holding(chunks, 'MARGIN_SENTINEL')
    assert _paths(document)[margin.section_id] == _RESULTS + ('Gross Margin',)
    assert margin.heading_paths is None


def test_segment_sections_and_their_descendants_never_pack():
    document, chunks = _chunks(True)
    paths = _paths(document)
    segment = _RESULTS + ('Segment Results',)
    for sentinel, path in (('SEGHEAD_SENTINEL', segment), ('ALPHA_SENTINEL', segment + ('Alpha Segment',)),
                           ('OUTLOOK_SENTINEL', segment + ('Alpha Segment', 'Outlook'))):
        chunk = _holding(chunks, sentinel)
        assert paths[chunk.section_id] == path and chunk.heading_paths is None
        assert chunk.body.startswith(sentinel)


def test_tables_and_sections_outside_mda_never_move():
    document, chunks = _chunks(True)
    paths = _paths(document)
    table = next(c for c in chunks if c.body_kind == 'table')
    assert paths[table.section_id] == (_PART, _ITEM, 'Liquidity') and table.heading_paths is None
    notes = _holding(chunks, 'NOTES_SENTINEL')
    assert paths[notes.section_id] == (_PART, 'Item 1. Financial Statements') and notes.heading_paths is None


def test_pool_row_and_citation_label_name_every_packed_path():
    from stock_mates.research.question_retrieval import _locators
    from stock_mates.research.report_evidence_view import passage_heading
    from stock_mates.research.report_planner_led import candidate_row
    document, chunks = _chunks(True)
    metadata = SimpleNamespace(form='10-Q', accession='0000999001-26-000001', report_date='2026-06-30', filing_date='2026-08-01',
                               acceptance_time='2026-08-01T00:00:00Z')
    source = SimpleNamespace(document=document, metadata=metadata, chunks=chunks)
    results = _holding(chunks, 'RESULTS_SENTINEL')
    row = candidate_row(results, source, amendments=[], topic_ranks={}, foundation=False)
    # heading_path stays the parent's, so Part/Item labels and topic eligibility are unchanged.
    assert row['heading_path'] == list(_RESULTS)
    assert row['heading_paths'] == [list(p) for p in results.heading_paths]
    label = passage_heading(row)
    for path in results.heading_paths:
        assert ' > '.join(path) in label
    margin = candidate_row(_holding(chunks, 'MARGIN_SENTINEL'), source, amendments=[], topic_ranks={},
                           foundation=False)
    assert 'heading_paths' not in margin
    assert passage_heading(margin) == ' > '.join(_RESULTS + ('Gross Margin',))
    section = _locators((source,), {results.chunk_id})[results.chunk_id]['section']
    assert 'Net Sales › Pricing' in section and 'Results of Operations › Net Sales' in section




def test_writer_row_drops_heading_lines_any_packed_path_repeats():
    from stock_mates.research.report_planner_led import writer_row
    passage = {'id': 'P1', 'body': 'b', 'heading_path': ['Item 2', 'Results'],
               'heading_paths': [['Item 2', 'Results'], ['Item 2', 'Results', 'Net Sales']],
               'context': 'HEADING\tNet Sales\nHEADING\tOther'}
    assert writer_row(passage)['context'] == 'HEADING\tOther'


def test_packed_chunks_round_trip_and_verify_both_ways():
    from stock_mates.retrieval.document_index_v3 import DocumentChunkV3, _digest
    document, chunks = _chunks(True)
    again = tuple(DocumentChunkV3.model_validate_json(c.model_dump_json()) for c in chunks)
    assert again == chunks
    verify_document_chunks_v3(document=document, chunks=again)
    results = _holding(chunks, 'RESULTS_SENTINEL')
    stripped = results.model_copy(update={'heading_paths': None})
    stripped = stripped.model_copy(update={'chunk_id': _digest(
        'document-chunk-identity.v3', stripped.model_dump(mode='json', exclude={'chunk_id'}))})
    margin = _holding(chunks, 'MARGIN_SENTINEL')
    added = margin.model_copy(update={'heading_paths': ((_RESULTS + ('Gross Margin',)),)})
    added = added.model_copy(update={'chunk_id': _digest(
        'document-chunk-identity.v3', added.model_dump(mode='json', exclude={'chunk_id'}))})
    for forged in (stripped, added):
        with pytest.raises(ValueError, match='heading paths'):
            verify_document_chunks_v3(document=document, chunks=tuple(forged if c.chunk_id in {
                results.chunk_id, margin.chunk_id} and c.body == forged.body else c for c in chunks))


def test_packed_sections_keep_their_part_and_item():
    from stock_mates.research.report_planner_led import _ITEM, _PART

    def part_item(path):
        part = next((m.group(1).lower() for h in reversed(path) if (m := _PART.search(h))), None)
        return part, next((m.group(1).lower() for h in reversed(path) if (m := _ITEM.search(h))), None)

    document, chunks = _chunks(True)
    paths = _paths(document)
    packed = [c for c in chunks if c.heading_paths]
    assert packed
    for chunk in packed:
        assert {part_item(p) for p in chunk.heading_paths} == {part_item(paths[chunk.section_id])} == {('i', '2')}


def test_the_parent_is_the_nearest_section_in_document_order_and_mda_is_the_extractors():
    from stock_mates.retrieval.document_index_v3 import mda_pack_map
    snapshot = _snapshot(
        '<html><body>'
        f'<div><span style="font-weight:700">{_PART}</span></div>'
        '<div><span style="font-weight:700">Item 1. Financial Statements</span></div>'
        + _label('Discussion of Accounting Policies') + _body('POLICY_SENTINEL ' + _S * 30)
        + _label('Leases', italic=True) + _body('LEASES_SENTINEL ' + _S)
        + f'<div><span style="font-weight:700">{_ITEM}</span></div>'
        + _label('Overview') + _body('FIRST_SENTINEL ' + _S * 30)
        + _label('Results') + _body('RESULTS_SENTINEL ' + _S * 30)
        + _label('Overview') + _body('SECOND_SENTINEL ' + _S * 30)
        + _label('Detail', italic=True) + _body('DETAIL_SENTINEL ' + _S)
        + '<div><span style="font-weight:700">PART II. OTHER INFORMATION</span></div>'
        + '<div><span style="font-weight:700">Item 2. Unregistered Sales</span></div>'
        + _label('Repurchases') + _body('REPURCHASE_SENTINEL ' + _S)
        + '</body></html>')
    document = extract_sec_structural_document(snapshot, mda_headings=True)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)
    packed = mda_pack_map(document)
    holding = {s: _holding(chunks, s) for s in ('SECOND_SENTINEL', 'FIRST_SENTINEL', 'LEASES_SENTINEL',
                                                 'REPURCHASE_SENTINEL', 'DETAIL_SENTINEL')}
    assert holding['DETAIL_SENTINEL'] is holding['SECOND_SENTINEL']
    assert 'DETAIL_SENTINEL' not in holding['FIRST_SENTINEL'].body
    # Only the Part I Item 2 subtree packs: nothing in Item 1 or Part II moves.
    assert len(packed) == 1
    for sentinel in ('LEASES_SENTINEL', 'REPURCHASE_SENTINEL'):
        assert holding[sentinel].heading_paths is None


def test_citation_evidence_and_readable_source_name_each_packed_heading():
    from stock_mates.research.report_planner_led import candidate_row, packed_paths
    from stock_mates.workbench.cli.readable import _source_heading
    document, chunks = _chunks(True)
    metadata = SimpleNamespace(form='10-Q', accession='a', report_date='d', acceptance_time='t')
    source = SimpleNamespace(document=document, metadata=metadata, chunks=chunks)
    row = candidate_row(_holding(chunks, 'RESULTS_SENTINEL'), source, amendments=[], topic_ranks={}, foundation=False)
    evidence = {'context': row['context'], **packed_paths(row)}
    assert evidence['heading_paths'] == row['heading_paths']
    assert _source_heading(evidence) == 'Results of Operations; Net Sales; Pricing'
    margin = candidate_row(_holding(chunks, 'MARGIN_SENTINEL'), source, amendments=[], topic_ranks={}, foundation=False)
    assert packed_paths(margin) == {}
    assert _source_heading({'context': margin['context']}) == 'Gross Margin'
