"""Source-free identities for native storage/search; no optional imports."""
from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field, model_validator

from stock_mates.retrieval.dense_contracts import (
    DenseIndexEntryV1, EmbeddingProfileV1, EmbeddingProfileV2, FrozenDenseModel, OPENAI_PROFILES,
    LOCAL_PROFILES, digest,
)

LANCEDB_VERSION = "0.38.0"


class NativeDenseExecutionV1(FrozenDenseModel):
    schema_version: Literal["native-dense-execution.v1"] = "native-dense-execution.v1"
    backend: Literal["lancedb"] = "lancedb"
    dependency_version: Literal["0.38.0"] = LANCEDB_VERSION
    search: Literal["lancedb-exhaustive-cosine.v1"] = "lancedb-exhaustive-cosine.v1"
    scores: Literal["one-minus-native-distance.v1"] = "one-minus-native-distance.v1"


NATIVE_EXECUTION = NativeDenseExecutionV1()


class LanceDBIndexManifestV1(FrozenDenseModel):
    APPROVED_PROFILES: ClassVar = OPENAI_PROFILES
    schema_version: Literal["lancedb-index-manifest.v1"] = "lancedb-index-manifest.v1"
    execution: NativeDenseExecutionV1 = NATIVE_EXECUTION
    profile: EmbeddingProfileV1
    storage_format: Literal["lancedb-float32.v1"] = "lancedb-float32.v1"
    table_name: Literal["vectors"] = "vectors"
    table_version: int = Field(gt=0, strict=True)
    build_id: str
    build_digest: str
    corpus_digest: str
    source_scope_digest: str
    documents: tuple[tuple[str, str], ...]
    entries: tuple[DenseIndexEntryV1, ...]
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _inventory(self):
        ids = tuple(e.chunk_id for e in self.entries)
        if ids != tuple(sorted(set(ids))) or len(dict(self.documents)) != len(self.documents):
            raise ValueError("dense_inventory_invalid")
        if self.profile not in self.APPROVED_PROFILES:
            raise ValueError("dense_index_incompatible")
        return self

    @property
    def index_digest(self):
        return digest(self.schema_version, self.model_dump(mode="json"))


class LanceDBIndexManifestV2(LanceDBIndexManifestV1):
    """Storage-local manifest with immutable NumPy migration provenance."""

    schema_version: Literal["lancedb-index-manifest.v2"] = "lancedb-index-manifest.v2"
    source_index_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_matrix_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_database_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_binding_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_rendered_inventory_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class LanceDBIndexManifestV3(LanceDBIndexManifestV1):
    """A local-profile index (#1121): vectors sized and bound by one approved local profile, named explicitly."""

    APPROVED_PROFILES: ClassVar = LOCAL_PROFILES
    schema_version: Literal["lancedb-index-manifest.v3"] = "lancedb-index-manifest.v3"
    profile: EmbeddingProfileV2


MANIFEST_TYPES = {
    "lancedb-index-manifest.v1": LanceDBIndexManifestV1,
    "lancedb-index-manifest.v2": LanceDBIndexManifestV2,
    "lancedb-index-manifest.v3": LanceDBIndexManifestV3,
}


