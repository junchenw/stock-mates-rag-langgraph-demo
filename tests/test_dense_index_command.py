from __future__ import annotations

import pytest

from stock_mates import dense_index_command as command
from stock_mates.retrieval import artifact_publication


def test_atomic_publication_never_overwrites(tmp_path):
    target, temporary = tmp_path / "vectors.npy", tmp_path / "vectors.npy.partial"
    target.write_bytes(b"original")
    temporary.write_bytes(b"replacement")
    with pytest.raises(FileExistsError):
        artifact_publication.publish_file(temporary, target)
    assert target.read_bytes() == b"original"


def test_candidate_check_is_native_and_rejects_dirty_or_wrong_head(tmp_path):
    import subprocess
    def git(*args):
        return subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, text=True).stdout.strip()
    git("init")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-m", "fixture")
    head = git("rev-parse", "HEAD")
    command.candidate_identity(tmp_path, head)
    with pytest.raises(ValueError):
        command.candidate_identity(tmp_path, "0" * 40)
    (tmp_path / "unreviewed.py").write_text("synthetic")
    with pytest.raises(ValueError):
        command.candidate_identity(tmp_path, head)


def test_help_does_not_load_settings(monkeypatch, capsys):
    from stock_mates import config
    monkeypatch.setattr(config, "load_settings", lambda: pytest.fail("settings read by help"))
    with pytest.raises(SystemExit) as exit_info:
        command.main(["--help"])
    assert exit_info.value.code == 0
    assert "prepare" in capsys.readouterr().out


def test_import_is_passive_without_optional_dependencies():
    import subprocess
    import sys
    script = '''
import importlib.abc, sys, socket, ssl
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'openai', 'numpy', 'litellm'} or fullname == 'stock_mates.research.product_engine':
            raise AssertionError('optional runtime imported')
sys.meta_path.insert(0, Block())
socket.socket = lambda *a, **kw: (_ for _ in ()).throw(AssertionError('network forbidden'))
import stock_mates.dense_index_command
'''
    result = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_darwin_memory_probe_reads_reclaimable_vm_stat_pages(monkeypatch):
    import subprocess as process
    from types import SimpleNamespace
    output = ('Mach Virtual Memory Statistics: (page size of 16384 bytes)\n'
              'Pages free:                               1000.\nPages active:                             9.\n'
              'Pages inactive:                            200.\nPages speculative:                          30.\n')
    monkeypatch.setattr(command.sys, 'platform', 'darwin')
    monkeypatch.setattr(command.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout=output))
    assert command.available_memory_bytes() == 16384 * 1230
    monkeypatch.setattr(command.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='Pages free: 1.\n'))
    with pytest.raises(ValueError, match='dense_memory_unavailable'):
        command.available_memory_bytes()
    def failed(*a, **k):
        raise process.CalledProcessError(1, 'vm_stat')
    monkeypatch.setattr(command.subprocess, 'run', failed)
    with pytest.raises(ValueError, match='dense_memory_unavailable'):
        command.available_memory_bytes()
