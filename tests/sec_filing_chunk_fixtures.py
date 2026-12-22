from __future__ import annotations

from datetime import date, datetime, timezone

from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_8k_events import build_sec_8k_declaration
from stock_mates.retrieval.sec_filing_extraction import extract_sec_filing
from stock_mates.retrieval.sec_primary_filing import build_sec_primary_filing_metadata
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository


def _policy():
    return next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )


def _persist_filing_chunks(
    session,
    *,
    form_type: str,
    accession: str,
    document_name: str,
    content: str,
    filing_date: date,
    declared_items: str | None = None,
    symbol: str = "AAPL",
    cik: str = "0000999001",
):
    """Persist the filing inputs used by V3 materialization tests.

    The fourth return item remains an empty tuple for existing test call sites;
    live V2 chunks are intentionally no longer created.
    """

    filing = SecFiling(
        symbol=symbol,
        cik=cik,
        form_type=form_type,
        accession_number=accession,
        filing_date=filing_date,
        report_date=filing_date,
        acceptance_datetime=datetime(
            filing_date.year,
            filing_date.month,
            filing_date.day,
            tzinfo=timezone.utc,
        ),
        primary_document=document_name,
        metadata=ProviderMetadata(provider="sec_edgar", source="fixture"),
    )
    form_slug = form_type.lower()
    snapshot = build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id=filing.cik,
        document_id=(
            f"sec-edgar:{filing.cik}:{filing.accession_number}:"
            f"{form_slug}:primary"
        ),
        source_version_id=filing.accession_number,
        published_at=filing.acceptance_datetime,
        captured_at=datetime(2026, 7, 24, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=(
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{accession.replace('-', '')}/{document_name}"
        ),
        content=content,
        source_policy=_policy(),
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    declaration = (
        build_sec_8k_declaration(filing, items=declared_items)
        if declared_items is not None
        else None
    )
    manifest, generic_sections = extract_sec_filing(
        snapshot,
        metadata,
        declaration=declaration,
    )
    DocumentSnapshotRepository(session).save(snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save(metadata)
    SecFilingExtractionRepository(session).save(manifest, generic_sections)
    return filing, snapshot, metadata, ()
