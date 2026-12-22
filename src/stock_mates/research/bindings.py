"""Persistable, pre-retrieval corpus authority for narrative research."""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stock_mates.research.canonical import (
    canonical_json_digest_v1,
    parse_canonical_utc_timestamp_v1,
)
from stock_mates.research.contracts import PolicyApprovedKnowledgeScope
from stock_mates.retrieval.documents import DocumentSourcePolicySnapshot


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _bounded_text(value: str, *, maximum_bytes: int = 256) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError("value must be non-empty and have no surrounding whitespace")
    if len(value.encode("utf-8")) > maximum_bytes:
        raise ValueError("value exceeds its UTF-8 byte limit")
    return value


class ResolvedCorpusSpanV1(_FrozenModel):
    """Exact quoteable V3 source/body byte span identity."""

    schema_version: Literal["resolved-corpus-span.v1"] = "resolved-corpus-span.v1"
    block_id: str
    block_kind: Literal["paragraph", "list_item", "table_data_cell"]
    element_path: tuple[int, ...]
    tag: str
    text_node_ordinal: int | None = None
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_start_utf8: int = Field(ge=0)
    source_end_utf8: int = Field(gt=0)
    body_start_utf8: int = Field(ge=0)
    body_end_utf8: int = Field(gt=0)

    @field_validator("block_id", "tag")
    @classmethod
    def _text(cls, value: str) -> str:
        return _bounded_text(value)

    @model_validator(mode="after")
    def _valid_offsets(self) -> "ResolvedCorpusSpanV1":
        source_length = self.source_end_utf8 - self.source_start_utf8
        body_length = self.body_end_utf8 - self.body_start_utf8
        if source_length <= 0 or body_length <= 0 or source_length != body_length:
            raise ValueError("resolved corpus span byte ranges are invalid")
        if any(type(item) is not int or item < 0 for item in self.element_path):
            raise ValueError("resolved corpus span element path is invalid")
        if self.text_node_ordinal is not None and self.text_node_ordinal < 0:
            raise ValueError("resolved corpus span text node ordinal is invalid")
        return self


class ResolvedCorpusDocumentV1(_FrozenModel):
    """Exact filing, document, and immutable snapshot identity."""

    schema_version: Literal["resolved-corpus-document.v1"] = (
        "resolved-corpus-document.v1"
    )
    snapshot_id: str
    snapshot_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    metadata_id: str
    metadata_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_id: str
    subject_type: str
    subject_id: str
    document_id: str
    accession: str
    form: str
    acceptance_at: str
    structural_document_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_policy_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator(
        "snapshot_id",
        "metadata_id",
        "source_id",
        "subject_type",
        "subject_id",
        "document_id",
        "accession",
        "form",
    )
    @classmethod
    def _text(cls, value: str) -> str:
        return _bounded_text(value)

    @field_validator("acceptance_at")
    @classmethod
    def _acceptance_at(cls, value: str) -> str:
        parse_canonical_utc_timestamp_v1(value)
        return value


class ResolvedCorpusCandidateV1(_FrozenModel):
    """Exact V3 candidate identity, excluding retrieval/ranking strategy."""

    schema_version: Literal["resolved-corpus-candidate.v1"] = (
        "resolved-corpus-candidate.v1"
    )
    chunk_id: str
    snapshot_id: str
    snapshot_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    structural_document_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    extractor_profile: str
    extractor_version: str
    exclusion_version: str
    source_location_version: str
    chunker_version: str
    sentence_splitter_version: str
    normalization_version: str
    context_renderer_version: str
    chunk_ordinal: int = Field(ge=0)
    section_id: str
    body_kind: Literal["narrative", "table"]
    body_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    spans: tuple[ResolvedCorpusSpanV1, ...]
    candidate_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator(
        "chunk_id",
        "snapshot_id",
        "extractor_profile",
        "extractor_version",
        "exclusion_version",
        "source_location_version",
        "chunker_version",
        "sentence_splitter_version",
        "normalization_version",
        "context_renderer_version",
        "section_id",
    )
    @classmethod
    def _text(cls, value: str) -> str:
        return _bounded_text(value)

    @model_validator(mode="after")
    def _shape_and_digest(self) -> "ResolvedCorpusCandidateV1":
        if not self.spans or len(set(self.spans)) != len(self.spans):
            raise ValueError("resolved corpus candidate spans must be nonempty and unique")
        if self.candidate_digest != _model_digest(
            "resolved-corpus-candidate.v1", self, "candidate_digest"
        ):
            raise ValueError("resolved corpus candidate digest mismatch")
        return self


class ResolvedCorpusBindingV1(_FrozenModel):
    """Root candidate authority or a retrieval-produced child/subset."""

    schema_version: Literal["resolved-corpus-binding.v1"] = (
        "resolved-corpus-binding.v1"
    )
    binding_kind: Literal["root", "child"]
    root_binding_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    resolver_id: str
    resolver_version: str
    approved_scope: PolicyApprovedKnowledgeScope
    approved_scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    subject_type: str
    subject_id: str
    source_ids: tuple[str, ...]
    allowed_filing_forms: tuple[str, ...]
    cutoff_at: str
    build_id: str
    build_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    corpus_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    quoteable_span_semantics: str
    documents: tuple[ResolvedCorpusDocumentV1, ...]
    candidates: tuple[ResolvedCorpusCandidateV1, ...]
    binding_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator(
        "resolver_id",
        "resolver_version",
        "subject_type",
        "subject_id",
        "build_id",
        "quoteable_span_semantics",
    )
    @classmethod
    def _text(cls, value: str) -> str:
        return _bounded_text(value)

    @field_validator("cutoff_at")
    @classmethod
    def _cutoff(cls, value: str) -> str:
        parse_canonical_utc_timestamp_v1(value)
        return value

    @model_validator(mode="after")
    def _shape_and_digest(self) -> "ResolvedCorpusBindingV1":
        if self.binding_kind == "root":
            if self.root_binding_digest is not None:
                raise ValueError("root binding cannot cite another root")
            if not self.documents or not self.candidates:
                raise ValueError("root binding requires documents and candidates")
        elif self.root_binding_digest is None:
            raise ValueError("child binding must cite its root binding digest")

        scope = self.approved_scope
        if (
            self.approved_scope_digest != scope.scope_digest
            or self.subject_type != scope.subject_type
            or self.subject_id != scope.subject_id
            or self.source_ids != scope.source_ids
            or self.allowed_filing_forms != scope.allowed_filing_forms
            or self.cutoff_at != scope.cutoff_at
        ):
            raise ValueError("binding does not reproduce its complete approved scope")
        if len({item.snapshot_id for item in self.documents}) != len(self.documents):
            raise ValueError("resolved corpus document identities must be unique")
        if len({item.chunk_id for item in self.candidates}) != len(self.candidates):
            raise ValueError("resolved corpus candidate identities must be unique")
        documents = {item.snapshot_id: item for item in self.documents}
        cutoff = parse_canonical_utc_timestamp_v1(self.cutoff_at)
        for document in self.documents:
            if (
                document.subject_type != self.subject_type
                or document.subject_id != self.subject_id
                or document.source_id not in self.source_ids
                or document.form not in self.allowed_filing_forms
                or document.source_policy_digest != scope.source_policy_digest
                or parse_canonical_utc_timestamp_v1(document.acceptance_at) > cutoff
            ):
                raise ValueError("resolved corpus document is outside approved scope")
        for candidate in self.candidates:
            document = documents.get(candidate.snapshot_id)
            if (
                document is None
                or candidate.snapshot_digest != document.snapshot_digest
                or candidate.structural_document_digest
                != document.structural_document_digest
            ):
                raise ValueError("resolved corpus candidate document identity mismatch")
        if self.binding_digest != _model_digest(
            "resolved-corpus-binding.v1", self, "binding_digest"
        ):
            raise ValueError("binding digest mismatch")
        return self


def document_source_policy_snapshot_digest_v1(
    policy: DocumentSourcePolicySnapshot,
) -> str:
    """Digest the complete established V3 source-policy semantic payload."""

    if type(policy) is not DocumentSourcePolicySnapshot:
        raise TypeError("source policy snapshot has the wrong contract type")
    validated = DocumentSourcePolicySnapshot.model_validate(
        policy.model_dump(mode="python")
    )
    return canonical_json_digest_v1(
        "resolved-document-source-policy-snapshot.v1",
        validated.model_dump(mode="json"),
    )


def build_resolved_corpus_span_v1(**values: object) -> ResolvedCorpusSpanV1:
    return ResolvedCorpusSpanV1(**values)


def build_resolved_corpus_candidate_v1(
    **values: object,
) -> ResolvedCorpusCandidateV1:
    payload = {"schema_version": "resolved-corpus-candidate.v1", **values}
    digest = canonical_json_digest_v1(
        "resolved-corpus-candidate.v1", _canonical_value(payload)
    )
    return ResolvedCorpusCandidateV1(**payload, candidate_digest=digest)


def build_resolved_corpus_binding_v1(**values: object) -> ResolvedCorpusBindingV1:
    payload = {
        "schema_version": "resolved-corpus-binding.v1",
        "root_binding_digest": None,
        **values,
    }
    digest = canonical_json_digest_v1(
        "resolved-corpus-binding.v1", _canonical_value(payload)
    )
    return ResolvedCorpusBindingV1(**payload, binding_digest=digest)


def build_root_resolved_corpus_binding_v1(
    *,
    resolver_id: str,
    resolver_version: str,
    approved_scope: PolicyApprovedKnowledgeScope,
    build_id: str,
    build_digest: str,
    corpus_digest: str,
    source_scope_digest: str,
    quoteable_span_semantics: str,
    documents: tuple[ResolvedCorpusDocumentV1, ...],
    candidates: tuple[ResolvedCorpusCandidateV1, ...],
) -> ResolvedCorpusBindingV1:
    """Freeze the caller-supplied complete allowed universe before retrieval."""

    return build_resolved_corpus_binding_v1(
        binding_kind="root",
        root_binding_digest=None,
        resolver_id=resolver_id,
        resolver_version=resolver_version,
        approved_scope=approved_scope,
        approved_scope_digest=approved_scope.scope_digest,
        subject_type=approved_scope.subject_type,
        subject_id=approved_scope.subject_id,
        source_ids=approved_scope.source_ids,
        allowed_filing_forms=approved_scope.allowed_filing_forms,
        cutoff_at=approved_scope.cutoff_at,
        build_id=build_id,
        build_digest=build_digest,
        corpus_digest=corpus_digest,
        source_scope_digest=source_scope_digest,
        quoteable_span_semantics=quoteable_span_semantics,
        documents=documents,
        candidates=candidates,
    )


def build_child_resolved_corpus_binding_v1(
    *,
    root: ResolvedCorpusBindingV1,
    documents: tuple[ResolvedCorpusDocumentV1, ...],
    candidates: tuple[ResolvedCorpusCandidateV1, ...],
) -> ResolvedCorpusBindingV1:
    child = build_resolved_corpus_binding_v1(
        **_equality_values(root),
        binding_kind="child",
        root_binding_digest=root.binding_digest,
        documents=documents,
        candidates=candidates,
    )
    verify_resolved_corpus_narrowing_v1(root=root, child=child)
    return child


def verify_resolved_corpus_narrowing_v1(
    *, root: ResolvedCorpusBindingV1, child: ResolvedCorpusBindingV1
) -> None:
    """Verify offline that retrieval omitted authority and never broadened it."""

    _strict_revalidate_binding(root)
    _strict_revalidate_binding(child)
    if root.binding_kind != "root" or child.binding_kind != "child":
        raise ValueError("resolved corpus narrowing requires a root and child")
    if child.root_binding_digest != root.binding_digest:
        raise ValueError("child binding cites the wrong root")
    if _equality_values(child) != _equality_values(root):
        raise ValueError("child changed an equality-only binding dimension")

    root_documents = {item.snapshot_id: item for item in root.documents}
    for document in child.documents:
        expected = root_documents.get(document.snapshot_id)
        if expected is None:
            raise ValueError("child document broadening detected")
        if document != expected:
            raise ValueError("child document identity mutation detected")

    root_candidates = {item.chunk_id: item for item in root.candidates}
    for candidate in child.candidates:
        expected = root_candidates.get(candidate.chunk_id)
        if expected is None:
            raise ValueError("child candidate broadening detected")
        if _candidate_identity(candidate) != _candidate_identity(expected):
            raise ValueError("child candidate identity mutation detected")
        if not set(candidate.spans).issubset(expected.spans):
            raise ValueError("child candidate span mutation or broadening detected")


def verify_evidence_containment_v1(
    *, child: ResolvedCorpusBindingV1, evidence: tuple[object, ...]
) -> None:
    """Verify V3 evidence bodies and quote spans against a narrowed child."""

    _strict_revalidate_binding(child)
    if child.binding_kind != "child":
        raise ValueError("evidence containment requires a child binding")
    candidates = {item.chunk_id: item for item in child.candidates}
    documents = {item.snapshot_id: item for item in child.documents}
    for item in evidence:
        chunk_id = _evidence_value(item, "chunk_id")
        body = _evidence_value(item, "body")
        body_digest = _evidence_value(item, "body_digest")
        citation = _evidence_value(item, "citation")
        evidence_policy = _evidence_value(item, "source_policy")
        raw_spans = _evidence_value(item, "body_source_spans")
        evidence_snapshot_id = _evidence_value(item, "snapshot_id")
        evidence_snapshot_digest = _evidence_value(item, "snapshot_digest")
        candidate = candidates.get(chunk_id)
        if candidate is None:
            raise ValueError("evidence candidate is outside child binding")
        if (
            type(body) is not str
            or type(body_digest) is not str
            or body_digest != _v3_body_digest(body)
            or body_digest != candidate.body_digest
        ):
            raise ValueError("evidence body digest is not contained in child binding")

        citation_snapshot_id = _evidence_value(citation, "snapshot_id")
        citation_snapshot_digest = _evidence_value(citation, "snapshot_digest")
        if (
            evidence_snapshot_id != citation_snapshot_id
            or evidence_snapshot_digest != citation_snapshot_digest
        ):
            raise ValueError("evidence top-level snapshot identity mismatch")
        document = documents.get(evidence_snapshot_id)
        citation_policy = _evidence_value(citation, "source_policy")
        if (
            document is None
            or evidence_snapshot_id != candidate.snapshot_id
            or evidence_snapshot_id != document.snapshot_id
            or evidence_snapshot_digest != candidate.snapshot_digest
            or evidence_snapshot_digest != document.snapshot_digest
            or _evidence_value(citation, "document_id") != document.document_id
            or _evidence_value(citation, "structural_document_digest")
            != candidate.structural_document_digest
            or _evidence_value(citation, "section_id") != candidate.section_id
        ):
            raise ValueError("evidence structural identity is outside child binding")
        if (
            type(evidence_policy) is not DocumentSourcePolicySnapshot
            or type(citation_policy) is not DocumentSourcePolicySnapshot
            or evidence_policy != citation_policy
            or evidence_policy.policy_id != child.approved_scope.source_policy_id
            or evidence_policy.policy_review_version
            != child.approved_scope.source_policy_review_version
            or document.source_policy_digest
            != child.approved_scope.source_policy_digest
            or document_source_policy_snapshot_digest_v1(evidence_policy)
            != child.approved_scope.source_policy_digest
        ):
            raise ValueError("evidence source policy is outside approved scope")
        citation_spans = _evidence_value(citation, "body_source_spans")
        if tuple(raw_spans) != tuple(citation_spans):
            raise ValueError("evidence citation span mismatch")
        normalized_spans = tuple(_resolved_span(item) for item in raw_spans)
        _verify_body_span_ranges(body=body, spans=normalized_spans)
        if not set(normalized_spans).issubset(candidate.spans):
            raise ValueError("evidence span is outside child binding")


_REVALIDATED: dict[int, ResolvedCorpusBindingV1] = {}


def _strict_revalidate_binding(binding: ResolvedCorpusBindingV1) -> None:
    # #844: a binding object that passed is not revalidated again, but only when the revalidated model equals it: a
    # list anywhere inside (a `model_copy(update=...)` copy, which pydantic does not validate) never equals the tuple
    # validation makes, so such an object, whose list could later change, is revalidated every time. Copies are other
    # objects, a failure is never remembered, and holding the object means an id is never reused.
    if _REVALIDATED.get(id(binding)) is binding:
        return
    try:
        validated = ResolvedCorpusBindingV1.model_validate(binding.model_dump(mode="python"))
    except ValueError as error:
        raise ValueError("resolved corpus binding integrity failed") from error
    if validated == binding:
        if len(_REVALIDATED) > 64:
            _REVALIDATED.clear()
        _REVALIDATED[id(binding)] = binding


def _verify_body_span_ranges(
    *, body: str, spans: tuple[ResolvedCorpusSpanV1, ...]
) -> None:
    if not spans:
        raise ValueError("evidence body byte range requires quoteable spans")
    body_utf8_bytes = len(body.encode("utf-8"))
    prior_end = 0
    for span in spans:
        if (
            span.body_start_utf8 < prior_end
            or span.body_end_utf8 > body_utf8_bytes
        ):
            raise ValueError("evidence body byte range is invalid or out of order")
        prior_end = span.body_end_utf8


def _equality_values(binding: ResolvedCorpusBindingV1) -> dict[str, object]:
    names = (
        "resolver_id",
        "resolver_version",
        "approved_scope",
        "approved_scope_digest",
        "subject_type",
        "subject_id",
        "source_ids",
        "allowed_filing_forms",
        "cutoff_at",
        "build_id",
        "build_digest",
        "corpus_digest",
        "source_scope_digest",
        "quoteable_span_semantics",
    )
    return {name: getattr(binding, name) for name in names}


def _candidate_identity(candidate: ResolvedCorpusCandidateV1) -> dict[str, object]:
    return candidate.model_dump(mode="python", exclude={"spans", "candidate_digest"})


def _resolved_span(value: object) -> ResolvedCorpusSpanV1:
    source_location = _evidence_value(value, "source_location")
    return ResolvedCorpusSpanV1(
        block_id=_evidence_value(value, "block_id"),
        block_kind=_evidence_value(value, "block_kind"),
        element_path=tuple(_evidence_value(source_location, "element_path")),
        tag=_evidence_value(source_location, "tag"),
        text_node_ordinal=_evidence_value(source_location, "text_node_ordinal"),
        content_digest=_evidence_value(value, "content_digest"),
        source_start_utf8=_evidence_value(value, "source_start_utf8"),
        source_end_utf8=_evidence_value(value, "source_end_utf8"),
        body_start_utf8=_evidence_value(value, "body_start_utf8"),
        body_end_utf8=_evidence_value(value, "body_end_utf8"),
    )


def _evidence_value(value: object, name: str) -> Any:
    if isinstance(value, Mapping):
        if name not in value:
            raise ValueError("evidence containment input is incomplete")
        return value[name]
    try:
        return getattr(value, name)
    except AttributeError as error:
        raise ValueError("evidence containment input is incomplete") from error


def _v3_body_digest(body: str) -> str:
    # Compatibility verification for the established DocumentChunkV3 digest.
    payload = json.dumps(
        {"domain": "document-chunk-body.v3", "value": body},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _model_digest(domain: str, value: BaseModel, digest_field: str) -> str:
    return canonical_json_digest_v1(
        domain, value.model_dump(mode="json", exclude={digest_field})
    )


def _canonical_value(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Enum):
        return value.value
    if type(value) is tuple:
        return [_canonical_value(item) for item in value]
    if type(value) is list:
        return [_canonical_value(item) for item in value]
    if type(value) is dict:
        return {key: _canonical_value(item) for key, item in value.items()}
    return value


__all__ = [
    "ResolvedCorpusBindingV1",
    "ResolvedCorpusCandidateV1",
    "ResolvedCorpusDocumentV1",
    "ResolvedCorpusSpanV1",
    "build_child_resolved_corpus_binding_v1",
    "build_resolved_corpus_binding_v1",
    "build_resolved_corpus_candidate_v1",
    "build_resolved_corpus_span_v1",
    "build_root_resolved_corpus_binding_v1",
    "document_source_policy_snapshot_digest_v1",
    "verify_evidence_containment_v1",
    "verify_resolved_corpus_narrowing_v1",
]
