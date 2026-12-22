from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Callable, Iterable
from uuid import uuid4

import httpx

from stock_mates.retrieval.sec_ownership_primary import (
    SecOwnershipPrimaryResolutionError,
    is_path_bearing_xsl_primary_document,
    is_root_ownership_primary_document,
    parse_sec_accession_index_root_names,
    resolve_ownership_xml_primary,
)
from stock_mates.sec_corpus import blob_store_lock


DEFAULT_TARGET_SYMBOLS = (
    "AAPL",
    "MSFT",
    "TLSA",
    "SPCX",
    "NVS",
    "RY",
    "NEE",
)

INVESTMENT_RELEVANT_FORMS = frozenset(
    {
        "10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A",
        "20-F", "20-F/A", "40-F", "40-F/A", "6-K", "6-K/A",
        "S-1", "S-1/A", "S-3", "S-3/A", "F-1", "F-1/A",
        "424B1", "424B2", "424B3", "424B4", "424B5", "DEF 14A",
        "DEFA14A", "DEFM14A", "PREM14A", "3", "3/A", "4", "4/A",
        "5", "5/A", "SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A",
        "13F-HR", "13F-HR/A", "SC TO-I", "SC TO-I/A", "SC TO-T",
        "SC TO-T/A", "S-4", "S-4/A", "144", "144/A", "NT 10-K",
        "NT 10-Q", "NT 20-F",
    }
)

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{name}"
_INVENTORY_PATH = Path("operations/inventory-v1.json")
_SYMBOL_RE = re.compile(r"[A-Z][A-Z0-9.-]{0,14}")
_ACCESSION_RE = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_FORM_RE = re.compile(r"[A-Z0-9][A-Z0-9 /-]{0,39}")
_SUBMISSIONS_SHARD_RE = re.compile(r"CIK[0-9]{10}-submissions-[0-9]{3}\.json")
_MAX_ALL_MATCHING_FILINGS_PER_COMPANY = 2_000


class SecCorpusAcquisitionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AcquisitionPlan:
    symbols: tuple[str, ...]
    max_filings_per_company: int | None
    maximum_primary_filings: int | None
    date_from: date | None = None
    date_to: date | None = None
    include_all_forms: bool = False
    network_required: bool = False


@dataclass(frozen=True)
class AcquisitionResult:
    downloaded: int
    reused: int
    failed: int
    receipt_path: Path


@dataclass(frozen=True)
class VerificationResult:
    verified: int
    failed: int


@dataclass
class RequestBudget:
    """Remaining request attempts and network bytes shared by one bounded acquisition."""

    requests: int
    bytes_left: int
    received: int = 0


@dataclass(frozen=True)
class _Filing:
    accession: str
    form: str
    filing_date: str
    primary_document: str | None


def build_acquisition_plan(
    *,
    symbols: Iterable[str] = DEFAULT_TARGET_SYMBOLS,
    max_filings_per_company: int | None = 5,
    date_from: date | None = None,
    date_to: date | None = None,
    include_all_forms: bool = False,
) -> AcquisitionPlan:
    normalized = _normalize_symbols(symbols)
    if (date_from is None) != (date_to is None) or (
        date_from is not None and date_to is not None and date_from > date_to
    ):
        raise SecCorpusAcquisitionError(
            "invalid_date_window", "The acquisition date window is invalid."
        )
    if max_filings_per_company is None and date_from is None:
        raise SecCorpusAcquisitionError(
            "unbounded_scope", "All-matching acquisition requires a date window."
        )
    if max_filings_per_company is not None and not 0 <= max_filings_per_company <= 50:
        raise SecCorpusAcquisitionError(
            "invalid_filing_limit", "The filing limit must be between 0 and 50."
        )
    return AcquisitionPlan(
        symbols=normalized,
        max_filings_per_company=max_filings_per_company,
        maximum_primary_filings=(
            None
            if max_filings_per_company is None
            else len(normalized) * max_filings_per_company
        ),
        date_from=date_from,
        date_to=date_to,
        include_all_forms=include_all_forms,
    )


class SecCorpusDownloader:
    def __init__(
        self,
        *,
        corpus_root: Path,
        user_agent: str,
        request_delay_seconds: float = 0.11,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not user_agent.strip() or "@" not in user_agent:
            raise SecCorpusAcquisitionError(
                "invalid_user_agent",
                "SEC corpus acquisition requires an identifiable user agent.",
            )
        self.corpus_root = corpus_root.resolve(strict=True)
        self.request_delay_seconds = max(0.1, request_delay_seconds)
        self.max_retries = max(0, min(max_retries, 5))
        self._sleeper = sleeper
        self._monotonic = monotonic
        self._last_request_at: float | None = None
        self._client = httpx.Client(
            headers={
                "User-Agent": user_agent,
                "Accept-Encoding": "gzip, deflate",
                "Accept": "application/json,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
            timeout=30.0,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SecCorpusDownloader:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def download(
        self,
        *,
        symbols: Iterable[str],
        max_filings_per_company: int | None,
        date_from: date | None = None,
        date_to: date | None = None,
        include_all_forms: bool = False,
        live: bool,
    ) -> AcquisitionResult:
        if not live:
            raise SecCorpusAcquisitionError(
                "live_gate_required", "Live SEC acquisition requires --live."
            )
        plan = build_acquisition_plan(
            symbols=symbols,
            max_filings_per_company=max_filings_per_company,
            date_from=date_from,
            date_to=date_to,
            include_all_forms=include_all_forms,
        )
        inventory = _load_inventory(self.corpus_root)
        downloaded = reused = failed = 0
        request_log: list[dict[str, object]] = []

        ticker_payload, state = self._obtain_json(
            _TICKERS_URL,
            category="catalog/company-tickers",
            inventory=inventory,
            request_log=request_log,
        )
        downloaded += state == "downloaded"
        reused += state == "reused"
        ticker_map = _parse_ticker_map(ticker_payload)

        for symbol in plan.symbols:
            identity = ticker_map.get(symbol)
            if identity is None:
                failed += 1
                request_log.append({"symbol": symbol, "status": "unresolved"})
                continue
            cik, company_name = identity
            submissions_url = _SUBMISSIONS_URL.format(cik=cik)
            companyfacts_url = _COMPANYFACTS_URL.format(cik=cik)
            submissions, state = self._obtain_json(
                submissions_url,
                category=f"issuers/CIK{cik}/submissions",
                inventory=inventory,
                request_log=request_log,
            )
            downloaded += state == "downloaded"
            reused += state == "reused"
            filing_tables = [_recent_filings_table(submissions)]
            for shard_name in _select_submission_shards(
                submissions, date_from=plan.date_from, date_to=plan.date_to
            ):
                shard, state = self._obtain_json(
                    f"https://data.sec.gov/submissions/{shard_name}",
                    category=f"issuers/CIK{cik}/submissions-history/{shard_name}",
                    inventory=inventory,
                    request_log=request_log,
                )
                downloaded += state == "downloaded"
                reused += state == "reused"
                filing_tables.append(shard)
            _, state = self._obtain_json(
                companyfacts_url,
                category=f"issuers/CIK{cik}/companyfacts",
                inventory=inventory,
                request_log=request_log,
            )
            downloaded += state == "downloaded"
            reused += state == "reused"

            filings = _select_filings(
                filing_tables,
                max_filings=plan.max_filings_per_company,
                date_from=plan.date_from,
                date_to=plan.date_to,
                include_all_forms=plan.include_all_forms,
            )
            for filing in filings:
                try:
                    accession_path = filing.accession.replace("-", "")
                    cik_path = str(int(cik))
                    base_category = f"issuers/CIK{cik}/filings/{filing.accession}"
                    index_url = _ARCHIVE_URL.format(
                        cik=cik_path,
                        accession=accession_path,
                        name="index.json",
                    )
                    index_payload, state = self._obtain_json(
                        index_url,
                        category=f"{base_category}/index",
                        inventory=inventory,
                        request_log=request_log,
                    )
                    downloaded += state == "downloaded"
                    reused += state == "reused"
                    primary_document = _resolve_primary_document(
                        filing.primary_document, index_payload=index_payload
                    )
                    if primary_document is not None:
                        document_url = _ARCHIVE_URL.format(
                            cik=cik_path,
                            accession=accession_path,
                            name=primary_document,
                        )
                        _, state = self._obtain_bytes(
                            document_url,
                            category=f"{base_category}/primary/{primary_document}",
                            inventory=inventory,
                            request_log=request_log,
                        )
                        downloaded += state == "downloaded"
                        reused += state == "reused"
                except SecCorpusAcquisitionError as error:
                    failed += 1
                    request_log.append(
                        {
                            "symbol": symbol,
                            "accession": filing.accession,
                            "status": "failed",
                            "error_code": error.code,
                        }
                    )
            request_log.append(
                {
                    "symbol": symbol,
                    "cik": cik,
                    "company_name": company_name,
                    "selected_filings": len(filings),
                    "filings": [
                        {
                            "accession": filing.accession,
                            "form": filing.form,
                            "filing_date": filing.filing_date,
                            "primary_document": filing.primary_document,
                        }
                        for filing in filings
                    ],
                    "status": "complete",
                }
            )

        _write_inventory(self.corpus_root, inventory)
        receipt_path = _write_receipt(
            self.corpus_root,
            plan=plan,
            downloaded=downloaded,
            reused=reused,
            failed=failed,
            request_log=request_log,
        )
        return AcquisitionResult(downloaded, reused, failed, receipt_path)

    def _obtain_json(
        self,
        url: str,
        *,
        category: str,
        inventory: dict[str, dict[str, object]],
        request_log: list[dict[str, object]],
    ) -> tuple[dict[str, object], str]:
        content, state = self._obtain_bytes(
            url,
            category=category,
            inventory=inventory,
            request_log=request_log,
            media_type="application/json",
        )
        try:
            payload = json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise SecCorpusAcquisitionError(
                "invalid_json", "An SEC JSON response was invalid."
            ) from error
        if not isinstance(payload, dict):
            raise SecCorpusAcquisitionError(
                "invalid_json", "An SEC JSON response was invalid."
            )
        return payload, state

    def _obtain_bytes(
        self,
        url: str,
        *,
        category: str,
        inventory: dict[str, dict[str, object]],
        request_log: list[dict[str, object]],
        media_type: str | None = None,
    ) -> tuple[bytes, str]:
        existing = inventory.get(url)
        if existing is not None:
            path = self.corpus_root / str(existing["relative_path"])
            if _artifact_matches(path, existing):
                return path.read_bytes(), "reused"

        response = self._request(url, request_log=request_log)
        content = response.content
        if len(content) > 50 * 1024 * 1024:
            raise SecCorpusAcquisitionError(
                "response_too_large", "An SEC artifact exceeded the 50 MiB limit."
            )
        digest = hashlib.sha256(content).hexdigest()
        relative_path = Path("authoritative/blobs/sha256") / digest[:2] / digest
        destination = self.corpus_root / relative_path
        with blob_store_lock(self.corpus_root):
            _atomic_write(destination, content)
        inventory[url] = {
            "source_url": url,
            "relative_path": relative_path.as_posix(),
            "sha256": digest,
            "byte_count": len(content),
            "media_type": media_type
            or response.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0],
            "acquired_at": _utc_now(),
            "artifact_role": category,
        }
        _write_inventory(self.corpus_root, inventory)
        return content, "downloaded"

    def _request(
        self, url: str, *, request_log: list[dict[str, object]]
    ) -> httpx.Response:
        if not url.startswith(("https://www.sec.gov/", "https://data.sec.gov/")):
            raise SecCorpusAcquisitionError(
                "unapproved_source", "SEC acquisition source is not approved."
            )
        for attempt in range(1, self.max_retries + 2):
            self._rate_limit()
            try:
                response = self._client.get(url)
                if response.status_code == 200:
                    request_log.append(
                        {"source_url": url, "attempt": attempt, "status_code": 200}
                    )
                    return response
                retryable = response.status_code in {429, 500, 502, 503, 504}
            except httpx.RequestError:
                response = None
                retryable = True
            request_log.append(
                {
                    "source_url": url,
                    "attempt": attempt,
                    "status_code": response.status_code if response is not None else None,
                    "retryable": retryable,
                }
            )
            if not retryable or attempt > self.max_retries:
                raise SecCorpusAcquisitionError(
                    "request_failed", "An official SEC request failed."
                )
            self._sleeper(min(2 ** (attempt - 1), 8))
        raise AssertionError("unreachable")

    def _request_bounded(
        self,
        url: str,
        *,
        max_bytes: int,
        max_retries: int,
        budget: RequestBudget,
        deadline: float,
        request_log: list[dict[str, object]],
    ) -> tuple[bytes, str]:
        """Stream one SEC response under request, byte and elapsed bounds; no redirects."""
        if not url.startswith(("https://www.sec.gov/", "https://data.sec.gov/")):
            raise SecCorpusAcquisitionError(
                "unapproved_source", "SEC acquisition source is not approved."
            )
        for attempt in range(1, max_retries + 2):
            if self._monotonic() >= deadline:
                raise SecCorpusAcquisitionError(
                    "elapsed_exhausted", "The acquisition time limit was reached."
                )
            if budget.requests <= 0:
                raise SecCorpusAcquisitionError(
                    "request_budget_exhausted", "The acquisition request limit was reached."
                )
            budget.requests -= 1
            self._rate_limit()
            status_code: int | None = None
            try:
                with self._client.stream("GET", url) as response:
                    status_code = response.status_code
                    if status_code == 200:
                        try:
                            content = _read_bounded(
                                response, max_bytes=max_bytes, deadline=deadline,
                                monotonic=self._monotonic, budget=budget,
                            )
                        except SecCorpusAcquisitionError as error:
                            request_log.append({"source_url": url, "attempt": attempt,
                                                "status_code": 200, "error_code": error.code})
                            raise
                        request_log.append(
                            {"source_url": url, "attempt": attempt, "status_code": 200}
                        )
                        media_type = response.headers.get(
                            "Content-Type", "application/octet-stream"
                        ).split(";", 1)[0].strip().lower()
                        return content, media_type
                    retryable = status_code in {429, 500, 502, 503, 504}
            except httpx.RequestError:
                retryable = True
            request_log.append(
                {
                    "source_url": url,
                    "attempt": attempt,
                    "status_code": status_code,
                    "retryable": retryable,
                }
            )
            if status_code is not None and 300 <= status_code < 400:
                raise SecCorpusAcquisitionError(
                    "redirect_rejected", "An SEC response redirected."
                )
            if not retryable or attempt > max_retries:
                raise SecCorpusAcquisitionError(
                    "request_failed", "An official SEC request failed."
                )
            self._sleeper(min(2 ** (attempt - 1), 8))
        raise AssertionError("unreachable")

    def _rate_limit(self) -> None:
        now = self._monotonic()
        if self._last_request_at is not None:
            remaining = self.request_delay_seconds - (now - self._last_request_at)
            if remaining > 0:
                self._sleeper(remaining)
        self._last_request_at = self._monotonic()


def verify_corpus_inventory(corpus_root: Path) -> VerificationResult:
    inventory = _load_inventory(corpus_root)
    verified = failed = 0
    for item in inventory.values():
        path = corpus_root / str(item["relative_path"])
        if _artifact_matches(path, item):
            verified += 1
        else:
            failed += 1
    return VerificationResult(verified=verified, failed=failed)


def _normalize_symbols(symbols: Iterable[str]) -> tuple[str, ...]:
    result: list[str] = []
    for value in symbols:
        symbol = value.strip().upper()
        if not _SYMBOL_RE.fullmatch(symbol):
            raise SecCorpusAcquisitionError("invalid_symbol", "A target symbol is invalid.")
        if symbol not in result:
            result.append(symbol)
    if not result:
        raise SecCorpusAcquisitionError("missing_symbols", "At least one symbol is required.")
    return tuple(result)


def _parse_ticker_map(payload: dict[str, object]) -> dict[str, tuple[str, str]]:
    result: dict[str, tuple[str, str]] = {}
    for value in payload.values():
        if not isinstance(value, dict):
            continue
        ticker = value.get("ticker")
        cik = value.get("cik_str")
        title = value.get("title")
        if isinstance(ticker, str) and isinstance(cik, int) and isinstance(title, str):
            result[ticker.upper()] = (f"{cik:010d}", title)
    return result


def _recent_filings_table(payload: dict[str, object]) -> dict[str, object]:
    try:
        recent = payload["filings"]["recent"]  # type: ignore[index]
    except (KeyError, TypeError):
        raise SecCorpusAcquisitionError(
            "invalid_submissions", "SEC submissions metadata was invalid."
        ) from None
    if not isinstance(recent, dict):
        raise SecCorpusAcquisitionError(
            "invalid_submissions", "SEC submissions metadata was invalid."
        )
    return recent


def _select_submission_shards(
    payload: dict[str, object], *, date_from: date | None, date_to: date | None
) -> tuple[str, ...]:
    if date_from is None or date_to is None:
        return ()
    try:
        files = payload["filings"].get("files", [])  # type: ignore[index]
    except (KeyError, TypeError):
        raise SecCorpusAcquisitionError(
            "invalid_submissions", "SEC submissions metadata was invalid."
        ) from None
    if not isinstance(files, list):
        raise SecCorpusAcquisitionError(
            "invalid_submissions", "SEC submissions metadata was invalid."
        )
    selected: list[str] = []
    for item in files:
        if not isinstance(item, dict):
            raise SecCorpusAcquisitionError(
                "invalid_submissions", "SEC submissions metadata was invalid."
            )
        try:
            name = item["name"]
            filing_from = date.fromisoformat(item["filingFrom"])
            filing_to = date.fromisoformat(item["filingTo"])
        except (KeyError, TypeError, ValueError):
            raise SecCorpusAcquisitionError(
                "invalid_submissions", "SEC submissions metadata was invalid."
            ) from None
        if not isinstance(name, str) or not _SUBMISSIONS_SHARD_RE.fullmatch(name):
            raise SecCorpusAcquisitionError(
                "invalid_submissions", "SEC submissions metadata was invalid."
            )
        if filing_from <= date_to and filing_to >= date_from:
            selected.append(name)
    return tuple(selected)


def _select_filings(
    tables: Iterable[dict[str, object]],
    *,
    max_filings: int | None,
    date_from: date | None,
    date_to: date | None,
    include_all_forms: bool,
) -> tuple[_Filing, ...]:
    if max_filings == 0:
        return ()
    candidates: list[_Filing] = []
    for recent in tables:
        try:
            accessions = recent["accessionNumber"]
            forms = recent["form"]
            filing_dates = recent["filingDate"]
            documents = recent["primaryDocument"]
        except (KeyError, TypeError):
            raise SecCorpusAcquisitionError(
                "invalid_submissions", "SEC submissions metadata was invalid."
            ) from None
        if not all(isinstance(items, list) for items in (accessions, forms, filing_dates, documents)):
            raise SecCorpusAcquisitionError(
                "invalid_submissions", "SEC submissions metadata was invalid."
            )
        if len({len(accessions), len(forms), len(filing_dates), len(documents)}) != 1:
            raise SecCorpusAcquisitionError(
                "invalid_submissions", "SEC submissions metadata was invalid."
            )
        for accession, form, filing_date_text, document in zip(
            accessions, forms, filing_dates, documents, strict=True
        ):
            try:
                filing_date = date.fromisoformat(filing_date_text)
            except (TypeError, ValueError):
                continue
            form_allowed = (
                isinstance(form, str)
                and _FORM_RE.fullmatch(form) is not None
                and (include_all_forms or form in INVESTMENT_RELEVANT_FORMS)
            )
            date_allowed = (
                (date_from is None or filing_date >= date_from)
                and (date_to is None or filing_date <= date_to)
            )
            if (
                isinstance(accession, str)
                and _ACCESSION_RE.fullmatch(accession)
                and form_allowed
                and date_allowed
            ):
                primary_document = None
                if isinstance(document, str) and (
                    is_root_ownership_primary_document(document)
                    or is_path_bearing_xsl_primary_document(document)
                ):
                    primary_document = document
                candidates.append(
                    _Filing(accession, form, filing_date.isoformat(), primary_document)
                )
    candidates = list({filing.accession: filing for filing in candidates}.values())
    candidates.sort(key=lambda filing: (filing.filing_date, filing.accession), reverse=True)
    if max_filings is None:
        if len(candidates) > _MAX_ALL_MATCHING_FILINGS_PER_COMPANY:
            raise SecCorpusAcquisitionError(
                "too_many_filings", "The historical filing scope exceeds the safety cap."
            )
        return tuple(candidates)
    selected: list[_Filing] = []
    seen_forms: set[str] = set()
    for filing in candidates:
        if filing.form not in seen_forms:
            selected.append(filing)
            seen_forms.add(filing.form)
            if len(selected) == max_filings:
                return tuple(selected)
    for filing in candidates:
        if filing not in selected:
            selected.append(filing)
            if len(selected) == max_filings:
                break
    return tuple(selected)


def _resolve_primary_document(
    declared_primary: str | None, *, index_payload: dict[str, object]
) -> str | None:
    if declared_primary is None:
        return None
    if is_root_ownership_primary_document(declared_primary):
        return declared_primary
    if is_path_bearing_xsl_primary_document(declared_primary):
        try:
            return resolve_ownership_xml_primary(
                declared_primary=declared_primary,
                index_root_names=parse_sec_accession_index_root_names(index_payload),
            )
        except SecOwnershipPrimaryResolutionError:
            return None
    return None


def _load_inventory(corpus_root: Path) -> dict[str, dict[str, object]]:
    path = corpus_root / _INVENTORY_PATH
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != "sec-corpus-inventory.v1":
            raise ValueError
        artifacts = payload["artifacts"]
        if not isinstance(artifacts, list):
            raise ValueError
        result = {item["source_url"]: item for item in artifacts}
        if not all(isinstance(key, str) and isinstance(value, dict) for key, value in result.items()):
            raise ValueError
        return result
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise SecCorpusAcquisitionError(
            "invalid_inventory", "The SEC corpus inventory is invalid."
        ) from None


def _write_inventory(corpus_root: Path, inventory: dict[str, dict[str, object]]) -> None:
    payload = {
        "schema_version": "sec-corpus-inventory.v1",
        "artifacts": [inventory[url] for url in sorted(inventory)],
    }
    _atomic_write(
        corpus_root / _INVENTORY_PATH,
        (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode(),
    )


def _write_receipt(
    corpus_root: Path,
    *,
    plan: AcquisitionPlan,
    downloaded: int,
    reused: int,
    failed: int,
    request_log: list[dict[str, object]],
) -> Path:
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    path = corpus_root / "operations/receipts" / f"{run_id}.json"
    payload = {
        "schema_version": "sec-corpus-acquisition-receipt.v1",
        "run_id": run_id,
        "source_policy_id": "sec-edgar.public-data",
        "symbols": list(plan.symbols),
        "max_filings_per_company": plan.max_filings_per_company,
        "date_from": plan.date_from.isoformat() if plan.date_from else None,
        "date_to": plan.date_to.isoformat() if plan.date_to else None,
        "include_all_forms": plan.include_all_forms,
        "downloaded": downloaded,
        "reused": reused,
        "failed": failed,
        "requests": request_log,
    }
    _atomic_write(path, (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode())
    return path


def _read_bounded(
    response: httpx.Response,
    *,
    max_bytes: int,
    deadline: float,
    monotonic: Callable[[], float],
    budget: RequestBudget,
) -> bytes:
    """Every streamed byte counts against the shared budget, including aborted reads."""
    declared = response.headers.get("Content-Length")
    try:
        too_large = declared is not None and int(declared) > max_bytes
    except ValueError:
        too_large = False
    if too_large:
        raise SecCorpusAcquisitionError(
            "response_too_large", "An SEC artifact exceeded its byte limit."
        )
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        budget.received += len(chunk)
        budget.bytes_left -= len(chunk)
        if budget.bytes_left < 0:
            raise SecCorpusAcquisitionError(
                "byte_budget_exhausted", "The acquisition byte limit was reached."
            )
        if total > max_bytes:
            raise SecCorpusAcquisitionError(
                "response_too_large", "An SEC artifact exceeded its byte limit."
            )
        if monotonic() >= deadline:
            raise SecCorpusAcquisitionError(
                "elapsed_exhausted", "The acquisition time limit was reached."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _artifact_matches(path: Path, item: dict[str, object]) -> bool:
    try:
        content = path.read_bytes()
        return (
            len(content) == item["byte_count"]
            and hashlib.sha256(content).hexdigest() == item["sha256"]
        )
    except (OSError, KeyError, TypeError):
        return False


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.part-{uuid4().hex}")
    try:
        with temporary.open("xb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
