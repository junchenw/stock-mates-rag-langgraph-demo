from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from pydantic import SecretStr

from tests.model_selection import openai_adapter
from tests.model_selection import OPENAI_PROFILE
from tests.support_dense_contracts import OPENAI_PRICING
from stock_mates.llm.embeddings import OpenAIEmbeddingAdapter
from stock_mates.retrieval.dense_contracts import (
    DenseQueryV1, DenseUnavailable, digest, render_document,
    normalized_vector, embedding_totals,
)
from stock_mates.retrieval.dense_index import DenseIndexManifestV1, load_dense_index
from stock_mates.research.contracts import build_narrative_request_context
from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
from tests.product_research_fixtures import seed_filing_source


@pytest.fixture(autouse=True)
def isolate_process_pin(monkeypatch):
    monkeypatch.setattr("stock_mates.retrieval.dense_index._pinned_indexes", {})


def vector(axis=0):
    return [float(i == axis) for i in range(1536)]


def response(request):
    body = json.loads(request.content)
    assert body["encoding_format"] == "float"
    assert body["model"] == "text-embedding-3-small"
    assert body["dimensions"] == 1536
    return httpx.Response(200, json={
        "object": "list", "model": body["model"],
        "data": [{"object": "embedding", "index": i, "embedding": vector()}
                 for i in reversed(range(len(body["input"])))],
        "usage": {"prompt_tokens": 17, "total_tokens": 17},
    })


def adapter(handler=response):
    return openai_adapter(SimpleNamespace(openai_api_key=SecretStr("synthetic-key")),
                                  transport=httpx.MockTransport(handler))


def query(need="n1", objective="Explain quarterly filing content."):
    return DenseQueryV1(request_digest="1" * 64, binding_digest="2" * 64,
                        need_id=need, objective=objective, profile=OPENAI_PROFILE)


def test_real_sdk_alignment_accounting_and_query_binding():
    calls = []
    client = adapter()
    queries = (query(), query("n2", "Explain another objective."))
    output = client.embed_queries(queries, accounting_sink=calls.append)
    for q, v in zip(queries, output):
        v.verify(q)
    with pytest.raises(ValueError, match="identity"):
        output[0].verify(queries[1])
    assert calls[0].provider_attempt_count == 1
    assert embedding_totals(tuple(calls)) == dict(calls=1, attempts=1, input_tokens=17,
                                                 cost_numerator=17, cost_denominator=50)
    client.close()


@pytest.mark.parametrize("kind", ["missing", "duplicate", "dimension", "nan", "zero", "model"])
def test_real_sdk_rejects_bad_responses_and_retains_usage(kind):
    def bad(request):
        data = json.loads(response(request).content)
        if kind == "missing":
            data["data"] = []
        elif kind == "duplicate":
            data["data"] *= 2
        elif kind == "dimension":
            data["data"][0]["embedding"] = [1.0]
        elif kind == "nan":
            data["data"][0]["embedding"][0] = "NaN"
        elif kind == "zero":
            data["data"][0]["embedding"] = [0.0] * 1536
        else:
            data["model"] = "text-embedding-3-large"
        return httpx.Response(200, json=data)
    calls = []
    with pytest.raises(DenseUnavailable):
        adapter(bad).embed_queries((query(),), accounting_sink=calls.append)
    assert len(calls) == 1 and calls[0].provider_attempt_count == 1
    assert calls[0].input_tokens == 17 and calls[0].outcome == "failed"


def test_input_bounds_and_timeout_do_not_retry():
    with pytest.raises(ValueError):
        query(objective="x" * 8192)
    assert query(objective="x" * 8191)
    calls = []
    def timeout(request):
        assert request.extensions["timeout"]["read"] == 60.0
        raise httpx.ReadTimeout("synthetic-secret-must-not-escape")
    with pytest.raises(DenseUnavailable, match="embedding_transport_failed"):
        adapter(timeout).embed_queries((query(),), accounting_sink=calls.append)
    assert calls[0].provider_attempt_count == 1 and calls[0].input_tokens is None
    assert "synthetic-secret" not in calls[0].model_dump_json()


def test_float32_tolerance():
    inside = vector(); inside[0] = 1.000009
    outside = vector(); outside[0] = 1.000011
    assert normalized_vector(inside, 1536)
    with pytest.raises(ValueError):
        normalized_vector(outside, 1536)


def product_fixture(tmp_path, *, symbol="AAPL", cik="0000999001", document_vectors=None, filing_content=None):
    db = create_engine_for_path(tmp_path / "research.sqlite3")
    init_database(db)
    factory = create_session_factory(db)
    session = factory()
    build = seed_filing_source(session, symbol=symbol, cik=cik, filing_content=filing_content)
    from tests.filing_helpers import list_research_filings
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository
    from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
    from stock_mates.retrieval.sec_filing_extraction import extract_sec_filing
    filing = list_research_filings(session, cik=cik, limit=1)[0]
    snapshot = DocumentSnapshotRepository(session).load(filing.snapshot_id)
    metadata = SecPrimaryFilingMetadataV2Repository(session).load(filing.snapshot_id)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    SecFilingExtractionRepository(session).save(manifest, sections)
    session.commit()
    request = build_narrative_request_context(request_id="dense-test", symbol=symbol,
        question="Explain the quarterly filing content.", requested_at="2026-08-18T00:00:00.000000Z")
    kwargs = dict(session=session, sec_lexical_v3_build_id=build.build_id,
                  request_context=request, clock=lambda: datetime(2026, 8, 18, tzinfo=timezone.utc))
    from stock_mates.research.product_engine import _ready_policy_decision
    from stock_mates.research.ranked_corpus import load_ranked_corpus
    root = load_ranked_corpus(
        session=session, build_id=build.build_id, cik=cik,
        cutoff_at=request.requested_at, decision=_ready_policy_decision(),
    )[0]
    _, chunks, _ = ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).load(build.build_id)
    rendered = {c.chunk_id: digest("dense-document-input.v1", render_document(c.context, c.body)) for c in chunks}
    directory = tmp_path / "index"
    directory.mkdir()
    ordered = sorted(root.candidates, key=lambda c: c.chunk_id)
    vectors = [vector() for _ in ordered]
    if document_vectors is not None:
        by_id = {chunk.chunk_id: chunk for chunk in chunks}
        vectors = document_vectors(tuple(render_document(by_id[c.chunk_id].context, by_id[c.chunk_id].body) for c in ordered),
                                   tuple(rendered[c.chunk_id] for c in ordered))
    np.save(directory / "vectors.npy", np.array(vectors, dtype="<f4"), allow_pickle=False)
    manifest = DenseIndexManifestV1(
        build_id=root.build_id, build_digest=root.build_digest, corpus_digest=root.corpus_digest,
        source_scope_digest=root.source_scope_digest,
        documents=tuple((d.snapshot_id, digest("dense-document.v1", d.model_dump(mode="json"))) for d in root.documents),
        entries=tuple(dict(chunk_id=c.chunk_id, candidate_digest=c.candidate_digest,
                           rendered_input_digest=rendered[c.chunk_id]) for c in sorted(root.candidates, key=lambda c:c.chunk_id)),
        matrix_sha256=hashlib.sha256((directory / "vectors.npy").read_bytes()).hexdigest(),profile=OPENAI_PROFILE)
    (directory / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    index = load_dense_index(directory, expected_digest=manifest.index_digest, inventory=root, rendered_digests=rendered)
    return session, kwargs, request, root, directory, index, rendered


def native_binding(root, rendered, numpy_directory):
    """(directory, digest) of a published LanceDB index holding the vectors of a fixture's numpy index."""
    from stock_mates.retrieval.lancedb_index import prepare_lancedb_index, publish_lancedb_manifest
    ids = sorted(c.chunk_id for c in root.candidates)
    vectors = {chunk_id: tuple(row.tolist()) for chunk_id, row in zip(ids, np.load(numpy_directory / "vectors.npy"))}
    directory = numpy_directory.with_name(numpy_directory.name + "-native")
    manifest = prepare_lancedb_index(directory, inventory=root, rendered_digests=rendered,
                                     vectors=vectors, profile=OPENAI_PROFILE)
    publish_lancedb_manifest(directory, manifest)
    return directory, manifest.index_digest


@pytest.mark.parametrize("mutation", ["matrix_hash", "dimensions", "profile", "corpus", "candidate", "rendered", "duplicate", "extra_document", "nonfinite", "zero"])
def test_loader_rejects_unverified_or_incompatible_indexes(tmp_path, mutation):
    session, _, _, root, directory, index, rendered = product_fixture(tmp_path)
    data = index.manifest.model_dump(mode="json")
    if mutation == "matrix_hash":
        (directory / "vectors.npy").write_bytes(b"corrupt")
    elif mutation == "dimensions":
        data["profile"]["dimensions"] = 3072
    elif mutation == "profile":
        data["profile"]["model"] = "text-embedding-3-large"
    elif mutation == "corpus":
        data["corpus_digest"] = "0" * 64
    elif mutation in ("candidate", "rendered"):
        data["entries"][0]["candidate_digest" if mutation == "candidate" else "rendered_input_digest"] = "0" * 64
    elif mutation == "duplicate":
        data["entries"] *= 2
    elif mutation == "extra_document":
        data["documents"].append(["extra", "0" * 64])
    else:
        matrix = np.zeros((len(root.candidates), 1536), dtype="<f4")
        if mutation == "nonfinite":
            matrix[0, 0] = float("inf")
        np.save(directory / "vectors.npy", matrix, allow_pickle=False)
        data["matrix_sha256"] = hashlib.sha256((directory / "vectors.npy").read_bytes()).hexdigest()
    (directory / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    expected = digest("dense-index-manifest.v1", data)
    with pytest.raises(DenseUnavailable):
        load_dense_index(directory, expected_digest=expected, inventory=root, rendered_digests=rendered)
    session.close()


def test_index_is_immutable_and_multiple_digests_may_pin(tmp_path):
    session, _, _, root, directory, index, rendered = product_fixture(tmp_path)
    with pytest.raises(ValueError):
        index._matrix.flags.writeable = True
    from dataclasses import FrozenInstanceError
    with pytest.raises(FrozenInstanceError):
        index.manifest = index.manifest
    same = load_dense_index(
        directory,
        expected_digest=index.manifest.index_digest,
        inventory=root,
        rendered_digests=rendered,
    )
    assert same is index
    matrix = np.array([vector(1) for _ in root.candidates], dtype="<f4")
    other = tmp_path / "index-other"
    other.mkdir()
    np.save(other / "vectors.npy", matrix, allow_pickle=False)
    data = index.manifest.model_dump(mode="json")
    data["matrix_sha256"] = hashlib.sha256((other / "vectors.npy").read_bytes()).hexdigest()
    manifest = DenseIndexManifestV1.model_validate(data)
    (other / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    second = load_dense_index(
        other,
        expected_digest=manifest.index_digest,
        inventory=root,
        rendered_digests=rendered,
    )
    assert second is not index
    assert second.manifest.index_digest != index.manifest.index_digest
    session.close()


def test_partial_batch_failure_returns_no_vectors_and_retains_both_attempts():
    calls, dispatched = [], []
    def fail_second(request):
        dispatched.append(request)
        return response(request) if len(dispatched) == 1 else httpx.Response(503, json={"error": {"message": "synthetic unavailable"}})
    queries = tuple(query(f"need-{i}") for i in range(33))
    with pytest.raises(DenseUnavailable):
        adapter(fail_second).embed_queries(queries, accounting_sink=calls.append)
    assert [len(json.loads(r.content)["input"]) for r in dispatched] == [32, 1]
    assert [r.outcome for r in calls] == ["succeeded", "failed"]
    assert embedding_totals(tuple(calls))["attempts"] == 2
    assert embedding_totals(tuple(calls))["input_tokens"] is None






def test_pricing_is_versioned_and_repeated_calls_remain_distinct():
    from stock_mates.retrieval.dense_contracts import EmbeddingPricingV1
    client = openai_adapter(SimpleNamespace(openai_api_key=SecretStr("synthetic-key")),
        transport=httpx.MockTransport(response), pricing=OPENAI_PRICING.model_copy(update=dict(observed_on="2026-09-09", micro_usd_per_million_tokens=30000)))
    records = []
    client.embed_queries((query(),), accounting_sink=records.append)
    client.embed_queries((query(),), accounting_sink=records.append)
    assert records[0].pricing.observed_on == "2026-09-09"
    assert embedding_totals(tuple(records)) == dict(calls=2, attempts=2, input_tokens=34, cost_numerator=51, cost_denominator=50)
    client.close()
