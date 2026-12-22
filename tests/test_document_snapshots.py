from __future__ import annotations

from datetime import datetime, timezone
import unicodedata

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

from stock_mates.retrieval import (
    DocumentIntegrityCode,
    DocumentIntegrityError,
    DocumentSnapshot,
    DocumentSourcePolicySnapshot,
    PolicyDecision,
    build_document_snapshot,
    build_static_registry,
    verify_document_snapshot,
)
from stock_mates.retrieval.documents import MAX_DOCUMENT_UTF8_BYTES
from stock_mates.storage.db import (
    DocumentStorageSchemaError,
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import DocumentSnapshotRow


CAPTURED_AT = datetime(2026, 7, 17, 1, 2, 3, tzinfo=timezone.utc)
PUBLISHED_AT = datetime(2026, 7, 16, 4, 5, 6, tzinfo=timezone.utc)


def _policy(*, storage: PolicyDecision = PolicyDecision.ALLOWED):
    return build_static_registry().source_policies[0].model_copy(update={"storage": storage})


def _snapshot(**updates) -> DocumentSnapshot:
    values = {
        "source_id": "fixture.documents",
        "document_id": "company/aapl/report",
        "source_version_id": "2026-07-16T04:05:06Z",
        "subject_id": "AAPL",
        "subject_type": "security",
        "published_at": PUBLISHED_AT,
        "captured_at": CAPTURED_AT,
        "media_type": "text/html",
        "source_url": "https://example.com/reports/aapl?format=html",
        "content": "<h1>Cafe\u0301</h1>\r\n<p>Research evidence.</p>",
        "source_policy": _policy(),
    }
    values.update(updates)
    return build_document_snapshot(**values)


def _repository(tmp_path):
    engine = create_engine_for_path(tmp_path / "documents.db")
    init_database(engine)
    session = create_session_factory(engine)()
    return engine, session, DocumentSnapshotRepository(session)


def test_builder_separates_identity_content_and_aggregate_digests() -> None:
    snapshot = _snapshot()
    same_identity_new_content = _snapshot(content="Different evidence")
    changed_metadata = _snapshot(published_at=datetime(2026, 7, 15, tzinfo=timezone.utc))

    assert snapshot.snapshot_id == same_identity_new_content.snapshot_id
    assert snapshot.content_digest != same_identity_new_content.content_digest
    assert snapshot.snapshot_digest != same_identity_new_content.snapshot_digest
    assert snapshot.snapshot_id == changed_metadata.snapshot_id
    assert snapshot.content_digest == changed_metadata.content_digest
    assert snapshot.snapshot_digest != changed_metadata.snapshot_digest


def test_snapshot_contracts_are_frozen_versioned_and_extra_forbidden() -> None:
    snapshot = _snapshot()
    with pytest.raises(Exception):
        snapshot.source_id = "changed"
    with pytest.raises(Exception):
        DocumentSnapshot(**snapshot.model_dump(), unexpected=True)
    with pytest.raises(Exception):
        DocumentSourcePolicySnapshot(**snapshot.source_policy.model_dump(), unexpected=True)


def test_builder_normalizes_unicode_and_line_endings_without_redaction() -> None:
    snapshot = _snapshot(
        media_type=" TEXT/PLAIN ",
        content="Cafe\u0301\r\nAuthorization: evidence text\rnext",
    )

    assert snapshot.content == "Caf\u00e9\nAuthorization: evidence text\nnext"
    assert "Authorization" in snapshot.content
    assert snapshot.media_type == "text/plain"


def test_snapshot_validation_does_not_classify_printable_ascii_per_character(monkeypatch):
    """Repeated native verification must not rediscover ASCII Unicode categories."""
    from stock_mates.retrieval import documents

    original = unicodedata.category
    classified_ascii = 0

    def category(character):
        nonlocal classified_ascii
        if " " <= character <= "~":
            classified_ascii += 1
        return original(character)

    monkeypatch.setattr(documents.unicodedata, "category", category)
    snapshot = _snapshot(content="Supported synthetic filing evidence. " * 1000)
    verify_document_snapshot(snapshot)
    assert classified_ascii == 0


@pytest.mark.parametrize("allow_text", [False, True])
def test_control_classifier_preserves_every_unicode_codepoint(allow_text):
    from stock_mates.retrieval.documents import _has_unsupported_controls

    allowed = {"\t", "\n"} if allow_text else set()
    for codepoint in range(0x110000):
        character = chr(codepoint)
        expected = character not in allowed and unicodedata.category(character) in {"Cc", "Cf", "Cs"}
        assert _has_unsupported_controls(character, allow_text=allow_text) == expected, hex(codepoint)


@pytest.mark.parametrize("character", ["\x01", "\x7f", "\x85", "\u200b", "\ufeff", "\ud800", "\udfff"])
def test_snapshot_control_after_printable_text_is_still_rejected(character):
    with pytest.raises(DocumentIntegrityError) as error:
        _snapshot(content="Supported synthetic evidence. " * 1000 + character)
    assert error.value.code is DocumentIntegrityCode.UNSAFE_CONTENT


@pytest.mark.parametrize("content", ["", "bad\x00text", "bad\x07text", "bad\u200btext"])
def test_builder_rejects_empty_or_unsupported_text(content: str) -> None:
    with pytest.raises(DocumentIntegrityError) as error:
        _snapshot(content=content)
    assert error.value.code is DocumentIntegrityCode.UNSAFE_CONTENT


def test_shared_document_byte_limit_is_sixteen_mebibytes() -> None:
    assert MAX_DOCUMENT_UTF8_BYTES == 16 * 1024 * 1024


def test_builder_and_verifier_enforce_canonical_utf8_byte_limit(monkeypatch) -> None:
    monkeypatch.setattr("stock_mates.retrieval.documents.MAX_DOCUMENT_UTF8_BYTES", 3)
    snapshot = _snapshot(content="e\u0301\r")

    assert snapshot.content == "\u00e9\n"
    verify_document_snapshot(snapshot)

    with pytest.raises(DocumentIntegrityError) as error:
        _snapshot(content="e\u0301\rx")
    assert error.value.code is DocumentIntegrityCode.UNSAFE_CONTENT

    monkeypatch.setattr("stock_mates.retrieval.documents.MAX_DOCUMENT_UTF8_BYTES", 2)
    with pytest.raises(DocumentIntegrityError) as error:
        verify_document_snapshot(snapshot)
    assert error.value.code is DocumentIntegrityCode.UNSAFE_CONTENT


@pytest.mark.parametrize("media_type", ["application/pdf", "text/markdown", "text/html; charset=utf-8"])
def test_builder_rejects_unsupported_media_types(media_type: str) -> None:
    with pytest.raises(DocumentIntegrityError) as error:
        _snapshot(media_type=media_type)
    assert error.value.code is DocumentIntegrityCode.UNSAFE_CONTENT


@pytest.mark.parametrize("media_type", ["application/xml", "text/xml"])
def test_builder_accepts_structured_xml_media_types(media_type: str) -> None:
    snapshot = _snapshot(
        media_type=media_type,
        content="<ownershipDocument><issuerCik>0000999001</issuerCik></ownershipDocument>",
    )

    assert snapshot.media_type == media_type
    verify_document_snapshot(snapshot)


@pytest.mark.parametrize(
    "url",
    [
        "file:///tmp/report",
        "https://user@example.com/report",
        "https://example.com/report#section",
        "https://localhost/report",
        "http://127.0.0.1/report",
        "https://example.com/report?api_key=secret",
        "https://example.com/report?value=Bearer%20secret",
        "https://example.com:invalid/report",
    ],
)
def test_builder_rejects_unsafe_source_urls_without_echoing_them(url: str) -> None:
    with pytest.raises(DocumentIntegrityError) as error:
        _snapshot(source_url=url)
    assert error.value.code is DocumentIntegrityCode.STRUCTURE_MISMATCH
    assert url not in str(error.value)


def test_policy_snapshot_is_copied_from_validated_source_policy() -> None:
    policy = _policy()
    snapshot = _snapshot(source_policy=policy)

    assert snapshot.source_policy.policy_id == policy.policy_id
    assert snapshot.source_policy.policy_review_version == policy.policy_review_version
    assert snapshot.source_policy.policy_review_status == policy.policy_review_status
    assert snapshot.source_policy.storage is PolicyDecision.ALLOWED
    assert snapshot.source_policy.internal_analysis == policy.internal_analysis
    assert snapshot.source_policy.derived_report_text == policy.derived_report_text
    assert snapshot.source_policy.raw_redistribution == policy.raw_redistribution
    assert snapshot.source_policy.outbound_export == policy.outbound_export


def test_repository_rejects_non_allowed_storage_policy(tmp_path) -> None:
    _, session, repository = _repository(tmp_path)
    for decision in (
        PolicyDecision.PROHIBITED,
        PolicyDecision.UNKNOWN,
        PolicyDecision.REQUIRES_REVIEW,
    ):
        with pytest.raises(DocumentIntegrityError) as error:
            repository.save(_snapshot(source_policy=_policy(storage=decision)))
        assert error.value.code is DocumentIntegrityCode.POLICY_BLOCKED
    assert session.scalar(select(func.count()).select_from(DocumentSnapshotRow)) == 0


def test_repository_round_trip_reconstructs_exact_canonical_snapshot(tmp_path) -> None:
    _, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save(snapshot)
    session.commit()
    session.expire_all()

    loaded = repository.load(snapshot.snapshot_id)

    assert loaded == snapshot
    assert loaded.model_dump_json() == snapshot.model_dump_json()
    verify_document_snapshot(loaded)


def test_duplicate_snapshot_id_never_updates_or_silently_succeeds(tmp_path) -> None:
    _, session, repository = _repository(tmp_path)
    original = _snapshot()
    repository.save(original)
    session.commit()

    conflicting = _snapshot(content="Conflicting content")
    with pytest.raises(DocumentIntegrityError) as error:
        repository.save(conflicting)
    assert error.value.code is DocumentIntegrityCode.DUPLICATE_SNAPSHOT
    session.rollback()
    assert repository.load(original.snapshot_id) == original


def test_save_or_verify_exact_reuses_identical_snapshot(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    first = repository.save_or_verify_exact(snapshot)
    session.commit()
    reused = repository.save_or_verify_exact(snapshot)
    assert first == snapshot
    assert reused == snapshot
    assert (
        session.scalar(select(func.count()).select_from(DocumentSnapshotRow)) == 1
    )
    session.close()
    engine.dispose()


def test_save_or_verify_exact_fresh_session_reuses_identical_snapshot(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save_or_verify_exact(snapshot)
    session.commit()
    session.close()

    session = create_session_factory(engine)()
    repository = DocumentSnapshotRepository(session)
    reused = repository.save_or_verify_exact(snapshot)
    assert reused == snapshot
    session.close()
    engine.dispose()


def test_save_or_verify_exact_rejects_unequal_same_identity(tmp_path) -> None:
    _, session, repository = _repository(tmp_path)
    original = _snapshot()
    repository.save_or_verify_exact(original)
    session.commit()

    conflicting = _snapshot(content="Conflicting content")
    with pytest.raises(DocumentIntegrityError) as error:
        repository.save_or_verify_exact(conflicting)
    assert error.value.code is DocumentIntegrityCode.DIGEST_MISMATCH
    session.rollback()
    assert repository.load(original.snapshot_id) == original


def test_save_or_verify_exact_rollback_leaves_no_partial_row(tmp_path) -> None:
    _, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save_or_verify_exact(snapshot)
    assert (
        session.scalar(select(func.count()).select_from(DocumentSnapshotRow)) == 1
    )
    session.rollback()
    assert (
        session.scalar(select(func.count()).select_from(DocumentSnapshotRow)) == 0
    )


def test_database_enforces_duplicate_when_repository_precheck_is_bypassed(tmp_path, monkeypatch) -> None:
    _, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save(snapshot)
    session.commit()
    monkeypatch.setattr(session, "scalar", lambda statement: None)

    with pytest.raises(DocumentIntegrityError) as error:
        repository.save(snapshot)

    assert error.value.code is DocumentIntegrityCode.DUPLICATE_SNAPSHOT
    session.rollback()


def test_database_enforces_unique_structured_source_identity(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save(snapshot)
    session.commit()

    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.exec_driver_sql(
                """
                INSERT INTO document_snapshot (
                    snapshot_id, schema_version, source_id, document_id, source_version_id,
                    subject_id, subject_type, published_at_utc, captured_at_utc, media_type,
                    source_url, content, content_digest, policy_schema_version, policy_id,
                    policy_review_version, policy_review_status, policy_storage,
                    policy_internal_analysis, policy_derived_report_text,
                    policy_raw_redistribution, policy_outbound_export, snapshot_digest
                )
                SELECT ?, schema_version, source_id, document_id, source_version_id,
                    subject_id, subject_type, published_at_utc, captured_at_utc, media_type,
                    source_url, content, content_digest, policy_schema_version, policy_id,
                    policy_review_version, policy_review_status, policy_storage,
                    policy_internal_analysis, policy_derived_report_text,
                    policy_raw_redistribution, policy_outbound_export, snapshot_digest
                FROM document_snapshot WHERE snapshot_id = ?
                """,
                ("f" * 64, snapshot.snapshot_id),
            )


def test_failed_flush_leaves_no_partial_row_and_session_is_reusable_after_rollback(
    tmp_path, monkeypatch
) -> None:
    _, session, repository = _repository(tmp_path)
    first = _snapshot()
    repository.save(first)
    session.commit()
    monkeypatch.setattr(session, "scalar", lambda statement: None)
    with pytest.raises(DocumentIntegrityError):
        repository.save(first)
    session.rollback()
    monkeypatch.undo()

    second = _snapshot(source_version_id="v2")
    repository.save(second)
    session.commit()

    assert session.scalar(select(func.count()).select_from(DocumentSnapshotRow)) == 2
    assert repository.load(second.snapshot_id) == second


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        ("content", "tampered", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("source_id", "other.source", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("document_id", "other/document", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("source_version_id", "other-version", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("subject_id", "MSFT", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("subject_type", "company", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("published_at_utc", "2026-07-15T00:00:00.000000Z", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("captured_at_utc", "2026-07-18T00:00:00.000000Z", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("media_type", "text/plain", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("source_url", "https://example.com/other", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("content_digest", "0" * 64, DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_id", "other.policy", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_review_version", "v999", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_review_status", "in_review", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_storage", "prohibited", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_internal_analysis", "prohibited", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_derived_report_text", "prohibited", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_raw_redistribution", "allowed", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("policy_outbound_export", "allowed", DocumentIntegrityCode.DIGEST_MISMATCH),
        ("snapshot_digest", "f" * 64, DocumentIntegrityCode.DIGEST_MISMATCH),
    ],
)
def test_repository_rejects_tampered_database_rows(tmp_path, column, value, expected) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save(snapshot)
    session.commit()
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f'UPDATE "document_snapshot" SET "{column}" = ? WHERE snapshot_id = ?',
            (value, snapshot.snapshot_id),
        )
    session.expire_all()

    with pytest.raises(DocumentIntegrityError) as error:
        repository.load(snapshot.snapshot_id)
    assert error.value.code is expected


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        ("schema_version", "document-snapshot.v2", DocumentIntegrityCode.UNKNOWN_SNAPSHOT_VERSION),
        (
            "policy_schema_version",
            "document-source-policy.v2",
            DocumentIntegrityCode.UNKNOWN_POLICY_SNAPSHOT_VERSION,
        ),
    ],
)
def test_repository_rejects_unsupported_stored_versions(tmp_path, column, value, expected) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save(snapshot)
    session.commit()
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f'UPDATE "document_snapshot" SET "{column}" = ? WHERE snapshot_id = ?',
            (value, snapshot.snapshot_id),
        )
    session.expire_all()

    with pytest.raises(DocumentIntegrityError) as error:
        repository.load(snapshot.snapshot_id)
    assert error.value.code is expected


@pytest.mark.parametrize(
    "decision",
    ["prohibited", "unknown", "requires_review"],
)
def test_repository_rejects_tampered_allowed_policy_decision(tmp_path, decision) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save(snapshot)
    session.commit()
    with engine.begin() as connection:
        connection.exec_driver_sql(
            'UPDATE "document_snapshot" SET "policy_storage" = ? WHERE snapshot_id = ?',
            (decision, snapshot.snapshot_id),
        )
    session.expire_all()

    with pytest.raises(DocumentIntegrityError) as error:
        repository.load(snapshot.snapshot_id)
    assert error.value.code is DocumentIntegrityCode.DIGEST_MISMATCH


def test_caller_rollback_removes_uncommitted_snapshot(tmp_path) -> None:
    _, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    repository.save(snapshot)
    session.rollback()

    with pytest.raises(DocumentIntegrityError) as error:
        repository.load(snapshot.snapshot_id)
    assert error.value.code is DocumentIntegrityCode.SNAPSHOT_NOT_FOUND


def test_init_database_accepts_exact_document_v1_schema(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "documents.db")
    init_database(engine)
    init_database(engine)


def test_init_database_rejects_additional_document_column_without_mutation(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "documents.db")
    init_database(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql('ALTER TABLE "document_snapshot" ADD COLUMN "unexpected" TEXT')

    with pytest.raises(DocumentStorageSchemaError) as error:
        init_database(engine)
    assert str(error.value) == "Document snapshot storage schema is incompatible."
    with engine.connect() as connection:
        columns = [row[1] for row in connection.exec_driver_sql('PRAGMA table_info("document_snapshot")')]
    assert columns.count("unexpected") == 1


def test_incomplete_document_table_blocks_general_schema_creation(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "documents.db")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            'CREATE TABLE "document_snapshot" ("snapshot_id" VARCHAR(64) PRIMARY KEY)'
        )

    with pytest.raises(DocumentStorageSchemaError):
        init_database(engine)

    assert inspect(engine).get_table_names() == ["document_snapshot"]


def test_public_retrieval_api_exports_document_contracts() -> None:
    import stock_mates.retrieval as retrieval

    assert retrieval.DocumentSnapshot is DocumentSnapshot
    assert retrieval.DocumentSourcePolicySnapshot is DocumentSourcePolicySnapshot
    assert retrieval.build_document_snapshot is build_document_snapshot
    assert retrieval.verify_document_snapshot is verify_document_snapshot
