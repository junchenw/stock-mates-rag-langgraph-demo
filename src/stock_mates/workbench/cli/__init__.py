"""`stockmates`: generate, list and open research reports from the terminal (#1323).

With no command it opens the guided menu (#1324, ``cli/menu.py``); ``stockmates init`` creates
``.env`` from ``.env.example`` and never asks for, writes or prints a key (``cli/init.py``).

The CLI drives the same engine as Workbench, in-process: ``build_dependencies`` composes the
runner, receipt reader, preparation and the single-backend guard, and ``ReportRuns`` starts,
observes and continues runs exactly as the HTTP routes do. It adds no research logic, storage
or HTTP layer. While another backend owns the report folder, only ``open`` and ``doctor`` run;
``verify-receipt`` reads one receipt file and composes nothing (#1390).

Exit codes: 0 ok; 2 configuration, or the report folder is owned by another backend; 3 refused
before any report model call; 4 the run failed; 5 interrupted or indeterminate; 130 stopped by the user.
``verify-receipt``: 0 the full replay matches; 3 not replayable by this version; 4 a failed check or replay.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
from uuid import uuid4

from stock_mates.workbench.cli.usage import token_count, token_line
from stock_mates.workbench.cli.messages import describe, run_error

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
OK, CONFIG, REFUSED, FAILED, INTERRUPTED, STOPPED = 0, 2, 3, 4, 5, 130
# The Workbench stepper's stage labels (ReportRunProgress.tsx), so both say the same (#1356).
STAGE_LABELS = {None: 'Starting', 'preparing': 'Checking SEC filings', 'planning': 'Planning topics',
                'retrieving': 'Finding evidence', 'planning_sections': 'Outlining sections',
                'writing': 'Writing the report'}
SECOND_TRY = 'second try'  # the writing step's note on a second writer attempt (#1401)
_CONVERSATION = re.compile(r'[0-9a-f]{64}')
_VIEW_RETRIES = 3  # consecutive unreadable status polls before giving up (journals are appended live)
# Failure codes that come before any report model call (identity, SEC preparation, stage 0 and the
# embedding backend; see the REPORT_CODES groups in research/report_runs.py): exit 3, not 4.
PRE_MODEL_CODES = frozenset({
    'report_company_identity_unavailable', 'report_company_identity_mismatch', 'scoped_issuer_identity_unavailable',
    'report_sec_unavailable', 'report_freshness_uncertain', 'report_acquisition_failed',
    'report_filing_inventory_capacity', 'report_annual_filing_not_listed', 'report_preparation_failed',
    'report_preparation_incomplete', 'report_preparation_busy', 'report_embedding_binding_invalid'})
_UNSET = object()


class _Refusal(Exception):
    def __init__(self, code, status=CONFIG, detail=None):
        super().__init__(code)
        self.code, self.status, self.detail = code, status, detail


def hard_exit(status):
    """Leave now, as a confirmed Ctrl-C does: no drain and no release; the OS drops the guard's lock
    and the next start reconciles the run (#1027)."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)


def checkout_root():
    """The source checkout this package runs from, or None for an install outside one."""
    return REPOSITORY_ROOT if (REPOSITORY_ROOT / 'pyproject.toml').is_file() else None


def _settings():
    from stock_mates.config import load_settings
    return load_settings()


def _compose():
    from stock_mates.workbench.lifecycle import build_dependencies
    return build_dependencies(_settings())


def _reader():
    from stock_mates.workbench.lifecycle import _receipt_reader
    return _receipt_reader(_settings())


def report_runs_for(dependencies):
    """The background run service, built exactly as ``workbench/app.py`` builds it."""
    runner = dependencies.planner_led_runner
    if runner is None or not hasattr(runner, 'prepare_continue'):
        return None
    from stock_mates.research.report_runs import ReportRuns
    return ReportRuns(runner, clock=dependencies.clock)


class Cli:
    def __init__(self, *, compose, reader, settings, env_file, out, err, stdin, poll, env_target=None,
                 checkout=None):
        self.compose, self.reader, self.settings, self.env_file = compose, reader, settings, env_file
        self.out, self.err, self.stdin, self.poll = out, err, stdin, poll
        self.env_target, self.checkout = env_target, checkout
        self.last_view = None  # the last settled run view, for the menu's "Open it now?"

    def say(self, text=''):
        print(text, file=self.out, flush=True)

    def note(self, text=''):
        print(text, file=self.err, flush=True)

    # Composition ------------------------------------------------------------------------

    def dependencies(self):
        from stock_mates.config import ModelNotSelected
        from stock_mates.research.report_admission import ReportBackendBusy
        try:
            return self.compose()
        except ModelNotSelected as error:
            raise _Refusal('model_not_selected', detail=str(error)) from None
        except ReportBackendBusy:
            raise _Refusal('report_backend_already_running') from None
        except ValueError as error:
            raise _Refusal(str(error)) from None

    def with_runs(self, action):
        deps = self.dependencies()
        runs = None
        try:
            runs = report_runs_for(deps)
            if runs is None:
                raise _Refusal('report_generation_configuration_required')
            return action(runs)
        finally:
            # workbench/app.py's lifespan order: drain the run workers, then release the guard.
            try:
                if runs is not None:
                    runs.shutdown()
            finally:
                deps.shutdown()

    def with_session(self, action):
        from stock_mates.workbench.errors import WorkbenchError
        deps = self.dependencies()
        try:
            return action(deps)
        except WorkbenchError as error:
            raise _Refusal(error.code, REFUSED) from None
        finally:
            deps.shutdown()

    # report and continue ----------------------------------------------------------------

    def report(self, args):
        from stock_mates.research.report_runs import report_code
        symbol = args.symbol.strip().upper()
        request_id = args.request_id or f'cli-{uuid4().hex}'

        def run(runs):
            try:
                view = runs.start(symbol, request_id)
            except (ValueError, LookupError, OSError) as error:
                raise _Refusal(report_code(error), REFUSED) from None
            return self.follow(runs, view, args.json)
        status = self.with_runs(run)
        view = self.last_view or {}
        if status == OK and not args.json and view.get('status') == 'completed' and self.interactive():
            # #1500: optional questions on the new report, after the run has released the backend.
            self.ask_loop(view['conversation_id'])
        return status

    def continue_(self, args):
        from stock_mates.research.report_runs import report_code

        def run(runs):
            try:
                view = runs.continue_(args.run_id)
            except (ValueError, LookupError, OSError) as error:
                raise _Refusal(report_code(error), REFUSED) from None
            return self.follow(runs, view, args.json)
        return self.with_runs(run)

    def follow(self, runs, view, as_json):
        """Poll the run's own status until it settles, showing each stage with observed elapsed time."""
        run_id, symbol = view['run_id'], view['symbol']
        live = getattr(self.err, 'isatty', lambda: False)()
        self.note(f'Generating {symbol} (run {run_id}; Ctrl-C to stop)')
        stage, attempts, since = _UNSET, 0, time.monotonic()
        unreadable = 0
        while True:
            try:
                try:
                    view = runs.view(run_id)
                    unreadable = 0
                except (ValueError, LookupError, OSError) as error:
                    unreadable += 1
                    if unreadable < _VIEW_RETRIES:
                        time.sleep(self.poll)
                        continue
                    from stock_mates.research.report_runs import report_code
                    raise _Refusal(report_code(error), FAILED) from None
                running = view['status'] == 'running'
                if running and (view['stage'], view['writer_attempts']) != (stage, attempts):
                    if stage is not _UNSET:
                        self._stage_done(stage, attempts, since, live)
                    stage, attempts, since = view['stage'], view['writer_attempts'], time.monotonic()
                    if not live:
                        self.note(f'  … {self._label(stage, attempts)}')
                    line = token_line(view)
                    if line:
                        self.note(f'    {line}')
                if not running:
                    if stage is not _UNSET:
                        ok = view['status'] == 'completed'
                        reached = view.get('reached_stage')
                        if not ok and reached not in (None, stage):  # it stopped in a later step than the last poll saw
                            self._stage_done(stage, attempts, since, live)
                            stage, attempts, since = reached, view['writer_attempts'], time.monotonic()
                        self._stage_done(stage, attempts, since, live, ok=ok)
                    return self.settled(view, as_json)
                if live:
                    tokens = token_count(view)
                    print(f"\r  ⠿ {self._label(stage, attempts)}  {self._clock(since)}{'  · ' + tokens if tokens else ''}",
                          end='\x1b[K', file=self.err, flush=True)
                time.sleep(self.poll)
            except KeyboardInterrupt:
                self.interrupt(run_id, symbol)

    def _label(self, stage, attempts):
        label = STAGE_LABELS.get(stage, stage)
        return f'{label} · {SECOND_TRY}' if stage == 'writing' and attempts > 1 else label

    @staticmethod
    def _clock(since):
        seconds = int(max(0, time.monotonic() - since))
        return f'{seconds // 60}:{seconds % 60:02d}'

    def _stage_done(self, stage, attempts, since, live, ok=True):
        mark = '✓' if ok else '✗'
        prefix = '\r' if live else ''
        erase = '\x1b[K' if live else ''  # the live line is longer; clear what the finished line does not cover
        self.note(f'{prefix}  {mark} {self._label(stage, attempts):<32} {self._clock(since)}  (observed){erase}')

    def interrupt(self, run_id, symbol):
        """Confirm, then leave at once; the run is reconciled by the next start (no cancellation exists)."""
        self.note('\nStop now? Model calls already made are still billed. The run can be continued '
                  'later if it stopped at a safe point. [y/N] ')
        interactive = getattr(self.stdin, 'isatty', lambda: False)()
        try:
            answer = self.stdin.readline().strip().lower() if interactive else 'y'
        except KeyboardInterrupt:
            answer = 'y'
        if answer not in {'y', 'yes'}:
            self.note('Continuing.')
            return
        self.note(f'Stopped. Check it with `stockmates reports {symbol}`; if it can be continued, run '
                  f'`stockmates continue {run_id}`.')
        hard_exit(STOPPED)

    def settled(self, view, as_json):
        self.last_view = view
        line = token_line(view)
        if line:
            self.note(line.replace('Tokens so far:', 'Total tokens:', 1) if view['status'] == 'completed' else line)
        if as_json:
            self.say(json.dumps({**view, 'error': run_error(view)}, sort_keys=True))  # the HTTP view (#1401)
        status = view['status']
        if status == 'completed':
            if not as_json:
                self.say(f"Saved report {view['conversation_id']} for {view['symbol']} "
                         f"(evidence cutoff {view['cutoff']}).")
                self.say(f"Open it: stockmates open {view['conversation_id']}")
                self.say(f'Ask about it: stockmates ask {view["conversation_id"]} "<question>"')
            return OK
        if status == 'failed':
            code = view['failure_code'] or 'report_generation_unavailable'
            self.note(describe(code))
            return REFUSED if code in PRE_MODEL_CODES or code.startswith('dense_local_') else FAILED
        self.note(describe(view['continue_reason'] or f'report_run_{status}'))
        if view['continue_available']:
            self.note(f"  Continue: stockmates continue {view['run_id']}")
        return INTERRUPTED

    # open ---------------------------------------------------------------------------------

    def open(self, args):
        from stock_mates.workbench.cli.render import ReportOpenError, latest_reference, load_report, render_json, render_markdown
        target = getattr(args, 'out', None)
        if target is not None and args.format not in ('pdf', 'markdown'):
            raise _Refusal('export_out_format_invalid')
        if args.format == 'pdf' and target is None:
            raise _Refusal('export_needs_out')  # never binary on the terminal (#1433)
        if args.format == 'pdf':
            from stock_mates.workbench.cli.export import pdf_available
            if not pdf_available():
                raise _Refusal('pdf_export_unavailable')
        if target is not None and target.exists():
            raise _Refusal('export_target_exists')
        try:
            reader = self.reader()
        except ValueError as error:
            raise _Refusal(str(error)) from None
        if reader is None:
            raise _Refusal('report_folder_unconfigured')
        reference = args.reference.strip()
        try:
            if not _CONVERSATION.fullmatch(reference):
                reference = latest_reference(reader, reference.upper())
            view, answer, differences = load_report(reader, reference)
        except ReportOpenError as error:
            raise _Refusal(str(error), REFUSED) from None
        if args.format == 'json':
            self.say(render_json(view, answer, policy_differences=differences))
            return OK
        if target is not None:  # #1433: the whole file is rendered first, then written create-only
            from stock_mates.workbench.cli.export import ExportError, export_report
            try:
                data, _, _ = export_report(view, answer, differences, fmt=args.format,
                                           evidence=getattr(args, 'evidence', False),
                                           highlight_rules=reader.highlight_rules)
            except ExportError as error:
                raise _Refusal(str(error), REFUSED) from None
            try:
                handle = open(target, 'xb')
            except FileExistsError:
                raise _Refusal('export_target_exists') from None
            except OSError:
                raise _Refusal('export_write_failed') from None
            try:
                with handle:
                    handle.write(data)
            except OSError:
                target.unlink(missing_ok=True)  # never leave a partial file
                raise _Refusal('export_write_failed') from None
            self.note(f'Saved {target} ({len(data):,} bytes).')
            return OK
        # #1378: the readable view by default; --evidence shows every claim, observation, excerpt and limitation.
        from stock_mates.workbench.cli.readable import render_readable
        text = (render_markdown(view, answer, policy_differences=differences) if getattr(args, 'evidence', False)
                else render_readable(view, answer, policy_differences=differences,
                                     highlight_rules=reader.highlight_rules))
        if args.format == 'markdown' or not getattr(self.out, 'isatty', lambda: False)():
            self.say(text)
        else:
            import pydoc
            pydoc.pager(text)
        return OK

    # retrieve and ask (#1500) --------------------------------------------------------------

    def interactive(self):
        return all(getattr(stream, 'isatty', lambda: False)() for stream in (self.stdin, self.out))

    def retrieve(self, args):
        """Fresh hybrid retrieval of one question over the company's prepared filings; no language-model call."""
        from stock_mates.research.question_retrieval import (
            QuestionRetrievalRefused, prepared_evidence, question_plan, retrieve_question)
        from stock_mates.workbench.cli.render import render_retrieval
        from stock_mates.workbench.lifecycle import _REPOSITORY_ROOT
        if not 1 <= args.top <= 10:
            raise _Refusal('retrieve_top_invalid')
        try:
            question_plan(args.question)  # before any composition
            settings = self.settings()
            with prepared_evidence(settings, args.symbol, repository_root=_REPOSITORY_ROOT) as evidence:
                result = retrieve_question(source_session=evidence.source_session, identity=evidence.identity,
                    build_id=evidence.selection.build_id, cutoff=evidence.selection.cutoff,
                    dense_configuration=evidence.dense_configuration, question=args.question)
        except QuestionRetrievalRefused as error:
            raise _Refusal(str(error), REFUSED) from None
        except ValueError as error:  # model_not_selected, preparation settings, an embedding binding
            from stock_mates.config import ModelNotSelected
            if isinstance(error, ModelNotSelected):
                raise _Refusal('model_not_selected', detail=str(error)) from None
            code = str(error)
            if code == 'report_embedding_binding_invalid':
                raise _Refusal('retrieve_embedding_model_mismatch', REFUSED) from None
            if code == 'report_preparation_configuration_invalid':
                raise _Refusal(code) from None
            raise _Refusal(code, FAILED) from None  # an unclassified engine failure, named by its code
        if args.json:
            self.say(json.dumps(result, sort_keys=True))
        else:
            self.say(render_retrieval(result, top=args.top))
        return OK

    def ask(self, args):
        """One stateless answer from a saved report's stored evidence; no new retrieval."""
        from stock_mates.workbench.cli.render import ReportOpenError, latest_reference
        question = args.question.strip()
        if not question or len(question) > 1024:
            raise _Refusal('answer_question_invalid', REFUSED)
        try:
            reader = self.reader()
        except ValueError as error:
            raise _Refusal(str(error)) from None
        if reader is None:
            raise _Refusal('report_folder_unconfigured')
        reference = args.reference.strip()
        if not _CONVERSATION.fullmatch(reference):
            try:
                reference = latest_reference(reader, reference.upper())
            except ReportOpenError as error:
                raise _Refusal(str(error), REFUSED) from None
        client = self.answer_client()
        body, status = self.answer_once(reader, client, reference, question)
        self.say(json.dumps(body, sort_keys=True) if args.json else self.answer_text(body))
        return status

    def answer_client(self):
        from stock_mates.config import ModelNotSelected
        from stock_mates.workbench.lifecycle import _answer_client
        try:
            return _answer_client(self.settings())
        except ModelNotSelected as error:
            raise _Refusal('model_not_selected', detail=str(error)) from None
        except ValueError as error:
            raise _Refusal(str(error)) from None

    def answer_once(self, reader, client, conversation_id, question):
        """``report_qa.service.answer`` with no earlier pairs, its citations resolved; refusals as the router's."""
        from stock_mates.research.report_planner_led_receipt import RetiredReceiptError
        from stock_mates.research.report_source_first_runtime import ScopedReceiptIntegrityError
        from stock_mates.workbench.modules.report_qa.service import answer, report_evidence
        try:
            status, body = answer(reader, client, conversation_id, question, [])
            view = report_evidence(reader, conversation_id) if status == 200 else None
        except RetiredReceiptError:
            raise _Refusal('report_format_retired', REFUSED) from None
        except (ScopedReceiptIntegrityError, ValueError) as error:
            code = str(error)
            if code == 'report_policy_unrenderable':
                raise _Refusal(code, REFUSED) from None
            if isinstance(error, ScopedReceiptIntegrityError) or code.startswith('planner_receipt_'):
                raise _Refusal('report_integrity_failed', FAILED) from None
            raise _Refusal(code, FAILED) from None
        if status != 200:
            code = body['code']
            raise _Refusal(code, CONFIG if status == 409 else REFUSED if status in (404, 413, 422) else FAILED)
        cited = dict.fromkeys(i for claim in body['claims'] for i in claim['citation_ids'])
        items = {item['id']: {'kind': kind[:-1], **item} for kind in ('figure_lines', 'passages') for item in view[kind]}
        sources = [{'id': i, **items.get(i, {'kind': 'missing'})} for i in cited]
        return {**body, 'conversation_id': conversation_id, 'question': question, 'sources': sources}, OK

    @staticmethod
    def answer_text(body):
        from stock_mates.workbench.cli.render import render_answer
        return render_answer(body)

    def ask_loop(self, conversation_id):
        """After a report: one stateless question at a time until an empty line, Ctrl-C or end of input."""
        reader = client = None
        try:
            while True:
                print('Ask a question about this report (Enter to finish): ', end='', file=self.out, flush=True)
                question = self.stdin.readline().strip()
                if not question:
                    return
                try:
                    if client is None:
                        reader = self.reader()
                        if reader is None:
                            raise _Refusal('report_folder_unconfigured')
                        client = self.answer_client()
                    if len(question) > 1024:
                        raise _Refusal('answer_question_invalid', REFUSED)
                    body, _status = self.answer_once(reader, client, conversation_id, question)
                    self.say(self.answer_text(body))
                except ValueError as error:
                    raise _Refusal(str(error)) from None
                except _Refusal as refusal:
                    self.note(describe(refusal.code))
                    if refusal.detail:
                        self.note(refusal.detail)
                    if refusal.status == CONFIG:
                        return
        except _Refusal as refusal:
            self.note(describe(refusal.code))
        except KeyboardInterrupt:
            self.say()  # the report is saved; stopping the questions is not a failure

    def verify_receipt(self, args):
        """Offline full replay of one saved receipt file (#1390): the open checks, then deterministic replay.

        Exit 0 verified; 3 not replayable here (a retired format, or made under an earlier policy, each field named);
        4 a failed open check or a replay that does not match.
        """
        from stock_mates.research.report_planner_led_receipt import (
            RetiredReceiptError, load_planner_receipt, open_planner_receipt)
        path = Path(args.path)
        if not path.is_file():
            self.say('Failed: no receipt file at that path.')
            return FAILED
        try:
            opened = open_planner_receipt(path)
        except RetiredReceiptError:
            self.say('Not replayed: this receipt uses a retired format that this version cannot read.')
            return REFUSED
        except (OSError, ValueError):
            self.say('Failed: the receipt failed its open checks (seal, schema, source objects or citations).')
            return FAILED
        if opened.policy_differences:
            self.say('Not replayed: the receipt was made under an earlier policy. Replay it with the version that '
                     'wrote it. It differs in:')
            for name, recorded, current in opened.policy_differences:
                self.say(f'  {name}: {recorded} (now {current or "none"})')
            return REFUSED
        try:
            load_planner_receipt(path)
        except RetiredReceiptError:
            self.say('Not replayed: the receipt was made under an earlier policy.')
            return REFUSED
        except (OSError, ValueError):
            self.say('Failed: the full replay does not match the receipt.')
            return FAILED
        self.say('Verified: the full replay matches the receipt.')
        return OK

    # reports and watchlist ---------------------------------------------------------------

    @staticmethod
    def company_rows(deps, symbols=None):
        """Report and evidence-preparation state per company: every known company, or ``symbols``."""
        from stock_mates.workbench.modules.companies.service import CompanyService
        with deps.session_factory() as session:
            service = CompanyService(session, deps.planner_receipt_reader, deps.external_artifacts_root)
            if symbols is None:
                companies, _ = service.list(limit=200, offset=0)
            else:
                companies = [service.get(symbol) for symbol in symbols]  # get() validates the ticker
        rows = []
        for company in companies:
            latest = company.reports.latest
            rows.append({'symbol': company.symbol, 'identity': company.identity.status,
                         'reports': company.reports.report_count, 'report_status': company.reports.status,
                         'latest_report': latest.report_ref if latest else None,
                         'latest_cutoff': latest.evidence_cutoff if latest else None,
                         'preparation': company.preparation.status,
                         'prepared_cutoff': company.preparation.cutoff})
        return rows

    def reports(self, args):
        def listing(deps):
            # `reports --json` keeps its #1323 fields; the menu alone uses the prepared cutoff.
            rows = [{k: v for k, v in row.items() if k != 'prepared_cutoff'}
                    for row in self.company_rows(deps, None if args.symbol is None else [args.symbol])]
            runs = report_runs_for(deps) if args.symbol else None
            try:
                recent = runs.list_company(args.symbol) if runs is not None else []
            finally:
                if runs is not None:
                    runs.shutdown()
            return rows, recent
        rows, recent = self.with_session(listing)
        if args.json:
            self.say(json.dumps({'companies': rows, 'runs': [{**view, 'error': run_error(view)} for view in recent]},
                                sort_keys=True))
            return OK
        if not rows:
            self.say('No companies yet. Generate a first report: stockmates report <TICKER>')
        for row in rows:
            latest = (f"latest {row['latest_report']} (cutoff {row['latest_cutoff']})"
                      if row['latest_report'] else 'no report yet')
            self.say(f"{row['symbol']:<8} {row['reports']} report(s) · {latest} · evidence {row['preparation']}")
        if recent:
            self.say('Recent runs:')
        for view in recent:
            detail = view['failure_code'] or view['continue_reason'] or view['stage'] or ''
            self.say(f"  {view['run_id']}  {view['status']:<13} cutoff {view['cutoff']}  {detail}".rstrip())
        return OK

    @staticmethod
    def watchlist_op(deps, action=None, symbol=None):
        """(memberships, message) of one watchlist list, add or remove, through the Workbench service."""
        from stock_mates.workbench.modules.watchlist.service import WatchlistService

        def service(session):
            return WatchlistService(session, deps.clock, deps.planner_receipt_reader, deps.external_artifacts_root)
        if action == 'add':
            with deps.session_factory() as session, session.begin():
                membership, created = service(session).add(symbol)
            return [membership], 'Added.' if created else 'Already on the watchlist.'
        if action == 'remove':
            with deps.session_factory() as session, session.begin():
                service(session).remove(symbol)
            return [], 'Removed.'
        if action == 'get':
            with deps.session_factory() as session:
                return [service(session).get(symbol)], None
        with deps.session_factory() as session:
            items, _ = service(session).list(limit=200, offset=0)
        return items, None

    def watchlist(self, args):
        items, message = self.with_session(lambda deps: self.watchlist_op(deps, args.action, args.symbol))
        if args.json:
            self.say(json.dumps([item.model_dump(mode='json') for item in items], sort_keys=True))
            return OK
        if message:
            self.say(message)
        if args.action is None and not items:
            self.say('The watchlist is empty. Add a company after its first report: stockmates watchlist add <TICKER>')
        for item in items:
            latest = (f'latest report {item.latest_report.report_ref} (cutoff {item.latest_report.evidence_cutoff})'
                      if item.latest_report else 'no report yet')
            self.say(f'{item.symbol:<8} {latest}')
        return OK

    # doctor -------------------------------------------------------------------------------

    def doctor_checks(self):
        """(settings or None, checks, ready) without printing; never composes the engine."""
        from pydantic import ValidationError
        from stock_mates.workbench.cli.doctor import (
            FAIL, Check, env_file_checks, existing_receipt_directory, ready, run_doctor)
        env_file = self.env_file()
        try:
            settings = self.settings()
        except ValidationError as error:
            # Field names only: a validation error's input value may be a secret.
            fields = sorted({'STOCK_MATES_' + str(item['loc'][0]).upper() for item in error.errors() if item['loc']})
            settings = None
            checks = env_file_checks(env_file) + [Check(
                'Settings', FAIL, f'Invalid value for {", ".join(fields) or "a setting"}; fix it in .env or the '
                'environment.')]
        else:
            checks = run_doctor(settings, env_file=env_file, repository_root=REPOSITORY_ROOT,
                                receipt_directory=existing_receipt_directory(settings))
        return settings, checks, ready(checks)

    def doctor(self, args):
        from stock_mates.workbench.cli.doctor import FAIL, OK as PASSED, WARN
        _, checks, verdict = self.doctor_checks()
        if args.json:
            self.say(json.dumps({'ready': verdict, 'checks': [vars(c) for c in checks]}, sort_keys=True))
        else:
            marks = {PASSED: '✓', WARN: '!', FAIL: '✗'}
            for check in checks:
                self.say(f'{marks[check.status]} {check.name}: {check.detail}')
            self.say('Ready to generate reports.' if verdict else
                     'Not ready: fix the ✗ items above, then run `stockmates doctor` again.')
        return OK if verdict else CONFIG

    # init and menu ------------------------------------------------------------------------

    def init(self, args):
        from stock_mates.workbench.cli.init import run_init
        code = run_init(checkout=self.checkout(), env_path=self.env_target(), say=self.say)
        if code is not None:
            raise _Refusal(code)
        return OK

    def menu(self):
        from stock_mates.workbench.cli.menu import Menu
        return Menu(self).run()

    # web ----------------------------------------------------------------------------------

    def web(self, web_args):
        try:
            import stock_mates.workbench.command as command
        except ModuleNotFoundError as error:
            if error.name == 'stock_mates.workbench.command':
                raise _Refusal('workbench_not_included') from None  # a copy without the Workbench code (#1379)
            if (error.name or '').split('.')[0] not in ('fastapi', 'starlette', 'uvicorn'):
                raise
            raise _Refusal('workbench_not_installed') from None  # a CLI-only install (#1365)
        saved = sys.argv
        sys.argv = ['stock-mates-web', *web_args]
        try:
            command.main()
        finally:
            sys.argv = saved
        return OK


def build_parser():
    parser = argparse.ArgumentParser(prog='stockmates', description='Stock Mates research reports in the terminal.')
    commands = parser.add_subparsers(dest='command')  # no command: the guided menu (#1324)
    report = commands.add_parser('report', help='generate a report for a ticker and wait for it')
    report.add_argument('symbol')
    report.add_argument('--request-id', help='retrying with the same ID returns the same run')
    report.add_argument('--json', action='store_true', help='print the final run status as JSON')
    opened = commands.add_parser('open', help='open the latest report of a ticker, or a report by its ID')
    opened.add_argument('reference')
    opened.add_argument('--format', choices=('text', 'markdown', 'json', 'pdf'), default='text',
                        help='pdf and markdown can be saved to a file with --out (pdf needs the pdf extra)')
    opened.add_argument('--out', type=Path, help='save the report to this new file (pdf or markdown)')
    opened.add_argument('--evidence', action='store_true',
                        help='the full evidence view: every claim, figure observation, source excerpt and limitation')
    listed = commands.add_parser('reports', help='list saved reports and recent runs')
    listed.add_argument('symbol', nargs='?')
    listed.add_argument('--json', action='store_true')
    resumed = commands.add_parser('continue', help='continue a safely interrupted run')
    resumed.add_argument('run_id')
    resumed.add_argument('--json', action='store_true')
    watch = commands.add_parser('watchlist', help='list, add to or remove from the watchlist')
    watch.add_argument('action', nargs='?', choices=('add', 'remove'))
    watch.add_argument('symbol', nargs='?')
    watch.add_argument('--json', action='store_true')
    doctor = commands.add_parser('doctor', help='check setup and readiness')
    doctor.add_argument('--json', action='store_true')
    commands.add_parser('init', help='create .env from .env.example (never asks for or writes a key)')
    retrieve = commands.add_parser(
        'retrieve', help='fresh search of a company\'s prepared SEC filings for one question; no model answer',
        description='Runs one research question through hybrid search (one BM25 query over every substantive question word, '
                    'one dense query, RRF) over the filings an earlier `stockmates report` prepared, and prints the '
                    'top passages with their keyword, meaning and fused ranks. One local query embedding; no '
                    'language-model call; nothing is saved. Questions are at most 512 bytes; a question with no '
                    'searchable words searches "risk". It does not answer: use `stockmates ask` for that.')
    retrieve.add_argument('symbol')
    retrieve.add_argument('question')
    retrieve.add_argument('--top', type=int, default=10, help='passages to show, 1-10 (default 10)')
    retrieve.add_argument('--json', action='store_true', help='every ranking in full, with locators, and the '
                          'report\'s original keyword and fused rankings as a baseline')
    asked = commands.add_parser(
        'ask', help='answer one question from a saved report\'s stored evidence (no new search)',
        description='Answers one question from the evidence a saved report already holds, citing it. No new '
                    'retrieval, no conversation: each question is answered on its own. One model call.')
    asked.add_argument('reference', help='a ticker (its latest report) or a report ID')
    asked.add_argument('question')
    asked.add_argument('--json', action='store_true')
    verify = commands.add_parser('verify-receipt', help='replay one saved receipt file in full, offline (read-only)')
    verify.add_argument('path')
    commands.add_parser('web', help='start the Workbench (same options as stock-mates-web)', add_help=False)
    return parser


def main(argv=None, *, compose=None, reader=None, settings=None, env_file=None, out=None, err=None, stdin=None,
         poll=1.0, env_target=None, checkout=None):
    """Run one command; returns the exit code. Tests inject the composition and streams."""
    argv = list(sys.argv[1:] if argv is None else argv)
    web_args = argv[1:] if argv[:1] == ['web'] else None
    args = build_parser().parse_args(argv[:1] if web_args is not None else argv)
    if args.command == 'watchlist' and (args.action is None) != (args.symbol is None):
        build_parser().error('watchlist add and remove need a ticker')
    if getattr(args, 'out', None) is not None:  # #1433: the user's folder, before the move to the checkout below
        args.out = Path(os.path.abspath(args.out))
    injected = (compose, reader, settings, env_file, env_target, checkout)
    if all(item is None for item in injected) and checkout_root() is not None:
        # Resolve .env and the relative database path from the checkout, as Workbench does
        # when started from the repository root.
        os.chdir(checkout_root())
    from stock_mates.config import discover_local_env_file, local_env_path
    cli = Cli(compose=compose or _compose, reader=reader or _reader, settings=settings or _settings,
              env_file=env_file or discover_local_env_file,
              out=out or sys.stdout, err=err or sys.stderr, stdin=stdin or sys.stdin, poll=poll,
              env_target=env_target or (lambda: local_env_path(cwd=checkout_root() or Path.cwd())),
              checkout=checkout or checkout_root)
    handler = {'report': cli.report, 'open': cli.open, 'reports': cli.reports, 'continue': cli.continue_,
               'watchlist': cli.watchlist, 'doctor': cli.doctor, 'init': cli.init,
               'verify-receipt': cli.verify_receipt, 'retrieve': cli.retrieve, 'ask': cli.ask}.get(args.command)
    try:
        if web_args is not None:
            return cli.web(web_args)
        return cli.menu() if args.command is None else handler(args)
    except _Refusal as refusal:
        cli.note(describe(refusal.code))
        if refusal.detail:
            cli.note(refusal.detail)
        return refusal.status
    except KeyboardInterrupt:  # before a run exists (startup, listing): nothing to reconcile
        cli.note('Stopped.')
        return STOPPED


def utf8_console():
    """A redirected Windows stream defaults to the legacy code page, which cannot encode the marks the CLI prints."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            reconfigure(encoding='utf-8')


def console():
    utf8_console()
    raise SystemExit(main())
