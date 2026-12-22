"""One research question through the report's existing retrieval (#1500): scope, rankings, locators, refusals."""
import hashlib
import json

import httpx
import pytest

from tests.test_report_planner_led_runtime import run_v2, sqlite_fixture
from tests.test_report_source_first import _filing, _v6_annual
from tests.test_whole_filing_coverage import _issuer_identity

CUTOFF = '2026-10-09T00:00:00.000000Z'
QUESTION = 'Which supplier contracts carry the most risk?'
HTML = ('<h2>Item 1. Business</h2><p>Enterprise software contracts with large customers.</p>'
        '<h2>Item 1A. Risk Factors</h2><p>Supplier contracts may end early and raise costs.</p>'
        '<h2>Item 7. Management Discussion</h2><p>Contract revenue grew during the year.</p>')


def _source():
    return _v6_annual(_filing('10-K', '0000999001-26-000001', 1, HTML))


@pytest.fixture
def corpus(tmp_path):
    """The runtime's synthetic source database plus a published LanceDB index over its corpus."""
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from stock_mates.research.product_engine import _ready_policy_decision
    from stock_mates.research.ranked_corpus import load_ranked_corpus
    from stock_mates.retrieval.dense_contracts import digest, render_document
    from stock_mates.retrieval.lancedb_index import prepare_lancedb_index, publish_lancedb_manifest
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from tests.model_selection import OPENAI_PROFILE
    from tests.test_dense_retrieval import adapter, vector
    path, build_id = sqlite_fixture(tmp_path, source=_source())
    engine = create_engine_for_path(path)
    session = create_session_factory(engine)()
    identity = _issuer_identity()
    root = load_ranked_corpus(session=session, build_id=build_id, cik=identity.cik, cutoff_at=CUTOFF,
                              decision=_ready_policy_decision())[0]
    _, chunks, _ = ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection).load(build_id)
    rendered = {c.chunk_id: digest('dense-document-input.v1', render_document(c.context, c.body)) for c in chunks}
    ids = sorted(c.chunk_id for c in root.candidates)
    vectors = {chunk_id: tuple(vector(axis)) for axis, chunk_id in enumerate(ids)}
    directory = tmp_path / 'index'
    manifest = prepare_lancedb_index(directory, inventory=root, rendered_digests=rendered, vectors=vectors,
                                     profile=OPENAI_PROFILE)
    publish_lancedb_manifest(directory, manifest)
    embeddings = adapter()
    config = DenseProductConfiguration(embeddings, {root.subject_id: (directory, manifest.index_digest)})
    try:
        yield dict(path=path, build_id=build_id, session=session, identity=identity, config=config, root=root)
    finally:
        embeddings.close()
        session.close()
        engine.dispose()


def _retrieve(corpus, question=QUESTION, **overrides):
    from stock_mates.research.question_retrieval import retrieve_question
    values = dict(source_session=corpus['session'], identity=corpus['identity'], build_id=corpus['build_id'],
                  cutoff=CUTOFF, dense_configuration=corpus['config'], question=question)
    return retrieve_question(**{**values, **overrides})


def test_the_scope_is_the_one_a_report_run_retrieves_over(corpus, tmp_path, monkeypatch):
    """The topic scope is checked against a real report run on the same database, not against the module's code."""
    from stock_mates.research import report_planner_led_runtime as runtime
    seen, real = [], runtime.retrieve_report_topics
    monkeypatch.setattr(runtime, 'retrieve_report_topics', lambda **k: seen.append(k['eligible_ids']) or real(**k))
    (tmp_path / 'report').mkdir()
    run_v2(tmp_path / 'report', database=(corpus['path'], corpus['build_id']), cutoff=CUTOFF)
    monkeypatch.undo()
    calls = []
    monkeypatch.setattr(runtime, 'retrieve_report_topics', lambda **k: calls.append(k) or real(**k))
    result = _retrieve(corpus)
    assert len(seen) == 1 and len(calls) == 1
    assert calls[0]['eligible_ids'] == seen[0]
    assert set(result['passages']) <= set(seen[0])
    assert result['scope_passages'] == len(seen[0])


def _direct(corpus, result, question=QUESTION):
    from stock_mates.research.question_retrieval import question_plan
    from stock_mates.research.report_planner_led_runtime import retrieve_report_topics
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    repository = ApplicationDocumentIndexV3Repository(corpus['session'].connection().connection.driver_connection)
    direct = retrieve_report_topics(root=corpus['root'], symbol='AAPL', eligible_ids=result['scope_ids'],
        plan=question_plan(question), dense_configuration=corpus['config'], index_repository=repository)
    return direct, repository


def test_the_dense_ranking_and_the_labelled_baseline_are_the_retrieval_core_s_own(corpus):
    result = _retrieve(corpus)
    direct, _ = _direct(corpus, result)
    component = direct['components']['q1']
    assert result['mode'] == 'hybrid' and result['policy'] == 'question-retrieval.v2'
    assert set(result['rankings']) == {'fused', 'lexical', 'dense', 'fused_baseline', 'lexical_baseline'}
    assert result['rankings']['dense'] == component['dense']['ranking']
    assert result['rankings']['fused_baseline'] == direct['rankings']['q1']
    assert result['rankings']['lexical_baseline'] == component['lexical']['ranking']
    assert result['baseline_queries'] == direct['lexical_variants']['q1']['queries']
    assert len(result['embedding_accounting']) == 1


def test_the_lexical_arm_is_one_ranked_or_query_of_every_question_term_fused_as_the_report_fuses(corpus):
    """#1501: BM25 over all substantive terms (any may match), the same scope and top 10, then equal-weight RRF."""
    from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
    from stock_mates.retrieval.hybrid_fusion import fuse_equal_weight_rrf_v1
    result = _retrieve(corpus)
    _, repository = _direct(corpus, result)
    assert result['queries'] == ['carry contracts most risk supplier']
    expected = [c.chunk_id for c in repository.retrieve_verified(
        build_id=corpus['build_id'], query=DocumentRetrievalQuery(query_text=result['queries'][0], result_limit=10),
        mode='context_and_body', eligible_chunk_ids=result['scope_ids'], match='any')]
    assert result['rankings']['lexical'] == expected and len(expected) >= 2
    assert result['rankings']['fused'] == list(fuse_equal_weight_rrf_v1(tuple(expected),
                                                                      tuple(result['rankings']['dense'])))
    assert result['rankings']['fused'] and len(result['rankings']['fused']) <= 10


def test_a_filler_word_no_passage_holds_no_longer_empties_the_lexical_arm(corpus):
    """The defect #1501 measured: the baseline ANDs the first four terms, so "much" alone empties its main query."""
    result = _retrieve(corpus, 'How much do supplier contracts cost?')
    risk_factors = next(c for c, p in result['passages'].items() if p['section'].endswith('Risk Factors'))
    assert result['rankings']['lexical'][0] == risk_factors
    assert risk_factors not in result['rankings']['lexical_baseline']


def test_match_all_stays_the_default_so_report_retrieval_is_unchanged(corpus):
    from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
    result = _retrieve(corpus)
    _, repository = _direct(corpus, result)
    query = DocumentRetrievalQuery(query_text='supplier contracts', result_limit=10)
    kwargs = dict(build_id=corpus['build_id'], query=query, mode='context_and_body', eligible_chunk_ids=result['scope_ids'])
    assert repository.retrieve_verified(**kwargs) == repository.retrieve_verified(**kwargs, match='all')
    assert len(repository.retrieve_verified(**kwargs)) < len(repository.retrieve_verified(**kwargs, match='any'))


def test_every_ranked_passage_has_a_filing_and_section_locator(corpus):
    result = _retrieve(corpus)
    ranked = {i for ranking in result['rankings'].values() for i in ranking}
    assert set(result['passages']) == ranked
    for passage in result['passages'].values():
        assert passage['form'] == '10-K' and passage['accession'] == '0000999001-26-000001'
        assert passage['filing_date'] and passage['report_date']
        assert passage['section'].startswith('Item ')
        assert passage['excerpt'] and len(passage['excerpt']) <= 240 and '\n' not in passage['excerpt']
    assert result['cutoff'] == CUTOFF
    assert result['filings'] == [{'form': '10-K', 'accession': '0000999001-26-000001',
                                  'filing_date': result['filings'][0]['filing_date'],
                                  'report_date': result['filings'][0]['report_date']}]


def test_question_plan_is_one_objective_bound_by_its_own_digest():
    from stock_mates.research.canonical import canonical_json_digest_v1
    from stock_mates.research.question_retrieval import PLAN_LABEL, question_plan
    plan = question_plan('  Why?  ')
    assert plan['topics'] == [{'id': 'q1', 'objective': 'Why?'}]
    assert plan['plan_digest'] == canonical_json_digest_v1(PLAN_LABEL, {'topics': plan['topics']})
    assert question_plan('Why not?')['plan_digest'] != plan['plan_digest']


@pytest.mark.parametrize('question,code', [('', 'question_invalid'), ('   ', 'question_invalid'),
                                           ('é' * 257, 'question_too_long')])
def test_an_empty_or_over_long_question_refuses_before_any_retrieval(question, code):
    from stock_mates.research.question_retrieval import QuestionRetrievalRefused, question_plan
    with pytest.raises(QuestionRetrievalRefused, match=f'^{code}$'):
        question_plan(question)
    assert question_plan('é' * 256)['topics'][0]['objective']


def test_dense_unavailability_refuses_and_never_ranks_lexically(corpus):
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from stock_mates.research.question_retrieval import QuestionRetrievalRefused
    from tests.test_dense_retrieval import adapter
    failing = adapter(lambda r: httpx.Response(503, json={'error': {'message': 'synthetic'}}))
    try:
        config = DenseProductConfiguration(failing, corpus['config'].index_by_subject)
        with pytest.raises(QuestionRetrievalRefused, match='^retrieve_dense_unavailable$'):
            _retrieve(corpus, dense_configuration=config)
    finally:
        failing.close()
    with pytest.raises(QuestionRetrievalRefused, match='^retrieve_dense_unavailable$'):
        _retrieve(corpus, dense_configuration=None)


def test_an_identity_without_filings_refuses_as_not_prepared(corpus):
    from stock_mates.research.question_retrieval import QuestionRetrievalRefused
    with pytest.raises(QuestionRetrievalRefused, match='^retrieve_company_not_prepared$'):
        _retrieve(corpus, identity=_issuer_identity(cik='0000999002'))


def test_checked_identity_is_the_report_path_s_identity_check(tmp_path, monkeypatch):
    from stock_mates.research import question_retrieval as module
    from stock_mates.storage.company_identity import CompanyIdentityRepository
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    engine = create_engine_for_path(tmp_path / 'app.sqlite3')
    init_database(engine)
    session = create_session_factory(engine)()
    try:
        CompanyIdentityRepository(session).save(_issuer_identity(cik='0000999001'))
        session.commit()
        monkeypatch.setattr(module, 'resolve_symbol_to_cik', lambda s, symbol: '999001')
        assert module.checked_identity(session, 'aapl ').cik == '0000999001'
        monkeypatch.setattr(module, 'resolve_symbol_to_cik', lambda s, symbol: '0000999002')
        with pytest.raises(module.QuestionRetrievalRefused, match='^report_company_identity_mismatch$'):
            module.checked_identity(session, 'AAPL')
        with pytest.raises(module.QuestionRetrievalRefused, match='^retrieve_company_not_prepared$'):
            module.checked_identity(session, 'MSFT')
    finally:
        session.close()
        engine.dispose()


def test_retrieval_writes_nothing(corpus, tmp_path):
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in tmp_path.rglob('*') if p.is_file()}
    result = _retrieve(corpus)
    assert {p for p in tmp_path.rglob('*') if p.is_file()} == set(before)
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value for p, value in before.items())
    assert json.dumps(result, sort_keys=True)  # the whole result is JSON-serialisable


# The prepared evidence a command retrieves over ------------------------------------------------

@pytest.fixture
def settings(tmp_path):
    from stock_mates.config import Settings
    from stock_mates.storage.company_identity import CompanyIdentityRepository
    from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database
    from tests.model_selection import models
    root = tmp_path / 'external'
    (root / 'sec-corpus').mkdir(parents=True)
    engine = create_engine_for_path(tmp_path / 'app.sqlite3')
    init_database(engine)
    with create_session_factory(engine)() as session:
        CompanyIdentityRepository(session).save(_issuer_identity())
        session.commit()
    engine.dispose()
    return Settings(_env_file=None, database_path=tmp_path / 'app.sqlite3', external_artifacts_root=root,
                    sec_corpus_root=root / 'sec-corpus', sec_user_agent='tests tests@example.invalid',
                    derive_external_paths=False, **models())


def _selection(build_id='a' * 64):
    from stock_mates.report_preparation_store import PreparationSelectionV1
    return PreparationSelectionV1(preparation_id='b' * 32, symbol='AAPL', cik='0000999001', cutoff=CUTOFF,
        preflight_digest='c' * 64, plan_relative_path='plan.json', plan_digest='d' * 64,
        admission_manifest_digest='e' * 64, v3_receipt_digest='f' * 64, build_id=build_id,
        database_sha256='1' * 64, dense_index_digest='2' * 64, limitations=(), published_at=CUTOFF)


def _enter(settings, symbol='AAPL'):
    from pathlib import Path
    from stock_mates.research.question_retrieval import prepared_evidence
    with prepared_evidence(settings, symbol, repository_root=Path.cwd()):
        pass


@pytest.fixture
def local_cik(monkeypatch):
    from stock_mates.research import question_retrieval as module
    monkeypatch.setattr(module, 'resolve_symbol_to_cik', lambda session, symbol: '0000999001')


def test_a_missing_application_database_refuses_and_is_never_created(settings, tmp_path):
    from stock_mates.research.question_retrieval import QuestionRetrievalRefused
    missing = settings.model_copy(update={'database_path': tmp_path / 'absent.sqlite3'})
    with pytest.raises(QuestionRetrievalRefused, match='^retrieve_company_not_prepared$'):
        _enter(missing)
    assert not (tmp_path / 'absent.sqlite3').exists()


def test_a_company_with_no_current_preparation_refuses_as_not_prepared(settings, local_cik):
    from stock_mates.research.question_retrieval import QuestionRetrievalRefused
    with pytest.raises(QuestionRetrievalRefused, match='^retrieve_company_not_prepared$'):
        _enter(settings)


@pytest.mark.parametrize('failure,code', [('dense_reuse_profile_incompatible', 'retrieve_embedding_model_mismatch'),
                                          ('report_preparation_busy', 'report_preparation_busy'),
                                          ('report_continue_evidence_changed', 'retrieve_evidence_changed')])
def test_an_index_on_another_model_or_a_busy_or_changed_preparation_refuses(settings, local_cik, monkeypatch,
                                                                             failure, code):
    from contextlib import contextmanager
    from stock_mates import report_preparation_store
    from stock_mates.research.question_retrieval import QuestionRetrievalRefused
    from stock_mates.research.report_preparation import ReportPreparation, ReportPreparationUnavailable
    from stock_mates.retrieval import dense_incremental
    monkeypatch.setattr(report_preparation_store, 'read_selection', lambda root, cik: _selection())
    checked = []

    def vectors(directory, *, expected_index_digest, profile):
        checked.append(profile)
        if failure.startswith('dense_'):
            raise ValueError(failure)
    monkeypatch.setattr(dense_incremental, 'load_prior_vectors', vectors)

    @contextmanager
    def reopen(self, selection, skipped_8k=()):
        raise ReportPreparationUnavailable(failure)
        yield
    monkeypatch.setattr(ReportPreparation, 'reopen', reopen)
    with pytest.raises(QuestionRetrievalRefused, match=f'^{code}$'):
        _enter(settings)
    from stock_mates.retrieval.dense_contracts import settings_embedding
    assert checked == [settings_embedding(settings)[0]]  # the selected model's profile, checked before reopen


@pytest.mark.parametrize('fails', [False, True])
def test_prepared_evidence_releases_everything_on_exit_and_when_the_caller_fails(settings, local_cik, monkeypatch,
                                                                                  fails):
    """The yielded session and dense configuration come from the reopened preparation; on a normal exit and on an
    error raised inside the caller's block, the session closes, the adapter closes, the preparation is released
    (its company lock) and the application engine is disposed, and the caller's error propagates unchanged."""
    from contextlib import contextmanager
    from pathlib import Path
    from stock_mates import report_preparation_store
    from stock_mates.research import question_retrieval as module
    from stock_mates.research.report_preparation import ReportPreparation
    from stock_mates.retrieval import dense_incremental
    from stock_mates.storage import db
    events = []
    monkeypatch.setattr(report_preparation_store, 'read_selection', lambda root, cik: _selection())
    monkeypatch.setattr(dense_incremental, 'load_prior_vectors', lambda *a, **k: None)
    real_engine = db.create_engine_for_path

    def engine(path):
        made = real_engine(path)
        dispose = made.dispose
        made.dispose = lambda *a, **k: events.append('engine disposed') or dispose(*a, **k)
        return made
    monkeypatch.setattr(db, 'create_engine_for_path', engine)

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            events.append('session closed')

    class Prepared:
        def source_session_factory(self):
            return Session

        def dense_configuration(self, adapter):
            return ('dense', adapter)

    class Adapter:
        def close(self):
            events.append('adapter closed')

    @contextmanager
    def reopen(self, selection, skipped_8k=()):
        events.append('reopened')
        try:
            yield Prepared()
        finally:
            events.append('released')
    monkeypatch.setattr(ReportPreparation, 'reopen', reopen)
    monkeypatch.setattr(ReportPreparation, '_embedding_adapter', lambda self, pricing=None: Adapter())

    def use():
        with module.prepared_evidence(settings, 'AAPL', repository_root=Path.cwd()) as evidence:
            assert isinstance(evidence.source_session, Session)
            assert evidence.dense_configuration[0] == 'dense' and isinstance(evidence.dense_configuration[1], Adapter)
            assert evidence.selection == _selection() and evidence.identity.cik == '0000999001'
            if fails:
                raise module.QuestionRetrievalRefused('retrieve_dense_unavailable')
    if fails:
        with pytest.raises(module.QuestionRetrievalRefused, match='^retrieve_dense_unavailable$'):
            use()
    else:
        use()
    assert events == ['reopened', 'session closed', 'released', 'adapter closed', 'engine disposed']


def test_a_question_with_no_substantive_term_ranks_by_dense_alone(corpus):
    result = _retrieve(corpus, 'What is it?')
    assert result['queries'] == [] and result['rankings']['lexical'] == []
    assert result['rankings']['fused'] == result['rankings']['dense'] and result['rankings']['dense']
