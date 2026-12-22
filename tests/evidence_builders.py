"""Test builders for evidence packages and manifests that live code only verifies (#1205)."""
from __future__ import annotations

import hashlib
import json

from stock_mates.retrieval.document_retrieval import (
    DocumentEvidence,
    DocumentEvidenceCitation,
    DocumentEvidencePackage,
    DocumentRetrievalQuery,
    LexicalStrategyIdentity,
)
from stock_mates.retrieval.document_index_v3 import DocumentChunkV3
from stock_mates.retrieval.document_index_v3 import DocumentIndexBuildV3
from stock_mates.retrieval.document_index_v3 import verify_document_chunk_v3
from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.documents import DocumentSnapshot
from typing import Literal
from stock_mates.retrieval.document_retrieval_v3 import DocumentEvidenceCitationV3
from stock_mates.retrieval.document_retrieval_v3 import DocumentEvidencePackageV3
from stock_mates.retrieval.document_retrieval_v3 import DocumentEvidenceV3
from stock_mates.retrieval.document_retrieval_v3 import _digest
from stock_mates.retrieval.document_retrieval_v3 import verify_document_evidence_v3


def build_document_evidence_package(
    *,
    query: DocumentRetrievalQuery,
    build: object,
    evidence: tuple[DocumentEvidence, ...],
    strategy: LexicalStrategyIdentity = LexicalStrategyIdentity(),
) -> DocumentEvidencePackage:
    values = {
        "schema_version": "document-evidence-package.v1",
        "query": query.model_dump(mode="json"),
        "strategy": strategy.model_dump(mode="json"),
        "build_id": build.build_id,
        "build_digest": build.build_digest,
        "corpus_digest": build.corpus_digest,
        "fts_schema_version": build.fts_schema_version,
        "tokenizer_identity": build.tokenizer_identity,
        "content_linking_mode": build.content_linking_mode,
        "sqlite_version": build.sqlite_version,
        "parser_version": build.parser_version,
        "chunker_version": build.chunker_version,
        "extraction_normalization_version": build.normalization_version,
        "evidence": [item.model_dump(mode="json") for item in evidence],
    }
    return DocumentEvidencePackage(**values, package_digest=_document_digest("document-evidence-package.v1", values))


def build_document_evidence(*, snapshot: object, chunk: object) -> DocumentEvidence:
    citation = DocumentEvidenceCitation(
        snapshot_id=chunk.snapshot_id,
        document_id=snapshot.document_id,
        source_url=snapshot.source_url,
        section_key=chunk.section_key,
        heading_path=chunk.heading_path,
        first_paragraph_ordinal=chunk.first_paragraph_ordinal,
        last_paragraph_ordinal=chunk.last_paragraph_ordinal,
    )
    values = {
        "snapshot_id": chunk.snapshot_id,
        "snapshot_digest": chunk.snapshot_digest,
        "chunk_id": chunk.chunk_id,
        "content_digest": chunk.content_digest,
    }
    return DocumentEvidence(
        evidence_id=_document_digest("document-evidence-identity.v1", values),
        **values,
        content=chunk.content,
        citation=citation,
        source_policy=snapshot.source_policy,
    )


def build_document_evidence_v3(
    *, snapshot: DocumentSnapshot, chunk: DocumentChunkV3
) -> DocumentEvidenceV3:
    verify_document_chunk_v3(chunk)
    if (
        snapshot.snapshot_id != chunk.snapshot_id
        or snapshot.snapshot_digest != chunk.snapshot_digest
        or snapshot.source_policy != chunk.source_policy
    ):
        raise ValueError("document evidence V3 source identity mismatch")
    citation = DocumentEvidenceCitationV3(
        snapshot_id=chunk.snapshot_id,
        snapshot_digest=chunk.snapshot_digest,
        document_id=snapshot.document_id,
        source_url=snapshot.source_url,
        structural_document_digest=chunk.structural_document_digest,
        section_id=chunk.section_id,
        body_source_spans=chunk.body_source_spans,
        source_policy=chunk.source_policy,
    )
    values = {
        "schema_version": "document-evidence.v3",
        "snapshot_id": chunk.snapshot_id,
        "snapshot_digest": chunk.snapshot_digest,
        "chunk_id": chunk.chunk_id,
        "body": chunk.body,
        "body_digest": chunk.body_digest,
        "body_source_spans": [item.model_dump(mode="json") for item in chunk.body_source_spans],
        "retrieval_context": chunk.context,
        "retrieval_context_digest": chunk.context_digest,
        "context_source_refs": [item.model_dump(mode="json") for item in chunk.context_source_refs],
        "omitted_context_source_refs": [item.model_dump(mode="json") for item in chunk.omitted_context_source_refs],
        "citation": citation.model_dump(mode="json"),
        "source_policy": chunk.source_policy.model_dump(mode="json"),
    }
    evidence = DocumentEvidenceV3(
        **values,
        evidence_id=_digest("document-evidence.v3", values),
    )
    verify_document_evidence_v3(evidence)
    return evidence


def build_document_evidence_package_v3(
    *,
    query: DocumentRetrievalQuery,
    build: DocumentIndexBuildV3,
    mode: Literal["body_only", "context_and_body"],
    evidence: tuple[DocumentEvidenceV3, ...],
) -> DocumentEvidencePackageV3:
    for item in evidence:
        verify_document_evidence_v3(item)
    profile = next(item for item in build.retrieval_profiles if item.mode == mode)
    profile_digest = _digest(
        "structural-retrieval-profile.v1", profile.model_dump(mode="json")
    )
    values = {
        "schema_version": "document-evidence-package.v3",
        "query": query.model_dump(mode="json"),
        "retrieval_mode": mode,
        "build_id": build.build_id,
        "build_digest": build.build_digest,
        "corpus_digest": build.corpus_digest,
        "retrieval_profile": profile.model_dump(mode="json"),
        "retrieval_profile_digest": profile_digest,
        "evidence": [item.model_dump(mode="json") for item in evidence],
    }
    return DocumentEvidencePackageV3(
        **values,
        package_digest=_digest("document-evidence-package.v3", values),
    )


def _document_digest(domain: str, value: object) -> str:
    payload = json.dumps({"domain": domain, "value": value}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
