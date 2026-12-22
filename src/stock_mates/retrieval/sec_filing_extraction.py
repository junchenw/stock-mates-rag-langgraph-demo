from __future__ import annotations

import hashlib
import json
import re
from enum import StrEnum
from html.parser import HTMLParser
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus
from stock_mates.retrieval.document_index import (
    EXTRACTION_NORMALIZATION_VERSION,
    DocumentIndexCode,
    DocumentIndexError,
    ParsedDocumentSection,
    normalize_extracted_text,
)
from stock_mates.retrieval.documents import (
    MAX_DOCUMENT_UTF8_BYTES,
    DocumentSnapshot,
    verify_document_snapshot,
)
from stock_mates.retrieval.sec_10q_narrative import (
    SEC_10Q_NARRATIVE_PROFILE,
    SEC_10Q_SECTION_KEYS,
    Sec10QSectionStatus,
    parse_sec_10q_narratives,
)
from stock_mates.retrieval.sec_8k_events import (
    SEC_8KA_PARSER_PROFILE,
    SEC_8K_PARSER_PROFILE,
    SEC_8K_PARSER_VERSION,
    Sec8KDeclaration,
    Sec8KItemStatus,
    parse_sec_8k_events,
)
from stock_mates.retrieval.sec_item_1a import (
    SEC_ITEM_1A_PARSER_VERSION,
    SEC_ITEM_1A_PROFILE,
    parse_sec_item_1a,
)
from stock_mates.retrieval.sec_primary_filing import (
    SecPrimaryFilingMetadataV2,
    verify_sec_primary_filing_metadata,
    verify_sec_primary_filing_snapshot_binding,
)


GENERIC_EXTRACTOR_PROFILE = "sec-generic-visible-text.v1"
GENERIC_EXTRACTOR_VERSION = "sec-generic-visible-text-extractor.v1"
_TERMINAL_TAGS = frozenset(
    {"div", "p", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6"}
)
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_IGNORED_TAGS = frozenset({"script", "style", "noscript", "nav", "ix:hidden"})
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)
_NAVIGATION_MARKERS = frozenset(
    {"toc", "table-of-contents", "table_of_contents", "navigation"}
)


class GenericExtractionCode(StrEnum):
    EMPTY_VISIBLE_CONTENT = "empty_visible_content"
    OUTPUT_LIMIT_EXCEEDED = "output_limit_exceeded"
    MALFORMED_STRUCTURE = "malformed_structure"
    UNKNOWN_VERSION = "unknown_version"
    INTEGRITY_FAILED = "integrity_failed"
    IDENTITY_MISMATCH = "identity_mismatch"
    DECLARATION_REQUIRED = "declaration_required"
    DUPLICATE_ARTIFACT = "duplicate_artifact"
    ORPHAN_ARTIFACT = "orphan_artifact"
    SCHEMA_INCOMPATIBLE = "schema_incompatible"
    STORAGE_FAILURE = "storage_failure"


_ERROR_MESSAGES = {
    GenericExtractionCode.EMPTY_VISIBLE_CONTENT: "No visible document content was found.",
    GenericExtractionCode.OUTPUT_LIMIT_EXCEEDED: "Normalized extraction output exceeds its limit.",
    GenericExtractionCode.MALFORMED_STRUCTURE: "Visible document structure is malformed.",
    GenericExtractionCode.UNKNOWN_VERSION: "Generic extraction version is unsupported.",
    GenericExtractionCode.INTEGRITY_FAILED: "Generic extraction integrity verification failed.",
    GenericExtractionCode.IDENTITY_MISMATCH: "Extraction identities do not match.",
    GenericExtractionCode.DECLARATION_REQUIRED: "An exact 8-K declaration is required.",
    GenericExtractionCode.DUPLICATE_ARTIFACT: "Extraction artifact already exists.",
    GenericExtractionCode.ORPHAN_ARTIFACT: "Extraction artifact dependency is missing.",
    GenericExtractionCode.SCHEMA_INCOMPATIBLE: "Extraction storage schema is incompatible.",
    GenericExtractionCode.STORAGE_FAILURE: "Extraction storage failed.",
}


class GenericExtractionError(Exception):
    def __init__(self, code: GenericExtractionCode) -> None:
        self.code = code
        super().__init__(_ERROR_MESSAGES[code])


class TypedAvailability(StrEnum):
    EXTRACTED = "extracted"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    MALFORMED = "malformed"
    UNSUPPORTED = "unsupported"


class GenericVisibleBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ordinal: int
    kind: Literal["heading", "text"]
    tag: str
    text: str


class GenericDocumentSectionV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["generic-document-section.v1"] = (
        "generic-document-section.v1"
    )
    section_id: str
    snapshot_id: str
    snapshot_digest: str
    extractor_profile: Literal["sec-generic-visible-text.v1"] = (
        GENERIC_EXTRACTOR_PROFILE
    )
    extractor_version: Literal["sec-generic-visible-text-extractor.v1"] = (
        GENERIC_EXTRACTOR_VERSION
    )
    normalization_version: Literal["extraction-text-normalization.v1"] = (
        EXTRACTION_NORMALIZATION_VERSION
    )
    evidence_kind: Literal["generic_unstructured"] = "generic_unstructured"
    section_ordinal: int
    heading: str | None
    first_block_ordinal: int
    last_block_ordinal: int
    content: tuple[str, ...]
    content_digest: str
    section_digest: str


class TypedSectionOutcomeV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["typed-section-outcome.v1"] = "typed-section-outcome.v1"
    parser_profile: str
    parser_version: str
    section_key: str
    availability: TypedAvailability
    source_status: str
    section_digest: str | None = None


class SecFilingExtractionManifestV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["sec-filing-extraction-manifest.v1"] = (
        "sec-filing-extraction-manifest.v1"
    )
    manifest_id: str
    snapshot_id: str
    snapshot_digest: str
    metadata_id: str
    metadata_digest: str
    form: Literal["10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A", "DEF 14A"]
    typed_outcomes: tuple[TypedSectionOutcomeV1, ...]
    typed_declaration: Sec8KDeclaration | None = None
    typed_declaration_digest: str | None = None
    generic_extractor_profile: Literal["sec-generic-visible-text.v1"] = (
        GENERIC_EXTRACTOR_PROFILE
    )
    generic_extractor_version: Literal["sec-generic-visible-text-extractor.v1"] = (
        GENERIC_EXTRACTOR_VERSION
    )
    generic_section_ids: tuple[str, ...]
    generic_section_digests: tuple[str, ...]
    safe_diagnostics: tuple[str, ...] = ()
    manifest_digest: str


class _VisibleStructureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []
        self.hidden_depth = 0
        self.captures: list[dict[str, object]] = []
        self.blocks: list[GenericVisibleBlock] = []
        self.safe_diagnostics: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            if tag == "br" and self.captures and self.hidden_depth == 0:
                self.captures[-1]["text"].append(" ")
            return
        hidden = self._is_hidden(tag, attrs)
        self.stack.append((tag, hidden))
        if hidden:
            self.hidden_depth += 1
        if self.hidden_depth == 0 and (
            tag in _TERMINAL_TAGS or (tag == "span" and not self.captures)
        ):
            if self.captures:
                self.captures[-1]["has_child"] = True
            self.captures.append(
                {
                    "tag": tag,
                    "depth": len(self.stack),
                    "text": [],
                    "has_child": False,
                }
            )

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        tag = tag.lower()
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            return
        if not self.stack:
            raise GenericExtractionError(GenericExtractionCode.MALFORMED_STRUCTURE)
        matching = next(
            (
                index
                for index in range(len(self.stack) - 1, -1, -1)
                if self.stack[index][0] == tag
            ),
            None,
        )
        if matching is None:
            raise GenericExtractionError(GenericExtractionCode.MALFORMED_STRUCTURE)
        intervening = self.stack[matching + 1 :]
        if intervening and (
            self.stack[matching][1] or any(hidden for _, hidden in intervening)
        ):
            raise GenericExtractionError(GenericExtractionCode.MALFORMED_STRUCTURE)
        if intervening and "recovered_non_hidden_container_mismatch" not in self.safe_diagnostics:
            self.safe_diagnostics.append(
                "recovered_non_hidden_container_mismatch"
            )
        while len(self.stack) - 1 > matching:
            self._close(self.stack[-1][0], recovered=True)
        self._close(tag, recovered=False)

    def _close(self, tag: str, *, recovered: bool) -> None:
        if (
            self.captures
            and self.captures[-1]["depth"] == len(self.stack)
            and tag == self.captures[-1]["tag"]
        ):
            capture = self.captures.pop()
            value = normalize_extracted_text("".join(capture["text"])).text
            if value and not capture["has_child"]:
                self.blocks.append(
                    GenericVisibleBlock(
                        ordinal=len(self.blocks),
                        kind="heading" if tag in _HEADING_TAGS else "text",
                        tag=tag,
                        text=value,
                    )
                )
        elif recovered and self.captures and self.captures[-1]["depth"] >= len(
            self.stack
        ):
            raise GenericExtractionError(GenericExtractionCode.MALFORMED_STRUCTURE)
        _, hidden = self.stack.pop()
        if hidden:
            self.hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.hidden_depth == 0 and self.captures:
            self.captures[-1]["text"].append(data)

    @staticmethod
    def _is_hidden(
        tag: str, attrs: list[tuple[str, str | None]]
    ) -> bool:
        if tag in _IGNORED_TAGS:
            return True
        values = {name.lower(): value for name, value in attrs}
        if (values.get("role") or "").strip().lower() == "navigation":
            return True
        if "hidden" in values or (
            values.get("aria-hidden") or ""
        ).strip().lower() == "true":
            return True
        style = re.sub(r"\s+", "", (values.get("style") or "").lower())
        if "display:none" in style or "visibility:hidden" in style:
            return True
        markers = " ".join((values.get("id") or "", values.get("class") or "")).lower()
        tokens = {
            token for token in re.split(r"[^a-z0-9_-]+", markers) if token
        }
        return bool(tokens & _NAVIGATION_MARKERS)


def scan_generic_visible_structure(
    snapshot: DocumentSnapshot,
) -> tuple[tuple[GenericVisibleBlock, ...], tuple[str, ...]]:
    _verify_extraction_allowed(snapshot)
    if snapshot.media_type == "text/plain":
        paragraphs = tuple(
            normalize_extracted_text(value).text
            for value in re.split(r"\n\s*\n", snapshot.content)
        )
        return (
            tuple(
                GenericVisibleBlock(
                    ordinal=index, kind="text", tag="text", text=value
                )
                for index, value in enumerate(paragraphs)
                if value
            ),
            (),
        )
    if snapshot.media_type != "text/html":
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE)
    parser = _VisibleStructureParser()
    try:
        parser.feed(snapshot.content)
        parser.close()
    except (DocumentIndexError, GenericExtractionError):
        raise
    except Exception:
        raise GenericExtractionError(
            GenericExtractionCode.MALFORMED_STRUCTURE
        ) from None
    if parser.stack or parser.captures or parser.hidden_depth:
        raise GenericExtractionError(GenericExtractionCode.MALFORMED_STRUCTURE)
    return tuple(parser.blocks), tuple(parser.safe_diagnostics)


def scan_generic_visible_blocks(
    snapshot: DocumentSnapshot,
) -> tuple[GenericVisibleBlock, ...]:
    return scan_generic_visible_structure(snapshot)[0]


def _build_generic_document_sections_from_blocks(
    snapshot: DocumentSnapshot, blocks: tuple[GenericVisibleBlock, ...]
) -> tuple[GenericDocumentSectionV1, ...]:
    if not blocks:
        raise GenericExtractionError(GenericExtractionCode.EMPTY_VISIBLE_CONTENT)
    starts = [0]
    starts.extend(
        block.ordinal
        for block in blocks
        if block.kind == "heading" and block.ordinal != 0
    )
    starts = sorted(set(starts))
    sections = tuple(
        _build_section(
            snapshot,
            blocks,
            section_ordinal=ordinal,
            first=first,
            last=(starts[ordinal + 1] - 1 if ordinal + 1 < len(starts) else len(blocks) - 1),
        )
        for ordinal, first in enumerate(starts)
    )
    verify_generic_document_sections(snapshot, sections)
    return sections


def _build_section(
    snapshot: DocumentSnapshot,
    blocks: tuple[GenericVisibleBlock, ...],
    *,
    section_ordinal: int,
    first: int,
    last: int,
) -> GenericDocumentSectionV1:
    owned = blocks[first : last + 1]
    heading = owned[0].text if owned[0].kind == "heading" else None
    content = tuple(block.text for block in owned)
    content_digest = _digest(
        "generic-document-section-content.v1", {"content": content}
    )
    identity = {
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_digest": snapshot.snapshot_digest,
        "extractor_profile": GENERIC_EXTRACTOR_PROFILE,
        "extractor_version": GENERIC_EXTRACTOR_VERSION,
        "normalization_version": EXTRACTION_NORMALIZATION_VERSION,
        "evidence_kind": "generic_unstructured",
        "section_ordinal": section_ordinal,
        "heading": heading,
        "first_block_ordinal": first,
        "last_block_ordinal": last,
        "content_digest": content_digest,
    }
    section_id = _digest("generic-document-section-id.v1", identity)
    return GenericDocumentSectionV1(
        section_id=section_id,
        content=content,
        section_digest=_digest(
            "generic-document-section.v1",
            {**identity, "section_id": section_id, "content": content},
        ),
        **identity,
    )


def verify_generic_document_sections(
    snapshot: DocumentSnapshot,
    sections: tuple[GenericDocumentSectionV1, ...],
) -> None:
    blocks = scan_generic_visible_blocks(snapshot)
    if not blocks or not sections:
        raise GenericExtractionError(GenericExtractionCode.EMPTY_VISIBLE_CONTENT)
    if tuple(section.section_ordinal for section in sections) != tuple(
        range(len(sections))
    ):
        raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
    expected_first = 0
    output: list[str] = []
    for section in sections:
        if (
            section.schema_version != "generic-document-section.v1"
            or section.extractor_profile != GENERIC_EXTRACTOR_PROFILE
            or section.extractor_version != GENERIC_EXTRACTOR_VERSION
            or section.normalization_version != EXTRACTION_NORMALIZATION_VERSION
        ):
            raise GenericExtractionError(GenericExtractionCode.UNKNOWN_VERSION)
        if (
            section.snapshot_id != snapshot.snapshot_id
            or section.snapshot_digest != snapshot.snapshot_digest
            or section.first_block_ordinal != expected_first
            or section.last_block_ordinal < section.first_block_ordinal
            or section.last_block_ordinal >= len(blocks)
        ):
            raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
        owned = blocks[
            section.first_block_ordinal : section.last_block_ordinal + 1
        ]
        expected_heading = owned[0].text if owned[0].kind == "heading" else None
        expected_content = tuple(block.text for block in owned)
        rebuilt = _build_section(
            snapshot,
            blocks,
            section_ordinal=section.section_ordinal,
            first=section.first_block_ordinal,
            last=section.last_block_ordinal,
        )
        if (
            section != rebuilt
            or section.heading != expected_heading
            or section.content != expected_content
        ):
            raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
        output.extend(section.content)
        expected_first = section.last_block_ordinal + 1
    if expected_first != len(blocks):
        raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
    if len("\n".join(output).encode("utf-8")) > MAX_DOCUMENT_UTF8_BYTES:
        raise GenericExtractionError(GenericExtractionCode.OUTPUT_LIMIT_EXCEEDED)


def extract_sec_filing(
    snapshot: DocumentSnapshot,
    metadata: SecPrimaryFilingMetadataV2,
    *,
    declaration: Sec8KDeclaration | None = None,
) -> tuple[SecFilingExtractionManifestV1, tuple[GenericDocumentSectionV1, ...]]:
    _verify_extraction_inputs(snapshot, metadata)
    typed_outcomes = _extract_typed_outcomes(
        snapshot, metadata, declaration=declaration
    )
    blocks, safe_diagnostics = scan_generic_visible_structure(snapshot)
    generic_sections = _build_generic_document_sections_from_blocks(
        snapshot, blocks
    )
    manifest = build_sec_filing_extraction_manifest(
        snapshot=snapshot,
        metadata=metadata,
        typed_outcomes=typed_outcomes,
        generic_sections=generic_sections,
        declaration=declaration,
        safe_diagnostics=safe_diagnostics,
    )
    verify_sec_filing_extraction_manifest(
        snapshot, metadata, manifest, generic_sections
    )
    return manifest, generic_sections


def build_sec_filing_extraction_manifest(
    *,
    snapshot: DocumentSnapshot,
    metadata: SecPrimaryFilingMetadataV2,
    typed_outcomes: tuple[TypedSectionOutcomeV1, ...],
    generic_sections: tuple[GenericDocumentSectionV1, ...],
    declaration: Sec8KDeclaration | None = None,
    safe_diagnostics: tuple[str, ...] = (),
) -> SecFilingExtractionManifestV1:
    _verify_extraction_inputs(snapshot, metadata)
    verify_generic_document_sections(snapshot, generic_sections)
    declaration_digest = declaration.declaration_digest if declaration else None
    values = {
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_digest": snapshot.snapshot_digest,
        "metadata_id": metadata.metadata_id,
        "metadata_digest": metadata.metadata_digest,
        "form": metadata.form,
        "typed_outcomes": [
            outcome.model_dump(mode="json") for outcome in typed_outcomes
        ],
        "typed_declaration": (
            declaration.model_dump(mode="json") if declaration else None
        ),
        "typed_declaration_digest": declaration_digest,
        "generic_extractor_profile": GENERIC_EXTRACTOR_PROFILE,
        "generic_extractor_version": GENERIC_EXTRACTOR_VERSION,
        "generic_section_ids": [
            section.section_id for section in generic_sections
        ],
        "generic_section_digests": [
            section.section_digest for section in generic_sections
        ],
        "safe_diagnostics": list(safe_diagnostics),
    }
    manifest_id = _digest("sec-filing-extraction-manifest-id.v1", values)
    return SecFilingExtractionManifestV1(
        manifest_id=manifest_id,
        manifest_digest=_digest(
            "sec-filing-extraction-manifest.v1",
            {**values, "manifest_id": manifest_id},
        ),
        **values,
    )


def verify_sec_filing_extraction_manifest(
    snapshot: DocumentSnapshot,
    metadata: SecPrimaryFilingMetadataV2,
    manifest: SecFilingExtractionManifestV1,
    generic_sections: tuple[GenericDocumentSectionV1, ...],
) -> None:
    _verify_extraction_inputs(snapshot, metadata)
    verify_generic_document_sections(snapshot, generic_sections)
    _, safe_diagnostics = scan_generic_visible_structure(snapshot)
    if manifest.schema_version != "sec-filing-extraction-manifest.v1":
        raise GenericExtractionError(GenericExtractionCode.UNKNOWN_VERSION)
    if (
        manifest.snapshot_id != snapshot.snapshot_id
        or manifest.snapshot_digest != snapshot.snapshot_digest
        or manifest.metadata_id != metadata.metadata_id
        or manifest.metadata_digest != metadata.metadata_digest
        or manifest.form != metadata.form
        or manifest.generic_extractor_profile != GENERIC_EXTRACTOR_PROFILE
        or manifest.generic_extractor_version != GENERIC_EXTRACTOR_VERSION
        or manifest.generic_section_ids
        != tuple(section.section_id for section in generic_sections)
        or manifest.generic_section_digests
        != tuple(section.section_digest for section in generic_sections)
        or manifest.safe_diagnostics != safe_diagnostics
    ):
        raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
    expected_typed = _extract_typed_outcomes(
        snapshot, metadata, declaration=manifest.typed_declaration
    )
    if manifest.typed_outcomes != expected_typed:
        raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
    expected = build_sec_filing_extraction_manifest(
        snapshot=snapshot,
        metadata=metadata,
        typed_outcomes=expected_typed,
        generic_sections=generic_sections,
        declaration=manifest.typed_declaration,
        safe_diagnostics=safe_diagnostics,
    )
    if manifest != expected:
        raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)


def _extract_typed_outcomes(
    snapshot: DocumentSnapshot,
    metadata: SecPrimaryFilingMetadataV2,
    *,
    declaration: Sec8KDeclaration | None,
) -> tuple[TypedSectionOutcomeV1, ...]:
    if metadata.form == "10-K":
        if declaration is not None:
            raise GenericExtractionError(GenericExtractionCode.IDENTITY_MISMATCH)
        try:
            section = parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE)
        except DocumentIndexError as error:
            return (
                _document_failure_outcome(
                    parser_profile=SEC_ITEM_1A_PROFILE.profile_id,
                    parser_version=SEC_ITEM_1A_PARSER_VERSION,
                    section_key="item_1a",
                    error=error,
                ),
            )
        return (
            TypedSectionOutcomeV1(
                parser_profile=SEC_ITEM_1A_PROFILE.profile_id,
                parser_version=SEC_ITEM_1A_PARSER_VERSION,
                section_key="item_1a",
                availability=TypedAvailability.EXTRACTED,
                source_status="extracted",
                section_digest=section.content_digest,
            ),
        )
    if metadata.form == "10-Q":
        if declaration is not None:
            raise GenericExtractionError(GenericExtractionCode.IDENTITY_MISMATCH)
        try:
            result = parse_sec_10q_narratives(
                snapshot, SEC_10Q_NARRATIVE_PROFILE
            )
        except DocumentIndexError as error:
            return tuple(
                _document_failure_outcome(
                    parser_profile=SEC_10Q_NARRATIVE_PROFILE.profile_id,
                    parser_version="sec-10-q-narrative-parser.v1",
                    section_key=section_key,
                    error=error,
                )
                for section_key in SEC_10Q_SECTION_KEYS
            )
        return tuple(
            TypedSectionOutcomeV1(
                parser_profile=result.parser_profile,
                parser_version=result.parser_version,
                section_key=outcome.section_key,
                availability=project_10q_status(outcome.status),
                source_status=outcome.status.value,
                section_digest=(
                    outcome.section.content_digest if outcome.section else None
                ),
            )
            for outcome in result.outcomes
        )
    if metadata.form in {"8-K", "8-K/A"}:
        if declaration is None:
            raise GenericExtractionError(
                GenericExtractionCode.DECLARATION_REQUIRED
            )
        _verify_8k_declaration(metadata, declaration)
        try:
            result = parse_sec_8k_events(snapshot, declaration=declaration)
        except DocumentIndexError as error:
            return tuple(
                _document_failure_outcome(
                    parser_profile=(
                        SEC_8KA_PARSER_PROFILE
                        if metadata.form == "8-K/A"
                        else SEC_8K_PARSER_PROFILE
                    ),
                    parser_version=SEC_8K_PARSER_VERSION,
                    section_key=f"item_{item.replace('.', '_')}",
                    error=error,
                )
                for item in declaration.item_numbers
            )
        return tuple(
            TypedSectionOutcomeV1(
                parser_profile=result.parser_profile,
                parser_version=result.parser_version,
                section_key=f"item_{outcome.item_number.replace('.', '_')}",
                availability=project_8k_status(outcome.status),
                source_status=outcome.status.value,
                section_digest=(
                    outcome.section.content_digest if outcome.section else None
                ),
            )
            for outcome in result.outcomes
        )
    if metadata.form in {"10-K/A", "10-Q/A", "DEF 14A"}:
        if declaration is not None:
            raise GenericExtractionError(GenericExtractionCode.IDENTITY_MISMATCH)
        # No typed amendment/proxy profile; preserve generic sections only.
        return ()
    raise GenericExtractionError(GenericExtractionCode.IDENTITY_MISMATCH)


def load_verified_document_sections(
    snapshot: DocumentSnapshot,
    metadata: SecPrimaryFilingMetadataV2,
    manifest: SecFilingExtractionManifestV1,
) -> tuple[ParsedDocumentSection, ...]:
    """Re-execute the pinned typed parser and return only extracted sections."""
    _verify_extraction_inputs(snapshot, metadata)
    expected_outcomes = _extract_typed_outcomes(
        snapshot, metadata, declaration=manifest.typed_declaration
    )
    if manifest.typed_outcomes != expected_outcomes:
        raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
    if not any(
        outcome.availability is TypedAvailability.EXTRACTED
        for outcome in expected_outcomes
    ):
        return ()

    sections: list[ParsedDocumentSection] = []
    if metadata.form == "10-K":
        if expected_outcomes[0].availability is TypedAvailability.EXTRACTED:
            sections.append(parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE))
    elif metadata.form == "10-Q":
        result = parse_sec_10q_narratives(snapshot, SEC_10Q_NARRATIVE_PROFILE)
        sections.extend(
            outcome.section
            for outcome in result.outcomes
            if outcome.status is Sec10QSectionStatus.EXTRACTED
            and outcome.section is not None
        )
    elif metadata.form in {"8-K", "8-K/A"}:
        if manifest.typed_declaration is None:
            raise GenericExtractionError(GenericExtractionCode.DECLARATION_REQUIRED)
        result = parse_sec_8k_events(
            snapshot, declaration=manifest.typed_declaration
        )
        sections.extend(
            outcome.section
            for outcome in result.outcomes
            if outcome.status is Sec8KItemStatus.EXTRACTED
            and outcome.section is not None
        )
    else:
        # DEF 14A and any form without a typed profile must not reach here:
        # empty typed outcomes return above; unexpected EXTRACTED outcomes fail closed.
        raise GenericExtractionError(GenericExtractionCode.IDENTITY_MISMATCH)

    extracted_digests = tuple(
        outcome.section_digest
        for outcome in expected_outcomes
        if outcome.availability is TypedAvailability.EXTRACTED
    )
    if tuple(section.content_digest for section in sections) != extracted_digests:
        raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
    return tuple(sections)


def _document_failure_outcome(
    *,
    parser_profile: str,
    parser_version: str,
    section_key: str,
    error: DocumentIndexError,
) -> TypedSectionOutcomeV1:
    return TypedSectionOutcomeV1(
        parser_profile=parser_profile,
        parser_version=parser_version,
        section_key=section_key,
        availability=project_document_error(error),
        source_status=error.code.value,
    )


def _verify_8k_declaration(
    metadata: SecPrimaryFilingMetadataV2, declaration: Sec8KDeclaration
) -> None:
    values = {
        "schema_version": declaration.schema_version,
        "source": declaration.source,
        "accession": declaration.accession,
        "form": declaration.form,
        "item_numbers": declaration.item_numbers,
    }
    if (
        declaration.schema_version != "sec-8-k-declaration.v1"
        or declaration.source != "sec-submissions"
        or declaration.accession != metadata.accession
        or declaration.form != metadata.form
        or declaration.declaration_digest
        != _legacy_digest("sec-8-k-declaration.v1", values)
    ):
        raise GenericExtractionError(GenericExtractionCode.IDENTITY_MISMATCH)


def _verify_extraction_inputs(
    snapshot: DocumentSnapshot, metadata: SecPrimaryFilingMetadataV2
) -> None:
    _verify_extraction_allowed(snapshot)
    verify_sec_primary_filing_metadata(metadata)
    verify_sec_primary_filing_snapshot_binding(metadata, snapshot)


def project_document_error(error: DocumentIndexError) -> TypedAvailability:
    mapping = {
        DocumentIndexCode.SECTION_NOT_FOUND: TypedAvailability.MISSING,
        DocumentIndexCode.SECTION_AMBIGUOUS: TypedAvailability.AMBIGUOUS,
        DocumentIndexCode.MALFORMED_INPUT: TypedAvailability.MALFORMED,
        DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE: TypedAvailability.UNSUPPORTED,
        DocumentIndexCode.UNSUPPORTED_PROFILE: TypedAvailability.UNSUPPORTED,
        DocumentIndexCode.UNSUPPORTED_FORM: TypedAvailability.UNSUPPORTED,
    }
    if error.code not in mapping:
        raise error
    return mapping[error.code]


def project_10q_status(status: Sec10QSectionStatus) -> TypedAvailability:
    return {
        Sec10QSectionStatus.EXTRACTED: TypedAvailability.EXTRACTED,
        Sec10QSectionStatus.MISSING: TypedAvailability.MISSING,
        Sec10QSectionStatus.AMBIGUOUS: TypedAvailability.AMBIGUOUS,
        Sec10QSectionStatus.MALFORMED: TypedAvailability.MALFORMED,
    }[status]


def project_8k_status(status: Sec8KItemStatus) -> TypedAvailability:
    return {
        Sec8KItemStatus.EXTRACTED: TypedAvailability.EXTRACTED,
        Sec8KItemStatus.MISSING_HEADING: TypedAvailability.MISSING,
        Sec8KItemStatus.AMBIGUOUS_HEADING: TypedAvailability.AMBIGUOUS,
        Sec8KItemStatus.MALFORMED_SECTION: TypedAvailability.MALFORMED,
    }[status]


def _verify_extraction_allowed(snapshot: DocumentSnapshot) -> None:
    verify_document_snapshot(snapshot)
    if (
        snapshot.source_policy.policy_review_status is not PolicyReviewStatus.REVIEWED
        or snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED
    ):
        raise DocumentIndexError(DocumentIndexCode.POLICY_BLOCKED)


def _digest(domain: str, values: object) -> str:
    encoded = json.dumps(
        {"domain": domain, "values": values},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _legacy_digest(domain: str, values: object) -> str:
    payload = json.dumps(
        values, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(f"{domain}\0{payload}".encode()).hexdigest()
