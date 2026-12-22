"""Fresh-process half of the CLI interrupt test; run as ``python -m tests.cli_interrupt_child <root>``.

Starts a background run through the CLI's ``report`` command (or, with ``menu``, through the guided
menu, answering its prompts and then confirming the stop) and, while its worker holds the
writer stage (just before the writer reservation), exits the whole process with ``os._exit``
from the main thread, as the CLI's confirmed Ctrl-C does. Nothing is drained or released.
"""
import _thread
from pathlib import Path
import sys
import threading
import time


def main(root, mode='report'):
    import signal
    # A real terminal Ctrl-C raises KeyboardInterrupt in the main thread; make that hold even when
    # the test runner started this process with SIGINT ignored.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    time.monotonic = lambda: 100.0
    from stock_mates.research import report_planner_led_runtime as runtime
    from tests.test_report_pool_direct_product import product_fixture
    from tests.test_report_admission import CLOCK, product
    from stock_mates.workbench.dependencies import WorkbenchDependencies
    from stock_mates.workbench import cli
    from tests.test_whole_filing_coverage import _issuer_identity
    root = Path(root)
    _engine, factory, build, directory, client = product_fixture(root)
    (root / 'build').write_text(build)
    at_writer, never = threading.Event(), threading.Event()
    append = runtime._append_report_event

    def hold_before_writer(path, event):
        if (event.get('stage'), event.get('outcome')) == ('writer', 'reserved'):
            at_writer.set()
            never.wait()
        append(path, event)

    runtime._append_report_event = hold_before_writer
    runner = product(factory, client, directory, build)
    deps = WorkbenchDependencies(session_factory=factory, engine=None, planner_led_runner=runner, clock=CLOCK)

    def interrupt_when_writing():
        assert at_writer.wait(60)
        _thread.interrupt_main()  # Ctrl-C; with no terminal attached the stop is confirmed at once

    threading.Thread(target=interrupt_when_writing, daemon=True).start()
    if mode == 'menu':
        import io
        from stock_mates.config import Settings

        class Terminal(io.StringIO):
            def isatty(self):
                return True
        # t, ticker, g, Enter to start; then 'y' confirms the stop when Ctrl-C arrives mid-run.
        answers = Terminal(f't\n{_issuer_identity().symbol}\ng\n\ny\n')
        cli.main([], compose=lambda: deps, reader=lambda: None, settings=lambda: Settings(_env_file=None),
                 env_file=lambda: None, stdin=answers)
    else:
        cli.main(['report', _issuer_identity().symbol, '--request-id', 'cli-interrupt'], compose=lambda: deps)
    raise SystemExit('the run was expected to be interrupted')


if __name__ == '__main__':
    main(*sys.argv[1:])
