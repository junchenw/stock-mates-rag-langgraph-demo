"""Planner picks against the topic tier. report-pool-priority.v15 (#1310) admitted high-priority pick rows after
topic ranks 1 to 5; v16 (#1481) gives every pick an objective whose first rows join the floor, high before medium
before low, then need number, so a pick's first row is still kept ahead of the topic tail under the byte limit.
#1481 retired three v14 tier tests (high row between topic rank five and the tail, a topic-head row keeping its
tier, a promoted row moving ahead of the promoted tier): v16 has no tiers among claimed rows.

Deterministic and zero-network: synthetic rows, no filing text, no provider, embedding or LLM call.
"""
from tests.test_report_planner_led import _visible_limit
from tests.test_report_pool_recency import MDNA, _row, _text

ANNUAL_MDNA = ('Part II', 'Item 7. Management Discussion and Analysis')


def _order(rows, must_keep=None):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, _admission
    _p, order, _costs, demoted = _admission(rows, byte_limit=_visible_limit(rows, total=len(rows)),
                                            priority_policy=POOL_PRIORITY_POLICY, must_keep=must_keep or {},
                                            structure={}, debt_rows=frozenset())
    return [r['chunk_id'][0] for r in order], {k[0] for k in demoted}


def _bound(rows, limit):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    return bound_candidate_rows(rows, byte_limit=limit, priority_policy=POOL_PRIORITY_POLICY, must_keep={},
                                structure={}, debt_rows=frozenset())


def _need(row, **ranks):
    return {**row, 'need_ranks': {k: list(v) for k, v in ranks.items()}}


def _fixture():
    """Topic rank 5 (f) and 6 (s), a high (h) and a medium (m) need row in the 10-K background, a promoted latest
    10-Q MD&A row (p) and a plain background row (b)."""
    return [
        _row('b', '10-K', '2025-12-31', ANNUAL_MDNA, _text(1)),
        _need(_row('m', '10-K', '2025-12-31', ANNUAL_MDNA, _text(2)), P2=('medium', 1)),
        _row('p', '10-Q', '2026-09-30', MDNA, _text(3)),
        _row('s', '10-K', '2025-12-31', ANNUAL_MDNA, _text(4), topics={'T1': 6}),
        _need(_row('h', '10-K', '2025-12-31', ANNUAL_MDNA, _text(5)), P1=('high', 1)),
        _row('f', '10-K', '2025-12-31', ANNUAL_MDNA, _text(6), topics={'T1': 5}),
    ]


def test_the_policy_is_v16_and_the_topic_head_rank_is_gone():
    from stock_mates.research import report_planner_led
    assert report_planner_led.POOL_PRIORITY_POLICY == 'report-pool-priority.v16'
    assert report_planner_led.POOL_PRIORITY_POLICIES == {report_planner_led.POOL_PRIORITY_POLICY}
    assert not hasattr(report_planner_led, 'TOPIC_HEAD_RANK')



def test_must_keep_rows_stay_first():
    rows = _fixture()
    order, _demoted = _order(rows, must_keep={rows[0]['chunk_id']: 'figure'})
    assert order == ['b', 'h', 'm', 'p', 'f', 's']



def test_pick_floor_rows_order_high_before_low_then_need_number():
    rows = [
        _need(_row('x', '10-K', '2025-12-31', ANNUAL_MDNA, _text(1)), P1=('high', 2)),
        _need(_row('y', '10-K', '2025-12-31', ANNUAL_MDNA, _text(2)), P2=('high', 1)),
        _need(_row('z', '10-K', '2025-12-31', ANNUAL_MDNA, _text(3)), P3=('low', 1), P4=('high', 3)),
        _need(_row('w', '10-K', '2025-12-31', ANNUAL_MDNA, _text(4)), P5=('low', 1)),
        _row('s', '10-K', '2025-12-31', ANNUAL_MDNA, _text(5), topics={'T1': 9}),
    ]
    order, _demoted = _order(rows)
    # Objectives P1, P2, P4 (high), then P3 (z, already taken) and P5 (low), then the topic.
    assert order == ['x', 'y', 'z', 'w', 's']


def test_under_the_byte_limit_the_topic_tail_is_trimmed_before_a_high_need_row():
    rows = _fixture()
    by = {r['chunk_id'][0]: r for r in rows}
    # v16: the floor (h, m, p, f) fits; the topic's second row (s) and the unclaimed row (b) are trimmed.
    pool = _bound(rows, _visible_limit([by[c] for c in 'hmpf'], total=len(rows)))
    assert sorted(r['chunk_id'][0] for r in pool['expanded']) == ['f', 'h', 'm', 'p']
    assert {o['chunk_id'][0] for o in pool['omitted']} == {'s', 'b'}


def test_a_high_need_background_row_does_not_join_the_early_rows_of_the_restated_copy_rule():
    """The early rows (must-keep, topic, promoted) are v13's: an older topic row repeated by a newer high-need
    background row is not a restated copy, as before."""
    older = _row('o', '10-Q', '2026-06-30', MDNA, _text(1), topics={'T1': 1})
    newer = _need(_row('n', '10-Q', '2026-09-30', ('Notes to Financial Statements',), _text(1) + ' ' + _text(2)),
                  P1=('high', 1))
    order, demoted = _order([older, newer])
    assert demoted == set() and order == ['n', 'o']
    promoted = _row('n', '10-Q', '2026-09-30', MDNA, _text(1) + ' ' + _text(2))
    order, demoted = _order([older, promoted])
    assert demoted == {'o'} and order == ['n', 'o']
