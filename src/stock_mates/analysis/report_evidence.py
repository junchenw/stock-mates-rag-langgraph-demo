from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_retrieval import DocumentEvidencePackage

EvidencePackage = DocumentEvidencePackage


_CLAIM_ID_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_SCOPE_ID_RE = re.compile(r"[a-z0-9][a-z0-9._:-]{0,127}")
_SUBJECT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_MAX_CLAIM_UTF8_BYTES = 8 * 1024


class ReportClaimKind(StrEnum):
    OBSERVED_FACT = "observed_fact"
    DERIVED_CALCULATION = "derived_calculation"
    INTERPRETATION = "interpretation"
    LIMITATION = "limitation"
    DISCLAIMER = "disclaimer"

    @property
    def requires_citation(self) -> bool:
        return self in {
            ReportClaimKind.OBSERVED_FACT,
            ReportClaimKind.DERIVED_CALCULATION,
            ReportClaimKind.INTERPRETATION,
        }


class ReportEvidenceCode(StrEnum):
    UNSUPPORTED_SCHEMA = "unsupported_schema"
    MANIFEST_INTEGRITY_FAILED = "manifest_integrity_failed"
    PACKAGE_INTEGRITY_FAILED = "package_integrity_failed"
    EVIDENCE_INTEGRITY_FAILED = "evidence_integrity_failed"
    DUPLICATE_IDENTITY = "duplicate_identity"
    UNDECLARED_PACKAGE = "undeclared_package"
    MISSING_PACKAGE = "missing_package"
    MISSING_EVIDENCE = "missing_evidence"
    SCOPE_MISMATCH = "scope_mismatch"
    TEMPORAL_MISMATCH = "temporal_mismatch"
    POLICY_BLOCKED = "policy_blocked"
    CITATION_COVERAGE_INCOMPLETE = "citation_coverage_incomplete"


class ReportEvidenceErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str | None = None
    package_digest: str | None = None
    evidence_id: str | None = None
    policy_decision: PolicyDecision | None = None

    @field_validator("claim_id")
    @classmethod
    def _bound_claim_id(cls, value: str | None) -> str | None:
        return value if value is None or _CLAIM_ID_RE.fullmatch(value) else None

    @field_validator("package_digest", "evidence_id")
    @classmethod
    def _bound_digest(cls, value: str | None) -> str | None:
        return value if value is None or _DIGEST_RE.fullmatch(value) else None


class ReportEvidenceError(Exception):
    def __init__(
        self,
        code: ReportEvidenceCode,
        *,
        detail: ReportEvidenceErrorDetail | None = None,
    ) -> None:
        self.code = code
        self.detail = detail
        super().__init__(code.value)


class EvidenceBackedReportClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["evidence-backed-report-claim.v1"] = (
        "evidence-backed-report-claim.v1"
    )
    claim_id: str
    claim_kind: ReportClaimKind
    text: str
    evidence_ids: tuple[str, ...] = ()

    @field_validator("claim_id")
    @classmethod
    def _validate_claim_id(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _CLAIM_ID_RE.fullmatch(normalized):
            raise ValueError("claim_id must be a stable identifier")
        return normalized

    @field_validator("text")
    @classmethod
    def _normalize_text(cls, value: str) -> str:
        normalized = unicodedata.normalize("NFC", value).strip()
        if not normalized or len(normalized.encode("utf-8")) > _MAX_CLAIM_UTF8_BYTES:
            raise ValueError("claim text must be between one and 8192 UTF-8 bytes")
        return normalized

    @field_validator("evidence_ids")
    @classmethod
    def _validate_evidence_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not _DIGEST_RE.fullmatch(item) for item in value):
            raise ValueError("evidence_ids must contain lowercase SHA-256 digests")
        return value


class EvidenceBackedReportManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["evidence-backed-report-manifest.v1"] = (
        "evidence-backed-report-manifest.v1"
    )
    symbol: str
    subject_type: str
    subject_id: str
    source_ids: tuple[str, ...]
    as_of: str
    claims: tuple[EvidenceBackedReportClaim, ...]
    package_digests: tuple[str, ...]
    manifest_digest: str

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized or len(normalized.encode("utf-8")) > 32:
            raise ValueError("symbol must be non-empty bounded text")
        return normalized

    @field_validator("subject_type")
    @classmethod
    def _normalize_subject_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _SCOPE_ID_RE.fullmatch(normalized):
            raise ValueError("subject_type must be a stable identifier")
        return normalized

    @field_validator("subject_id")
    @classmethod
    def _normalize_subject_id(cls, value: str) -> str:
        normalized = unicodedata.normalize("NFC", value).strip()
        if not _SUBJECT_ID_RE.fullmatch(normalized):
            raise ValueError("subject_id must be a stable identifier")
        return normalized

    @field_validator("source_ids")
    @classmethod
    def _canonical_source_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(item.strip().lower() for item in value)
        if (
            not normalized
            or any(not _SCOPE_ID_RE.fullmatch(item) for item in normalized)
            or len(set(normalized)) != len(normalized)
        ):
            raise ValueError("source_ids must be non-empty unique stable identifiers")
        return tuple(sorted(normalized))

    @field_validator("as_of")
    @classmethod
    def _canonical_as_of(cls, value: str) -> str:
        return _canonical_utc(value)

    @field_validator("package_digests")
    @classmethod
    def _canonical_package_digests(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if (
            not value
            or any(not _DIGEST_RE.fullmatch(item) for item in value)
            or len(set(value)) != len(value)
        ):
            raise ValueError("package_digests must be non-empty unique SHA-256 digests")
        return tuple(sorted(value))

    @field_validator("claims")
    @classmethod
    def _require_claims(
        cls, value: tuple[EvidenceBackedReportClaim, ...]
    ) -> tuple[EvidenceBackedReportClaim, ...]:
        if not value:
            raise ValueError("claims must be non-empty")
        return value

    @field_validator("manifest_digest")
    @classmethod
    def _validate_manifest_digest(cls, value: str) -> str:
        if not _DIGEST_RE.fullmatch(value):
            raise ValueError("manifest_digest must be a lowercase SHA-256 digest")
        return value


class ReportEvidenceValidation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["report-evidence-validation.v1"] = (
        "report-evidence-validation.v1"
    )
    manifest_digest: str
    claim_count: int
    citation_required_claim_count: int
    structurally_covered_claim_count: int
    cited_evidence_count: int


def build_evidence_backed_report_manifest(
    *,
    symbol: str,
    subject_type: str,
    subject_id: str,
    source_ids: tuple[str, ...],
    as_of: str,
    claims: tuple[EvidenceBackedReportClaim, ...],
    package_digests: tuple[str, ...],
) -> EvidenceBackedReportManifest:
    partial = EvidenceBackedReportManifest(
        symbol=symbol,
        subject_type=subject_type,
        subject_id=subject_id,
        source_ids=source_ids,
        as_of=as_of,
        claims=claims,
        package_digests=package_digests,
        manifest_digest="0" * 64,
    )
    return partial.model_copy(
        update={"manifest_digest": _manifest_digest(partial)}
    )


def validate_evidence_backed_report(
    manifest: EvidenceBackedReportManifest,
    packages: tuple[EvidencePackage, ...],
) -> ReportEvidenceValidation:
    if manifest.schema_version != "evidence-backed-report-manifest.v1" or any(
        claim.schema_version != "evidence-backed-report-claim.v1"
        for claim in manifest.claims
    ):
        raise ReportEvidenceError(ReportEvidenceCode.UNSUPPORTED_SCHEMA)
    if manifest.manifest_digest != _manifest_digest(manifest):
        raise ReportEvidenceError(ReportEvidenceCode.MANIFEST_INTEGRITY_FAILED)

    _require_unique_claims(manifest.claims)
    supplied = _validate_and_index_packages(packages)
    declared = set(manifest.package_digests)
    supplied_digests = set(supplied)
    undeclared = sorted(supplied_digests - declared)
    if undeclared:
        raise ReportEvidenceError(
            ReportEvidenceCode.UNDECLARED_PACKAGE,
            detail=ReportEvidenceErrorDetail(package_digest=undeclared[0]),
        )
    missing = sorted(declared - supplied_digests)
    if missing:
        raise ReportEvidenceError(
            ReportEvidenceCode.MISSING_PACKAGE,
            detail=ReportEvidenceErrorDetail(package_digest=missing[0]),
        )

    evidence = _validate_package_scopes(manifest, supplied)
    referenced_ids: set[str] = set()
    required_count = 0
    covered_count = 0
    for claim in manifest.claims:
        if len(set(claim.evidence_ids)) != len(claim.evidence_ids):
            raise ReportEvidenceError(
                ReportEvidenceCode.DUPLICATE_IDENTITY,
                detail=ReportEvidenceErrorDetail(claim_id=claim.claim_id),
            )
        if claim.claim_kind.requires_citation:
            required_count += 1
            if not claim.evidence_ids:
                raise ReportEvidenceError(
                    ReportEvidenceCode.CITATION_COVERAGE_INCOMPLETE,
                    detail=ReportEvidenceErrorDetail(claim_id=claim.claim_id),
                )
            covered_count += 1
        for evidence_id in claim.evidence_ids:
            item = evidence.get(evidence_id)
            if item is None:
                raise ReportEvidenceError(
                    ReportEvidenceCode.MISSING_EVIDENCE,
                    detail=ReportEvidenceErrorDetail(
                        claim_id=claim.claim_id,
                        evidence_id=evidence_id,
                    ),
                )
            if item.source_policy.derived_report_text is not PolicyDecision.ALLOWED:
                raise ReportEvidenceError(
                    ReportEvidenceCode.POLICY_BLOCKED,
                    detail=ReportEvidenceErrorDetail(
                        claim_id=claim.claim_id,
                        evidence_id=evidence_id,
                        policy_decision=item.source_policy.derived_report_text,
                    ),
                )
            referenced_ids.add(evidence_id)

    return ReportEvidenceValidation(
        manifest_digest=manifest.manifest_digest,
        claim_count=len(manifest.claims),
        citation_required_claim_count=required_count,
        structurally_covered_claim_count=covered_count,
        cited_evidence_count=len(referenced_ids),
    )


def _require_unique_claims(claims: tuple[EvidenceBackedReportClaim, ...]) -> None:
    seen: set[str] = set()
    for claim in claims:
        if claim.claim_id in seen:
            raise ReportEvidenceError(
                ReportEvidenceCode.DUPLICATE_IDENTITY,
                detail=ReportEvidenceErrorDetail(claim_id=claim.claim_id),
            )
        seen.add(claim.claim_id)


def _validate_and_index_packages(
    packages: tuple[EvidencePackage, ...],
) -> dict[str, EvidencePackage]:
    supplied: dict[str, EvidencePackage] = {}
    evidence_ids: set[str] = set()
    for package in packages:
        if isinstance(package, DocumentEvidencePackage):
            _validate_v1_package(package)
        else:
            raise ReportEvidenceError(ReportEvidenceCode.UNSUPPORTED_SCHEMA)
        if package.package_digest in supplied:
            raise ReportEvidenceError(
                ReportEvidenceCode.DUPLICATE_IDENTITY,
                detail=ReportEvidenceErrorDetail(package_digest=package.package_digest),
            )
        for item in package.evidence:
            if item.evidence_id in evidence_ids:
                raise ReportEvidenceError(
                    ReportEvidenceCode.DUPLICATE_IDENTITY,
                    detail=ReportEvidenceErrorDetail(evidence_id=item.evidence_id),
                )
            evidence_ids.add(item.evidence_id)
        supplied[package.package_digest] = package
    return supplied


def _validate_v1_package(package: DocumentEvidencePackage) -> None:
    if package.schema_version != "document-evidence-package.v1":
        raise ReportEvidenceError(ReportEvidenceCode.UNSUPPORTED_SCHEMA)
    if package.package_digest != _package_digest_v1(package):
        raise ReportEvidenceError(
            ReportEvidenceCode.PACKAGE_INTEGRITY_FAILED,
            detail=ReportEvidenceErrorDetail(package_digest=package.package_digest),
        )
    for item in package.evidence:
        if item.schema_version != "document-evidence.v1":
            raise ReportEvidenceError(ReportEvidenceCode.UNSUPPORTED_SCHEMA)
        if item.content_digest != _chunk_content_digest_v1(item.content):
            raise ReportEvidenceError(
                ReportEvidenceCode.EVIDENCE_INTEGRITY_FAILED,
                detail=ReportEvidenceErrorDetail(
                    package_digest=package.package_digest,
                    evidence_id=item.evidence_id,
                ),
            )
        if item.evidence_id != _evidence_identity_v1(item):
            raise ReportEvidenceError(
                ReportEvidenceCode.EVIDENCE_INTEGRITY_FAILED,
                detail=ReportEvidenceErrorDetail(
                    package_digest=package.package_digest,
                    evidence_id=item.evidence_id,
                ),
            )


def _validate_package_scopes(
    manifest: EvidenceBackedReportManifest,
    packages: dict[str, EvidencePackage],
) -> dict[str, object]:
    evidence: dict[str, object] = {}
    report_as_of = _parse_utc(manifest.as_of)
    for digest in manifest.package_digests:
        package = packages[digest]
        query = package.query
        if (
            query.subject_type != manifest.subject_type
            or query.subject_id != manifest.subject_id
            or query.source_ids != manifest.source_ids
        ):
            raise ReportEvidenceError(
                ReportEvidenceCode.SCOPE_MISMATCH,
                detail=ReportEvidenceErrorDetail(package_digest=digest),
            )
        if query.published_at_lte is None or _parse_utc(query.published_at_lte) > report_as_of:
            raise ReportEvidenceError(
                ReportEvidenceCode.TEMPORAL_MISMATCH,
                detail=ReportEvidenceErrorDetail(package_digest=digest),
            )
        for item in package.evidence:
            evidence[item.evidence_id] = item
    return evidence


def _manifest_digest(manifest: EvidenceBackedReportManifest) -> str:
    values = manifest.model_dump(mode="json", exclude={"manifest_digest"})
    return _domain_json_digest("evidence-backed-report-manifest.v1", values)


def _package_digest_v1(package: DocumentEvidencePackage) -> str:
    values = package.model_dump(mode="json", exclude={"package_digest"})
    return _domain_json_digest("document-evidence-package.v1", values)


def _evidence_identity_v1(item: object) -> str:
    values = {
        "snapshot_id": item.snapshot_id,
        "snapshot_digest": item.snapshot_digest,
        "chunk_id": item.chunk_id,
        "content_digest": item.content_digest,
    }
    return _domain_json_digest("document-evidence-identity.v1", values)


def _chunk_content_digest_v1(content: str) -> str:
    return hashlib.sha256(
        b"document-chunk-content.v1\x00" + content.encode("utf-8")
    ).hexdigest()


def _domain_json_digest(domain: str, value: object) -> str:
    payload = json.dumps(
        {"domain": domain, "value": value},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical_utc(value: str) -> str:
    return _parse_utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)
