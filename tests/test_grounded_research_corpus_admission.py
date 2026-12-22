from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path

import pytest

from stock_mates.grounded_research.corpus_admission import (
    CorpusAdmissionError,
    admit_corpus,
    build_admission_plan,
    canonical_digest,
    freeze_admission_plan,
    verify_admission,
)


def _json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _corpus(root: Path, *, form: str = "10-K", media: str = "text/html", source: str | None = None, filing_date: str = "2026-01-30", accession_filer_cik: str = "0000999001", filename: str = "annual.htm") -> str:
    content = b"<html>opaque filing bytes</html>"
    digest = hashlib.sha256(content).hexdigest()
    relative = f"authoritative/blobs/sha256/{digest[:2]}/{digest}"
    blob = root / relative; blob.parent.mkdir(parents=True, exist_ok=True); blob.write_bytes(content)
    accession = f"{accession_filer_cik}-26-000001"
    url = source or f"https://www.sec.gov/Archives/edgar/data/999001/{accession.replace('-', '')}/{filename}"
    role = f"issuers/CIK0000999001/filings/{accession}/primary/{filename}"
    _json(root / "operations/inventory-v1.json", {"schema_version": "sec-corpus-inventory.v1", "artifacts": [{"source_url": url, "relative_path": relative, "sha256": digest, "byte_count": len(content), "media_type": media, "acquired_at": "2026-08-02T00:00:00Z", "artifact_role": role}]})
    receipt = "operations/receipts/run-1.json"
    _json(root / receipt, {
        "schema_version": "sec-corpus-acquisition-receipt.v1", "run_id": "run-1", "source_policy_id": "sec-edgar.public-data",
        "symbols": ["AAPL"], "max_filings_per_company": 1, "date_from": None, "date_to": None,
        "include_all_forms": False, "downloaded": 1, "reused": 0, "failed": 0,
        "requests": [
            {"source_url": url, "attempt": 1, "status_code": 200},
            {"symbol": "AAPL", "cik": "0000999001", "company_name": "Apple Inc.", "selected_filings": 1,
             "filings": [{"accession": accession, "form": form, "filing_date": filing_date, "primary_document": filename}], "status": "complete"},
        ],
    })
    return receipt


def _xsl_corpus(root: Path, *, form: str = "4") -> str:
    receipt = _corpus(root, form=form, media="text/xml", filename="ownership.xml")
    receipt_path = root / receipt
    payload = json.loads(receipt_path.read_bytes())
    payload["requests"][-1]["filings"][0]["primary_document"] = "xslF345X06/ownership.xml"
    _json(receipt_path, payload)
    index = json.dumps({"directory": {"item": [{"name": "ownership.xml", "type": "file"}]}}).encode()
    digest = hashlib.sha256(index).hexdigest()
    relative = f"authoritative/blobs/sha256/{digest[:2]}/{digest}"
    blob = root / relative; blob.parent.mkdir(parents=True, exist_ok=True); blob.write_bytes(index)
    inventory_path = root / "operations/inventory-v1.json"
    inventory = json.loads(inventory_path.read_bytes())
    inventory["artifacts"].append({
        "source_url": "https://www.sec.gov/Archives/edgar/data/999001/000099900126000001/index.json",
        "relative_path": relative, "sha256": digest, "byte_count": len(index),
        "media_type": "application/json", "acquired_at": "2026-08-02T00:00:00Z",
        "artifact_role": "issuers/CIK0000999001/filings/0000999001-26-000001/index",
    })
    _json(inventory_path, inventory)
    return receipt


@pytest.mark.parametrize(("form", "reason"), (
    ("3", "form_not_admitted"), ("4", "form_not_admitted"),
    ("4/A", "form_not_admitted"), ("144", "form_not_admitted"),
    ("10-K", "media_type_not_admitted"),
))
def test_xsl_primary_resolves_without_admitting_excluded_forms(tmp_path: Path, form: str, reason: str) -> None:
    receipt = _xsl_corpus(tmp_path, form=form)
    before = (tmp_path / receipt).read_bytes()
    plan = build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert len(plan.candidates) == 1
    candidate = plan.candidates[0]
    assert candidate.primary_filename == "ownership.xml"
    assert candidate.source_url == "https://www.sec.gov/Archives/edgar/data/999001/000099900126000001/ownership.xml"
    assert candidate.rejection_reason == reason
    assert plan.receipts[0].sha256 == hashlib.sha256(before).hexdigest()
    digest = canonical_digest(plan)
    path = freeze_admission_plan(tmp_path, plan, expected_plan_digest=digest)
    admit_corpus(tmp_path, plan_relative_path=path.relative_to(tmp_path).as_posix(), expected_plan_digest=digest)
    verified = verify_admission(tmp_path, plan_relative_path=path.relative_to(tmp_path).as_posix(), expected_plan_digest=digest)
    assert (verified.admitted, verified.rejected) == (0, 1)
    assert (tmp_path / receipt).read_bytes() == before


@pytest.mark.parametrize(("fault", "code"), (
    ("missing_index", "candidate_artifact_ambiguous"),
    ("missing_primary", "candidate_artifact_ambiguous"),
    ("missing_root_xml", "invalid_acquisition_receipt"),
    ("ambiguous_root_xml", "invalid_acquisition_receipt"),
    ("tampered_index", "artifact_integrity_failed"),
    ("malformed_index", "invalid_acquisition_receipt"),
    ("wrong_index_source", "invalid_inventory"),
    ("wrong_index_media", "invalid_inventory"),
    ("unsafe_declaration", "invalid_acquisition_receipt"),
))
def test_xsl_primary_resolution_fails_closed(tmp_path: Path, fault: str, code: str) -> None:
    receipt = _xsl_corpus(tmp_path)
    inventory_path = tmp_path / "operations/inventory-v1.json"
    inventory = json.loads(inventory_path.read_bytes())
    index = inventory["artifacts"][-1]
    if fault in {"missing_index", "missing_primary"}:
        inventory["artifacts"].pop(-1 if fault == "missing_index" else 0)
    elif fault in {"missing_root_xml", "ambiguous_root_xml", "malformed_index"}:
        names = [] if fault == "missing_root_xml" else ["ownership.xml", "ownership.xml"]
        raw = b"not JSON" if fault == "malformed_index" else json.dumps({"directory": {"item": [{"name": name} for name in names]}}).encode()
        digest = hashlib.sha256(raw).hexdigest()
        relative = f"authoritative/blobs/sha256/{digest[:2]}/{digest}"
        blob = tmp_path / relative; blob.parent.mkdir(parents=True, exist_ok=True); blob.write_bytes(raw)
        index.update(relative_path=relative, sha256=digest, byte_count=len(raw))
    elif fault == "tampered_index":
        (tmp_path / index["relative_path"]).write_bytes(b"tampered")
    elif fault == "wrong_index_source":
        index["source_url"] = "https://example.com/index.json"
    elif fault == "wrong_index_media":
        index["media_type"] = "text/html"
    else:
        path = tmp_path / receipt
        payload = json.loads(path.read_bytes())
        payload["requests"][-1]["filings"][0]["primary_document"] = "xslF345X06/../ownership.xml"
        _json(path, payload)
    _json(inventory_path, inventory)
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == code


def _plan(root: Path, **kwargs: object):
    receipt = _corpus(root, **kwargs)
    return build_admission_plan(corpus_root=root, receipt_paths=(receipt,), issuer_ciks=("0000999001",), date_from=date(2025, 1, 1), date_to=date(2026, 12, 31))


def test_plan_freezes_inventory_receipts_policy_and_candidates(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    assert plan.schema_version == "corpus-admission-plan.v1"
    assert plan.adapter_version == "sec-corpus-admission-adapter.v1"
    assert plan.source_policy.policy_id == "sec-edgar.public-data"
    assert plan.source_policy.storage.value == "allowed"
    assert plan.receipts[0].relative_path == "operations/receipts/run-1.json"
    assert plan.candidates[0].form == "10-K"
    assert plan.candidates[0].receipt_digests == (plan.receipts[0].sha256,)
    assert canonical_digest(plan) == canonical_digest(plan.model_validate(plan.model_dump()))


def test_inventory_allows_deduplicated_blob_paths_for_distinct_artifacts(tmp_path: Path) -> None:
    receipt = _corpus(tmp_path)
    inventory_path = tmp_path / "operations/inventory-v1.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    original = inventory["artifacts"][0]
    duplicate = dict(original)
    duplicate["source_url"] = "https://www.sec.gov/Archives/edgar/data/999001/000099900126000002/quarter.htm"
    duplicate["artifact_role"] = "issuers/CIK0000999001/filings/0000999001-26-000002/primary/quarter.htm"
    inventory["artifacts"].append(duplicate)
    _json(inventory_path, inventory)
    plan = build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert plan.candidates[0].blob_relative_path == original["relative_path"]


def test_inventory_duplicate_artifact_role_is_fatal(tmp_path: Path) -> None:
    receipt = _corpus(tmp_path)
    inventory_path = tmp_path / "operations/inventory-v1.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    inventory["artifacts"].append(dict(inventory["artifacts"][0]))
    _json(inventory_path, inventory)
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == "invalid_inventory"


@pytest.mark.parametrize("form", ("10-K", "10-Q", "8-K", "8-K/A"))
def test_each_exact_supported_form_is_admitted(tmp_path: Path, form: str) -> None:
    plan = _plan(tmp_path, form=form)
    assert plan.candidates[0].rejection_reason is None


def test_admits_filing_when_sec_accession_filer_differs_from_issuer_cik(
    tmp_path: Path,
) -> None:
    plan = _plan(tmp_path, accession_filer_cik="0001628280")

    assert plan.candidates[0].accession == "0001628280-26-000001"
    assert plan.candidates[0].cik == "0000999001"
    assert plan.candidates[0].rejection_reason is None


@pytest.mark.parametrize(("fixture", "scope", "reason"), (
    ({"form": "10-K/A"}, {}, "form_not_admitted"),
    ({"media": "application/xhtml+xml"}, {}, "media_type_not_admitted"),
    ({"source": "https://example.com/annual.htm"}, {}, "source_not_admitted"),
    ({}, {"issuer_ciks": ("0000999002",)}, "issuer_not_admitted"),
    ({"filing_date": "2024-12-31"}, {}, "filing_date_not_admitted"),
))
def test_policy_rejections_are_not_fatal(tmp_path: Path, fixture: dict[str, object], scope: dict[str, object], reason: str) -> None:
    receipt = _corpus(tmp_path, **fixture)
    plan = build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=scope.get("issuer_ciks", ("0000999001",)), date_from=date(2025, 1, 1), date_to=date(2026, 12, 31))
    assert plan.candidates[0].rejection_reason == reason


def test_expected_digest_binds_create_only_freeze_admit_and_verify(tmp_path: Path) -> None:
    plan = _plan(tmp_path); digest = canonical_digest(plan)
    with pytest.raises(CorpusAdmissionError) as error:
        freeze_admission_plan(tmp_path, plan, expected_plan_digest="0" * 64)
    assert error.value.code == "plan_digest_mismatch" and not (tmp_path / "derived").exists()
    path = freeze_admission_plan(tmp_path, plan, expected_plan_digest=digest)
    with pytest.raises(CorpusAdmissionError) as error:
        freeze_admission_plan(tmp_path, plan, expected_plan_digest=digest)
    assert error.value.code == "output_exists"
    relative = path.relative_to(tmp_path).as_posix()
    result = admit_corpus(tmp_path, plan_relative_path=relative, expected_plan_digest=digest)
    assert (result.admitted, result.rejected) == (1, 0)
    with pytest.raises(CorpusAdmissionError) as error:
        admit_corpus(tmp_path, plan_relative_path=relative, expected_plan_digest=digest)
    assert error.value.code == "output_exists"
    verified = verify_admission(tmp_path, plan_relative_path=relative, expected_plan_digest=digest)
    assert (verified.admitted, verified.rejected) == (1, 0)


def test_tampering_unknown_shape_and_unlisted_receipt_are_handled(tmp_path: Path) -> None:
    receipt = _corpus(tmp_path)
    extra = tmp_path / "operations/receipts/unlisted.json"; extra.write_bytes((tmp_path / receipt).read_bytes())
    plan = build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert [item.relative_path for item in plan.receipts] == [receipt]
    (tmp_path / plan.candidates[0].blob_relative_path).write_bytes(b"tampered")
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == "artifact_integrity_failed"

    second = tmp_path / "second"; second_receipt = _corpus(second)
    payload = json.loads((second / second_receipt).read_text(encoding="utf-8")); payload["requests"].insert(0, {"unexpected": True}); _json(second / second_receipt, payload)
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=second, receipt_paths=(second_receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == "invalid_acquisition_receipt"


def test_symlinked_blob_is_fatal_when_supported(tmp_path: Path) -> None:
    receipt = _corpus(tmp_path)
    inventory = json.loads((tmp_path / "operations/inventory-v1.json").read_text(encoding="utf-8"))
    blob = tmp_path / inventory["artifacts"][0]["relative_path"]
    target = blob.with_name("target"); target.write_bytes(blob.read_bytes()); blob.unlink()
    try: blob.symlink_to(target)
    except OSError: pytest.skip("symlinks are unavailable")
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == "unsafe_artifact_path"


def test_conflicting_receipts_and_unsafe_plan_paths_are_fatal(tmp_path: Path) -> None:
    first = _corpus(tmp_path)
    second = "operations/receipts/run-2.json"
    payload = json.loads((tmp_path / first).read_text(encoding="utf-8"))
    payload["run_id"] = "run-2"
    payload["requests"][-1]["filings"][0]["form"] = "10-Q"
    _json(tmp_path / second, payload)
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=tmp_path, receipt_paths=(first, second), issuer_ciks=("0000999001",))
    assert error.value.code == "candidate_identity_conflict"

    with pytest.raises(CorpusAdmissionError) as error:
        admit_corpus(tmp_path, plan_relative_path="../plan.json", expected_plan_digest="0" * 64)
    assert error.value.code == "invalid_admission_plan"


def test_verify_rejects_manifest_tampering(tmp_path: Path) -> None:
    plan = _plan(tmp_path); digest = canonical_digest(plan)
    path = freeze_admission_plan(tmp_path, plan, expected_plan_digest=digest)
    result = admit_corpus(tmp_path, plan_relative_path=path.relative_to(tmp_path).as_posix(), expected_plan_digest=digest)
    payload = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    payload["entries"][0]["disposition"] = "rejected"
    result.manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(CorpusAdmissionError) as error:
        verify_admission(tmp_path, plan_relative_path=path.relative_to(tmp_path).as_posix(), expected_plan_digest=digest)
    assert error.value.code == "admission_manifest_mismatch"


def test_verify_is_registry_free_and_matching_receipts_collapse(monkeypatch, tmp_path: Path) -> None:
    first = _corpus(tmp_path)
    second = "operations/receipts/run-2.json"
    payload = json.loads((tmp_path / first).read_text(encoding="utf-8"))
    payload["run_id"] = "run-2"
    _json(tmp_path / second, payload)
    plan = build_admission_plan(corpus_root=tmp_path, receipt_paths=(first, second), issuer_ciks=("0000999001",))
    assert len(plan.candidates) == 1
    assert plan.candidates[0].receipt_digests == tuple(sorted(item.sha256 for item in plan.receipts))
    digest = canonical_digest(plan)
    path = freeze_admission_plan(tmp_path, plan, expected_plan_digest=digest)
    admit_corpus(tmp_path, plan_relative_path=path.relative_to(tmp_path).as_posix(), expected_plan_digest=digest)
    monkeypatch.setattr("stock_mates.grounded_research.corpus_admission.build_static_registry", lambda: pytest.fail("registry must not be read"))
    assert verify_admission(tmp_path, plan_relative_path=path.relative_to(tmp_path).as_posix(), expected_plan_digest=digest).admitted == 1


def test_receipt_requires_one_terminal_per_symbol_and_unique_candidates(tmp_path: Path) -> None:
    receipt = _corpus(tmp_path)
    path = tmp_path / receipt
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["symbols"].append("MSFT")
    _json(path, payload)
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == "invalid_acquisition_receipt"

    second = tmp_path / "second"; second_receipt = _corpus(second)
    second_path = second / second_receipt
    payload = json.loads(second_path.read_text(encoding="utf-8"))
    payload["requests"][-1]["filings"].append(dict(payload["requests"][-1]["filings"][0]))
    payload["requests"][-1]["selected_filings"] = 2
    _json(second_path, payload)
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=second, receipt_paths=(second_receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == "candidate_identity_conflict"


def test_hard_link_alias_and_interrupted_directory_publish_are_fatal(monkeypatch, tmp_path: Path) -> None:
    receipt = _corpus(tmp_path)
    inventory = json.loads((tmp_path / "operations/inventory-v1.json").read_text(encoding="utf-8"))
    blob = tmp_path / inventory["artifacts"][0]["relative_path"]
    alias = blob.with_name("alias")
    try: os.link(blob, alias)
    except OSError: pytest.skip("hard links are unavailable")
    with pytest.raises(CorpusAdmissionError) as error:
        build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    assert error.value.code == "unsafe_artifact_path"
    alias.unlink()

    plan = build_admission_plan(corpus_root=tmp_path, receipt_paths=(receipt,), issuer_ciks=("0000999001",))
    digest = canonical_digest(plan)
    path = freeze_admission_plan(tmp_path, plan, expected_plan_digest=digest)
    monkeypatch.setattr("stock_mates.grounded_research.corpus_admission.os.rename", lambda *_: (_ for _ in ()).throw(OSError("interrupted")))
    with pytest.raises(CorpusAdmissionError) as error:
        admit_corpus(tmp_path, plan_relative_path=path.relative_to(tmp_path).as_posix(), expected_plan_digest=digest)
    assert error.value.code == "output_write_failed"
    admissions = tmp_path / "derived/grounded-research/gr-01a/admissions"
    assert not (admissions / digest).exists()
    assert not list(admissions.glob(".part-*"))
