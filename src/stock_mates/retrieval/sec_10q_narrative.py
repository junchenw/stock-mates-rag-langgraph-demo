from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_index import (
    DocumentIndexCode,
    DocumentIndexError,
    ParsedDocumentSection,
    ParsedSectionBoundary,
    build_parsed_document_section,
    normalize_extracted_text,
)
from stock_mates.retrieval.documents import DocumentSnapshot, verify_document_snapshot
from stock_mates.retrieval.sec_html import SecHtmlBlock, parse_sec_html_blocks


SEC_10Q_NARRATIVE_PROFILE_ID = "sec-10-q-narrative.v1"
SEC_10Q_NARRATIVE_PARSER_VERSION = "sec-10-q-narrative-parser.v1"
SEC_10Q_SECTION_KEYS = (
    "mda",
    "liquidity_and_capital_resources",
    "risk_factors",
    "controls_and_procedures",
)


class Sec10QNarrativeProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["sec-10-q-narrative-profile.v1"] = "sec-10-q-narrative-profile.v1"
    profile_id: Literal["sec-10-q-narrative.v1"] = SEC_10Q_NARRATIVE_PROFILE_ID
    form: Literal["10-Q"] = "10-Q"
    liquidity_headings: tuple[str, ...] = ("liquidity and capital resources",)


SEC_10Q_NARRATIVE_PROFILE = Sec10QNarrativeProfile()


class Sec10QSectionStatus(StrEnum):
    EXTRACTED = "extracted"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    MALFORMED = "malformed"


class Sec10QSectionDiagnostic(StrEnum):
    SECTION_MISSING = "section_missing"
    SECTION_AMBIGUOUS = "section_ambiguous"
    SECTION_MALFORMED = "section_malformed"


class Sec10QSectionOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["sec-10-q-section-outcome.v1"] = "sec-10-q-section-outcome.v1"
    section_key: Literal[
        "mda",
        "liquidity_and_capital_resources",
        "risk_factors",
        "controls_and_procedures",
    ]
    status: Sec10QSectionStatus
    section: ParsedDocumentSection | None = None
    diagnostic_code: Sec10QSectionDiagnostic | None = None

    @model_validator(mode="after")
    def _validate_payload(self) -> "Sec10QSectionOutcome":
        if self.status is Sec10QSectionStatus.EXTRACTED:
            if self.section is None or self.diagnostic_code is not None:
                raise ValueError("extracted outcomes require only a section")
        elif self.section is not None or self.diagnostic_code is None:
            raise ValueError("non-extracted outcomes require only a diagnostic")
        return self


class Sec10QNarrativeResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["sec-10-q-narrative-result.v1"] = "sec-10-q-narrative-result.v1"
    snapshot_id: str
    snapshot_digest: str
    parser_profile: Literal["sec-10-q-narrative.v1"] = SEC_10Q_NARRATIVE_PROFILE_ID
    parser_version: Literal["sec-10-q-narrative-parser.v1"] = SEC_10Q_NARRATIVE_PARSER_VERSION
    outcomes: tuple[Sec10QSectionOutcome, ...]

    @model_validator(mode="after")
    def _validate_order(self) -> "Sec10QNarrativeResult":
        if tuple(outcome.section_key for outcome in self.outcomes) != SEC_10Q_SECTION_KEYS:
            raise ValueError("10-Q section outcomes must use the fixed order")
        return self


_PART_I_RE = re.compile(r"^part\s+i$", re.IGNORECASE)
_PART_II_RE = re.compile(r"^part\s+ii$", re.IGNORECASE)
_ITEM_2_RE = re.compile(r"^item\s+2(?:\s*[.:\-])?\s+management(?:'|’)?s\s+discussion\s+and\s+analysis.*$", re.IGNORECASE)
_ITEM_3_RE = re.compile(r"^item\s+3(?:\s*[.:\-])?.*$", re.IGNORECASE)
_ITEM_4_RE = re.compile(r"^item\s+4(?:\s*[.:\-])?\s+controls\s+and\s+procedures$", re.IGNORECASE)
_ITEM_1A_RE = re.compile(r"^item\s+1a(?:\s*[.:\-])?\s+risk\s+factors$", re.IGNORECASE)
_ANY_ITEM_RE = re.compile(r"^item\s+[0-9]+[a-z]?(?:\s*[.:\-])?.*$", re.IGNORECASE)


def parse_sec_10q_narratives(
    snapshot: DocumentSnapshot,
    profile: Sec10QNarrativeProfile,
) -> Sec10QNarrativeResult:
    verify_document_snapshot(snapshot)
    if snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED:
        raise DocumentIndexError(DocumentIndexCode.POLICY_BLOCKED)
    if snapshot.media_type != "text/html":
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE)
    if profile != SEC_10Q_NARRATIVE_PROFILE:
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_PROFILE)

    blocks = parse_sec_html_blocks(snapshot.content)
    part_i = _unique_heading(blocks, 0, len(blocks), _PART_I_RE)
    if part_i is None:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    part_ii_matches = _heading_matches(blocks, part_i + 1, len(blocks), _PART_II_RE)
    if len(part_ii_matches) > 1:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    part_ii = part_ii_matches[0] if part_ii_matches else len(blocks)

    mda = _bounded_outcome(
        snapshot, profile, blocks, "mda", part_i + 1, part_ii, _ITEM_2_RE, _ITEM_3_RE
    )
    liquidity = _liquidity_outcome(snapshot, profile, blocks, mda)
    controls = _bounded_outcome(
        snapshot,
        profile,
        blocks,
        "controls_and_procedures",
        part_i + 1,
        part_ii,
        _ITEM_4_RE,
        None,
        fixed_end=part_ii,
    )
    risk = (
        _missing("risk_factors")
        if part_ii == len(blocks)
        else _bounded_outcome(
            snapshot,
            profile,
            blocks,
            "risk_factors",
            part_ii + 1,
            len(blocks),
            _ITEM_1A_RE,
            _ANY_ITEM_RE,
        )
    )
    return Sec10QNarrativeResult(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        outcomes=(mda, liquidity, risk, controls),
    )


def _bounded_outcome(
    snapshot: DocumentSnapshot,
    profile: Sec10QNarrativeProfile,
    blocks: tuple[SecHtmlBlock, ...],
    section_key: str,
    region_start: int,
    region_end: int,
    start_pattern: re.Pattern[str],
    end_pattern: re.Pattern[str] | None,
    *,
    fixed_end: int | None = None,
) -> Sec10QSectionOutcome:
    starts = _heading_matches(blocks, region_start, region_end, start_pattern)
    if not starts:
        return _missing(section_key)
    if len(starts) != 1:
        return _ambiguous(section_key)
    start = starts[0]
    if fixed_end is not None:
        end = fixed_end
    elif end_pattern is None:
        end = region_end
    else:
        ends = _heading_matches(blocks, start + 1, region_end, end_pattern)
        if not ends:
            return _malformed(section_key)
        end = ends[0]
    paragraphs = tuple(
        block.text for block in blocks[start + 1 : end] if block.kind == "paragraph"
    )
    if not paragraphs:
        return _malformed(section_key)
    end_heading = blocks[end].text if end < len(blocks) else "[end-of-document]"
    section = build_parsed_document_section(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        parser_profile=profile.profile_id,
        parser_version=SEC_10Q_NARRATIVE_PARSER_VERSION,
        section_key=section_key,
        heading=blocks[start].text,
        paragraphs=paragraphs,
        start_boundary=ParsedSectionBoundary(
            heading=blocks[start].text, block_ordinal=start
        ),
        end_boundary=ParsedSectionBoundary(heading=end_heading, block_ordinal=end),
    )
    return Sec10QSectionOutcome(
        section_key=section_key,
        status=Sec10QSectionStatus.EXTRACTED,
        section=section,
    )


def _liquidity_outcome(
    snapshot: DocumentSnapshot,
    profile: Sec10QNarrativeProfile,
    blocks: tuple[SecHtmlBlock, ...],
    mda: Sec10QSectionOutcome,
) -> Sec10QSectionOutcome:
    if mda.status is not Sec10QSectionStatus.EXTRACTED or mda.section is None:
        return Sec10QSectionOutcome(
            section_key="liquidity_and_capital_resources",
            status=mda.status,
            diagnostic_code=mda.diagnostic_code,
        )
    start = mda.section.start_boundary.block_ordinal
    end = mda.section.end_boundary.block_ordinal
    allowed = set(profile.liquidity_headings)
    matches = [
        block.ordinal
        for block in blocks[start + 1 : end]
        if block.kind == "heading"
        and normalize_extracted_text(block.text).text.casefold() in allowed
    ]
    if not matches:
        return _missing("liquidity_and_capital_resources")
    if len(matches) != 1:
        return _ambiguous("liquidity_and_capital_resources")
    liquidity_start = matches[0]
    level = blocks[liquidity_start].heading_level
    liquidity_end = next(
        (
            block.ordinal
            for block in blocks[liquidity_start + 1 : end]
            if block.kind == "heading"
            and block.heading_level is not None
            and level is not None
            and block.heading_level <= level
        ),
        end,
    )
    paragraphs = tuple(
        block.text
        for block in blocks[liquidity_start + 1 : liquidity_end]
        if block.kind == "paragraph"
    )
    if not paragraphs:
        return _malformed("liquidity_and_capital_resources")
    end_heading = blocks[liquidity_end].text
    section = build_parsed_document_section(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        parser_profile=profile.profile_id,
        parser_version=SEC_10Q_NARRATIVE_PARSER_VERSION,
        section_key="liquidity_and_capital_resources",
        heading=blocks[liquidity_start].text,
        paragraphs=paragraphs,
        start_boundary=ParsedSectionBoundary(
            heading=blocks[liquidity_start].text,
            block_ordinal=liquidity_start,
        ),
        end_boundary=ParsedSectionBoundary(
            heading=end_heading,
            block_ordinal=liquidity_end,
        ),
    )
    return Sec10QSectionOutcome(
        section_key="liquidity_and_capital_resources",
        status=Sec10QSectionStatus.EXTRACTED,
        section=section,
    )


def _unique_heading(
    blocks: tuple[SecHtmlBlock, ...], start: int, end: int, pattern: re.Pattern[str]
) -> int | None:
    matches = _heading_matches(blocks, start, end, pattern)
    if len(matches) > 1:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    return matches[0] if matches else None


def _heading_matches(
    blocks: tuple[SecHtmlBlock, ...], start: int, end: int, pattern: re.Pattern[str]
) -> list[int]:
    return [
        block.ordinal
        for block in blocks[start:end]
        if block.kind == "heading" and pattern.fullmatch(block.text)
    ]


def _missing(section_key: str) -> Sec10QSectionOutcome:
    return Sec10QSectionOutcome(
        section_key=section_key,
        status=Sec10QSectionStatus.MISSING,
        diagnostic_code=Sec10QSectionDiagnostic.SECTION_MISSING,
    )


def _ambiguous(section_key: str) -> Sec10QSectionOutcome:
    return Sec10QSectionOutcome(
        section_key=section_key,
        status=Sec10QSectionStatus.AMBIGUOUS,
        diagnostic_code=Sec10QSectionDiagnostic.SECTION_AMBIGUOUS,
    )


def _malformed(section_key: str) -> Sec10QSectionOutcome:
    return Sec10QSectionOutcome(
        section_key=section_key,
        status=Sec10QSectionStatus.MALFORMED,
        diagnostic_code=Sec10QSectionDiagnostic.SECTION_MALFORMED,
    )
