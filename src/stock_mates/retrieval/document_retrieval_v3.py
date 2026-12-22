from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.retrieval.document_index_v3 import (
    StructuralBodySourceSpanV1,
    StructuralContextSourceRefV1,
    StructuralRetrievalProfileV1,
)
from stock_mates.retrieval.document_index import DOCUMENT_FTS_TOKENIZER_IDENTITY
from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.documents import DocumentSourcePolicySnapshot


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DocumentEvidenceCitationV3(_FrozenModel):
    schema_version: Literal["document-evidence-citation.v3"] = (
        "document-evidence-citation.v3"
    )
    snapshot_id: str
    snapshot_digest: str
    document_id: str
    source_url: str | None = None
    structural_document_digest: str
    section_id: str
    body_source_spans: tuple[StructuralBodySourceSpanV1, ...]
    source_policy: DocumentSourcePolicySnapshot


class DocumentEvidenceV3(_FrozenModel):
    schema_version: Literal["document-evidence.v3"] = "document-evidence.v3"
    evidence_id: str
    snapshot_id: str
    snapshot_digest: str
    chunk_id: str
    body: str
    body_digest: str
    body_source_spans: tuple[StructuralBodySourceSpanV1, ...]
    retrieval_context: str
    retrieval_context_digest: str
    context_source_refs: tuple[StructuralContextSourceRefV1, ...]
    omitted_context_source_refs: tuple[StructuralContextSourceRefV1, ...]
    citation: DocumentEvidenceCitationV3
    source_policy: DocumentSourcePolicySnapshot


class DocumentEvidencePackageV3(_FrozenModel):
    schema_version: Literal["document-evidence-package.v3"] = (
        "document-evidence-package.v3"
    )
    query: DocumentRetrievalQuery
    retrieval_mode: Literal["body_only", "context_and_body"]
    build_id: str
    build_digest: str
    corpus_digest: str
    retrieval_profile: StructuralRetrievalProfileV1
    retrieval_profile_digest: str
    evidence: tuple[DocumentEvidenceV3, ...]
    package_digest: str


def verify_document_evidence_v3(evidence: DocumentEvidenceV3) -> None:
    if (
        evidence.body_digest != _digest("document-chunk-body.v3", evidence.body)
        or evidence.retrieval_context_digest
        != _digest("document-chunk-context.v3", evidence.retrieval_context)
        or evidence.body_source_spans != evidence.citation.body_source_spans
        or evidence.source_policy != evidence.citation.source_policy
    ):
        raise ValueError("document evidence V3 integrity failed")
    values = evidence.model_dump(mode="json", exclude={"evidence_id"})
    if evidence.evidence_id != _digest("document-evidence.v3", values):
        raise ValueError("document evidence V3 identity integrity failed")


def verify_document_evidence_package_v3(package: DocumentEvidencePackageV3) -> None:
    for item in package.evidence:
        verify_document_evidence_v3(item)
    profile = package.retrieval_profile
    expected_scope = "body" if profile.mode == "body_only" else "all_columns"
    expected_weights = (0.0, 1.0) if profile.mode == "body_only" else (1.0, 1.0)
    if (
        package.retrieval_mode != profile.mode
        or profile.match_scope != expected_scope
        or profile.bm25_weights != expected_weights
        or profile.tokenizer_identity != DOCUMENT_FTS_TOKENIZER_IDENTITY
        or package.retrieval_profile_digest
        != _digest("structural-retrieval-profile.v1", profile.model_dump(mode="json"))
    ):
        raise ValueError("document evidence package V3 retrieval integrity failed")
    values = package.model_dump(mode="json", exclude={"package_digest"})
    if package.package_digest != _digest("document-evidence-package.v3", values):
        raise ValueError("document evidence package V3 integrity failed")


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        {"domain": domain, "value": value},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
