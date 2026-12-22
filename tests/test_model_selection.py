"""#1123: no built-in model. Both models are required settings; a missing or unknown value refuses with a menu."""
import ast
import inspect
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import stock_mates.config as config_module
from stock_mates.config import ModelNotSelected, Settings, llm_model_id, load_settings, require_models
from tests.model_selection import GPT, HAIKU, OPENAI_EMBEDDING, QWEN, VOYAGE, models
from tests.test_config import clear_config_env

SRC = Path(__file__).resolve().parents[1] / 'src' / 'stock_mates'
LLM_MENU = 'anthropic/claude-haiku-5-5, openai/gpt-6-luna'
EMBEDDING_MENU = 'local/qwen3-embedding-4b, local/voyage-4-nano, openai/text-embedding-3-small'
LLM_UNSET = ('STOCK_MATES_LLM_MODEL is not set. Stock Mates has no default model; pick one of the report models in '
             f'src/stock_mates/llm/model_profiles.json: {LLM_MENU}.')
EMBEDDING_UNSET = ('STOCK_MATES_EMBEDDING_MODEL is not set. Stock Mates has no default embedding model; pick one of: '
                   f'{EMBEDDING_MENU}.')


@pytest.fixture
def env(monkeypatch):
    clear_config_env(monkeypatch)
    monkeypatch.setattr(config_module, 'discover_local_env_file', lambda **_kwargs: None)
    return monkeypatch


def refusal(**values):
    with pytest.raises(ModelNotSelected) as error:
        require_models(Settings(_env_file=None, **values))
    return str(error.value)


def test_unset_and_blank_models_refuse_with_the_generated_menus(env):
    assert refusal() == f'{LLM_UNSET}\n{EMBEDDING_UNSET}'
    assert refusal(llm_model=' ', embedding_model='') == f'{LLM_UNSET}\n{EMBEDDING_UNSET}'
    assert refusal(llm_model=GPT) == EMBEDDING_UNSET
    assert refusal(embedding_model=VOYAGE) == LLM_UNSET


@pytest.mark.parametrize('value', ['gpt-6-luna', 'claude-haiku-5-5', 'anthropic/gpt-6-luna', 'openai/claude-haiku-5-5',
                                   'openai/gpt-5.6-luna', 'gemini/flash', 'OPENAI/gpt-6-luna'])
def test_unknown_or_wrongly_qualified_chat_models_refuse_without_echoing_the_value(env, value):
    message = refusal(llm_model=value, embedding_model=VOYAGE)
    assert message == f'STOCK_MATES_LLM_MODEL is not a report model. Pick one of: {LLM_MENU}.'


@pytest.mark.parametrize('value', ['text-embedding-3-small', 'voyage-4-nano', 'local/text-embedding-3-small',
                                   'openai/voyage-4-nano', 'local/qwen3-embedding-8b', 'ollama/x'])
def test_unknown_or_wrongly_qualified_embedding_models_refuse(env, value):
    message = refusal(llm_model=GPT, embedding_model=value)
    assert message == f'STOCK_MATES_EMBEDDING_MODEL is not an embedding model. Pick one of: {EMBEDDING_MENU}.'


def test_a_valid_selection_passes_and_names_the_bare_chat_model(env):
    for llm, bare in ((GPT, 'gpt-6-luna'), (HAIKU, 'claude-haiku-5-5')):
        for embedding in (OPENAI_EMBEDDING, VOYAGE, QWEN):
            settings = Settings(_env_file=None, **models(llm, embedding))
            require_models(settings)
            assert llm_model_id(settings) == bare
    with pytest.raises(ModelNotSelected, match='STOCK_MATES_LLM_MODEL is not set'):
        llm_model_id(Settings(_env_file=None))


def test_the_chat_menu_is_generated_from_the_report_profiles(env, monkeypatch):
    from stock_mates.llm import model_profiles
    fake = model_profiles.profile('gpt-6-luna').model_copy(
        update={'id': 'gpt-9-test', 'backend_policy': 'report-llm-backend.fake.v1'})
    profiles = {**model_profiles._profiles(), 'gpt-9-test': fake}
    monkeypatch.setattr(model_profiles, '_profiles', lambda: profiles)
    assert 'openai/gpt-9-test' in refusal(embedding_model=VOYAGE)


def test_the_embedding_catalog_maps_each_id_to_exactly_one_profile():
    from stock_mates.research.report_planner_led_receipt import EMBEDDING_POLICIES
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    assert sorted(EMBEDDING_MODELS) == sorted([OPENAI_EMBEDDING, VOYAGE, QWEN])
    recorded = [entry.pricing.model for entry in EMBEDDING_MODELS.values()]
    assert len(set(recorded)) == len(recorded) == len({entry.profile.model for entry in EMBEDDING_MODELS.values()})
    for model_id, entry in EMBEDDING_MODELS.items():
        assert model_id == f'{entry.provider}/{entry.model_name}'
        assert entry.profile.model == entry.pricing.model == EMBEDDING_POLICIES[entry.policy_name]['model']
        assert EMBEDDING_POLICIES[entry.policy_name] == entry.policy and entry.policy['provider'] == entry.provider
        assert (entry.provider == 'local') == (entry.model_file is not None)
        assert (entry.effort, entry.service_tier) == ('none', 'default')


def test_removed_settings_are_gone_and_the_two_model_settings_have_no_default():
    removed = {'llm_backend', 'embedding_backend', 'local_embedding_model', 'report_embedding_model',
               'report_embedding_effort', 'report_embedding_service_tier'}
    assert not removed & set(Settings.model_fields)
    assert Settings.model_fields['llm_model'].default is None
    assert Settings.model_fields['embedding_model'].default is None
    assert {'local_embedding_url', 'local_embedding_model_path'} <= set(Settings.model_fields)


def test_settings_load_without_models_so_model_free_commands_keep_working(env):
    settings = load_settings()
    assert settings.llm_model is None and settings.embedding_model is None


def test_building_dependencies_without_models_refuses_even_for_replay(env, tmp_path):
    from stock_mates.workbench import lifecycle
    settings = Settings(_env_file=None, database_path=tmp_path / 'app.sqlite3')
    for options in ({}, {'replay_saved_receipts': True}):
        with pytest.raises(ModelNotSelected):
            lifecycle.build_dependencies(settings, **options)


def test_the_embedding_stage_comes_from_the_selected_model():
    from stock_mates.workbench import lifecycle
    openai = {'model': 'text-embedding-3-small', 'effort': 'none', 'service_tier': 'default'}
    assert lifecycle._report_stages(Settings(_env_file=None, **models()))['embedding'] == openai
    for model_id, recorded in ((VOYAGE, 'voyage-4-nano-q8_0'), (QWEN, 'qwen3-embedding-4b-q8_0')):
        stage = lifecycle._report_stages(Settings(_env_file=None, **models(embedding=model_id)))['embedding']
        assert stage == {**openai, 'model': recorded}


def test_selection_defaults_are_gone_from_the_stage_and_retrieval_contracts():
    from pydantic import ValidationError
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.retrieval import dense_contracts, dense_index, lancedb_contracts
    for factory in (writer.StageConfiguration, writer.PoolDirectConfiguration,
                    dense_contracts.EmbeddingProfileV1, dense_contracts.EmbeddingPricingV1):
        with pytest.raises((ValidationError, TypeError)):
            factory()
    for model in (dense_contracts.DenseQueryV1, dense_index.DenseIndexManifestV1,
                  lancedb_contracts.LanceDBIndexManifestV1):
        assert model.model_fields['profile'].is_required(), model
    assert not hasattr(dense_contracts, 'DEFAULT_LOCAL_MODEL')


def test_no_function_defaults_to_the_openai_profile_or_pricing():
    from stock_mates.llm.embeddings import OpenAIEmbeddingAdapter
    from stock_mates.retrieval import dense_incremental, lancedb_index
    for function in (OpenAIEmbeddingAdapter.__init__, lancedb_index._schema, lancedb_index._content_digest,
                     lancedb_index.prepare_lancedb_index,
                     dense_incremental.input_key, dense_incremental.scope_key):
        defaults = [p.default for p in inspect.signature(function).parameters.values() if p.default is not p.empty]
        assert not any(type(value).__name__.startswith('Embedding') for value in defaults), function


MODEL_IDS = re.compile(r'gpt-|claude|luna|haiku|sonnet|opus|text-embedding|voyage|qwen', re.IGNORECASE)
# #1181: the approved models are data, llm/model_profiles.json and llm/embedding_profiles.json. No Python file names
# one; #1205 removed the last exemption.
MODEL_DEFINITIONS = set()
MODEL_DATA = {'llm/model_profiles.json', 'llm/embedding_profiles.json'}


def _strings(tree):
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef))
                  and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    return [(node.lineno, node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings]


def test_no_model_id_is_hard_coded_outside_the_model_definitions():
    found = []
    for path in sorted(SRC.rglob('*.py')):
        relative = path.relative_to(SRC).as_posix()
        if relative in MODEL_DEFINITIONS:
            continue
        found += [f'{relative}:{line}' for line, value in _strings(ast.parse(path.read_text(encoding='utf-8')))
                  if MODEL_IDS.search(value)]
    assert found == []


def test_only_the_two_profile_files_hold_model_data():
    found = [path.relative_to(SRC).as_posix() for path in sorted(SRC.rglob('*.json'))
             if MODEL_IDS.search(path.read_text(encoding='utf-8'))]
    assert set(found) == MODEL_DATA


def test_both_profile_files_ship_in_the_package():
    import tomllib
    data = tomllib.loads((SRC.parents[1] / 'pyproject.toml').read_text(encoding='utf-8'))
    assert sorted(data['tool']['setuptools']['package-data']['stock_mates.llm']) == sorted(
        path.split('/')[1] for path in MODEL_DATA)


# ---------------------------------------------------------------- #1181: a new model is a data entry
DATA_ONLY_CHECK = r'''
import hashlib, json, sys
from pathlib import Path
from types import SimpleNamespace
root = Path(sys.argv[1])
sys.path[:0] = [str(root / 'src')]
import httpx
import stock_mates
assert Path(stock_mates.__file__).resolve().is_relative_to(root.resolve()), stock_mates.__file__
from stock_mates.config import ModelNotSelected, Settings, llm_models, require_models
from stock_mates.retrieval import dense_contracts as d, local_fingerprints as f
from stock_mates.retrieval.lancedb_contracts import LanceDBIndexManifestV3
from stock_mates.research.report_planner_led_receipt import EMBEDDING_POLICIES, backend_policy_for, embedding_policy_for
from stock_mates.research.report_pool_direct_writer import EMBEDDING_METADATA, PoolDirectConfiguration, configuration_record
from stock_mates.workbench import lifecycle
from stock_mates.llm.embeddings import LocalEmbeddingAdapter
from stock_mates.llm import anthropic_messages
chat, embedding = 'anthropic/claude-third-5-5', 'local/third-embed'
try:
    require_models(SimpleNamespace(llm_model=None, embedding_model=None))
except ModelNotSelected as error:
    menu = str(error)
assert chat in menu and embedding in menu and chat in llm_models() and embedding in d.EMBEDDING_MODELS
settings = Settings(_env_file=None, llm_model=chat, embedding_model=embedding)
require_models(settings)
stages = lifecycle._report_stages(settings)
assert stages['planner']['model'] == 'claude-third-5-5' and stages['embedding']['model'] == 'third-embed-q8_0'
configuration = PoolDirectConfiguration.model_validate(stages)
record = configuration_record(configuration)
assert record['model_metadata']['embedding'] == EMBEDDING_METADATA['third-embed-q8_0']
assert backend_policy_for(stages) == 'report-llm-backend.claude-third-5-5.v1'
assert embedding_policy_for(stages) == 'report-embedding-backend.local-third.v1'
assert EMBEDDING_POLICIES['report-embedding-backend.local-third.v1']['model'] == 'third-embed-q8_0'
entry = d.EMBEDDING_MODELS[embedding]
assert entry.profile in LanceDBIndexManifestV3.APPROVED_PROFILES and d.settings_embedding(settings)[0] == entry.profile
assert f.SANITY_MARGIN_FLOORS['third-embed-q8_0'] == 0.05
from pydantic import SecretStr
client = lifecycle._report_client(settings.model_copy(update={'anthropic_api_key': SecretStr('synthetic-only')}),
                                  'claude-third-5-5', 30.0)
assert (type(client) is anthropic_messages.AnthropicMessagesClient and client.route == chat)
client.close()
model = root / 'artifacts' / entry.model_file
fingerprint = list(entry.fingerprint) + [0.0] * (entry.profile.dimensions - len(entry.fingerprint))

def respond(request):
    if request.url.path == '/props':
        return httpx.Response(200, json={'model_path': str(model), 'build_info': 'b1-synthetic',
                                         'default_generation_settings': {'n_ctx': d.context_tokens(entry.profile)}})
    payload = json.loads(request.content)
    if request.url.path == '/tokenize':
        return httpx.Response(200, json={'tokens': [{'id': 1, 'piece': 'probe'}] * (4000 if len(payload['content']) > 1000 else 1)})
    return httpx.Response(200, json={'data': [{'index': 0, 'embedding': fingerprint}], 'model': 'm', 'object': 'list'})
adapter = LocalEmbeddingAdapter(SimpleNamespace(local_embedding_url='http://127.0.0.1:8091', local_embedding_model_path=None,
                                                external_artifacts_root=root / 'artifacts', embedding_model=embedding),
                                transport=httpx.MockTransport(respond))
assert adapter.profile == entry.profile and adapter.pin['source'] == 'shipped'
adapter.close()
print('data-only ok')
'''


def _data_only_copy(tmp_path):
    """A copy of src/stock_mates where only the two profile files change: a third report chat model (a Haiku clone)
    and a new local embedding model (the catalog's fourth entry) with its own weights file and fingerprint."""
    import hashlib
    import json
    import shutil
    target = tmp_path / 'copy' / 'src' / 'stock_mates'
    shutil.copytree(SRC, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    chat_path, embedding_path = target / 'llm' / 'model_profiles.json', target / 'llm' / 'embedding_profiles.json'
    chats = json.loads(chat_path.read_text(encoding='utf-8'))
    third = json.loads(json.dumps(next(e for e in chats['profiles'] if e['id'] == 'claude-haiku-5-5')))
    third.update(id='claude-third-5-5', backend_policy='report-llm-backend.claude-third-5-5.v1')
    chats['profiles'].append(third)
    chat_path.write_text(json.dumps(chats, indent=2), encoding='utf-8')
    weights = tmp_path / 'copy' / 'artifacts' / 'models' / 'third' / 'third.gguf'
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b'synthetic third weights')
    catalog = json.loads(embedding_path.read_text(encoding='utf-8'))
    entry = json.loads(json.dumps(next(e for e in catalog['models'] if e['id'] == VOYAGE)))
    entry['id'] = 'local/third-embed'
    entry['profile'].update(model='third-embed-q8_0', weights_sha256=hashlib.sha256(weights.read_bytes()).hexdigest())
    entry['local'].update(model_file='models/third/third.gguf', sanity_margin_floor=0.05)
    entry['receipt_policy']['name'] = 'report-embedding-backend.local-third.v1'
    entry['receipt_metadata']['source'] = 'https://example.invalid/third-embed'
    catalog['models'].append(entry)
    embedding_path.write_text(json.dumps(catalog, indent=2), encoding='utf-8')
    return target


def test_a_third_chat_model_and_a_new_embedding_model_are_data_only(tmp_path):
    import filecmp
    import os
    import subprocess
    target = _data_only_copy(tmp_path)
    changed = []
    for path in sorted(SRC.rglob('*')):
        if path.is_file() and '__pycache__' not in path.parts:
            relative = path.relative_to(SRC)
            if not filecmp.cmp(path, target / relative, shallow=False):
                changed.append(relative.as_posix())
    assert changed == ['llm/embedding_profiles.json', 'llm/model_profiles.json']
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('STOCK_MATES_')}
    env.pop('PYTHONPATH', None)
    result = subprocess.run([sys.executable, '-I', '-c', DATA_ONLY_CHECK, str(target.parents[1])], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-3000:]
    assert result.stdout.strip().endswith('data-only ok')


# ---------------------------------------------------------------- #1181: no index or run mixes embedding models
def test_a_configuration_on_another_embedding_model_refuses_with_both_models_named(tmp_path):
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS, EmbeddingModelMismatch
    from tests.test_report_planner_led_runtime import run_v2
    voyage = EMBEDDING_MODELS[VOYAGE]
    adapter = SimpleNamespace(pricing=voyage.pricing, profile=voyage.profile)
    with pytest.raises(EmbeddingModelMismatch, match='^report_embedding_binding_invalid$') as refused:
        run_v2(tmp_path, dense_configuration=SimpleNamespace(embedding_adapter=adapter))
    assert refused.value.message == ('report configuration names embedding model openai/text-embedding-3-small; '
                                     'selected local/voyage-4-nano; use the selected model')


def test_startup_refuses_report_stages_on_another_embedding_model(env, tmp_path, monkeypatch, caplog):
    from pydantic import SecretStr
    from stock_mates.retrieval.dense_contracts import EmbeddingModelMismatch
    from stock_mates.workbench import lifecycle
    root = tmp_path / 'root'
    for name in ('sec-corpus', 'receipts'):
        (root / name).mkdir(parents=True)
    settings = Settings(_env_file=None, **models(GPT, VOYAGE), database_path=tmp_path / 'app.sqlite3',
                        external_artifacts_root=root, sec_corpus_root=root / 'sec-corpus', sec_user_agent='test agent',
                        report_receipt_directory='receipts', openai_api_key=SecretStr('synthetic-only'))
    stages = lifecycle._report_stages(Settings(_env_file=None, **models(GPT, OPENAI_EMBEDDING)))
    monkeypatch.setattr(lifecycle, '_report_stages', lambda _settings: stages)
    with pytest.raises(EmbeddingModelMismatch, match='^report_embedding_binding_invalid$') as refused:
        lifecycle.build_dependencies(settings)
    assert 'selected local/voyage-4-nano' in refused.value.message and refused.value.message in caplog.text


def test_a_model_using_adapter_or_resolver_refuses_without_the_model_and_names_the_choices(env):
    from types import SimpleNamespace
    from stock_mates.llm.embeddings import LocalEmbeddingAdapter
    from stock_mates.retrieval.dense_contracts import settings_embedding
    unset = SimpleNamespace(embedding_model=None, local_embedding_url='http://127.0.0.1:8091')
    for call in (lambda: settings_embedding(unset), lambda: LocalEmbeddingAdapter(unset)):
        with pytest.raises(ModelNotSelected, match='^STOCK_MATES_EMBEDDING_MODEL is not set') as error:
            call()
        assert EMBEDDING_MENU in str(error.value)
