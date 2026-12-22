from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from stock_mates.analysis import (
    EvidenceBackedReportClaim,
    ReportClaimKind,
    ReportEvidenceCode,
    ReportEvidenceError,
    build_evidence_backed_report_manifest,
    validate_evidence_backed_report,
)
from stock_mates.retrieval import (
    DocumentEvidence,
    DocumentEvidenceCitation,
    DocumentRetrievalQuery,
    DocumentSourcePolicySnapshot,
    PolicyDecision,
    PolicyReviewStatus,
    build_static_registry,
)
from tests.evidence_builders import build_document_evidence_package


def _policy(
    decision: PolicyDecision = PolicyDecision.ALLOWED,
) -> DocumentSourcePolicySnapshot:
    return DocumentSourcePolicySnapshot(
        policy_id="fixture.report-evidence",
        policy_review_version="1",
        policy_review_status=PolicyReviewStatus.REVIEWED,
        storage=PolicyDecision.ALLOWED,
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=decision,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )


def _evidence(
    *,
    label: str = "primary",
    decision: PolicyDecision = PolicyDecision.ALLOWED,
) -> DocumentEvidence:
    content = f"Bounded fixture evidence for {label}."
    content_digest = hashlib.sha256(
        b"document-chunk-content.v1\x00" + content.encode("utf-8")
    ).hexdigest()
    snapshot_id = hashlib.sha256(f"snapshot:{label}".encode()).hexdigest()
    snapshot_digest = hashlib.sha256(f"snapshot-digest:{label}".encode()).hexdigest()
    chunk_id = hashlib.sha256(f"chunk:{label}".encode()).hexdigest()
    identity = {
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
        "chunk_id": chunk_id,
        "content_digest": content_digest,
    }
    payload = (
        '{"domain":"document-evidence-identity.v1","value":'
        + json.dumps(identity, sort_keys=True, separators=(",", ":"))
        + "}"
    )
    evidence_id = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return DocumentEvidence(
        evidence_id=evidence_id,
        snapshot_id=snapshot_id,
        snapshot_digest=snapshot_digest,
        chunk_id=chunk_id,
        content_digest=content_digest,
        content=content,
        citation=DocumentEvidenceCitation(
            snapshot_id=snapshot_id,
            document_id=f"fixture-{label}",
            source_url="https://example.test/fixture",
            section_key="risk_factors",
            heading_path=("Risk Factors",),
            first_paragraph_ordinal=1,
            last_paragraph_ordinal=1,
        ),
        source_policy=_policy(decision),
    )


def _package(
    *items: DocumentEvidence,
    query_text: str = "risk",
    source_ids: tuple[str, ...] = ("fixture.sec",),
    subject_id: str = "0000999001",
    cutoff: str = "2026-01-01T00:00:00Z",
    build_id: str = "a" * 64,
):
    build = SimpleNamespace(
        build_id=build_id,
        build_digest="b" * 64,
        corpus_digest="c" * 64,
        fts_schema_version="document-index-fts.v1",
        tokenizer_identity="unicode61 remove_diacritics 2",
        content_linking_mode="contentful",
        sqlite_version="3.50.0",
        parser_version="fixture-parser.v1",
        chunker_version="document-chunker.v1",
        normalization_version="document-extraction-normalization.v1",
    )
    return build_document_evidence_package(
        query=DocumentRetrievalQuery(
            query_text=query_text,
            source_ids=source_ids,
            subject_type="cik",
            subject_id=subject_id,
            published_at_lte=cutoff,
        ),
        build=build,
        evidence=tuple(items),
    )


def _claim(
    evidence_ids: tuple[str, ...],
    *,
    claim_id: str = "risk-claim",
    kind: ReportClaimKind = ReportClaimKind.OBSERVED_FACT,
    text: str = "Supply-chain disruption is a disclosed risk.",
) -> EvidenceBackedReportClaim:
    return EvidenceBackedReportClaim(
        claim_id=claim_id,
        claim_kind=kind,
        text=text,
        evidence_ids=evidence_ids,
    )


def _manifest(*packages, claims=None, source_ids=("fixture.sec",), as_of="2026-01-02T00:00:00Z"):
    if claims is None:
        claims = (_claim((packages[0].evidence[0].evidence_id,)),)
    return build_evidence_backed_report_manifest(
        symbol="AAPL",
        subject_type="cik",
        subject_id="0000999001",
        source_ids=source_ids,
        as_of=as_of,
        claims=tuple(claims),
        package_digests=tuple(package.package_digest for package in packages),
    )


def _assert_code(code: ReportEvidenceCode, manifest, packages) -> ReportEvidenceError:
    with pytest.raises(ReportEvidenceError) as captured:
        validate_evidence_backed_report(manifest, tuple(packages))
    assert captured.value.code is code
    return captured.value


def test_validator_accepts_structurally_covered_claims_and_exempt_text() -> None:
    first = _evidence(label="first")
    second = _evidence(label="second")
    package = _package(first, second)
    claims = (
        _claim((first.evidence_id, second.evidence_id)),
        _claim(
            (),
            claim_id="limitation",
            kind=ReportClaimKind.LIMITATION,
            text="Semantic entailment is not evaluated.",
        ),
        _claim(
            (),
            claim_id="disclaimer",
            kind=ReportClaimKind.DISCLAIMER,
            text="This is informational research.",
        ),
    )
    manifest = _manifest(package, claims=claims)

    result = validate_evidence_backed_report(manifest, (package,))

    assert result.claim_count == 3
    assert result.citation_required_claim_count == 1
    assert result.structurally_covered_claim_count == 1
    assert result.cited_evidence_count == 2


def test_manifest_normalizes_only_nfc_outer_whitespace_and_preserves_claim_order() -> None:
    item = _evidence()
    package = _package(item)
    first = _claim((item.evidence_id,), claim_id="first", text="  Cafe\u0301  **risk**.  ")
    second = _claim((item.evidence_id,), claim_id="second", text="Second claim.")

    ordered = _manifest(package, claims=(first, second))
    reversed_manifest = _manifest(package, claims=(second, first))

    assert ordered.claims[0].text == "Caf\u00e9  **risk**."
    assert ordered.manifest_digest != reversed_manifest.manifest_digest


def test_package_input_order_does_not_affect_validation() -> None:
    first = _package(_evidence(label="first"), query_text="first", build_id="1" * 64)
    second = _package(_evidence(label="second"), query_text="second", build_id="2" * 64)
    claims = (
        _claim((first.evidence[0].evidence_id,), claim_id="first"),
        _claim((second.evidence[0].evidence_id,), claim_id="second"),
    )
    manifest = _manifest(first, second, claims=claims)

    assert validate_evidence_backed_report(manifest, (first, second)) == (
        validate_evidence_backed_report(manifest, (second, first))
    )


def test_validator_rejects_undeclared_and_missing_packages() -> None:
    declared = _package(_evidence(label="declared"), build_id="1" * 64)
    extra = _package(_evidence(label="extra"), query_text="extra", build_id="2" * 64)
    manifest = _manifest(declared)

    _assert_code(ReportEvidenceCode.UNDECLARED_PACKAGE, manifest, (declared, extra))
    _assert_code(ReportEvidenceCode.MISSING_PACKAGE, manifest, ())


def test_validator_rejects_duplicate_evidence_across_packages() -> None:
    item = _evidence()
    first = _package(item, query_text="first", build_id="1" * 64)
    second = _package(item, query_text="second", build_id="2" * 64)
    manifest = _manifest(first, second)

    _assert_code(ReportEvidenceCode.DUPLICATE_IDENTITY, manifest, (first, second))


def test_validator_rejects_duplicate_claims_and_duplicate_references() -> None:
    item = _evidence()
    package = _package(item)
    duplicated_claim = _claim((item.evidence_id,), claim_id="same")
    duplicate_claims = _manifest(package, claims=(duplicated_claim, duplicated_claim))
    duplicate_refs = _manifest(
        package,
        claims=(_claim((item.evidence_id, item.evidence_id)),),
    )

    _assert_code(ReportEvidenceCode.DUPLICATE_IDENTITY, duplicate_claims, (package,))
    _assert_code(ReportEvidenceCode.DUPLICATE_IDENTITY, duplicate_refs, (package,))


def test_validator_rejects_missing_evidence_and_incomplete_structural_coverage() -> None:
    item = _evidence()
    package = _package(item)
    missing = _manifest(package, claims=(_claim(("f" * 64,)),))
    uncovered = _manifest(package, claims=(_claim(()),))

    _assert_code(ReportEvidenceCode.MISSING_EVIDENCE, missing, (package,))
    _assert_code(ReportEvidenceCode.CITATION_COVERAGE_INCOMPLETE, uncovered, (package,))


def test_validator_requires_exact_source_and_subject_scope() -> None:
    package = _package(_evidence())

    _assert_code(
        ReportEvidenceCode.SCOPE_MISMATCH,
        _manifest(package, source_ids=("other.source",)),
        (package,),
    )
    mismatched_subject = package.model_copy(
        update={
            "query": package.query.model_copy(update={"subject_id": "0000999002"}),
        }
    )
    mismatched_subject = _package(
        *mismatched_subject.evidence,
        subject_id="0000999002",
    )
    _assert_code(
        ReportEvidenceCode.SCOPE_MISMATCH,
        _manifest(mismatched_subject),
        (mismatched_subject,),
    )


def test_validator_accepts_earlier_cutoff_and_rejects_later_cutoff() -> None:
    earlier = _package(_evidence(label="earlier"), cutoff="2026-01-01T00:00:00Z")
    later = _package(_evidence(label="later"), cutoff="2026-01-03T00:00:00Z")

    validate_evidence_backed_report(
        _manifest(earlier, as_of="2026-01-02T00:00:00Z"),
        (earlier,),
    )
    _assert_code(
        ReportEvidenceCode.TEMPORAL_MISMATCH,
        _manifest(later, as_of="2026-01-02T00:00:00Z"),
        (later,),
    )


@pytest.mark.parametrize(
    "decision",
    [
        PolicyDecision.REQUIRES_REVIEW,
        PolicyDecision.UNKNOWN,
        PolicyDecision.PROHIBITED,
    ],
)
def test_validator_fails_closed_for_non_allowed_derived_report_policy(decision) -> None:
    item = _evidence(decision=decision)
    package = _package(item, source_ids=("sec-edgar",))
    manifest = _manifest(package, source_ids=("sec-edgar",))

    error = _assert_code(ReportEvidenceCode.POLICY_BLOCKED, manifest, (package,))

    assert error.detail.policy_decision is decision


def test_current_sec_policy_allows_derived_report_text() -> None:
    sec_policy = next(
        policy
        for policy in build_static_registry().source_policies
        if policy.policy_id == "sec-edgar.public-data"
    )
    assert sec_policy.derived_report_text is PolicyDecision.ALLOWED
    assert sec_policy.policy_review_version == "3"
    assert sec_policy.raw_redistribution is PolicyDecision.PROHIBITED
    assert sec_policy.outbound_export is PolicyDecision.PROHIBITED

    item = _evidence().model_copy(
        update={
            "source_policy": DocumentSourcePolicySnapshot(
                **sec_policy.model_dump(
                    include={
                        "policy_id",
                        "policy_review_version",
                        "policy_review_status",
                        "storage",
                        "internal_analysis",
                        "derived_report_text",
                        "raw_redistribution",
                        "outbound_export",
                    }
                )
            )
        }
    )
    package = _package(item, source_ids=("sec-edgar",))
    validation = validate_evidence_backed_report(
        _manifest(package, source_ids=("sec-edgar",)),
        (package,),
    )

    assert validation.citation_required_claim_count == 1
    assert validation.structurally_covered_claim_count == 1


def test_validator_rejects_unsupported_exact_v1_contracts() -> None:
    item = _evidence()
    package = _package(item)
    manifest = _manifest(package)

    _assert_code(
        ReportEvidenceCode.UNSUPPORTED_SCHEMA,
        manifest.model_copy(update={"schema_version": "evidence-backed-report-manifest.v2"}),
        (package,),
    )
    _assert_code(
        ReportEvidenceCode.UNSUPPORTED_SCHEMA,
        manifest,
        (package.model_copy(update={"schema_version": "document-evidence-package.v2"}),),
    )


def test_validator_detects_manifest_package_and_evidence_integrity_failures() -> None:
    item = _evidence()
    package = _package(item)
    manifest = _manifest(package)
    forged_manifest = manifest.model_copy(update={"symbol": "MSFT"})
    forged_package = package.model_copy(update={"build_id": "f" * 64})
    forged_item = item.model_copy(update={"content": "Altered evidence content."})
    rebuilt_with_forged_item = _package(forged_item)

    _assert_code(
        ReportEvidenceCode.MANIFEST_INTEGRITY_FAILED,
        forged_manifest,
        (package,),
    )
    _assert_code(
        ReportEvidenceCode.PACKAGE_INTEGRITY_FAILED,
        manifest,
        (forged_package,),
    )
    _assert_code(
        ReportEvidenceCode.EVIDENCE_INTEGRITY_FAILED,
        _manifest(rebuilt_with_forged_item),
        (rebuilt_with_forged_item,),
    )


def test_errors_expose_only_bounded_identifiers() -> None:
    secret_like_content = "Bearer should-never-appear-in-errors"
    item = _evidence().model_copy(update={"content": secret_like_content})
    package = _package(item)
    manifest = _manifest(package)

    error = _assert_code(
        ReportEvidenceCode.EVIDENCE_INTEGRITY_FAILED,
        manifest,
        (package,),
    )
    rendered = str(error) + repr(error.detail.model_dump(mode="json"))

    assert secret_like_content not in rendered
    assert "Bearer" not in rendered
