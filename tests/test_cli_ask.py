"""`stockmates ask` (#1500): one stateless answer from a saved report's stored evidence, its citations resolved,
and the ready-to-use command and optional prompt after a report. Mocked model client; zero network."""
import io
import json
from types import SimpleNamespace

import pytest

from tests.test_cli import run_cli
from tests.test_report_answer_mode import MODEL, _reply

GOOD = ('The company sells enterprise software contracts. [P1]', ['P1'])


class Client:
    model = MODEL

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def complete(self, messages, *, controls):
        self.sent.append(json.loads(messages[1].content))
        if not self.replies:
            raise AssertionError('no model call expected')
        return SimpleNamespace(text=self.replies.pop(0), refusal=None, finish_reason='stop', model=MODEL,
                               usage_metadata={'prompt_tokens': 1200, 'completion_tokens': 80, 'total_tokens': 1280})


@pytest.fixture(scope='module')
def saved(tmp_path_factory):
    from tests.test_report_adaptive_sections import run_adaptive
    receipt, _, directory = run_adaptive(tmp_path_factory.mktemp('ask'))
    return receipt.record['saved_report']['conversation_id'], directory


@pytest.fixture
def client(monkeypatch):
    from stock_mates.workbench import lifecycle
    holder = Client()
    monkeypatch.setattr(lifecycle, '_answer_client', lambda settings: holder)
    return holder


def ask(saved, question='What does the company sell?', *argv, reference=None):
    conversation, directory = saved
    return run_cli(['ask', reference or conversation, question, *argv], directory=directory,
                   settings=SimpleNamespace())


def test_ask_answers_once_with_no_earlier_pairs_and_resolves_each_citation(saved, client):
    client.replies.append(_reply(claims=[GOOD]))
    code, out, err = ask(saved)
    assert code == 0 and err == ''
    assert len(client.sent) == 1 and client.sent[0]['pairs_context_only'] == []
    assert 'enterprise software contracts' in out
    sources = out[out.index('Sources:'):]
    assert sources.splitlines()[1].startswith('  [P1] 10-K (period ')
    assert 'Tokens: 1,200 in, 80 out' in out


def test_ask_json_carries_the_service_body_and_the_resolved_sources(saved, client):
    client.replies.append(_reply(claims=[GOOD]))
    code, out, _ = ask(saved, 'What does the company sell?', '--json')
    body = json.loads(out)
    assert code == 0 and body['status'] == 'answered' and body['schema_version'] == 'report-answer.v2'
    assert [s['id'] for s in body['sources']] == ['P1'] and body['sources'][0]['kind'] == 'passage'
    assert body['usage'] == {'input_tokens': 1200, 'output_tokens': 80}


def test_a_ticker_names_its_latest_report(saved, client):
    from tests.test_whole_filing_coverage import _issuer_identity
    client.replies.append(_reply(claims=[GOOD]))
    code, out, _ = ask(saved, reference=_issuer_identity().symbol.lower())
    assert code == 0 and 'Sources:' in out


def test_an_honest_gap_is_an_answer_not_a_refusal(saved, client):
    """Insufficient evidence exits 0 with the gap text; technical refusals exit 3 or 4 (below)."""
    from stock_mates.workbench.modules.report_qa.service import report_evidence
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    view = report_evidence(PlannerReceiptReader(saved[1]), saved[0])
    client.replies.append(_reply(status='gap', needs=[view['needs'][0]['id']]))
    code, out, err = ask(saved)
    assert code == 0 and err == '' and 'Sources:' not in out and out.strip()
    client.replies.append(_reply(claims=[('Contracts rose 4,173 units. [P1]', ['P1'])]))
    code, out, err = ask(saved, 'How many units?')
    assert code == 0 and err == '' and '4,173' not in out  # unverified: no claim text


@pytest.mark.parametrize('reply,question,code_name,status,calls', [
    ('not json', 'What does the company sell?', 'answer_check_failed', 4, 1),
    (None, 'Use only 8-K filings. What changed?', 'answer_restriction_clarification', 3, 0),
    (None, '   ', 'answer_question_invalid', 3, 0),
    (None, 'x' * 1025, 'answer_question_invalid', 3, 0),
])
def test_refusals_have_their_exit_codes(saved, client, reply, question, code_name, status, calls):
    if reply is not None:
        client.replies.append(reply)
    code, out, err = ask(saved, question)
    assert (code, out) == (status, '') and f'({code_name})' in err and len(client.sent) == calls


def test_an_unknown_report_and_a_too_large_report_refuse_before_any_call(saved, client, monkeypatch):
    from stock_mates.research import report_pool_direct_writer as W
    code, _, err = ask(saved, reference='f' * 64)
    assert code == 3 and '(report_not_found)' in err
    monkeypatch.setattr(W, 'answer_byte_limit', lambda model: 1)
    code, _, err = ask(saved)
    assert code == 3 and '(answer_request_too_large)' in err and client.sent == []


@pytest.mark.parametrize('error,code_name', [('model', 'model_not_selected'),
                                             ('backend', 'report_llm_backend_invalid')])
def test_an_unusable_model_selection_is_a_configuration_error(saved, monkeypatch, error, code_name):
    from stock_mates.config import ModelNotSelected
    from stock_mates.workbench import lifecycle

    def fail(settings):
        raise ModelNotSelected('pick one') if error == 'model' else ValueError('report_llm_backend_invalid')
    monkeypatch.setattr(lifecycle, '_answer_client', fail)
    code, _, err = ask(saved)
    assert code == 2 and f'({code_name})' in err


def test_ask_help_says_it_does_no_new_retrieval(capsys):
    from stock_mates.workbench import cli
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(['ask', '--help'])
    text = ' '.join(capsys.readouterr().out.split())
    assert 'evidence a saved report already holds' in text and 'No new retrieval' in text


# After a report ---------------------------------------------------------------------------------

class Tty(io.StringIO):
    def isatty(self):
        return True


def _cli(stdin, out, saved=None):
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    from stock_mates.workbench.cli import Cli
    return Cli(compose=None, reader=lambda: PlannerReceiptReader(saved[1]) if saved else None,
               settings=lambda: SimpleNamespace(), env_file=None, out=out, err=io.StringIO(), stdin=stdin, poll=0)


def test_a_completed_report_prints_a_ready_to_use_ask_command():
    out = io.StringIO()
    view = {'status': 'completed', 'conversation_id': 'c' * 64, 'symbol': 'AAPL', 'cutoff': '2026-10-09'}
    assert _cli(io.StringIO(), out).settled(view, False) == 0
    assert f'Ask about it: stockmates ask {"c" * 64} "<question>"' in out.getvalue()


@pytest.mark.parametrize('stdin,out,prompted', [(Tty('Q?\n'), Tty(), True), (io.StringIO('Q?\n'), Tty(), False),
                                                (Tty('Q?\n'), io.StringIO(), False)])
def test_the_report_asks_only_when_both_ends_are_a_terminal(monkeypatch, stdin, out, prompted):
    from stock_mates.workbench.cli import Cli, OK
    cli = _cli(stdin, out)
    asked = []

    def runs(self, action):
        self.last_view = {'status': 'completed', 'conversation_id': 'c' * 64}
        return OK
    monkeypatch.setattr(Cli, 'with_runs', runs)
    monkeypatch.setattr(Cli, 'ask_loop', lambda self, conversation: asked.append(conversation))
    assert cli.report(SimpleNamespace(symbol='AAPL', request_id=None, json=False)) == OK
    assert asked == (['c' * 64] if prompted else [])
    assert cli.report(SimpleNamespace(symbol='AAPL', request_id=None, json=True)) == OK
    assert asked == (['c' * 64] if prompted else [])  # --json never prompts


def test_the_prompt_answers_each_question_statelessly_until_an_empty_line(saved, client):
    client.replies += [_reply(claims=[GOOD]), _reply(claims=[GOOD])]
    out = Tty()
    _cli(Tty('What does it sell?\nAnd again?\n\nnever read\n'), out, saved).ask_loop(saved[0])
    assert [s['pairs_context_only'] for s in client.sent] == [[], []]
    assert out.getvalue().count('Ask a question about this report (Enter to finish): ') == 3
    assert out.getvalue().count('Sources:') == 2


def test_a_refused_question_lets_the_next_one_through_and_ctrl_c_ends_quietly(saved, client):
    client.replies.append(_reply(claims=[GOOD]))
    out = Tty()
    cli = _cli(Tty('Use only 8-K filings. What changed?\nWhat does it sell?\n'), out, saved)
    cli.ask_loop(saved[0])  # end of input ends it
    assert '(answer_restriction_clarification)' in cli.err.getvalue() and out.getvalue().count('Sources:') == 1

    class Interrupt(Tty):
        def readline(self):
            raise KeyboardInterrupt
    cli = _cli(Interrupt(), Tty(), saved)
    assert cli.ask_loop(saved[0]) is None
