from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Literal, Sequence
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, ValidationError

from stock_mates.retrieval.artifact_publication import PublishRefused, link_file, rename_directory
from stock_mates.retrieval.catalog import build_static_registry
from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus, SourcePolicy
from stock_mates.retrieval.sec_ownership_primary import (
    SecOwnershipPrimaryResolutionError,
    is_path_bearing_xsl_primary_document,
    parse_sec_accession_index_root_names,
    resolve_ownership_xml_primary,
)


INVENTORY_PATH = "operations/inventory-v1.json"
ADMISSION_ROOT = PurePosixPath("derived/grounded-research/gr-01a")
ADMITTED_FORMS = ("10-K", "10-Q", "8-K", "8-K/A")
ADMITTED_MEDIA_TYPES = ("text/html",)
_CIK = re.compile(r"[0-9]{10}")
_ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
_BLOB = re.compile(r"authoritative/blobs/sha256/([0-9a-f]{2})/([0-9a-f]{64})")
_DOMAINS = {
    "corpus-admission-plan.v1": b"stock-mates:corpus-admission-plan:v1\0",
    "corpus-admission-plan.v2": b"stock-mates:corpus-admission-plan:v2\0",
    "corpus-admission-manifest.v1": b"stock-mates:corpus-admission-manifest:v1\0",
    "corpus-admission-receipt.v1": b"stock-mates:corpus-admission-receipt:v1\0",
    "source-policy.v1": b"stock-mates:source-policy:v1\0",
}


class CorpusAdmissionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FrozenReceiptReference(FrozenModel):
    relative_path: str
    sha256: str


RejectionReason = Literal[
    "form_not_admitted",
    "media_type_not_admitted",
    "source_not_admitted",
    "issuer_not_admitted",
    "filing_date_not_admitted",
]


class CorpusAdmissionCandidateV1(FrozenModel):
    candidate_id: str
    cik: str
    accession: str
    form: str
    filing_date: date
    primary_filename: str
    source_url: str
    artifact_role: str
    blob_relative_path: str
    media_type: str
    byte_count: int
    sha256: str
    receipt_digests: tuple[str, ...]
    rejection_reason: RejectionReason | None = None


class CorpusAdmissionPlanV1(FrozenModel):
    schema_version: Literal["corpus-admission-plan.v1"] = "corpus-admission-plan.v1"
    adapter_version: Literal["sec-corpus-admission-adapter.v1"] = "sec-corpus-admission-adapter.v1"
    canonicalization_version: Literal["canonical-json.v1"] = "canonical-json.v1"
    inventory_relative_path: Literal["operations/inventory-v1.json"] = INVENTORY_PATH
    inventory_sha256: str
    receipts: tuple[FrozenReceiptReference, ...]
    source_policy: SourcePolicy
    source_policy_digest: str
    issuer_ciks: tuple[str, ...]
    date_from: date | None = None
    date_to: date | None = None
    admitted_forms: tuple[str, ...] = ADMITTED_FORMS
    admitted_media_types: tuple[str, ...] = ADMITTED_MEDIA_TYPES
    candidates: tuple[CorpusAdmissionCandidateV1, ...]


class CorpusAdmissionDispositionV1(FrozenModel):
    candidate: CorpusAdmissionCandidateV1
    disposition: Literal["admitted", "rejected"]
    rejection_reason: RejectionReason | None = None


class CorpusAdmissionManifestV1(FrozenModel):
    schema_version: Literal["corpus-admission-manifest.v1"] = "corpus-admission-manifest.v1"
    plan_digest: str
    inventory_sha256: str
    entries: tuple[CorpusAdmissionDispositionV1, ...]


class CorpusAdmissionReceiptV1(FrozenModel):
    schema_version: Literal["corpus-admission-receipt.v1"] = "corpus-admission-receipt.v1"
    plan_digest: str
    manifest_digest: str
    acquisition_receipt_digests: tuple[str, ...]
    admitted: int
    rejected: int
    authority: Literal["admission_only_not_gr_stage_authority"] = "admission_only_not_gr_stage_authority"


class AdmissionResult(FrozenModel):
    plan_digest: str
    manifest_digest: str
    admitted: int
    rejected: int
    manifest_path: Path
    receipt_path: Path


class AdmissionVerification(FrozenModel):
    plan_digest: str
    manifest_digest: str
    admitted: int
    rejected: int


class InventoryArtifact(FrozenModel):
    source_url: str
    relative_path: str
    sha256: str
    byte_count: int
    media_type: str
    acquired_at: str
    artifact_role: str


class InventoryV1(FrozenModel):
    schema_version: Literal["sec-corpus-inventory.v1"]
    artifacts: tuple[InventoryArtifact, ...]


class ReceiptFiling(FrozenModel):
    accession: str
    form: str
    filing_date: date
    primary_document: str | None


class IssuerSummary(FrozenModel):
    symbol: str
    cik: str
    company_name: str
    selected_filings: int
    filings: tuple[ReceiptFiling, ...]
    status: Literal["complete"]


class AcquisitionReceiptV1(FrozenModel):
    schema_version: Literal["sec-corpus-acquisition-receipt.v1"]
    run_id: str
    source_policy_id: Literal["sec-edgar.public-data"]
    symbols: tuple[str, ...]
    max_filings_per_company: int | None
    date_from: date | None
    date_to: date | None
    include_all_forms: bool
    downloaded: int
    reused: int
    failed: int
    requests: tuple[dict[str, object], ...]


class OperationArtifactV1(InventoryArtifact):
    state: Literal["downloaded", "reused"]


class OperationInventoryV1(FrozenModel):
    """Immutable inventory of one exact acquisition operation (#1008)."""

    schema_version: Literal["sec-exact-acquisition-inventory.v1"] = "sec-exact-acquisition-inventory.v1"
    operation_id: str
    artifacts: tuple[OperationArtifactV1, ...]


class OperationFilingV1(FrozenModel):
    accession: str
    form: str
    filing_date: date | None
    acceptance_time: str | None
    primary_document: str | None
    outcome: Literal["downloaded", "reused", "failed", "gap"]
    error_code: str | None


class OperationReceiptV1(FrozenModel):
    """Terminal receipt of one exact acquisition operation, including failures."""

    schema_version: Literal["sec-exact-acquisition-receipt.v1"] = "sec-exact-acquisition-receipt.v1"
    operation_id: str
    source_policy_id: Literal["sec-edgar.public-data"] = "sec-edgar.public-data"
    preflight_digest: str
    cik: str
    symbol: str | None
    cutoff: str
    forms: tuple[str, ...]
    limits: dict[str, int]
    status: Literal["complete", "failed"]
    stage: Literal["bounds", "metadata", "filings"] | None
    error_code: str | None
    filings: tuple[OperationFilingV1, ...]
    inventory_relative_path: str
    inventory_sha256: str
    bytes: dict[str, int]
    requests: tuple[dict[str, object], ...]


class FrozenOperationReference(FrozenModel):
    receipt_relative_path: str
    receipt_sha256: str
    inventory_relative_path: str
    inventory_sha256: str


class CorpusAdmissionPlanV2(FrozenModel):
    """Admission pinned to immutable operation inventories, not the mutable V1 inventory."""

    schema_version: Literal["corpus-admission-plan.v2"] = "corpus-admission-plan.v2"
    adapter_version: Literal["sec-exact-acquisition-admission-adapter.v1"] = "sec-exact-acquisition-admission-adapter.v1"
    canonicalization_version: Literal["canonical-json.v1"] = "canonical-json.v1"
    operations: tuple[FrozenOperationReference, ...]
    source_policy: SourcePolicy
    source_policy_digest: str
    issuer_ciks: tuple[str, ...]
    admitted_forms: tuple[str, ...] = ADMITTED_FORMS
    admitted_media_types: tuple[str, ...] = ADMITTED_MEDIA_TYPES
    candidates: tuple[CorpusAdmissionCandidateV1, ...]

    @property
    def inventory_sha256(self) -> str:
        """One digest over the pinned operation inventories, in plan order."""
        joined = "\n".join(item.inventory_sha256 for item in self.operations)
        return hashlib.sha256(b"stock-mates:operation-inventories:v1\0" + joined.encode()).hexdigest()


def canonical_bytes(value: BaseModel) -> bytes:
    return json.dumps(value.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def canonical_digest(value: BaseModel) -> str:
    schema = "source-policy.v1" if isinstance(value, SourcePolicy) else getattr(value, "schema_version", None)
    if schema not in _DOMAINS:
        raise ValueError("Unsupported canonical digest contract.")
    return hashlib.sha256(_DOMAINS[schema] + canonical_bytes(value)).hexdigest()


def build_admission_plan(
    *, corpus_root: Path, receipt_paths: Sequence[str], issuer_ciks: Sequence[str],
    date_from: date | None = None, date_to: date | None = None,
) -> CorpusAdmissionPlanV1:
    return _build_plan(corpus_root, receipt_paths, issuer_ciks, date_from, date_to, _current_sec_policy())


def build_admission_plan_v2(
    *, corpus_root: Path, operation_receipt_paths: Sequence[str], issuer_ciks: Sequence[str],
    admitted_forms: Sequence[str] = ADMITTED_FORMS,
) -> CorpusAdmissionPlanV2:
    """Admit candidates from immutable exact-acquisition operations (#1008), narrowed to ``admitted_forms`` (#1145)."""
    return _build_plan_v2(corpus_root, operation_receipt_paths, issuer_ciks, _current_sec_policy(), tuple(admitted_forms))


def freeze_admission_plan(corpus_root: Path, plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2, *, expected_plan_digest: str) -> Path:
    digest = canonical_digest(plan)
    _require_digest(digest, expected_plan_digest)
    destination = _root(corpus_root) / ADMISSION_ROOT / "plans" / f"{digest}.json"
    _publish_file(_root(corpus_root), destination, canonical_bytes(plan))
    _verify_bytes(destination, canonical_bytes(plan), "plan_write_failed")
    return destination


def admit_corpus(corpus_root: Path, *, plan_relative_path: str, expected_plan_digest: str) -> AdmissionResult:
    root = _root(corpus_root)
    plan = _load_plan(root, plan_relative_path)
    plan_digest = canonical_digest(plan)
    _require_digest(plan_digest, expected_plan_digest)
    if _rebuild(root, plan) != plan:
        raise CorpusAdmissionError("candidate_universe_drift", "The frozen candidate universe changed.")
    manifest = _manifest(plan, plan_digest)
    manifest_digest = canonical_digest(manifest)
    receipt = _admission_receipt(plan, plan_digest, manifest_digest)
    directory = root / ADMISSION_ROOT / "admissions" / plan_digest
    _publish_directory(directory, manifest, receipt)
    manifest_path = directory / "corpus-admission-manifest-v1.json"
    receipt_path = directory / "corpus-admission-receipt-v1.json"
    _verify_bytes(manifest_path, canonical_bytes(manifest), "admission_write_failed")
    _verify_bytes(receipt_path, canonical_bytes(receipt), "admission_write_failed")
    return AdmissionResult(plan_digest=plan_digest, manifest_digest=manifest_digest, admitted=receipt.admitted, rejected=receipt.rejected, manifest_path=manifest_path, receipt_path=receipt_path)


def verify_admission(corpus_root: Path, *, plan_relative_path: str, expected_plan_digest: str) -> AdmissionVerification:
    root = _root(corpus_root)
    plan = _load_plan(root, plan_relative_path)
    plan_digest = canonical_digest(plan)
    _require_digest(plan_digest, expected_plan_digest)
    if _rebuild(root, plan) != plan:
        raise CorpusAdmissionError("candidate_universe_drift", "The frozen candidate universe changed.")
    directory = root / ADMISSION_ROOT / "admissions" / plan_digest
    manifest = _load_model(directory / "corpus-admission-manifest-v1.json", CorpusAdmissionManifestV1, "invalid_admission_manifest")
    receipt = _load_model(directory / "corpus-admission-receipt-v1.json", CorpusAdmissionReceiptV1, "invalid_admission_receipt")
    expected_manifest = _manifest(plan, plan_digest)
    if manifest != expected_manifest:
        raise CorpusAdmissionError("admission_manifest_mismatch", "The admission manifest is invalid.")
    manifest_digest = canonical_digest(manifest)
    if receipt != _admission_receipt(plan, plan_digest, manifest_digest):
        raise CorpusAdmissionError("admission_receipt_mismatch", "The admission receipt is invalid.")
    return AdmissionVerification(plan_digest=plan_digest, manifest_digest=manifest_digest, admitted=receipt.admitted, rejected=receipt.rejected)


def _build_plan(root_arg: Path, receipt_paths: Sequence[str], issuer_ciks: Sequence[str], date_from: date | None, date_to: date | None, policy: SourcePolicy) -> CorpusAdmissionPlanV1:
    root = _root(root_arg)
    if not receipt_paths or len(set(receipt_paths)) != len(receipt_paths):
        raise CorpusAdmissionError("invalid_receipt_selection", "Acquisition receipt selection is invalid.")
    ciks = tuple(sorted(set(issuer_ciks)))
    if not ciks or any(not _CIK.fullmatch(item) for item in ciks):
        raise CorpusAdmissionError("invalid_issuer_scope", "Issuer scope is invalid.")
    if (date_from is None) != (date_to is None) or (date_from and date_to and date_from > date_to):
        raise CorpusAdmissionError("invalid_date_scope", "Filing date scope is invalid.")
    _validate_policy(policy)
    inventory_path = _safe_path(root, INVENTORY_PATH, "invalid_inventory")
    inventory_bytes = _read_regular(inventory_path, root, "invalid_inventory")
    inventory = _parse(inventory_bytes, InventoryV1, "invalid_inventory")
    by_role: dict[str, list[InventoryArtifact]] = {}
    seen_urls: set[str] = set()
    seen_roles: set[str] = set()
    for artifact in inventory.artifacts:
        if artifact.source_url in seen_urls or artifact.artifact_role in seen_roles:
            raise CorpusAdmissionError("invalid_inventory", "The SEC corpus inventory is invalid.")
        seen_urls.add(artifact.source_url); seen_roles.add(artifact.artifact_role)
        by_role.setdefault(artifact.artifact_role, []).append(artifact)
    refs: list[FrozenReceiptReference] = []
    candidates: dict[str, CorpusAdmissionCandidateV1] = {}
    for relative in receipt_paths:
        receipt_bytes = _read_regular(_safe_path(root, relative, "invalid_acquisition_receipt"), root, "invalid_acquisition_receipt")
        receipt_digest = hashlib.sha256(receipt_bytes).hexdigest()
        receipt = _parse(receipt_bytes, AcquisitionReceiptV1, "invalid_acquisition_receipt")
        refs.append(FrozenReceiptReference(relative_path=relative, sha256=receipt_digest))
        for summary in _summaries(receipt.requests, receipt.symbols):
            if summary.selected_filings != len(summary.filings) or not _CIK.fullmatch(summary.cik):
                raise CorpusAdmissionError("invalid_acquisition_receipt", "An acquisition receipt is invalid.")
            for filing in summary.filings:
                if filing.primary_document is None:
                    continue
                _merge_candidate(candidates, _candidate(root, summary.cik, filing, receipt_digest, by_role, ciks, date_from, date_to), receipt_digest)
    return CorpusAdmissionPlanV1(
        inventory_sha256=hashlib.sha256(inventory_bytes).hexdigest(), receipts=tuple(refs),
        source_policy=policy, source_policy_digest=canonical_digest(policy), issuer_ciks=ciks,
        date_from=date_from, date_to=date_to, candidates=tuple(candidates[key] for key in sorted(candidates)),
    )


def _candidate(root: Path, cik: str, filing: ReceiptFiling, receipt_digest: str, by_role: dict[str, list[InventoryArtifact]], ciks: tuple[str, ...], date_from: date | None, date_to: date | None, forms: tuple[str, ...] = ADMITTED_FORMS) -> CorpusAdmissionCandidateV1:
    filename = filing.primary_document
    if not _ACCESSION.fullmatch(filing.accession) or filename is None:
        raise CorpusAdmissionError("invalid_acquisition_receipt", "An acquisition receipt is invalid.")
    if is_path_bearing_xsl_primary_document(filename):
        indexes = by_role.get(f"issuers/CIK{cik}/filings/{filing.accession}/index", [])
        if len(indexes) != 1:
            raise CorpusAdmissionError("candidate_artifact_ambiguous", "A candidate does not have one exact inventory artifact.")
        index = indexes[0]
        index_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{filing.accession.replace('-', '')}/index.json"
        if index.source_url != index_url or index.media_type != "application/json" or not _DIGEST.fullmatch(index.sha256) or index.byte_count < 0:
            raise CorpusAdmissionError("invalid_inventory", "The SEC corpus inventory is invalid.")
        content = _verify_blob(root, index)
        try:
            filename = resolve_ownership_xml_primary(
                declared_primary=filename,
                index_root_names=parse_sec_accession_index_root_names(json.loads(content)),
            )
        except (UnicodeDecodeError, json.JSONDecodeError, SecOwnershipPrimaryResolutionError):
            raise CorpusAdmissionError("invalid_acquisition_receipt", "An acquisition receipt is invalid.") from None
    if not _FILENAME.fullmatch(filename) or filename in {".", ".."} or "/" in filename or "\\" in filename:
        raise CorpusAdmissionError("invalid_acquisition_receipt", "An acquisition receipt is invalid.")
    role = f"issuers/CIK{cik}/filings/{filing.accession}/primary/{filename}"
    matches = by_role.get(role, [])
    if len(matches) != 1:
        raise CorpusAdmissionError("candidate_artifact_ambiguous", "A candidate does not have one exact inventory artifact.")
    artifact = matches[0]
    if not _DIGEST.fullmatch(artifact.sha256) or artifact.byte_count < 0:
        raise CorpusAdmissionError("invalid_inventory", "The SEC corpus inventory is invalid.")
    _verify_blob(root, artifact)
    expected_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{filing.accession.replace('-', '')}/{filename}"
    reason = _reason(cik, filing.filing_date, artifact.source_url, expected_url, filing.form, artifact.media_type, ciks, date_from, date_to, forms)
    return CorpusAdmissionCandidateV1(
        candidate_id=f"sec-edgar:{cik}:{filing.accession}:{filename}", cik=cik,
        accession=filing.accession, form=filing.form, filing_date=filing.filing_date, primary_filename=filename,
        source_url=artifact.source_url, artifact_role=role, blob_relative_path=artifact.relative_path,
        media_type=artifact.media_type, byte_count=artifact.byte_count, sha256=artifact.sha256,
        receipt_digests=(receipt_digest,), rejection_reason=reason,
    )


def _merge_candidate(candidates: dict[str, CorpusAdmissionCandidateV1], item: CorpusAdmissionCandidateV1, receipt_digest: str) -> None:
    existing = candidates.get(item.candidate_id)
    if existing:
        if receipt_digest in existing.receipt_digests:
            raise CorpusAdmissionError("candidate_identity_conflict", "One acquisition receipt repeats a candidate identity.")
        if existing.model_copy(update={"receipt_digests": ()}) != item.model_copy(update={"receipt_digests": ()}):
            raise CorpusAdmissionError("candidate_identity_conflict", "Acquisition receipts conflict for one candidate.")
        item = existing.model_copy(update={"receipt_digests": tuple(sorted(set(existing.receipt_digests + item.receipt_digests)))})
    candidates[item.candidate_id] = item


def _build_plan_v2(root_arg: Path, receipt_paths: Sequence[str], issuer_ciks: Sequence[str], policy: SourcePolicy, forms: tuple[str, ...] = ADMITTED_FORMS) -> CorpusAdmissionPlanV2:
    if not forms or not set(forms) <= set(ADMITTED_FORMS):
        raise CorpusAdmissionError("invalid_admitted_forms", "The admitted forms are invalid.")
    root = _root(root_arg)
    if not receipt_paths or len(set(receipt_paths)) != len(receipt_paths):
        raise CorpusAdmissionError("invalid_receipt_selection", "Acquisition receipt selection is invalid.")
    ciks = tuple(sorted(set(issuer_ciks)))
    if not ciks or any(not _CIK.fullmatch(item) for item in ciks):
        raise CorpusAdmissionError("invalid_issuer_scope", "Issuer scope is invalid.")
    _validate_policy(policy)
    refs: list[FrozenOperationReference] = []
    candidates: dict[str, CorpusAdmissionCandidateV1] = {}
    for relative in receipt_paths:
        receipt_bytes = _read_regular(_safe_path(root, relative, "invalid_operation_receipt"), root, "invalid_operation_receipt")
        receipt_digest = hashlib.sha256(receipt_bytes).hexdigest()
        receipt = _parse(receipt_bytes, OperationReceiptV1, "invalid_operation_receipt")
        if not _CIK.fullmatch(receipt.cik):
            raise CorpusAdmissionError("invalid_operation_receipt", "An operation receipt is invalid.")
        inventory_bytes = _read_regular(_safe_path(root, receipt.inventory_relative_path, "invalid_operation_inventory"), root, "invalid_operation_inventory")
        if hashlib.sha256(inventory_bytes).hexdigest() != receipt.inventory_sha256:
            raise CorpusAdmissionError("operation_inventory_mismatch", "An operation inventory does not match its receipt.")
        inventory = _parse(inventory_bytes, OperationInventoryV1, "invalid_operation_inventory")
        by_role: dict[str, list[InventoryArtifact]] = {}
        for artifact in inventory.artifacts:
            if inventory.operation_id != receipt.operation_id or artifact.artifact_role in by_role:
                raise CorpusAdmissionError("invalid_operation_inventory", "An operation inventory is invalid.")
            by_role[artifact.artifact_role] = [artifact]
        refs.append(FrozenOperationReference(receipt_relative_path=relative, receipt_sha256=receipt_digest, inventory_relative_path=receipt.inventory_relative_path, inventory_sha256=receipt.inventory_sha256))
        for filing in receipt.filings:
            if filing.outcome not in {"downloaded", "reused"} or filing.primary_document is None:
                continue
            if filing.filing_date is None:
                raise CorpusAdmissionError("invalid_operation_receipt", "An operation receipt is invalid.")
            item = _candidate(root, receipt.cik, ReceiptFiling(accession=filing.accession, form=filing.form, filing_date=filing.filing_date, primary_document=filing.primary_document), receipt_digest, by_role, ciks, None, None, forms)
            _merge_candidate(candidates, item, receipt_digest)
    return CorpusAdmissionPlanV2(
        operations=tuple(refs), source_policy=policy, source_policy_digest=canonical_digest(policy),
        issuer_ciks=ciks, admitted_forms=forms, candidates=tuple(candidates[key] for key in sorted(candidates)),
    )


def _summaries(entries: Sequence[dict[str, object]], expected_symbols: Sequence[str]) -> tuple[IssuerSummary, ...]:
    summaries: list[IssuerSummary] = []
    terminals: set[str] = set()
    for entry in entries:
        keys = set(entry)
        try:
            if keys == {"source_url", "attempt", "status_code"} and isinstance(entry["source_url"], str) and isinstance(entry["attempt"], int) and isinstance(entry["status_code"], int):
                continue
            if keys == {"source_url", "attempt", "status_code", "retryable"} and isinstance(entry["source_url"], str) and isinstance(entry["attempt"], int) and (entry["status_code"] is None or isinstance(entry["status_code"], int)) and isinstance(entry["retryable"], bool):
                continue
            if keys == {"symbol", "status"} and entry.get("status") == "unresolved" and isinstance(entry["symbol"], str):
                symbol = entry["symbol"]
                if symbol in terminals: raise ValueError
                terminals.add(symbol)
                continue
            if keys == {"symbol", "accession", "status", "error_code"} and entry.get("status") == "failed" and all(isinstance(entry[key], str) for key in ("symbol", "accession", "error_code")):
                continue
            if keys == {"symbol", "cik", "company_name", "selected_filings", "filings", "status"}:
                summary = IssuerSummary.model_validate(entry)
                if summary.symbol in terminals: raise ValueError
                terminals.add(summary.symbol); summaries.append(summary); continue
        except (KeyError, TypeError, ValueError, ValidationError):
            pass
        raise CorpusAdmissionError("invalid_acquisition_receipt", "An acquisition receipt is invalid.")
    if not summaries or terminals != set(expected_symbols) or len(terminals) != len(expected_symbols):
        raise CorpusAdmissionError("invalid_acquisition_receipt", "An acquisition receipt is invalid.")
    return tuple(summaries)


def _reason(cik: str, filing_date: date, source: str, expected_source: str, form: str, media: str, ciks: tuple[str, ...], date_from: date | None, date_to: date | None, forms: tuple[str, ...] = ADMITTED_FORMS) -> RejectionReason | None:
    if cik not in ciks: return "issuer_not_admitted"
    if date_from and date_to and not date_from <= filing_date <= date_to: return "filing_date_not_admitted"
    if source != expected_source or not source.startswith("https://www.sec.gov/Archives/edgar/data/"): return "source_not_admitted"
    if form not in forms: return "form_not_admitted"
    if media not in ADMITTED_MEDIA_TYPES: return "media_type_not_admitted"
    return None


def _manifest(plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2, digest: str) -> CorpusAdmissionManifestV1:
    return CorpusAdmissionManifestV1(plan_digest=digest, inventory_sha256=plan.inventory_sha256, entries=tuple(CorpusAdmissionDispositionV1(candidate=item, disposition="rejected" if item.rejection_reason else "admitted", rejection_reason=item.rejection_reason) for item in plan.candidates))


def _admission_receipt(plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2, plan_digest: str, manifest_digest: str) -> CorpusAdmissionReceiptV1:
    rejected = sum(item.rejection_reason is not None for item in plan.candidates)
    digests = tuple(item.receipt_sha256 for item in plan.operations) if isinstance(plan, CorpusAdmissionPlanV2) else tuple(item.sha256 for item in plan.receipts)
    return CorpusAdmissionReceiptV1(plan_digest=plan_digest, manifest_digest=manifest_digest, acquisition_receipt_digests=digests, admitted=len(plan.candidates) - rejected, rejected=rejected)


def _rebuild(root: Path, plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2) -> CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2:
    if isinstance(plan, CorpusAdmissionPlanV2):
        return _build_plan_v2(root, tuple(item.receipt_relative_path for item in plan.operations), plan.issuer_ciks, plan.source_policy, tuple(plan.admitted_forms))
    return _build_plan(root, tuple(item.relative_path for item in plan.receipts), plan.issuer_ciks, plan.date_from, plan.date_to, plan.source_policy)


def _current_sec_policy() -> SourcePolicy:
    policy = next((item for item in build_static_registry().source_policies if item.policy_id == "sec-edgar.public-data"), None)
    if policy is None:
        raise CorpusAdmissionError("source_policy_unavailable", "The SEC source policy is unavailable.")
    _validate_policy(policy); return policy


def _validate_policy(policy: SourcePolicy) -> None:
    if policy.policy_id != "sec-edgar.public-data" or policy.policy_review_status is not PolicyReviewStatus.REVIEWED or policy.storage is not PolicyDecision.ALLOWED or policy.internal_analysis is not PolicyDecision.ALLOWED:
        raise CorpusAdmissionError("source_policy_not_admitted", "The SEC source policy is not admitted.")


def _verify_blob(root: Path, artifact: InventoryArtifact) -> bytes:
    match = _BLOB.fullmatch(artifact.relative_path)
    if not match or match.group(1) != artifact.sha256[:2] or match.group(2) != artifact.sha256:
        raise CorpusAdmissionError("unsafe_artifact_path", "An artifact path is unsafe.")
    content = _read_regular(_safe_path(root, artifact.relative_path, "unsafe_artifact_path"), root, "unsafe_artifact_path")
    if len(content) != artifact.byte_count or hashlib.sha256(content).hexdigest() != artifact.sha256:
        raise CorpusAdmissionError("artifact_integrity_failed", "A corpus artifact failed integrity verification.")
    return content


def _root(value: Path) -> Path:
    try: root = value.resolve(strict=True)
    except OSError: raise CorpusAdmissionError("corpus_root_invalid", "The SEC corpus root is invalid.") from None
    if not root.is_dir(): raise CorpusAdmissionError("corpus_root_invalid", "The SEC corpus root is invalid.")
    return root


def _safe_path(root: Path, relative: str, code: str) -> Path:
    pure = PurePosixPath(relative)
    if "\\" in relative or pure.is_absolute() or not pure.parts or any(part in {"", ".", ".."} for part in pure.parts):
        raise CorpusAdmissionError(code, "An external artifact path is invalid.")
    path = root.joinpath(*pure.parts)
    if not path.parent.resolve(strict=False).is_relative_to(root):
        raise CorpusAdmissionError(code, "An external artifact path is invalid.")
    return path


def _read_regular(path: Path, root: Path, code: str) -> bytes:
    try:
        current = root
        for part in path.relative_to(root).parts:
            current /= part; info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise CorpusAdmissionError(code, "An external artifact path is unsafe.")
        final_info = path.stat()
        if not stat.S_ISREG(final_info.st_mode) or final_info.st_nlink != 1:
            raise CorpusAdmissionError(code, "An external artifact is invalid.")
        return path.read_bytes()
    except CorpusAdmissionError: raise
    except OSError: raise CorpusAdmissionError(code, "An external artifact is unavailable.") from None


def _parse(content: bytes, model: type[BaseModel], code: str):
    try: return model.model_validate(json.loads(content.decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError):
        raise CorpusAdmissionError(code, "An external artifact contract is invalid.") from None


def _load_model(path: Path, model: type[BaseModel], code: str):
    root = path
    while root.parent != root and root.name != "derived":
        root = root.parent
    if root.name != "derived":
        raise CorpusAdmissionError(code, "An admission artifact path is invalid.")
    root = root.parent
    content = _read_regular(path, root, code)
    return _parse(content, model, code)


def _load_plan(root: Path, relative: str) -> CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2:
    content = _read_regular(_safe_path(root, relative, "invalid_admission_plan"), root, "invalid_admission_plan")
    plan = parse_admission_plan(content)
    expected = (ADMISSION_ROOT / "plans" / f"{canonical_digest(plan)}.json").as_posix()
    if relative != expected: raise CorpusAdmissionError("invalid_admission_plan", "The admission plan path is invalid.")
    _validate_policy(plan.source_policy)
    if plan.source_policy_digest != canonical_digest(plan.source_policy): raise CorpusAdmissionError("source_policy_digest_mismatch", "The source policy digest is invalid.")
    return plan


def parse_admission_plan(content: bytes) -> CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2:
    try: version = json.loads(content.decode("utf-8")).get("schema_version")
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError): version = None
    return _parse(content, CorpusAdmissionPlanV2 if version == "corpus-admission-plan.v2" else CorpusAdmissionPlanV1, "invalid_admission_plan")


def _require_digest(actual: str, expected: str) -> None:
    if not _DIGEST.fullmatch(expected) or actual != expected: raise CorpusAdmissionError("plan_digest_mismatch", "The expected admission plan digest does not match.")


def _prepare_directory(root: Path, directory: Path) -> None:
    try: relative = directory.relative_to(root)
    except ValueError: raise CorpusAdmissionError("unsafe_output_path", "An admission output path is unsafe.") from None
    current = root
    for part in relative.parts:
        current /= part
        try: current.mkdir()
        except FileExistsError: pass
        try: info = current.lstat()
        except OSError: raise CorpusAdmissionError("output_write_failed", "An admission output directory is unavailable.") from None
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise CorpusAdmissionError("unsafe_output_path", "An admission output path is unsafe.")


def _publish_file(root: Path, destination: Path, content: bytes) -> None:
    _prepare_directory(root, destination.parent)
    if destination.exists(): raise CorpusAdmissionError("output_exists", "An admission output already exists.")
    temporary = destination.with_name(f".{destination.name}.part-{uuid4().hex}")
    try:
        with temporary.open("xb") as handle: handle.write(content); handle.flush(); os.fsync(handle.fileno())
        try: link_file(temporary, destination)
        except FileExistsError: raise CorpusAdmissionError("output_exists", "An admission output already exists.") from None
        except PublishRefused as error: raise CorpusAdmissionError(error.code, "An admission output could not be published on this volume.") from error
        except OSError as error: raise CorpusAdmissionError("output_write_failed", "An admission output could not be written.") from error
    finally: temporary.unlink(missing_ok=True)


def _publish_directory(destination: Path, manifest: CorpusAdmissionManifestV1, receipt: CorpusAdmissionReceiptV1) -> None:
    root = destination
    while root.parent != root and root.name != "derived": root = root.parent
    if root.name != "derived": raise CorpusAdmissionError("unsafe_output_path", "An admission output path is unsafe.")
    _prepare_directory(root.parent, destination.parent)
    if destination.exists(): raise CorpusAdmissionError("output_exists", "An admission output already exists.")
    temporary = destination.parent / f".part-{uuid4().hex}"; temporary.mkdir()
    try:
        for name, content in (("corpus-admission-manifest-v1.json", canonical_bytes(manifest)), ("corpus-admission-receipt-v1.json", canonical_bytes(receipt))):
            with (temporary / name).open("xb") as handle: handle.write(content); handle.flush(); os.fsync(handle.fileno())
        try: rename_directory(temporary, destination)
        except PublishRefused as error:
            if destination.exists(): raise CorpusAdmissionError("output_exists", "An admission output already exists.") from None
            raise CorpusAdmissionError(error.code, "Admission outputs could not be published: a file is in use or access is denied.") from error
        except OSError as error:
            if destination.exists(): raise CorpusAdmissionError("output_exists", "An admission output already exists.") from None
            raise CorpusAdmissionError("output_write_failed", "Admission outputs could not be written.") from error
    finally:
        if temporary.exists():
            for name in (
                "corpus-admission-manifest-v1.json",
                "corpus-admission-receipt-v1.json",
            ):
                (temporary / name).unlink(missing_ok=True)
            temporary.rmdir()


def _verify_bytes(path: Path, expected: bytes, code: str) -> None:
    try: actual = path.read_bytes()
    except OSError: raise CorpusAdmissionError(code, "An admission output could not be verified.") from None
    if actual != expected: raise CorpusAdmissionError(code, "An admission output could not be verified.")
