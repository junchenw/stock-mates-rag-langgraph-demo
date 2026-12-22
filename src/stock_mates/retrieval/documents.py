from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import unicodedata
from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, field_validator

from stock_mates.retrieval.contracts import (
    PolicyDecision,
    PolicyReviewStatus,
    SourcePolicy,
)


MAX_DOCUMENT_UTF8_BYTES = 16 * 1024 * 1024
SUPPORTED_DOCUMENT_MEDIA_TYPES = frozenset(
    {"text/html", "text/plain", "application/xml", "text/xml"}
)
_IDENTIFIER_RE = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*")
# ASCII controls are exactly C0 and DEL; text permits tab and newline.
_ASCII_CONTROLS_RE = re.compile(r"[\x00-\x1f\x7f]")
_ASCII_TEXT_CONTROLS_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SECRET_QUERY_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|auth(?:orization)?|bearer|password|secret|signature|token)"
)
_SECRET_QUERY_VALUE_RE = re.compile(
    r"(?i)(?:bearer\s+|api[_-]?key=|password=|secret=|token=|^sk-[a-z0-9_-]+$)"
)


class DocumentIntegrityCode(StrEnum):
    SNAPSHOT_NOT_FOUND = "snapshot_not_found"
    DUPLICATE_SNAPSHOT = "duplicate_snapshot"
    UNKNOWN_SNAPSHOT_VERSION = "unknown_snapshot_version"
    UNKNOWN_POLICY_SNAPSHOT_VERSION = "unknown_policy_snapshot_version"
    DIGEST_MISMATCH = "digest_mismatch"
    STRUCTURE_MISMATCH = "structure_mismatch"
    POLICY_BLOCKED = "policy_blocked"
    UNSAFE_CONTENT = "unsafe_content"
    STORAGE_FAILURE = "storage_failure"


_ERROR_MESSAGES = {
    DocumentIntegrityCode.SNAPSHOT_NOT_FOUND: "Document snapshot was not found.",
    DocumentIntegrityCode.DUPLICATE_SNAPSHOT: "Document snapshot already exists.",
    DocumentIntegrityCode.UNKNOWN_SNAPSHOT_VERSION: "Document snapshot version is unsupported.",
    DocumentIntegrityCode.UNKNOWN_POLICY_SNAPSHOT_VERSION: (
        "Document source-policy snapshot version is unsupported."
    ),
    DocumentIntegrityCode.DIGEST_MISMATCH: "Document snapshot integrity verification failed.",
    DocumentIntegrityCode.STRUCTURE_MISMATCH: "Document snapshot structure is invalid.",
    DocumentIntegrityCode.POLICY_BLOCKED: "Document storage is not permitted by source policy.",
    DocumentIntegrityCode.UNSAFE_CONTENT: "Document snapshot contains unsupported content.",
    DocumentIntegrityCode.STORAGE_FAILURE: "Document snapshot storage failed.",
}


class DocumentIntegrityError(Exception):
    def __init__(self, code: DocumentIntegrityCode) -> None:
        self.code = code
        super().__init__(_ERROR_MESSAGES[code])


class DocumentSourcePolicySnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-source-policy.v1"] = "document-source-policy.v1"
    policy_id: str
    policy_review_version: str
    policy_review_status: PolicyReviewStatus
    storage: PolicyDecision
    internal_analysis: PolicyDecision
    derived_report_text: PolicyDecision
    raw_redistribution: PolicyDecision
    outbound_export: PolicyDecision

    @field_validator("policy_id")
    @classmethod
    def _validate_policy_id(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _IDENTIFIER_RE.fullmatch(normalized) or len(normalized) > 128:
            raise ValueError("policy_id must be a stable identifier")
        return normalized

    @field_validator("policy_review_version")
    @classmethod
    def _validate_policy_review_version(cls, value: str) -> str:
        if (
            not value
            or value != value.strip()
            or len(value.encode("utf-8")) > 128
            or _has_unsupported_controls(value)
        ):
            raise ValueError("policy_review_version must be stable text")
        return unicodedata.normalize("NFC", value)


class DocumentSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["document-snapshot.v1"] = "document-snapshot.v1"
    snapshot_id: str
    source_id: str
    document_id: str
    source_version_id: str
    subject_id: str | None = None
    subject_type: str | None = None
    published_at: str | None = None
    captured_at: str
    media_type: Literal["text/html", "text/plain", "application/xml", "text/xml"]
    source_url: str | None = None
    content: str
    content_digest: str
    source_policy: DocumentSourcePolicySnapshot
    snapshot_digest: str


def build_document_snapshot(
    *,
    source_id: str,
    document_id: str,
    source_version_id: str,
    captured_at: datetime,
    media_type: str,
    content: str,
    source_policy: SourcePolicy,
    subject_id: str | None = None,
    subject_type: str | None = None,
    published_at: datetime | None = None,
    source_url: str | None = None,
) -> DocumentSnapshot:
    identity = {
        "source_id": _canonical_source_id(source_id),
        "document_id": _canonical_identity_text(document_id),
        "source_version_id": _canonical_identity_text(source_version_id),
    }
    canonical_content = _canonical_content(content)
    canonical_media_type = media_type.strip().lower()
    if canonical_media_type not in SUPPORTED_DOCUMENT_MEDIA_TYPES:
        raise DocumentIntegrityError(DocumentIntegrityCode.UNSAFE_CONTENT)
    content_bytes = canonical_content.encode("utf-8")
    if len(content_bytes) > MAX_DOCUMENT_UTF8_BYTES:
        raise DocumentIntegrityError(DocumentIntegrityCode.UNSAFE_CONTENT)

    policy_snapshot = _build_policy_snapshot(source_policy)
    partial = DocumentSnapshot(
        snapshot_id=_digest("document-snapshot-identity.v1", identity),
        **identity,
        subject_id=_canonical_optional_identity_text(subject_id),
        subject_type=_canonical_optional_identifier(subject_type),
        published_at=_canonical_datetime(published_at) if published_at else None,
        captured_at=_canonical_datetime(captured_at),
        media_type=canonical_media_type,
        source_url=_canonical_source_url(source_url),
        content=canonical_content,
        content_digest=_digest_bytes("document-content.v1", content_bytes),
        source_policy=policy_snapshot,
        snapshot_digest="pending",
    )
    snapshot = partial.model_copy(
        update={"snapshot_digest": _digest("document-snapshot.v1", _snapshot_value(partial))}
    )
    verify_document_snapshot(snapshot)
    return snapshot


def verify_document_snapshot(snapshot: DocumentSnapshot) -> None:
    if snapshot.schema_version != "document-snapshot.v1":
        raise DocumentIntegrityError(DocumentIntegrityCode.UNKNOWN_SNAPSHOT_VERSION)
    if snapshot.source_policy.schema_version != "document-source-policy.v1":
        raise DocumentIntegrityError(DocumentIntegrityCode.UNKNOWN_POLICY_SNAPSHOT_VERSION)
    identity = {
        "source_id": _canonical_source_id(snapshot.source_id),
        "document_id": _canonical_identity_text(snapshot.document_id),
        "source_version_id": _canonical_identity_text(snapshot.source_version_id),
    }
    if snapshot.snapshot_id != _digest("document-snapshot-identity.v1", identity):
        raise DocumentIntegrityError(DocumentIntegrityCode.DIGEST_MISMATCH)
    content = _canonical_content(snapshot.content)
    if content != snapshot.content:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    content_bytes = content.encode("utf-8")
    if len(content_bytes) > MAX_DOCUMENT_UTF8_BYTES:
        raise DocumentIntegrityError(DocumentIntegrityCode.UNSAFE_CONTENT)
    if snapshot.content_digest != _digest_bytes("document-content.v1", content_bytes):
        raise DocumentIntegrityError(DocumentIntegrityCode.DIGEST_MISMATCH)
    if snapshot.media_type not in SUPPORTED_DOCUMENT_MEDIA_TYPES:
        raise DocumentIntegrityError(DocumentIntegrityCode.UNSAFE_CONTENT)
    if snapshot.subject_id != _canonical_optional_identity_text(snapshot.subject_id):
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    if snapshot.subject_type != _canonical_optional_identifier(snapshot.subject_type):
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    if snapshot.published_at is not None:
        _verify_canonical_datetime(snapshot.published_at)
    _verify_canonical_datetime(snapshot.captured_at)
    if snapshot.source_url != _canonical_source_url(snapshot.source_url):
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    if snapshot.snapshot_digest != _digest("document-snapshot.v1", _snapshot_value(snapshot)):
        raise DocumentIntegrityError(DocumentIntegrityCode.DIGEST_MISMATCH)


def _build_policy_snapshot(policy: SourcePolicy) -> DocumentSourcePolicySnapshot:
    return DocumentSourcePolicySnapshot(
        policy_id=policy.policy_id,
        policy_review_version=policy.policy_review_version,
        policy_review_status=policy.policy_review_status,
        storage=policy.storage,
        internal_analysis=policy.internal_analysis,
        derived_report_text=policy.derived_report_text,
        raw_redistribution=policy.raw_redistribution,
        outbound_export=policy.outbound_export,
    )


def _snapshot_value(snapshot: DocumentSnapshot) -> dict[str, object]:
    return {
        "schema_version": snapshot.schema_version,
        "snapshot_id": snapshot.snapshot_id,
        "source_id": snapshot.source_id,
        "document_id": snapshot.document_id,
        "source_version_id": snapshot.source_version_id,
        "subject_id": snapshot.subject_id,
        "subject_type": snapshot.subject_type,
        "published_at": snapshot.published_at,
        "captured_at": snapshot.captured_at,
        "media_type": snapshot.media_type,
        "source_url": snapshot.source_url,
        "content_digest": snapshot.content_digest,
        "source_policy": snapshot.source_policy.model_dump(mode="json"),
    }


def _canonical_source_id(value: str) -> str:
    normalized = value.strip().lower()
    if not _IDENTIFIER_RE.fullmatch(normalized) or len(normalized) > 128:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    return normalized


def _canonical_identity_text(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value)
    if not normalized or normalized != normalized.strip() or len(normalized.encode("utf-8")) > 512:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    if _has_unsupported_controls(normalized):
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    return normalized


def _canonical_optional_identity_text(value: str | None) -> str | None:
    return None if value is None else _canonical_identity_text(value)


def _canonical_optional_identifier(value: str | None) -> str | None:
    if value is None:
        return None
    return _canonical_source_id(value)


def _canonical_content(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise DocumentIntegrityError(DocumentIntegrityCode.UNSAFE_CONTENT)
    normalized = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    if not normalized or "\x00" in normalized or _has_unsupported_controls(normalized, allow_text=True):
        raise DocumentIntegrityError(DocumentIntegrityCode.UNSAFE_CONTENT)
    return normalized


def _has_unsupported_controls(value: str, *, allow_text: bool = False) -> bool:
    if value.isascii():
        controls = _ASCII_TEXT_CONTROLS_RE if allow_text else _ASCII_CONTROLS_RE
        return controls.search(value) is not None
    allowed = {"\t", "\n"} if allow_text else set()
    return any(
        character not in allowed
        and unicodedata.category(character) in {"Cc", "Cf", "Cs"}
        for character in value
    )


def _canonical_datetime(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _verify_canonical_datetime(value: str) -> None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH) from None
    if _canonical_datetime(parsed) != value:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)


def _canonical_source_url(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) > 2048 or re.search(r"[\x00-\x20]", value):
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    if parts.username is not None or parts.password is not None or parts.fragment:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    hostname = parts.hostname.lower().rstrip(".")
    if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    try:
        query = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=False)
    except ValueError:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH) from None
    if any(
        _SECRET_QUERY_KEY_RE.search(key) or _SECRET_QUERY_VALUE_RE.search(query_value)
        for key, query_value in query
    ):
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH)
    try:
        port = parts.port
    except ValueError:
        raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH) from None
    netloc = hostname
    if port is not None and not (
        (parts.scheme.lower() == "http" and port == 80)
        or (parts.scheme.lower() == "https" and port == 443)
    ):
        netloc = f"{hostname}:{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return _digest_bytes(domain, payload)


def _digest_bytes(domain: str, value: bytes) -> str:
    return hashlib.sha256(domain.encode("ascii") + b"\x00" + value).hexdigest()
