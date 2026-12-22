"""Deterministic SEC Item 1A extraction for the supported HTML subset.

The v1 profile accepts standard 10-K HTML represented with balanced container
and inline elements, h1-h6 section headings, p paragraphs, and common HTML void
elements. It ignores script, style, noscript, nav, role=navigation, hidden,
aria-hidden=true, display:none, visibility:hidden, and named table-of-contents
or navigation containers. Inputs outside that subset fail closed; this parser
does not promise browser-grade malformed-HTML recovery.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_index import (
    DocumentIndexCode,
    DocumentIndexError,
    ParsedDocumentSection,
    ParsedSectionBoundary,
    build_parsed_document_section,
)
from stock_mates.retrieval.documents import DocumentSnapshot, verify_document_snapshot
from stock_mates.retrieval.sec_html import parse_sec_html_blocks


SEC_ITEM_1A_PROFILE_ID = "sec-item-1a.v1"
SEC_ITEM_1A_PARSER_VERSION = "sec-item-1a-parser.v1"


class SecItem1AProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["sec-item-1a-profile.v1"] = "sec-item-1a-profile.v1"
    profile_id: str
    form: str


SEC_ITEM_1A_PROFILE = SecItem1AProfile(profile_id=SEC_ITEM_1A_PROFILE_ID, form="10-K")

_ITEM_1A_RE = re.compile(r"^item\s+1a(?:\s*[.:\-])?\s+risk\s+factors$", re.IGNORECASE)
_ITEM_1B_RE = re.compile(r"^item\s+1b(?:\s*[.:\-])?.*$", re.IGNORECASE)
_ITEM_2_RE = re.compile(r"^item\s+2(?:\s*[.:\-])?.*$", re.IGNORECASE)


def parse_sec_item_1a(
    snapshot: DocumentSnapshot,
    profile: SecItem1AProfile,
) -> ParsedDocumentSection:
    verify_document_snapshot(snapshot)
    if snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED:
        raise DocumentIndexError(DocumentIndexCode.POLICY_BLOCKED)
    if snapshot.media_type != "text/html":
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE)
    if profile.profile_id != SEC_ITEM_1A_PROFILE_ID or profile.schema_version != "sec-item-1a-profile.v1":
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_PROFILE)
    if profile.form != "10-K":
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_FORM)

    blocks = parse_sec_html_blocks(snapshot.content)

    starts = [
        ordinal
        for ordinal, block in enumerate(blocks)
        if block.kind == "heading" and _ITEM_1A_RE.fullmatch(block.text)
    ]
    if not starts:
        raise DocumentIndexError(DocumentIndexCode.SECTION_NOT_FOUND)
    if len(starts) != 1:
        raise DocumentIndexError(DocumentIndexCode.SECTION_AMBIGUOUS)
    start = starts[0]
    end = next(
        (
            ordinal
            for ordinal, block in enumerate(blocks[start + 1 :], start=start + 1)
            if block.kind == "heading"
            and (_ITEM_1B_RE.fullmatch(block.text) or _ITEM_2_RE.fullmatch(block.text))
        ),
        None,
    )
    if end is None:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    paragraphs = tuple(
        block.text for block in blocks[start + 1 : end] if block.kind == "paragraph"
    )
    if not paragraphs:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    start_heading = blocks[start].text
    end_heading = blocks[end].text
    return build_parsed_document_section(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        parser_profile=profile.profile_id,
        parser_version=SEC_ITEM_1A_PARSER_VERSION,
        section_key="item_1a",
        heading=start_heading,
        paragraphs=paragraphs,
        start_boundary=ParsedSectionBoundary(heading=start_heading, block_ordinal=start),
        end_boundary=ParsedSectionBoundary(heading=end_heading, block_ordinal=end),
    )
