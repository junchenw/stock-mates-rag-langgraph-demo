"""Planner picks in the pool, inside the same byte limit. v13 (#1269) ranked picked rows after the promoted tier,
high before medium before low; report-pool-priority.v16 (#1481) makes every pick an objective listed ahead of the
structural streams, high before medium before low, so its first rows join the floor behind only the must-keep rows."""
import re

import pytest

from tests.test_report_notes_scope import CUTOFF, V8, replay_quarter
from tests.test_report_planner_led import _visible_limit
from tests.test_report_pool_debt_reach import _ANNUAL_NOTES, _annual, _kinds, _quarter_notes


def _sources():
    return (_annual(_ANNUAL_NOTES), replay_quarter(_quarter_notes()))


def _pool(sources, **options):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    return build_candidate_pool(sources=sources, cutoff=CUTOFF, report_scope_policy=V8,
                                priority_policy=POOL_PRIORITY_POLICY,
                                **{'rankings': {}, 'needs': {}, 'byte_limit': 655360, 'retain_inputs': True,
                                   **options})


def _background(sources):
    rows = {r['chunk_id']: r for r in _pool(sources)['inputs']}
    tail = [k for k, r in rows.items() if r['foundation'] and (
        r['form'] == '10-K' or not any(re.search(r'\bitem\s+\d', h, re.I) for h in r['heading_path']))]
    assert len(tail) >= 3
    return rows, tail


def _limit(sources, rows, keep):
    from stock_mates.research.report_planner_led_packing import packing_structure
    return _visible_limit([rows[k] for k in keep], total=len(rows), structure=packing_structure(sources))


def test_the_policy_is_v16_everywhere():
    from stock_mates.research.report_coverage import POOL_POLICY
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICIES, POOL_PRIORITY_POLICY
    from stock_mates.research.report_planner_led_runtime import ADAPTIVE_POOL_PRIORITY_POLICIES
    assert POOL_PRIORITY_POLICY == POOL_POLICY == 'report-pool-priority.v16'
    assert POOL_PRIORITY_POLICIES == {POOL_PRIORITY_POLICY}
    assert set(ADAPTIVE_POOL_PRIORITY_POLICIES.values()) == {POOL_PRIORITY_POLICY}


def test_a_picked_row_ranks_ahead_of_background_rows_at_the_same_limit():
    sources = _sources()
    rows, tail = _background(sources)
    last = tail[-1]
    early = [k for k in rows if k not in tail]
    limit = _limit(sources, rows, [*early, last])
    plain = {r['chunk_id'] for r in _pool(sources, byte_limit=limit)['expanded']}
    picked = _pool(sources, byte_limit=limit, needs={'T2': {'priority': 'low', 'ids': [last]}})
    kept = {r['chunk_id'] for r in picked['expanded']}
    assert last not in plain and last in kept
    assert set(early) <= kept and set(early) <= plain
    row = next(r for r in picked['expanded'] if r['chunk_id'] == last)
    assert row['need_ranks'] == {'T2': ['low', 1]}


def test_high_priority_is_kept_before_low_when_space_runs_out():
    sources = _sources()
    rows, tail = _background(sources)
    a, b = tail[-1], tail[-2]
    _areas, keep = _kinds(sources)
    # v16: only the must-keep rows precede the picks, so the room is theirs plus the larger of the two picked rows.
    limit = _limit(sources, rows, [*keep, max((a, b), key=lambda k: len(rows[k]['body']))])
    pool = _pool(sources, byte_limit=limit, needs={'T2': {'priority': 'low', 'ids': [a]},
                                                   'T3': {'priority': 'high', 'ids': [b]}})
    kept = {r['chunk_id'] for r in pool['expanded']}
    assert b in kept and a not in kept
    omitted = next(o for o in pool['omitted'] if o['chunk_id'] == a)
    assert omitted['need_ranks'] == {'T2': ['low', 1]}


def test_must_keep_rows_stay_ahead_of_medium_and_low_picks():
    # v16 (#1481): the promoted (stream) rows no longer stay ahead of medium and low picks; a pick objective's first
    # row joins the floor ahead of the streams, and only the must-keep rows precede it.
    sources = _sources()
    rows, tail = _background(sources)
    areas, keep = _kinds(sources)
    limit = _limit(sources, rows, [*keep, *tail])
    for priority in ('medium', 'low'):
        pool = _pool(sources, byte_limit=limit, needs={f'T{i + 1}': {'priority': priority, 'ids': [k]}
                                                       for i, k in enumerate(tail, 1)})
        kept = {r['chunk_id'] for r in pool['expanded']}
        assert set(keep) <= kept and set(tail) <= kept and not set(areas) <= kept


def test_v14_high_picks_displace_early_rows_but_not_must_keep():
    sources = _sources()
    rows, tail = _background(sources)
    _areas, keep = _kinds(sources)
    early = [k for k in rows if k not in tail]
    limit = _limit(sources, rows, early)
    pool = _pool(sources, byte_limit=limit, needs={f'T{i + 1}': {'priority': 'high', 'ids': [k]}
                                                   for i, k in enumerate(tail, 1)})
    kept = {r['chunk_id'] for r in pool['expanded']}
    assert set(keep) <= kept and set(tail) & kept and not set(early) <= kept


def test_a_pick_on_an_area_row_is_a_no_op_and_area_rows_carry_no_need_ranks():
    sources = _sources()
    rows, _tail = _background(sources)
    areas, _keep = _kinds(sources)
    area = next(iter(areas))
    pool = _pool(sources, needs={'T2': {'priority': 'high', 'ids': [area]}})
    row = next(r for r in pool['expanded'] if r['chunk_id'] == area)
    assert 'need_ranks' not in row
    assert pool['expanded'] == _pool(sources)['expanded']


def test_no_picks_leave_the_pool_unchanged_and_the_byte_limit_holds():
    sources = _sources()
    rows, tail = _background(sources)
    limit = _limit(sources, rows, [k for k in rows if k not in tail[-2:]])
    plain = _pool(sources, byte_limit=limit)
    picked = _pool(sources, byte_limit=limit, needs={'T2': {'priority': 'high', 'ids': tail[-2:]}})
    assert plain['visible_bytes'] <= limit and picked['visible_bytes'] <= limit
    assert len(picked['expanded']) <= len(rows)


def test_need_ranks_never_reach_the_writer_rows():
    from stock_mates.research.report_planner_led import writer_row
    row = {'id': 'P1', 'chunk_id': 'c', 'body': 'Text.', 'context': '', 'heading_path': [], 'topic_ranks': {}}
    assert writer_row({**row, 'need_ranks': {'T2': ['high', 1]}}) == writer_row(row)


@pytest.mark.parametrize('needs', [[], {'T2': {'priority': 'urgent', 'ids': []}},
                                   {'T2': {'priority': 'high', 'ids': ['outside']}},
                                   {'X1': {'priority': 'high', 'ids': []}},
                                   # #1292: need IDs are the plan's T# namespace; a row alias is never a need key.
                                   {'P1': {'priority': 'high', 'ids': []}},
                                   # #1465 8+6: NEED_IDS runs to T40 (14 topics, 10 text and 16 metric picks).
                                   {'T41': {'priority': 'high', 'ids': []}},
                                   {'T2': {'priority': 'high', 'ids': ['a', 'b', 'c', 'd']}}])
def test_v13_requires_valid_needs(needs):
    sources = _sources()
    with pytest.raises(ValueError, match='candidate_pool_needs_invalid'):
        _pool(sources, needs=needs)
