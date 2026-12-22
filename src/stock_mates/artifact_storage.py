"""External artifact storage status, budget report and digest-bound cleanup (#1059).

Status is read-only: bytes per artifact type, the owner-set budget, removable
bytes and superseded SEC metadata blobs (reported, never removed). Cleanup joins
the existing V3 and dense retention plans with abandoned temporary leftovers into
one plan digest; removal needs that exact digest and re-plans under every lock.
Referenced builds and indexes, blobs, operation records and spent evidence are
never removed here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.config import Settings
from stock_mates.research.report_admission import STAGE_JOURNALS, ReportRunStore, ReportRunUnavailable
from stock_mates.research.report_runs import LISTED_RUNS
from stock_mates.sec_lexical_v3_materialization import tree_bytes
from stock_mates.sec_lexical_v3_retention import RetentionError, append_retention_log

BLOBS = Path("authoritative/blobs/sha256")
OPERATIONS = Path("operations")
V3_TEMPORARY_PREFIX = ".tmp-application-v3-"
_PART = re.compile(r"\.?[0-9a-f]{64}\.part-[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_METADATA_ROLE = re.compile(r"catalog/company-tickers|issuers/CIK[0-9]+/(?:submissions|companyfacts)")
# Records a dense work directory keeps once it has spent calls or produced evidence.
_DENSE_EVIDENCE = ("failure.json", "result.json")
_GIB = 1024 ** 3


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LeftoverV1(_FrozenModel):
    location: Literal["v3", "dense", "blobs"]
    path: str  # relative to its location's directory
    bytes: int
    keep_reason: str | None


class StorageCleanupPlanV1(_FrozenModel):
    schema_version: Literal["artifact-storage-cleanup-plan.v1"] = "artifact-storage-cleanup-plan.v1"
    v3_plan_digest: str | None
    dense_plan_digest: str | None
    leftovers: tuple[LeftoverV1, ...]
    removable_bytes: int
    plan_digest: str


def storage_status(
    settings: Settings,
    *,
    repository_root: Path,
    now: datetime,
    v3_parent: Path | None = None,
    dense_parent: Path | None = None,
) -> dict[str, object]:
    """Read-only usage report. A retention plan that cannot be made is reported, not raised.

    ``now`` is the caller's clock. Run files are their own category. Their removable
    bytes come from the report retention plan and are not part of the headline,
    which stays the SEC, V3 and dense set. Status never deletes.
    """
    root, corpus, v3, dense = _locations(settings, repository_root, v3_parent, dense_parent)
    leftovers = _leftovers(corpus, v3, dense)
    categories: dict[str, object] = {}
    measured = 0
    if corpus is not None:
        blob_bytes = _blob_bytes(corpus)
        operations = tree_bytes(corpus / OPERATIONS) if (corpus / OPERATIONS).is_dir() else 0
        categories["sec_blobs"] = {"bytes": blob_bytes[0], "count": blob_bytes[1]}
        categories["sec_operations"] = {"bytes": operations}
        categories["sec_superseded_metadata_blobs"] = _superseded_metadata(corpus)
        measured += blob_bytes[0] + operations + sum(
            item.bytes for item in leftovers if item.location == "blobs")
    removable = sum(item.bytes for item in leftovers if item.keep_reason is None)
    for kind, parent, name in (("v3", v3, "v3_builds"), ("dense", dense, "dense_indexes")):
        if parent is None:
            continue
        summary, parent_removable = _retention_summary(kind, parent, settings, repository_root)
        # The parent's leftovers are reported once, under crash_leftovers.
        summary["bytes"] -= sum(item.bytes for item in leftovers if item.location == kind)
        categories[name] = summary
        removable += parent_removable
        measured += summary["bytes"]
    categories["crash_leftovers"] = {
        "bytes": sum(item.bytes for item in leftovers),
        "removable_bytes": sum(item.bytes for item in leftovers if item.keep_reason is None),
        "items": [item.model_dump(mode="json") for item in leftovers],
    }
    total = tree_bytes(root)
    runs = _runs_category(settings, root, repository_root, now)
    categories["runs"] = {"bytes": runs["bytes"], "removable_bytes": runs["removable_bytes"]}
    if runs.get("status") == "unavailable":
        categories["runs"]["status"] = "unavailable"
    categories["other"] = {"bytes": total - measured - sum(
        item.bytes for item in leftovers if item.location != "blobs") - runs["bytes"]}
    budget = (None if settings.external_artifacts_budget_gib is None
              else int(settings.external_artifacts_budget_gib * _GIB))
    return {
        "status": "status",
        "total_bytes": total,
        "budget_bytes": budget,
        "over_budget": budget is not None and total > budget,
        "removable_bytes": removable,
        "categories": categories,
    }


def plan_storage_cleanup(
    settings: Settings,
    *,
    repository_root: Path,
    v3_parent: Path | None = None,
    dense_parent: Path | None = None,
) -> StorageCleanupPlanV1:
    """Read-only combined plan; any retention fault raises and removes nothing."""
    _root, corpus, v3, dense = _locations(settings, repository_root, v3_parent, dense_parent)
    v3_plan, dense_plan = _plans(settings, repository_root, v3, dense)
    leftovers = _leftovers(corpus, v3, dense)
    body = {
        "v3": None if v3_plan is None else v3_plan.plan_digest,
        "dense": None if dense_plan is None else dense_plan.plan_digest,
        "leftovers": [item.model_dump(mode="json") for item in leftovers],
    }
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    removable = sum(item.bytes for item in leftovers if item.keep_reason is None)
    removable += 0 if v3_plan is None else v3_plan.removable_bytes
    removable += 0 if dense_plan is None else dense_plan.removable_bytes
    return StorageCleanupPlanV1(
        v3_plan_digest=body["v3"], dense_plan_digest=body["dense"], leftovers=leftovers,
        removable_bytes=removable, plan_digest=digest)


def preview_storage_cleanup(
    settings: Settings,
    *,
    repository_root: Path,
    v3_parent: Path | None = None,
    dense_parent: Path | None = None,
) -> dict[str, object]:
    """The combined plan with each retention plan's builds and indexes listed."""
    _root, _corpus, v3, dense = _locations(settings, repository_root, v3_parent, dense_parent)
    plan = plan_storage_cleanup(
        settings, repository_root=repository_root, v3_parent=v3_parent, dense_parent=dense_parent)
    v3_plan, dense_plan = _plans(settings, repository_root, v3, dense)
    return {
        "status": "preview",
        "plan_digest": plan.plan_digest,
        "removable_bytes": plan.removable_bytes,
        "v3_builds": None if v3_plan is None else [item.model_dump(mode="json") for item in v3_plan.builds],
        "dense_indexes": None if dense_plan is None else [
            item.model_dump(mode="json") for item in dense_plan.indexes],
        "leftovers": [item.model_dump(mode="json") for item in plan.leftovers],
    }


def apply_storage_cleanup(
    settings: Settings,
    *,
    repository_root: Path,
    expected_plan_digest: str,
    v3_parent: Path | None = None,
    dense_parent: Path | None = None,
) -> dict[str, object]:
    """Remove exactly the previewed set: re-plan under every lock and require the same digest."""
    from stock_mates.retrieval.dense_retention import apply_dense_retention_locked
    from stock_mates.sec_corpus import blob_store_lock
    from stock_mates.sec_lexical_v3_materialization import parent_lock, tree_bytes
    from stock_mates.sec_lexical_v3_retention import apply_retention_locked

    root, corpus, v3, dense = _locations(settings, repository_root, v3_parent, dense_parent)
    with ExitStack() as locks:
        # Fixed order: V3 parent, dense parent, then the blob store.
        if v3 is not None:
            locks.enter_context(parent_lock(v3))
        if dense is not None:
            locks.enter_context(parent_lock(dense))
        if corpus is not None:
            locks.enter_context(blob_store_lock(corpus, exclusive=True))
        bytes_before = tree_bytes(root)
        plan = plan_storage_cleanup(
            settings, repository_root=repository_root, v3_parent=v3_parent, dense_parent=dense_parent)
        if plan.plan_digest != expected_plan_digest:
            raise RetentionError("retention_plan_changed", "The storage plan changed; nothing was removed.")
        v3_plan, dense_plan = _plans(settings, repository_root, v3, dense)
        removed: dict[str, object] = {"v3_builds": [], "dense_indexes": [], "leftovers": []}
        if v3_plan is not None:
            result = apply_retention_locked(v3, v3_plan, settings=settings)
            removed["v3_builds"] = [item.model_dump(mode="json") for item in result.removed]
        if dense_plan is not None:
            result = apply_dense_retention_locked(
                dense, dense_plan, settings=settings, repository_root=repository_root)
            removed["dense_indexes"] = [item.model_dump(mode="json") for item in result.removed]
        bases = {"v3": v3, "dense": dense, "blobs": None if corpus is None else corpus / BLOBS}
        for item in plan.leftovers:
            if item.keep_reason is not None:
                continue
            base = bases[item.location]
            target = base / item.path
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
            log_parent = corpus / OPERATIONS if item.location == "blobs" else base
            append_retention_log(log_parent, {
                "path": item.path, "location": item.location, "bytes": item.bytes,
                "reason": "abandoned_temporary"})
            removed["leftovers"].append(item.model_dump(mode="json"))
        return {"status": "removed", "removed": removed,
                "bytes_before": bytes_before, "bytes_after": tree_bytes(root)}


def _locations(settings, repository_root, v3_parent, dense_parent):
    from stock_mates.external_artifacts import resolve_external_artifact
    from stock_mates.sec_corpus import SecCorpusRootError, resolve_sec_corpus_root

    try:
        root = _external_root(settings, repository_root)
        corpus = resolve_sec_corpus_root(
            settings.effective_sec_corpus_root, repository_root=repository_root,
            external_artifacts_root=settings.external_artifacts_root)
        parents = [None if relative is None else resolve_external_artifact(
            settings.external_artifacts_root, Path(relative), repository_root=repository_root,
            expected_kind="directory") for relative in (v3_parent, dense_parent)]
    except (ValueError, SecCorpusRootError) as error:
        raise RetentionError("storage_location_invalid", "A storage location is missing or invalid.") from error
    # Areas measured separately must be disjoint so no byte is counted twice.
    areas = [path for path in parents if path is not None]
    if corpus is not None:
        areas += [corpus / BLOBS, corpus / OPERATIONS]
    for index, first in enumerate(areas):
        for second in areas[index + 1:]:
            if first == second or first.is_relative_to(second) or second.is_relative_to(first):
                raise RetentionError("storage_location_overlap", "Storage locations must not overlap.")
    return root, corpus, parents[0], parents[1]


def _runs_category(settings: Settings, root: Path, repository_root: Path, now: datetime) -> dict[str, object]:
    """Bytes of report run files, and the bytes the retention plan would remove.

    A missing receipt directory is zero and is not created. A path that leaves the
    external root, or a link, is unavailable and is not followed. Removable bytes
    use ``retention_plan`` with no active runs, so a run kept only by a live slot
    can be counted here; status still deletes nothing.
    """
    empty: dict[str, object] = {"bytes": 0, "removable_bytes": 0}
    relative = settings.effective_report_receipt_directory
    if relative is None:
        return empty
    raw = Path(relative)
    if raw.is_absolute() or not raw.parts or any(part in {"", ".", ".."} for part in raw.parts):
        return {**empty, "status": "unavailable"}
    candidate = root / raw
    if candidate.is_symlink():
        return {**empty, "status": "unavailable"}
    if not candidate.exists():
        return empty
    try:
        resolved = candidate.resolve(strict=True)
        repository = Path(repository_root).resolve(strict=True)
    except OSError:
        return {**empty, "status": "unavailable"}
    if (not resolved.is_relative_to(root) or resolved == root or resolved == repository
            or resolved.is_relative_to(repository)):
        return {**empty, "status": "unavailable"}
    if not resolved.is_dir():
        return empty
    try:
        store = ReportRunStore(resolved, repository_root=repository, create=False)
        plan = store.retention_plan(now, (), listed=LISTED_RUNS)
    except ReportRunUnavailable:
        return {**empty, "status": "unavailable"}
    return {"bytes": _runs_bytes(store), "removable_bytes": plan["removable_bytes"]}


def _runs_bytes(store) -> int:
    """Regular files under ``runs/`` plus the stage journals beside receipts."""
    total = tree_bytes(store.runs) if store.runs.is_dir() and not store.runs.is_symlink() else 0
    for child in store.directory.iterdir():
        marker = ".json"
        if marker not in child.name:
            continue
        run_id, suffix = child.name.split(marker, 1)
        if (len(run_id) != 32 or any(character not in "0123456789abcdef" for character in run_id)
                or suffix not in STAGE_JOURNALS.values()):
            continue
        try:
            info = child.lstat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode):
            total += info.st_size
    return total


def _external_root(settings: Settings, repository_root: Path) -> Path:
    if settings.external_artifacts_root is None:
        raise ValueError("external artifact root is not configured")
    root = Path(settings.external_artifacts_root)
    if not root.is_absolute() or root.is_symlink():
        raise ValueError("external artifact root must be an absolute non-link path")
    resolved = root.resolve(strict=True)
    repository = Path(repository_root).resolve(strict=True)
    if not resolved.is_dir() or resolved == repository or resolved.is_relative_to(repository):
        raise ValueError("external artifact root must be a directory outside the repository")
    return resolved


def _plans(settings, repository_root, v3, dense):
    from stock_mates.retrieval.dense_retention import plan_dense_retention
    from stock_mates.sec_lexical_v3_retention import plan_retention

    v3_plan = None if v3 is None else plan_retention(v3, settings=settings)
    dense_plan = None if dense is None else plan_dense_retention(
        dense, settings=settings, repository_root=repository_root)
    return v3_plan, dense_plan


def _retention_summary(kind, parent, settings, repository_root) -> tuple[dict[str, object], int]:
    from stock_mates.sec_lexical_v3_materialization import tree_bytes

    summary: dict[str, object] = {"bytes": tree_bytes(parent)}
    try:
        v3_plan, dense_plan = _plans(settings, repository_root, parent if kind == "v3" else None,
                                     parent if kind == "dense" else None)
    except RetentionError as error:
        return {**summary, "status": "unavailable", "code": error.code}, 0
    plan = v3_plan if kind == "v3" else dense_plan
    items = plan.builds if kind == "v3" else plan.indexes
    return {**summary, "status": "planned", "count": len(items), "kept": len(items) - len(plan.removable),
            "removable_bytes": plan.removable_bytes,
            "unbound_directory_count": len(plan.unbound_directories)}, plan.removable_bytes


def _blob_files(corpus: Path):
    """(path, size, is_blob) for regular files in the two-level blob layout."""
    base = corpus / BLOBS
    if not base.is_dir():
        return
    for shard in sorted(base.iterdir()):
        if not shard.is_dir() or shard.is_symlink():
            continue
        for path in sorted(shard.iterdir()):
            if path.is_file() and not path.is_symlink():
                yield path, os.lstat(path).st_size, bool(_DIGEST.fullmatch(path.name))


def _blob_bytes(corpus: Path) -> tuple[int, int]:
    sizes = [size for _path, size, is_blob in _blob_files(corpus) if is_blob]
    return sum(sizes), len(sizes)


def _leftovers(corpus: Path | None, v3: Path | None, dense: Path | None) -> tuple[LeftoverV1, ...]:
    """Abandoned temporaries; dense work directories holding evidence are kept and listed."""
    from stock_mates.retrieval.dense_incremental import WORK_PREFIX
    from stock_mates.sec_lexical_v3_materialization import tree_bytes

    items: list[LeftoverV1] = []
    for location, parent, prefix in (("v3", v3, V3_TEMPORARY_PREFIX), ("dense", dense, WORK_PREFIX)):
        if parent is None:
            continue
        for path in sorted(parent.iterdir()):
            if not (path.name.startswith(prefix) and path.is_dir() and not path.is_symlink()):
                continue
            reason = None
            if location == "dense" and (any((path / name).exists() for name in _DENSE_EVIDENCE)
                                        or any(path.glob("call-*"))):
                reason = "spent_evidence"
            items.append(LeftoverV1(location=location, path=path.name, bytes=tree_bytes(path),
                                    keep_reason=reason))
    if corpus is not None:
        for path, size, _is_blob in _blob_files(corpus):
            if _PART.fullmatch(path.name):
                items.append(LeftoverV1(
                    location="blobs", path=path.relative_to(corpus / BLOBS).as_posix(), bytes=size,
                    keep_reason=None))
    return tuple(items)


def _superseded_metadata(corpus: Path) -> dict[str, object]:
    """Metadata blobs only older operations reference. Reported; blobs are never removed here."""
    from stock_mates.sec_exact_acquisition import _operations

    latest: dict[str, str] = {}
    metadata: set[str] = set()
    kept: set[str] = set()
    try:
        for _receipt, artifacts in _operations(corpus):  # creation order: later wins
            for role, item in artifacts.items():
                if _METADATA_ROLE.fullmatch(role):
                    metadata.add(item.sha256)
                    latest[role] = item.sha256
                else:
                    kept.add(item.sha256)
        legacy = corpus / OPERATIONS / "inventory-v1.json"
        if legacy.exists():
            _collect_digests(json.loads(legacy.read_bytes()), kept)
    except (OSError, ValueError) as error:
        return {"status": "unavailable", "code": "storage_inventory_unreadable", "detail": type(error).__name__}
    superseded = metadata - kept - set(latest.values())
    sizes = [os.lstat(corpus / BLOBS / d[:2] / d).st_size for d in sorted(superseded)
             if (corpus / BLOBS / d[:2] / d).is_file()]
    return {"status": "measured", "count": len(sizes), "bytes": sum(sizes)}


def _collect_digests(value: object, digests: set[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "sha256" and isinstance(item, str):
                digests.add(item)
            else:
                _collect_digests(item, digests)
    elif isinstance(value, list):
        for item in value:
            _collect_digests(item, digests)
