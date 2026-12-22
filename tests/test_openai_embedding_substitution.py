"""#1230: a second OpenAI embedding model is a catalog entry, not a code change.

A synthetic entry (test data, never in embedding_profiles.json) loads, and the OpenAI adapter, the dense query and
the LanceDB v1 manifest accept it exactly as they accept the shipped model, with its own dimensions and model name."""
import copy
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from stock_mates.llm import embeddings
from stock_mates.retrieval import dense_contracts as d
from stock_mates.retrieval.lancedb_contracts import LanceDBIndexManifestV1
from tests.model_selection import OPENAI_EMBEDDING, OPENAI_PROFILE

SYNTHETIC = 'synthetic-embed-9'
DIMENSIONS = 8


def _catalog():
    raw = json.loads(d.CATALOG_PATH.read_text(encoding='utf-8'))
    extra = copy.deepcopy(next(e for e in raw['models'] if e['id'] == OPENAI_EMBEDDING))
    extra['id'] = f'openai/{SYNTHETIC}'
    extra['profile'].update(model=SYNTHETIC, dimensions=DIMENSIONS)
    extra['pricing'].update(source='https://example.invalid/synthetic-embed-9', micro_usd_per_million_tokens=30000)
    extra['receipt_policy']['name'] = 'report-embedding-backend.synthetic.v1'
    extra['receipt_metadata'].update(dimensions=DIMENSIONS, input_usd_per_million='0.03',
                                     source='https://example.invalid/synthetic-embed-9')
    raw['models'].append(extra)
    return d._load_catalog(raw)[f'openai/{SYNTHETIC}']


@pytest.fixture
def synthetic(monkeypatch):
    """The synthetic entry is added to the catalog tables, so the real profile_for_pricing, catalog_entry and
    max_batch_inputs resolve it; nothing the change depends on is stubbed."""
    entry = _catalog()
    monkeypatch.setitem(d.EMBEDDING_MODELS, f'openai/{SYNTHETIC}', entry)
    monkeypatch.setattr(d, 'EMBEDDINGS', (*d.EMBEDDINGS, (entry.profile, entry.pricing)))
    monkeypatch.setattr(embeddings, 'OPENAI_PROFILES', (*d.OPENAI_PROFILES, entry.profile))
    return entry


def _adapter(entry, model):
    def respond(request):
        body = json.loads(request.content)
        assert (body['model'], body['dimensions']) == (entry.profile.model, DIMENSIONS)
        data = [{'object': 'embedding', 'index': i, 'embedding': [3.0, 4.0] + [0.0] * (DIMENSIONS - 2)}
                for i in range(len(body['input']))]
        return httpx.Response(200, json={'object': 'list', 'model': model, 'data': data,
                                         'usage': {'prompt_tokens': 7, 'total_tokens': 7}})
    return embeddings.OpenAIEmbeddingAdapter(SimpleNamespace(openai_api_key=SecretStr('synthetic-key')),
                                             transport=httpx.MockTransport(respond), pricing=entry.pricing)


def test_the_adapter_uses_the_profile_of_its_pricing(synthetic):
    adapter = _adapter(synthetic, SYNTHETIC)
    assert adapter.profile == synthetic.profile != OPENAI_PROFILE
    records = []
    query = d.DenseQueryV1(request_digest='a' * 64, binding_digest='b' * 64, need_id='n1', objective='Revenue drivers',
                           profile=synthetic.profile)
    (vector,) = adapter.embed_queries((query,), accounting_sink=records.append)
    assert vector.values[:2] == pytest.approx((0.6, 0.8)) and len(vector.values) == DIMENSIONS  # re-normalised to its dimensions
    assert vector.profile_digest == synthetic.profile.profile_digest
    (record,) = records
    assert (record.outcome, record.input_tokens, record.profile_digest, float(record.cost_micro_usd)) == (
        'succeeded', 7, synthetic.profile.profile_digest, 0.21)
    with pytest.raises(ValueError, match='embedding_profile_unsupported'):
        adapter.embed_queries((d.DenseQueryV1(request_digest='a' * 64, binding_digest='b' * 64, need_id='n1',
                                              objective='x', profile=OPENAI_PROFILE),), accounting_sink=records.append)


def test_a_response_from_another_model_refuses(synthetic):
    records = []
    with pytest.raises(d.DenseUnavailable, match='embedding_response_invalid'):
        _adapter(synthetic, 'some-other-model').embed(('x',), operation_id='op', input_digests=('d',),
                                                       accounting_sink=records.append)
    assert records[0].outcome == 'failed'


def test_the_v1_manifest_approves_every_catalog_openai_profile(synthetic, monkeypatch):
    assert LanceDBIndexManifestV1.APPROVED_PROFILES == d.OPENAI_PROFILES and OPENAI_PROFILE in d.OPENAI_PROFILES
    values = dict(table_version=1, build_id='b', build_digest='c' * 64, corpus_digest='d' * 64,
                  source_scope_digest='e' * 64, documents=(), entries=(), content_digest='f' * 64)
    with pytest.raises(ValueError, match='dense_index_incompatible'):
        LanceDBIndexManifestV1(profile=synthetic.profile, **values)  # not in the shipped file: not approved
    monkeypatch.setattr(LanceDBIndexManifestV1, 'APPROVED_PROFILES', (*d.OPENAI_PROFILES, synthetic.profile))
    assert LanceDBIndexManifestV1(profile=synthetic.profile, **values).profile == synthetic.profile
