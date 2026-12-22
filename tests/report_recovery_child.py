"""Fresh-process halves of the #1027 recovery test; run as ``python -m tests.report_recovery_child``.

``crash``: build the fixture and die (``os._exit``, no cleanup or release) just before the
first writer request, after the planner and section-plan results are retained and
checkpointed. ``continue``: a new process takes the guard, reconciles and continues.
"""
import json
import os
from pathlib import Path
import sys
import time


def main(mode, root):
    time.monotonic = lambda: 100.0  # deterministic latency, as in the driver parity tests
    from tests.test_report_admission import CLOCK, KEY, product
    from tests.test_report_planner_led_runtime import AdaptiveClient
    root = Path(root)
    if mode == 'crash':
        from stock_mates.research import report_planner_led_runtime as runtime
        from tests.test_report_pool_direct_product import product_fixture
        _engine, factory, build, directory, client = product_fixture(root)
        (root / 'build').write_text(build)
        append = runtime._append_report_event

        def die_before_writer_reservation(path, event):
            if (event.get('stage'), event.get('outcome')) == ('writer', 'reserved'):
                os._exit(17)
            append(path, event)

        runtime._append_report_event = die_before_writer_reservation
        product(factory, client, directory, build).generate(
            'AAPL', clock=CLOCK, client_request_id=KEY)
        raise SystemExit('the run was expected to die before its writer request')
    from stock_mates.research.report_admission import ReportRunStore, acquire_operational_guard, run_id_for
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    engine = create_engine_for_path(root / 'source.sqlite3')
    client, stages = AdaptiveClient(), []
    complete = client.complete

    def recording(messages, *, controls):
        stages.append(controls.response_format['json_schema']['name'])
        return complete(messages, controls=controls)

    client.complete = recording
    directory = root / 'receipts'
    acquire_operational_guard(directory)
    run_id = run_id_for(KEY)
    before = ReportRunStore(directory, repository_root=Path.cwd()).state(run_id)
    reconciled = ReportRunStore(directory, repository_root=Path.cwd()).reconcile()
    receipt = product(create_session_factory(engine), client, directory,
                      (root / 'build').read_text()).continue_run(run_id, clock=CLOCK)
    after = ReportRunStore(directory, repository_root=Path.cwd()).state(run_id)
    print(json.dumps({'before': [before.disposition, before.ownership],
                      'reconciled': [reconciled['runs'][run_id].disposition, reconciled['runs'][run_id].ownership],
                      'after': [after.disposition, after.ownership], 'stages': stages,
                      'receipt_digest': receipt.receipt_digest}))
    engine.dispose()


if __name__ == '__main__':
    main(*sys.argv[1:])
