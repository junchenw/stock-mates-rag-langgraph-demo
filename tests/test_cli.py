"""`stockmates` CLI on the shared engine (#1323).

HTTP-level parity on the real product fixture with mocked providers; zero-network. The CLI is
driven through ``main`` with an injected composition, the same way the Workbench tests inject
dependencies into ``create_app``.
"""
import ast
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

import pytest

from tests.test_report_admission import CLOCK, product
from tests.test_whole_filing_coverage import _issuer_identity

REPOSITORY = Path(__file__).resolve().parents[1]
SYMBOL = _issuer_identity().symbol  # the product fixture's own issuer
CONVERSATION = '/api/v1/research/conversations/{conversation_id}'
RUN = '/api/v1/research/report-runs/{run_id}'


@pytest.fixture(autouse=True)
def _release_guards(monkeypatch):
    from tests.report_run_helpers import release_all_operational_guards
    monkeypatch.setattr(time, 'monotonic', lambda: 100.0)
    yield
    release_all_operational_guards()


def _product(root):
    from tests.test_report_pool_direct_product import product_fixture
    root.mkdir(parents=True, exist_ok=True)
    engine, factory, build, directory, client = product_fixture(root)
    return engine, factory, build, directory, client


def _deps(factory, runner, directory):
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    from stock_mates.workbench.dependencies import WorkbenchDependencies
    return WorkbenchDependencies(session_factory=factory, engine=None, planner_led_runner=runner, clock=CLOCK,
                                 planner_receipt_reader=PlannerReceiptReader(directory))


class Streams:
    def __init__(self):
        self.out, self.err = io.StringIO(), io.StringIO()


def run_cli(argv, *, deps=None, directory=None, settings=None, env_file=None, stdin=None):
    from stock_mates.workbench import cli
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    streams = Streams()
    code = cli.main(argv, compose=(lambda: deps) if deps is not None else _no_compose,
                    reader=(lambda: PlannerReceiptReader(directory)) if directory is not None else (lambda: None),
                    settings=(lambda: settings) if settings is not None else _no_settings,
                    env_file=lambda: env_file, out=streams.out, err=streams.err,
                    stdin=stdin or io.StringIO(''), poll=0.01)
    return code, streams.out.getvalue(), streams.err.getvalue()


def _no_compose():
    raise AssertionError('this command must not compose the engine')


def _no_settings():
    raise AssertionError('this command must not load settings')


def _http_app(deps):
    from stock_mates.workbench.app import create_app
    return create_app(deps, serve_spa=False, enabled_features=frozenset({'qa'}))


def _endpoint(app, path, method='GET'):
    from tests.test_workbench_api import _endpoint
    return _endpoint(app, path, method)


def _cli_report(root, request_id='same-key'):
    engine, factory, build, directory, client = _product(root)
    deps = _deps(factory, product(factory, client, directory, build), directory)
    code, out, err = run_cli(['report', SYMBOL.lower(), '--request-id', request_id, '--json'], deps=deps)
    return code, json.loads(out), err, directory, engine, factory, build


# Parity -------------------------------------------------------------------------------------

def test_the_rendered_report_carries_every_claim_citation_limitation_and_the_notice_verbatim(tmp_path):
    from stock_mates.workbench.cli.render import load_report, render_markdown
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    code, done, err, directory, engine, _, _ = _cli_report(tmp_path)
    engine.dispose()
    assert code == 0, err
    view, answer, _ = load_report(PlannerReceiptReader(directory), done['conversation_id'])
    text = render_markdown(view, answer)
    assert view.outputs and view.limitations
    for output in view.outputs:
        assert output.display_text in text
        for citation_id in output.citation_ids:
            assert f'[{citation_id}] Source · ' in text
    for limitation in view.limitations:
        assert limitation in text
    assert view.notice in text and view.evidence_cutoff in text
    for section in view.sections:
        assert f'## {section.title}' in text


def test_open_refuses_unknown_retired_and_unconfigured_reports(tmp_path):
    from stock_mates.workbench.cli import CONFIG, REFUSED
    directory = tmp_path / 'receipts'
    directory.mkdir()
    assert run_cli(['open', 'a' * 64], directory=directory)[0] == REFUSED
    code, _, err = run_cli(['open', SYMBOL], directory=directory)
    assert code == REFUSED and 'conversation_not_found' in err
    code, _, err = run_cli(['open', SYMBOL])
    assert code == CONFIG and 'report_folder_unconfigured' in err


# Another backend owns the report folder --------------------------------------------------

GUARD_CHILD = '''
import sys
from stock_mates.research.report_admission import acquire_operational_guard
acquire_operational_guard(sys.argv[1])
print('held', flush=True)
sys.stdin.read()
'''


def test_while_workbench_runs_only_open_and_doctor_work(tmp_path):
    from stock_mates.workbench.cli import CONFIG
    from tests.test_report_pool_direct_product import settings
    from tests.report_run_helpers import release_all_operational_guards
    code, done, err, directory, engine, _, _ = _cli_report(tmp_path / 'run')
    engine.dispose()
    release_all_operational_guards()
    (tmp_path / 'sec-corpus').mkdir()
    configured = settings(tmp_path, external_artifacts_root=tmp_path / 'run', report_receipt_directory='receipts',
                          sec_corpus_root=tmp_path / 'sec-corpus')
    before = {p.name: p.read_bytes() for p in (directory / 'runs').iterdir()}
    child = subprocess.Popen([sys.executable, '-B', '-c', GUARD_CHILD, str(directory)], cwd=REPOSITORY,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == 'held'
        for argv in (['report', SYMBOL], ['continue', done['run_id']], ['reports'], ['watchlist']):
            code, _, err = _busy(argv, configured)
            assert code == CONFIG and 'report_backend_already_running' in err, (argv, err)
        code, out, err = run_cli(['open', done['conversation_id'], '--format', 'markdown'], directory=directory)
        assert code == 0 and out.startswith('# '), err
        code, out, _ = run_cli(['doctor', '--json'], directory=directory, settings=configured)
        checks = {c['name']: c for c in json.loads(out)['checks']}
        assert checks['Report folder free']['status'] == 'fail' and code == CONFIG
        assert {p.name: p.read_bytes() for p in (directory / 'runs').iterdir()} == before
    finally:
        child.stdin.close()
        child.wait(timeout=30)


def _busy(argv, configured):
    """Run a command whose composition is the real Workbench startup on ``configured``."""
    from stock_mates.workbench import cli
    from stock_mates.workbench import lifecycle
    streams = Streams()
    code = cli.main(argv, compose=lambda: lifecycle.build_dependencies(configured), reader=lambda: None,
                    settings=lambda: configured, env_file=lambda: None, out=streams.out, err=streams.err,
                    stdin=io.StringIO(''), poll=0.01)
    return code, streams.out.getvalue(), streams.err.getvalue()


# Interrupt and Continue --------------------------------------------------------------------

# Exit codes and messages -------------------------------------------------------------------

def test_refusals_and_failures_map_to_exit_codes_with_a_next_step(tmp_path):
    from stock_mates.workbench.cli import FAILED, REFUSED
    from stock_mates.workbench.cli.messages import explain
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        runner = product(factory, client, directory, build)
        deps = _deps(factory, runner, directory)
        code, _, err = run_cli(['report', SYMBOL, '--request-id', 'not a valid id'], deps=deps)
        assert code == REFUSED and 'report_client_request_id_invalid' in err and 'Next:' in err

        def failing(store, run_id, **kwargs):
            store.finish(run_id, ValueError('report_writer_unavailable'))
            raise ValueError('report_writer_unavailable')
        runner.run_owned = failing
        code, out, err = run_cli(['report', SYMBOL, '--json'], deps=_deps(factory, runner, directory))
        assert code == FAILED and json.loads(out)['failure_code'] == 'report_writer_unavailable'
        assert explain('report_writer_unavailable')[0] in err
    finally:
        engine.dispose()


def test_every_engine_and_startup_code_has_a_message_and_next_step():
    from stock_mates.workbench.cli.messages import EXACT, known
    from stock_mates.research.report_runs import REPORT_CODES
    startup = {'model_not_selected', 'report_backend_already_running', 'report_preparation_configuration_invalid',
               'planner_receipt_destination_invalid', 'planner_client_binding_invalid', 'report_llm_backend_invalid',
               'report_llm_backend_effort_invalid', 'report_section_contract_invalid',
               'report_generation_configuration_required', 'report_generation_unavailable', 'report_run_failed'}
    missing = sorted(code for code in REPORT_CODES | startup if not known(code))
    assert missing == []
    assert all(text and action for text, action in EXACT.values())


def test_model_not_selected_lists_the_menu_and_exits_2():
    from stock_mates.workbench.cli import CONFIG
    from stock_mates.config import ModelNotSelected

    def compose():
        raise ModelNotSelected('STOCK_MATES_LLM_MODEL is not set. Pick one of: a, b.')
    streams = Streams()
    from stock_mates.workbench import cli
    code = cli.main(['report', SYMBOL], compose=compose, reader=lambda: None, settings=_no_settings,
                    env_file=lambda: None, out=streams.out, err=streams.err)
    assert code == CONFIG and 'Pick one of' in streams.err.getvalue()


# reports and watchlist ---------------------------------------------------------------------

# doctor -----------------------------------------------------------------------------------

SECRET = 'sentinel-secret-value-1323'


def _configured(tmp_path, **updates):
    from tests.test_report_pool_direct_product import settings
    (tmp_path / 'sec-corpus').mkdir(exist_ok=True)
    (tmp_path / 'receipts').mkdir(exist_ok=True)
    values = dict(external_artifacts_root=tmp_path, report_receipt_directory='receipts',
                  sec_corpus_root=tmp_path / 'sec-corpus', openai_api_key=SECRET)
    return settings(tmp_path, **{**values, **updates})


@pytest.mark.parametrize('update, named', [
    ({}, None), ({'llm_model': None}, 'STOCK_MATES_LLM_MODEL'),
    ({'embedding_model': None}, 'STOCK_MATES_EMBEDDING_MODEL'),
    ({'openai_api_key': None}, 'STOCK_MATES_OPENAI_API_KEY'), ({'sec_user_agent': None}, 'STOCK_MATES_SEC_USER_AGENT'),
    ({'external_artifacts_root': None}, 'STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT'),
    ({'report_writer_effort': 'not-an-effort'}, 'report_llm_backend_effort_invalid')],
    ids=['complete', 'llm', 'embedding', 'key', 'sec-contact', 'root', 'effort'])
def test_doctor_names_each_missing_setting_and_agrees_with_startup(tmp_path, monkeypatch, update, named):
    from stock_mates.config import ModelNotSelected
    from stock_mates.workbench import lifecycle
    from tests.report_run_helpers import release_all_operational_guards
    for name in [n for n in os.environ if n.startswith('STOCK_MATES_')]:
        monkeypatch.delenv(name)  # so a name can only appear because doctor reports it
    configured = _configured(tmp_path, **update)
    code, out, err = run_cli(['doctor'], settings=configured, directory=tmp_path / 'receipts')
    assert SECRET not in out + err
    try:
        deps = lifecycle.build_dependencies(configured)
    except (ModelNotSelected, ValueError):
        enabled = False
    else:
        enabled = deps.planner_led_runner is not None
        deps.shutdown()
    release_all_operational_guards()
    assert (code == 0) == enabled == (not update), out
    if named:
        assert named in out
    assert 'Run `stockmates doctor`' not in out  # doctor never sends the user back to itself
    if update.get('report_writer_effort'):
        assert 'STOCK_MATES_REPORT_WRITER_EFFORT is not allowed' in out


@pytest.fixture
def plain_git(monkeypatch, tmp_path):
    """git with no global or system configuration and an empty home, so neither a developer's config nor git's
    default excludes file ($XDG_CONFIG_HOME/git/ignore, else ~/.config/git/ignore) can change the result."""
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.config'))
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    for name in [n for n in os.environ if n.startswith('GIT_') and n not in {'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM'}]:
        monkeypatch.delenv(name)


def _git_checkout(tmp_path, *, ignored=True, tracked=False, mode=0o600):
    repo = tmp_path / 'checkout'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    if ignored:
        (repo / '.gitignore').write_text('.env\n', encoding='utf-8')
    env_file = repo / '.env'
    env_file.write_text(f'STOCK_MATES_OPENAI_API_KEY={SECRET}\n', encoding='utf-8')
    env_file.chmod(mode)
    if tracked:
        subprocess.run(['git', '-C', str(repo), 'add', '-f', '.env'], check=True)
    return repo, env_file


@pytest.mark.parametrize('ignored, tracked, mode, status', [
    (True, False, 0o600, {'.env git-ignored': 'ok', '.env permissions': 'ok'}),
    (False, False, 0o600, {'.env git-ignored': 'fail', '.env permissions': 'ok'}),
    (True, True, 0o600, {'.env not tracked': 'fail', '.env permissions': 'ok'}),
    (True, False, 0o644, {'.env git-ignored': 'ok', '.env permissions': 'warn'}),
])
def test_doctor_checks_env_file_privacy_without_reading_it(tmp_path, plain_git, ignored, tracked, mode, status):
    from stock_mates.workbench.cli.doctor import env_file_checks
    repo, env_file = _git_checkout(tmp_path, ignored=ignored, tracked=tracked, mode=mode)
    checks = env_file_checks(env_file)
    assert {c.name: c.status for c in checks} == status
    assert all(SECRET not in c.detail for c in checks)
    if mode & stat.S_IRWXO:
        assert 'chmod 600 .env' in ' '.join(c.detail for c in checks)


def test_doctor_reports_environment_overrides_by_name_only(tmp_path, monkeypatch):
    monkeypatch.setenv('STOCK_MATES_OPENAI_API_KEY', SECRET)
    code, out, err = run_cli(['doctor', '--json'], settings=_configured(tmp_path), directory=tmp_path / 'receipts')
    checks = {c['name']: c for c in json.loads(out)['checks']}
    assert 'STOCK_MATES_OPENAI_API_KEY' in checks['Environment overrides']['detail']
    assert SECRET not in out + err and code == 0
    assert checks['.env file']['status'] == 'warn'


def test_doctor_reports_an_unreachable_local_embedding_server(tmp_path, monkeypatch):
    from stock_mates.workbench.cli.doctor import local_embedding_check
    from stock_mates.llm import embeddings
    seen = []

    def unreachable(settings, pricing):
        seen.append(pricing.model)
        raise ValueError('dense_local_server_unavailable')
    monkeypatch.setattr(embeddings, 'embedding_adapter', unreachable)
    from tests.model_selection import models
    configured = _configured(tmp_path, **models(embedding='local/voyage-4-nano'),
                             local_embedding_url='http://127.0.0.1:9', local_embedding_model_path=tmp_path / 'm.gguf')
    (tmp_path / 'm.gguf').write_bytes(b'')
    checks = local_embedding_check(configured)
    assert [c.status for c in checks] == ['fail'] and 'dense_local_server_unavailable' in checks[0].detail
    assert seen and local_embedding_check(_configured(tmp_path)) == []  # hosted embeddings: no probe


# Boundary ---------------------------------------------------------------------------------

# dense_contracts and llm.embeddings serve only doctor's loopback preflight of a local embedding server;
# llm.model_profiles only its message naming the allowed efforts; research.report_view only the readable view's
# limitation order (reader_presentation, display only, #1378). #1500: `retrieve` enters the engine only through
# research.question_retrieval and `ask` only through the Workbench's own Q&A service, as other commands use theirs.
ALLOWED = ('stock_mates.workbench.cli', 'stock_mates.config', 'stock_mates.research.report_runs',
           'stock_mates.research.report_admission', 'stock_mates.research.report_planner_led_receipt',
           'stock_mates.research.planner_led_report_view', 'stock_mates.research.saved_journey',
           'stock_mates.research.answer_views', 'stock_mates.research.report_source_first_runtime',
           'stock_mates.workbench.lifecycle', 'stock_mates.workbench.dependencies', 'stock_mates.workbench.command',
           'stock_mates.workbench.config',
           'stock_mates.workbench.errors', 'stock_mates.workbench.modules.companies.service',
           'stock_mates.workbench.modules.watchlist.service', 'stock_mates.retrieval.dense_contracts',
           'stock_mates.llm.embeddings', 'stock_mates.llm.model_profiles', 'stock_mates.research.report_view',
           'stock_mates.research.question_retrieval', 'stock_mates.workbench.modules.report_qa.service')


def test_the_cli_imports_no_planner_retrieval_writer_check_or_prompt_module():
    found = set()
    for path in (REPOSITORY / 'src/stock_mates/workbench/cli').glob('*.py'):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('stock_mates'):
                found.add(node.module)
            elif isinstance(node, ast.Import):
                found |= {a.name for a in node.names if a.name.startswith('stock_mates')}
    assert sorted(m for m in found if not any(m == a or m.startswith(a + '.') for a in ALLOWED)) == []


def test_doctor_reports_invalid_settings_by_name_without_their_value(tmp_path):
    from stock_mates.workbench.cli import CONFIG
    from stock_mates.config import Settings

    def invalid():
        return Settings(_env_file=None, paid_check_workers=SECRET)
    from stock_mates.workbench import cli
    streams = Streams()
    code = cli.main(['doctor', '--json'], compose=_no_compose, reader=lambda: None, settings=invalid,
                    env_file=lambda: None, out=streams.out, err=streams.err)
    out, err = streams.out.getvalue(), streams.err.getvalue()
    checks = {c['name']: c for c in json.loads(out)['checks']}
    assert code == CONFIG and checks['Settings']['status'] == 'fail'
    assert 'STOCK_MATES_PAID_CHECK_WORKERS' in checks['Settings']['detail'] and SECRET not in out + err


def test_doctor_creates_no_folder_or_file(tmp_path):
    configured = _configured(tmp_path)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob('*'))
    code, out, err = run_cli(['doctor'], settings=configured)
    assert code == 0, out
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob('*')) == before


def test_an_unreadable_run_status_while_following_exits_4_with_its_code(tmp_path):
    from stock_mates.workbench.cli import FAILED
    from stock_mates.research import report_runs
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        original = report_runs.ReportRuns.view

        def broken(self, run_id):
            raise ValueError('report_run_journal_invalid')
        runs_view = {'calls': 0}

        def flaky(self, run_id):
            runs_view['calls'] += 1
            return original(self, run_id) if runs_view['calls'] == 1 else broken(self, run_id)
        report_runs.ReportRuns.view = flaky
        try:
            code, _, err = run_cli(['report', SYMBOL], deps=_deps(factory, product(factory, client, directory, build),
                                                                   directory))
        finally:
            report_runs.ReportRuns.view = original
        assert code == FAILED and 'report_run_journal_invalid' in err
    finally:
        engine.dispose()


def test_doctor_warns_on_a_dangling_env_file_instead_of_failing(tmp_path, plain_git):
    from stock_mates.workbench.cli.doctor import env_file_checks
    repo, env_file = _git_checkout(tmp_path)
    env_file.unlink()
    env_file.symlink_to(tmp_path / 'missing')
    statuses = {c.name: c.status for c in env_file_checks(env_file)}
    assert statuses['.env permissions'] == 'warn'


def test_doctor_asks_the_repository_that_holds_the_env_file(tmp_path, plain_git):
    """A worktree's .env lives in the primary checkout: Git is asked there, never in the package's checkout."""
    from stock_mates.workbench.cli.doctor import env_file_checks
    repo, env_file = _git_checkout(tmp_path)
    other = tmp_path / 'worktree'
    other.mkdir()
    subprocess.run(['git', 'init', '-q', str(other)], check=True)
    assert {c.name: c.status for c in env_file_checks(env_file)}['.env git-ignored'] == 'ok'
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / '.env').write_text('')
    (outside / '.env').chmod(0o600)
    assert {c.name: c.status for c in env_file_checks(outside / '.env')}['.env git-ignored'] == 'warn'


def test_a_preparation_refusal_in_the_background_exits_3(tmp_path):
    from stock_mates.workbench.cli import REFUSED
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        runner = product(factory, client, directory, build)

        def refused(store, run_id, **kwargs):
            store.finish(run_id, ValueError('report_sec_unavailable'))
            raise ValueError('report_sec_unavailable')
        runner.run_owned = refused
        code, out, err = run_cli(['report', SYMBOL, '--json'], deps=_deps(factory, runner, directory))
        assert code == REFUSED and json.loads(out)['failure_code'] == 'report_sec_unavailable'
    finally:
        engine.dispose()


def test_one_unreadable_status_poll_is_retried(tmp_path, monkeypatch):
    from stock_mates.research import report_runs
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        original, calls = report_runs.ReportRuns.view, {'n': 0}

        def once_unreadable(self, run_id):
            calls['n'] += 1
            if calls['n'] == 2:
                raise ValueError('report_run_journal_invalid')
            return original(self, run_id)
        monkeypatch.setattr(report_runs.ReportRuns, 'view', once_unreadable)
        code, out, err = run_cli(['report', SYMBOL, '--json'], deps=_deps(factory, product(factory, client, directory,
                                                                                            build), directory))
        assert code == 0 and json.loads(out)['status'] == 'completed', err
    finally:
        engine.dispose()


def test_reports_refuses_an_invalid_ticker_with_exit_3(tmp_path):
    from stock_mates.workbench.cli import REFUSED
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        code, _, err = run_cli(['reports', 'not a ticker!'], deps=_deps(factory, product(factory, client, directory,
                                                                                          build), directory))
        assert code == REFUSED and 'company_symbol_invalid' in err and 'Next:' in err
    finally:
        engine.dispose()


@pytest.mark.parametrize('evidence, expected', [
    ({'metric': 'revenues', 'fiscal_year': 2026, 'fiscal_period': 'Q3', 'value': '999', 'unit': 'USD',
      'form': '10-Q', 'accession': 'A-1', 'period_start': '2026-07-01', 'period_end': '2026-09-30'},
     'revenues · FY2026 Q3 · 999 USD · 10-Q A-1 · 2026-07-01 to 2026-09-30'),
    ({'metric': 'segment:revenues:X', 'value': '5', 'unit': 'USD', 'form': '10-K', 'accession': 'A-2'},
     'segment:revenues:X · 5 USD · 10-K A-2'),
], ids=['quarter', 'segment'])
def test_structured_sources_show_only_the_fields_present(evidence, expected):
    from types import SimpleNamespace
    from stock_mates.workbench.cli.render import _evidence
    lines = _evidence(SimpleNamespace(access_class='structured_observations', evidence=evidence))
    assert lines == [expected] and 'None' not in lines[0]


# Guided menu and init (#1324) ----------------------------------------------------------------

class Terminal(io.StringIO):
    """Scripted answers that look like a terminal, so the menu runs."""
    def isatty(self):
        return True


def run_menu(answers, *, deps, tmp_path, directory=None):
    """The menu with fixed inputs: unconfigured settings (doctor says not ready), no .env."""
    from stock_mates.workbench import cli
    from stock_mates.config import Settings
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    streams = Streams()
    code = cli.main([], compose=lambda: deps,
                    reader=(lambda: PlannerReceiptReader(directory)) if directory is not None else (lambda: None),
                    settings=lambda: Settings(_env_file=None, llm_model=None, embedding_model=None,
                                              database_path=tmp_path / 'unused.sqlite3'),
                    env_file=lambda: None, out=streams.out, err=streams.err, stdin=Terminal(answers), poll=0.01)
    return code, streams.out.getvalue(), streams.err.getvalue()


def _verified(factory):
    from tests.test_workbench_financials import _store_identity
    with factory() as session:  # SEC-submissions provenance, as preparation records it
        _store_identity(session)
        session.commit()


def test_menu_refusal_returns_to_the_menu_and_other_actions_work(tmp_path):
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        deps = _deps(factory, product(factory, client, directory, build), directory)
        code, out, err = run_menu('w\na\nZZZZ\nr\nd\nx\nq\n', deps=deps, tmp_path=tmp_path)
        assert code == 0
        assert 'watchlist_symbol_ineligible' in err and 'Next:' in err
        assert out.count('Stock Mates —') >= 2  # the menu came back after the refusal
        assert f'{SYMBOL:<8} 0 report(s)' in out  # r: the fixture's company, nothing generated yet
        assert 'not ready: press d for details' in out and 'Not ready: fix the' in out  # header, then d
        assert 'Choose a number or one of t, r, w, d, q.' in out
    finally:
        engine.dispose()


def test_menu_quits_at_end_of_input_and_on_ctrl_c_at_a_prompt(tmp_path):
    from stock_mates.workbench.cli import STOPPED

    class Interrupted(Terminal):
        def readline(self, *args):
            raise KeyboardInterrupt
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        deps = _deps(factory, product(factory, client, directory, build), directory)
        assert run_menu('', deps=deps, tmp_path=tmp_path)[0] == 0
        from stock_mates.workbench import cli
        from stock_mates.config import Settings
        streams = Streams()
        code = cli.main([], compose=lambda: deps, reader=lambda: None, settings=lambda: Settings(_env_file=None),
                        env_file=lambda: None, out=streams.out, err=streams.err, stdin=Interrupted(''))
        assert code == STOPPED and 'Stopped.' in streams.err.getvalue()
    finally:
        engine.dispose()


def test_menu_without_a_terminal_prints_the_commands_and_exits_2():
    from stock_mates.workbench.cli import CONFIG
    code, out, err = run_cli([])  # StringIO stdin is not a terminal; nothing is composed or loaded
    assert code == CONFIG and 'stockmates report <TICKER>' in err


def test_unknown_commands_still_error():
    from stock_mates.workbench import cli
    with pytest.raises(SystemExit) as caught:
        cli.main(['nosuch'], compose=_no_compose, reader=lambda: None, settings=_no_settings, env_file=lambda: None,
                 out=io.StringIO(), err=io.StringIO())
    assert caught.value.code == 2


def test_ctrl_c_while_the_menu_runs_a_report_confirms_then_exits_and_continues(tmp_path):
    from stock_mates.workbench.cli import STOPPED
    from stock_mates.research.report_admission import ReportRunStore, acquire_operational_guard
    from stock_mates.storage.db import create_engine_for_path, create_session_factory
    from tests.test_report_planner_led_runtime import AdaptiveClient
    root = tmp_path / 'run'
    root.mkdir()
    child = subprocess.run([sys.executable, '-B', '-m', 'tests.cli_interrupt_child', str(root), 'menu'],
                           cwd=REPOSITORY, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert child.returncode == STOPPED, child.stderr[-2000:]
    assert 'Stop now?' in child.stderr and 'stockmates continue' in child.stderr
    directory = root / 'receipts'
    acquire_operational_guard(directory)
    store = ReportRunStore(directory, repository_root=REPOSITORY)
    store.reconcile()
    [run_id] = [admission.run_id for admission in store.admissions()]
    engine = create_engine_for_path(root / 'source.sqlite3')
    factory = create_session_factory(engine)
    try:
        deps = _deps(factory, product(factory, AdaptiveClient(), directory, (root / 'build').read_text()), directory)
        code, out, err = run_cli(['continue', run_id, '--json'], deps=deps)
        assert code == 0 and json.loads(out)['status'] == 'completed', err
    finally:
        engine.dispose()


EXAMPLE = REPOSITORY / '.env.example'


def _init(checkout, target):
    from stock_mates.workbench import cli
    streams = Streams()
    code = cli.main(['init'], compose=_no_compose, reader=lambda: None, settings=_no_settings,
                    env_file=lambda: None, env_target=lambda: target, checkout=lambda: checkout,
                    out=streams.out, err=streams.err)
    return code, streams.out.getvalue(), streams.err.getvalue()


def test_init_creates_the_env_file_once_privately_in_an_empty_folder(tmp_path):
    from stock_mates.config import llm_models
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    (checkout / '.env.example').write_bytes(EXAMPLE.read_bytes())
    target = tmp_path / 'empty' / '.env'
    target.parent.mkdir()
    code, out, err = _init(checkout, target)
    assert code == 0, err
    assert target.read_bytes() == EXAMPLE.read_bytes()
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    for model in [*llm_models(), *EMBEDDING_MODELS]:
        assert f'    {model}' in out
    assert 'STOCK_MATES_OPENAI_API_KEY' in out and 'STOCK_MATES_ANTHROPIC_API_KEY' in out
    assert 'there is no default' in out and '(default)' not in out
    assert 'stockmates doctor' in out


def test_init_never_overwrites_or_reveals_an_existing_env_file(tmp_path):
    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    (checkout / '.env.example').write_bytes(EXAMPLE.read_bytes())
    target = tmp_path / '.env'
    target.write_text(f'STOCK_MATES_ANTHROPIC_API_KEY={SECRET}\n')
    before = target.read_bytes()
    code, out, err = _init(checkout, target)
    assert code == 0 and 'left unchanged' in out
    assert target.read_bytes() == before and SECRET not in out + err


def test_init_refuses_outside_a_checkout(tmp_path):
    from stock_mates.workbench.cli import CONFIG
    code, out, err = _init(None, tmp_path / '.env')
    assert code == CONFIG and 'init_checkout_required' in err and not (tmp_path / '.env').exists()


def test_local_env_path_names_the_file_discovery_finds(tmp_path, plain_git):
    from stock_mates.config import discover_local_env_file, local_env_path
    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    assert local_env_path(cwd=repo) == (repo / '.env').resolve() and discover_local_env_file(cwd=repo) is None
    (repo / '.env').write_text('')
    assert discover_local_env_file(cwd=repo) == local_env_path(cwd=repo).resolve()
    assert local_env_path(cwd=tmp_path) is None  # not a git checkout


def test_first_run_is_four_commands_and_one_edit(tmp_path, monkeypatch, plain_git):
    """Acceptance 1: uv sync (the environment this test runs in), init, edit .env, doctor, report."""
    from stock_mates.config import Settings
    for name in [n for n in os.environ if n.startswith('STOCK_MATES_')]:
        monkeypatch.delenv(name)
    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
    (checkout / '.gitignore').write_text('.env\n')
    (checkout / '.env.example').write_bytes(EXAMPLE.read_bytes())
    env_path = checkout / '.env'
    commands = 1  # uv sync
    code, out, err = _init(checkout, env_path)
    commands += 1
    assert code == 0, err
    root = tmp_path / 'data'
    (root / 'receipts').mkdir(parents=True)
    (root / 'sec-corpus').mkdir()
    # The one edit: fill in the listed settings (sentinel key; never printed).
    from tests.model_selection import models
    filled = {'STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT': root, 'STOCK_MATES_SEC_USER_AGENT': 'Test Suite test@example.com',
              'STOCK_MATES_LLM_MODEL': models()['llm_model'], 'STOCK_MATES_EMBEDDING_MODEL': models()['embedding_model'],
              'STOCK_MATES_OPENAI_API_KEY': SECRET, 'STOCK_MATES_REPORT_RECEIPT_DIRECTORY': 'receipts',
              'STOCK_MATES_SEC_CORPUS_ROOT': root / 'sec-corpus', 'STOCK_MATES_DATABASE_PATH': root / 'app.sqlite3'}
    env_path.write_text(env_path.read_text() + ''.join(f'{k}={v}\n' for k, v in filled.items()))
    code, out_doctor, err_doctor = run_cli(['doctor'], settings=Settings(_env_file=env_path), env_file=env_path)
    commands += 1
    assert code == 0, out_doctor
    engine, factory, build, directory, client = _product(tmp_path / 'engine')
    try:
        deps = _deps(factory, product(factory, client, directory, build), directory)
        code, out_report, err_report = run_cli(['report', SYMBOL], deps=deps)
        commands += 1
        assert code == 0, err_report
    finally:
        engine.dispose()
    assert commands == 4  # the documented sequence, each step above asserted to succeed
    assert SECRET not in out + err + out_doctor + err_doctor + out_report + err_report


def test_reports_json_keeps_its_fields_and_the_menu_composes_only_after_actions(tmp_path):
    engine, factory, build, directory, client = _product(tmp_path)
    try:
        calls = []
        base = _deps(factory, product(factory, client, directory, build), directory)

        def counted():
            calls.append(1)
            return base
        assert run_cli(['report', SYMBOL], deps=base)[0] == 0
        code, out, _ = run_cli(['reports', '--json'], deps=base)
        assert set(json.loads(out)['companies'][0]) == {
            'symbol', 'identity', 'reports', 'report_status', 'latest_report', 'latest_cutoff', 'preparation'}
        from stock_mates.workbench import cli
        from stock_mates.config import Settings
        streams = Streams()
        cli.main([], compose=counted, reader=lambda: None, settings=lambda: Settings(_env_file=None),
                 env_file=lambda: None, out=streams.out, err=streams.err, stdin=Terminal('x\nx\nx\nq\n'))
        assert len(calls) == 1  # one listing; invalid choices redraw without composing again
    finally:
        engine.dispose()


# Progress: the Workbench stepper's stage names and token line (#1356, #1383) ----------------

def _view(**over):
    view = {'run_id': 'a' * 32, 'symbol': SYMBOL, 'cutoff': '2026-11-01T00:00:00Z', 'status': 'running', 'active': True,
            'stage': 'preparing', 'writer_attempts': 0, 'failure_code': None, 'conversation_id': None,
            'continue_available': False, 'continue_reason': None, 'input_tokens': 0, 'output_tokens': 0,
            'held_tokens': 0}
    return {**view, **over}


# The same cases as web/src/features/qa/components/ReportRunProgress.test.tsx. "Up to" shows only where the used
# figure could undercount (a failed or indeterminate run), never while a step merely runs (#1383 D7).
@pytest.mark.parametrize('over, line', [
    ({'input_tokens': 61_200, 'output_tokens': 21_231}, 'Tokens so far: 82,431 (61,200 in, 21,231 out)'),
    ({'input_tokens': 1_000, 'output_tokens': 200, 'held_tokens': 400_000}, 'Tokens so far: 1,200 (1,000 in, 200 out)'),
    ({}, 'Tokens so far: 0 (0 in, 0 out)'),
    ({'input_tokens': None, 'output_tokens': None, 'held_tokens': None}, None),
    ({'input_tokens': 5, 'output_tokens': None}, None),
    ({'input_tokens': 5, 'output_tokens': 1, 'held_tokens': None}, None),
    ({'status': 'failed', 'input_tokens': 1_000, 'output_tokens': 200}, 'Used 1,200 tokens before it stopped.'),
    ({'status': 'failed', 'input_tokens': 1_000, 'output_tokens': 200, 'held_tokens': 5_000},
     'Used 1,200 tokens, and up to 5,000 more not reported, before it stopped.'),
    ({'status': 'indeterminate', 'input_tokens': 1_000, 'output_tokens': 200, 'held_tokens': 40_000},
     'No more than 41,200 tokens could have been used.'),
    ({'status': 'interrupted', 'input_tokens': 1_000, 'output_tokens': 200, 'held_tokens': 40_000},
     'Tokens so far: 1,200 (1,000 in, 200 out)'),
    ({'input_tokens': 1_234_000, 'output_tokens': 567}, 'Tokens so far: 1,234,567 (1,234,000 in, 567 out)'),
], ids=['used', 'held-not-shown', 'zero', 'unknown', 'half-unknown', 'held-unknown', 'failed-plain', 'failed-held',
        'indeterminate', 'paused', 'large'])
def test_the_token_line_follows_the_workbench_stepper_rules(over, line):
    from stock_mates.workbench.cli.usage import token_line
    assert token_line(_view(**over)) == line


class _FakeRuns:
    """`runs.view` replays a script of views, the last one repeating."""
    def __init__(self, views):
        self.views, self.calls = list(views), 0

    def view(self, run_id):
        view = self.views[min(self.calls, len(self.views) - 1)]
        self.calls += 1
        return view


def _follow(views, *, as_json=False):
    from stock_mates.workbench.cli import Cli
    streams = Streams()
    cli = Cli(compose=_no_compose, reader=lambda: None, settings=_no_settings, env_file=lambda: None,
              out=streams.out, err=streams.err, stdin=io.StringIO(''), poll=0.0)
    code = cli.follow(_FakeRuns(views), views[0], as_json)
    return code, streams.out.getvalue(), streams.err.getvalue()


def test_following_a_run_shows_the_stepper_labels_a_second_writer_attempt_and_the_tokens():
    done = _view(status='completed', active=False, stage=None, writer_attempts=2, conversation_id='b' * 64,
                 input_tokens=61_200, output_tokens=21_231)
    code, out, err = _follow([
        _view(stage='preparing'),
        _view(stage='planning', input_tokens=100, output_tokens=200, held_tokens=50_000),
        _view(stage='writing', writer_attempts=1, input_tokens=30_000, output_tokens=2_000),
        _view(stage='writing', writer_attempts=2, input_tokens=50_000, output_tokens=9_000),
        done])
    assert code == 0
    lines = err.splitlines()
    for label in ('Checking SEC filings', 'Planning topics', 'Writing the report', 'Writing the report · second try'):
        assert any(label in line for line in lines), err
    assert 'attempt' not in err and 'Retrieving' not in err
    assert '    Tokens so far: 300 (100 in, 200 out)' in lines
    assert lines[-1] == 'Total tokens: 82,431 (61,200 in, 21,231 out)'
    assert 'Saved report' in out and 'Total tokens' not in out
    assert '$' not in out + err  # no dollar cost anywhere in the product's CLI output


def test_following_a_failed_run_prints_what_it_spent_and_json_output_is_unchanged():
    # Name kept for its fast-tests pin: the JSON is the HTTP view, which #1401 extends with the run's error copy.
    failed = _view(status='failed', active=False, stage=None, failure_code='report_generation_unavailable',
                   input_tokens=100_000, output_tokens=20_000)
    code, out, err = _follow([_view(stage='writing', writer_attempts=1), failed], as_json=True)
    assert code != 0 and 'Used 120,000 tokens before it stopped.' in err
    from stock_mates.workbench.cli.messages import run_error
    assert json.loads(out) == {**failed, 'error': run_error(failed)}  # the HTTP view: every field, its copy (#1401)
    assert json.loads(out)['error']['tokens_used'] == 120_000


def test_following_shows_no_token_line_when_usage_is_unknown():
    unknown = {'input_tokens': None, 'output_tokens': None, 'held_tokens': None}
    done = _view(status='completed', active=False, stage=None, conversation_id='b' * 64, **unknown)
    _, _, err = _follow([_view(stage='planning', **unknown), done])
    assert 'oken' not in err and '$' not in err


# README parity (#954) --------------------------------------------------------------------

def _readme_commands():
    import re
    text = (REPOSITORY / 'README.md').read_text(encoding='utf-8')
    blocks = re.findall(r'```sh\n(.*?)```', text, flags=re.DOTALL)
    return [line.strip() for block in blocks for line in block.splitlines() if line.strip()]


def test_a_failure_is_shown_at_the_step_the_run_reached_not_the_last_one_polled():
    """The stepper stops at `reached_stage`; a failure between two polls must not blame the earlier step."""
    failed = _view(status='failed', active=False, stage=None, reached_stage='planning',
                   failure_code='report_generation_unavailable')
    _, _, err = _follow([_view(stage='preparing'), failed])
    lines = err.splitlines()
    assert any('✓ Checking SEC filings' in line for line in lines), err
    assert any('✗ Planning topics' in line for line in lines), err
    assert not any('✗ Checking SEC filings' in line for line in lines)


def test_a_live_terminal_line_is_erased_to_its_end_when_a_stage_finishes():
    from stock_mates.workbench.cli import Cli

    class Tty(io.StringIO):
        def isatty(self):
            return True
    err = Tty()
    cli = Cli(compose=_no_compose, reader=lambda: None, settings=_no_settings, env_file=lambda: None,
              out=io.StringIO(), err=err, stdin=io.StringIO(''), poll=0.0)
    done = _view(status='completed', active=False, stage=None, conversation_id='b' * 64)
    views = [_view(stage='planning', input_tokens=10_000, output_tokens=2_000, held_tokens=820_000),
             _view(stage='retrieving'), done]
    cli.follow(_FakeRuns(views), views[0], False)
    finished = [line for line in err.getvalue().split('\n') if '✓ ' in line]
    assert finished and all(line.endswith('(observed)\x1b[K') for line in finished), finished
    # The live line's suffix is the used total only.
    assert '  · 12,000 tokens\x1b[K' in err.getvalue() and '$' not in err.getvalue()


def test_the_summary_badge_follows_the_reports_own_gaps_questions_and_limitations():
    # N1 (#1400): never the constant "has gaps", and never "has gaps" beside "none listed".
    from stock_mates.workbench.cli.render import coverage_badge
    assert coverage_badge(gaps=1, open_questions=0, limitations=0) == 'Requested coverage has gaps.'
    assert coverage_badge(gaps=1, open_questions=2, limitations=3) == 'Requested coverage has gaps.'
    assert coverage_badge(gaps=0, open_questions=1, limitations=0) == (
        'Requested areas are mapped to evidence; open questions and limitations remain.')
    assert coverage_badge(gaps=0, open_questions=0, limitations=2) == (
        'Requested areas are mapped to evidence; open questions and limitations remain.')
    assert coverage_badge(gaps=0, open_questions=0, limitations=0) == 'Requested areas are mapped to evidence.'
