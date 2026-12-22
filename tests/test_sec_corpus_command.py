from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from stock_mates import sec_corpus_command
from stock_mates.sec_corpus_command import main


def test_plan_is_zero_network_and_reports_bound(capsys) -> None:
    result = main(["plan", "--symbols", "TLSA,SPCX", "--max-filings", "3"])

    output = json.loads(capsys.readouterr().out)
    assert result == 0
    assert output == {
        "max_filings_per_company": 3,
        "maximum_primary_filings": 6,
        "network_required": False,
        "symbols": ["TLSA", "SPCX"],
    }


def test_download_without_live_gate_fails_before_configuration(capsys) -> None:
    result = main(["download", "--symbols", "AAPL", "--max-filings", "1"])

    assert result == 2
    assert "--live" in capsys.readouterr().err


def test_historical_all_matching_plan_reports_window(capsys) -> None:
    result = main(
        [
            "plan",
            "--symbols",
            "EXMP,SPCX,EXQT",
            "--date-from",
            "2024-08-02",
            "--date-to",
            "2026-08-02",
            "--all-forms",
            "--all-matching",
        ]
    )

    output = json.loads(capsys.readouterr().out)
    assert result == 0
    assert output["symbols"] == ["EXMP", "SPCX", "EXQT"]
    assert output["date_from"] == "2024-08-02"
    assert output["date_to"] == "2026-08-02"
    assert output["include_all_forms"] is True
    assert output["maximum_primary_filings"] is None


def _exact_args(*extra: str) -> list[str]:
    return [
        "acquire-exact", "--cik", "0000000042", "--cutoff", "2026-07-15T12:00:00.000000Z",
        "--max-requests", "40", "--max-metadata-pages", "3", "--max-documents", "5",
        "--max-artifact-mib", "1", "--max-total-mib", "2", "--max-retries", "1",
        "--max-elapsed-seconds", "120", *extra,
    ]


def test_acquire_exact_requires_live_gate_and_every_limit(capsys) -> None:
    assert main(_exact_args()) == 2
    assert "--live" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["acquire-exact", "--cik", "0000000042", "--cutoff", "2026-07-15T12:00:00.000000Z", "--live"])


def test_acquire_exact_runs_preflight_then_exact_acquisition(monkeypatch, tmp_path, capsys) -> None:
    import test_sec_exact_acquisition as fake

    monkeypatch.setattr(sec_corpus_command, "load_settings", lambda: SimpleNamespace(
        sec_corpus_root=tmp_path, external_artifacts_root=tmp_path.parent,
        ensure_sec_corpus_root=lambda **_kwargs: tmp_path, sec_user_agent="Synthetic test test@example.com"))

    class Provider:
        def fetch_recent_filing_metadata(self, cik):
            # #1140: 300 filings older than the latest 10-K are narrowed away, not refused as over capacity.
            old = [(f"0000000042-24-{n:06d}", "8-K", "2024-03-01", "2024-03-01T10:00:00.000000Z", "e.htm")
                   for n in range(300)]
            entries = [dict(form=form, accession=accession, filing_date=filed, acceptance_time=accepted,
                            report_date=None, primary_document=primary)
                       for accession, form, filed, accepted, primary in (*old, *fake.FILINGS)]
            return dict(status="available", reason=None, provider="sec_edgar", source="synthetic",
                        cik=cik, as_of=None, older_pages=False,
                        oldest_listed_filing_date="2026-02-01", entries=entries)

        def close(self):
            pass

    calls = []

    def downloader(root, _settings):
        sec = fake.FakeSec()
        calls.append(sec)
        return fake.downloader(root, sec)

    monkeypatch.setattr(sec_corpus_command, "_provider", lambda _settings: Provider())
    monkeypatch.setattr(sec_corpus_command, "_downloader", downloader)

    assert main(_exact_args("--live")) == 0
    first = json.loads(capsys.readouterr().out)
    assert main(_exact_args("--live")) == 0
    second = json.loads(capsys.readouterr().out)

    assert (first["downloaded"], first["gaps"], first["status"]) == (2, 1, "complete")
    assert (second["downloaded"], second["reused"], calls[1].count()) == (0, 0, 0)
