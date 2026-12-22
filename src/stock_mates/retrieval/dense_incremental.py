"""Create-only LanceDB index preparation that reuses compatible verified vectors.

An equal root inventory resolves through a create-only binding to its existing
index without writes or embedding calls. Otherwise only missing or incompatible
chunks are embedded; every published index is still complete and immutable.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from stock_mates.research.bindings import (
    ResolvedCorpusBindingV1, build_child_resolved_corpus_binding_v1,
)
from stock_mates.retrieval.artifact_publication import read_record, rename_directory, write_record
from stock_mates.retrieval.dense_contracts import (
    BoundQueryVectorV1, max_batch_inputs,
    EmbeddingPricingV1, FrozenDenseModel, dense_query, digest, input_token_ceiling, profile_for_pricing,
    validate_input, vector_bytes,
)
from stock_mates.retrieval.dense_materialization import (
    Dispatch, MaterializationLimitsV1, operation_accounting, rendered_digests,
)
from stock_mates.retrieval.lancedb_contracts import MANIFEST_TYPES
from stock_mates.retrieval.lancedb_index import (
    _content_digest, _dependency, _local_path, _schema, _unique_fields,
    load_lancedb_index, prepare_lancedb_index, publish_lancedb_manifest,
)

BINDINGS_DIRECTORY = "dense-bindings"
INDEX_DIRECTORY = "index"
WORK_PREFIX = ".tmp-dense-"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_SELF_SEARCH_TOLERANCE = 1e-4


class IncrementalDenseSpecV1(FrozenDenseModel):
    schema_version: Literal["incremental-dense-spec.v1"] = "incremental-dense-spec.v1"
    operation_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")
    candidate_head: str = Field(pattern=r"^[0-9a-f]{40}$")
    database_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    inventory: ResolvedCorpusBindingV1
    pricing: EmbeddingPricingV1
    limits: MaterializationLimitsV1

    @model_validator(mode="after")
    def _validate(self):
        if self.inventory.binding_kind != "root":
            raise ValueError("dense_operation_spec_invalid")
        profile_for_pricing(self.pricing)
        return self

    @property
    def profile(self):
        """The approved profile the spec's pricing embeds with (#1121); no spec field."""
        return profile_for_pricing(self.pricing)

    @property
    def spec_digest(self):
        return digest(self.schema_version, self.model_dump(mode="json"))


class DenseBindingV1(FrozenDenseModel):
    """Create-only link from one root inventory and profile to its verified index."""

    schema_version: Literal["dense-index-binding.v1"] = "dense-index-binding.v1"
    input_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    root_binding_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    subject_id: str
    scope_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    index_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    build_id: str
    published_at: str
    reused_from: str | None


@dataclass(frozen=True)
class PriorVectors:
    """Verified prior rows by chunk ID: (snapshot, candidate, rendered input, vector)."""

    index_digest: str
    rows: dict[str, tuple[str, str, str, tuple[float, ...]]]


def input_key(inventory, profile) -> str:
    return digest("dense-index-input.v1", [inventory.binding_digest, profile.profile_digest])


def scope_key(inventory, profile) -> str:
    return digest("dense-index-scope.v1", [
        inventory.subject_type, inventory.subject_id, profile.profile_digest])


def load_prior_vectors(directory: Path, *, expected_index_digest: str, profile=None) -> PriorVectors:
    """Verify a LanceDB index against its own manifest; needs no source database.

    Any approved profile verifies at its own dimensions (retention reads every index);
    with ``profile`` the index must also be that profile, so reuse never crosses profiles.
    """
    try:
        directory = _local_path(Path(directory))
        if not directory.is_dir() or not (directory / "vectors.lance").is_dir():
            raise ValueError("dense_reuse_unavailable")
        for path in directory.rglob("*"):
            _local_path(path)
        payload = json.loads((directory / "manifest.json").read_bytes(), object_pairs_hook=_unique_fields)
        manifest_type = MANIFEST_TYPES.get(payload.get("schema_version") if isinstance(payload, dict) else None)
        if manifest_type is None:
            raise ValueError("dense_reuse_unavailable")
        approved = [p.model_dump(mode="json") for p in manifest_type.APPROVED_PROFILES]
        # A V1/V2 manifest may omit its single profile; a local manifest always names its own.
        recorded = payload.get("profile", approved[0] if len(approved) == 1 else None)
        if recorded not in approved or profile is not None and recorded != profile.model_dump(mode="json"):
            raise ValueError("dense_reuse_profile_incompatible")
        manifest = manifest_type.model_validate(payload)
        if manifest.index_digest != expected_index_digest:
            raise ValueError("dense_reuse_identity_mismatch")
        dimensions = manifest.profile.dimensions
        table = _dependency().connect(directory).open_table("vectors", version=manifest.table_version)
        if table.version != manifest.table_version or table.schema != _schema(dimensions):
            raise ValueError("dense_reuse_table_incompatible")
        rows = table.to_arrow().to_pylist()
        entries = sorted(({k: r[k] for k in ("chunk_id", "candidate_digest", "rendered_input_digest")}
                          for r in rows), key=lambda r: r["chunk_id"])
        documents = dict(manifest.documents)
        if (entries != [e.model_dump() for e in manifest.entries]
                or any(r["snapshot_id"] not in documents for r in rows)
                or _content_digest(rows, dimensions) != manifest.content_digest):
            raise ValueError("dense_reuse_table_corrupt")
    except ValueError as error:
        if str(error).startswith("dense_reuse_"):
            raise
        raise ValueError("dense_reuse_unavailable") from None
    except Exception:
        raise ValueError("dense_reuse_unavailable") from None
    return PriorVectors(index_digest=expected_index_digest, rows={
        r["chunk_id"]: (r["snapshot_id"], r["candidate_digest"], r["rendered_input_digest"],
                        tuple(r["vector"])) for r in rows})


def plan_reuse(inventory, rendered_input_digests, prior: PriorVectors | None):
    """Reuse only exact chunk, snapshot, candidate and rendered-input matches."""
    reused, missing = {}, []
    for candidate in sorted(inventory.candidates, key=lambda c: c.chunk_id):
        row = prior.rows.get(candidate.chunk_id) if prior is not None else None
        if row is not None and row[:3] == (
                candidate.snapshot_id, candidate.candidate_digest,
                rendered_input_digests[candidate.chunk_id]):
            reused[candidate.chunk_id] = row[3]
        else:
            missing.append(candidate.chunk_id)
    return reused, tuple(missing)


def _groups(missing, profile):
    size = max_batch_inputs(profile)
    return tuple(tuple(missing[i:i + size]) for i in range(0, len(missing), size))


def preflight(spec, rendered, parent, *, prior, available_memory_bytes):
    """Pure readiness and ceilings for one preparation; writes nothing."""
    spec = IncrementalDenseSpecV1.model_validate(spec.model_dump(mode="python"))
    parent = _parent(parent)
    if set(rendered) != {c.chunk_id for c in spec.inventory.candidates}:
        raise ValueError("dense_inventory_mismatch")
    for text in rendered.values():
        validate_input(text)
    rd = rendered_digests(rendered)
    reused, missing = plan_reuse(spec.inventory, rd, prior)
    groups = _groups(missing, spec.profile)
    # Local profiles add a prefix, NFC growth and special tokens per input (#1121); OpenAI adds nothing.
    group_tokens = [sum(input_token_ceiling(spec.profile, rendered[k]) for k in g) for g in groups]
    tokens = sum(group_tokens)
    calls = len(groups)
    cost = math.ceil(Fraction(tokens * spec.pricing.micro_usd_per_million_tokens, 1_000_000))
    rows = len(rendered)
    dimensions = spec.profile.dimensions
    matrix_bytes = rows * dimensions * 4
    # Prior rows, Python float tuples for every row (32 bytes per value) and the
    # Arrow table built by prepare_lancedb_index, plus a fixed runtime reserve.
    memory = 2 * matrix_bytes + rows * dimensions * 32 + 64 * 1024 * 1024
    storage = 2 * matrix_bytes + (calls * 2 + 8) * 65536 + 16 * 1024 * 1024
    limits = spec.limits
    elapsed = calls * (60 + max(60, limits.minimum_dispatch_interval_seconds))
    if (calls > limits.max_calls or tokens > limits.max_input_tokens
            or cost > limits.max_cost_micro_usd or elapsed > limits.max_elapsed_seconds
            or max(group_tokens, default=0) > limits.tokens_per_minute
            or memory > min(limits.max_memory_bytes, available_memory_bytes)
            or storage > min(limits.max_storage_bytes, shutil.disk_usage(parent).free)):
        raise ValueError("dense_resource_ceiling_exceeded")
    payload = {
        "schema_version": "incremental-dense-preflight.v1",
        "spec_digest": spec.spec_digest, "candidate_head": spec.candidate_head,
        "parent_digest": digest("dense-index-parent.v1", str(parent)),
        "profile_digest": spec.profile.profile_digest,
        "binding_digest": spec.inventory.binding_digest,
        "inventory_digest": digest("dense-rendered-inventory.v1", rd),
        "reuse_index_digest": prior.index_digest if prior is not None else None,
        "reused_chunk_count": len(reused), "missing_chunk_ids": list(missing),
        "call_ceiling": calls, "input_token_ceiling": tokens,
        "cost_ceiling_micro_usd": cost, "dispatch_seconds_ceiling": elapsed,
        "memory_estimate_bytes": memory, "storage_ceiling_bytes": storage,
    }
    return {**payload, "preflight_digest": digest("incremental-dense-preflight.v1", payload)}


def bound_index(spec, rendered, parent):
    """Return the verified bound index for this inventory, or None when unbound."""
    parent = _parent(parent)
    path = parent / BINDINGS_DIRECTORY / f"{input_key(spec.inventory, spec.profile)}.json"
    if not path.exists():
        return None
    try:
        binding = DenseBindingV1.model_validate_json(path.read_bytes())
        if (binding.input_key, binding.root_binding_digest, binding.profile_digest) != (
                input_key(spec.inventory, spec.profile), spec.inventory.binding_digest,
                spec.profile.profile_digest):
            raise ValueError("binding input")
        index = load_lancedb_index(parent / binding.index_digest / INDEX_DIRECTORY,
                                   expected_digest=binding.index_digest, inventory=spec.inventory,
                                   rendered_digests=rendered_digests(rendered))
        if index.manifest.profile != spec.profile:
            raise ValueError("binding profile")
    except Exception:
        raise ValueError("dense_binding_invalid") from None
    return binding


def load_dense_bindings(parent: Path) -> tuple[DenseBindingV1, ...]:
    """Every dense binding under the parent; any unreadable binding fails closed."""
    directory = parent / BINDINGS_DIRECTORY
    if not directory.exists():
        return ()
    bindings = []
    for path in sorted(directory.iterdir()):
        try:
            if path.is_symlink() or not path.is_file() or path.suffix != ".json":
                raise ValueError("entry")
            binding = DenseBindingV1.model_validate_json(path.read_bytes())
        except Exception:
            raise ValueError("dense_binding_invalid") from None
        if path.stem != binding.input_key:
            raise ValueError("dense_binding_invalid")
        bindings.append(binding)
    return tuple(bindings)


def prepare_incremental(spec, rendered, parent, *, expected_preflight_digest, available_memory_bytes,
                        adapter_factory, verify_source, reuse_from=None, expected_reuse_index_digest=None,
                        retention_settings=None, repository_root=None, clock=None, sleep=None, now=None):
    """Bind, recover or create one complete verified index under an output parent."""
    from stock_mates.sec_lexical_v3_materialization import parent_lock, tree_bytes

    if (reuse_from is None) != (expected_reuse_index_digest is None):
        raise ValueError("dense_reuse_arguments_invalid")
    spec = IncrementalDenseSpecV1.model_validate(spec.model_dump(mode="python"))
    parent = _parent(parent)
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    now = now or (lambda: datetime.now(timezone.utc))
    rd = rendered_digests(rendered)
    with parent_lock(parent):
        bytes_before = tree_bytes(parent)
        binding = bound_index(spec, rendered, parent) or _recover_unbound(spec, rd, parent, now)
        if binding is not None:
            return _reused_result(spec, binding, parent, bytes_before)
        _refuse_spent(spec, parent)
        prior = None
        if reuse_from is not None:
            prior = load_prior_vectors(reuse_from, expected_index_digest=expected_reuse_index_digest,
                                       profile=spec.profile)
        ready = preflight(spec, rendered, parent, prior=prior, available_memory_bytes=available_memory_bytes)
        if ready["preflight_digest"] != expected_preflight_digest:
            raise ValueError("dense_preflight_identity_mismatch")
        verify_source()
        reused, missing = plan_reuse(spec.inventory, rd, prior)
        work = parent / f"{WORK_PREFIX}{uuid.uuid4().hex}"
        work.mkdir(mode=0o700)
        write_record(work / "started.json", ready)
        started = clock()
        adapter = None
        try:
            vectors = dict(reused)
            if missing:
                adapter = adapter_factory()
                dispatch = Dispatch(spec, work, adapter, clock, sleep, started)
                for group in _groups(missing, spec.profile):
                    returned = dispatch.call("chunks", tuple(rendered[k] for k in group),
                                             tuple(rd[k] for k in group))
                    for key, values in zip(group, returned, strict=True):
                        vectors[key] = tuple(values)
                adapter.close()
                adapter = None
            directory = work / INDEX_DIRECTORY
            manifest = prepare_lancedb_index(directory, inventory=spec.inventory,
                                             rendered_digests=rd, vectors=vectors, profile=spec.profile)
            # Full reads: prepare_lancedb_index's pinned verification, this byte
            # comparison and the loader's readback after manifest publication.
            table = _dependency().connect(directory).open_table("vectors", version=manifest.table_version)
            stored = {r["chunk_id"]: vector_bytes(tuple(r["vector"])) for r in table.to_arrow().to_pylist()}
            if any(stored[key] != vector_bytes(values) for key, values in vectors.items()):
                raise ValueError("dense_vector_mismatch")
            publish_lancedb_manifest(directory, manifest)
            index = load_lancedb_index(directory, expected_digest=manifest.index_digest,
                                       inventory=spec.inventory, rendered_digests=rd)
            _self_search(spec, index, rd, vectors)
            verify_source()
            accounting = operation_accounting(work)
            if accounting["unknown_operations"] or accounting["intents"] != ready["call_ceiling"]:
                raise ValueError("dense_operation_accounting_incomplete")
            if spec.limits.max_elapsed_seconds < clock() - started:
                raise ValueError("dense_elapsed_limit_exceeded")
            row_bytes = spec.profile.dimensions * 4
            result = {
                "schema_version": "incremental-dense-result.v1", "outcome": "succeeded",
                "status": "created", "spec_digest": spec.spec_digest, "prepared_at": _utc(now),
                "preflight_digest": ready["preflight_digest"], "candidate_head": spec.candidate_head,
                "index_digest": manifest.index_digest, "binding_digest": spec.inventory.binding_digest,
                "profile_digest": spec.profile.profile_digest,
                "reuse_index_digest": prior.index_digest if prior is not None else None,
                "coverage": len(vectors), "reused_vectors": len(reused), "embedded_vectors": len(missing),
                "accounting": accounting,
                "storage": {
                    "copied_vector_bytes": len(reused) * row_bytes,
                    "embedded_vector_bytes": len(missing) * row_bytes,
                    "index_bytes_written": tree_bytes(directory),
                    "verification_full_table_reads": 3, "verification_rows_read": 3 * len(vectors),
                    "verification_searches": 1,
                },
            }
            write_record(work / "result.json", result)
            temporary_bytes = tree_bytes(work)
        except BaseException:
            _abandon(work, spec)
            raise
        finally:
            if adapter is not None:
                adapter.close()
        final = parent / manifest.index_digest
        if final.exists():
            # An equal index already exists (e.g. another inventory with the same
            # manifest). Bind it only if it verifies for this inventory.
            try:
                load_lancedb_index(final / INDEX_DIRECTORY, expected_digest=manifest.index_digest,
                                   inventory=spec.inventory, rendered_digests=rd)
            except Exception:
                raise ValueError("dense_output_conflict") from None
            _abandon(work, spec, code="dense_output_already_published", outcome="not_published")
        else:
            rename_directory(work, final)
        binding = _bind(parent, spec, manifest.index_digest, now,
                        reused_from=prior.index_digest if prior is not None else None)
        retention = None
        if retention_settings is not None:
            retention = run_retention(parent, retention_settings, repository_root, manifest.index_digest)
        return {**result, "directory": str(final / INDEX_DIRECTORY), "binding": binding.model_dump(mode="json"),
                "storage": {**result["storage"], "temporary_bytes_at_publish": temporary_bytes,
                            "parent_bytes_before": bytes_before, "parent_bytes_after": tree_bytes(parent)},
                "retention": retention}


def run_retention(parent, settings, repository_root, index_digest):
    """Post-publish cleanup under the caller's lock; failures are reported, not raised."""
    from stock_mates.retrieval.dense_retention import apply_dense_retention_locked, plan_dense_retention
    from stock_mates.sec_lexical_v3_retention import RetentionError

    try:
        plan = plan_dense_retention(parent, settings=settings, repository_root=repository_root,
                                    protect_index_digests=(index_digest,))
        return apply_dense_retention_locked(
            parent, plan, settings=settings, repository_root=repository_root,
            protect_index_digests=(index_digest,)).model_dump(mode="json")
    except RetentionError as error:
        return {"status": "skipped", "code": error.code}
    except Exception:
        return {"status": "failed", "code": "retention_failed"}


def _parent(parent) -> Path:
    from stock_mates.sec_lexical_v3_materialization import BINDINGS_DIRECTORY as V3_BINDINGS, RECEIPT_NAME

    try:
        parent = _local_path(Path(parent)).resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("dense_parent_invalid") from None
    if not parent.is_dir() or (parent / V3_BINDINGS).exists() or any(
            (child / RECEIPT_NAME).exists() for child in parent.iterdir() if child.is_dir()):
        raise ValueError("dense_parent_invalid")
    return parent


def _refuse_spent(spec, parent):
    """An operation ID is single-use: any retained record of this spec refuses it."""
    for child in parent.iterdir():
        if not (child.is_dir() and (child.name.startswith(WORK_PREFIX) or _DIGEST.fullmatch(child.name))):
            continue
        record = child / "started.json"
        try:
            spent = record.exists() and read_record(record).get("spec_digest") == spec.spec_digest
        except Exception:
            raise ValueError("dense_operation_record_invalid") from None
        if spent:
            raise ValueError("dense_operation_spent")


def _recover_unbound(spec, rd, parent, now):
    """Bind a published index that a crash left unbound, if it verifies for this inventory."""
    bound = {item.index_digest for item in load_dense_bindings(parent)}
    for child in sorted(parent.iterdir()):
        if not (_DIGEST.fullmatch(child.name) and child.is_dir()) or child.name in bound:
            continue
        try:
            result = read_record(child / "result.json")
        except Exception:
            continue
        if (result.get("binding_digest"), result.get("profile_digest"), result.get("index_digest")) != (
                spec.inventory.binding_digest, spec.profile.profile_digest, child.name):
            continue
        try:
            load_lancedb_index(child / INDEX_DIRECTORY, expected_digest=child.name,
                               inventory=spec.inventory, rendered_digests=rd)
        except Exception:
            raise ValueError("dense_output_conflict") from None
        # Keep the original preparation time, so recovery never makes an older
        # index look newer than one published after it.
        prepared_at = result.get("prepared_at")
        return _bind(parent, spec, child.name, (lambda: datetime.fromisoformat(prepared_at))
                     if isinstance(prepared_at, str) else now,
                     reused_from=result.get("reuse_index_digest"))
    return None


def _utc(now):
    value = now()
    if value.tzinfo is None:
        raise ValueError("dense_clock_invalid")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _bind(parent, spec, index_digest, now, *, reused_from):
    binding = DenseBindingV1(
        input_key=input_key(spec.inventory, spec.profile), root_binding_digest=spec.inventory.binding_digest,
        profile_digest=spec.profile.profile_digest, subject_id=spec.inventory.subject_id,
        scope_key=scope_key(spec.inventory, spec.profile), index_digest=index_digest, build_id=spec.inventory.build_id,
        published_at=_utc(now),
        reused_from=reused_from,
    )
    directory = parent / BINDINGS_DIRECTORY
    directory.mkdir(mode=0o700, exist_ok=True)
    write_record(directory / f"{binding.input_key}.json", binding.model_dump(mode="json"))
    return binding


def _reused_result(spec, binding, parent, bytes_before):
    return {
        "schema_version": "incremental-dense-result.v1", "outcome": "succeeded", "status": "reused",
        "spec_digest": spec.spec_digest, "index_digest": binding.index_digest,
        "binding_digest": spec.inventory.binding_digest, "profile_digest": spec.profile.profile_digest,
        "directory": str(parent / binding.index_digest / INDEX_DIRECTORY),
        "binding": binding.model_dump(mode="json"),
        "coverage": len(spec.inventory.candidates), "reused_vectors": len(spec.inventory.candidates),
        "embedded_vectors": 0, "accounting": {"intents": 0, "receipts": 0},
        # bound_index verified the whole table once through the product loader.
        "storage": {"copied_vector_bytes": 0, "embedded_vector_bytes": 0, "index_bytes_written": 0,
                    "verification_full_table_reads": 1,
                    "verification_rows_read": len(spec.inventory.candidates),
                    "temporary_bytes_at_publish": 0, "parent_bytes_before": bytes_before,
                    "parent_bytes_after": bytes_before},
        "retention": None,
    }


def _self_search(spec, index, rd, vectors):
    """Zero-call search proof: a stored vector must retrieve its own chunk."""
    root = spec.inventory
    profile = spec.profile
    child = build_child_resolved_corpus_binding_v1(root=root, documents=root.documents, candidates=root.candidates)
    probe = min(vectors)
    query = dense_query(
        profile=profile,
        request_digest=digest("dense-index-self-search-request.v1", [root.binding_digest, probe]),
        binding_digest=child.binding_digest, need_id="dense-index-self-search-01",
        objective="Dense index self-search verification.",
    )
    values = vectors[probe]
    vector = BoundQueryVectorV1(query_digest=query.query_digest, profile_digest=profile.profile_digest,
                                values=values, vector_digest=hashlib.sha256(vector_bytes(values)).hexdigest())
    rankings, _top, scores = index.search_with_scores((query,), (vector,), child, root=root, rendered_digests=rd)
    ranked = dict(zip(rankings[0], scores[0], strict=True))
    if probe not in ranked or ranked[probe] < 1 - _SELF_SEARCH_TOLERANCE:
        raise ValueError("dense_search_proof_invalid")


def _abandon(work, spec, *, code="dense_incremental_failed", outcome="failed"):
    """Keep paid evidence as a spent operation; remove a work directory that spent nothing."""
    if not work.exists():
        return
    if any(work.glob("call-*.intent.json")):
        try:
            write_record(work / "failure.json", {
                "schema_version": "incremental-dense-failure.v1", "outcome": outcome,
                "spec_digest": spec.spec_digest, "code": code,
                "accounting": operation_accounting(work),
            })
        except (OSError, ValueError):
            pass
    else:
        shutil.rmtree(work, ignore_errors=True)
