"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from stock_mates.retrieval.document_retrieval_v3 import DocumentEvidenceV3
from stock_mates.retrieval.document_retrieval_v3 import verify_document_evidence_v3
from tests.support_sec_filing_retrieval_v3 import SecFilingRoutingResultV3
from tests.support_sec_filing_retrieval_v3 import verify_sec_filing_routing_result_v3
from stock_mates.retrieval.product_fusion_v3 import PRODUCT_FUSION_PROFILE_ID
from stock_mates.retrieval.product_fusion_v3 import ProductFusionEvidencePackageV1
from stock_mates.retrieval.product_fusion_v3 import ProductFusionSourceV1
from stock_mates.retrieval.product_fusion_v3 import _digest
from stock_mates.retrieval.product_fusion_v3 import fuse_product_rankings
from stock_mates.retrieval.product_fusion_v3 import verify_product_fusion_evidence_package


def build_product_fusion_evidence_package(
    routes: tuple[SecFilingRoutingResultV3, ...],
) -> ProductFusionEvidencePackageV1:
    if not routes or len(routes) > 8:
        raise ValueError("product_fusion_variant_inventory_invalid")
    for route in routes:
        verify_sec_filing_routing_result_v3(route)
    first = routes[0]
    invariant = (
        first.scope,
        first.selected_route,
        first.query.selector,
        first.typed_binding,
        first.package.build_id,
        first.package.build_digest,
        first.package.corpus_digest,
        first.package.retrieval_mode,
        first.package.retrieval_profile,
        first.package.retrieval_profile_digest,
    )
    if any(
        (
            route.scope,
            route.selected_route,
            route.query.selector,
            route.typed_binding,
            route.package.build_id,
            route.package.build_digest,
            route.package.corpus_digest,
            route.package.retrieval_mode,
            route.package.retrieval_profile,
            route.package.retrieval_profile_digest,
        )
        != invariant
        for route in routes[1:]
    ):
        raise ValueError("product_fusion_scope_mismatch")
    queries = tuple(route.query.query for route in routes)
    if any(query.result_limit != 10 for query in queries) or len(set(queries)) != len(
        queries
    ):
        raise ValueError("product_fusion_query_inventory_invalid")
    evidence_by_chunk: dict[str, DocumentEvidenceV3] = {}
    policies = set()
    rankings = []
    for route in routes:
        ranking = tuple(item.chunk_id for item in route.package.evidence)
        if len(ranking) > 10 or len(set(ranking)) != len(ranking):
            raise ValueError("product_fusion_source_ranking_invalid")
        rankings.append(ranking)
        for item in route.package.evidence:
            verify_document_evidence_v3(item)
            policies.add(item.source_policy)
            existing = evidence_by_chunk.get(item.chunk_id)
            if existing is not None and existing != item:
                raise ValueError("product_fusion_chunk_identity_mismatch")
            evidence_by_chunk[item.chunk_id] = item
    if len(policies) != 1:
        raise ValueError("product_fusion_policy_scope_mismatch")
    top_10 = fuse_product_rankings(tuple(rankings))
    top_5 = top_10[:5]
    values = {
        "schema_version": "product-fusion-evidence-package.v1",
        "profile_id": PRODUCT_FUSION_PROFILE_ID,
        "scope": first.scope.model_dump(mode="json"),
        "selected_route": first.selected_route.value,
        "selector": (
            first.query.selector.model_dump(mode="json")
            if first.query.selector is not None
            else None
        ),
        "typed_binding": (
            first.typed_binding.model_dump(mode="json")
            if first.typed_binding is not None
            else None
        ),
        "source_policy": next(iter(policies)).model_dump(mode="json"),
        "sources": [
            ProductFusionSourceV1(
                query=route.query.query,
                routing_digest=route.routing_digest,
                source_package_digest=route.package.package_digest,
                ranked_chunk_ids=tuple(
                    item.chunk_id for item in route.package.evidence
                ),
            ).model_dump(mode="json")
            for route in routes
        ],
        "build_id": first.package.build_id,
        "build_digest": first.package.build_digest,
        "corpus_digest": first.package.corpus_digest,
        "top_10_chunk_ids": top_10,
        "top_5_chunk_ids": top_5,
        "evidence": [evidence_by_chunk[item].model_dump(mode="json") for item in top_5],
    }
    package = ProductFusionEvidencePackageV1(
        **values,
        package_digest=_digest("product-fusion-evidence-package.v1", values),
    )
    verify_product_fusion_evidence_package(package)
    return package
