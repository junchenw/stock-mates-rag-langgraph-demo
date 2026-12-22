"""Offline, synthetic tests for verified SEC financial readiness (#1010)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading

import pytest
from sqlalchemy import func, select

from stock_mates import sec_corpus_command
from stock_mates.config import Settings
from stock_mates.data.schemas import CompanyIdentity, ProviderMetadata
from stock_mates.grounded_research.corpus_admission import (
    OperationArtifactV1,
    OperationInventoryV1,
    OperationReceiptV1,
)
from stock_mates.research.report_source_first_financial import retain_scoped_observations
from stock_mates.research.sec_freshness_preflight import (
    LocalReadinessV1,
    OfficialMetadataV1,
    PreflightRequestV1,
    resolve_sec_freshness,
)
from stock_mates.sec_financial_readiness import (
    SecFinancialReadinessError,
    financial_readiness,
    prepare_sec_financial_observations,
)
from tests.support_sec_financial_readiness import with_financial_readiness
from stock_mates.storage.company_identity import CompanyIdentityRepository
from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
from stock_mates.storage.fundamental_history import AnnualFundamentalRepository
from stock_mates.storage.models import (
    AnnualFundamentalObservationRow,
    QuarterlyFundamentalObservationRow,
    QuarterlyKeyMetricObservationRow,
)
from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository

CIK = "0000000042"
SYMBOL = "TEST"
CUTOFF = "2026-07-15T12:00:00.000000Z"
ANNUAL = "0000000042-26-000001"
AMENDED = "0000000042-26-000002"
QUARTER = "0000000042-26-000003"
SAME_DAY = "0000000042-26-000005"
LATE = "0000000042-26-000006"
UNTIMED = "0000000042-26-000007"
NEXT_QUARTER = "0000000042-26-000008"
OLD_ANNUAL = "0000000042-25-000001"
ACCEPTED = {
    ANNUAL: "2026-02-01T15:00:00.000Z",
    AMENDED: "2026-03-01T15:00:00.000Z",
    QUARTER: "2026-05-01T15:00:00.000Z",
    NEXT_QUARTER: "2026-07-01T15:00:00.000Z",
    SAME_DAY: "2026-07-15T20:00:00.000Z",
    LATE: "2026-08-01T15:00:00.000Z",
}
FORMS = {ANNUAL: "10-K", AMENDED: "10-K/A", QUARTER: "10-Q", NEXT_QUARTER: "10-Q",
         SAME_DAY: "10-Q", LATE: "10-Q"}


def fact(value, accession, form, fy, fp, start, end, filed, frame=None):
    item = {"val": value, "accn": accession, "form": form, "fy": fy, "fp": fp,
            "start": start, "end": end, "filed": filed}
    if frame is not None:
        item["frame"] = frame
    return item


def annual_facts(tag_value):
    return [
        fact(tag_value, ANNUAL, "10-K", 2025, "FY", "2025-01-01", "2025-12-31", "2026-02-01", "CY2025"),
        # Same-filing comparative of the prior year.
        fact(tag_value - 100, ANNUAL, "10-K", 2025, "FY", "2024-01-01", "2024-12-31", "2026-02-01"),
        fact(tag_value - 100, OLD_ANNUAL, "10-K", 2024, "FY", "2024-01-01", "2024-12-31", "2025-02-01",
             "CY2024"),
        fact(tag_value + 5, AMENDED, "10-K/A", 2025, "FY", "2025-01-01", "2025-12-31", "2026-03-01"),
    ]


def quarter_facts(tag_value, *, extra=()):
    rows = [
        fact(tag_value, QUARTER, "10-Q", 2026, "Q1", "2026-01-01", "2026-03-31", "2026-05-01"),
        fact(tag_value + 1, SAME_DAY, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30", "2026-07-15"),
        fact(tag_value + 2, LATE, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30", "2026-08-01"),
        fact(tag_value + 3, UNTIMED, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30", "2026-07-14"),
    ]
    return rows + list(extra)


def companyfacts(*, revenue=1000, net=200, quarter=True, extra_quarter=(), cik=42):
    revenues = annual_facts(revenue) + (quarter_facts(revenue // 4, extra=extra_quarter) if quarter else [])
    income = annual_facts(net) + (quarter_facts(net // 4) if quarter else [])
    return {
        "cik": cik,
        "facts": {"us-gaap": {
            "Revenues": {"label": "Revenues", "units": {"USD": revenues}},
            "NetIncomeLoss": {"label": "Net income", "units": {"USD": income}},
            "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [
                fact(50, QUARTER, "10-Q", 2026, "Q1", "2026-01-01", "2026-03-31", "2026-05-01")]}},
        }},
    }


def submissions(cik=42):
    accessions = sorted(ACCEPTED)
    return {"cik": str(cik), "filings": {"recent": {
        "accessionNumber": accessions,
        "acceptanceDateTime": [ACCEPTED[a] for a in accessions],
        "form": [FORMS[a] for a in accessions],
    }}}


class Corpus:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.count = 0

    def blob(self, content: bytes) -> tuple[str, str]:
        digest = hashlib.sha256(content).hexdigest()
        relative = f"authoritative/blobs/sha256/{digest[:2]}/{digest}"
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(content)
        return relative, digest

    def operation(self, facts=None, subs=None, *, status="complete", cik=CIK, cutoff=CUTOFF) -> str:
        self.count += 1
        operation_id = f"20260716T00000{self.count}Z-0000000{self.count}"
        directory = self.root / "operations/acquisitions" / operation_id
        directory.mkdir(parents=True)
        artifacts = []
        for name, payload in (("companyfacts", facts or companyfacts()), ("submissions", subs or submissions())):
            content = json.dumps(payload).encode()
            relative, digest = self.blob(content)
            artifacts.append(OperationArtifactV1(
                source_url=f"https://data.sec.gov/{name}/CIK{CIK}.json", relative_path=relative, sha256=digest,
                byte_count=len(content), media_type="application/json", acquired_at="2026-07-16T00:00:00Z",
                artifact_role=f"issuers/CIK{CIK}/{name}", state="downloaded"))
        inventory = json.dumps(OperationInventoryV1(
            operation_id=operation_id, artifacts=tuple(artifacts)).model_dump(mode="json")).encode()
        (directory / "inventory.json").write_bytes(inventory)
        receipt = OperationReceiptV1(
            operation_id=operation_id, preflight_digest="0" * 64, cik=cik, symbol=SYMBOL, cutoff=cutoff,
            forms=("10-K", "10-Q"), limits={}, status=status, stage=None if status == "complete" else "metadata",
            error_code=None if status == "complete" else "metadata_unavailable", filings=(),
            inventory_relative_path=f"operations/acquisitions/{operation_id}/inventory.json",
            inventory_sha256=hashlib.sha256(inventory).hexdigest(), bytes={}, requests=())
        (directory / "receipt.json").write_bytes(json.dumps(receipt.model_dump(mode="json")).encode())
        return operation_id


@pytest.fixture
def env(tmp_path):
    engine = create_engine_for_path(tmp_path / "app.sqlite3")
    init_database(engine)
    factory = create_session_factory(engine)
    with factory() as session:
        CompanyIdentityRepository(session).save(CompanyIdentity(
            symbol=SYMBOL, cik=CIK, company_name="Synthetic Issuer",
            metadata=ProviderMetadata(provider="sec_edgar", source="SEC submissions")))
        session.commit()
    root = tmp_path / "corpus"
    root.mkdir()
    yield Corpus(root), factory
    engine.dispose()


SETTINGS = Settings(_env_file=None)


def prepare(corpus, factory, operation_id, **overrides):
    options = dict(symbol=SYMBOL, cik=CIK, cutoff=CUTOFF, session_factory=factory, settings=SETTINGS)
    options.update(overrides)
    return prepare_sec_financial_observations(corpus.root, operation_id, **options)


def counts(factory):
    with factory() as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in (
            AnnualFundamentalObservationRow, QuarterlyFundamentalObservationRow,
            QuarterlyKeyMetricObservationRow))


def accessions(factory):
    with factory() as session:
        return {row.accession_number for model in (
            AnnualFundamentalObservationRow, QuarterlyFundamentalObservationRow,
            QuarterlyKeyMetricObservationRow) for row in session.scalars(select(model))}


def preflight(entries=(ANNUAL, QUARTER)):
    metadata = OfficialMetadataV1(
        status="available", reason=None, provider="sec_edgar", source="SEC submissions", cik=CIK,
        as_of=None, older_pages=False, oldest_listed_filing_date="2026-02-01",
        entries=tuple(dict(form=FORMS[a], accession=a, filing_date=ACCEPTED[a][:10],
                           acceptance_time=ACCEPTED[a].replace(".000Z", ".000000Z"),
                           report_date=None, primary_document="p.htm") for a in entries))
    local = LocalReadinessV1(filings=(), index_status="compatible", financial_observations_present=False)
    request = PreflightRequestV1(cik=CIK, cutoff=CUTOFF, source_policy_id="sec-edgar.public-data")
    return request, metadata, local, resolve_sec_freshness(request, metadata, local)


def readiness(factory, result=None):
    with factory() as session:
        return financial_readiness(session, symbol=SYMBOL, preflight=result or preflight()[3])


def test_cold_start_without_an_operation_is_not_ready(env):
    corpus, factory = env
    assert readiness(factory).ready is False
    with pytest.raises(SecFinancialReadinessError) as error:
        prepare(corpus, factory, "20260716T000000Z-deadbeef")
    assert error.value.code == "operation_unavailable"
    assert counts(factory) == (0, 0, 0)


def test_prepares_once_then_reuses_unchanged_facts_despite_frame_drift(env):
    corpus, factory = env
    first = prepare(corpus, factory, corpus.operation())
    assert first.status == "prepared"
    assert first.inserted == {"annual": 8, "quarterly": 2, "key_metric": 1}
    assert first.bytes["observation_json"] > 0 and first.bytes["raw_companyfacts"] > 0
    assert first.bytes["database_growth"] == first.bytes["database_after"] - first.bytes["database_before"]
    assert readiness(factory).ready is True
    before = counts(factory)
    drifted = companyfacts()
    for item in drifted["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        item.pop("frame", None)
    drifted["facts"]["us-gaap"]["Revenues"]["label"] = "Total revenues"
    second = prepare(corpus, factory, corpus.operation(drifted))
    assert second.status == "reused"
    assert second.inserted == {"annual": 0, "quarterly": 0, "key_metric": 0}
    assert second.existing == 11
    assert second.bytes["observation_json"] == 0
    assert counts(factory) == before


def test_new_eligible_quarter_inserts_only_its_rows(env):
    corpus, factory = env
    prepare(corpus, factory, corpus.operation())
    before = counts(factory)
    extra = [fact(260, NEXT_QUARTER, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30", "2026-07-01")]
    result = prepare(corpus, factory, corpus.operation(companyfacts(extra_quarter=extra)))
    assert result.inserted == {"annual": 0, "quarterly": 1, "key_metric": 0}
    assert counts(factory) == (before[0], before[1] + 1, before[2])


def test_cutoff_and_unplaceable_facts_are_not_persisted(env):
    corpus, factory = env
    result = prepare(corpus, factory, corpus.operation())
    assert result.excluded_after_cutoff == 4  # same-day after cutoff and later filing, two metrics each
    assert result.excluded_unverified == 2
    assert not accessions(factory) & {SAME_DAY, LATE, UNTIMED}


def test_same_filing_comparatives_and_amendments_are_preserved(env):
    corpus, factory = env
    prepare(corpus, factory, corpus.operation())
    with factory() as session:
        rows = AnnualFundamentalRepository(session).list_for_symbol(SYMBOL)
        periods = {(row.accession_number, row.metric, row.period_end.isoformat()) for row in rows}
        assert (ANNUAL, "revenues", "2024-12-31") in periods
        assert (OLD_ANNUAL, "revenues", "2024-12-31") in periods
        assert (AMENDED, "revenues", "2025-12-31") in periods
        records = retain_scoped_observations(
            [*rows, *QuarterlyFundamentalRepository(session).list_for_symbol(SYMBOL)],
            issuer=SYMBOL, cik=CIK, cutoff=CUTOFF)
    assert {record["accession_number"] for record in records} == {ANNUAL, OLD_ANNUAL, AMENDED, QUARTER}


def test_conflicting_value_for_a_stored_filing_fact_rolls_back(env):
    corpus, factory = env
    prepare(corpus, factory, corpus.operation())
    before = counts(factory)
    changed = companyfacts(extra_quarter=[
        fact(260, NEXT_QUARTER, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30", "2026-07-01")])
    for item in changed["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]:
        if item["accn"] == ANNUAL and item["end"] == "2025-12-31":
            item["val"] = 999
    with pytest.raises(SecFinancialReadinessError) as error:
        prepare(corpus, factory, corpus.operation(changed))
    assert error.value.code == "observation_conflict"
    assert counts(factory) == before
    assert NEXT_QUARTER not in accessions(factory)


def test_conflicting_values_within_one_payload_fail_closed(env):
    corpus, factory = env
    payload = companyfacts()
    rows = payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    rows.append({**rows[0], "val": 1})
    with pytest.raises(SecFinancialReadinessError) as error:
        prepare(corpus, factory, corpus.operation(payload))
    assert error.value.code == "observation_conflict"
    assert counts(factory) == (0, 0, 0)


@pytest.mark.parametrize("case, code", [
    ("tampered", "retained_artifact_invalid"),
    ("wrong_issuer", "wrong_issuer"),
    ("failed", "operation_ineligible"),
    ("other_cik", "operation_ineligible"),
    ("earlier_cutoff", "operation_ineligible"),
    ("identity", "identity_unavailable"),
    ("traversal", "operation_unavailable"),
])
def test_unverified_inputs_fail_closed(env, case, code):
    corpus, factory = env
    options = {}
    if case == "tampered":
        operation_id = corpus.operation()
        inventory = json.loads((corpus.root / f"operations/acquisitions/{operation_id}/inventory.json").read_bytes())
        blob = corpus.root / inventory["artifacts"][0]["relative_path"]
        blob.write_bytes(blob.read_bytes().replace(b"1000", b"1001"))
    elif case == "wrong_issuer":
        operation_id = corpus.operation(companyfacts(cik=43))
    elif case == "failed":
        operation_id = corpus.operation(status="failed")
    elif case == "other_cik":
        operation_id = corpus.operation(cik="0000000043")
    elif case == "earlier_cutoff":
        operation_id = corpus.operation(cutoff="2026-07-01T00:00:00.000000Z")
    elif case == "identity":
        operation_id = corpus.operation()
        options["symbol"] = "OTHER"
    else:
        operation_id = "../../etc"
    with pytest.raises(SecFinancialReadinessError) as error:
        prepare(corpus, factory, operation_id, **options)
    assert error.value.code == code
    assert counts(factory) == (0, 0, 0)


def test_identity_naming_another_cik_fails_closed(env):
    corpus, factory = env
    with factory() as session:
        CompanyIdentityRepository(session).save(CompanyIdentity(
            symbol=SYMBOL, cik="0000000043", company_name="Other Issuer",
            metadata=ProviderMetadata(provider="sec_edgar", source="SEC submissions")))
        session.commit()
    with pytest.raises(SecFinancialReadinessError) as error:
        prepare(corpus, factory, corpus.operation())
    assert error.value.code == "identity_unavailable"


def test_fault_during_persistence_leaves_no_rows(env, monkeypatch):
    corpus, factory = env

    def fail(self, metric, *, source_policy):
        raise OSError("disk fault")

    monkeypatch.setattr(QuarterlyFundamentalRepository, "save", fail)
    with pytest.raises(OSError):
        prepare(corpus, factory, corpus.operation())
    assert counts(factory) == (0, 0, 0)


def test_concurrent_equivalent_preparations_insert_once(env):
    corpus, factory = env
    operations = [corpus.operation(), corpus.operation()]
    results, errors = [], []
    barrier = threading.Barrier(2)

    def run(operation_id):
        barrier.wait()
        try:
            results.append(prepare(corpus, factory, operation_id))
        except Exception as error:  # pragma: no cover - surfaced below
            errors.append(error)

    threads = [threading.Thread(target=run, args=(item,)) for item in operations]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert sorted(result.status for result in results) == ["prepared", "reused"]
    assert counts(factory) == (8, 2, 1)


def test_retained_bytes_without_required_observations_are_not_ready(env):
    corpus, factory = env
    prepare(corpus, factory, corpus.operation(companyfacts(quarter=False)))
    result = readiness(factory)
    assert result.ready is False
    assert result.missing == (f"quarterly:{QUARTER}:revenues", f"quarterly:{QUARTER}:net_income")


def test_preflight_drops_the_financial_requirement_once_ready(env):
    corpus, factory = env
    request, metadata, local, before = preflight()
    assert any(item.kind == "prepare_financial_observations" for item in before.requirements)
    prepare(corpus, factory, corpus.operation())
    with factory() as session:
        updated = with_financial_readiness(local, session, symbol=SYMBOL, preflight=before)
    after = resolve_sec_freshness(request, metadata, updated)
    assert not any(item.kind == "prepare_financial_observations" for item in after.requirements)


def test_readiness_rejects_an_altered_preflight(env):
    _corpus, factory = env
    altered = preflight()[3].model_copy(update={"blocking": False})
    with pytest.raises(SecFinancialReadinessError) as error:
        readiness(factory, altered)
    assert error.value.code == "preflight_digest_mismatch"


def test_prepare_financials_command_runs_offline(env, tmp_path, monkeypatch, capsys):
    corpus, _factory = env
    operation_id = corpus.operation()
    settings = Settings(_env_file=None, sec_corpus_root=corpus.root, database_path=tmp_path / "app.sqlite3")
    monkeypatch.setattr(sec_corpus_command, "load_settings", lambda: settings)
    code = sec_corpus_command.main([
        "prepare-financials", "--operation-id", operation_id, "--symbol", SYMBOL, "--cik", CIK,
        "--cutoff", CUTOFF])
    output = json.loads(capsys.readouterr().out)
    assert code == 0
    assert output["status"] == "prepared"
    assert output["inserted"] == {"annual": 8, "quarterly": 2, "key_metric": 1}
    code = sec_corpus_command.main([
        "prepare-financials", "--operation-id", "bad", "--symbol", SYMBOL, "--cik", CIK, "--cutoff", CUTOFF])
    assert code == 2
    assert "operation_unavailable" in capsys.readouterr().err
    assert output["bytes"]["raw_companyfacts"] > 0


@pytest.mark.parametrize("facts, subs, code", [
    ({"cik": 42, "facts": []}, None, "invalid_companyfacts"),
    ({"cik": 42, "facts": {"us-gaap": {"Revenues": {"units": {"USD": [{"val": "x"}]}}}}}, None,
     "invalid_companyfacts"),
    (None, {"cik": "42", "filings": {"recent": {"accessionNumber": [ANNUAL]}}}, "invalid_submissions"),
])
def test_malformed_payloads_fail_with_a_code(env, facts, subs, code):
    corpus, factory = env
    with pytest.raises(SecFinancialReadinessError) as error:
        prepare(corpus, factory, corpus.operation(facts, subs))
    assert error.value.code == code
    assert counts(factory) == (0, 0, 0)


def test_untimed_filings_need_the_two_day_margin(env):
    corpus, factory = env
    kept, unverified = "0000000042-26-000010", "0000000042-26-000011"
    payload = companyfacts(quarter=False)
    payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"] += [
        fact(300, kept, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30", "2026-07-13"),
        fact(300, unverified, "10-Q", 2026, "Q2", "2026-04-01", "2026-06-30", "2026-07-14"),
    ]
    subs = submissions()
    recent = subs["filings"]["recent"]
    # A naive or blank acceptance time is not trusted; the filing date margin applies.
    recent["accessionNumber"] += [kept, unverified]
    recent["acceptanceDateTime"] += ["2026-07-13T10:00:00", ""]
    recent["form"] += ["10-Q", "10-Q"]
    result = prepare(corpus, factory, corpus.operation(payload, subs))
    assert result.excluded_unverified == 1
    assert kept in accessions(factory) and unverified not in accessions(factory)


def test_lock_timeout_fails_closed(env):
    corpus, factory = env
    from stock_mates import sec_financial_readiness as module
    with module._issuer_lock(corpus.root, CIK, 1):
        with pytest.raises(SecFinancialReadinessError) as error:
            prepare(corpus, factory, corpus.operation(), lock_timeout_seconds=0.05)
    assert error.value.code == "lock_timeout"
    assert counts(factory) == (0, 0, 0)


def test_rows_under_another_policy_version_are_not_reused_or_ready(env, monkeypatch):
    corpus, factory = env
    from stock_mates import sec_financial_readiness as module
    prepare(corpus, factory, corpus.operation())
    current = module.resolve_sec_fundamental_policy()
    revised = current.model_copy(update={"policy_review_version": current.policy_review_version + "-next"})
    monkeypatch.setattr(module, "resolve_sec_fundamental_policy", lambda: revised)
    assert readiness(factory).ready is False
    result = prepare(corpus, factory, corpus.operation())
    assert result.inserted == {"annual": 8, "quarterly": 2, "key_metric": 1}
    assert readiness(factory).ready is True


def _window_facts(*, revenue=True, net=True, net_quarter=True):
    data = companyfacts()
    gaap = data["facts"]["us-gaap"]
    if not revenue:
        del gaap["Revenues"]
    if not net:
        del gaap["NetIncomeLoss"]
    elif not net_quarter:
        gaap["NetIncomeLoss"]["units"]["USD"] = annual_facts(200)
    return data


@pytest.mark.parametrize("facts,entries,missing", [
    # #1129: an issuer that never reports one concept in the window is ready on the other.
    (dict(net=False), (ANNUAL, QUARTER), ()),
    (dict(revenue=False), (ANNUAL, QUARTER), ()),
    # Pins: a metric the window reports must be on every required filing.
    (dict(net_quarter=False), (ANNUAL, QUARTER), (f"quarterly:{QUARTER}:net_income",)),
    ({}, (ANNUAL, QUARTER, NEXT_QUARTER),
     (f"quarterly:{NEXT_QUARTER}:revenues", f"quarterly:{NEXT_QUARTER}:net_income")),
], ids=["revenue_only", "net_income_only", "metric_dropped_later", "latest_filing_without_figures"])
def test_readiness_requires_the_metrics_the_window_reports(env, facts, entries, missing):
    corpus, factory = env
    prepare(corpus, factory, corpus.operation(_window_facts(**facts)))
    result = readiness(factory, preflight(entries)[3])
    assert result.missing == missing and result.ready is (not missing)
