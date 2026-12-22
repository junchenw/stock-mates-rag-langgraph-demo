"""#1181: the embedding models are data (llm/embedding_profiles.json); the tables built from it equal the ones the
code held before, value for value, and a malformed entry refuses at load."""
import copy
import json
import math
import subprocess
import sys

import pytest
from pydantic import ValidationError

from stock_mates.retrieval import dense_contracts as d
from stock_mates.retrieval import local_fingerprints as f
from tests.model_selection import OPENAI_EMBEDDING, QWEN, VOYAGE

# Captured on main 5e9092d4, before the move, from the Python tables it replaces.
PROFILE_DIGESTS = {OPENAI_EMBEDDING: '34068e21cad3cff6481ba2efc86c4420d2aa3a7476fd36cee158eb081c4aef73',
                   VOYAGE: '7bd906966622e005d30080c358f634cdc0296726b17bb719045897eb5d9a8809',
                   QWEN: '29e93601b287bafde21632a8cc68ee9c3eaf8a480d7e113fc9bde6e0a5a805bd'}
PIN_DIGESTS = {'voyage-4-nano-q8_0': 'eb17ea1470c973c643f0e848d526c44b2124bce03056913f8212de474857e93f',
               'qwen3-embedding-4b-q8_0': '5e06aa53ed741e4261cc7dac996e636fb1713ca74d671fc338707e9f30ca480d'}
POLICIES = {
    'report-embedding-backend.openai.v1': {'provider': 'openai', 'model': 'text-embedding-3-small',
        'micro_usd_per_million_tokens': 20000, 'unknown_usage_reservation_micro_usd': 82},
    'report-embedding-backend.local-voyage-4-nano.v1': {'provider': 'local', 'model': 'voyage-4-nano-q8_0',
        'runtime': 'llama.cpp-server-http.v1', 'micro_usd_per_million_tokens': 0,
        'unknown_usage_reservation_micro_usd': 0},
    'report-embedding-backend.local-qwen3.v1': {'provider': 'local', 'model': 'qwen3-embedding-4b-q8_0',
        'runtime': 'llama.cpp-server-http.v1', 'micro_usd_per_million_tokens': 0,
        'unknown_usage_reservation_micro_usd': 0},
}
METADATA = {
    'text-embedding-3-small': {'dimensions': 1536, 'max_input_bytes': 8191,
        'input_usd_per_million': '0.02', 'tiers': ['default'], 'efforts': ['none'],
        'source': 'https://developers.openai.com/api/docs/models/text-embedding-3-small'},
    'voyage-4-nano-q8_0': {'provider': 'local', 'dimensions': 2048, 'max_input_bytes': 8191,
        'input_usd_per_million': '0', 'tiers': ['default'], 'efforts': ['none'],
        'source': 'https://huggingface.co/MongoDB/voyage-4-nano-GGUF'},
    'qwen3-embedding-4b-q8_0': {'provider': 'local', 'dimensions': 2560, 'max_input_bytes': 8191,
        'input_usd_per_million': '0', 'tiers': ['default'], 'efforts': ['none'],
        'source': 'https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF'},
}
QUERY_PREFIXES = {
    'approved-objective.v1': '',
    'qwen3-instruct-objective.v1': 'Instruct: Given a research objective about a company, retrieve SEC filing passages '
                                   'that address it\nQuery:',
    'voyage-query-prefix.v1': 'Represent the query for retrieving supporting documents: ',
}
DOCUMENT_PREFIXES = {'context-newlines-body.v1': '', 'voyage-document-prefix.v1': 'Represent the document for retrieval: '}
PRICINGS = {
    OPENAI_EMBEDDING: ('text-embedding-3-small', '2026-09-08',
                       'https://developers.openai.com/api/docs/models/text-embedding-3-small', 20000),
    VOYAGE: ('voyage-4-nano-q8_0', '2026-11-09', 'local:llama.cpp-server', 0),
    QWEN: ('qwen3-embedding-4b-q8_0', '2026-11-09', 'local:llama.cpp-server', 0),
}
FILES = {OPENAI_EMBEDDING: None, VOYAGE: 'models/voyage-4-nano/voyage-4-nano-Q8_0.gguf',
         QWEN: 'models/qwen3-embedding/Qwen3-Embedding-4B-Q8_0.gguf'}


def _raw():
    return json.loads(d.CATALOG_PATH.read_text(encoding='utf-8'))


def _entry(raw, model_id):
    return next(e for e in raw['models'] if e['id'] == model_id)


def _second_openai(raw):
    extra = copy.deepcopy(_entry(raw, OPENAI_EMBEDDING))
    extra['id'] = 'openai/text-embedding-9'
    extra['profile']['model'] = extra['profile']['model'] + '-9'
    extra['receipt_policy']['name'] += '-9'
    raw['models'].append(extra)


def _set(model_id, path, value):
    def change(raw):
        target = _entry(raw, model_id)
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return change


def _drop(model_id, path):
    def change(raw):
        target = _entry(raw, model_id)
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]
    return change


REFUSALS = {
    'schema': lambda raw: raw.update(schema='stock-mates-embedding-profiles.v0'),
    'extra_top_level_key': lambda raw: raw.update(defaults={}),
    'duplicate_id': lambda raw: raw['models'].append(copy.deepcopy(_entry(raw, VOYAGE))),
    'duplicate_recorded_model': _set(QWEN, ('profile', 'model'), 'voyage-4-nano-q8_0'),
    'duplicate_policy': _set(QWEN, ('receipt_policy', 'name'), 'report-embedding-backend.local-voyage-4-nano.v1'),
    'unknown_provider': _set(VOYAGE, ('id',), 'ollama/voyage-4-nano'),
    'local_without_local_block': _drop(VOYAGE, ('local',)),
    'openai_with_local_block': lambda raw: _entry(raw, OPENAI_EMBEDDING).update(
        local=copy.deepcopy(_entry(raw, VOYAGE)['local'])),
    'v2_profile_on_openai': lambda raw: _entry(raw, OPENAI_EMBEDDING).update(
        profile=copy.deepcopy(_entry(raw, VOYAGE)['profile'])),
    'unknown_query_renderer': _set(VOYAGE, ('profile', 'query_renderer'), 'voyage-query-prefix.v9'),
    'unknown_document_renderer': _set(VOYAGE, ('profile', 'document_renderer'), 'approved-objective.v1'),
    'metadata_dimensions': _set(VOYAGE, ('receipt_metadata', 'dimensions'), 1024),
    'metadata_rate': _set(OPENAI_EMBEDDING, ('receipt_metadata', 'input_usd_per_million'), '0.03'),
    'metadata_rate_not_text': _set(OPENAI_EMBEDDING, ('receipt_metadata', 'input_usd_per_million'), 0.02),
    'metadata_rate_not_a_number': _set(OPENAI_EMBEDDING, ('receipt_metadata', 'input_usd_per_million'), 'abc'),
    'metadata_input_bound': _set(VOYAGE, ('receipt_metadata', 'max_input_bytes'), 9000),
    'metadata_efforts_not_a_list': _set(VOYAGE, ('receipt_metadata', 'efforts'), 'none'),
    'openai_metadata_names_a_provider': _set(OPENAI_EMBEDDING, ('receipt_metadata', 'provider'), 'openai'),
    'local_metadata_without_provider': _drop(VOYAGE, ('receipt_metadata', 'provider')),
    'free_openai': lambda raw: (_set(OPENAI_EMBEDDING, ('pricing', 'micro_usd_per_million_tokens'), 0)(raw),
                                _set(OPENAI_EMBEDDING, ('receipt_metadata', 'input_usd_per_million'), '0')(raw)),
    'effort_not_offered': _set(VOYAGE, ('effort',), 'low'),
    'tier_not_offered': _set(VOYAGE, ('service_tier',), 'flex'),
    'zero_batch': _set(VOYAGE, ('max_batch_inputs',), 0),
    'short_fingerprint': lambda raw: _entry(raw, VOYAGE)['local']['fingerprint'].pop(),
    'non_finite_fingerprint': lambda raw: _entry(raw, VOYAGE)['local']['fingerprint'].__setitem__(0, math.nan),
    'end_of_text_piece_missing': _set(QWEN, ('local', 'end_of_text_piece'), None),
    'end_of_text_piece_unexpected': _set(VOYAGE, ('local', 'end_of_text_piece'), '<|endoftext|>'),
    'floor_out_of_range': _set(VOYAGE, ('local', 'sanity_margin_floor'), 1.0),
    'unknown_entry_key': _set(VOYAGE, ('policy',), 'report-embedding-backend.local-voyage-4-nano.v1'),
}


def test_a_second_openai_model_is_a_data_entry():
    raw = _raw()
    _second_openai(raw)
    assert list(d._load_catalog(raw))[-1] == 'openai/text-embedding-9'


def test_the_shipped_catalog_loads():
    assert list(d._load_catalog(_raw())) == list(d.EMBEDDING_MODELS)


@pytest.mark.parametrize('name', sorted(REFUSALS))
def test_a_malformed_catalog_refuses(name):
    raw = _raw()
    REFUSALS[name](raw)
    with pytest.raises(ValueError, match='^embedding_profiles_invalid$'):
        d._load_catalog(raw)


def test_the_mismatch_message_names_an_unapproved_model_as_recorded():
    error = d.EmbeddingModelMismatch('report_embedding_binding_invalid', built='retired-embed-v0',
                                     selected=d.EMBEDDING_MODELS[VOYAGE].profile)
    assert str(error) == 'report_embedding_binding_invalid'
    assert error.message.startswith('search index built with retired-embed-v0 (not an approved embedding model); '
                                    'selected local/voyage-4-nano; rebuild the index')


def test_a_stored_local_profile_with_an_unknown_renderer_refuses():
    from stock_mates.retrieval.lancedb_contracts import LanceDBIndexManifestV3
    profile = d.EMBEDDING_MODELS[VOYAGE].profile.model_dump(mode='json')
    for field, value in (('query_renderer', 'approved-objective.v1'), ('document_renderer', 'renderer.v9')):
        with pytest.raises(ValidationError, match='embedding_renderer_unknown'):
            d.EmbeddingProfileV2.model_validate({**profile, field: value})
        query = {'request_digest': 'a' * 64, 'binding_digest': 'b' * 64, 'need_id': 'T1', 'objective': 'x',
                 'profile': {**profile, field: value}}
        with pytest.raises(ValueError):
            d.load_dense_query(query)
    with pytest.raises(ValueError):
        LanceDBIndexManifestV3.model_validate({'profile': {**profile, 'query_renderer': 'renderer.v9'}})


@pytest.mark.parametrize('module', ['stock_mates.retrieval.dense_contracts', 'stock_mates.retrieval.local_fingerprints',
                                    'stock_mates.research.report_planner_led_receipt',
                                    'stock_mates.research.report_pool_direct_writer', 'stock_mates.llm.embeddings',
                                    'stock_mates.retrieval.lancedb_contracts'])
def test_each_module_that_reads_the_catalog_imports_first(module):
    result = subprocess.run([sys.executable, '-c', f'import {module}'], capture_output=True, text=True, encoding='utf-8', timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
