"""Shared read-only construction of the product's complete ranked SEC binding."""
from stock_mates.research.bindings import (
    ResolvedCorpusDocumentV1, build_resolved_corpus_candidate_v1,
    build_resolved_corpus_span_v1, build_root_resolved_corpus_binding_v1,
    document_source_policy_snapshot_digest_v1,
)
from stock_mates.research.contracts import build_policy_approved_knowledge_scope
from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository


def load_ranked_corpus(*, session, build_id, cik, cutoff_at, decision):
    connection = session.connection().connection.driver_connection
    index = ApplicationDocumentIndexV3Repository(connection)
    build, chunks, _bindings = index.load(build_id)
    structural = {item.snapshot_id: item for item in index.load_structural_documents(build_id)}
    snapshots = {
        snapshot_id: DocumentSnapshotRepository(session).load(snapshot_id)
        for snapshot_id in structural
    }
    metadata = {
        snapshot_id: SecPrimaryFilingMetadataV2Repository(session).load(snapshot_id)
        for snapshot_id in structural
    }
    eligible_ids = tuple(
        snapshot_id for snapshot_id, item in metadata.items()
        if item.cik == cik and item.acceptance_time <= cutoff_at
    )
    eligible_chunks = tuple(item for item in chunks if item.snapshot_id in eligible_ids)
    if not eligible_chunks:
        raise ValueError("configured V3 build has no eligible company evidence")
    policy = eligible_chunks[0].source_policy
    policy_digest = document_source_policy_snapshot_digest_v1(policy)
    if any(document_source_policy_snapshot_digest_v1(item.source_policy) != policy_digest for item in eligible_chunks):
        raise ValueError("ranked evidence uses more than one source policy")
    scope = build_policy_approved_knowledge_scope(
        policy_decision=decision,
        subject_id=cik,
        source_ids=("sec-edgar",),
        allowed_filing_forms=tuple(dict.fromkeys(metadata[item].form for item in eligible_ids)),
        cutoff_at=cutoff_at,
        allowed_answer_form="evidence_backed_narrative",
        source_policy_id=policy.policy_id,
        source_policy_review_version=policy.policy_review_version,
        source_policy_digest=policy_digest,
    )
    documents = tuple(
        ResolvedCorpusDocumentV1(
            snapshot_id=snapshot_id,
            snapshot_digest=snapshots[snapshot_id].snapshot_digest,
            content_digest=snapshots[snapshot_id].content_digest,
            metadata_id=metadata[snapshot_id].metadata_id,
            metadata_digest=metadata[snapshot_id].metadata_digest,
            source_id="sec-edgar", subject_type="cik", subject_id=cik,
            document_id=snapshots[snapshot_id].document_id,
            accession=metadata[snapshot_id].accession,
            form=metadata[snapshot_id].form,
            acceptance_at=metadata[snapshot_id].acceptance_time,
            structural_document_digest=structural[snapshot_id].document_digest,
            source_policy_digest=policy_digest,
        ) for snapshot_id in eligible_ids
    )
    candidates = tuple(resolved_candidate(item) for item in eligible_chunks)
    root = build_root_resolved_corpus_binding_v1(
        resolver_id="application-sec-v3-corpus-resolver",
        resolver_version="v1",
        approved_scope=scope,
        build_id=build.build_id,
        build_digest=build.build_digest,
        corpus_digest=build.corpus_digest,
        source_scope_digest=build.source_scope_digest,
        quoteable_span_semantics="v3-body-source-spans-only",
        documents=documents,
        candidates=candidates,
    )
    return root, chunks, snapshots, metadata, eligible_ids


def resolved_candidate(chunk):
    return build_resolved_corpus_candidate_v1(
        chunk_id=chunk.chunk_id, snapshot_id=chunk.snapshot_id,
        snapshot_digest=chunk.snapshot_digest,
        structural_document_digest=chunk.structural_document_digest,
        extractor_profile=chunk.extractor_profile, extractor_version=chunk.extractor_version,
        exclusion_version=chunk.exclusion_version,
        source_location_version=chunk.source_location_version,
        chunker_version=chunk.chunker_version,
        sentence_splitter_version=chunk.sentence_splitter_version,
        normalization_version=chunk.normalization_version,
        context_renderer_version=chunk.context_renderer_version,
        chunk_ordinal=chunk.chunk_ordinal, section_id=chunk.section_id,
        body_kind=chunk.body_kind, body_digest=chunk.body_digest,
        spans=tuple(
            build_resolved_corpus_span_v1(
                block_id=span.block_id, block_kind=span.block_kind,
                element_path=span.source_location.element_path,
                tag=span.source_location.tag,
                text_node_ordinal=span.source_location.text_node_ordinal,
                content_digest=span.content_digest,
                source_start_utf8=span.source_start_utf8,
                source_end_utf8=span.source_end_utf8,
                body_start_utf8=span.body_start_utf8,
                body_end_utf8=span.body_end_utf8,
            ) for span in chunk.body_source_spans
        ),
    )
