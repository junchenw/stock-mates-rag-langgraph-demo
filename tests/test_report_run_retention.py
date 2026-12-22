"""Report run retention (#1083). Handwritten receipt files, one mocked product run, no network."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.model_selection import models, pool_configuration
from stock_mates import artifact_storage
from stock_mates.config import Settings
from stock_mates.research.canonical import format_canonical_utc_timestamp_v1
from stock_mates.research.planner_led_report_view import planner_led_report_view
from stock_mates.research.report_admission import (
    STAGE_JOURNALS, ReportBackendBusy, ReportRunStore, _ACTIVE, acquire_operational_guard,
    guard_held, release_operational_guard)
from tests.report_run_helpers import release_all_operational_guards
from stock_mates.research.report_planner_led_receipt import load_planner_receipt, verify_planner_receipt
from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
from stock_mates.research.report_runs import LISTED_RUNS, ReportRuns
from stock_mates.sec_lexical_v3_materialization import tree_bytes
from stock_mates.workbench import lifecycle
from stock_mates.workbench.dependencies import WorkbenchDependencies
from stock_mates.workbench.lifecycle import retain_report_runs
from tests.test_report_pool_direct_product import product_fixture
from tests.test_whole_filing_coverage import _issuer_identity

REPOSITORY = Path(__file__).resolve().parents[1]
SYMBOL = 'SYN'
POLICY = 'report-section-writer.adaptive.v2'
SCOPE = 'report-notes-scope.v16'
NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)
CONFIGURATION = pool_configuration().model_dump(mode='json')


class _Halt(BaseException):
    """A death with no unsettled effect, so the run stays interrupted."""


class _Idle:
    def run_owned(self, store, run_id, *, clock, snapshot=None, saver=None):
        return {'done': True}


@pytest.fixture(autouse=True)
def _isolated_process_state():
    yield
    _ACTIVE.clear()
    release_all_operational_guards()


def _store(tmp_path):
    directory = tmp_path / 'receipts'
    directory.mkdir()
    return ReportRunStore(directory, repository_root=REPOSITORY)


def _stamp(moment):
    return format_canonical_utc_timestamp_v1(moment)


def _admit(store, run_id, moment, *, symbol=SYMBOL):
    admission, existing = store.admit(
        symbol=symbol, cutoff=_stamp(moment), configuration=CONFIGURATION,
        report_section_policy=POLICY, report_scope_policy=SCOPE, run_id_factory=lambda: run_id)
    assert existing is None
    return admission


def _complete(store, run_id):
    store.receipt_path(run_id).write_bytes(b'{}\n')
    store.finish(run_id)


def _fail(store, run_id):
    store.finish(run_id, RuntimeError('report_generation_unavailable'))


def _plant(store, run_id, *, reserved=True):
    payload = b'checkpoint'
    checkpoint = store.checkpoint_path(run_id)
    checkpoint.write_bytes(payload)
    paths = [checkpoint]
    for suffix in ('-wal', '-shm'):
        sibling = Path(str(checkpoint) + suffix)
        sibling.write_bytes(payload)
        paths.append(sibling)
    for stage, suffix in STAGE_JOURNALS.items():
        path = store.directory / f'{run_id}.json{suffix}'
        if not path.exists():
            if reserved:
                path.write_text(json.dumps(
                    {'stage': stage, 'outcome': 'reserved', 'ordinal': 0}) + '\n', encoding='utf-8')
            else:
                path.write_bytes(b'')
        paths.append(path)
    return paths


def _keepers(store, moment):
    kept = []
    for index in range(LISTED_RUNS):
        run_id = f'{index + 1:032x}'
        _admit(store, run_id, moment + timedelta(seconds=index + 1))
        _complete(store, run_id)
        kept.append(store.checkpoint_path(run_id))
        kept[-1].write_bytes(b'kept')
    return kept


def _removable(tmp_path, *, moment=NOW):
    """Five saved runs, plus one finished no-report run a week and a day older."""
    store = _store(tmp_path)
    kept = _keepers(store, moment)
    run_id = 'a' * 32
    _admit(store, run_id, moment - timedelta(days=8))
    _fail(store, run_id)
    checkpoint = _plant(store, run_id)[0]
    return store, checkpoint, run_id, kept


def _watch(monkeypatch, directory):
    seen = {}
    original = Path.unlink

    def unlink(self, *args, **kwargs):
        if self == directory or directory in self.parents:
            seen['held'] = guard_held(directory)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', unlink)
    return seen


def test_the_latest_five_stay_and_the_sixth_loses_its_bulky_files(tmp_path):
    store = _store(tmp_path)
    oldest = 'a' * 32
    _admit(store, oldest, NOW - timedelta(days=1))
    _complete(store, oldest)
    bulky = _plant(store, oldest)
    kept = _keepers(store, NOW)
    unknown = store.runs / 'notes.txt'
    unknown.write_bytes(b'note')
    store.apply_retention(NOW, ())
    for path in bulky:
        assert not path.exists()
    assert store._admission_path(oldest).is_file()
    assert store._journal_path(oldest).is_file()
    assert store.receipt_path(oldest).is_file()
    assert unknown.read_bytes() == b'note'
    assert (store.runs / '.backend.lock').is_file()
    assert all(path.read_bytes() == b'kept' for path in kept)


def test_a_leftover_retired_planner_journal_is_an_unknown_file_that_stays(tmp_path):
    """#1349: the `.plan` journal is gone (#1290); a leftover one is not an operational name, so retention keeps it
    instead of raising on an unknown stage."""
    store = _store(tmp_path)
    oldest = 'a' * 32
    _admit(store, oldest, NOW - timedelta(days=1))
    _complete(store, oldest)
    bulky = _plant(store, oldest)
    _keepers(store, NOW)
    leftover = store.directory / f'{oldest}.json.plan.jsonl'
    leftover.write_bytes(b'old')
    store.apply_retention(NOW, ())
    assert not any(path.exists() for path in bulky) and leftover.read_bytes() == b'old'


def test_a_saved_report_opens_after_its_operational_files_are_pruned(tmp_path):
    engine, factory, build, directory, client = product_fixture(tmp_path)
    try:
        symbol = _issuer_identity().symbol
        when = datetime(2026, 8, 2, tzinfo=timezone.utc)
        runner = ProductPlannerLedReports(
            session_factory=factory, client=client, receipt_directory=directory,
            repository_root=REPOSITORY, build_id=build, report_section_policy=POLICY, configuration=pool_configuration())
        runner.generate(symbol, clock=lambda: when)
        store = ReportRunStore(directory, repository_root=REPOSITORY)
        admissions = store.admissions()
        assert len(admissions) == 1
        run_id = admissions[0].run_id
        bulky = _plant(store, run_id)
        for index in range(LISTED_RUNS):
            newer = f'{index + 1:032x}'
            _admit(store, newer, when + timedelta(days=index + 1), symbol=symbol)
            _complete(store, newer)
        store.apply_retention(when + timedelta(days=6), ())
        for path in bulky:
            assert not path.exists()
        assert store._admission_path(run_id).is_file()
        assert store._journal_path(run_id).is_file()
        assert store.receipt_path(run_id).is_file()
        assert (directory / 'sources').is_dir()
        loaded = load_planner_receipt(store.receipt_path(run_id))
        verified = verify_planner_receipt(loaded)
        view = planner_led_report_view(verified)
        assert view.conversation_id == loaded.record['saved_report']['conversation_id']
        assert view.sections
    finally:
        engine.dispose()


def test_a_no_report_run_inside_seven_days_keeps_its_admission_and_journal(tmp_path):
    store = _store(tmp_path)
    _keepers(store, NOW)
    run_id = 'b' * 32
    _admit(store, run_id, NOW - timedelta(days=7) + timedelta(microseconds=1))
    _fail(store, run_id)
    checkpoint = _plant(store, run_id)[0]
    store.apply_retention(NOW, ())
    assert not checkpoint.exists()
    assert not Path(str(checkpoint) + '-wal').exists()
    assert store._admission_path(run_id).is_file()
    assert store._journal_path(run_id).is_file()


def test_a_no_report_run_one_tick_past_seven_days_is_removed(tmp_path):
    store = _store(tmp_path)
    kept = _keepers(store, NOW)
    run_id = 'c' * 32
    _admit(store, run_id, NOW - timedelta(days=7))
    _fail(store, run_id)
    journal = store._journal_path(run_id)
    checkpoint = _plant(store, run_id)[0]
    store.apply_retention(NOW, ())
    assert not checkpoint.exists()
    assert not journal.exists()
    assert not store._admission_path(run_id).exists()
    assert all(path.is_file() for path in kept)


def test_admitted_interrupted_and_indeterminate_runs_are_kept_whole(tmp_path):
    store = _store(tmp_path)
    _keepers(store, NOW)
    old = NOW - timedelta(days=8)
    admitted = 'd' * 32
    _admit(store, admitted, old)
    store._journal_path(admitted).write_bytes(b'')
    _ACTIVE.discard((str(store.directory), admitted))
    admitted_files = _plant(store, admitted, reserved=False)
    assert store.state(admitted).disposition == 'admitted'

    interrupted = 'e' * 32
    _admit(store, interrupted, old + timedelta(seconds=1))
    store.record_preparation(interrupted, {'preparation_id': 'prep-1'})
    store.finish(interrupted, _Halt())
    interrupted_files = _plant(store, interrupted, reserved=False)
    assert store.state(interrupted).disposition == 'interrupted'

    indeterminate = 'f' * 32
    _admit(store, indeterminate, old + timedelta(seconds=2))
    planner = store.directory / f'{indeterminate}.json.planner.jsonl'
    planner.write_text('{"stage":"planner","outcome":"reserved","ordinal":0}\n', encoding='utf-8')
    store.finish(indeterminate, RuntimeError('report_generation_unavailable'))
    indeterminate_files = _plant(store, indeterminate, reserved=False)
    assert store.state(indeterminate).disposition == 'indeterminate'

    store.apply_retention(NOW, ())
    for path in (*admitted_files, *interrupted_files, *indeterminate_files):
        assert path.exists()
    assert b'prep-1' in store._journal_path(interrupted).read_bytes()
    assert store._admission_path(admitted).is_file()
    assert planner.is_file()


def test_a_second_process_holding_the_guard_deletes_nothing(tmp_path):
    store, checkpoint, run_id, _kept = _removable(tmp_path)
    _ACTIVE.add((str(store.directory), run_id))
    store.apply_retention(NOW, ())
    assert checkpoint.is_file()
    _ACTIVE.discard((str(store.directory), run_id))
    store.apply_retention(NOW, (run_id,))
    assert checkpoint.is_file()
    release_operational_guard(store.directory, force=True)
    child = subprocess.Popen(
        [sys.executable, '-c',
         'import fcntl, os, sys\n'
         'fd = os.open(sys.argv[1], os.O_RDWR)\n'
         'fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n'
         'sys.stdout.write("ready\\n")\n'
         'sys.stdout.flush()\n'
         'sys.stdin.read()\n',
         str(store.runs / '.backend.lock')],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline() == b'ready\n'
        with pytest.raises(ReportBackendBusy, match='^report_backend_already_running$'):
            store.apply_retention(NOW, ())
        assert checkpoint.is_file()
        assert store._admission_path(run_id).is_file()
    finally:
        child.kill()
        child.wait(timeout=5)


def test_startup_path_calls_retention_after_reconcile_with_the_guard_held(tmp_path, monkeypatch):
    sentinel = object()
    original_init = WorkbenchDependencies.__init__

    def init(self, *args, **kwargs):
        kwargs['clock'] = lambda: sentinel
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(WorkbenchDependencies, '__init__', init)
    order = []
    real_reconcile = ReportRunStore.reconcile

    def reconcile(self):
        order.append(('reconcile', guard_held(self.directory)))
        return real_reconcile(self)

    monkeypatch.setattr(ReportRunStore, 'reconcile', reconcile)

    def retain(directory, repository_root, now):
        order.append(('retain', guard_held(directory), now))

    monkeypatch.setattr(lifecycle, 'retain_report_runs', retain)
    root = tmp_path / 'external'
    root.mkdir()
    (root / 'receipts').mkdir()
    (root / 'sec-corpus').mkdir()
    configured = Settings(
        _env_file=None, database_path=tmp_path / 'app.sqlite3', openai_api_key='synthetic-only', sec_user_agent='Test Suite test@example.com',
        sec_corpus_root=root / 'sec-corpus', external_artifacts_root=root, report_receipt_directory='receipts', **models())
    deps = lifecycle._build_dependencies(configured)
    try:
        assert order == [('reconcile', True), ('retain', True, sentinel)]
    finally:
        deps.shutdown()


def test_startup_retention_runs_while_the_guard_is_held(tmp_path, monkeypatch):
    store, checkpoint, _run_id, kept = _removable(tmp_path)
    seen = _watch(monkeypatch, store.directory)
    acquire_operational_guard(store.directory)
    retain_report_runs(store.directory, REPOSITORY, NOW)
    assert seen['held'] is True
    assert not checkpoint.exists()
    assert all(path.is_file() for path in kept)


def test_worker_retention_runs_after_the_slot_is_released(tmp_path, monkeypatch):
    store, checkpoint, run_id, kept = _removable(tmp_path)
    seen = _watch(monkeypatch, store.directory)
    runs = ReportRuns(_Idle(), clock=lambda: NOW)
    runs._slots[run_id] = SYMBOL
    runs._index = {run_id: (SYMBOL, _stamp(NOW - timedelta(days=8)))}
    runs._work(store, run_id, lambda: NOW, None, None)
    assert run_id not in runs._slots
    assert seen['held'] is True
    assert not checkpoint.exists()
    assert run_id not in runs._index
    assert all(path.is_file() for path in kept)


def test_generate_retention_runs_while_the_guard_is_held(tmp_path, monkeypatch):
    store, checkpoint, _run_id, kept = _removable(tmp_path)
    seen = _watch(monkeypatch, store.directory)
    runner = ProductPlannerLedReports(
        session_factory=lambda: None, receipt_directory=store.directory,
        repository_root=REPOSITORY, report_section_policy=POLICY, configuration=pool_configuration())
    runner.run_owned = lambda store, run_id, **_kwargs: {'done': True}
    assert runner.generate(SYMBOL, clock=lambda: NOW, client_request_id='request-1') == {'done': True}
    assert seen['held'] is True
    assert not checkpoint.exists()
    assert all(path.is_file() for path in kept)


def test_continue_run_retention_runs_while_the_guard_is_held(tmp_path, monkeypatch):
    store, checkpoint, _run_id, kept = _removable(tmp_path)
    seen = _watch(monkeypatch, store.directory)
    runner = ProductPlannerLedReports(
        session_factory=lambda: None, receipt_directory=store.directory,
        repository_root=REPOSITORY, report_section_policy=POLICY, configuration=pool_configuration())

    def prepare(run_id):
        return SimpleNamespace(store=store, receipt={'kept': True})

    runner.prepare_continue = prepare
    assert runner.continue_run('c' * 32, clock=lambda: NOW) == {'kept': True}
    assert seen['held'] is True
    assert not checkpoint.exists()
    assert all(path.is_file() for path in kept)


def test_a_retention_failure_leaves_the_result_and_logs_only_the_code(tmp_path, monkeypatch, caplog):
    directory = tmp_path / 'receipts'
    directory.mkdir()
    runner = ProductPlannerLedReports(
        session_factory=lambda: None, receipt_directory=directory,
        repository_root=REPOSITORY, report_section_policy=POLICY, configuration=pool_configuration())

    def boom(self, now, active_ids, *, listed=LISTED_RUNS):
        raise RuntimeError(f'cannot remove {directory}')

    monkeypatch.setattr(ReportRunStore, 'apply_retention', boom)
    runner.run_owned = lambda store, run_id, **_kwargs: {'done': True}
    with caplog.at_level(logging.WARNING):
        assert runner.generate(SYMBOL, clock=lambda: NOW, client_request_id='request-1') == {'done': True}
    assert [record.message for record in caplog.records] == ['report_run_retention_failed']
    assert str(directory) not in caplog.records[0].message
    assert caplog.records[0].exc_info is None

    def fail(store, run_id, **_kwargs):
        raise ValueError('original-failure')

    runner.run_owned = fail
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        with pytest.raises(ValueError, match='^original-failure$'):
            runner.generate(SYMBOL, clock=lambda: NOW, client_request_id='request-2')
    assert caplog.records[-1].message == 'report_run_retention_failed'
    assert 'original-failure' not in caplog.records[-1].message


def test_malformed_admission_and_symlink_are_kept_and_a_second_pass_deletes_nothing(tmp_path):
    store = _store(tmp_path)
    _keepers(store, NOW)
    bad = 'd' * 32
    _admit(store, bad, NOW - timedelta(days=8))
    _fail(store, bad)
    bad_checkpoint = _plant(store, bad)[0]
    store._admission_path(bad).write_bytes(b'{')
    linked = 'e' * 32
    _admit(store, linked, NOW - timedelta(days=8))
    _fail(store, linked)
    outside = tmp_path / 'outside'
    outside.write_bytes(b'keep')
    link = store.checkpoint_path(linked)
    link.symlink_to(outside)
    gone = '9' * 32
    _admit(store, gone, NOW - timedelta(days=8))
    _fail(store, gone)
    gone_checkpoint = _plant(store, gone)[0]
    unknown = store.runs / 'notes.txt'
    unknown.write_bytes(b'note')
    library = tmp_path / 'library'
    library.write_bytes(b'library')
    store.apply_retention(NOW, ())
    assert store._admission_path(bad).read_bytes() == b'{'
    assert bad_checkpoint.is_file()
    assert link.is_symlink() and outside.read_bytes() == b'keep'
    assert store._admission_path(linked).is_file()
    assert not gone_checkpoint.exists()
    assert unknown.read_bytes() == b'note'
    assert library.read_bytes() == b'library'
    snapshot = sorted(
        (path.relative_to(store.directory).as_posix(), path.lstat().st_size)
        for path in store.directory.rglob('*') if path.is_file() or path.is_symlink())
    assert store.apply_retention(NOW, ()) == ()
    assert snapshot == sorted(
        (path.relative_to(store.directory).as_posix(), path.lstat().st_size)
        for path in store.directory.rglob('*') if path.is_file() or path.is_symlink())


def test_status_removable_bytes_match_the_files_retention_deletes(tmp_path):
    root = tmp_path / 'external'
    root.mkdir()
    settings = Settings(
        _env_file=None, external_artifacts_root=root, report_receipt_directory='report-receipts',
        derive_external_paths=False)
    missing = artifact_storage.storage_status(settings, repository_root=REPOSITORY, now=NOW)
    assert missing['categories']['runs'] == {'bytes': 0, 'removable_bytes': 0}
    assert not (root / 'report-receipts').exists()
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    (elsewhere / 'secret').write_bytes(b'secret')
    (root / 'linked').symlink_to(elsewhere, target_is_directory=True)
    linked = settings.model_copy(update={'report_receipt_directory': 'linked'})
    unavailable = artifact_storage.storage_status(linked, repository_root=REPOSITORY, now=NOW)
    assert unavailable['categories']['runs']['status'] == 'unavailable'
    assert unavailable['categories']['runs']['bytes'] == 0
    assert (elsewhere / 'secret').read_bytes() == b'secret'

    receipt = root / 'report-receipts'
    receipt.mkdir()
    store = ReportRunStore(receipt, repository_root=REPOSITORY)
    _keepers(store, NOW)
    run_id = 'b' * 32
    _admit(store, run_id, NOW - timedelta(days=8))
    _fail(store, run_id)
    _plant(store, run_id)
    (receipt / 'sources').mkdir()
    (receipt / 'sources' / 'object').write_bytes(b'source')
    before = tree_bytes(root)
    status = artifact_storage.storage_status(settings, repository_root=REPOSITORY, now=NOW)
    assert tree_bytes(root) == before
    store.apply_retention(NOW, ())
    assert status['categories']['runs']['removable_bytes'] == before - tree_bytes(root)
    assert status['removable_bytes'] == 0
    assert sum(item['bytes'] for item in status['categories'].values()) == status['total_bytes']
    assert (receipt / 'sources' / 'object').read_bytes() == b'source'
