"""Fresh-process recovery of native graph reports (#1027).

A real persistent saver across processes, a fault matrix, refusals before effects,
strict decoding and the single-backend guard. Mocked end to end and zero-network.
"""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import pickle
import shutil
import sqlite3
import subprocess
import sys
import time

import pytest

from tests.model_selection import pool_configuration
from tests.test_report_admission import CLOCK, KEY, Untouchable, as_python_run, product, store_for

REPOSITORY = Path(__file__).resolve().parents[1]


class Crash(BaseException):
    """A process death: nothing below it records an outcome or releases ownership."""


def recording(client):
    stages = []
    complete = client.complete

    def record(messages, *, controls):
        stages.append(controls.response_format['json_schema']['name'])
        return complete(messages, controls=controls)

    client.complete = record
    return stages


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    from tests.test_report_pool_direct_product import product_fixture
    monkeypatch.setattr(time, 'monotonic', lambda: 100.0)
    engine, factory, build, directory, client = product_fixture(tmp_path)
    yield factory, build, directory, client
    engine.dispose()


def graph(fixture, client=None, **options):
    factory, build, directory, default = fixture
    return product(factory, client or default, directory, build, **options)


def reference(tmp_path, monkeypatch, client=None, **options):
    """The same request uninterrupted, in its own directory (and guard)."""
    from tests.test_report_pool_direct_product import product_fixture
    from tests.test_report_planner_led_runtime import AdaptiveClient
    monkeypatch.setattr(time, 'monotonic', lambda: 100.0)
    (tmp_path / 'reference').mkdir()
    engine, factory, build, directory, default = product_fixture(tmp_path / 'reference')
    client = client or default
    stages = recording(client)
    try:
        return product(factory, client, directory, build, **options).generate(
            'AAPL', clock=CLOCK, client_request_id=KEY), stages
    finally:
        engine.dispose()


@contextmanager
def dies(monkeypatch):
    """Run until Crash, then forget the run's in-memory owner exactly as a dead process would.

    Yields a patch scope for the crash setup, undone before the next process continues.
    """
    from stock_mates.research import report_admission
    with monkeypatch.context() as patch:
        patch.setattr(report_admission.ReportRunStore, 'finish', lambda self, run_id, error=None: None)
        with pytest.raises(Crash):
            yield patch
    report_admission._ACTIVE.clear()
    monkeypatch.setattr(report_admission, '_OWNER', os.urandom(16).hex())


def crash_at(patch, stage, outcome, ordinal=None):
    """Die as the given stage event is about to be appended."""
    from stock_mates.research import report_planner_led_runtime as runtime
    append = runtime._append_report_event

    def appending(path, event):
        if ((event.get('stage'), event.get('outcome')) == (stage, outcome)
                and ordinal in (None, event.get('ordinal'))):
            raise Crash()
        append(path, event)

    patch.setattr(runtime, '_append_report_event', appending)


def crash_before_planner_call(patch, step, ordinal=None):
    """Die just before a planner call of ``step`` reserves (#1292: the structure stage shares the planner journal)."""
    from stock_mates.research import report_planner_led_runtime as runtime
    call = runtime._planner_call

    def calling(**kwargs):
        if kwargs.get('step', 'research') == step and ordinal in (None, kwargs['ordinal']):
            raise Crash()
        return call(**kwargs)

    patch.setattr(runtime, '_planner_call', calling)


def state(directory):
    from stock_mates.research.report_admission import run_id_for
    current = store_for(directory).state(run_id_for(KEY))
    return current.disposition, current.ownership


def test_a_fresh_process_continues_through_the_real_saver_without_redispatch(tmp_path, monkeypatch):
    """Acceptance 1, 4, 5 and 8: crash in one process, Continue in another, same report."""
    from stock_mates.research.report_admission import run_id_for
    from stock_mates.research.report_planner_led_receipt import load_planner_receipt
    root = tmp_path / 'run'
    root.mkdir()
    command = [sys.executable, '-B', '-m', 'tests.report_recovery_child']
    crashed = subprocess.run([*command, 'crash', str(root)], cwd=REPOSITORY, capture_output=True, text=True)
    assert crashed.returncode == 17, crashed.stderr[-2000:]
    run_id = run_id_for(KEY)
    directory = root / 'receipts'
    checkpoint = directory / 'runs' / f'{run_id}.checkpoint.sqlite'
    assert checkpoint.exists() and not (directory / f'{run_id}.json').exists()
    continued = subprocess.run([*command, 'continue', str(root)], cwd=REPOSITORY, capture_output=True, text=True)
    assert continued.returncode == 0, continued.stderr[-2000:]
    result = json.loads(continued.stdout.splitlines()[-1])
    expected, stages = reference(tmp_path, monkeypatch)
    # The dead owner is reconciled truthfully; only the writer is dispatched again.
    assert result['before'] == ['interrupted', 'unconfirmed']
    assert result['reconciled'] == ['interrupted', 'released']
    assert result['after'] == ['completed', 'released']
    assert result['stages'] == stages[2:] and len(stages) == 4  # #1290: one planner call; #1490 analysis
    receipt = load_planner_receipt(directory / f'{run_id}.json')
    assert receipt == expected and result['receipt_digest'] == expected.receipt_digest
    # Compact state: checkpoints hold no source text; sizes are measured separately.
    retained = sum(p.stat().st_size for p in directory.glob(f'{run_id}.json.*.jsonl'))
    stored = sum(p.stat().st_size for p in (directory / 'runs').glob(f'{run_id}.checkpoint.sqlite*'))
    print(f'checkpoint_bytes={stored} retained_result_bytes={retained}')
    text = expected.record['sources'][0]['text'] if 'text' in expected.record['sources'][0] else None
    body = checkpoint.read_bytes()
    assert stored < 512 * 1024 and (text is None or text[:64].encode() not in body)
    # Acceptance 8: the continued report reopens source-free, beside its checkpoint, with no graph.
    from tests.test_report_langgraph import GUARD
    code = GUARD + (
        'from pathlib import Path\n'
        'from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader\n'
        'print(PlannerReceiptReader(Path(sys.argv[1]))(sys.argv[2]).receipt_digest)\n')
    reopened = subprocess.run([sys.executable, '-B', '-c', code, str(directory),
                               expected.record['saved_report']['conversation_id']],
                              cwd=REPOSITORY, capture_output=True, text=True)
    assert reopened.returncode == 0, reopened.stderr[-2000:]
    assert reopened.stdout.strip() == expected.receipt_digest


def test_fault_matrix_continues_or_refuses_truthfully(tmp_path, monkeypatch, fixture):
    """Acceptance 2, 3, 4 and 6 over one fixture; each case leaves its own run."""
    from stock_mates.research import report_langgraph
    from stock_mates.research.report_admission import ReportRunUnavailable, run_id_for
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    from tests.test_report_planner_led_runtime import AdaptiveClient
    from tests.test_report_langgraph import invalid_then
    _factory, _build, directory, _client = fixture
    run_id = run_id_for(KEY)
    expected, all_stages = reference(tmp_path, monkeypatch)

    def reset():
        for path in [*directory.glob(f'{run_id}*'), *(directory / 'runs').glob(f'{run_id}*')]:
            path.unlink()

    # (a) Admission committed, death before the first checkpoint: Continue starts from the request.
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    def crash(*args, **kwargs):
        raise Crash()

    with dies(monkeypatch) as patch:
        patch.setattr(ProductPlannerLedReports, '_execute', crash)
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    assert not (directory / 'runs' / f'{run_id}.checkpoint.sqlite').exists()
    client = AdaptiveClient()
    stages = recording(client)
    assert graph(fixture, client).continue_run(run_id, clock=CLOCK) == expected
    assert stages == all_stages
    # A completed run's Continue and duplicate return the same report with no effect.
    assert graph(fixture, Untouchable()).continue_run(run_id) == expected
    reset()

    # (c) Structure plan retained, death before its checkpoint: the node reruns and reuses it.
    writer_stages = report_langgraph._writer_stages

    def die_after_structure(**arguments):
        stages = writer_stages(**arguments)
        stages.plan_ordinals = lambda: (_ for _ in ()).throw(Crash())
        return stages

    # A real fetched inventory is retained by the checkpoint and never fetched again.
    from tests.test_report_pool_freshness import inventory
    fetched = []

    def source(cik):
        fetched.append(cik)
        return {k: v for k, v in inventory().items() if k != 'as_of'}

    (tmp_path / 'fetched').mkdir()
    expected_fetched, _ = reference(tmp_path / 'fetched', monkeypatch, filing_inventory_source=source)
    assert expected_fetched.record['filing_freshness'] != expected.record['filing_freshness']
    fetched.clear()
    with dies(monkeypatch) as patch:
        patch.setattr(report_langgraph, '_writer_stages', die_after_structure)
        graph(fixture, filing_inventory_source=source).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    client = AdaptiveClient()
    stages = recording(client)
    assert graph(fixture, client, filing_inventory_source=source).continue_run(run_id, clock=CLOCK) == expected_fetched
    assert stages == all_stages[2:] and len(fetched) == 1
    reset()

    # (f) Death inside prepare, after the first checkpoint: nothing was retained, so it reruns.
    with dies(monkeypatch) as patch:
        patch.setattr(report_langgraph, '_do_prepare', lambda run: (_ for _ in ()).throw(Crash()))
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    assert (directory / 'runs' / f'{run_id}.checkpoint.sqlite').exists()
    client = AdaptiveClient()
    stages = recording(client)
    assert graph(fixture, client).continue_run(run_id, clock=CLOCK) == expected
    assert stages == all_stages
    reset()

    # (d) Receipt published, death before completion: the same report; a conflict refuses.
    real_save = report_langgraph.save_planner_receipt

    def save_then_die(*args, **kwargs):
        real_save(*args, **kwargs)
        raise Crash()

    with dies(monkeypatch) as patch:
        patch.setattr(report_langgraph, 'save_planner_receipt', save_then_die)
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    assert graph(fixture, Untouchable()).continue_run(run_id) == expected
    saved = directory / f'{run_id}.json'
    original = saved.read_bytes()
    saved.write_bytes(original.replace(b'"AAPL"', b'"MSFT"', 1))
    with pytest.raises(PlannerLedReportUnavailable, match='^report_receipt_conflict$'):
        graph(fixture, Untouchable()).continue_run(run_id)
    saved.write_bytes(original)
    reset()

    # (b) Death inside the writer call: an unresolved dispatch is terminal, never resent.
    class Dying(AdaptiveClient):
        def complete(self, messages, *, controls):
            if 'report_plan' in json.loads(messages[-1].content):
                raise Crash()
            return super().complete(messages, controls=controls)

    with dies(monkeypatch):
        graph(fixture, Dying()).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    store = store_for(directory)
    store.reconcile()
    # A checkpoint exists past the dispatch, yet the run journal's disposition wins: terminal.
    assert (directory / 'runs' / f'{run_id}.checkpoint.sqlite').exists()
    assert state(directory) == ('indeterminate', 'released')
    for call in (lambda r: r.continue_run(run_id), lambda r: r.generate('AAPL', clock=CLOCK, client_request_id=KEY)):
        with pytest.raises((ReportRunUnavailable, PlannerLedReportUnavailable), match='^report_run_indeterminate$'):
            call(graph(fixture, Untouchable()))
    assert store.accounting(run_id)['unsettled'] == [['writer', 0]]
    # A late result settles its reservation once but never revives the run or publishes it.
    effect = store._effect(run_id, 'writer', 0)
    late = {**expected.record['writer_attempts'][0], 'request_digest': effect['reservation']['request_digest']}
    late.pop('validation')
    late['request_bytes'] = effect['reservation']['request_bytes']
    store.settle_late(run_id, 'writer', 0, late)
    with pytest.raises(PlannerLedReportUnavailable, match='^report_run_indeterminate$'):
        graph(fixture, Untouchable()).continue_run(run_id)
    assert not (directory / f'{run_id}.json').exists()
    reset()

    # (g) Death before the structure stage reserves: the planner journal holds only the research call, it is appended
    # to, and the stage is dispatched exactly once (never refused as a collision).
    with dies(monkeypatch) as patch:
        crash_before_planner_call(patch, 'structure')
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    journal = (directory / f'{run_id}.json.planner.jsonl').read_text().splitlines()
    assert [json.loads(line)['step'] for line in journal] == ['research', 'research']
    assert not (directory / f'{run_id}.json.plan.jsonl').exists()
    client = AdaptiveClient()
    stages = recording(client)
    assert graph(fixture, client).continue_run(run_id, clock=CLOCK) == expected
    assert stages == all_stages[1:]
    reset()

    # (e) Death before the repair attempt: Continue rehydrates attempt 0 and repairs once.
    def repair():
        return AdaptiveClient(writer_outputs=invalid_then({}))

    (tmp_path / 'repair').mkdir()
    expected_repair, repair_stages = reference(tmp_path / 'repair', monkeypatch, repair())
    with dies(monkeypatch) as patch:
        crash_at(patch, 'writer', 'reserved', ordinal=1)
        graph(fixture, repair()).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    check_refusals_before_effects(fixture, run_id, monkeypatch)
    client = repair()
    client.writer_outputs.pop(0)  # attempt 0 is retained; only the repair is dispatched
    stages = recording(client)
    receipt = graph(fixture, client).continue_run(run_id, clock=CLOCK)
    assert receipt == expected_repair and stages == repair_stages[3:]
    assert [a['validation'] for a in receipt.record['writer_attempts']] == ['writer_schema_invalid', 'accepted']


def check_refusals_before_effects(fixture, run_id, monkeypatch):
    """Acceptance 3, 5 and 7: each refusal precedes every effect and leaves the run continuable."""
    from stock_mates.research import report_langgraph, report_planner_led
    from stock_mates.research.report_admission import ReportRunUnavailable
    from tests.test_report_planner_led_runtime import AdaptiveClient
    _factory, _build, directory, _client = fixture
    untouched = AdaptiveClient()
    untouched.complete = lambda *a, **k: pytest.fail('a refused Continue dispatched a provider call')

    def refuses(code, runner=None):
        with pytest.raises(ReportRunUnavailable, match=f'^{code}$'):
            (runner or graph(fixture, untouched)).continue_run(run_id)
        assert state(directory) == ('interrupted', 'released')

    # A run with no pinned preparation never continues on a preparing backend (#1029).
    refuses('report_continue_evidence_unrecorded', graph(fixture, untouched, preparation=Untouchable()))
    changed = graph(fixture, untouched)
    from tests.model_selection import GPT_STAGE
    changed.options = {**changed.options,
                       'configuration': pool_configuration(planner={**GPT_STAGE, 'model': 'gpt-6-luna-other'})}
    refuses('report_continue_configuration_changed', changed)
    with monkeypatch.context() as patch:
        patch.setattr(report_langgraph, 'compatibility', lambda preparation=False: {'identity': 'retired'})
        refuses('report_checkpoint_incompatible')
    # An altered retained result, or a checkpoint payload outside the strict contract.
    journal = directory / f'{run_id}.json.planner.jsonl'
    original = journal.read_bytes()
    journal.write_bytes(original.replace(b'"response":"', b'"response":" ', 1))
    refuses('report_retained_result_invalid')
    journal.write_bytes(original)
    checkpoint = directory / 'runs' / f'{run_id}.checkpoint.sqlite'
    for kind in ('pickle', 'msgpack'):
        with closing(sqlite3.connect(checkpoint)) as connection, connection:
            connection.execute('update checkpoints set type = ?', (kind,))
        if kind == 'pickle':
            refuses('report_checkpoint_invalid')
    aside = checkpoint.with_suffix('.aside')
    shutil.move(checkpoint, aside)
    refuses('report_checkpoint_invalid')
    shutil.move(aside, checkpoint)
    # A run interrupted before the source-closure accounting (#1134): its planner reservation
    # differs from today's, so it is refused before any dispatch.
    planner = directory / f'{run_id}.json.planner.jsonl'
    original = planner.read_bytes()
    events = [json.loads(line) for line in original.splitlines()]
    for key in ('receipt_policy', 'source_closure_bytes', 'largest_source_object_bytes'):
        del events[0]['capacity_admission'][key]
    planner.write_bytes(b''.join(json.dumps(e).encode() + b'\n' for e in events))
    refuses('report_continue_binding_changed')
    planner.write_bytes(original)
    # Evidence changed after the interruption: refused while rehydrating, before any dispatch.
    with monkeypatch.context() as patch:
        eligible = report_planner_led.eligible_topic_chunks
        patch.setattr(report_planner_led, 'eligible_topic_chunks', lambda *a, **k: eligible(*a, **k)[:-1])
        refuses('report_continue_binding_changed')


def test_python_driver_runs_are_reconciled_but_never_continued(tmp_path, monkeypatch, fixture):
    """Runs the retired Python driver admitted (#1031) stay readable and never execute again."""
    from stock_mates.research.report_admission import ReportContinueRefused, ReportRunUnavailable, run_id_for
    factory, build, directory, client = fixture
    with dies(monkeypatch) as patch:
        crash_before_planner_call(patch, 'structure')
        product(factory, client, directory, build).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    as_python_run(directory, run_id_for(KEY))
    with pytest.raises(ReportRunUnavailable, match='^report_operational_guard_required$'):
        store_for(tmp_path).reconcile()
    states = store_for(directory).reconcile()
    assert states['skipped'] == 0 and state(directory) == ('interrupted', 'released')
    history = (directory / 'runs' / f'{run_id_for(KEY)}.run.jsonl').read_bytes()
    assert store_for(directory).reconcile()['runs'] and (
        directory / 'runs' / f'{run_id_for(KEY)}.run.jsonl').read_bytes() == history
    with pytest.raises(ReportRunUnavailable, match='^report_continue_unsupported$'):
        product(factory, Untouchable(), directory, build).continue_run(run_id_for(KEY))
    # Even a path that skipped Continue's checks never executes it on the graph.
    store = store_for(directory)
    with pytest.raises(ReportContinueRefused, match='^report_continue_unsupported$'):
        product(factory, Untouchable(), directory, build)._execute(
            store.load_admission(run_id_for(KEY)), clock=CLOCK, store=store)
    assert state(directory) == ('interrupted', 'released')


def test_strict_checkpoint_serde_refuses_non_primitive_wire_data():
    """Acceptance 7: unsupported wire tags and every typed extension refuse before validation."""
    import ormsgpack
    from stock_mates.research.report_langgraph import ReportCheckpointInvalid, StrictCheckpointSerde
    serde = StrictCheckpointSerde()
    state = {'writer_attempts': 1, 'writer_error': None, 'references': [['planner', 0, 'a' * 64]],
             'bindings': {'filing_inventory': {'entries': []}}, 'revision': 'r'}
    assert serde.loads_typed(serde.dumps_typed(state)) == state
    assert serde.loads_typed(serde.dumps_typed(None)) is None
    assert serde.loads_typed(serde.dumps_typed(ValueError('report_x'))) == {'error': 'report_x'}
    for wire in (('pickle', pickle.dumps(state)), ('json', b'{"lc": 2}'), ('bytes', b'x'), ('bytearray', b'x'),
                 *(('msgpack', ormsgpack.packb(ormsgpack.Ext(code, b'\x90'))) for code in range(8)),
                 ('msgpack', b'\xc1')):
        with pytest.raises(ReportCheckpointInvalid, match='^report_checkpoint_invalid$'):
            serde.loads_typed(wire)
    for value in ({1, 2}, Path('x'), b'raw', time.struct_time((2026,) * 9)):
        with pytest.raises(ReportCheckpointInvalid, match='^report_checkpoint_invalid$'):
            serde.dumps_typed(value)


def test_retained_embedding_is_reused_and_never_redispatched(tmp_path):
    """Acceptance 5 for query embeddings: vectors and accounting come back verified."""
    from stock_mates.research import report_planner_led_runtime as runtime
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from stock_mates.research.report_admission import ReportContinueRefused
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from tests.test_dense_retrieval import product_fixture as dense_fixture, adapter, response, native_binding
    session, _kwargs, _request, root, index_directory, _index, rendered = dense_fixture(tmp_path)
    embeddings = adapter(response)
    config = DenseProductConfiguration(embeddings, {root.subject_id: native_binding(root, rendered, index_directory)})
    plan = {'plan_digest': 'b' * 64, 'topics': [{'id': 'T1', 'objective': 'Explain supply contracts'}]}
    journal = tmp_path / 'run.json.embedding.jsonl'
    journal.touch()

    def retrieve(resume=None):
        return runtime.retrieve_report_topics(root=root, symbol='AAPL',
            eligible_ids=tuple(c.chunk_id for c in root.candidates), plan=plan,
            index_repository=ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection),
            dense_configuration=config, journal=journal, resume=resume)

    try:
        first = retrieve()
        embeddings.embed_queries = lambda *a, **k: pytest.fail('a retained embedding was dispatched again')
        configuration = pool_configuration().model_dump(mode='json')
        assert retrieve(runtime.StageResume(configuration)) == first
        stale = runtime.StageResume(configuration, references=[['embedding', 0, '0' * 64]])
        stale.mode = 'require'
        with pytest.raises(ReportContinueRefused, match='^report_retained_result_invalid$'):
            retrieve(stale)
    finally:
        embeddings.close()
        session.close()
        session.bind.dispose()


GUARD_CHILD = '''
import sys
from stock_mates.research.report_admission import acquire_operational_guard
acquire_operational_guard(sys.argv[1])
print('held', flush=True)
sys.stdin.read()
'''


def test_a_second_backend_is_refused_before_any_reconciliation(tmp_path, monkeypatch, fixture):
    """Acceptance 9: the guard refuses a second owner; the OS releases it at exit."""
    from types import SimpleNamespace
    from stock_mates.research.report_admission import (
        ReportBackendBusy, acquire_operational_guard, guard_held)
    from tests.report_run_helpers import release_all_operational_guards
    from stock_mates.workbench import lifecycle
    from tests.test_report_pool_direct_product import settings
    factory, build, directory, client = fixture
    with dies(monkeypatch) as patch:
        crash_before_planner_call(patch, 'structure')
        product(factory, client, directory, build).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    release_all_operational_guards()
    (tmp_path / 'sec-corpus').mkdir()
    configured = settings(tmp_path, external_artifacts_root=tmp_path, report_receipt_directory='receipts',
                          sec_corpus_root=tmp_path / 'sec-corpus')
    before = {p.name: p.read_bytes() for p in (directory / 'runs').iterdir()}
    child = subprocess.Popen([sys.executable, '-B', '-c', GUARD_CHILD, str(directory)], cwd=REPOSITORY,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == 'held'
        with pytest.raises(ReportBackendBusy, match='^report_backend_already_running$'):
            acquire_operational_guard(directory)
        # Workbench startup refuses the same way, never as generation-off, and runs/ is untouched.
        with pytest.raises(ReportBackendBusy, match='^report_backend_already_running$'):
            lifecycle.build_dependencies(configured)
        assert {p.name: p.read_bytes() for p in (directory / 'runs').iterdir()} == before
    finally:
        child.stdin.close()
        child.wait(timeout=30)
    # The holder exited, so the OS released its lock: startup now owns it and reconciles.
    assert state(directory) == ('interrupted', 'unconfirmed')
    deps = lifecycle.build_dependencies(configured)
    assert guard_held(directory) and state(directory) == ('interrupted', 'released')
    # Shutdown with a run still live keeps the guard (the OS releases it at exit), so a second
    # backend cannot reconcile that live owner away and dispatch it again.
    from stock_mates.research import report_admission
    live = (str(directory.resolve()), 'f' * 32)
    report_admission._ACTIVE.add(live)
    deps.shutdown()
    assert guard_held(directory)
    report_admission._ACTIVE.discard(live)
    deps.shutdown()
    assert not guard_held(directory)



@pytest.mark.parametrize('stage,plans', [('structure', ['valid']), ('writer', [])])
def test_a_structure_repair_continues_without_redispatch(tmp_path, monkeypatch, fixture, stage, plans):
    """#1159, #1292: death before the structure repair reserves reuses the failed reply and dispatches the repair once;
    death at the writer rehydrates both structure calls from the checkpoint references, with no planner dispatch."""
    from stock_mates.research.report_admission import run_id_for
    from tests.test_report_planner_led_runtime import HAIKU_STAGE, PlanSequenceHaikuClient
    configuration = pool_configuration(planner=HAIKU_STAGE, writer=HAIKU_STAGE)
    expected, all_stages = reference(tmp_path, monkeypatch, PlanSequenceHaikuClient(['unknown_row', 'valid']),
                                     configuration=configuration)
    assert [e['step'] for e in expected.record['planner_events']] == ['research'] * 2 + ['structure'] * 4
    with dies(monkeypatch) as patch:
        if stage == 'structure':
            crash_before_planner_call(patch, 'structure', ordinal=2)
        else:
            crash_at(patch, 'writer', 'reserved', 0)
        graph(fixture, PlanSequenceHaikuClient(['unknown_row', 'valid']), configuration=configuration).generate(
            'AAPL', clock=CLOCK, client_request_id=KEY)
    client = PlanSequenceHaikuClient(plans)
    stages = recording(client)
    assert graph(fixture, client, configuration=configuration).continue_run(run_id_for(KEY), clock=CLOCK) == expected
    assert stages == all_stages[3 if stage == 'writer' else 2:] and not client.plans




def test_a_death_before_the_analysis_reservation_continues_with_only_the_analysis_call(tmp_path, monkeypatch,
                                                                                        fixture):
    """#1490: a death before the analysis reservation: Continue dispatches only the analysis call."""
    from stock_mates.research.report_admission import run_id_for
    expected, all_stages = reference(tmp_path, monkeypatch)
    assert all_stages[-1] == 'report_analysis_v1' and expected.record['analysis']['outcome'] == 'none'
    run_id = run_id_for(KEY)
    # Dies before the analysis reservation: Continue dispatches only the analysis call.
    with dies(monkeypatch) as patch:
        crash_at(patch, 'writer', 'reserved', ordinal=1)
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    _factory, _build, _directory, default = fixture
    stages = recording(default)
    assert graph(fixture).continue_run(run_id, clock=CLOCK) == expected
    assert stages == ['report_analysis_v1']


def test_a_death_during_the_analysis_call_leaves_the_run_indeterminate(tmp_path, monkeypatch, fixture):
    """A reserved analysis call that never settled is a paid dispatch of unknown outcome, like any other: the run is
    indeterminate and Continue refuses (fail-closed); the call is never resent."""
    from stock_mates.research.report_admission import ReportRunUnavailable, run_id_for
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    _factory, _build, directory, default = fixture
    with dies(monkeypatch) as patch:
        crash_at(patch, 'writer', 'returned_unvalidated', ordinal=1)  # the process dies before the reply is journaled
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    run_id = run_id_for(KEY)
    store = store_for(directory)
    store.reconcile()
    assert state(directory) == ('indeterminate', 'released')
    assert store.accounting(run_id)['unsettled'] == [['writer', 1]]
    stages = recording(default)
    with pytest.raises((ReportRunUnavailable, PlannerLedReportUnavailable), match='^report_run_indeterminate$'):
        graph(fixture).continue_run(run_id, clock=CLOCK)
    assert stages == [] and not (directory / f'{run_id}.json').exists()


def test_a_crash_after_the_analysis_result_replays_it_without_a_call(tmp_path, monkeypatch, fixture):
    from stock_mates.research import report_langgraph
    from stock_mates.research.report_admission import run_id_for
    expected, _ = reference(tmp_path, monkeypatch)
    with dies(monkeypatch) as patch:
        patch.setattr(report_langgraph, 'save_planner_receipt', lambda *a, **k: (_ for _ in ()).throw(Crash()))
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    _factory, _build, _directory, default = fixture
    stages = recording(default)
    assert graph(fixture).continue_run(run_id_for(KEY), clock=CLOCK) == expected and stages == []


def test_a_failed_analysis_call_is_never_resent_on_continue(tmp_path, monkeypatch, fixture):
    """A provider failure with known usage, then a death before publish: Continue saves factual-only, no call."""
    from stock_mates.research import report_langgraph
    from stock_mates.research.report_admission import run_id_for
    expected, _ = reference(tmp_path, monkeypatch)
    _factory, _build, _directory, default = fixture
    failure = RuntimeError('provider detail')
    failure.usage_metadata = {'prompt_tokens': 100, 'completion_tokens': 0, 'total_tokens': 100}
    failure.provider_attempt_count = 1
    default.analysis_reply = failure
    with dies(monkeypatch) as patch:
        patch.setattr(report_langgraph, 'save_planner_receipt', lambda *a, **k: (_ for _ in ()).throw(Crash()))
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    stages = recording(default)
    receipt = graph(fixture).continue_run(run_id_for(KEY), clock=CLOCK)
    assert stages == [] and receipt.record['report'] == expected.record['report']
    assert (receipt.record['analysis']['outcome'], receipt.record['analysis']['reason']) == ('none',
                                                                                            'analysis_unavailable')
    # The failed call's known usage stays in the receipt's accounting, as in a run that never died (save verifies it).
    assert receipt.record['analysis']['event']['outcome'] == 'provider_exception_usage_known'
    assert receipt.record['analysis']['event']['usage_metadata']['prompt_tokens'] == 100


@pytest.mark.parametrize('case', ['unknown_usage_failure', 'invalid_reply_after_checkpoint',
                                  'invalid_reply_before_checkpoint'])
def test_continue_keeps_every_settled_analysis_call(tmp_path, monkeypatch, fixture, case):
    """#1490: Continue after any settled analysis call (a failure without usage, or a returned reply its checks reject,
    dying before or after the analyze checkpoint) saves the factual report with that call's event, counted as in a run
    that never died, and never resends it."""
    from stock_mates.research import report_analysis, report_langgraph
    from stock_mates.research.report_admission import run_id_for
    expected, _ = reference(tmp_path, monkeypatch)
    _factory, _build, _directory, default = fixture
    if case == 'unknown_usage_failure':
        default.analysis_reply = RuntimeError('provider detail')
    else:
        default.analysis_attempts = 2  # a hidden provider retry: the reply is returned but never usable
    with dies(monkeypatch) as patch:
        if case == 'invalid_reply_before_checkpoint':
            patch.setattr(report_analysis, 'reply_outcome', lambda *a, **k: (_ for _ in ()).throw(Crash()))
        else:
            patch.setattr(report_langgraph, 'save_planner_receipt', lambda *a, **k: (_ for _ in ()).throw(Crash()))
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    stages = recording(default)
    receipt = graph(fixture).continue_run(run_id_for(KEY), clock=CLOCK)
    block, accounting = receipt.record['analysis'], receipt.record['accounting']
    assert stages == [] and receipt.record['report'] == expected.record['report']
    assert (block['outcome'], block['items']) == ('none', [])
    if case == 'unknown_usage_failure':
        assert block['reason'] == 'analysis_unavailable'
        assert block['event']['outcome'] == 'provider_exception_usage_unknown'
    else:
        assert block['reason'] == 'analysis_response_invalid'
        assert block['event']['outcome'] == 'returned_unvalidated'
    assert accounting['unknown_usage_attempts'] == 1 and accounting['unknown_cost_reservation_micro_usd'] > 0


def test_a_changed_analysis_reservation_refuses_continue(tmp_path, monkeypatch, fixture):
    """An analysis reservation that no longer matches today's request refuses Continue, like any other call."""
    from stock_mates.research import report_langgraph
    from stock_mates.research.report_admission import ReportRunUnavailable, run_id_for
    _factory, _build, directory, default = fixture
    failure = RuntimeError('provider detail')
    failure.usage_metadata = {'prompt_tokens': 100, 'completion_tokens': 0, 'total_tokens': 100}
    failure.provider_attempt_count = 1
    default.analysis_reply = failure
    with dies(monkeypatch) as patch:
        patch.setattr(report_langgraph, 'save_planner_receipt', lambda *a, **k: (_ for _ in ()).throw(Crash()))
        graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    run_id = run_id_for(KEY)
    journal = directory / f'{run_id}.json.writer.jsonl'
    events = [json.loads(line) for line in journal.read_bytes().splitlines()]
    (index,) = [i for i, e in enumerate(events) if e.get('outcome') == 'reserved' and e.get('step') == 'analysis']
    events[index]['request_bytes'] += 1
    journal.write_bytes(b''.join(json.dumps(e).encode() + b'\n' for e in events))
    stages = recording(default)
    with pytest.raises(ReportRunUnavailable, match='^report_continue_binding_changed$'):
        graph(fixture).continue_run(run_id, clock=CLOCK)
    assert stages == [] and state(directory) == ('interrupted', 'released')


@pytest.mark.parametrize('usage', [None, {'prompt_tokens': 100, 'completion_tokens': 0, 'total_tokens': 100}])
def test_a_failed_analysis_call_never_blocks_publishing(tmp_path, monkeypatch, fixture, usage):
    """#1490: the product path (run store, ownership checks) saves the factual report after an analysis failure."""
    from stock_mates.research.report_admission import run_id_for
    _factory, _build, directory, default = fixture
    failure = RuntimeError('provider detail')
    if usage is not None:
        failure.usage_metadata, failure.provider_attempt_count = usage, 1
    default.analysis_reply = failure
    receipt = graph(fixture).generate('AAPL', clock=CLOCK, client_request_id=KEY)
    assert (receipt.record['analysis']['outcome'], receipt.record['analysis']['reason']) == ('none',
                                                                                            'analysis_unavailable')
    assert state(directory) == ('completed', 'released')
    assert store_for(directory).progress(run_id_for(KEY))[1] == 1  # one writer attempt; the analysis call is not one
