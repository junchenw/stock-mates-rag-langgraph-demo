from __future__ import annotations

from datetime import date

import pytest

from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.document_retrieval_v3 import (
    DocumentEvidencePackageV3,
    DocumentEvidenceV3,
    _digest as _document_digest,
)
from stock_mates.retrieval.sec_filing_retrieval_v3 import TypedSectionSelectorV3
from tests.support_sec_filing_retrieval_v3 import (
    SecFilingRetrievalMode,
    SecFilingRetrievalQueryV3,
    SecFilingRoutingResultV3,
    _digest as _routing_digest,
)
from stock_mates.retrieval.sec_item_1a import (
    SEC_ITEM_1A_PARSER_VERSION,
    SEC_ITEM_1A_PROFILE_ID,
)
from stock_mates.sec_lexical_materialization import materialize_sec_lexical_evidence
from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
from tests.sec_filing_retrieval_v3_repository import ApplicationSecFilingRetrievalV3Repository
from tests.sec_filing_chunk_fixtures import _persist_filing_chunks


def _replace_evidence(evidence, **updates):
    values = evidence.model_dump(mode="json", exclude={"evidence_id"})
    values.update(updates)
    return DocumentEvidenceV3(
        **values,
        evidence_id=_document_digest("document-evidence.v3", values),
    )


def _replace_package(package, **updates):
    values = package.model_dump(mode="json", exclude={"package_digest"})
    values.update(updates)
    return DocumentEvidencePackageV3(
        **values,
        package_digest=_document_digest("document-evidence-package.v3", values),
    )


def _replace_route(route, **updates):
    values = route.model_dump(mode="json", exclude={"routing_digest"})
    values.update(updates)
    return SecFilingRoutingResultV3(
        **values,
        routing_digest=_routing_digest("sec-filing-routing-result.v3", values),
    )


@pytest.fixture
def fusion_routes(tmp_path):
    engine = create_engine_for_path(tmp_path / "fusion-invariants.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="10-K",
        accession="0000999001-26-000402",
        document_name="fusion-invariants.htm",
        content=(
            "<h1>Item 1A Risk Factors</h1>"
            "<p>Supply chain disruption is a material risk factor.</p>"
            "<p>Supplier concentration is another material risk.</p>"
            "<h1>Item 1B Other</h1>"
        ),
        filing_date=date(2026, 4, 8),
    )
    session.commit()
    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"10-K"})
    )
    session.commit()
    selector = TypedSectionSelectorV3(
        parser_profile=SEC_ITEM_1A_PROFILE_ID,
        parser_version=SEC_ITEM_1A_PARSER_VERSION,
        section_key="item_1a",
    )
    repository = ApplicationSecFilingRetrievalV3Repository(session)

    def retrieve(*, generic=False):
        return repository.retrieve_batch(
            build_id=materialization.build_id,
            queries=(
                SecFilingRetrievalQueryV3(
                    snapshot_id=snapshot.snapshot_id,
                    acceptance_at_lte=metadata.acceptance_time,
                    mode=(
                        SecFilingRetrievalMode.GENERIC_ONLY
                        if generic
                        else SecFilingRetrievalMode.VERIFIED_THEN_GENERIC
                    ),
                    selector=None if generic else selector,
                    query=DocumentRetrievalQuery(
                        query_text=(
                            "generic business operations"
                            if generic
                            else "supply chain disruption"
                        ),
                        result_limit=10,
                    ),
                ),
                *(() if generic else (
                    SecFilingRetrievalQueryV3(
                        snapshot_id=snapshot.snapshot_id,
                        acceptance_at_lte=metadata.acceptance_time,
                        mode=SecFilingRetrievalMode.VERIFIED_THEN_GENERIC,
                        selector=selector,
                        query=DocumentRetrievalQuery(
                            query_text="supplier concentration",
                            result_limit=10,
                        ),
                    ),
                )),
            ),
        )

    yield retrieve
    session.close()
    engine.dispose()


def test_product_rrf_uses_exact_one_based_scores_and_complete_tie_break() -> None:
    from stock_mates.retrieval.product_fusion_v3 import fuse_product_rankings

    assert fuse_product_rankings(
        (
            ("b", "a", "b"),
            ("a", "c"),
            ("c", "b"),
        )
    ) == ("b", "a", "c")


def test_product_rrf_top_five_is_exact_prefix_of_canonical_top_ten() -> None:
    from stock_mates.retrieval.product_fusion_v3 import fuse_product_rankings

    rankings = tuple(
        tuple(f"chunk-{variant}-{rank}" for rank in range(10))
        for variant in range(2)
    )
    fused = fuse_product_rankings(rankings)

    assert len(fused) == 10
    assert fused[:5] == tuple(fused[index] for index in range(5))


def test_fusion_rejects_invalid_variant_inventory(fusion_routes) -> None:
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    routes = fusion_routes()
    with pytest.raises(ValueError, match="^product_fusion_variant_inventory_invalid$"):
        build_product_fusion_evidence_package(routes * 5)


def test_fusion_rejects_inconsistent_scope(fusion_routes) -> None:
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    routes = fusion_routes()
    generic_route, = fusion_routes(generic=True)
    with pytest.raises(ValueError, match="^product_fusion_scope_mismatch$"):
        build_product_fusion_evidence_package((routes[0], generic_route))


def test_fusion_rejects_duplicate_query_inventory(fusion_routes) -> None:
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    route = fusion_routes()[0]
    with pytest.raises(ValueError, match="^product_fusion_query_inventory_invalid$"):
        build_product_fusion_evidence_package((route, route))


def test_fusion_rejects_duplicate_source_ranking(fusion_routes) -> None:
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    route = fusion_routes()[0]
    evidence = route.package.evidence
    package = _replace_package(
        route.package,
        evidence=[item.model_dump(mode="json") for item in (*evidence, evidence[0])],
    )
    route = _replace_route(route, package=package.model_dump(mode="json"))
    with pytest.raises(ValueError, match="^product_fusion_source_ranking_invalid$"):
        build_product_fusion_evidence_package((route,))


def test_fusion_rejects_conflicting_chunk_identity(fusion_routes) -> None:
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    first, second = fusion_routes()
    original = second.package.evidence[0]
    context = original.retrieval_context + " Conflicting context."
    changed = _replace_evidence(
        original,
        retrieval_context=context,
        retrieval_context_digest=_document_digest(
            "document-chunk-context.v3", context
        ),
    )
    package = _replace_package(
        second.package,
        evidence=[
            changed.model_dump(mode="json"),
            *[item.model_dump(mode="json") for item in second.package.evidence[1:]],
        ],
    )
    second = _replace_route(second, package=package.model_dump(mode="json"))
    with pytest.raises(ValueError, match="^product_fusion_chunk_identity_mismatch$"):
        build_product_fusion_evidence_package((first, second))


def test_fusion_rejects_mixed_source_policy_scope(fusion_routes) -> None:
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    route = fusion_routes()[0]
    original = route.package.evidence[0]
    policy = original.source_policy.model_copy(update={"policy_id": "sec-edgar-alt"})
    citation = original.citation.model_copy(update={"source_policy": policy})
    changed = _replace_evidence(
        original,
        chunk_id=original.chunk_id + "-alternate-policy",
        source_policy=policy.model_dump(mode="json"),
        citation=citation.model_dump(mode="json"),
    )
    package = _replace_package(
        route.package,
        evidence=[
            original.model_dump(mode="json"),
            changed.model_dump(mode="json"),
        ],
    )
    binding = route.typed_binding.model_copy(
        update={
            "quoteable_spans": (
                *route.typed_binding.quoteable_spans,
                *tuple(
                    item.model_copy(update={"chunk_id": changed.chunk_id})
                    for item in route.typed_binding.quoteable_spans
                    if item.chunk_id == original.chunk_id
                ),
            )
        }
    )
    route = _replace_route(
        route,
        package=package.model_dump(mode="json"),
        typed_binding=binding.model_dump(mode="json"),
    )
    with pytest.raises(ValueError, match="^product_fusion_policy_scope_mismatch$"):
        build_product_fusion_evidence_package((route,))


def test_fusion_rejects_invalid_package_and_digest(fusion_routes) -> None:
    from stock_mates.retrieval.product_fusion_v3 import verify_product_fusion_evidence_package
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    package = build_product_fusion_evidence_package(fusion_routes())
    with pytest.raises(ValueError, match="^product_fusion_package_invalid$"):
        verify_product_fusion_evidence_package(
            package.model_copy(update={"top_5_chunk_ids": ()})
        )
    with pytest.raises(ValueError, match="^product_fusion_package_digest_mismatch$"):
        verify_product_fusion_evidence_package(
            package.model_copy(update={"package_digest": "0" * 64})
        )


def test_fusion_package_verifies_and_rejects_tampering(tmp_path) -> None:
    from stock_mates.retrieval.product_fusion_v3 import verify_product_fusion_evidence_package
    from tests.support_product_fusion_v3 import build_product_fusion_evidence_package

    engine = create_engine_for_path(tmp_path / "fusion-package.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="10-K",
        accession="0000999001-26-000401",
        document_name="fusion-package.htm",
        content=(
            "<h1>Item 1A Risk Factors</h1>"
            "<p>Supply chain disruption is a material risk factor.</p>"
            "<p>Supplier concentration is another material risk.</p>"
            "<h1>Item 1B Other</h1>"
        ),
        filing_date=date(2026, 4, 8),
    )
    session.commit()
    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"10-K"})
    )
    session.commit()
    selector = TypedSectionSelectorV3(
        parser_profile=SEC_ITEM_1A_PROFILE_ID,
        parser_version=SEC_ITEM_1A_PARSER_VERSION,
        section_key="item_1a",
    )
    routes = ApplicationSecFilingRetrievalV3Repository(session).retrieve_batch(
        build_id=materialization.build_id,
        queries=tuple(
            SecFilingRetrievalQueryV3(
                snapshot_id=snapshot.snapshot_id,
                acceptance_at_lte=metadata.acceptance_time,
                mode=SecFilingRetrievalMode.VERIFIED_THEN_GENERIC,
                selector=selector,
                query=DocumentRetrievalQuery(query_text=query, result_limit=10),
            )
            for query in ("supply chain disruption", "supplier concentration")
        ),
    )

    package = build_product_fusion_evidence_package(routes)
    verify_product_fusion_evidence_package(package)
    assert package.top_5_chunk_ids == package.top_10_chunk_ids[:5]

    tampered_values = package.model_dump(mode="json", exclude={"package_digest"})
    tampered_values["top_10_chunk_ids"] = []
    tampered_values["top_5_chunk_ids"] = []
    tampered_values["evidence"] = []
    from stock_mates.retrieval.product_fusion_v3 import (
        ProductFusionEvidencePackageV1,
        _digest,
    )

    tampered = ProductFusionEvidencePackageV1(
        **tampered_values,
        package_digest=_digest("product-fusion-evidence-package.v1", tampered_values),
    )
    with pytest.raises(ValueError, match="package_invalid"):
        verify_product_fusion_evidence_package(tampered)
    session.close()
    engine.dispose()
