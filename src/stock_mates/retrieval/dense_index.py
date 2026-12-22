"""Immutable NumPy index loader, kept for the LanceDB migration. NumPy is loaded only by the loader."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from dataclasses import dataclass
from threading import Lock

from stock_mates.retrieval.dense_contracts import (
    DenseIndexEntryV1, EmbeddingProfileV1, OPENAI_PROFILES, FrozenDenseModel, DenseUnavailable,
    digest, normalized_vector,
)
from pydantic import Field, model_validator


class DenseIndexManifestV1(FrozenDenseModel):
    profile: EmbeddingProfileV1
    storage_format: str = "numpy-npy-float32-le.v1"
    build_id: str
    build_digest: str
    corpus_digest: str
    source_scope_digest: str
    documents: tuple[tuple[str, str], ...]
    entries: tuple[DenseIndexEntryV1, ...]
    matrix_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _unique(self):
        ids = tuple(e.chunk_id for e in self.entries)
        if not ids or ids != tuple(sorted(set(ids))) or len(dict(self.documents)) != len(self.documents):
            raise ValueError("dense_inventory_invalid")
        if self.storage_format != "numpy-npy-float32-le.v1":
            raise ValueError("dense_storage_incompatible")
        return self

    @property
    def index_digest(self):
        return digest("dense-index-manifest.v1", self.model_dump(mode="json"))


_pin_lock = Lock()
# Immutable verified indexes keyed by digest. A process may retain multiple
# issuer indexes; the same digest always reuses the first verified instance.
_pinned_indexes: dict[str, VerifiedDenseIndex] = {}


@dataclass(frozen=True)
class VerifiedDenseIndex:
    manifest: DenseIndexManifestV1
    _matrix: object

    def preflight(self, root, selected, rendered_digests):
        from stock_mates.research.bindings import verify_resolved_corpus_narrowing_v1
        verify_resolved_corpus_narrowing_v1(root=root, child=selected)
        m = self.manifest
        if (m.profile not in OPENAI_PROFILES or
            (m.build_id, m.build_digest, m.corpus_digest, m.source_scope_digest) !=
            (root.build_id, root.build_digest, root.corpus_digest, root.source_scope_digest)):
            raise DenseUnavailable("dense_index_incompatible")
        docs = dict(m.documents)
        for document in selected.documents:
            if docs.get(document.snapshot_id) != digest("dense-document.v1", document.model_dump(mode="json")):
                raise DenseUnavailable("dense_snapshot_incompatible")
        entries = {e.chunk_id: e for e in m.entries}
        present = sum(c.chunk_id in entries for c in selected.candidates)
        for candidate in selected.candidates:
            entry = entries.get(candidate.chunk_id)
            if entry is None:
                continue
            if (entry.candidate_digest != candidate.candidate_digest or
                entry.rendered_input_digest != rendered_digests.get(candidate.chunk_id)):
                raise DenseUnavailable("dense_chunk_incompatible")
        if present != len(selected.candidates):
            raise DenseUnavailable("dense_coverage_incomplete", coverage_available=present)


def load_dense_index(directory: Path, *, expected_digest: str, inventory, rendered_digests):
    """Read a caller-selected artifact; verify against the full approved inventory."""
    try:
        import numpy as np

        raw = (directory / "manifest.json").read_bytes()
        def unique_fields(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate dense manifest field")
                result[key] = value
            return result
        manifest = DenseIndexManifestV1.model_validate(json.loads(raw, object_pairs_hook=unique_fields))
        if manifest.index_digest != expected_digest:
            raise DenseUnavailable("dense_index_identity_mismatch")
        expected = tuple(sorted((c.chunk_id, c.candidate_digest, rendered_digests[c.chunk_id]) for c in inventory.candidates))
        actual = tuple((e.chunk_id, e.candidate_digest, e.rendered_input_digest) for e in manifest.entries)
        expected_docs = tuple((d.snapshot_id, digest("dense-document.v1", d.model_dump(mode="json"))) for d in inventory.documents)
        if actual != expected or manifest.documents != expected_docs:
            raise DenseUnavailable("dense_inventory_mismatch")
        matrix_raw = (directory / "vectors.npy").read_bytes()
        if hashlib.sha256(matrix_raw).hexdigest() != manifest.matrix_sha256:
            raise DenseUnavailable("dense_matrix_corrupt")
        stream = io.BytesIO(matrix_raw)
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            shape, fortran_order, dtype = np.lib.format.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, fortran_order, dtype = np.lib.format.read_array_header_2_0(stream)
        else:
            raise DenseUnavailable("dense_matrix_format_invalid")
        if (dtype.str != "<f4" or fortran_order or
            shape != (len(manifest.entries), manifest.profile.dimensions) or
            len(matrix_raw) - stream.tell() != shape[0] * shape[1] * 4):
            raise DenseUnavailable("dense_matrix_invalid")
        # Verify the bounded numeric header before constructing a view. No pickle,
        # compressed input, allocation from untrusted shape, or writable backing.
        matrix = np.frombuffer(matrix_raw, dtype="<f4", offset=stream.tell()).reshape(shape)
        for row in matrix:
            normalized_vector(tuple(float(v) for v in row), manifest.profile.dimensions)
        index = VerifiedDenseIndex(manifest, matrix)
        from stock_mates.research.bindings import build_child_resolved_corpus_binding_v1
        selected = build_child_resolved_corpus_binding_v1(root=inventory, documents=inventory.documents, candidates=inventory.candidates)
        index.preflight(inventory, selected, rendered_digests)
        with _pin_lock:
            existing = _pinned_indexes.get(expected_digest)
            if existing is not None:
                return existing
            _pinned_indexes[expected_digest] = index
            return index
    except DenseUnavailable:
        raise
    except (OSError, ValueError, KeyError, ImportError, TypeError):
        raise DenseUnavailable("dense_index_unavailable") from None
