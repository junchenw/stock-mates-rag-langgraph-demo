"""Portable advisory locks and no-follow opens (#1359); listed in .github/windows-tests.json."""
from __future__ import annotations

import errno
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from stock_mates import file_lock
from stock_mates.research.report_admission import (
    ReportBackendBusy, acquire_operational_guard, guard_held, release_operational_guard)
from stock_mates.sec_corpus import blob_store_lock

ACQUIRE = ('import sys\nfrom stock_mates.research.report_admission import acquire_operational_guard\n'
           'try:\n    acquire_operational_guard(sys.argv[1])\nexcept RuntimeError as e:\n    print(e)\n'
           'else:\n    print("acquired")\n')


def _child(code: str, *args: str) -> str:
    return subprocess.run([sys.executable, '-B', '-c', code, *args], capture_output=True, text=True,
                          encoding='utf-8', check=True, timeout=60).stdout.strip()


def test_a_second_backend_on_the_same_receipt_folder_is_refused(tmp_path):
    acquire_operational_guard(tmp_path)
    try:
        assert guard_held(tmp_path)
        assert _child(ACQUIRE, str(tmp_path)) == 'report_backend_already_running'
    finally:
        release_operational_guard(tmp_path, force=True)
    assert _child(ACQUIRE, str(tmp_path)) == 'acquired'


def test_a_child_that_exits_hard_releases_the_guard(tmp_path):
    code = ('import os, sys\nfrom stock_mates.research.report_admission import acquire_operational_guard\n'
            'acquire_operational_guard(sys.argv[1])\nsys.stdout.write("held\\n")\nsys.stdout.flush()\n'
            'sys.stdin.readline()\nos._exit(0)\n')
    child = subprocess.Popen([sys.executable, '-B', '-c', code, str(tmp_path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline().rstrip() == b'held'  # \r\n on Windows
        with pytest.raises(ReportBackendBusy, match='^report_backend_already_running$'):
            acquire_operational_guard(tmp_path)
        child.stdin.write(b'\n')
        child.stdin.flush()
        assert child.wait(60) == 0
    finally:
        child.kill()
        child.stdin.close()
        child.stdout.close()
    deadline = time.monotonic() + 10  # Windows releases a dead process's locks soon, not instantly
    while True:
        try:
            acquire_operational_guard(tmp_path)
            break
        except ReportBackendBusy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
    release_operational_guard(tmp_path, force=True)


def test_a_held_lock_refuses_a_non_blocking_request_with_blocking_io_error(tmp_path):
    path = tmp_path / 'x.lock'
    with path.open('a', encoding='utf-8') as first, path.open('a', encoding='utf-8') as second, \
            path.open('a', encoding='utf-8') as third:
        file_lock.lock(first, shared=True)
        file_lock.lock(second, shared=True, blocking=False)  # shared holders coexist
        with pytest.raises(BlockingIOError):
            file_lock.lock(third, blocking=False)
        file_lock.unlock(first)
        with pytest.raises(BlockingIOError):
            file_lock.lock(third.fileno(), blocking=False)
        file_lock.unlock(second)
        file_lock.lock(third.fileno(), blocking=False)
        with pytest.raises(BlockingIOError):
            file_lock.lock(first, shared=True, blocking=False)
        file_lock.unlock(third)


def test_blob_store_writers_share_and_cleanup_waits_for_them(tmp_path):
    order: list[str] = []
    entered = threading.Event()

    def cleanup():
        with blob_store_lock(tmp_path, exclusive=True):
            order.append('cleanup')
            entered.set()

    with blob_store_lock(tmp_path), blob_store_lock(tmp_path):  # two writers hold it shared together
        thread = threading.Thread(target=cleanup)
        thread.start()
        assert not entered.wait(0.3)
        order.append('writers done')
    thread.join(30)
    assert order == ['writers done', 'cleanup']


def _symlink_or_skip(target: Path, link: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError as error:  # Windows without Developer Mode cannot create symlinks
        pytest.skip(f'symlinks unavailable: {error}')


def test_open_nofollow_refuses_a_symlink_and_opens_a_regular_file(tmp_path):
    target = tmp_path / 'target'
    target.write_bytes(b'a\r\nb')
    fd = file_lock.open_nofollow(target, os.O_RDONLY)
    with os.fdopen(fd, 'rb') as stream:
        assert stream.read() == b'a\r\nb'  # binary on Windows too
    link = tmp_path / 'link'
    _symlink_or_skip(target, link)
    with pytest.raises(OSError) as raised:
        file_lock.open_nofollow(link, os.O_RDONLY)
    assert raised.value.errno == errno.ELOOP


def test_the_backend_guard_refuses_a_symlinked_guard_file(tmp_path):
    runs = tmp_path / 'runs'
    runs.mkdir()
    _symlink_or_skip(tmp_path / 'elsewhere', runs / '.backend.lock')
    with pytest.raises(OSError) as raised:
        acquire_operational_guard(tmp_path)
    assert raised.value.errno == errno.ELOOP
    assert not guard_held(tmp_path) and not (tmp_path / 'elsewhere').exists()
