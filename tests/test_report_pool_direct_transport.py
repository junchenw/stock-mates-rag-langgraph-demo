"""Provider-returned tier is evidence, separate from the requested tier."""
from tests.plan_replies import as_context
import json

import httpcore
import pytest
from tests.section_writer import section

from tests.model_selection import pool_configuration
from tests.plan_replies import DEFAULT_PLAN_REPLY
from tests.test_report_planner_led import request
from tests.test_llm_provider_attempts import native


@pytest.mark.parametrize('tier',[None,'priority','default'])
def test_native_planner_requires_the_requested_returned_tier(tmp_path,monkeypatch,native,tier):
    from stock_mates.config import Settings
    from stock_mates.llm import LiteLLMClient
    from stock_mates.research import report_planner
    from stock_mates.research.report_planner_led_runtime import plan_report
    from stock_mates.research.report_pool_direct_writer import (
        ADAPTIVE_GUIDANCE_HEADROOM_BYTES,PoolDirectConfiguration,capacity_policy_for)
    def send(pool,req):
        data=json.loads(b''.join(req.stream));assert data['service_tier']=='default'
        body={'id':'mock','model':'gpt-6-luna','object':'chat.completion',
            'choices':[{'index':0,'message':{'role':'assistant','content':DEFAULT_PLAN_REPLY},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':120}}
        if tier is not None:body['service_tier']=tier
        return httpcore.Response(200,headers=[(b'content-type',b'application/json')],content=json.dumps(body).encode())
    monkeypatch.setattr(httpcore.ConnectionPool,'handle_request',send)
    client=LiteLLMClient(Settings(_env_file=None, openai_api_key='synthetic-only'), model='gpt-6-luna', timeout_seconds=60.0,max_retries=0)
    inventory={'policy':'report-filing-inventory.v2','filings':[]}
    args=dict(request=request(),client=client,journal_path=tmp_path/'planner.jsonl',company_context=None,
        inventory=inventory,view=report_planner.inventory_view(inventory,budget_bytes=1<<20),
        prospective_envelopes={'writer_request_bytes':0,'receipt_bytes':0,'source_closure_bytes':1,
            'largest_source_object_bytes':1,'section_plan_request_bytes':0,
            'capacity_policy':capacity_policy_for(pool_configuration()),'pool_byte_limit':655360,
            'model_profile':pool_configuration().writer.model,
            'guidance_headroom_bytes':ADAPTIVE_GUIDANCE_HEADROOM_BYTES},configuration=pool_configuration())
    if tier=='default':assert plan_report(**args)['topics']
    else:
        with pytest.raises(ValueError,match='report_planner_response_invalid'):plan_report(**args)
    events=[json.loads(l) for l in (tmp_path/'planner.jsonl').read_text().splitlines()]
    assert events[-1]['returned_service_tier']==tier
    assert events[-1]['provider_attempt_count']==1


def test_returned_tier_is_reset_when_the_next_response_omits_it(monkeypatch,native):
    from stock_mates.config import Settings
    from stock_mates.llm import LiteLLMClient
    from stock_mates.llm.schemas import LLMMessage
    tiers=['default',None]
    def send(pool,req):
        tier=tiers.pop(0)
        body={'id':'mock','model':'gpt-6-luna','object':'chat.completion',
            'choices':[{'index':0,'message':{'role':'assistant','content':'{}'},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}}
        if tier is not None:body['service_tier']=tier
        return httpcore.Response(200,headers=[(b'content-type',b'application/json')],content=json.dumps(body).encode())
    monkeypatch.setattr(httpcore.ConnectionPool,'handle_request',send)
    client=LiteLLMClient(Settings(_env_file=None, openai_api_key='synthetic-only'), model='gpt-6-luna', timeout_seconds=60.0,max_retries=0)
    client.complete([LLMMessage(role='user',content='Synthetic.')]);assert client.returned_service_tier=='default'
    client.complete([LLMMessage(role='user',content='Synthetic.')]);assert client.returned_service_tier is None


@pytest.mark.parametrize('repair',[None,'writer_numeric_invalid'])
def test_native_writer_body_matches_complete_canonical_request(monkeypatch,native,repair):
    from stock_mates.config import Settings
    from stock_mates.llm import LiteLLMClient
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration,pool_writer_request
    from tests.test_report_pool_direct import direct
    brief,package=direct()
    messages,controls,expected=pool_writer_request(**section(),context=as_context(brief,package),package=package,
        configuration=pool_configuration(),repair_code=repair)
    def send(pool,req):
        raw=b''.join(req.stream)
        assert canonical_json_bytes_v1(json.loads(raw))==expected
        assert len(raw)==len(expected)
        body={'id':'mock','model':'gpt-6-luna','object':'chat.completion','service_tier':'default',
            'choices':[{'index':0,'message':{'role':'assistant','content':'{}'},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}}
        return httpcore.Response(200,headers=[(b'content-type',b'application/json')],content=json.dumps(body).encode())
    monkeypatch.setattr(httpcore.ConnectionPool,'handle_request',send)
    client=LiteLLMClient(Settings(_env_file=None, openai_api_key='synthetic-only'), model='gpt-6-luna', timeout_seconds=60.0,max_retries=0)
    client.complete(messages,controls=controls)
