from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class CompanyIdentityV1Row(Base):
    __tablename__ = "company_identity_v1"

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    cik: Mapped[str] = mapped_column(String(10))
    identity_json: Mapped[str] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CompanyListHiddenRow(Base):
    """Companies the owner removed from the Workbench list. A list-only marker: nothing else is stored or deleted."""
    __tablename__ = "company_list_hidden"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    hidden_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ResearchWatchlistEntry(Base):
    __tablename__ = "research_watchlist_entry"
    __table_args__ = (
        Index(
            "ix_research_watchlist_entry_added_at_utc",
            "added_at_utc",
        ),
    )

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    added_at_utc: Mapped[datetime] = mapped_column(DateTime)


class ResearchWatchlistReviewState(Base):
    __tablename__ = "research_watchlist_review_state"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    reviewed_report_token: Mapped[str] = mapped_column(String(96))
    reviewed_report_id: Mapped[int | None] = mapped_column(nullable=True)


class NewsIntel(Base):
    __tablename__ = "news_intel"
    __table_args__ = (
        UniqueConstraint(
            "identity_version",
            "identity_digest",
            name="uq_news_intel_identity_version_digest",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    identity_version: Mapped[str] = mapped_column(String(64))
    identity_digest: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    headline: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(128))
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DocumentSnapshotRow(Base):
    __tablename__ = "document_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "document_id",
            "source_version_id",
            name="uq_document_snapshot_source_identity",
        ),
        Index("ix_document_snapshot_subject", "subject_type", "subject_id"),
    )

    snapshot_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str] = mapped_column(String(128), index=True)
    document_id: Mapped[str] = mapped_column(String(512))
    source_version_id: Mapped[str] = mapped_column(String(512))
    subject_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subject_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    published_at_utc: Mapped[str | None] = mapped_column(String(32), nullable=True)
    captured_at_utc: Mapped[str] = mapped_column(String(32))
    media_type: Mapped[str] = mapped_column(String(32))
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str] = mapped_column(Text)
    content_digest: Mapped[str] = mapped_column(String(64))
    policy_schema_version: Mapped[str] = mapped_column(String(64))
    policy_id: Mapped[str] = mapped_column(String(128))
    policy_review_version: Mapped[str] = mapped_column(String(128))
    policy_review_status: Mapped[str] = mapped_column(String(32))
    policy_storage: Mapped[str] = mapped_column(String(32))
    policy_internal_analysis: Mapped[str] = mapped_column(String(32))
    policy_derived_report_text: Mapped[str] = mapped_column(String(32))
    policy_raw_redistribution: Mapped[str] = mapped_column(String(32))
    policy_outbound_export: Mapped[str] = mapped_column(String(32))
    snapshot_digest: Mapped[str] = mapped_column(String(64))


class SecFilingMetadataRow(Base):
    __tablename__ = "sec_filing_metadata"
    __table_args__ = (
        UniqueConstraint("metadata_id", name="uq_sec_filing_metadata_id"),
    )

    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("document_snapshot.snapshot_id"), primary_key=True
    )
    schema_version: Mapped[str] = mapped_column(String(64))
    metadata_id: Mapped[str] = mapped_column(String(64))
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    cik: Mapped[str] = mapped_column(String(10))
    accession: Mapped[str] = mapped_column(String(20))
    form: Mapped[str] = mapped_column(String(16))
    filing_date: Mapped[str] = mapped_column(String(10))
    report_date: Mapped[str] = mapped_column(String(10))
    acceptance_time: Mapped[str] = mapped_column(String(32))
    primary_document: Mapped[str] = mapped_column(String(256))
    symbol_alias: Mapped[str | None] = mapped_column(String(16), nullable=True)
    metadata_digest: Mapped[str] = mapped_column(String(64))


class SecPrimaryFilingMetadataV2Row(Base):
    __tablename__ = "sec_primary_filing_v2"
    __table_args__ = (
        UniqueConstraint("metadata_id", name="uq_sec_primary_filing_v2_metadata_id"),
    )

    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("document_snapshot.snapshot_id"), primary_key=True
    )
    schema_version: Mapped[str] = mapped_column(String(64))
    metadata_id: Mapped[str] = mapped_column(String(64))
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    cik: Mapped[str] = mapped_column(String(10))
    accession: Mapped[str] = mapped_column(String(20))
    form: Mapped[str] = mapped_column(String(16))
    filing_date: Mapped[str] = mapped_column(String(10))
    report_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    acceptance_time: Mapped[str] = mapped_column(String(32))
    primary_document: Mapped[str] = mapped_column(String(256))
    media_type: Mapped[str] = mapped_column(String(32))
    metadata_digest: Mapped[str] = mapped_column(String(64))


class SecFilingExtractionManifestV1Row(Base):
    __tablename__ = "sec_filing_extraction_manifest_v1"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id", name="uq_sec_filing_extraction_manifest_v1_snapshot"
        ),
    )

    manifest_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("document_snapshot.snapshot_id")
    )
    schema_version: Mapped[str] = mapped_column(String(64))
    metadata_id: Mapped[str] = mapped_column(String(64))
    manifest_json: Mapped[str] = mapped_column(Text)
    manifest_digest: Mapped[str] = mapped_column(String(64))


class GenericDocumentSectionV1Row(Base):
    __tablename__ = "generic_document_section_v1"
    __table_args__ = (
        UniqueConstraint(
            "manifest_id",
            "section_ordinal",
            name="uq_generic_document_section_v1_manifest_ordinal",
        ),
    )

    section_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    manifest_id: Mapped[str] = mapped_column(
        ForeignKey("sec_filing_extraction_manifest_v1.manifest_id")
    )
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("document_snapshot.snapshot_id")
    )
    schema_version: Mapped[str] = mapped_column(String(64))
    section_ordinal: Mapped[int]
    section_json: Mapped[str] = mapped_column(Text)
    section_digest: Mapped[str] = mapped_column(String(64))


class DocumentIndexBuildRow(Base):
    __tablename__ = "document_index_build"

    build_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64))
    corpus_digest: Mapped[str] = mapped_column(String(64))
    chunk_count: Mapped[int]
    parser_version: Mapped[str] = mapped_column(String(64))
    chunker_version: Mapped[str] = mapped_column(String(64))
    normalization_version: Mapped[str] = mapped_column(String(64))
    fts_schema_version: Mapped[str] = mapped_column(String(64))
    tokenizer_identity: Mapped[str] = mapped_column(String(128))
    content_linking_mode: Mapped[str] = mapped_column(String(32))
    sqlite_version: Mapped[str] = mapped_column(String(32))
    source_scope_digest: Mapped[str] = mapped_column(String(64))
    build_digest: Mapped[str] = mapped_column(String(64))


class DocumentChunkRow(Base):
    __tablename__ = "document_chunk"
    __table_args__ = (
        UniqueConstraint(
            "build_id",
            "snapshot_id",
            "section_key",
            "chunk_ordinal",
            name="uq_document_chunk_build_source_ordinal",
        ),
        Index("ix_document_chunk_snapshot", "snapshot_id"),
    )

    chunk_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    build_id: Mapped[str] = mapped_column(ForeignKey("document_index_build.build_id"))
    schema_version: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("document_snapshot.snapshot_id"))
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    parsed_section_digest: Mapped[str] = mapped_column(String(64))
    parser_profile: Mapped[str] = mapped_column(String(128))
    parser_version: Mapped[str] = mapped_column(String(64))
    chunker_version: Mapped[str] = mapped_column(String(64))
    normalization_version: Mapped[str] = mapped_column(String(64))
    section_key: Mapped[str] = mapped_column(String(128))
    chunk_ordinal: Mapped[int]
    heading_path_json: Mapped[str] = mapped_column(Text)
    first_paragraph_ordinal: Mapped[int]
    last_paragraph_ordinal: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    content_digest: Mapped[str] = mapped_column(String(64))


class Sec8KEventRow(Base):
    __tablename__ = "sec_8k_event"
    __table_args__ = (
        UniqueConstraint("accession", name="uq_sec_8k_event_accession"),
        UniqueConstraint("snapshot_id", name="uq_sec_8k_event_snapshot"),
        Index("ix_sec_8k_event_original_accession", "original_accession"),
    )

    record_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("document_snapshot.snapshot_id")
    )
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    cik: Mapped[str] = mapped_column(String(10))
    accession: Mapped[str] = mapped_column(String(20))
    form: Mapped[str] = mapped_column(String(16))
    original_accession: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("sec_8k_event.accession"), nullable=True
    )
    filing_date: Mapped[str] = mapped_column(String(10))
    report_date: Mapped[str] = mapped_column(String(10))
    event_date: Mapped[str] = mapped_column(String(10))
    acceptance_time: Mapped[str] = mapped_column(String(32))
    capture_time: Mapped[str] = mapped_column(String(32))
    symbol_alias: Mapped[str | None] = mapped_column(String(16), nullable=True)
    outcomes_json: Mapped[str] = mapped_column(Text)
    record_digest: Mapped[str] = mapped_column(String(64))


class AnnualFundamentalObservationRow(Base):
    __tablename__ = "annual_fundamental_observation"
    __table_args__ = (
        Index(
            "ix_annual_fundamental_symbol_metric_period",
            "symbol",
            "metric",
            "period_end",
        ),
        Index("ix_annual_fundamental_cik", "cik"),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(16))
    cik: Mapped[str] = mapped_column(String(10))
    metric: Mapped[str] = mapped_column(String(64))
    taxonomy: Mapped[str] = mapped_column(String(64))
    tag: Mapped[str] = mapped_column(String(128))
    unit: Mapped[str] = mapped_column(String(32))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    filed_date: Mapped[date] = mapped_column(Date)
    accession_number: Mapped[str] = mapped_column(String(32))
    form_type: Mapped[str] = mapped_column(String(16))
    observation_digest: Mapped[str] = mapped_column(String(64))
    observation_json: Mapped[str] = mapped_column(Text)
    source_policy_id: Mapped[str] = mapped_column(String(128))
    source_policy_review_version: Mapped[str] = mapped_column(String(128))
    source_policy_digest: Mapped[str] = mapped_column(String(64))
    source_policy_json: Mapped[str] = mapped_column(Text)
    first_fetched_at: Mapped[datetime] = mapped_column(DateTime)


class QuarterlyFundamentalObservationRow(Base):
    __tablename__ = "quarterly_fundamental_observation"
    __table_args__ = (
        Index(
            "ix_quarterly_fundamental_symbol_metric_period",
            "symbol",
            "metric",
            "fiscal_year",
            "fiscal_period",
        ),
        Index("ix_quarterly_fundamental_cik", "cik"),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(16))
    cik: Mapped[str] = mapped_column(String(10))
    metric: Mapped[str] = mapped_column(String(64))
    taxonomy: Mapped[str] = mapped_column(String(64))
    tag: Mapped[str] = mapped_column(String(128))
    unit: Mapped[str] = mapped_column(String(32))
    observation_kind: Mapped[str] = mapped_column(String(32))
    fiscal_year: Mapped[int]
    fiscal_period: Mapped[str] = mapped_column(String(8))
    inclusive_duration_days: Mapped[int]
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    filed_date: Mapped[date] = mapped_column(Date)
    accession_number: Mapped[str] = mapped_column(String(32))
    form_type: Mapped[str] = mapped_column(String(16))
    observation_digest: Mapped[str] = mapped_column(String(64))
    observation_json: Mapped[str] = mapped_column(Text)
    source_policy_id: Mapped[str] = mapped_column(String(128))
    source_policy_review_version: Mapped[str] = mapped_column(String(128))
    source_policy_digest: Mapped[str] = mapped_column(String(64))
    source_policy_json: Mapped[str] = mapped_column(Text)
    first_fetched_at: Mapped[datetime] = mapped_column(DateTime)


class QuarterlyKeyMetricObservationRow(Base):
    __tablename__ = "quarterly_key_metric_observation"
    __table_args__ = (
        Index(
            "ix_quarterly_key_metric_symbol_metric_period",
            "symbol",
            "metric",
            "fiscal_year",
            "fiscal_period",
        ),
        Index("ix_quarterly_key_metric_cik", "cik"),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(16))
    cik: Mapped[str] = mapped_column(String(10))
    metric: Mapped[str] = mapped_column(String(64))
    taxonomy: Mapped[str] = mapped_column(String(64))
    tag: Mapped[str] = mapped_column(String(128))
    unit: Mapped[str] = mapped_column(String(32))
    observation_kind: Mapped[str] = mapped_column(String(32))
    fiscal_year: Mapped[int]
    fiscal_period: Mapped[str] = mapped_column(String(8))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    filed_date: Mapped[date] = mapped_column(Date)
    accession_number: Mapped[str] = mapped_column(String(32))
    form_type: Mapped[str] = mapped_column(String(16))
    observation_digest: Mapped[str] = mapped_column(String(64))
    observation_json: Mapped[str] = mapped_column(Text)
    source_policy_id: Mapped[str] = mapped_column(String(128))
    source_policy_review_version: Mapped[str] = mapped_column(String(128))
    source_policy_digest: Mapped[str] = mapped_column(String(64))
    source_policy_json: Mapped[str] = mapped_column(Text)
    first_fetched_at: Mapped[datetime] = mapped_column(DateTime)
