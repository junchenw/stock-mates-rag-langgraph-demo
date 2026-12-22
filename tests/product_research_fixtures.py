from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone

from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
from stock_mates.storage.application_document_index_v3 import (
    ApplicationDocumentIndexV3Repository,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository
from tests.test_whole_filing_coverage import _filing_fixture, _issuer_identity


def seed_filing_source(session, *, symbol="AAPL", cik="0000999001", filing_content=None,
                       report_date=date(2025, 12, 27)):
    filing = _filing_fixture(
        form="10-Q",
        accession=f"{cik}-26-000063",
        symbol=symbol, cik=cik,
        accepted_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        report_date=report_date,
        content=filing_content if filing_content is not None else (
            "<html><body><h1>Item 1. Financial Statements</h1>"
            "<p>Quarterly filing content.</p></body></html>"
        ),
    )
    build = build_document_index_metadata_v3(
        chunks=filing.chunks,
        sqlite_version=sqlite3.sqlite_version,
    )
    DocumentSnapshotRepository(session).save(filing.snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save(filing.metadata)
    connection = session.connection().connection.driver_connection
    ApplicationDocumentIndexV3Repository(connection).publish(
        build=build,
        structural_documents=(filing.document,),
        chunks=filing.chunks,
        route_bindings=(),
    )
    CompanyIdentityRepository(session).save(_issuer_identity(symbol=symbol, cik=cik))
    session.commit()
    return build
