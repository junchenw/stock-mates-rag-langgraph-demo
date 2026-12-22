from __future__ import annotations

from datetime import datetime, timezone

import pytest

from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_structural_extraction import extract_sec_structural_document


def _snapshot():
    policy = next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )
    return build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id="0000999001",
        document_id="sec-edgar:0000999001:fixture:10-k:primary",
        source_version_id="fixture",
        captured_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
        media_type="text/html",
        content="<html><body><h1>Annual Risks</h1><p>Margins declined.</p></body></html>",
        source_policy=policy,
    )


def test_v3_evidence_keeps_its_quoteable_body_and_rejects_tampering() -> None:
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from stock_mates.retrieval.document_retrieval_v3 import verify_document_evidence_v3
    from tests.evidence_builders import build_document_evidence_v3

    snapshot = _snapshot()
    chunks = chunk_sec_structural_document_v3(
        document=extract_sec_structural_document(snapshot),
        source_policy=snapshot.source_policy,
    )
    evidence = build_document_evidence_v3(snapshot=snapshot, chunk=chunks[0])

    assert evidence.body == "Margins declined."
    assert evidence.retrieval_context == "HEADING\tAnnual Risks"
    assert all(item.block_kind == "paragraph" for item in evidence.body_source_spans)
    verify_document_evidence_v3(evidence)
    with pytest.raises(ValueError, match="document evidence V3 integrity failed"):
        verify_document_evidence_v3(evidence.model_copy(update={"body": "Margins rose."}))


def test_v3_contracts_are_available_only_through_the_retrieval_package_boundary() -> None:
    import stock_mates.retrieval as retrieval
    from stock_mates.retrieval.document_index_v3 import DocumentChunkV3
    from stock_mates.retrieval.document_retrieval_v3 import DocumentEvidenceV3

    assert retrieval.DocumentChunkV3 is DocumentChunkV3
    assert retrieval.DocumentEvidenceV3 is DocumentEvidenceV3
