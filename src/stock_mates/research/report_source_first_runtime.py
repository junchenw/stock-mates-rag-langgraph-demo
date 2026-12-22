"""Verified source loading and the receipt-reader errors shared by report readers."""
from __future__ import annotations

from types import SimpleNamespace


class ScopedReceiptFileWarning(UserWarning):
    """A receipt file was rejected without exposing its path or contents."""


class ScopedReceiptIntegrityError(ValueError):
    """A rejected receipt identifies the requested conversation."""


def load_scoped_sources(runner, session, symbol, *, retain_amendment_parents=False,
                        require_whole_filing_inventory=True):
    from sqlalchemy import select
    from stock_mates.research.contracts import ResearchQuestion, build_question_routing_input
    from stock_mates.research.whole_filing_coverage import (
        VerifiedFilingSelectorV4,
        build_whole_filing_coverage_inventory_for_assembled_engine_v1,
    )
    from stock_mates.retrieval.sec_structural_extraction import verify_sec_structural_document
    from stock_mates.retrieval.document_index_v3 import (
        build_document_index_metadata_v3, verify_document_chunks_v3,
    )
    from stock_mates.retrieval.sec_primary_filing import verify_sec_primary_filing_snapshot_binding
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.models import SecPrimaryFilingMetadataV2Row
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository

    identity = runner.issuer_identities.get(symbol)
    if identity is None or identity.symbol != symbol:
        raise ValueError("scoped_issuer_identity_unavailable")
    index = ApplicationDocumentIndexV3Repository(
        session.connection().connection.driver_connection)
    build, chunks, _ = index.load(runner.build_id)
    documents = index.load_structural_documents(runner.build_id)
    by_document = {document.snapshot_id: document for document in documents}
    if {chunk.snapshot_id for chunk in chunks} != set(by_document):
        raise ValueError("scoped_source_build_invalid")
    stored_rows = session.scalars(select(SecPrimaryFilingMetadataV2Row).where(
        SecPrimaryFilingMetadataV2Row.cik == identity.cik,
        SecPrimaryFilingMetadataV2Row.acceptance_time <= runner.cutoff,
        SecPrimaryFilingMetadataV2Row.form.in_((
            "10-K", "10-K/A", "10-Q", "10-Q/A",  # 10-K/10-Q only (#1145)
        )),
    ).order_by(SecPrimaryFilingMetadataV2Row.acceptance_time,
               SecPrimaryFilingMetadataV2Row.accession)).all()
    annual_rows = tuple(row for row in stored_rows if row.form == "10-K")
    if not annual_rows:
        raise ValueError("scoped_source_unavailable")
    anchor = max(annual_rows, key=lambda row: (
        row.acceptance_time, row.accession))
    window_rows = tuple(row for row in stored_rows
                        if row.acceptance_time >= anchor.acceptance_time)
    parents = set()
    if retain_amendment_parents:
        # Planner-led provenance only. Pool selection still owns the annual
        # window; historical source-first callers keep their original scope.
        for amendment in window_rows:
            if amendment.form not in {"10-K/A", "10-Q/A"}:
                continue
            matches = tuple(row for row in stored_rows
                            if row.form == amendment.form.removesuffix("/A")
                            and row.report_date == amendment.report_date
                            and row.acceptance_time < amendment.acceptance_time)
            if matches:
                parents.add(max(matches, key=lambda row: (
                    row.acceptance_time, row.accession)).snapshot_id)
    stored_rows = tuple(row for row in stored_rows
                        if row in window_rows or row.snapshot_id in parents)
    metadata_repository = SecPrimaryFilingMetadataV2Repository(session)
    snapshot_repository = DocumentSnapshotRepository(session)
    metadata = tuple(metadata_repository.load(row.snapshot_id) for row in stored_rows)
    snapshots = tuple(snapshot_repository.load(row.snapshot_id) for row in stored_rows)
    snapshot_ids = {item.snapshot_id for item in metadata}
    if not snapshot_ids <= set(by_document):
        raise ValueError("scoped_source_build_incomplete")
    selected_chunks = tuple(chunk for chunk in chunks if chunk.snapshot_id in snapshot_ids)
    routing = build_question_routing_input(ResearchQuestion(
        symbol=symbol, question="Scoped company filing report"))
    sources = []
    for item, snapshot in zip(metadata, snapshots, strict=True):
        document = by_document[item.snapshot_id]
        source_chunks = tuple(chunk for chunk in selected_chunks
                              if chunk.snapshot_id == item.snapshot_id)
        verify_sec_primary_filing_snapshot_binding(item, snapshot)
        verify_sec_structural_document(snapshot, document)
        verify_document_chunks_v3(document=document, chunks=source_chunks)
        inventory = None
        if require_whole_filing_inventory and item.form in {"10-K", "10-Q"}:
            filing_build = build_document_index_metadata_v3(
                chunks=source_chunks,
                sqlite_version=session.connection().exec_driver_sql(
                    "SELECT sqlite_version()").scalar_one(),
            )
            selector = VerifiedFilingSelectorV4(
                cik=item.cik, form=item.form, accession=item.accession,
                snapshot_id=item.snapshot_id, snapshot_digest=item.snapshot_digest,
                acceptance_time=item.acceptance_time,
                build_id=filing_build.build_id,
                build_digest=filing_build.build_digest,
            )
            inventory = build_whole_filing_coverage_inventory_for_assembled_engine_v1(
                routing_input=routing, verified_filing_selector=selector,
                issuer_identity=identity, build=filing_build,
                build_chunks=source_chunks, snapshots=(snapshot,),
                filing_metadata=(item,), structural_documents=(document,),
            )
        sources.append(SimpleNamespace(snapshot=snapshot, metadata=item,
                                       document=document, chunks=source_chunks,
                                       inventory=inventory,
                                       xbrl_tagged_ranges=source_xbrl_ranges(item.form, snapshot, document),
                                       xbrl_figures=source_xbrl_figures(item.form, snapshot, document)))
    return tuple(sources), identity.cik


_RANGES: dict = {}


def source_xbrl_ranges(form, snapshot, document):
    """report-notes-scope.v15 (#1543), v16 (#1545): a 10-Q's or 10-K's inline-XBRL tagged ranges from its verified
    snapshot, else None. Cached by snapshot and document digest, so question retrieval never reparses a filing per
    question."""
    from stock_mates.retrieval.sec_structural_extraction import xbrl_tagged_ranges
    base = form.removesuffix("/A")
    if base not in {"10-Q", "10-K"}:
        return None
    key = (snapshot.snapshot_digest, document.document_digest)
    if key not in _RANGES:
        if len(_RANGES) >= 256:
            _RANGES.clear()
        _RANGES[key] = xbrl_tagged_ranges(snapshot.content, document, annual=base == "10-K")
    return _RANGES[key]


_FIGURES: dict = {}


def source_xbrl_figures(form, snapshot, document):
    """#1571: a 10-Q's or 10-K's visible inline-XBRL figures from its verified snapshot
    (`sec_structural_extraction.xbrl_figures`), else None. Cached like the tagged ranges."""
    from stock_mates.retrieval.sec_structural_extraction import xbrl_figures
    if form.removesuffix("/A") not in {"10-Q", "10-K"}:
        return None
    key = (snapshot.snapshot_digest, document.document_digest)
    if key not in _FIGURES:
        if len(_FIGURES) >= 256:
            _FIGURES.clear()
        _FIGURES[key] = xbrl_figures(form, snapshot, document)
    return _FIGURES[key]
