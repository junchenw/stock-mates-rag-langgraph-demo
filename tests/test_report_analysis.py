"""The writer's analysis mode (#1490): deterministic inputs, request bounds and per-item validation."""
import json

import pytest

from stock_mates.research import report_analysis as A
from tests.synthetic_money import MEANING_NINE_MONTH_AMOUNT

MODEL = 'claude-haiku-5-5'
REPORT_MODELS = ('claude-haiku-5-5', 'gpt-6-luna')  # every profile carrying writer values


def _view(**over):
    view = {
        'evidence_cutoff': '2026-11-16T00:00:00.000000Z',
        'sections': [{'id': 'performance', 'title': 'Results'}, {'id': 'risks', 'title': 'Risks'}],
        'claims': [
            {'id': 'C1', 'section_id': 'performance', 'section': 'Results', 'kind': 'fact',
             'text': 'Revenue was 120 USD for the quarter [P1].', 'citation_ids': ['P1']},
            {'id': 'C2', 'section_id': 'risks', 'section': 'Risks', 'kind': 'fact',
             'text': 'The company depends on one supplier [P3].', 'citation_ids': ['P3']},
        ],
        'figure_lines': [
            {'id': 'F1', 'text': 'Reported Revenue for FY2026 Q3: 120 USD. [' + 'a' * 64 + ']',
             'citation_ids': ['x'], 'periods': []},
            {'id': 'F2', 'text': 'Reported Revenue for FY2025 Q3, as the prior-year comparative: 100 USD.',
             'citation_ids': ['y'], 'periods': []},
        ],
        'passages': [
            {'id': 'P1', 'form': '10-Q', 'report_date': '2026-09-30', 'accession': 'a', 'heading': 'MD&A',
             'text': 'Revenue for the quarter was 120.', 'cited': True},
            {'id': 'P2', 'form': '10-Q', 'report_date': '2026-09-30', 'accession': 'a', 'heading': 'MD&A',
             'text': 'Revenue increased 20%, primarily due to higher unit volume. Costs rose.', 'cited': False},
            {'id': 'P3', 'form': '10-K', 'report_date': '2025-12-31', 'accession': 'b', 'heading': 'Risk Factors',
             'text': 'We depend on a single supplier for key parts, which supplied 70% of parts.', 'cited': True},
            {'id': 'P4', 'form': '10-K', 'report_date': '2025-12-31', 'accession': 'b', 'heading': 'Other',
             'text': 'Unrelated boilerplate about the annual meeting.', 'cited': False},
        ],
        'limitations': ['Coverage note.'],
    }
    view.update(over)
    return view


def _reply(*items):
    return json.dumps({'items': list(items)})


def _item(**over):
    item = {'section_id': 'performance', 'basis': 'interpretation', 'claim_ids': ['C1', 'C2'], 'citation_ids': ['P1'],
            'text': 'Quarterly sales may be exposed to the single source the report names for parts [P1].'}
    item.update(over)
    return item


def test_inputs_are_the_report_s_own_facts_and_the_passages_its_claims_cite():
    """Revision 3 (#1490): fact-first context, no selector. Every passage a claim cites is sent whole; no uncited
    passage is sent, however relevant its wording."""
    payload = A.analysis_inputs(_view())
    assert set(payload) == {'report_as_of', 'sections', 'validated_claims', 'figure_lines', 'evidence_package',
                            'limitations_context_only'}
    assert [p['ID'] for p in payload['evidence_package']] == ['P1', 'P3']  # P2 (uncited cue passage) is not sent
    assert all(set(p) == {'ID', 'heading', 'form', 'report_date', 'text'} for p in payload['evidence_package'])
    assert [c['ID'] for c in payload['validated_claims']] == ['C1', 'C2']
    assert all('[' not in f['text'] for f in payload['figure_lines'])


def test_inputs_send_every_cited_passage_whole():
    big = [{'id': f'P{i}', 'form': '10-Q', 'report_date': '2026-09-30', 'accession': 'a', 'heading': 'h',
            'text': ('Revenue increased due to demand. ' * 60)[:1900], 'cited': True} for i in range(1, 80)]
    claims = [{'id': 'C1', 'section_id': 'performance', 'section': 'Results', 'kind': 'fact',
               'text': 'Revenue rose [P1].', 'citation_ids': [p['id'] for p in big]}]
    payload = A.analysis_inputs(_view(passages=big, claims=claims))
    assert [p['text'] for p in payload['evidence_package']] == [p['text'] for p in big]  # no budget, never cut


def test_rules_ask_for_a_section_synthesis_with_no_unstated_link():
    """Simplified writer (#1490): one hedged synthesis per section of facts the report establishes there; no link the
    cited facts do not state; none is fine."""
    assert A.POLICY == 'report-analysis-mode.v5'
    assert A.MAX_ITEMS == 3 and A.MAX_PER_SECTION == 1 and A.BASES == ('computed', 'interpretation')
    for principle in ('summarises and connects at least two facts the report', 'states what they imply',
                      'that the cited facts do not state themselves', 'A hedge does not supply a missing link',
                      'at most one item per section and 3 in all', 'None is fine'):
        assert principle in A.RULES
    for retired in ('relation_candidates', 'used_in_report', 'reader question', 'another line item',
                    'filing_attributed', 'side by side', 'that no single claim says', 'at most 2 per section'):
        assert retired not in A.RULES


@pytest.mark.parametrize('model', REPORT_MODELS)
def test_request_uses_writer_profile_on_every_report_model(model):
    messages, controls, raw = A.analysis_request(_view(), model=model)
    assert messages[0].content.startswith(A.WRITER_CORE)
    assert controls.response_format['json_schema']['name'] == A.SCHEMA_NAME
    assert controls.reasoning_effort  # the profile's writer effort
    assert len(raw) <= A.analysis_byte_limit(model)


def test_request_over_the_forecast_bound_is_skipped_not_trimmed(monkeypatch):
    monkeypatch.setattr(A, 'analysis_byte_limit', lambda model: 1000)
    with pytest.raises(A.AnalysisSkipped) as error:
        A.analysis_request(_view(), model=MODEL)
    assert error.value.reason == 'analysis_request_too_large'


def test_unknown_model_skips():
    with pytest.raises(A.AnalysisSkipped) as error:
        A.analysis_request(_view(), model='nobody/none')
    assert error.value.reason == 'analysis_model_unavailable'


def test_valid_item_is_kept_with_its_fields():
    result = A.parse_analysis(_reply(_item()), _view())
    assert result['outcome'] == 'items'
    assert [(i['claim_ids'], i['citation_ids']) for i in result['items']] == [(['C1', 'C2'], ['P1'])]
    assert result['dropped'] == []


def test_zero_items_is_a_valid_outcome():
    assert A.parse_analysis(_reply(), _view()) == {'outcome': 'none', 'reason': 'analysis_no_items', 'items': [],
                                                    'dropped': []}


@pytest.mark.parametrize('text', ['not json', '{"items": [{"section_id": 1}]}', '{"other": []}'])
def test_invalid_reply_gives_no_analysis(text):
    result = A.parse_analysis(text, _view())
    assert result == {'outcome': 'none', 'reason': 'analysis_schema_invalid', 'items': [], 'dropped': []}


@pytest.mark.parametrize('over,reason', [
    ({'section_id': 'nowhere'}, 'analysis_section_unknown'),
    ({'basis': 'filing_attributed'}, 'analysis_basis_invalid'),
    ({'citation_ids': ['P9'], 'text': 'Sales may be exposed to one source [P9].'}, 'analysis_citation_unknown'),
    ({'citation_ids': ['P1', 'P2'], 'text': 'Sales may be exposed to one source [P1][P2].'},
     'analysis_citation_unknown'),  # an uncited passage is not in the package
    ({'claim_ids': ['C9', 'C1']}, 'analysis_claim_unknown'),
    ({'text': 'Sales may be exposed to one source [P3].'}, 'analysis_marker_uncited'),
    ({'claim_ids': ['C1']}, 'analysis_premises_too_few'),
    ({'claim_ids': ['C1', 'C1']}, 'analysis_premises_too_few'),
    ({'claim_ids': [], 'citation_ids': ['F1', 'P1'], 'text': 'Sales may be exposed to one source [F1][P1].'},
     'analysis_premises_too_few'),  # a passage is support, never a premise
    ({'claim_ids': ['C1'], 'citation_ids': ['F1', 'P3'], 'text': 'Sales may be exposed to one source [F1][P3].'},
     'analysis_passage_unsupported'),  # P3 is cited by a claim, but not by this item's premise
    ({'text': 'Sales may be exposed to a source that supplied 70% of parts [P3].', 'citation_ids': ['P3']},
     'analysis_numeric'),  # in the passage, stated by no premise
    ({'text': 'Sales may be exposed to one source, as revenue was 135 USD [P1].'}, 'analysis_numeric'),
    ({'citation_ids': ['F1', 'F2'], 'claim_ids': [], 'basis': 'computed',
      'text': 'Revenue rose because of pricing, as the figures show 120 USD against 100 USD [F1][F2].'},
     'analysis_cause_unstated'),
    ({'text': 'Revenue was 120 USD for the quarter [P1].'}, 'analysis_restates'),
    ({'text': 'Investors should buy the shares given the single source [P1].'}, 'analysis_safety'),
    ({'text': 'The figure line suggests exposure to one source [P1].'}, 'analysis_internal_term'),
    ({'text': 'One. Two. Three sentences about one source [P1].'}, 'analysis_too_long'),
])
def test_failing_item_is_dropped_alone(over, reason):
    result = A.parse_analysis(_reply(_item(**over), _item(section_id='risks', citation_ids=['P3'],
        text='Reliance on one source of parts may make sales steadiness depend on that source [P3].')), _view())
    assert [d['reasons'] for d in result['dropped']] == [[reason]]
    assert [i['section_id'] for i in result['items']] == ['risks']


def test_premises_are_claims_and_figures_and_a_passage_rides_on_a_premise_claim():
    figures_only = _item(claim_ids=[], basis='computed', citation_ids=['F1', 'F2'],
                         text='The reported figures show quarterly revenue of 120 USD against 100 USD a year '
                              'earlier [F1][F2].')
    claim_and_figure = _item(section_id='risks', claim_ids=['C2'], citation_ids=['F1', 'P3'],
                             text='Reliance on one source may matter more as sales reach 120 USD [F1][P3].')
    result = A.parse_analysis(_reply(figures_only, claim_and_figure), _view())
    assert result['dropped'] == [] and len(result['items']) == 2


def test_caps_drop_extra_items_per_section_and_in_total():
    texts = [f'Quarterly sales may be exposed to the single source the report names, point {w} [P1].'
             for w in ('alpha', 'beta')]
    result = A.parse_analysis(_reply(*[_item(text=t) for t in texts]), _view())
    assert [d['reasons'] for d in result['dropped']] == [['analysis_section_cap']]  # one synthesis per section
    sections = [{'id': s, 'title': s} for s in ('performance', 'risks', 'outlook', 'balance')]
    many = [_item(section_id=s['id'], text=f'Quarterly sales may be exposed to the single source, point {s["id"]} [P1].')
            for s in sections]
    result = A.parse_analysis(_reply(*many), _view(sections=sections))
    assert len(result['items']) == A.MAX_ITEMS == 3
    assert result['dropped'] == [{'index': 3, 'reasons': ['analysis_total_cap']}]


def test_all_items_dropped_is_none_with_the_drops_recorded():
    result = A.parse_analysis(_reply(_item(section_id='nowhere')), _view())
    assert result['outcome'] == 'none' and result['reason'] == 'analysis_all_dropped'
    assert len(result['dropped']) == 1


def test_meaning_checks_drop_a_reversed_change_and_a_contradicted_limitation():
    from stock_mates.research.report_claim_semantics import figure_facts
    from tests.test_report_claim_semantics import financial
    facts = figure_facts(financial())
    passage = {'id': 'P5', 'form': '10-Q', 'report_date': '2026-09-30', 'accession': 'a', 'heading': 'Equity',
               'cited': True, 'text': 'Diluted shares were 5250000000 shares and 5180000000 shares, primarily due '
               f'to buybacks. Share repurchases were {MEANING_NINE_MONTH_AMOUNT} in the nine months ended '
               'September 30, 2026.'}
    claims = [*_view()['claims'],
              {'id': 'C3', 'section_id': 'performance', 'section': 'Results', 'kind': 'fact', 'citation_ids': ['P5'],
               'text': 'Diluted shares were 5250000000 shares and 5180000000 shares, mainly from buybacks [P5].'},
              {'id': 'C4', 'section_id': 'risks', 'section': 'Risks', 'kind': 'fact', 'citation_ids': ['P5'],
               'text': f'The company bought back stock worth {MEANING_NINE_MONTH_AMOUNT} over the nine months ended '
                       'September 30, '
                       '2026, under its authorization, funded from cash on hand [P5].'}]
    view = _view(passages=[*_view()['passages'], passage], claims=claims,
                 limitations=['Share repurchase payments for the nine months were not supplied.'])
    reversed_change = _item(claim_ids=['C3', 'C1'], citation_ids=['P5'], text='One reading is that the share count '
                            'went from 5250000000 shares to 5180000000 shares while sales held up [P5].')
    stated = _item(claim_ids=['C4', 'C2'], citation_ids=['P5'], section_id='risks', text='Supplier reliance may '
                   f'sit beside share repurchases of {MEANING_NINE_MONTH_AMOUNT} in the nine months ended '
                   'September 30, 2026 [P5].')
    for item in (reversed_change, stated):
        assert A.parse_analysis(_reply(item), view)['outcome'] == 'items'  # without facts, both pass
        assert A.parse_analysis(_reply(item), view, facts)['dropped'][0]['reasons'] == ['analysis_meaning']
