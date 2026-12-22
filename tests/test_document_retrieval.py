from datetime import datetime, timezone

import pytest

from stock_mates.retrieval import (
    DocumentRetrievalQuery,
    PolicyDecision,
    build_document_snapshot,
    build_static_registry,
)


def _snapshot(document_id: str, content: str, *, published_at: datetime | None = None):
    policy = build_static_registry().source_policies[0].model_copy(
        update={"storage": PolicyDecision.ALLOWED, "internal_analysis": PolicyDecision.ALLOWED}
    )
    return build_document_snapshot(
        source_id="fixture.sec",
        document_id=document_id,
        source_version_id="v1",
        subject_id="0000999001",
        subject_type="cik",
        published_at=published_at or datetime(2026, 1, 1, tzinfo=timezone.utc),
        captured_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        media_type="text/html",
        content=(
            "<html><body><h2>Item 1A. Risk Factors</h2><p>"
            + content
            + "</p><h2>Item 1B. Unresolved Staff Comments</h2></body></html>"
        ),
        source_policy=policy,
    )


def test_query_normalization_is_order_independent_and_literal() -> None:
    first = DocumentRetrievalQuery(query_text=" Risk  supply  risk ")
    second = DocumentRetrievalQuery(query_text="supply risk")

    assert first.query_text == second.query_text == "risk supply"
    assert first.terms == second.terms == ("risk", "supply")

    with pytest.raises(ValueError):
        DocumentRetrievalQuery(query_text='risk OR "supply"')
