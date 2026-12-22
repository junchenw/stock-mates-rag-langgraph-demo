"""Fail-closed retention for incremental dense indexes, sharing #1009's rules.

An index is kept when it is the latest bound index for its subject and profile,
when a company's current report preparation selects it (#1013), or when the
caller protects it. Saved reports and Library conversations never load an
index, so they are not references. An unreadable selection, binding or index
removes nothing.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.config import Settings
from stock_mates.retrieval.dense_incremental import (
    BINDINGS_DIRECTORY, INDEX_DIRECTORY, DenseBindingV1, _DIGEST, _parent,
    load_dense_bindings, load_prior_vectors,
)
from stock_mates.sec_lexical_v3_retention import (
    RetentionError, append_retention_log, selected_references,
)


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DenseRetentionIndexV1(_FrozenModel):
    index_digest: str
    build_id: str
    bytes: int
    binding_keys: tuple[str, ...]
    keep_reasons: tuple[str, ...]


class DenseRetentionPlanV1(_FrozenModel):
    schema_version: Literal["dense-index-retention-plan.v1"] = "dense-index-retention-plan.v1"
    indexes: tuple[DenseRetentionIndexV1, ...]
    unbound_directories: tuple[str, ...]
    bytes_before: int
    removable_bytes: int
    plan_digest: str

    @property
    def removable(self) -> tuple[DenseRetentionIndexV1, ...]:
        return tuple(item for item in self.indexes if not item.keep_reasons)


class DenseRetentionResultV1(_FrozenModel):
    status: Literal["applied"] = "applied"
    removed: tuple[DenseRetentionIndexV1, ...]
    bytes_before: int
    bytes_after: int


def plan_dense_retention(
    output_parent: Path,
    *,
    settings: Settings,
    repository_root: Path | None,
    protect_index_digests: Iterable[str] = (),
) -> DenseRetentionPlanV1:
    """Read-only retention plan; raises RetentionError rather than guess."""
    from stock_mates.sec_lexical_v3_materialization import tree_bytes

    parent = _resolve(output_parent)
    _builds, selected = selected_references(settings, parent)
    try:
        bindings = load_dense_bindings(parent)
    except ValueError as error:
        raise RetentionError("retention_binding_invalid", "A dense index binding is invalid.") from error
    latest: dict[str, DenseBindingV1] = {}
    by_index: dict[str, list[DenseBindingV1]] = {}
    for binding in bindings:
        by_index.setdefault(binding.index_digest, []).append(binding)
        current = latest.get(binding.scope_key)
        if current is None or (binding.published_at, binding.index_digest) > (
                current.published_at, current.index_digest):
            latest[binding.scope_key] = binding
    latest_digests = {item.index_digest for item in latest.values()}
    protected = set(protect_index_digests)
    indexes, unbound = [], []
    for path in sorted(parent.iterdir()):
        if not (_DIGEST.fullmatch(path.name) and path.is_dir() and not path.is_symlink()):
            continue
        if path.name not in by_index:
            unbound.append(path.name)
            continue
        try:
            load_prior_vectors(path / INDEX_DIRECTORY, expected_index_digest=path.name)
        except (ValueError, OSError) as error:
            raise RetentionError(
                "retention_index_unverifiable", "A bound dense index failed verification.") from error
        build_ids = {item.build_id for item in by_index[path.name]}
        if len(build_ids) != 1:
            raise RetentionError("retention_index_unverifiable", "Bindings disagree on an index build.")
        reasons = []
        if path.name in latest_digests:
            reasons.append("latest_for_scope")
        if path.name in selected:
            reasons.append("selected")
        if path.name in protected:
            reasons.append("protected")
        indexes.append(DenseRetentionIndexV1(
            index_digest=path.name, build_id=build_ids.pop(), bytes=tree_bytes(path),
            binding_keys=tuple(sorted(item.input_key for item in by_index[path.name])),
            keep_reasons=tuple(reasons)))
    if set(by_index) - {item.index_digest for item in indexes}:
        raise RetentionError("retention_index_unverifiable", "A binding names a missing index.")
    body = {
        "indexes": [item.model_dump(mode="json") for item in indexes],
        "unbound_directories": sorted(unbound),
    }
    plan_digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return DenseRetentionPlanV1(
        indexes=tuple(indexes), unbound_directories=tuple(sorted(unbound)),
        bytes_before=tree_bytes(parent),
        removable_bytes=sum(item.bytes for item in indexes if not item.keep_reasons),
        plan_digest=plan_digest)


def apply_dense_retention(
    output_parent: Path,
    plan: DenseRetentionPlanV1,
    *,
    settings: Settings,
    repository_root: Path | None,
    protect_index_digests: Iterable[str] = (),
) -> DenseRetentionResultV1:
    """Remove exactly the previewed indexes after re-planning to the same digest."""
    from stock_mates.sec_lexical_v3_materialization import parent_lock

    parent = _resolve(output_parent)
    with parent_lock(parent):
        return apply_dense_retention_locked(
            parent, plan, settings=settings, repository_root=repository_root,
            protect_index_digests=protect_index_digests)


def apply_dense_retention_locked(
    output_parent: Path,
    plan: DenseRetentionPlanV1,
    *,
    settings: Settings,
    repository_root: Path | None,
    protect_index_digests: Iterable[str] = (),
) -> DenseRetentionResultV1:
    """apply_dense_retention for a caller that already holds the output-parent lock."""
    from stock_mates.sec_lexical_v3_materialization import tree_bytes

    parent = _resolve(output_parent)
    current = plan_dense_retention(
        parent, settings=settings, repository_root=repository_root,
        protect_index_digests=protect_index_digests)
    if current.plan_digest != plan.plan_digest:
        raise RetentionError("retention_plan_changed", "The retention plan changed; nothing was removed.")
    removed = []
    for item in current.removable:
        # Bindings go first: an interrupted removal leaves an unbound directory,
        # which retention ignores, never a binding to a missing index.
        for key in item.binding_keys:
            (parent / BINDINGS_DIRECTORY / f"{key}.json").unlink()
        shutil.rmtree(parent / item.index_digest)
        append_retention_log(parent, {
            "index_digest": item.index_digest, "build_id": item.build_id,
            "bytes": item.bytes, "reason": "superseded",
        })
        removed.append(item)
    return DenseRetentionResultV1(
        removed=tuple(removed), bytes_before=current.bytes_before, bytes_after=tree_bytes(parent))


def _resolve(path: Path) -> Path:
    try:
        return _parent(path)
    except ValueError as error:
        raise RetentionError(
            "retention_output_parent_invalid", "A retention path is missing or invalid.") from error
