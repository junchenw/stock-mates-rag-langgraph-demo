"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from stock_mates.data.schemas import CompanyIdentity
from stock_mates.research.contracts import QuestionRoutingInputV1
from stock_mates.retrieval.document_index_v3 import DocumentChunkV3
from stock_mates.retrieval.document_index_v3 import DocumentIndexBuildV3
from stock_mates.retrieval.documents import DocumentSnapshot
from stock_mates.retrieval.sec_primary_filing import SecPrimaryFilingMetadataV2
from stock_mates.retrieval.sec_structural_extraction import SecStructuralDocumentV1
from typing import Literal
import re
from stock_mates.research.whole_filing_coverage import VerifiedFilingSelectorV4
from stock_mates.research.whole_filing_coverage import WholeFilingCoverageCode
from stock_mates.research.whole_filing_coverage import WholeFilingCoverageError
from stock_mates.research.whole_filing_coverage import WholeFilingCoverageInventoryV2
from stock_mates.research.whole_filing_coverage import WholeFilingCoverageInventoryV4
from stock_mates.research.whole_filing_coverage import WholeFilingCoverageInventoryV5
from stock_mates.research.whole_filing_coverage import WholeFilingCoverageInventoryV7
from stock_mates.research.whole_filing_coverage import WholeFilingCoveragePolicySpecV2
from stock_mates.research.whole_filing_coverage import _ASSEMBLED_SELECTION_V2_DOMAIN
from stock_mates.research.whole_filing_coverage import _build_whole_filing_coverage_inventory
from stock_mates.research.whole_filing_coverage import _digest_for_domain
from stock_mates.research.whole_filing_coverage import prospective_whole_filing_coverage_policy_spec_v2


def build_whole_filing_coverage_inventory_for_assembled_engine_v2(
    *,
    routing_input: QuestionRoutingInputV1,
    verified_filing_selector: VerifiedFilingSelectorV4,
    issuer_identity: CompanyIdentity,
    build: DocumentIndexBuildV3,
    build_chunks: tuple[DocumentChunkV3, ...],
    snapshots: tuple[DocumentSnapshot, ...],
    filing_metadata: tuple[SecPrimaryFilingMetadataV2, ...],
    structural_documents: tuple[SecStructuralDocumentV1, ...],
) -> WholeFilingCoverageInventoryV7:
    """Explicit prospective parent builder; historical callers remain on V6."""
    if type(verified_filing_selector) is not VerifiedFilingSelectorV4:
        raise WholeFilingCoverageError(WholeFilingCoverageCode.REQUEST_INVALID)
    selection_digest = _digest_for_domain(
        _ASSEMBLED_SELECTION_V2_DOMAIN,
        {
            "question_digest": routing_input.question_digest,
            "selector": verified_filing_selector.model_dump(mode="json"),
        },
    )
    return _build_whole_filing_coverage_inventory(
        routing_input=routing_input,
        verified_target_form=verified_filing_selector.form,
        verified_filing_selector=verified_filing_selector,
        issuer_identity=issuer_identity,
        build=build,
        build_chunks=build_chunks,
        snapshots=snapshots,
        filing_metadata=filing_metadata,
        structural_documents=structural_documents,
        canonical_workload=None,
        require_routing_identity_match=True,
        coverage_policy_spec_v2=prospective_whole_filing_coverage_policy_spec_v2(),
        assembled_selection_digest=selection_digest,
        assembled_engine_version=2,
    )


def build_whole_filing_coverage_inventory_for_v4_route(
    *,
    routing_input: QuestionRoutingInputV1,
    verified_filing_selector=None,
    verified_filing_form: Literal["10-K", "10-Q"] | None = None,
    verified_route_digest: str,
    issuer_identity: CompanyIdentity,
    build: DocumentIndexBuildV3,
    build_chunks: tuple[DocumentChunkV3, ...],
    snapshots: tuple[DocumentSnapshot, ...],
    filing_metadata: tuple[SecPrimaryFilingMetadataV2, ...],
    structural_documents: tuple[SecStructuralDocumentV1, ...],
    coverage_policy_spec_v2: WholeFilingCoveragePolicySpecV2 | None = None,
    source_database_sha256: str | None = None,
) -> WholeFilingCoverageInventoryV2 | WholeFilingCoverageInventoryV4 | WholeFilingCoverageInventoryV5:
    """Compatibility wrapper preserving historical V4 route provenance."""

    if verified_filing_selector is None:
        if (
            verified_filing_form is None
            or not re.fullmatch(r"[0-9a-f]{64}", verified_route_digest)
        ):
            raise WholeFilingCoverageError(WholeFilingCoverageCode.REQUEST_INVALID)
        return _build_whole_filing_coverage_inventory(
            routing_input=routing_input,
            verified_target_form=verified_filing_form,
            verified_filing_selector=None,
            verified_route_digest=verified_route_digest,
            issuer_identity=issuer_identity,
            build=build,
            build_chunks=build_chunks,
            snapshots=snapshots,
            filing_metadata=filing_metadata,
            structural_documents=structural_documents,
            canonical_workload=None,
            require_routing_identity_match=True,
            coverage_policy_spec_v2=coverage_policy_spec_v2,
            source_database_sha256=source_database_sha256,
        )
    return build_whole_filing_coverage_inventory_for_verified_route(
        routing_input=routing_input,
        verified_filing_selector=verified_filing_selector,
        verified_filing_form=verified_filing_form,
        verified_route_digest=verified_route_digest,
        route_policy_identity="qr-u3-unified-question-route-policy.v5",
        issuer_identity=issuer_identity,
        build=build,
        build_chunks=build_chunks,
        snapshots=snapshots,
        filing_metadata=filing_metadata,
        structural_documents=structural_documents,
        coverage_policy_spec_v2=coverage_policy_spec_v2,
        source_database_sha256=source_database_sha256,
    )


def build_whole_filing_coverage_inventory_for_verified_route(
    *,
    routing_input: QuestionRoutingInputV1,
    verified_filing_selector=None,
    verified_filing_form: Literal["10-K", "10-Q"] | None = None,
    verified_route_digest: str,
    route_policy_identity: Literal[
        "qr-u3-unified-question-route-policy.v5",
        "qr-u3-unified-question-route-policy.v6",
    ],
    issuer_identity: CompanyIdentity,
    build: DocumentIndexBuildV3,
    build_chunks: tuple[DocumentChunkV3, ...],
    snapshots: tuple[DocumentSnapshot, ...],
    filing_metadata: tuple[SecPrimaryFilingMetadataV2, ...],
    structural_documents: tuple[SecStructuralDocumentV1, ...],
    coverage_policy_spec_v2: WholeFilingCoveragePolicySpecV2 | None = None,
    source_database_sha256: str | None = None,
) -> WholeFilingCoverageInventoryV2 | WholeFilingCoverageInventoryV4 | WholeFilingCoverageInventoryV5:
    if route_policy_identity not in {
        "qr-u3-unified-question-route-policy.v5",
        "qr-u3-unified-question-route-policy.v6",
    }:
        raise WholeFilingCoverageError(WholeFilingCoverageCode.REQUEST_INVALID)
    if (
        verified_filing_selector is None
        or verified_filing_form is not None
        or not re.fullmatch(r"[0-9a-f]{64}", verified_route_digest)
    ):
        raise WholeFilingCoverageError(WholeFilingCoverageCode.REQUEST_INVALID)
    return _build_whole_filing_coverage_inventory(
        routing_input=routing_input,
        verified_target_form=verified_filing_selector.form,
        verified_filing_selector=verified_filing_selector,
        verified_route_digest=verified_route_digest,
        verified_route_policy_identity=route_policy_identity,
        issuer_identity=issuer_identity,
        build=build,
        build_chunks=build_chunks,
        snapshots=snapshots,
        filing_metadata=filing_metadata,
        structural_documents=structural_documents,
        canonical_workload=None,
        require_routing_identity_match=True,
        coverage_policy_spec_v2=coverage_policy_spec_v2,
        source_database_sha256=source_database_sha256,
    )
