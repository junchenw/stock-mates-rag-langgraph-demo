from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine, MetaData, Table, create_engine, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from stock_mates.retrieval.document_index import DocumentIndexCode, DocumentIndexError
from stock_mates.storage.document_index_schema import DOCUMENT_FTS_SQL
from stock_mates.storage.models import Base, NewsIntel
from stock_mates.storage.news_identity import LEGACY_NEWS_PROVIDER, build_news_identity


_NEWS_TABLE = "news_intel"
_LEGACY_NEWS_TABLE = "news_intel_p2_0038_legacy"
_NEWS_MIGRATION_ERROR = "News storage schema upgrade failed."
_LEGACY_NEWS_COLUMNS = (
    ("id", "INTEGER", False, 1),
    ("symbol", "VARCHAR(16)", False, 0),
    ("headline", "TEXT", False, 0),
    ("source", "VARCHAR(128)", False, 0),
    ("published_at", "DATETIME", True, 0),
    ("summary", "TEXT", True, 0),
    ("sentiment", "VARCHAR(32)", True, 0),
    ("source_url", "TEXT", True, 0),
    ("fetched_at", "DATETIME", False, 0),
)
_CURRENT_NEWS_COLUMNS = (
    ("id", "INTEGER", False, 1),
    ("identity_version", "VARCHAR(64)", False, 0),
    ("identity_digest", "VARCHAR(64)", False, 0),
    ("provider", "VARCHAR(128)", False, 0),
    *_LEGACY_NEWS_COLUMNS[1:],
)
_NEWS_SYMBOL_INDEX = ("ix_news_intel_symbol", False, ("symbol",))
_NEWS_IDENTITY_CONSTRAINT = (
    "uq_news_intel_identity_version_digest",
    ("identity_version", "identity_digest"),
)
_WATCHLIST_TABLE = "research_watchlist_entry"
_WATCHLIST_SCHEMA_ERROR = "Research watchlist storage schema is incompatible."
_WATCHLIST_COLUMNS = (
    ("symbol", "VARCHAR(16)", False, 1),
    ("added_at_utc", "DATETIME", False, 0),
)
_WATCHLIST_INDEXES = (
    (
        "ix_research_watchlist_entry_added_at_utc",
        False,
        ("added_at_utc",),
    ),
)
_WATCHLIST_REVIEW_TABLE = "research_watchlist_review_state"
_WATCHLIST_REVIEW_SCHEMA_ERROR = "Research watchlist review storage schema is incompatible."
_LEGACY_WATCHLIST_REVIEW_COLUMNS = (
    ("symbol", "VARCHAR(16)", False, 1),
    ("reviewed_report_token", "VARCHAR(96)", False, 0),
)
_WATCHLIST_REVIEW_COLUMNS = (
    *_LEGACY_WATCHLIST_REVIEW_COLUMNS,
    ("reviewed_report_id", "INTEGER", True, 0),
)
_DOCUMENT_TABLE = "document_snapshot"
_DOCUMENT_SCHEMA_ERROR = "Document snapshot storage schema is incompatible."
_DOCUMENT_COLUMNS = (
    ("snapshot_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("source_id", "VARCHAR(128)", False, 0),
    ("document_id", "VARCHAR(512)", False, 0),
    ("source_version_id", "VARCHAR(512)", False, 0),
    ("subject_id", "VARCHAR(512)", True, 0),
    ("subject_type", "VARCHAR(128)", True, 0),
    ("published_at_utc", "VARCHAR(32)", True, 0),
    ("captured_at_utc", "VARCHAR(32)", False, 0),
    ("media_type", "VARCHAR(32)", False, 0),
    ("source_url", "TEXT", True, 0),
    ("content", "TEXT", False, 0),
    ("content_digest", "VARCHAR(64)", False, 0),
    ("policy_schema_version", "VARCHAR(64)", False, 0),
    ("policy_id", "VARCHAR(128)", False, 0),
    ("policy_review_version", "VARCHAR(128)", False, 0),
    ("policy_review_status", "VARCHAR(32)", False, 0),
    ("policy_storage", "VARCHAR(32)", False, 0),
    ("policy_internal_analysis", "VARCHAR(32)", False, 0),
    ("policy_derived_report_text", "VARCHAR(32)", False, 0),
    ("policy_raw_redistribution", "VARCHAR(32)", False, 0),
    ("policy_outbound_export", "VARCHAR(32)", False, 0),
    ("snapshot_digest", "VARCHAR(64)", False, 0),
)
_DOCUMENT_INDEXES = (
    ("ix_document_snapshot_source_id", False, ("source_id",)),
    ("ix_document_snapshot_subject", False, ("subject_type", "subject_id")),
)
_DOCUMENT_CONSTRAINTS = (
    (
        "uq_document_snapshot_source_identity",
        ("source_id", "document_id", "source_version_id"),
    ),
)
_DOCUMENT_CHUNK_TABLE = "document_chunk"
_DOCUMENT_BUILD_TABLE = "document_index_build"
_DOCUMENT_FTS_TABLE = "document_chunk_fts"
_DOCUMENT_FTS_SHADOW_TABLES = frozenset(
    {
        "document_chunk_fts_config",
        "document_chunk_fts_content",
        "document_chunk_fts_data",
        "document_chunk_fts_docsize",
        "document_chunk_fts_idx",
    }
)
_DOCUMENT_CHUNK_COLUMNS = (
    ("chunk_id", "VARCHAR(64)", False, 1),
    ("build_id", "VARCHAR(64)", False, 0),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("snapshot_id", "VARCHAR(64)", False, 0),
    ("snapshot_digest", "VARCHAR(64)", False, 0),
    ("parsed_section_digest", "VARCHAR(64)", False, 0),
    ("parser_profile", "VARCHAR(128)", False, 0),
    ("parser_version", "VARCHAR(64)", False, 0),
    ("chunker_version", "VARCHAR(64)", False, 0),
    ("normalization_version", "VARCHAR(64)", False, 0),
    ("section_key", "VARCHAR(128)", False, 0),
    ("chunk_ordinal", "INTEGER", False, 0),
    ("heading_path_json", "TEXT", False, 0),
    ("first_paragraph_ordinal", "INTEGER", False, 0),
    ("last_paragraph_ordinal", "INTEGER", False, 0),
    ("content", "TEXT", False, 0),
    ("content_digest", "VARCHAR(64)", False, 0),
)
_DOCUMENT_CHUNK_INDEXES = (("ix_document_chunk_snapshot", False, ("snapshot_id",)),)
_DOCUMENT_CHUNK_CONSTRAINTS = (
    (
        "uq_document_chunk_build_source_ordinal",
        ("build_id", "snapshot_id", "section_key", "chunk_ordinal"),
    ),
)
_DOCUMENT_BUILD_COLUMNS = (
    ("build_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("corpus_digest", "VARCHAR(64)", False, 0),
    ("chunk_count", "INTEGER", False, 0),
    ("parser_version", "VARCHAR(64)", False, 0),
    ("chunker_version", "VARCHAR(64)", False, 0),
    ("normalization_version", "VARCHAR(64)", False, 0),
    ("fts_schema_version", "VARCHAR(64)", False, 0),
    ("tokenizer_identity", "VARCHAR(128)", False, 0),
    ("content_linking_mode", "VARCHAR(32)", False, 0),
    ("sqlite_version", "VARCHAR(32)", False, 0),
    ("source_scope_digest", "VARCHAR(64)", False, 0),
    ("build_digest", "VARCHAR(64)", False, 0),
)
_SEC_FILING_METADATA_TABLE = "sec_filing_metadata"
_SEC_FILING_METADATA_SCHEMA_ERROR = "SEC filing metadata storage schema is incompatible."
_SEC_FILING_METADATA_COLUMNS = (
    ("snapshot_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("metadata_id", "VARCHAR(64)", False, 0),
    ("snapshot_digest", "VARCHAR(64)", False, 0),
    ("cik", "VARCHAR(10)", False, 0),
    ("accession", "VARCHAR(20)", False, 0),
    ("form", "VARCHAR(16)", False, 0),
    ("filing_date", "VARCHAR(10)", False, 0),
    ("report_date", "VARCHAR(10)", False, 0),
    ("acceptance_time", "VARCHAR(32)", False, 0),
    ("primary_document", "VARCHAR(256)", False, 0),
    ("symbol_alias", "VARCHAR(16)", True, 0),
    ("metadata_digest", "VARCHAR(64)", False, 0),
)
_SEC_FILING_METADATA_CONSTRAINTS = (
    ("uq_sec_filing_metadata_id", ("metadata_id",)),
)
_SEC_PRIMARY_FILING_V2_TABLE = "sec_primary_filing_v2"
_SEC_PRIMARY_FILING_V2_SCHEMA_ERROR = (
    "SEC primary filing metadata storage schema is incompatible."
)
_SEC_PRIMARY_FILING_V2_COLUMNS = (
    ("snapshot_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("metadata_id", "VARCHAR(64)", False, 0),
    ("snapshot_digest", "VARCHAR(64)", False, 0),
    ("cik", "VARCHAR(10)", False, 0),
    ("accession", "VARCHAR(20)", False, 0),
    ("form", "VARCHAR(16)", False, 0),
    ("filing_date", "VARCHAR(10)", False, 0),
    ("report_date", "VARCHAR(10)", True, 0),
    ("acceptance_time", "VARCHAR(32)", False, 0),
    ("primary_document", "VARCHAR(256)", False, 0),
    ("media_type", "VARCHAR(32)", False, 0),
    ("metadata_digest", "VARCHAR(64)", False, 0),
)
_SEC_PRIMARY_FILING_V2_CONSTRAINTS = (
    ("uq_sec_primary_filing_v2_metadata_id", ("metadata_id",)),
)
_SEC_EXTRACTION_MANIFEST_TABLE = "sec_filing_extraction_manifest_v1"
_GENERIC_SECTION_TABLE = "generic_document_section_v1"
_SEC_EXTRACTION_SCHEMA_ERROR = "SEC filing extraction storage schema is incompatible."
_SEC_EXTRACTION_MANIFEST_COLUMNS = (
    ("manifest_id", "VARCHAR(64)", False, 1),
    ("snapshot_id", "VARCHAR(64)", False, 0),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("metadata_id", "VARCHAR(64)", False, 0),
    ("manifest_json", "TEXT", False, 0),
    ("manifest_digest", "VARCHAR(64)", False, 0),
)
_SEC_EXTRACTION_MANIFEST_CONSTRAINTS = (
    ("uq_sec_filing_extraction_manifest_v1_snapshot", ("snapshot_id",)),
)
_GENERIC_SECTION_COLUMNS = (
    ("section_id", "VARCHAR(64)", False, 1),
    ("manifest_id", "VARCHAR(64)", False, 0),
    ("snapshot_id", "VARCHAR(64)", False, 0),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("section_ordinal", "INTEGER", False, 0),
    ("section_json", "TEXT", False, 0),
    ("section_digest", "VARCHAR(64)", False, 0),
)
_GENERIC_SECTION_CONSTRAINTS = (
    (
        "uq_generic_document_section_v1_manifest_ordinal",
        ("manifest_id", "section_ordinal"),
    ),
)
_SEC_8K_EVENT_TABLE = "sec_8k_event"
_SEC_8K_EVENT_SCHEMA_ERROR = "8-K event storage schema is incompatible."
_SEC_8K_EVENT_COLUMNS = (
    ("record_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("snapshot_id", "VARCHAR(64)", False, 0),
    ("snapshot_digest", "VARCHAR(64)", False, 0),
    ("cik", "VARCHAR(10)", False, 0),
    ("accession", "VARCHAR(20)", False, 0),
    ("form", "VARCHAR(16)", False, 0),
    ("original_accession", "VARCHAR(20)", True, 0),
    ("filing_date", "VARCHAR(10)", False, 0),
    ("report_date", "VARCHAR(10)", False, 0),
    ("event_date", "VARCHAR(10)", False, 0),
    ("acceptance_time", "VARCHAR(32)", False, 0),
    ("capture_time", "VARCHAR(32)", False, 0),
    ("symbol_alias", "VARCHAR(16)", True, 0),
    ("outcomes_json", "TEXT", False, 0),
    ("record_digest", "VARCHAR(64)", False, 0),
)
_SEC_8K_EVENT_INDEXES = (
    ("ix_sec_8k_event_original_accession", False, ("original_accession",)),
)
_SEC_8K_EVENT_CONSTRAINTS = (
    ("uq_sec_8k_event_accession", ("accession",)),
    ("uq_sec_8k_event_snapshot", ("snapshot_id",)),
)
_ANNUAL_FUNDAMENTAL_TABLE = "annual_fundamental_observation"
_ANNUAL_FUNDAMENTAL_SCHEMA_ERROR = (
    "Annual fundamental observation storage schema is incompatible."
)
_ANNUAL_FUNDAMENTAL_COLUMNS = (
    ("observation_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("symbol", "VARCHAR(16)", False, 0),
    ("cik", "VARCHAR(10)", False, 0),
    ("metric", "VARCHAR(64)", False, 0),
    ("taxonomy", "VARCHAR(64)", False, 0),
    ("tag", "VARCHAR(128)", False, 0),
    ("unit", "VARCHAR(32)", False, 0),
    ("period_start", "DATE", False, 0),
    ("period_end", "DATE", False, 0),
    ("filed_date", "DATE", False, 0),
    ("accession_number", "VARCHAR(32)", False, 0),
    ("form_type", "VARCHAR(16)", False, 0),
    ("observation_digest", "VARCHAR(64)", False, 0),
    ("observation_json", "TEXT", False, 0),
    ("source_policy_id", "VARCHAR(128)", False, 0),
    ("source_policy_review_version", "VARCHAR(128)", False, 0),
    ("source_policy_digest", "VARCHAR(64)", False, 0),
    ("source_policy_json", "TEXT", False, 0),
    ("first_fetched_at", "DATETIME", False, 0),
)
_ANNUAL_FUNDAMENTAL_INDEXES = (
    ("ix_annual_fundamental_cik", False, ("cik",)),
    (
        "ix_annual_fundamental_symbol_metric_period",
        False,
        ("symbol", "metric", "period_end"),
    ),
)
_QUARTERLY_FUNDAMENTAL_TABLE = "quarterly_fundamental_observation"
_QUARTERLY_FUNDAMENTAL_SCHEMA_ERROR = (
    "Quarterly fundamental observation storage schema is incompatible."
)
_QUARTERLY_FUNDAMENTAL_COLUMNS = (
    ("observation_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("symbol", "VARCHAR(16)", False, 0),
    ("cik", "VARCHAR(10)", False, 0),
    ("metric", "VARCHAR(64)", False, 0),
    ("taxonomy", "VARCHAR(64)", False, 0),
    ("tag", "VARCHAR(128)", False, 0),
    ("unit", "VARCHAR(32)", False, 0),
    ("observation_kind", "VARCHAR(32)", False, 0),
    ("fiscal_year", "INTEGER", False, 0),
    ("fiscal_period", "VARCHAR(8)", False, 0),
    ("inclusive_duration_days", "INTEGER", False, 0),
    ("period_start", "DATE", False, 0),
    ("period_end", "DATE", False, 0),
    ("filed_date", "DATE", False, 0),
    ("accession_number", "VARCHAR(32)", False, 0),
    ("form_type", "VARCHAR(16)", False, 0),
    ("observation_digest", "VARCHAR(64)", False, 0),
    ("observation_json", "TEXT", False, 0),
    ("source_policy_id", "VARCHAR(128)", False, 0),
    ("source_policy_review_version", "VARCHAR(128)", False, 0),
    ("source_policy_digest", "VARCHAR(64)", False, 0),
    ("source_policy_json", "TEXT", False, 0),
    ("first_fetched_at", "DATETIME", False, 0),
)
_QUARTERLY_FUNDAMENTAL_INDEXES = (
    ("ix_quarterly_fundamental_cik", False, ("cik",)),
    (
        "ix_quarterly_fundamental_symbol_metric_period",
        False,
        ("symbol", "metric", "fiscal_year", "fiscal_period"),
    ),
)
_QUARTERLY_KEY_METRIC_TABLE = "quarterly_key_metric_observation"
_QUARTERLY_KEY_METRIC_SCHEMA_ERROR = (
    "Quarterly key metric observation storage schema is incompatible."
)
_QUARTERLY_KEY_METRIC_COLUMNS = (
    ("observation_id", "VARCHAR(64)", False, 1),
    ("schema_version", "VARCHAR(64)", False, 0),
    ("symbol", "VARCHAR(16)", False, 0),
    ("cik", "VARCHAR(10)", False, 0),
    ("metric", "VARCHAR(64)", False, 0),
    ("taxonomy", "VARCHAR(64)", False, 0),
    ("tag", "VARCHAR(128)", False, 0),
    ("unit", "VARCHAR(32)", False, 0),
    ("observation_kind", "VARCHAR(32)", False, 0),
    ("fiscal_year", "INTEGER", False, 0),
    ("fiscal_period", "VARCHAR(8)", False, 0),
    ("period_start", "DATE", True, 0),
    ("period_end", "DATE", False, 0),
    ("filed_date", "DATE", False, 0),
    ("accession_number", "VARCHAR(32)", False, 0),
    ("form_type", "VARCHAR(16)", False, 0),
    ("observation_digest", "VARCHAR(64)", False, 0),
    ("observation_json", "TEXT", False, 0),
    ("source_policy_id", "VARCHAR(128)", False, 0),
    ("source_policy_review_version", "VARCHAR(128)", False, 0),
    ("source_policy_digest", "VARCHAR(64)", False, 0),
    ("source_policy_json", "TEXT", False, 0),
    ("first_fetched_at", "DATETIME", False, 0),
)
_QUARTERLY_KEY_METRIC_INDEXES = (
    ("ix_quarterly_key_metric_cik", False, ("cik",)),
    (
        "ix_quarterly_key_metric_symbol_metric_period",
        False,
        ("symbol", "metric", "fiscal_year", "fiscal_period"),
    ),
)


class StorageSchemaError(RuntimeError):
    pass


class DocumentStorageSchemaError(StorageSchemaError):
    pass


def database_url_from_path(database_path: str | Path) -> str:
    path = Path(database_path)
    if not path.is_absolute():
        path = Path.cwd() / path
    return f"sqlite:///{path.as_posix()}"


def create_engine_for_path(database_path: str | Path) -> Engine:
    path = Path(database_path)
    if path.parent != Path("."):
        path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(database_url_from_path(path), future=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_database(engine: Engine) -> None:
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            news_state = _news_schema_state(connection)
            watchlist_state = _watchlist_schema_state(connection)
            watchlist_review_state = _watchlist_review_schema_state(connection)
            document_state = _document_schema_state(connection)
            index_state = _document_index_schema_state(connection)
            sec_metadata_state = _sec_filing_metadata_schema_state(connection)
            sec_primary_v2_state = _sec_primary_filing_v2_schema_state(connection)
            sec_extraction_state = _sec_extraction_schema_state(connection)
            sec_8k_state = _sec_8k_event_schema_state(connection)
            annual_fundamental_state = _annual_fundamental_schema_state(connection)
            quarterly_fundamental_state = _quarterly_fundamental_schema_state(connection)
            quarterly_key_metric_state = _quarterly_key_metric_schema_state(connection)
            if index_state == "incompatible":
                raise DocumentIndexError(DocumentIndexCode.SCHEMA_INCOMPATIBLE)
            if index_state == "absent":
                _verify_fts5_available(connection)
            if news_state == "legacy":
                _migrate_legacy_news_table(connection)
            elif news_state == "unknown":
                raise StorageSchemaError(_NEWS_MIGRATION_ERROR)
            if watchlist_state == "incompatible":
                raise DocumentStorageSchemaError(_WATCHLIST_SCHEMA_ERROR)
            if watchlist_review_state == "legacy":
                try:
                    connection.exec_driver_sql(
                        "ALTER TABLE research_watchlist_review_state "
                        "ADD COLUMN reviewed_report_id INTEGER"
                    )
                except Exception:
                    raise DocumentStorageSchemaError(
                        _WATCHLIST_REVIEW_SCHEMA_ERROR
                    ) from None
            elif watchlist_review_state == "incompatible":
                raise DocumentStorageSchemaError(_WATCHLIST_REVIEW_SCHEMA_ERROR)
            if document_state == "incompatible":
                raise DocumentStorageSchemaError(_DOCUMENT_SCHEMA_ERROR)
            if sec_metadata_state == "incompatible":
                raise DocumentStorageSchemaError(_SEC_FILING_METADATA_SCHEMA_ERROR)
            if sec_primary_v2_state == "incompatible":
                raise DocumentStorageSchemaError(_SEC_PRIMARY_FILING_V2_SCHEMA_ERROR)
            if sec_extraction_state == "incompatible":
                raise DocumentStorageSchemaError(_SEC_EXTRACTION_SCHEMA_ERROR)
            if sec_8k_state == "incompatible":
                raise DocumentStorageSchemaError(_SEC_8K_EVENT_SCHEMA_ERROR)
            if annual_fundamental_state == "incompatible":
                raise DocumentStorageSchemaError(_ANNUAL_FUNDAMENTAL_SCHEMA_ERROR)
            if quarterly_fundamental_state == "incompatible":
                raise DocumentStorageSchemaError(_QUARTERLY_FUNDAMENTAL_SCHEMA_ERROR)
            if quarterly_key_metric_state == "incompatible":
                raise DocumentStorageSchemaError(_QUARTERLY_KEY_METRIC_SCHEMA_ERROR)
            Base.metadata.create_all(connection)
            if index_state == "absent":
                connection.exec_driver_sql(DOCUMENT_FTS_SQL)
            from stock_mates.storage.application_document_index_v3 import (
                ApplicationDocumentIndexV3Repository,
            )

            ApplicationDocumentIndexV3Repository(
                connection.connection.driver_connection
            ).initialize_schema()
            if _document_index_schema_state(connection) != "current":
                raise DocumentIndexError(DocumentIndexCode.SCHEMA_INCOMPATIBLE)
            if _sec_filing_metadata_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_SEC_FILING_METADATA_SCHEMA_ERROR)
            if _sec_primary_filing_v2_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_SEC_PRIMARY_FILING_V2_SCHEMA_ERROR)
            if _sec_extraction_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_SEC_EXTRACTION_SCHEMA_ERROR)
            if _sec_8k_event_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_SEC_8K_EVENT_SCHEMA_ERROR)
            if _annual_fundamental_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_ANNUAL_FUNDAMENTAL_SCHEMA_ERROR)
            if _quarterly_key_metric_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_QUARTERLY_KEY_METRIC_SCHEMA_ERROR)
            if _quarterly_fundamental_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_QUARTERLY_FUNDAMENTAL_SCHEMA_ERROR)
            if _watchlist_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_WATCHLIST_SCHEMA_ERROR)
            if _watchlist_review_schema_state(connection) != "current":
                raise DocumentStorageSchemaError(_WATCHLIST_REVIEW_SCHEMA_ERROR)
            connection.commit()
    except DocumentIndexError:
        raise
    except StorageSchemaError:
        raise
    except Exception:
        raise StorageSchemaError(_NEWS_MIGRATION_ERROR) from None


def _news_schema_state(connection) -> str:
    inspector = inspect(connection)
    table_names = set(inspector.get_table_names())
    if _LEGACY_NEWS_TABLE in table_names:
        return "unknown"
    if _NEWS_TABLE not in table_names:
        return "absent"

    columns = tuple(
        (column["name"], str(column["type"]).upper(), column["nullable"], column["primary_key"])
        for column in inspector.get_columns(_NEWS_TABLE)
    )
    indexes = tuple(
        sorted(
            (
                index["name"],
                bool(index["unique"]),
                tuple(index["column_names"]),
            )
            for index in inspector.get_indexes(_NEWS_TABLE)
        )
    )
    constraints = tuple(
        sorted(
            (constraint["name"], tuple(constraint["column_names"]))
            for constraint in inspector.get_unique_constraints(_NEWS_TABLE)
        )
    )
    if columns == _LEGACY_NEWS_COLUMNS and indexes == (_NEWS_SYMBOL_INDEX,) and not constraints:
        return "legacy"
    if (
        columns == _CURRENT_NEWS_COLUMNS
        and indexes == (_NEWS_SYMBOL_INDEX,)
        and constraints == (_NEWS_IDENTITY_CONSTRAINT,)
    ):
        return "current"
    return "unknown"


def _watchlist_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _WATCHLIST_TABLE not in inspector.get_table_names():
        return "absent"
    columns, indexes, constraints = _table_shape(inspector, _WATCHLIST_TABLE)
    if (
        columns != _WATCHLIST_COLUMNS
        or indexes != _WATCHLIST_INDEXES
        or constraints != ()
    ):
        return "incompatible"
    return "current"


def _watchlist_review_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _WATCHLIST_REVIEW_TABLE not in inspector.get_table_names():
        return "absent"
    columns, indexes, constraints = _table_shape(inspector, _WATCHLIST_REVIEW_TABLE)
    if indexes != () or constraints != ():
        return "incompatible"
    if columns == _LEGACY_WATCHLIST_REVIEW_COLUMNS:
        return "legacy"
    return "current" if columns == _WATCHLIST_REVIEW_COLUMNS else "incompatible"


def _document_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _DOCUMENT_TABLE not in set(inspector.get_table_names()):
        return "absent"
    columns = tuple(
        (
            column["name"],
            str(column["type"]).upper(),
            column["nullable"],
            column["primary_key"],
        )
        for column in inspector.get_columns(_DOCUMENT_TABLE)
    )
    indexes = tuple(
        sorted(
            (
                index["name"],
                bool(index["unique"]),
                tuple(index["column_names"]),
            )
            for index in inspector.get_indexes(_DOCUMENT_TABLE)
        )
    )
    constraints = tuple(
        sorted(
            (constraint["name"], tuple(constraint["column_names"]))
            for constraint in inspector.get_unique_constraints(_DOCUMENT_TABLE)
        )
    )
    if (
        columns == _DOCUMENT_COLUMNS
        and indexes == _DOCUMENT_INDEXES
        and constraints == _DOCUMENT_CONSTRAINTS
    ):
        return "current"
    return "incompatible"


def _document_index_schema_state(connection) -> str:
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    expected = {_DOCUMENT_CHUNK_TABLE, _DOCUMENT_BUILD_TABLE, _DOCUMENT_FTS_TABLE}
    present = expected & tables
    if not present:
        return "absent"
    if present != expected:
        return "incompatible"
    if not _DOCUMENT_FTS_SHADOW_TABLES.issubset(tables):
        return "incompatible"
    if _table_shape(inspector, _DOCUMENT_CHUNK_TABLE) != (
        _DOCUMENT_CHUNK_COLUMNS,
        _DOCUMENT_CHUNK_INDEXES,
        _DOCUMENT_CHUNK_CONSTRAINTS,
    ):
        return "incompatible"
    if _table_shape(inspector, _DOCUMENT_BUILD_TABLE) != (
        _DOCUMENT_BUILD_COLUMNS,
        (),
        (),
    ):
        return "incompatible"
    fts_sql = connection.scalar(
        select(text("sql")).select_from(text("sqlite_master")).where(
            text("type='table' AND name='document_chunk_fts'")
        )
    )
    fts_columns = tuple(
        row[1] for row in connection.exec_driver_sql("PRAGMA table_info(document_chunk_fts)")
    )
    if fts_sql != DOCUMENT_FTS_SQL or fts_columns != ("chunk_id", "content"):
        return "incompatible"
    return "current"


def _sec_filing_metadata_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _SEC_FILING_METADATA_TABLE not in set(inspector.get_table_names()):
        return "absent"
    if _table_shape(inspector, _SEC_FILING_METADATA_TABLE) != (
        _SEC_FILING_METADATA_COLUMNS,
        (),
        _SEC_FILING_METADATA_CONSTRAINTS,
    ):
        return "incompatible"
    foreign_keys = tuple(
        sorted(
            (
                tuple(item["constrained_columns"]),
                item["referred_table"],
                tuple(item["referred_columns"]),
            )
            for item in inspector.get_foreign_keys(_SEC_FILING_METADATA_TABLE)
        )
    )
    if foreign_keys != ((('snapshot_id',), 'document_snapshot', ('snapshot_id',)),):
        return "incompatible"
    return "current"


def _sec_primary_filing_v2_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _SEC_PRIMARY_FILING_V2_TABLE not in set(inspector.get_table_names()):
        return "absent"
    if _table_shape(inspector, _SEC_PRIMARY_FILING_V2_TABLE) != (
        _SEC_PRIMARY_FILING_V2_COLUMNS,
        (),
        _SEC_PRIMARY_FILING_V2_CONSTRAINTS,
    ):
        return "incompatible"
    foreign_keys = tuple(
        sorted(
            (
                tuple(item["constrained_columns"]),
                item["referred_table"],
                tuple(item["referred_columns"]),
            )
            for item in inspector.get_foreign_keys(_SEC_PRIMARY_FILING_V2_TABLE)
        )
    )
    if foreign_keys != ((("snapshot_id",), "document_snapshot", ("snapshot_id",)),):
        return "incompatible"
    return "current"


def _sec_extraction_schema_state(connection) -> str:
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    present = tables & {_SEC_EXTRACTION_MANIFEST_TABLE, _GENERIC_SECTION_TABLE}
    if not present:
        return "absent"
    if present != {_SEC_EXTRACTION_MANIFEST_TABLE, _GENERIC_SECTION_TABLE}:
        return "incompatible"
    if _table_shape(inspector, _SEC_EXTRACTION_MANIFEST_TABLE) != (
        _SEC_EXTRACTION_MANIFEST_COLUMNS,
        (),
        _SEC_EXTRACTION_MANIFEST_CONSTRAINTS,
    ):
        return "incompatible"
    if _table_shape(inspector, _GENERIC_SECTION_TABLE) != (
        _GENERIC_SECTION_COLUMNS,
        (),
        _GENERIC_SECTION_CONSTRAINTS,
    ):
        return "incompatible"
    manifest_foreign_keys = tuple(
        sorted(
            (
                tuple(item["constrained_columns"]),
                item["referred_table"],
                tuple(item["referred_columns"]),
            )
            for item in inspector.get_foreign_keys(_SEC_EXTRACTION_MANIFEST_TABLE)
        )
    )
    section_foreign_keys = tuple(
        sorted(
            (
                tuple(item["constrained_columns"]),
                item["referred_table"],
                tuple(item["referred_columns"]),
            )
            for item in inspector.get_foreign_keys(_GENERIC_SECTION_TABLE)
        )
    )
    return (
        "current"
        if manifest_foreign_keys
        == ((("snapshot_id",), "document_snapshot", ("snapshot_id",)),)
        and section_foreign_keys
        == (
            (
                ("manifest_id",),
                "sec_filing_extraction_manifest_v1",
                ("manifest_id",),
            ),
            (("snapshot_id",), "document_snapshot", ("snapshot_id",)),
        )
        else "incompatible"
    )


def _sec_8k_event_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _SEC_8K_EVENT_TABLE not in set(inspector.get_table_names()):
        return "absent"
    if _table_shape(inspector, _SEC_8K_EVENT_TABLE) != (
        _SEC_8K_EVENT_COLUMNS,
        _SEC_8K_EVENT_INDEXES,
        _SEC_8K_EVENT_CONSTRAINTS,
    ):
        return "incompatible"
    foreign_keys = tuple(
        sorted(
            (
                tuple(item["constrained_columns"]),
                item["referred_table"],
                tuple(item["referred_columns"]),
            )
            for item in inspector.get_foreign_keys(_SEC_8K_EVENT_TABLE)
        )
    )
    expected = (
        (("original_accession",), "sec_8k_event", ("accession",)),
        (("snapshot_id",), "document_snapshot", ("snapshot_id",)),
    )
    return "current" if foreign_keys == expected else "incompatible"


def _annual_fundamental_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _ANNUAL_FUNDAMENTAL_TABLE not in set(inspector.get_table_names()):
        return "absent"
    if _table_shape(inspector, _ANNUAL_FUNDAMENTAL_TABLE) != (
        _ANNUAL_FUNDAMENTAL_COLUMNS,
        _ANNUAL_FUNDAMENTAL_INDEXES,
        (),
    ):
        return "incompatible"
    return "current"


def _quarterly_fundamental_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _QUARTERLY_FUNDAMENTAL_TABLE not in set(inspector.get_table_names()):
        return "absent"
    if _table_shape(inspector, _QUARTERLY_FUNDAMENTAL_TABLE) != (
        _QUARTERLY_FUNDAMENTAL_COLUMNS,
        _QUARTERLY_FUNDAMENTAL_INDEXES,
        (),
    ):
        return "incompatible"
    return "current"


def _quarterly_key_metric_schema_state(connection) -> str:
    inspector = inspect(connection)
    if _QUARTERLY_KEY_METRIC_TABLE not in set(inspector.get_table_names()):
        return "absent"
    if _table_shape(inspector, _QUARTERLY_KEY_METRIC_TABLE) != (
        _QUARTERLY_KEY_METRIC_COLUMNS,
        _QUARTERLY_KEY_METRIC_INDEXES,
        (),
    ):
        return "incompatible"
    return "current"


def _table_shape(inspector, table_name: str):
    columns = tuple(
        (
            column["name"],
            str(column["type"]).upper(),
            column["nullable"],
            column["primary_key"],
        )
        for column in inspector.get_columns(table_name)
    )
    indexes = tuple(
        sorted(
            (
                index["name"],
                bool(index["unique"]),
                tuple(index["column_names"]),
            )
            for index in inspector.get_indexes(table_name)
        )
    )
    constraints = tuple(
        sorted(
            (constraint["name"], tuple(constraint["column_names"]))
            for constraint in inspector.get_unique_constraints(table_name)
        )
    )
    return columns, indexes, constraints


def _verify_fts5_available(connection) -> None:
    try:
        connection.exec_driver_sql(
            "CREATE VIRTUAL TABLE temp.__stock_mates_fts5_probe "
            "USING fts5(content, tokenize='unicode61 remove_diacritics 2')"
        )
        connection.exec_driver_sql("DROP TABLE temp.__stock_mates_fts5_probe")
    except Exception:
        raise DocumentIndexError(DocumentIndexCode.FTS_UNAVAILABLE) from None


def _migrate_legacy_news_table(connection) -> None:
    connection.exec_driver_sql(
        f'ALTER TABLE "{_NEWS_TABLE}" RENAME TO "{_LEGACY_NEWS_TABLE}"'
    )
    connection.exec_driver_sql('DROP INDEX "ix_news_intel_symbol"')
    NewsIntel.__table__.create(connection)

    legacy = Table(_LEGACY_NEWS_TABLE, MetaData(), autoload_with=connection)
    survivors: dict[tuple[str, str], dict[str, object]] = {}
    for row in connection.execute(select(legacy)).mappings():
        identity = build_news_identity(
            provider=LEGACY_NEWS_PROVIDER,
            symbol=row["symbol"],
            source=row["source"],
            headline=row["headline"],
            published_at=row["published_at"],
            source_url=row["source_url"],
        )
        candidate = dict(row)
        candidate.update(
            identity_version=identity.version,
            identity_digest=identity.digest,
            provider=LEGACY_NEWS_PROVIDER,
        )
        key = (identity.version, identity.digest)
        current = survivors.get(key)
        if current is None or _legacy_survivor_key(candidate) > _legacy_survivor_key(current):
            survivors[key] = candidate

    if survivors:
        connection.execute(NewsIntel.__table__.insert(), list(survivors.values()))

    persisted_count = connection.scalar(select(func.count()).select_from(NewsIntel))
    if persisted_count != len(survivors):
        raise StorageSchemaError(_NEWS_MIGRATION_ERROR)
    connection.exec_driver_sql(f'DROP TABLE "{_LEGACY_NEWS_TABLE}"')


def _legacy_survivor_key(row: dict[str, object]) -> tuple[bool, datetime, int]:
    fetched_at = row["fetched_at"]
    if isinstance(fetched_at, str):
        fetched_at = datetime.fromisoformat(fetched_at)
    return (
        fetched_at is not None,
        fetched_at if isinstance(fetched_at, datetime) else datetime.min,
        int(row["id"]),
    )
