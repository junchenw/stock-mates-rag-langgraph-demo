from __future__ import annotations

import pytest
from pydantic import ValidationError

from stock_mates.research.bindings import (
    ResolvedCorpusCandidateV1,
    ResolvedCorpusDocumentV1,
    ResolvedCorpusSpanV1,
    build_child_resolved_corpus_binding_v1,
    build_resolved_corpus_candidate_v1,
    build_resolved_corpus_span_v1,
    build_root_resolved_corpus_binding_v1,
    document_source_policy_snapshot_digest_v1,
    verify_evidence_containment_v1,
    verify_resolved_corpus_narrowing_v1,
)
from stock_mates.research.contracts import build_policy_approved_knowledge_scope
from stock_mates.research.policy import (
    QuestionCapabilityV1,
    QuestionPolicyDecisionV1,
    QuestionRouteDispositionV1,
    QuestionRouteReasonCodeV1,
)
from stock_mates.retrieval.document_index_v3 import StructuralBodySourceSpanV1
from stock_mates.retrieval.document_retrieval_v3 import DocumentEvidenceCitationV3
from stock_mates.retrieval.documents import DocumentSourcePolicySnapshot
from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus
from stock_mates.retrieval.sec_structural_extraction import StructuralSourceLocationV1


def _policy():
    return DocumentSourcePolicySnapshot(
        policy_id="sec-grounded-research",
        policy_review_version="v1",
        policy_review_status=PolicyReviewStatus.REVIEWED,
        storage=PolicyDecision.ALLOWED,
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=PolicyDecision.ALLOWED,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )


def _scope():
    decision = QuestionPolicyDecisionV1(
        disposition=QuestionRouteDispositionV1.READY,
        capabilities=(QuestionCapabilityV1.SEC_NARRATIVE_RESEARCH,),
        reason_code=QuestionRouteReasonCodeV1.SEC_NARRATIVE_RESEARCH_FALLBACK,
    )
    return build_policy_approved_knowledge_scope(
        policy_decision=decision,
        subject_id="0000999001",
        source_ids=("sec-edgar",),
        allowed_filing_forms=("10-K", "10-Q"),
        cutoff_at="2026-08-26T00:00:00.000000Z",
        allowed_answer_form="evidence_backed_narrative",
        source_policy_id="sec-grounded-research",
        source_policy_review_version="v1",
        source_policy_digest=document_source_policy_snapshot_digest_v1(_policy()),
    )


def _span(*, block_id: str = "block-1", body_start: int = 0, body_end: int = 7):
    return build_resolved_corpus_span_v1(
        block_id=block_id,
        block_kind="paragraph",
        element_path=(0, 2),
        tag="p",
        text_node_ordinal=0,
        content_digest="4" * 64,
        source_start_utf8=0,
        source_end_utf8=body_end - body_start,
        body_start_utf8=body_start,
        body_end_utf8=body_end,
    )


def _document(*, snapshot_id: str = "a" * 64):
    return ResolvedCorpusDocumentV1(
        snapshot_id=snapshot_id,
        snapshot_digest="b" * 64,
        content_digest="c" * 64,
        metadata_id="metadata-1",
        metadata_digest="d" * 64,
        source_id="sec-edgar",
        subject_type="cik",
        subject_id="0000999001",
        document_id="aapl-2025-10-k",
        accession="0000999001-25-000079",
        form="10-K",
        acceptance_at="2025-11-01T12:30:00.000000Z",
        structural_document_digest="e" * 64,
        source_policy_digest=_scope().source_policy_digest,
    )


def _candidate(*, chunk_id: str = "chunk-1", spans=None, body_digest: str | None = None):
    # V3's established body digest for "Revenue".
    body_digest = body_digest or "163294e1df49403f9ad8f3f0db209e6ded80b32c23e8c7947680c385ff59c613"
    return build_resolved_corpus_candidate_v1(
        chunk_id=chunk_id,
        snapshot_id="a" * 64,
        snapshot_digest="b" * 64,
        structural_document_digest="e" * 64,
        extractor_profile="sec-structural-visible.v1",
        extractor_version="sec-structural-visible-extractor.v1",
        exclusion_version="sec-visible-exclusion.v1",
        source_location_version="sec-dom-source-location.v1",
        chunker_version="sec-structure-byte-chunker.v1",
        sentence_splitter_version="sec-structure-sentence-splitter.v1",
        normalization_version="extraction-text-normalization.v1",
        context_renderer_version="sec-structure-context-renderer.v1",
        chunk_ordinal=0,
        section_id="section-1",
        body_kind="narrative",
        body_digest=body_digest,
        spans=tuple(spans or (_span(),)),
    )


def _root(*, candidates=None, documents=None):
    return build_root_resolved_corpus_binding_v1(
        resolver_id="narrative-corpus-resolver",
        resolver_version="v1",
        approved_scope=_scope(),
        build_id="build-v3",
        build_digest="f" * 64,
        corpus_digest="1" * 64,
        source_scope_digest="2" * 64,
        quoteable_span_semantics="v3-body-source-spans-only",
        documents=tuple(documents or (_document(),)),
        candidates=tuple(candidates or (_candidate(),)),
    )


def test_root_is_nonempty_pre_retrieval_authority_and_child_may_be_empty() -> None:
    root = _root()
    empty = build_child_resolved_corpus_binding_v1(
        root=root, documents=(), candidates=()
    )

    assert root.binding_kind == "root"
    assert root.root_binding_digest is None
    assert root.documents and root.candidates
    assert empty.binding_kind == "child"
    assert empty.root_binding_digest == root.binding_digest
    assert empty.documents == empty.candidates == ()
    verify_resolved_corpus_narrowing_v1(root=root, child=empty)

    with pytest.raises(ValueError, match="root binding requires"):
        build_root_resolved_corpus_binding_v1(
            resolver_id="narrative-corpus-resolver",
            resolver_version="v1",
            approved_scope=_scope(),
            build_id="build-v3",
            build_digest="f" * 64,
            corpus_digest="1" * 64,
            source_scope_digest="2" * 64,
            quoteable_span_semantics="v3-body-source-spans-only",
            documents=(),
            candidates=(),
        )


def test_child_can_only_omit_documents_candidates_and_spans() -> None:
    span_1 = _span()
    span_2 = _span(block_id="block-2", body_start=8, body_end=15)
    root = _root(candidates=(_candidate(spans=(span_1, span_2)),))
    narrowed_candidate = build_resolved_corpus_candidate_v1(
        **{
            **root.candidates[0].model_dump(mode="python", exclude={"candidate_digest", "spans"}),
            "spans": (span_2,),
        }
    )
    child = build_child_resolved_corpus_binding_v1(
        root=root, documents=root.documents, candidates=(narrowed_candidate,)
    )

    verify_resolved_corpus_narrowing_v1(root=root, child=child)

    from stock_mates.research.bindings import build_resolved_corpus_binding_v1
    broader = build_resolved_corpus_binding_v1(
        **root.model_dump(
            mode="python",
            exclude={"binding_digest", "documents", "candidates", "binding_kind", "root_binding_digest"},
        ),
        binding_kind="child",
        root_binding_digest=root.binding_digest,
        documents=root.documents,
        candidates=(*root.candidates, _candidate(chunk_id="chunk-new")),
    )
    with pytest.raises(ValueError, match="candidate broadening"):
        verify_resolved_corpus_narrowing_v1(root=root, child=broader)


def test_child_candidate_cannot_broaden_its_spans() -> None:
    from stock_mates.research.bindings import build_resolved_corpus_binding_v1

    root = _root()
    broader_candidate = _candidate(spans=(_span(), _span(block_id="block-2", body_start=8, body_end=12)))
    broader = build_resolved_corpus_binding_v1(
        **root.model_dump(
            mode="python",
            exclude={"binding_digest", "documents", "candidates", "binding_kind", "root_binding_digest"},
        ),
        binding_kind="child",
        root_binding_digest=root.binding_digest,
        documents=root.documents,
        candidates=(broader_candidate,),
    )
    with pytest.raises(ValueError, match="span mutation or broadening"):
        verify_resolved_corpus_narrowing_v1(root=root, child=broader)


def test_narrowing_revalidates_locally_tampered_model_copies() -> None:
    root = _root()
    child = build_child_resolved_corpus_binding_v1(
        root=root, documents=root.documents, candidates=root.candidates
    )
    tampered_candidate = root.candidates[0].model_copy(
        update={"body_digest": "9" * 64}
    )
    tampered_root = root.model_copy(update={"candidates": (tampered_candidate,)})
    tampered_child = child.model_copy(update={"candidates": (tampered_candidate,)})

    with pytest.raises(ValueError, match="integrity"):
        verify_resolved_corpus_narrowing_v1(
            root=tampered_root, child=tampered_child
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("build_digest", "9" * 64, "equality-only"),
        ("source_scope_digest", "8" * 64, "equality-only"),
        ("quoteable_span_semantics", "some-other-semantics", "equality-only"),
    ],
)
def test_child_rejects_equality_dimension_mutation(field, value, message) -> None:
    root = _root()
    values = root.model_dump(mode="python", exclude={"binding_digest"})
    values.update(binding_kind="child", root_binding_digest=root.binding_digest)
    values[field] = value
    from stock_mates.research.bindings import build_resolved_corpus_binding_v1

    child = build_resolved_corpus_binding_v1(**values)
    with pytest.raises(ValueError, match=message):
        verify_resolved_corpus_narrowing_v1(root=root, child=child)


def test_binding_rejects_cutoff_that_disagrees_with_full_approved_scope() -> None:
    root = _root()
    values = root.model_dump(mode="python", exclude={"binding_digest"})
    values.update(
        binding_kind="child",
        root_binding_digest=root.binding_digest,
        cutoff_at="2026-08-25T00:00:00.000000Z",
    )
    from stock_mates.research.bindings import build_resolved_corpus_binding_v1

    with pytest.raises(ValidationError, match="complete approved scope"):
        build_resolved_corpus_binding_v1(**values)


@pytest.mark.parametrize(
    ("owner", "field", "value"),
    [
        ("document", "form", "10-Q"),
        ("document", "snapshot_digest", "9" * 64),
        ("candidate", "body_digest", "9" * 64),
        ("candidate", "section_id", "section-mutated"),
        ("candidate", "structural_document_digest", "9" * 64),
    ],
)
def test_child_rejects_identity_mutation(owner, field, value) -> None:
    root = _root()
    if owner == "document":
        document_values = root.documents[0].model_dump(mode="python")
        document_values[field] = value
        documents = (ResolvedCorpusDocumentV1(**document_values),)
        if field == "snapshot_digest":
            candidate_values = root.candidates[0].model_dump(
                mode="python", exclude={"candidate_digest"}
            )
            candidate_values["snapshot_digest"] = value
            candidates = (build_resolved_corpus_candidate_v1(**candidate_values),)
        else:
            candidates = root.candidates
    else:
        candidate_values = root.candidates[0].model_dump(
            mode="python", exclude={"candidate_digest"}
        )
        candidate_values[field] = value
        if field == "structural_document_digest":
            document_values = root.documents[0].model_dump(mode="python")
            document_values["structural_document_digest"] = value
            documents = (ResolvedCorpusDocumentV1(**document_values),)
        else:
            documents = root.documents
        candidates = (build_resolved_corpus_candidate_v1(**candidate_values),)
    from stock_mates.research.bindings import build_resolved_corpus_binding_v1
    child = build_resolved_corpus_binding_v1(
        **root.model_dump(
            mode="python",
            exclude={"binding_digest", "documents", "candidates", "binding_kind", "root_binding_digest"},
        ),
        binding_kind="child",
        root_binding_digest=root.binding_digest,
        documents=documents,
        candidates=candidates,
    )

    with pytest.raises(ValueError, match="mutation"):
        verify_resolved_corpus_narrowing_v1(root=root, child=child)


def test_digest_and_canonical_timestamp_tampering_fail_closed() -> None:
    root = _root()
    with pytest.raises(ValidationError, match="binding digest mismatch"):
        type(root).model_validate(
            {**root.model_dump(mode="python"), "resolver_version": "v2"}
        )
    with pytest.raises(ValidationError, match="canonical UTC timestamp"):
        ResolvedCorpusDocumentV1.model_validate(
            {**root.documents[0].model_dump(mode="python"), "acceptance_at": "2025-11-01T12:30:00"}
        )


def test_binding_builder_materializes_optional_root_parent_before_digesting() -> None:
    root = _root()
    values = root.model_dump(
        mode="python", exclude={"binding_digest", "root_binding_digest"}
    )

    rebuilt = build_root_without_explicit_parent(**values)

    assert rebuilt.root_binding_digest is None
    assert rebuilt.binding_digest == root.binding_digest


def test_evidence_body_digest_and_spans_must_be_contained_in_child() -> None:
    root = _root()
    child = build_child_resolved_corpus_binding_v1(
        root=root, documents=root.documents, candidates=root.candidates
    )
    policy = _policy()
    span = StructuralBodySourceSpanV1(
        block_id="block-1",
        block_kind="paragraph",
        source_location=StructuralSourceLocationV1(
            element_path=(0, 2), tag="p", text_node_ordinal=0
        ),
        content_digest="4" * 64,
        source_start_utf8=0,
        source_end_utf8=7,
        body_start_utf8=0,
        body_end_utf8=7,
    )
    citation = DocumentEvidenceCitationV3(
        snapshot_id="a" * 64,
        snapshot_digest="b" * 64,
        document_id="aapl-2025-10-k",
        structural_document_digest="e" * 64,
        section_id="section-1",
        body_source_spans=(span,),
        source_policy=policy,
    )

    verify_evidence_containment_v1(
        child=child,
        evidence=(
            {
                "chunk_id": "chunk-1",
                "snapshot_id": "a" * 64,
                "snapshot_digest": "b" * 64,
                "body": "Revenue",
                "body_digest": root.candidates[0].body_digest,
                "body_source_spans": (span,),
                "citation": citation,
                "source_policy": policy,
            },
        ),
    )

    tampered_body = {
        "chunk_id": "chunk-1",
        "snapshot_id": "a" * 64,
        "snapshot_digest": "b" * 64,
        "body": "Tampered",
        "body_digest": root.candidates[0].body_digest,
        "body_source_spans": (span,),
        "citation": citation,
        "source_policy": policy,
    }
    with pytest.raises(ValueError, match="body digest"):
        verify_evidence_containment_v1(child=child, evidence=(tampered_body,))

    bad_span = span.model_copy(update={"body_end_utf8": 6})
    with pytest.raises(ValueError, match="span"):
        verify_evidence_containment_v1(
            child=child,
            evidence=(
                {
                    "chunk_id": "chunk-1",
                    "snapshot_id": "a" * 64,
                    "snapshot_digest": "b" * 64,
                    "body": "Revenue",
                    "body_digest": root.candidates[0].body_digest,
                    "body_source_spans": (bad_span,),
                    "citation": citation.model_copy(update={"body_source_spans": (bad_span,)}),
                    "source_policy": policy,
                },
            ),
        )

    overrun_span = span.model_copy(
        update={"source_end_utf8": 8, "body_end_utf8": 8}
    )
    with pytest.raises(ValueError, match="body byte range"):
        verify_evidence_containment_v1(
            child=child,
            evidence=(
                {
                    "chunk_id": "chunk-1",
                    "snapshot_id": "a" * 64,
                    "snapshot_digest": "b" * 64,
                    "body": "Revenue",
                    "body_digest": root.candidates[0].body_digest,
                    "body_source_spans": (overrun_span,),
                    "citation": citation.model_copy(
                        update={"body_source_spans": (overrun_span,)}
                    ),
                    "source_policy": policy,
                },
            ),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("policy_id", "other-policy"),
        ("policy_review_version", "v2"),
        ("derived_report_text", PolicyDecision.PROHIBITED),
    ],
)
def test_evidence_policy_must_exactly_match_approved_scope(field, value) -> None:
    root = _root()
    child = build_child_resolved_corpus_binding_v1(
        root=root, documents=root.documents, candidates=root.candidates
    )
    policy = _policy().model_copy(update={field: value})
    span = StructuralBodySourceSpanV1(
        block_id="block-1",
        block_kind="paragraph",
        source_location=StructuralSourceLocationV1(
            element_path=(0, 2), tag="p", text_node_ordinal=0
        ),
        content_digest="4" * 64,
        source_start_utf8=0,
        source_end_utf8=7,
        body_start_utf8=0,
        body_end_utf8=7,
    )
    citation = DocumentEvidenceCitationV3(
        snapshot_id="a" * 64,
        snapshot_digest="b" * 64,
        document_id="aapl-2025-10-k",
        structural_document_digest="e" * 64,
        section_id="section-1",
        body_source_spans=(span,),
        source_policy=policy,
    )
    with pytest.raises(ValueError, match="source policy"):
        verify_evidence_containment_v1(
            child=child,
            evidence=(
                {
                    "chunk_id": "chunk-1",
                    "snapshot_id": "a" * 64,
                    "snapshot_digest": "b" * 64,
                    "body": "Revenue",
                    "body_digest": root.candidates[0].body_digest,
                    "body_source_spans": (span,),
                    "citation": citation,
                    "source_policy": policy,
                },
            ),
        )

def test_evidence_top_level_snapshot_identity_must_match_its_citation() -> None:
    root = _root()
    child = build_child_resolved_corpus_binding_v1(
        root=root, documents=root.documents, candidates=root.candidates
    )
    policy = DocumentSourcePolicySnapshot(
        policy_id="sec-grounded-research",
        policy_review_version="v1",
        policy_review_status=PolicyReviewStatus.REVIEWED,
        storage=PolicyDecision.ALLOWED,
        internal_analysis=PolicyDecision.ALLOWED,
        derived_report_text=PolicyDecision.ALLOWED,
        raw_redistribution=PolicyDecision.PROHIBITED,
        outbound_export=PolicyDecision.PROHIBITED,
    )
    span = StructuralBodySourceSpanV1(
        block_id="block-1",
        block_kind="paragraph",
        source_location=StructuralSourceLocationV1(
            element_path=(0, 2), tag="p", text_node_ordinal=0
        ),
        content_digest="4" * 64,
        source_start_utf8=0,
        source_end_utf8=7,
        body_start_utf8=0,
        body_end_utf8=7,
    )
    citation = DocumentEvidenceCitationV3(
        snapshot_id="a" * 64,
        snapshot_digest="b" * 64,
        document_id="aapl-2025-10-k",
        structural_document_digest="e" * 64,
        section_id="section-1",
        body_source_spans=(span,),
        source_policy=policy,
    )

    with pytest.raises(ValueError, match="top-level snapshot identity"):
        verify_evidence_containment_v1(
            child=child,
            evidence=(
                {
                    "chunk_id": "chunk-1",
                    "snapshot_id": "9" * 64,
                    "snapshot_digest": "8" * 64,
                    "body": "Revenue",
                    "body_digest": root.candidates[0].body_digest,
                    "body_source_spans": (span,),
                    "citation": citation,
                    "source_policy": policy,
                },
            ),
        )


def test_binding_contract_excludes_retrieval_strategy_and_forbidden_imports() -> None:
    from pathlib import Path

    fields = set(ResolvedCorpusCandidateV1.model_fields)
    assert not fields.intersection(
        {"query", "query_variants", "rank", "score", "ranker", "fusion", "provider"}
    )
    source = Path("src/stock_mates/research/bindings.py").read_text(encoding="utf-8")
    assert "stock_mates.evaluation" not in source
    assert "default=str" not in source


def build_root_without_explicit_parent(**values):
    from stock_mates.research.bindings import build_resolved_corpus_binding_v1

    return build_resolved_corpus_binding_v1(**values)


def _counted_revalidations(monkeypatch):
    # #844: count the strict revalidations actually performed (model_validate of the dumped binding).
    from stock_mates.research.bindings import ResolvedCorpusBindingV1

    from stock_mates.research import bindings

    monkeypatch.setattr(bindings, "_REVALIDATED", {}, raising=False)
    calls = []
    real = ResolvedCorpusBindingV1.model_validate.__func__
    monkeypatch.setattr(
        ResolvedCorpusBindingV1,
        "model_validate",
        classmethod(lambda cls, *a, **k: calls.append(1) or real(cls, *a, **k)),
    )
    return calls


def test_strict_revalidation_runs_once_per_binding_object(monkeypatch) -> None:
    calls = _counted_revalidations(monkeypatch)
    root = _root()
    child = build_child_resolved_corpus_binding_v1(  # verifies the narrowing once
        root=root, documents=root.documents, candidates=root.candidates
    )
    for _ in range(3):
        verify_resolved_corpus_narrowing_v1(root=root, child=child)
    assert len(calls) == 2  # root and child once each


def test_tampered_copy_of_a_revalidated_binding_still_fails_closed(monkeypatch) -> None:
    root = _root()
    child = build_child_resolved_corpus_binding_v1(
        root=root, documents=root.documents, candidates=root.candidates
    )
    verify_resolved_corpus_narrowing_v1(root=root, child=child)
    tampered_candidate = root.candidates[0].model_copy(update={"body_digest": "9" * 64})
    tampered_root = root.model_copy(update={"candidates": (tampered_candidate,)})
    calls = _counted_revalidations(monkeypatch)
    for _ in range(2):  # a failed revalidation is never remembered
        with pytest.raises(ValueError, match="integrity"):
            verify_resolved_corpus_narrowing_v1(root=tampered_root, child=child)
    assert len(calls) == 2


@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings")  # the forged list field is the point
def test_frozen_copy_holding_a_list_is_revalidated_after_mutation() -> None:
    # #844 review: a model_copy whose candidates are a list passes once; mutating the list must still fail closed.
    root = _root()
    child = build_child_resolved_corpus_binding_v1(
        root=root, documents=root.documents, candidates=root.candidates
    )
    forged = root.model_copy(update={"candidates": list(root.candidates)})
    verify_resolved_corpus_narrowing_v1(root=forged, child=child)
    forged.candidates[0] = root.candidates[0].model_copy(update={"body_digest": "9" * 64})
    with pytest.raises(ValueError, match="integrity"):
        verify_resolved_corpus_narrowing_v1(root=forged, child=child)
