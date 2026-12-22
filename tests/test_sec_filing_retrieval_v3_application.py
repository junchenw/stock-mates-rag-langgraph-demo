from __future__ import annotations

from datetime import date

import pytest

from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.document_index import (
    ParsedSectionBoundary,
    build_parsed_document_section,
)
from stock_mates.retrieval.document_index_v3 import (
    chunk_sec_structural_document_v3,
)
from stock_mates.retrieval.sec_8k_events import (
    SEC_8K_PARSER_PROFILE,
    SEC_8K_PARSER_VERSION,
)
from stock_mates.retrieval.sec_filing_extraction import (
    TypedAvailability,
    TypedSectionOutcomeV1,
)
from stock_mates.retrieval.sec_filing_retrieval_v3 import (
    SelectedEvidenceRoute,
    TypedSectionSelectorV3,
    build_v3_typed_route_bindings,
)
from tests.support_sec_filing_retrieval_v3 import SecFilingRetrievalMode, SecFilingRetrievalQueryV3
from stock_mates.retrieval.sec_structural_extraction import (
    extract_sec_structural_document,
)
from stock_mates.retrieval.sec_item_1a import (
    SEC_ITEM_1A_PARSER_VERSION,
    SEC_ITEM_1A_PROFILE_ID,
)
from stock_mates.sec_lexical_materialization import materialize_sec_lexical_evidence
from stock_mates.storage.application_document_index_v3 import (
    ApplicationDocumentIndexV3Repository,
)
from stock_mates.storage.db import (
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from tests.sec_filing_retrieval_v3_repository import ApplicationSecFilingRetrievalV3Repository
from tests.sec_filing_chunk_fixtures import _persist_filing_chunks


def _selector() -> TypedSectionSelectorV3:
    return TypedSectionSelectorV3(
        parser_profile=SEC_ITEM_1A_PROFILE_ID,
        parser_version=SEC_ITEM_1A_PARSER_VERSION,
        section_key="item_1a",
    )


def test_verified_v3_route_cannot_retrieve_generic_text_outside_typed_section(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "typed-v3-route.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="10-K",
        accession="0000999001-26-000301",
        document_name="typed-route.htm",
        content=(
            "<p>Supply chain risks outside the typed section.</p>"
            "<h1>Item 1A Risk Factors</h1>"
            "<p>Supply chain risks inside the verified section.</p>"
            "<h1>Item 1B Other</h1>"
            "<p>Supply chain risks after the typed section.</p>"
        ),
        filing_date=date(2026, 4, 1),
    )
    session.commit()
    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"10-K"})
    )
    session.commit()

    build, _all_chunks, bindings = ApplicationDocumentIndexV3Repository(
        session.connection().connection.driver_connection
    ).load(materialization.build_id)
    assert build.build_id == materialization.build_id
    assert len(bindings) == 1

    result = ApplicationSecFilingRetrievalV3Repository(session).retrieve(
        build_id=materialization.build_id,
        query=SecFilingRetrievalQueryV3(
            snapshot_id=snapshot.snapshot_id,
            acceptance_at_lte=metadata.acceptance_time,
            mode=SecFilingRetrievalMode.VERIFIED_THEN_GENERIC,
            selector=_selector(),
            query=DocumentRetrievalQuery(
                query_text="supply chain risks", result_limit=10
            ),
        ),
    )

    assert result.selected_route is SelectedEvidenceRoute.VERIFIED
    assert [item.body for item in result.package.evidence] == [
        "Supply chain risks inside the verified section."
    ]
    assert result.typed_binding == bindings[0]
    serialized = result.model_dump_json()
    assert "outside the typed section" not in serialized
    assert "after the typed section" not in serialized
    session.close()
    engine.dispose()


def test_v3_verified_then_generic_preserves_typed_to_generic_fallback(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "generic-v3-fallback.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="10-K",
        accession="0000999001-26-000302",
        document_name="generic-fallback.htm",
        content=(
            "<h1>Business Overview</h1>"
            "<p>Supply chain risks remain generic evidence.</p>"
        ),
        filing_date=date(2026, 4, 2),
    )
    session.commit()
    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"10-K"})
    )
    session.commit()

    result = ApplicationSecFilingRetrievalV3Repository(session).retrieve(
        build_id=materialization.build_id,
        query=SecFilingRetrievalQueryV3(
            snapshot_id=snapshot.snapshot_id,
            acceptance_at_lte=metadata.acceptance_time,
            mode=SecFilingRetrievalMode.VERIFIED_THEN_GENERIC,
            selector=_selector(),
            query=DocumentRetrievalQuery(
                query_text="supply chain risks", result_limit=10
            ),
        ),
    )

    assert result.selected_route is SelectedEvidenceRoute.GENERIC
    assert result.fallback_reason.value == "missing"
    assert result.typed_binding is None
    assert [item.body for item in result.package.evidence] == [
        "Supply chain risks remain generic evidence."
    ]
    session.close()
    engine.dispose()


def test_v3_batch_retrieval_preserves_variant_identity_and_invariant_scope(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "batch-v3-route.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="10-K",
        accession="0000999001-26-000307",
        document_name="batch-route.htm",
        content=(
            "<h1>Item 1A Risk Factors</h1>"
            "<p>Supply chain disruption is a material risk factor.</p>"
            "<p>Supplier concentration is another material risk.</p>"
            "<h1>Item 1B Other</h1>"
        ),
        filing_date=date(2026, 4, 7),
    )
    session.commit()
    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"10-K"})
    )
    session.commit()
    common = {
        "snapshot_id": snapshot.snapshot_id,
        "acceptance_at_lte": metadata.acceptance_time,
        "mode": SecFilingRetrievalMode.VERIFIED_THEN_GENERIC,
        "selector": _selector(),
    }

    results = ApplicationSecFilingRetrievalV3Repository(session).retrieve_batch(
        build_id=materialization.build_id,
        queries=(
            SecFilingRetrievalQueryV3(
                **common,
                query=DocumentRetrievalQuery(
                    query_text="supply chain disruption", result_limit=10
                ),
            ),
            SecFilingRetrievalQueryV3(
                **common,
                query=DocumentRetrievalQuery(
                    query_text="supplier concentration", result_limit=10
                ),
            ),
        ),
    )

    assert tuple(item.query.query.query_text for item in results) == (
        "chain disruption supply",
        "concentration supplier",
    )
    assert results[0].routing_digest != results[1].routing_digest
    assert results[0].package.package_digest != results[1].package.package_digest
    assert results[0].scope == results[1].scope
    assert results[0].selected_route == results[1].selected_route
    assert results[0].typed_binding == results[1].typed_binding
    session.close()
    engine.dispose()


def test_typed_binding_never_substitutes_matching_text_outside_typed_boundaries(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "typed-boundary-substitution.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _persist_filing_chunks(
        session,
        form_type="10-K",
        accession="0000999001-26-000303",
        document_name="typed-boundary-substitution.htm",
        content=(
            "<p>RISK</p>"
            "<h1>Item 1A Risk Factors</h1>"
            '<p style="text-align:center"><b>RISK</b></p>'
            "<h1>Item 1B Other</h1>"
        ),
        filing_date=date(2026, 4, 3),
    )
    session.commit()

    with pytest.raises(ValueError, match="structural mapping"):
        materialize_sec_lexical_evidence(session, forms=frozenset({"10-K"}))

    session.close()
    engine.dispose()


def test_8k_typed_binding_uses_unique_boundary_for_quoteable_paragraphs(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "8k-typed-boundary.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, _metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="8-K",
        accession="0000999001-26-000304",
        document_name="8k-typed-boundary.htm",
        content=(
            "<p>Repeated event text outside the declared item.</p>"
            "<div>Item 2.02 Results of Operations and Financial Condition</div>"
            "<p>Repeated event text inside the declared item.</p>"
            "<table><tr><td>Revenue</td><td>Increased</td></tr></table>"
            "<p>Closing event detail inside the declared item.</p>"
            "<div>Item 9.01 Financial Statements and Exhibits</div>"
            "<p>Repeated event text after the declared item.</p>"
        ),
        filing_date=date(2026, 4, 4),
        declared_items="2.02,9.01",
    )
    session.commit()

    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"8-K"})
    )
    session.commit()

    _build, chunks, bindings = ApplicationDocumentIndexV3Repository(
        session.connection().connection.driver_connection
    ).load(materialization.build_id)
    binding = next(
        item for item in bindings if item.selector.section_key == "item_2_02"
    )
    bound_block_ids = {item.block_id for item in binding.quoteable_spans}
    bound_bodies = {
        chunk.body
        for chunk in chunks
        if any(
            span.block_id in bound_block_ids for span in chunk.body_source_spans
        )
    }

    assert bound_bodies == {
        "Repeated event text inside the declared item.\n\n"
        "Closing event detail inside the declared item."
    }
    assert "Revenue" not in " ".join(bound_bodies)
    assert "outside the declared item" not in " ".join(bound_bodies)
    assert "after the declared item" not in " ".join(bound_bodies)
    assert all(item.snapshot_id == snapshot.snapshot_id for item in bindings)
    session.close()
    engine.dispose()


def test_8k_typed_binding_maps_table_cell_item_boundaries(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "8k-table-boundary.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _persist_filing_chunks(
        session,
        form_type="8-K",
        accession="0000999001-26-000308",
        document_name="8k-table-boundary.htm",
        content=(
            "<p>Outside the item.</p>"
            "<table><tr><td>Item 2.02 Results of Operations and Financial Condition"
            "</td></tr></table>"
            "<p>Revenue increased during the quarter.</p>"
            "<table><tr><td>Item 9.01 Financial Statements and Exhibits"
            "</td></tr></table>"
            "<p>Exhibit detail after the item.</p>"
        ),
        filing_date=date(2026, 4, 8),
        declared_items="2.02,9.01",
    )
    session.commit()
    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"8-K"})
    )
    _build, chunks, bindings = ApplicationDocumentIndexV3Repository(
        session.connection().connection.driver_connection
    ).load(materialization.build_id)
    binding = next(
        item for item in bindings if item.selector.section_key == "item_2_02"
    )
    bound_ids = {span.block_id for span in binding.quoteable_spans}
    assert {
        chunk.body.encode("utf-8")[span.body_start_utf8:span.body_end_utf8].decode("utf-8")
        for chunk in chunks
        for span in chunk.body_source_spans
        if span.block_id in bound_ids
    } == {"Revenue increased during the quarter."}
    session.close()
    engine.dispose()


def test_8k_typed_binding_rejects_multiple_structural_boundaries(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "8k-ambiguous-boundary.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, _metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="8-K",
        accession="0000999001-26-000305",
        document_name="8k-ambiguous-boundary.htm",
        content=(
            "<h1>Item 8.01 Other Events</h1><p>Repeated event.</p>"
            "<h1>Item 8.01 Other Events</h1><p>Repeated event.</p>"
        ),
        filing_date=date(2026, 4, 5),
        declared_items="8.01",
    )
    document = extract_sec_structural_document(snapshot)
    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
    )
    section = build_parsed_document_section(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        parser_profile=SEC_8K_PARSER_PROFILE,
        parser_version=SEC_8K_PARSER_VERSION,
        section_key="item_8_01",
        heading="Item 8.01 Other Events",
        paragraphs=("Repeated event.",),
        start_boundary=ParsedSectionBoundary(
            heading="Item 8.01 Other Events", block_ordinal=0
        ),
        end_boundary=ParsedSectionBoundary(
            heading="[end-of-document]", block_ordinal=4
        ),
    )
    outcome = TypedSectionOutcomeV1(
        parser_profile=section.parser_profile,
        parser_version=section.parser_version,
        section_key=section.section_key,
        availability=TypedAvailability.EXTRACTED,
        source_status="extracted",
        section_digest=section.content_digest,
    )

    with pytest.raises(ValueError, match="structural mapping"):
        build_v3_typed_route_bindings(
            build_id="a" * 64,
            document=document,
            chunks=chunks,
            typed_outcomes=(outcome,),
            typed_sections=(section,),
        )

    session.close()
    engine.dispose()


def test_8k_typed_binding_rejects_boundary_without_quoteable_paragraphs(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "8k-no-quoteable-boundary.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _persist_filing_chunks(
        session,
        form_type="8-K",
        accession="0000999001-26-000306",
        document_name="8k-no-quoteable-boundary.htm",
        content=(
            "<h1>Item 2.02 Results of Operations and Financial Condition</h1>"
            "<table><tr><td>Revenue</td><td>Increased</td></tr></table>"
            "<h1>Item 9.01 Financial Statements and Exhibits</h1>"
            "<p>Exhibit detail.</p>"
        ),
        filing_date=date(2026, 4, 6),
        declared_items="2.02,9.01",
    )
    session.commit()

    with pytest.raises(ValueError, match="structural mapping"):
        materialize_sec_lexical_evidence(session, forms=frozenset({"8-K"}))

    session.close()
    engine.dispose()
