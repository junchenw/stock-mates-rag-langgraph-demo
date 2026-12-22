"""report-pool-priority.v16 (#1481): every research objective (each pick, the four structural streams, each topic)
has its first PICK_ROWS positions taken first; every other claimed row then follows by value (rank fusion over
its list positions in its objectives, divided by 1 + the newer filings); must-keep rows lead and unclaimed rows
trail in the v15 background order. All rows are invented."""
import random

from stock_mates.research import report_planner_led as pl

K24 = ('10-K', '2024-12-31', '2025-02-10T00:00:00.000000Z')
Q25 = ('10-Q', '2025-03-31', '2025-05-01T00:00:00.000000Z')
K25 = ('10-K', '2025-12-31', '2026-02-10T00:00:00.000000Z')
EIGHT_K = ('8-K', '2026-01-15', '2026-01-15T00:00:00.000000Z')
MDNA = ('Part I', 'Item 2. Management Discussion and Analysis')


def _words(key, count=60):
    return ' '.join(f'{key}w{i:03d}' for i in range(count))


def _row(key, filing=K25, *, topics=None, needs=None, body=None, words=60, heading=('Part II', 'Item 7. MD&A'),
         foundation=False):
    form, report_date, accepted = filing
    return {'chunk_id': key, 'body': body if body is not None else _words(key, words), 'context': key.upper(),
            'snapshot_id': f'{form}-{report_date}', 'snapshot_digest': 's' * 64, 'body_kind': 'text', 'amendments': [],
            'section_id': f'sec-{key}', 'heading_path': list(heading), 'form': form,
            'accession': f'acc-{form}-{report_date}', 'report_date': report_date, 'acceptance_time': accepted,
            'topic_ranks': dict(topics or {}), 'foundation': foundation, **({'need_ranks': needs} if needs else {})}


def _order(rows, must_keep=None, debt_rows=frozenset(), byte_limit=10 ** 9):
    out = pl._admission(rows, byte_limit=byte_limit, priority_policy=pl.POOL_PRIORITY_POLICY,
                        must_keep=must_keep or {}, structure={}, debt_rows=debt_rows)[1]
    assert sorted(r['chunk_id'] for r in out) == sorted(r['chunk_id'] for r in rows)
    return [r['chunk_id'] for r in out]


def _topic(prefix, topic, ranks, filing=K25, **kw):
    return [_row(f'{prefix}{rank}', filing, topics={topic: rank}, **kw) for rank in ranks]


def test_the_policy_is_v16_everywhere():
    from stock_mates.research.report_coverage import POOL_POLICY
    from stock_mates.research.report_planner_led_runtime import ADAPTIVE_POOL_PRIORITY_POLICIES
    assert pl.POOL_PRIORITY_POLICY == POOL_POLICY == 'report-pool-priority.v16'
    assert set(ADAPTIVE_POOL_PRIORITY_POLICIES.values()) == {pl.POOL_PRIORITY_POLICY}
    assert pl.RANK_FUSION_K == 60 and not hasattr(pl, 'TOPIC_HEAD_RANK') and not hasattr(pl, '_VALUE_FACTORS')


def test_the_first_three_rows_of_every_objective_precede_any_fourth_row():
    # A strong topic, a weak topic (low ranks), a pick and an MD&A stream (latest 10-Q Item 2 foundation rows).
    rows = [*_topic('a', 'T1', range(1, 7)), *_topic('b', 'T2', range(40, 46)),
            *[_row(f'p{i}', K24, needs={'T20': ['low', i]}) for i in range(1, 6)],
            *[_row(f'm{i}', Q25, heading=MDNA, foundation=True) for i in range(1, 6)]]
    order = _order(rows)
    groups = {g: [k for k in order if k[0] == g] for g in 'abpm'}
    floor = {k for g in groups.values() for k in g[:pl.PICK_ROWS]}
    fourth = min(order.index(g[pl.PICK_ROWS]) for g in groups.values())
    assert max(order.index(k) for k in floor) < fourth
    assert groups['m'] == ['m1', 'm2', 'm3', 'm4', 'm5']  # a stream keeps source order


def test_a_row_two_objectives_claim_is_taken_once_and_its_value_sums_both_claims():
    # y is fifth in T1's list and fourth in T2's (its stored rank 10 does not count): 1/65 + 1/64 beats a4's 1/64.
    # Counted for one claim only (1/65, or a 1/64 tie broken by ID) it would trail a4.
    rows = [*_topic('a', 'T1', (1, 2, 3, 4)), *_topic('b', 'T2', (1, 2, 3)), _row('y', topics={'T1': 10, 'T2': 10})]
    order = _order(rows)
    assert order.count('y') == 1
    assert order.index('y') < order.index('a4')


def test_period_a_newer_filing_beats_a_slightly_better_ranked_older_one():
    rows = [*_topic('a', 'T1', (1, 2, 3)), _row('a4', K24, topics={'T1': 4}),
            *_topic('b', 'T2', (1, 2, 3, 4)), _row('b5', K25, topics={'T2': 5})]
    order = _order(rows)
    assert order.index('b5') < order.index('a4')  # fifth at age 0 (1/65) beats fourth at age 1 (1/64 / 2)


def test_a_claim_is_valued_by_its_list_position_not_its_stored_rank():
    # T2's stored ranks start at 31, but its list positions match T1's: equal positions tie (broken by ID), so the
    # two topics alternate. Valued by stored rank, a5 (1/65) would come before b34 (1/94).
    rows = [*_topic('a', 'T1', range(1, 6)), *_topic('b', 'T2', range(31, 36))]
    assert _order(rows)[2 * pl.PICK_ROWS:] == ['a4', 'b34', 'a5', 'b35']


def test_must_keep_rows_lead_and_unclaimed_rows_trail_in_the_v15_background_order():
    rows = [_row('u8k', EIGHT_K, foundation=True), _row('ukn', K25, foundation=True),
            *_topic('a', 'T1', (1, 2, 3, 4)), _row('m2', K25), _row('m1', Q25), _row('uko', K24, foundation=True)]
    order = _order(rows, must_keep={'m1': 'legal', 'm2': 'figure'})
    assert order[:2] == ['m1', 'm2']
    assert order[2:6] == ['a1', 'a2', 'a3', 'a4']
    assert order[6:] == ['uko', 'ukn', 'u8k']  # 10-K oldest first, then other forms newest first


def test_a_restated_copy_is_still_demoted_behind_the_newer_row_that_covers_it():
    newer = _row('n', K25, topics={'T1': 1}, body=_words('shared'))
    older = _row('o', K24, topics={'T2': 1}, body=_words('shared'))
    rows = [older, newer, _row('z', K25, foundation=True)]
    order = _order(rows)
    assert order[-1] == 'o' and order.index('n') < order.index('z')
    assert pl.restated_copy_ids(rows, byte_limit=10 ** 9, must_keep={}, structure={}, debt_rows=frozenset()) == {'o'}


def test_a_tight_byte_limit_keeps_the_floor_and_drops_the_value_tail():
    rows = [*_topic('a', 'T1', (1, 2, 3, 4, 5)), *_topic('b', 'T2', (1, 2, 3, 4, 5))]
    floor = ['a1', 'a2', 'a3', 'b1', 'b2', 'b3']
    limit = 1 + sum(pl.writer_row_bound_bytes(r, {}, len(rows)) + 1 for r in rows if r['chunk_id'] in floor)
    pool = pl.bound_candidate_rows(rows, byte_limit=limit, priority_policy=pl.POOL_PRIORITY_POLICY, must_keep={},
                                   structure={}, debt_rows=frozenset())
    assert sorted(r['chunk_id'] for r in pool['expanded']) == sorted(floor)
    assert sorted(r['chunk_id'] for r in pool['omitted']) == ['a4', 'a5', 'b4', 'b5']


def test_input_order_and_repetition_change_nothing():
    rows = [*_topic('a', 'T1', range(1, 8)), *_topic('b', 'T2', range(2, 9), K24), *_topic('c', 'T3', range(1, 6), Q25),
            *[_row(f'p{i}', K24, needs={'T20': ['high', i]}, words=40 + 10 * i) for i in range(1, 5)],
            _row('ab', topics={'T1': 9, 'T2': 1}), _row('u', K24, foundation=True)]
    expected = _order(rows)
    assert _order(rows) == expected
    for seed in range(5):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        assert _order(shuffled) == expected


def test_after_the_floor_the_value_order_is_one_static_sort_by_rank_fusion_and_period():
    # CL (#1481, owner 2026-12-01): no gap, novelty or byte-cost factor; a row's value never changes as rows are taken.
    rows = [*_topic('a', 'T1', range(1, 8)), *_topic('b', 'T2', range(2, 9), K24), *_topic('c', 'T3', range(1, 6), Q25),
            _row('ab', K24, topics={'T1': 9, 'T2': 12}), _row('cq', Q25, topics={'T3': 8, 'T1': 20})]
    order = _order(rows)
    floor = order[:9]
    assert sorted(floor) == sorted(['a1', 'a2', 'a3', 'b2', 'b3', 'b4', 'c1', 'c2', 'c3'])
    age = {K25[2]: 0, Q25[2]: 1, K24[2]: 2}
    by = {r['chunk_id']: r for r in rows}

    positions = {k: [] for k in by}
    for topic in ('T1', 'T2', 'T3'):
        listed = sorted((r['topic_ranks'][topic], k) for k, r in by.items() if topic in r['topic_ranks'])
        for position, (_rank, k) in enumerate(listed, 1):
            positions[k].append(position)

    def value(k):
        return sum(1 / (60 + position) for position in positions[k]) / (1 + age[by[k]['acceptance_time']])
    newest = {K25[2]: 0, Q25[2]: 1, K24[2]: 2}
    rest = sorted((k for k in by if k not in floor), key=lambda k: (-value(k), newest[by[k]['acceptance_time']], k))
    assert order[9:] == rest


def test_a_v16_receipt_replays_offline(tmp_path):
    from tests.test_report_planner_led_runtime import run_v2
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    receipt = run_v2(tmp_path)[0]
    assert receipt.record['pool_priority_policy'] == 'report-pool-priority.v16'
    verify_planner_receipt(receipt)
