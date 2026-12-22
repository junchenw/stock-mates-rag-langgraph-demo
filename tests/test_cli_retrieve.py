"""`stockmates retrieve` (#1500): the evidence boundary, the three ranks per passage, --top, --json and refusals."""
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from tests.test_cli import run_cli
from tests.test_question_retrieval import CUTOFF, QUESTION, corpus  # noqa: F401 (fixture)


def _settings():
    return SimpleNamespace()


@pytest.fixture
def prepared(corpus, monkeypatch):  # noqa: F811
    from stock_mates.research import question_retrieval as module
    seen = []

    @contextmanager
    def evidence(settings, symbol, *, repository_root):
        seen.append(symbol)
        yield SimpleNamespace(identity=corpus['identity'], source_session=corpus['session'],
                              selection=SimpleNamespace(build_id=corpus['build_id'], cutoff=CUTOFF),
                              dense_configuration=corpus['config'])
    monkeypatch.setattr(module, 'prepared_evidence', evidence)
    return seen


def _retrieve(*argv):
    return run_cli(['retrieve', 'AAPL', QUESTION, *argv], settings=_settings())


def test_retrieve_shows_the_evidence_boundary_and_every_rank(prepared):
    from stock_mates.research.question_retrieval import retrieve_question  # noqa: F401
    code, out, err = _retrieve()
    assert code == 0 and err == '' and prepared == ['AAPL']
    lines = out.splitlines()
    assert 'no model answer' in lines[0]
    assert lines[1] == f'Evidence cutoff: {CUTOFF}'
    assert lines[2].startswith('Filings searched: 10-K filed ') and 'passages in scope' in lines[2]
    assert lines[3] == f'Question: {QUESTION}'
    rows = [line for line in lines if line.startswith(' 1. ') or line.startswith('    ranks: ')]
    assert rows[0].startswith(' 1. 10-K filed ') and '· Item ' in rows[0]
    assert all(label in rows[1] for label in ('fused 1', 'keywords ', 'meaning '))
    assert 'keywords = BM25 over every question word' in out and 'baseline' in out


def test_top_bounds_the_rows_and_json_keeps_every_ranking(prepared):
    code, out, _ = _retrieve('--top', '1')
    assert code == 0 and ' 2. ' not in out and ' 1. ' in out
    code, out, _ = _retrieve('--json')
    result = json.loads(out)
    assert code == 0 and set(result['rankings']) == {'fused', 'lexical', 'dense', 'fused_baseline', 'lexical_baseline'}
    assert result['cutoff'] == CUTOFF and result['filings'][0]['form'] == '10-K'
    assert set(result['passages']) == {c for r in result['rankings'].values() for c in r}


@pytest.mark.parametrize('top', ['0', '11'])
def test_top_outside_the_fused_ranking_refuses(prepared, top):
    code, _, err = _retrieve('--top', top)
    assert code == 2 and '(retrieve_top_invalid)' in err and prepared == []


@pytest.mark.parametrize('question,code_name', [('  ', 'question_invalid'), ('x' * 513, 'question_too_long')])
def test_an_unusable_question_refuses_before_loading_anything(question, code_name):
    from tests.test_cli import _no_settings
    from stock_mates.workbench import cli
    import io
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(['retrieve', 'AAPL', question], settings=_no_settings, compose=lambda: None,
                    reader=lambda: None, env_file=lambda: None, out=out, err=err)
    assert code == 3 and f'({code_name})' in err.getvalue()


@pytest.mark.parametrize('raised,code_name,status', [
    ('retrieve_company_not_prepared', 'retrieve_company_not_prepared', 3),
    ('retrieve_embedding_model_mismatch', 'retrieve_embedding_model_mismatch', 3),
    ('report_company_identity_mismatch', 'report_company_identity_mismatch', 3),
    ('report_preparation_busy', 'report_preparation_busy', 3),
    ('retrieve_evidence_changed', 'retrieve_evidence_changed', 3),
    ('configuration', 'report_preparation_configuration_invalid', 2),
    ('binding', 'retrieve_embedding_model_mismatch', 3),
    ('model', 'model_not_selected', 2),
    ('engine', 'scoped_source_build_invalid', 4),  # unclassified: named by its code, never a traceback
])
def test_composition_refusals_have_their_exit_codes(monkeypatch, raised, code_name, status):
    from stock_mates.config import ModelNotSelected
    from stock_mates.research import question_retrieval as module
    errors = {'configuration': ValueError('report_preparation_configuration_invalid'),
              'binding': ValueError('report_embedding_binding_invalid'),
              'model': ModelNotSelected('pick a model'),
              'engine': ValueError('scoped_source_build_invalid')}

    @contextmanager
    def evidence(settings, symbol, *, repository_root):
        raise errors.get(raised) or module.QuestionRetrievalRefused(raised)
        yield
    monkeypatch.setattr(module, 'prepared_evidence', evidence)
    code, out, err = _retrieve()
    assert code == status and out == '' and f'({code_name})' in err
    from stock_mates.workbench.cli.messages import explain
    assert 'no report was written' not in explain(code_name)[0]


def test_retrieve_help_says_what_it_is_and_is_not(capsys):
    from stock_mates.workbench import cli
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(['retrieve', '--help'])
    text = ' '.join(capsys.readouterr().out.split())
    assert 'no language-model call' in text and 'nothing is saved' in text and 'stockmates ask' in text
    assert '512 bytes' in text and '"risk"' in text
    # #1502: question retrieval's keyword arm is not the report's (#1507); the help must not say it is
    assert 'one BM25 query over every substantive question word' in text and 'the hybrid search a report uses' not in text
    assert 'report\'s original keyword and fused rankings as a baseline' in text and 'all three rankings' not in text
