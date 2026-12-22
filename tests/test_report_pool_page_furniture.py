"""report-pool-priority.v10 (#1221): table rows of two words or fewer are never topic-eligible.

Deterministic and zero-network: no provider, embedding or LLM call.
"""
from types import SimpleNamespace

import pytest

from stock_mates.llm import model_profiles
from stock_mates.research.report_planner_led import is_page_furniture
from tests.test_report_planner_led import request
from tests.test_report_profile_uniform_capacity import REPORT_PROFILES
from tests.test_report_source_first import _filing, _v6_annual
from tests.synthetic_money import FURNITURE_ROW_AMOUNT

BODIES = ('Page 12', 'Segment\tRevenue grew 12%', 'Table of contents')
LIMIT = 655360


def _annual(tables, text='<p>Revenue grew.</p>'):
    html = ''.join(f'<table><tr>{"".join(f"<td>{c}</td>" for c in t.split(chr(9)))}</tr></table>' for t in tables)
    return _v6_annual(_filing('10-K', '0000999001-26-000001', 1,
        f'<h2>Item 1. Business</h2><p>Core contracts.</p><h2>Item 7. Discussion</h2>{text}{html}'))


def _by_body(source):
    return {c.body: c for c in source.chunks}


def _eligible(source):
    from stock_mates.research.report_planner_led import eligible_topic_chunks, topic_scope
    return {c.chunk_id for c in topic_scope(eligible_topic_chunks((source,), cutoff=request().requested_at))}


def test_a_two_word_table_row_is_not_topic_eligible():
    source = _annual(['Page 12', 'Segment\tRevenue grew 12%'])
    assert _by_body(source)['Page 12'].chunk_id not in _eligible(source)


def test_a_three_word_table_row_is_still_topic_eligible():
    source = _annual(['Page 12', 'Segment\tRevenue grew 12%'])
    assert _by_body(source)['Segment\tRevenue grew 12%'].chunk_id in _eligible(source)


def test_non_table_rows_are_unchanged_whatever_their_length():
    source = _annual(['Page 12'], text='<p>Rates.</p>')
    bodies = _by_body(source)
    assert bodies['Core contracts.'].body_kind == 'narrative'
    assert len(bodies['Core contracts.'].body.split()) == 2
    assert bodies['Core contracts.'].chunk_id in _eligible(source)


def test_the_pool_refuses_a_furniture_topic_rank_and_keeps_it_out_of_foundation_rows():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    source = _annual(['Page 12', 'Segment\tRevenue grew 12%'])
    furniture = _by_body(source)['Page 12']
    kwargs = dict(sources=(source,), cutoff=request().requested_at, byte_limit=LIMIT,
                  priority_policy=POOL_PRIORITY_POLICY)
    with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
        build_candidate_pool(rankings={'T1': [furniture.chunk_id]}, **kwargs)


def test_a_furniture_sized_figure_row_is_still_admitted_by_the_figure_route():
    """Only topic eligibility changes: a two-word Item 7 table that states a percent figure keeps its figure-row
    admission (the full window), though no topic may rank it."""
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    source = _annual(['Growth\t12%', 'Segment\tRevenue grew 12%'])
    figure = _by_body(source)['Growth\t12%']
    assert is_page_furniture(figure)
    pool = build_candidate_pool(sources=(source,), cutoff=request().requested_at, rankings={}, byte_limit=LIMIT,
                                priority_policy=POOL_PRIORITY_POLICY)
    assert figure.chunk_id in {r['chunk_id'] for r in pool['expanded']}


def test_the_word_count_is_on_the_row_body_only():
    assert is_page_furniture(SimpleNamespace(body_kind='table', body='Page\t12'))
    assert is_page_furniture(SimpleNamespace(body_kind='table', body=''))
    assert not is_page_furniture(SimpleNamespace(body_kind='table', body='Segment revenue grew'))
    assert not is_page_furniture(SimpleNamespace(body_kind='narrative', body='Page 12'))


def test_the_policy_is_v10_and_v9_is_gone():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY
    from stock_mates.research.report_coverage import POOL_POLICY
    assert POOL_PRIORITY_POLICY == POOL_POLICY == 'report-pool-priority.v16'


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_topic_eligibility_is_identical_under_every_report_profile(model):
    """Eligibility takes no profile input: the ids and the pool built at that profile's own budget are the same."""
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    source = _annual(list(BODIES))
    ids = _eligible(source)
    assert ids == {c.chunk_id for c in source.chunks} - {_by_body(source)['Page 12'].chunk_id}
    budget = min(model_profiles.profile(model).pool_byte_budget, LIMIT)
    ranked = sorted(ids)[:10]
    pool = build_candidate_pool(sources=(source,), cutoff=request().requested_at, rankings={'T1': ranked},
                                byte_limit=budget, priority_policy=POOL_PRIORITY_POLICY)
    assert {r['chunk_id'] for r in pool['expanded'] if r['topic_ranks']} <= set(ranked)
    assert _eligible(source) == ids


def test_a_full_run_retrieves_without_furniture_and_its_receipt_replays(tmp_path):
    """The producer's retrieval scope and the verifier's replay agree: furniture is out of the selected binding, still
    in the full window (company context, foundation, figure rows read it), and the receipt verifies."""
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    from tests.test_report_adaptive_sections import run_adaptive
    source = _annual(['Page 12', '2025 Annual Report\t23', 'Growth\t12%', 'Segment\tRevenue grew 12%'])
    receipt, _, _ = run_adaptive(tmp_path, source=source)
    footer = _by_body(source)['2025 Annual Report\t23'].chunk_id
    furniture = _by_body(source)['Page 12'].chunk_id
    selected = {c['chunk_id'] for c in receipt.record['retrieval']['selected_binding']['candidates']}
    assert footer not in selected
    assert furniture not in {c['chunk_id'] for c in receipt.record['retrieval']['selected_binding']['candidates']}
    assert furniture in {c['chunk_id'] for c in receipt.record['root']['candidates']}
    figure = _by_body(source)['Growth\t12%'].chunk_id
    assert figure in {r['chunk_id'] for r in receipt.record['pool']['expanded']}  # admitted by the figure route
    assert figure not in {c['chunk_id'] for c in receipt.record['retrieval']['selected_binding']['candidates']}
    assert verify_planner_receipt(receipt) == receipt


# #1221 (widened): page footers, a page number plus a filing or document name. Synthetic rows that mirror the shapes
# seen in retained filings; no filing text is copied.
FOOTERS = ('Alpha Beta Gamma 2025 Form 10-K 12', 'Letter to Shareholders Annual Report 5', 'Acme & Sons Co./2025 Form 10-K\t303', '2025 Annual Report\t23', '2025 Annual Report\t7', 'Acme Corp./2025 Form 10-K\t303',
           '328\tAcme Corp./2025 Form 10-K', 'Acme Corp. 2025 Form 10-K\t303', 'Form 10-K\t12', 'Form 10-Q\t4', '12\tForm 10-K',
           'Page 3 of 120', 'page 3 OF 120', 'Annual Report\t45')
# Rows that carry data or content: a footer-shaped row with a data word, a unit or a figure never matches, and neither
# do signature blocks, Item rows, cover rows and multi-row tables.
KEPT = ('Annual Report\t12%', f'Form 10-K\t{FURNITURE_ROW_AMOUNT}', 'Form 10-K\t1,234', 'Form 10-K\t12.5', 'Revenue Form 10-K 12',
        'Total 2025 Annual Report 45', 'Net change Annual Report 12', 'Form 10-K\tChange', 'Form 10-K 2025',
        'Item 1A.\tRisk Factors', 'Item 10.\tDirectors, Executive Officers, and Corporate Governance',
        'Acme Corp.\n(Registrant)', 'By:\t/s/ Jane Roe\nJane Roe, Chief Executive Officer',
        'Acme Corp.\nDate: May 7, 2026\tBy:\t/s/ Jane Roe\nJane Roe Chief Executive Officer',
        'Acme Corp.\nForm 10-K\nFor the Fiscal Year Ended September 27, 2026\nIndex',
        '(dollars in millions)\tThree Months\n2026\t2025\t% Change\nProvision for income taxes\t12\t10\t20 %',
        'Components of % Change 2026-2025\nLoss contingency\t17\t%\nCompensation costs\t4\t%',
        'Segment\tSquare Feet (in thousands)\nInnovative Medicine\t5,245\nMedTech\t5,118',
        'Form 10-K Summary 112', 'Alpha Beta Gamma Delta 2025 Form 10-K 12', 'Annual Report Credit Risk 12', 'Form 10-K Shares 100', 'Acme Corp. 2025 Form 10-K and Exhibits 303',
        'One Two Three Four Five Six Annual Report 45', 'Page 3 of 120 of revenue', 'Page 3 of', 'Page of 120', 'Pages 3 of 120', 'Form 10-K 1234')


@pytest.mark.parametrize('body', FOOTERS)
def test_a_page_footer_is_furniture(body):
    assert is_page_furniture(SimpleNamespace(body_kind='table', body=body))
    assert not is_page_furniture(SimpleNamespace(body_kind='narrative', body=body))


@pytest.mark.parametrize('body', KEPT)
def test_a_row_with_data_or_real_content_is_never_furniture(body):
    assert not is_page_furniture(SimpleNamespace(body_kind='table', body=body))


@pytest.mark.parametrize('model', REPORT_PROFILES)
@pytest.mark.parametrize('body', ('2025 Annual Report\t23', 'Page 3 of 120', 'Segment\tRevenue grew 12%'))
def test_footer_eligibility_is_identical_under_every_report_profile(model, body):
    """The footer rule takes no profile input: a footer is out of the topic scope and a data row stays in, under each."""
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    source = _annual([body])
    row = _by_body(source)[body]
    footer = body != 'Segment\tRevenue grew 12%'
    assert (row.chunk_id in _eligible(source)) is not footer
    if footer:
        budget = min(model_profiles.profile(model).pool_byte_budget, LIMIT)
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            build_candidate_pool(sources=(source,), cutoff=request().requested_at, rankings={'T1': [row.chunk_id]},
                                 byte_limit=budget, priority_policy=POOL_PRIORITY_POLICY)
