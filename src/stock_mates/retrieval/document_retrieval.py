from __future__ import annotations

import unicodedata
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stock_mates.retrieval.documents import DocumentSourcePolicySnapshot


DOCUMENT_RETRIEVAL_QUERY_NORMALIZATION_VERSION = "document-query-normalization.v1"
LEXICAL_STRATEGY_VERSION = "sqlite-fts5-bm25.v1"


class DocumentRetrievalQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-retrieval-query.v1"] = "document-retrieval-query.v1"
    query_text: str
    terms: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()
    subject_type: str | None = None
    subject_id: str | None = None
    document_ids: tuple[str, ...] = ()
    section_keys: tuple[str, ...] = ()
    parser_profiles: tuple[str, ...] = ()
    published_at_lte: str | None = None
    result_limit: int = Field(default=10, ge=1, le=20)
    normalization_version: Literal["document-query-normalization.v1"] = (
        DOCUMENT_RETRIEVAL_QUERY_NORMALIZATION_VERSION
    )

    @field_validator("query_text")
    @classmethod
    def _validate_query_text(cls, value: str) -> str:
        return normalize_document_query(value)[0]

    @field_validator("terms")
    @classmethod
    def _validate_terms(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            return value
        return _canonical_terms(value)

    @model_validator(mode="after")
    def _set_terms_from_query_text(self) -> "DocumentRetrievalQuery":
        terms = normalize_document_query(self.query_text)[1]
        if self.terms and self.terms != terms:
            raise ValueError("terms must match query_text")
        object.__setattr__(self, "terms", terms)
        return self

    @field_validator("source_ids", "section_keys", "parser_profiles")
    @classmethod
    def _canonical_identifiers(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(sorted({item.strip().lower() for item in value if item.strip()}))
        if len(normalized) != len(value) or any(not item for item in normalized):
            raise ValueError("identifiers must be unique stable values")
        return normalized

    @field_validator("published_at_lte")
    @classmethod
    def _validate_published_at_lte(cls, value: str | None) -> str | None:
        return None if value is None else _canonical_utc(value)


class LexicalStrategyIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["lexical-strategy-identity.v1"] = "lexical-strategy-identity.v1"
    strategy_id: Literal["sqlite-fts5-bm25"] = "sqlite-fts5-bm25"
    ranking_version: Literal["sqlite-fts5-bm25.v1"] = LEXICAL_STRATEGY_VERSION


class DocumentEvidenceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-evidence-citation.v1"] = "document-evidence-citation.v1"
    snapshot_id: str
    document_id: str
    source_url: str | None = None
    section_key: str
    heading_path: tuple[str, ...]
    first_paragraph_ordinal: int
    last_paragraph_ordinal: int


class DocumentEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-evidence.v1"] = "document-evidence.v1"
    evidence_id: str
    snapshot_id: str
    snapshot_digest: str
    chunk_id: str
    content_digest: str
    content: str
    citation: DocumentEvidenceCitation
    source_policy: DocumentSourcePolicySnapshot


class DocumentEvidencePackage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-evidence-package.v1"] = "document-evidence-package.v1"
    query: DocumentRetrievalQuery
    strategy: LexicalStrategyIdentity
    build_id: str
    build_digest: str
    corpus_digest: str
    fts_schema_version: str
    tokenizer_identity: str
    content_linking_mode: str
    sqlite_version: str
    parser_version: str
    chunker_version: str
    extraction_normalization_version: str
    evidence: tuple[DocumentEvidence, ...]
    package_digest: str


def normalize_document_query(value: str) -> tuple[str, tuple[str, ...]]:
    normalized = unicodedata.normalize("NFC", value).strip()
    terms = _canonical_terms(tuple(normalized.split()))
    canonical = " ".join(terms)
    if len(canonical.encode("utf-8")) > 256:
        raise ValueError("query must not exceed 256 UTF-8 bytes")
    return canonical, terms


def fts_match_expression(
    query: DocumentRetrievalQuery, *, match: Literal["all", "any"] = "all"
) -> str:
    terms = query.terms or normalize_document_query(query.query_text)[1]
    return (" AND " if match == "all" else " OR ").join(f'"{term}"' for term in terms)


def _canonical_terms(values: tuple[str, ...]) -> tuple[str, ...]:
    terms = tuple(unicodedata.normalize("NFC", item).casefold() for item in values)
    if not terms or len(terms) > 16 or any(not item or not item.isalnum() for item in terms):
        raise ValueError("query terms must be one to sixteen Unicode alphanumeric terms")
    return tuple(sorted(set(terms)))


def _canonical_utc(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("timestamp must be UTC ISO-8601") from error
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("timestamp must be UTC ISO-8601")
    return parsed.isoformat(timespec="microseconds").replace("+00:00", "Z")
