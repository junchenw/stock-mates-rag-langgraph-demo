"""Whole-pool requests and versioned replay; all transports are mocked."""
from tests.plan_replies import as_context
import json

import pytest

from tests.model_selection import OPENAI_PROFILE
from tests.support_dense_contracts import OPENAI_PRICING
from tests.model_selection import models, pool_configuration
from tests.test_report_planner_led_runtime import prepared, status_writer_response, AdaptiveClient, run_v2
from tests.test_report_planner_led_writer import output
from tests.section_writer import parse as section_parse, section


def direct():
    """(research context, package) over the synthetic pool (#1292)."""
    from stock_mates.research.report_pool_direct_writer import pool_package
    from tests.plan_replies import context_for
    source, plan, pool=prepared()
    from stock_mates.research.report_planner_led_packing import packing_structure
    package=pool_package(pool=pool,plan=plan,structure=packing_structure((source,)))
    return context_for(plan, package), package


@pytest.mark.parametrize('repair',[None,'writer_numeric_invalid'])
def test_complete_initial_and_repair_request_exact_boundary(repair):
    from stock_mates.research.report_pool_direct_writer import pool_writer_request, PoolDirectConfiguration
    brief, package=direct(); config=pool_configuration()
    package['limitations']=[]
    _,_,raw=pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=config,repair_code=repair)
    package['limitations']=['']
    _,_,empty=pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=config,repair_code=repair)
    package['limitations']=['x'*(786432-len(empty))]
    # Count both inner JSON and provider-message escaping, including repair.
    messages,controls,raw=pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=config,repair_code=repair)
    assert len(raw)==786432 and controls.max_completion_tokens==32768
    assert controls.service_tier=='default'
    package['limitations'][0]+='x'
    with pytest.raises(ValueError,match='pool_exceeds_writer_capacity'):
        pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=config,repair_code=repair)


def test_low_rank_foundation_citation_and_factoring_roundtrip():
    from stock_mates.research.report_pool_direct_writer import pool_package
    from stock_mates.research.report_planner_led import factor_candidates, expand_candidates
    source,brief,pool=prepared();rows=pool['expanded']
    tail={**rows[0],'chunk_id':'low-ranked','id':'c2','topic_ranks':{},'foundation':True}
    pool={**pool,'expanded':[*rows,tail],'factored':factor_candidates([*rows,tail])}
    package=pool_package(pool=pool,plan=brief,structure={})
    expanded=expand_candidates(package['passages'])
    assert len(expanded)==2 and expanded[-1]['body']==tail['body']
    assert expanded[-1]['topic_ranks']=={}
    assert section_parse(output('Enterprise software contracts. [P2]').replace('"P1"','"P2"'),
                             context=as_context(brief,package),package=package)['claims'][0]['citation_ids']==['P2']


def test_pool_visible_occurrences_keep_provenance_and_structural_context():
    from stock_mates.research.report_pool_direct_writer import pool_package, pool_writer_request, PoolDirectConfiguration
    source,brief,pool=prepared();key=pool['expanded'][0]['chunk_id']
    structure={key:{'requires':[],'table_intro':'explicit_reference','omitted_header_count':0,
                    'amendment_metadata':{'amendment':{'form':'10-K/A','acceptance_time':'2026-01-01'}}}}
    package=pool_package(pool=pool,plan=brief,structure=structure)
    messages,_,_=pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=pool_configuration())
    row=json.loads(messages[-1].content)['evidence_package']['passages']['occurrences'][0]
    assert row['body']==pool['expanded'][0]['body']
    # v9 (#1219): the context's only line repeats the heading path, so the lean row omits it; the package keeps it.
    assert pool['expanded'][0]['context']=='HEADING\t'+row['heading_path'][-1] and 'context' not in row
    assert row['accession']==source.metadata.accession
    assert row['structural_context']['table_intro']=='explicit_reference'
    assert row['structural_context']['amendment_metadata']==structure[key]['amendment_metadata']
    assert 'chunk_id' not in row and 'observations' not in json.loads(messages[-1].content)


NARRATIVE_CASES = {
    'industrial': {
        'business': 'The company sells industrial equipment, maintenance services and equipment rental.',
        'risks': [
            'A manufacturing-facility interruption could prevent fulfillment of customer orders; continuity plans may '
            'be insufficient.',
            'Oil-market disruption has reduced customer capital spending and delayed projects, lowering equipment '
            'demand; similar future effects are possible.',
            'Tariff uncertainty may harm results. Changes to the taxation of foreign operations may adversely affect '
            'liquidity and results.']},
    'restaurant': {
        'business': 'The company earns food and bar sales from restaurants and retail sales from liquor stores, with '
                    'most restaurant properties leased.',
        'risks': [
            'Difficulty renewing leases on favorable terms could cause restaurant closures and lost revenue, or higher '
            'rents and lower restaurant margins.',
            'Alcohol service creates dram-shop liability exposure if judgments exceed insurance or coverage is not '
            'maintained; no dram-shop claims are currently pending.',
            'Accessibility obligations apply to new facilities and significant renovations; noncompliance could '
            'adversely affect operations and reputation.']},
}


@pytest.mark.parametrize('case', ['industrial', 'restaurant'])
def test_narrative_qualifications_survive_pool_writer_validation(case):
    from tests.test_report_planner_led_writer import package
    data = NARRATIVE_CASES[case]
    texts = [data['business'], *data['risks']]
    proposed = json.loads(output('x'))
    proposed['claims'] = [{**proposed['claims'][0], 'section': 'economics' if i == 0 else 'risks', 'text': text + ' [P1]'}
                          for i, text in enumerate(texts)]
    result = section_parse(json.dumps(proposed), context={'needs': [{'id': 'T1'}]},
        package=package(' '.join(texts)))
    assert [c['text'] for c in result['claims']] == [text + ' [P1]' for text in texts]


def maximum_output(controls=None):
    """An exactly 64KiB valid visible response; reasoning uses the other half."""
    data=json.loads(output('Enterprise software contracts. [P1]'))
    if controls is not None:
        data=json.loads(status_writer_response(json.dumps(data),controls))
    data['claims']*=16
    data['limitations']=['Qualitative limitation.']*32
    data['claims'][0]['text']='x'*2900+' [P1]'
    for i in range(1,16):data['claims'][i]=dict(data['claims'][i],text='x'*2900+' [P1]')
    raw=json.dumps(data,separators=(',',':'))
    missing=65536-len(raw.encode())
    for i in range(32):
        extra=min(missing,2000-len(data['limitations'][i]));data['limitations'][i]+='x'*extra;missing-=extra
    assert missing==0
    result=json.dumps(data,separators=(',',':'));assert len(result.encode())==65536
    return result


def test_maximum_visible_output_and_envelope_rejection():
    brief,package=direct()
    text=maximum_output()
    assert section_parse(text,context=as_context(brief,package),package=package)
    with pytest.raises(ValueError,match='writer_schema_invalid'):
        section_parse(json.dumps({'outer':json.loads(text)}),context=as_context(brief,package),package=package)


def test_unknown_model_or_missing_metadata_fails_closed():
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration, configuration_record
    for stage in ('planner','writer','embedding'):
        config=pool_configuration(**{stage:{'model':'unknown','effort':'medium','service_tier':'default'}})
        # #1227: an unknown writer has no profile writer cap, so its v3 parameters refuse first.
        expected='report_writer_parameters_invalid' if stage=='writer' else 'report_model_metadata_unavailable'
        with pytest.raises(ValueError,match=expected):
            configuration_record(config)


def test_split_annual_item_layout_generates_and_reopens_native_receipt(tmp_path,monkeypatch):
    from tests import test_report_planner_led_runtime as fixtures
    from tests.test_report_source_first import _filing
    from tests.test_report_planner_led import request
    from tests.plan_replies import plan_record
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt
    source=_filing('10-K','0000999001-26-000001',1,
        '<div>PART I</div><table><tr><td>Item 1.</td><td>BUSINESS</td></tr></table>'
        '<p>Enterprise software contracts.</p><table><tr><td>Item 1A.</td>'
        '<td>RISK FACTORS</td></tr></table><p>Customer renewal risk.</p>')
    brief=plan_record()
    pool=build_candidate_pool(sources=(source,),cutoff=request().requested_at,
                              rankings={},retain_inputs=True, byte_limit=655360)
    monkeypatch.setattr(fixtures,'prepared',lambda:(source,brief,pool))
    receipt,client,directory=run_v2(tmp_path)
    assert len(client.calls)==3  # #1290: one planner call, the section plan and the writer
    assert receipt.record['pool_inputs']
    assert load_planner_receipt(next(directory.glob('*.json')))==receipt


def test_fresh_process_reopens_after_database_deletion_without_sockets(tmp_path):
    import subprocess
    import sys
    receipt,_,directory=run_v2(tmp_path)
    for suffix in ('','-wal','-shm'):(tmp_path/('source.sqlite3'+suffix)).unlink(missing_ok=True)
    code='''import ssl,socket,sqlite3,sys
def denied(*a,**k):raise RuntimeError('source or socket access')
socket.socket=denied;socket.getaddrinfo=denied;sqlite3.connect=denied
from stock_mates.research.report_planner_led_receipt import load_planner_receipt
r=load_planner_receipt(sys.argv[1]);print(r.receipt_digest)
'''
    result=subprocess.run([sys.executable,'-B','-c',code,str(next(directory.glob('*.json')))],
                          capture_output=True,text=True,check=True)
    assert result.stdout.strip()==receipt.receipt_digest


@pytest.mark.parametrize('changed',['request_digest','writer_stage','pool','numeric_policy'])
def test_resealed_pool_receipt_tamper_fails(tmp_path,changed):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt,seal_record
    receipt,_,_=run_v2(tmp_path);r=json.loads(json.dumps(receipt.record))
    if changed=='request_digest':r['writer_attempts'][0]['request_digest']='f'*64
    elif changed=='writer_stage':r['writer_stage']['configuration']['max_completion_tokens']=16384
    elif changed=='pool':r['pool']['factored']['occurrences'].pop()
    else:r['numeric_policy']='numeric-claim-policy.v7'
    with pytest.raises(ValueError,match='planner_receipt_retired' if changed=='numeric_policy' else 'planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record':r,'receipt_digest':seal_record(r)}))


def test_large_retained_receipt_keeps_finite_local_bounds():
    from stock_mates.research.report_pool_direct_writer import (
        ADAPTIVE_GUIDANCE_HEADROOM_BYTES, pool_preflight, PoolDirectConfiguration, capacity_policy_for)
    MiB = 1024**2

    def admit(receipt=129 * MiB, closure=512 * MiB, largest=160 * MiB):
        return pool_preflight(planner_request_bytes=1024, writer_request_bytes=1024, receipt_bytes=receipt,
            source_closure_bytes=closure, largest_source_object_bytes=largest, configuration=pool_configuration(),
            section_plan_request_bytes=0, capacity_policy=capacity_policy_for(pool_configuration()),
            pool_byte_limit=655360, guidance_headroom_bytes=ADAPTIVE_GUIDANCE_HEADROOM_BYTES,
            model_profile=pool_configuration().writer.model)
    capacity = admit()
    assert (capacity['receipt_bytes'], capacity['source_closure_bytes'], capacity['largest_source_object_bytes'],
            capacity['receipt_policy']) == (129 * MiB, 512 * MiB, 160 * MiB, 'report-receipt-capacity.v1')
    # The saved receipt, the referenced closure (#1134) and each referenced object have their own ceiling.
    for over in (dict(receipt=160 * MiB + 1), dict(closure=512 * MiB + 1), dict(largest=160 * MiB + 1, closure=512 * MiB)):
        with pytest.raises(ValueError, match='^report_receipt_capacity$'):
            admit(**over)
    for invalid in (dict(closure=None), dict(largest=0), dict(largest=2, closure=1), dict(closure=1.0, largest=1)):
        with pytest.raises(ValueError, match='^report_capacity_invalid$'):
            admit(**invalid)
    # #1349: the structure request's bound is required, not defaulted to None.
    for section_plan in (None, -1, 786433, 1.0):
        with pytest.raises(ValueError, match='^report_structure_plan_capacity$'):
            pool_preflight(planner_request_bytes=1024, writer_request_bytes=1024, receipt_bytes=1024,
                source_closure_bytes=1, largest_source_object_bytes=1, configuration=pool_configuration(),
                section_plan_request_bytes=section_plan, capacity_policy=capacity_policy_for(pool_configuration()),
                pool_byte_limit=655360, guidance_headroom_bytes=ADAPTIVE_GUIDANCE_HEADROOM_BYTES,
                model_profile=pool_configuration().writer.model)


def test_unknown_settings_model_fails_before_database_creation(tmp_path):
    from stock_mates.config import Settings
    from stock_mates.workbench.lifecycle import build_dependencies
    path=tmp_path/'never-created.sqlite3'
    with pytest.raises(ValueError,match='^STOCK_MATES_LLM_MODEL is not a report model'):
        build_dependencies(Settings(_env_file=None,database_path=path,**models('openai/unknown')),planner_led_config={})
    assert not path.exists()


def test_missing_model_price_metadata_fails_closed(monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.llm import model_profiles
    gpt=model_profiles.profile('gpt-6-luna')
    entry=dict(gpt.report_metadata);entry.pop('cache_write_usd_per_million')
    monkeypatch.setattr(model_profiles,'_profiles',lambda:{**model_profiles._load(),gpt.id:gpt.model_copy(update={'report_metadata':entry})})
    with pytest.raises(ValueError,match='report_model_metadata_unavailable'):
        writer.configuration_record(pool_configuration())


def test_native_table_introduction_and_split_block_survive_entire_pool():
    from tests.test_report_source_first import _filing,_v6_annual
    from stock_mates.research.report_planner_led import build_candidate_pool,expand_candidates
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_pool_direct_writer import pool_package,visible_pool
    source=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Table of capacity in units.</p>'
        '<table><tr><th>Category</th><th>Units</th></tr><tr><td>Platforms</td><td>120</td></tr></table>'
        '<p>'+'Enterprise systems and supplier contracts. '*300+'</p>'))
    _,brief,_=prepared()
    pool=build_candidate_pool(sources=(source,),cutoff='2026-10-09T00:00:00.000000Z',rankings={}, byte_limit=655360)
    package=pool_package(pool=pool,plan=brief,structure=packing_structure((source,)))
    supplied=visible_pool(package)['passages']['occurrences']
    assert len(supplied)==len(pool['expanded'])
    assert {r['body'] for r in supplied}=={r['body'] for r in pool['expanded']}
    contexts=[r.get('structural_context',{}) for r in supplied]
    assert any(c.get('table_intro')=='explicit_reference' for c in contexts)
    aliases={r['ID'] for r in supplied}
    assert any(c.get('requires') for c in contexts)
    assert all(set(c.get('requires',[]))<=aliases for c in contexts)


def test_pool_amendment_omission_names_exact_item_and_date():
    from tests.test_report_source_first import _filing,_v6_annual
    from stock_mates.research.report_planner_led import build_candidate_pool,factor_candidates
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_pool_direct_writer import pool_package
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Original business.</p><h2>Item 1A. Risk Factors</h2><p>Original risk.</p>'))
    amendment=_filing('10-K/A','0000999001-26-000002',2,
        '<h2>Item 1. Business</h2><p>Amended business.</p>')
    sources=(annual,amendment)
    pool=build_candidate_pool(sources=sources,cutoff='2026-10-09T00:00:00.000000Z',rankings={}, byte_limit=655360)
    rows=[r for r in pool['expanded'] if r['snapshot_id']==annual.metadata.snapshot_id]
    pool={**pool,'expanded':rows,'factored':factor_candidates(rows)}
    package=pool_package(pool=pool,plan={'topics':[{'id':'T1'}]},structure=packing_structure(sources))
    notices=[s for s in package['limitations'] if 'amended text not included' in s]
    assert len(notices)==1 and notices[0].startswith('Item 1 amended by 10-K/A')
    assert '2026-01-02' in notices[0]


def test_preplanner_forecast_bounds_escaping_repetition_and_latest_subsets():
    from tests.test_report_source_first import _filing,_v6_annual
    from stock_mates.research.report_planner_led import build_candidate_pool,factor_candidates
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_pool_direct_writer import (
        PoolDirectConfiguration,pool_capacity_forecast,capacity_policy_for,pool_package,pool_writer_request,
        NUMERIC_REPAIR_POLICY)
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    text='Contractual conditions &quot;qualify&quot; \\ delivery. '*50
    sources=(_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>'+text+'</p>')),
        _filing('10-Q','0000999001-26-000002',2,'<h2>Part II</h2><h3>Item 1. Legal Proceedings</h3><p>'+text+'</p>'))
    cutoff='2026-10-09T00:00:00.000000Z';config=pool_configuration()
    forecast,_=pool_capacity_forecast(capacity_policy=capacity_policy_for(config),sources=sources,cutoff=cutoff,
        configuration=config,numeric_policy='numeric-claim-policy.v11',status_policy='report-status-freshness.v1',
        report_scope_policy=notes_policy,writer_variant='report-section-writer.adaptive.v2',
        repair_policy=NUMERIC_REPAIR_POLICY)
    rankings={f'T{i}':[c.chunk_id for s in sources for c in s.chunks][:10] for i in range(1,9)}
    pool=build_candidate_pool(sources=sources,cutoff=cutoff,rankings=rankings, byte_limit=655360)
    for rows in (pool['expanded'],pool['expanded'][:1],pool['expanded'][:-1],pool['expanded'][1::2]):
        subset={**pool,'expanded':rows,'factored':factor_candidates(rows)}
        brief={'topics':[{'id':f'T{i}','objective':'A \\"qualifier\\".'} for i in range(1,9)]}
        package=pool_package(pool=subset,plan=brief,structure=packing_structure(sources))
        for repair in (None,'writer_citation_invalid'):
            _,_,raw=pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=config,repair_code=repair,admit=False)
            assert len(raw)<=forecast


@pytest.mark.parametrize('stage',['planner','writer'])
@pytest.mark.parametrize('tier',[None,'priority'])
def test_missing_or_mismatched_returned_tier_is_not_matched_identity(tmp_path,stage,tier):
    class Tier(AdaptiveClient):
        def complete(self,messages,*,controls):
            name=controls.response_format['json_schema']['name']
            current='writer' if name=='report_section_writer_v1' else 'planner'
            self.returned_service_tier=tier if current==stage else 'default'
            return super().complete(messages,controls=controls)
    client=Tier()
    with pytest.raises(ValueError,match='report_'+stage+'_response_invalid'):run_v2(tmp_path,client)
    assert len(client.calls)==(1 if stage=='planner' else 3)
    assert not list((tmp_path/'receipts').glob('*.json'))


def test_unconfigured_stage_settings_do_not_construct_a_producer(tmp_path,monkeypatch):
    from stock_mates.config import Settings
    from stock_mates.workbench import lifecycle
    from stock_mates.research import report_planner_led_runtime
    from tests.test_report_planner_led_runtime import sqlite_fixture
    path,build=sqlite_fixture(tmp_path)
    def forbidden(**kwargs):raise AssertionError('Disabled producer constructed')
    monkeypatch.setattr(report_planner_led_runtime,'PlannerLedReportRunner',forbidden)
    deps=lifecycle.build_dependencies(Settings(_env_file=None,database_path=path,
        sec_lexical_v3_build_id=build,
        openai_api_key='synthetic-only',report_writer_effort='unconfigured-dormant-effort',**models()))
    try:
        assert deps.planner_led_runner is None
        assert deps.answer_llm_client.model=='gpt-6-luna'
    finally:deps.shutdown()


def test_freshness_is_retained_before_writer_and_resealed_tamper_fails(tmp_path):
    from copy import deepcopy
    from tests.test_report_pool_freshness import inventory,entry
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt,seal_record,PlannerReceipt
    class EchoClient(AdaptiveClient):
        def complete(self,messages,*,controls):
            result=super().complete(messages,controls=controls)
            if 'report_plan' in self.calls[-1]:
                data=json.loads(result.text)
                # Echo all deterministic freshness lines, including overflow.
                data['limitations']=[line for line in self.calls[-1]['evidence_package']['limitations']
                    if line.startswith(('Narrative filing','Additional narrative','Recent narrative','Verified structured'))]
                return result.model_copy(update={'text':json.dumps(data)})
            return result
    receipt,client,_=run_v2(tmp_path,EchoClient(),filing_inventory=inventory(*(entry(n) for n in range(2,22))))
    r=receipt.record
    assert r['filing_freshness']['gap_count']==20 and len(client.calls)==3
    assert any('0000999001-26-000021' in x for x in r['report']['limitations'])
    assert any('Additional narrative' in x for x in r['report']['limitations'])
    assert r['withholding']['items']==[]
    for mutation in ('state','entry','local','boolean_count'):
        changed=deepcopy(r);f=changed['filing_freshness']
        if mutation=='state':f['filings'][-1]['state']='in_pool'
        elif mutation=='entry':f['inventory']['entries'][0]['accession']='bad'
        elif mutation=='local':f['local_rows']=[entry(2)]
        else:f['filings'][0]['pool_occurrences']=True
        with pytest.raises(ValueError,match='planner_receipt_integrity_failed'):
            verify_planner_receipt(PlannerReceipt(record=changed,receipt_digest=seal_record(changed)))
