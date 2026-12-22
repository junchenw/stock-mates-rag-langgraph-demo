"""#1179: a report model is chosen by data, its provider by the profile, and a new model is a profile entry."""
from copy import deepcopy
from hashlib import sha256
import json
from decimal import Decimal

import pytest

from tests.model_selection import GPT, HAIKU, models
from stock_mates.config import Settings
from stock_mates.llm import model_profiles
from stock_mates.research.canonical import canonical_json_bytes_v1
from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
from tests.test_report_planner_led_runtime import HAIKU_STAGE, HaikuClient, run_v2, sqlite_fixture

# Captured on main 547a5639 before #1179 for the product configurations below (Haiku: writer parameters v3; planner reservation request digest; each later call's request and wire
# digests; SHA-256 of the canonical record fields that do not depend on paths or times). #1107 changed only `capacity`:
# deleting filing captions removed their receipt and source-closure allowances; every request digest is unchanged.
# #1101 changed only `capacity` again: the digit-name hint's bytes are reserved for every issuer, so the pool byte limit
# shrinks; every request digest is unchanged for these non-digit issuers.
# #1227 changed GPT's `writer_stage` (parameters v3) and `capacity` (v2 with model_profile) only; requests unchanged.
# #1227 PR 2 (T1) changed GPT's `tariff` (two tiers) and so its `accounting` (base-tier prices); requests unchanged.
# #1224 changed only `capacity` for both backends (v3: no growth reserve, so the pool limit rises); requests unchanged.
# #1267 changed only `capacity` for both backends (receipt_bytes: the per-share part's allowance); requests unchanged.
# #1290 recaptured: the one research-stage planner request replaces the topic planner's; its topics change the
# section-plan and writer requests; capacity (the planner's other-stage bound) and accounting (one planner call) change.
# #1292 revision: the writer's context drops the company view (writer digests only; the structure requests are
# byte-identical). #1292 recaptured: the research request (questions without objective or priority, the stage-neutral core) and the
# structure stage, which replaces the section plan on the planner's journal; the writer reads the research context in
# place of the brief; capacity (the context reserve and the structure forecast) changes; accounting is unchanged.
# #1314 changed the structure request only (six rows per section in its prompt and schema) and so `capacity` (the
# structure stage's request bound); writer requests and every other field are unchanged.
# #1318 changed the structure request only (economics and competition coverage areas in its prompt and map schema)
# and so `capacity`; writer requests, accounting and every other field here are unchanged.
# #1322 changed only `capacity` (the longer shared repair line reserved in the structure forecast); no repair runs here,
# so every request is unchanged.
# #1349 changed only `capacity` for both backends (the forecast's base is the section request, 4,551 bytes less of fixed
# extras, and the selector placeholder is gone); every request digest is unchanged.
# #1394 M7 changed only the research request (its view is report-inventory-view.v3; the fixture's one 10-K is offered
# whole); the structure and writer requests and these fields are unchanged.
# #1395 changed only `capacity` for both backends (the receipt forecast reserves the derived figure block); every request
# digest is unchanged.
# #1397: the writer request (numeric v9 prompt) and capacity (its shorter bytes) change; planner and structure
# requests are unchanged. #1398: the writer request (figure lines, depth block, no claim count) and capacity (their
# reserves) change; planner and structure requests are unchanged. #1432 numeric v10: the writer request (its policy
# label, one byte longer) and capacity change; planner and structure requests are unchanged. #1432 specifics v16: the
# writer request (the reworded checklist) and capacity (its reserve) change; planner and structure are unchanged.
# #1465 A2 (context v3, planner v5): every request changes for both backends (the eight area code needs and two
# question slots re-rank the topics); capacity follows the larger research request; the pool limit is unchanged.
# #1465 8+6 (planner v6, six question slots): only the research request and capacity change for both backends; the
# fixture asks fewer than three questions, so structure and writer requests and the pool limit are unchanged.
# #1481 planner fix B (the concentration question instruction): only the research request and capacity change for
# both backends; structure and writer requests and the pool limit are unchanged.
# Numeric v11 (N5 dropped): the writer request (its policy label, same length) changes; capacity and every other field
# are unchanged.
# #1490 analysis mode: capacity (its request bound and receipt reserve) and accounting (one more call) change; every
# factual request is unchanged.
# #1567: the v17 writer checklist moves both writer requests (gpt was dd33d6c5..., haiku 7aca44b6.../acba0044...) and
# the capacity field (its checklist reserve grows; GPT's request-room pool limit 444750 -> 443992, Haiku's stays).
# #1545 notes-scope v16: only capacity changes (the 10-K source's empty tagged ranges add 24 bytes to the source
# closure); every request is unchanged.
# #1571: only capacity changes (the 10-K source's empty sealed figures add 18 bytes to largest_source_object_bytes and
# source_closure_bytes); every request is unchanged.
BASE = {
    'gpt': {
        'planner': 'ff4ecc4f7a1cd5fbe85cefcad6c308ac080498164ecff8e64b6192f88c0e41d8',
        'calls': [('structure', '6161afe465421f4c49c2bcc9113149cff748ed7893d6d7a7adecf15433017cbb', None),
                  ('writer', '862d431ef29c8d0d74a1dbf22c4e3a99da9c2466a625def8ed23b8be00909fb0', None)],
        'fields': {'writer_stage': 'de210814bd8160099c1e5810c2b3c60c2f304f92393d811bd84641f5eb1600cf',
                   'llm_backend_policy': 'cadebc7c898d22ba3780fcf5ee90758f4b928863eb97dbf9d9d5864efc4cd0fe',
                   'tariff': '0d5a1f554faba31b0dec4d8375128687fe602b0fe530d2d14d5f1fbbb85987be',
                   'capacity': '0025153c3a4f38e1be445d52c474dc12bf4497eefc136b60b46b538adf13e341',
                   'accounting': 'e74a6f4852ce15fcee79e5a46566a8af531c81fef663fd084aa58368e9f37bb0'}},
    'haiku': {
        'planner': '93d14e1298e2129dd8b65e2d6e1fe49fc19371732547fe730ef9c974b095b309',
        'planner_wire': '835ad891cf22d6f76d61b46be1305eb318925aa1860c09d8fc24a61373fce791',
        'calls': [('structure', '35506b02b59894f350dcfeb50e9d0218c8c26d3aa0454002600d91a54dcb6c56',
                   'df92255aaeb814f87e28c8746a25606491be5342dfaff65bf87b876aa8fa7650'),
                  ('writer', '8c95d89cc831ac14fdff4ca5d6f27f11429eaa1da138b644b219c6f8eb40584b',
                   '4b491de6daa899566993161ee415f7870cdd396539a2a6428956c80827f12f3c')],
        'fields': {'writer_stage': '9549aaae64a89df7f6f5d93f11564869ed533867943484119f03df280e1bc0db',
                   'llm_backend_policy': 'b4c07a6bff73cee5d548fba32967ff0277cc1c0649d193e405c3738febbb42a8',
                   'tariff': '3d03f2f5cc4b507819b60d9ec78d023e17c6a7e90c1ca80576997c4a9e46e0f4',
                   'capacity': '44c5d8541b8766e084418af5b1b444c048e9e7f0a9e8f8b40af0d093a236def6',
                   'accounting': 'e74a6f4852ce15fcee79e5a46566a8af531c81fef663fd084aa58368e9f37bb0'}},
}
STAGES = {
    'gpt': {'parameter_policy': 'report-pool-direct-writer-parameters.v3',
            'planner': {'model': 'gpt-6-luna', 'effort': 'medium', 'service_tier': 'default'},
            'writer': {'model': 'gpt-6-luna', 'effort': 'medium', 'service_tier': 'default'},
            'embedding': {'model': 'text-embedding-3-small', 'effort': 'none', 'service_tier': 'default'},
            'max_completion_tokens': 32768, 'request_bound_bytes': 786432, 'visible_output_bound_bytes': 65536},
    'haiku': {'parameter_policy': 'report-pool-direct-writer-parameters.v3',
              'planner': HAIKU_STAGE, 'writer': HAIKU_STAGE,
              'embedding': {'model': 'text-embedding-3-small', 'effort': 'none', 'service_tier': 'default'},
              'max_completion_tokens': 128000, 'request_bound_bytes': 786432, 'visible_output_bound_bytes': 65536},
}
KEYS = dict(openai_api_key='synthetic-only', anthropic_api_key='synthetic-only')


def _fingerprint(record):
    calls = [e for e in (*record['planner_events'][2:], *record['writer_attempts'])
             if e.get('outcome') == 'returned_unvalidated']
    return {'planner': record['planner_events'][0]['request_digest'],
            'planner_wire': record['planner_events'][1].get('wire_request_digest'),
            'calls': [(e.get('step', e['stage']), e.get('request_digest', record['planner_events'][2]['request_digest']),
                       e.get('wire_request_digest')) for e in calls],
            'fields': {key: sha256(canonical_json_bytes_v1(record[key])).hexdigest() for key in BASE['gpt']['fields']}}


@pytest.mark.parametrize('name', ['gpt', 'haiku'])
def test_requests_and_receipt_values_stay_byte_identical(tmp_path, name):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    from stock_mates.workbench import lifecycle
    settings = Settings(_env_file=None, **models(GPT if name == 'gpt' else HAIKU))
    configuration = PoolDirectConfiguration.model_validate(lifecycle._report_stages(settings))
    assert configuration.model_dump(mode='json') == STAGES[name]
    receipt, _, _ = run_v2(tmp_path, None if name == 'gpt' else HaikuClient(), configuration=configuration)
    assert _fingerprint(receipt.record) == {'planner_wire': None, **BASE[name]}
    # #1465 D-4, recalculated on the split (writer v16, no key-metric reserve): GPT's request-room pool and Haiku's
    # budget-bound pool, pinned at their measured values.
    assert receipt.record['capacity']['pool_byte_limit'] == {'gpt': 443992, 'haiku': 205555}[name]
    verify_planner_receipt(receipt)


def _third_profile(tmp_path, monkeypatch, source, model):
    """Adds `model` to a copy of the profile file: data only, no code edit."""
    raw = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))
    entry = deepcopy(next(e for e in raw['profiles'] if e['id'] == source))
    entry.update(id=model, backend_policy=f'report-llm-backend.{model}.v1')
    entry['capacity']['metadata_identity'] = f'test-model-capacity.{model}.v1'
    # Doubled input prices: the metadata's cache-write rate and every tier (#1227: tiers follow the metadata).
    for tier in entry['tariff']['tiers']:
        tier['input_micro_usd_per_million'] *= 2
    entry['report_metadata']['cache_write_usd_per_million'] = str(Decimal(entry['report_metadata']['cache_write_usd_per_million']) * 2)
    raw['profiles'].append(entry)
    path = tmp_path / 'model_profiles.json'
    path.write_text(json.dumps(raw), encoding='utf-8')
    monkeypatch.setattr(model_profiles, 'PATH', path)
    model_profiles._load.cache_clear()
    return entry


@pytest.fixture
def profiles_reset():
    yield
    model_profiles._load.cache_clear()


@pytest.mark.parametrize('source,model,provider', [('gpt-6-luna', 'gpt-test-luna', 'openai'),
                                                   ('claude-haiku-5-5', 'claude-test-5-5', 'anthropic')])
def test_a_third_model_is_a_profile_entry_and_a_setting(tmp_path, monkeypatch, profiles_reset, source, model, provider):
    from stock_mates.research.report_planner_led_receipt import policy_tariff, verify_planner_receipt
    from stock_mates.research.report_planner_led_runtime import validate_planner_clients
    from stock_mates.workbench import lifecycle
    entry = _third_profile(tmp_path, monkeypatch, source, model)
    settings = Settings(_env_file=None, **models(f'{provider}/{model}'), **KEYS)
    configuration = PoolDirectConfiguration.model_validate(lifecycle._report_stages(settings))
    tier = entry['service_tier']
    assert configuration.planner == configuration.writer
    assert configuration.writer.model_dump() == {'model': model, 'effort': 'medium', 'service_tier': tier}
    client = lifecycle._report_client(settings, model, 30.0)
    assert (client.provider, client.model, client.route, client.max_retries) == (provider, model, f'{provider}/{model}', 0)
    assert type(client).__name__ == {'openai': 'LiteLLMClient', 'anthropic': 'AnthropicMessagesClient'}[provider]
    # One model per run: a same-provider planner on another model would be priced at the writer's policy.
    from stock_mates.research.report_pool_direct_writer import configuration_record
    with pytest.raises(ValueError, match='^report_model_metadata_unavailable$'):
        configuration_record(configuration.model_copy(update={'planner': configuration.planner.model_copy(
            update={'model': source})}))
    validate_planner_clients(configuration, client, client)
    assert lifecycle._answer_client(settings).model == model  # answer mode follows the backend on both (#1289)
    fake = type('ThirdClient', (HaikuClient,), dict(provider=provider, model=model, route=f'{provider}/{model}',
                                                    returned_model=model, returned_service_tier=tier))()
    receipt, _, _ = run_v2(tmp_path, fake, configuration=configuration)
    record = receipt.record
    assert record['llm_backend_policy'] == entry['backend_policy']
    assert record['tariff'] == entry['tariff'] == policy_tariff(entry['backend_policy'])
    calls = [e for e in (*record['planner_events'], *record['writer_attempts'])
             if e.get('outcome') == 'returned_unvalidated']
    assert all(e['model'] == model and ('wire_request_digest' in e) == (provider == 'anthropic') for e in calls)
    verify_planner_receipt(receipt)


@pytest.mark.parametrize('value', ['anthropic', 'openai', 'gpt-5.6-luna', 'openai/gpt-5.6-luna', 'gpt-6-luna', 'unknown-model'])
def test_the_llm_model_setting_names_a_report_model(value):
    from stock_mates.config import ModelNotSelected
    from stock_mates.workbench import lifecycle
    unchecked = Settings(_env_file=None, **models(value))
    for call in (lifecycle._chat_backend_stages, lifecycle._answer_client):
        with pytest.raises(ModelNotSelected, match='^STOCK_MATES_LLM_MODEL is not a report model'):
            call(unchecked)


def test_policies_and_providers_come_from_the_profile():
    from stock_mates.llm.chat_providers import CHAT_PROVIDERS
    from stock_mates.workbench.lifecycle import _PROVIDER_CLIENTS
    assert set(_PROVIDER_CLIENTS) == set(CHAT_PROVIDERS)
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.llm.chat_providers import ChatProvider, policy_provider
    # #1292: no provider-keyed planner behaviour remains; a provider names its key, wire digest and endpoint only.
    assert set(ChatProvider.__dataclass_fields__) == {'api_key_setting', 'wire_body', 'planner_endpoint'}
    for call in (lambda: policy_provider('report-llm-backend.none.v1'),
                 lambda: receipts.policy_tariff('report-llm-backend.none.v1'), lambda: receipts.policy_tariff(None)):
        with pytest.raises(ValueError, match='^report_backend_policy_unknown$'):
            call()


@pytest.mark.parametrize('change', [
    lambda profiles: profiles[2].update(backend_policy=profiles[0]['backend_policy']),  # one policy, two models
    lambda profiles: profiles[2].pop('service_tier'),
    lambda profiles: profiles[2].update(service_tier='standard'),  # not one of its metadata tiers
    lambda profiles: profiles[0].pop('stage_efforts') and profiles[0].pop('allowed_efforts'),
    lambda profiles: profiles[1].update(backend_policy='report-llm-backend.unpriced.v1'),  # no framing
    lambda profiles: profiles[2].update(litellm_forwarded_efforts=['low', 'ultra'])])  # not an allowed effort
def test_an_incomplete_report_profile_fails_closed(tmp_path, monkeypatch, profiles_reset, change):
    raw = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))
    assert [p['id'] for p in raw['profiles']] == ['claude-haiku-5-5', 'gpt-5.6-luna', 'gpt-6-luna']
    change(raw['profiles'])
    path = tmp_path / 'model_profiles.json'
    path.write_text(json.dumps(raw), encoding='utf-8')
    monkeypatch.setattr(model_profiles, 'PATH', path)
    model_profiles._load.cache_clear()
    with pytest.raises(ValueError, match='model_profiles_invalid'):
        model_profiles.profile('gpt-6-luna')


@pytest.mark.parametrize('model,effort,forwarded', [
    ('openai/gpt-6-luna', 'low', True), ('openai/gpt-6-luna', 'medium', True), ('openai/gpt-6-luna', 'high', False),
    ('openai/gpt-5.6-luna', 'low', False), ('openai/unknown-model', 'low', False),
    ('anthropic/gpt-6-luna', 'low', False)])
def test_litellm_forwards_the_efforts_the_profile_lists(monkeypatch, model, effort, forwarded):
    monkeypatch.setenv('LITELLM_LOCAL_MODEL_COST_MAP', 'True')
    import litellm
    from stock_mates.llm import _provider_attempts
    from stock_mates.llm.client import _default_completion
    from tests.test_llm_client import completion_response
    captured = []
    monkeypatch.setattr(litellm, 'completion', lambda **kwargs: captured.append(kwargs) or completion_response())
    monkeypatch.setattr(_provider_attempts, 'install_openai_attempt_bridge', lambda: None)
    _default_completion(model=model, reasoning_effort=effort)
    assert captured[0].get('allowed_openai_params') == (['reasoning_effort'] if forwarded else None)


# #1185: captured on main b6cd5b9a before the replay-only policy versions were deleted. Every request digest of the run,
# and the SHA-256 of every receipt field except planner_events (which carries times and paths), must stay byte-identical.
# #1107 recaptured on main 9a4ecbbd plus the caption deletion: calls identical; the receipt drops
# financial_caption_policy, the caption records and the fallback notice, and capacity shrinks by the caption allowances.
# #1110 recaptured on main 745ed3a2 plus net cash / net debt: calls identical for both backends; only
# financial_key_metric_policy (v4 -> v5), report and saved_report change, by one net-debt gap line; capacity unchanged.
# #1196 recaptured on main 14ea7d71 plus short-term borrowings: calls, capacity, report and saved_report identical
# for both backends (this run's block shows no figure); only financial_key_metric_policy (v5 -> v6) changes.
# #1101 recaptured on main baa1d09b plus the digit-name hint: calls identical for both backends; only
# writer_specifics_policy (v10 -> v11) and capacity (the hint's reserve) change.
# #1145 recaptured on main 0356c1e2 plus 10-K/10-Q-only reports: calls identical for both backends; only
# filing_freshness.policy (v2 -> v3) changes.
# #1215 recaptured on 6bddff84 plus notes-scope v9 and pool-priority v7: calls identical; only report_scope_policy
# (v8 -> v9) and pool_priority_policy (v6 -> v7) change.
# #1217 recaptured on 0a6a5c50 plus key-metrics v7: calls identical for both backends (this run's block shows no
# stand-in line); only financial_key_metric_policy (v6 -> v7) changes.
# #1216 recaptured on 85c2f99a plus pool-priority v8: calls identical for both backends; only pool_priority_policy
# (v7 -> v8) and capacity (the reserved must-keep gap tokens) change.
# #1219 recaptured on a0e75b6b plus pool-priority v9: the planner request is identical; the section-plan and writer
# requests change by the lean writer rows (each opening with its `ID` alias) only, and capacity changes (Haiku's pool budget is 205,555 writer-visible
# bytes; GPT's per-row growth reserve shrinks); every other field is identical, and both receipts verify.
# #1227 recaptured on db2c786b plus one capacity path: Haiku is identical; GPT's calls are identical and only
# writer_stage (writer parameters v1 -> v3, same 32,768 cap) and capacity (v1 -> v2 with its model_profile) change.
# #1227 PR 2: GPT's tariff and accounting move (T1); Haiku is unchanged.
# #1221 recaptured on 69899b03 plus pool-priority v10: calls identical for both backends; only pool_priority_policy
# (v9 -> v10) changes (this run's pool has no page-furniture table).
# #1224 recaptured on 3d166f15 plus capacity v3: calls identical for both backends; only capacity changes.
# #1220 recaptured on 7c16f199 plus pool-priority v11: calls identical for both backends; only pool_priority_policy
# (v10 -> v11) changes (this run's pool is under its limit).
# #1242 recaptured on a842dd38 plus notes-scope v10: calls identical for both backends; only report_scope_policy
# (v9 -> v10) and capacity (receipt_bytes +1, the longer version string) change.
# #1243 recaptured on 99b3a158 plus pool-priority v12: calls identical for both backends; only pool_priority_policy
# (v11 -> v12) changes (this run's pool has no debt note).
# #1250 recaptured on d871fc54 plus notes-scope v11: calls identical for both backends; only report_scope_policy
# (v10 -> v11) changes (same length, so capacity is unchanged).
# #1262 recaptured on 66e8a262 plus notes-scope v12: calls identical for both backends; only report_scope_policy
# (v11 -> v12) changes (same length, so capacity is unchanged).
# #1252 recaptured on ae874115 plus notes-scope v13: calls identical for both backends; only report_scope_policy
# (v12 -> v13) changes (same length, so capacity is unchanged).
# #1267 recaptured on 492335c5 plus segment lines v3 and key metrics v8: calls identical for both backends; only
# financial_segment_policy (v2 -> v3), financial_key_metric_policy (v7 -> v8), segment_observations (the per-share
# part, here source_unavailable), report and saved_report (the diluted EPS gap line is gone) and capacity change.
# #1286 recaptured on 788d6b53 plus inventory v2, view v2 and segment lines v4: calls identical for both backends;
# only capacity (the picked part's receipt bound), financial_segment_policy (v3 -> v4), planner_picks (the inventory
# and view policies), segment_observations (an empty picked part) and report (an empty picked block; answer text and
# saved_report unchanged) change.
# #1290 recaptured: the plan record replaces brief, planner_response and planner_picks, with the request changes above.
# #1310 recaptured on 93f52f6a plus pool-priority v14: calls identical for both backends; only pool_priority_policy
# (v13 -> v14) changes (same length, so capacity is unchanged).
# #1292 recaptured on f65d41f9 plus the structure stage: the planner journal holds the research and structure calls
# (report_plan and section_plan_repair_policy are gone; research_context is new), with the request changes above.
# #1314: the structure request (six rows per section) and capacity change; every other field is unchanged.
# #1260 recaptured on 59e3ef3d plus cache pricing: calls identical for both backends; only tariff (uncached and
# cache-read rates), accounting (cache read and write counts), and writer_stage and writer_attempts (the metadata's
# cache_read_usd_per_million) change.
# #1318: the structure request and capacity, plus plan, report_coverage, report and saved_report (the structure
# record's eight-area map and two more coverage lines), recaptured on the merge with #1260; writer requests,
# tariff and accounting are #1260's.
# #1349 recaptured on ff715d6d plus writer safety v4: calls identical for both backends; only writer_safety_policy
# (v3 -> v4) changes (same length, so capacity is unchanged).
# #1349 PR 2 recaptured on cfd8219a: calls identical for both backends; only capacity (the section-request forecast
# base, no selector placeholder) and saved_report (research-journey.v2, no turn-chain fields) change.
# #1322 recaptured on f4805dc2: calls identical for both backends; only capacity (the longer shared repair line in
# the structure forecast), plan (report-planner.v3) and retrieval (its bound plan digests) change.
# #1384 recaptured on 31208e7f: calls identical for both backends; only repair_policy (report-numeric-repair.v9 -> v10)
# changes; capacity is unchanged.
# #1402 recaptured on 1e9ccadd: calls identical for both backends; only financial_segment_policy
# (report-segment-lines.v4 -> v5) changes; capacity is unchanged.
# #1394 M2 recaptured on 705df4ce (then recaptured on the merge with 656ea1ca, below): calls identical for both backends; only plan (report-planner.v4) and retrieval (its
# bound plan digests) change; the fixture has no admitted untagged need row, so its gaps are unchanged.
# #1394 M3: calls identical for both backends; only pool_priority_policy (v14 -> v15) changes; the fixture 10-K
# admits its notes, so it carries no annual-notes limitation.
# #1394 M8: calls identical for both backends; only plan and retrieval (need retrieval v3, topic retrieval v2) change.
# #1394 M7: only the research request (view v3) changes, and so plan and retrieval (its bound plan digests).
# #1395 recaptured on the merge with b3a8ffc7: calls identical for both backends; only capacity (the derived block's
# reserve), financial_derived_policy (new), financial_key_metric_policy (v9), financial_segment_policy (v6), report and
# saved_report (the derived figure lines, their claims and citations) change.
# #1394 recaptured on the merge with 656ea1ca: the union of the #1394 and #1395 changes above, nothing else.
# #1397 recaptured on 313e6ce4: calls identical for both backends except the writer request (numeric v9 prompt);
# only capacity (the shorter writer prompt; Haiku's pool limit unchanged), numeric_policy (v8 -> v9), repair_policy
# (v10 -> v11), writer_specifics_policy (v11 -> v12) and writer_attempts (their request digests) change.
# #1398 recaptured on main 23b14a19 (main reproduced its #1397 pins): calls identical except the writer request; only
# capacity, report (the new depth record), repair_policy (v11 -> v12), writer_specifics_policy (v12 -> v14) and
# writer_attempts change; saved_report is unchanged.
# #1131 recaptured on 93919767: calls identical for both backends; only financial_key_metric_policy (v9 -> v10)
# changes (the fixture prints no debt parts without a total, so its limitations are unchanged).
# #1432 recaptured on main ece6d936 (after #1131): calls identical except the writer request; only capacity,
# writer_specifics_policy (v14 -> v15) and writer_attempts change; report and saved_report are unchanged.
# #1432 numeric v10 recaptured on main 0b280dc4: every call is identical except the writer request (its policy label).
# #1432 specifics v16 recaptured on main edb46d3d: every call is identical except the writer request (the checklist);
# capacity follows the checklist reserve.
# #1458 recaptured on main c5bba6be: calls identical for both backends; only financial_derived_policy (v1 -> v2)
# changes (the fixture prints no year-over-year change line, so report and saved_report are unchanged).
# #1463 recaptured on main 99abec1c (main reproduced its #1458 pins): every call is identical for both backends; only
# withholding (writer-claim-withholding.v4 -> v5) changes (the fixture's draft has no meaning finding).
# #1464 recaptured on 239ce2e9 plus notes-scope v14 and coverage v6: calls identical for both backends; only
# report_scope_policy (v13 -> v14) and report_coverage (its policy name) change; the report itself is identical.
# #1465 A2 recaptured on main 24ae978c plus context v3 and planner v5: the planner, structure and writer requests change
# for both backends; changed fields: capacity, company_context, package, plan, pool, pool_inputs, rankings, report,
# research_context, retrieval, saved_report, writer_attempts. pool_byte_limit is unchanged (Haiku 205555, GPT 444750).
# #1465 8+6 (planner v6) recaptured on 7ff4c186: changed fields plan, retrieval and capacity for both backends.
# #1481 v16 recaptured on aef0755b: calls identical for both backends; changed fields pool_priority_policy only.
# #1481 CL and planner fix B: the research request changes for both backends; changed fields capacity only (the
# fixture's pool is identical under CL).
# Numeric v11 recaptured on main 362e1542: the writer request (its numeric policy label) and the recorded numeric
# policy change for both backends.
# #1490 analysis v5 (simplified writer) recaptured: calls and every other field identical for both backends to v4;
# only analysis changes (its policy and request prompt).
# #1543 notes-scope v15 recaptured on 6f7771a0: calls and every other field identical for both backends; only
# report_scope_policy (v14 -> v15) changes (the fixture retains no 10-Q, so no source carries tagged ranges).
# #1545 notes-scope v16 recaptured on b7b1c50e (main reproduced its #1543 pins): calls identical for both backends;
# only report_scope_policy (v15 -> v16), sources (the fixture 10-K now carries its empty tagged ranges) and capacity
# (largest_source_object_bytes and source_closure_bytes, +24 bytes for that key) change.
# #1567 specifics v17: the writer requests and capacity change for both backends (the checklist); the fixture has no
# scale caption, so no pool row gains a scale and every other field is identical (checked with scale_fields stubbed).
# #1571 sealed figures: calls identical for both backends; only sources (the fixture 10-K now carries its empty
# xbrl_figures) and capacity (largest_source_object_bytes and source_closure_bytes, +18 bytes for that key) change.
# #1605 key metrics v11: calls and every other field identical for both backends; only financial_key_metric_policy
# (v10 -> v11) changes (the fixture retains no key-metric records; checked by restoring that one field).
# #1608 withholding v6: calls and every other field identical for both backends; only withholding.policy (v5 -> v6)
# changes (the fixture has no notes caption; checked by restoring that one field).
WHOLE_RUN = {'gpt': '577aec16c4f111c3752b0777a1b7df8be37ed304ecc7ad4fdf8048069eb7dc0c',
             'haiku': 'b9b9b90621d645649f68e57933430a8d79c7bbab4eaee69ae2964b0c644cfcf5'}
# The fixture's index build records an SQLite version in its identity (build_id, build and binding digests); pin
# the one WHOLE_RUN was captured with so the digests do not follow the host's SQLite (#1393: macOS 3.53.1,
# ubuntu-latest 3.46.1).
WHOLE_RUN_SQLITE = '3.53.1'


@pytest.mark.parametrize('name', ['gpt', 'haiku'])
def test_every_request_and_receipt_field_stays_byte_identical(tmp_path, name):
    from stock_mates.workbench import lifecycle
    settings = Settings(_env_file=None, **models(GPT if name == 'gpt' else HAIKU))
    configuration = PoolDirectConfiguration.model_validate(lifecycle._report_stages(settings))
    record = run_v2(tmp_path, None if name == 'gpt' else HaikuClient(), configuration=configuration,
                    database=sqlite_fixture(tmp_path, sqlite_version=WHOLE_RUN_SQLITE))[0].record
    calls = [[e.get('stage'), e.get('request_digest'), e.get('wire_request_digest')]
             for e in (*record['planner_events'], *record['writer_attempts'])]
    fields = {key: sha256(canonical_json_bytes_v1(value)).hexdigest()
              for key, value in record.items() if key != 'planner_events'}
    assert sha256(canonical_json_bytes_v1({'calls': calls, 'fields': fields})).hexdigest() == WHOLE_RUN[name]
