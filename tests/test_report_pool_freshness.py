"""Bounded narrative inventory disclosures; synthetic sources and zero network."""
from copy import deepcopy
from datetime import datetime, timezone
from tests.plan_replies import as_context
import json

import pytest
from tests.section_writer import parse as section_parse, section

from tests.model_selection import pool_configuration
from tests.test_report_planner_led_runtime import prepared
from tests.test_report_source_first import _filing

CUTOFF = '2026-10-09T00:00:00.000000Z'


def entry(n, *, form='10-Q', accepted='2026-08-01T00:00:00.000000Z'):
    return dict(accession=f'0000999001-26-{n:06}', form=form,
                filing_date='2026-08-01', acceptance_time=accepted)


def inventory(*entries, **updates):
    return dict(status='available', reason=None, provider='sec_edgar',
                source='SEC submissions recent filings', cik='0000999001',
                as_of=CUTOFF, older_pages=False, oldest_listed_filing_date='2026-01-01',
                entries=sorted(entries, key=lambda x:x['accession']), **updates)


def classify(inv, *, local_rows=()):
    from stock_mates.research.report_pool_freshness import classify_pool_freshness
    source, brief, pool = prepared()
    return classify_pool_freshness(sources=(source,), cutoff=CUTOFF, pool=pool,
                                  inventory=inv, local_rows=list(local_rows))


def test_inventory_gaps_cutoff_and_structured_values_are_not_narrative():
    # No financial observation input exists: a known financial accession cannot
    # turn the absent narrative into coverage.
    r=classify(inventory(entry(2,form='10-Q'), entry(3,form='10-K'),
        entry(4,accepted=CUTOFF),entry(5,accepted='2026-10-09T00:00:00.000001Z'),
        entry(6,accepted=None)))
    states={x['accession']:x['state'] for x in r['filings']}
    assert states[entry(2)['accession']]=='missing_locally'
    assert states[entry(3)['accession']]=='missing_locally'
    assert states[entry(4)['accession']]=='missing_locally'
    assert states[entry(5)['accession']]=='after_cutoff'
    assert states[entry(6)['accession']]=='acceptance_unknown'
    assert r['status']=='gaps_disclosed' and r['gap_count']==4


def test_current_unknown_partial_and_unprocessed():
    from stock_mates.research.report_pool_freshness import unknown_inventory
    assert classify(inventory())['status']=='no_gaps_in_checked_inventory'
    assert classify(unknown_inventory('inventory_source_unconfigured'))['status']=='inventory_unknown'
    partial=inventory();partial.update(status='partial',reason='older_pages_unchecked',older_pages=True,
                                      oldest_listed_filing_date='2026-01-02')
    assert classify(partial)['status']=='inventory_unknown'
    r=classify(inventory(entry(2)),local_rows=[entry(2)])
    assert r['filings'][-1]['state']=='unprocessed'


@pytest.mark.parametrize('reason',[
    'inventory_source_unconfigured','provider_disabled','provider_unavailable',
    'response_invalid','subject_mismatch','inventory_capacity'])
def test_fetch_failure_is_sanitized_and_does_not_raise(reason):
    from stock_mates.research.report_pool_freshness import fetch_filing_inventory, FilingInventoryError
    def source(cik): raise FilingInventoryError(reason)
    result=fetch_filing_inventory(source,cik='0000999001',clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc))
    assert result['reason']==reason and result['status']=='unavailable'
    assert 'secret' not in str(result)


def test_all_visible_notices_including_overflow_pass_native_numeric_parser():
    from stock_mates.research.report_pool_freshness import freshness_limitations
    from stock_mates.research.report_pool_direct_writer import pool_package,numeric_violations_v11
    from stock_mates.research.report_planner_led_packing import packing_structure
    from tests.test_report_planner_led_writer import output
    source,brief,pool=prepared();r=classify(inventory(*(entry(n) for n in range(2,22))))
    lines=freshness_limitations(r)
    assert len([x for x in lines if '0000999001-' in x])==8
    assert any('Additional' in x for x in lines)
    assert not any(entry(2)['accession'] in x for x in lines)
    assert all(not numeric_violations_v11(line) for line in lines)
    package=pool_package(pool=pool,plan=brief,structure=packing_structure((source,)),freshness=r)
    data=json.loads(output('Enterprise software contracts. [P1]'));data['limitations']=lines
    assert section_parse(json.dumps(data),context=as_context(brief,package),package=package)['limitations']==lines


def test_reports_check_10k_and_10q_inventory_only():
    """#1145: 8-K rows are dropped before validation, never disclosed as gaps; v3 is the only policy."""
    from stock_mates.research.report_pool_freshness import (
        FRESHNESS_POLICY, POLICIES, fetch_filing_inventory, validate_inventory)
    assert (FRESHNESS_POLICY, POLICIES) == ('report-pool-freshness.v3', ('report-pool-freshness.v3',))
    listed=inventory(entry(2,form='8-K'),entry(3),entry(4,form='8-K/A'))
    with pytest.raises(ValueError):validate_inventory(listed)
    result=fetch_filing_inventory(lambda cik:listed,cik='0000999001')
    assert result['status']=='available' and [e['accession'] for e in result['entries']]==[entry(3)['accession']]
    assert [x['state'] for x in classify(result)['filings'] if x['accession']!=prepared()[0].metadata.accession]==[
        'missing_locally']


def test_unavailable_malformed_inventory_and_subject_mismatch():
    from stock_mates.research.report_pool_freshness import fetch_filing_inventory, validate_inventory
    bad=inventory();bad['cik']='0000000001'
    assert fetch_filing_inventory(lambda cik:bad,cik='0000999001')['reason']=='subject_mismatch'
    bad=inventory(entry(2),entry(2))
    with pytest.raises(ValueError):validate_inventory(bad)
    assert fetch_filing_inventory(lambda cik:bad,cik='0000999001')['reason']=='response_invalid'


def test_policy_excluded_unranked_byte_omitted_and_annual_fallback():
    from stock_mates.research.report_pool_freshness import classify_pool_freshness
    from stock_mates.research.report_planner_led import build_candidate_pool
    annual,_,_=prepared()
    excluded=_filing('10-Q','0000999001-26-000002',3,'<h2>Item 6. Exhibits</h2><p>Exhibits excluded.</p>')
    unranked=_filing('10-Q','0000999001-26-000003',4,'<p>Cover information.</p><h2>Item 6. Exhibits</h2><p>Excluded.</p>')
    sources=(annual,excluded,unranked)
    pool=build_candidate_pool(sources=sources,cutoff=CUTOFF,rankings={},retain_inputs=True, byte_limit=655360)
    r=classify_pool_freshness(sources=sources,cutoff=CUTOFF,pool=pool,inventory=inventory(),local_rows=[])
    states={x['accession']:x['state'] for x in r['filings']}
    assert states[excluded.metadata.accession]=='policy_excluded'
    assert states[unranked.metadata.accession]=='not_selected'
    pool=build_candidate_pool(sources=sources,cutoff=CUTOFF,rankings={},retain_inputs=True,byte_limit=100)
    r=classify_pool_freshness(sources=sources,cutoff=CUTOFF,pool=pool,inventory=inventory(),local_rows=[])
    assert r['filings'][0]['state']=='byte_omitted'


def test_notes_scope_labels_admitted_notes_and_excluded_statements_consistently():
    from stock_mates.research.report_pool_freshness import classify_pool_freshness
    from stock_mates.research.report_planner_led import build_candidate_pool
    annual, _, _ = prepared()
    notes = _filing('10-Q', '0000999001-26-000002', 3,
        '<h2>Part I</h2><h3>Item 1. Financial Statements</h3>'
        '<h4>Note 11 – Debt</h4><p>Eligible debt disclosure.</p>')
    statements = _filing('10-Q', '0000999001-26-000003', 4,
        '<h2>Part II</h2><h3>Item 5. Other Information</h3>'
        '<h4>Consolidated Balance Sheets</h4><p>Excluded statement data.</p>')
    sources = (annual, notes, statements)
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    for policy, expected in ((None, ('policy_excluded', 'not_selected')),
                             (notes_policy, ('not_selected', 'policy_excluded'))):
        pool = build_candidate_pool(sources=sources, cutoff=CUTOFF, rankings={},
            report_scope_policy=policy, byte_limit=655360)
        r = classify_pool_freshness(sources=sources, cutoff=CUTOFF, pool=pool,
            inventory=inventory(), local_rows=[], report_scope_policy=policy)
        states = {x['accession']: x['state'] for x in r['filings']}
        assert (states[notes.metadata.accession], states[statements.metadata.accession]) == expected


def test_forecasts_cover_maximum_inventory_and_writer_echoes_all_gap_states():
    from stock_mates.research.report_pool_freshness import (
        classify_pool_freshness,freshness_limitations,PHRASES,FRESHNESS_POLICY)
    from stock_mates.research.report_pool_direct_writer import (
        pool_package,pool_writer_request,pool_capacity_forecast,capacity_policy_for,PoolDirectConfiguration,NUMERIC_REPAIR_POLICY)
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_planner_led_receipt import receipt_forecast,retain_sources
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from tests.test_report_planner_led_writer import output
    source,brief,pool=prepared();config=pool_configuration()
    r=classify(inventory(*(entry(n) for n in range(2,258))))
    package=pool_package(pool=pool,plan=brief,structure=packing_structure((source,)),freshness=r)
    actual=pool_writer_request(**section(),context=as_context(brief,package),package=package,configuration=config)[2]
    writer_forecast,_=pool_capacity_forecast(capacity_policy=capacity_policy_for(config),sources=(source,),cutoff=CUTOFF,
        configuration=config,numeric_policy='numeric-claim-policy.v11',freshness_policy=FRESHNESS_POLICY,
        status_policy='report-status-freshness.v1',report_scope_policy=notes_policy,
        writer_variant='report-section-writer.adaptive.v2',repair_policy=NUMERIC_REPAIR_POLICY)
    assert len(actual)<=writer_forecast
    forecast=receipt_forecast(source_records=retain_sources((source,)),sources=(source,),cutoff=CUTOFF,freshness_policy=FRESHNESS_POLICY)
    assert len(canonical_json_bytes_v1(r))+len(canonical_json_bytes_v1(package))<=forecast
    for state in PHRASES:
        changed=deepcopy(r);changed['filings']=changed['filings'][:1]
        changed['filings'][0]['state']=state
        if state=='acceptance_unknown':changed['filings'][0]['acceptance_time']=None
        lines=freshness_limitations(changed)
        assert any(PHRASES[state] in line for line in lines)
        data=json.loads(output('Enterprise software contracts. [P1]'));data['limitations']=lines
        assert section_parse(json.dumps(data),context=as_context(brief,package),package=package)['limitations']==lines


def test_old_inventory_filter_is_idempotent_and_metadata_conflicts_remain_visible():
    from stock_mates.research.report_pool_freshness import classify_pool_freshness
    source,_,pool=prepared()
    r=classify(inventory(entry(1,form='10-Q'),entry(2,accepted='2025-01-01T00:00:00.000000Z')))
    assert r['status']=='inventory_unknown'
    assert r['filings'][0]['inventory_mismatch']
    assert len(r['inventory']['entries'])==1
    assert classify_pool_freshness(sources=(source,),cutoff=CUTOFF,pool=pool,
        inventory=r['inventory'],local_rows=r['local_rows'])==r


def test_native_naive_utc_clock_stamps_inventory_after_source_response():
    from stock_mates.research.report_pool_freshness import fetch_filing_inventory
    sequence=[]
    def source(cik):sequence.append('source');return inventory()
    def clock():sequence.append('clock');return datetime(2026,10,9)
    result=fetch_filing_inventory(source,cik='0000999001',clock=clock)
    assert result['status']=='available' and result['as_of']==CUTOFF
    assert sequence==['source','clock']


def test_unknown_acceptance_after_cutoff_date_is_not_a_disclosed_gap():
    r=classify(inventory({**entry(2,accepted=None),'filing_date':'2026-10-10'}))
    assert r['filings'][-1]['state']=='after_cutoff' and r['gap_count']==0


def test_annual_amendment_fallback_discloses_window_exclusion():
    from stock_mates.research.report_pool_freshness import classify_pool_freshness
    from stock_mates.research.report_planner_led import build_candidate_pool
    annual,_,_=prepared()
    amendment=_filing('10-Q/A','0000999001-26-000002',3,
        '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Amended risks.</p>')
    sources=(annual,amendment)
    pool=build_candidate_pool(sources=sources,cutoff=CUTOFF,rankings={},retain_inputs=True, byte_limit=655360)
    r=classify_pool_freshness(sources=sources,cutoff=CUTOFF,pool=pool,inventory=inventory(),local_rows=[])
    assert r['filings'][-1]['state']=='window_excluded'


@pytest.mark.parametrize('status',['partial','mismatch','unavailable'])
def test_status_notice_echo_passes_unchanged_numeric_validation(status):
    from stock_mates.research.report_pool_freshness import freshness_limitations,unknown_inventory
    from tests.test_report_planner_led_writer import output,package
    inv=inventory()
    if status=='partial':inv.update(status='partial',reason='older_pages_unchecked',older_pages=True,oldest_listed_filing_date='2026-01-02')
    if status=='mismatch':inv=inventory(entry(1,form='10-Q'))
    variants=([unknown_inventory(reason) for reason in (
        'inventory_source_unconfigured','provider_disabled','provider_unavailable',
        'response_invalid','subject_mismatch','inventory_capacity')] if status=='unavailable' else [inv])
    for inv in variants:
        data=json.loads(output('Qualitative evidence. [P1]'))
        data['limitations']=freshness_limitations(classify(inv))
        assert section_parse(json.dumps(data),context={'needs':[{'id':'T1'}]},package=package())['limitations']==data['limitations']


def test_v2_partial_inventory_reaching_past_the_anchor_counts_as_checked():
    """#1091: a recent page whose oldest listing precedes the annual anchor covers the anchored window."""
    from stock_mates.research.report_pool_freshness import (
        classify_pool_freshness, freshness_limitations, FRESHNESS_POLICY)
    source, _, pool = prepared()
    def run(oldest):
        inv = inventory(); inv.update(status='partial', reason='older_pages_unchecked', older_pages=True,
                                      oldest_listed_filing_date=oldest)
        return classify_pool_freshness(sources=(source,), cutoff=CUTOFF, pool=pool, inventory=inv,
                                       local_rows=[])
    covered = run('2015-10-05')
    assert covered['policy'] == FRESHNESS_POLICY and covered['status'] == 'no_gaps_in_checked_inventory'
    assert not any('partial' in line for line in freshness_limitations(covered))
    assert any(line.startswith('Recent narrative filing inventory checked') for line in freshness_limitations(covered))
    assert run('2026-01-02')['status'] == 'inventory_unknown'  # listing starts after the anchor
    assert run('2026-01-01')['status'] == 'inventory_unknown'  # same-day cut-off may omit later filings
    assert run(None)['status'] == 'inventory_unknown'
    assert classify(inventory())['status'] == 'no_gaps_in_checked_inventory'
