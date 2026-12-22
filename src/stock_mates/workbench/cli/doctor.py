"""`stockmates doctor`: every setup and readiness check in one report (#1323).

It runs the existing checks directly and never calls ``build_dependencies``: no SEC or model
call, no run reconciliation, and it creates no folder or file. Secret values are never read into
output; only setting names are shown. The guard check is an immediate acquire and release of an
existing report folder's existing lock file; a folder no backend has used yet is not probed.
"""
from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import os
from pathlib import Path
import stat
import subprocess

from stock_mates.workbench.cli import init

OK, WARN, FAIL = 'ok', 'warn', 'fail'


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def _env_name(field):
    return f'STOCK_MATES_{field.upper()}'


def _git(repository_root, *args):
    try:
        return subprocess.run(['git', '-C', str(repository_root), *args], capture_output=True, text=True,
                              timeout=10, check=False, encoding='utf-8').returncode
    except (OSError, subprocess.SubprocessError):
        return None


def env_file_checks(env_file):
    """.env is ignored, untracked and private. Only its path and mode are looked at, never its contents."""
    if env_file is None:
        return [Check('.env file', WARN, 'No .env found; settings come from the environment only. '
                      'Copy .env.example to .env in the checkout and fill it in.')]
    env_file = Path(env_file)
    checks = []
    # Ask the repository that holds the file (a worktree's .env lives in the primary checkout).
    # git exits 0 or 1 for a definite answer; anything else (outside a repository, no git) is unknown.
    holder = env_file.parent
    ignored = _git(holder, 'check-ignore', '-q', env_file.name)
    tracked = _git(holder, 'ls-files', '--error-unmatch', env_file.name)
    if tracked == 0:
        checks.append(Check('.env not tracked', FAIL, '.env is tracked by Git. Remove it from the index '
                            '(`git rm --cached .env`) and rotate the keys it holds.'))
    elif ignored == 1 and tracked == 1:
        checks.append(Check('.env git-ignored', FAIL, '.env is not ignored by Git; add it to .gitignore.'))
    elif ignored == 0 and tracked == 1:
        checks.append(Check('.env git-ignored', OK, 'ignored and not tracked'))
    else:
        checks.append(Check('.env git-ignored', WARN, 'Could not ask Git whether .env is ignored; make sure it '
                            'is listed in .gitignore and never committed.'))
    try:
        mode = env_file.stat().st_mode
    except OSError:
        checks.append(Check('.env permissions', WARN, '.env could not be inspected (missing or unreadable).'))
        return checks
    if not init.posix_permissions():
        checks.append(Check('.env permissions', OK, init.WINDOWS_PERMISSIONS))
    elif mode & (stat.S_IRWXG | stat.S_IRWXO):
        checks.append(Check('.env permissions', WARN, f'.env is readable by others (mode {stat.S_IMODE(mode):o}). '
                            'Run `chmod 600 .env`.'))
    else:
        checks.append(Check('.env permissions', OK, 'owner only'))
    return checks


def settings_checks(settings, repository_root):
    from stock_mates.config import ModelNotSelected, require_models
    from stock_mates.workbench.cli.messages import explain
    checks = []
    try:
        require_models(settings)
    except ModelNotSelected as error:
        checks.append(Check('Models', FAIL, str(error)))
    else:
        try:
            # The stage bindings startup builds from the model profiles, effort overrides included.
            from stock_mates.workbench.lifecycle import _report_stages
            _report_stages(settings)
        except ValueError as error:
            checks.append(Check('Models', FAIL, _binding_problem(settings, str(error), explain)))
        else:
            checks.append(Check('Models', OK,
                                f'chat {settings.llm_model} · embeddings {settings.embedding_model}'))
    keys = [_env_name(name) for name in settings.missing_provider_keys]
    checks.append(Check('Provider keys', FAIL if keys else OK,
                        f'Set {" and ".join(keys)} in .env or the environment.' if keys
                        else 'present for the selected models'))
    root = settings.external_artifacts_root
    repository = Path(repository_root).resolve()
    if root is None:
        problem = 'STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT is not set. Use an absolute folder outside the repository.'
    elif not Path(root).is_absolute():
        problem = 'STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT must be an absolute path.'
    elif Path(root).is_symlink() or not Path(root).is_dir():
        problem = 'STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT does not name an existing folder (create it first).'
    elif Path(root).resolve() == repository or Path(root).resolve().is_relative_to(repository):
        problem = 'STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT must be outside the repository.'
    else:
        problem = None
    checks.append(Check('Data folder', FAIL if problem else OK, problem or str(root)))
    checks.append(Check('SEC contact', OK if settings.sec_user_agent else FAIL,
                        'set' if settings.sec_user_agent else
                        'Set STOCK_MATES_SEC_USER_AGENT to "Your Name your@email" (the SEC requires a contact).'))
    receipts = settings.effective_report_receipt_directory
    checks.append(Check('Report folder', OK if receipts else FAIL, receipts if receipts else
                        'Report generation stays off until the checks above pass '
                        '(or set STOCK_MATES_REPORT_RECEIPT_DIRECTORY).'))
    database = Path(settings.database_path)
    checks.append(Check('Database', OK, str(database if database.is_absolute() else Path.cwd() / database)))
    from_environment = sorted(_env_name(name) for name in type(settings).model_fields if _env_name(name) in os.environ)
    if from_environment:
        checks.append(Check('Environment overrides', OK, ', '.join(from_environment)))
    return checks


WORKBENCH_INSTALL = 'uv sync --locked --extra workbench'
WEB_BUILD = 'npm --prefix web ci && npm --prefix web run build'


def workbench_checks(static_dir):
    """The Workbench only when it is installed (#1365): a CLI-only install is complete without it."""
    if importlib.util.find_spec('stock_mates.workbench.app') is None:  # a copy without the Workbench code (#1379)
        return [Check('Workbench', OK, 'not included in this copy; the CLI is complete without it.')]
    if importlib.util.find_spec('fastapi') is None or importlib.util.find_spec('uvicorn') is None:
        return [Check('Workbench', OK, f'not installed (CLI-only install); add it with `{WORKBENCH_INSTALL}`.')]
    if not (Path(static_dir) / 'index.html').is_file():
        return [Check('Workbench', WARN, f'installed, but its web page is not built: run `{WEB_BUILD}`.')]
    return [Check('Workbench', OK, 'installed, web page built')]


def _binding_problem(settings, code, explain):
    """What is wrong with the stage bindings, naming the setting; never 'run doctor' from inside doctor."""
    if code == 'report_llm_backend_effort_invalid':
        from stock_mates.config import llm_model_id
        from stock_mates.llm.model_profiles import profile_value
        allowed = tuple(profile_value(llm_model_id(settings), 'allowed_efforts'))
        bad = [_env_name(field) for field in ('report_planner_effort', 'report_writer_effort')
               if field in settings.model_fields_set and getattr(settings, field) not in allowed]
        return (f'{" and ".join(bad) or "A STOCK_MATES_REPORT_*_EFFORT setting"} is not allowed for '
                f'{settings.llm_model}. Use one of: {", ".join(allowed)}, or remove it to use the model default. ({code})')
    text, action = explain(code)
    return f'{text} ({code})' + ('' if 'stockmates doctor' in action else f' {action}')


def local_embedding_check(settings):
    """The selected local embedding server's own preflight (loopback only); nothing for hosted models."""
    from stock_mates.config import ModelNotSelected
    from stock_mates.workbench.cli.messages import explain
    try:
        from stock_mates.retrieval.dense_contracts import LOCAL_PROFILES, settings_embedding
        from stock_mates.llm.embeddings import embedding_adapter
        profile, pricing = settings_embedding(settings)
    except (ModelNotSelected, ImportError):
        return []
    if profile not in LOCAL_PROFILES:
        return []
    try:
        embedding_adapter(settings, pricing).close()
    except ValueError as error:
        text, action = explain(str(error))
        return [Check('Local embedding server', FAIL, f'{text} ({error}) {action}')]
    return [Check('Local embedding server', OK, f'answering at {settings.local_embedding_url}')]


def existing_receipt_directory(settings):
    """The configured report folder when it already exists; never created here."""
    root, relative = settings.external_artifacts_root, settings.effective_report_receipt_directory
    if root is None or relative is None:
        return None
    candidate = Path(root) / relative
    return candidate if candidate.is_dir() and not candidate.is_symlink() else None


def guard_check(directory):
    """Whether another backend owns the report folder: acquire and release at once, nothing in between."""
    from stock_mates.research.report_admission import (
        GUARD_FILE, RUNS, ReportBackendBusy, acquire_operational_guard, guard_held, release_operational_guard)
    if directory is None or not (Path(directory) / RUNS / GUARD_FILE).is_file():
        return []  # no backend has used this folder yet, so none can own it
    if guard_held(directory):
        return [Check('Report folder free', OK, 'held by this process')]
    try:
        acquire_operational_guard(directory)
    except ReportBackendBusy:
        return [Check('Report folder free', FAIL, 'Workbench (or another stockmates) is running on this report '
                      'folder. Stop it, or use it; `stockmates open` works meanwhile.')]
    except (OSError, ValueError) as error:
        return [Check('Report folder free', FAIL, f'The report folder is not usable ({error}).')]
    release_operational_guard(directory)
    return [Check('Report folder free', OK, 'no other backend running')]


def run_doctor(settings, *, env_file, repository_root, receipt_directory=None, local_embedding=True):
    from stock_mates.workbench.config import WorkbenchConfig
    checks = env_file_checks(env_file) + settings_checks(settings, repository_root)
    checks += workbench_checks(WorkbenchConfig.default().static_dir)
    if local_embedding:
        checks += local_embedding_check(settings)
    checks += guard_check(receipt_directory)
    return checks


def ready(checks) -> bool:
    return all(check.status != FAIL for check in checks)
