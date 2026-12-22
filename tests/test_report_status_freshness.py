"""Prospective controls fixed before status code, following the v7 precedent.

These are mechanical disclosures, not semantic supersession or quality labels.
Historical compatibility (N3) is exercised in test_report_pool_direct_v7.py.
"""
from copy import deepcopy
from tests.plan_replies import as_context
import json

import pytest
from tests.section_writer import parse as section_parse, section, variant

from tests.model_selection import pool_configuration
from stock_mates.research.canonical import canonical_json_bytes_v1
from tests.test_report_source_first import _filing


ANNUAL = dict(form='10-K', day=1, number=1, topics=['T1'],
              text='Launch remains expected in 2027. Revenue grew. Expenses increased. Backlog grew.')
QUARTER = dict(form='10-Q', day=5, number=2, topics=['T1'],
               text='Launch timing changed to 2028.')
EVENT = dict(form='10-Q', day=9, number=3, topics=['T2'], text='An office relocated.')


def control(identity, *, temporal='current_status', cited=('P1',),
            text='Launch remains expected in 2027 [P1]', filings=None, gaps=(),
            inventory=None, expected=(), supplied=(), unreviewed=(), floor=1):
    return dict(id=identity, filings=filings if filings is not None else [ANNUAL, QUARTER],
                gaps=list(gaps), inventory=inventory or {'status': 'available'},
                claim=dict(section='business', text=text, citation_ids=list(cited),
                           topic_ids=['T1'], temporal=temporal),
                expected=list(expected), supplied=[list(pair) for pair in supplied], unreviewed=list(unreviewed), floor=floor)


# All specs are plain JSON, independently frozen and hashed before implementation.
CONTROLS = [
    control('C1', temporal='dated_history', text='Revenue grew in fiscal 2026 [P1]'),
    control('C2', cited=('P1','P2'), text='Launch timing changed to 2028 [P1] [P2]'),
    control('C3', expected=('later_supplied_not_cited',), supplied=((2,'same'),)),
    control('C4a', cited=('P1','P2'), text='Development continues [P1] [P2]',
            filings=[ANNUAL,{**QUARTER,'text':'Development continues.'}]),
    control('C4b', text='Backlog grew [P1]', filings=[ANNUAL,{**QUARTER,'text':'Development continues.'}],
            expected=('later_supplied_not_cited',), supplied=((2,'same'),)),
    control('C5a', filings=[ANNUAL,{**QUARTER,'topics':['T2']}],
            expected=('later_supplied_not_cited',), supplied=((2,'other'),)),
    control('C5b', filings=[ANNUAL,{**QUARTER,'topics':[]}],
            expected=('later_supplied_not_cited',), supplied=((2,'none'),)),
    control('C6a', filings=[ANNUAL], text='Expenses increased [P1]',
            gaps=[dict(number=4,day=5,state='missing_locally'),dict(number=5,day=9,state='policy_excluded')],
            expected=('later_filing_unreviewed',), unreviewed=(4,5)),
    *[control('C6b-'+str(day), cited=('P2',), text='Timing changed [P2]', floor=2,
              gaps=[dict(number=4,day=day,state='acceptance_unknown')],
              expected=('later_filing_unreviewed',) if day>=5 else (),
              unreviewed=(4,) if day>=5 else ()) for day in (4,5,9)],
    *[control('C6c-'+str(oldest), filings=[ANNUAL],
              inventory=dict(status='partial',oldest_listed_filing_date=oldest),
              expected=() if oldest=='2025-12-31' else ('inventory_unknown',))
      for oldest in ('2025-12-31','2026-01-01',None)],
    control('C6c-mismatch', filings=[ANNUAL,{**QUARTER,'mismatch':True}],
            expected=('later_supplied_not_cited','inventory_unknown'),supplied=((2,'same'),)),
    control('C7', filings=[ANNUAL,QUARTER,EVENT], cited=('P1','P3'),
            text='Launch remains expected in 2027; an office relocated [P1] [P3]',
            expected=('later_supplied_not_cited',), supplied=((2,'same'),)),
    control('C8', filings=[ANNUAL,EVENT], cited=('P1','P2'),
            text='Launch remains expected in 2027; an office relocated [P1] [P2]',
            gaps=[dict(number=2,day=5,form='10-Q',state='missing_locally')],
            expected=('later_filing_unreviewed',),unreviewed=(2,)),
    control('N1', temporal='not_time_sensitive'),
    control('N2', cited=('P2',), text='Timing changed [P2]', floor=2,
            filings=[ANNUAL,QUARTER,{**QUARTER,'number':2,'duplicate':True}],
            gaps=[dict(number=4,day=4,state='missing_locally'),dict(number=5,day=9,state='after_cutoff')],
            inventory={'status':'unavailable'}),
]


def accession(number):
    return f'0000999001-26-{number:06}'


def build_control(spec):
    from stock_mates.research.report_planner_led import bound_candidate_rows, expand_candidates, factor_candidates
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    from stock_mates.research.report_pool_direct_writer import pool_package
    from stock_mates.research.report_pool_freshness import classify_pool_freshness, unknown_inventory
    from tests.test_report_pool_freshness import inventory
    sources=[]; rankings={}; duplicates=[]
    headings={'10-K':'Item 1. Business','10-Q':'Part I</h2><h2>Item 2. Management Discussion'}
    for f in spec['filings']:
        if f.get('duplicate'):
            duplicates.append(f);continue
        s=_filing(f['form'],accession(f['number']),f['day'],f"<h2>{headings[f['form']]}</h2><p>{f['text']}</p>")
        sources.append(s)
        for t in f['topics']:rankings.setdefault(t,[]).extend(c.chunk_id for c in s.chunks)
    cutoff='2026-10-09T00:00:00.000000Z'
    brief={'topics':[{'id':'T1'},{'id':'T2'}]}
    rows,limits,excluded,_,_=replay_pool_inputs(sources,cutoff=cutoff,rankings=rankings)
    pool=bound_candidate_rows(rows,limitations=limits,excluded_foundation_chunk_count=excluded, byte_limit=655360)
    inv=inventory()
    if spec['inventory']['status']=='unavailable':inv=unknown_inventory('inventory_source_unconfigured')
    elif spec['inventory']['status']=='partial':
        inv.update(status='partial',reason='older_pages_unchecked',older_pages=True,
                   oldest_listed_filing_date=spec['inventory']['oldest_listed_filing_date'])
    fresh=classify_pool_freshness(sources=sources,cutoff=cutoff,pool=pool,inventory=inv,local_rows=[])
    for f in spec['filings']:
        if f.get('mismatch'):
            next(r for r in fresh['filings'] if r['accession']==accession(f['number']))['inventory_mismatch']=True
    for gap in spec['gaps']:
        row=dict(accession=accession(gap['number']),form=gap.get('form','10-Q'),
                 filing_date=f"2026-01-{gap['day']:02}",
                 acceptance_time=None if gap['state']=='acceptance_unknown' else f"2026-01-{gap['day']:02}T00:00:00.000000Z")
        fresh['inventory']['entries'].append(row)
        fresh['filings'].append({k:v for k,v in row.items() if k!='filing_date'} | dict(
            state=gap['state'],origin='sec_inventory',pool_occurrences=0,omitted_occurrences=0,inventory_mismatch=False))
    package=pool_package(pool=pool,plan=brief,structure={},freshness=fresh)
    rows=sorted(expand_candidates(package['passages']),key=lambda r:r['acceptance_time'])
    rows=[{**r,'id':f'P{i}'} for i,r in enumerate(rows,1)]
    for f in duplicates:
        row=next(r for r in rows if r['accession']==accession(f['number']))
        rows.append({**row,'id':f'P{len(rows)+1}','chunk_id':'same-filing-other-passage'})
    package['passages']=factor_candidates(rows)
    generated=dict(claims=[deepcopy(spec['claim'])],limitations=[],
                   withholding={'policy':'writer-claim-withholding.v1','items':[]})
    return generated,package,fresh,sources,brief


@pytest.mark.parametrize('spec',CONTROLS,ids=lambda c:c['id'])
def test_frozen_status_controls(spec):
    from stock_mates.research.report_status_freshness import qualify_status_claims
    from stock_mates.research.report_planner_led import expand_candidates
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    from stock_mates.research.prompts import answer_has_safety_issues
    from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
    generated,package,fresh,_,_=build_control(spec)
    before=canonical_json_bytes_v1([generated,package,fresh])
    qualified,record=qualify_status_claims(generated=generated,package=package,freshness=fresh)
    assert canonical_json_bytes_v1([generated,package,fresh])==before
    claim=record['claims'][0];text=qualified['claims'][0]['text']
    assert claim['notices']==spec['expected']
    assert claim['notice_floor']==accession(spec['floor'])
    assert claim['later_supplied']==[dict(accession=accession(n),relation=r) for n,r in spec['supplied']]
    assert claim['later_unreviewed']==[accession(n) for n in spec['unreviewed']]
    assert claim['inventory_unknown']==('inventory_unknown' in spec['expected'])
    assert qualified['withholding']==generated['withholding']
    assert text.startswith(spec['claim']['text'])
    assert not any(word in text.lower() for word in ('stale','contradict','supersed','as of'))
    rows={r['id']:r for r in expand_candidates(package['passages'])}
    evidence='\n'.join(rows[k]['body']+'\n'+rows[k]['context'] for k in spec['claim']['citation_ids'])
    assert numeric_violations_v8(text,evidence)==[]
    assert not answer_has_safety_issues(text+'\n\n'+CANONICAL_ENGLISH_DISCLAIMER)
    if spec['claim']['temporal']=='not_time_sensitive':
        assert qualified==generated
    else:
        assert '2026-01-01' in text if spec['floor']==1 else '2026-01-05' in text
        assert 'Earliest cited filing:' in text
        assert any('writer-declared' in s and 'unverified' in s for s in qualified['limitations'])
    for n in [*(n for n,_ in spec['supplied']),*spec['unreviewed']]:
        assert accession(n) in text
        row=next(r for r in fresh['filings'] if r['accession']==accession(n))
        assert row['form'] in text
    if spec['id'].startswith('C6b') and spec['expected']:
        assert 'possibly later' in text and 'cutoff eligibility unverified' in text
    if spec['id'] in ('C7','C8'):
        assert text.count(accession(2))==1 and '2026-01-05' in text
        older=deepcopy(generated)
        older['claims'][0].update(text='Launch remains expected in 2027 [P1]',citation_ids=['P1'])
        _,old_record=qualify_status_claims(generated=older,package=package,freshness=fresh)
        key='later_supplied' if spec['id']=='C7' else 'later_unreviewed'
        assert all(item in old_record['claims'][0][key] for item in claim[key])


@pytest.mark.parametrize('temporal',[None,'stale','current_status'])
def test_status_writer_schema_is_required_and_strict(temporal):
    """Every writer claim carries the status-freshness temporal field (#1349: the section schema is the only one)."""
    from stock_mates.research.report_pool_direct_writer import pool_writer_request
    from tests.section_writer import output
    from tests.test_report_pool_direct import direct
    brief,package=direct()
    raw=json.loads(output('Enterprise software contracts. [P1]'))
    if temporal is None:raw['claims'][0].pop('temporal')
    else:raw['claims'][0]['temporal']=temporal
    _,controls,_=pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=pool_configuration())
    schema=controls.response_format['json_schema']
    assert schema['name']=='report_section_writer_v1'
    assert 'temporal' in schema['schema']['$defs']['SectionWriterClaim']['required']
    args=dict(context=as_context(brief,package),package=package)
    if temporal=='current_status':assert section_parse(json.dumps(raw),**args)['claims'][0]['temporal']==temporal
    else:
        with pytest.raises(ValueError,match='writer_schema_invalid'):section_parse(json.dumps(raw),**args)


def status_client(*, count=1):
    from tests.test_report_planner_led_runtime import AdaptiveClient
    class StatusClient(AdaptiveClient):
        def complete(self,messages,*,controls):
            response=super().complete(messages,controls=controls)
            if controls.response_format['json_schema']['name']=='report_section_writer_v1':
                data=json.loads(response.text)
                data['claims']=[{**data['claims'][0],'temporal':'current_status'} for _ in range(count)]
                response=response.model_copy(update={'text':json.dumps(data)})
            return response
    return StatusClient()


def test_status_runner_save_and_source_free_reopen(tmp_path,monkeypatch):
    from tests.test_report_planner_led_runtime import run_v2
    from tests.test_report_pool_direct_v7_addendum import fresh_reopen
    from stock_mates.research import report_status_freshness as status
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt
    receipt,_,directory=run_v2(tmp_path,status_client())
    assert receipt.record['status_freshness']['claims'][0]['notice_floor']==accession(1)
    assert 'Earliest cited filing:' in receipt.record['saved_report']['root_answer']['answer_text']
    path=next(directory.glob('*.json'));before=path.read_bytes()
    monkeypatch.setattr(status,'STATUS_POLICY',None)
    assert load_planner_receipt(path)==receipt and path.read_bytes()==before
    fresh_reopen(directory,receipt.receipt_digest)


@pytest.mark.parametrize('tamper',['removed','notice','temporal','old','policy','numeric'])
def test_resealed_status_tamper_fails_closed(tmp_path,monkeypatch,tamper):
    from tests.test_report_planner_led_runtime import run_v2
    from stock_mates.research import report_status_freshness as status
    from stock_mates.research.report_planner_led_receipt import PlannerReceipt,seal_record,verify_planner_receipt
    receipt,_,_=run_v2(tmp_path,status_client());record=deepcopy(receipt.record)
    if tamper=='old':
        # A status record that claims no qualified claims cannot replace the bound record.
        record['status_freshness']={'policy':status.POLICY_V1,'claims':[]}
    else:
        if tamper=='removed':record.pop('status_freshness')
        elif tamper=='notice':record['status_freshness']['claims'][0]['notices']=['later_filing_unreviewed']
        elif tamper=='temporal':record['status_freshness']['claims'][0]['temporal']='not_time_sensitive'
        elif tamper=='policy':record['status_freshness']['policy']='unknown'
        elif tamper=='numeric':record['numeric_policy']='numeric-claim-policy.v6'
    code='planner_receipt_retired' if tamper in ('removed','policy','numeric') else 'planner_receipt_integrity_failed'
    with pytest.raises(ValueError,match=code):
        verify_planner_receipt(PlannerReceipt(record=record,receipt_digest=seal_record(record)))


def test_status_maximum_capacity_forecasts(tmp_path):
    from stock_mates.research.report_status_freshness import POLICY_V1,qualify_status_claims,status_receipt_bound
    from stock_mates.research.report_pool_freshness import MAX_ENTRIES
    from stock_mates.research.report_pool_direct_writer import pool_capacity_forecast,capacity_policy_for,pool_writer_request,PoolDirectConfiguration,NUMERIC_REPAIR_POLICY
    from tests.test_report_pool_freshness import inventory,entry
    from tests.test_report_planner_led_runtime import run_v2
    inv=inventory(*(entry(n) for n in range(10,10+MAX_ENTRIES)))
    receipt,_,_=run_v2(tmp_path,status_client(count=64),filing_inventory=inv)
    assert len(receipt.record['status_freshness']['claims'])==64
    assert len(canonical_json_bytes_v1(receipt.sealed().model_dump(mode='json')))<receipt.record['capacity']['receipt_bytes']
    generated,package,fresh,sources,brief=build_control(CONTROLS[0])
    generated['claims']*=64
    fresh['inventory']=inv
    fresh['local_rows']=[entry(n) for n in range(1000,1000+MAX_ENTRIES)]
    fresh['filings'] += [{k:v for k,v in r.items() if k!='filing_date'} | dict(
        state='missing_locally',origin='sec_inventory',pool_occurrences=0,omitted_occurrences=0,inventory_mismatch=False)
        for r in [*inv['entries'],*fresh['local_rows']]]
    qualified,record=qualify_status_claims(generated=generated,package=package,freshness=fresh)
    # Charge all repeated copies of the added text plus the complete record.
    growth=len(canonical_json_bytes_v1(qualified))-len(canonical_json_bytes_v1(generated))
    assert len(canonical_json_bytes_v1(record))+8*growth<status_receipt_bound(sources)
    config=pool_configuration()
    _,_,raw=pool_writer_request(**variant(),context=as_context(brief,package),package=package,configuration=config,status_policy=POLICY_V1)
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    forecast,_=pool_capacity_forecast(capacity_policy=capacity_policy_for(config),sources=sources,
        cutoff='2026-10-09T00:00:00.000000Z',configuration=config,numeric_policy='numeric-claim-policy.v11',
        freshness_policy=fresh['policy'],status_policy=POLICY_V1,report_scope_policy=notes_policy,
        writer_variant='report-section-writer.adaptive.v2',repair_policy=NUMERIC_REPAIR_POLICY)
    assert len(raw)<forecast


@pytest.mark.parametrize('state',['byte_omitted','not_selected','policy_excluded','window_excluded','unprocessed','missing_locally'])
def test_each_later_gap_state_is_disclosed_without_withholding(state):
    from stock_mates.research.report_status_freshness import qualify_status_claims
    spec=control('gap',filings=[ANNUAL],gaps=[dict(number=4,day=5,state=state)])
    generated,package,fresh,_,_=build_control(spec)
    qualified,record=qualify_status_claims(generated=generated,package=package,freshness=fresh)
    assert record['claims'][0]['notices']==['later_filing_unreviewed']
    assert record['claims'][0]['later_unreviewed']==[accession(4)]
    assert qualified['withholding']['items']==[]


def test_dates_compare_instants_and_ties_use_accession():
    from stock_mates.research.report_status_freshness import qualify_status_claims
    from stock_mates.research.report_planner_led import expand_candidates,factor_candidates
    spec=control('ties',cited=('P1','P2'),text='Business overview [P1] [P2]')
    generated,package,fresh,_,_=build_control(spec)
    rows=expand_candidates(package['passages'])
    rows[0]['acceptance_time']='2026-01-01T00:00:00.000000Z'
    rows[1]['acceptance_time']='2026-01-01T00:00:00.000000Z'
    package['passages']=factor_candidates(rows)
    for f in fresh['filings']:f['acceptance_time']='2026-01-01T00:00:00.000000Z'
    _,record=qualify_status_claims(generated=generated,package=package,freshness=fresh)
    assert record['claims'][0]['notice_floor']==accession(1)
    generated['claims'][0].update(text='Business overview [P1]',citation_ids=['P1'])
    _,record=qualify_status_claims(generated=generated,package=package,freshness=fresh)
    assert record['claims'][0]['notices']==[]


def test_notice_cap_and_local_unknown_acceptance_remain_explicit():
    from stock_mates.research.report_status_freshness import qualify_status_claims
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    spec=control('overflow',filings=[ANNUAL],text='Expenses increased [P1]',gaps=[
        dict(number=n,day=n,state='acceptance_unknown') for n in (4,5,6)])
    generated,package,fresh,_,_=build_control(spec)
    fresh['local_rows']=fresh['inventory']['entries'];fresh['inventory']['entries']=[]
    qualified,record=qualify_status_claims(generated=generated,package=package,freshness=fresh)
    text=qualified['claims'][0]['text']
    assert record['claims'][0]['later_unreviewed']==[accession(n) for n in (4,5,6)]
    assert accession(4) in text and accession(5) in text and accession(6) not in text
    assert 'other later filings' in text and 'possibly later' in text
    assert numeric_violations_v8(text)==[]


def _noticed(text, suffix=' Earliest cited filing: 10-K 0000000000-26-000001 accepted on 2026-01-01.'):
    return text + suffix


def test_notice_grouping_shows_a_run_of_identical_notices_once():
    from stock_mates.research.report_status_freshness import NOTICE_GROUPING_POLICY, group_notice_texts
    assert NOTICE_GROUPING_POLICY == 'report-notice-grouping.v1'
    other = ' Earliest cited filing: 10-Q 0000000000-26-000002 accepted on 2026-05-01.'
    claims = [dict(section='a', text=_noticed('One.')), dict(section='b', text=_noticed('Elsewhere.')),
              dict(section='a', text=_noticed('Two.')), dict(section='a', text=_noticed('Three.')),
              dict(section='a', text='Undated.'), dict(section='a', text=_noticed('Four.')),
              dict(section='a', text=_noticed('Five.', other)), dict(section='b', text=_noticed('Again.'))]
    shown = group_notice_texts(claims, NOTICE_GROUPING_POLICY)
    # Runs are per section in claim order; an unannotated claim or a different notice ends a run.
    assert shown == [
        _noticed('One.') + ' This filing notice also applies to the next 2 claims in this section.',
        _noticed('Elsewhere.') + ' This filing notice also applies to the next claim in this section.',
        'Two.', 'Three.', 'Undated.', _noticed('Four.'), _noticed('Five.', other), 'Again.']
    # The suffix starts at the last marker (as in the Library); trailing space before it is dropped on later claims.
    quoted = [dict(section='a', text=_noticed('Says Earliest cited filing: none. ')),
              dict(section='a', text=_noticed('Next. '))]
    assert group_notice_texts(quoted, NOTICE_GROUPING_POLICY) == [
        _noticed('Says Earliest cited filing: none. ') + ' This filing notice also applies to the next claim in this section.',
        'Next.']
    assert sum(map(len, shown)) < sum(len(c['text']) for c in claims)
    with pytest.raises(ValueError, match='notice_grouping_policy_invalid'):
        group_notice_texts(claims, 'report-notice-grouping.v0')


def test_notice_grouping_changes_only_display_and_replays(tmp_path):
    """#1163: stored claims keep every notice; the answer text and the view show each run once."""
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from stock_mates.research.report_status_freshness import ANNOTATION_MARKER
    from tests.test_report_adaptive_sections import run_adaptive
    from tests.test_report_section_plan import candidate_output
    output = candidate_output()
    first = output['claims'][0]
    output['claims'] = [first, {**first, 'text': 'Enterprise software subscriptions. [P1]'},
                        {**first, 'text': 'Enterprise software support. [P1]'}]
    receipt, _, _ = run_adaptive(tmp_path, output=output)
    record = receipt.record
    assert record['notice_grouping_policy'] == 'report-notice-grouping.v1'
    stored = [c['text'] for c in record['report']['claims']]
    assert all(t.count(ANNOTATION_MARKER) == 1 for t in stored)
    suffix = stored[0][stored[0].index(ANNOTATION_MARKER):]
    answer = record['report']['answer_text']
    assert answer.count(ANNOTATION_MARKER) == 1
    assert suffix + ' This filing notice also applies to the next 2 claims in this section.' in answer
    shown = [o.display_text for o in planner_led_report_view(receipt).outputs if o.section_id is not None]
    assert sum(ANNOTATION_MARKER in t for t in shown) == 1 and shown[1] == stored[1][:stored[1].index(ANNOTATION_MARKER)]
    assert verify_planner_receipt(receipt) == receipt
    for edit in (lambda r: r.pop('notice_grouping_policy'), lambda r: r.update(notice_grouping_policy='report-notice-grouping.v0')):
        changed = deepcopy(record); edit(changed)
        with pytest.raises(ValueError):
            verify_planner_receipt(receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)}))
