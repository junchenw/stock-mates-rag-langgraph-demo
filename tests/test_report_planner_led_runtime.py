"""Mocked end-to-end reports; these never measure semantic report coverage."""
import json
from pathlib import Path

import pytest

from tests.model_selection import GPT, HAIKU, models, pool_configuration
from stock_mates.llm.schemas import LLMResponse
from tests.test_report_planner_led import request
from tests.test_report_source_first import _filing, _v6_annual
from tests.test_llm_provider_attempts import native
from tests.synthetic_money import UNCITED_REVENUE_SENTENCE


def status_writer_response(text, controls):
    """Keep existing mocks unchanged except when the new schema is requested."""
    response_format = (controls.get('response_format') if isinstance(controls, dict)
                       else controls.response_format) or {}
    if response_format.get('json_schema', {}).get('name') != 'report_pool_direct_writer_v2':
        return text
    data = json.loads(text)
    for claim in data.get('claims', []):
        claim.setdefault('temporal', 'not_time_sensitive')
    return json.dumps(data)


class Client:
    provider='openai'
    model='gpt-6-luna'
    route='openai/gpt-6-luna'
    max_retries=0
    returned_model='gpt-6-luna'
    returned_service_tier='default'
    analysis_reply='{"items":[]}'  # the writer's analysis mode (#1490): no items unless a test sets some
    analysis_attempts=1
    analysis_usage={'prompt_tokens':100,'completion_tokens':20,'total_tokens':120}

    def __init__(self, *, bad_writers=0):
        self.calls=[]; self.bad_writers=bad_writers; self.analysis_calls=[]

    def complete(self,messages,*,controls):
        from tests.plan_replies import DEFAULT_PLAN_REPLY, is_plan_call
        if controls.response_format['json_schema']['name']=='report_analysis_v1':
            self.analysis_calls.append(json.loads(messages[1].content))
            if isinstance(self.analysis_reply,Exception):raise self.analysis_reply
            text=self.analysis_reply(self.analysis_calls[-1]) if callable(self.analysis_reply) else self.analysis_reply
            return LLMResponse(text=text,provider=self.provider,model=self.model,route=self.route,
                finish_reason='stop',provider_attempt_count=self.analysis_attempts,
                usage_metadata=self.analysis_usage)
        if is_plan_call(controls):
            self.calls.append(json.loads(messages[1].content))
            return LLMResponse(text=DEFAULT_PLAN_REPLY,provider='openai',model='gpt-6-luna',route='openai/gpt-6-luna',
                finish_reason='stop',provider_attempt_count=1,
                usage_metadata={'prompt_tokens':100,'completion_tokens':20,'total_tokens':120})
        payload=json.loads(messages[-1].content);self.calls.append(payload)
        if 'evidence_package' in payload:
            passage=payload['evidence_package']['passages']['occurrences'][0]['ID']
            text=f'Enterprise software contracts. [{passage}]'
            if self.bad_writers:
                text=f'{UNCITED_REVENUE_SENTENCE} [{passage}]'; self.bad_writers-=1
            result=json.dumps({'claims':[{'section':'business','text':text,
                 'citation_ids':[passage],'topic_ids':['T1']}], 'limitations':[]})
        else:
            raise AssertionError('unexpected model call')
        result=status_writer_response(result,controls)
        return LLMResponse(text=result,provider='openai',model='gpt-6-luna',route='openai/gpt-6-luna',
            finish_reason='stop',provider_attempt_count=1,
            usage_metadata={'prompt_tokens':100,'completion_tokens':20,'total_tokens':120})


def prepared():
    from stock_mates.research.report_planner_led import build_candidate_pool
    from tests.plan_replies import plan_record
    source=_v6_annual(_filing('10-K','0000999001-26-000001',1,
        '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>'))
    brief=plan_record()
    pool=build_candidate_pool(sources=(source,),cutoff=request().requested_at,
        rankings={'T1':[source.chunks[0].chunk_id]},retain_inputs=True, byte_limit=655360)
    return source,brief,pool


V2 = 'report-section-writer.adaptive.v2'


class AdaptiveClient(Client):
    """Answers the adaptive v2 plan and writer stages; other stages use Client."""
    def __init__(self, *, status='answered', fault=None, output=None, plan=None, writer_outputs=None, **kwargs):
        super().__init__(**kwargs)
        self.status, self.fault, self.output, self.plan = status, fault, output, plan
        self.writer_outputs = writer_outputs

    def complete(self, messages, *, controls):
        import re
        from copy import deepcopy
        from tests.test_report_adaptive_sections import adaptive_plan
        from tests.test_report_section_plan import candidate_output
        from tests.plan_replies import is_structure_call
        name = controls.response_format['json_schema']['name']
        if name == 'report_analysis_v1':
            return Client.complete(self, messages, controls=controls)
        if is_structure_call(controls):
            self.calls.append(json.loads(messages[1].content))
            if self.fault == 'provider_exception': raise RuntimeError('private provider detail')
            from tests.test_report_adaptive_sections import with_coverage
            value = with_coverage(deepcopy(self.plan or adaptive_plan(wire=True)),
                                  controls.response_format['json_schema']['schema'])
            if self.fault == 'invalid_plan': value['sections'][0]['core'] = []
            return LLMResponse(text=json.dumps(value), provider='openai',
                model='wrong' if self.fault == 'wrong_model' else self.model,
                route=self.route, finish_reason='length' if self.fault == 'truncated' else 'stop', provider_attempt_count=1,
                usage_metadata=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120))
        response = super().complete(messages, controls=controls)
        if 'report_plan' in self.calls[-1]:
            value = deepcopy(self.writer_outputs.pop(0) if self.writer_outputs else self.output or candidate_output())
            for resolution in value.get('resolutions', []): resolution['status'] = self.status
            if name == 'report_numeric_repair_v1' and 'items' not in value:
                items=[]
                for item in self.calls[-1]['numeric_repair']['items']:
                    values=value['claims' if item['kind']=='claim' else 'limitations']
                    replacement=values[item['ordinal']-1] if len(values)>=item['ordinal'] else None
                    text=(replacement['text'] if item['kind']=='claim' else replacement) if replacement else None
                    citations=(replacement['citation_ids'] if item['kind']=='claim' else
                        re.findall(r'\[(P\d+)\]',text)) if text else []
                    items.append(dict(kind=item['kind'],ordinal=item['ordinal'],text=text,citation_ids=citations))
                value=dict(items=items)
            return response.model_copy(update={'text': json.dumps(value)})
        return response


def run_v2(tmp_path, client=None, *, database=None, cutoff='2026-10-09T00:00:00.000000Z',
           target=None, configuration=None, issuer_identity=None, **options):
    """The adaptive v2 runner over the synthetic SQLite fixture (the only producer, #1052)."""
    from stock_mates.research.report_notes_scope import POLICY as scope_policy
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportRunner
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from tests.test_whole_filing_coverage import _issuer_identity
    path,build=database or sqlite_fixture(tmp_path);directory=tmp_path/'receipts';directory.mkdir()
    engine=create_engine_for_path(path);client=client or AdaptiveClient()
    try:
        runner=PlannerLedReportRunner(session_factory=create_session_factory(engine),client=client,
            receipt_directory=directory,repository_root=Path(__file__).resolve().parents[1],build_id=build,
            issuer_identities={'AAPL':issuer_identity or _issuer_identity()},cutoff=cutoff,
            target=target or {'period_start':'2026-04-01','period_end':'2026-06-30'},
            configuration=configuration or pool_configuration(),attempt_id_factory=lambda:'b'*32,
            report_section_policy=V2,report_scope_policy=scope_policy,**options)
        return runner.generate('AAPL'),client,directory
    finally:engine.dispose()


def sealed_bytes(receipt):
    """The saved form of an in-memory receipt: the record with sources referenced by hash (#1069)."""
    from stock_mates.research.canonical import canonical_json_bytes_v1
    return canonical_json_bytes_v1(receipt.sealed().model_dump(mode='json'))


def opened(receipt, differences=()):
    """What the reader returns for a saved in-memory receipt (#1390): its sealed record, after the open checks."""
    from stock_mates.research.canonical import canonical_json_bytes_v1, load_canonical_json_v1
    from stock_mates.research.report_planner_led_receipt import OpenedReceipt
    return OpenedReceipt(record=load_canonical_json_v1(canonical_json_bytes_v1(receipt.sealed().record)),
                         receipt_digest=receipt.receipt_digest, policy_differences=tuple(differences))


def copy_receipt(source, target):
    """Copy one saved receipt with the content-addressed store objects beside it (#1069)."""
    import shutil
    target.write_bytes(source.read_bytes())
    store = source.parent / 'sources'
    (target.parent / 'sources').mkdir(exist_ok=True)
    for path in store.glob('*.json'):
        if not (target.parent / 'sources' / path.name).exists():
            shutil.copyfile(path, target.parent / 'sources' / path.name)


def receipt_store(directory):
    from stock_mates.research.report_planner_led_receipt import source_store
    return source_store(directory)


def retired(receipt, change=None):
    """A sealed copy of a v2 receipt rewritten into a retired family (#1052)."""
    from copy import deepcopy
    from stock_mates.research.report_planner_led_receipt import seal_record
    record=deepcopy(receipt.record)
    if change is None:record.pop('report_section_policy')
    else:record['report_section_policy']=change
    return receipt.model_copy(update={'record':record,'receipt_digest':seal_record(record)})


def test_packed_generation_is_rejected_before_source_or_provider_access():
    from stock_mates.research.report_planner_led_runtime import _writer_stages
    with pytest.raises(ValueError, match='^report_section_policy_invalid$'):
        _writer_stages(issuer='AAPL', cik='0000999001', cutoff='', target=None,
            plan=None, pool=None, sources=None, retrieval=None, root=None, plan_receipt=None,
            planner_events=None, client=None, receipt_path=None, repository_root=None, capacity_policy=None)


@pytest.mark.parametrize('parent_version', [1, 2])
def test_source_free_receipt_rejects_rehashed_parent_version_mismatch(tmp_path, parent_version):
    from stock_mates.research.report_planner_led_receipt import (
        PlannerReceipt, seal_record, source_views, verify_planner_receipt,
    )
    from stock_mates.retrieval.document_index_v3 import _digest as chunk_digest
    from stock_mates.retrieval.sec_structural_extraction import _digest as document_digest

    receipt, _, _ = run_v2(tmp_path)
    record = json.loads(json.dumps(receipt.record))
    source = record['sources'][0]
    document = source['document']
    document['extractor_version'] = f'sec-structural-visible-extractor.v{parent_version}'
    document['document_digest'] = document_digest('sec-structural-document.v1',
        {k: v for k, v in document.items() if k != 'document_digest'})
    for chunk in source['chunks']:
        chunk['structural_document_digest'] = document['document_digest']
        chunk['extractor_version'] = f'sec-structural-visible-extractor.v{3-parent_version}'
        chunk['chunk_id'] = chunk_digest('document-chunk-identity.v3',
            {k: v for k, v in chunk.items() if k != 'chunk_id'})
    tampered = PlannerReceipt(record=record, receipt_digest=seal_record(record))
    with pytest.raises(ValueError, match='structural identity'):
        source_views(record['sources'], cik=record['cik'], cutoff=record['cutoff'])
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(tampered)


def test_receipt_forecast_includes_retained_financial_records():
    from stock_mates.research.report_planner_led_receipt import receipt_forecast,retain_sources
    from stock_mates.research.canonical import canonical_json_bytes_v1
    source,_,_=prepared()
    arguments=dict(source_records=retain_sources((source,)),sources=(source,),cutoff=request().requested_at)
    records=[{'retained':'x'*10000}]
    assert receipt_forecast(**arguments,financial_records=records)-receipt_forecast(**arguments)==len(
        canonical_json_bytes_v1(records))-len(canonical_json_bytes_v1([]))


@pytest.fixture(scope='module')
def openai_receipt(tmp_path_factory):
    """One default-backend receipt shared by read-only checks (each run_v2 costs a full mocked run)."""
    return run_v2(tmp_path_factory.mktemp('openai'))[0]


@pytest.mark.parametrize('field',['package','report','accounting','pool','plan','writer_attempts','sources'])
def test_receipt_tampering_is_rejected_even_after_outer_digest_is_resealed(openai_receipt,field):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt, PlannerReceipt, seal_record
    record=json.loads(json.dumps(openai_receipt.record));record[field]={}
    with pytest.raises(ValueError):verify_planner_receipt(PlannerReceipt(record=record,receipt_digest=seal_record(record)))


def sqlite_fixture(tmp_path, *, source=None, sqlite_version=None):
    import sqlite3
    from stock_mates.storage.db import create_engine_for_path, init_database, create_session_factory
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from tests.test_quarterly_fundamental import _metric
    from datetime import date
    if source is None:
        source,_,_=prepared()
    sources=source if isinstance(source,tuple) else (source,)
    chunks=tuple(c for s in sources for c in s.chunks)
    path=tmp_path/'source.sqlite3';engine=create_engine_for_path(path);init_database(engine)
    build=build_document_index_metadata_v3(chunks=chunks,sqlite_version=sqlite_version or sqlite3.sqlite_version)
    with create_session_factory(engine)() as session:
        for item in sources:
            DocumentSnapshotRepository(session).save(item.snapshot)
            SecPrimaryFilingMetadataV2Repository(session).save(item.metadata)
        ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).publish(
            build=build,structural_documents=tuple(s.document for s in sources),chunks=chunks,route_bindings=())
        for metric,tag,value in [('revenues','Revenues','120'),('net_income','NetIncomeLoss','-30')]:
            QuarterlyFundamentalRepository(session).save(_metric(metric=metric,tag=tag,value=value,
                fiscal_year=2026,fiscal_period='Q2',start_date=date(2026,4,1),end_date=date(2026,6,30),
                filed_date=date(2026,8,1)),source_policy=resolve_sec_fundamental_policy())
            QuarterlyFundamentalRepository(session).save(_metric(metric=metric,tag=tag,value='999',
                fiscal_year=2026,fiscal_period='Q3',start_date=date(2026,7,1),end_date=date(2026,9,30),
                filed_date=date(2026,10,1),accession_number='0000999001-26-000003'),
                source_policy=resolve_sec_fundamental_policy())
        session.commit()
    engine.dispose()
    return path,build.build_id


def test_pool_direct_loads_large_verified_source_without_whole_filing_summary_limits(tmp_path):
    import sqlite3
    from types import SimpleNamespace
    from stock_mates.storage.db import create_engine_for_path, init_database, create_session_factory
    from stock_mates.retrieval.document_index_v3 import build_document_index_metadata_v3
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository
    from stock_mates.research.report_planner_led_runtime import load_planner_led_sources
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.whole_filing_coverage import WholeFilingCoverageError
    from tests.test_whole_filing_coverage import _issuer_identity

    source = _filing('10-K', '0000999001-26-000010', 1,
        '<!--' + 'x' * (4 * 1024**2) + '-->'
        '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>')
    # Full-filing summary qualification keeps its frozen source-size ceiling.
    with pytest.raises(WholeFilingCoverageError, match='coverage_limit_exceeded'):
        _v6_annual(source)
    engine = create_engine_for_path(tmp_path/'large-source.sqlite3')
    init_database(engine)
    build = build_document_index_metadata_v3(chunks=source.chunks, sqlite_version=sqlite3.sqlite_version)
    try:
        with create_session_factory(engine)() as session:
            DocumentSnapshotRepository(session).save(source.snapshot)
            SecPrimaryFilingMetadataV2Repository(session).save(source.metadata)
            ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).publish(
                build=build, structural_documents=(source.document,), chunks=source.chunks, route_bindings=())
            session.commit()
            runner = SimpleNamespace(issuer_identities={'AAPL':_issuer_identity()},
                build_id=build.build_id, cutoff=request().requested_at)
            sources, cik = load_planner_led_sources(runner, session, 'AAPL')
            assert cik == '0000999001' and len(sources) == 1
            assert sources[0].snapshot == source.snapshot
            assert sources[0].document == source.document and sources[0].chunks == source.chunks
            pool = build_candidate_pool(sources=sources, cutoff=request().requested_at,
                                        rankings={}, retain_inputs=True, byte_limit=655360)
            assert [p['body'] for p in pool['expanded']] == ['Enterprise software contracts.']
    finally:
        engine.dispose()


def test_missing_destination_fails_before_startup(tmp_path):
    from stock_mates.config import Settings
    from stock_mates.workbench.lifecycle import build_dependencies
    with pytest.raises(ValueError,match='planner_receipt_destination_invalid'):
        build_dependencies(Settings(_env_file=None,
            report_receipt_directory='missing',database_path=tmp_path/'unused.sqlite3',**models()))
    assert not (tmp_path/'unused.sqlite3').exists()


def test_failed_unknown_and_extra_attempts_keep_reservations():
    from stock_mates.research.report_planner_led_receipt import usage_accounting
    from stock_mates.research.report_planner_led_receipt import call_cost
    policy='report-llm-backend.openai.v1'
    result=usage_accounting([{'stage':'writer','outcome':'provider_exception_usage_unknown',
        'provider_attempt_count':1,'usage_metadata':{},'input_token_reservation':300128,'output_token_reservation':32768},
        {'stage':'planner','outcome':'provider_exception_usage_known','provider_attempt_count':2,
         'usage_metadata':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':120},
         'input_token_reservation':40128,'output_token_reservation':8192}],policy=policy)
    assert result['calls']==3 and result['unknown_usage_attempts']==2
    assert result['input_tokens']==100 and result['output_tokens']==20
    # #1299: each unknown attempt reserves its own call's recorded bound at GPT's tariff: the failed writer call once,
    # and the planner's hidden extra attempt once.
    assert result['unknown_cost_reservation_micro_usd']==call_cost(300128,32768,policy)+call_cost(40128,8192,policy)
    assert result['cost_micro_usd']>result['known_cost_micro_usd']


def scoped_file(conversation_id, symbol='AAPL', subject_id=None):
    """A retired scoped-format receipt file: only the outer shape the reader inspects (#1052)."""
    from stock_mates.research.canonical import canonical_json_bytes_v1
    saved = {'conversation_id': conversation_id, 'symbol': symbol, 'evidence_cutoff': '2026-10-09T00:00:00.000000Z',
             'root_answer': {'recorded_at': '2026-10-09T00:00:00.000000Z'}}
    if subject_id is not None:
        saved['subject_id'] = subject_id
    return canonical_json_bytes_v1({'schema_version': 'report-source-first-experiment-receipt.v1',
                                    'saved_report_json': json.dumps(saved), 'receipt_digest': '0' * 64})


def test_retired_and_tampered_receipts_fail_with_distinct_errors(tmp_path):
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError, seal_record, verify_planner_receipt
    receipt, _, _ = run_v2(tmp_path)
    assert verify_planner_receipt(receipt) == receipt
    # Pre-adaptive (no section policy) and adaptive v1 records are retired, even when sealed correctly.
    for change in (None, 'report-section-writer.adaptive.v1'):
        with pytest.raises(RetiredReceiptError, match='^planner_receipt_retired$'):
            verify_planner_receipt(retired(receipt, change))
        with pytest.raises(RetiredReceiptError, match='^planner_receipt_retired$'):
            verify_planner_receipt(retired(receipt, change).model_dump(mode='json'))
    # A tampered v2 record is an integrity failure, whether or not it is resealed.
    record = json.loads(json.dumps(receipt.record))
    record['report']['answer_text'] += ' Tampered.'
    for digest in (receipt.receipt_digest, seal_record(record), seal_record(receipt.record)):
        tampered = receipt.model_copy(update={'record': record, 'receipt_digest': digest})
        with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$') as caught:
            verify_planner_receipt(tampered)
        assert not isinstance(caught.value, RetiredReceiptError)


# #1185: the one value current code records for each versioned field. Any other value, or none, is retired.
CURRENT_POLICIES = {
    ('analysis', 'policy'): 'report-analysis-mode.v5',
    ('report_section_policy',): 'report-section-writer.adaptive.v2',
    ('writer_specifics_policy',): 'report-writer-specifics.v17', ('repair_policy',): 'report-numeric-repair.v12',
    ('withholding', 'policy'): 'writer-claim-withholding.v6', ('numeric_policy',): 'numeric-claim-policy.v11',
    ('report_scope_policy',): 'report-notes-scope.v16', ('report_coverage', 'policy'): 'report-section-coverage.v6',
    ('financial_period_policy',): 'report-financial-period.v5', ('financial_key_metric_policy',): 'report-key-metrics.v11',
    ('financial_segment_policy',): 'report-segment-lines.v6', ('financial_derived_policy',): 'report-derived-metrics.v2',
    ('financial_annual_policy',): 'report-financial-annual-lines.v1',
    ('financial_comparative_policy',): 'report-financial-comparatives.v1',
    ('pool_priority_policy',): 'report-pool-priority.v16', ('writer_safety_policy',): 'report-writer-safety.v4',
    ('company_context', 'policy'): 'report-company-context.v3', ('notice_grouping_policy',): 'report-notice-grouping.v1',
    ('filing_freshness', 'policy'): 'report-pool-freshness.v3', ('status_freshness', 'policy'): 'report-status-freshness.v1',
    ('financial_revenue_policy',): 'report-total-revenue.v2',
    ('report_limitation_policy',): 'report-table-intro-count.v1',
    ('plan', 'policy'): 'report-planner.v6',
    ('plan', 'retrieval', 'policy'): 'report-need-retrieval.v3',
    ('retrieval', 'policy'): 'report-topic-retrieval.v2', ('plan', 'view_policy'): 'report-inventory-view.v3',
}
RETIRED_VALUES = [
    (('report_section_policy',), 'report-section-writer.adaptive.v1'),
    (('capacity', 'policy'), 'report-pool-direct-writer-parameters.v1'),
    (('capacity', 'policy'), 'report-adaptive-capacity.v1'),
    (('writer_specifics_policy',), 'report-writer-specifics.v9'), (('writer_specifics_policy',), 'report-writer-specifics.v1'),
    (('repair_policy',), 'report-numeric-repair.v9'),  # #1384
    (('plan', 'policy'), 'report-planner.v3'), (('pool_priority_policy',), 'report-pool-priority.v14'),  # #1394
    (('pool_priority_policy',), 'report-pool-priority.v15'),  # #1481
    (('plan', 'retrieval', 'policy'), 'report-need-retrieval.v2'), (('retrieval', 'policy'), 'report-topic-retrieval.v1'),
    (('plan', 'view_policy'), 'report-inventory-view.v2'),
    (('repair_policy',), 'report-numeric-repair.v8'), (('repair_policy',), 'report-numeric-repair.v1'),
    (('withholding', 'policy'), 'writer-claim-withholding.v3'), (('numeric_policy',), 'numeric-claim-policy.v7'),
    (('report_scope_policy',), 'report-notes-scope.v7'), (('report_coverage', 'policy'), 'report-section-coverage.v2'),
    (('report_coverage', 'policy'), 'report-section-coverage.v3'),  # #1318
    (('financial_period_policy',), 'report-financial-period.v4'), (('financial_key_metric_policy',), 'report-key-metrics.v3'),
    (('financial_segment_policy',), 'report-segment-lines.v1'), (('pool_priority_policy',), 'report-pool-priority.v5'),
    (('pool_priority_policy',), 'report-pool-priority.v7'),
    (('writer_safety_policy',), 'report-writer-safety.v2'), (('company_context', 'policy'), 'report-company-context.v1'),
    (('filing_freshness', 'policy'), 'report-pool-freshness.v2'), (('financial_revenue_policy',), 'report-total-revenue.v1'),
    *((path, None) for path in CURRENT_POLICIES), (('embedding_backend_policy',), None),
]


def _with(record, path, value):
    from copy import deepcopy
    record = deepcopy(record)
    target = record
    for key in path[:-1]:
        target = target[key]
    if value is None:
        target.pop(path[-1])
    else:
        target[path[-1]] = value
    return record


@pytest.mark.parametrize('haiku', [False, True])
def test_current_runs_record_exactly_the_current_policies(tmp_path, haiku):
    from stock_mates.research.report_planner_led_receipt import _recorded, current_policies, verify_planner_receipt
    from stock_mates.config import Settings
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    from stock_mates.workbench import lifecycle
    settings = Settings(_env_file=None, **models(HAIKU if haiku else GPT))
    configuration = PoolDirectConfiguration.model_validate(lifecycle._report_stages(settings))
    receipt, _, _ = run_v2(tmp_path, HaikuClient() if haiku else None, configuration=configuration)
    assert {path: _recorded(receipt.record, path) for path in CURRENT_POLICIES} == CURRENT_POLICIES == current_policies()
    assert receipt.record['capacity']['policy'] == 'report-adaptive-capacity.v3'  # #1227: every report model
    assert receipt.record['embedding_backend_policy'] == 'report-embedding-backend.openai.v1'
    # #1292: no backend records a provider-keyed plan-repair policy; one repair rule holds for every model.
    assert 'section_plan_repair_policy' not in receipt.record and 'report_plan' not in receipt.record
    assert verify_planner_receipt(receipt) == receipt


@pytest.mark.parametrize('path,value', RETIRED_VALUES, ids=lambda item: '.'.join(item) if isinstance(item, tuple) else str(item))
def test_any_older_or_missing_policy_version_is_retired(tmp_path, path, value):
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError, seal_record, verify_planner_receipt
    receipt, _, _ = run_v2(tmp_path)
    record = _with(receipt.record, path, value)
    old = receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
    for candidate in (old, old.sealed().model_dump(mode='json')):
        with pytest.raises(RetiredReceiptError, match='^planner_receipt_retired$'):
            verify_planner_receipt(candidate)


@pytest.mark.parametrize('path,value', [(('repair_policy',), 'report-numeric-repair.v8'),
                                        (('withholding', 'policy'), 'writer-claim-withholding.v3'),
                                        (('report_coverage', 'policy'), None)])
def test_an_unresealed_edit_of_a_versioned_field_fails_integrity(tmp_path, path, value):
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError, verify_planner_receipt
    receipt, _, _ = run_v2(tmp_path)
    edited = receipt.model_copy(update={'record': _with(receipt.record, path, value)})
    for candidate in (edited, edited.sealed().model_dump(mode='json')):
        with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$') as caught:
            verify_planner_receipt(candidate)
        assert not isinstance(caught.value, RetiredReceiptError)


def test_selector_receipt_fails_closed_with_typed_error(tmp_path):
    from stock_mates.research.report_planner_led_receipt import (
        PlannerReceipt, RetiredReceiptError, seal_record, verify_planner_receipt,
    )
    # A v2 receipt may not hide an unused selector key; a selector-era record is retired
    # (#1052) with a typed error, before any import of the excluded selector.
    receipt, _, _ = run_v2(tmp_path)
    record = {**receipt.record, 'selector': {}}
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(PlannerReceipt(record=record, receipt_digest=seal_record(record)))
    record = {k: v for k, v in record.items() if k != 'report_section_policy'}
    with pytest.raises(RetiredReceiptError, match='^planner_receipt_retired$'):
        verify_planner_receipt(PlannerReceipt(record=record, receipt_digest=seal_record(record)))


def test_retired_receipts_are_catalogued_unsupported_and_reopen_as_retired(tmp_path):
    from stock_mates.research import report_planner_led_receipt as reader_module
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError
    receipt, _, directory = run_v2(tmp_path)
    current = receipt.record['saved_report']['conversation_id']
    old = retired(receipt)
    # A distinct conversation, so the retired planner-led file is the only match.
    record = json.loads(json.dumps(old.record)); record['saved_report']['conversation_id'] = 'c' * 64
    from stock_mates.research.report_planner_led_receipt import seal_record
    old = old.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
    (directory / 'retired.json').write_bytes(sealed_bytes(old))
    (directory / 'scoped.json').write_bytes(scoped_file('d' * 64))
    reader = reader_module.PlannerReceiptReader(directory)
    items = {item['report_ref']: item for item in reader.catalog('AAPL')}
    assert items[current]['eligibility'] == 'unverified'
    assert items['c' * 64]['eligibility'] == items['d' * 64]['eligibility'] == 'unsupported_schema'
    assert reader(current) == opened(receipt)
    for conversation in ('c' * 64, 'd' * 64):
        with pytest.raises(RetiredReceiptError, match='^planner_receipt_retired$'):
            reader_module.reopen_planner_receipt(directory, conversation)
        with pytest.raises(RetiredReceiptError):
            reader(conversation)
    # Unattributable retired files are skipped, never opened.
    assert reader_module.reopen_planner_receipt(directory, current) == opened(receipt)


def test_a_sealed_receipt_under_an_older_policy_version_is_catalogued_and_opens_but_is_not_replayed(tmp_path):
    """#1185, #1390: a file under an older repair policy (current seal format) opens and names the difference; only
    full replay refuses it."""
    from stock_mates.research import report_planner_led_receipt as reader_module
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError, seal_record
    from stock_mates.research.report_pool_direct_writer import ADAPTIVE_REPAIR_POLICIES
    receipt, _, directory = run_v2(tmp_path)
    current = receipt.record['saved_report']['conversation_id']
    record = _with(receipt.record, ('repair_policy',), 'report-numeric-repair.v8')
    record['saved_report']['conversation_id'] = 'e' * 64
    old = receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
    (directory / 'older-version.json').write_bytes(sealed_bytes(old))
    reader = reader_module.PlannerReceiptReader(directory)
    items = {item['report_ref']: item for item in reader.catalog('AAPL')}
    assert items['e' * 64]['eligibility'] == 'unverified'
    difference = ('repair_policy', 'report-numeric-repair.v8', ADAPTIVE_REPAIR_POLICIES[V2])
    assert reader('e' * 64) == opened(old, [difference])
    with pytest.raises(RetiredReceiptError, match='^planner_receipt_retired$'):
        reader_module.load_planner_receipt(directory / 'older-version.json')
    assert reader_module.reopen_planner_receipt(directory, current) == opened(receipt)


def test_report_receipt_reservation_overflow_stops_before_planner(tmp_path,monkeypatch):
    # The referenced closure (#1134) is admitted exactly, before the planner call. A saved-receipt
    # forecast overflow reaches the same refusal (test_receipt_forecast_overflow_has_zero_dispatch);
    # the per-object ceiling goes through the same admission (tests/test_report_pool_direct.py).
    from stock_mates.research import report_planner_led_receipt as receipts
    monkeypatch.setattr(receipts,'source_closure',lambda *a,**k:(receipts.MAX_SOURCE_CLOSURE_BYTES+1,1))
    client=AdaptiveClient()
    with pytest.raises(ValueError,match='report_receipt_capacity'):run_v2(tmp_path,client)
    assert client.calls==[] and not list((tmp_path/'receipts').iterdir())


def test_receipt_forecast_overflow_has_zero_dispatch(tmp_path,monkeypatch):
    from stock_mates.research import report_financial_comparatives as comparatives
    from stock_mates.research.report_planner_led_receipt import MAX_RECEIPT_BYTES
    monkeypatch.setattr(comparatives,'comparative_receipt_bound',lambda:MAX_RECEIPT_BYTES)
    client=AdaptiveClient()
    with pytest.raises(ValueError,match='^report_receipt_capacity$'):run_v2(tmp_path,client)
    assert client.calls==[] and not list((tmp_path/'receipts').iterdir())


def test_standalone_reader_skips_unattributable_planner_corruption(tmp_path):
    from stock_mates.research import report_planner_led_receipt as reader_module
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_source_first_runtime import ScopedReceiptIntegrityError, ScopedReceiptFileWarning
    import warnings
    receipt,_,directory=run_v2(tmp_path)
    conversation=receipt.record['saved_report']['conversation_id']
    damaged=json.loads(sealed_bytes(receipt))
    damaged['record']['saved_report']['conversation_id']='e'*64
    (directory/'unrelated.json').write_bytes(canonical_json_bytes_v1(damaged))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        assert reader_module.reopen_planner_receipt(directory,conversation)==opened(receipt)
    assert not caught
    # #1390: a file that does not contain the conversation ID is never parsed, so it raises no warning; one that
    # contains it but cannot be read is named and skipped.
    (directory/'unparseable.json').write_text('{')
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        assert reader_module.reopen_planner_receipt(directory,conversation)==opened(receipt)
    assert not caught
    (directory/'unparseable.json').write_text('{"'+conversation+'"')
    with pytest.warns(ScopedReceiptFileWarning,match='scoped_receipt_file_invalid'):
        assert reader_module.reopen_planner_receipt(directory,conversation)==opened(receipt)
    (directory/'unparseable.json').unlink()
    with pytest.raises(ScopedReceiptIntegrityError):
        reader_module.reopen_planner_receipt(directory,'e'*64)


def test_standalone_reader_checks_all_duplicate_matches(tmp_path):
    from stock_mates.research import report_planner_led_receipt as reader_module
    from stock_mates.research.report_source_first_runtime import ScopedReceiptIntegrityError
    receipt,_,directory=run_v2(tmp_path)
    (directory/'duplicate.json').write_bytes(next(directory.glob('*.json')).read_bytes())
    with pytest.raises(ScopedReceiptIntegrityError):
        reader_module.reopen_planner_receipt(directory,receipt.record['saved_report']['conversation_id'])


def test_openai_requests_stay_byte_identical_and_record_the_openai_policy(openai_receipt):
    """#1120 acceptance 2: digests computed on main ff35d132 before the backend switch."""
    record=openai_receipt.record
    # #1292: the research request (was cf76ee4c...: questions lose objective and priority, the core is stage-neutral);
    # the structure stage (on the planner journal) replaces the section plan (was 93eb9a41...); the writer reads the
    # research context, without the company view, in place of the brief (was 8c7ba6d4..., then ea97da93...).
    # #1394: view v3 (was da845f8f...).
    # #1465 A2: context v3 and planner v5 (was 245dbcb1...; the structure request was a1726d55..., the writer 5622165e...).
    # #1465 8+6: planner v6, six question slots (was 5ff18b17...).
    # #1481 planner fix B: the concentration question instruction (was ecb91f4b...).
    assert record['planner_events'][0]['request_digest']=='ff4ecc4f7a1cd5fbe85cefcad6c308ac080498164ecff8e64b6192f88c0e41d8'
    # #1314: six rows per structure section (was 19fc0cc5...); #1318: economics and competition areas (was 4f1862ba...).
    assert record['planner_events'][2]['request_digest']=='6161afe465421f4c49c2bcc9113149cff748ed7893d6d7a7adecf15433017cbb'
    # #1397: the numeric v9 writer prompt (was 30e3a5d4...). #1398: figure lines, depth block, no claim count (was c12b6f41...).
    # #1432: the exact-section sentence (was 04190a07...), then the numeric v10 policy label (was a1949ab1...),
    # then the v16 checklist (was 78c93f16...), then the numeric v11 policy label (was 9bfe65b6...).
    # #1567: the v17 checklist scale sentence (was dd33d6c5...).
    assert [a['request_digest'] for a in record['writer_attempts']]==['862d431ef29c8d0d74a1dbf22c4e3a99da9c2466a625def8ed23b8be00909fb0']
    assert record['llm_backend_policy']=='report-llm-backend.openai.v1'
    # #1227 T1: GPT's recorded tariff has two tiers; the requests above are unchanged.
    assert record['tariff']=={'tiers':[
        {'input_micro_usd_per_million':125000,'max_prompt_tokens':272000,'output_micro_usd_per_million':500000,
         'uncached_input_micro_usd_per_million':100000,'cache_read_micro_usd_per_million':10000},
        {'input_micro_usd_per_million':250000,'max_prompt_tokens':None,'output_micro_usd_per_million':750000,
         'uncached_input_micro_usd_per_million':200000,'cache_read_micro_usd_per_million':20000}]}
    events=[record['planner_events'][1],record['planner_events'][3],*record['writer_attempts']]
    assert not any('wire_request_digest' in e for e in events)


HAIKU_STAGE={'model':'claude-haiku-5-5','effort':'medium','service_tier':'standard'}


class HaikuClient(AdaptiveClient):
    provider='anthropic'
    model='claude-haiku-5-5'
    route='anthropic/claude-haiku-5-5'
    returned_model='claude-haiku-5-5'
    returned_service_tier='standard'

    def __init__(self, *, refuse=None, **kwargs):
        super().__init__(**kwargs);self.refuse=refuse

    def complete(self, messages, *, controls):
        response=super().complete(messages,controls=controls).model_copy(update={
            'provider':self.provider,'model':self.model,'route':self.route})
        if self.refuse==controls.response_format['json_schema']['name']:
            response=response.model_copy(update={'refusal':True,'finish_reason':'content_filter'})
        return response


def test_haiku_receipt_records_its_backend_policy_and_replays_only_under_it(tmp_path,monkeypatch):
    from copy import deepcopy
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    configuration=pool_configuration(planner=HAIKU_STAGE,writer=HAIKU_STAGE)
    receipt,_client,directory=run_v2(tmp_path,HaikuClient(),configuration=configuration)
    record=receipt.record
    assert record['llm_backend_policy']=='report-llm-backend.anthropic.v1'
    assert record['tariff']==receipts.policy_tariff('report-llm-backend.anthropic.v1')
    events=[record['planner_events'][1],record['planner_events'][3],*record['writer_attempts']]
    assert all(e['provider']=='anthropic' and len(e['wire_request_digest'])==64 for e in events)
    events.append(record['analysis']['event'])  # #1490: the analysis call is counted too
    assert record['planner_events'][0]['input_token_reservation']==record['planner_events'][0]['request_bytes']+4864
    assert record['accounting']['known_cost_micro_usd']==sum(
        receipts.call_cost(100,20,'report-llm-backend.anthropic.v1') for _ in events)
    saved=next(p for p in directory.glob('*.json'))
    assert receipts.load_planner_receipt(saved).record==record

    def rejected(change):
        tampered=deepcopy(record);change(tampered)
        with pytest.raises(ValueError):
            receipts.verify_planner_receipt(receipts.PlannerReceipt(record=tampered,receipt_digest=receipts.seal_record(tampered)))
    rejected(lambda r:r.pop('llm_backend_policy'))
    rejected(lambda r:r.update(llm_backend_policy='report-llm-backend.openai.v1',tariff=receipts.policy_tariff('report-llm-backend.openai.v1')))
    rejected(lambda r:r.update(llm_backend_policy='report-llm-backend.anthropic.v9'))
    rejected(lambda r:r['tariff']['tiers'][1].update(input_micro_usd_per_million=1))
    rejected(lambda r:r['writer_attempts'][0].update(wire_request_digest='0'*64))
    # #1178: one current tariff per model; a changed price is refused against the recorded one, never replayed.
    from stock_mates.llm import model_profiles
    haiku=model_profiles.profile('claude-haiku-5-5')
    tariff=deepcopy(haiku.tariff);tariff['tiers'][0]['input_micro_usd_per_million']=1
    monkeypatch.setattr(model_profiles,'_profiles',lambda:{**model_profiles._load(),haiku.id:haiku.model_copy(update={'tariff':tariff})})
    with pytest.raises(ValueError,match='planner_receipt_integrity_failed'):
        receipts.verify_planner_receipt(receipt)


@pytest.mark.parametrize('backend,schema,code',[
    ('anthropic','structure','report_planner_refused'),
    ('openai','report_section_writer_v1','report_writer_refused')])
def test_stage_refusals_are_named_after_identity_passes(tmp_path,backend,schema,code):
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    if backend=='anthropic':
        client,configuration=PlanSequenceHaikuClient(['refused']),pool_configuration(planner=HAIKU_STAGE,writer=HAIKU_STAGE)
    else:
        client,configuration=AdaptiveClient(),None
        original=client.complete
        def complete(messages,*,controls):
            response=original(messages,controls=controls)
            if controls.response_format['json_schema']['name']==schema:
                response=response.model_copy(update={'refusal':True,'finish_reason':'content_filter'})
            return response
        client.complete=complete
    with pytest.raises(ValueError,match='^'+code+'$'):
        run_v2(tmp_path,client,configuration=configuration)


class LongThinkingHaikuClient(HaikuClient):
    """Writer calls report more output than v1's cap: thinking past 32,768 tokens (#1173)."""
    def __init__(self, *, completion, finish='stop', empty=False, **kwargs):
        super().__init__(**kwargs);self.completion,self.finish,self.empty=completion,finish,empty
        self.writer_caps=[]

    def complete(self, messages, *, controls):
        response=super().complete(messages,controls=controls)
        name=controls.response_format['json_schema']['name']
        self.writer_caps.append((name,controls.max_completion_tokens))
        if name!='report_section_writer_v1':return response
        return response.model_copy(update={'finish_reason':self.finish,'text':'' if self.empty else response.text,
            'usage_metadata':{'prompt_tokens':100,'completion_tokens':self.completion,'total_tokens':100+self.completion}})


def test_haiku_writer_v3_cap_admits_thinking_past_65536(tmp_path):
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration, writer_parameters
    # #1177: drafts on the largest Haiku pools thought past 65,536; v3 takes 128,000 from the Haiku profile.
    v3=pool_configuration(planner=HAIKU_STAGE,writer=HAIKU_STAGE,**writer_parameters('claude-haiku-5-5'))
    database=sqlite_fixture(tmp_path)
    for name in ('v3','cut'):(tmp_path/name).mkdir()
    receipt,client,_=run_v2(tmp_path/'v3',LongThinkingHaikuClient(completion=100000),configuration=v3,database=database)
    caps=dict(client.writer_caps)
    # The planner's last call is the structure stage's, at the profile's structure cap (#1292).
    assert (caps['report_section_writer_v1'],caps['stock_mates_report_plan_v2'])==(128000,32768)
    assert receipt.record['writer_attempts'][0]['usage_metadata']['completion_tokens']==100000
    assert receipt.record['writer_attempts'][0]['controls']['max_completion_tokens']==128000
    assert receipt.record['capacity']['model_profile']=='claude-haiku-5-5'
    receipts.verify_planner_receipt(receipt)
    # The recorded truncation shape (the whole cap spent thinking, no text) still refuses cleanly.
    with pytest.raises(ValueError,match='^report_writer_truncated$'):
        run_v2(tmp_path/'cut',LongThinkingHaikuClient(completion=128000,finish='length',empty=True),configuration=v3,
               database=database)


class PlanSequenceHaikuClient(HaikuClient):
    """Haiku with one scripted structure reply per call: valid, unknown_row, truncated or refused (#1292)."""
    def __init__(self, plans, **kwargs):
        super().__init__(**kwargs);self.plans=list(plans);self.plan_requests=[]

    def complete(self, messages, *, controls):
        from tests.plan_replies import is_structure_call
        from tests.test_report_adaptive_sections import adaptive_plan
        if is_structure_call(controls):
            kind=self.plans.pop(0);self.plan_requests.append(messages)
            self.plan=self.fault=None
            if kind=='unknown_row':
                self.plan=adaptive_plan(wire=True);self.plan['sections'][1]['rows']=['P999']
            elif kind=='truncated':self.fault='truncated'
            response=super().complete(messages,controls=controls)
            if kind=='refused':
                response=response.model_copy(update={'refusal':True,'finish_reason':'content_filter'})
            return response
        return super().complete(messages,controls=controls)


class PlanSequenceOpenAIClient(PlanSequenceHaikuClient):
    provider='openai';model='gpt-6-luna';route='openai/gpt-6-luna';returned_model='gpt-6-luna';returned_service_tier='default'


@pytest.mark.parametrize('backend',['anthropic','openai'])
@pytest.mark.parametrize('plans,code',[
    (['unknown_row','valid'],None),(['unknown_row','unknown_row'],'report_structure_plan_invalid'),
    (['truncated'],'report_planner_response_invalid'),(['refused'],'report_planner_refused')])
def test_the_structure_stage_repairs_once_on_every_backend_then_accepts_or_refuses(tmp_path,backend,plans,code):
    """#1292: one repair rule for every model (no provider-keyed policy): a structure reply rejected whole repairs once,
    fed the validator's reasons; the same validator judges the repair; return-check failures never repair. The
    receipt replays both stages from the one planner journal."""
    from copy import deepcopy
    from stock_mates.research import report_planner as rp
    from stock_mates.research import report_planner_led_receipt as receipts
    configuration=pool_configuration(planner=HAIKU_STAGE,writer=HAIKU_STAGE) if backend=='anthropic' else None
    client=(PlanSequenceHaikuClient if backend=='anthropic' else PlanSequenceOpenAIClient)(plans)
    if code is not None:
        with pytest.raises(ValueError,match='^'+code+'$') as failed:
            run_v2(tmp_path,client,configuration=configuration)
        journal=[json.loads(line) for path in (tmp_path/'receipts').glob('*.planner.jsonl')
                 for line in path.read_text().splitlines()]
        calls=2 if plans==['unknown_row','unknown_row'] else 1
        assert len(client.plan_requests)==calls and len(journal)==2+2*calls and not client.plans
        assert not list((tmp_path/'receipts').glob('*.json')) and not any('report_plan' in c for c in client.calls)
        # #1322: the failure carries both replies' reasons (codes only) for the run's outcome; a call failure none.
        assert getattr(failed.value,'detail',None)==({
            'stage':'structure','repair':'identical','rejected':[
                {'reply':0,'reasons':['sections[1].rows:unknown_id']},
                {'reply':1,'reasons':['sections[1].rows:unknown_id']}]} if calls==2 else None)
        return
    receipt,_client,directory=run_v2(tmp_path,client,configuration=configuration)
    record=receipt.record
    events=record['planner_events']
    assert [(e['step'],e['ordinal']) for e in events]==[('research',0)]*2+[('structure',1)]*2+[('structure',2)]*2
    structure=record['plan']['structure']
    assert structure['repair']=='repaired' and 'sections[1].rows:unknown_id' in structure['rejected'][0]['reasons']
    repair=client.plan_requests[1]
    assert [m.role for m in repair]==['system','user','assistant','user'] and repair[2].content==events[3]['response']
    assert repair[3].content==rp.REPAIR_LINE+'\n'+json.dumps(
        ['sections[1].rows:unknown_id - '+rp.REPAIR_HINTS['unknown_id']])
    assert record['accounting']['calls']==5 and 'section_plan_repair_policy' not in record
    assert receipts.load_planner_receipt(next(directory.glob('*.json'))).record==record

    def rejected(change):
        tampered=deepcopy(record);change(tampered)
        with pytest.raises(ValueError):
            receipts.verify_planner_receipt(receipts.PlannerReceipt(record=tampered,receipt_digest=receipts.seal_record(tampered)))
    rejected(lambda r:r['plan']['structure']['rejected'][0]['reasons'].append('plan:invalid'))
    rejected(lambda r:r['planner_events'][3].update(response=r['planner_events'][5]['response']))
    rejected(lambda r:r.update(planner_events=r['planner_events'][:4]))
    rejected(lambda r:r['research_context']['gaps'].append('T1'))
    other='report-llm-backend.openai.v1' if backend=='anthropic' else 'report-llm-backend.anthropic.v1'
    rejected(lambda r:r.update(llm_backend_policy=other))


def test_preparation_still_refuses_unknown_usage_that_has_no_recorded_bound(tmp_path, monkeypatch):
    """#1299: an unknown-usage attempt without a bound makes the reservation None, never a new error; preparation
    still refuses it with its own code."""
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    real, seen = receipts.usage_accounting, []

    def with_unknown(events, embeddings=(), **options):
        if 'embedding_policy' in options and not seen:  # the preparation total, the first run-level call
            seen.append(1)
            events = [*events, {'stage': 'planner', 'outcome': 'provider_exception_usage_unknown',
                                'provider_attempt_count': 1, 'usage_metadata': {}}]
            assert real(events, embeddings, **options)['unknown_cost_reservation_micro_usd'] is None
        return real(events, embeddings, **options)
    monkeypatch.setattr(receipts, 'usage_accounting', with_unknown)
    with pytest.raises(PlannerLedReportUnavailable, match='^report_preparation_usage_unknown$'):
        run_v2(tmp_path)
    assert seen


def test_receipt_verification_still_refuses_unknown_writer_usage(tmp_path):
    """#1299: a receipt whose writer usage is unknown to accounting (counts kept, total broken, so the per-attempt
    checks pass), resealed with matching accounting, still refuses at the accounting check."""
    from stock_mates.research.report_planner_led_receipt import (
        native_saved_report, seal_record, usage_accounting, verify_planner_receipt)
    receipt, _, _ = run_v2(tmp_path)
    verify_planner_receipt(receipt)
    record = json.loads(json.dumps(receipt.record))
    record['writer_attempts'][0]['usage_metadata']['total_tokens'] += 1
    record['accounting'] = usage_accounting(
        [*record['planner_events'], *record['writer_attempts']],
        [*(record['retrieval']['embedding_accounting'] if record['retrieval'] is not None else ())],
        policy=record['llm_backend_policy'], embedding_policy=record['embedding_backend_policy'])
    assert record['accounting']['unknown_usage_attempts'] == 1
    record['saved_report'] = native_saved_report(record)
    assert record['accounting']['unknown_cost_reservation_micro_usd'] is None  # the writer attempt keeps no bound
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))


def test_one_report_run_computes_the_scope_window_once_and_the_verifier_stays_independent(tmp_path, monkeypatch):
    from stock_mates.research import report_planner_led as module
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    database = sqlite_fixture(tmp_path)  # builds its own pool; count only the run
    calls, real = [], module._window
    monkeypatch.setattr(module, '_window', lambda *a, **k: calls.append(a) or real(*a, **k))
    receipt, _, _ = run_v2(tmp_path, database=database)
    assert len(calls) == 1  # #844: was three (topic chunks, candidate pool, coverage record)
    assert verify_planner_receipt(receipt) == receipt
    assert len(calls) == 1  # source-free replay re-derives its own window (`replay_window`), never this one
