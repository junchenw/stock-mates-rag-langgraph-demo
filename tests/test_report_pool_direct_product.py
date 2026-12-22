"""Product startup, request binding and source-free routes; synthetic inputs only."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from tests.model_selection import GPT, HAIKU, VOYAGE, models, pool_configuration
from tests.model_selection import OPENAI_PROFILE
from tests.support_dense_contracts import OPENAI_PRICING
from tests.report_run_helpers import generate_report

from stock_mates.config import Settings
from stock_mates.workbench import lifecycle
from tests.test_llm_provider_attempts import native


def settings(tmp_path, **updates):
    values=dict(database_path=tmp_path/'app.sqlite3',openai_api_key='synthetic-only',sec_user_agent='Test Suite test@example.com',**models())
    return Settings(_env_file=None,**{**values,**updates})


def test_blank_receipt_destination_is_absent():
    assert Settings(_env_file=None,report_receipt_directory='  ').report_receipt_directory is None


@pytest.mark.parametrize('fault,code',[
    ('model','llm_model_unknown'),
    ('key','planner_client_binding_invalid'),
    ('anthropic_key','planner_client_binding_invalid'),('backend_effort','report_llm_backend_effort_invalid')])
def test_product_prerequisites_fail_before_database(tmp_path,monkeypatch,fault,code):
    (tmp_path/'receipts').mkdir()
    (tmp_path/'sec-corpus').mkdir()
    updates=dict(external_artifacts_root=tmp_path,report_receipt_directory='receipts',openai_api_key='synthetic-only',
        sec_corpus_root=tmp_path/'sec-corpus')
    model=fault=='model'
    if fault=='key':updates.update(openai_api_key=None)  # OpenAI chat and OpenAI embeddings both need it
    if model:updates['llm_model']='openai/unknown'
    if fault in ('anthropic_key','backend_effort'):updates['llm_model']=HAIKU
    if fault=='backend_effort':
        updates['anthropic_api_key']='synthetic-only'
        # Set through the environment, the way an operator sets it (#1120, #1148).
        monkeypatch.setenv('STOCK_MATES_REPORT_WRITER_EFFORT','xhigh')
    def forbidden(*a,**k):raise AssertionError('database opened before prerequisites validated')
    monkeypatch.setattr(lifecycle,'create_engine_for_path',forbidden)
    configured=settings(tmp_path,**updates)
    with pytest.raises(ValueError,match='^STOCK_MATES_LLM_MODEL is not a report model' if model else '^'+code+'$'):
        lifecycle.build_dependencies(configured)


def test_anthropic_backend_binds_haiku_report_clients(tmp_path,monkeypatch):
    from stock_mates.llm.anthropic_messages import AnthropicMessagesClient
    options=product_options(tmp_path,monkeypatch,llm_model=HAIKU,anthropic_api_key='synthetic-only')
    configuration=options['configuration']
    assert [(s.model,s.effort,s.service_tier) for s in (configuration.planner,configuration.writer)]==[
        ('claude-haiku-5-5','medium','standard')]*2
    assert configuration.embedding.model=='text-embedding-3-small'
    planner,writer=options['client'],options['writer_client']
    assert all(type(c) is AnthropicMessagesClient for c in (planner,writer))
    # #1177: the Haiku writer client timeout and cap come from its model profile (v2); OpenAI keeps 180 s and v1.
    assert (planner.route,planner.max_retries,planner.timeout_seconds,writer.timeout_seconds)==(
        'anthropic/claude-haiku-5-5',0,900.0,900.0)  # #1292: the planner's structure stage carries the pool
    assert (configuration.parameter_policy,configuration.max_completion_tokens)==(
        'report-pool-direct-writer-parameters.v3',128000)


def test_local_embeddings_and_haiku_need_no_openai_key(tmp_path,monkeypatch):
    # #1228: the OpenAI key is required only by an OpenAI chat or embedding profile.
    options=product_options(tmp_path,monkeypatch,openai_api_key=None,anthropic_api_key='synthetic-only',
        **models(HAIKU,VOYAGE))
    assert options['configuration'].embedding.model=='voyage-4-nano-q8_0'


@pytest.mark.parametrize('updates,message',[
    (dict(**models(HAIKU)),'OpenAI embeddings'),
    (dict(**models(GPT,VOYAGE)),'OpenAI chat'),
    (dict(**models(HAIKU,VOYAGE)),'Anthropic chat')])
def test_each_selected_provider_key_is_still_required(tmp_path,monkeypatch,updates,message):
    # The Anthropic key rides along in the first case so only the OpenAI embedding profile can refuse it.
    held=dict(anthropic_api_key='synthetic-only') if message=='OpenAI embeddings' else {}
    def forbidden(*a,**k):raise AssertionError('database opened before prerequisites validated')
    monkeypatch.setattr(lifecycle,'create_engine_for_path',forbidden)
    configured=settings(tmp_path,external_artifacts_root=tmp_path,report_receipt_directory='receipts',
        sec_corpus_root=tmp_path/'sec-corpus',openai_api_key=None,**held,**updates)
    (tmp_path/'receipts').mkdir(); (tmp_path/'sec-corpus').mkdir()
    with pytest.raises(ValueError,match='^planner_client_binding_invalid$'):
        lifecycle.build_dependencies(configured)


def product_options(tmp_path,monkeypatch,configured=None,**updates):
    (tmp_path/'receipts').mkdir(exist_ok=True)
    (tmp_path/'sec-corpus').mkdir(exist_ok=True)
    configured=configured or settings(tmp_path,external_artifacts_root=tmp_path,
        report_receipt_directory='receipts',sec_corpus_root=tmp_path/'sec-corpus',**updates)
    deps=lifecycle.build_dependencies(configured)
    try:return dict(deps.planner_led_runner.options)
    finally:deps.shutdown()


def test_startup_composes_only_adaptive_v2(tmp_path,monkeypatch):
    # #1052: unset and explicit v2 compose the same adaptive v2 producer with its company-context directory.
    for name,updates in (('default',{}),('explicit',{'report_section_contract':'report-section-writer.adaptive.v2'})):
        (tmp_path/name).mkdir()
        options=product_options(tmp_path/name,monkeypatch,**updates)
        assert options['report_section_policy']=='report-section-writer.adaptive.v2'
        assert options['company_context_directory']==(tmp_path/name/'company-context').resolve()
        assert options['company_context_directory'].is_dir()


def test_adaptive_writer_stage_gets_its_own_longer_timeout(tmp_path,monkeypatch):
    # #907: the default adaptive writer request outlasts the shared 60 s LLM timeout on large issuers.
    updates={}
    (tmp_path/'default').mkdir()
    default=product_options(tmp_path/'default',monkeypatch,**updates)
    # #1292: the planner client carries the structure stage's pool-sized request, so it takes the same timeout.
    assert default['client'].timeout_seconds==180.0
    assert default['writer_client'] is not default['client']
    assert (default['writer_client'].model,default['writer_client'].max_retries)==(
        default['client'].model,0)
    assert default['writer_client'].timeout_seconds==180.0
    assert (default['configuration'].parameter_policy,default['configuration'].max_completion_tokens)==(
        'report-pool-direct-writer-parameters.v3',32768)
    (tmp_path/'longer').mkdir()
    longer=product_options(tmp_path/'longer',monkeypatch,llm_timeout_seconds=240.0,**updates)
    assert longer['client'].timeout_seconds==longer['writer_client'].timeout_seconds==240.0


@pytest.mark.parametrize('value',[None,'unknown','','none','report-section-writer.adaptive.v1'])
def test_unvalidated_section_contract_fails_before_database(tmp_path,monkeypatch,value):
    def forbidden(*a,**k):raise AssertionError('database opened before the section contract validated')
    monkeypatch.setattr(lifecycle,'create_engine_for_path',forbidden)
    (tmp_path/'receipts').mkdir()
    configured=settings(tmp_path,external_artifacts_root=tmp_path,report_receipt_directory='receipts').model_copy(update={'report_section_contract':value})
    with pytest.raises(ValueError,match='^report_section_contract_invalid$'):
        product_options(tmp_path,monkeypatch,configured=configured)


@pytest.mark.parametrize('destination',['missing','symlink','in_repo','absolute','escape'])
def test_destination_rejected_before_engine_creation(tmp_path,monkeypatch,destination):
    root=tmp_path/'external';root.mkdir()
    (root/'link').symlink_to(tmp_path,target_is_directory=True)
    relative={'missing':'missing','symlink':'link','in_repo':'receipts',
              'absolute':str(root),'escape':'../escape'}[destination]
    if destination=='in_repo':
        monkeypatch.setattr(lifecycle,'_REPOSITORY_ROOT',root)
        (root/'receipts').mkdir()
    def forbidden(*a,**k):raise AssertionError('database constructed before validation')
    monkeypatch.setattr(lifecycle,'create_engine_for_path',forbidden)
    with pytest.raises(ValueError,match='planner_receipt_destination_invalid'):
        lifecycle.build_dependencies(settings(tmp_path,external_artifacts_root=root,
            report_receipt_directory=relative))


@pytest.mark.parametrize('source',['sec_corpus_root','planner_led_config'])
def test_replay_forbids_sources_and_producers_before_engine(tmp_path,monkeypatch,source):
    options={'replay_saved_receipts':True}; updates={}
    if source=='planner_led_config':options[source]={}
    else:updates[source]='f'*64
    def forbidden(*a,**k):raise AssertionError('database constructed before validation')
    monkeypatch.setattr(lifecycle,'create_engine_for_path',forbidden)
    with pytest.raises(ValueError,match='report_replay_configuration_invalid'):
        lifecycle.build_dependencies(settings(tmp_path,**updates),**options)


def report_entries(directory):
    """Receipt-directory entries besides the run records every product request leaves.

    Admission records (#1026), plus the operational-state guard and graph checkpoints (#1027).
    """
    runs=directory/'runs'
    if runs.exists():
        assert all(p.name=='.backend.lock' or p.name.endswith(('.admission.json','.run.jsonl','.checkpoint.sqlite'))
                   for p in runs.iterdir())
    return [p for p in directory.iterdir() if p!=runs]


def product_fixture(tmp_path, *, identity=True, source=None):
    from tests.test_report_planner_led_runtime import sqlite_fixture, AdaptiveClient
    from tests.test_whole_filing_coverage import _issuer_identity
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from stock_mates.storage.company_identity import CompanyIdentityRepository
    path,build=sqlite_fixture(tmp_path, source=source)
    engine=create_engine_for_path(path);factory=create_session_factory(engine)
    if identity:
        with factory() as session:
            CompanyIdentityRepository(session).save(_issuer_identity())
            session.commit()
    directory=tmp_path/'receipts';directory.mkdir()
    return engine,factory,build,directory,AdaptiveClient()




@pytest.mark.parametrize('recovery_version', [2, 3])
def test_recovered_annual_materialization_reaches_scope_and_source_free_report(tmp_path, monkeypatch, recovery_version):
    from types import SimpleNamespace
    from stock_mates.research import report_planner_led_runtime as runtime
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt
    from stock_mates.research.report_source_first import select_scoped_chunks
    from tests.test_report_source_first import _v6_annual
    from tests.test_sec_structural_extraction import _annual_layout_html, _linked_annual_html
    from tests.sec_filing_chunk_fixtures import _persist_filing_chunks
    from stock_mates.sec_lexical_materialization import materialize_sec_lexical_evidence
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository

    # Use the actual materializer, then load the stored structures/chunks.
    setup_engine = create_engine_for_path(tmp_path / 'materialization.sqlite3')
    init_database(setup_engine)
    with create_session_factory(setup_engine)() as session:
        _, snapshot, metadata, _ = _persist_filing_chunks(session, form_type='10-K',
            accession='0000999001-26-000001', document_name='annual.htm',
            content=(_linked_annual_html() if recovery_version == 3 else _annual_layout_html()), filing_date=datetime(2026, 1, 1).date())
        build = materialize_sec_lexical_evidence(session, forms=frozenset({'10-K'}),
            extractor_versions_by_snapshot={snapshot.snapshot_id: f'sec-structural-visible-extractor.v{recovery_version}'})
        repository = ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection)
        document, = repository.load_structural_documents(build.build_id)
        chunks = repository.load(build.build_id)[1]
        source = _v6_annual(SimpleNamespace(snapshot=snapshot, metadata=metadata,
                                           document=document, chunks=chunks))
    setup_engine.dispose()
    scoped = select_scoped_chunks((source,), cutoff='2026-10-09T00:00:00.000000Z')
    assert [c.body for c in scoped] == [
        'Enterprise software contracts.', 'Supply concentration creates material risk.']
    assert document.extractor_version == f'sec-structural-visible-extractor.v{recovery_version}'
    engine, factory, build_id, directory, client = product_fixture(tmp_path, source=source)
    try:
        runner = runtime.ProductPlannerLedReports(session_factory=factory, client=client,
            receipt_directory=directory, repository_root=Path(__file__).resolve().parents[1], build_id=build_id,
            report_section_policy='report-section-writer.adaptive.v2', configuration=pool_configuration())
        receipt = runner.generate('AAPL', clock=lambda:datetime(2026, 10, 9, tzinfo=timezone.utc))
        assert receipt.record['sources'][0]['document']['extractor_version'] == document.extractor_version
        path, = directory.glob('*.json')
        def denied(*args, **kwargs):
            raise AssertionError('source access forbidden during receipt replay')
        monkeypatch.setattr('sqlite3.connect', denied)
        monkeypatch.setattr(ApplicationDocumentIndexV3Repository, 'load', denied)
        monkeypatch.setattr('stock_mates.storage.document_snapshots.DocumentSnapshotRepository.load', denied)
        monkeypatch.setattr('stock_mates.retrieval.sec_structural_extraction.extract_sec_structural_document', denied)
        assert load_planner_receipt(path) == receipt
    finally:
        engine.dispose()


@pytest.mark.parametrize('fault,code',[
    ('identity','report_company_identity_unavailable'),
    ('mismatch','report_company_identity_mismatch')])
def test_product_binding_failure_has_no_dispatch_or_receipt(tmp_path,fault,code,monkeypatch):
    from stock_mates.research import report_planner_led_runtime as runtime
    from stock_mates.research import resolve
    engine,factory,build,directory,client=product_fixture(tmp_path,identity=fault!='identity')
    try:
        if fault=='mismatch':monkeypatch.setattr(resolve,'resolve_symbol_to_cik',lambda *a:'0000000001')
        runner=runtime.ProductPlannerLedReports(session_factory=factory,client=client,
            receipt_directory=directory,repository_root=Path(__file__).resolve().parents[1],build_id=build, configuration=pool_configuration())
        with pytest.raises(runtime.PlannerLedReportUnavailable,match='^'+code+'$'):
            runner.generate('AAPL',clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc))
        assert client.calls==[] and not report_entries(directory)
    finally:engine.dispose()


def test_product_without_quarterly_figures_generates_a_text_only_report(tmp_path, monkeypatch):
    """#1129: no verified quarter is a report from filing text with the gap stated, not a refusal."""
    from copy import deepcopy
    from datetime import date
    from sqlalchemy import delete
    from stock_mates.research import report_planner_led_runtime as runtime
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    from stock_mates.storage.fundamental_history import AnnualFundamentalRepository
    from stock_mates.storage.models import QuarterlyFundamentalObservationRow
    from tests.test_financial_history import _metric, _policy
    engine,factory,build,directory,client=product_fixture(tmp_path)
    try:
        with factory() as session:
            session.execute(delete(QuarterlyFundamentalObservationRow))
            # Fiscal-year figures older than the local 10-K (period 2025-12-27): shown, with the period named.
            for metric,tag in (('revenues','Revenues'),('net_income','NetIncomeLoss')):
                AnnualFundamentalRepository(session).save(_metric(
                    fetched_at=datetime(2025,2,5,tzinfo=timezone.utc),value='100',tag=tag,metric=metric,
                    fiscal_year=2024,start_date=date(2023,12,31),end_date=date(2024,12,28),
                    filed_date=date(2025,2,5),accession_number='0000999001-25-000002'),source_policy=_policy())
            session.commit()
        runner=runtime.ProductPlannerLedReports(session_factory=factory,client=client,
            receipt_directory=directory,repository_root=Path(__file__).resolve().parents[1],build_id=build,
            report_section_policy='report-section-writer.adaptive.v2', configuration=pool_configuration())
        receipt=runner.generate('AAPL',clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc))
        record=receipt.record;financials=record['report']['financials']
        assert record['target'] is None and record['financial_period_policy']=='report-financial-period.v5'
        assert financials['lines']==financials['evidence']==[]
        for key in ('key_metrics','comparatives','segments'):
            assert financials[key]['lines']==financials[key]['evidence']==[]
        def records(value):
            if isinstance(value,dict):
                return [r for k,v in value.items() for r in (v if k=='records' else records(v))]
            return []
        assert record['key_metric_observations']==[] and records(record['segment_observations'])==[]
        assert [e['period_end'] for e in financials['annual']['evidence']]==['2024-12-28','2024-12-28']
        for line in ('No verified quarterly figures are available; quarterly figures, key metrics and segment lines '
                     'are omitted.',
                     'No verified fiscal-year figures are available for the Form 10-K for the fiscal year ended '
                     '2025-12-27; the fiscal-year figures shown are for the fiscal year ended 2024-12-28.'):
            assert line in record['report']['limitations']
        assert verify_planner_receipt(receipt)==receipt
        # An empty quarter target is valid only under period v5; a dropped line fails the recompute.
        for change in ('policy','line'):
            tampered=deepcopy(record)
            if change=='policy':
                tampered['financial_period_policy']='report-financial-period.v4'
            else:
                tampered['report']['limitations']=[line for line in tampered['report']['limitations']
                                                   if not line.startswith('No verified fiscal-year figures')]
            with pytest.raises(ValueError,match='planner_receipt_retired' if change=='policy' else 'planner_receipt_integrity_failed'):
                verify_planner_receipt(receipt.model_copy(update={'record':tampered,'receipt_digest':seal_record(tampered)}))
        # Outside period v5 the same empty target is refused at runner setup, before any provider call.
        calls=len(client.calls)
        monkeypatch.setattr(runtime,'ADAPTIVE_PERIOD_POLICIES',{'report-section-writer.adaptive.v2':'report-financial-period.v4'})
        with pytest.raises(ValueError,match='^financial_target_invalid$'):
            runner.generate('AAPL',clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc))
        assert len(client.calls)==calls
    finally:engine.dispose()


def test_identity_conflicting_with_filing_metadata_is_a_mismatch_before_dispatch(tmp_path):
    from stock_mates.research import report_planner_led_runtime as runtime
    from stock_mates.storage.models import SecFilingMetadataRow
    engine,factory,build,directory,client=product_fixture(tmp_path)
    try:
        with factory() as session:
            # Verified identity says 0000999001; local filing metadata names a different issuer for the same symbol.
            session.add(SecFilingMetadataRow(snapshot_id='1'*64,schema_version='sec-filing-metadata.v1',metadata_id='2'*64,
                snapshot_digest='3'*64,cik='0000000001',accession='0000000001-26-000001',form='10-Q',
                filing_date='2026-05-02',report_date='2026-03-28',acceptance_time='2026-05-02T10:30:00.000000Z',
                primary_document='a.htm',symbol_alias='AAPL',metadata_digest='4'*64))
            session.commit()
        runner=runtime.ProductPlannerLedReports(session_factory=factory,client=client,
            receipt_directory=directory,repository_root=Path(__file__).resolve().parents[1],build_id=build, configuration=pool_configuration())
        with pytest.raises(runtime.PlannerLedReportUnavailable,match='^report_company_identity_mismatch$'):
            runner.generate('AAPL',clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc))
        assert client.calls==[] and not report_entries(directory)
    finally:engine.dispose()


def test_product_without_a_verified_identity_is_unavailable(tmp_path):
    from stock_mates.research import report_planner_led_runtime as runtime
    engine,factory,build,directory,client=product_fixture(tmp_path,identity=False)
    try:
        runner=runtime.ProductPlannerLedReports(session_factory=factory,client=client,
            receipt_directory=directory,repository_root=Path(__file__).resolve().parents[1],build_id=build, configuration=pool_configuration())
        with pytest.raises(runtime.PlannerLedReportUnavailable,match='^report_company_identity_unavailable$'):
            runner.generate('AAPL',clock=lambda:datetime(2026,10,9,tzinfo=timezone.utc))
        assert client.calls==[] and not report_entries(directory)
    finally:engine.dispose()


def test_product_uses_own_noncalendar_quarter_with_deterministic_ties(tmp_path):
    from datetime import date
    from sqlalchemy import delete
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    from stock_mates.storage.models import QuarterlyFundamentalObservationRow
    from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
    from stock_mates.financials import resolve_sec_fundamental_policy
    from tests.test_quarterly_fundamental import _metric
    engine,factory,build,directory,client=product_fixture(tmp_path)
    try:
        with factory() as session:
            session.execute(delete(QuarterlyFundamentalObservationRow))
            repo=QuarterlyFundamentalRepository(session)
            for metric,tag,start in [('revenues','Revenues',date(2026,8,1)),('net_income','NetIncomeLoss',date(2026,8,2))]:
                repo.save(_metric(metric=metric,tag=tag,value='120',fiscal_year=2027,fiscal_period='Q1',
                    start_date=start,end_date=date(2026,10,31),filed_date=date(2026,11,2)),source_policy=resolve_sec_fundamental_policy())
            # A future filing of a newer quarter cannot move the target.
            repo.save(_metric(value='999',fiscal_year=2027,fiscal_period='Q2',start_date=date(2026,11,1),
                end_date=date(2027,1,31),filed_date=date(2027,2,2),accession_number='0000999001-27-000001'),
                source_policy=resolve_sec_fundamental_policy())
            session.commit()
        runner=ProductPlannerLedReports(session_factory=factory,client=client,receipt_directory=directory,
            repository_root=Path(__file__).resolve().parents[1],build_id=build,report_section_policy='report-section-writer.adaptive.v2', configuration=pool_configuration())
        receipt=runner.generate('AAPL',clock=lambda:datetime(2026,11,4,tzinfo=timezone.utc))
        assert receipt.record['target']=={'period_start':'2026-08-02','period_end':'2026-10-31'}
        assert '999 USD' not in receipt.record['report']['answer_text']
    finally:engine.dispose()




def dense_catalog(tmp_path,factory,build):
    import hashlib,json
    import numpy as np
    from stock_mates.research.ranked_corpus import load_ranked_corpus
    from stock_mates.research.product_engine import _ready_policy_decision
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.retrieval.dense_index import DenseIndexManifestV1
    from stock_mates.retrieval.dense_contracts import digest,render_document
    from tests.test_dense_retrieval import vector
    with factory() as session:
        root,*_=load_ranked_corpus(session=session,build_id=build,cik='0000999001',
            cutoff_at='2026-10-09T00:00:00.000000Z',decision=_ready_policy_decision())
        _,chunks,_=ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).load(build)
    rendered={c.chunk_id:digest('dense-document-input.v1',render_document(c.context,c.body)) for c in chunks}
    directory=tmp_path/'index';directory.mkdir()
    np.save(directory/'vectors.npy',np.array([vector() for c in root.candidates],dtype='<f4'),allow_pickle=False)
    manifest=DenseIndexManifestV1(build_id=root.build_id,build_digest=root.build_digest,corpus_digest=root.corpus_digest,
        source_scope_digest=root.source_scope_digest,
        documents=tuple((d.snapshot_id,digest('dense-document.v1',d.model_dump(mode='json'))) for d in root.documents),
        entries=tuple(dict(chunk_id=c.chunk_id,candidate_digest=c.candidate_digest,rendered_input_digest=rendered[c.chunk_id])
                      for c in sorted(root.candidates,key=lambda c:c.chunk_id)),
        matrix_sha256=hashlib.sha256((directory/'vectors.npy').read_bytes()).hexdigest(), profile=OPENAI_PROFILE)
    (directory/'manifest.json').write_text(manifest.model_dump_json())
    (tmp_path/'catalog.json').write_text(json.dumps({'schema_version':'dense-product-catalog.v1',
        'indexes':{root.subject_id:{'directory':'index','index_digest':manifest.index_digest}}}))
    return 'catalog.json'




@pytest.mark.parametrize('section,extra',[(None,{}),
    ('report-section-writer.adaptive.v2',{'financial_comparative_policy':'report-financial-comparatives.v0'})],
    ids=['no_section','unknown_version'])
def test_financial_comparative_policy_needs_the_adaptive_v2_section_policy(section,extra):
    from stock_mates.research.report_planner_led_runtime import _writer_stages
    with pytest.raises(ValueError,match='^financial_comparative_policy_invalid$'):
        _writer_stages(**{**dict(issuer=None,cik=None,cutoff=None,target=None,plan=None,plan_receipt=None,pool=None,sources=None,
            retrieval=None,root=None,planner_events=None,client=None,receipt_path=None,repository_root=None,capacity_policy=None,
            report_scope_policy='report-notes-scope.v16',report_section_policy=section,
            financial_comparative_policy='report-financial-comparatives.v1'),**extra})


@pytest.mark.parametrize('section,policy',[('report-section-writer.adaptive.v1','report-financial-comparatives.v1'),
    ('report-section-writer.adaptive.v2','report-financial-comparatives.v0'),(None,'report-financial-comparatives.v1')])
def test_comparative_receipt_forecast_refuses_unbound_policies(section,policy):
    from stock_mates.research.report_planner_led_receipt import receipt_forecast
    with pytest.raises(ValueError,match='^financial_comparative_policy_invalid$'):
        receipt_forecast(source_records=[],sources=(),cutoff='2026-10-09T00:00:00.000000Z',
            report_section_policy=section,financial_comparative_policy=policy)
