"""report-pool-priority.v12 (#1243): the debt-family notes of the latest 10-K and a newer 10-Q reach the pool as promoted
area rows. They are never must-keep: they never displace must-keep or topic rows, and a trimmed one adds no gap line."""
import pytest

from tests.test_report_notes_scope import CUTOFF, P, V8, replay_quarter, v7_source, _HEAD, _REPLAY_NOTES
from tests.test_report_planner_led import _visible_limit
from tests.test_report_source_first import _filing

_NOTES_HEAD = '<p>Notes to Consolidated Financial Statements</p>'


def _annual(notes):
    """A 10-K whose Item 8 notes are `(number, title, paragraphs)`; each paragraph spans two chunks."""
    from types import SimpleNamespace
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    body = ''.join(f'<p>{n}. {title}</p>' + ''.join(P(t) for t in texts) for n, title, texts in notes)
    # An earlier filing than the replayed 10-Q (v7_source shares its accession), chunked as v7_source does.
    source = _filing('10-K', '0000999001-26-000001', 1, _HEAD + _NOTES_HEAD + body)
    return SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)})


_ANNUAL_NOTES = [('1', 'Basis of presentation', ['Annual basis text.']),
                 ('2', 'Debt', ['Annual debt one.', 'Annual debt two.']),
                 ('3', 'Fair value measurement', ['Annual fair value text.'])]


def _quarter_notes(debt_title='Debt', debt_text='Quarter debt text.'):
    return [_REPLAY_NOTES[0], ('2', debt_title, debt_text), _REPLAY_NOTES[2], _REPLAY_NOTES[3]]


def _pool(sources, **options):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    return build_candidate_pool(sources=sources, cutoff=CUTOFF, report_scope_policy=V8,
                                priority_policy=POOL_PRIORITY_POLICY,
                                **{'rankings': {}, 'byte_limit': 655360, 'retain_inputs': True, **options})


def _kinds(sources):
    from stock_mates.research.report_planner_led import (_topic_chunks_from_window, _window, area_row_kinds,
                                                         must_keep_kinds)
    chosen = _window(sources, CUTOFF, V8)[0]
    eligible = {c.chunk_id for c in _topic_chunks_from_window(chosen, report_scope_policy=V8, note_window=sources)}
    return area_row_kinds(chosen, eligible, V8), must_keep_kinds(chosen, eligible, V8)


def _texts(sources):
    return {c.chunk_id: c.body for s in sources for c in s.chunks}


def _with(kinds, value, texts):
    return ' '.join(texts[k] for k, v in kinds.items() if v == value)


def test_the_current_policy_keeps_the_debt_rows():
    from stock_mates.research.report_coverage import POOL_POLICY
    from stock_mates.research.report_planner_led import MUST_KEEP_KINDS, POOL_PRIORITY_POLICY
    from stock_mates.research.report_planner_led_runtime import ADAPTIVE_POOL_PRIORITY_POLICIES
    assert POOL_PRIORITY_POLICY == POOL_POLICY == 'report-pool-priority.v16'
    assert set(ADAPTIVE_POOL_PRIORITY_POLICIES.values()) == {POOL_PRIORITY_POLICY}
    assert MUST_KEEP_KINDS == ('figure', 'liquidity', 'legal')


def test_both_filings_debt_notes_are_area_rows_that_reach_the_pool():
    """(a) No topic ranks the notes: the latest 10-Q's and the 10-K's debt notes are promoted area rows, never
    must-keep, and both reach the pool."""
    sources = (_annual(_ANNUAL_NOTES), replay_quarter(_quarter_notes()))
    texts = _texts(sources)
    areas, keep = _kinds(sources)
    debt = _with(areas, 'debt_note', texts)
    for text in ('Quarter debt text', 'Annual debt one', 'Annual debt two'):
        assert text in debt
    assert not any(k in keep for k, v in areas.items() if v == 'debt_note')
    pool = _pool(sources)
    pooled = ' '.join(r['body'] for r in pool['expanded'] if not r['topic_ranks'] and not r['foundation'])
    for text in ('Quarter debt text', 'Annual debt one', 'Annual debt two'):
        assert text in pooled
    assert 'Annual fair value text' not in pooled and 'Annual basis text' not in pooled


def test_an_annual_latest_filings_debt_note_is_an_area_row_not_must_keep():
    sources = (_annual(_ANNUAL_NOTES),)
    texts = _texts(sources)
    areas, keep = _kinds(sources)
    assert 'Annual debt one' in _with(areas, 'debt_note', texts) and 'Annual debt two' in _with(areas, 'debt_note', texts)
    assert 'Annual debt' not in ' '.join(texts[k] for k in keep)


@pytest.mark.parametrize('title', ['Long-term debt', 'Borrowings', 'Credit facilities', 'Loan agreements',
                                   'Debt and finance leases', 'Indebtedness',  # notes scope v10 (#1242) titles
                                   'Long-Term Debt and Short-Term Borrowings', 'Debt and other borrowings'])
def test_every_debt_title_is_a_debt_row(title):
    sources = (_annual([('1', title, ['Titled debt text.'])]),)
    assert 'Titled debt text' in _with(_kinds(sources)[0], 'debt_note', _texts(sources))


@pytest.mark.parametrize('title', ['Investments in debt securities', 'Customer financing', 'Financing', 'Loans',
                                   'Segment information', 'Fair value measurement'])
def test_other_titles_are_not_debt_rows(title):
    """(a2) A note outside the debt titles is never a debt row, whether or not notes scope admits it."""
    sources = (_annual([('1', title, ['Other note text.'])]),)
    assert 'debt_note' not in _kinds(sources)[0].values()


def test_a_prose_reference_to_the_debt_note_is_not_a_debt_row():
    sources = (v7_source(P('Note 7 describes the debt of the company.')),)
    assert 'debt_note' not in _kinds(sources)[0].values()


def test_debt_rows_are_capped_at_four_per_filing_in_document_order():
    """(a2) The fifth and later chunks of a long debt note are not debt rows."""
    texts_in = [f'Debt part {n} text.' for n in range(1, 7)]
    sources = (_annual([('1', 'Debt', texts_in)]),)
    texts = _texts(sources)
    order = [c.chunk_id for c in sources[0].chunks]
    debt = [k for k, v in _kinds(sources)[0].items() if v == 'debt_note']
    assert len(debt) == 4 and debt == sorted(debt, key=order.index)
    assert 'Debt part 1 ' in texts[debt[0]] and 'Debt part 2 ' in texts[debt[2]]
    assert not any(f'Debt part {n} ' in texts[k] for n in range(3, 7) for k in debt)


def test_a_debt_chunk_naming_litigation_stays_a_legal_row():
    """Legal area rows take precedence: a debt-note chunk naming a court is a legal row and uses the legal cap."""
    sources = (_annual([('1', 'Debt', ['A lawsuit in a court concerns the notes.', 'Plain debt text.'])]),)
    texts = _texts(sources)
    areas, keep = _kinds(sources)
    assert 'lawsuit' in _with(areas, 'legal_note', texts) and 'lawsuit' in _with(keep, 'legal', texts)
    assert 'lawsuit' not in _with(areas, 'debt_note', texts) and 'Plain debt text' in _with(areas, 'debt_note', texts)


def _tight(sources, rankings, keep_ids):
    from stock_mates.research.report_planner_led_packing import packing_structure
    rows = {r['chunk_id']: r for r in _pool(sources, rankings=rankings)['inputs']}
    limit = _visible_limit([rows[k] for k in keep_ids], total=len(rows), structure=packing_structure(sources))
    return _pool(sources, rankings=rankings, byte_limit=limit), rows


def test_debt_rows_never_displace_must_keep_rows_and_add_no_gap_line():
    """At a limit that fits the must-keep rows only, the debt rows are the ones trimmed, and the only limitation is
    the generic one. v16 (#1481): the debt stream's floor rows precede a topic's, so the v12 'nor topic rows' half
    no longer holds; the topic row stays in the fixture as a claimed row competing for the same room."""
    sources = (_annual(_ANNUAL_NOTES), replay_quarter(_quarter_notes()))
    areas, keep = _kinds(sources)
    annual = next(c for c in sources[0].chunks if 'Core business' in c.body)
    rankings = {'T1': [annual.chunk_id]}
    pool, _rows = _tight(sources, rankings, keep)
    kept = {r['chunk_id'] for r in pool['expanded']}
    assert set(keep) <= kept
    assert {k for k, v in areas.items() if v == 'debt_note'}.isdisjoint(kept)
    assert pool['limitations'] == ['candidate_pool_truncated']


def test_debt_rows_are_admitted_before_the_remaining_foundation():
    """At a limit that fits every row but the remaining foundation rows, the debt rows are admitted and the remaining
    foundation is trimmed: debt rows sit in the promoted tier, above it. Scope v13 (#1252): the 10-Q's contents-mapped
    MD&A rows carry no heading-path Item, so pool priority v12 does not promote them; they are remaining foundation."""
    import re
    sources = (_annual(_ANNUAL_NOTES), replay_quarter(_quarter_notes()))
    areas, _keep = _kinds(sources)
    rows = {r['chunk_id']: r for r in _pool(sources)['inputs']}
    tail = {k for k, r in rows.items() if r['foundation'] and (
        r['form'] == '10-K' or not any(re.search(r'\bitem\s+\d', h, re.I) for h in r['heading_path']))}
    assert tail
    pool, _rows = _tight(sources, {}, [k for k in rows if k not in tail])
    kept = {r['chunk_id'] for r in pool['expanded']}
    debt = {k for k, v in areas.items() if v == 'debt_note'}
    assert len(debt) == 4 and debt <= kept
    assert tail.isdisjoint(kept)


def _mdna_quarter():
    """A 10-Q with a debt note in Part I Item 1 and plain MD&A narrative (no percent figure, no liquidity words) in
    Part I Item 2, which is promoted foundation."""
    from types import SimpleNamespace
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    html = ('<h2>Part I. Financial Information</h2><h3>Item 1. Financial Statements</h3>' + _NOTES_HEAD
            + '<p>1. Debt</p>' + P('Quarter debt text.') + '<p>2. Fair value measurement</p>' + P('Fair value text.')
            + '<h3>Item 2. Management Discussion and Analysis</h3>' + P('Quarter narrative text.')
            + '<h2>Part II. Other Information</h2><h3>Item 5. Other Information</h3>' + P('Other text.'))
    source = _filing('10-Q', '0000999001-26-000002', 2, html)
    return SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)})


def test_debt_rows_end_the_promoted_tier():
    """Debt rows come after the latest 10-Q's promoted MD&A rows and before the 10-K's remaining foundation: a limit
    that fits everything but the debt rows trims only them, and one that fits everything but the 10-K's foundation
    trims only that."""
    sources = (_annual(_ANNUAL_NOTES), _mdna_quarter())
    areas, _keep = _kinds(sources)
    debt = {k for k, v in areas.items() if v == 'debt_note'}
    rows = {r['chunk_id']: r for r in _pool(sources)['inputs']}
    mdna = {k for k, r in rows.items() if r['form'] == '10-Q' and r['foundation'] and 'Quarter narrative' in r['body']}
    tail = {k for k, r in rows.items() if r['form'] == '10-K' and r['foundation']}
    assert debt and mdna and tail
    assert all(any('Item 2.' in h for h in rows[k]['heading_path']) for k in mdna)  # Part I Item 2: promoted foundation
    pool, _ = _tight(sources, {}, [k for k in rows if k not in debt | tail])
    kept = {r['chunk_id'] for r in pool['expanded']}
    assert mdna <= kept and debt.isdisjoint(kept) and pool['limitations'] == ['candidate_pool_truncated']
    pool, _ = _tight(sources, {}, [k for k in rows if k not in tail])
    kept = {r['chunk_id'] for r in pool['expanded']}
    assert mdna | debt <= kept and tail.isdisjoint(kept)


def test_v12_requires_the_debt_rows():
    """A v12 caller that leaves the debt rows out fails rather than falling back to the v11 order; other policies take
    none. Run and receipt replay both pass `debt_row_ids`."""
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    for policy, debt in ((POOL_PRIORITY_POLICY, None), (POOL_PRIORITY_POLICY, {'x'}), (None, frozenset())):
        with pytest.raises(ValueError, match='candidate_pool_debt_rows_invalid'):
            bound_candidate_rows([], byte_limit=655360, priority_policy=policy, must_keep={} if policy else None,
                                 structure={} if policy else None, debt_rows=debt)


def test_a_pool_without_a_debt_note_gets_no_debt_rows():
    """(b) Guard (passes before v12 by design): with no debt-family note the route adds no row. That the rest of the
    pool is unchanged is shown by the unchanged whole-run digests and the zero-spend replay."""
    sources = (_annual([('1', 'Basis of presentation', ['Annual basis text.'])]), replay_quarter(_REPLAY_NOTES))
    assert 'debt_note' not in _kinds(sources)[0].values()
    pool = _pool(sources)
    # A one-note annual is no note run, so the notes scope admits none and v15 (#1394) names that loss.
    assert pool['omitted'] == [] and pool['limitations'] == ['annual_notes_unavailable']


def test_debt_rows_never_enter_coverage_classes_or_the_legal_note_set():
    from stock_mates.research.report_notes_scope import legal_note_chunk_ids
    from stock_mates.research.report_planner_led import _window, coverage_area_classes
    quarter = replay_quarter(_quarter_notes())
    sources = (_annual(_ANNUAL_NOTES), quarter)
    texts = _texts(sources)
    classes = coverage_area_classes(_window(sources, CUTOFF, V8)[0], note_window=sources, report_scope_policy=V8)
    assert not any('debt' in texts[k].lower() for k in classes)
    assert not any('Quarter debt text' in texts[k] for k in legal_note_chunk_ids(quarter))


def test_debt_note_ids_are_empty_outside_periodic_forms():
    from stock_mates.research.report_notes_scope import debt_note_chunk_ids
    source = _filing('8-K', '0000999001-26-000003', 3, '<p>Note 2. Debt</p>' + P('Current report debt.'))
    assert debt_note_chunk_ids(source) == set()
