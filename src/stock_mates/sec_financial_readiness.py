"""Verified financial observations from retained SEC Companyfacts (#1010).

One #1008 acquisition operation supplies the exact Companyfacts and Submissions
bytes. The existing ``SecEdgarProvider`` parsers normalize them without any
transport, and only cutoff-eligible facts for the verified issuer are saved
through the existing annual, quarterly and key-metric repositories, in one
transaction under a per-issuer lock. Unchanged facts reuse their stored rows; a
different value for the same filing fact fails closed. Readiness is read from
stored rows only: downloaded bytes never make an issuer ready.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Callable, Iterator

import httpx
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from stock_mates import file_lock
from stock_mates.config import Settings
from stock_mates.data.exceptions import ProviderDataValidationError
from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider, TickerEntry
from stock_mates.financials.policy import resolve_sec_fundamental_policy
from stock_mates.grounded_research.corpus_admission import OperationInventoryV1, OperationReceiptV1
from stock_mates.research.canonical import parse_canonical_utc_timestamp_v1
from stock_mates.research.sec_freshness_preflight import SecFreshnessPreflightV1
from stock_mates.sec_exact_acquisition import OPERATIONS_ROOT, preflight_digest
from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.fundamental_history import AnnualFundamentalRepository
from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository

_LOCKS_ROOT = Path("operations/locks")
_OPERATION_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
_REQUIRED_METRICS = ("revenues", "net_income")
_ELIGIBLE_STATES = {"ready", "missing_raw", "retained_unprocessed"}
# Filing dates are US Eastern and the cutoff is UTC; without an acceptance time a
# fact is eligible only when filed at least this many days before the cutoff date.
_UNTIMED_MARGIN = timedelta(days=2)


class SecFinancialReadinessError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FinancialPreparationResult:
    status: str
    operation_id: str
    inserted: dict[str, int]
    existing: int
    excluded_after_cutoff: int
    excluded_unverified: int
    bytes: dict[str, int]


@dataclass(frozen=True)
class FinancialReadiness:
    ready: bool
    missing: tuple[str, ...]


def prepare_sec_financial_observations(
    corpus_root: Path,
    operation_id: str,
    *,
    symbol: str,
    cik: str,
    cutoff: str,
    session_factory: Callable[[], Session],
    settings: Settings,
    lock_timeout_seconds: float = 120.0,
) -> FinancialPreparationResult:
    root = corpus_root.resolve(strict=True)
    symbol = symbol.strip().upper()
    try:
        through = parse_canonical_utc_timestamp_v1(cutoff)
    except (TypeError, ValueError):
        raise SecFinancialReadinessError("invalid_request", "The cutoff is not canonical UTC.") from None
    if re.fullmatch(r"[0-9]{10}", cik) is None or int(cik) == 0:
        raise SecFinancialReadinessError("invalid_request", "The CIK is invalid.")
    facts, submissions, raw_bytes = _retained_payloads(root, operation_id, cik, cutoff)
    accepted = _acceptance_times(submissions)
    with _issuer_lock(root, cik, lock_timeout_seconds), session_factory() as session:
        identity = CompanyIdentityRepository(session).latest(symbol)
        if identity is None or identity.cik != cik:
            raise SecFinancialReadinessError(
                "identity_unavailable", "No verified company identity names this issuer.")
        metrics = _parse(settings, TickerEntry(
            symbol=symbol, cik=cik, company_name=identity.company_name, exchange=None), facts)
        policy = resolve_sec_fundamental_policy()
        repositories = {
            "annual": AnnualFundamentalRepository(session),
            "quarterly": QuarterlyFundamentalRepository(session),
            "key_metric": QuarterlyKeyMetricRepository(session),
        }
        stored = _stored_facts(repositories, symbol, cik, policy)
        database_before = _database_bytes(session)
        inserted = dict.fromkeys(repositories, 0)
        counts = dict(existing=0, after_cutoff=0, unverified=0)
        observation_bytes = 0
        seen: dict[tuple, Decimal] = {}
        for kind, metric in metrics:
            eligible = _eligible(metric, accepted, through)
            if eligible is None:
                counts["unverified"] += 1
                continue
            if not eligible:
                counts["after_cutoff"] += 1
                continue
            key = _fact_key(kind, metric.accession_number, metric.metric, metric.taxonomy, metric.tag,
                            metric.unit, metric.start_date, metric.end_date)
            value = metric.value
            prior = seen.get(key, stored.get(key))
            if prior is not None and prior != value:
                raise SecFinancialReadinessError(
                    "observation_conflict", "A filing fact has a different stored or retained value.")
            if prior is not None:
                counts["existing"] += 1
                continue
            try:
                row = repositories[kind].save(metric, source_policy=policy)
            except ValueError:
                raise SecFinancialReadinessError(
                    "observation_invalid", "A normalized observation failed repository validation.") from None
            seen[key] = value
            inserted[kind] += 1
            observation_bytes += len(row.observation_json.encode())
        session.commit()
        database_after = _database_bytes(session)
    return FinancialPreparationResult(
        status="prepared" if any(inserted.values()) else "reused", operation_id=operation_id,
        inserted=inserted, existing=counts["existing"], excluded_after_cutoff=counts["after_cutoff"],
        excluded_unverified=counts["unverified"],
        bytes=dict(raw_companyfacts=raw_bytes, observation_json=observation_bytes,
                   database_before=database_before, database_after=database_after,
                   database_growth=database_after - database_before))


def financial_readiness(
    session: Session, *, symbol: str, preflight: SecFreshnessPreflightV1,
) -> FinancialReadiness:
    """Stored figures for the annual anchor and every later eligible 10-Q: each of revenue and net
    income that any of those filings reports. ``missing`` names the gaps; report preparation records
    them and never refuses on them (#1129)."""
    if preflight_digest(preflight) != preflight.digest:
        raise SecFinancialReadinessError("preflight_digest_mismatch", "The freshness preflight digest is invalid.")
    anchor = preflight.coverage.anchor_accession
    if anchor is None:
        return FinancialReadiness(False, ("annual_anchor",))
    cik = preflight.request.cik
    through = parse_canonical_utc_timestamp_v1(preflight.request.cutoff).date()
    symbol = symbol.strip().upper()
    required = [("annual", anchor)] + [
        ("quarterly", item.accession) for item in preflight.filings
        if item.form == "10-Q" and item.state in _ELIGIBLE_STATES]
    policy = resolve_sec_fundamental_policy()
    try:
        present = {
            (kind, row.accession_number, row.metric)
            for kind, repository in (("annual", AnnualFundamentalRepository(session)),
                                     ("quarterly", QuarterlyFundamentalRepository(session)))
            for row in repository.list_for_symbol_and_policy(symbol, source_policy=policy)
            if row.cik == cik and row.filed_date <= through}
    except ValueError:
        raise SecFinancialReadinessError(
            "observation_invalid", "A stored observation failed verification.") from None
    # #1129: the window's own metrics. An issuer that never reports one concept in the window
    # (an unmapped revenue or net-income tag) is judged on the other; a metric the window reports
    # must be on every required filing, and an empty window lacks both.
    reported = tuple(metric for metric in _REQUIRED_METRICS
                     if any((kind, accession, metric) in present for kind, accession in required))
    missing = tuple(f"{kind}:{accession}:{metric}" for kind, accession in required
                    for metric in (reported or _REQUIRED_METRICS) if (kind, accession, metric) not in present)
    return FinancialReadiness(not missing, missing)


def _retained_payloads(root: Path, operation_id: str, cik: str, cutoff: str) -> tuple[dict, dict, int]:
    """Companyfacts and Submissions from one complete operation, verified by hash."""
    if _OPERATION_ID.fullmatch(operation_id) is None:
        raise SecFinancialReadinessError("operation_unavailable", "The acquisition operation id is invalid.")
    directory = root / OPERATIONS_ROOT / operation_id
    try:
        receipt = OperationReceiptV1.model_validate_json((directory / "receipt.json").read_bytes())
        inventory_bytes = (root / receipt.inventory_relative_path).read_bytes()
        if (receipt.operation_id != operation_id
                or receipt.inventory_relative_path != (OPERATIONS_ROOT / operation_id / "inventory.json").as_posix()
                or hashlib.sha256(inventory_bytes).hexdigest() != receipt.inventory_sha256):
            raise ValueError
        inventory = OperationInventoryV1.model_validate_json(inventory_bytes)
    except (OSError, ValueError, ValidationError):
        raise SecFinancialReadinessError(
            "operation_unavailable", "The acquisition operation is missing or failed verification.") from None
    try:
        covered = parse_canonical_utc_timestamp_v1(receipt.cutoff) >= parse_canonical_utc_timestamp_v1(cutoff)
    except (TypeError, ValueError):
        covered = False
    if receipt.status != "complete" or receipt.cik != cik or not covered:
        raise SecFinancialReadinessError(
            "operation_ineligible", "The acquisition operation does not cover this issuer and cutoff.")
    artifacts = {item.artifact_role: item for item in inventory.artifacts}
    payloads, raw_bytes = {}, 0
    for name in ("companyfacts", "submissions"):
        item = artifacts.get(f"issuers/CIK{cik}/{name}")
        content = None
        if item is not None and item.relative_path == f"authoritative/blobs/sha256/{item.sha256[:2]}/{item.sha256}":
            try:
                content = (root / item.relative_path).read_bytes()
            except OSError:
                content = None
        if (content is None or len(content) != item.byte_count
                or hashlib.sha256(content).hexdigest() != item.sha256):
            raise SecFinancialReadinessError(
                "retained_artifact_invalid", f"The retained SEC {name} failed verification.")
        try:
            payload = json.loads(content)
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or _normal_cik(payload.get("cik")) != cik:
            raise SecFinancialReadinessError("wrong_issuer", f"The retained SEC {name} names a different issuer.")
        payloads[name] = payload
        if name == "companyfacts":
            raw_bytes = len(content)
    return payloads["companyfacts"], payloads["submissions"], raw_bytes


def _acceptance_times(submissions: dict) -> dict[str, datetime | None]:
    try:
        recent = submissions["filings"]["recent"]
        rows = zip(recent["accessionNumber"], recent["acceptanceDateTime"], strict=True)
        result = {}
        for accession, accepted in rows:
            if not isinstance(accession, str):
                raise ValueError
            result[accession] = _aware(accepted)
        return result
    except (KeyError, TypeError, ValueError):
        raise SecFinancialReadinessError(
            "invalid_submissions", "The retained SEC submissions metadata is invalid.") from None


def _aware(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _parse(settings: Settings, entry: TickerEntry, facts: dict) -> list[tuple[str, object]]:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("financial readiness never issues requests")

    provider = SecEdgarProvider(settings, request_delay_seconds=0, transport=httpx.MockTransport(refuse))
    try:
        return [*(("annual", m) for m in provider._parse_annual_companyfacts(entry, facts)),
                *(("quarterly", m) for m in provider._parse_quarterly_companyfacts(entry, facts)),
                *(("key_metric", m) for m in provider._parse_key_metric_companyfacts(entry, facts))]
    except (ProviderDataValidationError, ValueError):
        raise SecFinancialReadinessError(
            "invalid_companyfacts", "The retained SEC companyfacts payload is invalid.") from None
    finally:
        provider.close()


def _eligible(metric, accepted: dict[str, datetime | None], cutoff: datetime) -> bool | None:
    """True or False for cutoff eligibility; None when the filing cannot be placed."""
    if metric.filed_date is None or metric.accession_number is None:
        return None
    if metric.filed_date > cutoff.date():
        return False
    acceptance = accepted.get(metric.accession_number)
    if acceptance is not None:
        return acceptance <= cutoff
    if metric.filed_date <= cutoff.date() - _UNTIMED_MARGIN:
        return True
    return None


def _fact_key(kind: str, accession: str, metric: str, taxonomy: str, tag: str, unit: str,
              start: date | None, end: date | None) -> tuple:
    return (kind, accession, metric, taxonomy, tag, unit, start, end)


def _stored_facts(repositories: dict, symbol: str, cik: str, policy) -> dict[tuple, Decimal]:
    """Verified stored values by filing fact under the current source policy only."""
    stored: dict[tuple, Decimal] = {}
    for kind, repository in repositories.items():
        try:
            rows = repository.list_for_symbol_and_policy(symbol, source_policy=policy)
        except ValueError:
            raise SecFinancialReadinessError(
                "observation_invalid", "A stored observation failed verification.") from None
        for row in rows:
            if row.cik != cik:
                continue
            key = _fact_key(kind, row.accession_number, row.metric, row.taxonomy, row.tag, row.unit,
                            row.period_start, row.period_end)
            value = Decimal(json.loads(row.observation_json)["value"])
            if stored.setdefault(key, value) != value:
                raise SecFinancialReadinessError(
                    "observation_conflict", "Stored observations disagree for one filing fact.")
    return stored


def _database_bytes(session: Session) -> int:
    connection = session.connection()
    pages = connection.execute(text("PRAGMA page_count")).scalar_one()
    size = connection.execute(text("PRAGMA page_size")).scalar_one()
    return int(pages) * int(size)


@contextmanager
def _issuer_lock(root: Path, cik: str, timeout: float) -> Iterator[None]:
    path = root / _LOCKS_ROOT / f"financial-CIK{cik}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        while True:
            try:
                file_lock.lock(handle.fileno(), blocking=False)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise SecFinancialReadinessError(
                        "lock_timeout", "Another financial preparation holds this issuer.") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            file_lock.unlock(handle.fileno())


def _normal_cik(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    text_value = str(value).strip()
    return text_value.zfill(10) if text_value.isdigit() and len(text_value) <= 10 else None
