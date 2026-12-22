"""Mocked regressions for the independent Step 2 findings, not quality scores."""
from pathlib import Path
import subprocess
import sys

import pytest

from tests import test_report_planner_led_runtime as fixture
from tests.test_report_planner_led import request
from tests.test_report_source_first import _filing,_v6_annual


@pytest.mark.parametrize('item',['1A','7A','9A','9B'])
@pytest.mark.parametrize('parent',[True,False])
def test_amendment_labels_and_unresolved_scope_match_replay(item,parent):
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs,retain_sources,source_views
    annual=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>'))
    amendment=_filing('10-K/A' if parent else '10-Q/A','0000999001-26-000002',2,
        f'<h2>Item {item}. Disclosures</h2><p>Corrected disclosures.</p>')
    sources=(annual,amendment)
    pool=build_candidate_pool(sources=sources,cutoff=request().requested_at,rankings={},retain_inputs=True, byte_limit=655360)
    rows,limits,*_=replay_pool_inputs(source_views(retain_sources(sources),cik=annual.metadata.cik,
        cutoff=request().requested_at),cutoff=request().requested_at,rankings={})
    assert limits==pool['limitations'] and rows==pool['inputs']
    assert bool(limits)==(not parent or item!='1A')


def test_post_anchor_item_7a_actual_generation_save_and_fresh_reopen(tmp_path):
    from stock_mates.research.report_planner_led_receipt import reopen_planner_receipt
    from stock_mates.storage.db import create_engine_for_path,init_database,create_session_factory
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
    import sqlite3
    sources=(_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>')),
        _filing('10-K/A','0000999001-26-000002',2,
        '<h2>Item 7A. Market Risk</h2><p>Corrected market-risk disclosure.</p>'))
    path=tmp_path/'source.sqlite3';engine=create_engine_for_path(path);init_database(engine)
    chunks=tuple(c for s in sources for c in s.chunks)
    build=build_document_index_metadata_v3(chunks=chunks,sqlite_version=sqlite3.sqlite_version)
    factory=create_session_factory(engine)
    with factory() as session:
        for source in sources:
            DocumentSnapshotRepository(session).save(source.snapshot)
            SecPrimaryFilingMetadataV2Repository(session).save(source.metadata)
        ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).publish(
            build=build,structural_documents=tuple(s.document for s in sources),chunks=chunks,route_bindings=())
        session.commit()
    engine.dispose()
    receipt,client,directory=fixture.run_v2(tmp_path,database=(path,build.build_id))
    assert len(client.calls)==3 and receipt.record['accounting']['calls']==4  # #1290: one planner call; #1490 analysis
    assert receipt.record['pool']['limitations']==['amendment_unresolved_annual_snapshot']
    assert {row['form'] for row in receipt.record['pool_inputs']}=={'10-K'}
    from tests.test_report_planner_led_runtime import opened
    assert reopen_planner_receipt(directory,receipt.record['saved_report']['conversation_id'])==opened(receipt)
    for suffix in ('','-wal','-shm'):Path(str(path)+suffix).unlink(missing_ok=True)
    saved=next(directory.glob('*.json'))
    reopened=subprocess.run([sys.executable,'-B','-c',
        'import ssl,socket,sqlite3,sys\ndef denied(*a,**k):raise AssertionError("external boundary")\n'
        'socket.socket=denied;socket.getaddrinfo=denied;sqlite3.connect=denied\n'
        'from stock_mates.research.report_planner_led_receipt import load_planner_receipt\n'
        'r=load_planner_receipt(sys.argv[1]);assert r.record["pool"]["limitations"]==["amendment_unresolved_annual_snapshot"]',
        str(saved)],capture_output=True,text=True)
    assert reopened.returncode==0,reopened.stderr
