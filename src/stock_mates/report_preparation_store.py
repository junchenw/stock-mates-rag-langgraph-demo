"""Per-company report preparation selections under the external artifacts root (#1013).

A selection pins one complete preparation: verified identity, the immutable V3
build, the financial observations' preflight and the dense index. It is replaced
atomically and only after every part verified, so readers never see a mix and a
failed preparation leaves the previous selection in place. Retention keeps every
selected build and index. This module reads and writes nothing else.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import time
from typing import Iterator, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from stock_mates import file_lock
from stock_mates.retrieval.artifact_publication import fsync_directory, is_link, link_file, replace_file

PREPARATION_DIRECTORY = "report-preparation"
V3_DIRECTORY = "v3"
DENSE_DIRECTORY = "dense"
SELECTIONS_DIRECTORY = "selections"
RECORDS_DIRECTORY = "records"
LOCKS_DIRECTORY = "locks"

_Digest = Field(pattern=r"^[0-9a-f]{64}$")


class PreparationStoreError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PreparationSelectionV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["report-preparation-selection.v1"] = "report-preparation-selection.v1"
    preparation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    symbol: str
    cik: str = Field(pattern=r"^[0-9]{10}$")
    cutoff: str
    preflight_digest: str = _Digest
    plan_relative_path: str
    plan_digest: str = _Digest
    admission_manifest_digest: str = _Digest
    v3_receipt_digest: str = _Digest
    build_id: str = _Digest
    database_sha256: str = _Digest
    dense_index_digest: str = _Digest
    limitations: tuple[str, ...]
    published_at: str


def preparation_root(external_root: Path) -> Path:
    return Path(external_root) / PREPARATION_DIRECTORY


def ensure_layout(external_root: Path) -> Path:
    """Create the preparation directories (never through a symlink)."""
    root = preparation_root(external_root)
    for path in (root, *(root / name for name in (
            V3_DIRECTORY, DENSE_DIRECTORY, SELECTIONS_DIRECTORY, RECORDS_DIRECTORY, LOCKS_DIRECTORY))):
        path.mkdir(mode=0o700, exist_ok=True)
        if is_link(path) or not path.is_dir():
            raise PreparationStoreError("report_preparation_layout_invalid")
    return root


def _selection_path(external_root: Path, cik: str) -> Path:
    return preparation_root(external_root) / SELECTIONS_DIRECTORY / f"CIK{cik}.json"


def read_selection(external_root: Path, cik: str) -> PreparationSelectionV1 | None:
    path = _selection_path(external_root, cik)
    if not path.exists() and not path.is_symlink():
        return None
    try:
        if path.is_symlink():
            raise ValueError
        selection = PreparationSelectionV1.model_validate_json(path.read_bytes())
    except (OSError, ValueError):
        raise PreparationStoreError("report_preparation_selection_invalid") from None
    if selection.cik != cik:
        raise PreparationStoreError("report_preparation_selection_invalid")
    return selection


def selected_digests(external_root: Path | None) -> tuple[set[str], set[str]]:
    """(V3 receipt digests, dense index digests) of every current selection; fail closed.

    Callers refuse retention of a preparation parent when the root is unset (#1013).
    """
    if external_root is None:
        return set(), set()
    directory = preparation_root(external_root) / SELECTIONS_DIRECTORY
    if not directory.exists():
        return set(), set()
    receipts, indexes = set(), set()
    for path in sorted(directory.iterdir()):
        if path.name.startswith("."):
            continue  # an in-progress atomic write
        match = re.fullmatch(r"CIK([0-9]{10})\.json", path.name)
        if match is None:
            raise PreparationStoreError("report_preparation_selection_invalid")
        selection = read_selection(external_root, match.group(1))
        receipts.add(selection.v3_receipt_digest)
        indexes.add(selection.dense_index_digest)
    return receipts, indexes


def publish_selection(external_root: Path, selection: PreparationSelectionV1) -> None:
    """Atomically replace the company's selection; the rename is the commit point."""
    path = _selection_path(external_root, selection.cik)
    _atomic_write(path, _json(selection.model_dump(mode="json")), replace=True)


def write_record(external_root: Path, preparation_id: str, payload: dict) -> Path:
    """Create-only accounting for one preparation attempt, successful or not."""
    if re.fullmatch(r"[0-9a-f]{32}", preparation_id) is None:
        raise PreparationStoreError("report_preparation_identity_invalid")
    path = preparation_root(external_root) / RECORDS_DIRECTORY / f"{preparation_id}.json"
    _atomic_write(path, _json(payload), replace=False)
    return path


@contextmanager
def company_lock(external_root: Path, cik: str, *, timeout_seconds: float = 3600.0,
                 monotonic=time.monotonic, sleep=time.sleep) -> Iterator[None]:
    """One preparation-and-report per issuer (CIK, so share classes serialize); equal requests wait."""
    if re.fullmatch(r"[0-9]{10}", cik) is None:
        raise PreparationStoreError("report_preparation_identity_invalid")
    path = preparation_root(external_root) / LOCKS_DIRECTORY / f"CIK{cik}.lock"
    deadline = monotonic() + timeout_seconds
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        while True:
            try:
                file_lock.lock(handle.fileno(), blocking=False)
                break
            except BlockingIOError:
                if monotonic() >= deadline:
                    raise PreparationStoreError("report_preparation_busy") from None
                sleep(0.05)
        try:
            yield
        finally:
            file_lock.unlock(handle.fileno())


def _json(payload: dict) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _atomic_write(path: Path, content: bytes, *, replace: bool) -> None:
    if is_link(path.parent) or not path.parent.is_dir():
        raise PreparationStoreError("report_preparation_layout_invalid")
    temporary = path.with_name(f".{path.name}.part-{uuid4().hex}")
    try:
        with temporary.open("xb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            replace_file(temporary, path)
        else:
            link_file(temporary, path)
        fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)
