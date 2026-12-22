"""Fresh public synthetic filings and source-bound facts for the #699 baseline."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from stock_mates.data.schemas import (
    CompanyIdentity, FundamentalMetric, ProviderMetadata,
    QuarterlyFundamentalMetric, SecFiling,
)
from stock_mates.financials import resolve_sec_fundamental_policy
from stock_mates.research.canonical import canonical_json_digest_v1
from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
from stock_mates.retrieval.sec_filing_extraction import extract_sec_filing
from stock_mates.retrieval.sec_primary_filing import (
    build_sec_primary_filing_metadata, canonical_sec_archive_url,
)
from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document
from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.fundamental_history import AnnualFundamentalRepository
from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository


# Moved verbatim from the retired #677 fixtures (#1185), without their analysis_report seeders.
def _issuer_identity():
    return CompanyIdentity(
        symbol="AAPL", cik="0000999001", company_name="Apple Inc.",
        tickers=["AAPL"], exchanges=["Nasdaq"],
        metadata=ProviderMetadata(provider="sec_edgar", source="SEC submissions company metadata",
                                  fetched_at=datetime(2026, 8, 16, tzinfo=timezone.utc)),
    )


def _filing_fixture(*, form, accession, report_date, accepted_at, content):
    primary_document = "a10k.htm" if form == "10-K" else "a10q.htm"
    filing = SecFiling(
        symbol="AAPL", cik="0000999001", form_type=form,
        accession_number=accession, filing_date=accepted_at.date(),
        report_date=report_date, acceptance_datetime=accepted_at,
        primary_document=primary_document,
        metadata=ProviderMetadata(provider="sec_edgar", source="fixture"),
    )
    policy = next(item for item in build_static_registry().source_policies
                  if item.policy_id == "sec-edgar.public-data")
    snapshot = build_document_snapshot(
        source_id="sec-edgar", subject_type="cik", subject_id=filing.cik,
        document_id=f"sec-edgar:{filing.cik}:{accession}:{form.casefold()}:primary",
        source_version_id=accession, published_at=accepted_at,
        captured_at=datetime(2026, 8, 16, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=canonical_sec_archive_url(
            cik=filing.cik, accession=accession, primary_document=primary_document,
        ),
        content=content, source_policy=policy,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    document = extract_sec_structural_document(snapshot)
    from stock_mates.research.report_source_first_runtime import source_xbrl_figures, source_xbrl_ranges
    chunks = chunk_sec_structural_document_v3(document=document,
                                               source_policy=snapshot.source_policy)
    return SimpleNamespace(snapshot=snapshot, metadata=metadata,
                           document=document, chunks=chunks,
                           xbrl_tagged_ranges=source_xbrl_ranges(form, snapshot, document),
                           xbrl_figures=source_xbrl_figures(form, snapshot, document))


def quarterly_metric(period, start, end, value, *, fiscal_year=2026):
    return QuarterlyFundamentalMetric(
        symbol="AAPL", cik="0000999001", metric="revenues", taxonomy="us-gaap",
        tag="Revenues", label="Revenue", value=Decimal(value), unit="USD",
        fiscal_year=fiscal_year, fiscal_period=period, form_type="10-Q",
        filed_date=end, start_date=start, end_date=end,
        accession_number=f"0000999001-{str(fiscal_year)[-2:]}-{period}",
        observation_kind="direct_quarter", inclusive_duration_days=(end - start).days + 1,
        metadata=ProviderMetadata(
            provider="sec_edgar", source="SEC companyfacts",
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000999001.json",
            fetched_at=datetime(2026, 8, 2),
        ),
    )


def annual_metric(*, fetched_at, value="100", tag="Revenues", fiscal_year=2025,
                  start_date=date(2024, 10, 1), end_date=date(2025, 9, 30),
                  filed_date=date(2025, 11, 1), form_type="10-K",
                  accession_number="0000999001-25-000001", metric="revenues", unit="USD"):
    return FundamentalMetric(
        symbol="AAPL", cik="0000999001", metric=metric, taxonomy="us-gaap",
        tag=tag, label="Revenue", value=Decimal(value), unit=unit,
        fiscal_year=fiscal_year, fiscal_period="FY", form_type=form_type,
        filed_date=filed_date, start_date=start_date, end_date=end_date,
        accession_number=accession_number, frame=f"CY{fiscal_year}",
        metadata=ProviderMetadata(
            provider="sec_edgar", source="SEC companyfacts",
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000999001.json",
            fetched_at=fetched_at,
        ),
    )


FILINGS = (
    (
        "q2-2026", "10-Q", "0000999001-26-000063",
        date(2026, 3, 31), datetime(2026, 5, 1, tzinfo=timezone.utc),
        "<html><body><h1>Item 1. Financial Statements</h1>"
        "<p>FY2026 Q2 revenue was 120 USD and net income was 30 USD. "
        "The statement also records inventory purchases and a seasonal increase "
        "in receivables. Management reported that product shipments occurred "
        "through several distribution channels during the quarter.</p>"
        "<p>Operating expenses reflected employee costs, facility maintenance "
        "and transport services. The statement does not assign every cost "
        "change to a single cause.</p>"
        "<h1>Item 2. Management Discussion</h1>"
        "<p>A fuel surcharge increased freight costs during FY2026 Q2. "
        "Management revised shipping schedules after supplier delays. "
        "The quarterly licence arrangement charged a recurring equipment access fee.</p>"
        "<p>Higher transport charges were most visible on longer shipping routes. "
        "The revised schedule shifted some deliveries between weeks while "
        "maintaining the same customer contracts. Equipment access remained "
        "available under a recurring arrangement rather than an asset purchase.</p>"
        "<h1>Item 3. Risk Factors</h1>"
        "<p>Supplier delays could disrupt production and increase delivery times. "
        "Management did not measure or disclose whether expanded supplier reviews "
        "affected delivery delays.</p>"
        "<p>Alternative suppliers may require qualification before they can "
        "supply comparable components. That process could leave production "
        "exposed to short interruptions. Management described the review "
        "programme but did not quantify its effect on delivery timing.</p></body></html>",
    ),
    (
        "q1-2026", "10-Q", "0000999001-26-000004",
        date(2025, 12, 31), datetime(2026, 2, 1, tzinfo=timezone.utc),
        "<html><body><h1>Item 1. Financial Statements</h1>"
        "<p>FY2026 Q1 revenue was 100 USD. Freight expense reflected earlier transport contracts.</p>"
        "<h1>Item 2. Management Discussion</h1>"
        "<p>Delivery schedules remained exposed to supplier concentration.</p></body></html>",
    ),
    (
        "q2-2025", "10-Q", "0000999001-25-000063",
        date(2025, 3, 31), datetime(2025, 5, 1, tzinfo=timezone.utc),
        "<html><body><h1>Item 1. Financial Statements</h1>"
        "<p>FY2025 Q2 net income was 20 USD. Revenue was lower than the later FY2026 Q2 amount.</p>"
        "<h1>Item 2. Management Discussion</h1>"
        "<p>Costs included freight and equipment maintenance.</p></body></html>",
    ),
    (
        "k-2025", "10-K", "0000999001-25-000101",
        date(2025, 9, 30), datetime(2025, 11, 1, tzinfo=timezone.utc),
        "<html><body><h1>Item 1. Business</h1>"
        "<p>FY2025 operations included device assembly, software services, and a "
        "future equipment access arrangement with an expected cash payment. "
        "A separate expense was recognised during FY2025.</p>"
        "<p>Devices were distributed through direct and partner channels. "
        "Software services supported customers after delivery, while equipment "
        "access allowed selected facilities to adjust production capacity. "
        "These activities had different cash timing and accounting treatment.</p>"
        "<h1>Item 1A. Risk Factors</h1>"
        "<p>Supplier concentration and delivery delays increased exposure to "
        "component shortages. One supplier experienced a temporary production halt.</p>"
        "<p>Replacing that supplier could require testing and qualification "
        "before its parts enter assembly. Inventory buffers reduce some "
        "short interruptions but do not remove concentration exposure.</p>"
        "<h1>Item 7. Management Discussion</h1>"
        "<p>FY2025 revenue was 480 USD. Equipment demand increased while transport "
        "costs remained material. Cash and available credit supported liquidity.</p>"
        "<p>Revenue growth came from a mix of device shipments and service "
        "activity. Management monitored working capital as inventory moved "
        "through distribution channels. Available credit provided flexibility "
        "for ordinary operating needs and planned facility investments.</p>"
        "<h1>Item 8. Financial Statements</h1>"
        "<p>Annual revenue was 480 USD. Cash reserves and operating inflows "
        "supported the following year's planned investments.</p>"
        "<p>The statement includes current assets, accrued operating expenses, "
        "and obligations under service contracts. These categories are "
        "presented separately from the forward-looking equipment access "
        "payment discussed in the business section.</p></body></html>",
    ),
    (
        "k-2024", "10-K", "0000999001-24-000001",
        date(2024, 9, 30), datetime(2024, 11, 1, tzinfo=timezone.utc),
        "<html><body><h1>Item 1. Business</h1>"
        "<p>FY2024 operations included device assembly and software services.</p>"
        "<h1>Item 1A. Risk Factors</h1>"
        "<p>Supplier concentration could constrain component availability, "
        "although no specific delivery delay was described for that year.</p>"
        "<h1>Item 8. Financial Statements</h1>"
        "<p>FY2024 net income was 80 USD. Cash reserves funded operations.</p></body></html>",
    ),
)


_ACCESSIONS = {
    "q2-2026": "0000999001-26-000163",
    "q1-2026": "0000999001-26-000104",
    "q2-2025": "0000999001-25-000163",
    "k-2025": "0000999001-25-000201",
    "k-2024": "0000999001-24-000201",
}
_REPLACEMENTS = (
    ("120 USD", "137 USD"),
    ("100 USD", "121 USD"),
    ("30 USD", "29 USD"),
    ("20 USD", "19 USD"),
    ("480 USD", "512 USD"),
    ("80 USD", "74 USD"),
    ("A fuel surcharge increased freight costs", "A port handling fee increased freight costs"),
    ("Replacing that supplier could require testing and qualification",
     "Qualifying a replacement supplier could take several weeks"),
    ("Management did not measure or disclose whether expanded supplier reviews affected delivery delays",
     "Management could not determine whether expanded supplier reviews shortened delivery delays"),
    ("device assembly, software services", "industrial sensor assembly and maintenance services"),
    ("FY2025 operations included device assembly", "FY2025 operations included industrial sensor assembly"),
)

_FACTS = {
    "annual-revenue": ("k-2025", "FY2025 revenue was 512 USD", "Management Discussion", "FY2025"),
    "q2-revenue": ("q2-2026", "FY2026 Q2 revenue was 137 USD", "Financial Statements", "FY2026 Q2"),
    "q1-revenue": ("q1-2026", "FY2026 Q1 revenue was 121 USD", "Financial Statements", "FY2026 Q1"),
    "q2-income": ("q2-2026", "net income was 29 USD", "Financial Statements", "FY2026 Q2"),
    "prior-income": ("q2-2025", "FY2025 Q2 net income was 19 USD", "Financial Statements", "FY2025 Q2"),
    "port-fee": ("q2-2026", "A port handling fee increased freight costs", "Management Discussion", "FY2026 Q2"),
    "supplier-qualification": ("k-2025", "Qualifying a replacement supplier could take several weeks", "Risk Factors", "FY2025"),
    "review-uncertainty": ("q2-2026", "Management could not determine whether expanded supplier reviews shortened delivery delays", "Risk Factors", "FY2026 Q2"),
    "annual-business": ("k-2025", "industrial sensor assembly and maintenance services", "Business", "FY2025"),
    "annual-risk": ("k-2025", "Supplier concentration and delivery delays increased exposure to component shortages", "Risk Factors", "FY2025"),
    "annual-management": ("k-2025", "Cash and available credit supported liquidity", "Management Discussion", "FY2025"),
    "annual-statements": ("k-2025", "Cash reserves and operating inflows", "Financial Statements", "FY2025"),
    "quarter-statements": ("q2-2026", "a seasonal increase in receivables", "Financial Statements", "FY2026 Q2"),
    "quarter-management": ("q2-2026", "Management revised shipping schedules after supplier delays", "Management Discussion", "FY2026 Q2"),
    "quarter-risk": ("q2-2026", "Supplier delays could disrupt production", "Risk Factors", "FY2026 Q2"),
}


def _filings():
    for identity, form, _old_accession, report_date, accepted_at, body in FILINGS:
        text = body
        for old, new in _REPLACEMENTS:
            text = text.replace(old, new)
        text = text.replace("<html><body>", "<html><body><p>Prospective public synthetic baseline 699.</p>", 1)
        yield identity, form, _ACCESSIONS[identity], report_date, accepted_at, text


def seed_synthetic_source(session):
    """Publish new immutable synthetic source material into an isolated database."""
    filings = tuple(_filings())
    documents = tuple(_filing_fixture(
        form=form, accession=accession, report_date=period_end,
        accepted_at=accepted_at, content=content,
    ) for _, form, accession, period_end, accepted_at, content in filings)
    chunks = tuple(chunk for document in documents for chunk in document.chunks)
    build = build_document_index_metadata_v3(chunks=chunks, sqlite_version=sqlite3.sqlite_version)
    for document in documents:
        DocumentSnapshotRepository(session).save(document.snapshot)
        SecPrimaryFilingMetadataV2Repository(session).save(document.metadata)
    ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).publish(
        build=build, structural_documents=tuple(document.document for document in documents),
        chunks=chunks, route_bindings=(),
    )
    extraction = SecFilingExtractionRepository(session)
    for document in documents:
        manifest, sections = extract_sec_filing(document.snapshot, document.metadata)
        extraction.save(manifest, sections)
    CompanyIdentityRepository(session).save(_issuer_identity())
    policy = resolve_sec_fundamental_policy()
    quarterly = (
        quarterly_metric("Q1", date(2025, 10, 1), date(2025, 12, 31), "121"),
        quarterly_metric("Q2", date(2026, 1, 1), date(2026, 3, 31), "137"),
        quarterly_metric("Q2", date(2026, 1, 1), date(2026, 3, 31), "29").model_copy(
            update={"metric": "net_income", "tag": "NetIncomeLoss", "label": "Net Income"}),
        quarterly_metric("Q2", date(2025, 1, 1), date(2025, 3, 31), "19", fiscal_year=2025).model_copy(
            update={"metric": "net_income", "tag": "NetIncomeLoss", "label": "Net Income"}),
    )
    for row in quarterly:
        accession = (_ACCESSIONS["q2-2025"] if row.fiscal_year == 2025 else
                     _ACCESSIONS["q1-2026" if row.fiscal_period == "Q1" else "q2-2026"])
        filed = date(2025, 5, 1) if row.fiscal_year == 2025 else (
            date(2026, 2, 1) if row.fiscal_period == "Q1" else date(2026, 5, 1))
        QuarterlyFundamentalRepository(session).save(row.model_copy(update={
            "filed_date": filed, "accession_number": accession,
        }), source_policy=policy)
    for row in (
        annual_metric(fetched_at=datetime(2026, 8, 1, tzinfo=timezone.utc), value="512",
                      accession_number=_ACCESSIONS["k-2025"]),
        annual_metric(fetched_at=datetime(2026, 8, 1, tzinfo=timezone.utc), value="74",
                      fiscal_year=2024, metric="net_income", tag="NetIncomeLoss",
                      start_date=date(2023, 10, 1), end_date=date(2024, 9, 30),
                      filed_date=date(2024, 11, 1), accession_number=_ACCESSIONS["k-2024"]),
    ):
        AnnualFundamentalRepository(session).save(row, source_policy=policy)
    session.commit()
    by_id = dict(zip((row[0] for row in filings), documents, strict=True))
    facts = {}
    for fact_id, (filing_id, snippet, section, period) in _FACTS.items():
        document = by_id[filing_id]
        matching = tuple(chunk for chunk in document.chunks if
                         snippet.casefold() in (chunk.context + " " + chunk.body).casefold())
        if not matching:
            raise ValueError("synthetic fact not indexed")
        facts[fact_id] = {
            "text": snippet, "form": document.metadata.form,
            "accession": document.metadata.accession,
            "snapshot_id": document.snapshot.snapshot_id,
            "snapshot_digest": document.snapshot.snapshot_digest,
            "section": section, "period": period,
            "source_policy_digest": canonical_json_digest_v1(
                "baseline-source-policy.v1", document.snapshot.source_policy.model_dump(mode="json")),
            "chunk_ids": tuple(chunk.chunk_id for chunk in matching),
            "spans": tuple({"chunk_id": chunk.chunk_id, "body": chunk.body,
                            "section_id": chunk.section_id} for chunk in matching),
        }
    return build, facts
