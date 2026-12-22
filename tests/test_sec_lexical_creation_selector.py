from __future__ import annotations

import pytest

from stock_mates.config import Settings


def test_creation_configuration_has_no_retired_v2_version_selector() -> None:
    assert "sec_lexical_evidence_version" not in Settings.model_fields


def test_application_v3_retrieval_requires_exact_persisted_build(tmp_path) -> None:
    from datetime import date

    import pytest

    from stock_mates.retrieval import DocumentRetrievalQuery
    from stock_mates.sec_lexical_materialization import materialize_sec_lexical_evidence
    from stock_mates.storage.application_document_index_v3 import (
        ApplicationDocumentIndexV3Repository,
    )
    from stock_mates.storage.db import (
        create_engine_for_path,
        create_session_factory,
        init_database,
    )
    from tests.sec_filing_chunk_fixtures import _persist_filing_chunks

    engine = create_engine_for_path(tmp_path / "application-v3-retrieval.db")
    init_database(engine)
    session = create_session_factory(engine)()
    _filing, snapshot, _metadata, _chunks = _persist_filing_chunks(
        session,
        form_type="10-K",
        accession="0000999001-26-000199",
        document_name="selector.htm",
        content="<h1>Annual risks</h1><p>Supply chain risks increased.</p>",
        filing_date=date(2026, 1, 2),
    )
    session.commit()
    materialization = materialize_sec_lexical_evidence(
        session, forms=frozenset({"10-K"})
    )
    repository = ApplicationDocumentIndexV3Repository(
        session.connection().connection.driver_connection
    )

    chunks = repository.retrieve(
        build_id=materialization.build_id,
        query=DocumentRetrievalQuery(query_text="supply chain", result_limit=3),
        mode="context_and_body",
        eligible_snapshot_ids=(snapshot.snapshot_id,),
    )

    assert [item.body for item in chunks] == ["Supply chain risks increased."]
    with pytest.raises(ValueError, match="build not found"):
        repository.retrieve(
            build_id="0" * 64,
            query=DocumentRetrievalQuery(query_text="supply chain", result_limit=3),
            mode="context_and_body",
            eligible_snapshot_ids=(snapshot.snapshot_id,),
        )
    session.close()
    engine.dispose()


