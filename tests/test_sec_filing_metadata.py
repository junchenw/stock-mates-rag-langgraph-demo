from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, inspect, select, text

from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_filing_metadata import SecFilingMetadataCode, SecFilingMetadataError
from tests.support_sec_filing_metadata import build_sec_filing_metadata
from stock_mates.storage.db import (
    DocumentStorageSchemaError,
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.models import SecFilingMetadataRow
from stock_mates.storage.sec_filing_metadata import SecFilingMetadataRepository


def _policy():
    return next(
        policy
        for policy in build_static_registry().source_policies
        if policy.policy_id == "sec-edgar.public-data"
    )


def _filing(**updates: object) -> SecFiling:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "cik": "0000999001",
        "form_type": "10-Q",
        "accession_number": "0000999001-26-000004",
        "filing_date": date(2026, 5, 2),
        "report_date": date(2026, 3, 28),
        "acceptance_datetime": datetime(2026, 5, 2, 10, 30, tzinfo=timezone.utc),
        "primary_document": "a10q.htm",
        "metadata": ProviderMetadata(provider="sec_edgar", source="mutable fixture"),
    }
    values.update(updates)
    return SecFiling(**values)


def _snapshot(**updates: object):
    values: dict[str, object] = {
        "source_id": "sec-edgar",
        "subject_type": "cik",
        "subject_id": "0000999001",
        "document_id": "sec-edgar:0000999001:0000999001-26-000004:10-q:primary",
        "source_version_id": "0000999001-26-000004",
        "published_at": datetime(2026, 5, 2, 10, 30, tzinfo=timezone.utc),
        "captured_at": datetime(2026, 7, 17, tzinfo=timezone.utc),
        "media_type": "text/html",
        "source_url": (
            "https://www.sec.gov/Archives/edgar/data/999001/"
            "000099900126000004/a10q.htm"
        ),
        "content": "<html><body>Quarterly narrative.</body></html>",
        "source_policy": _policy(),
    }
    values.update(updates)
    return build_document_snapshot(**values)


def _repository(tmp_path):
    engine = create_engine_for_path(tmp_path / "sec-filing-metadata.db")
    init_database(engine)
    session = create_session_factory(engine)()
    return engine, session, SecFilingMetadataRepository(session)


def test_metadata_binds_exact_filing_identity_without_provider_metadata() -> None:
    snapshot = _snapshot()
    metadata = build_sec_filing_metadata(snapshot=snapshot, filing=_filing())

    assert metadata.schema_version == "sec-filing-metadata.v1"
    assert metadata.snapshot_id == snapshot.snapshot_id
    assert metadata.snapshot_digest == snapshot.snapshot_digest
    assert metadata.cik == "0000999001"
    assert metadata.accession == "0000999001-26-000004"
    assert metadata.form == "10-Q"
    assert metadata.filing_date == "2026-05-02"
    assert metadata.report_date == "2026-03-28"
    assert metadata.acceptance_time == "2026-05-02T10:30:00.000000Z"
    assert metadata.primary_document == "a10q.htm"
    assert metadata.symbol_alias == "AAPL"
    assert "metadata" not in type(metadata).model_fields


def test_symbol_alias_does_not_participate_in_immutable_identity() -> None:
    snapshot = _snapshot()
    first = build_sec_filing_metadata(snapshot=snapshot, filing=_filing(symbol="AAPL"))
    renamed = build_sec_filing_metadata(snapshot=snapshot, filing=_filing(symbol="APPL"))

    assert first.metadata_id == renamed.metadata_id == snapshot.snapshot_id
    assert first.metadata_digest != renamed.metadata_digest


@pytest.mark.parametrize(
    "filing",
    [
        _filing(cik="0000999002"),
        _filing(accession_number="0000999001-26-999999"),
        _filing(form_type="10-K"),
        _filing(report_date=None),
        _filing(acceptance_datetime=None),
        _filing(primary_document="other.htm"),
    ],
)
def test_metadata_builder_rejects_filing_snapshot_mismatch(filing: SecFiling) -> None:
    with pytest.raises(SecFilingMetadataError) as error:
        build_sec_filing_metadata(snapshot=_snapshot(), filing=filing)

    assert error.value.code is SecFilingMetadataCode.STRUCTURE_MISMATCH


def test_repository_rejects_orphan_metadata(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    metadata = build_sec_filing_metadata(snapshot=_snapshot(), filing=_filing())

    with pytest.raises(SecFilingMetadataError) as error:
        repository.save(metadata)

    assert error.value.code is SecFilingMetadataCode.SNAPSHOT_NOT_FOUND
    session.close()
    engine.dispose()


def test_repository_round_trip_rejects_duplicate_and_preserves_rollback(tmp_path) -> None:
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository

    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    metadata = build_sec_filing_metadata(snapshot=snapshot, filing=_filing())
    DocumentSnapshotRepository(session).save(snapshot)
    repository.save(metadata)

    assert repository.load(snapshot.snapshot_id) == metadata
    assert session.scalar(select(func.count()).select_from(SecFilingMetadataRow)) == 1
    with pytest.raises(SecFilingMetadataError) as error:
        repository.save(metadata)
    assert error.value.code is SecFilingMetadataCode.DUPLICATE_METADATA

    session.rollback()
    assert session.scalar(select(func.count()).select_from(SecFilingMetadataRow)) == 0
    session.close()
    engine.dispose()


def test_repository_rejects_snapshot_digest_mismatch(tmp_path) -> None:
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository

    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    metadata = build_sec_filing_metadata(snapshot=snapshot, filing=_filing())
    DocumentSnapshotRepository(session).save(snapshot)
    forged = metadata.model_copy(update={"snapshot_digest": "0" * 64})

    with pytest.raises(SecFilingMetadataError) as error:
        repository.save(forged)

    assert error.value.code is SecFilingMetadataCode.DIGEST_MISMATCH
    session.close()
    engine.dispose()


def test_partial_metadata_schema_fails_closed_without_mutation(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "partial-sec-metadata.db")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE sec_filing_metadata (snapshot_id VARCHAR(64))"))

    with pytest.raises(DocumentStorageSchemaError):
        init_database(engine)

    assert [
        column["name"] for column in inspect(engine).get_columns("sec_filing_metadata")
    ] == ["snapshot_id"]
    engine.dispose()


def test_symbol_resolves_to_the_cik_of_its_newest_stored_filing(tmp_path) -> None:
    from stock_mates.research.resolve import resolve_symbol_to_cik
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository

    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    DocumentSnapshotRepository(session).save(snapshot)
    repository.save(build_sec_filing_metadata(snapshot=snapshot, filing=_filing()))
    session.commit()

    assert resolve_symbol_to_cik(session, " aapl ") == "0000999001"
    session.close()
    engine.dispose()
