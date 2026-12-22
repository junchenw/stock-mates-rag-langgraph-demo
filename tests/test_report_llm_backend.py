"""Report chat backend switch (#1120): setting, backend policies, pricing, binding, Continue."""
from types import SimpleNamespace

import pytest

from tests.model_selection import HAIKU as HAIKU_MODEL, models
from tests.model_selection import pool_configuration
from stock_mates.config import Settings
from stock_mates.research.report_planner_led_receipt import (
    backend_policy_for, call_cost, stage_reservation, usage_accounting,
)
from stock_mates.research.report_pool_direct_writer import (
    framing_tokens, PoolDirectConfiguration, chat_identity, configuration_record,
)

HAIKU = {'model': 'claude-haiku-5-5', 'effort': 'medium', 'service_tier': 'standard'}
GPT = {'model': 'gpt-6-luna', 'effort': 'medium', 'service_tier': 'default'}


def haiku_configuration():
    return pool_configuration(planner=HAIKU, writer=HAIKU)


def test_the_model_settings_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv('STOCK_MATES_LLM_MODEL', HAIKU_MODEL)
    monkeypatch.setenv('STOCK_MATES_EMBEDDING_MODEL', 'local/voyage-4-nano')
    settings = Settings(_env_file=None)
    assert (settings.llm_model, settings.embedding_model) == (HAIKU_MODEL, 'local/voyage-4-nano')
    from stock_mates.config import ModelNotSelected, require_models
    for value in ('gemini', 'anthropic', 'claude-haiku-5-5'):
        with pytest.raises(ModelNotSelected, match='is not a report model'):
            require_models(Settings(_env_file=None, llm_model=value, embedding_model='openai/text-embedding-3-small'))


def test_backend_stages_come_from_the_model_profile():
    from stock_mates.workbench.lifecycle import _chat_backend_stages
    assert _chat_backend_stages(Settings(_env_file=None, **models())) == {'planner': GPT, 'writer': GPT}
    assert _chat_backend_stages(Settings(_env_file=None, **models(HAIKU_MODEL))) == {'planner': HAIKU, 'writer': HAIKU}
    from stock_mates.config import ModelNotSelected
    with pytest.raises(ModelNotSelected, match='is not a report model'):
        _chat_backend_stages(Settings(_env_file=None, **models('openai/other')))


def test_backend_effort_overrides(monkeypatch):
    # #1148: each stage's effort may be overridden within the backend model's allowed efforts.
    from stock_mates.workbench.lifecycle import _chat_backend_stages
    haiku = lambda: Settings(_env_file=None, **models(HAIKU_MODEL))
    monkeypatch.setenv('STOCK_MATES_REPORT_WRITER_EFFORT', 'low')
    assert _chat_backend_stages(haiku()) == {'planner': HAIKU, 'writer': {**HAIKU, 'effort': 'low'}}
    monkeypatch.setenv('STOCK_MATES_REPORT_PLANNER_EFFORT', 'high')
    assert _chat_backend_stages(haiku())['planner'] == {**HAIKU, 'effort': 'high'}
    assert _chat_backend_stages(Settings(_env_file=None, **models())) == {'planner': {**GPT, 'effort': 'high'},
                                                              'writer': {**GPT, 'effort': 'low'}}
    for value in ('none', 'xhigh', 'LOW', ' ', ''):
        monkeypatch.setenv('STOCK_MATES_REPORT_WRITER_EFFORT', value)
        with pytest.raises(ValueError, match='^report_llm_backend_effort_invalid$'):
            _chat_backend_stages(haiku())


def test_haiku_configuration_records_metadata_and_mixed_backends_refuse():
    record = configuration_record(haiku_configuration())
    assert record['model_metadata']['writer']['tiers'] == ['standard']
    assert chat_identity('claude-haiku-5-5') == ('anthropic', 'claude-haiku-5-5', 'anthropic/claude-haiku-5-5')
    assert chat_identity('gpt-6-luna') == ('openai', 'gpt-6-luna', 'openai/gpt-6-luna')
    with pytest.raises(ValueError, match='report_model_metadata_unavailable'):
        configuration_record(pool_configuration(writer=HAIKU))
    with pytest.raises(ValueError, match='report_model_metadata_unavailable'):
        chat_identity('unknown')
    assert backend_policy_for(haiku_configuration()) == 'report-llm-backend.anthropic.v1'
    assert backend_policy_for(pool_configuration()) == 'report-llm-backend.openai.v1'


def test_openai_policy_prices_gpt_by_tier_and_a_policy_is_required():
    # #1178: receipts without a backend policy name are retired; accounting always names one.
    events = [{'stage': 'writer', 'outcome': 'returned_unvalidated', 'provider_attempt_count': 1,
               'usage_metadata': {'prompt_tokens': 123457, 'completion_tokens': 9876, 'total_tokens': 133333}},
              {'stage': 'planner', 'outcome': 'provider_exception_usage_unknown', 'provider_attempt_count': 1, 'usage_metadata': {},
               'input_token_reservation': 30128, 'output_token_reservation': 8192}]
    policy = backend_policy_for(pool_configuration())
    # #1227 T1: below GPT's 272,000-token step the base tier (125,000 / 500,000) prices the call.
    assert call_cost(123457, 9876, policy) == (123457 * 125000 + 9876 * 500000 + 999999) // 1000000
    assert call_cost(272001, 9876, policy) == (272001 * 250000 + 9876 * 750000 + 999999) // 1000000
    # #1299: the unknown planner attempt reserves its recorded bound.
    assert usage_accounting(events, policy=policy)['cost_micro_usd'] == call_cost(123457, 9876, policy) + call_cost(
        30128, 8192, policy)
    for call in (lambda: usage_accounting(events), lambda: call_cost(1, 1, None), lambda: call_cost(1, 1, 'report-llm-backend.openai.v0')):
        with pytest.raises(ValueError, match='^report_backend_policy_unknown$'):
            call()


@pytest.mark.parametrize('prompt,expected', [
    (100000, (100000 * 125000 + 1000 * 500000 + 999999) // 1000000),
    (100001, (100001 * 625000 + 1000 * 2500000 + 999999) // 1000000)])
def test_haiku_prices_the_whole_call_by_prompt_length(prompt, expected):
    assert call_cost(prompt, 1000, 'report-llm-backend.anthropic.v1') == expected


def test_reservations_price_each_recorded_bound_at_its_policy():
    for model in ('gpt-6-luna', 'claude-haiku-5-5'):
        name = backend_policy_for(pool_configuration(planner={**GPT, 'model': model}, writer={**GPT, 'model': model}))
        framing = framing_tokens(model)
        price = lambda i, o: call_cost(i, o, name)  # noqa: E731
        # #1299: whatever the stage, the call's own recorded bound is priced at its policy's tariff.
        events = ({'stage': 'planner', 'step': 'structure', 'input_token_reservation': 90000 + framing,
                   'output_token_reservation': 32768},
                  {'stage': 'planner', 'input_token_reservation': 30000 + framing, 'output_token_reservation': 8192},
                  {'stage': 'writer', 'input_token_reservation': 786432 + framing, 'output_token_reservation': 1})
        assert [stage_reservation(event, name) for event in events] == [
            price(90000 + framing, 32768), price(30000 + framing, 8192), price(786432 + framing, 1)]
        # No recorded bound: no reservation, never a stage or profile fallback.
        assert stage_reservation({'stage': 'writer', 'writer_parameters': {}}, name) is None
    unknown = [{'stage': 'writer', 'outcome': 'provider_exception_usage_unknown', 'provider_attempt_count': 1,
                'usage_metadata': {}, 'writer_parameters': {'policy': 'report-pool-direct-writer.v1'}}]
    assert usage_accounting(unknown, policy='report-llm-backend.anthropic.v1')['cost_micro_usd'] is None
    with pytest.raises(ValueError, match='^report_backend_policy_unknown$'):
        usage_accounting(unknown)  # an unknown policy refuses even when no bound is recorded


def test_haiku_writer_parameters_v3_come_from_the_model_profile():
    # #1177: on the largest Haiku pools thinking alone reached 61-65K+ tokens; v3 takes the cap from the writer model's profile.
    from stock_mates.research.report_pool_direct_writer import writer_parameters
    v3 = writer_parameters('claude-haiku-5-5')
    assert v3 == {'parameter_policy': 'report-pool-direct-writer-parameters.v3', 'max_completion_tokens': 128000,
                  'request_bound_bytes': 786432}
    with pytest.raises(ValueError, match='^report_writer_parameters_invalid$'):
        writer_parameters('no-such-model')  # no profile cap: refused, never a silent v1 (#1177 2b)
    record = configuration_record(pool_configuration(planner=HAIKU, writer=HAIKU, **v3))
    assert record['configuration']['max_completion_tokens'] == 128000
    for configuration in (pool_configuration(**v3),
                          pool_configuration(planner=HAIKU, writer=HAIKU, **{**v3, 'max_completion_tokens': 65536}),
                          pool_configuration(planner=HAIKU, writer=HAIKU, **{**v3, 'max_completion_tokens': 100000})):
        with pytest.raises(ValueError, match='^report_writer_parameters_invalid$'):
            configuration_record(configuration)


def test_writer_reservation_follows_the_recorded_bound():
    policy = 'report-llm-backend.anthropic.v1'

    def unknown(stage, inputs, outputs):
        return [{'stage': stage, 'outcome': 'provider_exception_usage_unknown', 'provider_attempt_count': 1,
                 'usage_metadata': {}, 'input_token_reservation': inputs, 'output_token_reservation': outputs}]
    cost = lambda events, p=policy: usage_accounting(events, policy=p)['cost_micro_usd']  # noqa: E731
    # #1299: the largest admitted Haiku writer request at its 128,000 cap is the per-call ceiling; a smaller request
    # or cap reserves less.
    assert cost(unknown('writer', 786432 + 4864, 128000)) == call_cost(786432 + 4864, 128000, policy) == 814560
    assert cost(unknown('writer', 250000 + 4864, 128000)) < cost(unknown('writer', 786432 + 4864, 65536)) < 814560
    assert cost(unknown('planner', 786432 + 4864, 32768)) == 576480
    assert cost(unknown('writer', 786432 + 128, 32768), 'report-llm-backend.openai.v1') == 221216


def test_planner_clients_bind_to_the_configured_backend():
    from stock_mates.research.report_planner_led_runtime import validate_planner_clients
    haiku = SimpleNamespace(provider='anthropic', model='claude-haiku-5-5', route='anthropic/claude-haiku-5-5', max_retries=0)
    luna = SimpleNamespace(provider='openai', model='gpt-6-luna', route='openai/gpt-6-luna', max_retries=0)
    validate_planner_clients(haiku_configuration(), haiku, haiku)
    validate_planner_clients(pool_configuration(), luna, luna)
    for configuration, client in ((haiku_configuration(), luna), (pool_configuration(), haiku)):
        with pytest.raises(ValueError, match='planner_client_binding_invalid'):
            validate_planner_clients(configuration, client, client)


@pytest.mark.parametrize('admitted,current', [('openai', 'anthropic'), ('anthropic', 'openai'), ('anthropic', 'anthropic'),
                                              ('anthropic', 'anthropic-low'), ('anthropic-low', 'anthropic'),
                                              ('anthropic', 'anthropic-cap')])
def test_continue_refuses_a_backend_switch(admitted, current):
    from stock_mates.research.report_admission import ReportContinueRefused
    from stock_mates.research.report_notes_scope import POLICY
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    configuration = {'openai': pool_configuration(), 'anthropic': haiku_configuration(),
                     'anthropic-low': pool_configuration(planner=HAIKU, writer={**HAIKU, 'effort': 'low'}),
                     # A changed writer cap under the same parameter policy is a configuration change too.
                     'anthropic-cap': pool_configuration(planner=HAIKU, writer=HAIKU, max_completion_tokens=65536)}
    admission = SimpleNamespace(configuration=configuration[admitted].model_dump(mode='json'),
                                report_section_policy='v', report_scope_policy=POLICY)
    runner = SimpleNamespace(options={'configuration': configuration[current], 'report_section_policy': 'v'})
    if admitted == current:
        ProductPlannerLedReports._check_configuration(runner, admission)
        return
    with pytest.raises(ReportContinueRefused, match='^report_continue_configuration_changed$'):
        ProductPlannerLedReports._check_configuration(runner, admission)


def test_planner_refusal_is_named_only_after_identity():
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable, _accept_planner
    for configuration, provider, model, tier in ((pool_configuration(), 'openai', 'gpt-6-luna', 'default'),
                                                 (haiku_configuration(), 'anthropic', 'claude-haiku-5-5', 'standard')):
        def accept(**change):
            response = SimpleNamespace(provider=provider, model=model, route=f'{provider}/{model}', refusal=True,
                finish_reason='content_filter', provider_attempt_count=1, text='',
                usage_metadata={'prompt_tokens': 10, 'completion_tokens': 1, 'total_tokens': 11})
            for key, value in change.items():
                setattr(response, key, value)
            _accept_planner(response, tier, model, configuration=configuration, input_reservation=100,
                            output_reservation=8192)
        with pytest.raises(PlannerLedReportUnavailable, match='^report_planner_refused$'):
            accept()
        with pytest.raises(PlannerLedReportUnavailable, match='^report_planner_response_invalid$'):
            accept(route='other/route')


def test_admission_totals_price_failed_haiku_calls_with_the_haiku_policy(tmp_path, monkeypatch):
    from stock_mates.research import report_admission
    store = object.__new__(report_admission.ReportRunStore)
    effect = {'stage': 'writer', 'ordinal': 0, 'terminal': None,
              'reservation': {'input_token_reservation': 786432 + 4864, 'output_token_reservation': 128000}}
    monkeypatch.setattr(store, '_history', lambda run_id: [], raising=False)
    monkeypatch.setattr(store, '_effects', lambda run_id: [effect], raising=False)
    # The same recorded bound priced under each admitted backend's own tariff.
    for configuration, expected in ((haiku_configuration(), 814560),
                                    (pool_configuration(), call_cost(786432 + 4864, 128000, 'report-llm-backend.openai.v1'))):
        monkeypatch.setattr(store, 'load_admission', lambda run_id, c=configuration: SimpleNamespace(
            configuration=c.model_dump(mode='json')), raising=False)
        assert store.accounting('r')['cost_micro_usd'] == expected
