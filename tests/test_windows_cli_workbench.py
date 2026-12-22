"""Windows wording for doctor/init (D3), the SQLite file URI and the offline CLI report path (#1363).

Platform-specific behaviour is chosen by one switch (``init.posix_permissions``) so both wordings are
tested on every platform; the loopback Workbench boot lives in .github/scripts/windows_smoke.py
because the required suite denies sockets.
"""
import json
import os
import sqlite3
import stat

import pytest

from stock_mates.workbench.cli import doctor, init
from tests.test_cli import SYMBOL, _git_checkout, _init, run_cli, plain_git  # noqa: F401


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(init, 'posix_permissions', lambda: False)


@pytest.fixture
def posix(monkeypatch):
    monkeypatch.setattr(init, 'posix_permissions', lambda: True)


def test_doctor_says_permissions_are_not_checked_on_windows(tmp_path, plain_git, windows):
    for mode in (0o600, 0o644):  # whatever mode Windows reports means nothing there
        (tmp_path / str(mode)).mkdir()
        repo, env_file = _git_checkout(tmp_path / str(mode), mode=mode)
        checks = {c.name: c for c in doctor.env_file_checks(env_file)}
        permissions = checks['.env permissions']
        assert permissions.status == 'ok'
        assert 'not checked on Windows' in permissions.detail and 'user profile ACLs' in permissions.detail
        assert 'chmod' not in permissions.detail and 'owner only' not in permissions.detail


def _checkout_with_example(tmp_path):
    from tests.test_cli import EXAMPLE
    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    (checkout / '.env.example').write_bytes(EXAMPLE.read_bytes())
    target = tmp_path / 'empty' / '.env'
    target.parent.mkdir()
    return checkout, target


def test_init_drops_the_owner_only_claim_on_windows(tmp_path, windows):
    checkout, target = _checkout_with_example(tmp_path)
    code, out, err = _init(checkout, target)
    assert code == 0, err
    assert f'Created {target} from .env.example; permissions are not checked on Windows' in out
    assert 'readable by you only' not in out and 'chmod' not in out
    assert 'user profile ACLs' in out


def test_whole_filing_database_opens_by_file_uri_with_special_characters(tmp_path):
    """A path with a space, '#' and '%' (and a drive letter on Windows) must survive the URI."""
    from stock_mates.research import whole_filing_characterization as module
    path = tmp_path / 'a b#c%e' / 'build.sqlite3'
    path.parent.mkdir()
    sqlite3.connect(path).close()
    uri = module.read_only_database_uri(path)
    assert uri.startswith('file:') and uri.endswith('?mode=ro&immutable=1')
    connection = sqlite3.connect(uri, uri=True)
    try:
        assert connection.execute('select 1').fetchone() == (1,)
    finally:
        connection.close()


def test_offline_report_then_reports_and_open_round_trip(tmp_path):
    """The Windows smoke's report leg: a fake-model report, listed and opened from its receipt."""
    from tests.test_cli import _deps, _product
    from tests.test_report_admission import product
    engine, factory, build, directory, client = _product(tmp_path / 'smoke')
    try:
        deps = _deps(factory, product(factory, client, directory, build), directory)
        code, out, err = run_cli(['report', SYMBOL.lower(), '--json'], deps=deps)
        assert code == 0, err
        done = json.loads(out)
        assert done['status'] == 'completed'
        code, out, err = run_cli(['reports', SYMBOL, '--json'], deps=deps)
        assert code == 0, err
        assert [run['run_id'] for run in json.loads(out)['runs']] == [done['run_id']]
        code, text, err = run_cli(['open', done['conversation_id'], '--format', 'markdown'], directory=directory)
        assert code == 0, err
        assert text.strip()
    finally:
        engine.dispose()


# Windows reports every file as mode 666, so the POSIX mode behaviour is collected only elsewhere.
if os.name != 'nt':

    def test_doctor_keeps_the_mode_check_off_windows(tmp_path, plain_git, posix):
        (tmp_path / 'loose').mkdir()
        (tmp_path / 'private').mkdir()
        _, loose = _git_checkout(tmp_path / 'loose', mode=0o644)
        warning = {c.name: c for c in doctor.env_file_checks(loose)}['.env permissions']
        assert warning.status == 'warn' and 'chmod 600 .env' in warning.detail
        _, private = _git_checkout(tmp_path / 'private', mode=0o600)
        assert {c.name: c for c in doctor.env_file_checks(private)}['.env permissions'].detail == 'owner only'

    def test_init_keeps_the_private_claim_and_mode_off_windows(tmp_path, posix):
        checkout, target = _checkout_with_example(tmp_path)
        code, out, err = _init(checkout, target)
        assert code == 0, err
        assert '(readable by you only)' in out
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
