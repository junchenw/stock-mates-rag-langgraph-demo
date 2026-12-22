from __future__ import annotations

import hashlib
import json
import unicodedata
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict


EXTRACTION_NORMALIZATION_VERSION = "extraction-text-normalization.v1"
DOCUMENT_FTS_TOKENIZER_IDENTITY = "unicode61 remove_diacritics 2"
SUPPORTED_DOCUMENT_PARSER_VERSIONS = frozenset(
    {
        "sec-item-1a-parser.v1",
        "sec-10-q-narrative-parser.v1",
        "sec-8-k-html-structure.v1",
    }
)


class DocumentIndexCode(StrEnum):
    POLICY_BLOCKED = "policy_blocked"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    UNSUPPORTED_PROFILE = "unsupported_profile"
    UNSUPPORTED_FORM = "unsupported_form"
    MALFORMED_INPUT = "malformed_input"
    SECTION_NOT_FOUND = "section_not_found"
    SECTION_AMBIGUOUS = "section_ambiguous"
    UNKNOWN_SECTION_VERSION = "unknown_section_version"
    UNKNOWN_PARSER_VERSION = "unknown_parser_version"
    UNKNOWN_CHUNK_VERSION = "unknown_chunk_version"
    UNKNOWN_BUILD_VERSION = "unknown_build_version"
    INTEGRITY_FAILED = "integrity_failed"
    FTS_UNAVAILABLE = "fts_unavailable"
    SCHEMA_INCOMPATIBLE = "schema_incompatible"
    STORAGE_FAILURE = "storage_failure"


_ERROR_MESSAGES = {
    DocumentIndexCode.POLICY_BLOCKED: "Document operation is not permitted by source policy.",
    DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE: "Document media type is unsupported.",
    DocumentIndexCode.UNSUPPORTED_PROFILE: "Document parser profile is unsupported.",
    DocumentIndexCode.UNSUPPORTED_FORM: "Document form is unsupported.",
    DocumentIndexCode.MALFORMED_INPUT: "Document structure is malformed or unsupported.",
    DocumentIndexCode.SECTION_NOT_FOUND: "Document section was not found.",
    DocumentIndexCode.SECTION_AMBIGUOUS: "Document section boundaries are ambiguous.",
    DocumentIndexCode.UNKNOWN_SECTION_VERSION: "Parsed document section version is unsupported.",
    DocumentIndexCode.UNKNOWN_PARSER_VERSION: "Document parser version is unsupported.",
    DocumentIndexCode.UNKNOWN_CHUNK_VERSION: "Document chunk version is unsupported.",
    DocumentIndexCode.UNKNOWN_BUILD_VERSION: "Document index build version is unsupported.",
    DocumentIndexCode.INTEGRITY_FAILED: "Document index integrity verification failed.",
    DocumentIndexCode.FTS_UNAVAILABLE: "SQLite FTS5 is unavailable.",
    DocumentIndexCode.SCHEMA_INCOMPATIBLE: "Document index storage schema is incompatible.",
    DocumentIndexCode.STORAGE_FAILURE: "Document index storage failed.",
}


class DocumentIndexError(Exception):
    def __init__(self, code: DocumentIndexCode) -> None:
        self.code = code
        super().__init__(_ERROR_MESSAGES[code])


class NormalizedExtractedText(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal["extraction-text-normalization.v1"] = EXTRACTION_NORMALIZATION_VERSION
    text: str


class ParsedSectionBoundary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["parsed-section-boundary.v1"] = "parsed-section-boundary.v1"
    kind: Literal["heading"] = "heading"
    heading: str
    block_ordinal: int


class StructuralDiagnosticCode(StrEnum):
    END_BOUNDARY_ITEM_1B = "end_boundary_item_1b"
    END_BOUNDARY_ITEM_2 = "end_boundary_item_2"


class ParsedDocumentSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["parsed-document-section.v1"] = "parsed-document-section.v1"
    snapshot_id: str
    snapshot_digest: str
    parser_profile: str
    parser_version: str
    normalization_version: Literal["extraction-text-normalization.v1"]
    section_key: str
    heading: str
    paragraphs: tuple[str, ...]
    content_digest: str
    start_boundary: ParsedSectionBoundary
    end_boundary: ParsedSectionBoundary
    safe_diagnostics: tuple[StructuralDiagnosticCode, ...] = ()


def normalize_extracted_text(value: str) -> NormalizedExtractedText:
    normalized = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    normalized = " ".join(normalized.replace("\u00a0", " ").split())
    return NormalizedExtractedText(text=normalized)


def build_parsed_document_section(
    *,
    snapshot_id: str,
    snapshot_digest: str,
    parser_profile: str,
    parser_version: str,
    section_key: str,
    heading: str,
    paragraphs: tuple[str, ...],
    start_boundary: ParsedSectionBoundary,
    end_boundary: ParsedSectionBoundary,
    safe_diagnostics: tuple[StructuralDiagnosticCode, ...] = (),
) -> ParsedDocumentSection:
    normalized_heading = normalize_extracted_text(heading).text
    normalized_paragraphs = tuple(normalize_extracted_text(value).text for value in paragraphs)
    if not normalized_heading or not normalized_paragraphs or any(not value for value in normalized_paragraphs):
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    values = {
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
        "parser_profile": parser_profile,
        "parser_version": parser_version,
        "normalization_version": EXTRACTION_NORMALIZATION_VERSION,
        "section_key": section_key,
        "heading": normalized_heading,
        "paragraphs": normalized_paragraphs,
        "start_boundary": start_boundary.model_dump(mode="json"),
        "end_boundary": end_boundary.model_dump(mode="json"),
        "safe_diagnostics": [value.value for value in safe_diagnostics],
    }
    section = ParsedDocumentSection(
        **values,
        content_digest=_digest("parsed-document-section-content.v1", values),
    )
    verify_parsed_document_section(section)
    return section


def verify_parsed_document_section(section: ParsedDocumentSection) -> None:
    if section.schema_version != "parsed-document-section.v1":
        raise DocumentIndexError(DocumentIndexCode.UNKNOWN_SECTION_VERSION)
    if section.normalization_version != EXTRACTION_NORMALIZATION_VERSION:
        raise DocumentIndexError(DocumentIndexCode.UNKNOWN_SECTION_VERSION)
    if section.parser_version not in SUPPORTED_DOCUMENT_PARSER_VERSIONS:
        raise DocumentIndexError(DocumentIndexCode.UNKNOWN_PARSER_VERSION)
    values = {
        "snapshot_id": section.snapshot_id,
        "snapshot_digest": section.snapshot_digest,
        "parser_profile": section.parser_profile,
        "parser_version": section.parser_version,
        "normalization_version": section.normalization_version,
        "section_key": section.section_key,
        "heading": section.heading,
        "paragraphs": section.paragraphs,
        "start_boundary": section.start_boundary.model_dump(mode="json"),
        "end_boundary": section.end_boundary.model_dump(mode="json"),
        "safe_diagnostics": [value.value for value in section.safe_diagnostics],
    }
    if section.content_digest != _digest("parsed-document-section-content.v1", values):
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(domain.encode("ascii") + b"\x00" + payload).hexdigest()
