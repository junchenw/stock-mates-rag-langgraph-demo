from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from stock_mates.sec_corpus_acquisition import (
    DEFAULT_TARGET_SYMBOLS,
    SecCorpusAcquisitionError,
    SecCorpusDownloader,
    build_acquisition_plan,
    verify_corpus_inventory,
)


def _ticker_payload() -> dict[str, object]:
    return {
        "0": {"cik_str": 999001, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": 9990002, "ticker": "EXMP", "title": "Example Holdings USA, Inc."},
    }


def _submissions_payload(cik: str, symbol: str) -> dict[str, object]:
    return {
        "cik": cik,
        "name": symbol,
        "tickers": [symbol],
        "filings": {
            "files": [],
            "recent": {
                "accessionNumber": [
                    "0000999001-26-000003",
                    "0000999001-26-000002",
                    "0000999001-26-000001",
                ],
                "filingDate": ["2026-03-03", "2026-02-02", "2026-01-01"],
                "reportDate": ["2026-03-01", "2026-01-31", "2025-12-31"],
                "acceptanceDateTime": [
                    "2026-03-03T10:00:00.000Z",
                    "2026-02-02T10:00:00.000Z",
                    "2026-01-01T10:00:00.000Z",
                ],
                "form": ["8-K", "10-Q", "10-K"],
                "primaryDocument": ["event.htm", "quarter.htm", "annual.htm"],
            }
        },
    }


def test_default_plan_is_bounded_and_includes_requested_symbols() -> None:
    plan = build_acquisition_plan(max_filings_per_company=5)

    assert plan.symbols == DEFAULT_TARGET_SYMBOLS
    assert "TLSA" in plan.symbols
    assert "SPCX" in plan.symbols
    assert plan.maximum_primary_filings == len(DEFAULT_TARGET_SYMBOLS) * 5
    assert plan.network_required is False


def test_download_requires_explicit_live_gate(tmp_path) -> None:
    downloader = SecCorpusDownloader(
        corpus_root=tmp_path,
        user_agent="Stock Mates test@example.com",
        transport=httpx.MockTransport(lambda request: pytest.fail("HTTP must not run")),
        sleeper=lambda seconds: None,
    )

    with pytest.raises(SecCorpusAcquisitionError) as error:
        downloader.download(symbols=("AAPL",), max_filings_per_company=1, live=False)

    assert error.value.code == "live_gate_required"


def test_download_is_atomic_verified_and_resumable(tmp_path) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        path = request.url.path
        if path == "/files/company_tickers.json":
            return httpx.Response(200, json=_ticker_payload())
        if path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=_submissions_payload("0000999001", "AAPL"))
        if path == "/api/xbrl/companyfacts/CIK0000999001.json":
            return httpx.Response(200, json={"cik": 999001, "entityName": "Apple Inc."})
        if path.endswith("/000099900126000003/index.json"):
            return httpx.Response(200, json={"directory": {"item": []}})
        if path.endswith("/000099900126000003/event.htm"):
            return httpx.Response(200, content=b"<html>material event</html>")
        return httpx.Response(404)

    downloader = SecCorpusDownloader(
        corpus_root=tmp_path,
        user_agent="Stock Mates test@example.com",
        transport=httpx.MockTransport(handler),
        sleeper=lambda seconds: None,
    )
    first = downloader.download(
        symbols=("AAPL",), max_filings_per_company=1, live=True
    )
    first_request_count = len(requests)
    second = downloader.download(
        symbols=("AAPL",), max_filings_per_company=1, live=True
    )

    assert first.downloaded == 5
    assert first.reused == 0
    assert second.downloaded == 0
    assert second.reused == 5
    assert len(requests) == first_request_count
    assert not list(tmp_path.rglob("*.part-*"))
    assert verify_corpus_inventory(tmp_path).verified == 5

    inventory = json.loads((tmp_path / "operations/inventory-v1.json").read_text())
    assert len(inventory["artifacts"]) == 5
    assert all(Path(item["relative_path"]).parts[0] == "authoritative" for item in inventory["artifacts"])


def test_verification_detects_tampered_artifact(tmp_path) -> None:
    artifact = tmp_path / "authoritative/sec/test/raw.bin"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"tampered")
    (tmp_path / "operations").mkdir()
    (tmp_path / "operations/inventory-v1.json").write_text(
        json.dumps(
            {
                "schema_version": "sec-corpus-inventory.v1",
                "artifacts": [
                    {
                        "source_url": "https://www.sec.gov/test",
                        "relative_path": "authoritative/sec/test/raw.bin",
                        "sha256": "0" * 64,
                        "byte_count": 8,
                        "media_type": "application/octet-stream",
                        "acquired_at": "2026-08-02T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = verify_corpus_inventory(tmp_path)

    assert result.verified == 0
    assert result.failed == 1


def test_zero_filing_limit_downloads_only_issuer_metadata(tmp_path) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json=_ticker_payload())
        if request.url.path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=_submissions_payload("0000999001", "AAPL"))
        if request.url.path == "/api/xbrl/companyfacts/CIK0000999001.json":
            return httpx.Response(200, json={"cik": 999001, "entityName": "Apple Inc."})
        return pytest.fail(f"unexpected request: {request.url}")

    with SecCorpusDownloader(
        corpus_root=tmp_path,
        user_agent="Stock Mates test@example.com",
        transport=httpx.MockTransport(handler),
        sleeper=lambda seconds: None,
    ) as downloader:
        result = downloader.download(
            symbols=("AAPL",), max_filings_per_company=0, live=True
        )

    assert result.downloaded == 3
    assert len(requests) == 3


def test_historical_all_forms_loads_submission_shards_and_date_filters(tmp_path) -> None:
    payload = _submissions_payload("0000999001", "AAPL")
    payload["filings"]["files"] = [  # type: ignore[index]
        {
            "name": "CIK0000999001-submissions-001.json",
            "filingCount": 1,
            "filingFrom": "2024-01-01",
            "filingTo": "2025-12-31",
        }
    ]
    shard = {
        "accessionNumber": ["0000999001-25-000099"],
        "filingDate": ["2025-06-01"],
        "reportDate": [""],
        "acceptanceDateTime": ["2025-06-01T10:00:00.000Z"],
        "form": ["UPLOAD"],
        "primaryDocument": ["xslF345X05/review-letter.xml"],
    }
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        path = request.url.path
        if path == "/files/company_tickers.json":
            return httpx.Response(200, json=_ticker_payload())
        if path == "/submissions/CIK0000999001.json":
            return httpx.Response(200, json=payload)
        if path == "/submissions/CIK0000999001-submissions-001.json":
            return httpx.Response(200, json=shard)
        if path == "/api/xbrl/companyfacts/CIK0000999001.json":
            return httpx.Response(200, json={"cik": 999001, "entityName": "Apple Inc."})
        if path.endswith("/000099900125000099/index.json"):
            return httpx.Response(
                200,
                json={
                    "directory": {
                        "item": [
                            {"name": "review-letter.xml", "type": "text.gif", "size": "1"}
                        ]
                    }
                },
            )
        if path.endswith("/000099900125000099/review-letter.xml"):
            return httpx.Response(200, content=b"<document>review letter</document>")
        return pytest.fail(f"unexpected request: {request.url}")

    with SecCorpusDownloader(
        corpus_root=tmp_path,
        user_agent="Stock Mates test@example.com",
        transport=httpx.MockTransport(handler),
        sleeper=lambda seconds: None,
    ) as downloader:
        result = downloader.download(
            symbols=("AAPL",),
            max_filings_per_company=None,
            date_from=date(2025, 1, 1),
            date_to=date(2025, 12, 31),
            include_all_forms=True,
            live=True,
        )

    assert result.downloaded == 6
    assert "/submissions/CIK0000999001-submissions-001.json" in requests
    inventory = json.loads((tmp_path / "operations/inventory-v1.json").read_text())
    roles = {item["artifact_role"] for item in inventory["artifacts"]}
    assert any("/primary/review-letter.xml" in role for role in roles)

    from stock_mates.grounded_research.corpus_admission import build_admission_plan

    receipt_before = result.receipt_path.read_bytes()
    plan = build_admission_plan(
        corpus_root=tmp_path,
        receipt_paths=(result.receipt_path.relative_to(tmp_path).as_posix(),),
        issuer_ciks=("0000999001",),
    )
    assert len(plan.candidates) == 1
    candidate = plan.candidates[0]
    assert candidate.primary_filename == "review-letter.xml"
    assert candidate.source_url.endswith("/000099900125000099/review-letter.xml")
    assert candidate.rejection_reason == "form_not_admitted"
    assert result.receipt_path.read_bytes() == receipt_before
