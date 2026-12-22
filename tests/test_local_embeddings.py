"""Local Qwen3 embeddings via an owner-run llama-server (#1121): adapter, profile, binding."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import httpx
import pytest

from tests.model_selection import OPENAI_PROFILE
from tests.support_dense_contracts import OPENAI_PRICING
from tests.model_selection import OPENAI_EMBEDDING, QWEN, QWEN3_PROFILE, VOYAGE, VOYAGE_PROFILE, models, pool_configuration
from stock_mates.llm import embeddings
from stock_mates.config import ModelNotSelected
from stock_mates.llm.embeddings import LocalEmbeddingAdapter, OpenAIEmbeddingAdapter
from stock_mates.retrieval import local_fingerprints
from stock_mates.retrieval.document_index_v3 import DEFAULT_BODY_UTF8_BYTES, DEFAULT_CONTEXT_UTF8_BYTES
from stock_mates.retrieval.local_fingerprints import CHUNK_PROBE_MIN_TOKENS, CHUNK_PROBE_TEXT
from stock_mates.retrieval.dense_contracts import (
    LOCAL_PRICINGS, LOCAL_PROFILES, MAX_INPUT_BYTES, DenseQueryV1,
    DenseQueryV2, DenseUnavailable, EmbeddingPricingV1, settings_embedding, context_tokens, dense_query,
    input_token_ceiling, load_dense_query, query_token_bound, profile_for_model, profile_for_pricing, render_query, wire_document,
)
from stock_mates.retrieval.lancedb_contracts import LanceDBIndexManifestV1, LanceDBIndexManifestV3
from stock_mates.retrieval.lancedb_index import _schema

GGUF = b"synthetic gguf bytes"
VOYAGE_QUERY = "Represent the query for retrieving supporting documents: "
VOYAGE_DOCUMENT = "Represent the document for retrieval: "


def server_for(tmp_path, monkeypatch, profile):
    """A synthetic model file that hashes as the approved weights, and a fake llama-server."""
    path = tmp_path / "models" / f"{profile.model}.gguf"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(GGUF)
    approved = {p.model: p.weights_sha256 for p in LOCAL_PROFILES}
    monkeypatch.setattr(embeddings, "_file_sha256", lambda file: (
        approved[file.stem] if file.read_bytes() == GGUF else hashlib.sha256(file.read_bytes()).hexdigest()))
    base = profile
    specials = ["<|endoftext|>"] if profile.end_of_text == "server-appended.v1" else ["<s>"] * profile.special_tokens
    fingerprint = list(local_fingerprints.FINGERPRINTS[base.model])
    server = SimpleNamespace(requests=[], props={"model_path": str(path), "build_info": "b9999-synthetic",
                                                 "default_generation_settings": {"n_ctx": context_tokens(profile)}},
                             dimensions=profile.dimensions, specials=specials, status=200,
                             fingerprint=fingerprint + [0.0] * (profile.dimensions - len(fingerprint)),
                             triples_aligned=True, max_input_bytes=None, short_tokens=False, reject_status=500)
    # Sanity triples: each query and its passage share a direction, distractors have their own.
    triple_slots = {}
    for i, (question, passage, distractor) in enumerate(local_fingerprints.SANITY_TRIPLES):
        triple_slots[render_query(profile, question)] = 300 + i
        triple_slots[wire_document(profile, passage)] = 300 + i
        triple_slots[wire_document(profile, distractor)] = 400 + i

    def vector(text, k):
        probe = wire_document(profile, local_fingerprints.FINGERPRINT_PROBE)
        if text == probe:
            return ([3.0 * v for v in server.fingerprint] + [0.0] * server.dimensions)[:server.dimensions]
        slot = triple_slots.get(text, k % server.dimensions)
        if not server.triples_aligned and slot in range(300, 310) and text.startswith(
                wire_document(profile, "x")[:-1]) and text not in {render_query(profile, t[0])
                                                                     for t in local_fingerprints.SANITY_TRIPLES}:
            slot += 200  # passages drift away from their queries
        return [float(i == slot) * 3.0 for i in range(server.dimensions)]

    def respond(request):
        server.requests.append(request)
        if request.url.path == "/props":
            return httpx.Response(200, json=server.props)
        body = json.loads(request.content)
        if request.url.path == "/tokenize":
            long_input = len(body["content"]) >= 1000 and not server.short_tokens  # digits: one token per byte
            pieces = (["0"] * len(body["content"]) if long_input else ["Stock", "probe"]) + (
                server.specials if body["add_special"] else [])
            return httpx.Response(200, json={"tokens": [{"id": i, "piece": p} for i, p in enumerate(pieces)]})
        if server.max_input_bytes and any(len(text.encode()) > server.max_input_bytes for text in body["input"]):
            return httpx.Response(server.reject_status, json={"error": "input is too large to process"})  # a too-small ubatch
        return httpx.Response(server.status, json={
            "model": "m", "object": "list", "usage": {"prompt_tokens": 7, "total_tokens": 7},
            "data": [{"index": k, "embedding": vector(text, k)}
                     for k, text in reversed(list(enumerate(body["input"])))]})

    settings = SimpleNamespace(local_embedding_url="http://127.0.0.1:8091",
                               local_embedding_model_path=f"models/{base.model}.gguf", external_artifacts_root=tmp_path)

    def make(**overrides):
        return LocalEmbeddingAdapter(SimpleNamespace(**{**vars(settings), **overrides}),
                                     transport=httpx.MockTransport(respond), profile=profile,
                                     pricing=LOCAL_PRICINGS[base.model])
    return SimpleNamespace(make=make, server=server, profile=profile, path=path, settings=settings,
                           transport=lambda: httpx.MockTransport(respond))


@pytest.fixture(params=["qwen3", "voyage"])
def local(tmp_path, monkeypatch, request):
    return server_for(tmp_path, monkeypatch, {"qwen3": QWEN3_PROFILE, "voyage": VOYAGE_PROFILE}[request.param])


@pytest.fixture
def qwen3(tmp_path, monkeypatch):
    return server_for(tmp_path, monkeypatch, QWEN3_PROFILE)


@pytest.fixture
def voyage(tmp_path, monkeypatch):
    return server_for(tmp_path, monkeypatch, VOYAGE_PROFILE)


def query(profile, objective="Revenue drivers"):
    return dense_query(profile=profile, request_digest="a" * 64, binding_digest="b" * 64,
                       need_id="topic-1", objective=objective)


def sent(server):
    return json.loads(server.requests[-1].content)["input"]


def test_openai_profile_query_and_request_unchanged():
    # Values computed on origin/main 93fb874a before #1121.
    assert OPENAI_PROFILE.profile_digest == "34068e21cad3cff6481ba2efc86c4420d2aa3a7476fd36cee158eb081c4aef73"
    assert type(query(OPENAI_PROFILE)) is DenseQueryV1
    assert DenseQueryV1(request_digest="a" * 64, binding_digest="b" * 64, need_id="n",
                        objective="x", profile=OPENAI_PROFILE).query_digest == "a96038374e6d0d1056704884c7859f5610948d1036113ea56aff629316bcc886"
    assert render_query(OPENAI_PROFILE, "Revenue drivers") == "Revenue drivers"
    assert render_query(OPENAI_PROFILE, "e\u0301") == "e\u0301"  # no normalization on the OpenAI wire
    assert input_token_ceiling(OPENAI_PROFILE, "e\u0301 chunk") == len("e\u0301 chunk".encode())
    assert query_token_bound(OPENAI_PROFILE, 512) == 512
    assert profile_for_pricing(OPENAI_PRICING) == OPENAI_PROFILE


def test_local_profiles_identity_and_query_round_trip():
    assert LOCAL_PROFILES == (VOYAGE_PROFILE, QWEN3_PROFILE)
    assert (VOYAGE_PROFILE.dimensions, QWEN3_PROFILE.dimensions) == (2048, 2560)
    assert (VOYAGE_PROFILE.pooling, VOYAGE_PROFILE.end_of_text, VOYAGE_PROFILE.input_normalization) == (
        "mean.v1", "none.v1", "nfc.v1")
    assert (QWEN3_PROFILE.pooling, QWEN3_PROFILE.end_of_text, QWEN3_PROFILE.input_normalization,
            QWEN3_PROFILE.special_tokens) == ("last-token.v1", "server-appended.v1", "none.v1", 1)
    assert VOYAGE_PROFILE.weights_sha256 == "c6ed6cc898d50ae1a4492809affadc6c0d023f8ac05c07a37abe20c563152560"
    # The widened schema re-identifies Qwen3 (#1121 decision C); pinned so it never drifts silently.
    assert QWEN3_PROFILE.profile_digest == QWEN3_DIGEST
    assert len({p.profile_digest for p in (*LOCAL_PROFILES, OPENAI_PROFILE)}) == 3
    for profile in LOCAL_PROFILES:
        local_query = query(profile)
        assert type(local_query) is DenseQueryV2
        assert load_dense_query(local_query.model_dump(mode="json")) == local_query
        assert local_query.query_digest != query(OPENAI_PROFILE).query_digest
        assert profile_for_pricing(LOCAL_PRICINGS[profile.model]) == profile_for_model(profile.model) == profile
    assert render_query(QWEN3_PROFILE, "Revenue drivers").endswith("\nQuery:Revenue drivers")
    assert render_query(VOYAGE_PROFILE, "Revenue drivers") == VOYAGE_QUERY + "Revenue drivers"
    assert wire_document(VOYAGE_PROFILE, "ctx\n\nbody") == VOYAGE_DOCUMENT + "ctx\n\nbody"
    assert wire_document(QWEN3_PROFILE, "ctx\n\nbody") == "ctx\n\nbody"
    # One catalog keyed by the provider-qualified model id; there is no default (#1123).
    chosen = lambda value: settings_embedding(SimpleNamespace(embedding_model=value))
    assert chosen(OPENAI_EMBEDDING) == (OPENAI_PROFILE, OPENAI_PRICING)
    assert chosen(VOYAGE) == (VOYAGE_PROFILE, LOCAL_PRICINGS[VOYAGE_PROFILE.model])
    assert chosen(QWEN) == (QWEN3_PROFILE, LOCAL_PRICINGS[QWEN3_PROFILE.model])
    for value in (None, "ollama/x", "local/qwen3-embedding-8b", "local/pplx-embed-4b", "voyage-4-nano", "openai/voyage-4-nano"):
        with pytest.raises(ModelNotSelected):
            chosen(value)
    with pytest.raises(ValueError, match="dense_operation_spec_invalid"):
        profile_for_pricing(OPENAI_PRICING.model_copy(update=dict(model="other-model")))
    with pytest.raises(ValueError, match="dense_operation_spec_invalid"):
        profile_for_pricing(LOCAL_PRICINGS[QWEN3_PROFILE.model].model_copy(update={"source": "elsewhere"}))


def test_wire_bounds_cover_prefix_and_nfc_growth():
    exact = "x" * MAX_INPUT_BYTES
    assert wire_document(VOYAGE_PROFILE, exact) == VOYAGE_DOCUMENT + exact  # a full chunk still fits
    assert wire_document(VOYAGE_PROFILE, "e\u0301") == VOYAGE_DOCUMENT + "\u00e9"
    assert wire_document(QWEN3_PROFILE, "e\u0301") == "e\u0301"
    for profile in LOCAL_PROFILES:
        with pytest.raises(ValueError, match="embedding_input_invalid"):
            wire_document(profile, exact + "x")  # the base chunk bound is unchanged
        # The dispatch ceiling is the wire bytes plus added tokens, and the server context holds it.
        assert input_token_ceiling(profile, exact) == len(wire_document(profile, exact).encode()) + (
            profile.special_tokens) <= context_tokens(profile)
    # U+FB2C is 3 UTF-8 bytes and NFC-decomposes to 6: a full chunk of it outgrows the wire bound.
    grown = "\ufb2c" * (MAX_INPUT_BYTES // 3)
    with pytest.raises(ValueError, match="embedding_input_invalid"):
        wire_document(VOYAGE_PROFILE, grown)
    assert wire_document(QWEN3_PROFILE, grown) == grown
    # A short input that grows under NFC is counted at its grown size, not a fixed allowance.
    short = "\ufb2c" * 1000
    assert input_token_ceiling(VOYAGE_PROFILE, short) == len(VOYAGE_DOCUMENT) + 6000
    assert context_tokens(QWEN3_PROFILE) <= 8448 < context_tokens(VOYAGE_PROFILE) <= 8704  # documented server flags


def test_lancedb_schema_and_manifest_bind_the_profile():
    assert _schema(OPENAI_PROFILE.dimensions).field("vector").type.list_size == 1536
    assert _schema(VOYAGE_PROFILE.dimensions).field("vector").type.list_size == 2048
    values = dict(table_version=1, build_id="b", build_digest="d", corpus_digest="c",
                  source_scope_digest="s", documents=(), entries=(), content_digest="0" * 64)
    for profile in LOCAL_PROFILES:
        assert LanceDBIndexManifestV3(**values, profile=profile).profile == profile
    unapproved = QWEN3_PROFILE.model_copy(update={"model": "qwen3-embedding-8b-q8_0", "dimensions": 4096})
    for manifest_type, profile in ((LanceDBIndexManifestV1, VOYAGE_PROFILE), (LanceDBIndexManifestV3, unapproved),
                                   (LanceDBIndexManifestV3, None)):
        with pytest.raises(ValueError):
            manifest_type(**values, **({"profile": profile} if profile else {}))


def test_adapter_preflight_request_and_response_mapping(local):
    adapter = local.make()
    assert adapter.runtime_build == "b9999-synthetic"
    assert [r.url.path for r in local.server.requests] == [
        "/props", "/tokenize", "/tokenize", "/v1/embeddings", "/tokenize", "/v1/embeddings"]
    records = []
    vectors = adapter.embed_queries((query(local.profile), query(local.profile, "Risk factors")),
                                    accounting_sink=records.append)
    request = local.server.requests[-1]
    assert str(request.url) == "http://127.0.0.1:8091/v1/embeddings"
    body = json.loads(request.content)
    assert body["model"] == local.profile.model and body["encoding_format"] == "float"
    assert body["input"] == [render_query(local.profile, "Revenue drivers"), render_query(local.profile, "Risk factors")]
    assert [v.values.index(1.0) for v in vectors] == [0, 1]  # response order restored, re-normalized
    (record,) = records
    assert (record.outcome, record.input_tokens, record.provider_attempt_count, record.profile_digest,
            record.cost_micro_usd) == ("succeeded", 7, 1, local.profile.profile_digest, 0)
    with pytest.raises(ValueError, match="embedding_profile_unsupported"):
        adapter.embed_queries((query(OPENAI_PROFILE),), accounting_sink=records.append)
    other = next(p for p in LOCAL_PROFILES if p.model != local.profile.model)
    with pytest.raises(ValueError, match="embedding_profile_unsupported"):
        adapter.embed_queries((query(other),), accounting_sink=records.append)


def test_adapter_renders_documents_per_profile(qwen3, voyage):
    for local, expected in ((qwen3, ["e\u0301 chunk"]), (voyage, [VOYAGE_DOCUMENT + "\u00e9 chunk"])):
        local.make().embed(("e\u0301 chunk",), operation_id="op", input_digests=("d",), accounting_sink=lambda r: None)
        assert sent(local.server) == expected
    voyage.make().embed_queries((query(voyage.profile, "e\u0301"),), accounting_sink=lambda r: None)
    assert sent(voyage.server) == [VOYAGE_QUERY + "\u00e9"]


@pytest.mark.parametrize("url", ["http://localhost:8091", "http://10.0.0.2:8091", "https://127.0.0.1:8091",
                                 "http://127.0.0.1", "http://user@127.0.0.1:8091", "http://127.0.0.1:8091/v1",
                                 "http://[::2]:8091", ""])
def test_adapter_refuses_non_loopback_urls_before_any_request(voyage, url):
    with pytest.raises(ValueError, match="dense_local_configuration_invalid"):
        voyage.make(local_embedding_url=url)
    assert voyage.server.requests == []
    assert voyage.make(local_embedding_url="http://[::1]:8091").profile == voyage.profile


@pytest.mark.parametrize("damage,code", [
    (lambda s, p: s.props.update(model_path=str(p.with_name("other.gguf"))), "dense_local_model_mismatch"),
    (lambda s, p: p.write_bytes(b"other weights"), "dense_local_model_mismatch"),
    (lambda s, p: setattr(s, "dimensions", s.dimensions * 2), "dense_local_dimensions_mismatch"),
    (lambda s, p: s.props.update(default_generation_settings={"n_ctx": 8191}), "dense_local_context_too_small"),
    (lambda s, p: setattr(s, "specials", s.specials + ["<extra>"]), "dense_local_tokenizer_mismatch"),
    # A server started with the other pooling (or a wrong prefix, build or head) embeds the probe differently.
    (lambda s, p: s.fingerprint.reverse(), "dense_local_pooling_mismatch"),
    (lambda s, p: s.props.clear(), "dense_local_model_mismatch"),
])
def test_preflight_refusals(local, damage, code):
    damage(local.server, local.path)
    with pytest.raises(ValueError, match=code):
        local.make()
    probes = [r for r in local.server.requests if r.url.path == "/v1/embeddings"]
    assert len(probes) <= 1 and all(json.loads(r.content)["input"] == [
        wire_document(local.profile, local_fingerprints.FINGERPRINT_PROBE)] for r in probes)


def test_preflight_embeds_a_full_size_chunk_and_refuses_a_server_that_rejects_it(local):
    # The probe is a rendered chunk at the chunker's bound; it is not a report input, so no receipt or index sees it.
    assert len(CHUNK_PROBE_TEXT.encode()) == DEFAULT_CONTEXT_UTF8_BYTES + len("\n\n") + DEFAULT_BODY_UTF8_BYTES
    local.make()
    last = json.loads(local.server.requests[-1].content)
    assert last["input"] == [wire_document(local.profile, CHUNK_PROBE_TEXT)] and last["model"] == local.profile.model
    local.server.max_input_bytes = 2_048  # a server started with too small a --ubatch-size
    with pytest.raises(ValueError, match="^dense_local_batch_too_small$"):
        local.make()
    local.server.reject_status = 503  # an overloaded or stopping server is not a ubatch problem
    with pytest.raises(ValueError, match="^dense_local_server_unavailable$"):
        local.make()


def test_preflight_requires_the_chunk_probe_to_tokenize_to_at_least_the_real_maximum(local):
    assert CHUNK_PROBE_MIN_TOKENS < len(CHUNK_PROBE_TEXT.encode())
    local.server.short_tokens = True  # a tokenizer that counts the probe as a short text proves nothing
    with pytest.raises(ValueError, match="^dense_local_tokenizer_mismatch$"):
        local.make()
    assert [r.url.path for r in local.server.requests].count("/v1/embeddings") == 1  # the chunk probe never sent


def test_preflight_end_of_text_only_where_the_profile_declares_it(qwen3, voyage):
    qwen3.server.specials = ["<s>"]  # one added token, but not the end-of-text last-token pooling reads
    with pytest.raises(ValueError, match="dense_local_tokenizer_mismatch"):
        qwen3.make()
    assert voyage.make().profile.end_of_text == "none.v1"


def test_preflight_server_unavailable_and_missing_model(voyage):
    with pytest.raises(ValueError, match="dense_local_configuration_invalid"):
        voyage.make(local_embedding_model_path="models/missing.gguf")

    def down(request):
        raise httpx.ConnectError("refused")
    with pytest.raises(ValueError, match="dense_local_server_unavailable"):
        LocalEmbeddingAdapter(SimpleNamespace(local_embedding_url="http://127.0.0.1:8091",
                                              local_embedding_model_path=str(voyage.path)),
                              transport=httpx.MockTransport(down), profile=voyage.profile,
                              pricing=LOCAL_PRICINGS[voyage.profile.model])


@pytest.mark.parametrize("mutate", [
    lambda body: body["data"].pop(),
    lambda body: body["data"][0].update(index=body["data"][1]["index"]),
    lambda body: body["data"][0].update(embedding=[0.0] * 3),
    lambda body: body["data"][0]["embedding"].__setitem__(0, float("nan")),
])
def test_malformed_responses_refuse_with_accounting(voyage, mutate):
    adapter = voyage.make()
    original = adapter._client._transport

    class Damaged(httpx.BaseTransport):
        def handle_request(self, request):
            response = original.handle_request(request)
            body = json.loads(response.read())
            mutate(body)
            return httpx.Response(200, content=json.dumps(body).encode())
    adapter._client._transport = Damaged()
    records = []
    with pytest.raises(DenseUnavailable, match="embedding_response_invalid"):
        adapter.embed(("a", "b"), operation_id="op", input_digests=("1", "2"), accounting_sink=records.append)
    assert [(r.outcome, r.code) for r in records] == [("failed", "embedding_response_invalid")]


def test_server_error_refuses_without_retry(voyage):
    adapter = voyage.make()
    voyage.server.status = 500
    records = []
    with pytest.raises(DenseUnavailable):
        adapter.embed(("a",), operation_id="op", input_digests=("1",), accounting_sink=records.append)
    assert records[0].provider_attempt_count == 1
    assert [r.url.path for r in voyage.server.requests].count("/v1/embeddings") == 3  # two preflight probes + this call


def accounting(profile, pricing, tokens=5):
    from stock_mates.retrieval.dense_contracts import EmbeddingCallAccountingV1
    return EmbeddingCallAccountingV1(operation_id="op", query_digests=("q",), profile_digest=profile.profile_digest,
                                     provider_attempt_count=1, input_tokens=tokens, outcome="succeeded", code="ok",
                                     pricing=pricing).model_dump(mode="json")


VOYAGE_POLICY = "report-embedding-backend.local-voyage-4-nano.v1"
QWEN3_POLICY = "report-embedding-backend.local-qwen3.v1"
QWEN3_DIGEST = "29e93601b287bafde21632a8cc68ee9c3eaf8a480d7e113fc9bde6e0a5a805bd"


def test_embedding_setting_stage_and_refusals(monkeypatch, tmp_path):
    from stock_mates.config import Settings
    from stock_mates.llm.embeddings import local_model_path
    from stock_mates.workbench.lifecycle import _embedding_stage
    assert Settings(_env_file=None, local_embedding_url=" ").local_embedding_url == "http://127.0.0.1:8091"
    stage = {"effort": "none", "service_tier": "default"}
    for selected, profile in ((OPENAI_EMBEDDING, OPENAI_PROFILE), (VOYAGE, VOYAGE_PROFILE), (QWEN, QWEN3_PROFILE)):
        assert _embedding_stage(Settings(_env_file=None, **models(embedding=selected))) == {
            "embedding": {"model": profile.model, **stage}}
    with pytest.raises(ModelNotSelected, match="STOCK_MATES_EMBEDDING_MODEL is not set"):
        _embedding_stage(Settings(_env_file=None))
    # Each local model has its own default file under the external root; the path setting overrides it.
    for profile, relative in ((VOYAGE_PROFILE, "models/voyage-4-nano/voyage-4-nano-Q8_0.gguf"),
                              (QWEN3_PROFILE, "models/qwen3-embedding/Qwen3-Embedding-4B-Q8_0.gguf")):
        (tmp_path / relative).parent.mkdir(parents=True)
        (tmp_path / relative).write_bytes(GGUF)
        settings = SimpleNamespace(local_embedding_model_path=None, external_artifacts_root=tmp_path)
        assert local_model_path(settings, profile) == (tmp_path / relative).resolve()
    override = SimpleNamespace(local_embedding_model_path="models/voyage-4-nano/voyage-4-nano-Q8_0.gguf",
                               external_artifacts_root=tmp_path)
    assert local_model_path(override, QWEN3_PROFILE).name == "voyage-4-nano-Q8_0.gguf"


def test_local_configuration_metadata_and_continue_refuses_a_switch():
    from stock_mates.research.report_admission import ReportContinueRefused
    from stock_mates.research.report_notes_scope import POLICY
    from stock_mates.research.report_planner_led_receipt import embedding_policy_for
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    from stock_mates.research.report_pool_direct_writer import (
        EMBEDDING_METADATA, PoolDirectConfiguration, configuration_record)
    voyage = pool_configuration(embedding={"model": VOYAGE_PROFILE.model, "effort": "none", "service_tier": "default"})
    qwen3 = pool_configuration(embedding={"model": QWEN3_PROFILE.model, "effort": "none", "service_tier": "default"})
    for configuration, dimensions in ((voyage, 2048), (qwen3, 2560)):
        metadata = configuration_record(configuration)["model_metadata"]["embedding"]
        assert (metadata["provider"], metadata["dimensions"]) == ("local", dimensions)
    assert "provider" not in configuration_record(pool_configuration())["model_metadata"]["embedding"]
    assert embedding_policy_for(voyage) == VOYAGE_POLICY and embedding_policy_for(qwen3) == QWEN3_POLICY
    assert embedding_policy_for(pool_configuration()) == "report-embedding-backend.openai.v1"
    free_openai = {**EMBEDDING_METADATA["text-embedding-3-small"], "input_usd_per_million": "0"}
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(EMBEDDING_METADATA, "text-embedding-3-small", free_openai)
        with pytest.raises(ValueError, match="report_model_metadata_unavailable"):
            configuration_record(pool_configuration())
    for admitted, current in ((pool_configuration(), voyage), (voyage, pool_configuration()),
                              (voyage, qwen3), (qwen3, voyage)):
        admission = SimpleNamespace(configuration=admitted.model_dump(mode="json"),
                                    report_section_policy="v", report_scope_policy=POLICY)
        runner = SimpleNamespace(options={"configuration": current, "report_section_policy": "v"})
        with pytest.raises(ReportContinueRefused, match="^report_continue_configuration_changed$"):
            ProductPlannerLedReports._check_configuration(runner, admission)


def test_embedding_policies_price_and_bind_their_profile():
    from stock_mates.research.report_planner_led_receipt import usage_accounting
    openai = [accounting(OPENAI_PROFILE, OPENAI_PRICING, 50_000 // 100)]
    chat = "report-llm-backend.openai.v1"
    named = usage_accounting([], openai, policy=chat, embedding_policy="report-embedding-backend.openai.v1")
    assert named["cost_micro_usd"] == 10
    voyage = [accounting(VOYAGE_PROFILE, LOCAL_PRICINGS[VOYAGE_PROFILE.model], 500)]
    qwen3 = [accounting(QWEN3_PROFILE, LOCAL_PRICINGS[QWEN3_PROFILE.model], 500)]
    for records, policy in ((voyage, VOYAGE_POLICY), (qwen3, QWEN3_POLICY)):
        totals = usage_accounting([], records, policy=chat, embedding_policy=policy)
        assert (totals["calls"], totals["input_tokens"], totals["cost_micro_usd"]) == (1, 500, 0)
        unknown = [{**records[0], "input_tokens": None}]
        assert usage_accounting([], unknown, policy="report-llm-backend.openai.v1", embedding_policy=policy)["cost_micro_usd"] == 0
    for records, policy in ((voyage, None), (openai, VOYAGE_POLICY), (qwen3, VOYAGE_POLICY), (voyage, QWEN3_POLICY)):
        with pytest.raises(ValueError, match="planner_receipt_embedding_accounting_invalid"):
            usage_accounting([], records, policy="report-llm-backend.openai.v1", embedding_policy=policy)
    paid = [accounting(VOYAGE_PROFILE, LOCAL_PRICINGS[VOYAGE_PROFILE.model].model_copy(
        update={"micro_usd_per_million_tokens": 1}))]
    with pytest.raises(ValueError, match="planner_receipt_embedding_tariff_invalid"):
        usage_accounting([], paid, policy="report-llm-backend.openai.v1", embedding_policy=VOYAGE_POLICY)



@pytest.mark.parametrize("profile,policy", [(OPENAI_PROFILE, "report-embedding-backend.openai.v1"), (VOYAGE_PROFILE, VOYAGE_POLICY),
                                            (QWEN3_PROFILE, QWEN3_POLICY)], ids=["openai", "voyage", "qwen3"])
def test_query_call_cap_holds_the_worst_case_query_call(profile, policy):
    from stock_mates.research.report_planner_led_receipt import (
        REPORT_OBJECTIVE_BYTES, REPORT_QUERY_CALL_LIMIT, REPORT_QUERY_TOPICS, usage_accounting)
    from stock_mates.research.report_planner import MAX_METRIC_PICKS, MAX_TEXT_PICKS, OBJECTIVE_BYTES
    # #1290: the largest call is the pick needs' (10 text and 16 metric picks); objectives stay within 512 bytes.
    assert REPORT_QUERY_CALL_LIMIT == max(REPORT_QUERY_TOPICS, MAX_TEXT_PICKS + MAX_METRIC_PICKS) == 26
    assert OBJECTIVE_BYTES == REPORT_OBJECTIVE_BYTES
    # Twenty-six 512-byte objectives that NFC triples (U+1D160 is 4 bytes, 12 after NFC).
    worst = "\U0001d160" * (REPORT_OBJECTIVE_BYTES // 4)
    assert len(worst.encode()) == REPORT_OBJECTIVE_BYTES
    tokens = REPORT_QUERY_CALL_LIMIT * (len(render_query(profile, worst).encode()) + getattr(profile, "special_tokens", 0))
    cap = REPORT_QUERY_CALL_LIMIT * query_token_bound(profile, REPORT_OBJECTIVE_BYTES)
    assert tokens <= cap and (profile != OPENAI_PROFILE or cap == 13312)
    pricing = OPENAI_PRICING if profile == OPENAI_PROFILE else LOCAL_PRICINGS[profile.model]
    assert usage_accounting([], [accounting(profile, pricing, cap)], policy="report-llm-backend.openai.v1", embedding_policy=policy)["input_tokens"] == cap
    with pytest.raises(ValueError, match="capacity_assumption_violated"):
        usage_accounting([], [accounting(profile, pricing, cap + 1)], policy="report-llm-backend.openai.v1", embedding_policy=policy)


def test_adapter_refuses_unapproved_profiles_and_mismatched_pricing(voyage):
    unapproved = QWEN3_PROFILE.model_copy(update={"model": "pplx-embed-v1-4b-q8_0"})
    for profile, pricing in ((VOYAGE_PROFILE, LOCAL_PRICINGS[QWEN3_PROFILE.model]),
                             (unapproved, LOCAL_PRICINGS[QWEN3_PROFILE.model].model_copy(
                                 update={"model": unapproved.model})),
                             (VOYAGE_PROFILE, OPENAI_PRICING)):
        with pytest.raises(ValueError, match="^embedding_configuration_invalid$"):
            LocalEmbeddingAdapter(SimpleNamespace(local_embedding_url="http://127.0.0.1:8091"),
                                  profile=profile, pricing=pricing)
    assert voyage.server.requests == []


@pytest.mark.parametrize("profile", [VOYAGE_PROFILE, QWEN3_PROFILE], ids=["voyage", "qwen3"])
def test_retained_local_embedding_verifies_only_under_its_own_configuration(profile):
    import base64
    from stock_mates.research.report_admission import (
        _verify_embedding, embedding_request_digest, embedding_vector_record)
    from stock_mates.retrieval.dense_contracts import BoundQueryVectorV1, normalized_vector, vector_bytes
    pricing = LOCAL_PRICINGS[profile.model]
    local_query = query(profile)
    values = normalized_vector([1.0] + [0.0] * (profile.dimensions - 1), profile.dimensions)
    vector = BoundQueryVectorV1(query_digest=local_query.query_digest, profile_digest=profile.profile_digest,
                                values=values, vector_digest=hashlib.sha256(vector_bytes(values)).hexdigest())
    digests = [local_query.query_digest]
    request = embedding_request_digest(digests, profile.profile_digest)
    reservation = {"stage": "embedding", "outcome": "reserved", "ordinal": 0, "request_digest": request,
                   "query_digests": digests, "profile_digest": profile.profile_digest, "model": pricing.model}
    record = accounting(profile, pricing)
    event = {"stage": "embedding", "ordinal": 0, "outcome": "returned_unvalidated", "request_digest": request,
             "accounting": [{**record, "query_digests": digests}], "vectors": [embedding_vector_record(vector)]}
    assert base64.b64decode(event["vectors"][0]["values"]) == vector_bytes(values)
    _verify_embedding(reservation, event, {"embedding": {"model": pricing.model}})
    other = next(p for p in LOCAL_PROFILES if p != profile)
    for model in ("text-embedding-3-small", other.model):
        with pytest.raises(ValueError, match="embedding_result_invalid"):
            _verify_embedding(reservation, event, {"embedding": {"model": model}})


def test_model_file_sha256_is_the_real_file_hash(tmp_path):
    path = tmp_path / "weights.gguf"
    path.write_bytes(GGUF)
    assert embeddings._file_sha256(path) == hashlib.sha256(GGUF).hexdigest()
    path.write_bytes(b"other weights")  # a changed file is re-hashed, never served from the memo
    assert embeddings._file_sha256(path) == hashlib.sha256(b"other weights").hexdigest()


def drifted(fingerprint, size=0.1):
    """The same direction nudged as a llama.cpp upgrade might: cosine about 0.995 to the pin."""
    head = list(fingerprint)
    j = min(range(local_fingerprints.FINGERPRINT_COMPONENTS), key=lambda i: abs(head[i]))
    head[j] += size * sum(v * v for v in head[:local_fingerprints.FINGERPRINT_COMPONENTS]) ** 0.5
    return head


def repin(local, *args, root=None):
    from stock_mates.workbench import embedding_repin_command
    name = {VOYAGE_PROFILE.model: VOYAGE, QWEN3_PROFILE.model: QWEN}[local.profile.model]
    settings = SimpleNamespace(**{**vars(local.settings), "embedding_model": name,
                                  **({"external_artifacts_root": root} if root else {})})
    return embedding_repin_command.run(["--model", name, *args], settings=settings, transport=local.transport())


def pins(root):
    return json.loads((root / local_fingerprints.PIN_FILE).read_text())["pins"]


def test_repin_after_an_upgrade_and_preflight_uses_it_only_for_that_build(local, tmp_path):
    local.server.props["build_info"] = "b99999-upgraded"
    local.server.fingerprint = drifted(local.server.fingerprint)
    with pytest.raises(ValueError, match="^dense_local_pooling_mismatch$"):
        local.make()  # the upgraded build drifted past the shipped pin
    outcome = repin(local)
    assert (outcome["outcome"], outcome["runtime_build"], outcome["sanity_top1"]) == ("pinned", "b99999-upgraded", 10)
    assert 0.98 <= outcome["cosine_to_shipped"] < 0.999
    (key,) = pins(tmp_path)
    assert key == f"{local.profile.weights_sha256}:b99999-upgraded"
    adapter = local.make()
    assert adapter.pin == {"source": "machine", "digest": outcome["pin_digest"]}
    # Another build never borrows that pin: it is checked against the shipped one again.
    local.server.props["build_info"] = "b88888-other"
    with pytest.raises(ValueError, match="^dense_local_pooling_mismatch$"):
        local.make()
    local.server.fingerprint = list(local_fingerprints.FINGERPRINTS[local.profile.model]) + [0.0] * (
        local.profile.dimensions - local_fingerprints.FINGERPRINT_COMPONENTS)
    shipped = local.make()
    assert shipped.pin == {"source": "shipped",
                           "digest": local_fingerprints.pin_digest(local_fingerprints.FINGERPRINTS[local.profile.model])}


@pytest.mark.parametrize("damage,code", [
    # A server started with the other pooling lands far from the shipped pin.
    (lambda s, p: s.fingerprint.reverse(), "embedding_repin_drift_too_large"),
    (lambda s, p: setattr(s, "triples_aligned", False), "embedding_repin_sanity_failed"),
    (lambda s, p: p.write_bytes(b"other weights"), "dense_local_model_mismatch"),
    (lambda s, p: s.props.pop("build_info"), "embedding_repin_build_unknown"),
])
def test_repin_refuses_a_wrong_server_and_writes_nothing(voyage, tmp_path, damage, code):
    voyage.server.props["build_info"] = "b99999-upgraded"
    voyage.server.fingerprint = drifted(voyage.server.fingerprint)
    damage(voyage.server, voyage.path)
    assert repin(voyage) == {"outcome": "refused", "code": code}
    assert not (tmp_path / local_fingerprints.PIN_FILE).exists()


def test_repin_never_overwrites_and_preflight_rejects_a_tampered_pin(voyage, tmp_path):
    voyage.server.props["build_info"] = "b99999-upgraded"
    voyage.server.fingerprint = drifted(voyage.server.fingerprint)
    assert repin(voyage)["outcome"] == "pinned"
    before = (tmp_path / local_fingerprints.PIN_FILE).read_bytes()
    assert repin(voyage) == {"outcome": "refused", "code": "embedding_repin_exists"}
    assert (tmp_path / local_fingerprints.PIN_FILE).read_bytes() == before
    # A hand-edited pin may not loosen the check: it must stay near the shipped pin.
    data = json.loads(before)
    (entry,) = data["pins"].values()
    entry["vector"] = list(reversed(entry["vector"]))
    (tmp_path / local_fingerprints.PIN_FILE).write_text(json.dumps(data))
    with pytest.raises(ValueError, match="^dense_local_pin_invalid$"):
        voyage.make()
    (tmp_path / local_fingerprints.PIN_FILE).write_text("{not json")
    with pytest.raises(ValueError, match="^dense_local_pin_invalid$"):
        voyage.make()
    # Fields that disagree with the key, or values that are not finite floats, refuse too.
    for damage in (lambda e: e.update(runtime_build="b88888-other"), lambda e: e.update(weights_sha256="0" * 64),
                   lambda e: e.update(vector=[1] * len(e["vector"])), lambda e: e["vector"].pop()):
        tampered = json.loads(before)
        damage(next(iter(tampered["pins"].values())))
        (tmp_path / local_fingerprints.PIN_FILE).write_text(json.dumps(tampered))
        with pytest.raises(ValueError, match="^dense_local_pin_invalid$"):
            voyage.make()


def test_repin_refuses_without_an_external_root_or_with_an_escaping_pin_folder(voyage, tmp_path):
    voyage.server.props["build_info"] = "b99999-upgraded"
    voyage.server.fingerprint = drifted(voyage.server.fingerprint)
    assert repin(voyage, root=tmp_path / "missing") == {"outcome": "refused", "code": "embedding_repin_write_failed"}
    elsewhere = tmp_path.parent / f"{tmp_path.name}-elsewhere"  # outside the external root
    elsewhere.mkdir()
    (tmp_path / "models").rename(tmp_path / "gguf")  # keep the model file, free the models/ name
    voyage.settings.local_embedding_model_path = str(tmp_path / "gguf" / voyage.path.name)
    voyage.server.props["model_path"] = str(tmp_path / "gguf" / voyage.path.name)
    (tmp_path / "models").symlink_to(elsewhere)
    assert repin(voyage) == {"outcome": "refused", "code": "embedding_repin_destination_invalid"}
    assert list(elsewhere.iterdir()) == []


def test_receipt_records_the_pin_source_and_old_receipts_verify():
    from stock_mates.research.report_planner_led_receipt import EMBEDDING_POLICIES, local_embedding_record_keys
    local, openai = (EMBEDDING_POLICIES["report-embedding-backend.local-voyage-4-nano.v1"],
                     EMBEDDING_POLICIES["report-embedding-backend.openai.v1"])
    pin = {"source": "machine", "digest": "a" * 64}
    assert local_embedding_record_keys({"embedding_runtime_build": "b1"}, local) == {"embedding_runtime_build"}
    assert local_embedding_record_keys({"embedding_runtime_build": "b1", "embedding_pin": pin}, local) == {
        "embedding_runtime_build", "embedding_pin"}
    assert local_embedding_record_keys({}, openai) == set()
    for record, entry in (({"embedding_runtime_build": "b1", "embedding_pin": {**pin, "source": "other"}}, local),
                          ({"embedding_runtime_build": "b1", "embedding_pin": {**pin, "digest": "x"}}, local),
                          ({"embedding_runtime_build": "b1", "embedding_pin": {**pin, "extra": 1}}, local),
                          ({"embedding_runtime_build": ""}, local)):
        with pytest.raises(ValueError):
            local_embedding_record_keys(record, entry)


def test_the_run_view_counts_language_model_tokens_only():
    """#1383: the view's input tokens leave embedding tokens out; the receipt's accounting keeps them, and records no
    view-only token field."""
    from stock_mates.research.report_planner_led_receipt import RUN_VIEW_TOKENS, run_usage, usage_accounting
    chat = "report-llm-backend.openai.v1"
    writer = {"stage": "writer", "outcome": "returned_unvalidated", "provider_attempt_count": 1,
              "usage_metadata": {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050}}
    embedded = [accounting(OPENAI_PROFILE, OPENAI_PRICING, 300)]
    totals = run_usage([writer], embedded, policy=chat, embedding_policy="report-embedding-backend.openai.v1")
    assert (totals["input_tokens"], totals["llm_input_tokens"], totals["output_tokens"]) == (1300, 1000, 50)
    recorded = usage_accounting([writer], embedded, policy=chat, embedding_policy="report-embedding-backend.openai.v1")
    assert recorded == {k: v for k, v in totals.items() if k not in RUN_VIEW_TOKENS}
    assert not set(RUN_VIEW_TOKENS) & set(recorded)


def test_a_pooling_mismatch_logs_why_and_the_copy_does_not_say_the_server_is_down(local, caplog):
    from stock_mates.workbench.cli.messages import browser_error, explain
    local.server.fingerprint.reverse()
    with caplog.at_level("WARNING", logger="stock_mates.llm.embeddings"):
        with pytest.raises(ValueError, match="^dense_local_pooling_mismatch$"):
            local.make()
    assert "reason=below_pin" in caplog.text and "cosine=" in caplog.text
    assert "check did not match" in explain("dense_local_pooling_mismatch")[0]
    assert "restart the local embedding server" in browser_error("dense_local_pooling_mismatch")["what_to_do"]
    assert "Start the local embedding server" not in browser_error("dense_local_pooling_mismatch")["what_to_do"]
