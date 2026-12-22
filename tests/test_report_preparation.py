"""#1013 report preparation through the real Epic 3 stages; synthetic SEC and embeddings only."""
from __future__ import annotations

import json
from pathlib import Path
import threading
from types import SimpleNamespace

import lancedb  # noqa: F401  Import before pytest-socket; LanceDB uses a local asyncio socketpair.
import httpx
import pytest

from tests.model_selection import models
from tests.model_selection import pool_configuration
from stock_mates.config import Settings
from stock_mates.report_preparation_store import read_selection
from stock_mates.research.report_preparation import ReportPreparation, ReportPreparationUnavailable
from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
from tests.test_dense_incremental import Embedder

CIK = "0000000042"
SYMBOL = "TEST"
ANNUAL, AMENDED, QUARTER, EVENT, LATER = (f"0000000042-26-00000{n}" for n in range(1, 6))
BASE = [
    (ANNUAL, "10-K", "2026-02-01", "2026-02-01T15:00:00.000Z", "k.htm", "2025-12-31"),
    (AMENDED, "10-K/A", "2026-03-01", "2026-03-01T15:00:00.000Z", "ka.htm", "2025-12-31"),
    (QUARTER, "10-Q", "2026-05-01", "2026-05-01T15:00:00.000Z", "q.htm", "2026-03-31"),
    (EVENT, "8-K", "2026-06-01", "2026-06-01T15:00:00.000Z", "e.htm", "2026-06-01"),
]
NEW = (LATER, "10-Q", "2026-08-03", "2026-08-03T15:00:00.000Z", "q2.htm", "2026-06-30")
CUTOFF, LATER_CUTOFF, DELTA_CUTOFF = (
    "2026-07-15T12:00:00.000000Z", "2026-07-20T12:00:00.000000Z", "2026-08-10T12:00:00.000000Z")
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/42/{folder}/{name}"
HTML = {
    "k.htm": ("<html><body><h2>Item 1. Business</h2><p>Enterprise software contracts.</p>"
              "<h2>Item 1A. Risk Factors</h2><p>Supply concentration creates material risk.</p></body></html>"),
    "ka.htm": "<html><body><p>Amendment.</p></body></html>",
    "q.htm": ("<html><body><h2>Item 2. Management's Discussion and Analysis</h2>"
              "<p>Quarterly revenue grew on enterprise renewals.</p></body></html>"),
    "e.htm": "<html><body><h2>Item 8.01 Other Events</h2><p>The company announced a new facility.</p></body></html>",
    "q2.htm": ("<html><body><h2>Item 2. Management's Discussion and Analysis</h2>"
               "<p>Second quarter demand remained steady.</p></body></html>"),
}


def fact(value, accession, form, fy, fp, start, end, filed):
    return {"val": value, "accn": accession, "form": form, "fy": fy, "fp": fp, "start": start, "end": end,
            "filed": filed}


class FakeSec:
    """Synthetic SEC endpoints; counts every request; unknown URLs fail the test."""

    def __init__(self):
        self.filings = list(BASE)
        self.calls: list[str] = []
        self.lock = threading.Lock()
        self.down = False
        self.omit_tags: set[str] = set()  # concepts the issuer never reports (#1129)
        self.omit_accessions: set[str] = set()  # filings whose facts Companyfacts lacks (#1129)
        self.extra_tags: dict[str, dict] = {}  # further us-gaap concepts in Companyfacts (#1110)

    def add_filing(self):
        self.filings.append(NEW)

    def payloads(self):
        rows = self.filings
        recent = dict(
            accessionNumber=[r[0] for r in rows], form=[r[1] for r in rows], filingDate=[r[2] for r in rows],
            acceptanceDateTime=[r[3] for r in rows], primaryDocument=[r[4] for r in rows],
            reportDate=[r[5] for r in rows], primaryDocDescription=[""] * len(rows),
            items=["8.01" if r[1] == "8-K" else "" for r in rows])
        facts = []
        for value in (1000, 200):
            rows_ = [fact(value, ANNUAL, "10-K", 2025, "FY", "2025-01-01", "2025-12-31", "2026-02-01"),
                     fact(value // 4, QUARTER, "10-Q", 2026, "Q1", "2026-01-01", "2026-03-31", "2026-05-01")]
            if NEW in self.filings:
                rows_.append(fact(value // 4 + 1, LATER, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30",
                                  "2026-08-03"))
            facts.append([row for row in rows_ if row["accn"] not in self.omit_accessions])
        return {
            "https://www.sec.gov/files/company_tickers.json":
                {"0": {"cik_str": 42, "ticker": SYMBOL, "title": "Synthetic Issuer"},
                 "1": {"cik_str": 42, "ticker": "TESTB", "title": "Synthetic Issuer"}},
            f"https://data.sec.gov/submissions/CIK{CIK}.json":
                {"cik": "42", "name": "Synthetic Issuer", "tickers": [SYMBOL], "exchanges": ["Nasdaq"],
                 "sicDescription": "Services", "fiscalYearEnd": "1231", "filings": {"recent": recent}},
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json": {"cik": 42, "facts": {"us-gaap": {
                tag: value for tag, value in (
                    ("Revenues", {"label": "Revenues", "units": {"USD": facts[0]}}),
                    ("NetIncomeLoss", {"label": "Net income", "units": {"USD": facts[1]}}))
                if tag not in self.omit_tags} | self.extra_tags}},
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        with self.lock:
            self.calls.append(url)
        if self.down:
            return httpx.Response(503, content=b"unavailable")
        payloads = self.payloads()
        if url in payloads:
            return httpx.Response(200, content=json.dumps(payloads[url]).encode(),
                                  headers={"Content-Type": "application/json"})
        for accession, _form, _filed, _accepted, primary, _report in self.filings:
            folder = accession.replace("-", "")
            if url == ARCHIVE.format(folder=folder, name="index.json"):
                return httpx.Response(200, content=json.dumps(
                    {"directory": {"item": [{"name": primary, "type": "text.gif"}]}}).encode(),
                    headers={"Content-Type": "application/json"})
            if url == ARCHIVE.format(folder=folder, name=primary):
                return httpx.Response(200, content=HTML[primary].encode(),
                                      headers={"Content-Type": "text/html; charset=utf-8"})
        pytest.fail(f"unexpected SEC request {url}")

    def archive_requests(self):
        return sum(call.startswith("https://www.sec.gov/Archives/") for call in self.calls)


def settings_for(tmp_path, **overrides):
    root = tmp_path / "artifacts"
    corpus = root / "sec-corpus"
    corpus.mkdir(parents=True, exist_ok=True)
    (root / "receipts").mkdir(exist_ok=True)
    values = dict(_env_file=None, database_path=tmp_path / "app.sqlite3", external_artifacts_root=root,
                  sec_corpus_root=corpus, report_receipt_directory="receipts",
                  sec_user_agent="Synthetic test test@example.com", provider_max_retries=0,
                  openai_api_key="synthetic-only", **models())
    values.update(overrides)
    return Settings(**values)


def build_world(tmp_path, **overrides):
    from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider
    from stock_mates.sec_corpus_acquisition import SecCorpusDownloader
    settings = settings_for(tmp_path, **overrides)
    engine = create_engine_for_path(settings.database_path)
    init_database(engine)
    factory = create_session_factory(engine)
    sec, embedder = FakeSec(), Embedder()
    transport = httpx.MockTransport(sec.handler)

    def preparation(**kwargs):
        return ReportPreparation(
            settings=settings, session_factory=factory, repository_root=Path(__file__).resolve().parents[1],
            provider_factory=lambda: SecEdgarProvider(settings, transport=transport, sleeper=lambda _: None),
            downloader_factory=lambda: SecCorpusDownloader(
                corpus_root=settings.sec_corpus_root, user_agent=settings.sec_user_agent, transport=transport,
                sleeper=lambda _: None),
            embedding_adapter_factory=lambda pricing=None: embedder(),
            candidate_head="a" * 40, available_memory_bytes=lambda: 2 ** 34, **kwargs)

    return SimpleNamespace(settings=settings, engine=engine, factory=factory, sec=sec, embedder=embedder,
                           preparation=preparation, root=Path(settings.external_artifacts_root))


@pytest.fixture
def world(tmp_path):
    value = build_world(tmp_path)
    yield value
    value.engine.dispose()


def prepare(world, cutoff=CUTOFF, preparation=None, symbol=SYMBOL):
    preparation = preparation or world.preparation()
    with preparation.lock(symbol) as cik:
        prepared = preparation.prepare(symbol, cutoff, cik)
        prepared.close()
    return prepared


def directories(world, name):
    parent = world.root / "report-preparation" / name
    return sorted(p.name for p in parent.iterdir() if len(p.name) == 64 and p.is_dir())


def record(prepared):
    return json.loads(prepared.record_path.read_text())


def test_cold_start_prepares_identity_build_observations_and_index_then_pins_them(world):
    prepared = prepare(world)
    selection = read_selection(world.root, CIK)
    assert selection == prepared.selection and selection.symbol == SYMBOL and selection.cutoff == CUTOFF
    steps = record(prepared)["steps"]
    # Exactly the eligible admitted filings: 10-K and 10-Q (never the 8-K, #1145), index plus primary each.
    assert steps["acquisition"]["downloaded"] == 2 and steps["acquisition"]["gaps"] == 1
    assert world.sec.archive_requests() == 4
    assert steps["process"]["status"] == "built" and steps["dense"]["embedded_vectors"] > 0
    # #1126: the report's own scope check ran before embedding and passed.
    assert steps["scope"] == {"status": "checked"}
    assert steps["financials"]["status"] == "prepared"
    assert record(prepared)["gaps"] == [f"acquire_raw:{AMENDED}"]
    with world.factory() as session:
        identity = CompanyIdentityRepository(session).latest(SYMBOL)
    assert (identity.cik, identity.company_name) == (CIK, "Synthetic Issuer")
    assert directories(world, "v3") == [selection.v3_receipt_digest]
    assert directories(world, "dense") == [selection.dense_index_digest]
    assert prepared.database_path.is_file() and prepared.dense_directory.is_dir()
    # Measured storage by plane: raw source, derived V3 SQLite, observations, vectors.
    assert steps["acquisition"]["bytes"]["new_unique_raw"] > 0 and steps["acquisition"]["bytes"]["temporary_peak"] > 0
    assert steps["process"]["storage"]["database_bytes"] > 0 and steps["process"]["storage"]["retained_source_bytes"] > 0
    assert steps["financials"]["bytes"]["observation_json"] > 0
    assert steps["dense"]["storage"]["index_bytes_written"] > 0 and steps["dense"]["storage"]["copied_vector_bytes"] == 0


def test_scope_refusal_stops_before_any_embedding_call(world, monkeypatch):
    """#1126: an annual whose Item sections the report cannot scope is refused at zero cost."""
    monkeypatch.setitem(HTML, "k.htm", "<html><body><p>Unlabelled annual narrative.</p></body></html>")
    with pytest.raises(ReportPreparationUnavailable, match="^annual_sections_unavailable$"):
        prepare(world)
    assert world.embedder.requests == []
    (failed,) = [json.loads(p.read_text()) for p in (world.root / "report-preparation/records").iterdir()]
    assert failed["error_code"] == "annual_sections_unavailable"
    assert failed["steps"]["scope"] == {"status": "failed", "error_code": "annual_sections_unavailable"}
    assert "dense" not in failed["steps"] and read_selection(world.root, CIK) is None


def test_unchanged_evidence_downloads_processes_and_embeds_nothing(world):
    first = prepare(world)
    v3, dense = directories(world, "v3"), directories(world, "dense")
    calls, embedded = len(world.sec.calls), len(world.embedder.inputs)
    second = prepare(world, LATER_CUTOFF)

    new_calls = world.sec.calls[calls:]
    # One official metadata request; identity is already verified, nothing else is fetched.
    assert new_calls == [f"https://data.sec.gov/submissions/CIK{CIK}.json"]
    assert len(world.embedder.inputs) == embedded
    assert (directories(world, "v3"), directories(world, "dense")) == (v3, dense)
    steps = record(second)["steps"]
    assert "acquisition" not in steps
    # #1110: the figures were current, so the retained Companyfacts is re-read and every fact is reused.
    assert steps["process"] == {"status": "current"}
    assert steps["financials"]["status"] == "reused"
    assert steps["financials"]["inserted"] == {"annual": 0, "key_metric": 0, "quarterly": 0}
    assert steps["dense"]["status"] == "current" and steps["dense"]["embedded_vectors"] == 0
    assert record(second)["selection"]["published"] is False
    assert second.selection == first.selection == read_selection(world.root, CIK)


def test_one_new_filing_prepares_only_the_delta_and_removes_the_superseded_pair(world):
    first = prepare(world)
    embedded = len(world.embedder.inputs)
    world.sec.add_filing()
    archive = world.sec.archive_requests()
    delta = prepare(world, DELTA_CUTOFF)

    steps = record(delta)["steps"]
    assert world.sec.archive_requests() - archive == 2  # only the new 10-Q
    assert steps["acquisition"]["downloaded"] == 1
    assert steps["process"]["status"] == "built" and steps["process"]["processed"] == 1
    assert steps["process"]["reused"] >= 2
    new_inputs = world.embedder.inputs[embedded:]
    assert new_inputs and all("Second quarter" in text or "Item 2" in text for text in new_inputs)
    assert steps["dense"]["reused_vectors"] > 0
    assert steps["financials"]["status"] == "prepared"
    selection = read_selection(world.root, CIK)
    assert selection.v3_receipt_digest != first.selection.v3_receipt_digest
    # Superseded build and index are removed once the new selection is published.
    retention = record(delta)["retention"]
    assert retention["v3"]["removed"] == 1 and retention["dense"]["removed"] == 1
    assert directories(world, "v3") == [selection.v3_receipt_digest]
    assert directories(world, "dense") == [selection.dense_index_digest]

    # Continue (#1029) reopens only the current selection, with no SEC request, embedding or write.
    preparation = world.preparation(lock_timeout_seconds=0)
    calls, inputs, records = len(world.sec.calls), len(world.embedder.inputs), set(
        (world.root / "report-preparation" / "records").iterdir())
    assert not preparation.pinned_current(first.selection)  # superseded: its evidence was removed
    with pytest.raises(ReportPreparationUnavailable, match="^report_continue_evidence_changed$"):
        with preparation.reopen(first.selection):
            pytest.fail("a superseded preparation was reopened")
    assert preparation.pinned_current(delta.selection)
    usable = preparation._selection_usable
    preparation._selection_usable = lambda selection: False  # its build or index no longer verifies
    with pytest.raises(ReportPreparationUnavailable, match="^report_continue_evidence_changed$"):
        with preparation.reopen(delta.selection):
            pytest.fail("unverified evidence was reopened")
    preparation._selection_usable = usable
    with preparation.reopen(delta.selection, skipped_8k=[EVENT]) as reopened:
        assert (reopened.selection, reopened.summary) == (delta.selection, {"skipped_8k": [EVENT]})
        assert reopened.database_path == delta.database_path and reopened.dense_directory == delta.dense_directory
        # The company lock is held: an equivalent Continue or preparation refuses at once.
        with pytest.raises(ReportPreparationUnavailable, match="^report_preparation_busy$"):
            with preparation.reopen(delta.selection):
                pass
    assert (len(world.sec.calls), len(world.embedder.inputs)) == (calls, inputs)
    assert set((world.root / "report-preparation" / "records").iterdir()) == records


def test_unreachable_sec_refuses_before_any_work_and_keeps_the_selection(world):
    first = prepare(world)
    world.sec.down = True
    embedded = len(world.embedder.inputs)
    with pytest.raises(ReportPreparationUnavailable, match="^report_sec_unavailable$"):
        prepare(world, LATER_CUTOFF)
    assert len(world.embedder.inputs) == embedded
    assert read_selection(world.root, CIK) == first.selection
    failed = [json.loads(p.read_text()) for p in (world.root / "report-preparation/records").iterdir()]
    assert sorted(r["status"] for r in failed) == ["failed", "selected"]
    assert next(r for r in failed if r["status"] == "failed")["error_code"] == "report_sec_unavailable"


def _filings(count, *, year, filed, accepted, first=100, form="8-K"):
    return [(f"0000000042-{year % 100:02d}-{n:06d}", form, filed, accepted, "e.htm", filed)
            for n in range(first, first + count)]


def test_a_long_history_is_narrowed_at_stage_zero_and_a_still_long_window_names_the_capacity(world):
    # #1140: 300 filings older than the latest 10-K are discarded history, not a capacity problem.
    world.sec.filings = _filings(300, year=2019, filed="2019-05-01", accepted="2019-05-01T15:00:00.000Z") + BASE
    metadata = world.preparation()._official_metadata(CIK, CUTOFF)
    assert sorted(e.accession for e in metadata.entries) == sorted(r[0] for r in BASE)
    assert metadata.status == "available" and not metadata.older_pages
    world.sec.filings = BASE + _filings(300, year=2026, filed="2026-06-02", accepted="2026-06-02T15:00:00.000Z")
    with pytest.raises(ReportPreparationUnavailable, match="^report_filing_inventory_capacity$"):
        prepare(world)
    assert world.sec.archive_requests() == 0 and read_selection(world.root, CIK) is None
    failed = [json.loads(p.read_text()) for p in (world.root / "report-preparation/records").iterdir()]
    assert [r["error_code"] for r in failed] == ["report_filing_inventory_capacity"]


def test_a_complete_listing_without_a_10k_is_refused_by_name(world):
    world.sec.filings = [r for r in BASE if r[1] != "10-K"]
    with pytest.raises(ReportPreparationUnavailable, match="^report_annual_filing_not_listed$"):
        prepare(world)
    assert world.sec.archive_requests() == 0 and read_selection(world.root, CIK) is None


@pytest.mark.parametrize("case", ["partial", "no_acceptance_time", "accepted_after_cutoff", "conflicting_local"])
def test_only_a_complete_listing_with_no_10k_at_all_is_called_not_listed(case):
    from stock_mates.research.report_preparation import _uncertain_code
    from stock_mates.research.sec_freshness_preflight import (
        LocalReadinessV1, OfficialMetadataV1, PreflightRequestV1, resolve_sec_freshness)
    from tests.test_sec_freshness_preflight import (
        CIK as P_CIK, CUTOFF as P_CUTOFF, annual_entry, local_filing, official, quarter_entry)
    annual, filings, status = annual_entry(), [], "available"
    if case == "partial":
        annual, status = None, "partial"
    elif case == "no_acceptance_time":
        annual["acceptance_time"] = None
    elif case == "accepted_after_cutoff":
        annual["acceptance_time"], annual["filing_date"] = "2026-08-01T10:00:00.000000Z", "2026-08-01"
    else:
        filings = [local_filing(annual["accession"], "10-K", "2026-02-01T11:00:00.000000Z", "k.htm")]
    entries = [quarter_entry()] + ([annual] if annual else [])
    metadata = OfficialMetadataV1.model_validate(official(entries, status=status, older_pages=status == "partial"))
    preflight = resolve_sec_freshness(
        PreflightRequestV1(cik=P_CIK, cutoff=P_CUTOFF, source_policy_id="sec-edgar.public-data"), metadata,
        LocalReadinessV1.model_validate(dict(filings=filings, index_status="compatible",
                                             financial_observations_present=True, retrieval_hit_count=None)))
    assert preflight.freshness == "uncertain" and "no_annual_anchor" in preflight.limitations
    assert _uncertain_code(preflight, metadata) == "report_freshness_uncertain"
    bare = OfficialMetadataV1.model_validate(official([quarter_entry()]))
    plain = resolve_sec_freshness(
        PreflightRequestV1(cik=P_CIK, cutoff=P_CUTOFF, source_policy_id="sec-edgar.public-data"), bare,
        LocalReadinessV1.model_validate(dict(filings=[], index_status="absent",
                                             financial_observations_present=False, retrieval_hit_count=None)))
    assert _uncertain_code(plain, bare) == "report_annual_filing_not_listed"


def test_the_named_stage_zero_refusals_reach_the_user_unchanged():
    from stock_mates.research.report_runs import report_code
    for code in ("report_filing_inventory_capacity", "report_annual_filing_not_listed"):
        assert report_code(code) == code


def test_cold_start_with_sec_down_or_unknown_symbol_refuses_without_writes(world):
    world.sec.down = True
    with pytest.raises(ReportPreparationUnavailable, match="^report_sec_unavailable$"):
        prepare(world)
    world.sec.down = False
    with pytest.raises(ReportPreparationUnavailable, match="^report_company_identity_unavailable$"):
        prepare(world, symbol="OTHER")
    assert not list((world.root / "sec-corpus").rglob("receipt.json"))
    assert read_selection(world.root, CIK) is None
    refusals = sorted(json.loads(p.read_text())["error_code"]
                      for p in (world.root / "report-preparation/records").iterdir())
    assert refusals == ["report_company_identity_unavailable", "report_sec_unavailable"]


def test_a_local_embedding_server_failure_keeps_its_own_code(world, monkeypatch):
    """#1401: a dense_local_* cause reaches the run unchanged; other dense causes stay collapsed."""
    def refuse(self):
        raise ValueError("dense_local_server_unavailable")
    monkeypatch.setattr(type(world.embedder), "__call__", refuse)
    with pytest.raises(ReportPreparationUnavailable, match="^dense_local_server_unavailable$"):
        prepare(world)
    monkeypatch.setattr(type(world.embedder), "__call__", lambda self: (_ for _ in ()).throw(ValueError("dense_x")))
    with pytest.raises(ReportPreparationUnavailable, match="^report_preparation_failed$"):
        prepare(world)
    codes = sorted(json.loads(p.read_text())["error_code"]
                   for p in (world.root / "report-preparation/records").iterdir())
    assert codes == ["dense_local_server_unavailable", "report_preparation_failed"]


def test_failed_delta_preparation_keeps_the_previous_selection_and_evidence(world):
    first = prepare(world)
    world.sec.add_filing()
    world.embedder.fail_on_call = len(world.embedder.requests) + 1
    with pytest.raises(ReportPreparationUnavailable, match="^report_preparation_failed$"):
        prepare(world, DELTA_CUTOFF)
    assert read_selection(world.root, CIK) == first.selection
    assert first.selection.v3_receipt_digest in directories(world, "v3")
    assert first.selection.dense_index_digest in directories(world, "dense")

    # Another company's retention never removes this still-selected pair.
    from stock_mates.sec_lexical_v3_retention import plan_retention
    plan = plan_retention(world.root / "report-preparation/v3", settings=world.settings)
    reasons = {item.receipt_digest: item.keep_reasons for item in plan.builds}
    assert "selected" in reasons[first.selection.v3_receipt_digest]

    # The retry completes from the retained work without re-downloading the new filing.
    world.embedder.fail_on_call = None
    archive = world.sec.archive_requests()
    retried = prepare(world, DELTA_CUTOFF)
    assert world.sec.archive_requests() == archive
    assert read_selection(world.root, CIK) == retried.selection != first.selection


def test_equivalent_concurrent_preparations_download_and_embed_once(world):
    results, errors = [], []

    def run():
        try:
            results.append(prepare(world))
        except Exception as error:  # pragma: no cover - surfaced below
            errors.append(error)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert world.sec.archive_requests() == 4
    assert len({r.selection.v3_receipt_digest for r in results}) == 1
    embedded = [record(r)["steps"]["dense"]["embedded_vectors"] for r in results]
    assert sorted(embedded)[0] == 0 and sorted(embedded)[1] > 0


def test_wrong_issuer_metadata_is_refused(world, monkeypatch):
    payloads = world.sec.payloads

    def wrong():
        value = payloads()
        value[f"https://data.sec.gov/submissions/CIK{CIK}.json"]["cik"] = "43"
        return value
    monkeypatch.setattr(world.sec, "payloads", wrong)
    with pytest.raises(ReportPreparationUnavailable, match="^report_sec_unavailable$"):
        prepare(world)
    assert read_selection(world.root, CIK) is None


def test_selected_build_is_read_only_for_the_report(world):
    from sqlalchemy import text
    prepared = prepare(world)
    before = prepared.database_path.read_bytes()
    factory = prepared.source_session_factory()
    try:
        with factory() as session:
            assert session.execute(text("SELECT count(*) FROM document_snapshot")).scalar() >= 2
            with pytest.raises(Exception):
                session.execute(text("DELETE FROM document_snapshot"))
    finally:
        prepared.close()
    assert prepared.database_path.read_bytes() == before


def native_transport(monkeypatch, sec, calls):
    """Route the native composition's SEC, embedding and chat requests to synthetic responders."""
    import httpcore
    from tests.test_dense_incremental import text_vector
    from tests.test_report_adaptive_sections import adaptive_plan, with_coverage
    from tests.plan_replies import DEFAULT_PLAN_REPLY, PLAN_SCHEMA_NAME

    def send(_pool, request):
        url = f"{request.url.scheme.decode()}://{request.url.host.decode()}{request.url.target.decode()}"
        if request.url.host in (b"www.sec.gov", b"data.sec.gov"):
            response = sec.handler(httpx.Request("GET", url))
            return httpcore.Response(response.status_code, headers=[
                (b"content-type", response.headers.get("content-type", "").encode())], content=response.content)
        data = json.loads(b"".join(request.stream))
        calls.append(data)
        if "input" in data:
            result = {"object": "list", "model": data["model"],
                      "data": [{"object": "embedding", "index": i, "embedding": text_vector(text)}
                               for i, text in enumerate(data["input"])],
                      "usage": {"prompt_tokens": 17, "total_tokens": 17}}
        else:
            payload = json.loads(data["messages"][-1]["content"])
            if data["response_format"]["json_schema"]["name"] == "report_section_plan_adaptive_v1":
                text = json.dumps(with_coverage(adaptive_plan(wire=True), data["response_format"]["json_schema"]["schema"]))
            elif "evidence_package" in payload:
                alias = payload["evidence_package"]["passages"]["occurrences"][0]["ID"]
                value = {"claims": [
                    {"section": "economics", "kind": "fact", "text": f"Enterprise software contracts. [{alias}]",
                     "citation_ids": [alias], "topic_ids": ["T1"], "temporal": "current_status"},
                    {"section": "risks", "kind": "fact", "text": f"Contractual conditions remain relevant. [{alias}]",
                     "citation_ids": [alias], "topic_ids": ["T1"], "temporal": "not_time_sensitive"}],
                    "limitations": [],
                    "resolutions": [dict(section_id=section["id"], question_id=q["id"], status="partial")
                                    for section in payload["report_plan"]["sections"] for q in section["questions"]]}
                text = json.dumps(value)
            else:
                assert data["response_format"]["json_schema"]["name"] == PLAN_SCHEMA_NAME
                text = DEFAULT_PLAN_REPLY
            result = {"id": "synthetic", "model": data["model"], "object": "chat.completion",
                      "service_tier": "default", "choices": [{"index": 0, "message": {
                          "role": "assistant", "content": text}, "finish_reason": "stop"}],
                      "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}
        return httpcore.Response(200, headers=[(b"content-type", b"application/json")],
                                 content=json.dumps(result).encode())

    monkeypatch.setattr(httpcore.ConnectionPool, "handle_request", send)


# On LangGraph, the only driver (#1031): (False, False) is the uninterrupted chain; the
# skipped-8-K case is interrupted and continued (#1029).


def interrupted_then_continued(deps, settings, sec, calls, monkeypatch, clock):
    """Die at the writer reservation, restart (reconcile), then Continue over HTTP (#1029)."""
    from dataclasses import replace
    from stock_mates.research.report_admission import ReportRunStore
    from stock_mates.workbench import lifecycle
    from stock_mates.workbench.app import create_app
    from tests.report_run_helpers import start_report
    from tests.test_workbench_report_runs import CONTINUE, RUN, call, crash_writer, dies
    app = create_app(deps, serve_spa=False, enabled_features=frozenset({"qa"}))
    holder = {}
    with dies(monkeypatch, lambda: app.state.report_runs.wait(holder["run"], 120)) as patch:
        crash_writer(patch, None)
        holder["run"] = start_report(app, SYMBOL).run_id
    deps.shutdown()
    run_id, external = holder["run"], Path(settings.external_artifacts_root)
    receipts = external / "receipts"
    pin = ReportRunStore(receipts, repository_root=Path(__file__).resolve().parents[1]).state(run_id).prepared
    selection = read_selection(external, CIK)
    assert pin["selection"] == selection.model_dump(mode="json") and pin["skipped_8k"] == [EVENT]
    assert pin["acquisition_operation_id"] is not None  # the one cycle this run consumed
    preparation = external / "report-preparation"
    evidence = sorted(p.relative_to(preparation) for p in preparation.rglob("*") if p.parent.name != "locks")
    sec_calls, model_calls = len(sec.calls), len(calls)

    deps = replace(lifecycle.build_dependencies(settings), clock=lambda: clock[0])
    app = create_app(deps, serve_spa=False, enabled_features=frozenset({"qa"}))
    view = call(app, RUN, "GET", run_id)
    assert (view["status"], view["continue_available"], view["stage"]) == ("interrupted", True, "planning_sections")
    from tests.report_run_helpers import await_report
    saved = await_report(app, call(app, CONTINUE, "POST", run_id), 120)
    # No SEC request, download, processing, embedding or preparation record: only the writer call.
    assert len(sec.calls) == sec_calls
    assert [("input" in c) for c in calls[model_calls:]] == [False]
    assert sorted(p.relative_to(preparation) for p in preparation.rglob("*") if p.parent.name != "locks") == evidence
    receipt = deps.planner_receipt_reader(saved.conversation_id)
    assert receipt.record["root"]["build_id"] == selection.build_id
    assert receipt.record["request"]["requested_at"] == "2026-07-15T12:00:00.000000Z"
    assert read_selection(external, CIK) == selection
    # Recovery payload, measured apart from the evidence it never copies.
    checkpoint = (receipts / "runs" / f"{run_id}.checkpoint.sqlite").stat().st_size
    journal = (receipts / "runs" / f"{run_id}.run.jsonl").stat().st_size
    assert checkpoint < 256 * 1024 and journal < 4 * 1024, (checkpoint, journal)
    return deps, saved.conversation_id


def test_startup_requires_sec_roots_and_contact_for_preparation(tmp_path):
    from stock_mates.workbench import lifecycle
    for missing in ("sec_corpus_root", "sec_user_agent"):
        with pytest.raises(ValueError, match="^report_preparation_configuration_invalid$"):
            lifecycle.build_dependencies(settings_for(tmp_path, **{missing: None}))
    assert not (tmp_path / "app.sqlite3").exists()


def test_retained_but_unselected_evidence_is_processed_without_downloads(world):
    first = prepare(world)
    (world.root / "report-preparation/selections" / f"CIK{CIK}.json").unlink()
    archive, embedded = world.sec.archive_requests(), len(world.embedder.inputs)
    again = prepare(world, LATER_CUTOFF)
    steps = record(again)["steps"]
    assert world.sec.archive_requests() == archive and "acquisition" not in steps
    assert len(world.embedder.inputs) == embedded  # every vector reused from the bound index
    assert steps["process"]["status"] == "reused"
    assert again.selection.v3_receipt_digest == first.selection.v3_receipt_digest
    assert directories(world, "v3") == [first.selection.v3_receipt_digest]


def test_missing_observations_are_prepared_without_filing_downloads(world):
    """#1129: figure gaps are recorded, never a refusal; missing rows are re-prepared without downloads."""
    from sqlalchemy import delete
    from stock_mates.storage.models import AnnualFundamentalObservationRow, QuarterlyFundamentalObservationRow
    world.sec.omit_tags = {"NetIncomeLoss"}  # the issuer reports no NetIncomeLoss concept
    first = prepare(world)
    assert record(first)["status"] == "selected" and "financial_gaps" not in record(first)
    with world.factory() as session:
        session.execute(delete(AnnualFundamentalObservationRow))
        session.execute(delete(QuarterlyFundamentalObservationRow))
        session.commit()
    world.sec.omit_accessions = {QUARTER}  # Companyfacts has no figures for the 10-Q yet
    archive, embedded = world.sec.archive_requests(), len(world.embedder.inputs)
    again = prepare(world, LATER_CUTOFF)
    summary = record(again)
    steps = summary["steps"]
    # A metadata-only operation refreshes Companyfacts for the later cutoff; no filing is fetched.
    assert world.sec.archive_requests() == archive and steps["acquisition"]["downloaded"] == 0
    assert steps["financials"]["status"] == "prepared" and sum(steps["financials"]["inserted"].values()) > 0
    assert steps["process"] == {"status": "current"} and len(world.embedder.inputs) == embedded
    assert summary["status"] == "selected" and summary["financial_gaps"] == [f"quarterly:{QUARTER}:revenues"]
    assert again.selection == first.selection


def test_filings_after_the_cutoff_are_never_acquired(world):
    prepared = prepare(world, "2026-05-15T12:00:00.000000Z")
    assert record(prepared)["steps"]["acquisition"]["downloaded"] == 2  # 10-K and 10-Q, not the 8-K
    assert not any(EVENT.replace("-", "") in call for call in world.sec.calls)


def test_reports_prepare_10k_and_10q_only_and_never_request_an_8k(world):
    """#1145: the 8-K is listed but never requested; the build admits 10-K and 10-Q only."""
    prepared = prepare(world)
    assert not any(EVENT.replace("-", "") in call for call in world.sec.calls)
    assert world.sec.archive_requests() == 4 and record(prepared)["steps"]["acquisition"]["downloaded"] == 2
    assert world.preparation()._admitted_accessions(prepared.selection) == {ANNUAL, QUARTER}


def test_a_window_of_many_8ks_prepares_within_bounds(world):
    """#1145: 8-Ks no longer count against the acquisition bounds (48 documents per preparation)."""
    world.sec.filings = BASE + _filings(70, year=2026, filed="2026-06-02", accepted="2026-06-02T15:00:00.000Z")
    prepared = prepare(world)
    assert world.sec.archive_requests() == 4 and read_selection(world.root, CIK) == prepared.selection


def test_an_8k_stored_by_an_earlier_preparation_is_rebuilt_out(world, monkeypatch):
    """#1145: a selection built when 8-Ks were admitted is unusable; the rebuild rejects the stored 8-K and
    no 8-K snapshot or vector reaches the new build or index, even through build and index reuse."""
    from stock_mates.grounded_research.corpus_admission import ADMITTED_FORMS
    from stock_mates.research import report_preparation as module
    with monkeypatch.context() as old:
        old.setattr(module, "FORMS", (*module.FORMS, "8-K", "8-K/A"))
        old.setattr(module, "BUILD_FORMS", ADMITTED_FORMS)
        first = prepare(world)
    assert EVENT in world.preparation()._admitted_accessions(first.selection)
    preparation = world.preparation()
    assert not preparation._selection_usable(first.selection)
    with pytest.raises(ReportPreparationUnavailable, match="^report_continue_evidence_changed$"):
        with preparation.reopen(first.selection):
            pytest.fail("an 8-K selection was reopened")
    archive = world.sec.archive_requests()
    second = prepare(world, LATER_CUTOFF)
    assert world.sec.archive_requests() == archive  # nothing new is downloaded
    assert second.selection.v3_receipt_digest != first.selection.v3_receipt_digest
    assert world.preparation()._admitted_accessions(second.selection) == {ANNUAL, QUARTER}
    from sqlalchemy import create_engine, text
    engine = create_engine(f"sqlite:///{second.database_path}")
    with engine.connect() as connection:
        forms = dict(connection.execute(text("select snapshot_id, form from sec_primary_filing_v2")).all())
    engine.dispose()
    assert sorted(forms.values()) == ["10-K", "10-Q"]
    import lancedb as _lancedb
    rows = _lancedb.connect(str(second.dense_directory)).open_table("vectors").to_arrow().to_pylist()
    assert rows and {row["snapshot_id"] for row in rows} <= set(forms)


def test_share_classes_of_one_issuer_serialize_and_never_mix_versions(world):
    """Two tickers, one CIK: one lock, one selection, one download and embedding."""
    results, errors = [], []

    def run(symbol):
        try:
            results.append(prepare(world, symbol=symbol))
        except Exception as error:  # pragma: no cover - surfaced below
            errors.append(error)

    threads = [threading.Thread(target=run, args=(symbol,)) for symbol in (SYMBOL, "TESTB")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert world.sec.archive_requests() == 4
    assert len({(r.selection.v3_receipt_digest, r.selection.dense_index_digest) for r in results}) == 1
    assert sorted(record(r)["steps"]["dense"]["embedded_vectors"] > 0 for r in results) == [False, True]
    assert directories(world, "v3") == [results[0].selection.v3_receipt_digest]


def test_raw_downloaded_but_never_processed_is_processed_without_downloads(world):
    from stock_mates.research.sec_freshness_preflight import (
        OfficialMetadataV1, PreflightRequestV1, resolve_sec_freshness)
    from stock_mates.sec_exact_acquisition import AcquisitionLimitsV1, acquire_exact_sec_sources, collect_raw_readiness
    from stock_mates.research.report_preparation import FORMS, SEC_LIMITS
    preparation = world.preparation()
    provider = preparation.provider_factory()
    metadata = OfficialMetadataV1.model_validate(provider.fetch_recent_filing_metadata(CIK))
    provider.close()
    request = PreflightRequestV1(cik=CIK, cutoff=CUTOFF, forms=FORMS, source_policy_id="sec-edgar.public-data")
    preflight = resolve_sec_freshness(request, metadata, collect_raw_readiness(world.settings.sec_corpus_root, CIK))
    with preparation.downloader_factory() as downloader:
        acquire_exact_sec_sources(downloader=downloader, preflight=preflight,
                                  limits=AcquisitionLimitsV1(**SEC_LIMITS), live=True)
    archive = world.sec.archive_requests()
    prepared = prepare(world)
    steps = record(prepared)["steps"]
    assert world.sec.archive_requests() == archive  # retained raw is reused, never re-downloaded
    # Only the identity needs a (metadata-only) cycle; no filing is selected again.
    assert steps["acquisition"]["downloaded"] == 0 and steps["acquisition"]["reused"] == 0
    assert steps["process"]["status"] == "built" and steps["process"]["processed"] == 2


def test_preparation_parent_retention_fails_closed_without_the_root(world):
    from stock_mates.sec_lexical_v3_retention import RetentionError, plan_retention
    prepare(world)
    unset = world.settings.model_copy(update={"external_artifacts_root": None})
    with pytest.raises(RetentionError, match="unconfigured|not configured") as error:
        plan_retention(world.root / "report-preparation/v3", settings=unset)
    assert error.value.code == "retention_selection_unverifiable"


def admit_8k(monkeypatch):
    """The 8-K skip path stays for the multi-source epic (#1034): re-admit 8-Ks as before #1145."""
    from stock_mates.grounded_research.corpus_admission import ADMITTED_FORMS
    from stock_mates.research import report_preparation as module
    monkeypatch.setattr(module, "FORMS", (*module.FORMS, "8-K", "8-K/A"))
    monkeypatch.setattr(module, "BUILD_FORMS", ADMITTED_FORMS)


def unmappable(monkeypatch, form):
    """Fault-inject the real typed-route check: one form's sections cannot be mapped uniquely."""
    import stock_mates.sec_lexical_materialization as lexical
    original = lexical.build_v3_typed_route_bindings
    marker = {"10-K": "Enterprise software", "10-Q": "Quarterly revenue", "8-K": "new facility"}[form]

    def check(**kwargs):
        if any(marker in chunk.body for chunk in kwargs["chunks"]):
            raise ValueError("V3 typed route structural mapping is not unique")
        return original(**kwargs)
    monkeypatch.setattr(lexical, "build_v3_typed_route_bindings", check)


def test_unmappable_8k_is_skipped_with_a_gap_and_the_company_still_builds(world, monkeypatch):
    from stock_mates.sec_lexical_v3_materialization import load_verified_application_v3_files
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.db import create_session_factory as factory_for
    admit_8k(monkeypatch)
    unmappable(monkeypatch, "8-K")
    prepared = prepare(world)
    rec = record(prepared)
    assert rec["status"] == "selected"
    assert rec["skipped_8k"] == [EVENT] and f"sec_8k_unmappable:{EVENT}" in rec["gaps"]
    assert rec["steps"]["process"]["skipped_8k"] == [EVENT] and rec["steps"]["process"]["processed"] == 2
    assert "sec_8k_unmappable_skipped" in prepared.selection.limitations
    # The 8-K is not admitted into the build at all: no snapshot, metadata or chunks.
    from sqlalchemy import text
    factory = prepared.source_session_factory()
    try:
        with factory() as session:
            accessions = {row[0] for row in session.execute(text(
                "SELECT accession FROM sec_primary_filing_v2"))}
            members = {d.snapshot_id for d in ApplicationDocumentIndexV3Repository(
                session.connection().connection.driver_connection).load_structural_documents(
                    prepared.selection.build_id)}
    finally:
        prepared.close()
    assert accessions == {ANNUAL, QUARTER} and len(members) == 2

    # Reuse stays a no-op: the recorded skip never re-triggers processing or a new build.
    v3, archive = directories(world, "v3"), world.sec.archive_requests()
    again = prepare(world, LATER_CUTOFF)
    steps = record(again)["steps"]
    assert steps["process"] == {"status": "current"} and steps["dense"]["status"] == "current"
    assert directories(world, "v3") == v3 and world.sec.archive_requests() == archive
    assert record(again)["skipped_8k"] == [EVENT] and record(again)["selection"]["published"] is False


@pytest.mark.parametrize("form", ["10-K", "10-Q"])
def test_unmappable_annual_or_quarterly_filing_still_fails_closed(world, monkeypatch, form):
    unmappable(monkeypatch, form)
    with pytest.raises(ReportPreparationUnavailable, match="^report_preparation_failed$"):
        prepare(world)
    failed = [json.loads(p.read_text()) for p in (world.root / "report-preparation/records").iterdir()]
    assert [(r["status"], r["stage_code"]) for r in failed] == [("failed", "typed_route_mapping_failed")]
    assert read_selection(world.root, CIK) is None and directories(world, "v3") == []


def test_materializer_default_stays_strict_for_8k(world, monkeypatch):
    """Only report preparation opts in; the operator's default still rejects the issuer."""
    from stock_mates.grounded_research.corpus_admission import (
        ADMISSION_ROOT, CorpusAdmissionManifestV1, canonical_digest)
    from stock_mates.sec_lexical_v3_materialization import (
        ApplicationV3MaterializationError, materialize_application_v3)
    admit_8k(monkeypatch)
    prepare(world)  # acquisition and admission, unpatched
    corpus = Path(world.settings.sec_corpus_root)
    plan, = (corpus / ADMISSION_ROOT / "plans").iterdir()
    manifest = CorpusAdmissionManifestV1.model_validate_json(
        (corpus / ADMISSION_ROOT / "admissions" / plan.stem / "corpus-admission-manifest-v1.json").read_bytes())
    strict = world.root / "strict-parent"
    strict.mkdir()
    unmappable(monkeypatch, "8-K")
    with pytest.raises(ApplicationV3MaterializationError) as error:
        materialize_application_v3(
            corpus_root=corpus, plan_relative_path=plan.relative_to(corpus).as_posix(),
            expected_plan_digest=plan.stem, expected_admission_manifest_digest=canonical_digest(manifest),
            output_parent=strict)
    assert error.value.code == "typed_route_mapping_failed"
    assert [p.name for p in strict.iterdir() if not p.name.startswith(".")] == []


def test_preparation_gap_line_is_bounded_and_validated():
    from stock_mates.research.report_pool_freshness import preparation_gap_limitation
    many = [f"0000000042-26-{n:06d}" for n in range(1, 40)]
    line = preparation_gap_limitation({"policy": "report-preparation-gaps.v1", "skipped_8k": many})
    assert len(line.encode("ascii")) <= 512 and "further 8-K filings" in line
    for bad in ({"policy": "other", "skipped_8k": [EVENT]}, {"policy": "report-preparation-gaps.v1", "skipped_8k": []},
                {"policy": "report-preparation-gaps.v1", "skipped_8k": [EVENT, EVENT]},
                {"policy": "report-preparation-gaps.v1", "skipped_8k": ["not-an-accession"]}):
        with pytest.raises(ValueError, match="preparation_gaps_invalid"):
            preparation_gap_limitation(bad)


def test_current_store_gains_facts_an_older_parser_skipped(world, monkeypatch):
    """#1110: stored figures that are already current still gain a fact the parser now reads (the net-debt
    gate's short-term borrowing tags) at the next preparation, re-read from the retained Companyfacts."""
    from stock_mates.data.providers import sec_edgar_provider
    from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
    paper = {"val": 7, "accn": QUARTER, "form": "10-Q", "fy": 2026, "fp": "Q1", "end": "2026-03-31",
             "filed": "2026-05-01"}
    world.sec.extra_tags = {"CommercialPaper": {"label": "Commercial paper", "units": {"USD": [paper]}}}
    monkeypatch.setattr(sec_edgar_provider, "KEY_METRIC_SPECS", tuple(
        spec for spec in sec_edgar_provider.KEY_METRIC_SPECS if spec.metric != "commercial_paper"))
    prepare(world)

    def stored():
        with world.factory() as session:
            return [row.tag for row in QuarterlyKeyMetricRepository(session).list_for_symbol(SYMBOL)]
    assert stored() == []
    monkeypatch.undo()
    calls = len(world.sec.calls)
    second = prepare(world, LATER_CUTOFF)
    assert stored() == ["CommercialPaper"]
    assert world.sec.calls[calls:] == [f"https://data.sec.gov/submissions/CIK{CIK}.json"]  # nothing re-downloaded
    steps = record(second)["steps"]
    assert "acquisition" not in steps
    assert steps["financials"]["inserted"] == {"annual": 0, "key_metric": 1, "quarterly": 0}


def test_failed_refresh_of_a_current_store_fails_closed(world):
    """#1110 (owner Q7 A): the re-read now runs on an already-current store too, so a retained Companyfacts that
    fails verification refuses preparation instead of reporting from rows the parser could not refresh."""
    first = prepare(world)
    corpus = Path(world.settings.sec_corpus_root)
    inventories = list((corpus / "operations").rglob("inventory.json"))
    assert inventories
    for inventory in inventories:
        for item in json.loads(inventory.read_text())["artifacts"]:
            if item["artifact_role"] == f"issuers/CIK{CIK}/companyfacts":
                blob = corpus / item["relative_path"]
                blob.write_bytes(blob.read_bytes() + b" ")
    with pytest.raises(ReportPreparationUnavailable, match="^report_preparation_failed$"):
        prepare(world, LATER_CUTOFF)
    records = [json.loads(p.read_text()) for p in (world.root / "report-preparation/records").iterdir()]
    failed = [r for r in records if r.get("error_code") == "report_preparation_failed"]
    assert len(failed) == 1
    assert failed[0]["steps"]["financials"] == {"status": "failed", "error_code": "retained_artifact_invalid"}
    assert "dense" not in failed[0]["steps"] and first.selection is not None


# #844: one preparation reads raw, v3 and dense readiness once when nothing was written in between.
def _count_readiness(monkeypatch):
    from stock_mates import sec_exact_acquisition, sec_financial_readiness, sec_lexical_v3_materialization as v3
    counts = {"raw": 0, "v3": 0, "financial": 0}

    def wrap(module, name, key):
        real = getattr(module, name)

        def counted(*args, **kwargs):
            counts[key] += 1
            return real(*args, **kwargs)
        monkeypatch.setattr(module, name, counted)
    wrap(sec_exact_acquisition, "collect_raw_readiness", "raw")
    wrap(v3, "application_v3_readiness", "v3")
    wrap(sec_financial_readiness, "financial_readiness", "financial")
    return counts


def test_a_warm_preparation_reads_corpus_readiness_once_and_financials_every_time(world, monkeypatch):
    prepare(world)
    counts = _count_readiness(monkeypatch)
    second = prepare(world, LATER_CUTOFF)
    assert counts["raw"] == 1 and counts["v3"] == 1
    # Financial readiness runs for each of the three evaluations (and the gap read), never reused.
    assert counts["financial"] >= 3
    assert record(second)["selection"]["published"] is False


def test_a_cold_preparation_with_an_acquisition_and_a_build_re_evaluates_in_full(world, monkeypatch):
    counts = _count_readiness(monkeypatch)
    prepare(world)
    assert counts["raw"] == 3


def test_an_acquisition_without_a_build_reads_again_once_and_the_final_check_reuses_that(world, monkeypatch):
    from sqlalchemy import delete
    from stock_mates.storage.models import AnnualFundamentalObservationRow, QuarterlyFundamentalObservationRow
    prepare(world)
    with world.factory() as session:
        session.execute(delete(AnnualFundamentalObservationRow))
        session.execute(delete(QuarterlyFundamentalObservationRow))
        session.commit()
    counts = _count_readiness(monkeypatch)
    again = prepare(world, LATER_CUTOFF)
    assert "acquisition" in record(again)["steps"] and record(again)["steps"]["process"] == {"status": "current"}
    assert counts["raw"] == 2  # before the acquisition, and after it (reused by the final check)


def test_a_changed_candidate_digest_forces_the_final_evaluation_to_read_again(world, monkeypatch):
    prepare(world)
    counts = _count_readiness(monkeypatch)
    real = ReportPreparation._dense
    monkeypatch.setattr(ReportPreparation, "_dense", lambda self, *a, **k: "f" * 64 if real(self, *a, **k) else None)
    with pytest.raises(ReportPreparationUnavailable):
        prepare(world, LATER_CUTOFF)
    assert counts["raw"] == 2  # first evaluation, reused for the second, read again for the changed candidate


def test_a_readiness_failure_on_the_first_check_still_fails_closed(world, monkeypatch):
    from stock_mates import sec_exact_acquisition

    def broken(*args, **kwargs):
        raise OSError("synthetic")
    monkeypatch.setattr(sec_exact_acquisition, "collect_raw_readiness", broken)
    with pytest.raises(ReportPreparationUnavailable, match="^report_preparation_failed$"):
        prepare(world)


def test_mda_headings_switch_off_builds_v1_and_turning_it_on_rebuilds_quarterlies_under_v6(world):
    """#1552: the switch is on by default; with it off a 10-Q is built under v1, and turning it on makes the selected
    build no longer current, so the next preparation rebuilds and the 10-Q carries v6 (the 10-K stays v1)."""
    import sqlite3
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository

    def versions(prepared):
        connection = sqlite3.connect(f"file:{prepared.database_path}?mode=ro", uri=True)
        try:
            build_id = record(prepared)["steps"]["process"].get("build_id") or prepared.selection.build_id
            documents = ApplicationDocumentIndexV3Repository(connection).load_structural_documents(build_id)
            return sorted(d.extractor_version for d in documents)
        finally:
            connection.close()

    assert world.settings.sec_mda_headings is True  # on by default (#1552 switch-on)
    world.settings.sec_mda_headings = False
    first = prepare(world)
    assert versions(first) == ["sec-structural-visible-extractor.v1"] * 2
    world.settings.sec_mda_headings = True
    second = prepare(world)
    assert record(second)["steps"]["process"]["status"] == "built"
    assert versions(second) == ["sec-structural-visible-extractor.10q-mda.v6", "sec-structural-visible-extractor.v1"]
