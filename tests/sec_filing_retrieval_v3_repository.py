from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from tests.evidence_builders import build_document_evidence_package_v3, build_document_evidence_v3
from stock_mates.retrieval.sec_filing_extraction import (
    TypedAvailability,
    load_verified_document_sections,
)
from stock_mates.retrieval.sec_filing_retrieval_v3 import (
    BoundQuoteableSpanV1,
    SecFilingRetrievalScopeV3,
    SelectedEvidenceRoute,
    build_v3_typed_route_bindings,
)
from tests.support_sec_filing_retrieval_v3 import (
    SecFilingRetrievalMode,
    SecFilingRetrievalQueryV3,
    SecFilingRoutingResultV3,
    build_sec_filing_routing_result_v3,
    select_sec_filing_route,
)
from stock_mates.storage.application_document_index_v3 import (
    ApplicationDocumentIndexV3Repository,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import SecFilingExtractionManifestV1Row
from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository


class ApplicationSecFilingRetrievalV3Repository:
    """Retrieve a generic V3 filing route from one explicitly selected build."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def retrieve_generic(
        self, *, build_id: str, query: SecFilingRetrievalQueryV3
    ) -> SecFilingRoutingResultV3:
        if query.mode is not SecFilingRetrievalMode.GENERIC_ONLY:
            raise ValueError("application V3 generic retrieval requires generic_only")
        return self.retrieve(build_id=build_id, query=query)

    def retrieve(
        self, *, build_id: str, query: SecFilingRetrievalQueryV3
    ) -> SecFilingRoutingResultV3:
        return self.retrieve_batch(build_id=build_id, queries=(query,))[0]

    def retrieve_batch(
        self,
        *,
        build_id: str,
        queries: tuple[SecFilingRetrievalQueryV3, ...],
    ) -> tuple[SecFilingRoutingResultV3, ...]:
        if not queries:
            raise ValueError("application V3 retrieval batch must not be empty")
        query = queries[0]
        common = query.model_dump(mode="json", exclude={"query"})
        if any(
            item.model_dump(mode="json", exclude={"query"}) != common
            for item in queries[1:]
        ):
            raise ValueError("application V3 retrieval batch scope mismatch")
        snapshot = DocumentSnapshotRepository(self.session).load(query.snapshot_id)
        metadata = SecPrimaryFilingMetadataV2Repository(self.session).load(
            query.snapshot_id
        )
        if (
            snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED
            or metadata.acceptance_time > query.acceptance_at_lte
        ):
            raise ValueError("application V3 filing scope is ineligible")
        manifest_id = self.session.scalar(
            select(SecFilingExtractionManifestV1Row.manifest_id).where(
                SecFilingExtractionManifestV1Row.snapshot_id == query.snapshot_id
            )
        )
        if manifest_id is None:
            raise ValueError("application V3 filing extraction not found")
        manifest, _generic_sections = SecFilingExtractionRepository(self.session).load(
            manifest_id
        )

        connection = self.session.connection().connection.driver_connection
        repository = ApplicationDocumentIndexV3Repository(connection)
        build, all_chunks, bindings = repository.load(build_id)
        documents = tuple(
            item
            for item in repository.load_structural_documents(build_id)
            if item.snapshot_id == snapshot.snapshot_id
        )
        if len(documents) != 1:
            raise ValueError("application V3 filing is absent from selected build")
        typed_outcome = self._select_outcome(query, manifest.typed_outcomes)
        selected_route, fallback_reason = select_sec_filing_route(
            query.mode, typed_outcome
        )
        typed_binding = None
        eligible_chunk_ids = None
        if selected_route is SelectedEvidenceRoute.VERIFIED:
            if (
                typed_outcome is None
                or typed_outcome.availability is not TypedAvailability.EXTRACTED
            ):
                raise ValueError("application V3 verified route is unavailable")
            expected = build_v3_typed_route_bindings(
                build_id=build_id,
                document=documents[0],
                chunks=tuple(
                    item for item in all_chunks if item.snapshot_id == snapshot.snapshot_id
                ),
                typed_outcomes=manifest.typed_outcomes,
                typed_sections=load_verified_document_sections(
                    snapshot, metadata, manifest
                ),
            )
            matches = tuple(
                item for item in expected if item.selector == query.selector
            )
            persisted = tuple(
                item
                for item in bindings
                if item.snapshot_id == snapshot.snapshot_id
                and item.selector == query.selector
            )
            if len(matches) != 1 or persisted != matches:
                raise ValueError("application V3 typed route binding mismatch")
            typed_binding = matches[0]
            allowed_spans = set(typed_binding.quoteable_spans)
            eligible_chunk_ids = tuple(
                item.chunk_id
                for item in all_chunks
                if item.snapshot_id == snapshot.snapshot_id
                and item.body_source_spans
                and {
                    BoundQuoteableSpanV1(
                        chunk_id=item.chunk_id,
                        block_id=span.block_id,
                        source_start_utf8=span.source_start_utf8,
                        source_end_utf8=span.source_end_utf8,
                        body_start_utf8=span.body_start_utf8,
                        body_end_utf8=span.body_end_utf8,
                    )
                    for span in item.body_source_spans
                }.issubset(allowed_spans)
            )
        scope = SecFilingRetrievalScopeV3(
            snapshot_id=snapshot.snapshot_id,
            snapshot_digest=snapshot.snapshot_digest,
            metadata_id=metadata.metadata_id,
            metadata_digest=metadata.metadata_digest,
            subject_id=metadata.cik,
            document_id=snapshot.document_id,
            accession=metadata.accession,
            form=metadata.form,
            acceptance_time=metadata.acceptance_time,
            structural_document_digest=documents[0].document_digest,
            build_id=build.build_id,
            build_digest=build.build_digest,
        )
        results = []
        for item in queries:
            item_scoped_query = DocumentRetrievalQuery.model_validate(
                {
                    **item.query.model_dump(mode="json"),
                    "source_ids": ("sec-edgar",),
                    "subject_type": "cik",
                    "subject_id": metadata.cik,
                    "document_ids": (snapshot.document_id,),
                    "published_at_lte": item.acceptance_at_lte,
                }
            )
            chunks = repository.retrieve_verified(
                build_id=build_id,
                query=item_scoped_query,
                mode="context_and_body",
                eligible_snapshot_ids=(snapshot.snapshot_id,),
                eligible_chunk_ids=eligible_chunk_ids,
            )
            package = build_document_evidence_package_v3(
                query=item_scoped_query,
                build=build,
                mode="context_and_body",
                evidence=tuple(
                    build_document_evidence_v3(snapshot=snapshot, chunk=chunk)
                    for chunk in chunks
                ),
            )
            routed_query = item.model_copy(update={"query": item_scoped_query})
            results.append(
                build_sec_filing_routing_result_v3(
                    query=routed_query,
                    scope=scope,
                    typed_outcome=typed_outcome,
                    fallback_reason=fallback_reason,
                    package=package,
                    typed_binding=typed_binding,
                )
            )
        return tuple(results)

    @staticmethod
    def _select_outcome(query, outcomes):
        if query.selector is None:
            return None
        matches = tuple(
            item
            for item in outcomes
            if item.parser_profile == query.selector.parser_profile
            and item.parser_version == query.selector.parser_version
            and item.section_key == query.selector.section_key
        )
        if len(matches) != 1:
            raise ValueError("application V3 typed selector is invalid")
        return matches[0]
