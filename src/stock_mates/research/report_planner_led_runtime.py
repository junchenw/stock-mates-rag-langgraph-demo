"""Opt-in planner-led preparation using the existing verified retrieval bindings.

There is no implicit dispatch, index construction, product-default registration
or evaluator input. Callers retain failed-call accounting before proceeding.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from types import SimpleNamespace

from stock_mates.research.bindings import build_child_resolved_corpus_binding_v1
from stock_mates.research.canonical import canonical_json_digest_v1
from stock_mates.research.dense_retrieval import resolve_product_dense_selection
from stock_mates.research.query_plan import build_query_variants
from stock_mates.research.report_planner_led import _component, fuse_topic_rankings
from stock_mates.research.report_runs import LISTED_RUNS
from stock_mates.retrieval.dense_contracts import DenseQueryV1, DenseUnavailable, digest, render_document
from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.product_fusion_v3 import fuse_product_rankings

# Section policies whose prospective planning receives the extractive company context (#978).
# Enabled after #984 and #995 (the post-#984 rerun delivered 5/6 then 4/6; its 12 section plans
# have 0 length rejections under #995). Receipts that carry a context verify against
# report_company_context.SECTION_POLICIES, not this mapping.
# v2 (#1129): period wording in the quarter question and topic guidance.
ADAPTIVE_CONTEXT_POLICIES = {'report-section-writer.adaptive.v2': 'report-company-context.v3'}
# Section policies whose pools admit the latest 10-Q first (#979). Receipts that carry the
# policy verify against report_planner_led.POOL_PRIORITY_SECTION_POLICIES, not this mapping.
ADAPTIVE_POOL_PRIORITY_POLICIES = {'report-section-writer.adaptive.v2': 'report-pool-priority.v16'}
# Section policies whose writer items use report-writer-safety.v4 (#1005, #1109, #1349). Receipts that carry the
# policy verify against report_pool_direct_writer.WRITER_SAFETY_SECTION_POLICIES, not this mapping.
ADAPTIVE_WRITER_SAFETY_POLICIES = {'report-section-writer.adaptive.v2': 'report-writer-safety.v4'}
# Section policies whose section plan carries the required-area map (#1109), recorded beside
# report-writer-specifics.v17 and report-writer-safety.v4, with the period wording rewrite and the report
# as-of date in the section-plan payload (#1129).
ADAPTIVE_COVERAGE_POLICIES = {'report-section-writer.adaptive.v2': 'report-section-coverage.v6'}
# #1163: display-only grouping of repeated status notices, recorded beside status_freshness.
ADAPTIVE_NOTICE_GROUPING_POLICIES = {'report-section-writer.adaptive.v2': 'report-notice-grouping.v1'}
# Section policies whose financial lines append same-filing prior-year comparatives (#980). Receipts
# that carry the policy verify against report_financial_comparatives.SECTION_POLICIES, not this mapping.
ADAPTIVE_ANNUAL_POLICIES = {'report-section-writer.adaptive.v2': 'report-financial-annual-lines.v1'}
ADAPTIVE_COMPARATIVE_POLICIES = {'report-section-writer.adaptive.v2': 'report-financial-comparatives.v1'}
# Section policies whose annual lines replace an older quarter block (#1091); receipts without it replay unchanged.
# v4 (#1098) pairs with key metrics v4 and segment lines v2 (geography).
ADAPTIVE_PERIOD_POLICIES = {'report-section-writer.adaptive.v2': 'report-financial-period.v5'}
logger = logging.getLogger(__name__)


def _retain_report_runs(store, clock):
    """Drop operational files the retention rule no longer keeps. A failure stays a code."""
    try:
        now = datetime.now(timezone.utc) if clock is None else clock()
        store.apply_retention(now, (), listed=LISTED_RUNS)
    except Exception:
        logger.warning('report_run_retention_failed')


def load_planner_led_sources(runner, session, symbol):
    """Load verified amendment parents as provenance, never as window evidence."""
    from stock_mates.research.report_source_first_runtime import load_scoped_sources
    return load_scoped_sources(
        runner, session, symbol, retain_amendment_parents=True,
        require_whole_filing_inventory=False)


def load_local_filing_rows(session, *, sources, cik, cutoff, inventory):
    """Retain bounded verified local identities missing V2 admission.

    Legacy metadata is independently available. Snapshot-only identities are
    checked only for the bounded SEC inventory; no content is admitted/indexed.
    The admitted-source/build checks must already have succeeded.
    """
    from sqlalchemy import select
    from stock_mates.storage.models import SecFilingMetadataRow, DocumentSnapshotRow
    from stock_mates.storage.sec_filing_metadata import SecFilingMetadataRepository
    from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
    from stock_mates.research.report_pool_freshness import MAX_ENTRIES, FilingInventoryError
    anchor=max(s.metadata.acceptance_time for s in sources if s.metadata.form=='10-K')
    present={s.metadata.accession for s in sources}
    legacy=session.scalars(select(SecFilingMetadataRow).where(
        SecFilingMetadataRow.cik==cik, SecFilingMetadataRow.acceptance_time>=anchor,
        SecFilingMetadataRow.acceptance_time<=cutoff,
        SecFilingMetadataRow.accession.not_in(present)).order_by(
            SecFilingMetadataRow.accession).limit(MAX_ENTRIES+1)).all()
    if len(legacy)>MAX_ENTRIES:raise FilingInventoryError('inventory_capacity')
    rows={};snapshots=DocumentSnapshotRepository(session)
    for stored in legacy:
        metadata=SecFilingMetadataRepository(session).load(stored.snapshot_id)
        snapshot=snapshots.load(metadata.snapshot_id)
        if (snapshot.source_id!='sec-edgar' or snapshot.subject_type!='cik'
                or snapshot.subject_id!=cik or snapshot.source_version_id!=metadata.accession
                or snapshot.document_id!=f'sec-edgar:{cik}:{metadata.accession}:10-q:primary'
                or snapshot.published_at!=metadata.acceptance_time):
            raise ValueError('freshness_local_identity_invalid')
        rows[metadata.accession]=dict(form=metadata.form,accession=metadata.accession,
            filing_date=metadata.filing_date,acceptance_time=metadata.acceptance_time)
    # Local publication governs eligibility when SEC metadata disagrees.
    # The bounded snapshot query below filters local time, not SEC time.
    pending={r['accession']:r for r in inventory['entries']
        if r['accession'] not in present|set(rows)}
    if pending:
        expected={f"sec-edgar:{cik}:{r['accession']}:{r['form'].lower()}:primary" for r in pending.values()}
        stored_snapshots=session.scalars(select(DocumentSnapshotRow).where(
            DocumentSnapshotRow.source_id=='sec-edgar',DocumentSnapshotRow.subject_type=='cik',
            DocumentSnapshotRow.subject_id==cik,DocumentSnapshotRow.document_id.in_(expected),
            DocumentSnapshotRow.published_at_utc>=anchor,DocumentSnapshotRow.published_at_utc<=cutoff
        ).order_by(DocumentSnapshotRow.document_id).limit(MAX_ENTRIES+1)).all()
        for stored in stored_snapshots:
            snapshot=snapshots.load(stored.snapshot_id)
            row=pending.get(snapshot.source_version_id)
            if row is None or snapshot.document_id!=f"sec-edgar:{cik}:{row['accession']}:{row['form'].lower()}:primary":
                raise ValueError('freshness_local_identity_invalid')
            rows[row['accession']]={**row,'acceptance_time':snapshot.published_at}
    if len(rows)>MAX_ENTRIES:raise FilingInventoryError('inventory_capacity')
    return sorted(rows.values(),key=lambda r:r['accession'])


def _fused_or_refused(fused, dense_configuration):
    """Topic retrieval v2, need retrieval v3 (#1394 M8): with a dense configuration, a fusion that fell back to the
    lexical arm refuses the report as report_dense_retrieval_unavailable (its cause logged); it is never silently
    lexical-only. A run given no dense configuration (tests, offline evaluation; the product always gives one) keeps
    ranking lexically and records that mode."""
    from stock_mates.research.report_planner_led import DENSE_RETRIEVAL_UNAVAILABLE
    if dense_configuration is not None and fused['mode'] != 'hybrid':
        logger.warning('report dense retrieval unavailable: %s', fused['unavailable_code'])
        raise PlannerLedReportUnavailable(DENSE_RETRIEVAL_UNAVAILABLE)
    return fused


def retrieve_report_topics(*, root, symbol, eligible_ids, plan, index_repository,
                           dense_configuration=None, accounting_sink=None, journal=None, resume=None):
    """Rank objectives against one child scope; embed all objectives in one call.

    Index compatibility and coverage are checked before any embedding dispatch.
    With a dense configuration, dense unavailability refuses the report (v2,
    #1394); with none the topics rank lexically. Lexical/index integrity
    failures remain errors.
    With ``journal`` (#1026) the embedding call is reserved before dispatch and its
    accounting and vectors are retained after it; a journal failure stops the report.
    """
    eligible_ids = tuple(eligible_ids)
    root_ids = {c.chunk_id for c in root.candidates}
    if len(set(eligible_ids)) != len(eligible_ids) or not set(eligible_ids) <= root_ids:
        raise ValueError('topic_candidate_outside_scope')
    topics = plan['topics']
    from stock_mates.research.report_planner_led_receipt import REPORT_OBJECTIVE_BYTES, REPORT_QUERY_TOPICS
    if (not 1 <= len(topics) <= REPORT_QUERY_TOPICS or len({t['id'] for t in topics}) != len(topics)
            or any(not t['objective'] or len(t['objective'].encode('utf-8')) > REPORT_OBJECTIVE_BYTES
                   for t in topics)):
        raise ValueError('report_topic_queries_invalid')
    candidates = tuple(c for c in root.candidates if c.chunk_id in set(eligible_ids))
    snapshots = {c.snapshot_id for c in candidates}
    selected = build_child_resolved_corpus_binding_v1(
        root=root, candidates=candidates,
        documents=tuple(d for d in root.documents if d.snapshot_id in snapshots))
    lexical, variants = {}, {}
    for topic in topics:
        query_variants = build_query_variants(topic['objective'], symbol=symbol)
        # Variant construction uses the same symbol binding as existing product
        # lexical retrieval; issuer resolution remains outside model authority.
        rankings = tuple(tuple(c.chunk_id for c in index_repository.retrieve_verified(
            build_id=root.build_id,
            query=DocumentRetrievalQuery(query_text=text,result_limit=10),
            mode='context_and_body',eligible_chunk_ids=eligible_ids))for text in query_variants)
        ranking = fuse_product_rankings(rankings)
        variants[topic['id']] = {'queries':list(query_variants),'rankings':[list(r)for r in rankings]}
        lexical[topic['id']] = _component(
            strategy='existing-variant-rrf-k60.v1',scope=selected.binding_digest,
            ranking=ranking,lineage={'objective':topic['objective'],
                'scope_digest':selected.binding_digest,'variants':variants[topic['id']]})
    records=[]
    def record(value):
        records.append(value)
        if accounting_sink is not None:
            accounting_sink(value)
    _build,chunks,_routes = index_repository.load(root.build_id)
    selection = resolve_product_dense_selection(
        dense_selection=None,dense_product_configuration=dense_configuration,
        subject_id=root.subject_id,root=root,chunks=chunks)
    dense, code, index_digest = None, 'dense_index_unavailable', None
    dense_lineage = {}
    retention_failure = None
    from stock_mates.research.report_admission import ReportContinueRefused
    def retain(event):
        nonlocal retention_failure
        try:
            _append_report_event(journal, event)
        except BaseException as failure:
            retention_failure = failure
            raise
    if selection is not None and selection.index is not None:
        # #1121: an index is only ever queried by its own embedding profile. Checked before
        # any embedding dispatch and refused, never turned into a lexical fallback.
        from stock_mates.retrieval.dense_contracts import dense_query
        profile = selection.index.manifest.profile
        if selection.embedding_adapter.profile != profile:
            from stock_mates.retrieval.dense_contracts import refuse_model_mismatch
            refuse_model_mismatch('report_embedding_binding_invalid', built=profile,
                                  selected=selection.embedding_adapter.profile, log=logger)
        try:
            chunk_map = {c.chunk_id:c for c in chunks}
            rendered = {c.chunk_id:digest('dense-document-input.v1',render_document(
                chunk_map[c.chunk_id].context,chunk_map[c.chunk_id].body))for c in selected.candidates}
            selection.index.preflight(root,selected,rendered)
            index_digest = selection.index.manifest.index_digest
            queries = tuple(dense_query(profile=profile,
                request_digest=plan['plan_digest'],binding_digest=selected.binding_digest,
                need_id=t['id'],objective=t['objective'])for t in topics)
            if journal is None:
                vectors = selection.embedding_adapter.embed_queries(queries,accounting_sink=record)
            else:
                vectors = _retained_embedding(selection.embedding_adapter,queries,record,records,retain,
                                              dense_configuration,journal=journal,resume=resume)
            if len(vectors) != len(queries):
                raise DenseUnavailable('dense_query_count_mismatch')
            for query,vector in zip(queries,vectors,strict=True):
                vector.verify(query)
            rankings,_top,_scores = selection.index.search_with_scores(
                queries,vectors,selected,root=root,rendered_digests=rendered)
            if len(rankings) != len(queries):
                raise DenseUnavailable('dense_query_count_mismatch')
            dense_lineage = {t['id']:{'query':q.model_dump(mode='json'),
                'vector_digest':v.vector_digest,'index_digest':index_digest,
                'ranking':list(ranking)}
                for t,q,v,ranking in zip(topics,queries,vectors,rankings,strict=True)}
            dense = {key:_component(strategy='dense-objective-cosine-rrf60.v1',
                scope=selected.binding_digest, ranking=lineage['ranking'],lineage=lineage)
                for key,lineage in dense_lineage.items()}
        except ReportContinueRefused:
            # A continued run's retained-result refusal is never a lexical fallback (#1027).
            raise
        except DenseUnavailable as error:
            if retention_failure is not None:
                raise
            code=error.code
        except (ValueError,KeyError,TypeError,AttributeError):
            if retention_failure is not None:
                raise
            code='dense_query_identity_mismatch'
    elif selection is not None:
        code=selection.unavailable_code
    result = _fused_or_refused(fuse_topic_rankings(lexical=lexical,dense=dense,eligible_ids=eligible_ids,
                                                   unavailable_code=code), dense_configuration)
    return {**result,'plan_digest':plan['plan_digest'],
            'plan_content_digest':canonical_json_digest_v1('report-topic-plan-binding.v1',plan),
            'lexical_variants':variants,'dense_lineage':dense_lineage,'symbol':symbol,
            'embedding_accounting':[r.model_dump(mode='json')for r in records],
            'index_digest':index_digest,
            'index_backend':'lancedb' if dense_configuration is not None else None,
            'selected_binding':selected.model_dump(mode='json')}


def _retained_embedding(adapter, queries, record, records, retain, dense_configuration, *,
                        journal=None, resume=None, stage='embedding'):
    """One reserved embedding effect: reservation, dispatch, one terminal event (#1026).

    A continued run reuses its verified retained vectors and accounting instead (#1027).
    """
    from stock_mates.research.report_admission import embedding_request_digest, embedding_vector_record
    profile=queries[0].profile
    digests=[q.query_digest for q in queries]
    request_digest=embedding_request_digest(digests,profile.profile_digest)
    reservation={'stage':stage,'outcome':'reserved','ordinal':0,'request_digest':request_digest,
            'query_digests':digests,'profile_digest':profile.profile_digest,
            'model':adapter.pricing.model}
    retained=resume.retained(journal,stage,reservation) if resume is not None else None
    if retained is not None:
        import base64, struct
        from stock_mates.retrieval.dense_contracts import BoundQueryVectorV1, EmbeddingCallAccountingV1
        for raw in retained['accounting']:
            record(EmbeddingCallAccountingV1.model_validate(raw))
        return [BoundQueryVectorV1(query_digest=v['query_digest'],profile_digest=v['profile_digest'],
                    vector_digest=v['vector_digest'],
                    values=struct.unpack('<'+'f'*profile.dimensions,base64.b64decode(v['values'],validate=True)))
                for v in retained['vectors']]
    retain(reservation)
    first=len(records)
    def terminal(outcome,vectors=()):
        retain({'stage':stage,'ordinal':0,'outcome':outcome,'request_digest':request_digest,
                'accounting':[r.model_dump(mode='json') for r in records[first:]],
                'vectors':[embedding_vector_record(v) for v in vectors]})
    try:
        vectors=adapter.embed_queries(queries,accounting_sink=record)
    except BaseException:
        known=all(r.input_tokens is not None for r in records[first:])
        terminal('provider_exception_usage_known' if known else 'provider_exception_usage_unknown')
        raise
    terminal('returned_unvalidated',vectors)
    return vectors


class PlannerLedReportUnavailable(ValueError):
    """Sanitized terminal preparation failure; no partial report is returned."""



def _referenced(stage, reservation, terminal, configuration):
    """A returned result a checkpoint references: it passes the stage's return checks (#1490: an analysis reply that
    fails them is still kept, dropped by its own checks, but never referenced, so Continue never refuses on it)."""
    from stock_mates.research.report_admission import verify_result
    if terminal.get('outcome') != 'returned_unvalidated':
        return False
    try:
        verify_result(stage, reservation, terminal, configuration)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    return True

class StageResume:
    """Reuse of a continued run's verified retained stage results (#1027).

    ``allow``: a node the resumed checkpoint executes reuses its exact reservation's
    retained result when one exists, else dispatches. ``require``: rehydrating a node the
    checkpoint already completed must reuse the result its checkpoint reference names;
    it can never dispatch. Either way the stored reservation must equal the one the stage
    recomputes now, so changed inputs refuse instead of mixing evidence.
    """

    def __init__(self, configuration, references=()):
        self.configuration = configuration
        self.references = [list(r) for r in references]
        self.mode = 'allow'
        self.replayed = []

    def settled(self, journal, stage, reservation):
        """(reserved, terminal) for the analysis call (#1490), whose settled outcome never blocks the report.
        ``reserved`` is False when the journal holds no such reservation yet (dispatch it; refused when replaying a
        checkpoint), and ``terminal`` is the event that settled it, None when it never settled. Any settled outcome is
        returned, for the caller's own checks; a changed reservation refuses, and a returned result replayed from a
        checkpoint must be the one the checkpoint references."""
        from pathlib import Path
        from stock_mates.research.canonical import canonical_json_bytes_v1
        from stock_mates.research.report_admission import ReportContinueRefused, result_digest
        path = Path(journal)
        events = [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []
        reserved = [i for i, e in enumerate(events) if e.get('outcome') == 'reserved']
        ordinal = reservation.get('ordinal', 0)
        if ordinal >= len(reserved):
            if self.mode == 'require':
                raise ReportContinueRefused('report_retained_result_invalid')
            return False, None
        index = reserved[ordinal]
        if canonical_json_bytes_v1(events[index]) != canonical_json_bytes_v1(reservation):
            raise ReportContinueRefused('report_continue_binding_changed')
        terminal = events[index + 1] if index + 1 < len(events) else None
        if self.mode == 'require' and terminal is not None and _referenced(stage, reservation, terminal,
                                                                           self.configuration):
            reference = [stage, ordinal, result_digest(terminal)]
            position = len(self.replayed)
            if position >= len(self.references) or self.references[position] != reference:
                raise ReportContinueRefused('report_retained_result_invalid')
            self.replayed.append(reference)
        return True, terminal

    def retained(self, journal, stage, reservation):
        from pathlib import Path
        from stock_mates.research.canonical import canonical_json_bytes_v1
        from stock_mates.research.report_admission import ReportContinueRefused, result_digest, verify_result
        path = Path(journal)
        events = [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []
        reserved = [i for i, e in enumerate(events) if e.get('outcome') == 'reserved']
        ordinal = reservation.get('ordinal', 0)
        if ordinal >= len(reserved):
            if self.mode == 'require':
                raise ReportContinueRefused('report_retained_result_invalid')
            return None
        index = reserved[ordinal]
        if canonical_json_bytes_v1(events[index]) != canonical_json_bytes_v1(reservation):
            raise ReportContinueRefused('report_continue_binding_changed')
        terminal = events[index + 1] if index + 1 < len(events) else None
        if terminal is None or terminal.get('outcome') != 'returned_unvalidated':
            # An unresolved or failed effect is never resent or replayed as a success.
            raise ReportContinueRefused('report_continue_unsupported')
        try:
            verify_result(stage, reservation, terminal, self.configuration)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ReportContinueRefused('report_retained_result_invalid') from None
        reference = [stage, ordinal, result_digest(terminal)]
        if self.mode == 'require':
            position = len(self.replayed)
            if position >= len(self.references) or self.references[position] != reference:
                raise ReportContinueRefused('report_retained_result_invalid')
            self.replayed.append(reference)
        return terminal


def _retained_response(event):
    return SimpleNamespace(text=event['response'], provider=event['provider'], model=event['model'],
        route=event['route'], finish_reason=event['finish_reason'], refusal=event['refusal'],
        provider_attempt_count=event['provider_attempt_count'], usage_metadata=event['usage_metadata'])


def validate_planner_clients(configuration, client, writer_client):
    from stock_mates.research.report_pool_direct_writer import chat_identity
    for stage,bound_client in ((configuration.planner,client),(configuration.writer,writer_client)):
        try:
            expected=(*chat_identity(stage.model),0)
        except ValueError:
            raise ValueError('planner_client_binding_invalid') from None
        if (getattr(bound_client,'provider',None),getattr(bound_client,'model',None),getattr(bound_client,'route',None),
                getattr(bound_client,'max_retries',None)) != expected:
            raise ValueError('planner_client_binding_invalid')


def _append_report_event(path, event):
    import os
    from pathlib import Path
    from stock_mates.research.canonical import canonical_json_bytes_v1
    raw=canonical_json_bytes_v1(event)+b'\n'
    if Path(path).stat().st_size+len(raw)>1024*1024:
        raise PlannerLedReportUnavailable('report_journal_capacity')
    with Path(path).open('ab') as stream:
        stream.write(raw);stream.flush();os.fsync(stream.fileno())


def _writer_stages(*, issuer, cik, cutoff, target, plan, pool, sources, retrieval,
                  root, planner_events, client, plan_receipt, receipt_path, repository_root,
                  planner_client=None, planner_journal=None,
                  observations=(), arm='foundation_topics', request=None,
                  trusted_subject_aliases=(), capacity=None, monotonic_now=None, configuration=None,
                  filing_inventory=None,local_rows=(),
                  window=None,
                  status_policy=None,writer_variant=None,report_scope_policy=None,
                  key_metric_observations=(),financial_key_metric_policy=None,report_section_policy=None,capacity_policy,
                  company_context=None,company_context_policy=None,pool_priority_policy=None,
                  financial_comparative_policy=None,financial_annual_policy=None,writer_safety_policy=None,extension_sentences=None,
                  preparation_gaps=None,resume=None,embedding_runtime_build=None,embedding_pin=None,reliability_rules=False):
    """Pool-direct writer setup, then its stages for the LangGraph driver to sequence (#1024).

    Every refusal here precedes a provider call. The stages are the planner's structure stage (#1292; the planner
    client and journal, ordinals after the research stage's), one writer attempt per call (the graph owns the single
    repair decision) and composition of the retained record.
    """
    from stock_mates.research.report_notes_scope import validate_scope_policy
    validate_scope_policy(report_scope_policy)
    from stock_mates.research.report_key_metrics import POLICIES as key_metric_policies
    if financial_key_metric_policy is not None:
        if financial_key_metric_policy not in key_metric_policies:
            raise ValueError('financial_key_metric_policy_invalid')
    elif key_metric_observations:
        raise ValueError('financial_key_metric_policy_required')
    if financial_annual_policy is not None:
        from stock_mates.research.report_planner_led_writer import ANNUAL_FINANCIAL_POLICY, ANNUAL_SECTION_POLICIES
        if (financial_annual_policy != ANNUAL_FINANCIAL_POLICY or report_section_policy not in ANNUAL_SECTION_POLICIES):
            raise ValueError('financial_annual_policy_invalid')
    # Key metrics v3 exists only beside financial period v2, and v2 only beside v3 (#1096).
    from stock_mates.research.report_key_metrics import policy_for_period
    if financial_key_metric_policy is not None and financial_key_metric_policy!=policy_for_period(
            ADAPTIVE_PERIOD_POLICIES.get(report_section_policy) if financial_annual_policy is not None else None):
        raise ValueError('financial_key_metric_policy_invalid')
    if financial_comparative_policy is not None:
        from stock_mates.research.report_financial_comparatives import POLICY as comparative_policy, SECTION_POLICIES
        if financial_comparative_policy != comparative_policy or report_section_policy not in SECTION_POLICIES:
            raise ValueError('financial_comparative_policy_invalid')
    from stock_mates.research.report_pool_direct_writer import ADAPTIVE_WRITER_VARIANT_V2
    from stock_mates.research.report_planner import structure_forecast_extra
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    # Adaptive v2 is the only producer (#1052).
    if (report_section_policy != ADAPTIVE_WRITER_VARIANT_V2 or report_scope_policy != notes_policy
            or financial_key_metric_policy not in key_metric_policies or writer_variant is not None):
        raise ValueError('report_section_policy_invalid')
    writer_variant = report_section_policy
    if company_context is not None or company_context_policy is not None:
        from stock_mates.research.report_company_context import SECTION_POLICIES, POLICIES as context_policies
        if (report_section_policy not in SECTION_POLICIES or company_context_policy not in context_policies
                or company_context is not None and company_context['schema_version'] != company_context_policy):
            raise ValueError('company_context_invalid')
    if pool_priority_policy is not None:
        from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICIES, POOL_PRIORITY_SECTION_POLICIES
        if (pool_priority_policy not in POOL_PRIORITY_POLICIES or report_section_policy not in POOL_PRIORITY_SECTION_POLICIES):
            raise ValueError('pool_priority_policy_invalid')
    if writer_safety_policy is not None:
        from stock_mates.research.report_pool_direct_writer import validate_writer_safety_policy
        validate_writer_safety_policy(writer_safety_policy,report_section_policy)
    from stock_mates.research.report_pool_direct_writer import ADAPTIVE_V2_SPECIFICS_POLICY
    specifics_policy=ADAPTIVE_V2_SPECIFICS_POLICY
    from stock_mates.research.report_coverage import validate_policy_triple, validate_reach_pairing
    coverage_policy=ADAPTIVE_COVERAGE_POLICIES.get(report_section_policy)
    validate_policy_triple(coverage_policy,specifics_policy,writer_safety_policy)
    validate_reach_pairing(coverage_policy,pool_priority_policy,report_scope_policy)
    if configuration is None:
        raise ValueError("report_configuration_required")
    from hashlib import sha256
    import os
    from pathlib import Path
    import time
    from stock_mates.observability import safe_usage_metadata
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_planner_led_writer import target_financials,TABLE_INTRO_COUNT_POLICY
    from stock_mates.research.report_source_first_financial import retain_scoped_observations,TOTAL_REVENUE_POLICY
    from stock_mates.research.report_planner_led_receipt import (
        retain_sources, usage_accounting, native_saved_report, policy_tariff,
        receipt_forecast, source_closure,
    )
    from stock_mates.research.contracts import build_narrative_request_context
    request=request or build_narrative_request_context(request_id='prepared-report',symbol=issuer,
        question='Explain the business and its material risks using relevant evidence.',requested_at=cutoff)
    retained=retain_sources(sources)
    records=retain_scoped_observations(observations,issuer=issuer,cik=cik,cutoff=cutoff)
    from stock_mates.research.report_key_metrics import (
        industry_sic, retain_key_metric_observations, select_key_metrics)
    key_records=(retain_key_metric_observations(key_metric_observations,issuer=issuer,cik=cik,cutoff=cutoff,
                     target=target,financial_records=records,policy=financial_key_metric_policy,sources=sources)
                 if financial_key_metric_policy is not None else ())
    root_record=root.model_dump(mode='json') if hasattr(root,'model_dump') else root
    from stock_mates.research.report_pool_direct_writer import (
        pool_package, pool_writer_request, parse_pool_writer, pool_capacity_forecast,
        pool_preflight, configuration_record, configured_request_bytes, NUMERIC_POLICY,
        REPAIR_GUIDANCE_POLICY, ADAPTIVE_REPAIR_POLICIES, numeric_patch_route, extension_sentence_cap,
    )
    repair_policy=ADAPTIVE_REPAIR_POLICIES[report_section_policy]
    # The added-sentence setting is recorded with the audit for replay.
    extension_sentences=extension_sentence_cap(extension_sentences,repair_policy)
    numeric_policy=NUMERIC_POLICY
    from stock_mates.research.report_pool_freshness import FRESHNESS_POLICY, classify_pool_freshness, unknown_inventory
    freshness_policy=FRESHNESS_POLICY
    from stock_mates.research.report_status_freshness import active_status_policy, qualify_status_claims
    if status_policy is None:
        status_policy=active_status_policy(freshness_policy)
    if numeric_policy != NUMERIC_POLICY or status_policy != 'report-status-freshness.v1':
        raise ValueError('report_section_policy_invalid')
    freshness=(classify_pool_freshness(sources=sources,cutoff=cutoff,pool=pool,
        inventory=filing_inventory or unknown_inventory('inventory_source_unconfigured'),local_rows=list(local_rows),
        report_scope_policy=report_scope_policy,policy=freshness_policy)
        if freshness_policy else None)
    stage=configuration_record(configuration)
    from stock_mates.research.report_planner import research_request
    planner_raw=(configured_request_bytes(*research_request(request,company_context,plan_receipt['view'],
        configuration),configuration.planner))
    # The period policy needs annual lines (#1091); the record binds it for replay. Segment lines
    # (#1001) follow it, as key metrics v3 does (#1096).
    financial_period_policy=(ADAPTIVE_PERIOD_POLICIES.get(report_section_policy)
                             if financial_annual_policy is not None else None)
    from stock_mates.research.report_segment_lines import policy_for_period as segment_policy_for_period
    financial_segment_policy=segment_policy_for_period(financial_period_policy)
    from stock_mates.research.report_derived_metrics import policy_for_period as derived_policy_for_period
    financial_derived_policy=derived_policy_for_period(financial_period_policy)
    if target is None and financial_period_policy!='report-financial-period.v5':
        raise ValueError('financial_target_invalid')  # an empty quarter target exists only under period v5 (#1129)
    forecast=receipt_forecast(source_records=retained,sources=sources,cutoff=cutoff,financial_period_policy=financial_period_policy,
                             financial_segment_policy=financial_segment_policy,
                             financial_records=records,key_metric_records=key_records,financial_key_metric_policy=financial_key_metric_policy,
                             financial_comparative_policy=financial_comparative_policy,financial_annual_policy=financial_annual_policy,
                             freshness_policy=freshness_policy,status_policy=status_policy,report_scope_policy=report_scope_policy,report_section_policy=report_section_policy,
                             coverage_policy=coverage_policy)
    writer_bound,pool_capacity=pool_capacity_forecast(capacity_policy=capacity_policy,sources=sources,cutoff=cutoff,configuration=configuration,freshness_policy=freshness_policy,
        status_policy=status_policy,numeric_policy=numeric_policy,coverage_policy=coverage_policy,
        report_scope_policy=report_scope_policy,writer_variant=writer_variant,repair_policy=repair_policy,specifics_policy=specifics_policy)
    expected_capacity=pool_preflight(planner_request_bytes=len(planner_raw),writer_request_bytes=writer_bound,
        section_plan_request_bytes=writer_bound+structure_forecast_extra(),
        receipt_bytes=forecast,configuration=configuration,**pool_capacity,
        **dict(zip(('source_closure_bytes','largest_source_object_bytes'),
                   source_closure(retained,root_record))))
    if pool_capacity and pool['visible_bytes']>pool_capacity['pool_byte_limit']:
        raise ValueError('report_capacity_invalid')
    if capacity is not None and capacity!=expected_capacity:
        raise ValueError('report_capacity_invalid')
    from stock_mates.research.report_planner_led_receipt import (
        EMBEDDING_POLICIES, backend_policy_for, embedding_policy_for)
    backend_policy=backend_policy_for(configuration)
    embedding_policy=embedding_policy_for(configuration)
    from stock_mates.research.report_pool_direct_writer import chat_identity, framing_tokens
    writer_identity,framing=chat_identity(configuration.writer.model),framing_tokens(configuration.writer.model)
    preparation_usage=usage_accounting(planner_events,retrieval['embedding_accounting'] if retrieval is not None else (),
                                       policy=backend_policy,embedding_policy=embedding_policy)
    if preparation_usage['unknown_usage_attempts'] or preparation_usage['unknown_attempt_count_records']:
        raise PlannerLedReportUnavailable('report_preparation_usage_unknown')
    # The verifier replays the gap line only beside filing freshness (whose reserve it uses).
    preparation_gaps=preparation_gaps if freshness is not None else None
    package=(pool_package(pool=pool,plan=plan,structure=packing_structure(sources),freshness=freshness,
                          preparation_gaps=preparation_gaps))
    if not package['passages']['occurrences']:
        raise PlannerLedReportUnavailable('report_evidence_unavailable')
    financial=target_financials(records,issuer=issuer,cik=cik,cutoff=cutoff,target=target,
        revenue_policy=TOTAL_REVENUE_POLICY)
    if financial_key_metric_policy is not None:
        financial['key_metrics']=select_key_metrics(key_records,issuer=issuer,cik=cik,cutoff=cutoff,
            target=target,financial_records=records,industry_sic=industry_sic(company_context),
            policy=financial_key_metric_policy)
    if financial_annual_policy is not None:
        from stock_mates.research.report_planner_led_writer import select_annual_financials
        financial['annual']=select_annual_financials(records,issuer=issuer,cik=cik,cutoff=cutoff,
            policy=financial_annual_policy,revenue_policy=TOTAL_REVENUE_POLICY)
    if financial_comparative_policy is not None:
        from stock_mates.research.report_financial_comparatives import select_financial_comparatives
        financial['comparatives']=select_financial_comparatives(records,issuer=issuer,cik=cik,cutoff=cutoff,
            selected=financial['selected'],policy=financial_comparative_policy)
    segment_records=None
    if financial_segment_policy is not None:
        from stock_mates.research.report_segment_lines import retain_segment_observations, select_segment_lines
        segment_records=retain_segment_observations(sources,financial=financial,cik=cik,cutoff=cutoff,
                                                    policy=financial_segment_policy,picks=plan_receipt)
        financial['segments']=select_segment_lines(segment_records,financial=financial,cutoff=cutoff,
                                                   policy=financial_segment_policy)
    before_period=financial
    if financial_period_policy is not None:
        from stock_mates.research.report_planner_led_writer import apply_financial_period, period_filings
        financial=apply_financial_period(financial,financial_period_policy,filings=period_filings(sources))
    if segment_records is not None:
        # #1286: pick-driven lines after the period policy, so they skip a fact any shown line already prints.
        from stock_mates.research.report_segment_lines import select_picked_lines
        from stock_mates.research.report_key_metrics import held_facts
        financial['picked']=select_picked_lines(segment_records['picked'],picks=plan_receipt,financial=financial,
                                                sources=sources,held=held_facts(key_records))
    if financial_derived_policy is not None:
        # #1395: derived figures from the sealed figures before the period policy, shown by its outcome.
        from stock_mates.research.report_derived_metrics import select_derived_metrics
        financial['derived']=select_derived_metrics(before_period,financial_records=records,
            key_metric_records=key_records,segment_observations=segment_records,issuer=issuer,cik=cik,cutoff=cutoff,
            industry_sic=industry_sic(company_context),quarter_omitted=financial['period']['quarter_omitted'],
            policy=financial_derived_policy)
    if segment_records is not None:
        # #1402: every figure line is final here, before the research context records which picks code prints.
        from stock_mates.research.report_segment_lines import cap_figure_lines
        financial=cap_figure_lines(financial,plan=plan,picked=segment_records['picked'],policy=financial_segment_policy)
    # #1292: the one research context the structure stage and the writer read (organization only, never evidence).
    from stock_mates.research.report_planner import metric_need_ids, research_context, retrieved_need_ids
    try:
        context=research_context(plan,plan_receipt['view'],package,company_context,
                                 financial.get('picked',{}).get('printed',[]),
                                 need_ids=retrieved_need_ids(plan_receipt['retrieval']))
    except ValueError as failure:
        if str(failure)!='report_context_capacity':raise
        raise PlannerLedReportUnavailable('report_context_capacity') from None
    from stock_mates.research.report_planner import writer_context
    writer_view=writer_context(context)  # the writer never reads the company view (#1292)
    # #1395: the writer also reads the report's derived figure lines (F#); the receipt keeps the stored package.
    from stock_mates.research.report_pool_direct_writer import writer_package
    writer_pkg=writer_package(package,financial)
    path=Path(receipt_path);journal=path.with_name(path.name+'.writer.jsonl')
    repository=Path(repository_root).resolve(strict=True)
    if (not path.is_absolute() or path.is_symlink() or path.parent.is_symlink()
            or path.parent.resolve(strict=True).is_relative_to(repository)):
        raise ValueError('planner_receipt_destination_invalid')
    if path.exists():raise FileExistsError('planner_receipt_exists')
    if resume is None or not journal.exists():
        with journal.open('xb') as stream:
            stream.flush();os.fsync(stream.fileno())
    attempts=[];error=None;clock=monotonic_now or time.monotonic
    completion_cap=configuration.max_completion_tokens
    model=configuration.writer.model
    structure=None;patch=False;generated=None;structure_ordinals=[]
    # The reliability switch (owner D2, off by default) selects planner v8 and writer section-tag rule v2 for this run;
    # both are recorded, so replay never reads the switch.
    from stock_mates.research.report_planner import POLICY as structure_v6, STRUCTURE_POLICY_V8
    from stock_mates.research.report_pool_direct_writer import SECTION_TAG_POLICY_V2, retag_sections
    if type(reliability_rules) is not bool:raise ValueError('report_reliability_rules_invalid')
    structure_policy=STRUCTURE_POLICY_V8 if reliability_rules else structure_v6
    section_tag_policy=SECTION_TAG_POLICY_V2 if reliability_rules else None
    def writer_text(attempt):
        return retag_sections(attempt['response'],structure['plan'],section_tag_policy)[0]
    if planner_client is None or planner_journal is None:raise ValueError('report_planner_journal_required')

    from stock_mates.research.report_coverage import period_month, period_noun
    from stock_mates.research.report_planner_led_writer import period_filings
    from stock_mates.research.report_pool_direct_writer import as_of_payload
    # #1129 Q15: the report as-of block, from the cutoff fixed at Generate, the sources and the quarter target.
    as_of=as_of_payload(cutoff,period_filings(sources),target)

    def plan_sections():
        nonlocal structure
        from stock_mates.research.report_planner import StructurePlanFailed, plan as planner_plan
        offset=len(planner_events)//2  # the research stage's calls; structure ordinals follow them
        def reply(messages,controls,ordinal):
            structure_ordinals.append(offset+ordinal)
            return _planner_call(messages=messages,controls=controls,client=planner_client,journal_path=planner_journal,
                configuration=configuration,capacity=expected_capacity,ordinal=offset+ordinal,resume=resume,clock=clock,
                step='structure',input_limit=expected_capacity['section_plan_request_bytes'],
                capacity_code='report_structure_plan_capacity')
        try:
            structure=planner_plan('structure',{'context':context,'package':package,'as_of':as_of,
                'period_month':period_month(period_filings(sources)),'period_noun':period_noun(period_filings(sources)),
                'configuration':configuration,'reply':reply,'policy':structure_policy})
        except ValueError as failure:
            if type(failure) is not StructurePlanFailed:raise
            # #1322: no receipt follows a failed run, so its outcome event carries both replies' reasons (codes only).
            unavailable=PlannerLedReportUnavailable('report_structure_plan_invalid')
            unavailable.detail=failure.detail
            raise unavailable from None

    def write_attempt():
        """One writer call and its validation; returns the validation code or None.

        Provider, usage, model and truncation failures raise and never reach repair.
        """
        nonlocal error,patch,generated
        ordinal=len(attempts)
        # At most one repair, and only after a validation failure.
        if structure is None or ordinal>1 or ordinal==1 and error is None:
            raise ValueError('report_writer_attempt_invalid')
        repair_guidance_policy=REPAIR_GUIDANCE_POLICY if ordinal==1 else None
        patch=bool(ordinal) and numeric_patch_route(error,repair_policy=repair_policy,initial_response=writer_text(attempts[-1]) if attempts else None,
            context=writer_view,package=writer_pkg,status_policy=status_policy,numeric_policy=numeric_policy,writer_variant=writer_variant,
            report_plan=structure['plan'],writer_safety_policy=writer_safety_policy)
        messages,controls,raw=(pool_writer_request(context=writer_view,package=writer_pkg,configuration=configuration,repair_code=error,
                                  status_policy=status_policy,numeric_policy=numeric_policy,
                                  repair_guidance_policy=repair_guidance_policy,writer_variant=writer_variant,
                                  report_plan=structure['plan'],
                                  repair_policy=repair_policy,specifics_policy=specifics_policy,writer_safety_policy=writer_safety_policy,
                                  initial_response=(writer_text(attempts[-1]) if patch else None),extension_sentences=extension_sentences,
                                  as_of=as_of,trusted_subject_aliases=tuple(trusted_subject_aliases)))
        if len(raw)>expected_capacity['writer_request_bytes']:
            raise PlannerLedReportUnavailable('report_writer_capacity')
        reservation={'stage':'writer','outcome':'reserved','ordinal':ordinal,
            'writer_parameters':stage,
            'request_digest':sha256(raw).hexdigest(),'request_bytes':len(raw),
            'input_token_reservation':len(raw)+framing,'output_token_reservation':completion_cap,
            'controls':controls.model_dump(mode='json')}
        retained=resume.retained(journal,'writer',reservation) if resume is not None else None
        if retained is not None:
            return _accept_writer(retained,_retained_response(retained),ordinal,raw)
        _append_report_event(journal,reservation)
        started=clock()
        try:
            from stock_mates.research.report_pool_direct_writer import write_call
            response=write_call(client,messages,controls)
        except BaseException as failure:
            usage=safe_usage_metadata(getattr(failure,'usage_metadata',None)) or {}
            a,b=usage.get('prompt_tokens'),usage.get('completion_tokens')
            known=type(a) is int and type(b) is int and min(a,b)>=0 and usage.get('total_tokens')==a+b
            _append_report_event(journal,{'stage':'writer','outcome':'provider_exception_usage_known' if known else 'provider_exception_usage_unknown',
                'writer_parameters':stage,'request_bytes':len(raw),
                'provider_attempt_count':getattr(failure,'provider_attempt_count',None),
                'usage_metadata':usage,'latency_ms':max(0,round((clock()-started)*1000))})
            if not isinstance(failure,Exception):raise
            raise PlannerLedReportUnavailable('report_writer_unavailable') from None
        event={'stage':'writer','ordinal':ordinal,'outcome':'returned_unvalidated',
            'returned_model':getattr(client,'returned_model',None),
            'request_digest':sha256(raw).hexdigest(),'request_bytes':len(raw),
            'prompt_digest':sha256(messages[0].content.encode()).hexdigest(),
            'controls':controls.model_dump(mode='json'),'provider':response.provider,
            'model':response.model,'route':response.route,'response':response.text,
            'finish_reason':response.finish_reason,'refusal':response.refusal,
            'provider_attempt_count':response.provider_attempt_count,
            'usage_metadata':safe_usage_metadata(response.usage_metadata) or {},
            'latency_ms':max(0,round((clock()-started)*1000))}
        event['writer_parameters']=stage
        event['returned_service_tier']=getattr(client,'returned_service_tier',None)
        from stock_mates.research.report_planner_led_receipt import wire_request_digest
        wire=wire_request_digest(writer_identity,messages,controls)
        if wire is not None:
            event['wire_request_digest']=wire
        if repair_guidance_policy is not None:
            event['repair_guidance_policy']=repair_guidance_policy
        _append_report_event(journal,event)
        return _accept_writer(event,response,ordinal,raw)

    def _accept_writer(event,response,ordinal,raw):
        nonlocal error,generated
        accounting=usage_accounting([event],policy=backend_policy)
        usage=event['usage_metadata']
        if (accounting['unknown_usage_attempts'] or accounting['unknown_attempt_count_records']
                or usage['prompt_tokens']>len(raw)+framing
                or usage['completion_tokens']>completion_cap):
            raise PlannerLedReportUnavailable('capacity_assumption_violated')
        # One order in every stage (#1120): identity, then refusal, then truncation and finish.
        if ((response.provider,response.model,response.route)!=writer_identity or response.model!=model
                or (event['returned_service_tier']!=configuration.writer.service_tier)
                or not re.fullmatch(re.escape(model)+r'(?:-[A-Za-z0-9._-]+)?',event['returned_model'] or '')
                or response.provider_attempt_count!=1):
            raise PlannerLedReportUnavailable('report_writer_response_invalid')
        if response.refusal:
            raise PlannerLedReportUnavailable('report_writer_refused')
        if response.finish_reason=='length':
            raise PlannerLedReportUnavailable('report_writer_truncated')
        if response.finish_reason!='stop':
            raise PlannerLedReportUnavailable('report_writer_response_invalid')
        text,retags=retag_sections(response.text,structure['plan'],section_tag_policy)
        try:
            generated=(parse_pool_writer(text,context=writer_view,package=writer_pkg,allow_withholding=ordinal==1,status_policy=status_policy,numeric_policy=numeric_policy,
                writer_variant=writer_variant,report_plan=structure['plan'],
                repair_policy=repair_policy,writer_safety_policy=writer_safety_policy,initial_response=(writer_text(attempts[-1])
                    if patch else None),extension_sentences=extension_sentences));error=None
        except ValueError as failure:
            error=str(failure)
        attempts.append({**event,'validation':error or 'accepted',**({'section_retags':retags} if retags else {})})
        return error

    def compose_record():
        nonlocal generated
        if not attempts:raise ValueError('report_writer_attempt_invalid')
        if error is not None:raise PlannerLedReportUnavailable(error)
        # Deterministic check on the accepted output, before status notices touch claim text.
        from stock_mates.research.report_component_retention import retention_findings, retention_policy
        retention=retention_findings(generated,package=package,report_plan=structure['plan'],policy=retention_policy(repair_policy))
        # Recorded beside retention, from the patched initial response or the delivered output; never a new call.
        from stock_mates.research.report_pool_direct_writer import cited_component_audit
        audit=cited_component_audit(generated,initial_response=writer_text(attempts[0]) if patch else None,
            repair_policy=repair_policy,context=writer_view,package=writer_pkg,status_policy=status_policy,numeric_policy=numeric_policy,
            writer_variant=writer_variant,report_plan=structure['plan'],writer_safety_policy=writer_safety_policy,
            extension_sentences=extension_sentences)
        status=None
        if status_policy is not None:
            generated,status=qualify_status_claims(generated=generated,package=package,freshness=freshness)
        events=[json.loads(line) for line in Path(planner_journal).read_text(encoding='utf-8').splitlines()]
        if events[:len(planner_events)]!=planner_events or any(e.get('step')!='structure' for e in events[len(planner_events):]):
            raise ValueError('report_planner_journal_invalid')
        new_events=[*events[len(planner_events):],*attempts]
        from stock_mates.research.report_planner_led_writer import compose_section_report
        report_coverage=None
        if coverage_policy is not None:
            from stock_mates.research.report_coverage import coverage_record
            from stock_mates.research.report_planner_led import coverage_area_classes, _window, _time
            report_coverage=coverage_record(coverage=structure['coverage'],plan=structure['plan'],
                generated=generated,package=package,policy=coverage_policy,
                area_classes=coverage_area_classes((_window(sources,cutoff,report_scope_policy) if window is None else window)[0],report_scope_policy=report_scope_policy,
                    note_window=tuple(s for s in sources if _time(s.metadata.acceptance_time)<=_time(cutoff))))
        notice_grouping=ADAPTIVE_NOTICE_GROUPING_POLICIES.get(writer_variant) if status is not None else None
        composed=compose_section_report(generated=generated,package=package,financials=financial,
            report_plan=structure['plan'],context=context,metric_needs=metric_need_ids(plan),
            limitation_policy=TABLE_INTRO_COUNT_POLICY,
            component_retention=retention,report_coverage=report_coverage,notice_grouping=notice_grouping)
        record={'issuer':issuer,'cik':cik,'cutoff':cutoff,'target':target,'arm':arm,
            'request':{k:getattr(request,k) for k in ('request_id','symbol','question','requested_at')},
            'trusted_subject_aliases':list(trusted_subject_aliases),'plan':{**plan_receipt,'structure':structure},
            'planner_events':events,'research_context':context,
            'sources':retained,'pool_inputs':pool['inputs'],
            'pool':{k:v for k,v in pool.items() if k!='inputs'},
            'rankings':retrieval['rankings'] if retrieval is not None else {
                t['id']:[r['chunk_id'] for r in sorted(pool['inputs'],key=lambda r:r['topic_ranks'].get(t['id'],10000))
                         if t['id'] in r['topic_ranks']] for t in plan['topics']},
            'root':root_record,
            'retrieval':retrieval,'package':package,'writer_attempts':attempts,
            'financial_observations':list(records),'capacity':expected_capacity,
            'numeric_policy':numeric_policy,
            'tariff':policy_tariff(backend_policy),
            'llm_backend_policy':backend_policy,
            'embedding_backend_policy':embedding_policy,
            'report':composed,
            'accounting':usage_accounting([*planner_events,*new_events],
                [*(retrieval['embedding_accounting'] if retrieval is not None else ()),
                 *plan_receipt['retrieval']['embedding_accounting']],policy=backend_policy,
                embedding_policy=embedding_policy)}
        if EMBEDDING_POLICIES[embedding_policy]['provider']=='local':
            record['embedding_runtime_build']=embedding_runtime_build or 'unknown'
            if embedding_pin is not None:record['embedding_pin']=dict(embedding_pin)
        if financial_key_metric_policy is not None:
            record['financial_key_metric_policy']=financial_key_metric_policy
            record['key_metric_observations']=list(key_records)
        if report_scope_policy is not None:record['report_scope_policy']=report_scope_policy
        record['writer_stage']=stage
        record['financial_revenue_policy']=TOTAL_REVENUE_POLICY
        record['report_limitation_policy']=TABLE_INTRO_COUNT_POLICY
        if freshness is not None:record['filing_freshness']=freshness
        if preparation_gaps is not None:record['preparation_gaps']=preparation_gaps
        if status is not None:record['status_freshness']=status
        if notice_grouping is not None:record['notice_grouping_policy']=notice_grouping
        record['withholding']=generated['withholding']
        # The native projection reads this key, so it is bound before the saved report.
        if financial_comparative_policy is not None:record['financial_comparative_policy']=financial_comparative_policy
        if financial_annual_policy is not None:record['financial_annual_policy']=financial_annual_policy
        if financial_period_policy is not None:record['financial_period_policy']=financial_period_policy
        if financial_derived_policy is not None:record['financial_derived_policy']=financial_derived_policy
        if financial_segment_policy is not None:
            record['financial_segment_policy']=financial_segment_policy
            record['segment_observations']=segment_records
        record['saved_report']=native_saved_report(record)
        record['report_section_policy']=report_section_policy
        record['repair_policy']=repair_policy
        if specifics_policy is not None:record['writer_specifics_policy']=specifics_policy
        if retention is not None:record['component_retention']=retention
        if audit is not None:record['cited_component_audit']=audit
        if company_context_policy is not None:
            # A context that cannot fit the planner request is a recorded limitation, not a silent omission.
            record['company_context']={'policy':company_context_policy,'context':company_context}
            if company_context is None:record['company_context']['limitation']='company_context_capacity'
        if pool_priority_policy is not None:record['pool_priority_policy']=pool_priority_policy
        if writer_safety_policy is not None:record['writer_safety_policy']=writer_safety_policy
        if report_coverage is not None:record['report_coverage']=report_coverage
        if section_tag_policy is not None:record['writer_section_tag_policy']=section_tag_policy
        return record

    def plan_ordinals():
        return list(structure_ordinals)

    def analyze(record):
        """The writer's analysis mode after composition (#1490): the composed record with its sealed ``analysis``
        block and accounting. It never refuses the report: a deterministic skip, a provider failure, an invalid or
        unusable reply is outcome none and the factual record is unchanged. One call, writer journal, step analysis."""
        from stock_mates.research import report_analysis as AN
        from stock_mates.research.report_evidence_view import evidence_view
        from stock_mates.research.report_planner_led_receipt import seal_receipt
        view=evidence_view(seal_receipt(record))
        none=lambda reason:{**record,'analysis':{'policy':AN.POLICY,'outcome':'none','reason':reason,
                                              'items':[],'dropped':[]}}
        try:
            messages,controls,raw=AN.analysis_request(view,model=model)
        except AN.AnalysisSkipped as skip:
            return none(skip.reason)
        ordinal=len(attempts)
        reservation={'stage':'writer','step':'analysis','outcome':'reserved','ordinal':ordinal,
            'writer_parameters':stage,'analysis_policy':AN.POLICY,
            'request_digest':sha256(raw).hexdigest(),'request_bytes':len(raw),
            'input_token_reservation':len(raw)+framing,'output_token_reservation':completion_cap,
            'controls':controls.model_dump(mode='json')}
        event=None
        if resume is not None:
            # A reserved call is never resent. A settled one keeps its event and gets the same checks and accounting
            # as in a run that never died. One that never settled is a paid dispatch of unknown outcome: its run is
            # indeterminate and never continues (the run store refuses first), as for any other call.
            found,settled=resume.settled(journal,'writer',reservation)
            if found and settled is None:
                from stock_mates.research.report_admission import ReportContinueRefused
                raise ReportContinueRefused('report_continue_unsupported')
            if found and settled['outcome']!='returned_unvalidated':
                return analysis_record(record,{'policy':AN.POLICY,'outcome':'none','reason':'analysis_unavailable',
                    'items':[],'dropped':[],'event':settled})
            event=settled
        if event is None:
            _append_report_event(journal,reservation)
            started=clock()
            try:
                from stock_mates.research.report_pool_direct_writer import write_call
                response=write_call(client,messages,controls)
            except BaseException as failure:
                usage=safe_usage_metadata(getattr(failure,'usage_metadata',None)) or {}
                a,b=usage.get('prompt_tokens'),usage.get('completion_tokens')
                known=type(a) is int and type(b) is int and min(a,b)>=0 and usage.get('total_tokens')==a+b
                failed={'stage':'writer','step':'analysis','ordinal':ordinal,
                    'outcome':'provider_exception_usage_known' if known else 'provider_exception_usage_unknown',
                    'writer_parameters':stage,'request_bytes':len(raw),
                    'provider_attempt_count':getattr(failure,'provider_attempt_count',None),
                    'usage_metadata':usage,'latency_ms':max(0,round((clock()-started)*1000))}
                _append_report_event(journal,failed)
                if not isinstance(failure,Exception):raise
                return analysis_record(record,{'policy':AN.POLICY,'outcome':'none','reason':'analysis_unavailable',
                    'items':[],'dropped':[],'event':failed})
            event={'stage':'writer','step':'analysis','ordinal':ordinal,'outcome':'returned_unvalidated',
                'returned_model':getattr(client,'returned_model',None),
                'request_digest':sha256(raw).hexdigest(),'request_bytes':len(raw),
                'prompt_digest':sha256(messages[0].content.encode()).hexdigest(),
                'controls':controls.model_dump(mode='json'),'provider':response.provider,
                'model':response.model,'route':response.route,'response':response.text,
                'finish_reason':response.finish_reason,'refusal':response.refusal,
                'provider_attempt_count':response.provider_attempt_count,
                'usage_metadata':safe_usage_metadata(response.usage_metadata) or {},
                'latency_ms':max(0,round((clock()-started)*1000)),'writer_parameters':stage,
                'returned_service_tier':getattr(client,'returned_service_tier',None)}
            _append_report_event(journal,event)
        block={'policy':AN.POLICY,'event':event,
               **AN.reply_outcome(event,view,raw_bytes=len(raw),model=model,identity=writer_identity,framing=framing,
                   completion_cap=completion_cap,service_tier=configuration.writer.service_tier,
                   backend_policy=backend_policy,facts=AN.analysis_facts(record))}
        return analysis_record(record,block)

    def analysis_record(record,block):
        """The record with its analysis block; accounting adds the analysis call, at its worst case when its usage is
        unknown."""
        from stock_mates.research.report_analysis import counted_event
        counted=counted_event(block,framing=framing,completion_cap=completion_cap)
        events=[*record['planner_events'],*record['writer_attempts'],*([counted] if counted is not None else [])]
        return {**record,'analysis':block,'accounting':usage_accounting(events,
            [*(record['retrieval']['embedding_accounting'] if record['retrieval'] is not None else ()),
             *record['plan']['retrieval']['embedding_accounting']],policy=backend_policy,embedding_policy=embedding_policy)}

    return SimpleNamespace(plan_sections=plan_sections,plan_ordinals=plan_ordinals,write_attempt=write_attempt,
                           compose_record=compose_record,analyze=analyze,attempts=attempts)


class PlannerLedReportRunner:
    """Pool-direct producer over the existing verified SQLite loader."""
    def __init__(self, *, session_factory, client, receipt_directory, repository_root,
                 build_id, issuer_identities, cutoff, target, dense_configuration=None,
                 arm='foundation_topics', attempt_id_factory=None, configuration=None, writer_client=None,
                 filing_inventory=None,report_scope_policy=None,report_section_policy=None,
                 company_context_directory=None,extension_sentences=None,source_session_factory=None,
                 preparation_gaps=None,reliability_rules=False):
        from pathlib import Path
        import re
        import secrets
        directory=Path(receipt_directory);repository=Path(repository_root).resolve(strict=True)
        if (not directory.is_absolute() or directory.is_symlink() or not directory.is_dir()
                or directory.resolve().is_relative_to(repository)):
            raise ValueError('planner_receipt_destination_invalid')
        if not re.fullmatch(r'[0-9a-f]{64}',build_id) or arm!='foundation_topics':
            raise ValueError('planner_runner_configuration_invalid')
        from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration, configuration_record
        from stock_mates.research.report_notes_scope import validate_scope_policy
        validate_scope_policy(report_scope_policy)
        from stock_mates.research.report_pool_direct_writer import ADAPTIVE_WRITER_VARIANT_V2
        from stock_mates.research.report_notes_scope import POLICY as notes_policy
        if report_section_policy != ADAPTIVE_WRITER_VARIANT_V2 or report_scope_policy != notes_policy:
            raise ValueError('report_section_policy_invalid')
        self.report_section_policy=report_section_policy
        self.report_scope_policy=report_scope_policy
        self.configuration=PoolDirectConfiguration.model_validate(configuration)
        configuration_record(self.configuration)
        self.writer_client=writer_client or client
        validate_planner_clients(self.configuration,client,self.writer_client)
        if dense_configuration is not None:
            adapter=dense_configuration.embedding_adapter
            from stock_mates.retrieval.dense_contracts import profile_for_model
            if (adapter.pricing.model!=self.configuration.embedding.model
                    or adapter.profile!=profile_for_model(self.configuration.embedding.model)):
                from stock_mates.retrieval.dense_contracts import refuse_model_mismatch
                refuse_model_mismatch('report_embedding_binding_invalid',built=self.configuration.embedding.model,
                                      selected=adapter.profile,subject='report configuration',log=logger)
        from stock_mates.research.report_planner_led_writer import target_financials
        if target is None and ADAPTIVE_PERIOD_POLICIES.get(report_section_policy)!='report-financial-period.v5':
            # #1129: an empty quarter target exists only under period v5; refused before any dispatch.
            raise ValueError('financial_target_invalid')
        for identity in issuer_identities.values():
            target_financials((),issuer=identity.symbol,cik=identity.cik,cutoff=cutoff,target=target)
        from stock_mates.research.report_pool_freshness import validate_inventory, unknown_inventory
        try:
            self.filing_inventory=validate_inventory(filing_inventory,
                cik=next(iter(issuer_identities.values())).cik)
        except (ValueError,TypeError,KeyError,AttributeError):
            self.filing_inventory=unknown_inventory('response_invalid' if filing_inventory is not None else 'inventory_source_unconfigured')
        self.session_factory=session_factory;self.client=client;self.receipt_directory=directory.resolve()
        # Sources, the V3 build and its index may come from a separate read-only
        # database (#1013); identity and financial observations stay in the application one.
        self.source_session_factory=source_session_factory or session_factory
        if preparation_gaps is not None:
            from stock_mates.research.report_pool_freshness import validate_preparation_gaps
            validate_preparation_gaps(preparation_gaps)
        self.preparation_gaps=preparation_gaps
        self.repository_root=repository;self.build_id=build_id;self.issuer_identities=issuer_identities
        self.cutoff=cutoff;self.target=target;self.dense_configuration=dense_configuration;self.arm=arm
        self.attempt_id_factory=attempt_id_factory or (lambda:secrets.token_hex(16))
        if company_context_directory is not None:
            context_directory=Path(company_context_directory)
            if (not context_directory.is_absolute() or context_directory.is_symlink() or not context_directory.is_dir()
                    or context_directory.resolve().is_relative_to(repository)):
                raise ValueError('company_context_directory_invalid')
        self.company_context_directory=company_context_directory
        self.extension_sentences=extension_sentences
        if type(reliability_rules) is not bool:raise ValueError('report_reliability_rules_invalid')
        self.reliability_rules=reliability_rules

    def generate(self,symbol, *, filing_inventory_source=None, clock=None, recovery=None):
        # LangGraph is the only report driver (#1031). Imported on first use: readers never load it.
        from stock_mates.research.report_langgraph import generate_report
        return generate_report(self,symbol,filing_inventory_source=filing_inventory_source,clock=clock,
                               recovery=recovery)

    def _attempt(self,symbol):
        """A fresh attempt identity and destination, before any session is opened."""
        import re
        from stock_mates.research.contracts import build_narrative_request_context
        symbol=symbol.strip().upper();attempt=self.attempt_id_factory()
        if not re.fullmatch(r'[0-9a-f]{32}',attempt):raise ValueError('planner_attempt_identity_invalid')
        path=self.receipt_directory/(attempt+'.json')
        if path.exists() or path.is_symlink():raise FileExistsError('planner_receipt_exists')
        request=build_narrative_request_context(request_id=attempt,symbol=symbol,
            question='Explain the business and its material risks using relevant evidence.',requested_at=self.cutoff)
        return symbol,path,request

    def _prepare(self,symbol,path,request,session,source,*,filing_inventory_source=None,clock=None,resume=None):
        """Deterministic preparation, then the topic, retrieval and pool stages (#1024).

        The LangGraph nodes sequence the returned stages over the caller's open sessions.
        """
        from stock_mates.research.report_planner_led import build_candidate_pool, eligible_topic_chunks, topic_scope
        from stock_mates.research.report_planner_led_receipt import retain_sources, receipt_forecast, source_closure
        from stock_mates.research.ranked_corpus import load_ranked_corpus
        from stock_mates.research.product_engine import _ready_policy_decision
        from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
        from stock_mates.storage.fundamental_history import AnnualFundamentalRepository
        from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository
        from stock_mates.research.report_source_first_financial import retain_scoped_observations
        from stock_mates.research.report_pool_direct_writer import pool_capacity_forecast, capacity_policy_for, NUMERIC_POLICY, ADAPTIVE_REPAIR_POLICIES
        from stock_mates.research.report_pool_freshness import FRESHNESS_POLICY
        from stock_mates.research.report_status_freshness import active_status_policy
        from stock_mates.storage.quarterly_key_metric import QuarterlyKeyMetricRepository
        from stock_mates.research.report_key_metrics import policy_for_period, retain_key_metric_observations
        annual_policy=ADAPTIVE_ANNUAL_POLICIES.get(self.report_section_policy)
        # The key-metric policy follows the period policy that _writer_stages records (#1096).
        key_metric_policy=policy_for_period(ADAPTIVE_PERIOD_POLICIES.get(self.report_section_policy)
                                            if annual_policy is not None else None)
        status_policy=active_status_policy(FRESHNESS_POLICY)
        sources,cik=load_planner_led_sources(self,source,symbol)
        # The scope window, computed once per run from the sources just loaded; the pool and the coverage record reuse it.
        from stock_mates.research.report_planner_led import _window
        window=_window(sources,self.cutoff,self.report_scope_policy)
        window_chunks=eligible_topic_chunks(sources,cutoff=self.cutoff,report_scope_policy=self.report_scope_policy,window=window)
        eligible_ids=tuple(c.chunk_id for c in window_chunks)
        topic_ids=tuple(c.chunk_id for c in topic_scope(window_chunks))
        if FRESHNESS_POLICY and filing_inventory_source is not None:
            from stock_mates.research.report_pool_freshness import fetch_filing_inventory
            self.filing_inventory=fetch_filing_inventory(filing_inventory_source,cik=cik,clock=clock)
        # The inventory as fetched: a continued run is given it back instead of fetching again (#1027).
        fetched_inventory=self.filing_inventory
        observations=(*AnnualFundamentalRepository(session).list_for_symbol(symbol),
                      *QuarterlyFundamentalRepository(session).list_for_symbol(symbol))
        # The net-debt gate (#1110) trusts these rows only because report preparation re-reads the retained
        # Companyfacts before every report, so the short-term borrowing tags are always ingested.
        key_observations=(QuarterlyKeyMetricRepository(session).list_for_symbol(symbol)
                          if key_metric_policy is not None else ())
        root,*_=load_ranked_corpus(session=source,build_id=self.build_id,cik=cik,
                                  cutoff_at=self.cutoff,decision=_ready_policy_decision())
        local_rows=[]
        if FRESHNESS_POLICY:
            from stock_mates.research.report_pool_freshness import FilingInventoryError, unknown_inventory
            try:
                local_rows=load_local_filing_rows(source,sources=sources,cik=cik,cutoff=self.cutoff,
                    inventory=self.filing_inventory)
            except FilingInventoryError:
                self.filing_inventory=unknown_inventory('inventory_capacity')
        journal=path.with_name(path.name+'.planner.jsonl')
        financial_records=retain_scoped_observations(observations,issuer=symbol,cik=cik,cutoff=self.cutoff)
        key_records=(retain_key_metric_observations(key_observations,issuer=symbol,cik=cik,cutoff=self.cutoff,
            target=self.target,financial_records=financial_records,policy=key_metric_policy,sources=sources)
            if key_metric_policy is not None else ())
        comparative_policy=ADAPTIVE_COMPARATIVE_POLICIES.get(self.report_section_policy)
        from stock_mates.research.report_segment_lines import policy_for_period as segment_policy_for_period
        segment_policy=segment_policy_for_period(ADAPTIVE_PERIOD_POLICIES.get(self.report_section_policy)
                                                 if annual_policy is not None else None)
        coverage_policy=ADAPTIVE_COVERAGE_POLICIES.get(self.report_section_policy)
        retained_sources=retain_sources(sources)
        forecast=receipt_forecast(source_records=retained_sources,sources=sources,financial_segment_policy=segment_policy,coverage_policy=coverage_policy,
            financial_period_policy=ADAPTIVE_PERIOD_POLICIES.get(self.report_section_policy) if annual_policy is not None else None,
            cutoff=self.cutoff,
            financial_records=financial_records,key_metric_records=key_records,
            financial_key_metric_policy=key_metric_policy,financial_comparative_policy=comparative_policy,financial_annual_policy=annual_policy,
            freshness_policy=FRESHNESS_POLICY,status_policy=status_policy,report_scope_policy=self.report_scope_policy,report_section_policy=self.report_section_policy)
        aliases=(self.issuer_identities[symbol].company_name,)
        from stock_mates.research.report_planner import structure_forecast_extra
        from stock_mates.research.report_pool_direct_writer import ADAPTIVE_V2_SPECIFICS_POLICY
        specifics_policy=ADAPTIVE_V2_SPECIFICS_POLICY
        capacity_policy=capacity_policy_for(self.configuration)
        writer_bound,pool_capacity=pool_capacity_forecast(capacity_policy=capacity_policy,coverage_policy=coverage_policy,sources=sources,cutoff=self.cutoff,configuration=self.configuration,
            freshness_policy=FRESHNESS_POLICY,status_policy=status_policy,numeric_policy=NUMERIC_POLICY,
            report_scope_policy=self.report_scope_policy,writer_variant=self.report_section_policy,
            repair_policy=ADAPTIVE_REPAIR_POLICIES[self.report_section_policy],specifics_policy=specifics_policy)
        pool_priority_policy=ADAPTIVE_POOL_PRIORITY_POLICIES.get(self.report_section_policy)
        writer_safety_policy=ADAPTIVE_WRITER_SAFETY_POLICIES.get(self.report_section_policy)
        company_context=None
        company_context_policy=ADAPTIVE_CONTEXT_POLICIES.get(self.report_section_policy)
        if company_context_policy is not None:
            from stock_mates.research.report_company_context import identity_block, prepare_company_context
            company_context=prepare_company_context(sources=sources,
                identity=identity_block(self.issuer_identities[symbol]),cutoff=self.cutoff,
                eligible_ids=eligible_ids,target=self.target,inventory=self.filing_inventory,
                request=request,configuration=self.configuration,policy=company_context_policy)
            if company_context is not None and self.company_context_directory is not None:
                from stock_mates.research.report_company_context import write_company_context
                try:
                    write_company_context(self.company_context_directory,company_context,
                                          repository_root=self.repository_root)
                except OSError:
                    # A derived inspection copy; the receipt retains the consumed context.
                    import warnings
                    warnings.warn('company_context_cache_write_failed',RuntimeWarning,stacklevel=2)
        # #1269: the window's filing inventory and the planner's reduced view of it, sized by the planner profile.
        from stock_mates.llm.model_profiles import profile_value
        from stock_mates.research.report_filing_inventory import window_inventory
        from stock_mates.research.report_planner import inventory_view
        inventory=window_inventory(sources,cutoff=self.cutoff,context=company_context)
        try:
            view=inventory_view(inventory,budget_bytes=profile_value(self.configuration.planner.model,'planner_view_bytes'))
        except ValueError:
            raise PlannerLedReportUnavailable('report_plan_view_capacity') from None
        planned=retrieval=pool=specs=need_retrieval=None

        def plan():
            nonlocal planned
            planned=plan_report(request=request,company_context=company_context,inventory=inventory,view=view,
                client=self.client,journal_path=journal,configuration=self.configuration,resume=resume,
                prospective_envelopes={'writer_request_bytes':writer_bound,
                    'section_plan_request_bytes':writer_bound+structure_forecast_extra(),
                    'receipt_bytes':forecast,**pool_capacity,**dict(zip(('source_closure_bytes','largest_source_object_bytes'),
                        source_closure(retained_sources,root.model_dump(mode='json'))))})

        def retrieve():
            nonlocal retrieval,specs,need_retrieval
            embedding_journal=path.with_name(path.name+'.embedding.jsonl')
            embedding_journal.touch(exist_ok=resume is not None)
            retrieval=retrieve_report_topics(root=root,symbol=symbol,
                eligible_ids=topic_ids,
                plan=planned,index_repository=ApplicationDocumentIndexV3Repository(source.connection().connection.driver_connection),
                dense_configuration=self.dense_configuration,journal=embedding_journal,resume=resume)
            from stock_mates.research.report_planner_led import (
                cell_chunks, need_request_digest, need_specs, pick_scopes)
            specs=need_specs(planned,scopes=pick_scopes(planned,inventory,topic_ids=set(topic_ids),
                                                        cell_chunks=cell_chunks(sources)))
            needs_journal=path.with_name(path.name+'.needs.jsonl')
            needs_journal.touch(exist_ok=resume is not None)
            need_retrieval=retrieve_report_needs(root=root,symbol=symbol,specs=specs,
                request_digest=need_request_digest(planned),
                index_repository=ApplicationDocumentIndexV3Repository(source.connection().connection.driver_connection),
                dense_configuration=self.dense_configuration,journal=needs_journal,resume=resume)

        def build_pool():
            nonlocal pool
            from stock_mates.research.report_planner_led import pool_needs
            pool=build_candidate_pool(sources=sources,cutoff=self.cutoff,rankings=retrieval['rankings'],
                                      needs=pool_needs(specs,need_retrieval),
                                      retain_inputs=True,report_scope_policy=self.report_scope_policy,
                                      byte_limit=pool_capacity['pool_byte_limit'],
                                      priority_policy=pool_priority_policy,window=window)

        def writer_arguments():
            return dict(issuer=symbol,cik=cik,cutoff=self.cutoff,target=self.target,plan=planned,
                pool=pool,sources=sources,retrieval=retrieval,root=root,
                window=window,
                # #1292: the research stage's events; a rehydrated run's journal also holds the structure stage's.
                planner_events=[e for e in map(json.loads,journal.read_text(encoding='utf-8').splitlines()) if e.get('step')=='research'],
                plan_receipt={**planned,'inventory':inventory,'view':view,'retrieval':need_retrieval},
                client=self.writer_client,planner_client=self.client,planner_journal=journal,
                receipt_path=path,repository_root=self.repository_root,
                observations=observations,arm=self.arm,request=request,trusted_subject_aliases=aliases,
                configuration=self.configuration,filing_inventory=self.filing_inventory,local_rows=local_rows,
                key_metric_observations=key_observations,financial_key_metric_policy=key_metric_policy,
                report_scope_policy=self.report_scope_policy,report_section_policy=self.report_section_policy,
                capacity_policy=capacity_policy,company_context=company_context,company_context_policy=company_context_policy,
                pool_priority_policy=pool_priority_policy,financial_comparative_policy=comparative_policy,financial_annual_policy=annual_policy,
                writer_safety_policy=writer_safety_policy,extension_sentences=self.extension_sentences,
                preparation_gaps=self.preparation_gaps,reliability_rules=self.reliability_rules,
                **({'resume':resume} if resume is not None else {}),
                embedding_runtime_build=getattr(getattr(self.dense_configuration,'embedding_adapter',None),
                                                'runtime_build',None),
                embedding_pin=getattr(getattr(self.dense_configuration,'embedding_adapter',None),'pin',None))

        def bindings():
            """Compact digests of everything preparation bound, plus the fetched inventory (#1027)."""
            def bound(name, value):
                return canonical_json_digest_v1('report-continue-binding.v1', {'name': name, 'value': value})
            return {'symbol':symbol,'cik':cik,'cutoff':self.cutoff,'target':self.target,'build_id':self.build_id,
                    'root':bound('root',root.model_dump(mode='json')),'sources':bound('sources',retain_sources(sources)),
                    'eligible':bound('eligible',list(eligible_ids)),'financial':bound('financial',list(financial_records)),
                    'key_metrics':bound('key_metrics',list(key_records)),
                    'company_context':bound('company_context',company_context),
                    'filing_inventory':fetched_inventory}

        return SimpleNamespace(plan=plan,retrieve=retrieve,build_pool=build_pool,
                               writer_arguments=writer_arguments,path=path,bindings=bindings)

    def reopen(self,conversation_id):
        """An OpenedReceipt that passed the open checks, or None (reopen_planner_receipt, #1390)."""
        from stock_mates.research.report_planner_led_receipt import reopen_planner_receipt
        return reopen_planner_receipt(self.receipt_directory, conversation_id)


class ProductPlannerLedReports:
    """Bind the existing producer to one company's local state per request."""

    def __init__(self, *, session_factory, filing_inventory_source=None, preparation=None, **options):
        self.filing_inventory_source = filing_inventory_source
        self.session_factory = session_factory
        self.preparation = preparation
        self.options = options

    def generate(self, symbol, *, clock=None, client_request_id=None):
        """Admit the request once, then run it; a duplicate never executes (#1026).

        Admission precedes preparation, identity checks and every provider call. With a
        client request ID an identical retry returns the existing run's result or state.
        The synchronous Python API; the Workbench runs the same pieces in the background (#1028).
        """
        store, admission, existing = self.admit(symbol, clock=clock, client_request_id=client_request_id)
        try:
            if existing is not None:
                return self._existing_run(store, admission.run_id, existing)
            return self.run_owned(store, admission.run_id, clock=clock)
        finally:
            _retain_report_runs(store, clock)

    def admit(self, symbol, *, clock=None, client_request_id=None):
        """Durably admit (and own) a fresh run, or return an existing run's state: ``(store, admission, state)``."""
        from datetime import datetime, timezone
        from stock_mates.research.canonical import format_canonical_utc_timestamp_v1
        from stock_mates.research.report_admission import ReportRunStore
        from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
        from stock_mates.research.report_notes_scope import POLICY as report_scope_policy

        symbol = symbol.strip().upper()
        now = (clock or (lambda: datetime.now(timezone.utc)))()
        # The Workbench clock historically returns naive UTC.
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        # One frozen cutoff binds preparation, readiness and the report.
        cutoff = format_canonical_utc_timestamp_v1(now)
        store = ReportRunStore(self.options.get('receipt_directory'),
                               repository_root=self.options.get('repository_root'))
        admission, existing = store.admit(
            symbol=symbol, cutoff=cutoff,
            configuration=PoolDirectConfiguration.model_validate(
                self.options.get('configuration')).model_dump(mode='json'),
            report_section_policy=self.options.get('report_section_policy'),
            report_scope_policy=report_scope_policy, client_request_id=client_request_id,
            run_id_factory=self.options.get('attempt_id_factory'))
        return store, admission, existing

    def run_owned(self, store, run_id, *, clock, snapshot=None, saver=None):
        """Execute an owned run, then record its outcome and release it (#1026, #1027)."""
        try:
            # Execution follows the durable admission, not the in-memory request.
            admission = store.load_admission(run_id)
            receipt = self._execute(admission, clock=clock, store=store, snapshot=snapshot, saver=saver)
        except BaseException as error:
            try:
                store.finish(run_id, error)
            except Exception:
                pass  # The derived disposition still holds; the original failure is what is raised.
            raise
        try:
            store.finish(run_id)
        except Exception:
            # The saved receipt already makes the run completed; never turn a delivered
            # report into a refusal that invites a second paid run.
            pass
        return receipt

    @staticmethod
    def _existing_run(store, run_id, state):
        if state.disposition == 'completed':
            from stock_mates.research.report_planner_led_receipt import load_planner_receipt
            # A lost acknowledgement: the verified saved report, with no new effect.
            return load_planner_receipt(store.receipt_path(run_id))
        if state.ownership == 'active':
            raise PlannerLedReportUnavailable('report_run_in_progress')
        if state.ownership == 'unconfirmed':
            # Another process may still own it; the guard holder's reconcile() resolves it (#1027).
            raise PlannerLedReportUnavailable('report_run_ownership_unconfirmed')
        if state.disposition == 'failed':
            raise PlannerLedReportUnavailable(state.code or 'report_generation_unavailable')
        if state.disposition == 'indeterminate':
            raise PlannerLedReportUnavailable('report_run_indeterminate')
        raise PlannerLedReportUnavailable('report_run_interrupted')

    def continue_run(self, run_id, *, clock=None):
        """Explicit Continue of an interrupted graph run in this process (#1027).

        Every check precedes ownership (see :meth:`prepare_continue`), so a refusal leaves
        the run as it was. Only then is the owned run resumed.
        """
        ticket = self.prepare_continue(run_id)
        try:
            if ticket.receipt is not None:
                return ticket.receipt
            return self.run_owned(ticket.store, run_id, clock=clock, snapshot=ticket.snapshot, saver=ticket.saver)
        finally:
            _retain_report_runs(ticket.store, clock)

    def prepare_continue(self, run_id):
        """Every Continue check, then ownership: a published receipt, or an owned run to resume.

        The guard, reconciliation, driver, preparation, configuration, checkpoint decoding,
        compatibility and retained references are all checked before the run is acquired;
        an untouched admitted run starts from its frozen admission.
        """
        from types import SimpleNamespace
        from stock_mates.research.report_admission import (
            ReportContinueRefused, ReportRunStore, ReportRunUnavailable, RetainedReference,
            acquire_operational_guard)
        if type(run_id) is not str or not re.fullmatch(r'[0-9a-f]{32}', run_id):
            raise ReportRunUnavailable('report_admission_invalid')
        store = ReportRunStore(self.options.get('receipt_directory'),
                               repository_root=self.options.get('repository_root'))
        # Continuing owns the directory's operational state, exactly as admitting does.
        acquire_operational_guard(store.directory)
        state = store.reconcile_run(run_id)
        admission = store.load_admission(run_id)
        if state.disposition == 'completed':
            return SimpleNamespace(store=store, receipt=self._published(store, admission),
                                   snapshot=None, saver=None)
        if state.disposition not in {'interrupted', 'admitted'} or state.ownership == 'active':
            self._existing_run(store, run_id, state)
        if admission.driver != 'langgraph':
            # Admitted by the retired Python driver (#1031): readable, never continued.
            raise ReportContinueRefused('report_continue_unsupported')
        # A prepared run continues only on the preparation it pinned, never a new one (#1029).
        reason = self.preparation_reason(state.prepared)
        if reason is not None:
            raise ReportContinueRefused(reason)
        pinned = _pinned(state.prepared) if state.prepared is not None else None
        self._check_configuration(admission)
        from stock_mates.research.report_langgraph import (
            ReportCheckpointInvalid, compatibility, open_checkpoint_saver, read_checkpoint)
        path = store.checkpoint_path(run_id)
        snapshot = saver = None
        try:
            if path.exists() or path.is_symlink():
                saver = open_checkpoint_saver(path, create=False)
                snapshot = read_checkpoint(saver, run_id)
            if snapshot is None and store.has_stage_journals(run_id):
                # With per-step durable checkpoints a paid stage implies a checkpoint.
                raise ReportContinueRefused('report_checkpoint_invalid')
            if snapshot is not None:
                values = snapshot.values
                if values.get('compatibility') != compatibility(state.prepared is not None):
                    # A retired or foreign checkpoint is refused, never migrated.
                    raise ReportContinueRefused('report_checkpoint_incompatible')
                for stage, ordinal, digest in values['references']:
                    store.load_retained_result(RetainedReference(run_id, stage, ordinal, digest))
            if pinned is not None and not self.preparation.pinned_current(pinned):
                # A newer report replaced the company's evidence; it is never mixed in.
                raise ReportContinueRefused('report_continue_evidence_changed')
            store.acquire(run_id)
        except ReportCheckpointInvalid:
            if saver is not None:
                saver.conn.close()
            raise ReportContinueRefused('report_checkpoint_invalid') from None
        except BaseException:
            if saver is not None:
                saver.conn.close()
            raise
        return SimpleNamespace(store=store, receipt=None, snapshot=snapshot, saver=saver)

    def preparation_reason(self, prepared):
        """Why a run's preparation mode bars Continue on this backend, or None (#1029)."""
        if self.preparation is not None and prepared is None:
            # Stopped during SEC preparation, or admitted before runs pinned it.
            return 'report_continue_evidence_unrecorded'
        if self.preparation is None and prepared is not None:
            return 'report_continue_configuration_changed'
        return None

    def _check_configuration(self, admission):
        from stock_mates.research.report_admission import ReportContinueRefused
        from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
        from stock_mates.research.report_notes_scope import POLICY as report_scope_policy
        current = PoolDirectConfiguration.model_validate(self.options.get('configuration')).model_dump(mode='json')
        if (current != admission.configuration
                or self.options.get('report_section_policy') != admission.report_section_policy
                or report_scope_policy != admission.report_scope_policy):
            raise ReportContinueRefused('report_continue_configuration_changed')

    @staticmethod
    def _published(store, admission):
        """A receipt published before completion: the same report, or a conflict."""
        from stock_mates.research.report_planner_led_receipt import load_planner_receipt
        try:
            receipt = load_planner_receipt(store.receipt_path(admission.run_id))
            request = receipt.record['request']
            if (request['request_id'], request['symbol'], request['requested_at']) != (
                    admission.run_id, admission.request.symbol, admission.cutoff):
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError):
            raise PlannerLedReportUnavailable('report_receipt_conflict') from None
        return receipt

    def _execute(self, admission, *, clock, store=None, snapshot=None, saver=None):
        symbol, cutoff = admission.request.symbol, admission.cutoff
        if admission.driver != 'langgraph':
            # A run admitted by the retired Python driver (#1031) never executes on the graph.
            from stock_mates.research.report_admission import ReportContinueRefused
            raise ReportContinueRefused('report_continue_unsupported')
        base = dict(self.options, attempt_id_factory=lambda: admission.run_id)
        recovery = None
        try:
            if store is not None:
                from stock_mates.research.report_langgraph import Recovery, open_checkpoint_saver
                if saver is None:
                    saver = open_checkpoint_saver(store.checkpoint_path(admission.run_id), create=True)
                recovery = Recovery(store=store, run_id=admission.run_id, saver=saver, snapshot=snapshot,
                                    preparation=self.preparation is not None)
                if snapshot is not None:
                    recovery.resume = StageResume(admission.configuration, snapshot.values.get('references', ()))
                    bindings = snapshot.values.get('bindings') or {}
                    if 'filing_inventory' in bindings:
                        # Retained once prepare completed: given back, never fetched again.
                        base['filing_inventory'] = bindings['filing_inventory']
                        recovery.inventory_retained = True
            return self._execute_bound(symbol, cutoff, clock=clock, base=base, recovery=recovery,
                                       store=store, run_id=admission.run_id)
        finally:
            if saver is not None:
                saver.conn.close()

    def _execute_bound(self, symbol, cutoff, *, clock, base, recovery, store=None, run_id=None):
        if self.preparation is None:
            return self._generate(symbol, cutoff, clock=clock, options=base, recovery=recovery)
        pin = store.state(run_id).prepared if store is not None else None
        if pin is not None:
            # Continue (#1029): the pinned preparation, reopened under its company lock with
            # no SEC request, acquisition, processing or embedding.
            from stock_mates.research.report_admission import ReportContinueRefused
            from stock_mates.research.report_preparation import ReportPreparationUnavailable
            from contextlib import ExitStack
            with ExitStack() as stack:
                try:
                    prepared = stack.enter_context(
                        self.preparation.reopen(_pinned(pin), skipped_8k=pin['skipped_8k']))
                except ReportPreparationUnavailable as error:
                    if str(error) in {'report_preparation_busy', 'report_continue_evidence_changed'}:
                        # Before any report effect: the run stays interrupted and continuable.
                        raise ReportContinueRefused(str(error)) from None
                    raise
                return self._run_prepared(symbol, cutoff, prepared, clock=clock, base=base, recovery=recovery)
        # Preparation precedes the terminal readiness checks; the company lock spans the
        # report so a concurrent preparation never replaces or removes its evidence.
        with self.preparation.lock(symbol) as cik:
            prepared = self.preparation.prepare(symbol, cutoff, cik)
            try:
                if store is not None:
                    # Pinned before any report call: Continue reopens exactly this (#1029).
                    store.record_preparation(run_id, self.preparation.pin(prepared))
                return self._run_prepared(symbol, cutoff, prepared, clock=clock, base=base, recovery=recovery)
            finally:
                prepared.close()

    def _run_prepared(self, symbol, cutoff, prepared, *, clock, base, recovery):
        adapter = None
        try:
            skipped = prepared.summary.get('skipped_8k')
            gaps = ({'policy': 'report-preparation-gaps.v1', 'skipped_8k': sorted(skipped)}
                    if skipped else None)
            options = dict(base, build_id=prepared.selection.build_id, preparation_gaps=gaps,
                           source_session_factory=prepared.source_session_factory(),
                           dense_configuration=None)
            # A run-owned adapter, closed with the run (#1028).
            adapter = self.preparation.embedding_adapter_factory(None)
            options['dense_configuration'] = prepared.dense_configuration(adapter)
            return self._generate(symbol, cutoff, clock=clock, options=options,
                                  expected_cik=prepared.selection.cik, recovery=recovery)
        finally:
            close = getattr(adapter, 'close', None)
            if close is not None:
                close()

    def _generate(self, symbol, cutoff, *, clock, options, expected_cik=None, recovery=None):
        from stock_mates.research.resolve import normalize_cik, resolve_symbol_to_cik
        from stock_mates.research.report_source_first_financial import retain_scoped_observations, verify_scoped_observations
        from stock_mates.research.report_planner_led_writer import target_financials
        from stock_mates.financials.periods import own_period_rows
        from stock_mates.storage.company_identity import CompanyIdentityRepository
        from stock_mates.storage.quarterly_fundamental import QuarterlyFundamentalRepository

        with self.session_factory() as session:
            try:
                identity = CompanyIdentityRepository(session).latest(symbol)
            except ValueError:
                identity = None
            if identity is None:
                raise PlannerLedReportUnavailable('report_company_identity_unavailable')
            resolved = resolve_symbol_to_cik(session, symbol)
            if (identity.symbol != symbol or identity.cik is None or resolved is None
                    or normalize_cik(identity.cik) != normalize_cik(resolved)
                    or expected_cik is not None and normalize_cik(identity.cik) != expected_cik):
                raise PlannerLedReportUnavailable('report_company_identity_mismatch')
            identity = identity.model_copy(update={'cik': normalize_cik(identity.cik)})
            records = retain_scoped_observations(
                QuarterlyFundamentalRepository(session).list_for_symbol(symbol),
                issuer=symbol, cik=identity.cik, cutoff=cutoff)
            rows = own_period_rows(verify_scoped_observations(records,issuer=symbol,cik=identity.cik,cutoff=cutoff))
            eligible = []
            for row in rows:
                target = {'period_start':row.period_start.isoformat(),'period_end':row.period_end.isoformat()}
                try:
                    target_financials(records,issuer=symbol,cik=identity.cik,cutoff=cutoff,target=target)
                except ValueError:
                    continue
                eligible.append(row)
            # #1129: no verified quarter is a report from filing text with the gap stated (period v5).
            latest = max(eligible,key=lambda row:(row.period_end,row.period_start,row.filed_date,row.observation_id),
                         default=None)
            target = (None if latest is None else
                      {'period_start':latest.period_start.isoformat(),'period_end':latest.period_end.isoformat()})
        from stock_mates.research.report_notes_scope import POLICY as report_scope_policy
        runner = PlannerLedReportRunner(session_factory=self.session_factory,
            report_scope_policy=report_scope_policy,
            issuer_identities={symbol:identity},cutoff=cutoff,target=target,**options)
        # A continued run is given its retained inventory instead of fetching again (#1027).
        inventory_source = (None if recovery is not None and recovery.inventory_retained
                            else self.filing_inventory_source)
        return runner.generate(symbol,filing_inventory_source=inventory_source,clock=clock,recovery=recovery)


def _pinned(pin):
    """The pinned selection, validated; a malformed pin is a corrupt run journal."""
    from stock_mates.report_preparation_store import PreparationSelectionV1
    from stock_mates.research.report_admission import ReportRunUnavailable
    try:
        skipped = pin['skipped_8k']
        if type(skipped) is not list or any(type(item) is not str for item in skipped):
            raise ValueError
        return PreparationSelectionV1.model_validate(pin['selection'])
    except (KeyError, TypeError, ValueError):
        raise ReportRunUnavailable('report_run_journal_invalid') from None


def _planner_call(*, messages, controls, client, journal_path, configuration, capacity, ordinal, resume, clock,
                  step='research', input_limit=None, capacity_code='report_planner_capacity'):
    """One reserved planner call (#1290, #1292): reservation, dispatch, one terminal event, then the planner's return
    checks (_accept_planner). No retry. ``input_limit`` bounds the request (default OTHER_STAGE_INPUT_BYTES; the
    structure stage's is its pool-sized envelope); the output reservation is the request's completion cap."""
    import os
    from pathlib import Path
    from stock_mates.llm.model_profiles import OTHER_STAGE_INPUT_BYTES
    from stock_mates.observability import safe_usage_metadata
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_planner_led_receipt import wire_request_digest
    from stock_mates.research.report_pool_direct_writer import chat_identity, configured_request_bytes, framing_tokens
    serialized=configured_request_bytes(messages,controls,configuration.planner)
    if len(serialized)>(OTHER_STAGE_INPUT_BYTES if input_limit is None else input_limit):
        raise PlannerLedReportUnavailable(capacity_code)
    model=configuration.planner.model
    reservation={'stage':'planner','step':step,'ordinal':ordinal,'outcome':'reserved','request_bytes':len(serialized),
        'configuration':configuration.model_dump(mode='json'),'capacity_admission':capacity,
        'request_digest':canonical_json_digest_v1('report-planner-request.v3',{
            'messages':[m.model_dump(mode='json') for m in messages],'controls':controls.model_dump(mode='json')}),
        'input_token_reservation':len(serialized)+framing_tokens(model),
        'output_token_reservation':controls.max_completion_tokens}
    retained=resume.retained(journal_path,'planner',reservation) if resume is not None else None
    if retained is not None:
        # A continued run's verified retained result (#1027): no dispatch, nothing appended.
        response,tier,returned=_retained_response(retained),retained['returned_service_tier'],retained['returned_model']
    else:
        # A continued run may hold the empty journal of a death between create and write.
        with Path(journal_path).open('xb' if ordinal==0 and resume is None else 'ab') as stream:
            stream.write(canonical_json_bytes_v1(reservation)+b'\n')
            stream.flush()
            os.fsync(stream.fileno())
        started=clock()
        try:
            response=client.complete(messages,controls=controls)
        except BaseException as error:
            raw_usage=getattr(error,'usage_metadata',None)
            usage=safe_usage_metadata(raw_usage) if isinstance(raw_usage,dict) else None
            attempts=getattr(error,'provider_attempt_count',None)
            known=(usage is not None and all(type(usage.get(k)) is int and usage[k]>=0
                   for k in ('prompt_tokens','completion_tokens','total_tokens'))
                   and usage['total_tokens']==usage['prompt_tokens']+usage['completion_tokens'])
            _append_report_event(journal_path,{'stage':'planner','step':step,'ordinal':ordinal,
                'outcome':'provider_exception_usage_known' if known else 'provider_exception_usage_unknown',
                'provider_attempt_count':attempts if type(attempts) is int and attempts>=0 else None,
                'usage_metadata':usage or {},'error_type':type(error).__name__,
                'latency_ms':max(0,round((clock()-started)*1000))})
            if not isinstance(error,Exception):
                raise
            raise PlannerLedReportUnavailable('report_planner_unavailable') from None
        tier,returned=getattr(client,'returned_service_tier',None),getattr(client,'returned_model',None)
        digest=wire_request_digest(chat_identity(model),messages,controls)
        _append_report_event(journal_path,{'stage':'planner','step':step,'ordinal':ordinal,'outcome':'returned_unvalidated',
            **({'wire_request_digest':digest} if digest is not None else {}),
            'returned_service_tier':tier,'returned_model':returned,
            'provider_attempt_count':response.provider_attempt_count,'provider':response.provider,
            'model':response.model,'route':response.route,'response':response.text,
            'finish_reason':response.finish_reason,'refusal':response.refusal,
            'usage_metadata':safe_usage_metadata(response.usage_metadata) or {},
            'latency_ms':max(0,round((clock()-started)*1000))})
    return _accept_planner(response,tier,returned,configuration=configuration,
                           input_reservation=reservation['input_token_reservation'],
                           output_reservation=reservation['output_token_reservation'])


def _accept_planner(response, returned_service_tier, returned_model, *, configuration, input_reservation,
                    output_reservation):
    """The planner's return checks for a dispatched or a retained reply, in one order in every stage (#1120):
    usage, then identity, then refusal, then finish, then the reply bound. Returns the reply text."""
    from stock_mates.llm.model_profiles import profile_value
    from stock_mates.research.report_pool_direct_writer import chat_identity
    model=configuration.planner.model
    usage=response.usage_metadata or {}
    inputs,outputs=usage.get('prompt_tokens'),usage.get('completion_tokens')
    if (type(inputs) is not int or type(outputs) is not int or min(inputs,outputs)<0
            or usage.get('total_tokens')!=inputs+outputs or outputs>output_reservation):
        raise PlannerLedReportUnavailable('report_planner_usage_invalid')
    if inputs>input_reservation:
        raise PlannerLedReportUnavailable('capacity_assumption_violated')
    if ((response.provider,response.model,response.route)!=chat_identity(model)
            or returned_service_tier!=configuration.planner.service_tier
            or not re.fullmatch(re.escape(model)+r'(?:-[A-Za-z0-9._-]+)?',returned_model or '')
            or response.provider_attempt_count!=1):
        raise PlannerLedReportUnavailable('report_planner_response_invalid')
    if response.refusal:
        raise PlannerLedReportUnavailable('report_planner_refused')
    if response.finish_reason!='stop':
        raise PlannerLedReportUnavailable('report_planner_response_invalid')
    if len(response.text.encode())>profile_value(model,'planner').reply_limit_bytes:
        raise PlannerLedReportUnavailable('report_planner_output_capacity')
    return response.text


def plan_report(*, request, company_context, inventory, view, client, journal_path, configuration,
                prospective_envelopes, resume=None, monotonic_now=None):
    """The research-stage planner (#1290): one call and at most one repair (report_planner.plan), after the
    prospective admission of every later envelope. Returns the plan record; an unsettled plan fails closed
    (report_research_plan_invalid)."""
    import time
    from stock_mates.research.report_planner import plan, research_request
    from stock_mates.research.report_pool_direct_writer import configured_request_bytes, pool_preflight
    clock=monotonic_now or time.monotonic
    serialized=configured_request_bytes(*research_request(request,company_context,view,configuration),
                                        configuration.planner)
    capacity=pool_preflight(planner_request_bytes=len(serialized),configuration=configuration,**prospective_envelopes)

    def reply(messages,controls,ordinal):
        return _planner_call(messages=messages,controls=controls,client=client,journal_path=journal_path,
                             configuration=configuration,capacity=capacity,ordinal=ordinal,resume=resume,clock=clock)
    try:
        return plan('research',{'request':request,'company_context':company_context,'inventory':inventory,
                                'view':view,'configuration':configuration,'reply':reply})
    except ValueError as error:
        # Only the planner's own refusal is renamed; a call's or a continued run's refusal passes unchanged.
        if type(error) is not ValueError or str(error) != 'report_plan_invalid':
            raise
        # Its own code, beside the structure stage's report_structure_plan_invalid, so a run names the failing stage.
        raise PlannerLedReportUnavailable('report_research_plan_invalid') from None


def _need_variants(objective, symbol):
    try:
        return build_query_variants(objective, symbol=symbol)
    except ValueError:
        return ()


def retrieve_report_needs(*, root, symbol, specs, request_digest, index_repository, dense_configuration=None,
                          journal=None, resume=None):
    """Rank each pick need (#1269, #1290) with today's hybrid inside its own scope: lexical variants and the dense
    objective over a child binding of that scope, fused per need. A need keeps its top PICK_ROWS, falling back to its
    scope's order. One embedding call carries every need's query; with a dense configuration, dense unavailability refuses
    the report (v3, #1394; with none every need ranks lexically), and integrity failures stay errors."""
    from stock_mates.research.report_planner_led import NEED_RETRIEVAL_POLICY, need_rows
    from stock_mates.research.report_admission import ReportContinueRefused
    root_ids = [c.chunk_id for c in root.candidates]
    candidates = {c.chunk_id: c for c in root.candidates}
    children, out, lexical = {}, {}, {}
    for spec in specs:
        scope = tuple(spec['scope'])
        if not set(scope) <= set(root_ids) or len(set(scope)) != len(scope):
            raise ValueError('need_candidate_outside_scope')
        if not scope:
            continue
        key = frozenset(scope)
        if key not in children:
            chosen = tuple(c for k, c in candidates.items() if k in key)
            snapshots = {c.snapshot_id for c in chosen}
            children[key] = build_child_resolved_corpus_binding_v1(root=root, candidates=chosen,
                documents=tuple(d for d in root.documents if d.snapshot_id in snapshots))
        child = children[key]
        queries = _need_variants(spec['objective'], symbol)
        rankings = tuple(tuple(c.chunk_id for c in index_repository.retrieve_verified(
            build_id=root.build_id, query=DocumentRetrievalQuery(query_text=text, result_limit=10),
            mode='context_and_body', eligible_chunk_ids=scope)) for text in queries)
        variants = {'queries': list(queries), 'rankings': [list(r) for r in rankings]}
        lexical[spec['id']] = _component(strategy='existing-variant-rrf-k60.v1', scope=child.binding_digest,
            ranking=fuse_product_rankings(rankings) if rankings else (),
            lineage={'objective': spec['objective'], 'scope_digest': child.binding_digest, 'variants': variants})
        out[spec['id']] = {'binding_digest': child.binding_digest, 'lexical_variants': variants}
    records = []
    dense, code, index_digest, lineage = None, 'dense_index_unavailable', None, {}
    ranked = [s for s in specs if s['id'] in out]
    if ranked:
        _build, chunks, _routes = index_repository.load(root.build_id)
        selection = resolve_product_dense_selection(dense_selection=None, dense_product_configuration=dense_configuration,
                                                    subject_id=root.subject_id, root=root, chunks=chunks)
        retention_failure = None
        def retain(event):
            nonlocal retention_failure
            try:
                _append_report_event(journal, event)
            except BaseException as failure:
                retention_failure = failure
                raise
        if selection is not None and selection.index is not None:
            from stock_mates.retrieval.dense_contracts import dense_query
            profile = selection.index.manifest.profile
            if selection.embedding_adapter.profile != profile:
                from stock_mates.retrieval.dense_contracts import refuse_model_mismatch
                refuse_model_mismatch('report_embedding_binding_invalid', built=profile,
                                      selected=selection.embedding_adapter.profile, log=logger)
            try:
                chunk_map = {c.chunk_id: c for c in chunks}
                index_digest = selection.index.manifest.index_digest
                queries = tuple(dense_query(profile=profile, request_digest=request_digest,
                    binding_digest=out[s['id']]['binding_digest'], need_id=s['id'], objective=s['objective'])
                    for s in ranked)
                if journal is None:
                    vectors = selection.embedding_adapter.embed_queries(queries, accounting_sink=records.append)
                else:
                    vectors = _retained_embedding(selection.embedding_adapter, queries, records.append, records,
                        retain, dense_configuration, journal=journal, resume=resume, stage='need_embedding')
                if len(vectors) != len(queries):
                    raise DenseUnavailable('dense_query_count_mismatch')
                dense = {}
                for spec, query, vector in zip(ranked, queries, vectors, strict=True):
                    vector.verify(query)
                    child = children[frozenset(spec['scope'])]
                    rendered = {c.chunk_id: digest('dense-document-input.v1', render_document(
                        chunk_map[c.chunk_id].context, chunk_map[c.chunk_id].body)) for c in child.candidates}
                    rankings, _top, _scores = selection.index.search_with_scores(
                        (query,), (vector,), child, root=root, rendered_digests=rendered)
                    lineage[spec['id']] = {'query': query.model_dump(mode='json'), 'vector_digest': vector.vector_digest,
                                           'index_digest': index_digest, 'ranking': list(rankings[0])}
                    dense[spec['id']] = _component(strategy='dense-objective-cosine-rrf60.v1',
                        scope=child.binding_digest, ranking=lineage[spec['id']]['ranking'], lineage=lineage[spec['id']])
                code = None
            except ReportContinueRefused:
                raise
            except DenseUnavailable as error:
                if retention_failure is not None:
                    raise
                dense, lineage, code = None, {}, error.code
            except (ValueError, KeyError, TypeError, AttributeError):
                if retention_failure is not None:
                    raise
                dense, lineage, code = None, {}, 'dense_query_identity_mismatch'
        elif selection is not None:
            code = selection.unavailable_code
    needs = {}
    for spec in specs:
        if spec['id'] not in out:
            needs[spec['id']] = {'objective': spec['objective'], 'scope': [], 'ids': []}
            continue
        fused = _fused_or_refused(fuse_topic_rankings(
            lexical={spec['id']: lexical[spec['id']].model_dump(mode='json')},
            dense={spec['id']: dense[spec['id']].model_dump(mode='json')} if dense is not None else None,
            eligible_ids=tuple(spec['scope']), unavailable_code=code or 'dense_index_unavailable'), dense_configuration)
        needs[spec['id']] = {'objective': spec['objective'], 'scope': list(spec['scope']),
            **out[spec['id']], 'components': fused['components'], 'mode': fused['mode'],
            'dense_lineage': lineage.get(spec['id']), 'fused': fused['rankings'][spec['id']],
            'ids': need_rows(fused['rankings'][spec['id']], spec['scope'])}
    return {'policy': NEED_RETRIEVAL_POLICY, 'symbol': symbol, 'request_digest': request_digest,
            'index_digest': index_digest, 'unavailable_code': code if ranked else None, 'needs': needs,
            'embedding_accounting': [r.model_dump(mode='json') for r in records]}
