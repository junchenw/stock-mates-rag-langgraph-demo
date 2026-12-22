from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from enum import StrEnum
from types import MappingProxyType
from typing import Literal
import xml.etree.ElementTree as ET

from pydantic import BaseModel, ConfigDict

from stock_mates.data.schemas import SecFiling
from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus
from stock_mates.retrieval.documents import (
    MAX_DOCUMENT_UTF8_BYTES,
    DocumentIntegrityCode,
    DocumentIntegrityError,
    DocumentSnapshot,
    verify_document_snapshot,
)


SEC_PRIMARY_FILING_ADMISSION_REGISTRY = MappingProxyType(
    {
        "10-K": ("text/html", "text/plain"),
        "10-K/A": ("text/html", "text/plain"),
        "10-Q": ("text/html", "text/plain"),
        "10-Q/A": ("text/html", "text/plain"),
        "8-K": ("text/html", "text/plain"),
        "8-K/A": ("text/html", "text/plain"),
        "DEF 14A": ("text/html", "text/plain"),
    }
)
SUPPORTED_SEC_PRIMARY_MEDIA_TYPES = frozenset({"text/html", "text/plain"})

_ACCESSION_RE = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_PRIMARY_DOCUMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}")
_SEC_POLICY_ID = "sec-edgar.public-data"
_SEC_ARCHIVE_URL = (
    "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
)


class SecPrimaryFilingMetadataCode(StrEnum):
    SNAPSHOT_NOT_FOUND = "snapshot_not_found"
    DUPLICATE_METADATA = "duplicate_metadata"
    UNKNOWN_VERSION = "unknown_version"
    INVALID_IDENTITY = "invalid_identity"
    UNSUPPORTED_FORM = "unsupported_form"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    SNAPSHOT_MISMATCH = "snapshot_mismatch"
    SOURCE_URL_MISMATCH = "source_url_mismatch"
    ACCEPTANCE_TIME_MISMATCH = "acceptance_time_mismatch"
    DIGEST_MISMATCH = "digest_mismatch"
    POLICY_BLOCKED = "policy_blocked"
    STORAGE_FAILURE = "storage_failure"


_ERROR_MESSAGES = {
    SecPrimaryFilingMetadataCode.SNAPSHOT_NOT_FOUND: (
        "SEC primary filing snapshot was not found."
    ),
    SecPrimaryFilingMetadataCode.DUPLICATE_METADATA: (
        "SEC primary filing metadata already exists."
    ),
    SecPrimaryFilingMetadataCode.UNKNOWN_VERSION: (
        "SEC primary filing metadata version is unsupported."
    ),
    SecPrimaryFilingMetadataCode.INVALID_IDENTITY: (
        "SEC primary filing identity is invalid."
    ),
    SecPrimaryFilingMetadataCode.UNSUPPORTED_FORM: (
        "SEC primary filing form is unsupported."
    ),
    SecPrimaryFilingMetadataCode.UNSUPPORTED_MEDIA_TYPE: (
        "SEC primary filing media type is unsupported."
    ),
    SecPrimaryFilingMetadataCode.SNAPSHOT_MISMATCH: (
        "SEC primary filing snapshot identity does not match."
    ),
    SecPrimaryFilingMetadataCode.SOURCE_URL_MISMATCH: (
        "SEC primary filing source URL does not match."
    ),
    SecPrimaryFilingMetadataCode.ACCEPTANCE_TIME_MISMATCH: (
        "SEC primary filing acceptance time does not match."
    ),
    SecPrimaryFilingMetadataCode.DIGEST_MISMATCH: (
        "SEC primary filing metadata integrity verification failed."
    ),
    SecPrimaryFilingMetadataCode.POLICY_BLOCKED: (
        "SEC primary filing metadata is not permitted by source policy."
    ),
    SecPrimaryFilingMetadataCode.STORAGE_FAILURE: (
        "SEC primary filing metadata storage failed."
    ),
}


class SecPrimaryFilingMetadataError(Exception):
    def __init__(self, code: SecPrimaryFilingMetadataCode) -> None:
        self.code = code
        super().__init__(_ERROR_MESSAGES[code])


class SecPrimaryFilingMetadataV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["sec-primary-filing-metadata.v2"] = (
        "sec-primary-filing-metadata.v2"
    )
    metadata_id: str
    snapshot_id: str
    snapshot_digest: str
    cik: str
    accession: str
    form: Literal["10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A", "DEF 14A"]
    filing_date: str
    report_date: str | None = None
    acceptance_time: str
    primary_document: str
    media_type: Literal["text/html", "text/plain"]
    metadata_digest: str


def build_sec_primary_filing_metadata(
    *, snapshot: DocumentSnapshot, filing: SecFiling
) -> SecPrimaryFilingMetadataV2:
    _verify_supported_media_type(snapshot.media_type)
    _verify_snapshot_integrity(snapshot)
    try:
        filing = SecFiling.model_validate(filing.model_dump())
    except Exception:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.INVALID_IDENTITY
        ) from None
    _verify_supported_form(filing.form_type)
    _verify_filing_identity(filing)
    _verify_snapshot_policy(snapshot)

    acceptance_time = _canonical_utc(filing.acceptance_datetime)
    expected_document_id = (
        f"sec-edgar:{filing.cik}:{filing.accession_number}:"
        f"{filing.form_type.lower()}:primary"
    )
    if (
        snapshot.source_id != "sec-edgar"
        or snapshot.subject_type != "cik"
        or snapshot.subject_id != filing.cik
        or snapshot.document_id != expected_document_id
        or snapshot.source_version_id != filing.accession_number
    ):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.SNAPSHOT_MISMATCH
        )
    if snapshot.published_at != acceptance_time:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.ACCEPTANCE_TIME_MISMATCH
        )
    if snapshot.source_url != _canonical_archive_url(filing):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.SOURCE_URL_MISMATCH
        )

    values = {
        "schema_version": "sec-primary-filing-metadata.v2",
        "metadata_id": snapshot.snapshot_id,
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_digest": snapshot.snapshot_digest,
        "cik": filing.cik,
        "accession": filing.accession_number,
        "form": filing.form_type,
        "filing_date": filing.filing_date.isoformat(),
        "report_date": (
            filing.report_date.isoformat() if filing.report_date is not None else None
        ),
        "acceptance_time": acceptance_time,
        "primary_document": filing.primary_document,
        "media_type": snapshot.media_type,
    }
    metadata = SecPrimaryFilingMetadataV2(
        **values,
        metadata_digest=_digest("sec-primary-filing-metadata.v2", values),
    )
    verify_sec_primary_filing_metadata(metadata)
    verify_sec_primary_filing_snapshot_binding(metadata, snapshot)
    return metadata


def verify_sec_primary_filing_metadata(metadata: SecPrimaryFilingMetadataV2) -> None:
    if metadata.schema_version != "sec-primary-filing-metadata.v2":
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.UNKNOWN_VERSION
        )
    _verify_supported_form(metadata.form)
    _verify_supported_media_type(metadata.media_type)
    if (
        metadata.metadata_id != metadata.snapshot_id
        or not re.fullmatch(r"[0-9a-f]{64}", metadata.metadata_id)
        or not re.fullmatch(r"[0-9a-f]{64}", metadata.snapshot_digest)
        or not re.fullmatch(r"[0-9]{10}", metadata.cik)
        or int(metadata.cik) == 0
        or not _ACCESSION_RE.fullmatch(metadata.accession)
        or not _PRIMARY_DOCUMENT_RE.fullmatch(metadata.primary_document)
    ):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.INVALID_IDENTITY
        )
    try:
        date.fromisoformat(metadata.filing_date)
        if metadata.report_date is not None:
            date.fromisoformat(metadata.report_date)
        _verify_canonical_utc(metadata.acceptance_time)
    except Exception:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.INVALID_IDENTITY
        ) from None
    values = metadata.model_dump(mode="json", exclude={"metadata_digest"})
    if metadata.metadata_digest != _digest("sec-primary-filing-metadata.v2", values):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.DIGEST_MISMATCH
        )


def verify_sec_primary_filing_snapshot_binding(
    metadata: SecPrimaryFilingMetadataV2, snapshot: DocumentSnapshot
) -> None:
    verify_sec_primary_filing_metadata(metadata)
    _verify_supported_media_type(snapshot.media_type)
    _verify_snapshot_integrity(snapshot)
    _verify_snapshot_policy(snapshot)
    expected_document_id = (
        f"sec-edgar:{metadata.cik}:{metadata.accession}:"
        f"{metadata.form.lower()}:primary"
    )
    if (
        snapshot.snapshot_id != metadata.snapshot_id
        or snapshot.snapshot_digest != metadata.snapshot_digest
        or snapshot.source_id != "sec-edgar"
        or snapshot.subject_type != "cik"
        or snapshot.subject_id != metadata.cik
        or snapshot.document_id != expected_document_id
        or snapshot.source_version_id != metadata.accession
        or snapshot.media_type != metadata.media_type
    ):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.SNAPSHOT_MISMATCH
        )
    if snapshot.published_at != metadata.acceptance_time:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.ACCEPTANCE_TIME_MISMATCH
        )
    expected_url = canonical_sec_archive_url(
        cik=metadata.cik,
        accession=metadata.accession,
        primary_document=metadata.primary_document,
    )
    if snapshot.source_url != expected_url:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.SOURCE_URL_MISMATCH
        )


def canonical_sec_archive_url(
    *, cik: str, accession: str, primary_document: str
) -> str:
    if (
        not re.fullmatch(r"[0-9]{10}", cik)
        or int(cik) == 0
        or not _ACCESSION_RE.fullmatch(accession)
        or primary_document in {".", ".."}
        or not _PRIMARY_DOCUMENT_RE.fullmatch(primary_document)
    ):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.INVALID_IDENTITY
        )
    return _SEC_ARCHIVE_URL.format(
        cik=str(int(cik)),
        accession=accession.replace("-", ""),
        document=primary_document,
    )


def _verify_filing_identity(filing: SecFiling) -> None:
    if (
        not re.fullmatch(r"[0-9]{10}", filing.cik)
        or int(filing.cik) == 0
        or not _ACCESSION_RE.fullmatch(filing.accession_number)
        or filing.acceptance_datetime is None
        or filing.acceptance_datetime.tzinfo is None
        or filing.primary_document is None
        or filing.primary_document in {".", ".."}
        or not _PRIMARY_DOCUMENT_RE.fullmatch(filing.primary_document)
    ):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.INVALID_IDENTITY
        )


def _verify_supported_form(form: str) -> None:
    if form not in SEC_PRIMARY_FILING_ADMISSION_REGISTRY:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.UNSUPPORTED_FORM
        )


def _verify_supported_media_type(media_type: str) -> None:
    if media_type not in SUPPORTED_SEC_PRIMARY_MEDIA_TYPES:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.UNSUPPORTED_MEDIA_TYPE
        )


def _verify_snapshot_policy(snapshot: DocumentSnapshot) -> None:
    policy = snapshot.source_policy
    if (
        policy.policy_id != _SEC_POLICY_ID
        or policy.policy_review_status is not PolicyReviewStatus.REVIEWED
        or policy.storage is not PolicyDecision.ALLOWED
    ):
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.POLICY_BLOCKED
        )


def _verify_snapshot_integrity(snapshot: DocumentSnapshot) -> None:
    try:
        verify_document_snapshot(snapshot)
    except DocumentIntegrityError as error:
        if error.code is DocumentIntegrityCode.DIGEST_MISMATCH:
            code = SecPrimaryFilingMetadataCode.DIGEST_MISMATCH
        else:
            code = SecPrimaryFilingMetadataCode.SNAPSHOT_MISMATCH
        raise SecPrimaryFilingMetadataError(code) from None


def _canonical_archive_url(filing: SecFiling) -> str:
    return canonical_sec_archive_url(
        cik=filing.cik,
        accession=filing.accession_number,
        primary_document=filing.primary_document,
    )


def _canonical_utc(value: datetime | None) -> str:
    if value is None or value.tzinfo is None:
        raise SecPrimaryFilingMetadataError(
            SecPrimaryFilingMetadataCode.INVALID_IDENTITY
        )
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _verify_canonical_utc(value: str) -> None:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or _canonical_utc(parsed) != value:
        raise ValueError("non-canonical timestamp")


# Auxiliary source profile only: no primary admission or report route changes.
SEGMENT_LABEL_XML_MAX_DEPTH = 64
SEGMENT_LABEL_XML_MAX_ELEMENTS = 50_000
SEGMENT_LABEL_XML_MAX_VALUE_CHARS = 8_192
_XS = "http://www.w3.org/2001/XMLSchema"
_LINK = "http://www.xbrl.org/2003/linkbase"
_XLINK = "http://www.w3.org/1999/xlink"
_XML = "http://www.w3.org/XML/1998/namespace"
_IX = {"http://www.xbrl.org/2013/inlineXBRL", "http://www.xbrl.org/2008/inlineXBRL"}
_LABEL_REF_ROLE = "http://www.xbrl.org/2003/role/labelLinkbaseRef"


def _segment_failure(reason: str) -> ValueError:
    return ValueError(f"segment_label_source_{reason}")


class _SegmentXMLBuilder(ET.TreeBuilder):
    """Bound tree construction, including data split by comments or callbacks."""

    def __init__(self):
        super().__init__()
        self.depth = self.elements = self.text_chars = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.elements += 1
        if (self.depth > SEGMENT_LABEL_XML_MAX_DEPTH
                or self.elements > SEGMENT_LABEL_XML_MAX_ELEMENTS
                or any(len(v) > SEGMENT_LABEL_XML_MAX_VALUE_CHARS for v in attrs.values())):
            raise _segment_failure("bounds_exceeded")
        if f"{{{_XML}}}base" in attrs:
            raise _segment_failure("reference_invalid")
        self.text_chars = 0
        return super().start(tag, attrs)

    def end(self, tag):
        node = super().end(tag)
        self.depth -= 1
        self.text_chars = 0
        return node

    def data(self, data):
        self.text_chars += len(data)
        if self.text_chars > SEGMENT_LABEL_XML_MAX_VALUE_CHARS:
            raise _segment_failure("bounds_exceeded")
        super().data(data)

    def start_ns(self, prefix, uri):
        if len(uri) > SEGMENT_LABEL_XML_MAX_VALUE_CHARS:
            raise _segment_failure("bounds_exceeded")

    def doctype(self, name, pubid, system):
        raise _segment_failure("xml_invalid")


def _segment_xml(content: str):
    if not isinstance(content, str) or not content:
        raise _segment_failure("xml_invalid")
    if len(content.encode("utf-8")) > MAX_DOCUMENT_UTF8_BYTES:
        raise _segment_failure("bounds_exceeded")
    parser = ET.XMLParser(target=_SegmentXMLBuilder())
    try:
        for offset in range(0, len(content), 4096):
            parser.feed(content[offset:offset + 4096])
        return parser.close()
    except ET.ParseError:
        raise _segment_failure("xml_invalid") from None


def _segment_reference(href: str, source_url: str, suffix: str) -> str:
    # Exact same-accession URLs and root basenames only; never urljoin untrusted input.
    if not isinstance(href, str) or not isinstance(source_url, str):
        raise _segment_failure("reference_invalid")
    base = source_url.rsplit("/", 1)[0] + "/"
    if not re.fullmatch(r"https://www\.sec\.gov/Archives/edgar/data/[1-9][0-9]*/[0-9]{18}/", base):
        raise _segment_failure("reference_invalid")
    name = href[len(base):] if href.startswith(base) else href
    if (not _PRIMARY_DOCUMENT_RE.fullmatch(name) or not name.endswith(suffix)
            or name in {".", ".."}):
        raise _segment_failure("reference_invalid")
    return name


def _segment_single_reference(names) -> str | None:
    unique = set(names)
    if len(unique) > 1:
        raise _segment_failure("cardinality_unsupported")
    return next(iter(unique), None)


def segment_schema_reference(*, filing: SecFiling, primary_snapshot: DocumentSnapshot) -> str | None:
    """Verify an inline primary's identity and discover its one local schema."""
    from html.parser import attrfind_tolerant, tagfind_tolerant
    from stock_mates.retrieval.sec_structural_extraction import _TreeParser, _Node, _ancestors

    try:
        filing = SecFiling.model_validate(filing.model_dump())
        build_sec_primary_filing_metadata(snapshot=primary_snapshot, filing=filing)
    except (ValueError, AttributeError, DocumentIntegrityError, SecPrimaryFilingMetadataError):
        raise _segment_failure("primary_invalid") from None
    if filing.form_type not in {"10-K", "10-Q"} or primary_snapshot.media_type != "text/html":
        raise _segment_failure("primary_unsupported")
    if (primary_snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED
            or datetime.fromisoformat(primary_snapshot.captured_at) < filing.acceptance_datetime):
        raise _segment_failure("primary_invalid")

    class Parser(_TreeParser):
        def __init__(self):
            super().__init__()
            self.qnames = {}

        def handle_starttag(self, tag, attrs):
            # HTMLParser folds names. Reuse its tokenization to retain XML QName
            # case for references/namespaces without changing the shared parser.
            raw = self.get_starttag_text()
            match = tagfind_tolerant.match(raw, 1)
            if match is None:
                raise _segment_failure("reference_invalid")
            qname, offset = match.group(1), match.end()
            names = []
            while attribute := attrfind_tolerant.match(raw, offset):
                names.append(attribute.group(1))
                offset = attribute.end()
            if (raw[offset:].strip() not in {">", "/>"} or len(names) != len(attrs)
                    or len(set(names)) != len(names)):
                raise _segment_failure("reference_invalid")
            parent = self.stack[-1]
            super().handle_starttag(tag, attrs)
            node = parent.children[-1]
            self.qnames[id(node)] = qname
            node.attrs = dict(zip(names, (value for _, value in attrs), strict=True))

    def expanded(node, name, *, attribute=False):
        prefix, sep, local = name.partition(":")
        if prefix == "xml" and sep:
            return _XML, local
        if not sep and attribute:
            return None, name
        declaration = "xmlns:" + prefix if sep else "xmlns"
        for ancestor in (node, *_ancestors(node)):
            if declaration in ancestor.attrs:
                return ancestor.attrs[declaration], local if sep else name
        return None, local if sep else name

    parser = Parser()
    parser.feed(primary_snapshot.content)
    parser.close()
    if parser.malformed:
        raise _segment_failure("primary_invalid")
    names, inline = [], False
    pending = [parser.root]
    while pending:
        node = pending.pop()
        pending.extend(child for child in node.children if isinstance(child, _Node))
        ns, local = expanded(node, parser.qnames.get(id(node), node.tag))
        if (node.tag == "base" or (ns, local) == ("http://www.w3.org/1999/xhtml", "base")
                or any(expanded(node, k, attribute=True) == (_XML, "base") for k in node.attrs)):
            raise _segment_failure("reference_invalid")
        if ns in _IX and local == "header":
            inline = True
        if local.casefold() != "schemaref":
            continue
        if (ns, local) != (_LINK, "schemaRef"):
            raise _segment_failure("reference_invalid")
        ancestors = [expanded(parent, parser.qnames.get(id(parent), parent.tag))
                     for parent in _ancestors(node)]
        if (not ancestors or ancestors[0] not in {(ns, "references") for ns in _IX}
                or not any(a in {(ns, "header") for ns in _IX} for a in ancestors)):
            raise _segment_failure("reference_invalid")
        attrs = {expanded(node, k, attribute=True): v for k, v in node.attrs.items()}
        if len(attrs) != len(node.attrs) or attrs.get((_XLINK, "type")) != "simple":
            raise _segment_failure("reference_invalid")
        names.append(_segment_reference(attrs.get((_XLINK, "href")), primary_snapshot.source_url, ".xsd"))
    if not inline:
        raise _segment_failure("primary_unsupported")
    return _segment_single_reference(names)


def segment_label_source_reference(content: str, *, source_url: str, kind: str) -> str | None:
    """Bounded source structure only; never resolves concept-to-label bindings."""
    root = _segment_xml(content)
    expected = {"schema": f"{{{_XS}}}schema", "labels": f"{{{_LINK}}}linkbase"}
    if kind not in expected or root.tag != expected[kind]:
        raise _segment_failure("xml_invalid")
    if kind == "labels":
        return None
    direct = root.findall(f"./{{{_XS}}}annotation/{{{_XS}}}appinfo/{{{_LINK}}}linkbaseRef")
    names = []
    for ref in root.iter(f"{{{_LINK}}}linkbaseRef"):
        if ref.get(f"{{{_XLINK}}}role") != _LABEL_REF_ROLE:
            continue  # Other taxonomy resources are neither fetched nor interpreted.
        if ref not in direct or ref.get(f"{{{_XLINK}}}type") != "simple":
            raise _segment_failure("reference_invalid")
        names.append(_segment_reference(ref.get(f"{{{_XLINK}}}href"), source_url, ".xml"))
    return _segment_single_reference(names)


def segment_label_document_id(filing: SecFiling, *, kind: str, filename: str) -> str:
    return (f"sec-edgar:{filing.cik}:{filing.accession_number}:"
            f"{filing.form_type.lower()}:segment-{kind}:{filename}")


def verify_segment_label_sources(*, filing: SecFiling, primary_snapshot: DocumentSnapshot,
                                 sources: tuple[DocumentSnapshot, ...]) -> tuple[DocumentSnapshot, ...]:
    """Recheck exact source identity and dependency closure, without network or registries.

    Snapshot digests establish integrity, not external authenticity. Label
    meaning, locator bindings and conflicting labels belong to extraction.
    """
    filename = segment_schema_reference(filing=filing, primary_snapshot=primary_snapshot)
    if not isinstance(sources, tuple) or len(sources) > 2:
        raise _segment_failure("closure_invalid")
    for index, kind in enumerate(("schema", "labels")):
        if filename is None:
            if len(sources) != index:
                raise _segment_failure("closure_invalid")
            return sources
        if len(sources) <= index:
            raise _segment_failure("closure_invalid")
        source = sources[index]
        try:
            verify_document_snapshot(source)
            _verify_snapshot_policy(source)
            if (source.source_id != "sec-edgar" or source.subject_type != "cik"
                    or source.subject_id != filing.cik
                    or source.source_version_id != filing.accession_number
                    or source.document_id != segment_label_document_id(filing, kind=kind, filename=filename)
                    or source.published_at != _canonical_utc(filing.acceptance_datetime)
                    or source.source_url != canonical_sec_archive_url(
                        cik=filing.cik, accession=filing.accession_number, primary_document=filename)
                    or source.media_type not in {"application/xml", "text/xml"}
                    or source.source_policy.internal_analysis is not PolicyDecision.ALLOWED
                    or datetime.fromisoformat(source.captured_at.replace("Z", "+00:00")) < filing.acceptance_datetime):
                raise _segment_failure("identity_invalid")
        except (AttributeError, DocumentIntegrityError, SecPrimaryFilingMetadataError):
            raise _segment_failure("identity_invalid") from None
        filename = segment_label_source_reference(source.content, source_url=source.source_url, kind=kind)
    return sources


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(f"{domain}\0{payload}".encode("utf-8")).hexdigest()
