from __future__ import annotations

import re
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from stock_mates.data.schemas import (
    CompanyIdentity,
    ProviderMetadata,
    SecFiling,
)
from stock_mates.research.contracts import (
    ResearchQuestion,
    build_question_routing_input,
)
from stock_mates.research.policy import (
    QuestionCapabilityV1,
    QuestionRouteDispositionV1,
)


def _route(question: str):
    routing_input = build_question_routing_input(
        ResearchQuestion(symbol="AAPL", question=question)
    )
    return routing_input, SimpleNamespace(
        router_policy_id="question-router-policy.v1",
        disposition=QuestionRouteDispositionV1.READY,
        capabilities=(QuestionCapabilityV1.SEC_FILING_SUMMARY,),
        question_digest=routing_input.question_digest,
        plan_digest=(
            "60557d0b3c5552a9cdc98641f949568a1a993d1ae9f87f7cce68d2bcfc0d8a99"
            if "10-K" in question
            else "7078df8d9e425838d8304970a4fa7ae2958e6d134a56e6df675bfdcff60540e1"
        ),
    )


def _build_verified_inventory(*, routing_input, route_plan, **kwargs):
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    target_form = "10-K" if "10-K" in routing_input.question else "10-Q"
    return build_whole_filing_coverage_inventory_for_v4_route(
        routing_input=routing_input,
        verified_filing_form=target_form,
        verified_route_digest=route_plan.plan_digest,
        **kwargs,
    )


def _issuer_identity(*, symbol: str = "AAPL", cik: str = "0000999001"):
    return CompanyIdentity(
        symbol=symbol,
        cik=cik,
        company_name="Apple Inc.",
        tickers=[symbol],
        exchanges=["Nasdaq"],
        metadata=ProviderMetadata(
            provider="sec_edgar",
            source="SEC submissions company metadata",
            fetched_at=datetime(2026, 8, 16, tzinfo=timezone.utc),
        ),
    )


def _filing_fixture(
    *,
    form: str,
    accession: str,
    accepted_at: datetime,
    content: str,
    symbol: str = "AAPL",
    cik: str = "0000999001",
    report_date: date = date(2025, 12, 27),
):
    from stock_mates.retrieval import build_document_snapshot, build_static_registry
    from stock_mates.retrieval.document_index_v3 import (
        chunk_sec_structural_document_v3,
    )
    from stock_mates.retrieval.sec_primary_filing import (
        build_sec_primary_filing_metadata,
        canonical_sec_archive_url,
    )
    from stock_mates.retrieval.sec_structural_extraction import (
        extract_sec_structural_document,
    )

    primary_document = "a10k.htm" if form == "10-K" else "a10q.htm"
    filing = SecFiling(
        symbol=symbol,
        cik=cik,
        form_type=form,
        accession_number=accession,
        filing_date=accepted_at.date(),
        report_date=report_date,
        acceptance_datetime=accepted_at,
        primary_document=primary_document,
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
            f"sec-edgar:{filing.cik}:{accession}:{form.casefold()}:primary"
        ),
        source_version_id=accession,
        published_at=accepted_at,
        captured_at=datetime(2026, 8, 16, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=canonical_sec_archive_url(
            cik=filing.cik,
            accession=accession,
            primary_document=primary_document,
        ),
        content=content,
        source_policy=policy,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    document = extract_sec_structural_document(snapshot)
    from stock_mates.research.report_source_first_runtime import source_xbrl_figures, source_xbrl_ranges
    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=snapshot.source_policy,
    )
    return SimpleNamespace(
        snapshot=snapshot,
        metadata=metadata,
        document=document,
        chunks=chunks,
        xbrl_tagged_ranges=source_xbrl_ranges(form, snapshot, document),
        xbrl_figures=source_xbrl_figures(form, snapshot, document),
    )


def test_complete_coverage_inventory_binds_issuer_and_preserves_chunk_order() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    inventory = _build_verified_inventory(
        routing_input=routing_input,
        route_plan=route_plan,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
    )

    assert inventory.schema_version == "whole-filing-coverage-inventory.v2"
    assert inventory.coverage_policy_id == "whole-filing-complete-coverage.v1"
    assert inventory.question_digest == routing_input.question_digest
    assert inventory.route_plan_digest == route_plan.plan_digest
    assert inventory.issuer_identity.symbol == "AAPL"
    assert inventory.issuer_identity.cik == "0000999001"
    assert inventory.filing.form == "10-K"
    assert inventory.filing.accession == "0000999001-26-000003"
    assert inventory.components == chunks
    assert inventory.measurements.chunk_count == len(chunks)
    assert inventory.measurements.filing_payload_utf8_bytes == sum(
        len((chunk.body + chunk.context).encode("utf-8")) for chunk in chunks
    )
    assert (
        len(inventory.model_dump_json().encode("utf-8"))
        > inventory.measurements.filing_payload_utf8_bytes
    )
    assert len(inventory.inventory_digest) == 64


def test_route_like_object_cannot_create_new_coverage_inventory() -> None:
    from stock_mates.research import whole_filing_coverage

    assert not hasattr(
        whole_filing_coverage, "build_whole_filing_coverage_inventory"
    )


def test_v4_coverage_uses_verified_selector_and_route_provenance_without_router_v1_route():
    from test_structural_corpus_materialization import _application_v3_fixture

    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input = build_question_routing_input(
        ResearchQuestion(symbol="AAPL", question="Give the complete annual filing overview.")
    )
    route_digest = "a" * 64

    inventory = build_whole_filing_coverage_inventory_for_v4_route(
        routing_input=routing_input,
        verified_filing_form="10-K",
        verified_route_digest=route_digest,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
    )

    assert inventory.schema_version == "whole-filing-coverage-inventory.v2"
    assert inventory.router_policy_id == "qr-u3-unified-question-route-policy.v4"
    assert inventory.route_plan_digest == route_digest
    assert inventory.filing.form == "10-K"


def test_v4_coverage_binds_the_exact_verified_filing_selector():
    from types import SimpleNamespace
    from test_structural_corpus_materialization import _application_v3_fixture
    from stock_mates.research.whole_filing_coverage import verify_whole_filing_coverage_inventory
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    filing = inputs.filings[0]
    selector = SimpleNamespace(
        cik=filing.cik, form=filing.form, accession=filing.accession,
        snapshot_id=filing.snapshot_id, snapshot_digest=filing.snapshot_digest,
        acceptance_time=filing.acceptance_time, build_id=build.build_id,
        build_digest=build.build_digest,
    )
    inventory = build_whole_filing_coverage_inventory_for_v4_route(
        routing_input=build_question_routing_input(ResearchQuestion(symbol="AAPL", question="Annual filing overview")),
        verified_filing_selector=selector, verified_route_digest="b" * 64,
        issuer_identity=_issuer_identity(), build=build, build_chunks=chunks,
        snapshots=inputs.snapshots, filing_metadata=inputs.filings,
        structural_documents=(document,),
    )

    assert inventory.schema_version == "whole-filing-coverage-inventory.v4"
    assert inventory.router_policy_id == "qr-u3-unified-question-route-policy.v5"
    assert inventory.filing_selector_accession == filing.accession
    assert inventory.filing_selector_snapshot_id == filing.snapshot_id
    assert verify_whole_filing_coverage_inventory(inventory) == inventory

    with pytest.raises(Exception):
        verify_whole_filing_coverage_inventory(
            inventory.model_copy(update={"filing_selector_accession": "wrong"})
        )


def test_v4_candidate_can_build_only_inventory_v5_from_an_exact_v2_policy_spec():
    from types import SimpleNamespace
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageInventoryV5,
        WholeFilingCoverageLimitsV2,
        build_whole_filing_coverage_policy_spec_v2,
        build_whole_filing_coverage_upstream_bounds_v1,
        verify_whole_filing_coverage_inventory,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    filing = inputs.filings[0]
    selector = SimpleNamespace(
        cik=filing.cik,
        form=filing.form,
        accession=filing.accession,
        snapshot_id=filing.snapshot_id,
        snapshot_digest=filing.snapshot_digest,
        acceptance_time=filing.acceptance_time,
        build_id=build.build_id,
        build_digest=build.build_digest,
    )
    upstream = build_whole_filing_coverage_upstream_bounds_v1()
    policy_spec = build_whole_filing_coverage_policy_spec_v2(
        database_sha256="d" * 64,
        build_id=build.build_id,
        build_digest=build.build_digest,
        limits=WholeFilingCoverageLimitsV2(),
        calibration_result_digest="c" * 64,
        upstream_bounds=upstream,
    )

    inventory = build_whole_filing_coverage_inventory_for_v4_route(
        routing_input=build_question_routing_input(
            ResearchQuestion(symbol="AAPL", question="Annual filing overview")
        ),
        verified_filing_selector=selector,
        verified_route_digest="b" * 64,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
        coverage_policy_spec_v2=policy_spec,
        source_database_sha256="d" * 64,
    )

    assert isinstance(inventory, WholeFilingCoverageInventoryV5)
    assert inventory.schema_version == "whole-filing-coverage-inventory.v5"
    assert inventory.coverage_policy_id == "whole-filing-complete-coverage.v2"
    assert inventory.ceilings == policy_spec.limits
    assert verify_whole_filing_coverage_inventory(
        inventory, coverage_policy_spec_v2=policy_spec
    ) == inventory


def test_inventory_v5_rejects_wrong_build_database_and_arbitrary_ceilings():
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
        WholeFilingCoverageLimitsV2,
        build_whole_filing_coverage_policy_spec_v2,
        build_whole_filing_coverage_upstream_bounds_v1,
        verify_whole_filing_coverage_inventory,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.research.whole_filing_coverage import (
        VerifiedFilingSelectorV4,
    )

    inputs, document, build, chunks = _application_v3_fixture()
    filing = inputs.filings[0]
    selector = VerifiedFilingSelectorV4(
        cik=filing.cik,
        form=filing.form,
        accession=filing.accession,
        snapshot_id=filing.snapshot_id,
        snapshot_digest=filing.snapshot_digest,
        acceptance_time=filing.acceptance_time,
        build_id=build.build_id,
        build_digest=build.build_digest,
    )
    policy_spec = build_whole_filing_coverage_policy_spec_v2(
        database_sha256="d" * 64,
        build_id=build.build_id,
        build_digest=build.build_digest,
        limits=WholeFilingCoverageLimitsV2(),
        calibration_result_digest="c" * 64,
        upstream_bounds=build_whole_filing_coverage_upstream_bounds_v1(),
    )
    common = dict(
        routing_input=build_question_routing_input(
            ResearchQuestion(symbol="AAPL", question="Annual filing overview")
        ),
        verified_filing_selector=selector,
        verified_route_digest="b" * 64,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
        coverage_policy_spec_v2=policy_spec,
    )

    with pytest.raises(WholeFilingCoverageError) as wrong_database:
        build_whole_filing_coverage_inventory_for_v4_route(
            **common, source_database_sha256="e" * 64
        )
    assert wrong_database.value.code is WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED

    inventory = build_whole_filing_coverage_inventory_for_v4_route(
        **common, source_database_sha256="d" * 64
    )
    with pytest.raises(WholeFilingCoverageError) as arbitrary_limits:
        verify_whole_filing_coverage_inventory(
            inventory.model_copy(
                update={
                    "ceilings": policy_spec.limits.model_copy(
                        update={"source_utf8_bytes": policy_spec.limits.source_utf8_bytes * 2}
                    )
                }
            ),
            coverage_policy_spec_v2=policy_spec,
        )
    assert arbitrary_limits.value.code is WholeFilingCoverageCode.INVENTORY_INTEGRITY_FAILED


def test_inventory_v6_binds_verified_build_and_assembled_selector_to_frozen_calibration():
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V1,
        WholeFilingCoverageInventoryV6,
        VerifiedFilingSelectorV4,
        build_whole_filing_coverage_inventory_for_assembled_engine_v1,
        frozen_whole_filing_coverage_policy_spec_v2,
        verify_whole_filing_coverage_inventory,
    )

    inputs, document, build, chunks = _application_v3_fixture()
    filing = inputs.filings[0]
    selector = VerifiedFilingSelectorV4(
        cik=filing.cik,
        form=filing.form,
        accession=filing.accession,
        snapshot_id=filing.snapshot_id,
        snapshot_digest=filing.snapshot_digest,
        acceptance_time=filing.acceptance_time,
        build_id=build.build_id,
        build_digest=build.build_digest,
    )
    calibration = frozen_whole_filing_coverage_policy_spec_v2()
    inventory = build_whole_filing_coverage_inventory_for_assembled_engine_v1(
        routing_input=build_question_routing_input(
            ResearchQuestion(symbol="AAPL", question="Annual filing overview")
        ),
        verified_filing_selector=selector,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
    )

    assert isinstance(inventory, WholeFilingCoverageInventoryV6)
    assert inventory.selector_policy_id == ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V1
    assert re.fullmatch(r"[0-9a-f]{64}", inventory.selection_digest)
    assert inventory.calibration_result_digest == calibration.calibration_result_digest
    assert inventory.ceilings == calibration.limits
    assert inventory.build_id == build.build_id
    assert inventory.build_id != calibration.build_id
    assert verify_whole_filing_coverage_inventory(
        inventory, coverage_policy_spec_v2=calibration
    ) == inventory


def test_inventory_issuer_binding_is_deeply_immutable() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")
    inventory = _build_verified_inventory(
        routing_input=routing_input,
        route_plan=route_plan,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
    )

    with pytest.raises(ValidationError):
        inventory.issuer_identity.symbol = "MSFT"
    with pytest.raises(ValidationError):
        inventory.issuer_identity.tickers = ("MSFT",)


def test_cross_issuer_symbol_to_cik_binding_fails_closed() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(symbol="MSFT", cik="0000999002"),
            build=build,
            build_chunks=chunks,
            snapshots=inputs.snapshots,
            filing_metadata=inputs.filings,
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.ISSUER_IDENTITY_INVALID


def test_malformed_issuer_identity_fails_with_the_same_safe_identity_code() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")
    malformed = _issuer_identity().model_copy(update={"cik": "not-a-cik"})

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=malformed,
            build=build,
            build_chunks=chunks,
            snapshots=inputs.snapshots,
            filing_metadata=inputs.filings,
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.ISSUER_IDENTITY_INVALID


def test_shuffled_target_chunks_are_rejected_instead_of_repaired() -> None:
    import sqlite3

    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
        chunk_sec_structural_document_v3,
    )

    inputs, document, _build, _chunks = _application_v3_fixture()
    chunks = chunk_sec_structural_document_v3(
        document=document,
        source_policy=inputs.snapshots[0].source_policy,
        max_body_utf8_bytes=10,
        max_context_utf8_bytes=10,
    )
    assert len(chunks) > 1
    build = build_document_index_metadata_v3(
        chunks=chunks,
        sqlite_version=sqlite3.sqlite_version,
    )
    shuffled = (chunks[1], chunks[0], *chunks[2:])
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=shuffled,
            snapshots=inputs.snapshots,
            filing_metadata=inputs.filings,
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.FILING_INTEGRITY_FAILED


def test_selected_filing_chunks_cannot_masquerade_as_a_complete_build() -> None:
    import sqlite3

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
    )

    annual = _filing_fixture(
        form="10-K",
        accession="0000999001-26-000003",
        accepted_at=datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        content="<html><body><p>Annual filing.</p></body></html>",
    )
    quarterly = _filing_fixture(
        form="10-Q",
        accession="0000999001-26-000043",
        accepted_at=datetime(2026, 5, 1, 10, 30, tzinfo=timezone.utc),
        content="<html><body><p>Quarterly filing.</p></body></html>",
    )
    complete_chunks = (*annual.chunks, *quarterly.chunks)
    build = build_document_index_metadata_v3(
        chunks=complete_chunks,
        sqlite_version=sqlite3.sqlite_version,
    )
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=annual.chunks,
            snapshots=(annual.snapshot,),
            filing_metadata=(annual.metadata,),
            structural_documents=(annual.document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED


def test_build_source_collections_must_match_the_complete_source_scope() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=chunks,
            snapshots=(),
            filing_metadata=inputs.filings,
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED


def test_selected_filing_metadata_integrity_failure_is_sanitized() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")
    tampered = inputs.filings[0].model_copy(update={"metadata_digest": "0" * 64})

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=chunks,
            snapshots=inputs.snapshots,
            filing_metadata=(tampered,),
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.FILING_INTEGRITY_FAILED


def test_internal_analysis_policy_denial_fails_closed() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.retrieval.contracts import PolicyDecision

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")
    blocked_policy = inputs.snapshots[0].source_policy.model_copy(
        update={"internal_analysis": PolicyDecision.PROHIBITED}
    )
    blocked_snapshot = inputs.snapshots[0].model_copy(
        update={"source_policy": blocked_policy}
    )

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=chunks,
            snapshots=(blocked_snapshot,),
            filing_metadata=inputs.filings,
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.POLICY_BLOCKED


def test_source_bytes_over_the_frozen_ceiling_fail_without_sampling() -> None:
    import sqlite3

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
    )

    filing = _filing_fixture(
        form="10-K",
        accession="0000999001-26-000003",
        accepted_at=datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        content=(
            "<html><body><script>"
            + ("x" * 2_097_152)
            + "</script><p>Admissible filing text.</p></body></html>"
        ),
    )
    build = build_document_index_metadata_v3(
        chunks=filing.chunks,
        sqlite_version=sqlite3.sqlite_version,
    )
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=filing.chunks,
            snapshots=(filing.snapshot,),
            filing_metadata=(filing.metadata,),
            structural_documents=(filing.document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.COVERAGE_LIMIT_EXCEEDED


def test_oversized_newest_filing_does_not_fall_back_to_an_older_filing() -> None:
    import sqlite3

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
    )

    older = _filing_fixture(
        form="10-K",
        accession="0000999001-25-000003",
        accepted_at=datetime(2025, 2, 1, 10, 30, tzinfo=timezone.utc),
        content="<html><body><p>Older complete filing.</p></body></html>",
    )
    newest = _filing_fixture(
        form="10-K",
        accession="0000999001-26-000003",
        accepted_at=datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        content=(
            "<html><body><script>"
            + ("x" * 2_097_152)
            + "</script><p>Newest complete filing.</p></body></html>"
        ),
    )
    build_chunks = (*older.chunks, *newest.chunks)
    build = build_document_index_metadata_v3(
        chunks=build_chunks,
        sqlite_version=sqlite3.sqlite_version,
    )
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=build_chunks,
            snapshots=(older.snapshot, newest.snapshot),
            filing_metadata=(older.metadata, newest.metadata),
            structural_documents=(older.document, newest.document),
        )

    assert failure.value.code is WholeFilingCoverageCode.COVERAGE_LIMIT_EXCEEDED


def test_measurements_use_utf8_bytes_for_multibyte_filing_text() -> None:
    import sqlite3

    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
    )

    filing = _filing_fixture(
        form="10-K",
        accession="0000999001-26-000003",
        accepted_at=datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        content="<html><body><p>Résumé £</p></body></html>",
    )
    build = build_document_index_metadata_v3(
        chunks=filing.chunks,
        sqlite_version=sqlite3.sqlite_version,
    )
    routing_input, route_plan = _route("Summarize the latest 10-K.")

    inventory = _build_verified_inventory(
        routing_input=routing_input,
        route_plan=route_plan,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=filing.chunks,
        snapshots=(filing.snapshot,),
        filing_metadata=(filing.metadata,),
        structural_documents=(filing.document,),
    )

    assert inventory.measurements.admissible_utf8_bytes == len(
        "Résumé £".encode("utf-8")
    )
    assert inventory.measurements.admissible_utf8_bytes > len("Résumé £")


def test_inventory_verification_rejects_digest_tampering() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
        verify_whole_filing_coverage_inventory,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")
    inventory = _build_verified_inventory(
        routing_input=routing_input,
        route_plan=route_plan,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
    )

    assert verify_whole_filing_coverage_inventory(inventory) == inventory
    with pytest.raises(WholeFilingCoverageError) as failure:
        verify_whole_filing_coverage_inventory(
            inventory.model_copy(update={"inventory_digest": "0" * 64})
        )

    assert failure.value.code is WholeFilingCoverageCode.INVENTORY_INTEGRITY_FAILED


def test_inventory_verification_rejects_invalid_chunk_with_recomputed_digest() -> None:
    import hashlib
    import json

    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
        verify_whole_filing_coverage_inventory,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")
    inventory = _build_verified_inventory(
        routing_input=routing_input,
        route_plan=route_plan,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
    )
    original = inventory.components[0]
    tampered_body = original.body.swapcase()
    assert len(tampered_body.encode("utf-8")) == len(original.body.encode("utf-8"))
    tampered_component = original.model_copy(update={"body": tampered_body})
    tampered = inventory.model_copy(update={"components": (tampered_component,)})
    values = tampered.model_dump(mode="json", exclude={"inventory_digest"})
    payload = json.dumps(
        values,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    recomputed = hashlib.sha256(
        b"stock-mates:whole-filing-coverage-inventory:v1\0" + payload
    ).hexdigest()

    with pytest.raises(WholeFilingCoverageError) as failure:
        verify_whole_filing_coverage_inventory(
            tampered.model_copy(update={"inventory_digest": recomputed})
        )

    assert failure.value.code is WholeFilingCoverageCode.INVENTORY_INTEGRITY_FAILED


def test_invalid_verified_route_digest_fails_with_a_safe_request_code() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-K.")
    route_plan.plan_digest = "not-a-digest"

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=chunks,
            snapshots=inputs.snapshots,
            filing_metadata=inputs.filings,
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.REQUEST_INVALID


def test_missing_exact_form_fails_without_using_another_form() -> None:
    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    routing_input, route_plan = _route("Summarize the latest 10-Q.")

    with pytest.raises(WholeFilingCoverageError) as failure:
        _build_verified_inventory(
            routing_input=routing_input,
            route_plan=route_plan,
            issuer_identity=_issuer_identity(),
            build=build,
            build_chunks=chunks,
            snapshots=inputs.snapshots,
            filing_metadata=inputs.filings,
            structural_documents=(document,),
        )

    assert failure.value.code is WholeFilingCoverageCode.FILING_UNAVAILABLE


def test_candidate_order_does_not_change_newest_exact_form_selection() -> None:
    import sqlite3

    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route
    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3,
    )

    annual = _filing_fixture(
        form="10-K",
        accession="0000999001-26-000003",
        accepted_at=datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        content="<html><body><p>Annual filing.</p></body></html>",
    )
    older = _filing_fixture(
        form="10-Q",
        accession="0000999001-26-000043",
        accepted_at=datetime(2026, 5, 1, 10, 30, tzinfo=timezone.utc),
        content="<html><body><p>Older quarterly filing.</p></body></html>",
    )
    newest = _filing_fixture(
        form="10-Q",
        accession="0000999001-26-000063",
        accepted_at=datetime(2026, 8, 1, 10, 30, tzinfo=timezone.utc),
        content="<html><body><p>Newest quarterly filing.</p></body></html>",
    )
    build_chunks = (*annual.chunks, *older.chunks, *newest.chunks)
    build = build_document_index_metadata_v3(
        chunks=build_chunks,
        sqlite_version=sqlite3.sqlite_version,
    )
    routing_input, route_plan = _route("Summarize the latest 10-Q.")

    inventory = _build_verified_inventory(
        routing_input=routing_input,
        route_plan=route_plan,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=build_chunks,
        snapshots=(older.snapshot, annual.snapshot, newest.snapshot),
        filing_metadata=(older.metadata, annual.metadata, newest.metadata),
        structural_documents=(
            older.document,
            annual.document,
            newest.document,
        ),
    )

    assert inventory.filing.form == "10-Q"
    assert inventory.filing.accession == "0000999001-26-000063"
    assert inventory.components == newest.chunks


@pytest.mark.parametrize(
    "field_name",
    (
        "source_utf8_bytes",
        "normalized_utf8_bytes",
        "admissible_utf8_bytes",
        "filing_payload_utf8_bytes",
        "chunk_payload_utf8_bytes",
        "section_count",
        "block_count",
        "chunk_count",
    ),
)
def test_each_qr02a_ceiling_accepts_the_boundary_and_rejects_one_over(
    field_name: str,
) -> None:
    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageCode,
        WholeFilingCoverageError,
        WholeFilingCoverageLimitsV1,
        WholeFilingCoverageMeasurementsV1,
        enforce_whole_filing_coverage_limits,
    )

    ceilings = WholeFilingCoverageLimitsV1()
    at_boundary = WholeFilingCoverageMeasurementsV1(
        **ceilings.model_dump(mode="json")
    )
    assert enforce_whole_filing_coverage_limits(at_boundary) == at_boundary

    one_over = at_boundary.model_copy(
        update={field_name: getattr(at_boundary, field_name) + 1}
    )
    with pytest.raises(WholeFilingCoverageError) as failure:
        enforce_whole_filing_coverage_limits(one_over)
    assert failure.value.code is WholeFilingCoverageCode.COVERAGE_LIMIT_EXCEEDED


def test_upstream_bounds_bind_the_exact_provider_schema_envelope():
    from stock_mates.research.whole_filing_coverage import (
        build_whole_filing_coverage_upstream_bounds_v1,
        verify_whole_filing_coverage_upstream_bounds_v1,
    )

    bounds = build_whole_filing_coverage_upstream_bounds_v1()

    assert bounds.provider_schema_bounds_identity == (
        "whole-filing-summary-provider-schema-bounds.v1"
    )
    assert bounds.provider_schema_enum_value_ceiling == 1_000
    assert bounds.provider_schema_large_enum_value_threshold == 250
    assert bounds.provider_schema_large_enum_character_ceiling == 15_000
    assert bounds.provider_schema_total_character_ceiling == 120_000
    assert bounds.provider_schema_property_ceiling == 5_000
    assert bounds.provider_schema_object_depth_ceiling == 10
    assert bounds.provider_schema_compact_reference_ceiling == 997

    with pytest.raises(ValueError, match="whole_filing_coverage_upstream_bounds_invalid"):
        verify_whole_filing_coverage_upstream_bounds_v1(
            bounds.model_copy(update={"provider_schema_enum_value_ceiling": 1_001})
        )


def test_frozen_coverage_v2_policy_matches_the_aggregate_calibration():
    from stock_mates.research.whole_filing_coverage import (
        frozen_whole_filing_coverage_calibration_result_v2,
        frozen_whole_filing_coverage_policy_spec_v2,
    )

    result = frozen_whole_filing_coverage_calibration_result_v2()
    spec = frozen_whole_filing_coverage_policy_spec_v2()

    assert result.eligible_filing_count == 7
    assert result.pass_fail_reason_counts == {"passed": 7}
    assert result.execution_envelope_maxima.derived_call_cap == 8
    assert spec.limits == result.selected_limits
    assert spec.calibration_result_digest == result.result_digest
    assert spec.policy_spec_digest == (
        "9ea3b42f8307d28f8c7f3ca3bef9013f84f387169fc3697885ec569e25ad1ef7"
    )


def _assembled_inventory_fixture(builder, *, content=None, annual_recovery_version=None):
    from stock_mates.research.whole_filing_coverage import VerifiedFilingSelectorV4
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3

    source = _filing_fixture(
        form="10-K", accession="0000999001-26-000003",
        accepted_at=datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        content=content if content is not None else ("<h2>Item 1. Business</h2><p>Annual operations.</p>"
                 "<h2>Item 1A. Risk Factors</h2><p>Supply limitations.</p>"),
    )
    filing, document, chunks = source.metadata, source.document, source.chunks
    if annual_recovery_version is not None:
        from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
        from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
        document = extract_sec_structural_document(
            source.snapshot, annual_recovery_version=annual_recovery_version)
        chunks = chunk_sec_structural_document_v3(
            document=document, source_policy=source.snapshot.source_policy)
    build = build_document_index_metadata_v3(chunks=chunks, sqlite_version="fixture-v7")
    inventory = builder(
        routing_input=build_question_routing_input(
            ResearchQuestion(symbol="AAPL", question="Annual filing overview")),
        verified_filing_selector=VerifiedFilingSelectorV4(
            cik=filing.cik, form=filing.form, accession=filing.accession,
            snapshot_id=filing.snapshot_id, snapshot_digest=filing.snapshot_digest,
            acceptance_time=filing.acceptance_time, build_id=build.build_id,
            build_digest=build.build_digest,
        ),
        issuer_identity=_issuer_identity(), build=build, build_chunks=chunks,
        snapshots=(source.snapshot,), filing_metadata=(filing,),
        structural_documents=(document,),
    )
    return inventory, SimpleNamespace(
        snapshot=source.snapshot, metadata=filing, document=document,
        chunks=chunks, inventory=inventory,
    )


def test_prospective_coverage_calibration_preserves_the_historical_frozen_contract():
    from stock_mates.research.whole_filing_coverage import (
        frozen_whole_filing_coverage_calibration_result_v2,
        frozen_whole_filing_coverage_policy_spec_v2,
        prospective_whole_filing_coverage_calibration_result_v2,
        prospective_whole_filing_coverage_policy_spec_v2,
        verify_whole_filing_coverage_policy_spec_v2,
    )

    historical = frozen_whole_filing_coverage_calibration_result_v2()
    result = prospective_whole_filing_coverage_calibration_result_v2()
    policy = prospective_whole_filing_coverage_policy_spec_v2()
    assert historical.result_digest == (
        "c44507ae12dee4190a7e9b9fad534a0755d9f5b2ea025e1a68d4e42d818b9c7f")
    assert frozen_whole_filing_coverage_policy_spec_v2().policy_spec_digest == (
        "9ea3b42f8307d28f8c7f3ca3bef9013f84f387169fc3697885ec569e25ad1ef7")
    assert result.result_digest == (
        "499b2935936c4e6837000126da4e7c5c0d16dd40761647a0c993ba1bee3a216a")
    assert result.eligible_filing_count == 1
    assert result.observed_maxima.block_count == 18_712
    assert result.execution_envelope_maxima.derived_call_cap == 7
    assert result.selected_limits.model_dump(exclude={"block_count"}) == (
        historical.selected_limits.model_dump(exclude={"block_count"}))
    assert policy.limits.block_count == 32_768
    assert policy.calibration_result_digest == result.result_digest
    assert verify_whole_filing_coverage_policy_spec_v2(policy) == policy


@pytest.mark.parametrize("block_count,passes", [(32_768, True), (32_769, False)])
def test_prospective_block_limit_boundary_keeps_historical_16384_ceiling(block_count, passes):
    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageError, WholeFilingCoverageMeasurementsV1,
        enforce_whole_filing_coverage_limits,
        frozen_whole_filing_coverage_policy_spec_v2,
        prospective_whole_filing_coverage_policy_spec_v2,
    )

    values = {name: 1 for name in WholeFilingCoverageMeasurementsV1.model_fields}
    measurements = WholeFilingCoverageMeasurementsV1(**{**values, "block_count": block_count})
    prospective = prospective_whole_filing_coverage_policy_spec_v2()
    if passes:
        assert enforce_whole_filing_coverage_limits(
            measurements, limits=prospective.limits) == measurements
    else:
        with pytest.raises(WholeFilingCoverageError, match="coverage_limit_exceeded"):
            enforce_whole_filing_coverage_limits(measurements, limits=prospective.limits)
    historical = frozen_whole_filing_coverage_policy_spec_v2()
    at_old_boundary = measurements.model_copy(update={"block_count": 16_384})
    assert enforce_whole_filing_coverage_limits(
        at_old_boundary, limits=historical.limits) == at_old_boundary
    with pytest.raises(WholeFilingCoverageError, match="coverage_limit_exceeded"):
        enforce_whole_filing_coverage_limits(
            at_old_boundary.model_copy(update={"block_count": 16_385}),
            limits=historical.limits,
        )


def test_inventory_v6_and_v7_reject_crossed_policy_arbitrary_caps_and_calibration():
    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageError,
        build_whole_filing_coverage_inventory_for_assembled_engine_v1,
        build_whole_filing_coverage_policy_spec_v2,
        build_whole_filing_coverage_upstream_bounds_v1,
        frozen_whole_filing_coverage_policy_spec_v2,
        prospective_whole_filing_coverage_policy_spec_v2,
        verify_whole_filing_coverage_inventory,
    )
    from tests.coverage_builders import (
        build_whole_filing_coverage_inventory_for_assembled_engine_v2,
    )

    old, _ = _assembled_inventory_fixture(build_whole_filing_coverage_inventory_for_assembled_engine_v1)
    new, _ = _assembled_inventory_fixture(build_whole_filing_coverage_inventory_for_assembled_engine_v2)
    historical = frozen_whole_filing_coverage_policy_spec_v2()
    prospective = prospective_whole_filing_coverage_policy_spec_v2()
    for inventory, policy in ((old, prospective), (new, historical)):
        with pytest.raises(WholeFilingCoverageError, match="inventory_integrity_failed"):
            verify_whole_filing_coverage_inventory(inventory, coverage_policy_spec_v2=policy)
    arbitrary = build_whole_filing_coverage_policy_spec_v2(
        database_sha256=prospective.database_sha256,
        build_id=prospective.build_id, build_digest=prospective.build_digest,
        limits=prospective.limits.model_copy(update={"block_count": 65_536}),
        calibration_result_digest=prospective.calibration_result_digest,
        upstream_bounds=build_whole_filing_coverage_upstream_bounds_v1(),
    )
    for bad, policy in (
        (new, arbitrary),
        (new.model_copy(update={"calibration_result_digest": historical.calibration_result_digest}), prospective),
        (new.model_copy(update={"selection_digest": old.selection_digest}), prospective),
        (new.model_copy(update={"inventory_digest": old.inventory_digest}), prospective),
        (new.model_copy(update={"schema_version": "whole-filing-coverage-inventory.v8"}), prospective),
    ):
        with pytest.raises(WholeFilingCoverageError, match="inventory_integrity_failed"):
            verify_whole_filing_coverage_inventory(bad, coverage_policy_spec_v2=policy)
