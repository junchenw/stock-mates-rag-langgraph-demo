from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from enum import StrEnum
from html.parser import HTMLParser
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stock_mates.data.schemas import SecFiling
from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_index import (
    DocumentIndexCode,
    DocumentIndexError,
    ParsedDocumentSection,
    ParsedSectionBoundary,
    build_parsed_document_section,
    normalize_extracted_text,
)
from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.documents import DocumentSnapshot, verify_document_snapshot


SEC_8K_PARSER_PROFILE = "sec-8-k-event.v1"
SEC_8KA_PARSER_PROFILE = "sec-8-k-a-event.v1"
SEC_8K_PARSER_VERSION = "sec-8-k-html-structure.v1"
SEC_8K_ALLOWED_EXHIBIT_TYPES = frozenset({"EX-99.1", "EX-99.2"})
_ACCESSION_RE = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_FILENAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}")
_ITEM_HEADING_RE = re.compile(r"^item\s+([1-9]\.[0-9]{2})(?:\s*[.:-])?\s*(.*)$", re.I)
_SEC_8K_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)


class Sec8KTaxonomyItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    item_number: str
    official_caption: str
    section_number: int
    category_caption: str
    content_extraction_supported: bool = True
    special_heading_behavior: bool = False


class Sec8KTaxonomy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    taxonomy_id: Literal["sec-form-8-k-items"] = "sec-form-8-k-items"
    taxonomy_version: Literal["sec-form-8-k-items.v1"] = "sec-form-8-k-items.v1"
    source_form_revision: Literal["SEC 873 (02-25)"] = "SEC 873 (02-25)"
    items: tuple[Sec8KTaxonomyItem, ...]


_TAXONOMY_ROWS = (
    ("1.01", "Entry into a Material Definitive Agreement", 1, "Registrant's Business and Operations", True),
    ("1.02", "Termination of a Material Definitive Agreement", 1, "Registrant's Business and Operations", False),
    ("1.03", "Bankruptcy or Receivership", 1, "Registrant's Business and Operations", False),
    ("1.04", "Mine Safety - Reporting of Shutdowns and Patterns of Violations", 1, "Registrant's Business and Operations", False),
    ("1.05", "Material Cybersecurity Incidents", 1, "Registrant's Business and Operations", False),
    ("2.01", "Completion of Acquisition or Disposition of Assets", 2, "Financial Information", False),
    ("2.02", "Results of Operations and Financial Condition", 2, "Financial Information", False),
    ("2.03", "Creation of a Direct Financial Obligation or an Obligation under an Off-Balance Sheet Arrangement", 2, "Financial Information", False),
    ("2.04", "Triggering Events That Accelerate or Increase a Direct Financial Obligation or an Obligation under an Off-Balance Sheet Arrangement", 2, "Financial Information", False),
    ("2.05", "Costs Associated with Exit or Disposal Activities", 2, "Financial Information", False),
    ("2.06", "Material Impairments", 2, "Financial Information", False),
    ("3.01", "Notice of Delisting or Failure to Satisfy a Continued Listing Rule or Standard; Transfer of Listing", 3, "Securities and Trading Markets", False),
    ("3.02", "Unregistered Sales of Equity Securities", 3, "Securities and Trading Markets", False),
    ("3.03", "Material Modification to Rights of Security Holders", 3, "Securities and Trading Markets", False),
    ("4.01", "Changes in Registrant's Certifying Accountant", 4, "Matters Related to Accountants and Financial Statements", False),
    ("4.02", "Non-Reliance on Previously Issued Financial Statements or a Related Audit Report or Completed Interim Review", 4, "Matters Related to Accountants and Financial Statements", False),
    ("5.01", "Changes in Control of Registrant", 5, "Corporate Governance and Management", False),
    ("5.02", "Departure of Directors or Certain Officers; Election of Directors; Appointment of Certain Officers; Compensatory Arrangements of Certain Officers", 5, "Corporate Governance and Management", False),
    ("5.03", "Amendments to Articles of Incorporation or Bylaws; Change in Fiscal Year", 5, "Corporate Governance and Management", False),
    ("5.04", "Temporary Suspension of Trading Under Registrant's Employee Benefit Plans", 5, "Corporate Governance and Management", False),
    ("5.05", "Amendments to the Registrant's Code of Ethics, or Waiver of a Provision of the Code of Ethics", 5, "Corporate Governance and Management", False),
    ("5.06", "Change in Shell Company Status", 5, "Corporate Governance and Management", False),
    ("5.07", "Submission of Matters to a Vote of Security Holders", 5, "Corporate Governance and Management", False),
    ("5.08", "Shareholder Director Nominations", 5, "Corporate Governance and Management", False),
    ("6.01", "ABS Informational and Computational Material", 6, "Asset-Backed Securities", False),
    ("6.02", "Change of Servicer or Trustee", 6, "Asset-Backed Securities", False),
    ("6.03", "Change in Credit Enhancement or Other External Support", 6, "Asset-Backed Securities", False),
    ("6.04", "Failure to Make a Required Distribution", 6, "Asset-Backed Securities", False),
    ("6.05", "Securities Act Updating Disclosure", 6, "Asset-Backed Securities", False),
    ("7.01", "Regulation FD Disclosure", 7, "Regulation FD", False),
    ("8.01", "Other Events", 8, "Other Events", False),
    ("9.01", "Financial Statements and Exhibits", 9, "Financial Statements and Exhibits", False),
)
SEC_8K_TAXONOMY = Sec8KTaxonomy(
    items=tuple(
        Sec8KTaxonomyItem(
            item_number=number,
            official_caption=caption,
            section_number=section,
            category_caption=category,
            special_heading_behavior=special,
        )
        for number, caption, section, category, special in _TAXONOMY_ROWS
    )
)
_TAXONOMY_BY_NUMBER = {item.item_number: item for item in SEC_8K_TAXONOMY.items}


class Sec8KHtmlBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ordinal: int
    tag: str
    text: str


class _Sec8KStructureParser(HTMLParser):
    _block_tags = frozenset({"p", "div", "td", "th", "li", "h1", "h2", "h3", "h4", "h5", "h6"})
    _ignored_tags = frozenset({"script", "style", "noscript", "nav"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []
        self.hidden_depth = 0
        self.captures: list[dict[str, object]] = []
        self.blocks: list[Sec8KHtmlBlock] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _SEC_8K_VOID_TAGS:
            if tag == "br" and self.captures and self.hidden_depth == 0:
                self.captures[-1]["text"].append(" ")
            return
        values = {key.lower(): value for key, value in attrs}
        style = re.sub(r"\s+", "", (values.get("style") or "").lower())
        hidden = tag in self._ignored_tags or "hidden" in values or (values.get("aria-hidden") or "").lower() == "true" or "display:none" in style or "visibility:hidden" in style
        self.stack.append((tag, hidden))
        if hidden:
            self.hidden_depth += 1
        if self.hidden_depth == 0 and (tag in self._block_tags or (tag == "span" and not self.captures)):
            if self.captures:
                self.captures[-1]["has_child"] = True
            self.captures.append(
                {"tag": tag, "depth": len(self.stack), "text": [], "has_child": False}
            )

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        self.handle_starttag(tag, attrs)
        if tag not in _SEC_8K_VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.captures and self.captures[-1]["depth"] == len(self.stack) and tag == self.captures[-1]["tag"]:
            capture = self.captures.pop()
            value = normalize_extracted_text("".join(capture["text"])).text
            if value and not capture["has_child"]:
                self.blocks.append(Sec8KHtmlBlock(ordinal=len(self.blocks), tag=tag, text=value))
        if not self.stack:
            raise ValueError("malformed")
        open_tag, hidden = self.stack.pop()
        if open_tag != tag:
            raise ValueError("malformed")
        if hidden:
            self.hidden_depth -= 1

    def handle_data(self, data):
        if self.hidden_depth == 0 and self.captures:
            self.captures[-1]["text"].append(data)


def scan_sec_8k_html_structure(content: str) -> tuple[Sec8KHtmlBlock, ...]:
    parser = _Sec8KStructureParser()
    try:
        parser.feed(content)
        parser.close()
    except Exception:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT) from None
    if parser.stack or parser.captures:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    return tuple(parser.blocks)


class Sec8KItemStatus(StrEnum):
    EXTRACTED = "extracted"
    MISSING_HEADING = "missing_heading"
    AMBIGUOUS_HEADING = "ambiguous_heading"
    MALFORMED_SECTION = "malformed_section"


class Sec8KItemOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    item_number: str
    official_caption: str
    category_caption: str
    status: Sec8KItemStatus
    section: ParsedDocumentSection | None = None


class Sec8KDeclaration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["sec-8-k-declaration.v1"] = "sec-8-k-declaration.v1"
    source: Literal["sec-submissions"] = "sec-submissions"
    accession: str
    form: Literal["8-K", "8-K/A"]
    item_numbers: tuple[str, ...]
    declaration_digest: str


def build_sec_8k_declaration(filing: SecFiling, *, items: str) -> Sec8KDeclaration:
    item_numbers = tuple(part.strip() for part in items.split(",") if part.strip())
    if (
        filing.form_type not in {"8-K", "8-K/A"}
        or not _ACCESSION_RE.fullmatch(filing.accession_number)
        or not item_numbers
        or len(set(item_numbers)) != len(item_numbers)
        or any(item not in _TAXONOMY_BY_NUMBER for item in item_numbers)
    ):
        raise ValueError("SEC-declared 8-K items are invalid.")
    values = {
        "schema_version": "sec-8-k-declaration.v1",
        "source": "sec-submissions",
        "accession": filing.accession_number,
        "form": filing.form_type,
        "item_numbers": item_numbers,
    }
    return Sec8KDeclaration(
        **values,
        declaration_digest=_digest("sec-8-k-declaration.v1", values),
    )


class Sec8KParseResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    snapshot_id: str
    snapshot_digest: str
    parser_profile: Literal["sec-8-k-event.v1", "sec-8-k-a-event.v1"]
    parser_version: Literal["sec-8-k-html-structure.v1"] = SEC_8K_PARSER_VERSION
    outcomes: tuple[Sec8KItemOutcome, ...]


def parse_sec_8k_events(
    snapshot: DocumentSnapshot, *, declaration: Sec8KDeclaration
) -> Sec8KParseResult:
    verify_document_snapshot(snapshot)
    if snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED:
        raise DocumentIndexError(DocumentIndexCode.POLICY_BLOCKED)
    if snapshot.media_type != "text/html":
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE)
    expected_form_id = declaration.form.lower()
    if (
        snapshot.source_version_id != declaration.accession
        or f":{declaration.accession}:{expected_form_id}:primary" not in snapshot.document_id
    ):
        raise ValueError("SEC-declared item identity disagrees with the snapshot.")
    declared_item_numbers = declaration.item_numbers
    blocks = scan_sec_8k_html_structure(snapshot.content)
    headings: dict[str, list[int]] = {item: [] for item in declared_item_numbers}
    all_heading_ordinals: list[int] = []
    for block in blocks:
        match = _ITEM_HEADING_RE.fullmatch(block.text)
        if match and match.group(1) in _TAXONOMY_BY_NUMBER:
            all_heading_ordinals.append(block.ordinal)
            if match.group(1) in headings:
                headings[match.group(1)].append(block.ordinal)
    parser_profile = (
        SEC_8KA_PARSER_PROFILE
        if ":8-k/a:primary" in snapshot.document_id or ":8-k-a:primary" in snapshot.document_id
        else SEC_8K_PARSER_PROFILE
    )
    outcomes = []
    for item_number in declared_item_numbers:
        taxonomy = _TAXONOMY_BY_NUMBER[item_number]
        matches = headings[item_number]
        if not matches:
            status, section = Sec8KItemStatus.MISSING_HEADING, None
        elif len(matches) > 1:
            status, section = Sec8KItemStatus.AMBIGUOUS_HEADING, None
        else:
            start = matches[0]
            end = next((ordinal for ordinal in all_heading_ordinals if ordinal > start), len(blocks))
            paragraphs = tuple(block.text for block in blocks[start + 1 : end])
            if not paragraphs:
                status, section = Sec8KItemStatus.MALFORMED_SECTION, None
            else:
                section = build_parsed_document_section(
                    snapshot_id=snapshot.snapshot_id,
                    snapshot_digest=snapshot.snapshot_digest,
                    parser_profile=parser_profile,
                    parser_version=SEC_8K_PARSER_VERSION,
                    section_key=f"item_{item_number.replace('.', '_')}",
                    heading=blocks[start].text,
                    paragraphs=paragraphs,
                    start_boundary=ParsedSectionBoundary(heading=blocks[start].text, block_ordinal=start),
                    end_boundary=ParsedSectionBoundary(heading=blocks[end].text if end < len(blocks) else "[end-of-document]", block_ordinal=end),
                )
                status = Sec8KItemStatus.EXTRACTED
        outcomes.append(Sec8KItemOutcome(item_number=item_number, official_caption=taxonomy.official_caption, category_caption=taxonomy.category_caption, status=status, section=section))
    return Sec8KParseResult(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        parser_profile=parser_profile,
        outcomes=tuple(outcomes),
    )


def parse_sec_8k_html_exhibit(
    snapshot: DocumentSnapshot, *, exhibit_type: str
) -> ParsedDocumentSection:
    verify_document_snapshot(snapshot)
    if exhibit_type not in SEC_8K_ALLOWED_EXHIBIT_TYPES:
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_PROFILE)
    if snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED:
        raise DocumentIndexError(DocumentIndexCode.POLICY_BLOCKED)
    if snapshot.media_type != "text/html":
        raise DocumentIndexError(DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE)
    expected_suffix = f":exhibit:{exhibit_type.lower()}"
    if not snapshot.document_id.endswith(expected_suffix):
        raise DocumentIndexError(DocumentIndexCode.INTEGRITY_FAILED)
    blocks = scan_sec_8k_html_structure(snapshot.content)
    paragraphs = tuple(block.text for block in blocks)
    if not paragraphs:
        raise DocumentIndexError(DocumentIndexCode.MALFORMED_INPUT)
    section_key = f"exhibit_{exhibit_type.lower().replace('-', '').replace('.', '_')}"
    return build_parsed_document_section(
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.snapshot_digest,
        parser_profile=(
            SEC_8KA_PARSER_PROFILE
            if ":8-k/a:" in snapshot.document_id or ":8-k-a:" in snapshot.document_id
            else SEC_8K_PARSER_PROFILE
        ),
        parser_version=SEC_8K_PARSER_VERSION,
        section_key=section_key,
        heading=exhibit_type,
        paragraphs=paragraphs,
        start_boundary=ParsedSectionBoundary(heading=exhibit_type, block_ordinal=0),
        end_boundary=ParsedSectionBoundary(
            heading="[end-of-document]", block_ordinal=len(blocks)
        ),
    )


class SecAccessionDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    sequence: str
    filename: str
    document_type: str

    @field_validator("filename")
    @classmethod
    def _filename(cls, value: str) -> str:
        if not _FILENAME_RE.fullmatch(value):
            raise ValueError("invalid SEC document filename")
        return value


class SecAccessionManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["sec-accession-manifest.v1"] = "sec-accession-manifest.v1"
    accession: str
    documents: tuple[SecAccessionDocument, ...]

    def require_exhibit(self, exhibit_type: str) -> SecAccessionDocument:
        if exhibit_type not in SEC_8K_ALLOWED_EXHIBIT_TYPES:
            raise ValueError("unsupported exhibit type")
        matches = [item for item in self.documents if item.document_type == exhibit_type]
        if len(matches) != 1:
            raise ValueError("exhibit manifest identity is not unique")
        return matches[0]


def build_sec_accession_manifest(*, accession: str, documents: tuple[dict[str, str], ...]) -> SecAccessionManifest:
    if not _ACCESSION_RE.fullmatch(accession):
        raise ValueError("invalid accession")
    parsed = tuple(SecAccessionDocument(**item) for item in documents)
    identities = [(item.document_type, item.filename) for item in parsed]
    if len(set(identities)) != len(identities):
        raise ValueError("duplicate manifest identity")
    for exhibit_type in SEC_8K_ALLOWED_EXHIBIT_TYPES:
        if sum(item.document_type == exhibit_type for item in parsed) > 1:
            raise ValueError("duplicate allowlisted exhibit type")
    return SecAccessionManifest(accession=accession, documents=parsed)


class _SecTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, str | None]]] = []
        self._row: list[tuple[str, str | None]] | None = None
        self._cell_text: list[str] | None = None
        self._cell_href: str | None = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        values = {key.lower(): value for key, value in attrs}
        if tag == "tr":
            if self._row is not None:
                raise ValueError("nested row")
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            if self._cell_text is not None:
                raise ValueError("nested cell")
            self._cell_text, self._cell_href = [], None
        elif tag == "a" and self._cell_text is not None:
            if self._cell_href is not None:
                raise ValueError("multiple links in cell")
            self._cell_href = values.get("href")

    def handle_data(self, data):
        if self._cell_text is not None:
            self._cell_text.append(data)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"td", "th"} and self._cell_text is not None:
            text = normalize_extracted_text("".join(self._cell_text)).text
            self._row.append((text, self._cell_href))
            self._cell_text, self._cell_href = None, None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None


def _table_rows(content: str) -> tuple[tuple[tuple[str, str | None], ...], ...]:
    parser = _SecTableParser()
    try:
        parser.feed(content)
        parser.close()
    except Exception:
        raise ValueError("SEC document table is malformed.") from None
    if parser._row is not None or parser._cell_text is not None:
        raise ValueError("SEC document table is malformed.")
    return tuple(tuple(row) for row in parser.rows)


def parse_sec_filing_detail_manifest(content: str, *, accession: str) -> SecAccessionManifest:
    documents: list[dict[str, str]] = []
    for row in _table_rows(content):
        if len(row) < 4 or row[0][0].casefold() == "seq":
            continue
        sequence, filename, document_type = row[0][0], row[2][0], row[3][0].upper()
        href = row[2][1]
        if not sequence and not document_type:
            continue
        try:
            href_filename = _sec_href_filename(href, accession) if href is not None else None
        except ValueError:
            raise ValueError("SEC filing-detail manifest is invalid.") from None
        if (
            href_filename is not None
            and urlparse(href).path == "/ix"
            and filename == f"{href_filename} iXBRL"
        ):
            filename = href_filename
        if (
            not sequence
            or not filename
            or href is None
            or href_filename != filename
            or not document_type
        ):
            raise ValueError("SEC filing-detail manifest is invalid.")
        documents.append(
            {"sequence": sequence, "filename": filename, "document_type": document_type}
        )
    if not documents:
        raise ValueError("SEC filing-detail manifest is empty.")
    return build_sec_accession_manifest(accession=accession, documents=tuple(documents))


def validate_sec_8k_exhibit_reference(
    primary_snapshot: DocumentSnapshot,
    manifest: SecAccessionManifest,
    exhibit_type: str,
) -> SecAccessionDocument:
    document = manifest.require_exhibit(exhibit_type)
    if not any(
        re.match(r"^item\s+9\.01\b", block.text, re.IGNORECASE)
        for block in scan_sec_8k_html_structure(primary_snapshot.content)
    ):
        raise ValueError("Primary filing does not disclose Item 9.01.")
    matches: list[str] = []
    for row in _table_rows(primary_snapshot.content):
        texts = {text.upper() for text, _ in row}
        if exhibit_type not in texts:
            continue
        hrefs = [href for _, href in row if href is not None]
        if len(hrefs) != 1:
            raise ValueError("Primary exhibit reference is ambiguous.")
        href = hrefs[0]
        try:
            href_filename = _sec_href_filename(href, manifest.accession)
        except ValueError:
            raise ValueError("Primary exhibit reference is unsafe.")
        matches.append(href_filename)
    if matches != [document.filename]:
        raise ValueError("Primary exhibit reference disagrees with the manifest.")
    return document


def _sec_href_filename(href: str, accession: str) -> str:
    if "%" in href or "\\" in href:
        raise ValueError("unsafe SEC link")
    parsed = urlparse(href)
    if parsed.fragment or parsed.params:
        raise ValueError("unsafe SEC link")
    if parsed.scheme and parsed.scheme != "https":
        raise ValueError("unsafe SEC link")
    if parsed.netloc and parsed.netloc.lower() != "www.sec.gov":
        raise ValueError("unsafe SEC link")
    if parsed.path == "/ix":
        if not parsed.query.startswith("doc=") or "&" in parsed.query:
            raise ValueError("unsafe SEC link")
        path = parsed.query.removeprefix("doc=")
        if not path.startswith("/Archives/edgar/data/"):
            raise ValueError("unsafe SEC link")
    else:
        if parsed.query:
            raise ValueError("unsafe SEC link")
        path = parsed.path
    if "/" not in path:
        filename = path
    else:
        parts = path.split("/")
        if (
            len(parts) < 7
            or parts[1:4] != ["Archives", "edgar", "data"]
            or parts[-2] != accession.replace("-", "")
        ):
            raise ValueError("cross-accession SEC link")
        filename = parts[-1]
    if not _FILENAME_RE.fullmatch(filename):
        raise ValueError("unsafe SEC filename")
    return filename


class Sec8KEventTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    target_kind: Literal["item"] = "item"
    item_number: str

    @field_validator("item_number")
    @classmethod
    def _supported_item(cls, value: str) -> str:
        if value not in _TAXONOMY_BY_NUMBER:
            raise ValueError("unsupported item")
        return value


class Sec8KExhibitTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    target_kind: Literal["exhibit"] = "exhibit"
    exhibit_type: str

    @field_validator("exhibit_type")
    @classmethod
    def _supported_exhibit(cls, value: str) -> str:
        if value not in SEC_8K_ALLOWED_EXHIBIT_TYPES:
            raise ValueError("unsupported exhibit")
        return value


Sec8KTarget = Annotated[Sec8KEventTarget | Sec8KExhibitTarget, Field(discriminator="target_kind")]


class Sec8KRetrievalQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["sec-8-k-retrieval-query.v1"] = "sec-8-k-retrieval-query.v1"
    symbol: str
    cik: str
    form_scope: tuple[Literal["8-K", "8-K/A"], ...]
    acceptance_at_lte: str
    accession: str | None = None
    target: Sec8KTarget
    query_text: str = "event disclosure"

    @field_validator("symbol")
    @classmethod
    def _symbol(cls, value):
        value = value.strip().upper()
        if not value:
            raise ValueError("symbol required")
        return value

    @field_validator("cik", mode="before")
    @classmethod
    def _cik(cls, value):
        value = str(value).strip()
        if not value.isdigit() or int(value) == 0 or len(value) > 10:
            raise ValueError("invalid CIK")
        return value.zfill(10)

    @field_validator("form_scope")
    @classmethod
    def _scope(cls, value):
        if not value or len(set(value)) != len(value):
            raise ValueError("form scope must be unique")
        return value

    @field_validator("acceptance_at_lte")
    @classmethod
    def _time(cls, value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required")
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    @field_validator("accession")
    @classmethod
    def _accession(cls, value):
        if value is not None and not _ACCESSION_RE.fullmatch(value):
            raise ValueError("invalid accession")
        return value

    def document_query(self) -> DocumentRetrievalQuery:
        section = f"item_{self.target.item_number.replace('.', '_')}" if isinstance(self.target, Sec8KEventTarget) else f"exhibit_{self.target.exhibit_type.lower().replace('-', '').replace('.', '_')}"
        document_kind = (
            "primary"
            if isinstance(self.target, Sec8KEventTarget)
            else f"exhibit:{self.target.exhibit_type.lower()}"
        )
        document_ids = () if self.accession is None else tuple(
            f"sec-edgar:{self.cik}:{self.accession}:{form.lower()}:{document_kind}"
            for form in self.form_scope
        )
        parser_profiles = tuple(
            profile
            for form, profile in (
                ("8-K/A", SEC_8KA_PARSER_PROFILE),
                ("8-K", SEC_8K_PARSER_PROFILE),
            )
            if form in self.form_scope
        )
        return DocumentRetrievalQuery(query_text=self.query_text, source_ids=("sec-edgar",), subject_type="cik", subject_id=self.cik, document_ids=document_ids, section_keys=(section,), parser_profiles=parser_profiles, published_at_lte=self.acceptance_at_lte)


class Sec8KEventRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["sec-8-k-event-record.v1"] = "sec-8-k-event-record.v1"
    record_id: str
    snapshot_id: str
    snapshot_digest: str
    cik: str
    accession: str
    form: Literal["8-K", "8-K/A"]
    original_accession: str | None = None
    filing_date: str
    report_date: str
    event_date: str
    acceptance_time: str
    capture_time: str
    symbol_alias: str | None = None
    outcomes: tuple[Sec8KItemOutcome, ...]
    record_digest: str


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(f"{domain}\0{payload}".encode()).hexdigest()
