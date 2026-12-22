"""LangGraph composition of native report generation (#1024), the only driver since #1031.

Graph edges own stage progression, section planning and the single repair
decision; each node calls one shared stage in report_planner_led_runtime.
Live sessions, clients and domain objects stay in the invocation context, never
in graph state.

Recovery (#1027): an admitted product run checkpoints into its own native SQLite file,
``runs/<run_id>.checkpoint.sqlite``, after every step. State stays compact and primitive:
writer progress, verified retained-result references, binding digests (plus the fetched
filing inventory), the compatibility identity and the originating revision. A strict
serde refuses every non-primitive wire tag and MessagePack extension. Continue resumes
the checkpoint: the fresh context is rehydrated by replaying the completed node prefix,
whose paid stages may only reuse the results the checkpoint references, and the
checkpoint alone chooses the next node.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, TypedDict

import ormsgpack
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable, _writer_stages
from stock_mates.research.report_planner_led_receipt import save_planner_receipt, seal_receipt

MAX_WRITER_ATTEMPTS = 2
# LangGraph annotates every node failure with a random task id (stripped at the boundary).
_TASK_NOTES = ("During task with name '", "Before task with name '")


IDENTITY = 'report-langgraph-checkpoint.v1'
SERDE_POLICY = 'report-checkpoint-serde.v1'


class _State(TypedDict):
    writer_attempts: int
    writer_error: str | None
    # Checkpointed product runs only (#1027); always replaced whole, never reduced.
    references: list
    bindings: dict
    compatibility: dict
    revision: str


class ReportCheckpointInvalid(ValueError):
    """A checkpoint payload outside the strict primitive contract."""


def _refuse_extension(code, data):
    raise ReportCheckpointInvalid('report_checkpoint_invalid')


class StrictCheckpointSerde(JsonPlusSerializer):
    """Native serde, narrowed: only ``null`` and extension-free ``msgpack`` cross the seam.

    Pickle, JSON constructor revival, raw bytes and every typed MessagePack extension are
    refused before LangGraph or the application sees a value. A node failure is stored as
    its stable code only, never as a constructed exception.
    """

    def __init__(self):
        super().__init__(pickle_fallback=False, allowed_json_modules=None, allowed_msgpack_modules=None,
                         __unpack_ext_hook__=_refuse_extension)

    def dumps_typed(self, obj):
        if isinstance(obj, BaseException):
            obj = {'error': _code(obj)}
        try:
            kind, data = super().dumps_typed(obj)
        except (TypeError, ValueError, ormsgpack.MsgpackEncodeError):
            raise ReportCheckpointInvalid('report_checkpoint_invalid') from None
        if kind == 'null':
            return kind, data
        if kind != 'msgpack':
            raise ReportCheckpointInvalid('report_checkpoint_invalid')
        _primitive(data)
        return kind, data

    def loads_typed(self, data):
        kind, payload = data
        if kind == 'null':
            return None
        if kind != 'msgpack':
            raise ReportCheckpointInvalid('report_checkpoint_invalid')
        return _primitive(payload)


def _primitive(payload):
    try:
        return ormsgpack.unpackb(payload, ext_hook=_refuse_extension, option=ormsgpack.OPT_NON_STR_KEYS)
    except ReportCheckpointInvalid:
        raise
    except (ormsgpack.MsgpackDecodeError, ValueError, TypeError):
        raise ReportCheckpointInvalid('report_checkpoint_invalid') from None


def _code(error):
    from stock_mates.research.report_admission import failure_code
    return failure_code(error) if isinstance(error, Exception) else type(error).__name__


@dataclass
class _Run:
    runner: Any
    symbol: str
    path: Any
    request: Any
    session: Any
    source: Any
    filing_inventory_source: Any
    clock: Any
    preparation: Any = None
    writer: Any = None
    receipt: Any = None
    recovery: Any = None


@dataclass
class Recovery:
    """One admitted product run's checkpoint binding (#1027)."""
    store: Any
    run_id: str
    saver: Any
    resume: Any = None          # StageResume on Continue, None on a first run
    snapshot: Any = None        # the resumed checkpoint, None to start from the request
    preparation: bool = False
    inventory_retained: bool = False


def _reference(run, stage, ordinal):
    recovery = run.recovery
    reference = recovery.store.retained_reference(recovery.run_id, stage, ordinal)
    return [reference.stage, reference.ordinal, reference.result_digest]


def _with_reference(state, run, stage, ordinal, update=None):
    update = dict(update or {})
    if run.recovery is not None:
        update['references'] = [*state['references'], _reference(run, stage, ordinal)]
    return update


# Stage actions over the invocation context; the nodes below and rehydration share them.

def _do_prepare(run):
    run.preparation = run.runner._prepare(
        run.symbol, run.path, run.request, run.session, run.source,
        filing_inventory_source=run.filing_inventory_source, clock=run.clock,
        resume=run.recovery.resume if run.recovery is not None else None)


def _do_prepare_writer(run):
    run.writer = _writer_stages(**run.preparation.writer_arguments())


def _prepare(state: _State, runtime: Runtime[_Run]):
    run = runtime.context
    _do_prepare(run)
    return {'bindings': run.preparation.bindings()} if run.recovery is not None else {}


def _plan(state: _State, runtime: Runtime[_Run]):
    # #1290: the research-stage planner call and, when it repaired, its one repair are each a retained effect.
    run = runtime.context
    run.preparation.plan()
    update = _with_reference(state, run, 'planner', 0)
    if run.recovery is not None and _retained_effect(run, 'planner', 1):
        update['references'] = [*update['references'], _reference(run, 'planner', 1)]
    return update


def _retrieve(state: _State, runtime: Runtime[_Run]):
    run = runtime.context
    run.preparation.retrieve()
    # Lexical-only retrieval has no embedding effect to reference.
    update = {}
    if run.recovery is not None:
        for stage in ('embedding', 'need_embedding'):
            if _retained_effect(run, stage, 0):
                update['references'] = [*update.get('references', state['references']), _reference(run, stage, 0)]
    return update


def _retained_effect(run, stage='embedding', ordinal=0):
    from stock_mates.research.report_admission import ReportRunUnavailable
    try:
        _reference(run, stage, ordinal)
    except ReportRunUnavailable:
        return False
    return True


def _build_pool(state: _State, runtime: Runtime[_Run]):
    runtime.context.preparation.build_pool()
    return {}


def _prepare_writer(state: _State, runtime: Runtime[_Run]):
    _do_prepare_writer(runtime.context)
    return {}


def _plan_sections(state: _State, runtime: Runtime[_Run]):
    run = runtime.context
    run.writer.plan_sections()
    # #1292: the structure stage's call and, when it repaired, its one repair are planner effects after research's.
    update = {}
    if run.recovery is not None:
        update['references'] = [*state['references'],
                                *(_reference(run, 'planner', ordinal) for ordinal in run.writer.plan_ordinals())]
    return update


def _write(state: _State, runtime: Runtime[_Run]):
    run = runtime.context
    error = run.writer.write_attempt()
    attempts = len(run.writer.attempts)
    return _with_reference(state, run, 'writer', attempts - 1,
                           {'writer_attempts': attempts, 'writer_error': error})


def _after_write(state: _State):
    """The single bounded repair decision: only a validation failure repairs, once."""
    if state['writer_error'] is None:
        return 'compose'
    if state['writer_attempts'] < MAX_WRITER_ATTEMPTS:
        return 'write'
    raise PlannerLedReportUnavailable(state['writer_error'])


def _compose(state: _State, runtime: Runtime[_Run]):
    run = runtime.context
    run.receipt = seal_receipt(run.writer.compose_record())
    return {}


def _analyze(state: _State, runtime: Runtime[_Run]):
    # #1490: the writer's analysis mode after composition; the factual record is unchanged and the receipt resealed.
    run = runtime.context
    run.receipt = seal_receipt(run.writer.analyze(run.receipt.record))
    ordinal = len(run.writer.attempts)
    if run.recovery is not None and _retained_effect(run, 'writer', ordinal):
        # Only a reply that passes the return checks is referenced; one they reject is kept in the receipt (and
        # dropped by its own checks) but never makes Continue refuse.
        from stock_mates.research.report_admission import ReportRunUnavailable, RetainedReference
        reference = _reference(run, 'writer', ordinal)
        try:
            run.recovery.store.load_retained_result(RetainedReference(run.recovery.run_id, *reference))
        except ReportRunUnavailable:
            return {}
        return {'references': [*state['references'], reference]}
    return {}


def _publish(state: _State, runtime: Runtime[_Run]):
    run = runtime.context
    if run.recovery is not None:
        _check_publishable(run)
        if run.path.exists() or run.path.is_symlink():
            # A receipt published before its checkpoint: the same report, or a conflict.
            from stock_mates.research.report_planner_led_receipt import load_planner_receipt
            try:
                existing = load_planner_receipt(run.path)
            except (OSError, ValueError, TypeError, KeyError):
                existing = None
            if existing != run.receipt:
                raise PlannerLedReportUnavailable('report_receipt_conflict')
            return {}
    save_planner_receipt(run.path, run.receipt, repository_root=run.runner.repository_root)
    return {}


def _check_publishable(run):
    """Only this process's live, non-terminal ownership may publish; late writes never do."""
    recovery = run.recovery
    state = recovery.store.state(recovery.run_id)
    if state.ownership != 'active' or state.disposition not in {'interrupted', 'admitted'}:
        raise PlannerLedReportUnavailable('report_run_state_conflict')


_NODES = (('prepare', _prepare), ('plan', _plan), ('retrieve', _retrieve),
          ('build_pool', _build_pool), ('prepare_writer', _prepare_writer),
          ('plan_sections', _plan_sections), ('write', _write), ('compose', _compose),
          ('analyze', _analyze), ('publish', _publish))


def compatibility(preparation=False):
    """The exactly compared identity of a checkpoint (#1027): graph, state, serde, packages."""
    graph = build_report_graph().get_graph()
    topology = {'nodes': sorted(graph.nodes),
                'edges': sorted([e.source, e.target, bool(e.conditional)] for e in graph.edges),
                'state': sorted(_State.__annotations__)}
    versions = {name: metadata.version(name) for name in
                ('langgraph', 'langgraph-checkpoint', 'langgraph-checkpoint-sqlite')}
    return {'identity': IDENTITY, 'serde': SERDE_POLICY, 'versions': versions,
            'topology': hashlib.sha256(repr(topology).encode()).hexdigest(), 'preparation': preparation}


_REVISION = None


def revision():
    """Provenance only: a digest of the installed stock_mates sources, once per process."""
    global _REVISION
    if _REVISION is None:
        root = Path(__file__).resolve().parents[1]
        digest = hashlib.sha256()
        for path in sorted(root.rglob('*.py')):
            digest.update(str(path.relative_to(root)).encode() + b'\0' + path.read_bytes() + b'\0')
        _REVISION = digest.hexdigest()
    return _REVISION


def open_checkpoint_saver(path, *, create):
    """The maintained native SQLite saver over this run's own file, with the strict serde."""
    import sqlite3
    from langgraph.checkpoint.sqlite import SqliteSaver
    path = Path(path)
    if path.is_symlink() or create == (path.exists() or path.is_symlink()):
        raise ReportCheckpointInvalid('report_checkpoint_invalid')
    # mode=rw never creates a missing file; mode=rwc only for a first run's new file.
    connection = sqlite3.connect(f'{path.as_uri()}?mode={"rwc" if create else "rw"}', uri=True,
                                 check_same_thread=False)
    return SqliteSaver(connection, serde=StrictCheckpointSerde())


def checkpoint_config(run_id):
    return {'configurable': {'thread_id': run_id}, 'max_concurrency': 1}


def read_checkpoint(saver, run_id):
    """The strictly decoded snapshot, or None when the run never reached its first checkpoint."""
    try:
        snapshot = build_report_graph(saver).get_state(checkpoint_config(run_id))
    except ReportCheckpointInvalid:
        raise
    except Exception:
        raise ReportCheckpointInvalid('report_checkpoint_invalid') from None
    return snapshot if snapshot.config and snapshot.created_at is not None else None


def _rehydrate(run, snapshot):
    """Rebuild a fresh context from the checkpoint alone, without any dispatch.

    Replays exactly the completed node prefix in graph order; paid stages reuse only the
    results the checkpoint references, in order. It never chooses the next node.
    """
    from stock_mates.research.report_admission import ReportContinueRefused
    values, pending = snapshot.values, tuple(snapshot.next)
    order = [name for name, _ in _NODES]
    if len(pending) != 1 or pending[0] not in order:
        raise ReportContinueRefused('report_checkpoint_invalid')
    resume = run.recovery.resume
    resume.mode = 'require'
    completed = order[:order.index(pending[0])]
    if pending[0] == 'write' and values['writer_attempts']:
        # The repair loop: the write node itself already completed its earlier attempts.
        completed.append('write')
    for name in completed:
        if name == 'prepare':
            _do_prepare(run)
            if run.preparation.bindings() != values['bindings']:
                raise ReportContinueRefused('report_continue_binding_changed')
        elif name == 'prepare_writer':
            _do_prepare_writer(run)
        elif name == 'write':
            error = None
            for _ in range(values['writer_attempts']):
                error = run.writer.write_attempt()
            if error != values['writer_error']:
                raise ReportContinueRefused('report_continue_binding_changed')
        elif name == 'compose':
            run.receipt = seal_receipt(run.writer.compose_record())
        elif name == 'analyze':
            run.receipt = seal_receipt(run.writer.analyze(run.receipt.record))
        elif name in {'plan', 'retrieve', 'build_pool'}:
            getattr(run.preparation, name)()
        elif name == 'plan_sections':
            run.writer.plan_sections()
    if resume.replayed != [list(r) for r in values['references']]:
        raise ReportContinueRefused('report_retained_result_invalid')
    resume.mode = 'allow'


def build_report_graph(checkpointer=None):
    graph = StateGraph(_State, context_schema=_Run)
    for name, node in _NODES:
        graph.add_node(name, node)
    graph.add_edge(START, 'prepare')
    graph.add_edge('prepare', 'plan')
    graph.add_edge('plan', 'retrieve')
    graph.add_edge('retrieve', 'build_pool')
    graph.add_edge('build_pool', 'prepare_writer')
    graph.add_edge('prepare_writer', 'plan_sections')
    graph.add_edge('plan_sections', 'write')
    graph.add_conditional_edges('write', _after_write, ['write', 'compose'])
    graph.add_edge('compose', 'analyze')
    graph.add_edge('analyze', 'publish')
    graph.add_edge('publish', END)
    return graph.compile(checkpointer=checkpointer)


def generate_report(runner, symbol, *, filing_inventory_source=None, clock=None, recovery=None):
    symbol, path, request = runner._attempt(symbol)
    workflow = build_report_graph(recovery.saver if recovery is not None else None)
    # The sessions span the whole run.
    with runner.session_factory() as session, runner.source_session_factory() as source:
        run = _Run(runner, symbol, path, request, session, source, filing_inventory_source, clock,
                   recovery=recovery)
        try:
            # Host tracing configuration is not permission to disclose research state.
            with tracing_context(enabled=False):
                if recovery is None:
                    workflow.invoke({'writer_attempts': 0, 'writer_error': None},
                                    {'max_concurrency': 1}, context=run)
                elif recovery.snapshot is None:
                    workflow.invoke({'writer_attempts': 0, 'writer_error': None, 'references': [],
                                     'bindings': {}, 'compatibility': compatibility(recovery.preparation),
                                     'revision': revision()},
                                    checkpoint_config(recovery.run_id), context=run, durability='sync')
                else:
                    _rehydrate(run, recovery.snapshot)
                    workflow.invoke(None, checkpoint_config(recovery.run_id), context=run, durability='sync')
        except Exception as error:
            _strip_task_notes(error)
            raise
        return run.receipt


def _strip_task_notes(error):
    """Keep failures deterministic: drop LangGraph's random task-id notes."""
    notes = getattr(error, '__notes__', None)
    if notes is None:
        return
    kept = [note for note in notes if not note.startswith(_TASK_NOTES)]
    if kept:
        error.__notes__ = kept
    else:
        del error.__notes__
