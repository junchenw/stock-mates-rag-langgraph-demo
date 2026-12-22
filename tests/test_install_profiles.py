"""Install profiles (#1365): the CLI is the base install, the Workbench adds the `workbench` extra.

`uv sync --locked` installs the CLI and the report engine; `uv sync --locked --extra workbench` adds
the server packages (and the Workbench needs its built web page). Installing both is the Workbench
install. In the full development environment the CLI-only test reruns itself in a child pytest with
the server packages hidden; in a real CLI-only install (the CI step) it runs directly.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib

import pytest

REPOSITORY = Path(__file__).resolve().parents[1]
SERVER = ('fastapi', 'starlette', 'uvicorn')
ENGINE = {'langgraph', 'langgraph-checkpoint-sqlite', 'numpy', 'lancedb'}
CHILD = 'STOCK_MATES_TEST_SERVER_HIDDEN'

# Hide the server packages from imports and from find_spec, as if they were not installed.
_HIDE_SERVER = f'''
import importlib.util, sys
hidden = {SERVER!r}
sys.modules.update(dict.fromkeys(hidden))
_find = importlib.util.find_spec
importlib.util.find_spec = lambda name, *a: None if name.split('.')[0] in hidden else _find(name, *a)
import pytest
raise SystemExit(pytest.main(sys.argv[1:]))
'''


def _name(requirement):
    return re.split(r'[<>=!~ \[;]', requirement, maxsplit=1)[0].lower()


def _server_installed():
    return all(importlib.util.find_spec(name) is not None for name in ('fastapi', 'uvicorn'))


def test_the_cli_is_the_base_install_and_the_workbench_extra_adds_only_the_server_and_pdf():
    project = tomllib.loads((REPOSITORY / 'pyproject.toml').read_text(encoding='utf-8'))['project']
    base = {_name(item) for item in project['dependencies']}
    assert ENGINE <= base
    assert not base & set(SERVER) and 'reportlab' not in base
    extras = project['optional-dependencies']
    assert set(extras) == {'workbench', 'dev', 'pdf'}
    assert {_name(item) for item in extras['pdf']} == {'reportlab'}  # PDF export (#1433) is optional
    assert sorted(extras['workbench']) == sorted(['fastapi>=0.139,<1', 'uvicorn>=0.40,<1', 'stock-mates[pdf]'])
    assert 'stock-mates[pdf]' in extras['dev']  # the tests export PDFs


@pytest.fixture
def released_guards():
    from tests.report_run_helpers import release_all_operational_guards
    yield
    release_all_operational_guards()


def test_every_cli_command_runs_on_a_cli_only_install(tmp_path, released_guards):
    if _server_installed():
        assert os.environ.get(CHILD) is None, 'the child must not see the server packages'
        result = subprocess.run(
            [sys.executable, '-c', _HIDE_SERVER, '-q', '-p', 'no:cacheprovider', '--basetemp', str(tmp_path / 'child'),
             f'{Path(__file__).relative_to(REPOSITORY).as_posix()}::test_every_cli_command_runs_on_a_cli_only_install'],
            cwd=REPOSITORY, env={**os.environ, CHILD: '1'}, capture_output=True, text=True, encoding='utf-8',
            timeout=300, check=False)
        assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
        assert '1 passed' in result.stdout
        return
    for name in SERVER:
        with pytest.raises(ImportError):
            __import__(name)
    _run_every_cli_command(tmp_path)


def _run_every_cli_command(tmp_path):
    from stock_mates.workbench.cli import CONFIG, REFUSED
    from tests.test_cli import EXAMPLE, SYMBOL, _configured, _deps, _init, _product, run_cli, run_menu
    from tests.test_report_admission import product

    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    (checkout / '.env.example').write_bytes(EXAMPLE.read_bytes())
    code, out, err = _init(checkout, checkout / '.env')
    assert code == 0 and (checkout / '.env').is_file(), err

    (tmp_path / 'doctor').mkdir()
    configured = _configured(tmp_path / 'doctor')
    code, out, err = run_cli(['doctor'], settings=configured, directory=tmp_path / 'doctor' / 'receipts')
    assert code == 0, out + err
    included = importlib.util.find_spec('stock_mates.workbench.app') is not None  # absent in the CLI-only demo copy
    if included:
        assert '✓ Workbench: not installed' in out and '--extra workbench' in out
    else:
        assert '✓ Workbench: not included in this copy' in out

    engine, factory, build, directory, client = _product(tmp_path / 'engine')
    try:
        deps = _deps(factory, product(factory, client, directory, build), directory)
        code, out, err = run_cli(['report', SYMBOL, '--json'], deps=deps)
        assert code == 0, err
        done = json.loads(out)
        assert done['status'] == 'completed'
        code, out, err = run_cli(['reports', '--json'], deps=deps)
        assert code == 0, err
        assert [row['latest_report'] for row in json.loads(out)['companies']] == [done['conversation_id']]
        code, _, err = run_cli(['watchlist', 'add', 'ZZZZ'], deps=deps)
        assert code == REFUSED and 'watchlist_symbol_ineligible' in err  # the service's typed refusal
        code, out, err = run_cli(['watchlist', '--json'], deps=deps)
        assert code == 0 and json.loads(out) == [], err
        opened = []
        for reference in (done['conversation_id'], SYMBOL.lower()):  # by ID and by ticker
            code, out, err = run_cli(['open', reference, '--format', 'markdown'], directory=directory)
            assert code == 0 and out.startswith('# '), err
            opened.append(out)
        assert opened[0] == opened[1]
        saved = tmp_path / 'brief.pdf'  # #1433: the CLI-only install (with the dev extra) exports a PDF
        code, _, err = run_cli(['open', done['conversation_id'], '--format', 'pdf', '--out', str(saved)],
                               directory=directory)
        assert code == 0 and saved.read_bytes().startswith(b'%PDF-'), err
        assert run_menu('q\n', deps=deps, tmp_path=tmp_path)[0] == 0
    finally:
        engine.dispose()

    code, _, err = run_cli(['web'])
    assert code == CONFIG
    if included:
        assert 'workbench_not_installed' in err and 'uv sync --locked --extra workbench' in err
    else:
        assert 'workbench_not_included' in err


def test_web_refuses_without_a_traceback_when_the_workbench_code_is_not_in_this_copy(monkeypatch):
    """A copy without the Workbench package files (the CLI-only demo export) refuses `web` plainly."""
    from stock_mates.workbench.cli import CONFIG
    from tests.test_cli import run_cli
    monkeypatch.setitem(sys.modules, 'stock_mates.workbench.command', None)  # import raises ModuleNotFoundError
    code, _, err = run_cli(['web'])
    assert code == CONFIG
    assert 'workbench_not_included' in err and 'Traceback' not in err
    assert '--extra workbench' not in err and 'npm' not in err


@pytest.mark.parametrize('server', [True, False], ids=['server-installed', 'server-absent'])
def test_doctor_says_the_workbench_is_not_included_when_its_code_is_absent(tmp_path, monkeypatch, server):
    from stock_mates.workbench.cli.doctor import OK, workbench_checks
    real = importlib.util.find_spec

    def find_spec(name, *args):
        if name == 'stock_mates.workbench.app':
            return None
        if name in SERVER:
            return object() if server else None
        return real(name, *args)
    monkeypatch.setattr(importlib.util, 'find_spec', find_spec)
    [check] = workbench_checks(tmp_path)
    assert check.status == OK and check.detail.startswith('not included in this copy')
    assert '--extra workbench' not in check.detail and 'npm' not in check.detail


@pytest.mark.parametrize('built', [True, False], ids=['page-built', 'page-missing'])
def test_doctor_checks_the_workbench_page_only_when_the_workbench_is_installed(tmp_path, monkeypatch, built):
    from stock_mates.workbench.cli.doctor import OK, WARN, workbench_checks
    static = tmp_path / 'static'
    static.mkdir()
    if built:
        (static / 'index.html').write_text('<!doctype html>', encoding='utf-8')
    real = importlib.util.find_spec
    present = (*SERVER, 'stock_mates.workbench.app')  # the Workbench code and server packages are installed
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name, *a: object() if name in present else real(name, *a))
    [check] = workbench_checks(static)
    assert check.name == 'Workbench'
    if built:
        assert check.status == OK
    else:
        assert check.status == WARN and 'npm --prefix web ci && npm --prefix web run build' in check.detail
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name, *a: None if name == 'uvicorn'
                        else object() if name == 'stock_mates.workbench.app' else real(name, *a))
    [check] = workbench_checks(static)
    assert check.status == OK and check.detail.startswith('not installed')
