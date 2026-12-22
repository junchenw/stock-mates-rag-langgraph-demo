from __future__ import annotations

import hashlib
import json
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.document_retrieval_v3 import (
    DocumentEvidenceV3,
    verify_document_evidence_v3,
)
from stock_mates.retrieval.documents import DocumentSourcePolicySnapshot
from stock_mates.retrieval.sec_filing_retrieval_v3 import (
    SecFilingRetrievalScopeV3,
    SelectedEvidenceRoute,
    TypedSectionSelectorV3,
    V3TypedRouteBindingV1,
)


PRODUCT_FUSION_PROFILE_ID = "existing-variant-rrf-k60.v1"


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProductFusionSourceV1(_FrozenModel):
    schema_version: Literal["product-fusion-source.v1"] = "product-fusion-source.v1"
    query: DocumentRetrievalQuery
    routing_digest: str
    source_package_digest: str
    ranked_chunk_ids: tuple[str, ...]


class ProductFusionEvidencePackageV1(_FrozenModel):
    schema_version: Literal["product-fusion-evidence-package.v1"] = (
        "product-fusion-evidence-package.v1"
    )
    profile_id: Literal["existing-variant-rrf-k60.v1"] = PRODUCT_FUSION_PROFILE_ID
    scope: SecFilingRetrievalScopeV3
    selected_route: SelectedEvidenceRoute
    selector: TypedSectionSelectorV3 | None
    typed_binding: V3TypedRouteBindingV1 | None
    source_policy: DocumentSourcePolicySnapshot
    sources: tuple[ProductFusionSourceV1, ...]
    build_id: str
    build_digest: str
    corpus_digest: str
    top_10_chunk_ids: tuple[str, ...]
    top_5_chunk_ids: tuple[str, ...]
    evidence: tuple[DocumentEvidenceV3, ...]
    package_digest: str


def fuse_product_rankings(
    rankings: tuple[tuple[str, ...], ...],
) -> tuple[str, ...]:
    """Fuse ordered top-ten rankings with the pinned exact RRF profile."""

    scores: dict[str, Fraction] = {}
    first_occurrence: dict[str, tuple[int, int, str]] = {}
    for variant_ordinal, ranking in enumerate(rankings):
        seen: set[str] = set()
        for one_based_rank, chunk_id in enumerate(ranking, start=1):
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            scores[chunk_id] = scores.get(chunk_id, Fraction()) + Fraction(
                1, 60 + one_based_rank
            )
            occurrence = (variant_ordinal, one_based_rank, chunk_id)
            first_occurrence[chunk_id] = min(
                first_occurrence.get(chunk_id, occurrence), occurrence
            )
    return tuple(
        sorted(
            scores,
            key=lambda chunk_id: (-scores[chunk_id], first_occurrence[chunk_id]),
        )[:10]
    )


def verify_product_fusion_evidence_package(
    package: ProductFusionEvidencePackageV1,
) -> None:
    if (
        not package.sources
        or len(package.sources) > 8
        or len(set(item.query for item in package.sources)) != len(package.sources)
        or any(item.query.result_limit != 10 for item in package.sources)
        or any(
            len(item.ranked_chunk_ids) > 10
            or len(set(item.ranked_chunk_ids)) != len(item.ranked_chunk_ids)
            for item in package.sources
        )
        or package.scope.build_id != package.build_id
        or package.scope.build_digest != package.build_digest
        or package.top_5_chunk_ids != package.top_10_chunk_ids[:5]
        or len(package.top_10_chunk_ids) > 10
        or len(set(package.top_10_chunk_ids)) != len(package.top_10_chunk_ids)
        or package.top_10_chunk_ids
        != fuse_product_rankings(
            tuple(item.ranked_chunk_ids for item in package.sources)
        )
        or tuple(item.chunk_id for item in package.evidence) != package.top_5_chunk_ids
        or any(item.source_policy != package.source_policy for item in package.evidence)
    ):
        raise ValueError("product_fusion_package_invalid")
    for item in package.evidence:
        verify_document_evidence_v3(item)
    values = package.model_dump(mode="json", exclude={"package_digest"})
    if package.package_digest != _digest("product-fusion-evidence-package.v1", values):
        raise ValueError("product_fusion_package_digest_mismatch")


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        {"domain": domain, "value": value},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
