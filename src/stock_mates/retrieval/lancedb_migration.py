"""Create-only import of verified NumPy vectors into immutable LanceDB."""
from __future__ import annotations

import stat
import shutil
import time
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from stock_mates.research.bindings import ResolvedCorpusBindingV1
from stock_mates.retrieval.artifact_publication import read_record, write_record
from stock_mates.retrieval.dense_contracts import FrozenDenseModel, digest, vector_bytes
from stock_mates.retrieval.dense_index import load_dense_index
from stock_mates.retrieval.dense_materialization import rendered_digests, sha256_file
from stock_mates.retrieval.lancedb_contracts import LanceDBIndexManifestV2
from stock_mates.retrieval.lancedb_index import (
    _local_path, load_lancedb_index, prepare_lancedb_index, publish_lancedb_manifest,
)


class LanceDBMigrationLimitsV1(FrozenDenseModel):
    max_elapsed_seconds: int = Field(gt=0, strict=True)
    max_memory_bytes: int = Field(gt=0, strict=True)
    max_storage_bytes: int = Field(gt=0, strict=True)


class LanceDBMigrationSpecV1(FrozenDenseModel):
    schema_version: Literal["lancedb-migration-spec.v1"] = "lancedb-migration-spec.v1"
    operation_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")
    candidate_head: str = Field(pattern=r"^[0-9a-f]{40}$")
    database_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_index_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_matrix_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    inventory: ResolvedCorpusBindingV1
    limits: LanceDBMigrationLimitsV1

    @model_validator(mode="after")
    def _root_inventory(self):
        if self.inventory.binding_kind != "root":
            raise ValueError("lancedb_migration_requires_root")
        return self

    @property
    def spec_digest(self):
        return digest(self.schema_version, self.model_dump(mode="json"))


def _receipt_fingerprint(source: Path):
    receipts = tuple(sorted(source.glob("call-*.receipt.json")))
    if not receipts:
        return 0, None
    values = tuple((path.name, sha256_file(path)) for path in receipts)
    return len(values), digest("dense-materialization-receipts.v1", values)


def _source_file(path: Path) -> Path:
    if (not path.is_file() or path.is_symlink()
        or (hasattr(path, "is_junction") and path.is_junction())
        or getattr(path.lstat(), "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
        raise ValueError("lancedb_migration_source_path_invalid")
    return path


def source_artifact_state(source: Path):
    source = _local_path(Path(source))
    manifest = _source_file(source / "manifest.json")
    matrix = _source_file(source / "vectors.npy")
    for receipt in source.glob("call-*.receipt.json"):
        _source_file(receipt)
    count, receipts = _receipt_fingerprint(source)
    return {
        "manifest_sha256": sha256_file(manifest),
        "matrix_sha256": sha256_file(matrix),
        "receipt_count": count,
        "receipts_digest": receipts,
    }


def _load_source_index(spec, rendered, source):
    state = source_artifact_state(source)
    if (state["manifest_sha256"] != spec.source_manifest_sha256
        or state["matrix_sha256"] != spec.source_matrix_sha256):
        raise ValueError("lancedb_migration_source_identity_mismatch")
    index = load_dense_index(
        source, expected_digest=spec.source_index_digest,
        inventory=spec.inventory, rendered_digests=rendered_digests(rendered),
    )
    if index.manifest.matrix_sha256 != spec.source_matrix_sha256:
        raise ValueError("lancedb_migration_source_identity_mismatch")
    return index, state


def _vectors(index):
    return {
        entry.chunk_id: tuple(float(value) for value in index._matrix[row])
        for row, entry in enumerate(index.manifest.entries)
    }


def _compare_vectors(source_index, native_index):
    source = {
        entry.chunk_id: vector_bytes(tuple(float(value) for value in source_index._matrix[row]))
        for row, entry in enumerate(source_index.manifest.entries)
    }
    rows = native_index._table.to_arrow().to_pylist()
    destination = {row["chunk_id"]: vector_bytes(tuple(row["vector"])) for row in rows}
    if source.keys() != destination.keys() or any(source[key] != destination[key] for key in source):
        raise ValueError("lancedb_migration_vector_mismatch")
    return len(source)


def preflight(spec, rendered, source, destination, *, available_memory_bytes):
    spec = LanceDBMigrationSpecV1.model_validate(spec.model_dump(mode="python"))
    source, destination = _local_path(Path(source)), _local_path(Path(destination))
    if (destination.exists() or destination.is_symlink() or not destination.parent.is_dir()
        or source == destination or source in destination.parents or destination in source.parents):
        raise ValueError("lancedb_migration_destination_not_fresh")
    index, state = _load_source_index(spec, rendered, source)
    matrix_bytes = len(index.manifest.entries) * index.manifest.profile.dimensions * 4
    memory = 2 * matrix_bytes + 64 * 1024 * 1024
    storage = 4 * matrix_bytes + 16 * 1024 * 1024
    if (memory > min(spec.limits.max_memory_bytes, available_memory_bytes)
        or storage > min(spec.limits.max_storage_bytes, shutil.disk_usage(destination.parent).free)):
        raise ValueError("lancedb_migration_resource_ceiling_exceeded")
    rd = rendered_digests(rendered)
    payload = {
        "schema_version": "lancedb-migration-preflight.v1",
        "spec_digest": spec.spec_digest,
        "candidate_head": spec.candidate_head,
        "destination_digest": digest("lancedb-migration-destination.v1", str(destination.resolve())),
        "source_index_digest": spec.source_index_digest,
        "source_manifest_sha256": state["manifest_sha256"],
        "source_matrix_sha256": state["matrix_sha256"],
        "source_binding_digest": spec.inventory.binding_digest,
        "source_rendered_inventory_digest": digest("dense-rendered-inventory.v1", rd),
        "source_receipt_count": state["receipt_count"],
        "source_receipts_digest": state["receipts_digest"],
        "coverage": len(index.manifest.entries),
        "memory_estimate_bytes": memory,
        "storage_ceiling_bytes": storage,
    }
    return {**payload, "preflight_digest": digest("lancedb-migration-preflight.v1", payload)}


def convert(spec, rendered, source, destination, *, expected_preflight_digest,
            available_memory_bytes, verify_source, clock=None):
    clock = clock or time.monotonic
    started = clock()
    source, destination = Path(source), Path(destination)
    ready = preflight(
        spec, rendered, source, destination,
        available_memory_bytes=available_memory_bytes,
    )
    if ready["preflight_digest"] != expected_preflight_digest:
        raise ValueError("lancedb_migration_preflight_identity_mismatch")
    verify_source()
    source_index, original_state = _load_source_index(spec, rendered, source)
    if (original_state["receipt_count"] != ready["source_receipt_count"]
        or original_state["receipts_digest"] != ready["source_receipts_digest"]):
        raise ValueError("lancedb_migration_source_changed")
    rd = rendered_digests(rendered)
    provenance = {
        "source_index_digest": spec.source_index_digest,
        "source_manifest_sha256": spec.source_manifest_sha256,
        "source_matrix_sha256": spec.source_matrix_sha256,
        "source_database_sha256": spec.database_sha256,
        "source_binding_digest": spec.inventory.binding_digest,
        "source_rendered_inventory_digest": digest("dense-rendered-inventory.v1", rd),
    }
    try:
        manifest = prepare_lancedb_index(
            destination, inventory=spec.inventory, rendered_digests=rd,
            vectors=_vectors(source_index), migration_provenance=provenance, profile=source_index.manifest.profile,
        )
        if type(manifest) is not LanceDBIndexManifestV2:
            raise ValueError("lancedb_migration_manifest_invalid")
        from stock_mates.retrieval.lancedb_index import _dependency, _verify_table
        table = _dependency().connect(destination).open_table("vectors", version=manifest.table_version)
        _verify_table(table, manifest, spec.inventory, rd)
        from stock_mates.retrieval.lancedb_index import VerifiedLanceDBIndex
        coverage = _compare_vectors(source_index, VerifiedLanceDBIndex(manifest, table))
        verify_source()
        if source_artifact_state(source) != original_state:
            raise ValueError("lancedb_migration_source_changed")
        elapsed = clock() - started
        if elapsed > spec.limits.max_elapsed_seconds:
            raise ValueError("lancedb_migration_elapsed_limit_exceeded")
        result = {
            "schema_version": "lancedb-migration-result.v1",
            "outcome": "succeeded",
            "spec_digest": spec.spec_digest,
            "preflight_digest": ready["preflight_digest"],
            "candidate_head": spec.candidate_head,
            "index_digest": manifest.index_digest,
            "content_digest": manifest.content_digest,
            "source_index_digest": spec.source_index_digest,
            "source_receipt_count": original_state["receipt_count"],
            "source_receipts_digest": original_state["receipts_digest"],
            "coverage": coverage,
            "source_unchanged": True,
            "provider_calls": 0,
            "embedding_calls": 0,
            "elapsed_seconds": elapsed,
        }
        result["result_digest"] = digest(
            "lancedb-migration-result.v1", result,
        )
        write_record(destination / "result.json", result)
        # This atomic link is the commit point and the final operation that can fail.
        publish_lancedb_manifest(destination, manifest)
        return result
    except BaseException:
        if destination.is_dir() and not (destination / "manifest.json").exists():
            try:
                write_record(destination / "failure.json", {
                    "schema_version": "lancedb-migration-failure.v1",
                    "outcome": "failed", "spec_digest": spec.spec_digest,
                    "code": "lancedb_migration_failed",
                })
            except (OSError, ValueError):
                pass
        raise


def verify_migration(spec, rendered, source, destination, *, expected_index_digest,
                     expected_result_digest, verify_source):
    """Verify through the product loader first, then compare every source byte."""
    source, destination = Path(source), Path(destination)
    rd = rendered_digests(rendered)
    native = load_lancedb_index(
        destination, expected_digest=expected_index_digest,
        inventory=spec.inventory, rendered_digests=rd,
    )
    if type(native.manifest) is not LanceDBIndexManifestV2:
        raise ValueError("lancedb_migration_manifest_invalid")
    source_index, before = _load_source_index(spec, rendered, source)
    result = read_record(destination / "result.json")
    unsigned = {key: value for key, value in result.items() if key != "result_digest"}
    manifest = native.manifest
    if (result.get("result_digest") != expected_result_digest
        or digest("lancedb-migration-result.v1", unsigned) != expected_result_digest
        or result.get("outcome") != "succeeded"
        or result.get("spec_digest") != spec.spec_digest
        or result.get("index_digest") != expected_index_digest
        or result.get("source_index_digest") != spec.source_index_digest
        or result.get("source_receipt_count") != before["receipt_count"]
        or result.get("source_receipts_digest") != before["receipts_digest"]
        or result.get("source_unchanged") is not True
        or result.get("provider_calls") != 0 or result.get("embedding_calls") != 0
        or result.get("coverage") != len(spec.inventory.candidates)
        or manifest.source_index_digest != spec.source_index_digest
        or manifest.source_manifest_sha256 != spec.source_manifest_sha256
        or manifest.source_matrix_sha256 != spec.source_matrix_sha256
        or manifest.source_database_sha256 != spec.database_sha256
        or manifest.source_binding_digest != spec.inventory.binding_digest
        or manifest.source_rendered_inventory_digest != digest("dense-rendered-inventory.v1", rd)):
        raise ValueError("lancedb_migration_proof_invalid")
    if _compare_vectors(source_index, native) != result["coverage"]:
        raise ValueError("lancedb_migration_proof_invalid")
    verify_source()
    if source_artifact_state(source) != before:
        raise ValueError("lancedb_migration_source_changed")
    return result
