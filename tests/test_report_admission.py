"""Durable report admission, ownership, retained results and late settlement (#1026).

Mocked end to end and zero-network; a few product runs, everything else synthetic.
"""
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from tests.model_selection import pool_configuration
from tests.test_report_pool_direct_product import product_fixture

REPOSITORY = Path(__file__).resolve().parents[1]
CLOCK = lambda: datetime(2026, 10, 9, tzinfo=timezone.utc)  # noqa: E731
V2 = 'report-section-writer.adaptive.v2'
KEY = 'client-request-1'


class Untouchable:
    """A preparation that fails if a duplicate request reaches it."""
    def __getattr__(self, name):
        raise AssertionError('a duplicate request touched preparation')


class LocalPreparation:
    """A #1013 preparation double over the product fixture's own build (#1029).

    ``prepare`` pins the fixture build; ``reopen`` and ``pinned_current`` are the Continue
    path. ``calls`` records which were used; ``current`` and ``reopen_error`` steer refusals.
    """
    embedding_adapter_factory = staticmethod(lambda pricing=None: None)

    def __init__(self, factory, build, cik='0000999001'):
        self.factory, self.build, self.cik = factory, build, cik
        self.calls, self.current, self.reopen_error = [], True, None

    def lock(self, symbol):
        from contextlib import nullcontext
        self.calls.append('lock')
        return nullcontext(self.cik)

    def _prepared(self, selection, skipped=()):
        from types import SimpleNamespace
        return SimpleNamespace(selection=selection, summary={'preparation_id': 'e' * 32, 'skipped_8k': list(skipped),
                                                             'steps': {'acquisition': {'operation_id': 'op-1'}}},
                               source_session_factory=lambda: self.factory,
                               dense_configuration=lambda adapter: None, close=lambda: None)

    def prepare(self, symbol, cutoff, cik):
        from stock_mates.report_preparation_store import PreparationSelectionV1
        self.calls.append('prepare')
        digest = 'd' * 64
        return self._prepared(PreparationSelectionV1(
            preparation_id='e' * 32, symbol=symbol, cik=cik, cutoff=cutoff, preflight_digest=digest,
            plan_relative_path='plans/x.json', plan_digest=digest, admission_manifest_digest=digest,
            v3_receipt_digest=digest, build_id=self.build, database_sha256=digest, dense_index_digest=digest,
            limitations=(), published_at=cutoff))

    def pin(self, prepared):
        from stock_mates.research.report_preparation import ReportPreparation
        return ReportPreparation.pin(self, prepared)

    def pinned_current(self, selection):
        self.calls.append('pinned_current')
        return self.current

    def reopen(self, selection, skipped_8k=()):
        from contextlib import contextmanager
        from stock_mates.research.report_preparation import ReportPreparationUnavailable
        self.calls.append('reopen')

        @contextmanager
        def reopened():
            if self.reopen_error is not None:
                raise ReportPreparationUnavailable(self.reopen_error)
            yield self._prepared(selection, skipped_8k)
        return reopened()


def product(factory, client, directory, build, **options):
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    return ProductPlannerLedReports(session_factory=factory, client=client, receipt_directory=directory,
        repository_root=REPOSITORY, build_id=build, report_section_policy=V2,
        **{'configuration': pool_configuration(), **options})


def store_for(directory):
    from stock_mates.research.report_admission import ReportRunStore
    return ReportRunStore(directory, repository_root=REPOSITORY)


def as_python_run(directory, run_id):
    """Rewrite an admission into one the retired Python driver wrote (#1030 format, #1031)."""
    path = Path(directory) / 'runs' / f'{run_id}.admission.json'
    raw = path.read_bytes()
    assert raw.count(b'"driver":"langgraph"') == 1
    path.write_bytes(raw.replace(b'"driver":"langgraph"', b'"driver":"python"'))


def admit(store, run_id='c' * 32, **overrides):
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    values = dict(symbol='AAPL', cutoff='2026-10-09T00:00:00.000000Z',
                  configuration=pool_configuration().model_dump(mode='json'),
                  report_section_policy=V2, report_scope_policy='report-notes-scope.v16',
                  run_id_factory=lambda: run_id)
    return store.admit(**{**values, **overrides})


def test_admission_precedes_effects_and_a_duplicate_never_executes(tmp_path):
    from stock_mates.research.report_admission import ReportRunUnavailable, run_id_for, verify_result
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    engine, factory, build, directory, client = product_fixture(tmp_path)
    run_id = run_id_for(KEY)
    runner = product(factory, client, directory, build)
    original, seen = client.complete, []

    def complete(messages, *, controls):
        if not seen:
            # Inside the first paid call: the admission and its driver are already durable.
            seen.append(json.loads((directory / 'runs' / f'{run_id}.admission.json').read_bytes()))
            runner.preparation = Untouchable()
            with pytest.raises(PlannerLedReportUnavailable, match='^report_run_in_progress$'):
                runner.generate('AAPL', clock=CLOCK, client_request_id=KEY)
            runner.preparation = None
        return original(messages, controls=controls)

    client.complete = complete
    try:
        receipt = runner.generate('AAPL', clock=CLOCK, client_request_id=KEY)
        assert seen[0]['driver'] == 'langgraph' and seen[0]['client_request_id'] == KEY
        assert receipt.record['request']['request_id'] == run_id
        calls = len(client.calls)
        # A lost acknowledgement: the identical retry returns the saved report with no new effect.
        runner.preparation = Untouchable()
        assert runner.generate('AAPL', clock=lambda: datetime(2026, 11, 1, tzinfo=timezone.utc),
                               client_request_id=KEY) == receipt
        with pytest.raises(ReportRunUnavailable, match='^report_request_conflict$'):
            runner.generate('MSFT', clock=CLOCK, client_request_id=KEY)
        assert len(client.calls) == calls
        store = store_for(directory)
        state = store.state(run_id)
        assert (state.disposition, state.ownership, state.unsettled) == ('completed', 'released', ())
        accounting = store.accounting(run_id)
        assert accounting['unsettled'] == []
        assert {k: accounting[k] for k in receipt.record['accounting']} == receipt.record['accounting']
        # Retained results from this run's own journals verify; tampering of any kind refuses.
        # #1292: the research call (planner 0), the structure call (planner 1) and the writer.
        references = [store.retained_reference(run_id, stage, ordinal)
                      for stage, ordinal in (('planner', 0), ('planner', 1), ('writer', 0))]
        for reference in references:
            assert store.load_retained_result(reference)['outcome'] == 'returned_unvalidated'
        writer = references[2]
        other, _ = admit(store, run_id='d' * 32)
        for forged in (writer.__class__(writer.run_id, 'writer', 0, '0' * 64),
                       writer.__class__(other.run_id, 'writer', 0, writer.result_digest),
                       writer.__class__(writer.run_id, 'writer', 7, writer.result_digest)):
            with pytest.raises(ReportRunUnavailable, match='^report_retained_result_invalid$'):
                store.load_retained_result(forged)
        admission = store.load_admission(run_id)
        effect = store._effect(run_id, 'writer', 0)
        for change in ({'model': 'other-model'}, {'request_digest': '0' * 64}, {'provider_attempt_count': 2}):
            with pytest.raises(ValueError):
                verify_result('writer', effect['reservation'], {**effect['terminal'], **change},
                              admission.configuration)
        journal = directory / f'{run_id}.json.writer.jsonl'
        journal.write_bytes(journal.read_bytes().replace(b'"response":"', b'"response":"x'))
        with pytest.raises(ReportRunUnavailable, match='^report_retained_result_invalid$'):
            store.load_retained_result(writer)
    finally:
        engine.dispose()


def test_an_interrupted_planner_result_leaves_an_indeterminate_run_settled_once(tmp_path, monkeypatch):
    from stock_mates.research import report_planner_led_runtime as runtime
    from stock_mates.research.report_admission import ReportRunUnavailable, run_id_for
    engine, factory, build, directory, client = product_fixture(tmp_path)
    real, captured = runtime._append_report_event, []

    def interrupted(path, event):
        if event.get('stage') == 'planner' and event.get('outcome') == 'returned_unvalidated':
            captured.append(event)
            raise KeyboardInterrupt
        real(path, event)

    monkeypatch.setattr(runtime, '_append_report_event', interrupted)
    runner = product(factory, client, directory, build)
    run_id = run_id_for(KEY)
    try:
        with pytest.raises(KeyboardInterrupt):
            runner.generate('AAPL', clock=CLOCK, client_request_id=KEY)
        monkeypatch.setattr(runtime, '_append_report_event', real)
        store = store_for(directory)
        state = store.state(run_id)
        assert (state.disposition, state.ownership, state.unsettled) == ('indeterminate', 'released', (('planner', 0),))
        runner.preparation = Untouchable()
        calls = len(client.calls)
        with pytest.raises(runtime.PlannerLedReportUnavailable, match='^report_run_indeterminate$'):
            runner.generate('AAPL', clock=CLOCK, client_request_id=KEY)
        assert len(client.calls) == calls == 1
        # #1299: the interrupted planner call reserves its own recorded bound (request bytes + framing in, its cap
        # out) at GPT's tariff, well under the old other-stage bound (262,144 + 128 in, 8,192 out: 36,880).
        from stock_mates.research.report_planner_led_receipt import call_cost
        planner_reservation = store._effect(run_id, 'planner', 0)['reservation']
        bound = call_cost(planner_reservation['input_token_reservation'],
                          planner_reservation['output_token_reservation'], 'report-llm-backend.openai.v1')
        assert store.accounting(run_id)['cost_micro_usd'] == bound < 36880
        assert store.accounting(run_id)['unknown_usage_attempts'] == 1
        # A late event names its reservation's request digest; the in-band one is paired by position.
        late = {**captured[0], 'request_digest': planner_reservation['request_digest']}
        for stage, ordinal, event, code in (
                ('planner', 0, {**late, 'model': 'other-model'}, 'report_settlement_untrusted'),
                ('planner', 0, {**late, 'usage_metadata': {}}, 'report_settlement_untrusted'),
                ('planner', 0, captured[0], 'report_settlement_untrusted'),
                ('planner', 1, late, 'report_settlement_invalid'),
                ('writer', 0, late, 'report_settlement_invalid')):
            with pytest.raises(ReportRunUnavailable, match='^' + code + '$'):
                store.settle_late(run_id, stage, ordinal, event)
        assert store.settle_late(run_id, 'planner', 0, late) is True
        assert store.settle_late(run_id, 'planner', 0, late) is False
        with pytest.raises(ReportRunUnavailable, match='^report_settlement_conflict$'):
            store.settle_late(run_id, 'planner', 0, {**late, 'latency_ms': late['latency_ms'] + 1})
        accounting = store.accounting(run_id)
        assert (accounting['unknown_usage_attempts'], accounting['unsettled']) == (0, [])
        assert accounting['cost_micro_usd'] == accounting['known_cost_micro_usd'] < 9232
        # Settlement never revives the run, publishes a report or unlocks the duplicate.
        assert store.state(run_id).disposition == 'indeterminate'
        assert not list(directory.glob('*.json'))
        with pytest.raises(runtime.PlannerLedReportUnavailable, match='^report_run_indeterminate$'):
            runner.generate('AAPL', clock=CLOCK, client_request_id=KEY)
    finally:
        engine.dispose()


def test_embedding_results_are_reserved_retained_and_fail_closed(tmp_path, monkeypatch):
    from stock_mates.research import report_planner_led_runtime as runtime
    from stock_mates.research.dense_retrieval import DenseProductConfiguration
    from stock_mates.research.report_admission import ReportRunUnavailable
    from stock_mates.storage.application_document_index_v3 import ApplicationDocumentIndexV3Repository
    from tests.test_dense_retrieval import product_fixture as dense_fixture, adapter, response, native_binding
    session, _kwargs, _request, root, index_directory, _index, rendered = dense_fixture(tmp_path)
    receipts = tmp_path / 'receipts'
    receipts.mkdir()
    store = store_for(receipts)
    (admission, _), (failing, _) = admit(store), admit(store, run_id='e' * 32)
    embeddings = adapter(response)
    config = DenseProductConfiguration(embeddings, {root.subject_id: native_binding(root, rendered, index_directory)})
    plan = {'plan_digest': 'b' * 64, 'topics': [{'id': 'T1', 'objective': 'Explain supply contracts'},
                                                  {'id': 'T2', 'objective': 'Explain material supplier risks'}]}

    def retrieve(run_id):
        journal = receipts / f'{run_id}.json.embedding.jsonl'
        journal.touch()
        return runtime.retrieve_report_topics(root=root, symbol='AAPL',
            eligible_ids=tuple(c.chunk_id for c in root.candidates), plan=plan,
            index_repository=ApplicationDocumentIndexV3Repository(session.connection().connection.driver_connection),
            dense_configuration=config, journal=journal), journal

    try:
        result, journal = retrieve(admission.run_id)
        assert result['mode'] == 'hybrid'
        reservation, terminal = [json.loads(line) for line in journal.read_bytes().splitlines()]
        assert reservation['outcome'] == 'reserved' and terminal['outcome'] == 'returned_unvalidated'
        assert terminal['accounting'] == result['embedding_accounting']
        assert [v['vector_digest'] for v in terminal['vectors']] == [
            result['dense_lineage'][t['id']]['vector_digest'] for t in plan['topics']]
        reference = store.retained_reference(admission.run_id, 'embedding', 0)
        assert store.load_retained_result(reference) == terminal
        journal.write_bytes(journal.read_bytes().replace(terminal['vectors'][0]['values'][:8].encode(),
                                                         b'AAAAAAAA', 1))
        with pytest.raises(ReportRunUnavailable, match='^report_retained_result_invalid$'):
            store.load_retained_result(reference)

        # A failed terminal append stops the report instead of becoming a silent lexical fallback.
        real = runtime._append_report_event

        def full(path, event):
            if event.get('outcome') == 'returned_unvalidated':
                raise runtime.PlannerLedReportUnavailable('report_journal_capacity')
            real(path, event)

        monkeypatch.setattr(runtime, '_append_report_event', full)
        with pytest.raises(runtime.PlannerLedReportUnavailable, match='^report_journal_capacity$'):
            retrieve(failing.run_id)
        # Its reservation has no terminal event: an unresolved paid dispatch, reserved conservatively.
        state = store.state(failing.run_id)
        assert (state.disposition, state.unsettled) == ('indeterminate', (('embedding', 0),))
        accounting = store.accounting(failing.run_id)
        assert (accounting['calls'], accounting['cost_micro_usd'], accounting['unknown_usage_attempts']) == (1, 82, 1)
    finally:
        embeddings.close()
        session.close()
        session.bind.dispose()


def test_admission_identity_driver_and_destination_refusals(tmp_path, monkeypatch):
    from pydantic import ValidationError
    from stock_mates.research import report_admission
    from stock_mates.research.report_admission import ReportAdmission, ReportRunUnavailable
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports, PlannerLedReportUnavailable
    store = store_for(tmp_path)
    admission, existing = admit(store)
    assert existing is None and store.state(admission.run_id).ownership == 'active'
    # Without a client request ID nothing deduplicates: a colliding run ID refuses.
    with pytest.raises(FileExistsError, match='^planner_receipt_exists$'):
        admit(store)
    store.finish(admission.run_id)
    assert (store.state(admission.run_id).disposition, store.state(admission.run_id).ownership) == (
        'interrupted', 'released')
    raw = admission.model_dump(mode='json')
    for change in ({'driver': 'graph'}, {'driver': None}):
        with pytest.raises(ValidationError):
            ReportAdmission.model_validate({**raw, **change})
    with pytest.raises(ValidationError):
        ReportAdmission.model_validate({k: v for k, v in raw.items() if k != 'driver'})
    # New runs record the graph; a retired Python driver's admission still reads (#1031).
    assert admission.driver == 'langgraph'
    with pytest.raises(TypeError):
        admit(store, run_id='d' * 32, driver='python')
    as_python_run(tmp_path, admission.run_id)
    assert store.load_admission(admission.run_id).driver == 'python'
    path = tmp_path / 'runs' / f'{admission.run_id}.admission.json'
    path.write_bytes(path.read_bytes().replace(b'"python"', b'"graph"'))
    with pytest.raises(ReportRunUnavailable, match='^report_admission_invalid$'):
        store.load_admission(admission.run_id)
    for value in ('', 'bad key', 'x' * 129):
        with pytest.raises(ReportRunUnavailable, match='^report_client_request_id_invalid$'):
            admit(store, client_request_id=value)
    # Another process's owner that never released is unconfirmed, not interrupted.
    unreleased, _ = admit(store, run_id='f' * 32)
    monkeypatch.setattr(report_admission, '_ACTIVE', set())
    assert store.state(unreleased.run_id).ownership == 'unconfirmed'
    with pytest.raises(PlannerLedReportUnavailable, match='^report_run_ownership_unconfirmed$'):
        ProductPlannerLedReports._existing_run(store, unreleased.run_id, store.state(unreleased.run_id))
    # An ID whose receipt already exists is never adopted as a new run.
    store.receipt_path('8' * 32).write_bytes(b'{}')
    with pytest.raises(FileExistsError, match='^planner_receipt_exists$'):
        admit(store, run_id='8' * 32)
    for directory, code in ((None, 'planner_receipt_destination_invalid'),
                            (REPOSITORY / 'tests', 'planner_receipt_destination_invalid')):
        with pytest.raises(ReportRunUnavailable, match='^' + code + '$'):
            store_for(directory)
    # A tampered stored admission refuses before preparation or any call.
    original = report_admission.ReportRunStore.admit

    def tampering(self, **kwargs):
        admitted, existing = original(self, **kwargs)
        stored = self._admission_path(admitted.run_id)
        stored.write_bytes(stored.read_bytes().replace(
            b'"symbol":"AAPL"', b'"symbol":"MSFT"'))
        return admitted, existing

    monkeypatch.setattr(report_admission.ReportRunStore, 'admit', tampering)
    with pytest.raises(ReportRunUnavailable, match='^report_admission_invalid$'):
        ProductPlannerLedReports(session_factory=None, client=None, receipt_directory=tmp_path, repository_root=REPOSITORY,
                preparation=Untouchable(), attempt_id_factory=lambda: '9' * 32, configuration=pool_configuration()).generate('AAPL', clock=CLOCK)
    state = store.state('9' * 32)
    assert (state.disposition, state.code, state.ownership) == ('failed', 'report_admission_invalid', 'released')


def _outcomes(directory, run_id):
    path = Path(directory) / 'runs' / f'{run_id}.run.jsonl'
    return [e for e in map(json.loads, path.read_text().splitlines()) if e['event'] == 'outcome']


def test_a_refused_structure_stage_records_both_replies_reasons_in_the_run_outcome(tmp_path):
    """#1322: a failed run writes no receipt, so its outcome event carries the structure stage's detail (codes
    only) through the graph driver; the browser code is unchanged."""
    from stock_mates.research.report_admission import run_id_for
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    from tests.test_report_planner_led_runtime import PlanSequenceOpenAIClient
    engine, factory, build, directory, _client = product_fixture(tmp_path)
    try:
        client = PlanSequenceOpenAIClient(['unknown_row', 'unknown_row'])
        with pytest.raises(PlannerLedReportUnavailable, match='^report_structure_plan_invalid$'):
            product(factory, client, directory, build).generate('AAPL', client_request_id=KEY)
        reasons = ['sections[1].rows:unknown_id']
        assert _outcomes(directory, run_id_for(KEY)) == [{
            'event': 'outcome', 'disposition': 'failed', 'code': 'report_structure_plan_invalid',
            'detail': {'stage': 'structure', 'repair': 'identical',
                       'rejected': [{'reply': 0, 'reasons': reasons}, {'reply': 1, 'reasons': reasons}]}}]
        assert store_for(directory).state(run_id_for(KEY)).code == 'report_structure_plan_invalid'
    finally:
        engine.dispose()


def test_an_outcome_detail_is_recorded_once_and_a_different_outcome_conflicts(tmp_path):
    from stock_mates.research.report_admission import ReportRunUnavailable
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    store = store_for(tmp_path)
    admission, _ = admit(store)
    detail = {'stage': 'structure', 'repair': 'not_made', 'rejected': [{'reply': 0, 'reasons': ['plan:plan_too_large']}]}
    error = PlannerLedReportUnavailable('report_structure_plan_invalid')
    error.detail = detail
    store.finish(admission.run_id, error)
    store.record_outcome(admission.run_id, 'failed', 'report_structure_plan_invalid', detail)
    with pytest.raises(ReportRunUnavailable, match='^report_run_state_conflict$'):
        store.record_outcome(admission.run_id, 'failed', 'report_structure_plan_invalid')
    assert _outcomes(tmp_path, admission.run_id) == [
        {'event': 'outcome', 'disposition': 'failed', 'code': 'report_structure_plan_invalid', 'detail': detail}]
    # Any other failure records its code alone.
    other, _ = admit(store, run_id='d' * 32)
    store.finish(other.run_id, PlannerLedReportUnavailable('report_writer_unavailable'))
    assert _outcomes(tmp_path, other.run_id) == [
        {'event': 'outcome', 'disposition': 'failed', 'code': 'report_writer_unavailable'}]
