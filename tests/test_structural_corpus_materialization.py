from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_primary_filing import (
    build_sec_primary_filing_metadata,
    canonical_sec_archive_url,
)


def _inputs():
    filing = SecFiling(
        symbol="AAPL",
        cik="0000999001",
        form_type="10-K",
        accession_number="0000999001-26-000003",
        filing_date=date(2026, 2, 1),
        report_date=date(2025, 12, 27),
        acceptance_datetime=datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        primary_document="a10k.htm",
        metadata=ProviderMetadata(provider="sec_edgar", source="fixture"),
    )
    policy = next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )
    snapshot = build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id=filing.cik,
        document_id=(
            "sec-edgar:0000999001:0000999001-26-000003:10-k:primary"
        ),
        source_version_id=filing.accession_number,
        published_at=filing.acceptance_datetime,
        captured_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=canonical_sec_archive_url(
            cik=filing.cik,
            accession=filing.accession_number,
            primary_document="a10k.htm",
        ),
        content=(
            "<html><body><h1>Risk Factors</h1>"
            "<p>Supply constraints increased.</p></body></html>"
        ),
        source_policy=policy,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    return SimpleNamespace(
        snapshots=(snapshot,),
        filings=(metadata,),
    )


def _application_v3_fixture():
    import sqlite3

    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
        chunk_sec_structural_document_v3,
    )
    from stock_mates.retrieval.sec_structural_extraction import (
        extract_sec_structural_document,
    )

    inputs = _inputs()
    document = extract_sec_structural_document(inputs.snapshots[0])
    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=inputs.snapshots[0].source_policy,
    )
    build = build_document_index_metadata_v3(
        chunks=chunks, sqlite_version=sqlite3.sqlite_version
    )
    return inputs, document, build, chunks


def test_application_v3_repository_preserves_multiple_immutable_builds() -> None:
    import sqlite3

    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
    )
    from stock_mates.storage.application_document_index_v3 import (
        ApplicationDocumentIndexV3Repository,
    )

    _inputs_value, document, first, chunks = _application_v3_fixture()
    second = build_document_index_metadata_v3(
        chunks=chunks, sqlite_version="application-v3-second-build"
    )
    connection = sqlite3.connect(":memory:")
    repository = ApplicationDocumentIndexV3Repository(connection)
    repository.initialize_schema()

    repository.publish(
        build=first, structural_documents=(document,), chunks=chunks, route_bindings=()
    )
    repository.publish(
        build=second, structural_documents=(document,), chunks=chunks, route_bindings=()
    )

    assert repository.load(first.build_id) == (first, chunks, ())
    assert repository.load(second.build_id) == (second, chunks, ())
    assert repository.list_build_ids() == (first.build_id, second.build_id)
    assert repository.load_structural_documents(first.build_id) == (document,)
    repository.publish(
        build=first, structural_documents=(document,), chunks=chunks, route_bindings=()
    )
    assert repository.list_build_ids() == (first.build_id, second.build_id)


@pytest.mark.parametrize('recover', [False, True])
def test_application_v3_reload_rejects_rehashed_parent_version_mismatch(recover):
    import sqlite3
    from stock_mates.retrieval.document_index_v3 import (
        _digest, build_document_index_metadata_v3, chunk_sec_structural_document_v3,
    )
    from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from tests.test_sec_structural_extraction import _snapshot, _annual_layout_html

    snapshot = _snapshot(_annual_layout_html())
    document = extract_sec_structural_document(snapshot, recover_annual_item_headings=recover)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)
    other = 'sec-structural-visible-extractor.v1' if recover else 'sec-structural-visible-extractor.v2'
    changed = chunks[0].model_copy(update={'extractor_version': other})
    changed = changed.model_copy(update={'chunk_id': _digest(
        'document-chunk-identity.v3', changed.model_dump(mode='json', exclude={'chunk_id'}))})
    changed_chunks = (changed, *chunks[1:])
    build = build_document_index_metadata_v3(chunks=changed_chunks, sqlite_version=sqlite3.sqlite_version)
    connection = sqlite3.connect(':memory:')
    repository = ApplicationDocumentIndexV3Repository(connection)
    repository.initialize_schema()
    # Bypass publication to model self-consistent corruption of persisted bytes.
    connection.execute('INSERT INTO application_document_index_build_v3 '
                       '(build_id,build_digest,build_json) VALUES (?,?,?)',
                       (build.build_id, build.build_digest, build.model_dump_json()))
    connection.execute('INSERT INTO application_sec_structural_document_v3 VALUES (?,?,?)',
                       (build.build_id, snapshot.snapshot_id, document.model_dump_json()))
    for chunk in changed_chunks:
        connection.execute('INSERT INTO application_document_chunk_v3 VALUES (?,?,?,?)',
                           (build.build_id, chunk.chunk_id, chunk.snapshot_id, chunk.model_dump_json()))
        connection.execute('INSERT INTO application_document_chunk_v3_fts VALUES (?,?,?,?)',
                           (build.build_id, chunk.chunk_id, chunk.context, chunk.body))
    with pytest.raises(ValueError, match='structural identity'):
        repository.load(build.build_id)
    connection.close()


def test_application_v3_repository_rejects_route_intervals_not_in_the_build() -> None:
    import sqlite3

    from stock_mates.retrieval.sec_filing_retrieval_v3 import (
        BoundQuoteableSpanV1,
        TypedSectionSelectorV3,
        V3TypedRouteBindingV1,
    )
    from stock_mates.storage.application_document_index_v3 import (
        ApplicationDocumentIndexV3Repository,
    )

    inputs, document, build, chunks = _application_v3_fixture()
    span = chunks[0].body_source_spans[0]
    binding = V3TypedRouteBindingV1(
        build_id=build.build_id,
        snapshot_id=inputs.snapshots[0].snapshot_id,
        selector=TypedSectionSelectorV3(
            parser_profile="sec-item-1a",
            parser_version="sec-item-1a-parser.v1",
            section_key="item_1a",
        ),
        typed_section_digest="f" * 64,
        quoteable_spans=(
            BoundQuoteableSpanV1(
                chunk_id=chunks[0].chunk_id,
                block_id=span.block_id,
                source_start_utf8=span.source_start_utf8,
                source_end_utf8=span.source_end_utf8,
                body_start_utf8=span.body_start_utf8,
                body_end_utf8=span.body_end_utf8 - 1,
            ),
        ),
    )
    connection = sqlite3.connect(":memory:")
    repository = ApplicationDocumentIndexV3Repository(connection)
    repository.initialize_schema()

    with pytest.raises(ValueError, match="route binding integrity"):
        repository.publish(
            build=build,
            structural_documents=(document,),
            chunks=chunks,
            route_bindings=(binding,),
        )


def test_verified_v3_route_rejects_any_unbound_quoteable_span() -> None:
    from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
    from tests.evidence_builders import (
        build_document_evidence_package_v3,
        build_document_evidence_v3,
    )
    from stock_mates.retrieval.sec_filing_extraction import (
        TypedAvailability,
        TypedSectionOutcomeV1,
    )
    from tests.support_sec_filing_retrieval_v3 import SecFilingRetrievalMode
    from stock_mates.retrieval.sec_filing_retrieval_v3 import (
        BoundQuoteableSpanV1,
        SecFilingRetrievalScopeV3,
        TypedSectionSelectorV3,
        V3TypedRouteBindingV1,
    )
    from tests.support_sec_filing_retrieval_v3 import (
        SecFilingRetrievalQueryV3,
        build_sec_filing_routing_result_v3,
    )

    inputs, _document, build, chunks = _application_v3_fixture()
    snapshot = inputs.snapshots[0]
    filing = inputs.filings[0]
    query = DocumentRetrievalQuery(query_text="supply", result_limit=5)
    evidence = tuple(
        build_document_evidence_v3(snapshot=snapshot, chunk=chunk) for chunk in chunks
    )
    package = build_document_evidence_package_v3(
        query=query, build=build, mode="context_and_body", evidence=evidence
    )
    selector = TypedSectionSelectorV3(
        parser_profile="sec-item-1a",
        parser_version="sec-item-1a-parser.v1",
        section_key="item_1a",
    )
    request = SecFilingRetrievalQueryV3(
        snapshot_id=snapshot.snapshot_id,
        acceptance_at_lte=filing.acceptance_time,
        mode=SecFilingRetrievalMode.VERIFIED_ONLY,
        selector=selector,
        query=query,
    )
    scope = SecFilingRetrievalScopeV3(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        metadata_id=filing.metadata_id,
        metadata_digest=filing.metadata_digest,
        subject_id=filing.cik,
        document_id=snapshot.document_id,
        accession=filing.accession,
        form=filing.form,
        acceptance_time=filing.acceptance_time,
        structural_document_digest=chunks[0].structural_document_digest,
        build_id=build.build_id,
        build_digest=build.build_digest,
    )
    outcome = TypedSectionOutcomeV1(
        parser_profile=selector.parser_profile,
        parser_version=selector.parser_version,
        section_key=selector.section_key,
        availability=TypedAvailability.EXTRACTED,
        source_status="extracted",
        section_digest="f" * 64,
    )
    spans = tuple(
        BoundQuoteableSpanV1(
            chunk_id=item.chunk_id,
            block_id=span.block_id,
            source_start_utf8=span.source_start_utf8,
            source_end_utf8=span.source_end_utf8,
            body_start_utf8=span.body_start_utf8,
            body_end_utf8=span.body_end_utf8,
        )
        for item in chunks
        for span in item.body_source_spans
    )
    binding = V3TypedRouteBindingV1(
        build_id=build.build_id,
        snapshot_id=snapshot.snapshot_id,
        selector=selector,
        typed_section_digest=outcome.section_digest,
        quoteable_spans=spans,
    )

    result = build_sec_filing_routing_result_v3(
        query=request,
        scope=scope,
        typed_outcome=outcome,
        fallback_reason=None,
        package=package,
        typed_binding=binding,
    )
    assert result.selected_route.value == "verified"
    assert result.typed_binding == binding

    with pytest.raises(ValueError, match="routing integrity"):
        build_sec_filing_routing_result_v3(
            query=request,
            scope=scope.model_copy(update={"snapshot_digest": "0" * 64}),
            typed_outcome=outcome,
            fallback_reason=None,
            package=package,
            typed_binding=binding,
        )

    shortened = spans[0].model_copy(
        update={"body_end_utf8": spans[0].body_end_utf8 - 1}
    )
    with pytest.raises(ValueError, match="unbound quoteable"):
        build_sec_filing_routing_result_v3(
            query=request,
            scope=scope,
            typed_outcome=outcome,
            fallback_reason=None,
            package=package,
            typed_binding=binding.model_copy(
                update={"quoteable_spans": (shortened, *spans[1:])}
            ),
        )


def _persisted_session(tmp_path):
    from stock_mates.retrieval.sec_filing_extraction import extract_sec_filing
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository

    inputs = _inputs()
    engine = create_engine_for_path(tmp_path / "application.sqlite3")
    init_database(engine)
    session = create_session_factory(engine)()
    snapshot, metadata = inputs.snapshots[0], inputs.filings[0]
    extraction, sections = extract_sec_filing(snapshot, metadata)
    with session.begin():
        DocumentSnapshotRepository(session).save(snapshot)
        SecPrimaryFilingMetadataV2Repository(session).save(metadata)
        SecFilingExtractionRepository(session).save(extraction, sections)
    return engine, session, inputs


def test_precomputed_reuse_matches_full_materialization_without_reextraction(
    tmp_path, monkeypatch
) -> None:
    import stock_mates.sec_lexical_materialization as lexical

    engine, session, inputs = _persisted_session(tmp_path)
    try:
        _inputs_again, document, build, chunks = _application_v3_fixture()
        full = lexical.materialize_sec_lexical_evidence(session, forms=frozenset({"10-K"}))
        session.commit()

        def unexpected(*args, **kwargs):
            raise AssertionError("reused snapshots must not be re-extracted")

        monkeypatch.setattr(lexical, "extract_sec_structural_document", unexpected)
        monkeypatch.setattr(lexical, "chunk_sec_structural_document_v3", unexpected)
        reused = lexical.materialize_sec_lexical_evidence(
            session,
            forms=frozenset({"10-K"}),
            precomputed={document.snapshot_id: (document, chunks)},
        )
        session.commit()
        assert reused == full == build

        tampered = document.model_copy(update={"snapshot_digest": "0" * 64})
        with pytest.raises(ValueError, match="reused document mismatch"):
            lexical.materialize_sec_lexical_evidence(
                session,
                forms=frozenset({"10-K"}),
                precomputed={document.snapshot_id: (tampered, chunks)},
            )
        session.rollback()
        with pytest.raises(ValueError, match="inventory mismatch"):
            lexical.materialize_sec_lexical_evidence(
                session,
                forms=frozenset({"10-K"}),
                precomputed={
                    document.snapshot_id: (document, chunks),
                    "unknown-snapshot": (document, chunks),
                },
            )
        session.rollback()
        assert inputs.snapshots[0].snapshot_id == document.snapshot_id
    finally:
        session.close()
        engine.dispose()


def test_quarterly_mda_headings_only_behind_the_switch_and_pinned_builds_replay(tmp_path):
    """#1552 (10q-mda.v6 since #1562 round 2): the MD&A headings extractor is off by default (10-Qs stay v1); the switch
    extracts 10-Qs under it and 10-Ks under v1; a v1 pin for a 10-Q replays as v1 even with the switch on, and an MD&A
    headings pin replays as pinned with it off."""
    from datetime import date
    from stock_mates.sec_lexical_materialization import materialize_sec_lexical_evidence
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from tests.sec_filing_chunk_fixtures import _persist_filing_chunks
    from tests.test_sec_structural_extraction import _annual_layout_html, _quarterly_html

    v1, v6 = 'sec-structural-visible-extractor.v1', 'sec-structural-visible-extractor.10q-mda.v6'
    engine = create_engine_for_path(tmp_path / 'materialization.sqlite3')
    init_database(engine)
    with create_session_factory(engine)() as session:
        _, quarterly, _, _ = _persist_filing_chunks(session, form_type='10-Q', accession='0000999001-26-000002',
            document_name='quarter.htm', content=_quarterly_html(), filing_date=date(2026, 5, 1))
        _, annual, _, _ = _persist_filing_chunks(session, form_type='10-K', accession='0000999001-26-000001',
            document_name='annual.htm', content=_annual_layout_html(), filing_date=date(2026, 2, 1))
        repository = ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection)
        forms = frozenset({'10-K', '10-Q'})

        def versions(build):
            return {d.snapshot_id: d.extractor_version for d in repository.load_structural_documents(build.build_id)}

        def document(build, snapshot):
            return next(d for d in repository.load_structural_documents(build.build_id) if d.snapshot_id == snapshot.snapshot_id)

        default = materialize_sec_lexical_evidence(session, forms=forms)
        assert versions(default) == {quarterly.snapshot_id: v1, annual.snapshot_id: v1}
        switched = materialize_sec_lexical_evidence(session, forms=forms, mda_headings=True)
        assert versions(switched) == {quarterly.snapshot_id: v6, annual.snapshot_id: v1}
        # #1562 round 2: the 10-K document is byte-identical with the switch on and off.
        assert document(switched, annual) == document(default, annual)
        assert {c.extractor_version for c in repository.load(switched.build_id)[1]
                if c.snapshot_id == quarterly.snapshot_id} == {v6}
        pinned_v1 = materialize_sec_lexical_evidence(session, forms=forms, mda_headings=True,
            extractor_versions_by_snapshot={quarterly.snapshot_id: v1, annual.snapshot_id: v1})
        assert set(versions(pinned_v1).values()) == {v1}
        pinned_v6 = materialize_sec_lexical_evidence(session, forms=forms,
            extractor_versions_by_snapshot={quarterly.snapshot_id: v6, annual.snapshot_id: v1})
        assert versions(pinned_v6) == {quarterly.snapshot_id: v6, annual.snapshot_id: v1}
    engine.dispose()


def test_mda_headings_switch_is_part_of_the_processing_versions():
    """#1552: off, today's processing versions are unchanged (no rebuild, frozen digests hold); on, the MD&A headings
    key (10q-mda.v6 since #1562 round 2) joins the binding input, so v1 and v6 builds never share a binding or reuse each other's
    documents."""
    from stock_mates.sec_lexical_v3_materialization import PROCESSING_VERSIONS, processing_versions

    assert 'mda_headings_extractor' not in PROCESSING_VERSIONS
    assert processing_versions() == PROCESSING_VERSIONS
    assert processing_versions(mda_headings=True) == {
        **PROCESSING_VERSIONS, 'mda_headings_extractor': 'sec-structural-visible-extractor.10q-mda.v6',
        'mda_packing': 'mda-short-section-packing.v1'}
