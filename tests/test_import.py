from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import textwrap

from stock_mates import __version__


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"

REPORT_EVIDENCE_EXPORTS = (
    "EvidenceBackedReportClaim",
    "EvidenceBackedReportManifest",
    "ReportClaimKind",
    "ReportEvidenceCode",
    "ReportEvidenceError",
    "ReportEvidenceErrorDetail",
    "ReportEvidenceValidation",
    "build_evidence_backed_report_manifest",
    "validate_evidence_backed_report",
)

EXPECTED_ANALYSIS_ALL = (
    "EvidenceBackedReportClaim",
    "EvidenceBackedReportManifest",
    "ReportClaimKind",
    "ReportEvidenceCode",
    "ReportEvidenceError",
    "ReportEvidenceErrorDetail",
    "ReportEvidenceValidation",
    "build_evidence_backed_report_manifest",
    "validate_evidence_backed_report",
)


def _run_fresh_process(script: str) -> None:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(SRC_ROOT)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["STOCK_MATES_EXPECTED_SRC"] = str(SRC_ROOT)
    guarded_script = textwrap.dedent(
        """
        import os
        from pathlib import Path
        import stock_mates

        expected_src = Path(os.environ["STOCK_MATES_EXPECTED_SRC"]).resolve()
        imported_package = Path(stock_mates.__file__).resolve()
        assert imported_package.is_relative_to(expected_src), (
            imported_package,
            expected_src,
        )
        """
    ) + textwrap.dedent(script)
    completed = subprocess.run(
        [sys.executable, "-B", "-s", "-c", guarded_script],
        cwd=PROJECT_ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )
    assert completed.stderr == ""


def test_package_imports() -> None:
    assert __version__ == "3.0.0"


def test_retrieval_imports_first_in_fresh_process() -> None:
    _run_fresh_process(
        """
        import stock_mates.retrieval
        """
    )


def test_sec_provider_imports_before_retrieval_in_fresh_process() -> None:
    _run_fresh_process(
        """
        import stock_mates.data.providers.sec_edgar_provider
        import stock_mates.retrieval
        """
    )


def test_all_report_evidence_exports_import_before_retrieval() -> None:
    _run_fresh_process(
        f"""
        import stock_mates.analysis as analysis

        exports = {REPORT_EVIDENCE_EXPORTS!r}
        resolved = tuple(getattr(analysis, name) for name in exports)
        assert all(resolved)
        import stock_mates.retrieval
        """
    )


def test_retrieval_imports_before_all_report_evidence_exports() -> None:
    _run_fresh_process(
        f"""
        import stock_mates.retrieval
        import stock_mates.analysis as analysis

        exports = {REPORT_EVIDENCE_EXPORTS!r}
        assert all(getattr(analysis, name) for name in exports)
        """
    )


def test_analysis_wildcard_import_preserves_all_exports() -> None:
    _run_fresh_process(
        f"""
        namespace = {{}}
        exec("from stock_mates.analysis import *", namespace)
        assert tuple(name for name in namespace if not name.startswith("__")) == (
            {EXPECTED_ANALYSIS_ALL!r}
        )
        """
    )


def test_analysis_dir_includes_every_public_export_without_eager_evidence_import() -> None:
    _run_fresh_process(
        f"""
        import sys
        import stock_mates.analysis as analysis

        assert "stock_mates.analysis.report_evidence" not in sys.modules
        assert set({EXPECTED_ANALYSIS_ALL!r}).issubset(dir(analysis))
        assert "stock_mates.analysis.report_evidence" not in sys.modules
        """
    )


def test_unknown_analysis_attribute_is_standard_and_does_not_load_evidence() -> None:
    _run_fresh_process(
        """
        import sys
        import stock_mates.analysis as analysis

        assert "stock_mates.analysis.report_evidence" not in sys.modules
        try:
            analysis.not_a_public_export
        except AttributeError as error:
            assert str(error) == (
                "module 'stock_mates.analysis' has no attribute "
                "'not_a_public_export'"
            )
        else:
            raise AssertionError("unknown attribute did not raise AttributeError")
        assert "stock_mates.analysis.report_evidence" not in sys.modules
        """
    )


def test_analysis_import_does_not_eagerly_load_report_evidence() -> None:
    _run_fresh_process(
        """
        import sys
        import stock_mates.analysis

        assert "stock_mates.analysis.report_evidence" not in sys.modules
        """
    )


def test_first_evidence_access_loads_module_and_repeated_access_is_identical() -> None:
    _run_fresh_process(
        """
        import sys
        import stock_mates.analysis as analysis

        assert "stock_mates.analysis.report_evidence" not in sys.modules
        first = analysis.EvidenceBackedReportManifest
        assert "stock_mates.analysis.report_evidence" in sys.modules
        second = analysis.EvidenceBackedReportManifest
        assert first is second
        """
    )


def test_package_evidence_exports_are_definition_objects() -> None:
    _run_fresh_process(
        f"""
        import importlib
        import stock_mates.analysis as analysis

        report_evidence = importlib.import_module(
            "stock_mates.analysis.report_evidence"
        )
        for name in {REPORT_EVIDENCE_EXPORTS!r}:
            assert getattr(analysis, name) is getattr(report_evidence, name)
        """
    )


def test_analysis_all_value_and_order_are_unchanged() -> None:
    _run_fresh_process(
        f"""
        import stock_mates.analysis as analysis

        assert tuple(analysis.__all__) == {EXPECTED_ANALYSIS_ALL!r}
        """
    )
