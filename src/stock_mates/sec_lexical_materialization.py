from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.retrieval.document_index_v3 import (
    DocumentChunkV3,
    DocumentIndexBuildV3,
    build_document_index_metadata_v3,
    chunk_sec_structural_document_v3,
    verify_document_chunks_v3,
)
from stock_mates.retrieval.sec_filing_extraction import load_verified_document_sections
from stock_mates.retrieval.sec_filing_retrieval_v3 import (
    build_v3_typed_route_bindings,
)
from stock_mates.retrieval.sec_structural_extraction import (
    ANNUAL_LAYOUT_EXTRACTOR_VERSION,
    LINKED_ANNUAL_EXTRACTOR_VERSION,
    MDA_HEADINGS_EXTRACTOR_VERSION,
    STRUCTURAL_EXTRACTOR_VERSION,
    SecStructuralDocumentV1,
    extract_sec_structural_document,
)
from stock_mates.storage.application_document_index_v3 import (
    ApplicationDocumentIndexV3Repository,
)
from stock_mates.storage.document_index import func_sqlite_version
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository


class TypedRouteMappingError(ValueError):
    """One document's typed sections cannot be mapped to unique structural blocks."""

    def __init__(self, snapshot_id: str) -> None:
        super().__init__("V3 typed route structural mapping is not unique")
        self.snapshot_id = snapshot_id


def _document_route_bindings(**kwargs):
    try:
        return build_v3_typed_route_bindings(**kwargs)
    except ValueError as error:
        if str(error) == "V3 typed route structural mapping is not unique":
            raise TypedRouteMappingError(kwargs["document"].snapshot_id) from error
        raise


def materialize_sec_lexical_evidence(
    session: Session,
    *,
    forms: frozenset[str],
    extractor_versions_by_snapshot: Mapping[str, str] | None = None,
    precomputed: Mapping[
        str, tuple[SecStructuralDocumentV1, tuple[DocumentChunkV3, ...]]
    ] | None = None,
    mda_headings: bool = False,
) -> DocumentIndexBuildV3:
    """Atomically materialize persisted SEC filings into the application V3 index.

    ``precomputed`` supplies verified structural documents and chunks for
    snapshots whose processing is reused; they must match the stored snapshot.
    ``mda_headings`` (#1552) extracts unpinned 10-Qs under 10q-mda.v6.
    """

    connection = session.connection()
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")
    with session.begin_nested():
        return _materialize_sec_lexical_evidence(
            session, forms=forms, extractor_versions_by_snapshot=extractor_versions_by_snapshot,
            precomputed=precomputed or {}, mda_headings=mda_headings)


def _materialize_sec_lexical_evidence(
    session: Session,
    *,
    forms: frozenset[str],
    extractor_versions_by_snapshot: Mapping[str, str] | None,
    precomputed: Mapping[
        str, tuple[SecStructuralDocumentV1, tuple[DocumentChunkV3, ...]]
    ],
    mda_headings: bool = False,
) -> DocumentIndexBuildV3:

    extraction_repository = SecFilingExtractionRepository(session)
    manifest_ids = extraction_repository.list_manifest_ids_for_forms(forms)
    if not manifest_ids:
        raise ValueError("SEC lexical materialization requires eligible filings")

    structural_documents = []
    v3_chunks = []
    typed_sections_by_snapshot = {}
    for manifest_id in manifest_ids:
        manifest, _generic_sections = extraction_repository.load(manifest_id)
        snapshot = DocumentSnapshotRepository(session).load(manifest.snapshot_id)
        metadata = SecPrimaryFilingMetadataV2Repository(session).load(
            manifest.snapshot_id
        )
        verified_sections = load_verified_document_sections(
            snapshot, metadata, manifest
        )
        typed_sections_by_snapshot[snapshot.snapshot_id] = (
            manifest.typed_outcomes,
            verified_sections,
        )
        version = None
        if extractor_versions_by_snapshot is not None:
            version = extractor_versions_by_snapshot.get(snapshot.snapshot_id)
            if version not in {STRUCTURAL_EXTRACTOR_VERSION, ANNUAL_LAYOUT_EXTRACTOR_VERSION, LINKED_ANNUAL_EXTRACTOR_VERSION,
                               MDA_HEADINGS_EXTRACTOR_VERSION}:
                raise ValueError("SEC lexical materialization extractor version unavailable")
        reused = precomputed.get(snapshot.snapshot_id)
        if reused is not None:
            document, chunks = reused
            if (document.snapshot_id != snapshot.snapshot_id
                    or document.snapshot_digest != snapshot.snapshot_digest):
                raise ValueError("SEC lexical materialization reused document mismatch")
            verify_document_chunks_v3(document=document, chunks=chunks)
        else:
            document = extract_sec_structural_document(
                snapshot,
                annual_recovery_version=("v3" if version == LINKED_ANNUAL_EXTRACTOR_VERSION and metadata.form == "10-K" else None),
                recover_annual_item_headings=(metadata.form == "10-K" and (
                    version == ANNUAL_LAYOUT_EXTRACTOR_VERSION)),
                # v4 (#1552): behind the switch, new 10-Q builds read MD&A headings; a pin replays as stored.
                mda_headings=(metadata.form == "10-Q" and (
                    version == MDA_HEADINGS_EXTRACTOR_VERSION or (version is None and mda_headings))),
            )
            chunks = chunk_sec_structural_document_v3(
                document=document,
                source_policy=snapshot.source_policy,
            )
        if version is not None and document.extractor_version != version:
            raise ValueError("SEC lexical materialization extractor version mismatch")
        structural_documents.append(document)
        v3_chunks.extend(chunks)

    if set(precomputed) - {d.snapshot_id for d in structural_documents}:
        raise ValueError("SEC lexical materialization reused document inventory mismatch")
    if (extractor_versions_by_snapshot is not None
            and set(extractor_versions_by_snapshot) != {d.snapshot_id for d in structural_documents}):
        raise ValueError("SEC lexical materialization extractor version inventory mismatch")
    sqlite_version = session.scalar(select(func_sqlite_version()))
    if not isinstance(sqlite_version, str) or not sqlite_version:
        raise ValueError("SQLite version unavailable")
    ordered_v3_chunks = tuple(
        sorted(v3_chunks, key=lambda item: (item.snapshot_id, item.chunk_ordinal))
    )
    v3_build = build_document_index_metadata_v3(
        chunks=ordered_v3_chunks,
        sqlite_version=sqlite_version,
    )
    connection = session.connection().connection.driver_connection
    route_bindings = tuple(
        binding
        for document in structural_documents
        for binding in _document_route_bindings(
            build_id=v3_build.build_id,
            document=document,
            chunks=tuple(
                item
                for item in ordered_v3_chunks
                if item.snapshot_id == document.snapshot_id
            ),
            typed_outcomes=typed_sections_by_snapshot[document.snapshot_id][0],
            typed_sections=typed_sections_by_snapshot[document.snapshot_id][1],
        )
    )
    ApplicationDocumentIndexV3Repository(connection).publish(
        build=v3_build,
        structural_documents=tuple(
            sorted(structural_documents, key=lambda item: item.snapshot_id)
        ),
        chunks=ordered_v3_chunks,
        route_bindings=route_bindings,
    )
    return v3_build
