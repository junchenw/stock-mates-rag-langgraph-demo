"""Offline, synthetic tests for exact bounded SEC acquisition (#1008)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading
import time

import httpx
import pytest

from stock_mates.grounded_research.corpus_admission import (
    ADMITTED_FORMS,
    CorpusAdmissionError,
    admit_corpus,
    build_admission_plan_v2,
    canonical_digest,
    freeze_admission_plan,
    verify_admission,
)
from stock_mates.research.sec_freshness_preflight import (
    OfficialMetadataV1,
    PreflightRequestV1,
    resolve_sec_freshness,
)
from stock_mates.sec_corpus_acquisition import SecCorpusAcquisitionError, SecCorpusDownloader
from stock_mates.sec_lexical_v3_materialization import (
    ApplicationV3MaterializationError,
    materialize_application_v3,
)
from stock_mates.sec_exact_acquisition import (
    AcquisitionLimitsV1,
    acquire_exact_sec_sources,
    collect_raw_readiness,
)

CIK = "0000000042"
CUTOFF = "2026-07-15T12:00:00.000000Z"
ANNUAL = "0000000042-26-000001"
AMENDED = "0000000042-26-000002"
QUARTER = "0000000042-26-000003"
CURRENT = "0000000042-26-000004"
FILINGS = (
    (ANNUAL, "10-K", "2026-02-01", "2026-02-01T10:00:00.000000Z", "k.htm"),
    (AMENDED, "10-K/A", "2026-03-01", "2026-03-01T10:00:00.000000Z", "ka.htm"),
    (QUARTER, "10-Q", "2026-05-01", "2026-05-01T10:00:00.000000Z", "q.htm"),
    (CURRENT, "8-K", "2026-06-01", "2026-06-01T10:00:00.000000Z", "e.htm"),
)
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/42/{accession}/{name}"
LIMITS = dict(max_requests=40, max_metadata_pages=3, max_documents=5, max_artifact_bytes=4096,
              max_total_bytes=65536, max_retries=1, max_elapsed_seconds=120)


class FakeSec:
    """Synthetic SEC endpoints; unknown URLs fail the test."""

    def __init__(self, *, submissions_cik: str = CIK, version: int = 1) -> None:
        self.calls: list[str] = []
        self.routes: dict[str, httpx.Response | object] = {}
        self.lock = threading.Lock()
        recent = dict(
            accessionNumber=[row[0] for row in FILINGS], form=[row[1] for row in FILINGS],
            filingDate=[row[2] for row in FILINGS],
            acceptanceDateTime=[row[3].replace(".000000Z", ".000Z") for row in FILINGS],
            primaryDocument=[row[4] for row in FILINGS], reportDate=["2026-03-31"] * len(FILINGS),
            items=[""] * len(FILINGS))
        self.json("https://www.sec.gov/files/company_tickers.json",
                  {"0": {"cik_str": 42, "ticker": "TEST", "title": "Synthetic Issuer"}})
        self.json(f"https://data.sec.gov/submissions/CIK{CIK}.json",
                  {"cik": submissions_cik.lstrip("0"), "version": version, "filings": {"recent": recent}})
        self.json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json", {"cik": 42, "facts": {}})
        for accession, _form, _filed, _accepted, primary in FILINGS:
            folder = accession.replace("-", "")
            self.json(ARCHIVE.format(accession=folder, name="index.json"),
                      {"directory": {"item": [{"name": primary, "type": "text.gif"}]}})
            self.html(ARCHIVE.format(accession=folder, name=primary), (
                "<html><body><h1>Item 1A. Risk Factors</h1>"
                f"<p>Synthetic supply risk for {accession}.</p></body></html>").encode())

    def json(self, url: str, payload: object) -> None:
        self.routes[url] = (200, json.dumps(payload).encode(), "application/json")

    def html(self, url: str, content: bytes, media: str = "text/html; charset=utf-8") -> None:
        self.routes[url] = (200, content, media)

    def count(self, prefix: str = "https://www.sec.gov/Archives/") -> int:
        return sum(call.startswith(prefix) for call in self.calls)

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        with self.lock:
            self.calls.append(url)
        route = self.routes.get(url)
        if route is None:
            pytest.fail(f"unexpected SEC request {url}")
        if callable(route):
            return route(request)
        status, content, media = route
        return httpx.Response(status, content=content, headers={"Content-Type": media})


def downloader(root: Path, sec: FakeSec, *, monotonic=lambda: 0.0) -> SecCorpusDownloader:
    return SecCorpusDownloader(corpus_root=root, user_agent="Synthetic test test@example.com",
                               transport=httpx.MockTransport(sec.handler), sleeper=lambda _: None,
                               monotonic=monotonic)


def preflight(root: Path, *, forms=None):
    entries = [dict(form=form, accession=accession, filing_date=filed, acceptance_time=accepted,
                    report_date=None, primary_document=primary)
               for accession, form, filed, accepted, primary in FILINGS]
    metadata = OfficialMetadataV1.model_validate(dict(
        status="available", reason=None, provider="sec_edgar", source="synthetic", cik=CIK,
        as_of=None, older_pages=False, oldest_listed_filing_date="2026-02-01", entries=entries))
    request = PreflightRequestV1(cik=CIK, cutoff=CUTOFF, source_policy_id="sec-edgar.public-data",
                                 **({"forms": forms} if forms else {}))
    return resolve_sec_freshness(request, metadata, collect_raw_readiness(root, CIK))


def acquire(root: Path, sec: FakeSec, *, limits=None, plan=None, **kwargs):
    with downloader(root, sec, **kwargs) as client:
        return acquire_exact_sec_sources(
            downloader=client, preflight=plan or preflight(root),
            limits=AcquisitionLimitsV1(**(limits or LIMITS)), live=True)


def receipt(result) -> dict:
    return json.loads(result.receipt_path.read_text())


def test_cold_start_downloads_exactly_the_missing_admitted_filings(tmp_path: Path) -> None:
    sec = FakeSec()
    result = acquire(tmp_path, sec)

    assert (result.status, result.downloaded, result.reused, result.failed, result.gaps) == (
        "complete", 2, 0, 0, 1)
    assert sec.count() == 4
    assert not any(AMENDED.replace("-", "") in call for call in sec.calls)
    body = receipt(result)
    outcomes = {row["accession"]: (row["outcome"], row["error_code"]) for row in body["filings"]}
    assert outcomes == {ANNUAL: ("downloaded", None), AMENDED: ("gap", "form_not_admitted"),
                        QUARTER: ("downloaded", None)}
    inventory = (tmp_path / body["inventory_relative_path"]).read_bytes()
    assert hashlib.sha256(inventory).hexdigest() == body["inventory_sha256"]
    assert not (tmp_path / "operations/inventory-v1.json").exists()
    measured = result.bytes
    assert measured["downloaded"] == measured["new_unique_raw"] > measured["metadata"] > 0
    assert measured["reused"] == 0 and measured["receipt"] > 0 and measured["temporary_peak"] > 0


def test_repeat_refreshes_metadata_and_never_redownloads(tmp_path: Path) -> None:
    acquire(tmp_path, FakeSec(version=1))
    sec = FakeSec(version=2)
    plan = preflight(tmp_path)
    assert [item.kind for item in plan.requirements if item.kind == "acquire_raw"] == ["acquire_raw"]
    assert plan.requirements[0].accession == AMENDED

    result = acquire(tmp_path, sec, plan=plan)

    assert sec.count() == 0 and len(sec.calls) == 3
    assert result.gaps == 1 and result.downloaded == 0
    submissions = [path for path in (tmp_path / "authoritative/blobs/sha256").rglob("*")
                   if path.is_file() and b'"version"' in path.read_bytes()]
    assert len(submissions) == 2


def test_completed_equivalent_work_is_reused_without_requests(tmp_path: Path) -> None:
    plan = preflight(tmp_path)
    acquire(tmp_path, FakeSec(), plan=plan)
    sec = FakeSec()
    result = acquire(tmp_path, sec, plan=plan)

    assert sec.count() == 0 and (result.downloaded, result.reused) == (0, 2)
    assert result.bytes["reused"] > 0 and result.bytes["new_unique_raw"] == 0


def test_concurrent_equivalent_operations_download_once(tmp_path: Path) -> None:
    plan = preflight(tmp_path)
    sec = FakeSec()
    primary = ARCHIVE.format(accession=ANNUAL.replace("-", ""), name="k.htm")
    status, content, media = sec.routes[primary]
    second_waiting = threading.Event()

    def slow(_request):
        second_waiting.wait(2)
        time.sleep(0.1)
        return httpx.Response(status, content=content, headers={"Content-Type": media})

    sec.routes[primary] = slow
    facts = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json"
    original = sec.routes[facts]

    def facts_route(_request):
        if sum(call == facts for call in sec.calls) == 2:
            second_waiting.set()
        return httpx.Response(original[0], content=original[1], headers={"Content-Type": original[2]})

    sec.routes[facts] = facts_route
    results = []
    threads = [threading.Thread(target=lambda: results.append(acquire(tmp_path, sec, plan=plan)))
               for _ in range(2)]
    threads[0].start()
    time.sleep(0.05)
    threads[1].start()
    for thread in threads:
        thread.join(10)

    assert sum(call == primary for call in sec.calls) == 1
    assert sorted((item.downloaded, item.reused) for item in results) == [(0, 2), (2, 0)]


@pytest.mark.parametrize("override", [
    dict(max_requests=8), dict(max_documents=1), dict(max_metadata_pages=2)])
def test_insufficient_bounds_fail_before_dispatch(tmp_path: Path, override: dict) -> None:
    sec = FakeSec()
    result = acquire(tmp_path, sec, limits=LIMITS | override)

    body = receipt(result)
    assert sec.calls == [] and (body["stage"], body["error_code"]) == ("bounds", "bounds_insufficient")
    assert body["status"] == "failed"


def test_per_artifact_and_aggregate_byte_limits_stream_enforced(tmp_path: Path) -> None:
    sec = FakeSec()
    sec.html(ARCHIVE.format(accession=ANNUAL.replace("-", ""), name="k.htm"), b"x" * 5000)
    (tmp_path / "a").mkdir()
    result = acquire(tmp_path / "a", sec)
    assert (result.error_code, receipt(result)["stage"]) == ("response_too_large", "filings")
    assert {row["accession"]: row["outcome"] for row in receipt(result)["filings"]}[QUARTER] == "failed"

    (tmp_path / "b").mkdir()
    sec = FakeSec()
    result = acquire(tmp_path / "b", sec, limits=LIMITS | dict(max_total_bytes=400))
    assert result.error_code == "byte_budget_exhausted"


def test_retries_are_finite_and_every_attempt_is_accounted(tmp_path: Path) -> None:
    sec = FakeSec()
    url = ARCHIVE.format(accession=ANNUAL.replace("-", ""), name="index.json")
    sec.routes[url] = (503, b"busy", "text/plain")
    result = acquire(tmp_path, sec)

    attempts = [row for row in receipt(result)["requests"] if row.get("source_url") == url]
    assert [row["attempt"] for row in attempts] == [1, 2]
    assert result.error_code == "request_failed"


@pytest.mark.parametrize(("fault", "code", "stage"), [
    ("redirect", "redirect_rejected", "filings"),
    ("wrong_issuer", "wrong_issuer", "metadata"),
    ("form_conflict", "metadata_conflict", "filings"),
    ("media", "media_type_not_admitted", "filings"),
    ("malformed", "invalid_json", "metadata"),
    ("index_omits", "metadata_conflict", "filings"),
])
def test_malformed_redirected_and_wrong_issuer_responses_fail_closed(
        tmp_path: Path, fault: str, code: str, stage: str) -> None:
    sec = FakeSec(submissions_cik="0000000043" if fault == "wrong_issuer" else CIK)
    folder = ANNUAL.replace("-", "")
    if fault == "redirect":
        sec.routes[ARCHIVE.format(accession=folder, name="k.htm")] = (301, b"", "text/html")
    if fault == "form_conflict":
        payload = json.loads(sec.routes[f"https://data.sec.gov/submissions/CIK{CIK}.json"][1])
        payload["filings"]["recent"]["form"][0] = "8-K"
        sec.json(f"https://data.sec.gov/submissions/CIK{CIK}.json", payload)
    if fault == "media":
        sec.html(ARCHIVE.format(accession=folder, name="k.htm"), b"%PDF", "application/pdf")
    if fault == "malformed":
        sec.html("https://www.sec.gov/files/company_tickers.json", b"{not json", "application/json")
    if fault == "index_omits":
        sec.json(ARCHIVE.format(accession=folder, name="index.json"), {"directory": {"item": []}})
    result = acquire(tmp_path, sec)

    body = receipt(result)
    assert (body["status"], body["stage"], body["error_code"]) == ("failed", stage, code)
    if stage == "metadata":
        assert sec.count() == 0


def test_elapsed_limit_is_enforced(tmp_path: Path) -> None:
    ticks = iter(range(0, 10_000, 50))
    result = acquire(tmp_path, FakeSec(), monotonic=lambda: float(next(ticks)))
    assert result.error_code == "elapsed_exhausted"


def test_live_gate_and_preflight_digest_are_required(tmp_path: Path) -> None:
    sec = FakeSec()
    plan = preflight(tmp_path)
    with downloader(tmp_path, sec) as client:
        with pytest.raises(SecCorpusAcquisitionError) as gate:
            acquire_exact_sec_sources(downloader=client, preflight=plan,
                                      limits=AcquisitionLimitsV1(**LIMITS), live=False)
        tampered = plan.model_copy(update={"digest": "0" * 64})
        with pytest.raises(SecCorpusAcquisitionError) as digest:
            acquire_exact_sec_sources(downloader=client, preflight=tampered,
                                      limits=AcquisitionLimitsV1(**LIMITS), live=True)
    assert (gate.value.code, digest.value.code, sec.calls) == (
        "live_gate_required", "preflight_digest_mismatch", [])


def test_tampered_blob_is_reported_unverified_and_never_overwritten(tmp_path: Path) -> None:
    first = receipt(acquire(tmp_path, FakeSec()))
    inventory = json.loads((tmp_path / first["inventory_relative_path"]).read_text())
    primary = next(item for item in inventory["artifacts"] if item["artifact_role"].endswith("/k.htm"))
    blob = tmp_path / primary["relative_path"]
    blob.write_bytes(b"tampered")

    readiness = collect_raw_readiness(tmp_path, CIK)
    state = next(item for item in readiness.filings if item.accession == ANNUAL)
    assert state.primary_artifact.verified is False
    result = acquire(tmp_path, FakeSec())
    assert result.error_code == "blob_integrity_failed" and blob.read_bytes() == b"tampered"


def test_readiness_ignores_other_issuers_and_failed_records(tmp_path: Path) -> None:
    acquire(tmp_path, FakeSec(submissions_cik="0000000043"))
    assert collect_raw_readiness(tmp_path, CIK).filings == ()
    acquire(tmp_path, FakeSec())
    assert collect_raw_readiness(tmp_path, "0000000099").filings == ()
    assert {item.accession for item in collect_raw_readiness(tmp_path, CIK).filings} == {ANNUAL, QUARTER}


def test_8k_is_selectable_but_not_default(tmp_path: Path) -> None:
    sec = FakeSec()
    acquire(tmp_path, sec)
    assert not any(CURRENT.replace("-", "") in call for call in sec.calls)

    plan = preflight(tmp_path, forms=("10-K", "10-Q", "8-K"))
    sec = FakeSec()
    result = acquire(tmp_path, sec, plan=plan)
    assert (result.downloaded, result.reused, result.gaps) == (1, 0, 0)
    assert sec.count() == 2


def admitted(root: Path, *receipts: str, **forms):
    plan = build_admission_plan_v2(corpus_root=root, operation_receipt_paths=receipts, issuer_ciks=(CIK,), **forms)
    digest = canonical_digest(plan)
    relative = freeze_admission_plan(root, plan, expected_plan_digest=digest).relative_to(root).as_posix()
    return plan, relative, digest, admit_corpus(root, plan_relative_path=relative, expected_plan_digest=digest)


def test_v2_admission_survives_later_unrelated_acquisition(tmp_path: Path) -> None:
    first = acquire(tmp_path, FakeSec())
    relative_receipt = first.receipt_path.relative_to(tmp_path).as_posix()
    plan, relative, digest, result = admitted(tmp_path, relative_receipt)
    assert (result.admitted, result.rejected) == (2, 0)
    assert {item.form for item in plan.candidates} == {"10-K", "10-Q"}

    acquire(tmp_path, FakeSec(version=2))
    acquire(tmp_path, FakeSec(), plan=preflight(tmp_path, forms=("10-K", "10-Q", "8-K")))
    verified = verify_admission(tmp_path, plan_relative_path=relative, expected_plan_digest=digest)
    assert verified.manifest_digest == result.manifest_digest


def test_v2_admission_narrowed_forms_reject_a_stored_8k_and_verify(tmp_path: Path) -> None:
    """#1145: a plan narrowed to 10-K/10-Q rejects an admitted-form 8-K and round-trips its drift check."""
    receipts = [acquire(tmp_path, FakeSec()).receipt_path,
                acquire(tmp_path, FakeSec(), plan=preflight(tmp_path, forms=("10-K", "10-Q", "8-K"))).receipt_path]
    paths = [path.relative_to(tmp_path).as_posix() for path in receipts]
    plan, relative, digest, result = admitted(tmp_path, *paths, admitted_forms=("10-K", "10-Q"))
    assert plan.admitted_forms == ("10-K", "10-Q") and (result.admitted, result.rejected) == (2, 1)
    assert {item.form: item.rejection_reason for item in plan.candidates}["8-K"] == "form_not_admitted"
    verified = verify_admission(tmp_path, plan_relative_path=relative, expected_plan_digest=digest)
    assert verified.manifest_digest == result.manifest_digest
    default, *_ = admitted(tmp_path, *paths)
    assert default.admitted_forms == ADMITTED_FORMS and all(item.rejection_reason is None for item in default.candidates)


def test_exact_acquisition_leaves_v1_inventory_bytes_unchanged(tmp_path: Path) -> None:
    v1 = tmp_path / "operations/inventory-v1.json"
    v1.parent.mkdir(parents=True)
    v1.write_bytes(b'{"schema_version": "sec-corpus-inventory.v1", "artifacts": []}\n')
    before = v1.read_bytes()
    acquire(tmp_path, FakeSec())
    assert v1.read_bytes() == before


def test_v2_admission_binds_end_to_end_v3_materialization(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    output = tmp_path / "external"
    output.mkdir()
    first = acquire(corpus, FakeSec())
    acquire(corpus, FakeSec(version=2))
    plan, relative, digest, result = admitted(corpus, first.receipt_path.relative_to(corpus).as_posix())

    built = materialize_application_v3(
        corpus_root=corpus, plan_relative_path=relative, expected_plan_digest=digest,
        expected_admission_manifest_digest=result.manifest_digest, output_parent=output,
        forms=frozenset({"10-K", "10-Q"}))
    assert built.receipt.document_count == 2
    assert built.receipt.inventory_sha256 == plan.inventory_sha256

    inventory = corpus / receipt(first)["inventory_relative_path"]
    inventory.write_bytes(inventory.read_bytes() + b" ")
    with pytest.raises(ApplicationV3MaterializationError) as error:
        materialize_application_v3(
            corpus_root=corpus, plan_relative_path=relative, expected_plan_digest=digest,
            expected_admission_manifest_digest=result.manifest_digest, output_parent=output,
            forms=frozenset({"10-K", "10-Q"}))
    assert error.value.code == "operation_inventory_mismatch"


def test_rejected_index_is_never_reused_by_a_later_run(tmp_path: Path) -> None:
    folder = ANNUAL.replace("-", "")
    index_url = ARCHIVE.format(accession=folder, name="index.json")
    sec = FakeSec()
    sec.json(index_url, {"directory": {"item": []}})
    assert acquire(tmp_path, sec).error_code == "metadata_conflict"

    sec = FakeSec()
    result = acquire(tmp_path, sec)
    assert result.status == "complete" and sum(call == index_url for call in sec.calls) == 1


def test_aborted_and_retried_streams_count_against_bytes(tmp_path: Path) -> None:
    sec = FakeSec()
    url = ARCHIVE.format(accession=ANNUAL.replace("-", ""), name="k.htm")
    status, content, media = sec.routes[url]
    attempts = []

    def flaky(_request):
        attempts.append(1)
        if len(attempts) == 1:
            def broken():
                yield b"x" * 100
                raise httpx.ReadError("synthetic interruption")
            return httpx.Response(200, content=broken(), headers={"Content-Type": media})
        return httpx.Response(status, content=content, headers={"Content-Type": media})

    sec.routes[url] = flaky
    result = acquire(tmp_path, sec)
    (tmp_path / "clean").mkdir()
    clean = acquire(tmp_path / "clean", FakeSec())
    assert result.status == "complete"
    assert result.bytes["downloaded"] == clean.bytes["downloaded"] + 100


def test_storage_failure_still_writes_terminal_receipt(tmp_path: Path, monkeypatch) -> None:
    import stock_mates.sec_exact_acquisition as module

    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(module, "_store_blob", fail)
    body = receipt(acquire(tmp_path, FakeSec()))
    assert (body["status"], body["stage"], body["error_code"]) == ("failed", "metadata", "storage_failed")


def test_lock_wait_respects_elapsed_limit(tmp_path: Path) -> None:
    import fcntl

    lock = tmp_path / f"operations/locks/{CIK}-{ANNUAL}.lock"
    lock.parent.mkdir(parents=True)
    ticks = iter(range(10_000))
    with lock.open("a") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        result = acquire(tmp_path, FakeSec(), limits=LIMITS | dict(max_elapsed_seconds=30),
                         monotonic=lambda: float(next(ticks)))
    assert (result.error_code, receipt(result)["stage"]) == ("elapsed_exhausted", "filings")


def test_v2_admission_rejects_tampered_operation_records_and_blobs(tmp_path: Path) -> None:
    first = acquire(tmp_path, FakeSec())
    body = receipt(first)
    _plan, relative, digest, _result = admitted(tmp_path, first.receipt_path.relative_to(tmp_path).as_posix())
    inventory = tmp_path / body["inventory_relative_path"]
    original = inventory.read_bytes()
    inventory.write_bytes(original + b" ")
    with pytest.raises(CorpusAdmissionError) as error:
        verify_admission(tmp_path, plan_relative_path=relative, expected_plan_digest=digest)
    assert error.value.code == "operation_inventory_mismatch"

    inventory.write_bytes(original)
    record = next(item for item in json.loads(original)["artifacts"] if item["artifact_role"].endswith("/q.htm"))
    (tmp_path / record["relative_path"]).write_bytes(b"tampered")
    with pytest.raises(CorpusAdmissionError) as error:
        verify_admission(tmp_path, plan_relative_path=relative, expected_plan_digest=digest)
    assert error.value.code == "artifact_integrity_failed"
