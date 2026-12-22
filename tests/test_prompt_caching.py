"""#1260: prompt caching for Q&A answers (Anthropic only, by profile) and usage accounting that prices cache reads,
cache writes and uncached input at their own rates. Reservations and ceilings stay upper bounds."""
import json

import pytest

from stock_mates.llm.schemas import LLMCompletionControls, LLMMessage

HAIKU, GPT = 'claude-haiku-5-5', 'gpt-6-luna'
CONTROLS = LLMCompletionControls(max_completion_tokens=100, reasoning_effort='medium', response_format={
    'type': 'json_schema', 'json_schema': {'name': 'x', 'strict': True, 'schema': {
        'type': 'object', 'properties': {'a': {'type': 'string'}}, 'required': ['a'], 'additionalProperties': False}}})


def _messages(hint=None):
    return [LLMMessage(role='system', content='rules'),
            LLMMessage(role='user', content='{"stable":1,"question":"q"}', cache_prefix_chars=hint)]


# ---------------------------------------------------------------- the hint never leaves the process unasked

def test_the_hint_is_excluded_from_every_message_dump():
    plain = LLMMessage(role='user', content='abc')
    hinted = LLMMessage(role='user', content='abc', cache_prefix_chars=1)
    assert hinted.model_dump() == plain.model_dump() == {'role': 'user', 'content': 'abc'}
    assert hinted.model_dump(mode='json') == plain.model_dump(mode='json')
    assert hinted.cache_prefix_chars == 1


# ---------------------------------------------------------------- Anthropic wire

def test_haiku_profile_caches_for_five_minutes_and_gpt_never():
    from stock_mates.llm.model_profiles import profile
    assert profile(HAIKU).prompt_cache_ttl == '5m'
    assert profile(GPT).prompt_cache_ttl is None


def test_a_hinted_message_splits_into_two_blocks_with_the_breakpoint_on_the_stable_prefix():
    from stock_mates.llm.anthropic_messages import wire_body
    content = _messages()[1].content
    cut = content.index(',"question":')
    body = json.loads(wire_body(HAIKU, _messages(cut), CONTROLS))
    blocks = body['messages'][0]['content']
    assert blocks == [{'type': 'text', 'text': content[:cut], 'cache_control': {'type': 'ephemeral'}},
                      {'type': 'text', 'text': content[cut:]}]
    assert ''.join(b['text'] for b in blocks) == content
    assert body['system'] == 'rules' and 'cache_control' not in body


def test_without_a_hint_or_without_the_profile_value_the_wire_is_unchanged(monkeypatch):
    from stock_mates.llm import anthropic_messages as A, model_profiles
    plain = A.wire_body(HAIKU, _messages(), CONTROLS)
    assert json.loads(plain)['messages'][0]['content'] == _messages()[1].content
    item = model_profiles.profile(HAIKU)
    monkeypatch.setattr(model_profiles, 'profile',
                        lambda model: item.model_copy(update={'prompt_cache_ttl': None}) if model == HAIKU else None)
    assert A.wire_body(HAIKU, _messages(5), CONTROLS) == plain


@pytest.mark.parametrize('hint', [0, len(_messages()[1].content), -1, True])
def test_a_hint_that_leaves_an_empty_block_is_refused(hint):
    from stock_mates.llm.anthropic_messages import wire_body
    with pytest.raises(ValueError):
        wire_body(HAIKU, _messages(hint), CONTROLS)


def test_the_split_adds_fewer_bytes_than_the_framing_allowance_in_tokens():
    # Bytes bound tokens under the profile's counter, so a byte count under the token allowance fits it.
    from stock_mates.llm.anthropic_messages import wire_body
    from stock_mates.llm.model_profiles import profile
    extra = len(wire_body(HAIKU, _messages(5), CONTROLS)) - len(wire_body(HAIKU, _messages(), CONTROLS))
    assert 0 < extra < 128 < profile(HAIKU).framing_tokens


def test_anthropic_usage_reports_cache_reads_and_writes_inside_prompt_tokens():
    from stock_mates.llm.anthropic_messages import _usage
    assert _usage({'input_tokens': 5, 'output_tokens': 2, 'cache_creation_input_tokens': 7,
                   'cache_read_input_tokens': 11}) == {
        'prompt_tokens': 23, 'completion_tokens': 2, 'total_tokens': 25, 'cache_read_tokens': 11,
        'cache_write_tokens': 7}
    assert _usage({'input_tokens': 5, 'output_tokens': 2})['cache_write_tokens'] == 0


def test_safe_usage_metadata_keeps_the_cache_counts():
    from stock_mates.observability import safe_usage_metadata
    assert safe_usage_metadata({'prompt_tokens': 3, 'completion_tokens': 1, 'total_tokens': 4, 'cache_read_tokens': 2,
                                'cache_write_tokens': 1, 'other': 9}) == {
        'prompt_tokens': 3, 'completion_tokens': 1, 'total_tokens': 4, 'cache_read_tokens': 2, 'cache_write_tokens': 1}


# ---------------------------------------------------------------- OpenAI (LiteLLM): wire unchanged, reads recorded

def test_litellm_kwargs_are_byte_identical_with_the_hint_set():
    from stock_mates.llm import LiteLLMClient
    from tests.test_llm_client import completion_response, make_settings
    calls = []

    def fake(**kwargs):
        calls.append(json.dumps({k: v for k, v in kwargs.items() if k != 'api_key'}, sort_keys=True, default=str))
        return completion_response(text='{"a":"x"}')
    client = LiteLLMClient(make_settings(), model='openai/gpt-6-luna', timeout_seconds=5, completion_fn=fake,
                           max_retries=0)
    client.complete(_messages(), controls=CONTROLS)
    client.complete(_messages(5), controls=CONTROLS)
    assert calls[0] == calls[1] and 'cache_prefix_chars' not in calls[1]


def test_litellm_drops_provider_supplied_top_level_cache_counts():
    from stock_mates.llm import client as C
    usage = C._extract_usage_metadata({'usage': {'prompt_tokens': 40, 'completion_tokens': 2, 'total_tokens': 42,
                                                 'cache_read_tokens': 39, 'cache_write_tokens': 1}})
    assert 'cache_read_tokens' not in usage and 'cache_write_tokens' not in usage


def test_a_non_anthropic_cache_ttl_and_a_read_rate_above_input_refuse():
    from stock_mates.llm import model_profiles as M
    gpt = M.profile(GPT).model_dump()
    with pytest.raises(ValueError, match='model_profile_prompt_cache_invalid'):
        M.ModelProfile.model_validate({**gpt, 'prompt_cache_ttl': '5m'})
    haiku = M.profile(HAIKU).model_dump()
    with pytest.raises(ValueError, match='model_profile_tariff_invalid'):
        M.ModelProfile.model_validate({**haiku, 'report_metadata': {**haiku['report_metadata'],
                                                                     'cache_read_usd_per_million': '0.20'}})


def test_inconsistent_cache_counts_are_not_totalled():
    from stock_mates.research.report_planner_led_receipt import usage_accounting
    event = {'stage': 'writer', 'outcome': 'returned_unvalidated', 'provider_attempt_count': 1, 'usage_metadata': {
        'prompt_tokens': 10, 'completion_tokens': 1, 'total_tokens': 11, 'cache_read_tokens': 20,
        'cache_write_tokens': 0}}
    got = usage_accounting([event], policy='report-llm-backend.anthropic.v1')
    assert (got['cache_read_tokens'], got['cache_write_tokens']) == (0, 0)


def test_litellm_never_sees_the_hint_and_records_cached_reads_only():
    from stock_mates.llm import client as C
    usage = C._extract_usage_metadata({'usage': {'prompt_tokens': 40, 'completion_tokens': 2, 'total_tokens': 42,
                                                 'prompt_tokens_details': {'cached_tokens': 30,
                                                                           'cache_creation_tokens': 5}}})
    # Reads only: OpenAI write counts are not trusted through LiteLLM, so non-read input prices at the upper rate.
    assert C.safe_usage_metadata(usage) == {'prompt_tokens': 40, 'completion_tokens': 2, 'total_tokens': 42,
                                            'cache_read_tokens': 30}
    assert [m.model_dump() for m in _messages(5)] == [m.model_dump() for m in _messages()]


# ---------------------------------------------------------------- pricing

def test_haiku_tariff_carries_uncached_and_read_rates_beside_the_unchanged_upper_bound():
    from stock_mates.llm.model_profiles import profile
    assert profile(HAIKU).tariff == {'tiers': [
        {'max_prompt_tokens': 100000, 'input_micro_usd_per_million': 125000, 'output_micro_usd_per_million': 500000,
         'uncached_input_micro_usd_per_million': 100000, 'cache_read_micro_usd_per_million': 10000},
        {'max_prompt_tokens': None, 'input_micro_usd_per_million': 625000, 'output_micro_usd_per_million': 2500000,
         'uncached_input_micro_usd_per_million': 500000, 'cache_read_micro_usd_per_million': 50000}]}
    assert profile(GPT).tariff['tiers'][1]['cache_read_micro_usd_per_million'] == 20000


def test_settled_price_uses_each_rate_and_the_tier_counts_cache_tokens():
    from stock_mates.llm.model_profiles import price_micro_usd, profile, settle_micro_usd
    tariff = profile(HAIKU).tariff
    usage = {'prompt_tokens': 80000, 'completion_tokens': 1000, 'cache_read_tokens': 70000, 'cache_write_tokens': 0}
    assert settle_micro_usd(tariff, usage) == (10000 * 100000 + 70000 * 10000 + 1000 * 500000 + 999999) // 1000000
    write = {**usage, 'cache_read_tokens': 0, 'cache_write_tokens': 70000}
    assert settle_micro_usd(tariff, write) == (10000 * 100000 + 70000 * 125000 + 1000 * 500000 + 999999) // 1000000
    # Over the step: reads and writes count toward the prompt length, and the whole call takes the long tier.
    long = {'prompt_tokens': 100001, 'completion_tokens': 0, 'cache_read_tokens': 100000, 'cache_write_tokens': 0}
    assert settle_micro_usd(tariff, long) == (1 * 500000 + 100000 * 50000 + 999999) // 1000000
    # The upper bound is unchanged: every prompt token at the write rate.
    assert price_micro_usd(tariff, 80000, 1000) == (80000 * 125000 + 1000 * 500000 + 999999) // 1000000


def test_unknown_write_counts_price_non_read_input_at_the_upper_rate_and_bad_counts_at_the_bound():
    from stock_mates.llm.model_profiles import price_micro_usd, profile, settle_micro_usd
    tariff = profile(GPT).tariff
    reads = {'prompt_tokens': 1000, 'completion_tokens': 10, 'cache_read_tokens': 600}
    assert settle_micro_usd(tariff, reads) == (400 * 125000 + 600 * 10000 + 10 * 500000 + 999999) // 1000000
    for bad in ({'cache_read_tokens': 2000}, {'cache_read_tokens': 600, 'cache_write_tokens': 600},
                {'cache_read_tokens': -1}, {'cache_read_tokens': True}):
        assert settle_micro_usd(tariff, {'prompt_tokens': 1000, 'completion_tokens': 10, **bad}) == price_micro_usd(
            tariff, 1000, 10)


def test_reservations_ceilings_and_byte_limits_are_unchanged():
    from stock_mates.llm.model_profiles import profile
    from stock_mates.research import report_planner_led_receipt as R
    from stock_mates.research.report_pool_direct_writer import answer_byte_limit
    assert (profile(HAIKU).request_limit_bytes, profile(GPT).request_limit_bytes) == (786432, 786432)
    assert (answer_byte_limit(HAIKU), answer_byte_limit(GPT)) == (257124, 1045661)
    # #1299: a reservation prices its recorded bound; the largest bounds price as before.
    assert R.stage_reservation({'input_token_reservation': 786432 + 4864, 'output_token_reservation': 128000},
                               'report-llm-backend.anthropic.v1') == 814560
    assert R.stage_reservation({'input_token_reservation': 262144 + 128, 'output_token_reservation': 8192},
                               'report-llm-backend.openai.v1') == 36880


def test_receipt_accounting_settles_known_usage_at_the_mix():
    from stock_mates.research.report_planner_led_receipt import usage_accounting
    event = {'stage': 'writer', 'outcome': 'returned_unvalidated', 'provider_attempt_count': 1, 'usage_metadata': {
        'prompt_tokens': 80000, 'completion_tokens': 1000, 'total_tokens': 81000, 'cache_read_tokens': 70000,
        'cache_write_tokens': 0}}
    got = usage_accounting([event], policy='report-llm-backend.anthropic.v1')
    assert got['known_cost_micro_usd'] == (10000 * 100000 + 70000 * 10000 + 1000 * 500000 + 999999) // 1000000
    assert got['cache_read_tokens'] == 70000 and got['cache_write_tokens'] == 0


# ---------------------------------------------------------------- the answer request

@pytest.fixture(scope='module')
def view(tmp_path_factory):
    from stock_mates.research.report_evidence_view import evidence_view
    from tests.test_report_adaptive_sections import run_adaptive
    receipt, _, _ = run_adaptive(tmp_path_factory.mktemp('cache'))
    return evidence_view(receipt)


def test_answer_requests_on_one_report_share_one_marked_prefix_across_follow_ups(view):
    from stock_mates.research import report_pool_direct_writer as W
    first, _, _ = W.answer_request(view, 'What does the company sell?', [], model=HAIKU)
    later, _, _ = W.answer_request(view, 'And who buys it?', [{'question': 'What does the company sell?',
                                                              'answer': 'Software.'}], model=HAIKU)
    a, b = first[1], later[1]
    assert a.cache_prefix_chars == a.content.index(',"pairs_context_only":')
    assert a.content[:a.cache_prefix_chars] == b.content[:b.cache_prefix_chars]
    assert first[0].cache_prefix_chars is None
    payload = json.loads(b.content)
    assert payload['pairs_context_only'] == [{'question': 'What does the company sell?', 'answer': 'Software.'}]
    assert 'earlier_pairs' not in payload['context_only_not_evidence']
    assert 'pairs_context_only' in W.ANSWER_RULES
