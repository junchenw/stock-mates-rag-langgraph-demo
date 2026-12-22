"""Immutable local LanceDB artifacts and native exhaustive cosine search."""
from __future__ import annotations

import hashlib
import json
import math
import stat
from dataclasses import dataclass
from pathlib import Path

from stock_mates.retrieval.dense_contracts import (
    DenseUnavailable, digest, fuse_dense_rankings, normalized_vector, vector_bytes,
)
from stock_mates.retrieval.lancedb_contracts import (
    LANCEDB_VERSION, MANIFEST_TYPES, NATIVE_EXECUTION, LanceDBIndexManifestV1, LanceDBIndexManifestV2,
    LanceDBIndexManifestV3,
)
from stock_mates.retrieval.artifact_publication import write_bytes


def _dependency():
    import lancedb
    if lancedb.__version__ != LANCEDB_VERSION:
        raise DenseUnavailable("dense_dependency_incompatible")
    return lancedb


def _local_path(directory):
    if (not isinstance(directory, Path) or directory.as_posix().startswith("//")
        or any(part == ".." or ":" in part for part in directory.parts if part != directory.anchor)):
        raise ValueError("dense_artifact_path_invalid")
    absolute = directory.absolute()
    for path in (absolute, *absolute.parents):
        if path.is_symlink() or (path.exists() and getattr(path.lstat(), "st_file_attributes", 0)
                                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise ValueError("dense_artifact_path_invalid")
    return absolute


def _schema(dimensions):
    import pyarrow as pa
    return pa.schema([
        pa.field("chunk_id", pa.string(), nullable=False),
        pa.field("snapshot_id", pa.string(), nullable=False),
        pa.field("candidate_digest", pa.string(), nullable=False),
        pa.field("rendered_input_digest", pa.string(), nullable=False),
        pa.field("vector", pa.list_(pa.float32(), dimensions), nullable=False),
    ])


def _content_digest(rows, dimensions):
    """Logical content independent of database file layout and row order."""
    values = []
    for row in sorted(rows, key=lambda r: r["chunk_id"]):
        vector = normalized_vector(row["vector"], dimensions)
        if tuple(row["vector"]) != vector:
            raise ValueError("dense_vector_not_float32")
        values.append({**{k: row[k] for k in (
            "chunk_id", "snapshot_id", "candidate_digest", "rendered_input_digest",
        )}, "vector_sha256": hashlib.sha256(vector_bytes(vector)).hexdigest()})
    return digest("lancedb-row-content.v1", values)


def _metadata(inventory, rendered_digests):
    return [dict(chunk_id=c.chunk_id, snapshot_id=c.snapshot_id,
                 candidate_digest=c.candidate_digest, rendered_input_digest=rendered_digests[c.chunk_id])
            for c in sorted(inventory.candidates, key=lambda c: c.chunk_id)]


def _verify_table(table, manifest, inventory, rendered_digests):
    dimensions = manifest.profile.dimensions
    if table.version != manifest.table_version or table.schema != _schema(dimensions):
        raise DenseUnavailable("dense_table_incompatible")
    rows = table.to_arrow().to_pylist()
    metadata = [{k: r[k] for k in ("chunk_id", "snapshot_id", "candidate_digest", "rendered_input_digest")}
                for r in rows]
    if sorted(metadata, key=lambda r: r["chunk_id"]) != _metadata(inventory, rendered_digests):
        raise DenseUnavailable("dense_inventory_mismatch")
    if _content_digest(rows, dimensions) != manifest.content_digest:
        raise DenseUnavailable("dense_table_corrupt")


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("dense_manifest_duplicate_field")
        result[key] = value
    return result


def prepare_lancedb_index(directory: Path, *, inventory, rendered_digests, vectors,
                          migration_provenance=None, profile):
    """Create and verify an unpublished table at a fresh destination."""
    from stock_mates.research.bindings import ResolvedCorpusBindingV1
    inventory = ResolvedCorpusBindingV1.model_validate(inventory.model_dump(mode="python"))
    if inventory.binding_kind != "root":
        raise ValueError("dense_inventory_requires_root")
    directory = _local_path(directory)
    metadata = _metadata(inventory, rendered_digests)
    if set(vectors) != {r["chunk_id"] for r in metadata}:
        raise ValueError("dense_inventory_mismatch")
    rows = [{**r, "vector": tuple(vectors[r["chunk_id"]])} for r in metadata]
    if profile not in (*LanceDBIndexManifestV1.APPROVED_PROFILES, *LanceDBIndexManifestV3.APPROVED_PROFILES) or (
            migration_provenance is not None and profile not in LanceDBIndexManifestV1.APPROVED_PROFILES):
        raise ValueError("dense_index_incompatible")
    content = _content_digest(rows, profile.dimensions)
    lancedb = _dependency()
    import pyarrow as pa
    data = pa.Table.from_pylist(rows, schema=_schema(profile.dimensions))
    directory.mkdir(exist_ok=False)
    table = lancedb.connect(directory).create_table("vectors", data=data, mode="create")
    manifest_type = (LanceDBIndexManifestV2 if migration_provenance is not None
                     else LanceDBIndexManifestV1 if profile in LanceDBIndexManifestV1.APPROVED_PROFILES
                     else LanceDBIndexManifestV3)
    manifest = manifest_type(
        profile=profile, table_version=table.version,
        build_id=inventory.build_id, build_digest=inventory.build_digest,
        corpus_digest=inventory.corpus_digest, source_scope_digest=inventory.source_scope_digest,
        documents=tuple((d.snapshot_id, digest("dense-document.v1", d.model_dump(mode="json"))) for d in inventory.documents),
        entries=tuple({k: r[k] for k in ("chunk_id", "candidate_digest", "rendered_input_digest")} for r in metadata),
        content_digest=content,
        **(migration_provenance or {}),
    )
    pinned = lancedb.connect(directory).open_table("vectors", version=manifest.table_version)
    _verify_table(pinned, manifest, inventory, rendered_digests)
    return manifest


def publish_lancedb_manifest(directory: Path, manifest) -> None:
    """Atomically publish the final completion marker after all verification."""
    write_bytes(Path(directory) / "manifest.json", manifest.model_dump_json().encode("utf-8"))


def load_lancedb_index(directory: Path, *, expected_digest: str, inventory, rendered_digests):
    """Open only existing verified content at its published version."""
    from stock_mates.research.bindings import ResolvedCorpusBindingV1
    inventory = ResolvedCorpusBindingV1.model_validate(inventory.model_dump(mode="python"))
    if inventory.binding_kind != "root":
        raise ValueError("dense_inventory_requires_root")
    try:
        directory = _local_path(directory)
        if not directory.is_dir() or not (directory / "vectors.lance").is_dir():
            raise DenseUnavailable("dense_index_unavailable")
        for path in directory.rglob("*"):
            _local_path(path)
        payload = json.loads((directory / "manifest.json").read_bytes(), object_pairs_hook=_unique_fields)
        schema = payload.get("schema_version") if isinstance(payload, dict) else None
        manifest_type = MANIFEST_TYPES.get(schema)
        if manifest_type is None:
            raise DenseUnavailable("dense_index_incompatible")
        manifest = manifest_type.model_validate(payload)
        if manifest.index_digest != expected_digest:
            raise DenseUnavailable("dense_index_identity_mismatch")
        expected = tuple({k: r[k] for k in ("chunk_id", "candidate_digest", "rendered_input_digest")}
                         for r in _metadata(inventory, rendered_digests))
        documents = tuple((d.snapshot_id, digest("dense-document.v1", d.model_dump(mode="json"))) for d in inventory.documents)
        if tuple(e.model_dump() for e in manifest.entries) != expected or manifest.documents != documents:
            raise DenseUnavailable("dense_inventory_mismatch")
        table = _dependency().connect(directory).open_table("vectors", version=manifest.table_version)
        _verify_table(table, manifest, inventory, rendered_digests)
        index = VerifiedLanceDBIndex(manifest, table)
        from stock_mates.research.bindings import build_child_resolved_corpus_binding_v1
        selected = build_child_resolved_corpus_binding_v1(
            root=inventory, documents=inventory.documents, candidates=inventory.candidates,
        )
        index.preflight(inventory, selected, rendered_digests)
        return index
    except DenseUnavailable:
        raise
    except (OSError, ValueError, KeyError, ImportError, TypeError, RuntimeError):
        raise DenseUnavailable("dense_index_unavailable") from None


@dataclass(frozen=True)
class VerifiedLanceDBIndex:
    manifest: LanceDBIndexManifestV1 | LanceDBIndexManifestV2 | LanceDBIndexManifestV3
    _table: object

    @property
    def execution(self):
        return NATIVE_EXECUTION

    def preflight(self, root, selected, rendered_digests):
        from stock_mates.research.bindings import verify_resolved_corpus_narrowing_v1
        verify_resolved_corpus_narrowing_v1(root=root, child=selected)
        m = self.manifest
        if (m.build_id, m.build_digest, m.corpus_digest, m.source_scope_digest) != (
            root.build_id, root.build_digest, root.corpus_digest, root.source_scope_digest,
        ):
            raise DenseUnavailable("dense_index_incompatible")
        documents = dict(m.documents)
        for document in selected.documents:
            if documents.get(document.snapshot_id) != digest("dense-document.v1", document.model_dump(mode="json")):
                raise DenseUnavailable("dense_snapshot_incompatible")
        entries = {e.chunk_id: e for e in m.entries}
        present = sum(c.chunk_id in entries for c in selected.candidates)
        for candidate in selected.candidates:
            entry = entries.get(candidate.chunk_id)
            if entry is not None and (entry.candidate_digest != candidate.candidate_digest
                                     or entry.rendered_input_digest != rendered_digests.get(candidate.chunk_id)):
                raise DenseUnavailable("dense_chunk_incompatible")
        if present != len(selected.candidates):
            raise DenseUnavailable("dense_coverage_incomplete", coverage_available=present)

    def search_with_scores(self, queries, vectors, selected, *, root, rendered_digests):
        self.preflight(root, selected, rendered_digests)
        if not queries or len(queries) != len(vectors):
            raise ValueError("dense_query_count_mismatch")
        for query, vector in zip(queries, vectors, strict=True):
            vector.verify(query)
            if query.binding_digest != selected.binding_digest or query.profile != self.manifest.profile:
                raise ValueError("dense_query_scope_mismatch")
        ids = {c.chunk_id for c in selected.candidates}
        rankings, scores = [], []
        for vector in vectors:
            if not ids:
                rankings.append(())
                scores.append(())
                continue
            # SQL literals are escaped; only verified candidate IDs enter this filter.
            predicate = "chunk_id IN (" + ",".join("'" + key.replace("'", "''") + "'" for key in sorted(ids)) + ")"
            try:
                rows = (self._table.search(list(vector.values), vector_column_name="vector")
                        .distance_type("cosine").bypass_vector_index()
                        .where(predicate, prefilter=True).limit(len(ids))
                        .select(["chunk_id", "_distance"]).to_list())
                returned = [r["chunk_id"] for r in rows]
                if len(returned) != len(ids) or set(returned) != ids:
                    raise DenseUnavailable("dense_search_coverage_invalid")
                if any(not math.isfinite(r["_distance"]) for r in rows):
                    raise DenseUnavailable("dense_search_distance_invalid")
                ordered = sorted(rows, key=lambda r: (r["_distance"], r["chunk_id"]))[:10]
            except DenseUnavailable:
                raise
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                raise DenseUnavailable("dense_search_unavailable") from None
            rankings.append(tuple(r["chunk_id"] for r in ordered))
            scores.append(tuple(1.0 - r["_distance"] for r in ordered))
        rankings = tuple(rankings)
        return rankings, fuse_dense_rankings(rankings), tuple(scores)

    def search(self, queries, vectors, selected, *, root, rendered_digests):
        rankings, top, _ = self.search_with_scores(
            queries, vectors, selected, root=root, rendered_digests=rendered_digests,
        )
        return rankings, top
