from __future__ import annotations

from datetime import date, datetime, timezone

from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_filing_extraction import extract_sec_filing
from stock_mates.retrieval.sec_primary_filing import build_sec_primary_filing_metadata
from stock_mates.storage.db import (
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import SecFilingMetadataRow
from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository


def _policy():
    return next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )


def _seed_filing(tmp_path):
    filing = SecFiling(
        symbol="AAPL",
        cik="0000999001",
        form_type="10-K",
        accession_number="0000999001-26-000001",
        filing_date=date(2026, 1, 1),
        report_date=date(2025, 12, 31),
        acceptance_datetime=datetime(2026, 1, 1, tzinfo=timezone.utc),
        primary_document="a10k.htm",
        metadata=ProviderMetadata(provider="sec_edgar", source="fixture"),
    )
    snapshot = build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id=filing.cik,
        document_id=(
            f"sec-edgar:{filing.cik}:{filing.accession_number}:10-k:primary"
        ),
        source_version_id=filing.accession_number,
        published_at=filing.acceptance_datetime,
        captured_at=datetime(2026, 7, 25, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=(
            "https://www.sec.gov/Archives/edgar/data/999001/"
            "000099900126000001/a10k.htm"
        ),
        content=(
            "<p>Preface.</p><h1>Item 1A Risk Factors</h1>"
            "<p>Supply chain disruption is a material risk factor.</p>"
            "<h1>Item 1B Unresolved Staff Comments</h1>"
            "<p>The company designs and sells consumer electronics.</p>"
        ),
        source_policy=_policy(),
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, generic_sections = extract_sec_filing(snapshot, metadata)
    engine = create_engine_for_path(tmp_path / "research.db")
    init_database(engine)
    session = create_session_factory(engine)()
    DocumentSnapshotRepository(session).save(snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save(metadata)
    SecFilingExtractionRepository(session).save(manifest, generic_sections)
    session.add(
        SecFilingMetadataRow(
            snapshot_id=snapshot.snapshot_id,
            schema_version="sec-filing-metadata.v1",
            metadata_id="fixture-metadata",
            snapshot_digest=snapshot.snapshot_digest,
            cik=filing.cik,
            accession=filing.accession_number,
            form=filing.form_type,
            filing_date="2026-01-01",
            report_date="2025-12-31",
            acceptance_time="2026-01-01T00:00:00.000000Z",
            primary_document=filing.primary_document,
            symbol_alias="AAPL",
            metadata_digest="a" * 64,
        )
    )
    session.commit()
    return engine, session, snapshot
