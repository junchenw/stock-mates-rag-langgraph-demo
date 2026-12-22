"""Exact bounded acquisition of the SEC freshness preflight's missing raw sources (#1008).

Only digest-verified ``acquire_raw`` requirements select filings; Archive URLs are
built deterministically from the issuer CIK, accession and official primary
document. Mutable ticker/Submissions/Companyfacts observations are refreshed on
every operation, while verified immutable filing content is reused. Each operation
writes a create-only inventory and terminal receipt under
``operations/acquisitions/<operation_id>/``; the mutable V1 inventory is never touched.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Callable, Iterator
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from stock_mates import file_lock
from stock_mates.grounded_research.corpus_admission import (
    ADMITTED_FORMS,
    OperationArtifactV1,
    OperationFilingV1,
    OperationInventoryV1,
    OperationReceiptV1,
)
from stock_mates.research.canonical import canonical_json_digest_v1
from stock_mates.research.sec_freshness_preflight import (
    ArtifactStateV1,
    LocalFilingStateV1,
    LocalReadinessV1,
    SecFreshnessPreflightV1,
)
from stock_mates.retrieval.sec_ownership_primary import (
    SecOwnershipPrimaryResolutionError,
    parse_sec_accession_index_root_names,
)
from stock_mates.sec_corpus import blob_store_lock
from stock_mates.sec_corpus_acquisition import (
    RequestBudget,
    SecCorpusAcquisitionError,
    SecCorpusDownloader,
)

OPERATIONS_ROOT = Path("operations/acquisitions")
_LOCKS_ROOT = Path("operations/locks")
_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{name}"
_METADATA_PAGES = 3
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
_JSON = "application/json"
_HTML = "text/html"


class AcquisitionLimitsV1(BaseModel):
    """Finite bounds required before any SEC request is dispatched."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_requests: int = Field(gt=0)
    max_metadata_pages: int = Field(gt=0)
    max_documents: int = Field(gt=0)
    max_artifact_bytes: int = Field(gt=0)
    max_total_bytes: int = Field(gt=0)
    max_retries: int = Field(ge=0, le=5)
    max_elapsed_seconds: int = Field(gt=0)


@dataclass(frozen=True)
class ExactAcquisitionResult:
    operation_id: str
    status: str
    error_code: str | None
    downloaded: int
    reused: int
    failed: int
    gaps: int
    bytes: dict[str, int]
    receipt_path: Path


@dataclass
class _Operation:
    budget: RequestBudget
    deadline: float
    requests: list[dict[str, object]] = field(default_factory=list)
    artifacts: dict[str, OperationArtifactV1] = field(default_factory=dict)
    filings: list[OperationFilingV1] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=lambda: dict.fromkeys(
        ("downloaded", "new_unique_raw", "reused", "metadata", "temporary_peak"), 0))


def preflight_digest(preflight: SecFreshnessPreflightV1) -> str:
    return canonical_json_digest_v1(
        "stock-mates.sec-freshness-preflight.v1",
        preflight.model_dump(mode="json", exclude={"digest"}))


def acquire_exact_sec_sources(
    *,
    downloader: SecCorpusDownloader,
    preflight: SecFreshnessPreflightV1,
    limits: AcquisitionLimitsV1,
    live: bool,
    now: Callable[[], str] | None = None,
) -> ExactAcquisitionResult:
    if not live:
        raise SecCorpusAcquisitionError("live_gate_required", "Live SEC acquisition requires --live.")
    if preflight_digest(preflight) != preflight.digest:
        raise SecCorpusAcquisitionError("preflight_digest_mismatch", "The freshness preflight digest is invalid.")
    clock = now or _utc_now
    forms = {item.accession: item.form for item in preflight.filings}
    accepted = {item.accession: item.provenance.acceptance_time for item in preflight.filings}
    selected, gaps = [], []
    for requirement in preflight.requirements:
        if requirement.kind != "acquire_raw":
            continue
        form = forms[requirement.accession]
        if form in ADMITTED_FORMS:
            selected.append(requirement)
        else:
            gaps.append(OperationFilingV1(
                accession=requirement.accession, form=form, filing_date=None, acceptance_time=None,
                primary_document=requirement.primary_document, outcome="gap",
                error_code="form_not_admitted"))
    operation = _Operation(
        budget=RequestBudget(limits.max_requests, limits.max_total_bytes),
        deadline=downloader._monotonic() + limits.max_elapsed_seconds)
    operation.filings.extend(gaps)
    # Accession locks are taken in sorted order and held until the operation record is
    # published, so an equivalent concurrent operation sees the completed work and reuses it.
    with ExitStack() as locks:
        return _run(downloader, operation, preflight, limits, selected, forms, accepted, locks, clock)


def _run(downloader, operation, preflight, limits, selected, forms, accepted, locks, clock):
    root = downloader.corpus_root
    cik = preflight.request.cik
    symbol = None
    stage, error_code = "bounds", None
    try:
        worst_case = (_METADATA_PAGES + 2 * len(selected)) * (limits.max_retries + 1)
        if (worst_case > limits.max_requests or len(selected) > limits.max_documents
                or _METADATA_PAGES > limits.max_metadata_pages):
            raise SecCorpusAcquisitionError("bounds_insufficient", "The acquisition limits cannot cover the request.")
        stage = "metadata"
        symbol, official = _refresh_metadata(downloader, operation, limits, cik, clock)
        stage = "filings"
        for requirement in selected:
            locks.enter_context(_accession_lock(
                root, cik, requirement.accession, operation.deadline, downloader._monotonic))
            filing = _acquire_filing(downloader, operation, limits, cik, requirement,
                                     forms[requirement.accession], accepted[requirement.accession],
                                     official, clock)
            operation.filings.append(filing)
    except SecCorpusAcquisitionError as error:
        error_code = error.code
    except OSError:
        error_code = "storage_failed"
    if error_code is None:
        stage = None
    elif stage == "filings":
        done = {item.accession for item in operation.filings}
        operation.filings.extend(
            OperationFilingV1(accession=item.accession, form=forms[item.accession], filing_date=None,
                              acceptance_time=None, primary_document=item.primary_document,
                              outcome="failed", error_code=error_code)
            for item in selected if item.accession not in done)
    return _publish(root, operation, preflight, limits, symbol, stage, error_code, clock)


def collect_raw_readiness(corpus_root: Path, cik: str) -> LocalReadinessV1:
    """Raw-only local readiness from operation records; processing steps are not owned here."""
    root = corpus_root.resolve(strict=True)
    states: dict[str, LocalFilingStateV1] = {}
    for receipt, artifacts in _operations(root):
        if receipt.cik != cik:
            continue
        for filing in receipt.filings:
            if filing.outcome not in {"downloaded", "reused"} or filing.primary_document is None:
                continue
            base = f"issuers/CIK{cik}/filings/{filing.accession}"
            index = _artifact_state(root, artifacts.get(f"{base}/index"))
            primary = _artifact_state(root, artifacts.get(f"{base}/primary/{filing.primary_document}"))
            state = LocalFilingStateV1(
                cik=cik, accession=filing.accession, form=filing.form,
                acceptance_time=filing.acceptance_time, primary_document=filing.primary_document,
                index_artifact=index, primary_artifact=primary,
                admitted=False, extracted=False, v3_member=False)
            current = states.get(filing.accession)
            if current is None or (not _complete(current) and _complete(state)):
                states[filing.accession] = state
    return LocalReadinessV1(
        filings=tuple(states[key] for key in sorted(states)), index_status="absent",
        financial_observations_present=False)


def _refresh_metadata(downloader, operation, limits, cik, clock):
    tickers = _fetch_json(downloader, operation, limits, _TICKERS_URL, "catalog/company-tickers", clock)
    submissions = _fetch_json(downloader, operation, limits, _SUBMISSIONS_URL.format(cik=cik),
                              f"issuers/CIK{cik}/submissions", clock)
    facts = _fetch_json(downloader, operation, limits, _COMPANYFACTS_URL.format(cik=cik),
                        f"issuers/CIK{cik}/companyfacts", clock)
    if _normal_cik(submissions.get("cik")) != cik or _normal_cik(facts.get("cik")) != cik:
        raise SecCorpusAcquisitionError("wrong_issuer", "SEC metadata names a different issuer.")
    symbol = next((item["ticker"] for item in tickers.values()
                   if isinstance(item, dict) and _normal_cik(item.get("cik_str")) == cik
                   and isinstance(item.get("ticker"), str)), None)
    try:
        recent = submissions["filings"]["recent"]
        rows = zip(recent["accessionNumber"], recent["form"], recent["filingDate"],
                   recent["primaryDocument"], strict=True)
        official = {row[0]: row for row in rows}
    except (KeyError, TypeError, ValueError):
        raise SecCorpusAcquisitionError("invalid_submissions", "SEC submissions metadata was invalid.") from None
    return symbol, official


def _acquire_filing(downloader, operation, limits, cik, requirement, form, acceptance_time, official, clock):
    accession = requirement.accession
    row = official.get(accession)
    if row is None or row[1] != form or (
            requirement.primary_document is not None and row[3] != requirement.primary_document):
        raise SecCorpusAcquisitionError("metadata_conflict", "Refreshed SEC metadata conflicts with the preflight.")
    primary = row[3]
    try:
        filing_date = date.fromisoformat(row[2])
    except (TypeError, ValueError):
        raise SecCorpusAcquisitionError("invalid_submissions", "SEC submissions metadata was invalid.") from None
    if not isinstance(primary, str) or not _FILENAME.fullmatch(primary):
        raise SecCorpusAcquisitionError("primary_document_invalid", "The SEC primary document is invalid.")
    base = f"issuers/CIK{cik}/filings/{accession}"
    archive = dict(cik=str(int(cik)), accession=accession.replace("-", ""))
    existing = _existing_artifacts(downloader.corpus_root, accession, primary,
                                   (f"{base}/index", f"{base}/primary/{primary}"))
    index = existing.get(f"{base}/index")
    if index is None:
        def check_index(content: bytes) -> None:
            try:
                names = parse_sec_accession_index_root_names(json.loads(content))
            except (UnicodeDecodeError, json.JSONDecodeError, SecOwnershipPrimaryResolutionError):
                raise SecCorpusAcquisitionError("invalid_index", "An SEC accession index was invalid.") from None
            if primary not in names:
                raise SecCorpusAcquisitionError(
                    "metadata_conflict", "The SEC accession index omits the primary document.")

        _fetch(downloader, operation, limits, _ARCHIVE_URL.format(name="index.json", **archive),
               f"{base}/index", _JSON, clock, check=check_index)
    else:
        _reuse(operation, index)
    document = existing.get(f"{base}/primary/{primary}")
    if document is None:
        _fetch(downloader, operation, limits, _ARCHIVE_URL.format(name=primary, **archive),
               f"{base}/primary/{primary}", _HTML, clock)
    else:
        _reuse(operation, document)
    outcome = "reused" if index is not None and document is not None else "downloaded"
    return OperationFilingV1(
        accession=accession, form=form, filing_date=filing_date, acceptance_time=acceptance_time,
        primary_document=primary, outcome=outcome, error_code=None)


def _fetch_json(downloader, operation, limits, url, role, clock) -> dict:
    content = _fetch(downloader, operation, limits, url, role, _JSON, clock, metadata=True)
    try:
        payload = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    if not isinstance(payload, dict):
        raise SecCorpusAcquisitionError("invalid_json", "An SEC JSON response was invalid.")
    return payload


def _fetch(downloader, operation, limits, url, role, media_type, clock, *, metadata=False, check=None) -> bytes:
    """Fetch, validate, then store and record; rejected content is never recorded for reuse."""
    counters = operation.counters
    before = operation.budget.received
    try:
        content, received_type = downloader._request_bounded(
            url, max_bytes=limits.max_artifact_bytes, max_retries=limits.max_retries,
            budget=operation.budget, deadline=operation.deadline, request_log=operation.requests)
    finally:
        counters["metadata"] += operation.budget.received - before if metadata else 0
    counters["temporary_peak"] = max(counters["temporary_peak"], len(content))
    if received_type != media_type:
        raise SecCorpusAcquisitionError("media_type_not_admitted", "An SEC response had an unexpected media type.")
    if check is not None:
        check(content)
    relative, created = _store_blob(downloader.corpus_root, content)
    counters["new_unique_raw"] += len(content) if created else 0
    operation.artifacts[role] = OperationArtifactV1(
        source_url=url, relative_path=relative, sha256=hashlib.sha256(content).hexdigest(),
        byte_count=len(content), media_type=media_type, acquired_at=clock(), artifact_role=role,
        state="downloaded")
    return content


def _reuse(operation: _Operation, artifact: OperationArtifactV1) -> None:
    operation.counters["reused"] += artifact.byte_count
    operation.artifacts[artifact.artifact_role] = artifact.model_copy(update={"state": "reused"})


def _store_blob(root: Path, content: bytes) -> tuple[str, bool]:
    """Create a content-addressed blob; an existing blob is verified, never overwritten."""
    digest = hashlib.sha256(content).hexdigest()
    relative = f"authoritative/blobs/sha256/{digest[:2]}/{digest}"
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{digest}.part-{uuid4().hex}")
    with blob_store_lock(root):
        try:
            with temporary.open("xb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, path)
                return relative, True
            except FileExistsError:
                if not _blob_matches(root, relative, digest, len(content)):
                    raise SecCorpusAcquisitionError(
                        "blob_integrity_failed", "An existing SEC blob failed verification.") from None
                return relative, False
        finally:
            temporary.unlink(missing_ok=True)


def _publish(root, operation, preflight, limits, symbol, stage, error_code, clock) -> ExactAcquisitionResult:
    operation_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    directory = root / OPERATIONS_ROOT / operation_id
    directory.mkdir(parents=True, exist_ok=False)
    inventory = OperationInventoryV1(
        operation_id=operation_id,
        artifacts=tuple(operation.artifacts[key] for key in sorted(operation.artifacts)))
    inventory_bytes = _json_bytes(inventory)
    _create(directory / "inventory.json", inventory_bytes)
    filings = sorted(operation.filings, key=lambda item: item.accession)
    receipt = OperationReceiptV1(
        operation_id=operation_id, preflight_digest=preflight.digest, cik=preflight.request.cik,
        symbol=symbol, cutoff=preflight.request.cutoff, forms=preflight.request.forms,
        limits=limits.model_dump(), status="failed" if error_code else "complete", stage=stage,
        error_code=error_code, filings=tuple(filings),
        inventory_relative_path=(OPERATIONS_ROOT / operation_id / "inventory.json").as_posix(),
        inventory_sha256=hashlib.sha256(inventory_bytes).hexdigest(),
        bytes=dict(operation.counters, downloaded=operation.budget.received, inventory=len(inventory_bytes)),
        requests=tuple(operation.requests))
    receipt_bytes = _json_bytes(receipt)
    receipt_path = directory / "receipt.json"
    _create(receipt_path, receipt_bytes)
    count = lambda outcome: sum(item.outcome == outcome for item in filings)  # noqa: E731
    return ExactAcquisitionResult(
        operation_id=operation_id, status=receipt.status, error_code=error_code,
        downloaded=count("downloaded"), reused=count("reused"), failed=count("failed"), gaps=count("gap"),
        bytes=dict(receipt.bytes, receipt=len(receipt_bytes)), receipt_path=receipt_path)


def _operations(root: Path) -> Iterator[tuple[OperationReceiptV1, dict[str, OperationArtifactV1]]]:
    """Valid operation records in creation order; malformed or mismatched ones are skipped."""
    directory = root / OPERATIONS_ROOT
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*/receipt.json")):
        try:
            receipt = OperationReceiptV1.model_validate_json(path.read_bytes())
            inventory_bytes = (root / receipt.inventory_relative_path).read_bytes()
            if hashlib.sha256(inventory_bytes).hexdigest() != receipt.inventory_sha256:
                continue
            inventory = OperationInventoryV1.model_validate_json(inventory_bytes)
        except (OSError, ValueError, ValidationError):
            continue
        yield receipt, {item.artifact_role: item for item in inventory.artifacts}


def _existing_artifacts(
        root: Path, accession: str, primary: str, roles: tuple[str, ...]) -> dict[str, OperationArtifactV1]:
    """Verified artifacts only from operations where this filing, with this primary, succeeded."""
    found: dict[str, OperationArtifactV1] = {}
    for receipt, artifacts in _operations(root):
        if not any(item.accession == accession and item.primary_document == primary
                   and item.outcome in {"downloaded", "reused"} for item in receipt.filings):
            continue
        for role in roles:
            item = artifacts.get(role)
            if item is not None and role not in found and _blob_matches(
                    root, item.relative_path, item.sha256, item.byte_count):
                found[role] = item
    return found


def _artifact_state(root: Path, item: OperationArtifactV1 | None) -> ArtifactStateV1 | None:
    if item is None:
        return None
    return ArtifactStateV1(
        sha256=item.sha256, byte_count=item.byte_count, media_type=item.media_type,
        verified=_blob_matches(root, item.relative_path, item.sha256, item.byte_count))


def _complete(state: LocalFilingStateV1) -> bool:
    return all(item is not None and item.verified for item in (state.index_artifact, state.primary_artifact))


def _blob_matches(root: Path, relative: str, sha256: str, byte_count: int) -> bool:
    if relative != f"authoritative/blobs/sha256/{sha256[:2]}/{sha256}":
        return False
    try:
        content = (root / relative).read_bytes()
    except OSError:
        return False
    return len(content) == byte_count and hashlib.sha256(content).hexdigest() == sha256


@contextmanager
def _accession_lock(
        root: Path, cik: str, accession: str, deadline: float, monotonic: Callable[[], float]) -> Iterator[None]:
    path = root / _LOCKS_ROOT / f"{cik}-{accession}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        while True:
            try:
                file_lock.lock(handle.fileno(), blocking=False)
                break
            except BlockingIOError:
                if monotonic() >= deadline:
                    raise SecCorpusAcquisitionError(
                        "elapsed_exhausted", "The acquisition time limit was reached.") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            file_lock.unlock(handle.fileno())


def _normal_cik(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    text = str(value).strip()
    return text.zfill(10) if text.isdigit() and len(text) <= 10 else None


def _json_bytes(model: BaseModel) -> bytes:
    return (json.dumps(model.model_dump(mode="json"), indent=2, sort_keys=True) + "\n").encode()


def _create(path: Path, content: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
