from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict


_ACCESSION_RE = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_PRIMARY_DOCUMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}")


class SecFilingMetadataCode(StrEnum):
    SNAPSHOT_NOT_FOUND = "snapshot_not_found"
    DUPLICATE_METADATA = "duplicate_metadata"
    UNKNOWN_VERSION = "unknown_version"
    STRUCTURE_MISMATCH = "structure_mismatch"
    DIGEST_MISMATCH = "digest_mismatch"
    POLICY_BLOCKED = "policy_blocked"
    STORAGE_FAILURE = "storage_failure"


_ERROR_MESSAGES = {
    SecFilingMetadataCode.SNAPSHOT_NOT_FOUND: "SEC filing snapshot was not found.",
    SecFilingMetadataCode.DUPLICATE_METADATA: "SEC filing metadata already exists.",
    SecFilingMetadataCode.UNKNOWN_VERSION: "SEC filing metadata version is unsupported.",
    SecFilingMetadataCode.STRUCTURE_MISMATCH: "SEC filing metadata structure is invalid.",
    SecFilingMetadataCode.DIGEST_MISMATCH: "SEC filing metadata integrity verification failed.",
    SecFilingMetadataCode.POLICY_BLOCKED: "SEC filing metadata storage is not permitted.",
    SecFilingMetadataCode.STORAGE_FAILURE: "SEC filing metadata storage failed.",
}


class SecFilingMetadataError(Exception):
    def __init__(self, code: SecFilingMetadataCode) -> None:
        self.code = code
        super().__init__(_ERROR_MESSAGES[code])


class SecFilingMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["sec-filing-metadata.v1"] = "sec-filing-metadata.v1"
    metadata_id: str
    snapshot_id: str
    snapshot_digest: str
    cik: str
    accession: str
    form: Literal["10-Q"]
    filing_date: str
    report_date: str
    acceptance_time: str
    primary_document: str
    symbol_alias: str | None = None
    metadata_digest: str


def verify_sec_filing_metadata(metadata: SecFilingMetadata) -> None:
    if metadata.schema_version != "sec-filing-metadata.v1":
        raise SecFilingMetadataError(SecFilingMetadataCode.UNKNOWN_VERSION)
    if metadata.metadata_id != metadata.snapshot_id:
        raise SecFilingMetadataError(SecFilingMetadataCode.STRUCTURE_MISMATCH)
    if (
        not re.fullmatch(r"[0-9]{10}", metadata.cik)
        or int(metadata.cik) == 0
        or not _ACCESSION_RE.fullmatch(metadata.accession)
        or metadata.form != "10-Q"
        or not _PRIMARY_DOCUMENT_RE.fullmatch(metadata.primary_document)
    ):
        raise SecFilingMetadataError(SecFilingMetadataCode.STRUCTURE_MISMATCH)
    try:
        date.fromisoformat(metadata.filing_date)
        date.fromisoformat(metadata.report_date)
        _verify_canonical_utc(metadata.acceptance_time)
    except Exception:
        raise SecFilingMetadataError(SecFilingMetadataCode.STRUCTURE_MISMATCH) from None
    values = metadata.model_dump(mode="json", exclude={"metadata_digest"})
    if metadata.metadata_digest != _digest("sec-filing-metadata.v1", values):
        raise SecFilingMetadataError(SecFilingMetadataCode.DIGEST_MISMATCH)


def _canonical_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _verify_canonical_utc(value: str) -> None:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or _canonical_utc(parsed) != value:
        raise ValueError("non-canonical timestamp")


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(f"{domain}\0{payload}".encode("utf-8")).hexdigest()
