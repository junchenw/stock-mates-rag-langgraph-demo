from __future__ import annotations

import re


def _write_characterization_database(path):
    import hashlib
    import sqlite3

    from test_structural_corpus_materialization import _application_v3_fixture

    from stock_mates.storage.application_document_index_v3 import (
        ApplicationDocumentIndexV3Repository,
    )

    inputs, document, build, chunks = _application_v3_fixture()
    snapshot = inputs.snapshots[0]
    metadata = inputs.filings[0]
    connection = sqlite3.connect(path)
    repository = ApplicationDocumentIndexV3Repository(connection)
    repository.initialize_schema()
    repository.publish(
        build=build,
        structural_documents=(document,),
        chunks=chunks,
        route_bindings=(),
    )
    connection.execute(
        "CREATE TABLE document_snapshot ("
        "snapshot_id TEXT PRIMARY KEY, schema_version TEXT, source_id TEXT, "
        "document_id TEXT, source_version_id TEXT, subject_id TEXT, "
        "subject_type TEXT, published_at_utc TEXT, captured_at_utc TEXT, "
        "media_type TEXT, source_url TEXT, content TEXT, content_digest TEXT, "
        "policy_schema_version TEXT, policy_id TEXT, policy_review_version TEXT, "
        "policy_review_status TEXT, policy_storage TEXT, policy_internal_analysis TEXT, "
        "policy_derived_report_text TEXT, policy_raw_redistribution TEXT, "
        "policy_outbound_export TEXT, snapshot_digest TEXT)"
    )
    connection.execute(
        "INSERT INTO document_snapshot VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            snapshot.snapshot_id,
            snapshot.schema_version,
            snapshot.source_id,
            snapshot.document_id,
            snapshot.source_version_id,
            snapshot.subject_id,
            snapshot.subject_type,
            snapshot.published_at,
            snapshot.captured_at,
            snapshot.media_type,
            snapshot.source_url,
            snapshot.content,
            snapshot.content_digest,
            snapshot.source_policy.schema_version,
            snapshot.source_policy.policy_id,
            snapshot.source_policy.policy_review_version,
            snapshot.source_policy.policy_review_status.value,
            snapshot.source_policy.storage.value,
            snapshot.source_policy.internal_analysis.value,
            snapshot.source_policy.derived_report_text.value,
            snapshot.source_policy.raw_redistribution.value,
            snapshot.source_policy.outbound_export.value,
            snapshot.snapshot_digest,
        ),
    )
    connection.execute(
        "CREATE TABLE sec_primary_filing_v2 ("
        "snapshot_id TEXT PRIMARY KEY, schema_version TEXT, metadata_id TEXT, "
        "snapshot_digest TEXT, cik TEXT, accession TEXT, form TEXT, filing_date TEXT, "
        "report_date TEXT, acceptance_time TEXT, primary_document TEXT, "
        "media_type TEXT, metadata_digest TEXT)"
    )
    connection.execute(
        "INSERT INTO sec_primary_filing_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            metadata.snapshot_id,
            metadata.schema_version,
            metadata.metadata_id,
            metadata.snapshot_digest,
            metadata.cik,
            metadata.accession,
            metadata.form,
            metadata.filing_date,
            metadata.report_date,
            metadata.acceptance_time,
            metadata.primary_document,
            metadata.media_type,
            metadata.metadata_digest,
        ),
    )
    connection.commit()
    connection.close()
    database_bytes = path.read_bytes()
    return build, snapshot, chunks, hashlib.sha256(database_bytes).hexdigest()


def _workload(*, form: str, source_bytes: int, body_bytes: tuple[int, ...]):
    from stock_mates.research.whole_filing_characterization import (
        WholeFilingChunkWorkloadV1,
        WholeFilingWorkloadV1,
    )

    accession_suffix = "3" if form == "10-K" else "4"
    return WholeFilingWorkloadV1(
        snapshot_id=("1" if form == "10-K" else "2") * 64,
        snapshot_digest=("3" if form == "10-K" else "4") * 64,
        structural_document_digest=("5" if form == "10-K" else "6") * 64,
        accession=f"0000999001-26-0000{accession_suffix}3",
        form=form,
        source_utf8_bytes=source_bytes,
        normalized_utf8_bytes=source_bytes - 100,
        admissible_utf8_bytes=sum(body_bytes),
        section_count=2,
        block_count=len(body_bytes),
        chunks=tuple(
            WholeFilingChunkWorkloadV1(
                chunk_id=f"{ordinal + 7:x}" * 64,
                chunk_ordinal=ordinal,
                section_id=f"section-{ordinal}",
                body_utf8_bytes=size,
                context_utf8_bytes=100,
            )
            for ordinal, size in enumerate(body_bytes)
        ),
    )


def test_characterization_uses_all_exact_form_workloads_and_power_of_two_envelopes() -> None:
    from stock_mates.research.whole_filing_characterization import (
        characterize_whole_filing_workloads,
        verify_filing_summary_characterization_route_contract,
    )

    result = characterize_whole_filing_workloads(
        database_sha256="a" * 64,
        build_id="b" * 64,
        build_digest="c" * 64,
        workloads=(
            _workload(form="10-K", source_bytes=9_000, body_bytes=(2_900, 2_100)),
            _workload(form="10-Q", source_bytes=4_096, body_bytes=(1_000,)),
        ),
    )

    assert result.case_count == 2
    assert result.filing_route_plan_digests == tuple(
        plan.plan_digest
        for plan in verify_filing_summary_characterization_route_contract()
    )
    assert result.form_counts == {"10-K": 1, "10-Q": 1}
    assert result.observed_maxima.source_utf8_bytes == 9_000
    assert result.observed_maxima.admissible_utf8_bytes == 5_000
    assert result.observed_maxima.chunk_payload_utf8_bytes == 3_000
    assert result.observed_maxima.filing_payload_utf8_bytes == 5_200
    assert result.coverage_ceilings.source_utf8_bytes == 16_384
    assert result.coverage_ceilings.admissible_utf8_bytes == 8_192
    assert result.coverage_ceilings.chunk_payload_utf8_bytes == 4_096
    assert result.coverage_ceilings.filing_payload_utf8_bytes == 8_192
    assert [profile.model_dump() for profile in result.candidate_batch_profiles] == [
        {
            "batch_input_utf8_bytes": 4_096,
            "max_batch_count": 2,
            "max_map_calls": 2,
        },
        {
            "batch_input_utf8_bytes": 8_192,
            "max_batch_count": 1,
            "max_map_calls": 1,
        },
    ]
    assert result.max_repair_calls == 1
    assert result.coverage_decision == "go_to_qr02b_complete_coverage"
    assert result.summary_execution_decision == "insufficient_evidence"
    assert result.missing_summary_execution_constraints == (
        "batch_input_ceiling",
        "reduction_fan_in",
        "intermediate_output_ceiling",
        "final_output_ceiling",
    )
    assert re.fullmatch(r"[0-9a-f]{64}", result.result_digest)




def test_characterization_requires_both_supported_forms() -> None:
    import pytest

    from stock_mates.research.whole_filing_characterization import (
        characterize_whole_filing_workloads,
    )

    with pytest.raises(ValueError, match="whole_filing_cohort_invalid"):
        characterize_whole_filing_workloads(
            database_sha256="a" * 64,
            build_id="b" * 64,
            build_digest="c" * 64,
            workloads=(
                _workload(
                    form="10-K", source_bytes=9_000, body_bytes=(2_900, 2_100)
                ),
            ),
        )


def test_database_loader_is_immutable_query_only_and_returns_sanitized_workload(
    tmp_path,
) -> None:
    from stock_mates.research.whole_filing_characterization import (
        load_whole_filing_workloads_from_database,
    )

    database = tmp_path / "application-v3.sqlite3"
    build, snapshot, chunks, database_sha256 = _write_characterization_database(
        database
    )
    before = database.read_bytes()

    workloads = load_whole_filing_workloads_from_database(
        database_path=database,
        expected_database_sha256=database_sha256,
        expected_build_id=build.build_id,
        expected_build_digest=build.build_digest,
    )

    assert database.read_bytes() == before
    assert len(workloads) == 1
    workload = workloads[0]
    assert workload.snapshot_id == snapshot.snapshot_id
    assert workload.form == "10-K"
    assert workload.source_utf8_bytes == len(snapshot.content.encode("utf-8"))
    assert workload.admissible_utf8_bytes == sum(
        len(chunk.body.encode("utf-8")) for chunk in chunks
    )
    assert workload.chunks[0].model_dump().keys() == {
        "schema_version",
        "chunk_id",
        "chunk_ordinal",
        "section_id",
        "body_utf8_bytes",
        "context_utf8_bytes",
    }


def test_database_loader_can_return_one_immutable_verified_corpus_for_calibration(
    tmp_path,
) -> None:
    from stock_mates.research.whole_filing_characterization import (
        WholeFilingVerifiedCorpusV1,
        load_whole_filing_workloads_from_database,
    )

    database = tmp_path / "application-v3.sqlite3"
    build, snapshot, chunks, database_sha256 = _write_characterization_database(
        database
    )
    before = database.read_bytes()

    corpus = load_whole_filing_workloads_from_database(
        database_path=database,
        expected_database_sha256=database_sha256,
        expected_build_id=build.build_id,
        expected_build_digest=build.build_digest,
        include_verified_corpus=True,
    )

    assert isinstance(corpus, WholeFilingVerifiedCorpusV1)
    assert corpus.build == build
    assert corpus.snapshots == (snapshot,)
    assert corpus.chunks == chunks
    assert corpus.workloads[0].snapshot_id == snapshot.snapshot_id
    assert database.read_bytes() == before


def test_database_loader_rejects_a_build_snapshot_without_filing_metadata(
    tmp_path,
) -> None:
    import hashlib
    import sqlite3

    import pytest

    from stock_mates.research.whole_filing_characterization import (
        load_whole_filing_workloads_from_database,
    )

    database = tmp_path / "application-v3.sqlite3"
    build, _snapshot, _chunks, _database_sha256 = _write_characterization_database(
        database
    )
    connection = sqlite3.connect(database)
    connection.execute("DELETE FROM sec_primary_filing_v2")
    connection.commit()
    connection.close()
    database_sha256 = hashlib.sha256(database.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="whole_filing_build_integrity_failed"):
        load_whole_filing_workloads_from_database(
            database_path=database,
            expected_database_sha256=database_sha256,
            expected_build_id=build.build_id,
            expected_build_digest=build.build_digest,
        )


def test_database_loader_rejects_the_wrong_database_digest_before_sqlite_read(
    tmp_path,
) -> None:
    import pytest

    from stock_mates.research.whole_filing_characterization import (
        load_whole_filing_workloads_from_database,
    )

    database = tmp_path / "not-a-database.sqlite3"
    database.write_bytes(b"private filing body")

    with pytest.raises(ValueError, match="whole_filing_database_digest_mismatch"):
        load_whole_filing_workloads_from_database(
            database_path=database,
            expected_database_sha256="0" * 64,
            expected_build_id="1" * 64,
            expected_build_digest="2" * 64,
        )


def test_database_loader_rejects_mutable_sqlite_sidecars(tmp_path) -> None:
    import pytest

    from stock_mates.research.whole_filing_characterization import (
        load_whole_filing_workloads_from_database,
    )

    database = tmp_path / "application-v3.sqlite3"
    build, _snapshot, _chunks, database_sha256 = _write_characterization_database(
        database
    )
    database.with_name(database.name + "-wal").write_bytes(b"pending")

    with pytest.raises(ValueError, match="whole_filing_database_sidecar_present"):
        load_whole_filing_workloads_from_database(
            database_path=database,
            expected_database_sha256=database_sha256,
            expected_build_id=build.build_id,
            expected_build_digest=build.build_digest,
        )


def test_characterization_is_bound_to_both_qr01_filing_summary_intents() -> None:
    from stock_mates.research.policy import (
        QuestionCapabilityV1,
        QuestionRouteDispositionV1,
        QuestionRouteReasonCodeV1,
    )
    from stock_mates.research.whole_filing_characterization import (
        verify_filing_summary_characterization_route_contract,
    )

    annual, quarterly = verify_filing_summary_characterization_route_contract()

    for plan in (annual, quarterly):
        assert plan.router_policy_id == "question-router-policy.v1"
        assert plan.disposition is QuestionRouteDispositionV1.READY
        assert plan.capabilities == (QuestionCapabilityV1.SEC_FILING_SUMMARY,)
        assert plan.reason_code is QuestionRouteReasonCodeV1.SEC_FILING_SUMMARY_SELECTED


def test_characterization_command_emits_only_sanitized_canonical_result(
    monkeypatch, tmp_path, capsys
) -> None:
    import json

    from stock_mates import whole_filing_characterization_command as command

    database = tmp_path / "private-filing-text.sqlite3"
    workloads = (
        _workload(form="10-K", source_bytes=9_000, body_bytes=(2_900, 2_100)),
        _workload(form="10-Q", source_bytes=4_096, body_bytes=(1_000,)),
    )
    monkeypatch.setattr(
        command,
        "load_whole_filing_workloads_from_database",
        lambda **_arguments: workloads,
    )

    assert command.main(
        [
            "characterize",
            "--database",
            str(database),
            "--expected-database-sha256",
            "a" * 64,
            "--expected-build-id",
            "b" * 64,
            "--expected-build-digest",
            "c" * 64,
        ]
    ) == 0

    output = capsys.readouterr()
    result = json.loads(output.out)
    assert output.err == ""
    assert result["coverage_decision"] == "go_to_qr02b_complete_coverage"
    assert result["summary_execution_decision"] == "insufficient_evidence"
    assert result["case_count"] == 2
    assert str(database) not in output.out
    assert "private-filing-text" not in output.out


def test_characterization_command_sanitizes_failures(
    monkeypatch, tmp_path, capsys
) -> None:
    from stock_mates import whole_filing_characterization_command as command

    database = tmp_path / "private-filing-text.sqlite3"

    def fail(**_arguments):
        raise ValueError("whole_filing_database_digest_mismatch")

    monkeypatch.setattr(
        command,
        "load_whole_filing_workloads_from_database",
        fail,
    )

    assert command.main(
        [
            "characterize",
            "--database",
            str(database),
            "--expected-database-sha256",
            "a" * 64,
            "--expected-build-id",
            "b" * 64,
            "--expected-build-digest",
            "c" * 64,
        ]
    ) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == '{"code":"whole_filing_database_digest_mismatch"}\n'
    assert str(database) not in output.err
