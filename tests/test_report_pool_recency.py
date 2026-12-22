"""report-pool-priority.v11 (#1220): restated copies are admitted last.

A row is a restated copy when its text is at least 80% contained in rows of a newer-period filing that sit in an early
tier (must-keep, topic or promoted rows); a row without a period date is never a copy. Deterministic and zero-network:
synthetic rows, no filing text, no provider, embedding or LLM call.
"""
import pytest

from tests.test_report_planner_led import _visible_limit
from tests.test_report_profile_uniform_capacity import REPORT_PROFILES, _configuration

MDNA = ('Part I', 'Item 2. Management Discussion and Analysis')
_WORDS = ('alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec '
          'romeo sierra tango uniform victor whiskey xray yankee zulu amber birch cedar dune').split()


def _text(seed, words=30):
    """A deterministic narrative of distinct words; seeds give unrelated texts."""
    return ' '.join(f'{_WORDS[(seed * 7 + i) % len(_WORDS)]}{seed}' for i in range(words)) + '.'


def _row(key, form, report_date, heading, body, *, topics=None, foundation=True, accepted=None):
    accepted = accepted or {'10-K': '2026-02-13', '10-Q': '2026-08-06'}[form] + 'T00:00:00.000000Z'
    if form == '10-Q' and report_date == '2026-09-30':
        accepted = '2026-10-28T00:00:00.000000Z'
    return {'chunk_id': key * 64, 'body': body, 'context': '', 'snapshot_id': f'{form}{report_date}',
            'snapshot_digest': 'd' * 64, 'body_kind': 'narrative', 'amendments': [], 'section_id': key * 16,
            'heading_path': list(heading), 'form': form, 'accession': f'{form}-{report_date}',
            'report_date': report_date, 'acceptance_time': accepted, 'topic_ranks': topics or {},
            'foundation': foundation}


def _bound(rows, limit, must_keep=None):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    return bound_candidate_rows(rows, byte_limit=limit, priority_policy=POOL_PRIORITY_POLICY,
                                must_keep=must_keep or {}, structure={},debt_rows=frozenset())


def _kept(pool):
    return [r['chunk_id'][0] for r in pool['expanded']]


def _restated_topic_fixture():
    """An older 10-Q topic row (o) whose text the latest 10-Q's MD&A (m) repeats, and a second latest MD&A row (n)."""
    older = _row('o', '10-Q', '2026-06-30', MDNA, _text(1), topics={'T1': 1})
    latest = _row('m', '10-Q', '2026-09-30', MDNA, _text(1) + ' ' + _text(2))
    other = _row('n', '10-Q', '2026-09-30', MDNA, _text(3))
    rows = [older, latest, other]
    return rows, _visible_limit([latest, other], total=len(rows))


def test_the_restated_copy_rule_is_kept_by_the_current_policy():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, POOL_PRIORITY_POLICIES
    assert POOL_PRIORITY_POLICY == 'report-pool-priority.v16'
    assert POOL_PRIORITY_POLICIES == {'report-pool-priority.v16'}  # v12 (#1243) to v16 (#1481) keep the v11 rule


def test_a_restated_older_quarter_topic_row_is_trimmed_before_the_latest_quarter_mdna():
    """(a) v10 admitted the topic row first; v11 admits it last, so the latest quarter's MD&A keeps its place."""
    rows, limit = _restated_topic_fixture()
    pool = _bound(rows, limit)
    assert _kept(pool) == ['m', 'n']
    assert [r['chunk_id'][0] for r in pool['omitted']] == ['o']
    assert pool['limitations'] == ['candidate_pool_truncated']


@pytest.mark.parametrize('newer_topic', [False, True])
def test_a_matter_only_in_an_older_quarter_stays(newer_topic):
    """(b) Guard: an older 10-Q topic row whose text no newer filing repeats is not demoted, also when a newer
    filing is ranked on the same topic (a lawsuit named only in the older quarter under a legal topic). v16 (#1481):
    it keeps its topic objective's place ahead of an unclaimed row (u); a demoted row would go after u."""
    lawsuit = _row('o', '10-Q', '2026-06-30', ('Part II', 'Item 1. Legal Proceedings'), _text(4), topics={'T1': 2})
    newer = _row('t', '10-Q', '2026-09-30', ('Part II', 'Item 1. Legal Proceedings'), _text(5),
                 topics={'T1': 1}, foundation=False)
    mdna = [_row('m', '10-Q', '2026-09-30', MDNA, _text(6)), _row('n', '10-Q', '2026-09-30', MDNA, _text(7))]
    unclaimed = _row('u', '10-K', '2025-12-31', ('Part I', 'Item 1. Business'), _text(8))
    rows = [lawsuit, *mdna, unclaimed, *([newer] if newer_topic else [])]
    kept = [lawsuit, *mdna, *([newer] if newer_topic else [])]
    pool = _bound(rows, _visible_limit(kept, total=len(rows)))
    assert 'o' in _kept(pool)
    assert [r['chunk_id'][0] for r in pool['omitted']] == ['u']


def test_a_pool_under_the_limit_is_unchanged():
    """(c) Guard: with room for every row, nothing is omitted and the rows keep the original listing order."""
    from stock_mates.research.report_planner_led import pool_visible_bytes
    rows, _ = _restated_topic_fixture()
    pool = _bound(rows, _visible_limit(rows, total=len(rows)))
    assert _kept(pool) == ['o', 'm', 'n']
    assert [r['id'] for r in pool['expanded']] == ['c1', 'c2', 'c3']
    assert pool['omitted'] == [] and pool['limitations'] == []
    assert pool['visible_bytes'] == pool_visible_bytes(pool['expanded'], {})


@pytest.mark.parametrize('model', REPORT_PROFILES)
def test_the_trim_order_is_identical_under_every_report_profile(model):
    """(d) The order reads no profile or model (only the rows and, through the admitted set, the limit). Under every
    report profile the same tight limit trims the same rows, and the profile's own derived pool limit, from the real
    capacity forecast, admits the whole fixture."""
    from stock_mates.research import report_pool_direct_writer as writer
    from tests.test_report_model_profile import _options
    configuration = _configuration(model)
    _, capacity = writer.pool_capacity_forecast(capacity_policy=writer.capacity_policy_for(configuration),
                                                **_options(60, configuration))
    rows, limit = _restated_topic_fixture()
    assert _kept(_bound(rows, limit)) == ['m', 'n']
    assert _kept(_bound(rows, capacity['pool_byte_limit'])) == ['o', 'm', 'n']
    for cut in range(limit - 1, limit + 400, 37):
        kept = _kept(_bound(rows, cut))
        # Each cut is a greedy fit of the one order m, n, o.
        assert kept in (['m'], ['m', 'n'], ['o', 'm', 'n'])


def _restated_foundation_fixture(older_body, *, older_date='2025-12-31', copy_heading=('Part II', 'Item 1A. Risk Factors')):
    """An older 10-K risk row (r), an unrelated 10-K row (u) and the latest 10-Q row (q) that may hold r's text."""
    older = _row('r', '10-K', older_date, ('Part I', 'Item 1A. Risk Factors'), older_body)
    # The unrelated row is the larger, so v10 (r before u on the tie) admits r and v11 admits u.
    unrelated = _row('u', '10-K', '2025-12-31', ('Part I', 'Item 1. Business and Operations Overview'), _text(8))
    copy = _row('q', '10-Q', '2026-09-30', copy_heading, _text(9))
    rows = [older, unrelated, copy]
    return rows, _visible_limit([copy, unrelated], total=len(rows))


def test_a_restated_foundation_row_goes_after_unrelated_rows():
    """(e) The latest 10-Q's Part II Item 1A (promoted) repeats the 10-K risk row word for word."""
    rows, limit = _restated_foundation_fixture(_text(9))
    assert _kept(_bound(rows, limit)) == ['u', 'q']


def test_changed_figures_make_a_row_not_a_copy():
    """(e) Digits are kept: a quarter whose figures changed is not a copy of the older text."""
    rows, limit = _restated_foundation_fixture(_text(9).replace('charlie9', '12.5').replace('sierra9', '840'))
    assert _kept(_bound(rows, limit)) == ['r', 'q']


def test_an_undated_row_is_never_a_copy():
    """(e) A row without a parseable period date ranks as the oldest; it is never demoted as a copy."""
    rows, limit = _restated_foundation_fixture(_text(9), older_date='unknown')
    assert _kept(_bound(rows, limit)) == ['r', 'q']


def test_a_copy_in_a_late_tier_does_not_demote():
    """(e) The newer copy must sit in an early tier: a latest 10-Q controls row (not promoted) does not count."""
    rows, limit = _restated_foundation_fixture(_text(9), copy_heading=('Part I', 'Item 4. Controls and Procedures'))
    # Neither row is demoted, so v10's order keeps the 10-K rows (r before u) ahead of the quarter's other rows.
    assert _kept(_bound(rows, _visible_limit(rows[:2], total=3))) == ['r', 'u']


def test_must_keep_rows_and_gap_lines_are_unchanged():
    """(f) A must-keep row is never a copy, and the gap-line limitations are unchanged."""
    legal = _row('k', '10-Q', '2026-06-30', ('Part II', 'Item 1. Legal Proceedings'), _text(1))
    rows, limit = _restated_topic_fixture()
    rows = [legal, *rows]
    pool = _bound(rows, _visible_limit([legal, rows[2]], total=len(rows)), must_keep={'k' * 64: 'legal'})
    assert _kept(pool) == ['k', 'm']
    assert pool['limitations'] == ['candidate_pool_truncated']
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_planner_led import factor_candidates
    floor = len(canonical_json_bytes_v1(factor_candidates([])))
    trimmed = _bound(rows, floor, must_keep={'k' * 64: 'legal'})
    assert 'candidate_pool_omitted:legal:10-Q' in trimmed['limitations']


@pytest.mark.parametrize('retired', ['report-pool-priority.v10', 'report-pool-priority.v11', 'report-pool-priority.v12',
                                     'report-pool-priority.v13', 'report-pool-priority.v15'])
def test_an_older_receipt_is_retired(tmp_path, retired):
    from stock_mates.research.report_planner_led_receipt import (
        RetiredReceiptError, seal_record, verify_planner_receipt)
    from tests.test_report_planner_led_runtime import run_v2
    receipt = run_v2(tmp_path)[0]
    assert receipt.record['pool_priority_policy'] == 'report-pool-priority.v16'
    assert verify_planner_receipt(receipt) == receipt
    record = {**receipt.record, 'pool_priority_policy': retired}
    with pytest.raises(RetiredReceiptError, match='planner_receipt_retired'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))


def test_a_copy_does_not_make_an_older_row_a_copy():
    """A row that is itself a copy is not the newer copy of an older row. The 10-K row (a) is repeated in an older 10-Q
    topic row (b); b is a copy of the latest 10-Q's MD&A (c), but c lacks a's tail. Counting b as a's copy would send
    both a and b last, and a trim would lose a's tail. a keeps v10's place; b, the only copy, goes last."""
    head, tail, extra = _text(10), _text(11, 10), _text(12, 6)
    annual = _row('a', '10-K', '2025-12-31', ('Part I', 'Item 7. Management Discussion'), head + ' ' + tail,
                  topics={'T1': 2})
    older = _row('b', '10-Q', '2026-06-30', MDNA, head + ' ' + tail + ' ' + _text(13) + ' ' + _text(14),
                topics={'T1': 1})
    latest = _row('c', '10-Q', '2026-09-30', MDNA, head + ' ' + extra + ' ' + _text(13) + ' ' + _text(14))
    unrelated = _row('u', '10-K', '2025-12-31', ('Part I', 'Item 1. Business'), _text(8, 80))
    rows = [annual, older, latest, unrelated]
    pool = _bound(rows, _visible_limit([latest, unrelated], total=len(rows)))
    assert _kept(pool) == ['a', 'c']


def test_only_digits_differ_is_not_a_copy():
    """Digits are kept: two passages that differ only in one figure share no 6-word phrase through that figure."""
    older = _row('r', '10-K', '2025-12-31', ('Part I', 'Item 1A. Risk Factors'), 'revenue rose by 12 percent in the year')
    unrelated = _row('u', '10-K', '2025-12-31', ('Part I', 'Item 1. Business and Operations Overview'), _text(8))
    copy = _row('q', '10-Q', '2026-09-30', ('Part II', 'Item 1A. Risk Factors'), 'revenue rose by 15 percent in the year')
    rows = [older, unrelated, copy]
    assert _kept(_bound(rows, _visible_limit([copy, unrelated], total=len(rows)))) == ['r', 'q']


def _admitted_copy_fixture(copy_words):
    """An older 10-K risk row (o, topic-ranked) restated in the latest 10-Q's Part II Item 1A (q, promoted), and an
    unrelated 10-K row (u) that fills the limit: the limit fits u, or o, but not both."""
    older = _row('o', '10-K', '2025-12-31', ('Part I', 'Item 1A. Risk Factors'), _text(20), topics={'T1': 1})
    copy = _row('q', '10-Q', '2026-09-30', ('Part II', 'Item 1A. Risk Factors'), _text(20) + ' ' + _text(21, copy_words))
    unrelated = _row('u', '10-K', '2025-12-31', ('Part I', 'Item 1. Business'), _text(22, 60))
    return [older, copy, unrelated]


def test_a_row_whose_newer_copy_does_not_fit_keeps_its_place():
    """The newer copy is too large for the limit, so it is not admitted: the older row is not demoted and keeps its
    topic place, so its text stays in the pool (#1220 evaluator: a risk factor left the pool entirely)."""
    rows = _admitted_copy_fixture(400)
    pool = _bound(rows, _visible_limit([rows[2]], total=len(rows)))
    assert _kept(pool) == ['o']


def test_a_row_whose_newer_copy_fits_is_still_trimmed_first():
    """The newer copy fits and is admitted, so the older row is a restated copy and goes last."""
    rows = _admitted_copy_fixture(6)
    pool = _bound(rows, _visible_limit([rows[1], rows[2]], total=len(rows)))
    assert _kept(pool) == ['u', 'q']


@pytest.mark.parametrize('fixture', ['admitted_copy', 'chain', 'topic'])
def test_the_pool_does_not_depend_on_input_order(fixture):
    """The demotion is a bounded fixed point that reads sets only. v10 orders promoted rows by their document (input)
    position, so these fixtures hold at most one promoted row; then any input order gives the same pool."""
    import itertools
    if fixture == 'admitted_copy':
        rows = _admitted_copy_fixture(400); limit = _visible_limit([rows[2]], total=len(rows))
    elif fixture == 'topic':
        rows, limit = _restated_topic_fixture()
    else:
        head, tail = _text(10), _text(11, 10)
        rows = [_row('a', '10-K', '2025-12-31', ('Part I', 'Item 7. Discussion'), head + ' ' + tail, topics={'T1': 2}),
                _row('b', '10-Q', '2026-06-30', MDNA, head + ' ' + tail + ' ' + _text(13), topics={'T1': 1}),
                _row('c', '10-Q', '2026-09-30', MDNA, head + ' ' + _text(12, 6) + ' ' + _text(13)),
                _row('u', '10-K', '2025-12-31', ('Part I', 'Item 1. Business'), _text(8, 80))]
        limit = _visible_limit(rows[2:], total=len(rows))
    results = {tuple(r['chunk_id'] for r in _bound(list(p), limit)['expanded']) for p in itertools.permutations(rows)}
    assert len(results) == 1


def test_restoring_one_copy_can_restore_another():
    """A multi-round cascade. Round 1 demotes both copies: z (its newer copy w does not fit) and x (its newer copy y
    is admitted). Round 2 restores z, whose pick place then pushes y out; round 3 restores x, which keeps its v10
    place ahead of the filler f. At the fixed point no demoted row is left without an admitted copy."""
    # v16 (#1481): z is also a high pick, so its objective leads the floor and z's place can push y out.
    z = {**_row('z', '10-K', '2025-12-31', ('Part I', 'Item 1A. Risk Factors'), _text(30), topics={'T1': 1}),
         'need_ranks': {'T2': ['high', 1]}}
    w = _row('w', '10-Q', '2026-09-30', ('Part II', 'Item 1A. Risk Factors'), _text(30) + ' ' + _text(31, 400))
    x = _row('x', '10-K', '2025-12-31', ('Part II', 'Item 7. Management Discussion'), _text(32))
    y = _row('y', '10-Q', '2026-09-30', MDNA, _text(32) + ' ' + _text(33, 20))
    f = _row('f', '10-Q', '2026-09-30', ('Part I', 'Item 4. Controls and Procedures'), _text(34, 28))
    rows = [z, w, x, y, f]
    pool = _bound(rows, _visible_limit([z, x], total=len(rows)))
    assert _kept(pool) == ['z', 'x']


def _cascade_fixture():
    # v16 (#1481): z is also a high pick, so its objective leads the floor and z's place can push y out.
    z = {**_row('z', '10-K', '2025-12-31', ('Part I', 'Item 1A. Risk Factors'), _text(30), topics={'T1': 1}),
         'need_ranks': {'T2': ['high', 1]}}
    w = _row('w', '10-Q', '2026-09-30', ('Part II', 'Item 1A. Risk Factors'), _text(30) + ' ' + _text(31, 400))
    x = _row('x', '10-K', '2025-12-31', ('Part II', 'Item 7. Management Discussion'), _text(32))
    y = _row('y', '10-Q', '2026-09-30', MDNA, _text(32) + ' ' + _text(33, 20))
    f = _row('f', '10-Q', '2026-09-30', ('Part I', 'Item 4. Controls and Procedures'), _text(34, 28))
    rows = [z, w, x, y, f]
    return rows, _visible_limit([z, x], total=len(rows))


def _demotion_fixtures():
    rows, limit = _restated_topic_fixture()
    yield 'topic', rows, limit, {'o'}
    rows = _admitted_copy_fixture(400)
    yield 'no_fit', rows, _visible_limit([rows[2]], total=len(rows)), set()
    rows = _admitted_copy_fixture(6)
    yield 'fits', rows, _visible_limit([rows[1], rows[2]], total=len(rows)), {'o'}
    rows, limit = _cascade_fixture()
    yield 'cascade', rows, limit, set()


# Pool digests recorded on main's v12 pool builder (6f0ba316) before restated_copy_ids moved its code (#1246).
# #1481 v16 recaptured on aef0755b: cascade only (its z is now a high pick, so the pool order and the expanded rows'
# need_ranks changed); topic, no_fit and fits are unchanged.
_POOL_DIGESTS = {'topic': 'daf51e9ef12043d1', 'no_fit': '0f04c1ad9d98751a', 'fits': '0965e4c15e4b0bd4',
                 'cascade': '6616861fb5d5d147'}


def test_the_public_restated_function_returns_the_set_the_pool_builder_demotes_and_the_pool_is_byte_identical():
    """(#1246 e) restated_copy_ids is the v11 (kept by v12) demotion at its fixed point: a copy is in it only while its newer text is
    admitted, so a copy whose newer row does not fit is not. Moving the code changed no pool byte."""
    import hashlib
    import json
    from stock_mates.research.report_planner_led import restated_copy_ids
    for name, rows, limit, demoted in _demotion_fixtures():
        assert {k[0] for k in restated_copy_ids(rows, byte_limit=limit, must_keep={}, structure={}, debt_rows=frozenset())} == demoted, name
        pool = _bound(rows, limit)
        assert hashlib.sha256(json.dumps(pool, sort_keys=True).encode()).hexdigest()[:16] == _POOL_DIGESTS[name], name
