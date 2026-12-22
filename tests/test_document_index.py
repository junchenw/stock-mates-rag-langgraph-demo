from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from stock_mates.retrieval import PolicyDecision, build_document_snapshot, build_static_registry
from stock_mates.retrieval.document_index import DocumentIndexCode, DocumentIndexError
from tests.support_document_index import (
    DocumentIndexBuild,
    build_document_index_metadata,
    chunk_parsed_section,
    verify_document_index_build,
)
from stock_mates.retrieval.sec_item_1a import SEC_ITEM_1A_PROFILE, parse_sec_item_1a
from stock_mates.storage.db import create_engine_for_path, init_database
from stock_mates.storage.document_index_schema import DOCUMENT_FTS_SQL
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository


def _policy(
    *, internal_analysis: PolicyDecision = PolicyDecision.ALLOWED,
    storage: PolicyDecision = PolicyDecision.ALLOWED,
):
    return build_static_registry().source_policies[0].model_copy(
        update={"internal_analysis": internal_analysis, "storage": storage}
    )


def _snapshot(
    document_id: str = "0000000000-26-000001",
    text_value: str = "Supply chain risk.",
    *,
    internal_analysis: PolicyDecision = PolicyDecision.ALLOWED,
    storage: PolicyDecision = PolicyDecision.ALLOWED,
):
    return build_document_snapshot(
        source_id="fixture.sec",
        document_id=document_id,
        source_version_id="v1",
        subject_id="0000000000",
        subject_type="cik",
        captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        media_type="text/html",
        content=(
            "<html><body><h2>Item 1A. Risk Factors</h2>"
            f"<p>{text_value}</p>"
            "<h2>Item 1B. Unresolved Staff Comments</h2></body></html>"
        ),
        source_policy=_policy(internal_analysis=internal_analysis, storage=storage),
    )


def _chunks(snapshot):
    return chunk_parsed_section(parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE))




def _save_snapshot(session, snapshot) -> None:
    DocumentSnapshotRepository(session).save(snapshot)
    session.commit()


def _sqlite_tables(engine) -> set[str]:
    with engine.connect() as connection:
        return {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
        }


def test_init_database_creates_exact_contentful_fts5_schema_and_metadata_tables(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "index.db")

    init_database(engine)

    tables = _sqlite_tables(engine)
    assert {"document_chunk", "document_chunk_fts", "document_index_build"} <= tables
    with engine.connect() as connection:
        fts_sql = connection.scalar(
            text("SELECT sql FROM sqlite_master WHERE type='table' AND name='document_chunk_fts'")
        )
    assert fts_sql == DOCUMENT_FTS_SQL
    assert "unicode61 remove_diacritics 2" in fts_sql
    assert "content=" not in fts_sql.lower()








@pytest.mark.parametrize("table_name", ["document_chunk", "document_chunk_fts", "document_index_build"])
def test_partial_index_schema_fails_closed_without_mutation(tmp_path, table_name: str) -> None:
    engine = create_engine_for_path(tmp_path / "partial.db")
    statements = {
        "document_chunk": "CREATE TABLE document_chunk (chunk_id TEXT PRIMARY KEY)",
        "document_chunk_fts": DOCUMENT_FTS_SQL,
        "document_index_build": "CREATE TABLE document_index_build (build_id TEXT PRIMARY KEY)",
    }
    with engine.begin() as connection:
        connection.exec_driver_sql(statements[table_name])
    before = _sqlite_tables(engine)

    with pytest.raises(DocumentIndexError) as error:
        init_database(engine)

    assert error.value.code is DocumentIndexCode.SCHEMA_INCOMPATIBLE
    assert _sqlite_tables(engine) == before


def test_unavailable_fts5_fails_before_persistent_index_schema_mutation(tmp_path, monkeypatch) -> None:
    engine = create_engine_for_path(tmp_path / "no-fts.db")

    def unavailable(_connection) -> None:
        raise DocumentIndexError(DocumentIndexCode.FTS_UNAVAILABLE)

    monkeypatch.setattr("stock_mates.storage.db._verify_fts5_available", unavailable)

    with pytest.raises(DocumentIndexError) as error:
        init_database(engine)

    assert error.value.code is DocumentIndexCode.FTS_UNAVAILABLE
    assert not ({"document_chunk", "document_chunk_fts", "document_index_build"} & _sqlite_tables(engine))


def test_missing_fts_shadow_table_is_an_incompatible_partial_schema(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "partial-fts.db")
    init_database(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE document_chunk_fts_docsize")
    before = _sqlite_tables(engine)

    with pytest.raises(DocumentIndexError) as error:
        init_database(engine)

    assert error.value.code is DocumentIndexCode.SCHEMA_INCOMPATIBLE
    assert _sqlite_tables(engine) == before














def test_build_contract_rejects_unknown_schema_version() -> None:
    snapshot = _snapshot()
    build = build_document_index_metadata(
        _chunks(snapshot),
        snapshots=(snapshot,),
        sqlite_version="3.49.1",
    )
    forged = DocumentIndexBuild.model_construct(
        **{**build.model_dump(), "schema_version": "document-index-build.v9"}
    )

    with pytest.raises(DocumentIndexError) as error:
        verify_document_index_build(forged, _chunks(snapshot), snapshots=(snapshot,))

    assert error.value.code is DocumentIndexCode.UNKNOWN_BUILD_VERSION
