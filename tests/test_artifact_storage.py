"""Synthetic storage status, budget and digest-bound cleanup (#1059); zero network."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from stock_mates import artifact_storage
from stock_mates.artifact_storage_command import main
from stock_mates.sec_corpus import blob_store_lock
from stock_mates.sec_exact_acquisition import _operations
from stock_mates.sec_lexical_v3_materialization import tree_bytes
from stock_mates.sec_lexical_v3_retention import LOG_NAME, RetentionError
from tests.test_sec_exact_acquisition import FakeSec, acquire, preflight
from tests.test_sec_lexical_v3_materialization import (
    _build_directories,
    _settings,
    _tree_digest,
    _two_builds,
)

REPOSITORY = Path(__file__).resolve().parents[1]
BLOBS = "authoritative/blobs/sha256"


def blob_files(corpus: Path) -> list[Path]:
    return sorted(path for path in (corpus / BLOBS).rglob("*")
                  if path.is_file() and artifact_storage._DIGEST.fullmatch(path.name))


@pytest.fixture
def world(tmp_path: Path):
    """External root with a two-operation SEC corpus, two V3 builds and crash leftovers."""
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    acquire(corpus, FakeSec(version=1))
    acquire(corpus, FakeSec(version=2), plan=preflight(corpus))
    parent, first, second = _two_builds(tmp_path)
    temporary = parent / f"{artifact_storage.V3_TEMPORARY_PREFIX}{'1' * 32}"
    temporary.mkdir()
    (temporary / "partial.sqlite3").write_bytes(b"x" * 100)
    shard = blob_files(corpus)[0].parent
    part = shard / f".{'2' * 64}.part-{'3' * 32}"
    part.write_bytes(b"y" * 50)
    settings = _settings(tmp_path, external_artifacts_root=tmp_path, sec_corpus_root=corpus)
    return tmp_path, corpus, parent, first, second, temporary, part, settings


def kwargs(**extra):
    return {"repository_root": REPOSITORY, "v3_parent": "external", **extra}


def test_identical_downloads_store_one_copy_and_changed_bytes_add_one(tmp_path: Path) -> None:
    acquire(tmp_path, FakeSec(version=1))
    before = blob_files(tmp_path)
    acquire(tmp_path, FakeSec(version=1), plan=preflight(tmp_path))
    assert blob_files(tmp_path) == before
    references = [{role: item.sha256 for role, item in artifacts.items()}
                  for _receipt, artifacts in _operations(tmp_path)]
    assert len(references) == 2
    role = "issuers/CIK0000000042/companyfacts"
    assert references[0][role] == references[1][role]

    acquire(tmp_path, FakeSec(version=2), plan=preflight(tmp_path))
    assert len(blob_files(tmp_path)) == len(before) + 1


def test_status_reports_bytes_per_type_budget_and_superseded_metadata(world) -> None:
    root, corpus, parent, first, second, temporary, part, settings = world
    status = artifact_storage.storage_status(settings, **kwargs(now=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    categories = status["categories"]
    blobs = blob_files(corpus)
    assert categories["sec_blobs"] == {"bytes": sum(p.stat().st_size for p in blobs), "count": len(blobs)}
    superseded = [p for p in blobs if b'"version": 1' in p.read_bytes()]
    assert categories["sec_superseded_metadata_blobs"] == {
        "status": "measured", "count": 1, "bytes": superseded[0].stat().st_size}
    v3 = categories["v3_builds"]
    assert (v3["status"], v3["count"], v3["kept"]) == ("planned", 2, 1)
    assert v3["removable_bytes"] == tree_bytes(first.directory) > 0
    leftovers = categories["crash_leftovers"]
    assert leftovers["removable_bytes"] == 150
    assert {item["location"] for item in leftovers["items"]} == {"v3", "blobs"}
    assert v3["bytes"] == tree_bytes(parent) - 100
    measured = (categories["sec_blobs"]["bytes"] + categories["sec_operations"]["bytes"]
                + v3["bytes"] + leftovers["bytes"] + categories["other"]["bytes"])
    assert measured == status["total_bytes"]
    assert status["removable_bytes"] == v3["removable_bytes"] + 150
    assert status["budget_bytes"] is None and status["over_budget"] is False

    tiny = _settings(root, external_artifacts_root=root, sec_corpus_root=corpus,
                     external_artifacts_budget_gib=1e-6)
    budgeted = artifact_storage.storage_status(tiny, **kwargs(now=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    assert budgeted["budget_bytes"] == int(1e-6 * 1024 ** 3) and budgeted["over_budget"] is True


def test_status_reports_unavailable_retention_without_raising(world) -> None:
    root, corpus, *_rest = world
    # An unreadable report selection makes the V3 plan unavailable (#1013).
    selections = root / "report-preparation" / "selections"
    selections.mkdir(parents=True)
    (selections / "CIK0000000042.json").write_text("{broken")
    broken = _settings(root, external_artifacts_root=root, sec_corpus_root=corpus)
    status = artifact_storage.storage_status(broken, **kwargs(now=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    assert status["categories"]["v3_builds"]["status"] == "unavailable"
    assert status["categories"]["v3_builds"]["code"] == "retention_selection_unverifiable"
    with pytest.raises(RetentionError):
        artifact_storage.plan_storage_cleanup(broken, **kwargs())


def test_preview_deletes_nothing_and_removal_needs_the_exact_digest(world) -> None:
    root, corpus, parent, first, second, temporary, part, settings = world
    before = _tree_digest(root)
    preview = artifact_storage.preview_storage_cleanup(settings, **kwargs())
    assert preview["status"] == "preview" and preview["removable_bytes"] > 150
    assert [item["keep_reasons"] for item in preview["v3_builds"]] in ([[], ["latest_for_scope"]],
                                                                       [["latest_for_scope"], []])
    assert _tree_digest(root) == before

    with pytest.raises(RetentionError) as error:
        artifact_storage.apply_storage_cleanup(settings, expected_plan_digest="0" * 64, **kwargs())
    assert error.value.code == "retention_plan_changed"
    assert _tree_digest(root) == before

    # Anything new after the preview changes the plan, so the approval no longer applies.
    late = parent / f"{artifact_storage.V3_TEMPORARY_PREFIX}{'4' * 32}"
    late.mkdir()
    with pytest.raises(RetentionError):
        artifact_storage.apply_storage_cleanup(
            settings, expected_plan_digest=preview["plan_digest"], **kwargs())
    assert first.directory.exists() and temporary.exists() and part.exists()
    late.rmdir()


def test_approved_removal_deletes_exactly_the_previewed_set(world) -> None:
    root, corpus, parent, first, second, temporary, part, settings = world
    blobs = {path: path.read_bytes() for path in blob_files(corpus)}
    records = {path: path.read_bytes() for path in (corpus / "operations/acquisitions").rglob("*.json")}
    status_before = artifact_storage.storage_status(settings, **kwargs(now=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    preview = artifact_storage.preview_storage_cleanup(settings, **kwargs())

    result = artifact_storage.apply_storage_cleanup(
        settings, expected_plan_digest=preview["plan_digest"], **kwargs())

    assert [item["receipt_digest"] for item in result["removed"]["v3_builds"]] == [first.receipt_digest]
    assert {item["path"] for item in result["removed"]["leftovers"]} == {
        temporary.name, part.relative_to(corpus / BLOBS).as_posix()}
    assert _build_directories(parent) == [second.directory.name]
    assert not temporary.exists() and not part.exists()
    # Blobs, including the superseded metadata blob, are never removed.
    assert {path: path.read_bytes() for path in blob_files(corpus)} == blobs
    assert {path: path.read_bytes() for path in (corpus / "operations/acquisitions").rglob("*.json")} == records
    v3_log = [json.loads(line) for line in (parent / LOG_NAME).read_text().splitlines()]
    assert {entry["reason"] for entry in v3_log} == {"superseded", "abandoned_temporary"}
    (blob_log,) = (corpus / "operations" / LOG_NAME).read_text().splitlines()
    assert json.loads(blob_log)["bytes"] == 50

    status_after = artifact_storage.storage_status(settings, **kwargs(now=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    assert result["bytes_before"] - result["bytes_after"] >= preview["removable_bytes"]
    assert status_after["total_bytes"] < status_before["total_bytes"]
    assert status_after["removable_bytes"] == 0


def test_dense_work_directories_with_evidence_are_kept(tmp_path: Path) -> None:
    from stock_mates.retrieval.dense_incremental import WORK_PREFIX

    dense = tmp_path / "dense"
    dense.mkdir()
    crashed, failed, called = (dense / f"{WORK_PREFIX}{name}" for name in ("a", "b", "c"))
    for directory in (crashed, failed, called):
        directory.mkdir()
        (directory / "started.json").write_text("{}")
    (failed / "failure.json").write_text("{}")
    (called / "call-0001.intent.json").write_text("{}")
    settings = _settings(tmp_path, external_artifacts_root=tmp_path)
    locations = {"repository_root": REPOSITORY, "dense_parent": "dense"}
    preview = artifact_storage.preview_storage_cleanup(settings, **locations)
    assert {item["path"]: item["keep_reason"] for item in preview["leftovers"]} == {
        crashed.name: None, failed.name: "spent_evidence", called.name: "spent_evidence"}

    artifact_storage.apply_storage_cleanup(settings, expected_plan_digest=preview["plan_digest"], **locations)
    assert not crashed.exists() and failed.exists() and called.exists()


def test_cleanup_waits_for_an_active_blob_write(world) -> None:
    root, corpus, _parent, _first, _second, _temporary, part, settings = world
    preview = artifact_storage.preview_storage_cleanup(settings, **kwargs())
    finished = threading.Event()

    def run():
        artifact_storage.apply_storage_cleanup(
            settings, expected_plan_digest=preview["plan_digest"], **kwargs())
        finished.set()

    with blob_store_lock(corpus):
        worker = threading.Thread(target=run)
        worker.start()
        assert not finished.wait(0.2)
        assert part.exists()
    worker.join(10)
    assert finished.is_set() and not part.exists()


def test_overlapping_locations_are_refused(world) -> None:
    *_rest, settings = world
    with pytest.raises(RetentionError) as error:
        artifact_storage.storage_status(settings, **kwargs(dense_parent="external", now=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    assert error.value.code == "storage_location_overlap"


def test_command_status_preview_and_digest_bound_removal(world, monkeypatch, capsys) -> None:
    root, _corpus, parent, first, second, *_rest, settings = world
    monkeypatch.setattr("stock_mates.artifact_storage_command.load_settings", lambda: settings)

    assert main(["status", "--v3-parent", "external"]) == 0
    status = capsys.readouterr().out
    assert json.loads(status)["status"] == "status" and str(root) not in status

    assert main(["cleanup", "--v3-parent", "external"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert main(["cleanup", "--v3-parent", "external", "--remove"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "retention_plan_digest_required"
    assert len(_build_directories(parent)) == 2

    assert main(["cleanup", "--v3-parent", "external", "--remove",
                 "--expected-plan-digest", preview["plan_digest"]]) == 0
    removed = capsys.readouterr().out
    assert json.loads(removed)["status"] == "removed" and str(root) not in removed
    assert _build_directories(parent) == [second.directory.name]

    assert main(["status", "--v3-parent", "../outside"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "storage_location_invalid"
