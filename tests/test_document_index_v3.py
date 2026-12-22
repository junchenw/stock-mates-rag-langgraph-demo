from __future__ import annotations

from datetime import datetime, timezone

import pytest

from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_structural_extraction import (
    extract_sec_structural_document,
)
from tests.synthetic_money import TABLE_CELL_AMOUNT


def _snapshot(content: str):
    policy = next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )
    return build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id="0000999001",
        document_id="sec-edgar:0000999001:fixture:10-k:primary",
        source_version_id="fixture",
        captured_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
        media_type="text/html",
        content=content,
        source_policy=policy,
    )


def test_v3_body_spans_exclude_repeatable_heading_and_table_header_context() -> None:
    try:
        from stock_mates.retrieval.document_index_v3 import (
            chunk_sec_structural_document_v3,
        )
    except ModuleNotFoundError:
        pytest.fail("the GR-04B V3 chunker is missing")

    snapshot = _snapshot(
        f"""
        <html><body>
          <h1>Annual Report</h1>
          <p>Risk grew.</p>
          <table>
            <tr><th>Metric</th><th>Value</th></tr>
            <tr><th>Revenue</th><td>{TABLE_CELL_AMOUNT}</td></tr>
          </table>
        </body></html>
        """
    )
    document = extract_sec_structural_document(snapshot)

    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
    )

    assert [chunk.body for chunk in chunks] == ["Risk grew.", TABLE_CELL_AMOUNT]
    assert [chunk.context for chunk in chunks] == [
        "HEADING\tAnnual Report",
        "TABLE_HEADER\tValue\nTABLE_HEADER\tRevenue\nHEADING\tAnnual Report",
    ]
    blocks = {block.block_id: block for block in document.blocks}
    quoteable_ids = {
        block.block_id
        for block in document.blocks
        if block.kind in {"paragraph", "list_item", "table_data_cell"}
        and block.content
    }
    assert {
        span.block_id for chunk in chunks for span in chunk.body_source_spans
    } == quoteable_ids
    assert all(
        span.source_start_utf8 == 0
        and span.source_end_utf8 == len(blocks[span.block_id].content.encode("utf-8"))
        for chunk in chunks
        for span in chunk.body_source_spans
    )
    assert all(
        blocks[span.block_id].kind
        not in {"heading", "table_header_cell"}
        for chunk in chunks
        for span in chunk.body_source_spans
    )
    assert all(
        ref.kind in {"heading", "table_header_cell"}
        for chunk in chunks
        for ref in chunk.context_source_refs
    )


@pytest.mark.parametrize("empty_header", ["", " \n ", "<span></span>"])
def test_v3_empty_referenced_table_headers_do_not_become_context(empty_header: str) -> None:
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3

    snapshot = _snapshot(
        f'<html><body><h1>Annual Report</h1><table>'
        f'<tr><th id="blank">{empty_header}</th><th id="label">Metric</th></tr>'
        f'<tr><td headers="blank label">Recorded value.</td></tr>'
        f'</table></body></html>'
    )
    document = extract_sec_structural_document(snapshot)
    empty_ids = {block.block_id for block in document.blocks if block.kind == "table_header_cell" and block.content is None}
    assert len(empty_ids) == 1
    assert any(empty_ids.intersection(block.applicable_header_block_ids) for block in document.blocks if block.kind == "table_data_cell")

    chunks = chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)

    assert len(chunks) == 1
    assert chunks[0].body == "Recorded value."
    assert chunks[0].context == "TABLE_HEADER\tMetric\nHEADING\tAnnual Report"
    assert empty_ids.isdisjoint(ref.primary_block_id for ref in (*chunks[0].context_source_refs, *chunks[0].omitted_context_source_refs))
    assert {span.block_id for span in chunks[0].body_source_spans} == {block.block_id for block in document.blocks if block.kind == "table_data_cell"}


def test_v3_context_deduplicates_complete_values_and_omits_without_truncation() -> None:
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )

    snapshot = _snapshot(
        """
        <html><body><h1>Annual Report</h1><table>
          <tr><th id="a">Same</th><th id="b">Same</th></tr>
          <tr><td headers="a b">Value</td></tr>
        </table></body></html>
        """
    )
    document = extract_sec_structural_document(snapshot)

    chunk = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
        max_context_utf8_bytes=len("TABLE_HEADER\tSame".encode("utf-8")),
    )[0]

    assert chunk.context == "TABLE_HEADER\tSame"
    assert len(chunk.context_source_refs) == 1
    assert len(chunk.context_source_refs[0].contributing_block_ids) == 2
    assert [item.rendered_record for item in chunk.omitted_context_source_refs] == [
        "HEADING\tAnnual Report"
    ]


def test_v3_context_dedup_contributors_remain_in_source_order_after_priority() -> None:
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )

    snapshot = _snapshot(
        """
        <html><body><h1>Same</h1><table>
          <tr><th id="header">Same</th></tr>
          <tr><td headers="header">Value</td></tr>
        </table></body></html>
        """
    )
    document = extract_sec_structural_document(snapshot)
    blocks = {item.block_id: item for item in document.blocks}

    ref = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
    )[0].context_source_refs[0]

    assert ref.kind == "table_header_cell"
    assert [blocks[item].ordinal for item in ref.contributing_block_ids] == sorted(
        blocks[item].ordinal for item in ref.contributing_block_ids
    )


def test_v3_utf8_fallback_partitions_oversized_quoteable_block_exactly_once() -> None:
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )

    snapshot = _snapshot("<html><body><p>ééé</p></body></html>")
    document = extract_sec_structural_document(snapshot)

    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
        max_body_utf8_bytes=4,
    )

    assert [item.body for item in chunks] == ["éé", "é"]
    assert [
        (span.source_start_utf8, span.source_end_utf8)
        for item in chunks
        for span in item.body_source_spans
    ] == [(0, 4), (4, 6)]


def test_v3_oversized_narrative_splits_at_complete_sentence_before_byte_fallback() -> None:
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )

    snapshot = _snapshot(
        "<html><body><p>First sentence. Second sentence.</p></body></html>"
    )
    document = extract_sec_structural_document(snapshot)

    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
        max_body_utf8_bytes=17,
    )

    assert [item.body for item in chunks] == ["First sentence. ", "Second sentence."]


def test_v3_sentence_splitter_does_not_duplicate_tail_after_byte_fallback() -> None:
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )

    snapshot = _snapshot(
        "<html><body><p>abcdefghijk. tail.</p></body></html>"
    )
    document = extract_sec_structural_document(snapshot)

    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
        max_body_utf8_bytes=10,
    )

    assert [item.body for item in chunks] == ["abcdefghij", "k. \n\ntail."]
    assert [
        (span.source_start_utf8, span.source_end_utf8)
        for item in chunks
        for span in item.body_source_spans
    ] == [(0, 10), (10, 13), (13, 18)]


def test_v3_build_binds_both_exact_retrieval_profiles_and_integrity() -> None:
    try:
        from stock_mates.retrieval.document_index_v3 import (
            build_document_index_metadata_v3,
            verify_document_index_build_v3,
        )
    except ImportError:
        pytest.fail("the V3 build identity boundary is missing")
    snapshot = _snapshot("<html><body><p>Risk grew.</p></body></html>")
    document = extract_sec_structural_document(snapshot)
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )

    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
    )

    build = build_document_index_metadata_v3(
        chunks=chunks,
        sqlite_version="3.fixture",
    )

    assert build.fts_column_order == ("context", "body")
    assert [item.mode for item in build.retrieval_profiles] == [
        "body_only",
        "context_and_body",
    ]
    assert [item.bm25_weights for item in build.retrieval_profiles] == [
        (0.0, 1.0),
        (1.0, 1.0),
    ]
    assert build.query_normalization_version == "document-query-normalization.v1"
    assert build.match_expression_version == "document-fts-match-expression.v1"
    assert build.sentence_splitter_version == "sec-structure-sentence-splitter.v1"
    verify_document_index_build_v3(build=build, chunks=chunks)
    with pytest.raises(ValueError, match="integrity"):
        verify_document_index_build_v3(
            build=build.model_copy(update={"build_digest": "0" * 64}),
            chunks=chunks,
        )


def test_v3_document_verification_rejects_missing_quoteable_source_coverage() -> None:
    try:
        from stock_mates.retrieval.document_index_v3 import (
            verify_document_chunks_v3,
        )
    except ImportError:
        pytest.fail("the V3 quoteable-coverage verifier is missing")
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )

    snapshot = _snapshot(
        "<html><body><p>First disclosure.</p><p>Second disclosure.</p></body></html>"
    )
    document = extract_sec_structural_document(snapshot)
    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
        max_body_utf8_bytes=18,
    )

    verify_document_chunks_v3(document=document, chunks=chunks)
    with pytest.raises(ValueError, match="coverage"):
        verify_document_chunks_v3(document=document, chunks=chunks[:-1])


@pytest.mark.parametrize('recover', [False, True])
def test_v3_rehashed_chunk_cannot_change_its_parent_extractor_version(recover):
    from stock_mates.retrieval.document_index_v3 import (
        _digest, chunk_sec_structural_document_v3, verify_document_chunk_v3,
        verify_document_chunks_v3,
    )
    from tests.test_sec_structural_extraction import _annual_layout_html

    snapshot = _snapshot(_annual_layout_html())
    document = extract_sec_structural_document(snapshot, recover_annual_item_headings=recover)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)
    other = 'sec-structural-visible-extractor.v1' if recover else 'sec-structural-visible-extractor.v2'
    changed = chunks[0].model_copy(update={'extractor_version': other})
    changed = changed.model_copy(update={'chunk_id': _digest(
        'document-chunk-identity.v3', changed.model_dump(mode='json', exclude={'chunk_id'}))})
    verify_document_chunk_v3(changed)  # All self hashes are valid.
    with pytest.raises(ValueError, match='structural identity'):
        verify_document_chunks_v3(document=document, chunks=(changed, *chunks[1:]))


def test_v3_reused_chunk_with_rehashed_body_change_is_rejected():
    from stock_mates.retrieval.document_index_v3 import (
        _digest, chunk_sec_structural_document_v3, verify_document_chunks_v3,
    )

    snapshot = _snapshot(
        "<html><body><h1>Item 1A. Risk Factors</h1>"
        "<p>Supply constraints increased operating risk.</p></body></html>"
    )
    document = extract_sec_structural_document(snapshot)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)
    verify_document_chunks_v3(document=document, chunks=chunks)
    body = chunks[0].body.replace("increased", "decreased")
    changed = chunks[0].model_copy(update={
        'body': body, 'body_digest': _digest('document-chunk-body.v3', body)})
    changed = changed.model_copy(update={'chunk_id': _digest(
        'document-chunk-identity.v3', changed.model_dump(mode='json', exclude={'chunk_id'}))})
    with pytest.raises(ValueError):
        verify_document_chunks_v3(document=document, chunks=(changed, *chunks[1:]))


def test_application_index_load_refuses_tampered_fts_and_unknown_build(tmp_path) -> None:
    import pytest
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from tests.test_report_planner_led_runtime import sqlite_fixture
    path, build = sqlite_fixture(tmp_path)
    engine = create_engine_for_path(path)
    try:
        with create_session_factory(engine)() as session:
            connection = session.connection().connection.driver_connection
            repository = ApplicationDocumentIndexV3Repository(connection)
            assert repository.load(build)[1]
            with pytest.raises(ValueError):
                repository.load("f" * 64)
            with pytest.raises(ValueError, match="structural documents not found"):
                repository.load_structural_documents("f" * 64)
            connection.execute("UPDATE application_document_chunk_v3_fts SET body = body || ' tampered' "
                               "WHERE rowid = (SELECT min(rowid) FROM application_document_chunk_v3_fts)")
            with pytest.raises(ValueError, match="FTS integrity failed"):
                repository.load(build)
    finally:
        engine.dispose()


def test_build_metadata_refuses_empty_or_duplicate_chunks() -> None:
    import pytest
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
    with pytest.raises(ValueError, match="nonempty and unique"):
        build_document_index_metadata_v3(chunks=(), sqlite_version="3.45.0")
