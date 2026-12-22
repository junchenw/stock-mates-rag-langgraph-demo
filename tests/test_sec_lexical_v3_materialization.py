from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from stock_mates.grounded_research.corpus_admission import (
    admit_corpus,
    build_admission_plan,
    canonical_digest,
    freeze_admission_plan,
    verify_admission,
)
import sqlite3
import threading

import stock_mates.sec_lexical_materialization as lexical_module
import stock_mates.sec_lexical_v3_materialization as materialization_module
from stock_mates.config import Settings
from stock_mates.research.canonical import canonical_json_bytes_v1
from stock_mates.research.sec_freshness_preflight import (
    LocalReadinessV1,
    OfficialMetadataV1,
    PreflightRequestV1,
    resolve_sec_freshness,
)
from stock_mates.sec_lexical_v3_materialization import (
    ApplicationV3MaterializationError,
    application_v3_readiness,
    materialize_application_v3,
    verify_application_v3,
)
from stock_mates.sec_lexical_v3_retention import (
    LOG_NAME,
    RetentionError,
    apply_retention,
    plan_retention,
)
from stock_mates.storage.db import create_engine_for_path, init_database
from stock_mates.sec_lexical_v3_materialization_command import main


@pytest.fixture(autouse=True)
def _no_local_settings(monkeypatch):
    # The command loads settings for retention; tests never read developer settings files.
    monkeypatch.setattr(
        "stock_mates.sec_lexical_v3_materialization_command.load_settings",
        lambda: Settings(_env_file=None),
    )


def _json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _filing(index: int, *, variant: bytes = b"") -> tuple[str, str, bytes, dict[str, str]]:
    accession = f"0000999001-26-{index:06d}"
    content = (
        b"<html><body><h1>Item 1A. Risk Factors</h1>"
        b"<p>Supply constraints increased operating risk.</p>"
        + (b"<p>Filing %d adds a new disclosure.</p>" % index if index > 1 else b"")
        + variant
        + b"</body></html>"
    )
    row = {
        "accessionNumber": accession,
        "filingDate": "2026-01-30" if index == 1 else f"2026-0{index}-28",
        "reportDate": "2025-12-27",
        "acceptanceDateTime": (
            "2026-01-30T21:00:00.000Z" if index == 1 else f"2026-0{index}-28T21:00:00.000Z"
        ),
        "form": "10-K",
        "primaryDocument": "annual.htm",
        "items": "",
    }
    return accession, "annual.htm", content, row


def _admitted_corpus(
    root: Path, *, count: int = 1, run_id: str = "run-1", variant: bytes = b""
) -> tuple[str, str, str]:
    artifacts = []
    requested = []
    filings = []
    recent: dict[str, list[str]] = {}
    for index in range(1, count + 1):
        accession, filename, content, row = _filing(
            index, variant=variant if index == 1 else b"")
        digest = hashlib.sha256(content).hexdigest()
        relative = f"authoritative/blobs/sha256/{digest[:2]}/{digest}"
        blob = root / relative
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(content)
        url = (
            "https://www.sec.gov/Archives/edgar/data/999001/"
            f"{accession.replace('-', '')}/{filename}"
        )
        artifacts.append({
            "source_url": url,
            "relative_path": relative,
            "sha256": digest,
            "byte_count": len(content),
            "media_type": "text/html",
            "acquired_at": "2026-08-02T00:00:00+00:00",
            "artifact_role": f"issuers/CIK0000999001/filings/{accession}/primary/{filename}",
        })
        requested.append({"source_url": url, "attempt": 1, "status_code": 200})
        filings.append({
            "accession": accession,
            "form": "10-K",
            "filing_date": row["filingDate"],
            "primary_document": filename,
        })
        for key, value in row.items():
            recent.setdefault(key, []).append(value)
    submissions = {"cik": "0000999001", "filings": {"recent": recent}}
    submissions_bytes = json.dumps(submissions, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    submissions_digest = hashlib.sha256(submissions_bytes).hexdigest()
    submissions_relative = (
        f"authoritative/blobs/sha256/{submissions_digest[:2]}/{submissions_digest}"
    )
    submissions_path = root / submissions_relative
    submissions_path.parent.mkdir(parents=True, exist_ok=True)
    submissions_path.write_bytes(submissions_bytes)
    artifacts.append({
        "source_url": "https://data.sec.gov/submissions/CIK0000999001.json",
        "relative_path": submissions_relative,
        "sha256": submissions_digest,
        "byte_count": len(submissions_bytes),
        "media_type": "application/json",
        "acquired_at": "2026-08-02T00:00:00+00:00",
        "artifact_role": "issuers/CIK0000999001/submissions",
    })
    _json(
        root / "operations/inventory-v1.json",
        {"schema_version": "sec-corpus-inventory.v1", "artifacts": artifacts},
    )
    receipt = f"operations/receipts/{run_id}.json"
    _json(
        root / receipt,
        {
            "schema_version": "sec-corpus-acquisition-receipt.v1",
            "run_id": run_id,
            "source_policy_id": "sec-edgar.public-data",
            "symbols": ["AAPL"],
            "max_filings_per_company": count,
            "date_from": None,
            "date_to": None,
            "include_all_forms": False,
            "downloaded": count,
            "reused": 0,
            "failed": 0,
            "requests": [
                *requested,
                {
                    "symbol": "AAPL",
                    "cik": "0000999001",
                    "company_name": "Apple Inc.",
                    "selected_filings": count,
                    "filings": filings,
                    "status": "complete",
                },
            ],
        },
    )
    plan = build_admission_plan(
        corpus_root=root,
        receipt_paths=(receipt,),
        issuer_ciks=("0000999001",),
        date_from=date(2025, 1, 1),
        date_to=date(2026, 12, 31),
    )
    plan_digest = canonical_digest(plan)
    plan_path = freeze_admission_plan(root, plan, expected_plan_digest=plan_digest)
    relative_plan = plan_path.relative_to(root).as_posix()
    result = admit_corpus(
        root, plan_relative_path=relative_plan, expected_plan_digest=plan_digest
    )
    verified = verify_admission(
        root, plan_relative_path=relative_plan, expected_plan_digest=plan_digest
    )
    assert verified.manifest_digest == result.manifest_digest
    return relative_plan, plan_digest, result.manifest_digest


def test_materialize_and_verify_create_only_application_v3(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    destination_parent = tmp_path / "external"
    destination_parent.mkdir()
    plan, plan_digest, manifest_digest = _admitted_corpus(corpus)

    first = materialize_application_v3(
        corpus_root=corpus,
        plan_relative_path=plan,
        expected_plan_digest=plan_digest,
        expected_admission_manifest_digest=manifest_digest,
        output_parent=destination_parent,
        forms=frozenset({"10-K"}),
    )
    assert first.directory.parent == destination_parent
    assert first.directory.name == first.receipt_digest
    assert first.receipt.document_count == 1
    assert len(first.receipt.build_id) == 64

    verified = verify_application_v3(
        directory=first.directory,
        expected_receipt_digest=first.receipt_digest,
    )
    assert verified.build_id == first.receipt.build_id

    again = materialize_application_v3(
        corpus_root=corpus,
        plan_relative_path=plan,
        expected_plan_digest=plan_digest,
        expected_admission_manifest_digest=manifest_digest,
        output_parent=destination_parent,
        forms=frozenset({"10-K"}),
    )
    assert again.reused is True
    assert again.directory == first.directory
    assert _build_directories(destination_parent) == [first.directory.name]


def test_command_materialize_and_verify_round_trip(tmp_path: Path, capsys) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    destination_parent = tmp_path / "external"
    destination_parent.mkdir()
    plan, plan_digest, manifest_digest = _admitted_corpus(corpus)

    assert (
        main(
            [
                "materialize",
                "--corpus-root",
                str(corpus),
                "--plan",
                plan,
                "--expected-plan-digest",
                plan_digest,
                "--expected-admission-manifest-digest",
                manifest_digest,
                "--destination-parent",
                str(destination_parent),
                "--forms",
                "10-K",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "materialized"
    # Retention needs no report receipts or Library database (#1013); one build is kept.
    assert payload["retention"]["status"] == "applied" and payload["retention"]["removed"] == []
    assert payload["storage"]["database_bytes"] > 0
    assert (
        main(
            [
                "verify",
                "--directory",
                payload["directory"],
                "--expected-receipt-digest",
                payload["receipt_digest"],
            ]
        )
        == 0
    )
    verified = json.loads(capsys.readouterr().out)
    assert verified["status"] == "verified"
    assert verified["build_id"] == payload["build_id"]


def test_invalid_forms_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ApplicationV3MaterializationError) as error:
        materialize_application_v3(
            corpus_root=tmp_path,
            plan_relative_path="derived/grounded-research/gr-01a/plans/x.json",
            expected_plan_digest="0" * 64,
            expected_admission_manifest_digest="1" * 64,
            output_parent=tmp_path,
            forms=frozenset({"10-K/A"}),
        )
    assert error.value.code == "forms_invalid"


def test_command_sanitizes_admission_input_failures(tmp_path: Path, capsys) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    destination_parent = tmp_path / "external"
    destination_parent.mkdir()
    plan, plan_digest, _manifest_digest = _admitted_corpus(corpus)

    assert (
        main(
            [
                "materialize",
                "--corpus-root",
                str(corpus),
                "--plan",
                plan,
                "--expected-plan-digest",
                plan_digest,
                "--expected-admission-manifest-digest",
                "0" * 64,
                "--destination-parent",
                str(destination_parent),
                "--forms",
                "10-K",
            ]
        )
        == 1
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["code"] == "admission_manifest_digest_mismatch"
    assert "traceback" not in payload["message"].lower()


def test_command_sanitizes_missing_corpus_root(tmp_path: Path, capsys) -> None:
    assert (
        main(
            [
                "materialize",
                "--corpus-root",
                str(tmp_path / "missing-corpus"),
                "--plan",
                "derived/grounded-research/gr-01a/plans/x.json",
                "--expected-plan-digest",
                "0" * 64,
                "--expected-admission-manifest-digest",
                "1" * 64,
                "--destination-parent",
                str(tmp_path),
                "--forms",
                "10-K",
            ]
        )
        == 1
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "status": "error",
        "code": "input_path_missing",
        "message": "A required materialization input path is missing.",
    }


def _build_directories(parent: Path) -> list[str]:
    return sorted(p.name for p in parent.iterdir() if re.fullmatch(r"[0-9a-f]{64}", p.name))


def _admit(tmp_path: Path, name: str, **kwargs) -> tuple[Path, str, str, str]:
    corpus = tmp_path / name
    corpus.mkdir()
    return (corpus, *_admitted_corpus(corpus, **kwargs))


def _materialize(admitted, parent: Path, prior=None, **kwargs):
    corpus, plan, plan_digest, manifest_digest = admitted
    if prior is not None:
        kwargs.update(reuse_from=prior.directory, expected_reuse_receipt_digest=prior.receipt_digest)
    return materialize_application_v3(
        corpus_root=corpus,
        plan_relative_path=plan,
        expected_plan_digest=plan_digest,
        expected_admission_manifest_digest=manifest_digest,
        output_parent=parent,
        forms=frozenset({"10-K"}),
        **kwargs,
    )


def _count_processing(monkeypatch) -> dict[str, int]:
    calls = {"generic": 0, "structural": 0}
    generic = materialization_module.extract_sec_filing
    structural = lexical_module.extract_sec_structural_document

    def count_generic(*args, **kwargs):
        calls["generic"] += 1
        return generic(*args, **kwargs)

    def count_structural(*args, **kwargs):
        calls["structural"] += 1
        return structural(*args, **kwargs)

    monkeypatch.setattr(materialization_module, "extract_sec_filing", count_generic)
    monkeypatch.setattr(lexical_module, "extract_sec_structural_document", count_structural)
    return calls


def _chunk_rows(directory: Path, snapshot_id: str) -> list[tuple[str, str]]:
    path = directory / materialization_module.DATABASE_NAME
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        return connection.execute(
            "SELECT chunk_id, chunk_json FROM application_document_chunk_v3 "
            "WHERE snapshot_id = ? ORDER BY chunk_id", (snapshot_id,)).fetchall()
    finally:
        connection.close()


def _tree_digest(path: Path) -> str:
    digest = hashlib.sha256()
    for item in sorted(path.rglob("*")):
        # Lock files are coordination state, not published output.
        if item.is_file() and ".locks" not in item.relative_to(path).parts:
            digest.update(item.relative_to(path).as_posix().encode() + item.read_bytes())
    return digest.hexdigest()


def test_unchanged_admission_reuses_build_without_processing_or_copy(
    tmp_path: Path, monkeypatch
) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    first = _materialize(_admit(tmp_path, "a"), parent)
    calls = _count_processing(monkeypatch)

    again = _materialize(_admit(tmp_path, "b", run_id="run-2"), parent, prior=first)

    assert again.binding.plan_digest != first.binding.plan_digest
    assert calls == {"generic": 0, "structural": 0}
    assert again.reused is True
    assert again.receipt_digest == first.receipt_digest
    assert again.binding.reused_from == first.receipt_digest
    assert again.storage["copied_chunk_rows"] == 0
    assert _build_directories(parent) == [first.directory.name]
    assert len(list((parent / "bindings").iterdir())) == 2
    assert not [p for p in parent.iterdir() if p.name.startswith(".tmp-")]


def test_one_new_filing_processes_only_the_delta(tmp_path: Path, monkeypatch) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    first = _materialize(_admit(tmp_path, "a"), parent)
    prior_digest = _tree_digest(first.directory)
    (old_snapshot,) = first.processed_snapshot_ids
    calls = _count_processing(monkeypatch)

    second = _materialize(_admit(tmp_path, "b", count=2), parent, prior=first)

    assert calls == {"generic": 1, "structural": 1}
    assert second.reused is False
    assert second.reused_snapshot_ids == (old_snapshot,)
    assert len(second.processed_snapshot_ids) == 1
    assert _chunk_rows(second.directory, old_snapshot) == _chunk_rows(first.directory, old_snapshot)
    assert _tree_digest(first.directory) == prior_digest
    verify_application_v3(directory=second.directory, expected_receipt_digest=second.receipt_digest)
    storage = second.storage
    assert storage["copied_chunk_rows"] == len(_chunk_rows(first.directory, old_snapshot))
    assert 0 < storage["copied_chunk_json_bytes"] <= storage["chunk_json_bytes"]
    assert storage["database_bytes"] > 0 and storage["retained_source_bytes"] > 0
    assert storage["temporary_bytes_at_publish"] >= storage["database_bytes"]


def test_changed_content_or_processing_version_is_reprocessed(tmp_path: Path, monkeypatch) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    first = _materialize(_admit(tmp_path, "a"), parent)
    calls = _count_processing(monkeypatch)

    changed = _materialize(_admit(tmp_path, "b", variant=b"<p>Restated.</p>"), parent, prior=first)
    assert changed.reused_snapshot_ids == ()
    assert calls == {"generic": 1, "structural": 1}

    for count, key in enumerate(("chunker", "item_1a_parser"), start=2):
        versions = dict(materialization_module.PROCESSING_VERSIONS, **{key: "changed.v0"})
        monkeypatch.setattr(materialization_module, "PROCESSING_VERSIONS", versions)
        bumped = _materialize(_admit(tmp_path, f"c{count}", run_id=f"run-{count + 1}"), parent, prior=first)
        assert bumped.reused is False and bumped.reused_snapshot_ids == ()
        assert calls == {"generic": count, "structural": count}


def test_mda_headings_switch_never_reuses_across_versions_and_off_rebinds_the_default_build(
    tmp_path: Path, monkeypatch
) -> None:
    """#1552: switching v4 on reprocesses (no v1 documents reused into a v4 build); off again returns the v1 build."""
    parent = tmp_path / "external"
    parent.mkdir()
    first = _materialize(_admit(tmp_path, "a"), parent)
    calls = _count_processing(monkeypatch)

    switched = _materialize(_admit(tmp_path, "b", run_id="run-2"), parent, prior=first, mda_headings=True)
    assert switched.reused is False and switched.reused_snapshot_ids == ()
    assert calls == {"generic": 1, "structural": 1}
    assert switched.binding.processing_versions == materialization_module.processing_versions(mda_headings=True)

    off = _materialize(_admit(tmp_path, "c"), parent)
    assert off.receipt_digest == first.receipt_digest
    assert calls == {"generic": 1, "structural": 1}


def test_tampered_prior_build_or_binding_fails_closed(tmp_path: Path) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    admitted = _admit(tmp_path, "a")
    first = _materialize(admitted, parent)
    database = first.directory / materialization_module.DATABASE_NAME
    original = database.read_bytes()
    database.write_bytes(original + b"\0")
    with pytest.raises(ApplicationV3MaterializationError) as error:
        _materialize(_admit(tmp_path, "b", count=2), parent, prior=first)
    assert error.value.code == "reuse_source_invalid"
    assert _build_directories(parent) == [first.directory.name]
    database.write_bytes(original)

    (binding,) = (parent / "bindings").iterdir()
    payload = json.loads(binding.read_text())
    binding.write_text(json.dumps(dict(payload, build_id="f" * 64)))
    with pytest.raises(ApplicationV3MaterializationError) as error:
        _materialize(admitted, parent)
    assert error.value.code == "binding_invalid"
    with pytest.raises(ApplicationV3MaterializationError) as error:
        _materialize(_admit(tmp_path, "c", count=2), parent, prior=first)
    assert error.value.code == "reuse_source_invalid"
    assert not [p for p in parent.iterdir() if p.name.startswith(".tmp-")]


def test_failed_delta_publication_preserves_prior_build(tmp_path: Path, monkeypatch) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    first = _materialize(_admit(tmp_path, "a"), parent)
    prior_digest = _tree_digest(parent)

    def fail(*args, **kwargs):
        raise RuntimeError("injected publication failure")

    monkeypatch.setattr(materialization_module, "materialize_sec_lexical_evidence", fail)
    with pytest.raises(RuntimeError):
        _materialize(_admit(tmp_path, "b", count=2), parent, prior=first)
    assert _tree_digest(parent) == prior_digest
    assert not [p for p in parent.iterdir() if p.name.startswith(".tmp-")]


def test_equivalent_concurrent_preparations_process_once(tmp_path: Path, monkeypatch) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    admitted = _admit(tmp_path, "a")
    calls = _count_processing(monkeypatch)
    results: list[object] = []

    def run() -> None:
        results.append(_materialize(admitted, parent))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert calls == {"generic": 1, "structural": 1}
    assert len(results) == 2
    assert {item.receipt_digest for item in results} == {results[0].receipt_digest}
    assert sorted(item.reused for item in results) == [False, True]
    assert len(_build_directories(parent)) == 1


def _settings(tmp_path: Path, **overrides) -> Settings:
    receipts = tmp_path / "receipts"
    receipts.mkdir(exist_ok=True)
    database = tmp_path / "app.sqlite3"
    if not database.exists():
        engine = create_engine_for_path(database)
        init_database(engine)
        engine.dispose()
    values = dict(_env_file=None, database_path=database, report_receipt_directory=str(receipts))
    values.update(overrides)
    return Settings(**values)


def _two_builds(tmp_path: Path):
    parent = tmp_path / "external"
    parent.mkdir()
    first = _materialize(_admit(tmp_path, "a"), parent)
    second = _materialize(_admit(tmp_path, "b", count=2), parent, prior=first)
    return parent, first, second


def test_retention_removes_superseded_build_and_logs_bytes(tmp_path: Path) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    settings = _settings(tmp_path)
    first = _materialize(_admit(tmp_path, "a"), parent, retention_settings=settings)
    second = _materialize(
        _admit(tmp_path, "b", count=2), parent, prior=first, retention_settings=settings)

    retention = second.retention
    assert retention["status"] == "applied"
    assert [item["receipt_digest"] for item in retention["removed"]] == [first.receipt_digest]
    assert retention["bytes_after"] < retention["bytes_before"]
    assert _build_directories(parent) == [second.directory.name]
    (line,) = (parent / LOG_NAME).read_text().splitlines()
    logged = json.loads(line)
    assert logged["receipt_digest"] == first.receipt_digest and logged["bytes"] > 0
    assert set(logged) == {"removed_at", "receipt_digest", "build_id", "bytes", "reason"}
    assert logged["reason"] == "superseded"
    assert all(json.loads(p.read_text())["receipt_digest"] == second.receipt_digest
               for p in (parent / "bindings").iterdir())
    verify_application_v3(directory=second.directory, expected_receipt_digest=second.receipt_digest)


def _select(tmp_path: Path, build, dense_digest: str = "d" * 64, cik: str = "0000000042") -> Path:
    from stock_mates.report_preparation_store import (
        PreparationSelectionV1, ensure_layout, publish_selection)
    root = tmp_path / "artifacts"
    root.mkdir(exist_ok=True)
    ensure_layout(root)
    publish_selection(root, PreparationSelectionV1(
        preparation_id="0" * 32, symbol="TEST", cik=cik, cutoff="2026-07-15T12:00:00.000000Z",
        preflight_digest="0" * 64, plan_relative_path="plan.json", plan_digest="0" * 64,
        admission_manifest_digest="0" * 64, v3_receipt_digest=build.receipt_digest,
        build_id=build.receipt.build_id, database_sha256=build.receipt.database_sha256,
        dense_index_digest=dense_digest, limitations=(), published_at="2026-07-15T12:00:00Z"))
    return root


def test_retention_keeps_selected_builds_not_configured_or_saved_references(
        tmp_path: Path) -> None:
    parent, first, second = _two_builds(tmp_path)
    settings = _settings(tmp_path)
    # Saved reports and Library snapshots replay without builds, so naming one keeps nothing.
    (tmp_path / "receipts" / "saved.json").write_bytes(
        canonical_json_bytes_v1({"record": {"build_id": first.receipt.build_id}}))
    plan = plan_retention(parent, settings=settings)
    assert {item.receipt_digest: item.keep_reasons for item in plan.builds} == {
        first.receipt_digest: (), second.receipt_digest: ("latest_for_scope",)}

    root = _select(tmp_path, first)
    selected = _settings(tmp_path, external_artifacts_root=root)
    assert {item.receipt_digest: item.keep_reasons for item in
            plan_retention(parent, settings=selected).builds} == {
        first.receipt_digest: ("selected",), second.receipt_digest: ("latest_for_scope",)}



def test_retired_or_corrupt_receipts_no_longer_block_retention(tmp_path: Path) -> None:
    parent, first, second = _two_builds(tmp_path)
    _settings(tmp_path)
    (tmp_path / "receipts" / "corrupt.json").write_text("{not canonical")
    (tmp_path / "receipts" / "retired.json").write_bytes(canonical_json_bytes_v1(
        {"schema_version": "report-scoped-receipt.v1", "saved_report_json": "{}"}))
    settings = _settings(tmp_path, report_receipt_directory=None)
    result = apply_retention(parent, plan_retention(parent, settings=settings), settings=settings)
    assert [item.receipt_digest for item in result.removed] == [first.receipt_digest]
    assert _build_directories(parent) == [second.directory.name]


def test_retention_fails_closed_on_unreadable_selection(tmp_path: Path) -> None:
    parent, first, _second = _two_builds(tmp_path)
    root = _select(tmp_path, first)
    (root / "report-preparation" / "selections" / "CIK0000000042.json").write_text("{broken")
    before = _tree_digest(parent)
    with pytest.raises(RetentionError) as error:
        plan_retention(parent, settings=_settings(tmp_path, external_artifacts_root=root))
    assert error.value.code == "retention_selection_unverifiable"
    assert _tree_digest(parent) == before and not (parent / LOG_NAME).exists()
    assert first.directory.exists()


def test_cleanup_command_previews_then_removes(tmp_path: Path, monkeypatch, capsys) -> None:
    parent, first, second = _two_builds(tmp_path)
    settings = _settings(tmp_path)
    monkeypatch.setattr(
        "stock_mates.sec_lexical_v3_materialization_command.load_settings", lambda: settings)

    assert main(["cleanup", "--destination-parent", str(parent)]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["status"] == "preview" and preview["removable_bytes"] > 0
    assert len(_build_directories(parent)) == 2

    assert main(["cleanup", "--destination-parent", str(parent), "--remove"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "retention_plan_digest_required"
    assert main(["cleanup", "--destination-parent", str(parent), "--remove",
                 "--expected-plan-digest", "0" * 64]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "retention_plan_changed"
    assert len(_build_directories(parent)) == 2

    assert main(["cleanup", "--destination-parent", str(parent), "--remove",
                 "--expected-plan-digest", preview["plan_digest"]]) == 0
    removed = json.loads(capsys.readouterr().out)
    assert [item["receipt_digest"] for item in removed["removed"]] == [first.receipt_digest]
    assert removed["bytes_after"] < removed["bytes_before"]
    assert _build_directories(parent) == [second.directory.name]


def test_processing_readiness_turns_stale_preflight_current(tmp_path: Path) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    corpus, plan, plan_digest, manifest_digest = admitted = _admit(tmp_path, "a")
    result = _materialize(admitted, parent)
    accession, primary, _content, row = _filing(1)
    verified = dict(sha256="a" * 64, byte_count=10, media_type="text/html", verified=True)
    raw = LocalReadinessV1.model_validate(dict(
        filings=[dict(cik="0000999001", accession=accession, form="10-K",
                      acceptance_time="2026-01-30T21:00:00.000000Z", primary_document=primary,
                      index_artifact=verified, primary_artifact=verified,
                      admitted=False, extracted=False, v3_member=False)],
        index_status="absent", financial_observations_present=True))
    request = PreflightRequestV1.model_validate(dict(
        cik="0000999001", cutoff="2026-08-01T00:00:00.000000Z",
        source_policy_id="sec-edgar.public-data"))
    metadata = OfficialMetadataV1.model_validate(dict(
        status="available", reason=None, provider="sec_edgar",
        source="SEC submissions recent filings", cik="0000999001",
        as_of="2026-08-01T00:00:00.000000Z", older_pages=False,
        oldest_listed_filing_date="2025-01-01",
        entries=[dict(form="10-K", accession=accession, filing_date=row["filingDate"],
                      acceptance_time="2026-01-30T21:00:00.000000Z",
                      report_date=row["reportDate"], primary_document=primary)]))
    assert resolve_sec_freshness(request, metadata, raw).freshness == "stale"

    ready = application_v3_readiness(
        raw, corpus_root=corpus, plan_relative_path=plan, expected_plan_digest=plan_digest,
        directory=result.directory, expected_receipt_digest=result.receipt_digest)

    (filing,) = ready.filings
    assert (filing.admitted, filing.extracted, filing.v3_member) == (True, True, True)
    assert ready.index_status == "compatible"
    preflight = resolve_sec_freshness(request, metadata, ready)
    assert preflight.freshness == "current" and preflight.blocking is False

    (result.directory / materialization_module.DATABASE_NAME).write_bytes(b"tampered")
    tampered = application_v3_readiness(
        raw, corpus_root=corpus, plan_relative_path=plan, expected_plan_digest=plan_digest,
        directory=result.directory, expected_receipt_digest=result.receipt_digest)
    assert tampered.index_status == "incompatible"
    assert not tampered.filings[0].v3_member


def test_saved_receipt_replays_source_free_after_superseded_build_removal(tmp_path: Path) -> None:
    from stock_mates.research import report_planner_led_receipt as reader_module
    from tests.test_report_planner_led_runtime import run_v2

    receipt, _, directory = run_v2(tmp_path / "report")
    conversation = receipt.record["saved_report"]["conversation_id"]
    parent, first, second = _two_builds(tmp_path)
    settings = _settings(tmp_path, report_receipt_directory=str(directory))

    plan = plan_retention(parent, settings=settings)
    assert [item.receipt_digest for item in plan.removable] == [first.receipt_digest]
    apply_retention(parent, plan, settings=settings)

    assert _build_directories(parent) == [second.directory.name]
    from tests.test_report_planner_led_runtime import opened
    assert reader_module.reopen_planner_receipt(directory, conversation) == opened(receipt)


def test_binding_redirected_to_another_valid_build_fails_closed(tmp_path: Path) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    admitted = _admit(tmp_path, "a")
    first = _materialize(admitted, parent)
    other = _materialize(_admit(tmp_path, "b", count=2), parent)
    binding = parent / "bindings" / f"{first.binding.input_key}.json"
    payload = json.loads(binding.read_text())
    binding.write_text(json.dumps(dict(
        payload, receipt_digest=other.receipt_digest, build_id=other.receipt.build_id)))

    with pytest.raises(ApplicationV3MaterializationError) as error:
        _materialize(admitted, parent)
    assert error.value.code == "binding_invalid"
    with pytest.raises(RetentionError) as retention:
        plan_retention(parent, settings=_settings(tmp_path))
    assert retention.value.code == "retention_build_unverifiable"


def test_retention_failure_after_publish_is_reported_not_raised(tmp_path: Path, monkeypatch) -> None:
    parent = tmp_path / "external"
    parent.mkdir()
    settings = _settings(tmp_path)
    first = _materialize(_admit(tmp_path, "a"), parent, retention_settings=settings)

    def fail(path):
        raise OSError("injected removal failure")

    monkeypatch.setattr("stock_mates.sec_lexical_v3_retention.shutil.rmtree", fail)
    second = _materialize(
        _admit(tmp_path, "b", count=2), parent, prior=first, retention_settings=settings)

    assert second.retention == {"status": "failed", "code": "retention_failed"}
    verify_application_v3(directory=second.directory, expected_receipt_digest=second.receipt_digest)


def test_publish_rename_refusal_keeps_its_code_and_leaves_nothing(tmp_path: Path, monkeypatch) -> None:
    """#1361: a Windows sharing refusal on the directory rename surfaces its code."""
    from stock_mates.retrieval.artifact_publication import PublishRefused

    def refuse(*_args):
        raise PublishRefused("publish_target_in_use")

    parent = tmp_path / "external"
    parent.mkdir()
    monkeypatch.setattr(materialization_module, "rename_directory", refuse)
    with pytest.raises(ApplicationV3MaterializationError) as error:
        _materialize(_admit(tmp_path, "a"), parent)
    assert error.value.code == "publish_target_in_use"
    assert _build_directories(parent) == []
    assert not [p for p in parent.iterdir() if p.name.startswith(".tmp-")]
