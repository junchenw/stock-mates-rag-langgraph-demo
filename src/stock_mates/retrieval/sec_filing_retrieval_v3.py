from __future__ import annotations

from collections import Counter
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from stock_mates.retrieval.document_index_v3 import DocumentChunkV3
from stock_mates.retrieval.document_index import ParsedDocumentSection
from stock_mates.retrieval.sec_8k_events import (
    SEC_8KA_PARSER_PROFILE,
    SEC_8K_PARSER_PROFILE,
)
from stock_mates.retrieval.sec_filing_extraction import (
    TypedAvailability,
    TypedSectionOutcomeV1,
)
from stock_mates.retrieval.sec_structural_extraction import (
    HeadingBlockV1,
    NarrativeBlockV1,
    SecStructuralDocumentV1,
    TableCellBlockV1,
)
_SEC_8K_PARSER_PROFILES = frozenset(
    {SEC_8K_PARSER_PROFILE, SEC_8KA_PARSER_PROFILE}
)


class SelectedEvidenceRoute(StrEnum):
    VERIFIED = "verified"
    GENERIC = "generic"


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TypedSectionSelectorV3(_FrozenModel):
    schema_version: Literal["typed-section-selector.v3"] = "typed-section-selector.v3"
    parser_profile: str
    parser_version: str
    section_key: str

    @field_validator("parser_profile", "parser_version", "section_key")
    @classmethod
    def _identifier(cls, value: str) -> str:
        result = value.strip().lower()
        if not result or len(result.encode("utf-8")) > 128:
            raise ValueError("selector identifiers must be stable bounded values")
        return result


class SecFilingRetrievalScopeV3(_FrozenModel):
    schema_version: Literal["sec-filing-retrieval-scope.v3"] = (
        "sec-filing-retrieval-scope.v3"
    )
    snapshot_id: str
    snapshot_digest: str
    metadata_id: str
    metadata_digest: str
    source_id: Literal["sec-edgar"] = "sec-edgar"
    subject_type: Literal["cik"] = "cik"
    subject_id: str
    document_id: str
    accession: str
    form: Literal["10-K", "10-Q", "8-K", "8-K/A", "DEF 14A"]
    acceptance_time: str
    structural_document_digest: str
    build_id: str
    build_digest: str


class BoundQuoteableSpanV1(_FrozenModel):
    schema_version: Literal["v3-bound-quoteable-span.v1"] = (
        "v3-bound-quoteable-span.v1"
    )
    chunk_id: str
    block_id: str
    source_start_utf8: int
    source_end_utf8: int
    body_start_utf8: int
    body_end_utf8: int


class V3TypedRouteBindingV1(_FrozenModel):
    schema_version: Literal["v3-typed-route-binding.v1"] = (
        "v3-typed-route-binding.v1"
    )
    build_id: str
    snapshot_id: str
    selector: TypedSectionSelectorV3
    typed_section_digest: str
    quoteable_spans: tuple[BoundQuoteableSpanV1, ...]

    @model_validator(mode="after")
    def _canonical(self) -> "V3TypedRouteBindingV1":
        if not self.quoteable_spans or len(set(self.quoteable_spans)) != len(
            self.quoteable_spans
        ):
            raise ValueError("typed route binding must be nonempty and unique")
        return self


def verify_v3_typed_route_binding(
    *, binding: V3TypedRouteBindingV1, chunks: tuple[DocumentChunkV3, ...]
) -> None:
    available = {
        BoundQuoteableSpanV1(
            chunk_id=chunk.chunk_id,
            block_id=span.block_id,
            source_start_utf8=span.source_start_utf8,
            source_end_utf8=span.source_end_utf8,
            body_start_utf8=span.body_start_utf8,
            body_end_utf8=span.body_end_utf8,
        )
        for chunk in chunks
        if chunk.snapshot_id == binding.snapshot_id
        for span in chunk.body_source_spans
    }
    if not set(binding.quoteable_spans).issubset(available):
        raise ValueError("application V3 route binding integrity failed")


def build_v3_typed_route_bindings(
    *,
    build_id: str,
    document: SecStructuralDocumentV1,
    chunks: tuple[DocumentChunkV3, ...],
    typed_outcomes: tuple[TypedSectionOutcomeV1, ...],
    typed_sections: tuple[ParsedDocumentSection, ...],
) -> tuple[V3TypedRouteBindingV1, ...]:
    extracted = tuple(
        item
        for item in typed_outcomes
        if item.availability is TypedAvailability.EXTRACTED
    )
    if len(extracted) != len(typed_sections):
        raise ValueError("V3 typed route section inventory mismatch")
    blocks = tuple(
        item
        for item in document.blocks
        if isinstance(item, NarrativeBlockV1)
        and item.kind == "paragraph"
        and item.content is not None
    )
    bindings = []
    for outcome, section in zip(extracted, typed_sections, strict=True):
        if (
            outcome.parser_profile != section.parser_profile
            or outcome.parser_version != section.parser_version
            or outcome.section_key != section.section_key
            or outcome.section_digest != section.content_digest
        ):
            raise ValueError("V3 typed route section identity mismatch")
        windows = _typed_structural_windows(document=document, section=section)
        matches = _unique_structural_paragraph_match(
            blocks=blocks,
            paragraphs=section.paragraphs,
            windows=windows,
        )
        if matches is None and section.parser_profile in _SEC_8K_PARSER_PROFILES:
            matches = _unique_8k_quoteable_boundary(
                blocks=blocks,
                paragraphs=section.paragraphs,
                windows=windows,
            )
        if matches is None:
            raise ValueError("V3 typed route structural mapping is not unique")
        block_ids = {item.block_id for item in matches}
        spans = tuple(
            BoundQuoteableSpanV1(
                chunk_id=chunk.chunk_id,
                block_id=span.block_id,
                source_start_utf8=span.source_start_utf8,
                source_end_utf8=span.source_end_utf8,
                body_start_utf8=span.body_start_utf8,
                body_end_utf8=span.body_end_utf8,
            )
            for chunk in chunks
            for span in chunk.body_source_spans
            if span.block_id in block_ids
        )
        if {item.block_id for item in spans} != block_ids:
            raise ValueError("V3 typed route quoteable coverage is incomplete")
        bindings.append(
            V3TypedRouteBindingV1(
                build_id=build_id,
                snapshot_id=document.snapshot_id,
                selector=TypedSectionSelectorV3(
                    parser_profile=section.parser_profile,
                    parser_version=section.parser_version,
                    section_key=section.section_key,
                ),
                typed_section_digest=section.content_digest,
                quoteable_spans=spans,
            )
        )
    return tuple(bindings)


def _unique_structural_paragraph_match(
    *,
    blocks: tuple[NarrativeBlockV1, ...],
    paragraphs: tuple[str, ...],
    windows: tuple[tuple[int, int], ...],
) -> tuple[NarrativeBlockV1, ...] | None:
    matches: list[tuple[NarrativeBlockV1, ...]] = []

    def visit(
        candidate_blocks: tuple[NarrativeBlockV1, ...],
        paragraph_index: int,
        block_index: int,
        selected: tuple[NarrativeBlockV1, ...],
    ) -> None:
        if len(matches) > 1:
            return
        if paragraph_index == len(paragraphs):
            matches.append(selected)
            return
        for index in range(block_index, len(candidate_blocks)):
            if candidate_blocks[index].content == paragraphs[paragraph_index]:
                visit(
                    candidate_blocks,
                    paragraph_index + 1,
                    index + 1,
                    (*selected, candidate_blocks[index]),
                )

    for start, end in windows:
        scoped = tuple(item for item in blocks if start < item.ordinal < end)
        visit(scoped, 0, 0, ())
        if len(matches) > 1:
            break
    return matches[0] if len(matches) == 1 else None


def _unique_8k_quoteable_boundary(
    *,
    blocks: tuple[NarrativeBlockV1, ...],
    paragraphs: tuple[str, ...],
    windows: tuple[tuple[int, int], ...],
) -> tuple[NarrativeBlockV1, ...] | None:
    if len(windows) != 1:
        return None
    start, end = windows[0]
    scoped = tuple(item for item in blocks if start < item.ordinal < end)
    if not scoped:
        return None
    missing = Counter(paragraphs) - Counter(item.content for item in scoped)
    if not missing:
        return None
    return scoped


def _typed_structural_windows(
    *,
    document: SecStructuralDocumentV1,
    section: ParsedDocumentSection,
) -> tuple[tuple[int, int], ...]:
    headings = tuple(
        item
        for item in document.blocks
        if isinstance(item, HeadingBlockV1)
        or (
            section.parser_profile in _SEC_8K_PARSER_PROFILES
            and isinstance(item, TableCellBlockV1)
        )
    )
    starts = tuple(
        item.ordinal
        for item in headings
        if item.content == section.start_boundary.heading
    )
    if not starts and section.start_boundary.block_ordinal == 0:
        starts = (-1,)
    document_end = len(document.blocks)
    windows = []
    for start in starts:
        if section.end_boundary.heading == "[end-of-document]":
            windows.append((start, document_end))
            continue
        ends = tuple(
            item.ordinal
            for item in headings
            if item.ordinal > start and item.content == section.end_boundary.heading
        )
        if ends:
            windows.append((start, min(ends)))
    return tuple(windows)
