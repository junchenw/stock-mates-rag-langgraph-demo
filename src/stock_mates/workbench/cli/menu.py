"""The guided `stockmates` menu (#1324): one screen over the same commands as the direct CLI.

Every action calls an existing ``Cli`` method, so refusals, progress, Ctrl-C and saving behave
exactly as ``stockmates report`` / ``open`` / ``watchlist`` / ``doctor`` do. The engine is composed
per action and released afterwards, so the menu never holds the report folder while it waits.
A refusal prints its message and next step and returns to the menu.
"""
from __future__ import annotations

from argparse import Namespace

from stock_mates.workbench.cli.messages import describe

STANDARD_REPORT = 'Standard research report: the latest 10-K and the 10-Qs filed after it.'
COMMANDS_HINT = ('stockmates needs a terminal for its menu. Use a command instead: stockmates report <TICKER>, '
                 'open, reports, continue, watchlist, doctor, init or web (see stockmates --help).')


def _preparation_line(row):
    if row is None or row.get('preparation') != 'prepared':
        return 'First report downloads and indexes the filings; this takes several minutes.'
    return f"Evidence prepared as of {row['prepared_cutoff']}; unchanged filings are reused."


def _row_text(row):
    latest = (f"latest report {row['latest_cutoff']}" if row['latest_report'] else 'no report yet')
    prepared = 'evidence prepared' if row['preparation'] == 'prepared' else 'first report downloads filings'
    return f"{row['symbol']:<8} {latest} · {prepared}"


class Menu:
    def __init__(self, cli):
        self.cli = cli
        self.header = None

    # Input ---------------------------------------------------------------------------------

    def ask(self, prompt):
        """One answer line, or None at end of input."""
        print(prompt, end='', file=self.cli.out, flush=True)
        line = self.cli.stdin.readline()
        return None if line == '' else line.strip()

    def yes(self, prompt, default):
        answer = self.ask(prompt)
        if not answer:
            return default
        return answer.lower() in {'y', 'yes'}

    def attempt(self, action):
        """Run one action; a refusal is shown with its next step and the menu continues."""
        from stock_mates.workbench.cli import _Refusal
        try:
            return action()
        except _Refusal as refusal:
            self.cli.note(describe(refusal.code))
            if refusal.detail:
                self.cli.note(refusal.detail)
            return None

    # Screens ---------------------------------------------------------------------------------

    def refresh_header(self):
        settings, checks, ready = self.cli.doctor_checks()
        models = (f'chat {settings.llm_model or "not set"} · embeddings {settings.embedding_model or "not set"}'
                  if settings is not None else 'settings invalid')
        verdict = 'ready ✓' if ready else 'not ready: press d for details'
        self.header = f'Stock Mates — {models} · {verdict}'

    def rows(self):
        def build(deps):
            items, _ = self.cli.watchlist_op(deps)
            symbols = [item.symbol for item in items]
            return self.cli.company_rows(deps, symbols) if symbols else []
        return self.attempt(lambda: self.cli.with_session(build)) or []

    def run(self):
        from stock_mates.workbench.cli import CONFIG, OK, STOPPED
        if not getattr(self.cli.stdin, 'isatty', lambda: False)():
            self.cli.note(COMMANDS_HINT)
            return CONFIG
        try:
            self.refresh_header()
            rows, stale = [], True
            while True:
                if stale:  # composed only after an action that can change the rows
                    rows, stale = self.rows(), False
                self.cli.say(self.header)
                self.cli.say('Watchlist' if rows else 'Watchlist is empty: type a ticker with t.')
                for number, row in enumerate(rows, 1):
                    self.cli.say(f'  {number}  {_row_text(row)}')
                self.cli.say('  t  type a ticker   r  recent reports   w  edit watchlist   d  doctor   q  quit')
                choice = self.ask('> ')
                if choice is None or choice.lower() == 'q':
                    return OK
                choice = choice.lower()
                if choice.isdigit() and 1 <= int(choice) <= len(rows):
                    self.company(rows[int(choice) - 1]['symbol'])
                    stale = True
                elif choice == 't':
                    symbol = self.ask('Ticker: ')
                    if symbol:
                        self.company(symbol.upper())
                        stale = True
                elif choice == 'r':
                    self.attempt(lambda: self.cli.reports(Namespace(symbol=None, json=False)))
                elif choice == 'w':
                    self.edit_watchlist()
                    stale = True
                elif choice == 'd':
                    self.cli.doctor(Namespace(json=False))
                    self.refresh_header()
                else:
                    self.cli.say('Choose a number or one of t, r, w, d, q.')
        except KeyboardInterrupt:  # at a prompt; a running report handles Ctrl-C itself
            self.cli.note('Stopped.')
            return STOPPED

    def company(self, symbol):
        found = self.attempt(lambda: self.cli.with_session(lambda deps: self.cli.company_rows(deps, [symbol])))
        if not found:
            return
        row = found[0]
        latest = (f"latest report {row['latest_report']} (evidence cutoff {row['latest_cutoff']})"
                  if row['latest_report'] else 'no report yet')
        self.cli.say(f'{row["symbol"]} — {latest}')
        options = '  g  generate a new report' + ('   o  open latest' if row['latest_report'] else '') + '   b  back'
        self.cli.say(options)
        choice = (self.ask('> ') or 'b').lower()
        if choice == 'o' and row['latest_report']:
            self.attempt(lambda: self.cli.open(Namespace(reference=row['latest_report'], format='text')))
        elif choice == 'g':
            self.generate(row)

    def generate(self, row):
        from stock_mates.workbench.cli import OK
        symbol = row['symbol']
        self.cli.say(STANDARD_REPORT)
        self.cli.say(_preparation_line(row))
        if (self.ask('Press Enter to start, b to go back: ') or '').lower() == 'b':
            return
        self.cli.last_view = None
        code = self.attempt(lambda: self.cli.report(Namespace(symbol=symbol, request_id=None, json=False)))
        view = self.cli.last_view
        if code != OK or view is None or not view.get('conversation_id'):
            return
        if self.yes('Open it now? [Y/n] ', True):
            self.attempt(lambda: self.cli.open(Namespace(reference=view['conversation_id'], format='text')))
        self.offer_watchlist(symbol)

    def offer_watchlist(self, symbol):
        """An optional offer: if the membership cannot be read, it is simply not made."""
        from stock_mates.workbench.cli import _Refusal
        try:
            found = self.cli.with_session(lambda deps: self.cli.watchlist_op(deps, 'get', symbol))
        except _Refusal:
            return
        if not found or not found[0]:
            return
        membership = found[0][0]
        if membership.is_watchlisted or membership.eligibility != 'eligible':
            return
        if self.yes(f'Add {symbol} to watchlist? [y/N] ', False):
            self.add_or_remove('add', symbol)

    def add_or_remove(self, action, symbol):
        result = self.attempt(lambda: self.cli.with_session(lambda deps: self.cli.watchlist_op(deps, action, symbol)))
        if result:
            self.cli.say(result[1])

    def edit_watchlist(self):
        action = (self.ask('a  add   r  remove   b  back: ') or 'b').lower()
        if action not in {'a', 'r'}:
            return
        symbol = self.ask('Ticker: ')
        if symbol:
            self.add_or_remove('add' if action == 'a' else 'remove', symbol.upper())
