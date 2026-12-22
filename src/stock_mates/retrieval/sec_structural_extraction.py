from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field, replace
from enum import StrEnum
from html.parser import HTMLParser
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_index import normalize_extracted_text
from stock_mates.retrieval.documents import DocumentSnapshot, verify_document_snapshot


STRUCTURAL_EXTRACTOR_PROFILE = "sec-structural-visible.v1"
STRUCTURAL_EXTRACTOR_VERSION = "sec-structural-visible-extractor.v1"
ANNUAL_LAYOUT_EXTRACTOR_VERSION = "sec-structural-visible-extractor.v2"
LINKED_ANNUAL_EXTRACTOR_VERSION = "sec-structural-visible-extractor.v3"
# v4 (#1552): v1 everywhere except a 10-Q's Part I Item 2 (MD&A), where a short bold label is a heading (navigation
# back-links and running page headers excepted) and heading levels follow visual style. Callers select it for 10-Qs.
# v5 (#1562) replaces v4: an italic or underlined label counts like a bold one, a larger bold or capitalised heading
# closes smaller open headings, and a trailing unit or period caption stays out of the heading path.
# 10q-mda.v6 (#1562 round 2) replaces v5, named for its form: the style key reads one effective indent when the CSS
# states it in pt, so the same visible indent written in different CSS is one style.
MDA_HEADINGS_EXTRACTOR_VERSION = "sec-structural-visible-extractor.10q-mda.v6"
VISIBLE_EXCLUSION_VERSION = "sec-visible-exclusion.v1"
SOURCE_LOCATION_VERSION = "sec-dom-source-location.v1"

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
_SEMANTIC_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_NAVIGATION_MARKERS = frozenset(
    {"toc", "table-of-contents", "table_of_contents", "navigation"}
)
_PART_RE = re.compile(r"(?i)^part\s+[ivxlcdm]+(?:[.:\-–—]?\s+.+)?$")
_ITEM_RE = re.compile(
    r"(?i)^item\s+(?:\d{1,2}[a-z]?|\d{1,2}\.\d{1,2})(?:[.:\-–—]?\s+.+)?$"
)
_SENTENCE_TERMINATOR_RE = re.compile(r"[.!?](?=\s|$)")
_MDA_ITEM_RE = re.compile(r"(?i)^\W*item\s*2\b")
_PT_LENGTH_RE = re.compile(r"^(-?(?:[0-9]+\.?[0-9]*|\.[0-9]+))\s*pt$")
_PART_TWO_RE = re.compile(r"(?i)^part\s+ii\b")
# A column or period caption, not a section label ("Three Months Ended ...", "(in millions)", "$", a number).
_CAPTION_RE = re.compile(
    r"(?i)^\(?\s*(?:in |dollars|three|six|nine|twelve|months|years?|ended|as of|unaudited|\$|\d)"
)
# v4 (#1556): lines inside the MD&A region that are never headings, so never ancestors. A numbered table, figure,
# chart, exhibit or graph caption; a bullet; or a period, unit or status line: every word is period or unit vocabulary
# and the line holds a digit, "$" or one of the trigger words, so "In Summary" or "2026 Outlook" stay headings.
_MDA_NUMBERED_CAPTION_RE = re.compile(
    r"(?i)^(?:table|figure|chart|exhibit|graph)\s+(?:\d+[a-z]?|[ivxlc]+)(?=$|[\s.:\-\u2013\u2014)])"
)
_MDA_BULLET_RE = re.compile(r"^[\u2022\u25aa\u25cf\u25e6\u25a0\u25a1\u2023\u2043\u2219\u00b7]")
_PERIOD_LINE_WORDS = frozenset(
    "three six nine twelve thirteen twenty-six fifty-two month months week weeks ended ending as of and for the "
    "unaudited in millions thousands billions dollars except per share amounts percentages january february march "
    "april may june july august september october november december".split()
)
_PERIOD_LINE_TRIGGERS = frozenset({"ended", "ending", "unaudited", "millions", "thousands", "billions", "dollars", "months", "weeks"})
# v5 (#1562): a source line or a note is never a heading ("Source: ...", "Note - ...").
_MDA_NOTE_RE = re.compile(r"(?i)^(?:sources?|notes?)\s*[:\-\u2013\u2014]")
# v5 (#1562): a trailing parenthesised group, left out of the heading path when it is a unit or period caption.
_TRAILING_GROUP_RE = re.compile(r"\s*\(([^()]*)\)\s*$")
_FONT_SIZE_RE = re.compile(r"^([0-9]*\.?[0-9]+)\s*([a-z%]*)$")
_PAGE_NUMBER_RE = re.compile(r"(?i)^(?:page\s+)?[-–]?\s*(?:\d{1,3}|[ivxlc]{1,6})\s*[-–]?$")
_CSS_WEIGHT_RE = re.compile(r"^[0-9]+$")
_ANNUAL_BOUNDARY_RE = re.compile(
    r"(?<![A-Za-z])(?:items?(?=[\W_\d]|$)"
    r"|parts?[\W_]*(?:(?:no|number)\b[\W_]*)?[ivxlcdm]+\b)",
    re.I,
)
_ANNUAL_CONTENTS_RE = re.compile(r"\bcontents\b", re.I)
_ANNUAL_BLOCK_TAGS = _SEMANTIC_HEADINGS | frozenset({
    "address", "article", "aside", "blockquote", "body", "br", "caption", "center",
    "dd", "details", "dialog", "div", "dl", "document", "dt", "fieldset",
    "figcaption", "figure", "footer", "form", "header", "hgroup", "hr", "html",
    "legend", "li", "main", "menu", "nav", "ol", "p", "pre", "section",
    "summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
})
_ANNUAL_NAVIGATION_RE = re.compile(
    r"\b(?:pages?|folios?|contents|continued)\b|\bpp?\."
    r"|^\W*(?:please\s+)?(?:see|refer|next|previous|click|navigate|follow|jump|go|turn|return)\b",
    re.I,
)
_ANNUAL_NAVIGATION_WORDS = frozenset(
    "a an the and or of on in to for at by from with this that these those "
    "above below here there following preceding next previous continued "
    "additional further more appropriate accompanying information details detail "
    "section sections chapter chapters appendix appendices overview description "
    "navigation navigate click follow jump go turn return see refer link linked links "
    "page pages folio folios contents please".split()
)


class StructuralExtractionCode(StrEnum):
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    POLICY_BLOCKED = "policy_blocked"
    MALFORMED_STRUCTURE = "malformed_structure"
    MALFORMED_TABLE = "malformed_table"
    EMPTY_VISIBLE_CONTENT = "empty_visible_content"
    INTEGRITY_FAILED = "integrity_failed"


class StructuralExtractionError(RuntimeError):
    def __init__(self, code: StructuralExtractionCode) -> None:
        self.code = code
        super().__init__(code.value)


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StructuralSourceLocationV1(_FrozenModel):
    schema_version: Literal["sec-dom-source-location.v1"] = SOURCE_LOCATION_VERSION
    element_path: tuple[int, ...]
    tag: str
    text_node_ordinal: int | None = None


class SecStructuralExclusionDiagnosticV1(_FrozenModel):
    schema_version: Literal["sec-structural-exclusion-diagnostic.v1"] = (
        "sec-structural-exclusion-diagnostic.v1"
    )
    code: Literal[
        "excluded_tag",
        "excluded_navigation_tag",
        "excluded_navigation_marker",
        "excluded_hidden_attribute",
        "excluded_inline_display_none",
        "excluded_inline_visibility_hidden",
        "excluded_aria_hidden",
    ]
    source_location: StructuralSourceLocationV1
    excluded_leaf_count: int
    excluded_text_digest: str


class SecStructuralClassificationDiagnosticV1(_FrozenModel):
    schema_version: Literal["sec-structural-classification-diagnostic.v1"] = (
        "sec-structural-classification-diagnostic.v1"
    )
    code: Literal["heading_candidate_too_long"]
    source_location: StructuralSourceLocationV1
    candidate_text_digest: str


class _BlockBase(_FrozenModel):
    block_id: str
    ordinal: int
    source_location: StructuralSourceLocationV1
    parent_block_id: str | None
    section_id: str
    heading_path: tuple[str, ...]
    content: str | None
    content_digest: str | None


class HeadingBlockV1(_BlockBase):
    schema_version: Literal["sec-structural-heading-block.v1"] = (
        "sec-structural-heading-block.v1"
    )
    kind: Literal["heading"] = "heading"
    heading_source: Literal["semantic", "sec_part", "sec_item", "heuristic"]
    heading_level: int = Field(ge=1, le=6)


class NarrativeBlockV1(_BlockBase):
    schema_version: Literal["sec-structural-narrative-block.v1"] = (
        "sec-structural-narrative-block.v1"
    )
    kind: Literal["paragraph", "list_item"]


class TableBlockV1(_BlockBase):
    schema_version: Literal["sec-structural-table-block.v1"] = (
        "sec-structural-table-block.v1"
    )
    kind: Literal["table"] = "table"


class TableRowBlockV1(_BlockBase):
    schema_version: Literal["sec-structural-table-row-block.v1"] = (
        "sec-structural-table-row-block.v1"
    )
    kind: Literal["table_row"] = "table_row"
    table_block_id: str
    row_ordinal: int


class TableCellBlockV1(_BlockBase):
    schema_version: Literal["sec-structural-table-cell-block.v1"] = (
        "sec-structural-table-cell-block.v1"
    )
    kind: Literal["table_header_cell", "table_data_cell"]
    table_block_id: str
    row_block_id: str
    row_ordinal: int
    cell_ordinal: int
    logical_row: int
    logical_column: int
    rowspan: int
    colspan: int
    applicable_header_block_ids: tuple[str, ...] = ()


StructuralBlockV1 = Annotated[
    HeadingBlockV1
    | NarrativeBlockV1
    | TableBlockV1
    | TableRowBlockV1
    | TableCellBlockV1,
    Field(discriminator="kind"),
]


class StructuralSectionV1(_FrozenModel):
    schema_version: Literal["sec-structural-section.v1"] = (
        "sec-structural-section.v1"
    )
    section_id: str
    ordinal: int
    heading_block_id: str | None
    heading_path: tuple[str, ...]
    admissible_leaf_block_ids: tuple[str, ...]


class SecStructuralDocumentV1(_FrozenModel):
    schema_version: Literal["sec-structural-document.v1"] = (
        "sec-structural-document.v1"
    )
    snapshot_id: str
    snapshot_digest: str
    extractor_profile: Literal["sec-structural-visible.v1"] = (
        STRUCTURAL_EXTRACTOR_PROFILE
    )
    extractor_version: Literal[
        "sec-structural-visible-extractor.v1", "sec-structural-visible-extractor.v2",
        "sec-structural-visible-extractor.v3", "sec-structural-visible-extractor.10q-mda.v6"
    ] = (
        STRUCTURAL_EXTRACTOR_VERSION
    )
    exclusion_version: Literal["sec-visible-exclusion.v1"] = (
        VISIBLE_EXCLUSION_VERSION
    )
    source_location_version: Literal["sec-dom-source-location.v1"] = (
        SOURCE_LOCATION_VERSION
    )
    blocks: tuple[StructuralBlockV1, ...]
    sections: tuple[StructuralSectionV1, ...]
    admissible_leaf_block_ids: tuple[str, ...]
    exclusion_diagnostics: tuple[SecStructuralExclusionDiagnosticV1, ...]
    classification_diagnostics: tuple[SecStructuralClassificationDiagnosticV1, ...]
    document_digest: str


@dataclass
class _Text:
    value: str
    parent: "_Node"


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str | None]
    parent: "_Node | None"
    children: list["_Node | _Text"] = field(default_factory=list)
    path: tuple[int, ...] = ()
    excluded: bool = False


class _TreeParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("document", {}, None)
        self.stack = [self.root]
        self.malformed = False

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        parent = self.stack[-1]
        node = _Node(
            tag.casefold(),
            {key.casefold(): value for key, value in attrs},
            parent,
        )
        parent.children.append(node)
        if node.tag not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        if self.stack[-1].tag == tag.casefold():
            self.stack.pop()

    def handle_endtag(self, tag: str) -> None:
        normalized = tag.casefold()
        matching = next(
            (
                index
                for index in range(len(self.stack) - 1, 0, -1)
                if self.stack[index].tag == normalized
            ),
            None,
        )
        if matching is None:
            if normalized not in _VOID_TAGS:
                self.malformed = True
            return
        del self.stack[matching:]

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(_Text(data, self.stack[-1]))

    def close(self) -> None:
        super().close()
        if len(self.stack) != 1:
            self.malformed = True


@dataclass
class _Spec:
    key: str
    kind: str
    node: _Node
    content: str | None
    parent_key: str | None = None
    heading_source: str | None = None
    heading_level: int | None = None
    heading_path: tuple[str, ...] = ()
    section_ordinal: int = 0
    table_key: str | None = None
    row_key: str | None = None
    row_ordinal: int | None = None
    cell_ordinal: int | None = None
    logical_row: int | None = None
    logical_column: int | None = None
    rowspan: int = 1
    colspan: int = 1
    header_keys: tuple[str, ...] = ()
    row_group_path: tuple[int, ...] = ()
    text_node_ordinal: int | None = None


def extract_sec_structural_document(
    snapshot: DocumentSnapshot,
    *,
    recover_annual_item_headings: bool = False,
    annual_recovery_version: str | None = None,
    mda_headings: bool = False,
) -> SecStructuralDocumentV1:
    if annual_recovery_version not in {None, 'v3'} or (annual_recovery_version and recover_annual_item_headings):
        raise ValueError('annual_recovery_version_invalid')
    if mda_headings and (recover_annual_item_headings or annual_recovery_version):
        raise ValueError('mda_headings_with_annual_recovery')
    verify_document_snapshot(snapshot)
    if snapshot.media_type != "text/html":
        raise StructuralExtractionError(
            StructuralExtractionCode.UNSUPPORTED_MEDIA_TYPE
        )
    if snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED:
        raise StructuralExtractionError(StructuralExtractionCode.POLICY_BLOCKED)

    parser = _TreeParser()
    try:
        parser.feed(snapshot.content)
        parser.close()
    except StructuralExtractionError:
        raise
    except Exception:
        raise StructuralExtractionError(
            StructuralExtractionCode.MALFORMED_STRUCTURE
        ) from None
    if parser.malformed:
        raise StructuralExtractionError(StructuralExtractionCode.MALFORMED_STRUCTURE)
    _assign_paths(parser.root)

    diagnostics: list[SecStructuralExclusionDiagnosticV1] = []
    _mark_exclusions(parser.root, diagnostics)
    specs: list[_Spec] = []
    _collect_specs(parser.root, specs)
    if not any(spec.content for spec in specs if _is_leaf_kind(spec.kind)):
        raise StructuralExtractionError(StructuralExtractionCode.EMPTY_VISIBLE_CONTENT)

    classification_diagnostics: list[SecStructuralClassificationDiagnosticV1] = []
    _classify_headings(specs, classification_diagnostics)
    recovered = recover_annual_item_headings and _recover_annual_layout_headings(snapshot, specs)
    linked_recovered = False
    if annual_recovery_version == 'v3':
        start = _linked_annual_body_start(specs)
        if start is not None:
            linked_recovered = _recover_annual_layout_headings(snapshot, specs, linked_body_start=start)
    style_region = _classify_mda_headings(specs) if mda_headings else frozenset()
    section_meta = _assign_headings_and_sections(snapshot, specs, style_region=style_region)
    block_ids = {
        spec.key: _digest(
            "sec-structural-block-id.v1",
            {
                "snapshot_id": snapshot.snapshot_id,
                "source_location": _spec_location(spec).model_dump(mode="json"),
                "kind": spec.kind,
                "content": spec.content,
            },
        )
        for spec in specs
    }
    blocks = tuple(
        _build_block(
            spec,
            ordinal=ordinal,
            block_ids=block_ids,
            section_id=section_meta[spec.section_ordinal]["section_id"],
        )
        for ordinal, spec in enumerate(specs)
    )
    leaf_ids = tuple(
        block.block_id
        for block in blocks
        if _is_leaf_kind(block.kind) and block.content is not None
    )
    sections = []
    for meta in section_meta:
        member_ids = tuple(
            block_ids[spec.key]
            for spec in specs
            if spec.section_ordinal == meta["ordinal"]
            and _is_leaf_kind(spec.kind)
            and spec.content is not None
        )
        sections.append(
            StructuralSectionV1(
                section_id=meta["section_id"],
                ordinal=meta["ordinal"],
                heading_block_id=(
                    block_ids[meta["heading_key"]]
                    if meta["heading_key"] is not None
                    else None
                ),
                heading_path=meta["heading_path"],
                admissible_leaf_block_ids=member_ids,
            )
        )
    values = {
        "schema_version": "sec-structural-document.v1",
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_digest": snapshot.snapshot_digest,
        "extractor_profile": STRUCTURAL_EXTRACTOR_PROFILE,
        "extractor_version": (MDA_HEADINGS_EXTRACTOR_VERSION if mda_headings
                              else LINKED_ANNUAL_EXTRACTOR_VERSION if linked_recovered
                              else ANNUAL_LAYOUT_EXTRACTOR_VERSION if recovered
                              else STRUCTURAL_EXTRACTOR_VERSION),
        "exclusion_version": VISIBLE_EXCLUSION_VERSION,
        "source_location_version": SOURCE_LOCATION_VERSION,
        "blocks": [block.model_dump(mode="json") for block in blocks],
        "sections": [section.model_dump(mode="json") for section in sections],
        "admissible_leaf_block_ids": list(leaf_ids),
        "exclusion_diagnostics": [
            item.model_dump(mode="json") for item in diagnostics
        ],
        "classification_diagnostics": [
            item.model_dump(mode="json") for item in classification_diagnostics
        ],
    }
    return SecStructuralDocumentV1(
        **values,
        document_digest=_digest("sec-structural-document.v1", values),
    )


def verify_sec_structural_document(
    snapshot: DocumentSnapshot, document: SecStructuralDocumentV1
) -> None:
    try:
        expected = extract_sec_structural_document(
            snapshot,
            recover_annual_item_headings=(
                document.extractor_version == ANNUAL_LAYOUT_EXTRACTOR_VERSION),
            annual_recovery_version=("v3" if document.extractor_version == LINKED_ANNUAL_EXTRACTOR_VERSION else None),
            mda_headings=document.extractor_version == MDA_HEADINGS_EXTRACTOR_VERSION,
        )
    except StructuralExtractionError:
        raise
    except Exception:
        raise StructuralExtractionError(
            StructuralExtractionCode.INTEGRITY_FAILED
        ) from None
    if document != expected:
        raise StructuralExtractionError(StructuralExtractionCode.INTEGRITY_FAILED)


def _assign_paths(node: _Node) -> None:
    for index, child in enumerate(node.children):
        if isinstance(child, _Node):
            child.path = (*node.path, index)
            _assign_paths(child)


def _mark_exclusions(
    node: _Node, diagnostics: list[SecStructuralExclusionDiagnosticV1]
) -> None:
    for child in node.children:
        if not isinstance(child, _Node):
            continue
        exclusion = _exclusion_code(child)
        if exclusion is not None:
            child.excluded = True
            text = _normalized_text(child)
            diagnostics.append(
                SecStructuralExclusionDiagnosticV1(
                    code=exclusion,
                    source_location=_location(child),
                    excluded_leaf_count=_count_candidate_leaves(child),
                    excluded_text_digest=_digest(
                        "sec-structural-excluded-text.v1", {"text": text}
                    ),
                )
            )
            continue
        _mark_exclusions(child, diagnostics)


def _collect_specs(node: _Node, specs: list[_Spec]) -> None:
    text_ordinal = 0
    for child in node.children:
        if isinstance(child, _Text):
            content = normalize_extracted_text(child.value).text
            if content:
                specs.append(
                    _Spec(
                        key=f"block:{len(specs)}",
                        kind="paragraph",
                        node=node,
                        content=content,
                        text_node_ordinal=text_ordinal,
                    )
                )
            text_ordinal += 1
            continue
        if child.excluded:
            continue
        if child.tag == "table":
            _collect_table(child, specs)
            continue
        if _is_narrative_candidate(child):
            content = _normalized_text(child)
            if content:
                kind = "list_item" if child.tag == "li" else "paragraph"
                specs.append(
                    _Spec(
                        key=f"block:{len(specs)}",
                        kind=kind,
                        node=child,
                        content=content,
                    )
                )
            continue
        _collect_specs(child, specs)


def _collect_table(table: _Node, specs: list[_Spec]) -> None:
    table_key = f"block:{len(specs)}"
    specs.append(_Spec(table_key, "table", table, None))
    rows = _table_rows(table)
    occupancy: dict[tuple[int, int], _Spec] = {}
    cell_specs: list[_Spec] = []
    row_cells: dict[int, list[_Spec]] = {}
    for row_ordinal, row in enumerate(rows):
        cells = [
            item
            for item in row.children
            if isinstance(item, _Node)
            and not item.excluded
            and item.tag in {"th", "td"}
        ]
        if not cells:
            continue
        row_key = f"block:{len(specs)}"
        row_spec = _Spec(
            row_key,
            "table_row",
            row,
            None,
            parent_key=table_key,
            table_key=table_key,
            row_ordinal=row_ordinal,
        )
        specs.append(row_spec)
        row_cells[row_ordinal] = []
        logical_column = 0
        for cell_ordinal, cell in enumerate(cells):
            while (row_ordinal, logical_column) in occupancy:
                logical_column += 1
            rowspan = _positive_span(cell.attrs.get("rowspan"))
            colspan = _positive_span(cell.attrs.get("colspan"))
            content = _normalized_text_without_nested_tables(cell)
            cell_spec = _Spec(
                key=f"block:{len(specs)}",
                kind=(
                    "table_header_cell" if cell.tag == "th" else "table_data_cell"
                ),
                node=cell,
                content=content or None,
                parent_key=row_key,
                table_key=table_key,
                row_key=row_key,
                row_ordinal=row_ordinal,
                cell_ordinal=cell_ordinal,
                logical_row=row_ordinal,
                logical_column=logical_column,
                rowspan=rowspan,
                colspan=colspan,
                row_group_path=(
                    row.parent.path
                    if row.parent is not None
                    and row.parent.tag in {"thead", "tbody", "tfoot"}
                    else table.path
                ),
            )
            for target_row in range(row_ordinal, row_ordinal + rowspan):
                for target_column in range(logical_column, logical_column + colspan):
                    key = (target_row, target_column)
                    if key in occupancy:
                        raise StructuralExtractionError(
                            StructuralExtractionCode.MALFORMED_TABLE
                        )
                    occupancy[key] = cell_spec
            specs.append(cell_spec)
            cell_specs.append(cell_spec)
            row_cells[row_ordinal].append(cell_spec)
            logical_column += colspan
    _bind_headers(cell_specs, row_cells)
    nested_tables = [
        item
        for item in _descendants(table)
        if item.tag == "table"
        and not item.excluded
        and next((ancestor for ancestor in _ancestors(item) if ancestor.tag == "table"), None)
        is table
    ]
    for nested in nested_tables:
        _collect_table(nested, specs)


def _bind_headers(
    cells: list[_Spec],
    row_cells: dict[int, list[_Spec]],
) -> None:
    id_map = {
        value: cell
        for cell in cells
        if cell.kind == "table_header_cell"
        and (value := (cell.node.attrs.get("id") or "").strip())
    }
    leading_header_rows = set()
    for row_ordinal in sorted(row_cells):
        if all(cell.kind == "table_header_cell" for cell in row_cells[row_ordinal]):
            leading_header_rows.add(row_ordinal)
        else:
            break
    source_order = {cell.key: index for index, cell in enumerate(cells)}
    for cell in cells:
        if cell.kind != "table_data_cell":
            continue
        headers: dict[str, _Spec] = {}
        explicit = (cell.node.attrs.get("headers") or "").split()
        for identifier in explicit:
            header = id_map.get(identifier)
            if header is not None:
                headers[header.key] = header
        for header in cells:
            if header.kind != "table_header_cell":
                continue
            scope = (header.node.attrs.get("scope") or "").strip().casefold()
            header_columns = range(
                header.logical_column or 0,
                (header.logical_column or 0) + header.colspan,
            )
            if scope in {"col", "colgroup"} and (
                cell.logical_column in header_columns
                and (header.logical_row or 0) < (cell.logical_row or 0)
            ):
                headers[header.key] = header
            elif scope == "row" and (
                header.logical_row == cell.logical_row
                and (header.logical_column or 0) < (cell.logical_column or 0)
            ):
                headers[header.key] = header
            elif scope == "rowgroup" and (
                header.row_group_path == cell.row_group_path
                and (header.logical_row or 0) <= (cell.logical_row or 0)
                < (header.logical_row or 0) + header.rowspan
            ):
                headers[header.key] = header
            elif not scope and header.row_ordinal in leading_header_rows and (
                cell.logical_column in header_columns
            ):
                headers[header.key] = header
        for header in row_cells[cell.row_ordinal or 0]:
            if header is cell or header.kind != "table_header_cell":
                break
            if not (header.node.attrs.get("scope") or "").strip() and (
                (header.logical_column or 0) < (cell.logical_column or 0)
            ):
                headers[header.key] = header
        cell.header_keys = tuple(
            item.key
            for item in sorted(headers.values(), key=lambda item: source_order[item.key])
        )


def _classify_headings(
    specs: list[_Spec],
    diagnostics: list[SecStructuralClassificationDiagnosticV1],
) -> None:
    for spec in specs:
        if spec.kind not in {"paragraph", "list_item"} or spec.kind == "list_item":
            continue
        content = spec.content or ""
        if spec.node.tag in _SEMANTIC_HEADINGS:
            if len(content.encode("utf-8")) <= 512:
                spec.kind = "heading"
                spec.heading_source = "semantic"
                spec.heading_level = int(spec.node.tag[1])
            else:
                diagnostics.append(_heading_too_long_diagnostic(spec))
            continue
        if _PART_RE.fullmatch(content):
            if len(content.encode("utf-8")) <= 256:
                spec.kind = "heading"
                spec.heading_source = "sec_part"
                spec.heading_level = 1
            else:
                diagnostics.append(_heading_too_long_diagnostic(spec))
            continue
        if _ITEM_RE.fullmatch(content):
            if len(content.encode("utf-8")) <= 256:
                spec.kind = "heading"
                spec.heading_source = "sec_item"
                spec.heading_level = 2
            else:
                diagnostics.append(_heading_too_long_diagnostic(spec))
            continue
        if (
            spec.node.tag in {"p", "div", "span"}
            and len(content.encode("utf-8")) <= 256
            and not _is_sentence_like(content)
        ):
            signals = sum(
                (
                    _is_centered(spec.node),
                    _emphasis_ratio(spec.node) >= 0.80,
                    _uppercase_ratio(content) >= 0.80,
                )
            )
            if signals >= 2:
                spec.kind = "heading"
                spec.heading_source = "heuristic"


def _classify_mda_headings(specs: list[_Spec]) -> frozenset[str]:
    """v4 (#1552), v5 (#1562): inside a 10-Q's Part I Item 2 only, a short standalone bold, italic or underlined label
    is a heuristic heading, except a navigation link or a running page header. Returns the keys of the blocks in that
    Item."""
    region: list[int] = []
    part_two = inside = seen = False
    for index, spec in enumerate(specs):
        if spec.kind == "heading" and spec.heading_source in {"sec_part", "sec_item"}:
            if spec.heading_source == "sec_part":
                part_two = _PART_TWO_RE.match(spec.content or "") is not None
                inside = False
            else:
                inside = not part_two and not seen and _MDA_ITEM_RE.match(spec.content or "") is not None
                seen = seen or inside
            continue
        if inside:
            region.append(index)
    for index in region:
        spec = specs[index]
        if spec.kind == "heading" and spec.heading_source == "heuristic" and _internal_link_ratio(spec.node) >= 0.5:
            spec.kind, spec.heading_source = "paragraph", None
        elif spec.kind == "paragraph" and _is_short_styled_label(spec):
            spec.kind, spec.heading_source = "heading", "heuristic"
        if spec.kind == "heading" and spec.heading_source in {"heuristic", "semantic"} and _is_mda_non_heading(spec):
            spec.kind, spec.heading_source, spec.heading_level = "paragraph", None, None
    _demote_running_headers(specs, region)
    return frozenset(specs[index].key for index in region)


def _is_mda_non_heading(spec: _Spec) -> bool:
    """v4 (#1556): a numbered caption, a bullet, or a period, unit or status line (see _PERIOD_LINE_WORDS); v5
    (#1562): a source line or a note."""
    content = " ".join((spec.content or "").split())
    if (_MDA_NUMBERED_CAPTION_RE.match(content) or _MDA_BULLET_RE.match(content)
            or _MDA_NOTE_RE.match(content)):
        return True
    words = re.findall(r"[a-z][a-z\-]*", content.casefold())
    return (
        all(word in _PERIOD_LINE_WORDS for word in words)
        and (any(character.isdigit() or character == "$" for character in content)
             or any(word in _PERIOD_LINE_TRIGGERS for word in words))
    )


def _is_short_styled_label(spec: _Spec) -> bool:
    content = (spec.content or "").strip()
    words = content.split()
    return (
        spec.node.tag in {"p", "div", "span"}
        and 1 <= len(words) <= 10
        and len(content.encode("utf-8")) <= 256
        and not content.endswith((".", ":", ";", ","))
        and any(character.isalpha() for character in content)
        and _CAPTION_RE.match(content) is None
        and not _is_sentence_like(content)
        and _styled_ratio(spec.node) >= 0.80
        and _internal_link_ratio(spec.node) < 0.5
    )


def _demote_running_headers(specs: list[_Spec], region: list[int]) -> None:
    """A heading text seen at least three times, at least half of them right after a page break (a page number, also
    one laid out in a table cell, or a back-link within two blocks before it), is a running page header: every
    occurrence is text."""
    occurrences: dict[str, list[int]] = {}
    for index in region:
        spec = specs[index]
        if spec.kind == "heading" and spec.heading_source == "heuristic":
            occurrences.setdefault(" ".join((spec.content or "").split()).casefold(), []).append(index)
    for indexes in occurrences.values():
        after_break = [index for index in indexes if _follows_page_break(specs, index)]
        if len(indexes) >= 3 and 2 * len(after_break) >= len(indexes):
            for index in indexes:
                specs[index].kind, specs[index].heading_source = "paragraph", None


def _follows_page_break(specs: list[_Spec], index: int) -> bool:
    for spec in specs[max(0, index - 2):index]:
        if spec.kind in {"table", "table_row"}:
            continue
        if _PAGE_NUMBER_RE.fullmatch((spec.content or "").strip()) or _internal_link_ratio(spec.node) >= 0.5:
            return True
    return False


def _internal_link_ratio(node: _Node) -> float:
    """Share of visible characters inside an in-document link (an anchor whose href starts with #)."""
    total = linked = 0

    def visit(current: _Node, inside: bool) -> None:
        nonlocal total, linked
        inside = inside or (current.tag == "a" and (current.attrs.get("href") or "").startswith("#"))
        for child in current.children:
            if isinstance(child, _Text):
                count = sum(not character.isspace() for character in child.value)
                total += count
                linked += count if inside else 0
            elif not child.excluded:
                visit(child, inside)

    visit(node, any(a.tag == "a" and (a.attrs.get("href") or "").startswith("#") for a in _ancestors(node)))
    return linked / total if total else 0.0


def _heading_style_key(spec: _Spec) -> tuple[object, ...]:
    """The visual style of a heading: emphasis, italic, underline, font size, indentation, centring and capitals,
    read from the inline styles down to its first visible text. Capitals count only for a label of two or more
    words: a one-word capitalised label is an acronym or a name, so its case says nothing about its level."""
    leaf = spec.node
    while True:
        children = [child for child in leaf.children
                    if isinstance(child, _Node) and not child.excluded and _normalized_text(child).strip()]
        if not children:
            break
        leaf = children[0]
    chain = tuple(reversed(tuple(_ancestors(leaf)))) + (leaf,)
    style: dict[str, str] = {}
    for node in chain:
        style.update(_inline_style(node))
    tags = {node.tag for node in chain[chain.index(spec.node):]} if spec.node in chain else set()
    return (
        _emphasis_ratio(spec.node) >= 0.80,
        "italic" in style.get("font-style", "").casefold() or bool(tags & {"i", "em"}),
        "underline" in style.get("text-decoration", "").casefold() or "u" in tags,
        style.get("font-size", "").strip().casefold(),
        _effective_indent(tuple(style.get(name, "").strip().casefold()
                                for name in ("margin-left", "padding-left", "text-indent"))),
        _is_centered(spec.node),
        len((spec.content or "").split()) >= 2 and _uppercase_ratio(spec.content or "") >= 0.80,
    )


def _effective_indent(indent: tuple[str, str, str]) -> tuple[str, str, str] | int:
    """v6 (#1562 round 2): margin-left + padding-left + text-indent as one whole number of points (half up), so the same
    visible indent written in different CSS is one style. Only when each part is empty, 0 or in pt and text-indent is
    not a hanging indent (below -0.5pt); otherwise the raw triple, as v5. A negative margin-left or padding-left is
    summed like any other part: the first line and the rest of the block then sit at the same visible indent."""
    total = 0.0
    for name, value in zip(("margin-left", "padding-left", "text-indent"), indent):
        if value in {"", "0"}:
            continue
        match = _PT_LENGTH_RE.match(value)
        if match is None or (name == "text-indent" and float(match.group(1)) < -0.5):
            return indent
        total += float(match.group(1))
    return math.floor(total + 0.5)


def _annual_boundary_candidate(text: str) -> bool:
    marker = _ANNUAL_BOUNDARY_RE.search(text)
    if marker is None:
        return False
    # Scan enumerator tokens once, without overlapping repeated regex groups.
    # Ordinary prose before an Item reference is not a boundary label.
    prefix = text[:marker.start()]
    for token in re.finditer(r"[^\W_]+", prefix):
        if token[0].isdecimal() or len(token[0]) == 1:
            continue
        end = token.end()
        while end < len(prefix) and prefix[end].isspace():
            end += 1
        if end == len(prefix) or prefix[end] not in ".)]:}–—-":
            return False
    return True


def _annual_joined_text(spec: _Spec) -> str:
    # Inline markup can split a word (It<span>em</span>). Inspect that spelling
    # as an additional refusal signal without changing stored normalized text.
    if spec.text_node_ordinal is not None and spec.node.tag in _ANNUAL_BLOCK_TAGS:
        return spec.content or ""
    return normalize_extracted_text(
        "".join(_text_values(spec.node, skip_nested_tables=True))
    ).text


def _annual_fragment_boundaries(
    specs: list[_Spec], *, detect_single_owner_breaks: bool = False,
) -> set[str]:
    """Inspect contiguous inline runs once, with a bounded detection prefix.

    Block elements and exclusions end a run; empty inline wrappers do not.
    Retain at most 2,048 normalized characters and two extraction owners.
    Truncated possible labels refuse recovery; clipping never drops a prose
    prefix to manufacture a label. V3 also checks runs after a structural break
    within one owner; V2 retains its historical two-owner rule. This changes
    neither specs nor source text.
    """
    node_owners = {id(spec.node): spec.key for spec in specs
                   if spec.content and spec.text_node_ordinal is None}
    text_owners = {(id(spec.node), spec.text_node_ordinal): spec.key for spec in specs
                   if spec.text_node_ordinal is not None}
    result: set[str] = set()
    prefix = ""
    owners: set[str] = set()
    truncated = False
    after_break_owner: str | None = None
    owners_with_text: set[str] = set()

    def flush() -> None:
        nonlocal prefix, truncated, after_break_owner
        if len(owners) == 2 or (
                detect_single_owner_breaks and after_break_owner in owners):
            # Close a possibly truncated enumerator/word before testing whether
            # this entire prefix could precede a label. This is uncertainty,
            # not a reconstructed heading, and cannot discard a prose prefix.
            endings = ("", ") Item 0") if truncated else ("",)
            if any(_annual_boundary_candidate(prefix + ending) for ending in endings):
                result.update(owners)
        prefix = ""
        owners.clear()
        truncated = False
        after_break_owner = None

    def visit(node: _Node, owner: str | None = None) -> None:
        nonlocal prefix, truncated, after_break_owner
        if node.excluded:
            flush()
            after_break_owner = owner if owner in owners_with_text else None
            return
        # Unknown wrappers (including SEC inline-XBRL tags) are transparent,
        # matching collection; they cannot disguise an otherwise visible label.
        boundary = node.tag in _ANNUAL_BLOCK_TAGS
        if boundary:
            flush()
            after_break_owner = owner if owner in owners_with_text else None
        owner = node_owners.get(id(node), owner)
        ordinal = 0
        for child in node.children:
            if isinstance(child, _Node):
                visit(child, owner)
                continue
            key = text_owners.get((id(node), ordinal), owner)
            ordinal += 1
            if key is not None and child.value.strip():
                owners_with_text.add(key)
                if len(owners) < 2:
                    owners.add(key)
            if truncated:
                continue
            for character in child.value:
                character = " " if character.isspace() else character
                if character == " " and (not prefix or prefix.endswith(" ")):
                    continue
                if len(prefix) == 2048:
                    truncated = True
                    break
                prefix += character
        if boundary:
            flush()
            after_break_owner = owner if owner in owners_with_text else None

    if specs:
        root = specs[0].node
        while root.parent is not None:
            root = root.parent
        visit(root)
    return result


def _annual_body_evidence(spec: _Spec) -> bool:
    """Require prose evidence; an unrecognized page label is not evidence.

    This is deliberately a conservative recovery witness, not a classifier for
    all filing content. Short labels, fragments and linked navigation cannot
    establish a section even when they contain alphabetic characters.
    """
    text = spec.content or ""
    words = re.findall(r"[A-Za-z]{2,}", text.casefold())
    descriptive_words = [word for word in words
                         if word not in _ANNUAL_NAVIGATION_WORDS
                         and not re.fullmatch(r"[ivxlcdm]+", word)]
    return (
        spec.kind in {"paragraph", "list_item", "table_data_cell"}
        and text.endswith((".", "!", "?", ";"))
        and len(descriptive_words) >= 3
        and not _ANNUAL_NAVIGATION_RE.search(text)
        and not _ANNUAL_NAVIGATION_RE.search(_annual_joined_text(spec))
        and not any(node.tag == "a" and node.attrs.get("href")
                    for node in (spec.node, *_ancestors(spec.node), *_descendants(spec.node)))
    )


def _linked_annual_body_start(specs: list[_Spec]) -> int | None:
    """Prove a closed TOC's ordered links lead to separate body headings."""
    if not specs:
        return None
    root = specs[0].node
    while root.parent is not None:
        root = root.parent
    nodes = list(_descendants(root))
    identifiers: dict[str, list[_Node]] = {}
    for node in nodes:
        for value in {node.attrs.get('id'), node.attrs.get('name')} - {None, ''}:
            identifiers.setdefault(value, []).append(node)
    tables = [s for s in specs if s.kind == 'table']
    candidates = []
    for table in tables:
        rows = {}
        for spec in specs:
            if spec.table_key == table.key and spec.kind == 'table_data_cell':
                rows.setdefault(spec.row_key, []).append(spec)
        mappings = []
        invalid = False
        for cells in rows.values():
            labels = [re.fullmatch(r'Item\s+(\d+[A-Za-z]?)\.?', c.content or '', re.I) for c in cells]
            labels = [m[1].lower() for m in labels if m]
            if not labels:
                continue
            if len(labels) != 1:
                invalid = True; break
            links = [n for c in cells for n in _descendants(c.node)
                     if n.tag == 'a' and n.attrs.get('href')
                     and not any(a.excluded for a in (n, *_ancestors(n)))]
            targets = {n.attrs['href'] for n in links}
            if len(targets) != 1 or not next(iter(targets)).startswith('#'):
                invalid = True; break
            matches = identifiers.get(next(iter(targets))[1:], [])
            if len(matches) != 1:
                invalid = True; break
            target = matches[0]
            ancestor_ids = {id(node) for node in _ancestors(target)}
            if (any(node.excluded for node in (target, *_ancestors(target)))
                    or any(spec.content and id(spec.node) in ancestor_ids for spec in specs)
                    or _normalized_text(target)
                    or target.path <= table.node.path
                    or table.node in _ancestors(target)):
                invalid = True; break
            following = [(i, s) for i, s in enumerate(specs) if s.content and s.node.path > target.path]
            if not following:
                invalid = True; break
            index, heading = following[0]
            # Page-top backlinks are navigation only when they resolve uniquely
            # back before this TOC; arbitrary intervening text remains a refusal.
            if re.fullmatch(r'(?:table\s+of\s+)?contents', heading.content or '', re.I):
                back = [n for n in _descendants(heading.node) if n.tag == 'a' and n.attrs.get('href')
                     and not any(a.excluded for a in (n, *_ancestors(n)))]
                if len(back) == 1 and back[0].attrs['href'].startswith('#'):
                    dest = identifiers.get(back[0].attrs['href'][1:], [])
                    if len(dest) == 1 and dest[0].path < table.node.path and len(following) > 1:
                        index, heading = following[1]
            match = re.fullmatch(r'Item\s+(\d+[A-Za-z]?)\.\s+(.+)', heading.content or '', re.I)
            captions = {_normalized_text(n).casefold() for n in links}
            if (not match or match[1].lower() != labels[0]
                    or match[2].casefold() not in captions
                    or heading.kind != 'table_data_cell'):
                invalid = True; break
            mappings.append((labels[0], index))
        if invalid or len(mappings) > 256 or (not {'1', '1a'} <= {m[0] for m in mappings} or len(mappings) < 3):
            continue
        indices = [m[1] for m in mappings]
        if indices != sorted(set(indices)):
            continue
        first = next(index for item, index in mappings if item == '1')
        previous = next(((i, s) for i, s in reversed(list(enumerate(specs[:first]))) if s.content), None)
        if previous and re.fullmatch(r'PART\s+I', previous[1].content or '', re.I):
            if table.node.path < previous[1].node.path:
                candidates.append(previous[0])
    return candidates[0] if len(candidates) == 1 else None


def _recover_annual_layout_headings(snapshot: DocumentSnapshot, specs: list[_Spec], *, linked_body_start: int | None = None) -> bool:
    """Promote an unambiguous annual sequence of single-content-cell tables.

    Native headings take precedence. No spec changes until the entire sequence
    is validated, so incomplete or ambiguous layouts retain exact V1 output.
    """
    if any(spec.kind == "heading" and re.search(
            r"\b(?:item\s+\d|part\s+(?:i{1,3}|iv)\b)", spec.content or "", re.I)
           for spec in specs):
        return False
    # Inspect the original heading paths before recovered Part headings can
    # reset them. Copies keep V1 heading levels and output entirely untouched.
    contexts = [replace(spec) for spec in specs]
    _assign_headings_and_sections(snapshot, contexts)
    tables = {spec.key: spec for spec in specs if spec.kind == "table"}
    cells: dict[str, list[_Spec]] = {}
    for spec in specs:
        if spec.kind in {"table_data_cell", "table_header_cell"}:
            cells.setdefault(spec.table_key or "", []).append(spec)
    markers: list[tuple[_Spec, str, tuple[int, str] | int]] = []
    fragment_boundaries = _annual_fragment_boundaries(
        specs, detect_single_owner_breaks=linked_body_start is not None)
    parts = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
    for ordinal, (spec, context) in enumerate(zip(specs, contexts, strict=True)):
        text = spec.content or ""
        texts = (text, _annual_joined_text(spec)) if text else ()
        # Unclassified Contents titles are ambiguous. A link back to Contents
        # is navigation, not a title; it cannot supply body evidence below.
        contents_title = any(
            re.match(r"^\W*(?:table\s+of\s+)?contents\b", value, re.I) for value in texts)
        if linked_body_start is not None and ordinal >= linked_body_start and spec.kind == 'heading' and any(_ANNUAL_CONTENTS_RE.search(value) for value in texts):
            return False
        linked_contents = contents_title and any(
            node.tag == "a" and node.attrs.get("href") and _normalized_text(node) == text
            and (linked_body_start is None or not any(
                ancestor.excluded for ancestor in (node, *_ancestors(node))))
            for node in (spec.node, *_ancestors(spec.node), *_descendants(spec.node)))
        if spec.kind != "heading" and contents_title and not linked_contents:
            return False
        # Original navigation context is independent of both boundary detection
        # and promotion. Promoting Part I must never erase a Contents ancestor.
        if (any(_ANNUAL_CONTENTS_RE.search(heading) for heading in context.heading_path)
                and (linked_body_start is None or ordinal < linked_body_start)):
            if markers:
                return False
            continue
        if markers and spec.key in fragment_boundaries:
            return False
        # Enumerators and punctuation may hide a delimiter from strict heading
        # parsing. Such a boundary invalidates recovery instead of extending
        # the preceding Item through it. Prose cross-references are not labels.
        if not any(_annual_boundary_candidate(value) for value in texts):
            continue
        if spec.kind != "table_data_cell":
            if markers:
                return False
            continue
        table = tables[spec.table_key or ""]
        members = cells[table.key]
        part = re.fullmatch(r"part\s+(i{1,3}|iv)", text, re.I)
        item = re.fullmatch(r"item\s+(\d{1,2})([a-z]?)\.\s+(.+)", text, re.I)
        valid = (
            sum(bool(cell.content) for cell in members) == 1
            and all(cell.kind == "table_data_cell" and cell.rowspan == 1 for cell in members)
            and len({cell.row_key for cell in members}) <= 2
            and not any(node.tag == "table" for node in _ancestors(table.node))
            and not any(node.tag == "table" or (node.tag == "a" and node.attrs.get("href"))
                        for node in _descendants(table.node))
            and len(text.encode("utf-8")) <= 256
            and not _is_sentence_like(text)
            and _emphasis_ratio(spec.node) >= 0.80
            and (part is not None or item is not None)
        )
        if not valid:
            # A TOC before the body is harmless; a missed body delimiter is not.
            if markers:
                return False
            continue
        if part is not None:
            markers.append((spec, "sec_part", parts[part[1].lower()]))
        elif item is not None:
            markers.append((spec, "sec_item", (int(item[1]), item[2].lower())))
    if not markers or markers[0][1:] != ("sec_part", 1):
        return False
    part_number = 0
    previous = (0, "")
    found: set[tuple[int, str]] = set()
    for spec, kind, order in markers:
        if kind == "sec_part":
            if order <= part_number:
                return False
            part_number = order
            continue
        lower, upper = {1: (1, 4), 2: (5, 9), 3: (10, 14), 4: (15, 16)}[part_number]
        if order <= previous or not lower <= order[0] <= upper:
            return False
        if order in {(1, ""), (1, "a")}:
            caption = re.split(r"\.\s+", spec.content or "", maxsplit=1)[1].casefold()
            if caption != ("business" if order == (1, "") else "risk factors"):
                return False
        found.add(order)
        previous = order
    if not {(1, ""), (1, "a")} <= found or previous <= (1, "a"):
        return False
    marker_by_key = {spec.key: (kind, order) for spec, kind, order in markers}
    active = None
    body_items = set()
    for spec in specs:
        marker = marker_by_key.get(spec.key)
        if marker is not None:
            active = marker[1] if marker[0] == "sec_item" else None
        elif active in {(1, ""), (1, "a")} and _annual_body_evidence(spec):
            body_items.add(active)
    if body_items != {(1, ""), (1, "a")}:
        return False
    for spec, kind, _order in markers:
        spec.kind = "heading"
        spec.heading_source = kind
        spec.heading_level = 1 if kind == "sec_part" else 2
    return True


def _heading_too_long_diagnostic(
    spec: _Spec,
) -> SecStructuralClassificationDiagnosticV1:
    return SecStructuralClassificationDiagnosticV1(
        code="heading_candidate_too_long",
        source_location=_location(spec.node),
        candidate_text_digest=_digest(
            "sec-structural-heading-candidate-text.v1",
            {"text": spec.content},
        ),
    )


def _assign_headings_and_sections(
    snapshot: DocumentSnapshot, specs: list[_Spec], *, style_region: frozenset[str] = frozenset()
) -> list[dict[str, object]]:
    stack: list[tuple[int, str]] = []
    sections: list[dict[str, object]] = []
    current_section = -1
    style_levels: dict[tuple[object, ...], int] = {}
    style_at: dict[int, tuple[object, ...]] = {}
    for spec in specs:
        if spec.kind == "heading":
            source = spec.heading_source
            path_text = spec.content or ""
            if source != "heuristic":
                style_levels = {}
                style_at = {}
            if source == "heuristic" and spec.key in style_region:
                # v4 (#1552): a style seen before in this Part/Item returns to its level (siblings); a new style
                # nests under the current heading.
                path_text = _mda_path_text(path_text)
                key = _heading_style_key(spec)
                if key in style_levels:
                    depth = style_levels[key]
                else:
                    depth = min(6, (stack[-1][0] + 1) if stack else 1)
                    # #1556: a capitalised style whose only difference from the heading above it is the capitals is
                    # that heading's peer, not its child (filings capitalise their top sections); both keep the level.
                    above = style_at.get(stack[-1][0]) if stack else None
                    twin = above is not None and not above[6] and key[6] and above[:6] == key[:6]
                    if twin:
                        depth = stack[-1][0]
                    else:
                        depth = _larger_heading_depth(key, stack, style_at, depth)
                    # v5 (#1562): the closed heading whose level a larger heading takes stays its peer.
                    peer = style_at.get(depth) if not twin and stack and depth <= stack[-1][0] else None
                    style_levels = {k: d for k, d in style_levels.items() if d < depth}
                    style_levels[key] = depth
                    if twin:
                        style_levels[above] = depth
                    if peer is not None:
                        style_levels[peer] = depth
                style_at = {d: k for d, k in style_at.items() if d < depth}
                style_at[depth] = key
            elif source == "sec_part":
                depth = 1
            elif source == "sec_item":
                depth = 2 if any(level == 1 for level, _ in stack) else 1
            elif source == "semantic":
                scope = max((level for level, _ in stack if level <= 2), default=0)
                depth = min(6, max(scope + 1, spec.heading_level or 1))
            else:
                depth = min(6, (stack[-1][0] + 1) if stack else 1)
            stack = [item for item in stack if item[0] < depth]
            stack.append((depth, path_text))
            spec.heading_level = depth
            spec.heading_path = tuple(text for _, text in stack)
            current_section += 1
            section_id = _digest(
                "sec-structural-section-id.v1",
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "ordinal": current_section,
                    "heading_path": spec.heading_path,
                    "source_location": _spec_location(spec).model_dump(mode="json"),
                },
            )
            sections.append(
                {
                    "section_id": section_id,
                    "ordinal": current_section,
                    "heading_key": spec.key,
                    "heading_path": spec.heading_path,
                }
            )
        else:
            spec.heading_path = tuple(text for _, text in stack)
            if current_section < 0:
                current_section = 0
                sections.append(
                    {
                        "section_id": _digest(
                            "sec-structural-section-id.v1",
                            {
                                "snapshot_id": snapshot.snapshot_id,
                                "ordinal": 0,
                                "heading_path": (),
                                "source_location": None,
                            },
                        ),
                        "ordinal": 0,
                        "heading_key": None,
                        "heading_path": (),
                    }
                )
        spec.section_ordinal = current_section
    return sections


def _larger_heading_depth(
    key: tuple[object, ...], stack: list[tuple[int, str]], style_at: dict[int, tuple[object, ...]], depth: int
) -> int:
    """v5 (#1562): a new bold or capitalised heading style in a larger font than the open heading above it closes the
    open MD&A headings that are smaller and no more emphatic, walking up only while that holds, and takes the level of
    the last one it passes. Sizes compare only in the same unit; otherwise the plain nesting depth stands."""
    size = _font_size(key[3]) if key[0] or key[6] else None
    passed = None
    for level, _ in reversed(stack):
        open_key = style_at.get(level)
        open_size = _font_size(open_key[3]) if open_key is not None else None
        if (size is None or open_size is None or open_size[1] != size[1] or not open_size[0] < size[0]
                or (open_key[0] and not key[0]) or (open_key[6] and not key[6])):
            break
        passed = level
    return depth if passed is None else passed


def _font_size(value: object) -> tuple[float, str] | None:
    match = _FONT_SIZE_RE.match(value) if isinstance(value, str) else None
    return (float(match.group(1)), match.group(2)) if match else None


def _mda_path_text(content: str) -> str:
    """v5 (#1562): the heading path text, without a trailing parenthesised unit or period caption ("(in millions)")."""
    match = _TRAILING_GROUP_RE.search(content)
    if match is None or not content[:match.start()].strip():
        return content
    words = re.findall(r"[a-z][a-z\-]*", match.group(1).casefold())
    return content[:match.start()].rstrip() if words and all(word in _PERIOD_LINE_WORDS for word in words) else content


def _build_block(
    spec: _Spec,
    *,
    ordinal: int,
    block_ids: dict[str, str],
    section_id: str,
) -> StructuralBlockV1:
    common = {
        "block_id": block_ids[spec.key],
        "ordinal": ordinal,
        "source_location": _spec_location(spec),
        "parent_block_id": block_ids.get(spec.parent_key or ""),
        "section_id": section_id,
        "heading_path": spec.heading_path,
        "content": spec.content,
        "content_digest": (
            _digest("sec-structural-block-content.v1", {"content": spec.content})
            if spec.content is not None
            else None
        ),
    }
    if spec.kind == "heading":
        return HeadingBlockV1(
            **common,
            heading_source=spec.heading_source,
            heading_level=spec.heading_level,
        )
    if spec.kind in {"paragraph", "list_item"}:
        return NarrativeBlockV1(**common, kind=spec.kind)
    if spec.kind == "table":
        return TableBlockV1(**common)
    if spec.kind == "table_row":
        return TableRowBlockV1(
            **common,
            table_block_id=block_ids[spec.table_key or ""],
            row_ordinal=spec.row_ordinal,
        )
    return TableCellBlockV1(
        **common,
        kind=spec.kind,
        table_block_id=block_ids[spec.table_key or ""],
        row_block_id=block_ids[spec.row_key or ""],
        row_ordinal=spec.row_ordinal,
        cell_ordinal=spec.cell_ordinal,
        logical_row=spec.logical_row,
        logical_column=spec.logical_column,
        rowspan=spec.rowspan,
        colspan=spec.colspan,
        applicable_header_block_ids=tuple(block_ids[key] for key in spec.header_keys),
    )


def _exclusion_code(node: _Node) -> str | None:
    if node.tag == "nav":
        return "excluded_navigation_tag"
    if node.tag in {"script", "style", "noscript", "ix:hidden"}:
        return "excluded_tag"
    tokens = {
        token.casefold()
        for name in ("id", "class")
        for token in (node.attrs.get(name) or "").split()
    }
    if tokens & _NAVIGATION_MARKERS:
        return "excluded_navigation_marker"
    if "hidden" in node.attrs:
        return "excluded_hidden_attribute"
    if (node.attrs.get("aria-hidden") or "").strip().casefold() == "true":
        return "excluded_aria_hidden"
    style = _inline_style(node)
    if style.get("display", "").casefold() == "none":
        return "excluded_inline_display_none"
    if style.get("visibility", "").casefold() == "hidden":
        return "excluded_inline_visibility_hidden"
    return None


def _is_narrative_candidate(node: _Node) -> bool:
    if node.tag in _SEMANTIC_HEADINGS | {"p", "li"}:
        return True
    if node.tag not in {"div", "span"}:
        return False
    return not any(
        descendant.tag in _SEMANTIC_HEADINGS | {"p", "li", "table", "div"}
        for descendant in _descendants(node)
    )


def _count_candidate_leaves(node: _Node) -> int:
    if node.tag == "table":
        return sum(
            bool(_normalized_text_without_nested_tables(item))
            for item in _descendants(node)
            if item.tag in {"th", "td"}
        )
    candidates = [item for item in (node, *_descendants(node)) if _is_narrative_candidate(item)]
    selected = []
    for candidate in candidates:
        if any(parent in selected for parent in _ancestors(candidate)):
            continue
        if _normalized_text(candidate):
            selected.append(candidate)
    return len(selected)


def _table_rows(table: _Node) -> list[_Node]:
    rows = []
    for child in table.children:
        if not isinstance(child, _Node) or child.excluded:
            continue
        if child.tag == "tr":
            rows.append(child)
        elif child.tag in {"thead", "tbody", "tfoot"}:
            rows.extend(
                item
                for item in child.children
                if isinstance(item, _Node) and not item.excluded and item.tag == "tr"
            )
    return rows


def _positive_span(value: str | None) -> int:
    if value is None or not value.strip():
        return 1
    try:
        parsed = int(value)
    except ValueError:
        raise StructuralExtractionError(
            StructuralExtractionCode.MALFORMED_TABLE
        ) from None
    if parsed < 1 or parsed > 1000:
        raise StructuralExtractionError(StructuralExtractionCode.MALFORMED_TABLE)
    return parsed


def _is_sentence_like(value: str) -> bool:
    tokens = value.split()
    if len(tokens) < 8:
        return False
    return value.endswith((".", "?", "!", ";")) or len(
        _SENTENCE_TERMINATOR_RE.findall(value)
    ) >= 2


def _is_centered(node: _Node) -> bool:
    current: _Node | None = node
    while current is not None:
        style = _inline_style(current)
        if "text-align" in style:
            return style["text-align"].strip().casefold() == "center"
        if current.attrs.get("align") is not None:
            return (current.attrs.get("align") or "").strip().casefold() == "center"
        current = current.parent
    return False


def _emphasis_ratio(node: _Node) -> float:
    weighted = []

    inherited_weight = False
    inherited_semantic = False
    for ancestor in reversed(tuple(_ancestors(node))):
        if ancestor.tag in {"b", "strong"}:
            inherited_semantic = True
        style = _inline_style(ancestor)
        if "font-weight" in style:
            inherited_weight = _font_weight_signal(style["font-weight"])

    def visit(current: _Node, semantic: bool, inherited: bool) -> None:
        style = _inline_style(current)
        semantic = semantic or current.tag in {"b", "strong"}
        effective_weight = (
            _font_weight_signal(style["font-weight"])
            if "font-weight" in style
            else inherited
        )
        emphasized = semantic or effective_weight
        for child in current.children:
            if isinstance(child, _Text):
                weighted.extend(
                    (character, emphasized)
                    for character in child.value
                    if not character.isspace()
                )
            elif not child.excluded:
                visit(child, semantic, effective_weight)

    visit(node, inherited_semantic, inherited_weight)
    if not weighted:
        return 0.0
    return sum(1 for _, emphasized in weighted if emphasized) / len(weighted)


def _styled_ratio(node: _Node) -> float:
    """v5 (#1562): share of visible characters that are bold, italic or underlined, read from the same inline styles and
    tags as _emphasis_ratio and _heading_style_key. Underline inside any link does not count."""
    marks: list[bool] = []
    semantic = weight = italic = underline = linked = False
    for ancestor in reversed(tuple(_ancestors(node))):
        semantic, weight, italic, underline, linked = _style_flags(ancestor, semantic, weight, italic, underline, linked)

    def visit(current: _Node, *flags: bool) -> None:
        semantic, weight, italic, underline, linked = _style_flags(current, *flags)
        styled = semantic or weight or italic or (underline and not linked)
        for child in current.children:
            if isinstance(child, _Text):
                marks.extend(styled for character in child.value if not character.isspace())
            elif not child.excluded:
                visit(child, semantic, weight, italic, underline, linked)

    visit(node, semantic, weight, italic, underline, linked)
    return sum(marks) / len(marks) if marks else 0.0


def _style_flags(node: _Node, semantic: bool, weight: bool, italic: bool, underline: bool,
                 linked: bool) -> tuple[bool, bool, bool, bool, bool]:
    style = _inline_style(node)
    if "font-weight" in style:
        weight = _font_weight_signal(style["font-weight"])
    if "font-style" in style:
        italic = style["font-style"].strip().casefold() in {"italic", "oblique"}
    return (semantic or node.tag in {"b", "strong"}, weight, italic or node.tag in {"i", "em"},
            underline or "underline" in style.get("text-decoration", "").casefold() or node.tag == "u",
            linked or node.tag == "a")


def _font_weight_signal(value: str) -> bool:
    weight = value.strip().casefold()
    return weight in {"bold", "bolder"} or (
        _CSS_WEIGHT_RE.fullmatch(weight) is not None and int(weight) >= 600
    )


def _uppercase_ratio(value: str) -> float:
    cased = [character for character in value if character.isalpha() and character.lower() != character.upper()]
    if len(cased) < 4:
        return 0.0
    return sum(character.isupper() for character in cased) / len(cased)


def _inline_style(node: _Node) -> dict[str, str]:
    declarations = {}
    for declaration in (node.attrs.get("style") or "").split(";"):
        if ":" not in declaration:
            continue
        name, value = declaration.split(":", 1)
        name = name.strip().casefold()
        value = value.strip()
        if name and value:
            declarations[name] = value
    return declarations


def _normalized_text(node: _Node) -> str:
    return normalize_extracted_text(" ".join(_text_values(node))).text


def _normalized_text_without_nested_tables(node: _Node) -> str:
    return normalize_extracted_text(
        " ".join(_text_values(node, skip_nested_tables=True))
    ).text


def _text_values(node: _Node, *, skip_nested_tables: bool = False):
    for child in node.children:
        if isinstance(child, _Text):
            yield child.value
        elif not child.excluded and not (
            skip_nested_tables and child.tag == "table"
        ):
            yield from _text_values(child, skip_nested_tables=skip_nested_tables)


def _descendants(node: _Node):
    for child in node.children:
        if isinstance(child, _Node):
            yield child
            yield from _descendants(child)


def _ancestors(node: _Node):
    current = node.parent
    while current is not None:
        yield current
        current = current.parent


def _location(node: _Node) -> StructuralSourceLocationV1:
    return StructuralSourceLocationV1(element_path=node.path, tag=node.tag)


def _spec_location(spec: _Spec) -> StructuralSourceLocationV1:
    if spec.text_node_ordinal is None:
        return _location(spec.node)
    return StructuralSourceLocationV1(
        element_path=spec.node.path,
        tag="#text",
        text_node_ordinal=spec.text_node_ordinal,
    )


def _is_leaf_kind(kind: str) -> bool:
    return kind in {
        "heading",
        "paragraph",
        "list_item",
        "table_header_cell",
        "table_data_cell",
    }


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        {"domain": domain, "value": value},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


_ANNUAL_WINDOW = 400
_NON_FINANCIAL = ("dei:", "ecd:", "cyd:")
_AUDITOR_TITLE = re.compile(r"^\W*reports?\s+of\s+independent\s+registered\s+public\s+accounting\s+firm", re.I)
_MANAGEMENT_TITLE = re.compile(r"^\W*management.?s\s+(annual\s+)?reports?\s+on\s+internal\s+control", re.I)


def xbrl_tagged_ranges(
    content: str, document: SecStructuralDocumentV1, *, annual: bool
) -> tuple[tuple[int, int], ...]:
    """report-notes-scope.v15 (#1543): the inline-XBRL tagged regions of a filing as sorted, disjoint, inclusive ranges
    of positions in ``document.blocks``. A block is tagged when it lies inside an ``ix:nonNumeric`` whose name ends in
    ``TextBlock`` (or one of its ``ix:continuation`` chain), or inside a table holding any other inline-XBRL fact. The
    statement region runs from the first block inside a table holding a non-``dei`` fact up to, not including, the next
    text-block block; with no text block after it there is no statement region. A text block's whole extent, from its first part to the last part of its continuation chain, is
    tagged, so text a filer leaves outside the chain between two of its parts (a page break's lines, a table footnote, a
    paragraph) stays with its note. A filing with no text block has no ranges at all, so the scope keeps its heading
    rules.

    report-notes-scope.v16 (#1545): for an ``annual`` (10-K or 10-K/A) with a text block, everything from the start of
    the financial part to the last block is tagged too, so only untagged text before it can be narrative. The start is
    the first block inside a text block (with its chain) or a fact table whose fact is not ``dei``, ``ecd`` or ``cyd``;
    it then moves back to any auditor-report or management internal-control report title line (`_report_titles`)
    within ``_ANNUAL_WINDOW`` blocks of the current start, repeatedly, and then to the earliest such heading or
    paragraph title before that first block, with no window. With text blocks but no financial tag, every block is
    tagged (fail closed).

    ``content`` is the snapshot the document was extracted from (verified by the caller); the result is pure."""
    parser = _TreeParser()
    parser.feed(content)
    parser.close()
    _assign_paths(parser.root)
    nodes = list(_descendants(parser.root))
    continuations = {n.attrs.get("id"): n for n in nodes if n.tag == "ix:continuation" and n.attrs.get("id")}
    text_blocks: set[tuple[int, ...]] = set()
    chains: list[set[tuple[int, ...]]] = []
    fact_tables: set[tuple[int, ...]] = set()
    statement_tables: set[tuple[int, ...]] = set()
    financial: set[tuple[int, ...]] = set()  # v16: financial text-block chains and fact tables
    for node in nodes:
        if node.tag not in {"ix:nonnumeric", "ix:nonfraction"}:
            continue
        name = node.attrs.get("name") or ""
        is_financial = not name.lower().startswith(_NON_FINANCIAL)
        if node.tag == "ix:nonnumeric" and name.endswith("TextBlock"):
            chain = {node.path}
            following, seen = node.attrs.get("continuedat"), set()
            while following in continuations and following not in seen:
                seen.add(following)
                chain.add(continuations[following].path)
                following = continuations[following].attrs.get("continuedat")
            text_blocks |= chain
            chains.append(chain)
            if is_financial:
                financial |= chain
            continue
        table = next((a for a in _ancestors(node) if a.tag == "table"), None)
        if table is not None:
            fact_tables.add(table.path)
            if not name.lower().startswith("dei:"):
                statement_tables.add(table.path)
            if is_financial:
                financial.add(table.path)
    if not text_blocks:
        return ()

    def under(path: tuple[int, ...], roots: set[tuple[int, ...]]) -> bool:
        return any(path[:k] in roots for k in range(len(path) + 1))

    paths = [block.source_location.element_path for block in document.blocks]
    in_text = [under(p, text_blocks) for p in paths]
    for chain in chains:
        if len(chain) > 1:
            inside = [i for i, p in enumerate(paths) if under(p, chain)]
            for i in range(min(inside, default=0), max(inside, default=-1) + 1):
                in_text[i] = True
    tagged = [t or under(p, fact_tables) for t, p in zip(in_text, paths)]
    start = next((i for i, p in enumerate(paths) if under(p, statement_tables)), None)
    if start is not None:
        end = next((i for i in range(start + 1, len(paths)) if in_text[i]), None)
        for i in range(start, start if end is None else end):
            tagged[i] = True
    if annual:
        first = next((i for i, p in enumerate(paths) if under(p, financial)), None)
        begin = 0 if first is None else _financial_start(document, first)
        for i in range(begin, len(paths)):
            tagged[i] = True
    ranges: list[tuple[int, int]] = []
    for i, flag in enumerate(tagged):
        if not flag:
            continue
        if ranges and ranges[-1][1] == i - 1:
            ranges[-1] = (ranges[-1][0], i)
        else:
            ranges.append((i, i))
    return tuple(ranges)


XBRL_FIGURE_UNIT_CLASSES = ("USD", "USD/share", "shares", "pure", "day", "other")


def xbrl_figures(form: str, snapshot: DocumentSnapshot, document: SecStructuralDocumentV1) -> tuple[tuple, ...] | None:
    """#1571: a 10-Q's or 10-K's visible inline-XBRL numeric figures, one row per ``ix:nonFraction`` (no
    deduplication): ``(block_id, start_utf8, text, scale, unit_class)``, in document order; None for any other form.

    A figure is visible when it is not nil and neither it nor an ancestor is ``ix:hidden``, ``ix:exclude`` or excluded
    from the visible text (display:none and the other exclusions). ``text`` is its displayed text as normalised into
    block content; the figure belongs to the block whose content holds its text nodes (the deepest block whose element
    path prefixes the figure's), and ``start_utf8`` is its UTF-8 offset in that block's ``content``, found by replaying
    the text walk that builds the content (text nodes joined by a space, then normalised), never by searching for the
    text. A row is kept only when the block's content rebuilt by that walk equals the stored content and holds
    ``text`` at ``start_utf8``; a figure whose text spans two blocks or whose ``scale`` is not an integer is dropped.
    Nested figures (one ``ix:nonFraction`` inside another, the same displayed amount tagged twice) share one offset:
    they are one row when every one of them shows the same text with the same scale and unit class, else none. ``scale`` is the display scale (0 when absent);
    ``decimals`` is never read. ``unit_class`` is USD (one ``iso4217:USD`` measure), USD/share, shares, pure, day
    (``utr:D``) or other (any other unit, a non-USD currency included). ``snapshot`` is the verified snapshot the
    document was extracted from; the result is pure."""
    if form.removesuffix("/A") not in {"10-Q", "10-K"}:
        return None
    parser = _TreeParser()
    parser.feed(snapshot.content)
    parser.close()
    _assign_paths(parser.root)
    _mark_exclusions(parser.root, [])
    nodes = [parser.root, *_descendants(parser.root)]
    by_path = {node.path: node for node in nodes}
    units = {n.attrs.get("id"): _unit_class(n) for n in nodes if n.tag == "xbrli:unit" and n.attrs.get("id")}
    owner: dict[int, tuple[int, int]] = {}  # id(text node) -> (block position, index in the block's text walk)
    walks: list[tuple[StructuralBlockV1, list[str]] | None] = []
    for position, block in enumerate(document.blocks):
        texts = _block_texts(block, by_path)
        if texts is None or block.content is None or normalize_extracted_text(
                " ".join(t.value for t in texts)).text != block.content:
            walks.append(None)
            continue
        walks.append((block, [t.value for t in texts]))
        for index, text in enumerate(texts):
            owner[id(text)] = (position, index)
    rows: list[tuple] = []
    # Every `continue` below drops a figure. A dropped figure fails closed in the notes scale rule (report_scale N1):
    # its number then maps to no row, and N1 refuses a passage holding a number that maps to no row unless that number
    # is clearly not money (its own percent sign or scale word, a year, after a month name or reference word, a page
    # number line, a table label cell).
    for node in nodes:
        if node.tag != "ix:nonfraction" or (node.attrs.get("xsi:nil") or "").strip().casefold() == "true":
            continue
        chain = [node, *_ancestors(node)]
        if any(n.excluded or n.tag in {"ix:hidden", "ix:exclude"} for n in chain):
            continue
        if any(n.tag == "ix:nonfraction" for n in chain[1:]):
            continue  # a nested figure is read with its outermost figure
        texts = list(_text_nodes(node))
        text = normalize_extracted_text(" ".join(t.value for t in texts)).text
        if not text:
            continue
        try:
            scale = int(node.attrs.get("scale") or "0")
        except ValueError:
            continue
        unit = units.get(node.attrs.get("unitref"), "other")
        nested = [d for d in _descendants(node) if d.tag == "ix:nonfraction"]
        if any(normalize_extracted_text(" ".join(t.value for t in _text_nodes(d))).text != text
               or (d.attrs.get("scale") or "0").strip() != str(scale)
               or units.get(d.attrs.get("unitref"), "other") != unit for d in nested):
            continue
        places = {owner.get(id(t)) for t in texts}
        if None in places or len({p[0] for p in places}) != 1:
            continue  # outside every rebuilt block, or across two blocks
        position = next(iter(places))[0]
        indexes = sorted(p[1] for p in places)
        if indexes != list(range(indexes[0], indexes[-1] + 1)):
            continue
        block, values = walks[position]
        before = normalize_extracted_text(" ".join(values[:indexes[0]])).text
        start = len(before) + (1 if before else 0)
        if block.content[start:start + len(text)] != text:
            continue
        rows.append((block.block_id, len(block.content[:start].encode("utf-8")), text, scale, unit))
    counts: dict[tuple[str, int], int] = {}
    for row in rows:
        counts[row[:2]] = counts.get(row[:2], 0) + 1
    return tuple(row for row in rows if counts[row[:2]] == 1)


def _block_texts(block: StructuralBlockV1, by_path: dict[tuple[int, ...], _Node]) -> list[_Text] | None:
    """The text nodes whose values, joined by a space and normalised, made the block's content."""
    node = by_path.get(block.source_location.element_path)
    if node is None:
        return None
    if block.source_location.tag == "#text":
        texts = [child for child in node.children if isinstance(child, _Text)]
        ordinal = block.source_location.text_node_ordinal
        return [texts[ordinal]] if ordinal is not None and ordinal < len(texts) else None
    return list(_text_nodes(node, skip_nested_tables=block.kind in {"table_header_cell", "table_data_cell"}))


def _text_nodes(node: _Node, *, skip_nested_tables: bool = False):
    """``_text_values`` as text nodes."""
    for child in node.children:
        if isinstance(child, _Text):
            yield child
        elif not child.excluded and not (skip_nested_tables and child.tag == "table"):
            yield from _text_nodes(child, skip_nested_tables=skip_nested_tables)


def _unit_class(unit: _Node) -> str:
    def measures(root: _Node) -> list[str]:
        return [_normalized_text(d) for d in _descendants(root) if d.tag == "xbrli:measure"]
    divide = next((d for d in _descendants(unit) if d.tag == "xbrli:divide"), None)
    if divide is not None:
        parts = {d.tag: measures(d) for d in _descendants(divide)
                 if d.tag in {"xbrli:unitnumerator", "xbrli:unitdenominator"}}
        usd_per_share = parts == {"xbrli:unitnumerator": ["iso4217:USD"], "xbrli:unitdenominator": ["xbrli:shares"]}
        return "USD/share" if usd_per_share else "other"
    return {("iso4217:USD",): "USD", ("xbrli:shares",): "shares", ("xbrli:pure",): "pure",
            ("utr:D",): "day"}.get(tuple(measures(unit)), "other")


def validate_xbrl_figures(rows: object, document: SecStructuralDocumentV1) -> tuple[tuple, ...]:
    """#1571: shape check of retained figures: a list of ``[block_id, start_utf8, text, scale, unit_class]`` whose
    block exists and whose content holds ``text`` at ``start_utf8``, one figure per block offset, an integer scale and
    a known unit class. Anything else raises ValueError."""
    if type(rows) not in {list, tuple}:
        raise ValueError("xbrl_figures_invalid")
    contents = {b.block_id: b.content.encode("utf-8") for b in document.blocks if b.content is not None}
    result: list[tuple] = []
    seen: set[tuple[str, int]] = set()
    for row in rows:
        if type(row) not in {list, tuple} or len(row) != 5:
            raise ValueError("xbrl_figures_invalid")
        block_id, start, text, scale, unit = row
        if (type(block_id) is not str or block_id not in contents or type(start) is not int or start < 0
                or type(text) is not str or not text or type(scale) is not int
                or unit not in XBRL_FIGURE_UNIT_CLASSES or (block_id, start) in seen
                or contents[block_id][start:start + len(text.encode("utf-8"))] != text.encode("utf-8")):
            raise ValueError("xbrl_figures_invalid")
        seen.add((block_id, start))
        result.append((block_id, start, text, scale, unit))
    return tuple(result)


def _financial_start(document: SecStructuralDocumentV1, first: int) -> int:
    """v16 (#1545): where an annual's financial part starts, given its first financially tagged block."""
    titles = _report_titles(document, first)
    start = first
    for index in reversed(titles):
        if start - index <= _ANNUAL_WINDOW:
            start = index
    paragraphs = [i for i in titles if document.blocks[i].kind in {"heading", "paragraph"}]
    return min([start, *paragraphs])


def _report_titles(document: SecStructuralDocumentV1, before: int) -> list[int]:
    """Positions before ``before`` of title lines naming the auditor's report (PCAOB AS 3101) or management's report
    on internal control (Item 308(a)): a heading, paragraph or table cell under 160 characters that does not end in a
    page number. Contents paths are not skipped."""
    result = []
    for index, block in enumerate(document.blocks[:before]):
        if block.kind not in {"heading", "paragraph", "table_data_cell", "table_header_cell"}:
            continue
        text = " ".join((block.content or "").split())
        if len(text) >= 160 or re.search(r"\s\d{1,3}$", text):
            continue
        text = text.replace("\u2019", "'")
        if _AUDITOR_TITLE.match(text) or _MANAGEMENT_TITLE.match(text):
            result.append(index)
    return result


def validate_xbrl_tagged_ranges(ranges: object, document: SecStructuralDocumentV1) -> tuple[tuple[int, int], ...]:
    """Shape check of retained ranges: pairs of ints, each start <= end, sorted, disjoint and non-adjacent, inside the
    document's blocks. Anything else raises ValueError."""
    if type(ranges) not in {list, tuple}:
        raise ValueError("xbrl_tagged_ranges_invalid")
    result: list[tuple[int, int]] = []
    for item in ranges:
        if (type(item) not in {list, tuple} or len(item) != 2 or any(type(v) is not int for v in item)
                or not 0 <= item[0] <= item[1] < len(document.blocks)
                or (result and item[0] <= result[-1][1] + 1)):
            raise ValueError("xbrl_tagged_ranges_invalid")
        result.append((item[0], item[1]))
    return tuple(result)
