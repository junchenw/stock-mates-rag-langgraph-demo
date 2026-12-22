"""Durable admission, ownership and outcome records for native report runs (#1026).

Every native product report is admitted once, before preparation, identity checks or
any provider call. The record lives beside the saved receipts under ``runs/``:

- ``<run_id>.admission.json`` is written create-only; with a client request ID its
  run ID is derived from that ID, so this one file commits idempotency;
- ``<run_id>.run.jsonl`` is the append-only history of owner_acquired, at most one
  outcome, owner_released and late_settlement events, plus at most one ``prepared``
  event pinning the #1013 preparation a run used (#1029), which Continue reopens.

Disposition (what happened to the run) and ownership (whether a worker may still
hold it) are derived separately. The stage journals beside the receipt, which hold
the reservations and in-band results of every paid call, are read here but never
written. Nothing here schedules work, continues a run or publishes a report.

One process at a time owns a receipt directory's operational state (#1027): an exclusive
non-blocking ``flock`` on ``runs/.backend.lock``, taken by Workbench startup and by the
first admission in any process, held until the process exits. Only its holder
reconciles owners that exited without releasing, or continues a run.

The module is source-free: it imports no runtime, provider or LangGraph code.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import secrets
import stat
import struct
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stock_mates import file_lock
from stock_mates.research.canonical import (
    canonical_json_bytes_v1,
    canonical_json_digest_v1,
    load_canonical_json_v1,
    parse_canonical_utc_timestamp_v1,
)
from stock_mates.retrieval.artifact_publication import fsync_directory, is_link, link_file

SCHEMA = 'report-admission.v1'
KIND = 'native_report.generate'
RUNS = 'runs'
JOURNAL_LIMIT = 1024 * 1024
TERMINAL_OUTCOMES = frozenset({
    'returned_unvalidated', 'provider_exception_usage_known', 'provider_exception_usage_unknown'})
TERMINAL_DISPOSITIONS = frozenset({'completed', 'failed', 'indeterminate'})
# Stage journals sit beside the receipt as <run_id>.json<suffix>.
# #1269: the pick needs' retrieval queries' one embedding call; #1290: one planner journal (call and repair).
STAGE_JOURNALS = {'planner': '.planner.jsonl', 'embedding': '.embedding.jsonl',
                  'need_embedding': '.needs.jsonl', 'writer': '.writer.jsonl'}
# Run progress: the furthest step begun; the planner journal holds the research and structure steps (#1292).
PROGRESS_ORDER = ('planner', 'embedding', 'need_embedding', 'structure', 'writer')
EMBEDDING_STAGES = frozenset({'embedding', 'need_embedding'})
_RUN_ID = re.compile(r'[0-9a-f]{32}')
_CLIENT_REQUEST_ID = re.compile(r'[A-Za-z0-9._~-]{1,128}')
_CODE = re.compile(r'[a-z][a-z0-9_]{2,63}')

# One token per process. Live ownership is the in-memory active set; the journal is history.
_OWNER = secrets.token_hex(16)
_ACTIVE: set[tuple[str, str]] = set()
_LOCK = threading.Lock()
# Receipt directory -> the open lock file descriptor this process holds (#1027).
_GUARDS: dict[str, int] = {}
GUARD_FILE = '.backend.lock'
CHECKPOINT_SUFFIX = '.checkpoint.sqlite'
# Operational names retention may remove. Anything else under the receipt directory stays.
_RUN_FILE = re.compile(
    r'^(?P<id>[0-9a-f]{32})\.(?P<kind>checkpoint\.sqlite-wal|checkpoint\.sqlite-shm|'
    r'checkpoint\.sqlite|admission\.json|run\.jsonl)$')
_STAGE_FILE = re.compile(
    r'^(?P<id>[0-9a-f]{32})\.json(?P<suffix>\.planner\.jsonl|\.embedding\.jsonl|'
    r'\.needs\.jsonl|\.writer\.jsonl)$')
_RUN_KIND = {'admission.json': 'admission', 'run.jsonl': 'journal',
             'checkpoint.sqlite': 'checkpoint', 'checkpoint.sqlite-wal': 'wal',
             'checkpoint.sqlite-shm': 'shm'}
_STAGE_KIND = {suffix: stage for stage, suffix in STAGE_JOURNALS.items()}
_SMALL_KINDS = frozenset({'admission', 'journal'})
# Same page as ReportRuns.list_company. Callers pass that constant; this is the default.
_LISTED_RUNS = 5


class ReportRunUnavailable(ValueError):
    """Sanitized refusal of an admission or run-state operation."""


class ReportContinueRefused(ReportRunUnavailable):
    """A Continue refusal: it records no outcome, so the run stays interrupted (#1027)."""


class ReportBackendBusy(RuntimeError):
    """Another process owns this receipt directory's operational state (#1027).

    Deliberately not a ValueError/OSError, so no startup fallback turns it into a
    generation-off backend.
    """


def acquire_operational_guard(receipt_directory):
    """Hold the exclusive operational-state lock for the rest of this process; idempotent."""
    key = str(Path(receipt_directory).resolve())
    with _LOCK:
        if key in _GUARDS:
            return
        runs = Path(key) / RUNS
        if runs.is_symlink():
            raise ReportRunUnavailable('planner_receipt_destination_invalid')
        runs.mkdir(mode=0o700, exist_ok=True)
        fd = file_lock.open_nofollow(runs / GUARD_FILE, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            file_lock.lock(fd, blocking=False)
        except BlockingIOError:
            os.close(fd)
            raise ReportBackendBusy('report_backend_already_running') from None
        except BaseException:
            os.close(fd)
            raise
        _GUARDS[key] = fd


def guard_held(receipt_directory) -> bool:
    return str(Path(receipt_directory).resolve()) in _GUARDS


def release_operational_guard(receipt_directory, *, force=False):
    """Release this process's guard, unless one of its runs is still live (the OS releases it at exit)."""
    key = str(Path(receipt_directory).resolve())
    with _LOCK:
        if not force and any(directory == key for directory, _ in _ACTIVE):
            return
        fd = _GUARDS.pop(key, None)
    if fd is not None:
        try:
            file_lock.unlock(fd)  # Windows may release a closed handle's lock late
        finally:
            os.close(fd)


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    kind: Literal['native_report.generate']
    symbol: str = Field(pattern=r'^[A-Z0-9.\-]{1,16}$')


class ReportAdmission(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    schema_version: Literal['report-admission.v1']
    run_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    client_request_id: str | None = Field(default=..., pattern=r'^[A-Za-z0-9._~-]{1,128}$')
    request: ReportRequest
    request_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    cutoff: str
    # Required with no default, fixed at admission. New runs record 'langgraph'; 'python' stays
    # readable for runs admitted before the Python driver was retired (#1031), which never execute.
    # Reconsider once the owner disposes of those historical runs.
    driver: Literal['python', 'langgraph']
    configuration: dict
    # Validated by the runner, which refuses any but the supported policies before a call.
    report_section_policy: str | None
    report_scope_policy: str


@dataclass(frozen=True)
class RunState:
    disposition: str          # completed | failed | indeterminate | interrupted | admitted
    ownership: str            # active | released | unconfirmed | none
    code: str | None = None
    unsettled: tuple[tuple[str, int], ...] = ()
    prepared: dict | None = None   # the pinned #1013 preparation (#1029), or None
    recorded: bool = False         # an outcome event is journaled (not merely derived) (#1089)


@dataclass(frozen=True)
class RetainedReference:
    run_id: str
    stage: str
    ordinal: int
    result_digest: str


def request_digest(symbol: str) -> str:
    """The idempotency identity: kind and symbol. Cutoff, driver and configuration are excluded."""
    return canonical_json_digest_v1('report-admission-request.v1', {'kind': KIND, 'symbol': symbol})


def run_id_for(client_request_id: str) -> str:
    if type(client_request_id) is not str or not _CLIENT_REQUEST_ID.fullmatch(client_request_id):
        raise ReportRunUnavailable('report_client_request_id_invalid')
    return hashlib.sha256(b'report-run-id.v1\0' + client_request_id.encode()).hexdigest()[:32]


def result_digest(event: dict) -> str:
    return canonical_json_digest_v1('report-retained-result.v1', event)


def failure_code(error: BaseException) -> str:
    code = str(error)
    return code if _CODE.fullmatch(code) else 'report_generation_unavailable'


def _failure_detail(error: BaseException):
    """The structure stage's failure detail (#1322), only beside its own code: codes, never model or evidence text."""
    detail = getattr(error, 'detail', None)
    if failure_code(error) != 'report_structure_plan_invalid' or not isinstance(detail, dict):
        return None
    return detail


class ReportRunStore:
    """Admission, ownership, disposition, retained results, late settlement and accounting."""

    def __init__(self, receipt_directory, *, repository_root, create=True):
        if receipt_directory is None:
            raise ReportRunUnavailable('planner_receipt_destination_invalid')
        directory = Path(receipt_directory)
        repository = Path(repository_root).resolve(strict=True)
        # The same destination check as the runner, made before the first runs/ write.
        if (not directory.is_absolute() or is_link(directory) or not directory.is_dir()
                or directory.resolve().is_relative_to(repository)):
            raise ReportRunUnavailable('planner_receipt_destination_invalid')
        self.directory = directory.resolve()
        self.runs = self.directory / RUNS
        if is_link(self.runs) or (self.runs.exists() and not self.runs.is_dir()):
            raise ReportRunUnavailable('planner_receipt_destination_invalid')
        # Status measures an existing tree and must not create one.
        if not create:
            return
        self.runs.mkdir(mode=0o700, exist_ok=True)
        if not self.runs.is_dir() or is_link(self.runs):
            raise ReportRunUnavailable('planner_receipt_destination_invalid')

    # Paths -----------------------------------------------------------------------------------

    def _admission_path(self, run_id):
        return self.runs / f'{run_id}.admission.json'

    def _journal_path(self, run_id):
        return self.runs / f'{run_id}.run.jsonl'

    def receipt_path(self, run_id):
        return self.directory / f'{run_id}.json'

    def _stage_path(self, run_id, stage):
        return self.directory / f'{run_id}.json{STAGE_JOURNALS[stage]}'

    def checkpoint_path(self, run_id):
        """The run's own native LangGraph checkpoint database (#1027), one file per run."""
        return self.runs / f'{run_id}{CHECKPOINT_SUFFIX}'

    def has_admission(self, run_id):
        path = self._admission_path(run_id)
        return path.exists() or path.is_symlink()

    def admissions(self):
        """Every well-formed admission, for the Workbench run index (#1028); malformed ones are skipped."""
        found = []
        for path in sorted(self.runs.glob('*.admission.json')):
            try:
                found.append(self.load_admission(path.name.split('.', 1)[0]))
            except ReportRunUnavailable:
                continue
        return found

    def progress(self, run_id):
        """The furthest step whose paid call began, and the writer attempts begun, from the stage journals."""
        stage, attempts = None, 0
        for effect in self._effects(run_id):
            step = 'structure' if effect['reservation'].get('step') == 'structure' else effect['stage']
            if stage is None or PROGRESS_ORDER.index(step) > PROGRESS_ORDER.index(stage):
                stage = step
            # #1490: the analysis call journals in the writer journal; it shows as writing, never as an attempt.
            attempts += effect['stage'] == 'writer' and effect['reservation'].get('step') != 'analysis'
        return stage, attempts

    def has_stage_journals(self, run_id):
        return any(p.exists() or p.is_symlink() for p in (self._stage_path(run_id, s) for s in STAGE_JOURNALS))

    # Admission and ownership -----------------------------------------------------------------

    def admit(self, *, symbol, cutoff, configuration, report_section_policy,
              report_scope_policy, client_request_id=None, run_id_factory=None):
        """Admit a fresh run and acquire it, or return the existing run's admission and state.

        Returns ``(admission, None)`` for a fresh run now owned by this process, and
        ``(admission, state)`` for an existing one, which the caller must not execute.
        """
        # Any admitting process owns the directory's operational state until it exits (#1027).
        acquire_operational_guard(self.directory)
        digest = request_digest(symbol)
        if client_request_id is not None:
            run_id = run_id_for(client_request_id)
        else:
            run_id = (run_id_factory or (lambda: secrets.token_hex(16)))()
            if type(run_id) is not str or not _RUN_ID.fullmatch(run_id):
                raise ValueError('planner_attempt_identity_invalid')
        admission = ReportAdmission(schema_version=SCHEMA, run_id=run_id,
            client_request_id=client_request_id, request=ReportRequest(kind=KIND, symbol=symbol),
            request_digest=digest, cutoff=cutoff, driver='langgraph', configuration=configuration,
            report_section_policy=report_section_policy, report_scope_policy=report_scope_policy)
        raw = canonical_json_bytes_v1(admission.model_dump(mode='json'))
        path = self._admission_path(run_id)
        with _LOCK:
            try:
                if path.exists() or path.is_symlink():
                    raise FileExistsError(path.name)
                if any(p.exists() or p.is_symlink() for p in
                       (self.receipt_path(run_id), self.checkpoint_path(run_id),
                        *(self._stage_path(run_id, s) for s in STAGE_JOURNALS))):
                    # Never adopt another attempt's receipt or journals as this run's.
                    raise FileExistsError('planner_receipt_exists')
                _publish(path, raw)
            except FileExistsError:
                if client_request_id is None:
                    # Only a real client request ID deduplicates; a keyless collision refuses.
                    raise FileExistsError('planner_receipt_exists') from None
                existing = self.load_admission(run_id)
                if (existing.client_request_id != client_request_id
                        or existing.request_digest != digest):
                    raise ReportRunUnavailable('report_request_conflict') from None
                return existing, self.state(run_id)
            with self._journal_path(run_id).open('xb') as stream:
                stream.flush()
                os.fsync(stream.fileno())
            self._append(run_id, {'event': 'owner_acquired', 'owner': _OWNER})
            _ACTIVE.add((str(self.directory), run_id))
        return admission, None

    def load_admission(self, run_id) -> ReportAdmission:
        path = self._admission_path(run_id)
        try:
            if path.is_symlink() or path.stat().st_size > JOURNAL_LIMIT:
                raise ValueError
            admission = ReportAdmission.model_validate(load_canonical_json_v1(path.read_bytes()))
        except (OSError, ValueError, TypeError):
            raise ReportRunUnavailable('report_admission_invalid') from None
        if (admission.run_id != run_id
                or admission.request_digest != request_digest(admission.request.symbol)
                or admission.client_request_id is not None
                and run_id_for(admission.client_request_id) != run_id):
            raise ReportRunUnavailable('report_admission_invalid')
        return admission

    def finish(self, run_id, error=None):
        """Record the outcome once, then release ownership; the caller re-raises ``error``."""
        try:
            if self.receipt_path(run_id).exists():
                self.record_outcome(run_id, 'completed')
            else:
                unsettled = self._unsettled(self._effects(run_id))
                if unsettled:
                    self.record_outcome(run_id, 'indeterminate', 'report_run_indeterminate')
                elif isinstance(error, Exception) and not isinstance(error, ReportContinueRefused):
                    self.record_outcome(run_id, 'failed', failure_code(error), _failure_detail(error))
                # A BaseException with no unresolved effect leaves the run interrupted.
        finally:
            try:
                self._append(run_id, {'event': 'owner_released', 'owner': _OWNER})
            finally:
                with _LOCK:
                    _ACTIVE.discard((str(self.directory), run_id))

    def record_outcome(self, run_id, disposition, code=None, detail=None):
        """Record the one outcome; ``detail`` (a failed structure stage's reason codes, #1322) joins it when given."""
        if disposition not in TERMINAL_DISPOSITIONS:
            raise ReportRunUnavailable('report_run_state_conflict')
        event = {'event': 'outcome', 'disposition': disposition, 'code': code,
                 **({'detail': detail} if detail is not None else {})}
        existing = [e for e in self._history(run_id) if e['event'] == 'outcome']
        if existing:
            if existing[0] != event:
                raise ReportRunUnavailable('report_run_state_conflict')
            return
        self._append(run_id, event)

    def state(self, run_id) -> RunState:
        history = self._history(run_id)
        acquired = [e['owner'] for e in history if e['event'] == 'owner_acquired']
        released = {e['owner'] for e in history if e['event'] == 'owner_released'}
        if (str(self.directory), run_id) in _ACTIVE:
            ownership = 'active'
        elif not acquired:
            ownership = 'none'
        elif all(owner in released for owner in acquired):
            ownership = 'released'
        else:
            # Acquired by a process that never released it; reconcile() resolves it under the guard.
            ownership = 'unconfirmed'
        prepared = _prepared(history)
        effects = self._effects(run_id)
        unsettled = tuple(self._unsettled(effects))
        outcomes = [e for e in history if e['event'] == 'outcome']
        if outcomes:
            return RunState(outcomes[0]['disposition'], ownership, outcomes[0]['code'], unsettled, prepared, True)
        if self.receipt_path(run_id).exists():
            return RunState('completed', ownership, None, unsettled, prepared)
        if unsettled:
            return RunState('indeterminate', ownership, 'report_run_indeterminate', unsettled, prepared)
        if any(e['terminal'] is not None and e['terminal']['outcome'] == 'provider_exception_usage_known'
               and e['reservation'].get('step') != 'analysis' for e in effects):
            return RunState('failed', ownership, None, unsettled, prepared)
        return RunState('interrupted' if acquired else 'admitted', ownership, None, unsettled, prepared)

    def record_preparation(self, run_id, pin: dict):
        """Pin the run's completed #1013 preparation once, before any report call (#1029).

        An identical repeat is a no-op; a different one is a conflict.
        """
        event = {'event': 'prepared', **pin}
        existing = _prepared(self._history(run_id))
        if existing is not None:
            if {'event': 'prepared', **existing} != json.loads(canonical_json_bytes_v1(event)):
                raise ReportRunUnavailable('report_run_state_conflict')
            return
        self._append(run_id, event)

    # Reconciliation and Continue ownership (#1027) -------------------------------------------

    def _require_guard(self):
        if not guard_held(self.directory):
            raise ReportRunUnavailable('report_operational_guard_required')

    def reconcile_run(self, run_id) -> RunState:
        """Release owners that exited without releasing; never executes or calls anything.

        Only the guard holder may do this: no other process can still own the run.
        """
        self._require_guard()
        self.load_admission(run_id)
        with _LOCK:
            if (str(self.directory), run_id) not in _ACTIVE:
                history = self._history(run_id)
                released = {e['owner'] for e in history if e['event'] == 'owner_released'}
                for owner in dict.fromkeys(e['owner'] for e in history if e['event'] == 'owner_acquired'):
                    if owner not in released and owner != _OWNER:
                        self._append(run_id, {'event': 'owner_released', 'owner': owner,
                                              'reason': 'owner_exited'})
        return self.state(run_id)

    def reconcile(self) -> dict:
        """Startup reconciliation of every admitted run; a malformed run is skipped, not fatal."""
        self._require_guard()
        states, skipped = {}, 0
        for path in sorted(self.runs.glob('*.admission.json')):
            run_id = path.name.split('.', 1)[0]
            try:
                states[run_id] = self.reconcile_run(run_id)
            except (ReportRunUnavailable, OSError, ValueError, KeyError, TypeError):
                skipped += 1
        return {'runs': states, 'skipped': skipped}

    def acquire(self, run_id) -> RunState:
        """Own an interrupted or admitted run for Continue, re-checking its state under the lock."""
        self._require_guard()
        with _LOCK:
            state = self.state(run_id)
            if state.ownership == 'active':
                raise ReportRunUnavailable('report_run_in_progress')
            if state.disposition not in {'interrupted', 'admitted'} or state.ownership not in {'released', 'none'}:
                raise ReportRunUnavailable('report_run_state_conflict')
            self._append(run_id, {'event': 'owner_acquired', 'owner': _OWNER})
            _ACTIVE.add((str(self.directory), run_id))
        return state

    # Stage effects ---------------------------------------------------------------------------

    def _effects(self, run_id):
        """Pair every reservation with its one terminal event, by sequence, per stage journal."""
        effects = []
        for stage in STAGE_JOURNALS:
            path = self._stage_path(run_id, stage)
            if not path.exists() and not path.is_symlink():
                continue
            pending = None
            ordinal = 0
            for event in _read_journal(path):
                outcome = event.get('outcome')
                if event.get('stage') != stage:
                    raise ReportRunUnavailable('report_run_journal_invalid')
                if outcome == 'reserved':
                    if pending is not None or event.get('ordinal', ordinal) != ordinal:
                        raise ReportRunUnavailable('report_run_journal_invalid')
                    pending = {'stage': stage, 'ordinal': ordinal, 'reservation': event, 'terminal': None}
                    effects.append(pending)
                    ordinal += 1
                elif outcome in TERMINAL_OUTCOMES:
                    if pending is None or event.get('ordinal', pending['ordinal']) != pending['ordinal']:
                        raise ReportRunUnavailable('report_run_journal_invalid')
                    pending['terminal'] = event
                    pending = None
                else:
                    raise ReportRunUnavailable('report_run_journal_invalid')
        return effects

    @staticmethod
    def _unsettled(effects):
        """Reservations whose paid dispatch is unresolved: no terminal event, or unknown usage."""
        # #1490: a failed analysis call with a terminal event never blocks the report; its cost is its reservation.
        return [(e['stage'], e['ordinal']) for e in effects
                if e['terminal'] is None or e['terminal']['outcome'] == 'provider_exception_usage_unknown'
                and e['reservation'].get('step') != 'analysis']

    def _effect(self, run_id, stage, ordinal):
        if stage not in STAGE_JOURNALS or type(ordinal) is not int:
            raise ReportRunUnavailable('report_retained_result_invalid')
        for effect in self._effects(run_id):
            if (effect['stage'], effect['ordinal']) == (stage, ordinal):
                return effect
        raise ReportRunUnavailable('report_retained_result_invalid')

    # Retained results ------------------------------------------------------------------------

    def retained_reference(self, run_id, stage, ordinal) -> RetainedReference:
        effect = self._effect(run_id, stage, ordinal)
        if effect['terminal'] is None or effect['terminal']['outcome'] != 'returned_unvalidated':
            raise ReportRunUnavailable('report_retained_result_invalid')
        return RetainedReference(run_id, stage, ordinal, result_digest(effect['terminal']))

    def load_retained_result(self, reference: RetainedReference) -> dict:
        """The verified in-band result a reference names; every mismatch refuses."""
        try:
            admission = self.load_admission(reference.run_id)
            if self.state(reference.run_id).disposition in {'failed', 'indeterminate'}:
                raise ValueError
            effect = self._effect(reference.run_id, reference.stage, reference.ordinal)
            event = effect['terminal']
            if (event is None or event['outcome'] != 'returned_unvalidated'
                    or result_digest(event) != reference.result_digest):
                raise ValueError
            verify_result(reference.stage, effect['reservation'], event, admission.configuration)
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            raise ReportRunUnavailable('report_retained_result_invalid') from None
        return event

    # Late settlement -------------------------------------------------------------------------

    def settle_late(self, run_id, stage, ordinal, event) -> bool:
        """Settle one unresolved reservation of an indeterminate run, once.

        Returns False for an identical repeat. Never revives the run, writes a stage
        journal, schedules work or publishes a report.
        """
        admission = self.load_admission(run_id)
        state = self.state(run_id)
        # A live owner, here or in another process, may still settle it in band.
        if state.disposition != 'indeterminate' or state.ownership != 'released':
            raise ReportRunUnavailable('report_settlement_invalid')
        if (stage, ordinal) not in state.unsettled:
            raise ReportRunUnavailable('report_settlement_invalid')
        effect = self._effect(run_id, stage, ordinal)
        try:
            verify_settlement(stage, effect['reservation'], event, admission.configuration)
        except (ValueError, KeyError, TypeError, AttributeError):
            # The conservative reservation stays.
            raise ReportRunUnavailable('report_settlement_untrusted') from None
        record = {'event': 'late_settlement', 'stage': stage, 'ordinal': ordinal,
                  'result_digest': result_digest(event), 'result': event}
        with _LOCK:
            prior = [e for e in self._history(run_id)
                     if e['event'] == 'late_settlement' and (e['stage'], e['ordinal']) == (stage, ordinal)]
            if prior:
                if prior[0]['result_digest'] != record['result_digest']:
                    raise ReportRunUnavailable('report_settlement_conflict')
                return False
            self._append(run_id, record)
        return True

    # Accounting ------------------------------------------------------------------------------

    def accounting(self, run_id) -> dict:
        """Conservative per-run accounting: each effect counted once.

        The in-band result, else the late settlement, else the reservation priced as an
        unknown-usage attempt through the existing usage_accounting meanings. A
        reservation and its actual usage are never both counted. Reservations are priced
        at each record's own bounds; a record without them leaves the cost unknown (None).
        It also carries the view-only token fields (#1383): ``llm_input_tokens`` and ``reserved_tokens``.
        """
        from stock_mates.research.report_planner_led_receipt import run_usage
        late = {}
        for e in self._history(run_id):
            if e['event'] == 'late_settlement':
                # The first settlement is the one settle_late admits; never a later append.
                late.setdefault((e['stage'], e['ordinal']), e['result'])
        events, embeddings, unsettled = [], [], []
        missing_embeddings = 0
        for effect in self._effects(run_id):
            key = (effect['stage'], effect['ordinal'])
            terminal = effect['terminal']
            known = terminal is not None and terminal['outcome'] != 'provider_exception_usage_unknown'
            settled = terminal if known else late.get(key)
            if settled is None:
                unsettled.append(key)
            if effect['stage'] in EMBEDDING_STAGES:
                chosen = settled or terminal
                if chosen is None:
                    missing_embeddings += 1
                else:
                    embeddings.extend(chosen.get('accounting', ()))
                continue
            # #1299: every attempt is priced at its own reservation record's bounds, however it ended.
            bounds = {k: effect['reservation'][k] for k in ('input_token_reservation', 'output_token_reservation')
                      if k in effect['reservation']}
            if settled is not None:
                events.append({**settled, **bounds})
            elif terminal is not None:
                events.append({**terminal, **bounds})
            else:
                events.append({'stage': effect['stage'], 'outcome': 'provider_exception_usage_unknown',
                               'provider_attempt_count': 1, 'usage_metadata': {}, **bounds})
        # Priced by the admitted backend's policy (#1120), so failed Haiku runs are costed as Haiku.
        from stock_mates.research.report_planner_led_receipt import (
            EMBEDDING_POLICIES, backend_policy_for, embedding_policy_for)
        configuration = self.load_admission(run_id).configuration
        embedding_policy = embedding_policy_for(configuration)
        totals = run_usage(events, embeddings, policy=backend_policy_for(configuration),
                           embedding_policy=embedding_policy)
        if missing_embeddings:
            # Each embedding policy carries its own reservation (82 for OpenAI, 0 locally; #1121).
            reserved = missing_embeddings * EMBEDDING_POLICIES[embedding_policy]['unknown_usage_reservation_micro_usd']
            held = totals['unknown_cost_reservation_micro_usd']  # None: a call without recorded bounds (#1299)
            totals = {**totals, 'calls': totals['calls'] + missing_embeddings,
                      'unknown_usage_attempts': totals['unknown_usage_attempts'] + missing_embeddings,
                      'unknown_cost_reservation_micro_usd': None if held is None else held + reserved,
                      'cost_micro_usd': None if held is None else totals['cost_micro_usd'] + reserved}
        return {**totals, 'unsettled': [list(key) for key in unsettled]}

    # Journal I/O -----------------------------------------------------------------------------

    def _history(self, run_id):
        path = self._journal_path(run_id)
        if not path.exists() and not path.is_symlink():
            return []
        return _read_journal(path)

    def _append(self, run_id, event):
        path = self._journal_path(run_id)
        raw = canonical_json_bytes_v1(event) + b'\n'
        if path.is_symlink() or path.stat().st_size + len(raw) > JOURNAL_LIMIT:
            raise ReportRunUnavailable('report_run_journal_capacity')
        with path.open('ab') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())

    # Retention (#1083) -----------------------------------------------------------------------

    def retention_plan(self, now, active_ids, *, listed=_LISTED_RUNS):
        """Read-only set of whole operational files this rule no longer keeps.

        ``now`` is the caller's clock. This method does not read a clock and does not
        delete. A run is kept whole when its admission cannot be read, any of its
        operational files or its receipt is a symlink, it is active here or in
        ``active_ids``, its ownership is active or unconfirmed, its disposition is
        anything other than completed or failed, or it is one of its company's
        latest ``listed`` runs. The order is the company page's: cutoff, then run
        id, descending. A finished run outside that page loses its checkpoint,
        ``-wal`` and ``-shm`` siblings and its stage journals. Its admission and run
        journal stay while a saved report file exists, and for seven days after the
        admission cutoff when it does not. Indeterminate runs are not finished for
        this rule and have no age limit.
        """
        moment = _as_utc(now)
        if isinstance(active_ids, (str, bytes)) or type(listed) is not int or listed < 0:
            raise ReportRunUnavailable('report_run_retention_failed')
        active = {run_id for run_id in active_ids if type(run_id) is str}
        active.update(run_id for directory, run_id in _ACTIVE if directory == str(self.directory))
        grouped = self._operational_files()
        readable = {}
        for run_id, kinds in grouped.items():
            admission = kinds.get('admission')
            if admission is None or not _regular_file(admission) or kinds.get('conflict'):
                continue
            try:
                readable[run_id] = self.load_admission(run_id)
            except ReportRunUnavailable:
                continue
        latest = set()
        by_symbol: dict[str, list] = {}
        for run_id, admission in readable.items():
            by_symbol.setdefault(admission.request.symbol, []).append((admission.cutoff, run_id))
        for rows in by_symbol.values():
            rows.sort(reverse=True)
            latest.update(run_id for _, run_id in rows[:listed])
        removable = []
        for run_id, kinds in grouped.items():
            paths = [path for kind, path in kinds.items() if kind != 'conflict']
            receipt = self.receipt_path(run_id)
            if kinds.get('conflict') or any(path.is_symlink() for path in paths) or receipt.is_symlink():
                continue
            if run_id in active or run_id not in readable:
                continue
            try:
                state = self.state(run_id)
            except ReportRunUnavailable:
                continue
            if (state.ownership in {'active', 'unconfirmed'}
                    or state.disposition not in {'completed', 'failed'} or run_id in latest):
                continue
            drop_small = False
            if not (receipt.is_file() and not receipt.is_symlink()):
                try:
                    cutoff = parse_canonical_utc_timestamp_v1(readable[run_id].cutoff)
                except ValueError:
                    continue
                drop_small = moment >= cutoff + timedelta(days=7)
            for kind, path in kinds.items():
                if kind == 'conflict' or (kind in _SMALL_KINDS and not drop_small):
                    continue
                if _regular_file(path):
                    removable.append(path)
        removable.sort(key=_deletion_rank)
        return {'files': tuple(removable), 'removable_bytes': sum(path.lstat().st_size for path in removable),
                'dropped_run_ids': tuple(path.name[:-len('.admission.json')] for path in removable
                                         if path.name.endswith('.admission.json'))}

    def apply_retention(self, now, active_ids, *, listed=_LISTED_RUNS):
        """Delete the current plan's files, admission last, while this process holds the guard.

        This takes the guard itself when the guard isn't already held, then plans
        again. Another process's guard raises ``report_backend_already_running``
        and deletes nothing.
        """
        acquire_operational_guard(self.directory)
        dropped = []
        for path in self.retention_plan(now, active_ids, listed=listed)['files']:
            if not self._retention_target(path):
                continue
            path.unlink()
            if path.name.endswith('.admission.json'):
                run_id = path.name[:-len('.admission.json')]
                if _RUN_ID.fullmatch(run_id):
                    dropped.append(run_id)
        return tuple(dropped)

    def _operational_files(self):
        grouped: dict[str, dict] = {}

        def add(run_id, kind, path):
            kinds = grouped.setdefault(run_id, {})
            if kind in kinds:
                kinds['conflict'] = True
            else:
                kinds[kind] = path

        if self.runs.is_dir() and not self.runs.is_symlink():
            for path in self.runs.iterdir():
                match = _RUN_FILE.fullmatch(path.name)
                if match is not None:
                    add(match.group('id'), _RUN_KIND[match.group('kind')], path)
        for path in self.directory.iterdir():
            match = _STAGE_FILE.fullmatch(path.name)
            if match is not None:
                add(match.group('id'), _STAGE_KIND[match.group('suffix')], path)
        return grouped

    def _retention_target(self, path):
        """A regular file inside this receipt directory, and not a receipt, source or the guard."""
        if not path.is_absolute():
            return False
        try:
            if not path.is_relative_to(self.directory):
                return False
            current = self.directory
            for part in path.relative_to(self.directory).parts:
                current = current / part
                if current.is_symlink():
                    return False
            if not _regular_file(current):
                return False
        except OSError:
            return False
        relative = path.relative_to(self.directory)
        if relative.name == GUARD_FILE or 'sources' in relative.parts:
            return False
        if len(relative.parts) == 1 and relative.suffix == '.json':
            return False
        return relative.parts[0] == RUNS or len(relative.parts) == 1


# Result verification ---------------------------------------------------------------------------

def _stage_model(stage, configuration):
    return configuration['planner' if stage == 'planner' else 'writer']


def verify_result(stage, reservation, event, configuration):
    """The stage's existing return checks against its reservation and the admitted configuration."""
    if stage in EMBEDDING_STAGES:
        return _verify_embedding(reservation, event, configuration, stage=stage)
    from stock_mates.research.report_pool_direct_writer import chat_identity
    bound = _stage_model(stage, configuration)
    model = bound['model']
    usage = event['usage_metadata']
    inputs, outputs = usage.get('prompt_tokens'), usage.get('completion_tokens')
    if (event['outcome'] != 'returned_unvalidated' or event['stage'] != stage
            or 'request_digest' in event and event['request_digest'] != reservation['request_digest']
            or 'request_bytes' in event and event['request_bytes'] != reservation['request_bytes']
            or (event['provider'], event['model'], event['route']) != chat_identity(model)
            or event['returned_service_tier'] != bound['service_tier']
            or not re.fullmatch(re.escape(model) + r'(?:-[A-Za-z0-9._-]+)?', event['returned_model'] or '')
            or event['provider_attempt_count'] != 1 or event['finish_reason'] != 'stop' or event['refusal']
            or type(event['response']) is not str
            or type(inputs) is not int or type(outputs) is not int or min(inputs, outputs) < 0
            or usage.get('total_tokens') != inputs + outputs
            or inputs > reservation['input_token_reservation']
            or outputs > reservation['output_token_reservation']):
        raise ValueError('retained_result_invalid')


def verify_settlement(stage, reservation, event, configuration):
    """A late result settles only with known, in-bound usage for exactly its reservation.

    Unlike an in-band result, paired by its position in the run's own journal, a late
    event must name its reservation's request digest.
    """
    if event.get('request_digest') != reservation['request_digest']:
        raise ValueError('settlement_request_invalid')
    if stage in EMBEDDING_STAGES or event.get('outcome') == 'returned_unvalidated':
        return verify_result(stage, reservation, event, configuration)
    usage = event['usage_metadata']
    inputs, outputs = usage.get('prompt_tokens'), usage.get('completion_tokens')
    if (event['outcome'] != 'provider_exception_usage_known' or event['stage'] != stage
            or event['provider_attempt_count'] != 1
            or type(inputs) is not int or type(outputs) is not int or min(inputs, outputs) < 0
            or usage.get('total_tokens') != inputs + outputs
            or inputs > reservation['input_token_reservation']
            or outputs > reservation['output_token_reservation']):
        raise ValueError('settlement_invalid')


def _verify_embedding(reservation, event, configuration, stage='embedding'):
    from stock_mates.retrieval.dense_contracts import (
        NORMALIZATION_TOLERANCE, EmbeddingCallAccountingV1, profile_for_model, vector_bytes)
    # The configured embedding model names the only profile a retained result may carry (#1121).
    try:
        profile = profile_for_model(configuration['embedding']['model'])
    except ValueError:
        raise ValueError('embedding_result_invalid') from None
    digests = list(reservation['query_digests'])
    if (event['outcome'] != 'returned_unvalidated' or event['stage'] != stage
            or event['request_digest'] != reservation['request_digest']
            or reservation['request_digest'] != embedding_request_digest(digests, reservation['profile_digest'])
            or reservation['profile_digest'] != profile.profile_digest
            or reservation['model'] != configuration['embedding']['model']):
        raise ValueError('embedding_result_invalid')
    covered = []
    for raw in event['accounting']:
        record = EmbeddingCallAccountingV1.model_validate(raw)
        if (record.outcome != 'succeeded' or record.input_tokens is None or record.provider_attempt_count != 1
                or record.profile_digest != profile.profile_digest
                or record.pricing.model != reservation['model']):
            raise ValueError('embedding_result_invalid')
        covered.extend(record.query_digests)
    vectors = event['vectors']
    if covered != digests or [v['query_digest'] for v in vectors] != digests:
        raise ValueError('embedding_result_invalid')
    for vector in vectors:
        data = base64.b64decode(vector['values'], validate=True)
        if (vector['profile_digest'] != profile.profile_digest
                or len(data) != 4 * profile.dimensions
                or hashlib.sha256(data).hexdigest() != vector['vector_digest']):
            raise ValueError('embedding_result_invalid')
        values = struct.unpack('<' + 'f' * profile.dimensions, data)
        norm = math.sqrt(math.fsum(v * v for v in values))
        if vector_bytes(values) != data or not abs(norm - 1) <= NORMALIZATION_TOLERANCE:
            raise ValueError('embedding_result_invalid')


def embedding_request_digest(query_digests, profile_digest):
    return canonical_json_digest_v1('report-embedding-request.v1',
                                    {'query_digests': list(query_digests), 'profile_digest': profile_digest})


def embedding_vector_record(vector):
    """One retained query vector: float32 little-endian bytes, base64, bound by its digest."""
    from stock_mates.retrieval.dense_contracts import vector_bytes
    return {'query_digest': vector.query_digest, 'profile_digest': vector.profile_digest,
            'vector_digest': vector.vector_digest,
            'values': base64.b64encode(vector_bytes(vector.values)).decode('ascii')}


def _prepared(history):
    pins = [e for e in history if e['event'] == 'prepared']
    if len(pins) > 1:
        raise ReportRunUnavailable('report_run_journal_invalid')
    return {k: v for k, v in pins[0].items() if k != 'event'} if pins else None


# File helpers ----------------------------------------------------------------------------------

def _as_utc(now):
    """The caller's instant as UTC. A naive value is UTC, as the Workbench clock is."""
    if not isinstance(now, datetime):
        raise ReportRunUnavailable('report_run_retention_failed')
    if now.tzinfo is None or now.utcoffset() is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _regular_file(path):
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _deletion_rank(path):
    """Admission last, then the run journal, then stage journals, then the checkpoint family."""
    name = path.name
    if name.endswith('.admission.json'):
        return (5, name)
    if name.endswith('.run.jsonl'):
        return (4, name)
    if '.json.' in name:
        return (3, name)
    if name.endswith('.checkpoint.sqlite'):
        return (2, name)
    return (1, name)


def _read_journal(path):
    if path.is_symlink() or path.stat().st_size > JOURNAL_LIMIT:
        raise ReportRunUnavailable('report_run_journal_invalid')
    try:
        return [json.loads(line) for line in path.read_bytes().splitlines()]
    except ValueError:
        raise ReportRunUnavailable('report_run_journal_invalid') from None


def _publish(target: Path, raw: bytes):
    """Create-only durable publication: FileExistsError when the target exists."""
    fd, name = tempfile.mkstemp(prefix='.admission-', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        link_file(name, target)
    finally:
        os.unlink(name)
    fsync_directory(target.parent)
