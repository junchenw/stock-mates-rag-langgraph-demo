"""#1227: one capacity path and one writer-parameter path for every report model profile.

Every test runs over each report profile in ``model_profiles.json`` (a profile with a backend policy), so a profile
added there joins these checks with no test edit."""
import json
import re
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from stock_mates.llm import model_profiles
from tests.model_selection import pool_configuration

POOL_GROUP = ('price_step_input_tokens', 'pool_token_budget', 'tokens_per_byte_ceiling', 'answer_tokens_per_byte_ceiling',
              'request_overhead_tokens')
REPOSITORY = Path(__file__).resolve().parents[1]


def _report_profiles():
    entries = json.loads(model_profiles.PATH.read_text(encoding='utf-8'))['profiles']
    return [entry['id'] for entry in entries if entry.get('backend_policy') is not None]


REPORT_PROFILES = _report_profiles()


def _stage(model):
    item = model_profiles.profile(model)
    return {'model': model, 'effort': item.stage_efforts['writer'], 'service_tier': item.service_tier}


def _configuration(model):
    stage = _stage(model)
    return pool_configuration(planner=stage, writer=stage)


def _client(model):
    from tests.test_report_planner_led_runtime import AdaptiveClient, HaikuClient
    return HaikuClient() if model_profiles.profile(model).capacity.provider == 'anthropic' else AdaptiveClient()


def _resealed(receipt, change):
    from stock_mates.research.report_planner_led_receipt import seal_record
    record = deepcopy(receipt.record)
    change(record)
    return receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})


def test_every_report_profile_is_listed():
    assert len(REPORT_PROFILES) >= 2


@pytest.mark.parametrize('model', REPORT_PROFILES)
@pytest.mark.parametrize('field', [*POOL_GROUP, 'writer_completion_cap'])
def test_a_report_profile_without_its_pool_group_or_writer_cap_refuses(model, field):
    entry = next(e for e in json.loads(model_profiles.PATH.read_text(encoding='utf-8'))['profiles'] if e['id'] == model)
    entry.pop(field)
    with pytest.raises(ValueError, match='model_profile_pool_invalid'):
        model_profiles.ModelProfile.model_validate(entry)


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_a_report_profile_keeps_pool_and_overhead_under_its_declared_step(model):
    item = model_profiles.profile(model)
    assert item.price_step_input_tokens == item.report_metadata['long_input_threshold']
    assert item.pool_token_budget + item.request_overhead_tokens < item.price_step_input_tokens
    entry = json.loads(item.model_dump_json())
    entry['price_step_input_tokens'] = item.price_step_input_tokens - 1
    with pytest.raises(ValueError, match='model_profile_price_step_invalid'):
        model_profiles.ModelProfile.model_validate(entry)
    entry = json.loads(item.model_dump_json())
    entry['pool_token_budget'] = item.price_step_input_tokens - item.request_overhead_tokens
    with pytest.raises(ValueError, match='model_profile_over_price_step'):
        model_profiles.ModelProfile.model_validate(entry)


def test_has_pool_is_gone():
    assert not hasattr(model_profiles.ModelProfile, 'has_pool')


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_the_capacity_forecast_is_one_path_for_every_profile(model):
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_model_profile import _options
    configuration = _configuration(model)
    assert writer.capacity_policy_for(configuration) == writer.ADAPTIVE_CAPACITY_POLICY == 'report-adaptive-capacity.v3'
    _, capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,
                                                **_options(190, configuration))
    assert set(capacity) == {'capacity_policy', 'pool_byte_limit', 'guidance_headroom_bytes', 'model_profile'}
    assert capacity['model_profile'] == model
    assert capacity['pool_byte_limit'] <= model_profiles.profile(model).pool_byte_budget


def test_capacity_v1_and_writer_parameters_v1_are_deleted():
    from stock_mates.research import report_pool_direct_writer as writer
    for name in ('ADAPTIVE_CAPACITY_POLICY_V2', 'ADAPTIVE_CAPACITY_POLICIES', 'PARAMETERS', 'WRITER_CAPS',
                 'COMPLETION_CAP'):
        assert not hasattr(writer, name), name
    fields = writer.PoolDirectConfiguration.model_fields
    assert fields['parameter_policy'].is_required() and fields['max_completion_tokens'].is_required()
    with pytest.raises(ValueError, match='report_writer_parameters_invalid'):
        writer.configuration_record(pool_configuration(parameter_policy='report-pool-direct-writer-parameters.v1',
                                                       max_completion_tokens=32768))


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_writer_parameters_come_from_every_profile(model):
    from stock_mates.research.report_pool_direct_writer import PARAMETERS_V3, configuration_record, writer_parameters
    parameters = writer_parameters(model)
    assert parameters == {'parameter_policy': PARAMETERS_V3,
                          'max_completion_tokens': model_profiles.profile(model).writer_completion_cap,
                          'request_bound_bytes': model_profiles.profile(model).request_limit_bytes}
    assert configuration_record(_configuration(model))['configuration']['parameter_policy'] == PARAMETERS_V3


@pytest.mark.parametrize('model', REPORT_PROFILES)
@pytest.mark.parametrize('change', [
    lambda r: r['capacity'].update(policy='report-adaptive-capacity.v1'),
    lambda r: r['capacity'].pop('model_profile'),
    lambda r: r['writer_stage']['configuration'].update(parameter_policy='report-pool-direct-writer-parameters.v1',
                                                        max_completion_tokens=32768)])
def test_a_v1_receipt_is_retired_under_every_profile(tmp_path, model, change):
    from stock_mates.research import report_planner_led_receipt as receipts
    from tests.test_report_planner_led_runtime import run_v2
    receipt, _, _ = run_v2(tmp_path, _client(model), configuration=_configuration(model))
    assert receipt.record['capacity']['model_profile'] == model
    receipts.verify_planner_receipt(receipt)
    with pytest.raises(receipts.RetiredReceiptError, match='^planner_receipt_retired$'):
        receipts.verify_planner_receipt(_resealed(receipt, change))


def test_no_report_profile_id_is_named_in_src():
    allowed = {'src/stock_mates/llm/chat_providers.py'}
    tracked = subprocess.run(['git', 'ls-files', 'src/stock_mates/*.py', 'src/stock_mates/**/*.py'], cwd=REPOSITORY,
                             check=True, capture_output=True, text=True).stdout.split()
    pattern = re.compile('|'.join(re.escape(model) for model in REPORT_PROFILES))
    named = [path for path in tracked if path not in allowed
             and pattern.search((REPOSITORY / path).read_text(encoding='utf-8'))]
    assert named == []
