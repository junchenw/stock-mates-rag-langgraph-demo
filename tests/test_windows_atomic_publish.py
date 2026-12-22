"""Create-only publish under Windows file-sharing rules, directory fsync and junctions (#1361).

Each publish path has three named checks: it publishes when no reader holds the target, it
refuses with a code (Windows) or still publishes (POSIX) when one does, and a junction is
refused wherever a symlink is. These run on macOS/Linux and on the manual Windows lane.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from stock_mates import report_preparation_store as preparation
from stock_mates.grounded_research import corpus_admission
from stock_mates.grounded_research.corpus_admission import CorpusAdmissionError
from stock_mates.research import report_admission, report_planner_led_receipt as planner_receipt
from stock_mates.research.report_admission import ReportRunStore, ReportRunUnavailable
from stock_mates.research.report_company_context import write_company_context
from stock_mates.retrieval import artifact_publication as publication
from stock_mates.retrieval.artifact_publication import PublishRefused

REPOSITORY = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
# Junction cases are collected on Windows only (never skipped: the gate refuses skips).
LINK_KINDS = ["symlink", "junction"] if WINDOWS else ["symlink"]


def make_link(kind, target: Path, link: Path) -> Path:
    if kind == "symlink":
        link.symlink_to(target, target_is_directory=True)
    else:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    return link


def windows_error(winerror, error_type=OSError):
    """An OSError as Windows raises it; POSIX ignores the winerror constructor argument."""
    error = error_type(13, "simulated")
    error.winerror = winerror
    return error


def held_publish(target: Path, publish):
    """Publish while a reader holds the target; return the refusal, or None if it published."""
    with target.open("rb"):
        try:
            publish()
        except PublishRefused as refusal:
            return refusal
    return None


def assert_held_outcome(refusal, target: Path, old: bytes, new: bytes) -> None:
    if WINDOWS:
        assert refusal is not None and refusal.code == "publish_target_in_use"
        assert str(refusal) == "publish_target_in_use"
        assert target.read_bytes() == old
    else:
        assert refusal is None and target.read_bytes() == new


# --- helpers -------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", LINK_KINDS)
def test_is_link_flags_symlinks_and_junctions_but_not_directories(tmp_path, kind):
    target = tmp_path / "target"
    target.mkdir()
    link = make_link(kind, target, tmp_path / "link")
    assert publication.is_link(link)
    # Python 3.11 reports a junction as a plain directory, not a symlink.
    assert link.is_symlink() is (kind == "symlink")
    assert not publication.is_link(target)
    assert not publication.is_link(tmp_path / "missing")


@pytest.mark.parametrize(("tag", "linked"), [(0xA0000003, True), (0x9000001A, False), (0, False)])
def test_simulated_windows_flags_junctions_but_not_cloud_placeholders(tmp_path, monkeypatch, tag, linked):
    import stat
    monkeypatch.setattr(publication, "_WINDOWS", True)
    fake = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_reparse_tag=tag)
    monkeypatch.setattr(os, "lstat", lambda *_a, **_k: fake)
    assert publication.is_link(tmp_path / "folder") is linked


def test_directory_fsync_flushes_on_posix_and_is_a_deliberate_no_op_on_windows(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(fd), real(fd)))
    publication.fsync_directory(tmp_path)
    assert len(synced) == (0 if WINDOWS else 1)


def test_only_posix_can_open_a_directory_for_fsync(tmp_path):
    if WINDOWS:
        with pytest.raises(PermissionError):
            os.open(tmp_path, os.O_RDONLY)
    else:
        os.close(os.open(tmp_path, os.O_RDONLY))


def test_simulated_windows_skips_directory_fsync(tmp_path, monkeypatch):
    monkeypatch.setattr(publication, "_WINDOWS", True)
    monkeypatch.setattr(os, "open", lambda *_a, **_k: pytest.fail("directory opened"))
    publication.fsync_directory(tmp_path)


def test_replace_file_publishes_when_no_reader_holds_the_target(tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"old")
    (tmp_path / "new").write_bytes(b"new")
    publication.replace_file(tmp_path / "new", target)
    assert target.read_bytes() == b"new" and not (tmp_path / "new").exists()


def test_replace_file_onto_a_held_target(tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"old")
    (tmp_path / "new").write_bytes(b"new")
    refusal = held_publish(target, lambda: publication.replace_file(tmp_path / "new", target))
    assert_held_outcome(refusal, target, b"old", b"new")


def test_rename_directory_with_a_held_file_inside(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "inside").write_bytes(b"x")
    refusal = held_publish(work / "inside", lambda: publication.rename_directory(work, tmp_path / "final"))
    if WINDOWS:
        assert refusal is not None and refusal.code == "publish_target_in_use"
        assert work.is_dir() and not (tmp_path / "final").exists()
    else:
        assert refusal is None and (tmp_path / "final" / "inside").read_bytes() == b"x"


def test_link_file_stays_create_only(tmp_path):
    (tmp_path / "new").write_bytes(b"new")
    publication.link_file(tmp_path / "new", tmp_path / "target")
    assert (tmp_path / "target").read_bytes() == b"new"
    with pytest.raises(FileExistsError):
        publication.link_file(tmp_path / "new", tmp_path / "target")


@pytest.mark.parametrize(("operation", "winerror", "code"), [
    ("replace", 5, "publish_target_in_use"), ("replace", 32, "publish_target_in_use"),
    ("rename", 5, "publish_target_in_use"), ("rename", 33, "publish_target_in_use"),
    ("link", 32, "publish_target_in_use"),
    ("link", 1, "publish_link_unsupported"), ("link", 50, "publish_link_unsupported"),
])
def test_simulated_windows_sharing_and_link_errors_refuse_with_a_code(tmp_path, monkeypatch, operation, winerror, code):
    error = windows_error(winerror, PermissionError if winerror == 5 else OSError)
    def fail(*_args):
        raise error
    monkeypatch.setattr(publication, "_WINDOWS", True)
    monkeypatch.setattr(os, operation, fail)
    helper = {"replace": publication.replace_file, "rename": publication.rename_directory,
              "link": publication.link_file}[operation]
    with pytest.raises(PublishRefused) as refusal:
        helper(tmp_path / "a", tmp_path / "b")
    assert refusal.value.code == code and refusal.value.__cause__ is error


@pytest.mark.parametrize("operation", ["replace", "rename", "link"])
def test_posix_errors_pass_through_unchanged(tmp_path, monkeypatch, operation):
    error = windows_error(5, PermissionError)
    def fail(*_args):
        raise error
    monkeypatch.setattr(publication, "_WINDOWS", False)
    monkeypatch.setattr(os, operation, fail)
    helper = {"replace": publication.replace_file, "rename": publication.rename_directory,
              "link": publication.link_file}[operation]
    with pytest.raises(PermissionError) as raised:
        helper(tmp_path / "a", tmp_path / "b")
    assert raised.value is error


def test_simulated_windows_other_errors_pass_through(tmp_path, monkeypatch):
    error = windows_error(183, FileExistsError)
    def fail(*_args):
        raise error
    monkeypatch.setattr(publication, "_WINDOWS", True)
    monkeypatch.setattr(os, "link", fail)
    with pytest.raises(FileExistsError) as raised:
        publication.link_file(tmp_path / "a", tmp_path / "b")
    assert raised.value is error


# --- artifact_publication.write_bytes (dense records and manifests) ------------------------------

def test_artifact_write_bytes_is_create_only(tmp_path):
    publication.write_bytes(tmp_path / "record.json", b"{}")
    assert (tmp_path / "record.json").read_bytes() == b"{}"
    with (tmp_path / "record.json").open("rb"), pytest.raises(FileExistsError):
        publication.write_bytes(tmp_path / "record.json", b"[]")
    assert (tmp_path / "record.json").read_bytes() == b"{}"


# --- report preparation store --------------------------------------------------------------------

def test_preparation_selection_publishes_when_no_reader_holds_it(tmp_path):
    preparation.ensure_layout(tmp_path)
    path = preparation._selection_path(tmp_path, "0000999001")
    preparation._atomic_write(path, b"one", replace=True)
    preparation._atomic_write(path, b"two", replace=True)
    assert path.read_bytes() == b"two"
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_preparation_selection_onto_a_held_target(tmp_path):
    preparation.ensure_layout(tmp_path)
    path = preparation._selection_path(tmp_path, "0000999001")
    preparation._atomic_write(path, b"one", replace=True)
    refusal = held_publish(path, lambda: preparation._atomic_write(path, b"two", replace=True))
    assert_held_outcome(refusal, path, b"one", b"two")
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_preparation_record_stays_create_only_while_held(tmp_path):
    preparation.ensure_layout(tmp_path)
    path = preparation.write_record(tmp_path, "0" * 32, {"n": 1})
    with path.open("rb"), pytest.raises(FileExistsError):
        preparation.write_record(tmp_path, "0" * 32, {"n": 2})
    assert json.loads(path.read_bytes()) == {"n": 1}


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_preparation_layout_refuses_a_linked_directory(tmp_path, kind):
    root = preparation.preparation_root(tmp_path)
    root.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    make_link(kind, elsewhere, root / preparation.SELECTIONS_DIRECTORY)
    with pytest.raises(preparation.PreparationStoreError, match="report_preparation_layout_invalid"):
        preparation.ensure_layout(tmp_path)
    with pytest.raises(preparation.PreparationStoreError, match="report_preparation_layout_invalid"):
        preparation._atomic_write(preparation._selection_path(tmp_path, "0000999001"), b"x", replace=True)
    assert list(elsewhere.iterdir()) == []


# --- company context inspection copy -------------------------------------------------------------

CONTEXT = {"issuer": {"cik": "0000999001"}, "n": 1}


def test_company_context_publishes_when_no_reader_holds_it(tmp_path):
    path = write_company_context(tmp_path, CONTEXT, repository_root=REPOSITORY)
    path = write_company_context(tmp_path, {**CONTEXT, "n": 2}, repository_root=REPOSITORY)
    assert json.loads(path.read_bytes())["n"] == 2
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_company_context_onto_a_held_target(tmp_path):
    path = write_company_context(tmp_path, CONTEXT, repository_root=REPOSITORY)
    old = path.read_bytes()
    new_context = {**CONTEXT, "n": 2}
    refusal = held_publish(path, lambda: write_company_context(tmp_path, new_context, repository_root=REPOSITORY))
    new = json.dumps(new_context, indent=2, sort_keys=True, ensure_ascii=False).encode() + b"\n"
    assert_held_outcome(refusal, path, old, new)
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_company_context_refuses_a_linked_directory(tmp_path, kind):
    target = tmp_path / "target"
    target.mkdir()
    link = make_link(kind, target, tmp_path / "link")
    with pytest.raises(ValueError, match="company_context_directory_invalid"):
        write_company_context(link, CONTEXT, repository_root=REPOSITORY)
    assert list(target.iterdir()) == []


# --- report admission ----------------------------------------------------------------------------

def test_report_admission_publish_is_create_only_and_syncs_through_the_helper(tmp_path, monkeypatch):
    synced = []
    monkeypatch.setattr(report_admission, "fsync_directory", synced.append)
    target = tmp_path / "run.admission.json"
    report_admission._publish(target, b"one")
    assert target.read_bytes() == b"one" and synced == [tmp_path]
    with target.open("rb"), pytest.raises(FileExistsError):
        report_admission._publish(target, b"two")
    assert target.read_bytes() == b"one" and [p.name for p in tmp_path.iterdir()] == [target.name]


def test_report_admission_refusal_leaves_no_temporary(tmp_path, monkeypatch):
    monkeypatch.setattr(report_admission, "link_file",
                        lambda *_: (_ for _ in ()).throw(PublishRefused("publish_link_unsupported")))
    with pytest.raises(PublishRefused, match="publish_link_unsupported"):
        report_admission._publish(tmp_path / "run.admission.json", b"one")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_report_admission_refuses_a_linked_receipt_directory_or_runs(tmp_path, kind):
    real = tmp_path / "real"
    real.mkdir()
    with pytest.raises(ReportRunUnavailable, match="planner_receipt_destination_invalid"):
        ReportRunStore(make_link(kind, real, tmp_path / "receipts"), repository_root=REPOSITORY)
    receipts = tmp_path / "receipts-2"
    receipts.mkdir()
    make_link(kind, real, receipts / report_admission.RUNS)
    with pytest.raises(ReportRunUnavailable, match="planner_receipt_destination_invalid"):
        ReportRunStore(receipts, repository_root=REPOSITORY)
    assert list(real.iterdir()) == []


# --- planner receipt and its source store --------------------------------------------------------

def test_planner_receipt_publish_is_create_only_and_syncs_through_the_helper(tmp_path, monkeypatch):
    synced = []
    monkeypatch.setattr(planner_receipt, "fsync_directory", synced.append)
    target = tmp_path / "receipt.json"
    planner_receipt._publish_bytes(target, b"one")
    assert target.read_bytes() == b"one" and synced == [tmp_path]
    with target.open("rb"), pytest.raises(FileExistsError):
        planner_receipt._publish_bytes(target, b"two")
    assert target.read_bytes() == b"one" and [p.name for p in tmp_path.iterdir()] == [target.name]


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_planner_receipt_refuses_a_linked_destination_or_source_store(tmp_path, kind, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    linked = make_link(kind, real, tmp_path / "linked")
    monkeypatch.setattr(planner_receipt, "verify_planner_receipt", lambda receipt: receipt)
    with pytest.raises(ValueError, match="planner_receipt_destination_invalid"):
        planner_receipt.save_planner_receipt(linked / "receipt.json", SimpleNamespace(),
                                             repository_root=REPOSITORY)
    raw = b"{}"
    from hashlib import sha256
    with pytest.raises(ValueError, match="planner_receipt_source_invalid"):
        planner_receipt.ReceiptSourceStore(linked).put(sha256(raw).hexdigest(), raw)
    assert list(real.iterdir()) == []


# --- grounded-research corpus admission ----------------------------------------------------------

def admission_root(tmp_path):
    root = tmp_path / "derived"
    root.mkdir()
    return root


def test_corpus_admission_file_publish_maps_a_refusal_to_its_code(tmp_path, monkeypatch):
    root = admission_root(tmp_path)
    destination = root / "plans" / "plan.json"
    corpus_admission._publish_file(root, destination, b"one")
    assert destination.read_bytes() == b"one"
    monkeypatch.setattr(corpus_admission, "link_file",
                        lambda *_: (_ for _ in ()).throw(PublishRefused("publish_link_unsupported")))
    with pytest.raises(CorpusAdmissionError) as error:
        corpus_admission._publish_file(root, root / "plans" / "other.json", b"two")
    assert error.value.code == "publish_link_unsupported"
    assert sorted(p.name for p in destination.parent.iterdir()) == ["plan.json"]


def test_corpus_admission_directory_publish_maps_a_refusal_to_its_code(tmp_path, monkeypatch):
    root = admission_root(tmp_path)
    destination = root / "admissions" / ("0" * 64)
    monkeypatch.setattr(corpus_admission, "canonical_bytes", lambda _model: b"{}")
    monkeypatch.setattr(corpus_admission, "rename_directory",
                        lambda *_: (_ for _ in ()).throw(PublishRefused("publish_target_in_use")))
    with pytest.raises(CorpusAdmissionError) as error:
        corpus_admission._publish_directory(destination, None, None)
    assert error.value.code == "publish_target_in_use"
    assert list(destination.parent.iterdir()) == []

    def raced(_temporary, target):
        Path(target).mkdir()
        raise PublishRefused("publish_target_in_use")
    monkeypatch.setattr(corpus_admission, "rename_directory", raced)
    with pytest.raises(CorpusAdmissionError) as error:
        corpus_admission._publish_directory(destination, None, None)
    assert error.value.code == "output_exists"


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_corpus_admission_refuses_a_linked_output_directory(tmp_path, kind):
    root = admission_root(tmp_path)
    real = tmp_path / "real"
    real.mkdir()
    make_link(kind, real, root / "plans")
    with pytest.raises(CorpusAdmissionError) as error:
        corpus_admission._publish_file(root, root / "plans" / "plan.json", b"one")
    assert error.value.code == "unsafe_output_path"
    assert list(real.iterdir()) == []
