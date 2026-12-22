from __future__ import annotations


import pytest
from sqlalchemy import inspect, select

import stock_mates.storage.db as storage_db
from stock_mates.storage.db import (
    StorageSchemaError,
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.models import NewsIntel


def make_session(tmp_path):
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    init_database(engine)
    Session = create_session_factory(engine)
    return engine, Session()


def test_init_database_creates_phase_one_tables(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    init_database(engine)
    init_database(engine)

    table_names = set(inspect(engine).get_table_names())

    assert table_names == {
        "application_document_chunk_v3",
        "application_document_chunk_v3_fts",
        "application_document_chunk_v3_fts_config",
        "application_document_chunk_v3_fts_content",
        "application_document_chunk_v3_fts_data",
        "application_document_chunk_v3_fts_docsize",
        "application_document_chunk_v3_fts_idx",
        "application_document_index_build_v3",
        "application_sec_structural_document_v3",
        "application_v3_typed_route_binding",
        "company_identity_v1",
        "document_chunk",
        "document_chunk_fts",
        "document_chunk_fts_config",
        "document_chunk_fts_content",
        "document_chunk_fts_data",
        "document_chunk_fts_docsize",
        "document_chunk_fts_idx",
        "document_index_build",
        "document_snapshot",
        "generic_document_section_v1",
        "annual_fundamental_observation",
        "quarterly_fundamental_observation",
        "quarterly_key_metric_observation",
        "company_list_hidden",
        "research_watchlist_entry",
        "research_watchlist_review_state",
        "news_intel",
        "sec_8k_event",
        "sec_filing_extraction_manifest_v1",
        "sec_filing_metadata",
        "sec_primary_filing_v2",
    }
    watchlist_columns = [
        (
            column["name"],
            str(column["type"]).upper(),
            column["nullable"],
            column["primary_key"],
        )
        for column in inspect(engine).get_columns("research_watchlist_entry")
    ]
    assert watchlist_columns == [
        ("symbol", "VARCHAR(16)", False, 1),
        ("added_at_utc", "DATETIME", False, 0),
    ]
    assert inspect(engine).get_indexes("research_watchlist_entry") == [
        {
            "name": "ix_research_watchlist_entry_added_at_utc",
            "column_names": ["added_at_utc"],
            "unique": 0,
            "dialect_options": {},
        }
    ]
    assert inspect(engine).get_unique_constraints("research_watchlist_entry") == []
    assert [
        (column["name"], str(column["type"]), column["nullable"], column["primary_key"])
        for column in inspect(engine).get_columns("research_watchlist_review_state")
    ] == [
        ("symbol", "VARCHAR(16)", False, 1),
        ("reviewed_report_token", "VARCHAR(96)", False, 0),
        ("reviewed_report_id", "INTEGER", True, 0),
    ]
    assert inspect(engine).get_indexes("research_watchlist_review_state") == []
    assert inspect(engine).get_unique_constraints("research_watchlist_review_state") == []


def test_init_database_leaves_retired_report_library_tables_untouched(tmp_path) -> None:
    """A database from before #1289 or #1212 keeps its retired tables and rows; nothing is dropped, migrated or checked."""
    import sqlite3

    path = tmp_path / "stock_mates.sqlite3"
    retired = ("report_library_conversation_v1", "report_library_turn_v1", "report_library_request_v1",
               "analysis_report", "grounded_research_answer", "research_conversation")
    with sqlite3.connect(path) as connection:
        for name in retired:
            connection.execute(f"CREATE TABLE {name} (id TEXT PRIMARY KEY, body TEXT)")
            connection.execute(f"INSERT INTO {name} VALUES ('a', 'kept')")
    engine = create_engine_for_path(path)
    try:
        init_database(engine)
        init_database(engine)
        assert set(retired) <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    with sqlite3.connect(path) as connection:
        for name in retired:
            assert connection.execute(f"SELECT id, body FROM {name}").fetchall() == [("a", "kept")]
            assert [c[1] for c in connection.execute(f"PRAGMA table_info({name})")] == ["id", "body"]


def test_init_database_migrates_legacy_watchlist_review_schema_without_backfill(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    token = (
        "analysis-report-review.v1:"
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    )
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE research_watchlist_review_state (
                symbol VARCHAR(16) NOT NULL PRIMARY KEY,
                reviewed_report_token VARCHAR(96) NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            "INSERT INTO research_watchlist_review_state "
            "(symbol, reviewed_report_token) VALUES (?, ?)",
            ("AAPL", token),
        )

    init_database(engine)

    assert [
        (column["name"], str(column["type"]), column["nullable"], column["primary_key"])
        for column in inspect(engine).get_columns("research_watchlist_review_state")
    ] == [
        ("symbol", "VARCHAR(16)", False, 1),
        ("reviewed_report_token", "VARCHAR(96)", False, 0),
        ("reviewed_report_id", "INTEGER", True, 0),
    ]
    with engine.connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT symbol, reviewed_report_token, reviewed_report_id "
            "FROM research_watchlist_review_state"
        ).one() == ("AAPL", token, None)


def test_init_database_rejects_incompatible_watchlist_schema_without_modifying_it(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE research_watchlist_entry (
                symbol VARCHAR(16) NOT NULL PRIMARY KEY,
                added_at_utc DATETIME NOT NULL,
                unexpected TEXT
            )
            """
        )
        connection.exec_driver_sql(
            "INSERT INTO research_watchlist_entry "
            "(symbol, added_at_utc, unexpected) "
            "VALUES ('AAPL', '2026-08-04 12:00:00', 'preserve-me')"
        )

    with pytest.raises(
        storage_db.DocumentStorageSchemaError,
        match="Research watchlist storage schema is incompatible",
    ):
        init_database(engine)

    with engine.connect() as connection:
        row = connection.exec_driver_sql(
            "SELECT symbol, added_at_utc, unexpected FROM research_watchlist_entry"
        ).one()
    assert tuple(row) == ("AAPL", "2026-08-04 12:00:00", "preserve-me")


def test_init_database_rejects_incompatible_watchlist_review_schema_without_modifying_it(
    tmp_path,
) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE research_watchlist_review_state (
                symbol VARCHAR(16) NOT NULL PRIMARY KEY,
                reviewed_report_token VARCHAR(96) NOT NULL,
                unexpected TEXT
            )
            """
        )
        connection.exec_driver_sql(
            "INSERT INTO research_watchlist_review_state "
            "(symbol, reviewed_report_token, unexpected) "
            "VALUES ('AAPL', 'analysis-report-review.v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'preserve-me')"
        )

    with pytest.raises(
        storage_db.DocumentStorageSchemaError,
        match="Research watchlist review storage schema is incompatible",
    ):
        init_database(engine)

    with engine.connect() as connection:
        row = connection.exec_driver_sql(
            "SELECT symbol, reviewed_report_token, unexpected "
            "FROM research_watchlist_review_state"
        ).one()
    assert tuple(row)[::2] == ("AAPL", "preserve-me")


def test_init_database_adds_annual_history_table_to_existing_database(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    init_database(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE annual_fundamental_observation")

    init_database(engine)

    assert "annual_fundamental_observation" in inspect(engine).get_table_names()


def test_init_database_rejects_incompatible_annual_history_schema(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE annual_fundamental_observation "
            "(observation_id VARCHAR(64) PRIMARY KEY, unexpected TEXT)"
        )

    with pytest.raises(
        StorageSchemaError,
        match="Annual fundamental observation storage schema is incompatible",
    ):
        init_database(engine)


def test_init_database_adds_quarterly_history_table_to_existing_database(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    init_database(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE quarterly_fundamental_observation")

    init_database(engine)

    assert "quarterly_fundamental_observation" in inspect(engine).get_table_names()


def test_init_database_rejects_incompatible_quarterly_history_schema(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE quarterly_fundamental_observation "
            "(observation_id VARCHAR(64) PRIMARY KEY, unexpected TEXT)"
        )

    with pytest.raises(
        StorageSchemaError,
        match="Quarterly fundamental observation storage schema is incompatible",
    ):
        init_database(engine)


def test_init_database_migrates_supported_legacy_news_schema(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE news_intel (
                id INTEGER NOT NULL PRIMARY KEY,
                symbol VARCHAR(16) NOT NULL,
                headline TEXT NOT NULL,
                source VARCHAR(128) NOT NULL,
                published_at DATETIME,
                summary TEXT,
                sentiment VARCHAR(32),
                source_url TEXT,
                fetched_at DATETIME NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_news_intel_symbol ON news_intel (symbol)"
        )
        connection.exec_driver_sql(
            """
            INSERT INTO news_intel
                (id, symbol, headline, source, published_at, summary, source_url, fetched_at)
            VALUES
                (1, 'AAPL', 'Same story', 'Reuters', '2026-07-16 08:00:00',
                 'older summary', 'https://example.com/story', '2026-07-16 09:00:00'),
                (2, 'AAPL', 'Same story', 'Reuters', '2026-07-16 08:00:00',
                 'newer summary', 'https://example.com/story', '2026-07-16 10:00:00'),
                (3, 'AAPL', 'Same story', 'Reuters', '2026-07-16 08:00:00',
                 'tie broken by ID', 'https://example.com/story', '2026-07-16 10:00:00'),
                (8, 'MSFT', 'Other story', 'Fixture', NULL,
                 NULL, NULL, '2026-07-16 11:00:00')
            """
        )

    init_database(engine)
    Session = create_session_factory(engine)
    with Session() as session:
        aapl_rows = list(session.scalars(select(NewsIntel).where(NewsIntel.symbol == "AAPL")))
        assert len(aapl_rows) == 1
        assert aapl_rows[0].id == 3
        assert aapl_rows[0].summary == "tie broken by ID"
        assert aapl_rows[0].provider == "legacy.news-intel.unknown"

    constraints = inspect(engine).get_unique_constraints("news_intel")
    assert constraints == [
        {
            "name": "uq_news_intel_identity_version_digest",
            "column_names": ["identity_version", "identity_digest"],
        }
    ]


def test_init_database_rejects_unknown_news_schema_without_modifying_it(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE news_intel (id INTEGER NOT NULL PRIMARY KEY, unexpected TEXT)"
        )
        connection.exec_driver_sql(
            "INSERT INTO news_intel (id, unexpected) VALUES (7, 'private row value')"
        )

    try:
        init_database(engine)
    except StorageSchemaError as exc:
        assert str(exc) == "News storage schema upgrade failed."
        assert "private row value" not in str(exc)
    else:
        raise AssertionError("Unknown news schema should fail closed.")

    inspector = inspect(engine)
    assert [column["name"] for column in inspector.get_columns("news_intel")] == [
        "id",
        "unexpected",
    ]
    with engine.connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT id, unexpected FROM news_intel"
        ).all() == [(7, "private row value")]


def test_legacy_news_migration_failure_leaves_original_table_intact(
    tmp_path, monkeypatch
) -> None:
    engine = create_engine_for_path(tmp_path / "stock_mates.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE news_intel (
                id INTEGER NOT NULL PRIMARY KEY,
                symbol VARCHAR(16) NOT NULL,
                headline TEXT NOT NULL,
                source VARCHAR(128) NOT NULL,
                published_at DATETIME,
                summary TEXT,
                sentiment VARCHAR(32),
                source_url TEXT,
                fetched_at DATETIME NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_news_intel_symbol ON news_intel (symbol)"
        )
        connection.exec_driver_sql(
            """
            INSERT INTO news_intel
                (id, symbol, headline, source, fetched_at)
            VALUES (4, 'AAPL', 'Private headline', 'Fixture', '2026-07-16 09:00:00')
            """
        )

    monkeypatch.setattr(
        storage_db,
        "build_news_identity",
        lambda **_: (_ for _ in ()).throw(ValueError("private migration detail")),
    )

    try:
        init_database(engine)
    except StorageSchemaError as exc:
        assert str(exc) == "News storage schema upgrade failed."
        assert "private migration detail" not in str(exc)
    else:
        raise AssertionError("Migration failure should be reported safely.")

    assert set(inspect(engine).get_table_names()) == {"news_intel"}
    with engine.connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT id, headline FROM news_intel"
        ).all() == [(4, "Private headline")]


def test_init_database_ignores_tables_left_by_retired_models(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "stock-mates.db")
    init_database(engine)
    with engine.begin() as connection:
        # A database created before the ownership and data-collection models were retired.
        connection.exec_driver_sql("CREATE TABLE sec_form4_extraction_v1 (envelope_id VARCHAR(64))")
        connection.exec_driver_sql("CREATE TABLE stock_daily (id INTEGER PRIMARY KEY)")

    init_database(engine)

    tables = set(inspect(engine).get_table_names())
    assert {"sec_form4_extraction_v1", "stock_daily"} <= tables
