"""Deterministic analysis helpers for Stock Mates."""

from importlib import import_module
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from stock_mates.analysis.report_evidence import (
        EvidenceBackedReportClaim,
        EvidenceBackedReportManifest,
        ReportClaimKind,
        ReportEvidenceCode,
        ReportEvidenceError,
        ReportEvidenceErrorDetail,
        ReportEvidenceValidation,
        build_evidence_backed_report_manifest,
        validate_evidence_backed_report,
    )


_REPORT_EVIDENCE_EXPORTS = frozenset(
    {
        "EvidenceBackedReportClaim",
        "EvidenceBackedReportManifest",
        "ReportClaimKind",
        "ReportEvidenceCode",
        "ReportEvidenceError",
        "ReportEvidenceErrorDetail",
        "ReportEvidenceValidation",
        "build_evidence_backed_report_manifest",
        "validate_evidence_backed_report",
    }
)


def __getattr__(name: str) -> Any:
    if name not in _REPORT_EVIDENCE_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    report_evidence = import_module("stock_mates.analysis.report_evidence")
    value = getattr(report_evidence, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "EvidenceBackedReportClaim",
    "EvidenceBackedReportManifest",
    "ReportClaimKind",
    "ReportEvidenceCode",
    "ReportEvidenceError",
    "ReportEvidenceErrorDetail",
    "ReportEvidenceValidation",
    "build_evidence_backed_report_manifest",
    "validate_evidence_backed_report",
]
