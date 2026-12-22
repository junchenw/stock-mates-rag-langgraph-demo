from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from pathlib import Path
import shutil
import tempfile

# LiteLLM can load the checkout's .env during test collection. Keep settings
# fixtures independent of developer credentials while allowing explicit reads.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"

import pytest

from _offline_network_guard import configured_escape_hatches, collected_escape_hatches, initialize_collection_guard


def pytest_configure(config: pytest.Config) -> None:
    escapes = configured_escape_hatches(config)
    if escapes:
        joined = ", ".join(escapes)
        raise pytest.UsageError(f"network escape configuration is forbidden: {joined}")

    initialize_collection_guard()


def pytest_collection_modifyitems(items: Sequence[pytest.Item]) -> None:
    escapes = collected_escape_hatches(items)
    if escapes:
        joined = "; ".join(escapes)
        raise pytest.UsageError(f"per-test network exceptions are forbidden: {joined}")


@pytest.fixture
def short_tmp_path() -> Iterator[Path]:
    # Evaluation artifacts enforce PORTABLE_EVALUATION_PATH_LIMIT_V1; the default
    # per-user macOS tmp_path is too long to leave room for its modeled paths.
    root = Path(tempfile.mkdtemp(prefix="sm-", dir="/tmp")).resolve()
    try:
        yield root
    finally:
        shutil.rmtree(root)


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    # Timings are observations only; they never decide test or merge success.
    for outcome in ('passed', 'failed'):
        for report in terminalreporter.stats.get(outcome, ()):
            timings = [(name, value) for name, value in report.user_properties
                       if name.startswith('preparation_') or name == 'operator_process_seconds']
            if timings:
                terminalreporter.write_line(
                    report.nodeid + ': ' + ', '.join(f'{name}={value:.3f}' for name, value in timings)
                )


@pytest.fixture(autouse=True)
def _fresh_verification_memos():
    """The verification memos are process-global; keep tests order-independent."""
    from stock_mates.research import report_planner_led_receipt
    memos = [report_planner_led_receipt._VERIFIED_FILES]
    try:
        from stock_mates.workbench.modules.report_qa import service as report_qa
    except ModuleNotFoundError as error:  # a copy without the Workbench code (the CLI-only demo, #1379)
        if error.name != 'stock_mates.workbench.modules.report_qa':
            raise
    else:
        memos.append(report_qa._VIEWS)
    for memo in memos:
        memo.clear()
    yield
    for memo in memos:
        memo.clear()


@pytest.fixture(autouse=True)
def _release_operational_guards():
    """Admission holds a receipt directory's guard for the process lifetime (#1027); per test here."""
    yield
    import sys
    if 'stock_mates.research.report_admission' in sys.modules:
        from tests.report_run_helpers import release_all_operational_guards
        release_all_operational_guards()
