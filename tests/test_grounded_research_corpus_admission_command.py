from __future__ import annotations

import json
from types import SimpleNamespace

from stock_mates.grounded_research import corpus_admission_command

from test_grounded_research_corpus_admission import _corpus


def test_plan_command_is_zero_write_and_sanitizes_configuration(monkeypatch, tmp_path, capsys) -> None:
    receipt = _corpus(tmp_path)
    monkeypatch.setattr(
        corpus_admission_command,
        "load_settings",
        lambda: SimpleNamespace(sec_corpus_root=tmp_path, effective_sec_corpus_root=tmp_path, external_artifacts_root=tmp_path.parent),
    )

    result = corpus_admission_command.main([
        "plan", "--receipt", receipt, "--issuer-cik", "0000999001"
    ])

    output = json.loads(capsys.readouterr().out)
    assert result == 0
    assert output["network_required"] is False
    assert output["plan"]["receipts"][0]["relative_path"] == receipt
    assert not (tmp_path / "derived").exists()


def test_freeze_plan_requires_expected_digest(monkeypatch, tmp_path, capsys) -> None:
    receipt = _corpus(tmp_path)
    monkeypatch.setattr(
        corpus_admission_command,
        "load_settings",
        lambda: SimpleNamespace(sec_corpus_root=tmp_path, effective_sec_corpus_root=tmp_path, external_artifacts_root=tmp_path.parent),
    )

    result = corpus_admission_command.main([
        "freeze-plan", "--receipt", receipt, "--issuer-cik", "0000999001",
        "--expected-plan-digest", "0" * 64,
    ])

    captured = capsys.readouterr()
    assert result == 2
    assert captured.out == ""
    assert captured.err == "Corpus admission command failed: plan_digest_mismatch.\n"
    assert str(tmp_path) not in captured.err
    assert not (tmp_path / "derived").exists()


def test_operation_receipts_build_v2_plans_and_exclude_v1_receipts(monkeypatch, tmp_path, capsys) -> None:
    import test_sec_exact_acquisition as fake

    result = fake.acquire(tmp_path, fake.FakeSec())
    operation = result.receipt_path.relative_to(tmp_path).as_posix()
    monkeypatch.setattr(
        corpus_admission_command,
        "load_settings",
        lambda: SimpleNamespace(sec_corpus_root=tmp_path, effective_sec_corpus_root=tmp_path, external_artifacts_root=tmp_path.parent),
    )

    assert corpus_admission_command.main([
        "plan", "--operation-receipt", operation, "--issuer-cik", fake.CIK]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["plan"]["schema_version"] == "corpus-admission-plan.v2"
    assert len(output["plan"]["candidates"]) == 2

    assert corpus_admission_command.main([
        "plan", "--operation-receipt", operation, "--receipt", operation,
        "--issuer-cik", fake.CIK]) == 2
    assert "invalid_receipt_selection" in capsys.readouterr().err
