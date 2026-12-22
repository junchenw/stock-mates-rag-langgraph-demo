"""Background execution of native report runs: two at once, no queue (#1028).

Start and Continue commit everything that decides a run (idempotency, capacity, the
durable #1026 admission or the #1027 Continue checks and ownership) in the request,
under one lock, and only then hand the owned run to a worker. A third distinct run is
refused before any effect. A slot is held until its worker thread, and with it every
dependent graph, executor and provider call, has exited, even after the run's visible
outcome is terminal. Slots equal workers and a task is submitted only while holding a
slot, so the executor's internal queue never holds a product request.

Status is derived from the admission records and stage journals alone: it never opens
a checkpoint, schedules work or continues a run. Progress times (start, each step's first
observation, the worker's exit) are observed in memory by this process only (#1347): a
restart loses them, while the reached stage and the cost so far come from the journals.

This module imports no runtime, provider or LangGraph code at import time.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from stock_mates.research.canonical import format_canonical_utc_timestamp_v1

from stock_mates.research.report_admission import (
    ReportContinueRefused, ReportRunStore, ReportRunUnavailable, TERMINAL_DISPOSITIONS, run_id_for)

ACTIVE_LIMIT = 2
LISTED_RUNS = 5
OBSERVE_SECONDS = 1.0  # how often the observer reads the active runs' stage journals
OBSERVED_KEPT = 16     # settled runs whose observed times are kept in memory
_RUN_ID = re.compile(r'[0-9a-f]{32}')
STAGES = {None: 'preparing', 'planner': 'planning', 'embedding': 'retrieving',
          'need_embedding': 'retrieving', 'structure': 'planning_sections', 'writer': 'writing'}

# Refusal codes shown to the browser; anything else is report_generation_unavailable.
REPORT_CODES = frozenset({
    'annual_anchor_unavailable', 'annual_sections_unavailable',
    'scoped_issuer_identity_unavailable', 'scoped_source_unavailable',
    'scoped_source_build_invalid', 'scoped_source_build_incomplete',
    'source_identity_mismatch', 'scoped_source_empty', 'scoped_source_duplicate',
    'topic_candidate_duplicate',
    'report_company_identity_unavailable', 'report_company_identity_mismatch',
    'pool_exceeds_writer_capacity',
    'report_planner_capacity', 'report_writer_capacity', 'report_receipt_capacity',
    'report_planner_unavailable', 'report_planner_response_invalid',
    'report_writer_unavailable', 'report_writer_response_invalid',
    'report_writer_truncated', 'writer_numeric_invalid', 'writer_schema_invalid',
    'report_research_plan_invalid', 'report_structure_plan_invalid', 'report_structure_plan_capacity',
    'report_context_capacity',
    # #1394 dense retrieval failed after planning; there is no lexical-only fallback.
    'report_dense_retrieval_unavailable',
    # #1120 named model refusals, on either chat backend.
    'report_planner_refused', 'report_writer_refused',
    'writer_safety_invalid', 'writer_citation_invalid', 'writer_topic_invalid',
    # #1013 preparation refusals, all before any report model call.
    'report_sec_unavailable', 'report_freshness_uncertain', 'report_acquisition_failed',
    # #1140 named stage-0 refusals.
    'report_filing_inventory_capacity', 'report_annual_filing_not_listed',
    'report_preparation_failed', 'report_preparation_incomplete', 'report_preparation_busy',
    # #1026 admission and run-state refusals, all before any effect of the refused request.
    'report_run_in_progress', 'report_run_indeterminate', 'report_run_interrupted',
    'report_run_ownership_unconfirmed', 'report_request_conflict', 'report_admission_invalid',
    'report_run_journal_invalid', 'report_run_journal_capacity',
    # #1028 background Start and Continue refusals.
    'report_capacity_full', 'report_run_company_active', 'report_backend_stopping',
    'report_run_not_found', 'report_client_request_id_invalid',
    # #1027 Continue refusals, all before ownership.
    'report_continue_unsupported',
    # #1029 Continue of prepared runs, which reopens only the pinned preparation.
    'report_continue_evidence_unrecorded', 'report_continue_evidence_changed',
    'report_checkpoint_invalid', 'report_checkpoint_incompatible',
    'report_continue_configuration_changed', 'report_continue_binding_changed',
    'report_retained_result_invalid', 'report_run_state_conflict', 'report_receipt_conflict',
    # #1121 embedding backend refusals, all before any report model call.
    'report_embedding_binding_invalid', 'dense_local_configuration_invalid', 'dense_local_server_unavailable',
    'dense_local_model_mismatch', 'dense_local_dimensions_mismatch', 'dense_local_context_too_small',
    'dense_local_tokenizer_mismatch', 'dense_local_pooling_mismatch', 'dense_local_pin_invalid', 'dense_local_batch_too_small',
})


logger = logging.getLogger(__name__)
_UNSET = object()


def report_code(error_or_code) -> str:
    code = str(error_or_code)
    return code if code in REPORT_CODES else 'report_generation_unavailable'


class ReportRuns:
    """At most two background runs of one ProductPlannerLedReports, in this process."""

    def __init__(self, product, *, clock=None):
        self.product = product
        self.clock = clock
        self._executor = ThreadPoolExecutor(max_workers=ACTIVE_LIMIT, thread_name_prefix='report-run')
        self._admitting = threading.Lock()      # the whole Start/Continue decision
        self._slots_changed = threading.Condition()  # guards slots, futures, accepting
        self._slots: dict[str, str] = {}        # run_id -> symbol, until its worker exits
        self._futures = {}
        self._accepting = True
        self._refused: dict[str, str] = {}      # a Continue refusal, remembered in this process
        self._index = None                      # run_id -> (symbol, cutoff), loaded once
        self._index_lock = threading.Lock()     # never the Start/Continue lock: polls never stall
        self._conversations: dict[str, str] = {}
        self._store = None
        # #1347: run_id -> {started_at, stages: [(stage, writer attempts, first seen)], settled_at}
        self._observed: dict[str, dict] = {}
        self._observed_lock = threading.Lock()
        self._observer = None
        self._stopping = threading.Event()

    # Store and index ---------------------------------------------------------------------

    def store(self):
        if self._store is None:
            self._store = ReportRunStore(self.product.options.get('receipt_directory'),
                                         repository_root=self.product.options.get('repository_root'))
        return self._store

    def _runs_index(self):
        with self._index_lock:
            if self._index is None:
                self._index = {a.run_id: (a.request.symbol, a.cutoff) for a in self.store().admissions()}
            return dict(self._index)

    def _indexed(self, admission):
        self._runs_index()
        with self._index_lock:
            self._index[admission.run_id] = (admission.request.symbol, admission.cutoff)

    # Start and Continue ------------------------------------------------------------------

    def start(self, symbol, request_id, *, clock=None):
        """Admit and dispatch one run, or return the run this request ID already names."""
        symbol = symbol.strip().upper()
        run_id = run_id_for(request_id)
        with self._admitting:
            store = self.store()
            if store.has_admission(run_id):
                admission = store.load_admission(run_id)
                if admission.client_request_id != request_id or admission.request.symbol != symbol:
                    raise ReportRunUnavailable('report_request_conflict')
                return self.view(run_id)
            self._reserve(run_id, symbol)
            previous = _UNSET
            try:
                _, admission, existing = self.product.admit(symbol, clock=clock or self.clock,
                                                            client_request_id=request_id)
                if existing is not None:
                    self._release(run_id)
                    return self.view(run_id)
                # Before dispatch: an observation by the worker's first step is never erased.
                previous = self._begin(run_id, STAGES[None], 0)
                self._submit(store, run_id, clock=clock or self.clock)
            except BaseException:
                if previous is not _UNSET:
                    self._restore(run_id, previous)
                self._release(run_id)
                raise
            try:
                self._indexed(admission)  # after submit: a listing failure never orphans an owned run
            except OSError:
                pass
        return self.view(run_id)

    def continue_(self, run_id, *, clock=None):
        """Continue an interrupted run after every check; an active run is returned as it is."""
        if type(run_id) is not str or not _RUN_ID.fullmatch(run_id):
            raise LookupError('report_run_not_found')
        with self._admitting:
            store = self.store()
            if not store.has_admission(run_id):
                raise LookupError('report_run_not_found')
            with self._slots_changed:
                if run_id in self._slots:
                    return self.view(run_id)
            symbol = store.load_admission(run_id).request.symbol
            self._reserve(run_id, symbol)
            previous = _UNSET
            try:
                # Read before prepare_continue acquires the run: a failed read leaves nothing owned.
                stage, attempts = store.progress(run_id)
                try:
                    ticket = self.product.prepare_continue(run_id)
                except ReportContinueRefused as error:
                    self._refused[run_id] = str(error)
                    raise
                if ticket.receipt is not None:
                    self._release(run_id)
                    return self.view(run_id)
                self._refused.pop(run_id, None)
                previous = self._begin(run_id, STAGES[stage], attempts)
                self._submit(store, run_id, clock=clock or self.clock, snapshot=ticket.snapshot,
                             saver=ticket.saver)
            except BaseException:
                if previous is not _UNSET:
                    self._restore(run_id, previous)
                self._release(run_id)
                raise
        return self.view(run_id)

    def _reserve(self, run_id, symbol):
        with self._slots_changed:
            if not self._accepting:
                raise ReportRunUnavailable('report_backend_stopping')
            if symbol in self._slots.values():
                raise ReportRunUnavailable('report_run_company_active')
            if len(self._slots) >= ACTIVE_LIMIT:
                raise ReportRunUnavailable('report_capacity_full')
            self._slots[run_id] = symbol

    def _release(self, run_id):
        with self._slots_changed:
            self._slots.pop(run_id, None)
            self._slots_changed.notify_all()

    def _submit(self, store, run_id, *, clock, snapshot=None, saver=None):
        """Hand an owned run to a worker; a failed submission is a confirmed pre-start failure."""
        try:
            future = self._executor.submit(self._work, store, run_id, clock, snapshot, saver)
        except BaseException:
            if saver is not None:
                saver.conn.close()
            store.finish(run_id, ReportRunUnavailable('report_backend_stopping'))
            raise
        with self._slots_changed:
            self._futures[run_id] = future
        self._ensure_observer()

    def _work(self, store, run_id, clock, snapshot, saver):
        try:
            return self.product.run_owned(store, run_id, clock=clock, snapshot=snapshot, saver=saver)
        except ReportContinueRefused as error:
            # Refused in the worker before any report effect (#1029): the run stays interrupted.
            # A changed selection is remembered as the reason; a busy company lock is transient.
            if str(error) != 'report_preparation_busy':
                self._refused[run_id] = str(error)
            raise
        finally:
            try:
                self._settle(run_id)  # before the slot is released, so it never waits for a poll
            except Exception:
                logger.warning('report_run_observe_failed')  # never keeps the slot held
            # Last: the run, its sessions, checkpoint and every dependent call have exited.
            self._release(run_id)
            try:
                with self._slots_changed:
                    active = tuple(self._slots)
                removed = store.apply_retention(clock(), active, listed=LISTED_RUNS)
            except Exception:
                logger.warning('report_run_retention_failed')
            else:
                self._forget_runs(removed)
            self._warm_receipt(store, run_id)

    def _warm_receipt(self, store, run_id):
        """Open a finished run's receipt once here, so "Read now" does not wait on its first open checks (#1404).

        The open checks are remembered per receipt file in this process; a failure is left for the real open to report.
        """
        try:
            if self._conversation(store, run_id) is not None:
                from stock_mates.research.report_planner_led_receipt import open_planner_receipt
                open_planner_receipt(store.receipt_path(run_id))
        except Exception:
            logger.warning('report_run_receipt_warm_failed')

    def _forget_runs(self, run_ids):
        """Drop admissions retention removed, so the company page stops listing them."""
        with self._index_lock:
            if not self._index:
                return
            for run_id in run_ids:
                self._index.pop(run_id, None)
        with self._observed_lock:
            for run_id in run_ids:
                self._observed.pop(run_id, None)

    def wait(self, run_id, timeout=None):
        """For in-process consumers: the worker's receipt, re-raising whatever it raised.

        Returns None when this process never dispatched the run.
        """
        with self._slots_changed:
            future = self._futures.get(run_id)
        return None if future is None else future.result(timeout)

    def shutdown(self):
        """Stop admission, drain every worker, and only then return (#1028)."""
        with self._admitting:
            with self._slots_changed:
                self._accepting = False
        with self._slots_changed:
            while self._slots:
                self._slots_changed.wait()
        self._stopping.set()
        with self._observed_lock:
            observer = self._observer
        if observer is not None:
            observer.join(5)
        self._executor.shutdown(wait=True)

    # Observed progress (#1347) -----------------------------------------------------------

    def _now(self):
        now = (self.clock or (lambda: datetime.now(timezone.utc)))()
        if now.tzinfo is None:  # the Workbench clock historically returns naive UTC
            now = now.replace(tzinfo=timezone.utc)
        return format_canonical_utc_timestamp_v1(now)

    def _begin(self, run_id, stage, attempts):
        """A fresh observation for a run about to be dispatched; returns the one it replaces."""
        now = self._now()
        with self._observed_lock:
            previous = self._observed.pop(run_id, None)  # re-inserted last: eviction is by settle order
            self._observed[run_id] = {'started_at': now, 'stages': [(stage, attempts, now)], 'settled_at': None}
        return previous

    def _restore(self, run_id, previous):
        with self._observed_lock:
            if previous is None:
                self._observed.pop(run_id, None)
            else:
                self._observed[run_id] = previous

    def _observe(self, run_id, stage, attempts):
        """Record the first sight of a new step of a run this process dispatched."""
        with self._observed_lock:
            entry = self._observed.get(run_id)
            if entry is None or entry['settled_at'] is not None:
                return
            if entry['stages'][-1][:2] != (stage, attempts):
                entry['stages'].append((stage, attempts, self._now()))

    def _observe_progress(self, run_id):
        try:
            stage, attempts = self.store().progress(run_id)
            self._observe(run_id, STAGES[stage], attempts)
        except Exception:
            # A journal being appended, or any other read failure: the next tick reads again.
            logger.warning('report_run_observe_failed')

    def _settle(self, run_id):
        """The worker exits: take the last step it reached, then its time; keep memory bounded."""
        self._observe_progress(run_id)
        now = self._now()
        with self._observed_lock:
            entry = self._observed.get(run_id)
            if entry is None:
                return
            entry['settled_at'] = now
            settled = [r for r, e in self._observed.items() if e['settled_at'] is not None]
            for old in settled[:-OBSERVED_KEPT]:  # dicts keep insertion order: oldest first
                del self._observed[old]

    def _ensure_observer(self):
        with self._observed_lock:
            if self._observer is None and not self._stopping.is_set():
                self._observer = threading.Thread(target=self._observe_loop, name='report-run-observer',
                                                  daemon=True)
                self._observer.start()

    def _observe_loop(self):
        """Read each dispatched active run's furthest step, even while no page is polling."""
        while not self._stopping.wait(OBSERVE_SECONDS):
            with self._slots_changed:
                active = tuple(self._slots)
            with self._observed_lock:
                active = tuple(r for r in active if r in self._observed)
            for run_id in active:
                self._observe_progress(run_id)

    def _stored_times(self, store, run_id):
        """A completed run this process did not watch (before a restart): when its admission and its receipt were
        written. Steps stay unknown. Lets the page estimate from past runs (#1404); a continued run reads long."""
        try:
            admitted = (store.runs / f'{run_id}.admission.json').stat().st_mtime
            settled = store.receipt_path(run_id).stat().st_mtime
        except OSError:
            return None
        if settled < admitted:
            return None
        stamp = lambda seconds: format_canonical_utc_timestamp_v1(datetime.fromtimestamp(seconds, timezone.utc))
        return {'started_at': stamp(admitted), 'observed_stages': [], 'settled_at': stamp(settled)}

    def _observed_view(self, run_id, stored=None):
        with self._observed_lock:
            entry = self._observed.get(run_id)
            if entry is None:
                times = stored is not None and self._stored_times(stored, run_id)
                return times or {'started_at': None, 'observed_stages': [], 'settled_at': None}
            return {'started_at': entry['started_at'], 'settled_at': entry['settled_at'],
                    'observed_stages': [{'stage': s, 'writer_attempt': a, 'started_at': t}
                                        for s, a, t in entry['stages']]}

    def _usage(self, store, run_id):
        """Language-model tokens so far (#1383): known input and output, and the recorded bounds of attempts whose
        usage is unknown (held). All null when unread, unreadable or a bound is missing."""
        unknown = {'input_tokens': None, 'output_tokens': None, 'held_tokens': None}
        try:
            totals = store.accounting(run_id)
        except (ValueError, OSError):  # ReportRunUnavailable included: a journal being appended
            return unknown
        if totals['reserved_tokens'] is None:  # a reservation without recorded bounds (#1299)
            return unknown
        return {'input_tokens': totals['llm_input_tokens'], 'output_tokens': totals['output_tokens'],
                'held_tokens': totals['reserved_tokens']}

    # Status ------------------------------------------------------------------------------

    def active_count(self):
        with self._slots_changed:
            return len(self._slots)

    def view(self, run_id, *, usage=True) -> dict:
        """Source-free, checkpoint-free status of one admitted run; ``usage`` reads its accounting."""
        store = self.store()
        if type(run_id) is not str or not _RUN_ID.fullmatch(run_id) or not store.has_admission(run_id):
            raise LookupError('report_run_not_found')
        admission = store.load_admission(run_id)
        with self._slots_changed:
            running = run_id in self._slots
        state = store.state(run_id)
        stage, attempts = store.progress(run_id)
        # A live owner's open reservation is derived indeterminate; only a recorded outcome
        # or a released owner makes it so (#1089). Continue and accounting read the store.
        live = (running and state.ownership == 'active' and not state.recorded
                and state.disposition == 'indeterminate')
        terminal = state.disposition in TERMINAL_DISPOSITIONS and not live
        status = ('running' if running and not terminal else
                  'interrupted' if state.disposition == 'admitted' else state.disposition)
        failure = report_code(state.code or 'report_generation_unavailable') if status == 'failed' else None
        available, reason = self._continuable(admission, state, status)
        if status == 'running':
            self._observe(run_id, STAGES[stage], attempts)
        tokens = (self._usage(store, run_id) if usage else
                  {'input_tokens': None, 'output_tokens': None, 'held_tokens': None})
        return {'run_id': run_id, 'symbol': admission.request.symbol, 'cutoff': admission.cutoff,
                'status': status, 'active': running, 'stage': None if terminal else STAGES[stage],
                'writer_attempts': attempts, 'failure_code': failure,
                'conversation_id': self._conversation(store, run_id) if status == 'completed' else None,
                'continue_available': available, 'continue_reason': reason,
                **self._observed_view(run_id, stored=store if status == 'completed' else None),
                'reached_stage': STAGES[stage], **tokens}

    def _continuable(self, admission, state, status):
        """Cheap availability; the full checkpoint checks are Continue's own (#1027)."""
        if status in {'running', 'completed'}:
            return False, None
        if status == 'failed':
            return False, 'report_run_failed'
        if status == 'indeterminate':
            return False, 'report_run_indeterminate'
        if state.ownership == 'unconfirmed':
            return False, 'report_run_ownership_unconfirmed'
        if state.ownership == 'active':
            # Owned in this process outside the background service (the synchronous API).
            return False, 'report_run_in_progress'
        if admission.driver != 'langgraph':
            # Admitted by the retired Python driver (#1031): readable, never continued.
            return False, 'report_continue_unsupported'
        # The pinned preparation is read with the run state, never from the checkpoint (#1029).
        reason = self.product.preparation_reason(state.prepared)
        if reason is not None:
            return False, reason
        try:
            self.product._check_configuration(admission)
        except ReportContinueRefused as error:
            return False, str(error)
        if admission.run_id in self._refused:
            return False, self._refused[admission.run_id]
        return True, None

    def _conversation(self, store, run_id):
        if run_id not in self._conversations:
            try:
                raw = json.loads(store.receipt_path(run_id).read_bytes())
                conversation = raw['record']['saved_report']['conversation_id']
            except (OSError, ValueError, TypeError, KeyError):
                return None
            if type(conversation) is not str or not re.fullmatch(r'[0-9a-f]{64}', conversation):
                return None
            self._conversations[run_id] = conversation
        return self._conversations[run_id]

    def list_company(self, symbol, limit=LISTED_RUNS) -> list[dict]:
        """The company's latest runs, newest first, from the in-memory admission index.

        Only the newest readable run is costed: accounting re-reads every stage journal.
        """
        symbol = symbol.strip().upper()
        index = self._runs_index()
        chosen = sorted(((cutoff, run_id) for run_id, (s, cutoff) in index.items() if s == symbol),
                        reverse=True)[:limit]
        views = []
        for _, run_id in chosen:
            try:
                views.append(self.view(run_id, usage=not views))
            except (ReportRunUnavailable, LookupError, OSError):
                continue
        return views
