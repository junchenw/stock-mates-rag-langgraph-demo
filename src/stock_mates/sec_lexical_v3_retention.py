"""Fail-closed retention for external application V3 builds.

A build is kept when it is the latest bound build for its issuer/form scope, when a
company's current report preparation selects it (#1013), or when the caller
protects it. Everything else bound under the output parent is removable. Saved
reports and Library conversations are not references: they replay from their
sealed receipts and snapshots and never load a build. An unreadable selection or
an unverifiable binding or build removes nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.config import Settings
from stock_mates.sec_lexical_v3_materialization import (
    BINDINGS_DIRECTORY,
    RECEIPT_NAME,
    ApplicationV3BindingV1,
    ApplicationV3MaterializationError,
    binding_matches_receipt,
    load_bindings,
    parent_lock,
    load_verified_application_v3_files,
    tree_bytes,
)

LOG_NAME = "retention-log.jsonl"
_DIGEST = re.compile(r"[0-9a-f]{64}")


class RetentionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RetentionBuildV1(_FrozenModel):
    receipt_digest: str
    build_id: str
    bytes: int
    binding_keys: tuple[str, ...]
    keep_reasons: tuple[str, ...]


class RetentionPlanV1(_FrozenModel):
    schema_version: Literal["application-v3-retention-plan.v1"] = (
        "application-v3-retention-plan.v1"
    )
    builds: tuple[RetentionBuildV1, ...]
    unbound_directories: tuple[str, ...]
    bytes_before: int
    removable_bytes: int
    plan_digest: str

    @property
    def removable(self) -> tuple[RetentionBuildV1, ...]:
        return tuple(item for item in self.builds if not item.keep_reasons)


class RetentionResultV1(_FrozenModel):
    status: Literal["applied"] = "applied"
    removed: tuple[RetentionBuildV1, ...]
    bytes_before: int
    bytes_after: int


def plan_retention(
    output_parent: Path,
    *,
    settings: Settings,
    protect_receipt_digests: Iterable[str] = (),
) -> RetentionPlanV1:
    """Read-only retention plan; raises RetentionError rather than guess."""
    parent = _resolve(output_parent, "retention_output_parent_invalid")
    selected, _indexes = selected_references(settings, parent)
    try:
        bindings = load_bindings(parent)
    except ApplicationV3MaterializationError as error:
        raise RetentionError(error.code, "A materialization binding is invalid.") from error
    latest: dict[str, ApplicationV3BindingV1] = {}
    by_receipt: dict[str, list[ApplicationV3BindingV1]] = {}
    for binding in bindings:
        by_receipt.setdefault(binding.receipt_digest, []).append(binding)
        current = latest.get(binding.scope_key)
        if current is None or (binding.published_at, binding.receipt_digest) > (
                current.published_at, current.receipt_digest):
            latest[binding.scope_key] = binding
    latest_receipts = {item.receipt_digest for item in latest.values()}
    protected = set(protect_receipt_digests)
    builds = []
    unbound = []
    for path in sorted(parent.iterdir()):
        if not (_DIGEST.fullmatch(path.name) and path.is_dir() and not path.is_symlink()
                and (path / RECEIPT_NAME).is_file()):
            continue
        if path.name not in by_receipt:
            unbound.append(path.name)
            continue
        try:
            _root, _database, receipt = load_verified_application_v3_files(
                directory=path, expected_receipt_digest=path.name)
        except (ApplicationV3MaterializationError, OSError) as error:
            raise RetentionError(
                "retention_build_unverifiable", "A bound build failed verification.") from error
        if not all(binding_matches_receipt(item, receipt) for item in by_receipt[path.name]):
            raise RetentionError(
                "retention_build_unverifiable", "A binding names a different build.")
        reasons = []
        if path.name in latest_receipts:
            reasons.append("latest_for_scope")
        if path.name in selected:
            reasons.append("selected")
        if path.name in protected:
            reasons.append("protected")
        builds.append(RetentionBuildV1(
            receipt_digest=path.name, build_id=receipt.build_id, bytes=tree_bytes(path),
            binding_keys=tuple(sorted(item.input_key for item in by_receipt[path.name])),
            keep_reasons=tuple(reasons)))
    missing = set(by_receipt) - {item.receipt_digest for item in builds}
    if missing:
        raise RetentionError(
            "retention_build_unverifiable", "A binding names a missing build.")
    body = {
        "builds": [item.model_dump(mode="json") for item in builds],
        "unbound_directories": sorted(unbound),
    }
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return RetentionPlanV1(
        builds=tuple(builds), unbound_directories=tuple(sorted(unbound)),
        bytes_before=tree_bytes(parent),
        removable_bytes=sum(item.bytes for item in builds if not item.keep_reasons),
        plan_digest=digest)


def apply_retention(
    output_parent: Path,
    plan: RetentionPlanV1,
    *,
    settings: Settings,
    protect_receipt_digests: Iterable[str] = (),
) -> RetentionResultV1:
    """Remove exactly the previewed builds after re-planning to the same digest."""
    parent = _resolve(output_parent, "retention_output_parent_invalid")
    with parent_lock(parent):
        return apply_retention_locked(
            parent, plan, settings=settings, protect_receipt_digests=protect_receipt_digests)


def apply_retention_locked(
    output_parent: Path,
    plan: RetentionPlanV1,
    *,
    settings: Settings,
    protect_receipt_digests: Iterable[str] = (),
) -> RetentionResultV1:
    """apply_retention for a caller that already holds the output-parent lock."""
    parent = _resolve(output_parent, "retention_output_parent_invalid")
    current = plan_retention(
        parent, settings=settings, protect_receipt_digests=protect_receipt_digests)
    if current.plan_digest != plan.plan_digest:
        raise RetentionError("retention_plan_changed", "The retention plan changed; nothing was removed.")
    removed = []
    for build in current.removable:
        # Bindings go first: an interrupted removal leaves an unbound directory,
        # which retention ignores, never a binding to a missing build.
        for key in build.binding_keys:
            (parent / BINDINGS_DIRECTORY / f"{key}.json").unlink()
        shutil.rmtree(parent / build.receipt_digest)
        append_retention_log(parent, {
            "receipt_digest": build.receipt_digest, "build_id": build.build_id,
            "bytes": build.bytes, "reason": "superseded",
        })
        removed.append(build)
    return RetentionResultV1(
        removed=tuple(removed), bytes_before=current.bytes_before, bytes_after=tree_bytes(parent))


def selected_references(settings: Settings, parent: Path) -> tuple[set[str], set[str]]:
    """(V3 receipt digests, dense index digests) of every current report selection.

    A report preparation parent cannot be planned without the root holding its
    selections, so an unset root fails closed there instead of keeping nothing.
    """
    from stock_mates.report_preparation_store import (
        PREPARATION_DIRECTORY, PreparationStoreError, selected_digests)

    if settings.external_artifacts_root is None and PREPARATION_DIRECTORY in parent.parts:
        raise RetentionError(
            "retention_selection_unverifiable", "Report preparation selections are not configured.")
    try:
        return selected_digests(settings.external_artifacts_root)
    except (PreparationStoreError, OSError) as error:
        raise RetentionError(
            "retention_selection_unverifiable", "A report preparation selection is unreadable.") from error


def append_retention_log(parent: Path, record: dict[str, object]) -> None:
    """Append one durable removal record, stamped with its removal time."""
    line = json.dumps({
        "removed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), **record,
    }, sort_keys=True)
    with (parent / LOG_NAME).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _resolve(path: Path, code: str) -> Path:
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise RetentionError(code, "A retention path is missing or unreadable.") from error
