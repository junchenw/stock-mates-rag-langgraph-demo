from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_serializer

from stock_mates.retrieval.documents import DocumentSourcePolicySnapshot
from stock_mates.retrieval.document_index import DOCUMENT_FTS_TOKENIZER_IDENTITY
from stock_mates.retrieval.sec_structural_extraction import (
    MDA_HEADINGS_EXTRACTOR_VERSION,
    _MDA_ITEM_RE,
    _PART_TWO_RE,
    SecStructuralDocumentV1,
    StructuralSourceLocationV1,
)


CHUNKER_VERSION = "sec-structure-byte-chunker.v1"
SENTENCE_SPLITTER_VERSION = "sec-structure-sentence-splitter.v1"
CONTEXT_RENDERER_VERSION = "sec-structure-context-renderer.v1"
NORMALIZATION_VERSION = "extraction-text-normalization.v1"
DEFAULT_BODY_UTF8_BYTES = 2_000
DEFAULT_CONTEXT_UTF8_BYTES = 2_000
# Issue #1558: a v6 10-Q MD&A section with less narrative than this packs into its nearest unpacked MD&A parent.
MDA_PACKING_VERSION = "mda-short-section-packing.v1"
MDA_PACKING_NARRATIVE_UTF8_BYTES = 1_000


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StructuralBodySourceSpanV1(_FrozenModel):
    schema_version: Literal["structural-body-source-span.v1"] = (
        "structural-body-source-span.v1"
    )
    block_id: str
    block_kind: Literal["paragraph", "list_item", "table_data_cell"]
    source_location: StructuralSourceLocationV1
    content_digest: str
    source_start_utf8: int
    source_end_utf8: int
    body_start_utf8: int
    body_end_utf8: int


class StructuralContextSourceRefV1(_FrozenModel):
    schema_version: Literal["structural-context-source-ref.v1"] = (
        "structural-context-source-ref.v1"
    )
    primary_block_id: str
    contributing_block_ids: tuple[str, ...]
    kind: Literal["heading", "table_header_cell"]
    source_locations: tuple[StructuralSourceLocationV1, ...]
    content_digest: str
    source_start_utf8: int = 0
    source_end_utf8: int
    rendered_record: str


class DocumentChunkV3(_FrozenModel):
    schema_version: Literal["document-chunk.v3"] = "document-chunk.v3"
    chunk_id: str
    snapshot_id: str
    snapshot_digest: str
    structural_document_digest: str
    extractor_profile: str
    extractor_version: str
    exclusion_version: str
    source_location_version: str
    chunker_version: Literal["sec-structure-byte-chunker.v1"] = CHUNKER_VERSION
    sentence_splitter_version: Literal["sec-structure-sentence-splitter.v1"] = (
        SENTENCE_SPLITTER_VERSION
    )
    normalization_version: Literal["extraction-text-normalization.v1"] = (
        NORMALIZATION_VERSION
    )
    context_renderer_version: Literal["sec-structure-context-renderer.v1"] = (
        CONTEXT_RENDERER_VERSION
    )
    chunk_ordinal: int
    section_id: str
    body_kind: Literal["narrative", "table"]
    body: str
    body_digest: str
    context: str
    context_digest: str
    body_source_spans: tuple[StructuralBodySourceSpanV1, ...]
    context_source_refs: tuple[StructuralContextSourceRefV1, ...]
    omitted_context_source_refs: tuple[StructuralContextSourceRefV1, ...]
    source_policy: DocumentSourcePolicySnapshot
    # Issue #1558: set only on a packed v6 MD&A chunk: every sub-heading path among its body blocks, in order. Pool
    # rows and citation labels show it; retrieval context does not. Absent from every other chunk's dump and identity.
    heading_paths: tuple[tuple[str, ...], ...] | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_heading_paths(self, handler):
        data = handler(self)
        if self.heading_paths is None:
            data.pop("heading_paths", None)
        return data


class StructuralRetrievalProfileV1(_FrozenModel):
    schema_version: Literal["structural-retrieval-profile.v1"] = (
        "structural-retrieval-profile.v1"
    )
    mode: Literal["body_only", "context_and_body"]
    match_scope: Literal["body", "all_columns"]
    bm25_weights: tuple[float, float]
    fts_column_order: tuple[Literal["context"], Literal["body"]] = (
        "context",
        "body",
    )
    query_normalization_version: Literal["document-query-normalization.v1"] = (
        "document-query-normalization.v1"
    )
    match_expression_version: Literal["document-fts-match-expression.v1"] = (
        "document-fts-match-expression.v1"
    )
    context_renderer_version: Literal["sec-structure-context-renderer.v1"] = (
        CONTEXT_RENDERER_VERSION
    )
    tokenizer_identity: str = DOCUMENT_FTS_TOKENIZER_IDENTITY
    fts_schema_version: Literal["document-fts.v3"] = "document-fts.v3"


class DocumentIndexSourceScopeV3(_FrozenModel):
    schema_version: Literal["document-index-source-scope.v3"] = (
        "document-index-source-scope.v3"
    )
    snapshot_id: str
    snapshot_digest: str
    structural_document_digest: str
    source_policy: DocumentSourcePolicySnapshot


class DocumentIndexBuildV3(_FrozenModel):
    schema_version: Literal["document-index-build.v3"] = "document-index-build.v3"
    build_id: str
    corpus_digest: str
    chunk_count: int
    chunker_version: Literal["sec-structure-byte-chunker.v1"] = CHUNKER_VERSION
    sentence_splitter_version: Literal["sec-structure-sentence-splitter.v1"] = (
        SENTENCE_SPLITTER_VERSION
    )
    normalization_version: Literal["extraction-text-normalization.v1"] = (
        NORMALIZATION_VERSION
    )
    context_renderer_version: Literal["sec-structure-context-renderer.v1"] = (
        CONTEXT_RENDERER_VERSION
    )
    fts_schema_version: Literal["document-fts.v3"] = "document-fts.v3"
    fts_column_order: tuple[Literal["context"], Literal["body"]] = (
        "context",
        "body",
    )
    tokenizer_identity: str = DOCUMENT_FTS_TOKENIZER_IDENTITY
    content_linking_mode: Literal["contentful"] = "contentful"
    query_normalization_version: Literal["document-query-normalization.v1"] = (
        "document-query-normalization.v1"
    )
    match_expression_version: Literal["document-fts-match-expression.v1"] = (
        "document-fts-match-expression.v1"
    )
    retrieval_profiles: tuple[StructuralRetrievalProfileV1, ...]
    sqlite_version: str
    source_scope: tuple[DocumentIndexSourceScopeV3, ...]
    source_scope_digest: str
    build_digest: str


def chunk_sec_structural_document_v3(
    *,
    document: SecStructuralDocumentV1,
    source_policy: DocumentSourcePolicySnapshot,
    max_body_utf8_bytes: int = DEFAULT_BODY_UTF8_BYTES,
    max_context_utf8_bytes: int = DEFAULT_CONTEXT_UTF8_BYTES,
) -> tuple[DocumentChunkV3, ...]:
    if max_body_utf8_bytes < 1 or max_context_utf8_bytes < 0:
        raise ValueError("chunk bounds must be non-negative")
    blocks = {block.block_id: block for block in document.blocks}
    packed = mda_pack_map(document)
    groups: dict[tuple[str, str, str], list[object]] = defaultdict(list)
    order: list[tuple[str, str, str]] = []
    for block in document.blocks:
        if block.kind not in {"paragraph", "list_item", "table_data_cell"}:
            continue
        if not block.content:
            continue
        family = "table" if block.kind == "table_data_cell" else "narrative"
        table_id = getattr(block, "table_block_id", "") if family == "table" else ""
        section_id = packed.get(block.section_id, block.section_id) if family == "narrative" else block.section_id
        key = (section_id, family, table_id)
        if key not in groups:
            order.append(key)
        groups[key].append(block)

    raw_chunks: list[tuple[str, str, list[tuple[object, int, int]], str]] = []
    for key in order:
        section_id, family, _table_id = key
        current: list[tuple[object, int, int]] = []
        current_body = ""
        prior_row = None
        for block in groups[key]:
            encoded = block.content.encode("utf-8")
            fragments = (
                _sentence_then_utf8_ranges(block.content, max_body_utf8_bytes)
                if family == "narrative"
                else _utf8_ranges(encoded, max_body_utf8_bytes)
            )
            for start, end in fragments:
                fragment = encoded[start:end].decode("utf-8")
                separator = ""
                if current:
                    if family == "narrative":
                        separator = "\n\n"
                    else:
                        row = getattr(block, "row_block_id")
                        separator = "\t" if row == prior_row else "\n"
                if current and len((current_body + separator + fragment).encode("utf-8")) > max_body_utf8_bytes:
                    raw_chunks.append((section_id, family, current, current_body))
                    current = []
                    current_body = ""
                    separator = ""
                current_body += separator + fragment
                current.append((block, start, end))
                prior_row = getattr(block, "row_block_id", None)
            if current and len(current_body.encode("utf-8")) == max_body_utf8_bytes:
                raw_chunks.append((section_id, family, current, current_body))
                current = []
                current_body = ""
                prior_row = None
        if current:
            raw_chunks.append((section_id, family, current, current_body))

    section_paths = {section.section_id: tuple(section.heading_path) for section in document.sections}
    chunks = []
    for ordinal, (section_id, family, pieces, body) in enumerate(raw_chunks):
        context, included, omitted = _render_context(
            pieces=pieces,
            blocks=blocks,
            document=document,
            max_utf8_bytes=max_context_utf8_bytes,
        )
        spans = []
        cursor = 0
        previous = None
        for block, start, end in pieces:
            if previous is not None:
                if family == "narrative":
                    cursor += 2
                else:
                    cursor += 1
            length = end - start
            spans.append(
                StructuralBodySourceSpanV1(
                    block_id=block.block_id,
                    block_kind=block.kind,
                    source_location=block.source_location,
                    content_digest=block.content_digest,
                    source_start_utf8=start,
                    source_end_utf8=end,
                    body_start_utf8=cursor,
                    body_end_utf8=cursor + length,
                )
            )
            cursor += length
            previous = block
        values = {
            "schema_version": "document-chunk.v3",
            "snapshot_id": document.snapshot_id,
            "snapshot_digest": document.snapshot_digest,
            "structural_document_digest": document.document_digest,
            "extractor_profile": document.extractor_profile,
            "extractor_version": document.extractor_version,
            "exclusion_version": document.exclusion_version,
            "source_location_version": document.source_location_version,
            "chunker_version": CHUNKER_VERSION,
            "sentence_splitter_version": SENTENCE_SPLITTER_VERSION,
            "normalization_version": NORMALIZATION_VERSION,
            "context_renderer_version": CONTEXT_RENDERER_VERSION,
            "chunk_ordinal": ordinal,
            "section_id": section_id,
            "body_kind": family,
            "body": body,
            "body_digest": _digest("document-chunk-body.v3", body),
            "context": context,
            "context_digest": _digest("document-chunk-context.v3", context),
            "body_source_spans": [item.model_dump(mode="json") for item in spans],
            "context_source_refs": [item.model_dump(mode="json") for item in included],
            "omitted_context_source_refs": [
                item.model_dump(mode="json") for item in omitted
            ],
            "source_policy": source_policy.model_dump(mode="json"),
        }
        if family == "narrative" and any(block.section_id in packed for block, _start, _end in pieces):
            values["heading_paths"] = [list(path) for path in _block_paths(pieces, section_paths)]
        chunks.append(
            DocumentChunkV3(
                **values,
                chunk_id=_digest("document-chunk-identity.v3", values),
            )
        )
    result = tuple(chunks)
    verify_document_chunks_v3(document=document, chunks=result)
    return result


def build_document_index_metadata_v3(
    *, chunks: tuple[DocumentChunkV3, ...], sqlite_version: str
) -> DocumentIndexBuildV3:
    ordered = tuple(sorted(chunks, key=lambda item: (item.snapshot_id, item.chunk_ordinal, item.chunk_id)))
    if not ordered or len({item.chunk_id for item in ordered}) != len(ordered):
        raise ValueError("V3 chunks must be nonempty and unique")
    for chunk in ordered:
        verify_document_chunk_v3(chunk)
    scopes = tuple(
        DocumentIndexSourceScopeV3(
            snapshot_id=chunk.snapshot_id,
            snapshot_digest=chunk.snapshot_digest,
            structural_document_digest=chunk.structural_document_digest,
            source_policy=chunk.source_policy,
        )
        for chunk in _first_chunk_per_snapshot(ordered)
    )
    profiles = (
        StructuralRetrievalProfileV1(
            mode="body_only",
            match_scope="body",
            bm25_weights=(0.0, 1.0),
        ),
        StructuralRetrievalProfileV1(
            mode="context_and_body",
            match_scope="all_columns",
            bm25_weights=(1.0, 1.0),
        ),
    )
    corpus_digest = _digest(
        "document-index-corpus.v3",
        [item.model_dump(mode="json") for item in ordered],
    )
    scope_digest = _digest(
        "document-index-source-scope.v3",
        [item.model_dump(mode="json") for item in scopes],
    )
    values = {
        "schema_version": "document-index-build.v3",
        "corpus_digest": corpus_digest,
        "chunk_count": len(ordered),
        "chunker_version": CHUNKER_VERSION,
        "sentence_splitter_version": SENTENCE_SPLITTER_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "context_renderer_version": CONTEXT_RENDERER_VERSION,
        "fts_schema_version": "document-fts.v3",
        "fts_column_order": ["context", "body"],
        "tokenizer_identity": DOCUMENT_FTS_TOKENIZER_IDENTITY,
        "content_linking_mode": "contentful",
        "query_normalization_version": "document-query-normalization.v1",
        "match_expression_version": "document-fts-match-expression.v1",
        "retrieval_profiles": [item.model_dump(mode="json") for item in profiles],
        "sqlite_version": sqlite_version,
        "source_scope": [item.model_dump(mode="json") for item in scopes],
        "source_scope_digest": scope_digest,
    }
    build_id = _digest("document-index-build-id.v3", values)
    digest_values = {**values, "build_id": build_id}
    return DocumentIndexBuildV3(
        **digest_values,
        build_digest=_digest("document-index-build.v3", digest_values),
    )


def verify_document_chunk_v3(chunk: DocumentChunkV3) -> None:
    if (
        chunk.body_digest != _digest("document-chunk-body.v3", chunk.body)
        or chunk.context_digest != _digest("document-chunk-context.v3", chunk.context)
    ):
        raise ValueError("document chunk V3 integrity failed")
    body_bytes = chunk.body.encode("utf-8")
    prior_body_end = -1
    for span in chunk.body_source_spans:
        if (
            span.source_start_utf8 < 0
            or span.source_start_utf8 >= span.source_end_utf8
            or span.body_start_utf8 < 0
            or span.body_start_utf8 >= span.body_end_utf8
            or span.body_start_utf8 <= prior_body_end
            or span.body_end_utf8 > len(body_bytes)
            or span.body_end_utf8 - span.body_start_utf8
            != span.source_end_utf8 - span.source_start_utf8
        ):
            raise ValueError("document chunk V3 source-span integrity failed")
        prior_body_end = span.body_end_utf8
    values = chunk.model_dump(mode="json", exclude={"chunk_id"})
    if chunk.chunk_id != _digest("document-chunk-identity.v3", values):
        raise ValueError("document chunk V3 identity integrity failed")


def verify_document_chunks_v3(
    *, document: SecStructuralDocumentV1, chunks: tuple[DocumentChunkV3, ...]
) -> None:
    blocks = {item.block_id: item for item in document.blocks}
    expected = {
        item.block_id: len(item.content.encode("utf-8"))
        for item in document.blocks
        if item.kind in {"paragraph", "list_item", "table_data_cell"}
        and item.content
    }
    coverage: dict[str, list[tuple[int, int]]] = defaultdict(list)
    section_paths = {section.section_id: tuple(section.heading_path) for section in document.sections}
    if [item.chunk_ordinal for item in chunks] != list(range(len(chunks))):
        raise ValueError("document chunk V3 ordering integrity failed")
    for chunk in chunks:
        verify_document_chunk_v3(chunk)
        if (
            chunk.snapshot_id != document.snapshot_id
            or chunk.snapshot_digest != document.snapshot_digest
            or chunk.structural_document_digest != document.document_digest
            or chunk.extractor_version != document.extractor_version
        ):
            raise ValueError("document chunk V3 structural identity failed")
        if any(span.block_id not in blocks for span in chunk.body_source_spans):
            raise ValueError("document chunk V3 source coverage integrity failed")
        moved = any(blocks[span.block_id].section_id != chunk.section_id for span in chunk.body_source_spans)
        if moved != (chunk.heading_paths is not None) or moved and (
            document.extractor_version != MDA_HEADINGS_EXTRACTOR_VERSION
            or chunk.heading_paths != _block_paths(
                [(blocks[span.block_id], 0, 0) for span in chunk.body_source_spans], section_paths)
        ):
            raise ValueError("document chunk V3 heading paths integrity failed")
        body_bytes = chunk.body.encode("utf-8")
        for span in chunk.body_source_spans:
            block = blocks.get(span.block_id)
            if (
                block is None
                or block.kind != span.block_kind
                or block.content_digest != span.content_digest
                or block.source_location != span.source_location
            ):
                raise ValueError("document chunk V3 source coverage integrity failed")
            source_bytes = block.content.encode("utf-8")
            if source_bytes[span.source_start_utf8 : span.source_end_utf8] != body_bytes[
                span.body_start_utf8 : span.body_end_utf8
            ]:
                raise ValueError("document chunk V3 source coverage integrity failed")
            coverage[span.block_id].append(
                (span.source_start_utf8, span.source_end_utf8)
            )
        for ref in (*chunk.context_source_refs, *chunk.omitted_context_source_refs):
            contributors = [blocks.get(block_id) for block_id in ref.contributing_block_ids]
            if (
                not contributors
                or any(item is None for item in contributors)
                or any(item.kind not in {"heading", "table_header_cell"} for item in contributors)
                or any(item.content != contributors[0].content for item in contributors)
                or ref.primary_block_id not in ref.contributing_block_ids
                or ref.kind != blocks[ref.primary_block_id].kind
                or ref.content_digest != blocks[ref.primary_block_id].content_digest
                or ref.source_start_utf8 != 0
                or ref.source_end_utf8 != len(contributors[0].content.encode("utf-8"))
                or ref.source_locations != tuple(item.source_location for item in contributors)
            ):
                raise ValueError("document chunk V3 context integrity failed")
        if chunk.context != "\n".join(
            item.rendered_record for item in chunk.context_source_refs
        ):
            raise ValueError("document chunk V3 context rendering integrity failed")
    if set(coverage) != set(expected):
        raise ValueError("document chunk V3 quoteable source coverage failed")
    for block_id, byte_length in expected.items():
        ranges = sorted(coverage[block_id])
        cursor = 0
        for start, end in ranges:
            if start != cursor or end <= start:
                raise ValueError("document chunk V3 quoteable source coverage failed")
            cursor = end
        if cursor != byte_length:
            raise ValueError("document chunk V3 quoteable source coverage failed")


def verify_document_index_build_v3(
    *, build: DocumentIndexBuildV3, chunks: tuple[DocumentChunkV3, ...]
) -> None:
    expected = build_document_index_metadata_v3(
        chunks=chunks,
        sqlite_version=build.sqlite_version,
    )
    if expected != build:
        raise ValueError("document index build V3 integrity failed")


def mda_pack_map(document: SecStructuralDocumentV1) -> dict[str, str]:
    """Issue #1558 rule R2, v6 10-Q documents only: {section id: target section id}. An MD&A section with under
    1,000 B of narrative (paragraphs and list items) packs into its nearest unpacked parent inside MD&A; a section whose
    own heading or an ancestor's below the MD&A item names a segment never packs. Tables never move."""
    if document.extractor_version != MDA_HEADINGS_EXTRACTOR_VERSION:
        return {}
    # MD&A as the extractor bounds it: the first Item 2 section outside Part II, and every section below it.
    mda = next((tuple(section.heading_path) for section in document.sections if section.heading_path
                and _MDA_ITEM_RE.match(section.heading_path[-1])
                and not any(_PART_TWO_RE.match(heading) for heading in section.heading_path)), None)
    if mda is None:
        return {}
    depth = len(mda)
    narrative: dict[str, int] = defaultdict(int)
    for block in document.blocks:
        if block.kind in {"paragraph", "list_item"} and block.content:
            narrative[block.section_id] += len(block.content.encode("utf-8"))
    latest: dict[tuple[str, ...], str] = {}
    direct = {}
    for section in document.sections:  # document order: the parent is the latest section seen with the parent path
        path = tuple(section.heading_path)
        parent = latest.get(path[:-1])
        latest[path] = section.section_id
        if len(path) <= depth or path[:depth] != mda or parent is None:
            continue
        if not 0 < narrative[section.section_id] < MDA_PACKING_NARRATIVE_UTF8_BYTES:
            continue
        if any("segment" in heading.lower() for heading in path[depth:]):
            continue
        direct[section.section_id] = parent

    def target(section_id: str) -> str:
        seen = {section_id}
        while (section_id := direct[section_id]) in direct and section_id not in seen:
            seen.add(section_id)
        return section_id

    return {section_id: target(section_id) for section_id in direct}


def _block_paths(pieces, section_paths) -> tuple[tuple[str, ...], ...]:
    paths: list[tuple[str, ...]] = []
    for block, _start, _end in pieces:
        path = section_paths.get(block.section_id, tuple(block.heading_path))
        if path not in paths:
            paths.append(path)
    return tuple(paths)


def _first_chunk_per_snapshot(chunks: tuple[DocumentChunkV3, ...]):
    seen = set()
    for chunk in chunks:
        if chunk.snapshot_id in seen:
            continue
        seen.add(chunk.snapshot_id)
        yield chunk


def _render_context(*, pieces, blocks, document, max_utf8_bytes):
    body_blocks = []
    for block, _start, _end in pieces:
        if block.block_id not in {item.block_id for item in body_blocks}:
            body_blocks.append(block)

    candidates = []
    for block in body_blocks:
        if block.kind != "table_data_cell":
            continue
        for block_id in block.applicable_header_block_ids:
            if block_id not in [item.block_id for item in candidates]:
                candidates.append(blocks[block_id])

    first = body_blocks[0]
    for depth in range(len(first.heading_path) - 1, -1, -1):
        component = first.heading_path[depth]
        matches = [
            block
            for block in document.blocks
            if block.kind == "heading"
            and block.ordinal < first.ordinal
            and block.content == component
            and tuple(block.heading_path[: depth + 1])
            == tuple(first.heading_path[: depth + 1])
        ]
        if matches:
            candidates.append(max(matches, key=lambda item: item.ordinal))

    retained = []
    by_content: dict[bytes, int] = {}
    for block in candidates:
        if not block.content:
            continue
        encoded = block.content.encode("utf-8")
        if encoded in by_content:
            index = by_content[encoded]
            existing = retained[index]
            contributing_ids = tuple(
                sorted(
                    (*existing.contributing_block_ids, block.block_id),
                    key=lambda block_id: blocks[block_id].ordinal,
                )
            )
            retained[index] = existing.model_copy(
                update={
                    "contributing_block_ids": contributing_ids,
                    "source_locations": tuple(
                        blocks[block_id].source_location
                        for block_id in contributing_ids
                    ),
                }
            )
            continue
        prefix = "TABLE_HEADER" if block.kind == "table_header_cell" else "HEADING"
        record = f"{prefix}\t{block.content}"
        by_content[encoded] = len(retained)
        retained.append(
            StructuralContextSourceRefV1(
                primary_block_id=block.block_id,
                contributing_block_ids=(block.block_id,),
                kind=block.kind,
                source_locations=(block.source_location,),
                content_digest=block.content_digest,
                source_end_utf8=len(encoded),
                rendered_record=record,
            )
        )

    included = []
    omitted = []
    rendered = ""
    for item in retained:
        candidate = item.rendered_record if not rendered else f"{rendered}\n{item.rendered_record}"
        if len(candidate.encode("utf-8")) <= max_utf8_bytes:
            rendered = candidate
            included.append(item)
        else:
            omitted.append(item)
    return rendered, tuple(included), tuple(omitted)


def _utf8_ranges(value: bytes, limit: int) -> tuple[tuple[int, int], ...]:
    ranges = []
    start = 0
    while start < len(value):
        end = min(start + limit, len(value))
        while end > start:
            try:
                value[start:end].decode("utf-8")
                break
            except UnicodeDecodeError:
                end -= 1
        if end == start:
            raise ValueError("UTF-8 boundary could not be determined")
        ranges.append((start, end))
        start = end
    return tuple(ranges)


def _sentence_then_utf8_ranges(
    value: str, limit: int
) -> tuple[tuple[int, int], ...]:
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return ((0, len(encoded)),)
    character_boundaries = [match.end() for match in re.finditer(r"[.?!](?:\s+|$)", value)]
    if not character_boundaries or character_boundaries[-1] != len(value):
        character_boundaries.append(len(value))
    byte_boundaries = [len(value[:end].encode("utf-8")) for end in character_boundaries]
    ranges = []
    start = 0
    for boundary in byte_boundaries:
        if boundary - start <= limit:
            if boundary == len(encoded):
                ranges.append((start, boundary))
                start = boundary
            continue
        prior = next((item for item in reversed(byte_boundaries) if start < item < boundary and item - start <= limit), None)
        if prior is not None:
            ranges.append((start, prior))
            start = prior
        if boundary - start > limit:
            for relative_start, relative_end in _utf8_ranges(encoded[start:boundary], limit):
                ranges.append((start + relative_start, start + relative_end))
            start = boundary
        elif boundary == len(encoded):
            ranges.append((start, boundary))
            start = boundary
    if start < len(encoded):
        ranges.extend(
            (start + left, start + right)
            for left, right in _utf8_ranges(encoded[start:], limit)
        )
    return tuple(ranges)


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        {"domain": domain, "value": value},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
