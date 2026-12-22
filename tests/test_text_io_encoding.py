"""Product text I/O is explicit UTF-8 with stable newlines, so Windows reads and writes the same bytes."""
import ast
import io
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "src" / "stock_mates"
MODE_CHARS = set("rwaxbt+U")


def _keywords(call):
    return {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg}


def _mode(call, position):
    value = call.args[position] if len(call.args) > position else _keywords(call).get("mode")
    return value.value if isinstance(value, ast.Constant) else "r"


def _is_text_open(call):
    function = call.func
    if isinstance(function, ast.Name) and function.id == "open":
        position = 1
    elif isinstance(function, ast.Attribute) and function.attr in ("fdopen", "open") and (
            function.attr == "fdopen" or (isinstance(function.value, ast.Name) and function.value.id == "io")):
        position = 1  # os.fdopen(fd, mode) and io.open(path, mode)
    elif isinstance(function, ast.Attribute) and function.attr == "open":
        first = call.args[0] if call.args else _keywords(call).get("mode")  # Path.open(mode); other .open methods take none
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str) and set(first.value) <= MODE_CHARS):
            return None
        position = 0
    else:
        return None
    mode = _mode(call, position)
    return mode if isinstance(mode, str) and "b" not in mode else None


def _violations():
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            keywords = _keywords(node)
            where = f"{path.relative_to(SOURCE)}:{node.lineno}"
            function = node.func
            attribute = function.attr if isinstance(function, ast.Attribute) else None
            if attribute in ("read_text", "write_text"):
                if "encoding" not in keywords:
                    found.append(f"{where} {attribute} has no encoding")
                if attribute == "write_text" and "newline" not in keywords:
                    found.append(f"{where} write_text has no newline")
                continue
            mode = _is_text_open(node)
            if mode is not None:
                if "encoding" not in keywords:
                    found.append(f"{where} text open has no encoding")
                if set(mode) & set("wax") and "newline" not in keywords:
                    found.append(f"{where} text write open has no newline")
                continue
            if attribute in ("run", "Popen", "check_output") and keywords.get("text") is not None:
                if "encoding" not in keywords:
                    found.append(f"{where} subprocess text has no encoding")
    return found


def test_product_text_io_names_its_encoding_and_newline():
    assert _violations() == []


def test_the_scan_flags_each_implicit_form(tmp_path, monkeypatch):
    sample = tmp_path / "stock_mates"
    sample.mkdir()
    (sample / "bad.py").write_text(
        "from pathlib import Path\nimport subprocess\n"
        "Path('a').read_text()\nPath('a').write_text('x')\nopen('a')\nopen('a', 'w')\nPath('a').open('a')\n"
        "subprocess.run(['x'], text=True)\n"
        "import io, os\nio.open('a', 'w')\nos.fdopen(1, 'w')\nPath('a').open(mode='a')\nos.fdopen(1, 'wb')\nopen('a', 'rb')\nPath('a').read_text(encoding='utf-8')\n"
        "open('a', 'w', encoding='utf-8', newline='\\n')\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(globals(), "SOURCE", sample)
    flagged = {int(line.split(" ")[0].split(":")[1]) for line in _violations()}
    assert flagged == {3, 4, 5, 6, 7, 8, 10, 11, 12}  # the binary and fully explicit lines 13-16 pass


@pytest.mark.parametrize("stream_name", ["stdout", "stderr"])
def test_console_output_is_utf8_when_redirected(monkeypatch, stream_name):
    """A redirected Windows stream defaults to cp1252, where the check and cross marks cannot be encoded."""
    from stock_mates.workbench import cli

    raw = io.BytesIO()
    legacy = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="\n", write_through=True)
    monkeypatch.setattr(sys, stream_name, legacy)
    monkeypatch.setattr(cli, "main", lambda: print("\u2713 \u2717 \u283f", file=getattr(sys, stream_name)) or 0)
    with pytest.raises(SystemExit) as stopped:
        cli.console()
    assert stopped.value.code == 0
    assert raw.getvalue() == "\u2713 \u2717 \u283f\n".encode("utf-8")


def test_init_writes_the_example_bytes_unchanged(tmp_path):
    from stock_mates.workbench.cli.init import run_init

    (tmp_path / ".env.example").write_bytes(b"A=1\nB=\xc3\xa9\n")
    target = tmp_path / "env"
    run_init(checkout=tmp_path, env_path=target, say=lambda _line: None)
    assert target.read_bytes() == b"A=1\nB=\xc3\xa9\n"


def test_a_piped_cli_process_prints_the_marks_whatever_the_code_page(monkeypatch):
    """The real redirected case: a child with a pipe for stdout and no UTF-8 environment override."""
    import os
    import subprocess

    for name in ("PYTHONUTF8", "PYTHONIOENCODING"):
        monkeypatch.delenv(name, raising=False)
    code = "from stock_mates.workbench.cli import utf8_console; utf8_console(); print('\\u2713 \\u2717 \\u283f')"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=120, env=dict(os.environ))
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.decode("utf-8").strip() == "✓ ✗ ⠿"
