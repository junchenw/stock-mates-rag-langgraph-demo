"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from pydantic import BaseModel
from pydantic import ConfigDict
from typing import Literal
import hashlib
from stock_mates.retrieval.document_index import DOCUMENT_FTS_TOKENIZER_IDENTITY
from stock_mates.retrieval.document_index import DocumentIndexCode
from stock_mates.retrieval.document_index import DocumentIndexError
from stock_mates.retrieval.document_index import ParsedDocumentSection
from stock_mates.retrieval.document_index import _digest
from stock_mates.retrieval.document_index import verify_parsed_document_section


CHUNKER_VERSION = "paragraph-byte-chunker.v1"


DEFAULT_CHUNK_UTF8_BYTES = 2_000


DOCUMENT_FTS_CONTENT_LINKING_MODE = "contentful"


DOCUMENT_FTS_SCHEMA_VERSION = "document-fts.v1"


class DocumentChunk(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-chunk.v1"] = "document-chunk.v1"
    chunk_id: str
    snapshot_id: str
    snapshot_digest: str
    parsed_section_digest: str
    parser_profile: str
    parser_version: str
    chunker_version: Literal["paragraph-byte-chunker.v1"] = CHUNKER_VERSION
    normalization_version: Literal["extraction-text-normalization.v1"]
    section_key: str
    chunk_ordinal: int
    heading_path: tuple[str, ...]
    first_paragraph_ordinal: int
    last_paragraph_ordinal: int
    content: str
    content_digest: str


class DocumentIndexBuild(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-index-build.v1"] = "document-index-build.v1"
    build_id: str
    corpus_digest: str
    chunk_count: int
    parser_version: str
    chunker_version: str
    normalization_version: str
    fts_schema_version: Literal["document-fts.v1"] = DOCUMENT_FTS_SCHEMA_VERSION
    tokenizer_identity: str
    content_linking_mode: Literal["contentful"] = DOCUMENT_FTS_CONTENT_LINKING_MODE
    sqlite_version: str
    source_scope_digest: str
    build_digest: str


def _build_chunk(
    section: ParsedDocumentSection,
    ordinal: int,
    content: str,
    first_paragraph_ordinal: int,
    last_paragraph_ordinal: int,
) -> DocumentChunk:
    content_digest = _digest_text("document-chunk-content.v1", content)
    values = {
        "snapshot_id": section.snapshot_id,
        "snapshot_digest": section.snapshot_digest,
        "parsed_section_digest": section.content_digest,
        "parser_profile": section.parser_profile,
        "parser_version": section.parser_version,
        "chunker_version": CHUNKER_VERSION,
        "normalization_version": section.normalization_version,
        "section_key": section.section_key,
        "chunk_ordinal": ordinal,
        "heading_path": (section.heading,),
        "first_paragraph_ordinal": first_paragraph_ordinal,
        "last_paragraph_ordinal": last_paragraph_ordinal,
        "content": content,
        "content_digest": content_digest,
    }
    chunk = DocumentChunk(
        **values,
        chunk_id=_digest("document-chunk-identity.v1", _chunk_identity_values(values)),
    )
    verify_document_chunk(chunk)
    return chunk


def _chunk_identity(chunk: DocumentChunk, content_digest: str) -> dict[str, object]:
    return _chunk_identity_values({**chunk.model_dump(mode="json"), "content_digest": content_digest})


def _chunk_identity_values(values: dict[str, object]) -> dict[str, object]:
    keys = (
        "snapshot_id",
        "snapshot_digest",
        "parsed_section_digest",
        "parser_profile",
        "parser_version",
        "chunker_version",
        "normalization_version",
        "section_key",
        "chunk_ordinal",
        "heading_path",
        "first_paragraph_ordinal",
        "last_paragraph_ordinal",
        "content_digest",
    )
    return {key: values[key] for key in keys}


def _digest_text(domain: str, value: str) -> str:
    return hashlib.sha256(domain.encode("ascii") + b"\x00" + value.encode("utf-8")).hexdigest()


def _ordered_chunks(chunks: tuple[DocumentChunk, ...]) -> tuple[DocumentChunk, ...]:
    return tuple(
        sorted(
            chunks,
            key=lambda chunk: (
                chunk.snapshot_id,
                chunk.section_key,
                chunk.chunk_ordinal,
                chunk.chunk_id,
            ),
        )
    )


def _snapshot_scope(snapshots: tuple[object, ...]) -> list[dict[str, str]]:
    scope: dict[str, str] = {}
    for snapshot in snapshots:
        snapshot_id = getattr(snapshot, "snapshot_id", None)
        snapshot_digest = getattr(snapshot, "snapshot_digest", None)
        if not isinstance(snapshot_id, str) or not isinstance(snapshot_digest, str):
            raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
        previous = scope.setdefault(snapshot_id, snapshot_digest)
        if previous != snapshot_digest:
            raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    return [
        {"snapshot_id": snapshot_id, "snapshot_digest": scope[snapshot_id]}
        for snapshot_id in sorted(scope)
    ]


def _split_utf8(value: str, limit: int) -> tuple[str, ...]:
    if len(value.encode("utf-8")) <= limit:
        return (value,)
    words = value.split(" ")
    parts: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if len(candidate.encode("utf-8")) <= limit:
            current = candidate
            continue
        if current:
            parts.append(current)
            current = ""
        if len(word.encode("utf-8")) <= limit:
            current = word
            continue
        fragment = ""
        for character in word:
            if fragment and len(f"{fragment}{character}".encode("utf-8")) > limit:
                parts.append(fragment)
                fragment = ""
            if len(character.encode("utf-8")) > limit:
                raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
            fragment += character
        current = fragment
    if current:
        parts.append(current)
    return tuple(parts)


def _verify_chunk_scope(
    chunks: tuple[DocumentChunk, ...],
    snapshot_scope: list[dict[str, str]],
) -> None:
    scope = {item["snapshot_id"]: item["snapshot_digest"] for item in snapshot_scope}
    if any(scope.get(chunk.snapshot_id) != chunk.snapshot_digest for chunk in chunks):
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)


def build_document_index_metadata(
    chunks: tuple[DocumentChunk, ...],
    *,
    snapshots: tuple[object, ...],
    sqlite_version: str,
) -> DocumentIndexBuild:
    ordered_chunks = _ordered_chunks(chunks)
    for chunk in ordered_chunks:
        verify_document_chunk(chunk)
    snapshot_scope = _snapshot_scope(snapshots)
    _verify_chunk_scope(ordered_chunks, snapshot_scope)
    if not ordered_chunks:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    parser_versions = {chunk.parser_version for chunk in ordered_chunks}
    chunker_versions = {chunk.chunker_version for chunk in ordered_chunks}
    normalization_versions = {chunk.normalization_version for chunk in ordered_chunks}
    if len(parser_versions) != 1 or len(chunker_versions) != 1 or len(normalization_versions) != 1:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    corpus_digest = _digest(
        "document-index-corpus.v1",
        [chunk.model_dump(mode="json") for chunk in ordered_chunks],
    )
    source_scope_digest = _digest("document-index-source-scope.v1", snapshot_scope)
    values = {
        "schema_version": "document-index-build.v1",
        "corpus_digest": corpus_digest,
        "chunk_count": len(ordered_chunks),
        "parser_version": next(iter(parser_versions)),
        "chunker_version": next(iter(chunker_versions)),
        "normalization_version": next(iter(normalization_versions)),
        "fts_schema_version": DOCUMENT_FTS_SCHEMA_VERSION,
        "tokenizer_identity": DOCUMENT_FTS_TOKENIZER_IDENTITY,
        "content_linking_mode": DOCUMENT_FTS_CONTENT_LINKING_MODE,
        "sqlite_version": sqlite_version,
        "source_scope_digest": source_scope_digest,
    }
    build_id = _digest("document-index-build-identity.v1", values)
    build_values = {**values, "build_id": build_id}
    build = DocumentIndexBuild(
        **build_values,
        build_digest=_digest("document-index-build.v1", build_values),
    )
    verify_document_index_build(build, ordered_chunks, snapshots=snapshots)
    return build


def chunk_parsed_section(
    section: ParsedDocumentSection,
    *,
    max_utf8_bytes: int = DEFAULT_CHUNK_UTF8_BYTES,
) -> tuple[DocumentChunk, ...]:
    verify_parsed_document_section(section)
    if max_utf8_bytes < 1:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    pieces: list[tuple[str, int, int]] = []
    current: list[str] = []
    first_ordinal = 0
    last_ordinal = 0
    for ordinal, paragraph in enumerate(section.paragraphs):
        paragraph_parts = _split_utf8(paragraph, max_utf8_bytes)
        for part_index, part in enumerate(paragraph_parts):
            candidate = "\n\n".join([*current, part])
            if current and len(candidate.encode("utf-8")) > max_utf8_bytes:
                pieces.append(("\n\n".join(current), first_ordinal, last_ordinal))
                current = []
            if not current:
                first_ordinal = ordinal
            current.append(part)
            last_ordinal = ordinal
            if part_index < len(paragraph_parts) - 1:
                pieces.append(("\n\n".join(current), first_ordinal, last_ordinal))
                current = []
    if current:
        pieces.append(("\n\n".join(current), first_ordinal, last_ordinal))

    chunks = tuple(
        _build_chunk(section, ordinal, content, first, last)
        for ordinal, (content, first, last) in enumerate(pieces)
    )
    return chunks


def verify_document_chunk(chunk: DocumentChunk) -> None:
    if chunk.schema_version != "document-chunk.v1" or chunk.chunker_version != CHUNKER_VERSION:
        raise DocumentIndexError(DocumentIndexCode.UNKNOWN_CHUNK_VERSION)
    content_digest = _digest_text("document-chunk-content.v1", chunk.content)
    if chunk.content_digest != content_digest:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    identity = _chunk_identity(chunk, content_digest)
    if chunk.chunk_id != _digest("document-chunk-identity.v1", identity):
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)


def verify_document_index_build(
    build: DocumentIndexBuild,
    chunks: tuple[DocumentChunk, ...],
    *,
    snapshots: tuple[object, ...],
) -> None:
    if build.schema_version != "document-index-build.v1":
        raise DocumentIndexError(DocumentIndexCode.UNKNOWN_BUILD_VERSION)
    if (
        build.fts_schema_version != DOCUMENT_FTS_SCHEMA_VERSION
        or build.tokenizer_identity != DOCUMENT_FTS_TOKENIZER_IDENTITY
        or build.content_linking_mode != DOCUMENT_FTS_CONTENT_LINKING_MODE
    ):
        raise DocumentIndexError(DocumentIndexCode.UNKNOWN_BUILD_VERSION)
    ordered_chunks = _ordered_chunks(chunks)
    for chunk in ordered_chunks:
        verify_document_chunk(chunk)
    snapshot_scope = _snapshot_scope(snapshots)
    _verify_chunk_scope(ordered_chunks, snapshot_scope)
    if not ordered_chunks:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    expected_corpus = _digest(
        "document-index-corpus.v1",
        [chunk.model_dump(mode="json") for chunk in ordered_chunks],
    )
    expected_scope = _digest("document-index-source-scope.v1", snapshot_scope)
    if build.chunk_count != len(ordered_chunks):
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    if build.corpus_digest != expected_corpus or build.source_scope_digest != expected_scope:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    if {chunk.parser_version for chunk in ordered_chunks} != {build.parser_version}:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    if {chunk.chunker_version for chunk in ordered_chunks} != {build.chunker_version}:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    if {chunk.normalization_version for chunk in ordered_chunks} != {build.normalization_version}:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    values = {
        "schema_version": build.schema_version,
        "corpus_digest": build.corpus_digest,
        "chunk_count": build.chunk_count,
        "parser_version": build.parser_version,
        "chunker_version": build.chunker_version,
        "normalization_version": build.normalization_version,
        "fts_schema_version": build.fts_schema_version,
        "tokenizer_identity": build.tokenizer_identity,
        "content_linking_mode": build.content_linking_mode,
        "sqlite_version": build.sqlite_version,
        "source_scope_digest": build.source_scope_digest,
    }
    expected_id = _digest("document-index-build-identity.v1", values)
    if build.build_id != expected_id:
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    if build.build_digest != _digest("document-index-build.v1", {**values, "build_id": expected_id}):
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
