"""One research question through the report's retrieval, with no model call (#1500).

The scope is the one a report run retrieves its topics over (``PlannerLedReportRunner._prepare``: the planner-led
sources, the scope window, the eligible topic chunks and ``topic_scope``), and the dense ranking is
``retrieve_report_topics``'s with the question as its one objective. The lexical arm is question retrieval's own
(#1501): one BM25 query of every substantive question term, any term matching (``ranked_query_terms``), fused with
dense by the report's equal-weight RRF. The report's lexical arm (query variants, every term matching) and its fused
ranking come from the same call as a labelled baseline. Nothing is stored or defaulted. A dense failure refuses;
there is no lexical-only mode. The caller supplies the company's prepared evidence (build, cutoff, dense
configuration) and its checked identity; `stockmates retrieve` and the retrieval evaluation tooling (#1501) both use
this module.
"""
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace

from stock_mates.research.resolve import normalize_cik, resolve_symbol_to_cik
from stock_mates.retrieval.hybrid_fusion import fuse_equal_weight_rrf_v1

PLAN_LABEL = 'question-retrieval-plan.v1'
RETRIEVAL_POLICY = 'question-retrieval.v2'
TOPIC_ID = 'q1'
EXCERPT_CHARACTERS = 240
LEXICAL_DEPTH = 10  # every product ranking stops at 10 (the report arms, dense and the fusion)


class QuestionRetrievalRefused(ValueError):
    """A classified refusal; the message is the stable code."""


def question_plan(question):
    """The one-objective plan ``retrieve_report_topics`` takes; its digest binds only the dense query identity."""
    from stock_mates.research.canonical import canonical_json_digest_v1
    from stock_mates.research.report_planner_led_receipt import REPORT_OBJECTIVE_BYTES
    objective = (question or '').strip()
    if not objective:
        raise QuestionRetrievalRefused('question_invalid')
    if len(objective.encode('utf-8')) > REPORT_OBJECTIVE_BYTES:
        raise QuestionRetrievalRefused('question_too_long')
    topics = [{'id': TOPIC_ID, 'objective': objective}]
    return {'topics': topics, 'plan_digest': canonical_json_digest_v1(PLAN_LABEL, {'topics': topics})}


def checked_identity(session, symbol):
    """The company identity as a report run checks it (``_generate``), from the local database alone."""
    from stock_mates.storage.company_identity import CompanyIdentityRepository
    symbol = symbol.strip().upper()
    try:
        identity = CompanyIdentityRepository(session).latest(symbol)
    except ValueError:
        identity = None
    if identity is None:
        raise QuestionRetrievalRefused('retrieve_company_not_prepared')
    resolved = resolve_symbol_to_cik(session, symbol)
    if (identity.symbol != symbol or identity.cik is None or resolved is None
            or normalize_cik(identity.cik) != normalize_cik(resolved)):
        raise QuestionRetrievalRefused('report_company_identity_mismatch')
    return identity.model_copy(update={'cik': normalize_cik(identity.cik)})


@contextmanager
def prepared_evidence(settings, symbol, *, repository_root):
    """The company's current report preparation, reopened read-only: no SEC request, acquisition or index build.

    Yields the checked identity, the selection (build and cutoff), a source session and the dense configuration.
    The application database is never created; the preparation layout may be (``ReportPreparation``), and the
    company lock is held while the caller retrieves. The index must be on the selected embedding model.
    """
    from stock_mates.report_preparation_store import PreparationStoreError, read_selection
    from stock_mates.research.report_preparation import ReportPreparation, ReportPreparationUnavailable
    from stock_mates.retrieval.dense_incremental import load_prior_vectors
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    database = Path(settings.database_path)
    if not database.is_file():
        raise QuestionRetrievalRefused('retrieve_company_not_prepared')
    engine = create_engine_for_path(database)
    adapter = None
    try:
        session_factory = create_session_factory(engine)
        with session_factory() as session:
            identity = checked_identity(session, symbol)
        preparation = ReportPreparation(settings=settings, session_factory=session_factory,
                                        repository_root=repository_root, lock_timeout_seconds=0)
        try:
            selection = read_selection(preparation.external_root, identity.cik)
        except PreparationStoreError:
            selection = None
        if selection is None or selection.symbol != identity.symbol:
            raise QuestionRetrievalRefused('retrieve_company_not_prepared')
        try:
            load_prior_vectors(preparation.dense_parent / selection.dense_index_digest / 'index',
                               expected_index_digest=selection.dense_index_digest,
                               profile=preparation.embedding_profile)
        except ValueError as error:
            if str(error) == 'dense_reuse_profile_incompatible':
                raise QuestionRetrievalRefused('retrieve_embedding_model_mismatch') from None
            # Anything else is reopen's to classify.
        with ExitStack() as stack:
            try:
                prepared = stack.enter_context(preparation.reopen(selection))
            except ReportPreparationUnavailable as error:
                code = str(error)  # busy, or the selection changed between reading it and reopening it
                raise QuestionRetrievalRefused('retrieve_evidence_changed' if code == 'report_continue_evidence_changed'
                                               else code) from None
            adapter = preparation.embedding_adapter_factory(None)
            with prepared.source_session_factory()() as source_session:
                yield SimpleNamespace(identity=identity, selection=selection, source_session=source_session,
                                      dense_configuration=prepared.dense_configuration(adapter))
    finally:
        close = getattr(adapter, 'close', None)
        if close is not None:
            close()
        engine.dispose()


def retrieve_question(*, source_session, identity, build_id, cutoff, dense_configuration, question):
    """The fused, lexical and dense rankings of ``question`` over the company's report scope, with locators."""
    from stock_mates.research.product_engine import _ready_policy_decision
    from stock_mates.research.ranked_corpus import load_ranked_corpus
    from stock_mates.research.report_notes_scope import POLICY
    from stock_mates.research.report_planner_led import _window, eligible_topic_chunks, topic_scope
    from stock_mates.research.report_planner_led_runtime import (
        PlannerLedReportUnavailable, load_planner_led_sources, retrieve_report_topics)
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    plan = question_plan(question)
    if dense_configuration is None:
        raise QuestionRetrievalRefused('retrieve_dense_unavailable')
    symbol = identity.symbol
    runner = SimpleNamespace(issuer_identities={symbol: identity}, build_id=build_id, cutoff=cutoff)
    try:
        sources, cik = load_planner_led_sources(runner, source_session, symbol)
    except ValueError as error:
        if str(error) in {'scoped_source_unavailable', 'scoped_issuer_identity_unavailable'}:
            raise QuestionRetrievalRefused('retrieve_company_not_prepared') from None
        raise
    window = _window(sources, cutoff, POLICY)
    chunks = eligible_topic_chunks(sources, cutoff=cutoff, report_scope_policy=POLICY, window=window)
    scope_ids = tuple(c.chunk_id for c in topic_scope(chunks))
    root, *_ = load_ranked_corpus(session=source_session, build_id=build_id, cik=cik, cutoff_at=cutoff,
                                  decision=_ready_policy_decision())
    try:
        result = retrieve_report_topics(
            root=root, symbol=symbol, eligible_ids=scope_ids, plan=plan, dense_configuration=dense_configuration,
            index_repository=ApplicationDocumentIndexV3Repository(source_session.connection().connection.driver_connection))
    except PlannerLedReportUnavailable as error:
        if str(error) == 'report_dense_retrieval_unavailable':
            raise QuestionRetrievalRefused('retrieve_dense_unavailable') from None
        raise
    component = result['components'][TOPIC_ID]
    lexical, terms = _ranked_lexical(source_session, build_id, scope_ids, plan['topics'][0]['objective'], symbol)
    dense = list(component['dense']['ranking'])
    rankings = {'fused': list(fuse_equal_weight_rrf_v1(tuple(lexical), tuple(dense))), 'lexical': lexical,
                'dense': dense, 'fused_baseline': list(result['rankings'][TOPIC_ID]),
                'lexical_baseline': list(component['lexical']['ranking'])}
    ranked = {chunk_id for ranking in rankings.values() for chunk_id in ranking}
    return {'symbol': symbol, 'cik': cik, 'cutoff': cutoff, 'question': plan['topics'][0]['objective'],
            'mode': result['mode'], 'policy': RETRIEVAL_POLICY,
            'filings': [_filing(s.metadata) for s in window[0]],
            'scope_passages': len(scope_ids), 'scope_ids': scope_ids,
            'queries': [terms] if terms else [],
            'baseline_queries': list(result['lexical_variants'][TOPIC_ID]['queries']),
            'rankings': rankings, 'passages': _locators(sources, ranked),
            'embedding_accounting': result['embedding_accounting']}


def _ranked_lexical(source_session, build_id, scope_ids, question, symbol):
    """The lexical arm and its canonical query: the top 10 of one any-term BM25 query over the scope."""
    from stock_mates.research.query_plan import ranked_query_terms
    from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    terms = ranked_query_terms(question, symbol=symbol)
    if not terms:
        return [], ''
    query = DocumentRetrievalQuery(query_text=' '.join(terms), result_limit=LEXICAL_DEPTH)
    # The same index repository retrieve_question hands retrieve_report_topics, on the same connection.
    repository = ApplicationDocumentIndexV3Repository(source_session.connection().connection.driver_connection)
    chunks = repository.retrieve_verified(build_id=build_id, query=query, mode='context_and_body',
                                          eligible_chunk_ids=scope_ids, match='any')
    return [c.chunk_id for c in chunks], query.query_text


def _filing(metadata):
    return {'form': metadata.form, 'accession': metadata.accession, 'filing_date': str(metadata.filing_date),
            'report_date': str(metadata.report_date)}


def _locators(sources, ranked):
    """Each ranked chunk's filing, section heading (as ``candidate_row`` finds it) and a one-line excerpt."""
    found = {}
    for source in sources:
        headings = {s.section_id: s.heading_path for s in source.document.sections}
        for chunk in source.chunks:
            if chunk.chunk_id in ranked and chunk.chunk_id not in found:
                paths = chunk.heading_paths or (headings.get(chunk.section_id, ()),)
                label = '; '.join(' › '.join([h for h in path if h.strip()][-2:]) for path in paths)
                excerpt = ' '.join(chunk.body.split())
                if len(excerpt) > EXCERPT_CHARACTERS:
                    excerpt = excerpt[:EXCERPT_CHARACTERS - 1].rstrip() + '…'
                found[chunk.chunk_id] = {**_filing(source.metadata),
                                         'section': label or 'Untitled section',
                                         'excerpt': excerpt}
    return found
