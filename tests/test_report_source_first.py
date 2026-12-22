"""Synthetic source-first scope checks; no corpus or provider access."""

from datetime import datetime, timezone

import pytest

from tests.test_whole_filing_coverage import _filing_fixture


def _filing(form, accession, day, content):
    return _filing_fixture(
        form=form,
        accession=accession,
        accepted_at=datetime(2026, 1, day, tzinfo=timezone.utc),
        content=content,
    )


def _v6_annual(source):
    import sqlite3
    from types import SimpleNamespace
    from stock_mates.research.contracts import ResearchQuestion, build_question_routing_input
    from stock_mates.research.whole_filing_coverage import (
        VerifiedFilingSelectorV4, build_whole_filing_coverage_inventory_for_assembled_engine_v1,
    )
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
    from tests.test_whole_filing_coverage import _issuer_identity

    build = build_document_index_metadata_v3(
        chunks=source.chunks, sqlite_version=sqlite3.sqlite_version)
    filing = source.metadata
    inventory = build_whole_filing_coverage_inventory_for_assembled_engine_v1(
        routing_input=build_question_routing_input(
            ResearchQuestion(symbol="AAPL", question="Annual filing overview")),
        verified_filing_selector=VerifiedFilingSelectorV4(
            cik=filing.cik, form=filing.form, accession=filing.accession,
            snapshot_id=filing.snapshot_id, snapshot_digest=filing.snapshot_digest,
            acceptance_time=filing.acceptance_time, build_id=build.build_id,
            build_digest=build.build_digest,
        ),
        issuer_identity=_issuer_identity(), build=build, build_chunks=source.chunks,
        snapshots=(source.snapshot,), filing_metadata=(filing,),
        structural_documents=(source.document,),
    )
    return SimpleNamespace(**{**vars(source), "inventory": inventory})


def test_scoped_selection_reads_late_annual_and_quarterly_sections_but_no_8k():
    from stock_mates.research.report_source_first import select_scoped_chunks

    annual = _filing("10-K", "0000999001-26-000001", 1, """
        <h2>Item 1. Business</h2><p>Early product business.</p>
        <h3>Late business detail</h3><p>Late supply relationship.</p>
        <h2>Item 1A. Risk Factors</h2><p>Supplier qualification risk.</p>
        <h2>Item 7. Financial Statements</h2><p>Excluded annual finance.</p>
    """)
    quarter = _filing("10-Q", "0000999001-26-000002", 2, """
        <h2>Part I</h2><h3>Item 2. Management Discussion</h3><p>Updated business trend.</p>
        <h2>Part II</h2><h3>Item 1. Legal Proceedings</h3><p>Material litigation.</p>
        <h3>Item 1A. Risk Factors</h3><p>New regulatory risk.</p>
        <h3>Item 6. Exhibits</h3><p>Excluded exhibit description.</p>
    """)
    event = _filing("8-K", "0000999001-26-000003", 3, """
        <h2>Item 1.01 Material Agreement</h2><p>New service contract.</p>
        <h2>Item 2.01 Asset Acquisition</h2><p>Acquired a logistics business.</p>
        <h2>Item 2.02 Results of Operations</h2><p>Unaudited revenue estimate.</p>
        <h2>Item 2.05 Exit Activities</h2><p>Closed a distribution center.</p>
        <h2>Item 8.01 Other Events</h2><p>Business integration update.</p>
        <h2>Item 9.01 Exhibits</h2><p>Press-release exhibit.</p>
    """)

    selected = select_scoped_chunks((annual, quarter, event), cutoff="2026-01-04T00:00:00Z",
                                    verify_parents=False)
    text = " ".join(chunk.body for chunk in selected)
    for phrase in ("Early product business", "Late supply relationship", "Supplier qualification risk",
                   "Updated business trend", "Material litigation", "New regulatory risk"):
        assert phrase in text
    # Reports use 10-K and 10-Q only (#1145): no 8-K section is selected.
    for phrase in ("Excluded annual finance", "Excluded exhibit description", "Unaudited revenue estimate",
                   "Press-release exhibit", "New service contract", "Acquired a logistics business",
                   "Closed a distribution center", "Business integration update"):
        assert phrase not in text


def test_scoped_selection_rejects_missing_annual_anchor():
    from stock_mates.research.report_source_first import select_scoped_chunks

    event = _filing("8-K", "0000999001-26-000003", 3,
                    "<h2>Item 8.01 Other Events</h2><p>Business update.</p>")
    with pytest.raises(ValueError, match="annual_anchor_unavailable"):
        select_scoped_chunks((event,), cutoff="2026-01-04T00:00:00Z")























def test_scoped_selection_requires_v6_parent_by_default():
    from stock_mates.research.report_source_first import select_scoped_chunks

    annual = _filing("10-K", "0000999001-26-000001", 1,
                     "<h2>Item 1. Business</h2><p>Annual operation.</p>")
    with pytest.raises(ValueError, match="scoped_parent_unavailable"):
        select_scoped_chunks((annual,), cutoff="2026-01-04T00:00:00Z")


def test_scoped_source_requires_full_v6_parent_inventory_for_annual_filing():
    from types import SimpleNamespace
    from test_structural_corpus_materialization import _application_v3_fixture
    from stock_mates.research.contracts import ResearchQuestion, build_question_routing_input
    from stock_mates.research.whole_filing_coverage import (
        VerifiedFilingSelectorV4, build_whole_filing_coverage_inventory_for_assembled_engine_v1,
    )
    from stock_mates.research.report_source_first import verify_scoped_parent
    from tests.test_whole_filing_coverage import _issuer_identity

    inputs, document, build, chunks = _application_v3_fixture()
    filing = inputs.filings[0]
    inventory = build_whole_filing_coverage_inventory_for_assembled_engine_v1(
        routing_input=build_question_routing_input(
            ResearchQuestion(symbol="AAPL", question="Annual filing overview")),
        verified_filing_selector=VerifiedFilingSelectorV4(
            cik=filing.cik, form=filing.form, accession=filing.accession,
            snapshot_id=filing.snapshot_id, snapshot_digest=filing.snapshot_digest,
            acceptance_time=filing.acceptance_time, build_id=build.build_id,
            build_digest=build.build_digest,
        ),
        issuer_identity=_issuer_identity(), build=build, build_chunks=chunks,
        snapshots=inputs.snapshots, filing_metadata=inputs.filings,
        structural_documents=(document,),
    )
    source = SimpleNamespace(snapshot=inputs.snapshots[0], metadata=filing,
                             document=document, chunks=chunks, inventory=inventory)
    verify_scoped_parent(source)
    with pytest.raises(ValueError, match="scoped_parent_mismatch"):
        verify_scoped_parent(SimpleNamespace(**{**vars(source), "chunks": ()}))




def test_scoped_source_rejects_tampered_primary_filing_binding():
    from types import SimpleNamespace
    from stock_mates.research.report_source_first import select_scoped_chunks
    from stock_mates.retrieval.sec_primary_filing import SecPrimaryFilingMetadataError

    annual = _filing("10-K", "0000999001-26-000001", 1,
                     "<h2>Item 1. Business</h2><p>Annual operation.</p>")
    altered = SimpleNamespace(**{**vars(annual), "metadata": annual.metadata.model_copy(
        update={"snapshot_digest": "0" * 64})})
    with pytest.raises(SecPrimaryFilingMetadataError):
        select_scoped_chunks((altered,), cutoff="2026-01-04T00:00:00Z",
                             verify_parents=False)


def test_scoped_parent_dispatches_exact_v7_type_and_keeps_full_parent_binding():
    from types import SimpleNamespace
    from test_whole_filing_coverage import _assembled_inventory_fixture
    from stock_mates.research.whole_filing_coverage import WholeFilingCoverageInventoryV7
    from tests.coverage_builders import (
        build_whole_filing_coverage_inventory_for_assembled_engine_v2,
    )
    from stock_mates.research.report_source_first import verify_scoped_parent, select_scoped_chunks

    inventory, source = _assembled_inventory_fixture(
        build_whole_filing_coverage_inventory_for_assembled_engine_v2)
    verify_scoped_parent(source)
    assert select_scoped_chunks((source,), cutoff=source.metadata.acceptance_time)
    with pytest.raises(ValueError, match="scoped_parent_mismatch"):
        verify_scoped_parent(SimpleNamespace(**{**vars(source), "chunks": ()}))

    class UnknownInventory(WholeFilingCoverageInventoryV7):
        pass

    unknown = UnknownInventory.model_validate(inventory.model_dump())
    with pytest.raises(ValueError, match="scoped_parent_unavailable"):
        verify_scoped_parent(SimpleNamespace(**{**vars(source), "inventory": unknown}))



def _verified_linked_v7(content):
    from tests.test_whole_filing_coverage import _assembled_inventory_fixture
    from stock_mates.research.whole_filing_coverage import WholeFilingCoverageInventoryV7
    from tests.coverage_builders import (
        build_whole_filing_coverage_inventory_for_assembled_engine_v2,
    )
    from stock_mates.research.report_source_first import verify_scoped_parent

    inventory, source = _assembled_inventory_fixture(
        build_whole_filing_coverage_inventory_for_assembled_engine_v2,
        content=content, annual_recovery_version='v3')
    assert type(inventory) is WholeFilingCoverageInventoryV7
    verify_scoped_parent(source)
    return source


@pytest.mark.parametrize('boundary', [
    'Item 1B. Unresolved Staff Comments',
    '<b>It</b><span>em 1B. Unresolved Staff Comments</span>',
    'I<span>tem</span> 1B. Unresolved Staff Comments',
    '<span>Item 1</span><b>B. Unresolved Staff Comments</b>',
])
@pytest.mark.parametrize('separator', ['<br>', '<hr>', '<div></div>'])
def test_v7_scope_refuses_later_boundary_inside_one_extraction_owner(boundary, separator):
    from tests.test_sec_structural_extraction import _linked_annual_html
    from stock_mates.research.report_source_first import select_scoped_chunks

    html = _linked_annual_html().replace(
        'Supply concentration creates material risk.',
        'Supply concentration creates material risk.' + separator + boundary
        + ' STAFF_COMMENT_SENTINEL must never enter risk evidence.')
    source = _verified_linked_v7(html)
    # The complete parent retains the sentinel; only admission must refuse it.
    assert 'STAFF_COMMENT_SENTINEL' in ' '.join(c.body for c in source.chunks)
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((source,), cutoff=source.metadata.acceptance_time)


@pytest.mark.parametrize('hidden_link', [
    '<a hidden href="#toc">Table of Contents</a>',
    '<span hidden><a href="#toc">Table of Contents</a></span>',
    '<span style="display:none"><a href="#toc">Table of Contents</a></span>',
])
def test_v7_scope_refuses_excluded_linked_contents_navigation_witness(hidden_link):
    from tests.test_sec_structural_extraction import _linked_annual_html
    from stock_mates.research.report_source_first import select_scoped_chunks

    html = _linked_annual_html().replace('<body>', '<body><div id="toc"></div>')
    html = html.replace('<p>Supply concentration',
        '<p>Table of Contents' + hidden_link + '</p>'
        '<p>NAVIGATION_SENTINEL must never enter risk evidence.</p>'
        '<p>Supply concentration')
    source = _verified_linked_v7(html)
    assert 'NAVIGATION_SENTINEL' in ' '.join(c.body for c in source.chunks)
    with pytest.raises(ValueError, match='^annual_sections_unavailable$'):
        select_scoped_chunks((source,), cutoff=source.metadata.acceptance_time)


@pytest.mark.parametrize('addition', [
    '', '<br>Ordinary risk prose remains admissible.',
    '<br>We refer to Item 1B for staff comments.',
    '<br><span>Ordinary risk prose</span> remains admissible.',
    '</p><p><a href="#toc">Table of Contents</a></p><p>More genuine risk prose.',
])
def test_v7_scope_preserves_valid_linked_recovery_controls(addition):
    from tests.test_sec_structural_extraction import _linked_annual_html
    from stock_mates.research.report_source_first import select_scoped_chunks

    html = _linked_annual_html().replace('<body>', '<body><div id="toc"></div>')
    html = html.replace('Supply concentration creates material risk.',
        'Supply concentration creates material risk.' + addition)
    html = html.replace('Excluded staff comments.', 'STAFF_COMMENT_SENTINEL remains outside scope.')
    source = _verified_linked_v7(html)
    assert source.document.extractor_version == 'sec-structural-visible-extractor.v3'
    selected = select_scoped_chunks((source,), cutoff=source.metadata.acceptance_time)
    text = ' '.join(c.body for c in selected)
    assert 'Enterprise software contracts.' in text
    assert 'Supply concentration creates material risk.' in text
    assert 'STAFF_COMMENT_SENTINEL' not in text


@pytest.mark.parametrize('wrapper', ['div', 'p'])
def test_v7_scope_keeps_structurally_wrapped_valid_heading_cells(wrapper):
    from tests.test_sec_structural_extraction import _linked_annual_html
    from stock_mates.research.report_source_first import select_scoped_chunks

    html = _linked_annual_html().replace(
        '<span style="font-weight:700">', f'<{wrapper}><span style="font-weight:700">'
    ).replace('</span></td>', f'</span></{wrapper}></td>')
    source = _verified_linked_v7(html)
    assert source.document.extractor_version == 'sec-structural-visible-extractor.v3'
    selected = select_scoped_chunks((source,), cutoff=source.metadata.acceptance_time)
    assert 'Supply concentration creates material risk.' in ' '.join(c.body for c in selected)
