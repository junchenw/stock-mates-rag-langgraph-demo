"""Prospective notes scope over synthetic native structures; no corpus access."""
from types import SimpleNamespace

import pytest
from tests.section_writer import variant

from tests.model_selection import pool_configuration
from tests.test_report_source_first import _filing
from tests.test_llm_provider_attempts import native
from tests import test_report_pool_direct_product as product_tests
from tests.synthetic_money import SPACED_LOSS_AMOUNT, VERBATIM_DEBT_SENTENCE

CUTOFF = '2026-10-09T00:00:00.000000Z'
POLICY = 'report-notes-scope.v16'  # #1262: the only notes-scope version
PRODUCER = 'report-notes-scope.v16'  # the recorded default (#1215)


def note_source(*, item='8', tag='p', middle='', tail='', chunk_bytes=160):
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business. Enterprise software contracts.</p>'
        f'<h2>Item {item}. Financial Statements</h2>'
        f'<{tag}>Note 11 – Commitments and Contingencies</{tag}>'
        '<p>' + 'Contractual litigation exposure remains uncertain. Contractual conditions remain relevant. ' * 12 + '</p>'
        + middle + f'<{tag}>Note 13 – Related Party Transactions</{tag}>'
        '<p>' + 'Excluded related party arrangements. ' * 12 + '</p>' + tail)
    chunks = chunk_sec_structural_document_v3(document=source.document,
        source_policy=source.snapshot.source_policy, max_body_utf8_bytes=chunk_bytes)
    return SimpleNamespace(**{**vars(source), 'chunks': chunks})


def eligible(source, policy=POLICY):
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    return eligible_topic_chunks((source,), cutoff=CUTOFF, report_scope_policy=policy)


@pytest.mark.parametrize('item', ['8', '16'])
@pytest.mark.parametrize('tag', ['p', 'h3'])
def test_note_11_positive_note_13_excluded_independent_of_item_and_block_kind(item, tag):
    source = note_source(item=item, tag=tag)
    text = ' '.join(c.body for c in eligible(source))
    assert 'Contractual litigation exposure' in text
    assert 'Excluded related party' not in text
    assert 'Core business' in text
    # Existing receipts retain their label-dependent legacy meaning.
    old = ' '.join(c.body for c in eligible(source, None))
    if tag == 'p':
        assert ('Contractual litigation exposure' in old) == (item == '16')


def test_paragraph_note_boundary_rejects_mixed_spans_without_rechunking():
    source = note_source(chunk_bytes=4096)
    mixed = next(c for c in source.chunks if 'Contractual litigation' in c.body)
    assert 'Excluded related party' in mixed.body
    assert mixed.chunk_id not in {c.chunk_id for c in eligible(source)}


@pytest.mark.parametrize('marker', [
    'Note 11 – Debt', 'Note 10 – Debt', 'Note 12 – ' + 'Debt ' * 70,
    'Note 12 ??? Debt',
])
def test_ambiguous_peer_markers_cannot_extend_admission(marker):
    source = note_source(middle=f'<p>{marker}</p><p>' + 'Ambiguous contents. ' * 20 + '</p>')
    assert 'Ambiguous contents' not in ' '.join(c.body for c in eligible(source))


@pytest.mark.parametrize('tail', [
    '<h2>Item 9. Controls</h2><p>Ordinary controls remain eligible.</p>',
    '<h2>Part III</h2><p>Ordinary governance remains eligible.</p>',
])
def test_note_scope_ends_at_structural_item_or_part_boundary(tail):
    source = note_source(tail=tail)
    text = ' '.join(c.body for c in eligible(source))
    assert 'Ordinary' in text
    assert 'Excluded related party' not in text


def test_unknown_policy_rejected():
    with pytest.raises(ValueError, match='report_scope_policy_invalid'):
        eligible(note_source(), 'report-notes-scope.v999')


def test_split_item_layout_terminates_note_at_next_item():
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<div>PART I</div><table><tr><td>Item 1.</td><td>BUSINESS</td></tr></table>'
        '<p>Core business.</p><table><tr><td>Item 1A.</td><td>RISK FACTORS</td></tr></table>'
        '<p>Core risk.</p><div>PART II</div><table><tr><td>Item 8.</td><td>FINANCIAL STATEMENTS</td></tr></table>'
        '<p>Note 11 – Commitments and Contingencies</p><p>' + 'Litigation uncertainty. ' * 200 + '</p>'
        '<table><tr><td>Item 15.</td><td>EXHIBITS</td></tr></table>'
        '<p>Prohibited exhibit description.</p>')
    text = ' '.join(c.body for c in eligible_topic_chunks((source,), cutoff=CUTOFF, report_scope_policy=POLICY))
    assert 'Litigation uncertainty' in text
    assert 'Prohibited exhibit' not in text


def test_table_of_contents_note_titles_never_admit_contents():
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 8. Financial Statements</h2>'
        '<h3>Table of Contents</h3><p>Note 11 – Commitments and Contingencies</p>'
        '<p>Navigation entries grant no access.</p>')
    assert 'Navigation entries' not in ' '.join(c.body for c in eligible(source))


def test_numbered_business_heading_is_not_a_statement_note():
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h3>1. Business Model</h3><p>Ordinary business disclosure.</p>')
    assert 'Ordinary business disclosure' in ' '.join(c.body for c in eligible(source))


def test_issuer_quarterly_note_11_r4_marker_shape_and_note_13_b4_exclusion():
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    annual = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>')
    # Sanitized content, using the retained accession and paragraph-title shape.
    quarter = _filing('10-Q', '0000999004-24-000004', 2,
        '<h2>Part I. Financial Information</h2><h3>Item 1. Financial Statements</h3>'
        '<p>Note 11 – Commitments and Contingencies</p><p>'
        + 'Litigation uncertainty remains a material risk. ' * 200 + '</p>'
        '<p>Note 12 – Variable Interest Entity Arrangements</p><p>'
        + 'Excluded intermediate arrangements. ' * 200 + '</p>'
        '<p>Note 13 – Related Party Transactions</p><p>'
        + 'Excluded related party transactions. ' * 200 + '</p>')
    selected = eligible_topic_chunks((annual, quarter), cutoff=CUTOFF, report_scope_policy=POLICY)
    text = ' '.join(c.body for c in selected)
    assert 'Litigation uncertainty remains a material risk' in text
    assert 'Excluded intermediate' not in text and 'Excluded related party' not in text
    assert all(c.snapshot_id in {annual.snapshot.snapshot_id, quarter.snapshot.snapshot_id} for c in selected)


@pytest.mark.parametrize('title', ['Debt', 'Loan Agreements', 'Segments',
    'Segment Reporting and Information about Geographic Areas'])
def test_other_recommended_note_titles_are_admitted(title):
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 8. Financial Statements</h2>'
        f'<h3>Note 8 – {title}</h3><p>Selected note disclosure.</p>')
    assert 'Selected note disclosure' in ' '.join(c.body for c in eligible(source))


def test_note_cross_reference_in_excluded_note_does_not_grant_access():
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 8. Financial Statements</h2>'
        '<p>Note 13 – Related Party Transactions</p>'
        '<p>See Note 11 – Commitments and Contingencies for more information.</p>'
        '<p>Related party disclosure remains excluded.</p>')
    assert 'Related party disclosure' not in ' '.join(c.body for c in eligible(source))


@pytest.mark.parametrize('item', ['15', '6'])
def test_note_titles_cannot_override_prohibited_exhibit_items(item):
    form='10-K' if item=='15' else '10-Q'
    anchor=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>')
    source=_filing(form, '0000999001-26-000002', 2,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        f'<h2>Item {item}. Exhibits</h2><h3>Note 11 – Debt</h3><p>Prohibited note contents.</p>')
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    text=' '.join(c.body for c in eligible_topic_chunks((anchor,source),cutoff=CUTOFF,report_scope_policy=POLICY))
    assert 'Prohibited note contents' not in text


def test_heading_note_ends_at_non_note_peer_heading():
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h3>Note 11 – Debt</h3><p>Selected debt disclosure.</p>'
        '<h3>Unclassified statement disclosure</h3><p>Outside the note region.</p>')
    chunks=eligible(source)
    # The peer region retains ordinary legacy eligibility; it is not note scope.
    legacy_ids={c.chunk_id for c in eligible(source,None)}
    assert all(c.chunk_id in legacy_ids for c in chunks if 'Outside the note region' in c.body)
    # A financial peer remains excluded, even when it shares a parent with a note.
    financial=_filing('10-K', '0000999001-26-000003', 3,
        '<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 8. Financial Statements</h2>'
        '<h3>Note 11 – Debt</h3><p>Selected debt disclosure.</p>'
        '<h3>Unclassified statement disclosure</h3><p>Outside the note region.</p>')
    assert 'Outside the note region' not in ' '.join(c.body for c in eligible(financial))


def test_ordinary_mda_note_cross_reference_preserves_legacy_scope():
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 7. Management Discussion</h2>'
        '<p>Note 11 describes the financing arrangements.</p>'
        '<p>Ordinary management discussion remains eligible.</p>')
    assert eligible(source)==eligible(source,None)


@pytest.mark.parametrize('title',['12 ??? Related Party Transactions', 'Related Party Transactions'])
def test_unrecognized_financial_peer_heading_never_inherits_note_admission(title):
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2>'
        '<h3>Note 11 – Debt</h3><p>Selected debt disclosure.</p>'
        f'<h3>{title}</h3><p>Excluded peer disclosure.</p>')
    assert 'Excluded peer disclosure' not in ' '.join(c.body for c in eligible(source))


@pytest.mark.parametrize('entrypoint', ['eligibility', 'candidate_pool', 'replay'])
@pytest.mark.parametrize('heading_tag', ['h4', 'h5', 'h6'])
@pytest.mark.parametrize('title', ['12 ??? Related Party Transactions',
    'Note 12A – Related Party Transactions', 'Notes 12 – Related Party Transactions',
    '1200 ??? Related Party Transactions', '12A – Related Party Transactions',
    'Note No. 12 – Related Party Transactions', 'Note (12) – Related Party Transactions',
    'Note: 12 – Related Party Transactions', 'Note12 – Related Party Transactions',
    'Note-12 – Related Party Transactions'])
def test_nested_malformed_numbered_heading_cannot_inherit_paragraph_note_scope(entrypoint, heading_tag, title):
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2>'
        '<p>Note 11 – Debt</p><p>Allowed debt disclosure.</p>'
        f'<{heading_tag}>{title}</{heading_tag}>'
        '<p>Excluded nested disclosure.</p>')
    excluded=next(c for c in source.chunks if 'Excluded nested disclosure' in c.body)
    if entrypoint=='eligibility':
        assert excluded.chunk_id not in {c.chunk_id for c in eligible(source)}
    elif entrypoint=='candidate_pool':
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            build_candidate_pool(sources=(source,),cutoff=CUTOFF,
                rankings={'T1':[excluded.chunk_id]},report_scope_policy=POLICY, byte_limit=655360)
    else:
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            replay_pool_inputs((source,),cutoff=CUTOFF,rankings={'T1':[excluded.chunk_id]},
                report_scope_policy=POLICY)


@pytest.mark.parametrize('title', ['Loan covenants', '2026 activity',
    '5 year senior notes', '12 month maturity profile', '(2026 activity)', '( (2026 activity) )',
    '12.0 million outstanding', '12–24 month maturity profile',
    '12:30 transaction timetable', 'MD&A borrowing profile', 'Mix of borrowings',
    'Line:', 'Liquidity:', 'Milk:', 'line:', 'LINE:', 'liquidity:', 'LIQUIDITY:',
    'credit:', 'CREDIT:', 'Cash-flow:', 'CASH-FLOW:',
    'line: revolving facilities', 'LINE: REVOLVING FACILITIES',
    'liquidity: available funding', 'LIQUIDITY: AVAILABLE FUNDING',
    'CREDIT: REVOLVING FACILITIES', 'CASH-FLOW: TIMING', 'COLLATERAL: SECURITY INTERESTS',
    'Liquidity (available funding)', 'CREDIT (revolving facilities)', 'LINE (borrowing terms)'])
@pytest.mark.parametrize('tag', ['p', 'h3'])
def test_legitimate_nested_note_subsection_remains_eligible(title, tag):
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2>'
        f'<{tag}>Note 11 – Debt</{tag}><p>Allowed debt disclosure.</p>'
        f'<h4>{title}</h4><p>Allowed within-note subsection.</p>')
    assert 'Allowed within-note subsection' in ' '.join(c.body for c in eligible(source))


@pytest.mark.parametrize('entrypoint', ['eligibility', 'candidate_pool', 'replay'])
@pytest.mark.parametrize('tag,chunk_bytes', [('p', 160), ('p', 4096), ('h4', 160)])
@pytest.mark.parametrize('title', [
    '(12) Related Party Transactions', '12(a) Related Party Transactions',
    '[12] Related Party Transactions', '12[3] Related Party Transactions',
    '{12} Related Party Transactions', '12(iii) Related Party Transactions',
    '(12A)Related Party Transactions', '(12.) Related Party Transactions',
    '(12ab) Related Party Transactions', '12AB(a) Related Party Transactions',
    '((12)) Related Party Transactions', '[(12)] Related Party Transactions',
    '(Note 12) Related Party Transactions', '[Note 12] Related Party Transactions',
    '12 A) Related Party Transactions', '(12 A) Related Party Transactions',
    '12 AB) Related Party Transactions', '(Note Eleven) Related Party Transactions',
    '](12) Related Party Transactions', ')Note 12 – Related Party Transactions',
    'XII. Related Party Transactions', '(XII) Related Party Transactions',
    'xii. Related Party Transactions', 'Ⅻ. Related Party Transactions',
    '12‑ Related Party Transactions', '12− Related Party Transactions',
    '（１２） Related Party Transactions', '12; Related Party Transactions',
    'Note twelveA – Related Party Transactions',
    '(Note XIIA) Related Party Transactions', 'Note Twelve2 – Related Party Transactions',
    'Note Twelve_A – Related Party Transactions', 'Note V2 – Related Party Transactions',
    '12_A – Related Party Transactions', '(12_A) Related Party Transactions',
    '12_2. Related Party Transactions', '(Note XIIAB) Related Party Transactions',
    '(XII AB) Related Party Transactions', '(I_A) Related Party Transactions',
    '(I A) Related Party Transactions', '[IAB] Related Party Transactions',
    'Note (XIIA) Related Party Transactions', 'Note [XIIAB] Related Party Transactions',
    'Note Number: [XIIAB] Related Party Transactions',
    'Note: [XIIAB] Related Party Transactions', 'Note: (XIIA) Related Party Transactions',
    'Note: #((XIIAB)) Related Party Transactions',
    'Note: XII AB – Related Party Transactions',
])
def test_decorated_numeric_boundaries_reject_whole_and_mixed_chunks(entrypoint, tag, chunk_bytes, title):
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2><p>Note 11 – Debt</p>'
        '<p>' + 'Allowed debt disclosure. ' * 12 + '</p>'
        f'<{tag}>{title}</{tag}><p>' + 'Excluded decorated-note disclosure. ' * 12 + '</p>')
    chunks = chunk_sec_structural_document_v3(document=source.document,
        source_policy=source.snapshot.source_policy, max_body_utf8_bytes=chunk_bytes)
    source = SimpleNamespace(**{**vars(source), 'chunks': chunks})
    excluded = [c for c in chunks if 'Excluded decorated-note disclosure.' in c.body]
    assert excluded
    if tag == 'p' and chunk_bytes == 4096:
        assert any('Allowed debt disclosure.' in c.body for c in excluded)
    else:
        assert any('Allowed debt disclosure.' not in c.body for c in excluded)
    if entrypoint == 'eligibility':
        assert not {c.chunk_id for c in excluded} & {c.chunk_id for c in eligible(source)}
    elif entrypoint == 'candidate_pool':
        for chunk in excluded:
            with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
                build_candidate_pool(sources=(source,), cutoff=CUTOFF,
                    rankings={'T1': [chunk.chunk_id]}, report_scope_policy=POLICY, byte_limit=655360)
    else:
        for chunk in excluded:
            with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
                replay_pool_inputs((source,), cutoff=CUTOFF, rankings={'T1': [chunk.chunk_id]},
                    report_scope_policy=POLICY)


# Owner disposition on #909: an explicit Note label ends v2 admission.
LABELLED = ('Note XIIA – Related Party Transactions', 'Note XIIAB – Related Party Transactions',
    'Note IAB – Related Party Transactions', 'Note: #XIIAB# Related Party Transactions',
    'Note: XIIAB – Related Party Transactions', 'Note: XIIA. Related Party Transactions',
    'Note: No. XIIAB – Related Party Transactions', 'Notes: XIIA – Related Party Transactions',
    'Note – XIIAB – Related Party Transactions', 'Note - XIIAB - Related Party Transactions',
    'Notes — XIIA. Related Party Transactions', 'Note. XIIAB: Related Party Transactions',
    'Note: XIIAB–Related Party Transactions', 'Note: XIIA.Related Party Transactions',
    'Note: XIIAB –Related Party Transactions', 'Notes: XIIA:Related Party Transactions',
    'Note: XIIAB –', 'Note: XIIA.', 'Note: ]XIIAB[ Related Party Transactions')
# Declared limitation: bare, lowercase and hyphen-joined forms stay word-like.
BARE = ('XIIA. Related Party Transactions', 'I_A. Related Party Transactions',
    'XIIAB. Related Party Transactions', 'XIIAB: Related Party Transactions', 'XIIAB:',
    'XII AB. Related Party Transactions', 'I A. Related Party Transactions',
    'IAB. Related Party Transactions', 'I AB. Related Party Transactions',
    'Note: xiia. Related Party Transactions', 'Note: XIIA-Related Party Transactions')


@pytest.mark.parametrize('layout', ['outside', 'p', 'h3'])
@pytest.mark.parametrize('tag,chunk_bytes', [('p', 160), ('p', 4096), ('h4', 160)])
@pytest.mark.parametrize('marker', LABELLED + BARE)
def test_unframed_roman_qualifiers_are_unsupported_and_never_establish_admission(
        marker, tag, chunk_bytes, layout):
    # Owner disposition #893 comment-6413400109: word-like identifiers need
    # bracket framing and cannot establish admission. The inherited-region
    # limitation closes only for labelled identifiers.
    policy = POLICY
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    inside_note = layout != 'outside'
    prefix = (f'<{layout}>Note 11 – Debt</{layout}><p>Allowed debt disclosure.</p>'
              if inside_note else '')
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2>' + prefix
        + f'<{tag}>{marker}</{tag}><p>' + 'Unclassified qualifier disclosure. ' * 12 + '</p>')
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy,
        max_body_utf8_bytes=chunk_bytes)})
    selected = {c.chunk_id for c in eligible(source, policy)}
    chunks = [c for c in source.chunks if 'Unclassified qualifier disclosure.' in c.body]
    assert chunks
    inherited = inside_note and marker not in LABELLED
    for chunk in chunks:
        assert (chunk.chunk_id in selected) == inherited
        ranks = {'T1': [chunk.chunk_id]}
        if inherited:
            pool = build_candidate_pool(sources=(source,), cutoff=CUTOFF, rankings=ranks,
                report_scope_policy=policy, byte_limit=655360)
            rows, _, _, ids, _ = replay_pool_inputs((source,), cutoff=CUTOFF, rankings=ranks,
                report_scope_policy=policy)
            assert chunk.chunk_id in {r['chunk_id'] for r in pool['expanded']} & {r['chunk_id'] for r in rows}
            assert ids == selected
        else:
            with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
                build_candidate_pool(sources=(source,), cutoff=CUTOFF, rankings=ranks,
                    report_scope_policy=policy, byte_limit=655360)
            with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
                replay_pool_inputs((source,), cutoff=CUTOFF, rankings=ranks,
                    report_scope_policy=policy)


@pytest.mark.parametrize('marker', ['Note: XIIA.', 'Note XIIAB – Related Party Transactions'])
def test_labelled_qualifier_ends_admitted_note_without_poisoning_later_note(marker):
    policy = POLICY
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2><p>Note 9 – Debt</p><p>'
        + 'Allowed earlier debt disclosure. ' * 12 + f'</p><p>{marker}</p><p>'
        + 'Labelled qualifier disclosure. ' * 12 + '</p><p>Note 11 – Debt</p><p>'
        + 'Allowed later debt disclosure. ' * 12 + '</p>')
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)})
    selected = eligible(source, policy)
    text = ' '.join(c.body for c in selected)
    assert 'Allowed earlier debt disclosure.' in text
    assert 'Labelled qualifier disclosure.' not in text
    note = next(c for c in selected if 'Allowed later debt disclosure.' in c.body)
    ranks = {'T1': [note.chunk_id]}
    pool = build_candidate_pool(sources=(source,), cutoff=CUTOFF, rankings=ranks,
        report_scope_policy=policy, byte_limit=655360)
    rows, _, _, ids, _ = replay_pool_inputs((source,), cutoff=CUTOFF, rankings=ranks,
        report_scope_policy=policy)
    assert note.chunk_id in {r['chunk_id'] for r in pool['expanded']} & {r['chunk_id'] for r in rows}
    assert ids == {c.chunk_id for c in selected}


@pytest.mark.parametrize('annotation', ['(1) These annotations describe the excluded table.',
    '(Note 10) Related Party Transactions', '[Note Ten] Related Party Transactions'])
def test_unresolved_numeric_boundary_does_not_poison_later_validated_note(annotation):
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2><p>Note 9 – Related Party Transactions</p>'
        f'<p>{annotation}</p><p>'
        + 'Excluded annotated disclosure. ' * 12 + '</p><p>Note 11 – Debt</p><p>'
        + 'Allowed later debt disclosure. ' * 12 + '</p>')
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)})
    selected = eligible(source)
    note = next(c for c in selected if 'Allowed later debt disclosure.' in c.body)
    assert not any('Excluded annotated disclosure.' in c.body for c in selected)
    ranks = {'T1': [note.chunk_id]}
    pool = build_candidate_pool(sources=(source,), cutoff=CUTOFF, rankings=ranks,
        report_scope_policy=POLICY, byte_limit=655360)
    rows, _, _, ids, _ = replay_pool_inputs((source,), cutoff=CUTOFF, rankings=ranks,
        report_scope_policy=POLICY)
    assert note.chunk_id in {r['chunk_id'] for r in pool['expanded']} & {r['chunk_id'] for r in rows}
    assert ids == {c.chunk_id for c in selected}


@pytest.mark.parametrize('punctuation', ['.', ''])
def test_mda_sentence_with_note_title_shape_preserves_legacy_eligibility(punctuation):
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 7. Management Discussion</h2>'
        f'<p>Note 11 – Debt was refinanced during the year{punctuation}</p>'
        '<p>Ordinary management discussion remains eligible.</p>')
    assert eligible(source)==eligible(source,None)


@pytest.mark.parametrize('prefix', ['<h2>Item 7.</h2><h3>Management Discussion</h3>',
    '<h2>Item 9A. Controls and Procedures</h2>'])
@pytest.mark.parametrize('punctuation', ['.', ''])
def test_note_like_prose_in_ordinary_sections_preserves_legacy_scope(prefix, punctuation):
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'+prefix+
        f'<p>Note 11 – Debt was refinanced during the year{punctuation}</p>'
        '<p>Ordinary non-note discussion remains relevant.</p>')
    assert eligible(source)==eligible(source,None)


@pytest.mark.parametrize('text', [
    'Note: non-GAAP financial measures supplement the discussion.',
    'Note: forward-looking statements involve risks.',
    'Note: fair value – estimates remain uncertain.',
    'Note that one-time financing costs supplement the discussion.',
    '(Note 11 describes the financing arrangements.)',
    '[Note 11 – Debt was refinanced during the year.]',
    '([Note: non-GAAP financial measures supplement the discussion.])',
    'Note: cash-flow timing remains relevant.', 'Note: limits remain relevant.',
    'NOTE: CASH-FLOW TIMING REMAINS RELEVANT.', 'Note: liquidity remains relevant.',
    'NOTE: LIQUIDITY REMAINS RELEVANT.', 'NOTE: CREDIT REMAINS RELEVANT.',
    'Note: line-of-credit facilities remain relevant.', 'NOTE: LINE-OF-CREDIT FACILITIES REMAIN RELEVANT.',
])
def test_ordinary_note_prefixed_prose_is_not_a_spelled_number_marker(text):
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 7. Management Discussion</h2>'
        f'<p>{text}</p><p>Ordinary management outlook.</p>')
    assert eligible(source) == eligible(source, None)


@pytest.mark.parametrize('inside_note', [False, True])
@pytest.mark.parametrize('text', ['Note: it remains relevant.', 'Note: if financing remains relevant.',
    'Note: in financing disclosures.', 'Note: via credit facilities.', 'NOTE: IT REMAINS RELEVANT.',
    'Note: (it remains relevant.)', 'Note: [cash-flow timing remains relevant.]',
    'Note: #(cash-flow timing remains relevant.)',
    'Note: credit; facilities remain available.', 'Note: liquidity. Funding remains stable.',
    'Note: liquidity (funding remains stable).', 'Note: credit(facilities remain available).',
    'NOTE: LINE-OF-CREDIT FACILITIES REMAIN RELEVANT.', 'NOTE: LIQUIDITY. FUNDING REMAINS STABLE.',
    'Note: Via credit facilities.', 'Note: xiia remains relevant.', 'NOTE: LINE OF CREDIT.'])
def test_note_colon_prose_is_not_a_short_roman_identifier(inside_note, text):
    region = ('<h2>Item 8. Financial Statements</h2><p>Note 11 – Debt</p>' if inside_note
              else '<h2>Item 7. Management Discussion</h2>')
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>' + region + f'<p>{text}</p>'
        '<p>Ordinary following disclosure.</p>')
    selected = eligible(source)
    assert text in ' '.join(c.body for c in selected)
    assert 'Ordinary following disclosure.' in ' '.join(c.body for c in selected)
    if not inside_note:
        assert selected == eligible(source, None)


@pytest.mark.parametrize('entrypoint', ['eligibility', 'candidate_pool', 'replay'])
@pytest.mark.parametrize('marker', ['<p>12. Related Party Transactions</p>',
    '<p>12) Related Party Transactions</p>',
    '<p>Consolidated Statements of Operations</p>',
    '<table><tr><th>Consolidated Statements of Operations</th></tr></table>',
    '<table><tr><td>Consolidated Statements of Operations</td></tr></table>'])
def test_paragraph_and_cell_boundaries_cannot_inherit_note_scope(entrypoint, marker):
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2><p>Note 11 – Debt</p>'
        '<p>Allowed debt disclosure.</p>'+marker+
        '<p>Excluded following disclosure.</p>')
    excluded=next(c for c in source.chunks if 'Excluded following disclosure' in c.body)
    if entrypoint=='eligibility':
        assert excluded.chunk_id not in {c.chunk_id for c in eligible(source)}
    elif entrypoint=='candidate_pool':
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            build_candidate_pool(sources=(source,),cutoff=CUTOFF,
                rankings={'T1':[excluded.chunk_id]},report_scope_policy=POLICY, byte_limit=655360)
    else:
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            replay_pool_inputs((source,),cutoff=CUTOFF,rankings={'T1':[excluded.chunk_id]},
                report_scope_policy=POLICY)


def test_unclassified_flattened_notes_peer_remains_excluded():
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 16. Other Information</h2><h3>Notes to Consolidated Financial Statements</h3>'
        '<h3>11. Debt</h3><p>Allowed debt disclosure.</p>'
        '<h3>Significant Accounting Policies</h3><p>Excluded unclassified note.</p>')
    text=' '.join(c.body for c in eligible(source))
    assert 'Allowed debt disclosure' in text and 'Excluded unclassified note' not in text


@pytest.mark.parametrize('entrypoint', ['eligibility', 'candidate_pool', 'replay'])
@pytest.mark.parametrize('tail', [
    '<table><tr><th>Item 15.</th><th>EXHIBITS</th></tr></table>'
    '<p>Excluded boundary disclosure.</p>',
    '<h4>Consolidated Statements of Operations</h4>'
    '<table><tr><th>Metric</th><th>Value</th></tr>'
    '<tr><td>Excluded boundary disclosure.</td><td>120</td></tr></table>',
    *[f'<h4>{title}</h4><table><tr><td>Excluded boundary disclosure.</td></tr></table>'
      for title in ('Statements of Operations', 'Balance Sheets',
                    'Condensed Consolidated Balance Sheets (Unaudited)')],
], ids=['header_cell_item', 'nested_statement_table', 'unqualified_statement',
        'unqualified_balance_sheet', 'condensed_unaudited_balance_sheet'])
def test_native_item_and_statement_boundaries_end_paragraph_note_scope(entrypoint, tail):
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2>'
        '<p>Note 11 – Debt</p><p>Allowed debt disclosure.</p>'+tail)
    excluded=next(c for c in source.chunks if 'Excluded boundary disclosure' in c.body)
    if tail.startswith('<table>'):
        assert 'Allowed debt disclosure' in excluded.body
    if entrypoint=='eligibility':
        assert excluded.chunk_id not in {c.chunk_id for c in eligible(source)}
    elif entrypoint=='candidate_pool':
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            build_candidate_pool(sources=(source,),cutoff=CUTOFF,
                rankings={'T1':[excluded.chunk_id]},report_scope_policy=POLICY, byte_limit=655360)
    else:
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            replay_pool_inputs((source,),cutoff=CUTOFF,rankings={'T1':[excluded.chunk_id]},
                report_scope_policy=POLICY)


@pytest.mark.parametrize('entrypoint', ['eligibility', 'candidate_pool', 'replay'])
@pytest.mark.parametrize('tag', ['p', 'h3'])
def test_unresolved_root_note_region_never_uses_legacy_fallback(entrypoint, tag):
    from stock_mates.research.report_planner_led import eligible_topic_chunks, build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    annual=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>')
    quarter=_filing('10-Q', '0000999001-26-000002', 2,
        f'<{tag}>Note 11 – Debt</{tag}><p>Unresolved root disclosure.</p>')
    excluded=next(c for c in quarter.chunks if 'Unresolved root disclosure' in c.body)
    sources=(annual,quarter)
    if entrypoint=='eligibility':
        assert excluded.chunk_id not in {c.chunk_id for c in eligible_topic_chunks(
            sources,cutoff=CUTOFF,report_scope_policy=POLICY)}
    elif entrypoint=='candidate_pool':
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            build_candidate_pool(sources=sources,cutoff=CUTOFF,
                rankings={'T1':[excluded.chunk_id]},report_scope_policy=POLICY, byte_limit=655360)
    else:
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            replay_pool_inputs(sources,cutoff=CUTOFF,rankings={'T1':[excluded.chunk_id]},
                report_scope_policy=POLICY)


def test_excluded_note_before_selected_family_is_rejected_under_alternate_caption():
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 16. Other Information</h2>'
        '<p>Note 10 – Related Party Transactions</p><p>Excluded first note disclosure.</p>'
        '<p>Note 11 – Debt</p><p>Allowed debt disclosure.</p>')
    assert 'Excluded first note disclosure' not in ' '.join(c.body for c in eligible(source))


@pytest.mark.parametrize('entrypoint', ['eligibility', 'candidate_pool', 'replay'])
@pytest.mark.parametrize('marker', [
    'Note 13 – Related Party Transactions', 'Note 13 ??? Related Party Transactions',
    'Note 13 – Assets that are measured at fair value',
    'Note 13 – Investments that are not consolidated',
    'Note Eleven – Related Party Transactions',
    'Note Eleven–Related Party Transactions', 'Note Eleven:Related Party Transactions',
    'Note Eleven ??? Related Party Transactions', 'Note Eleven',
    # An imperative and an unsupported spelled-number title cannot be resolved.
    'Note one-time financing costs in the discussion.',
    '12 ??? Related Party Transactions', '12A – Related Party Transactions',
    '1200 ??? Related Party Transactions', '12 – Related Party Transactions',
    '12. (Related Party Transactions)', '12.', '12)', '12:',
])
def test_excluded_paragraph_boundaries_do_not_require_a_later_allowed_note(entrypoint, marker):
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    prefix = ('<p>Note 11 – Debt</p><p>Allowed debt disclosure.</p>'
              if not marker.startswith('Note') else '')
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 16. Other Information</h2>' + prefix + f'<p>{marker}</p>'
        '<p>Excluded isolated disclosure.</p>')
    excluded = next(c for c in source.chunks if 'Excluded isolated disclosure' in c.body)
    if entrypoint == 'eligibility':
        assert excluded.chunk_id not in {c.chunk_id for c in eligible(source)}
    elif entrypoint == 'candidate_pool':
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            build_candidate_pool(sources=(source,), cutoff=CUTOFF,
                rankings={'T1': [excluded.chunk_id]}, report_scope_policy=POLICY, byte_limit=655360)
    else:
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            replay_pool_inputs((source,), cutoff=CUTOFF, rankings={'T1': [excluded.chunk_id]},
                report_scope_policy=POLICY)


@pytest.mark.parametrize('entrypoint', ['eligibility', 'candidate_pool', 'replay'])
def test_statement_paragraph_caption_keeps_nested_year_heading_excluded(entrypoint):
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 16. Other Information</h2>'
        '<p>Consolidated Statements of Operations</p><h4>2026</h4>'
        '<table><tr><td>Excluded nested statement.</td><td>120</td></tr></table>')
    excluded = next(c for c in source.chunks if 'Excluded nested statement' in c.body)
    if entrypoint == 'eligibility':
        assert excluded.chunk_id not in {c.chunk_id for c in eligible(source)}
    elif entrypoint == 'candidate_pool':
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            build_candidate_pool(sources=(source,), cutoff=CUTOFF,
                rankings={'T1': [excluded.chunk_id]}, report_scope_policy=POLICY, byte_limit=655360)
    else:
        with pytest.raises(ValueError, match='topic_candidate_outside_scope'):
            replay_pool_inputs((source,), cutoff=CUTOFF, rankings={'T1': [excluded.chunk_id]},
                report_scope_policy=POLICY)


def test_paragraph_notes_caption_does_not_control_ordinary_sibling_section():
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 7. Management Discussion</h2><h3>Financing details</h3>'
        '<p>Notes to Consolidated Financial Statements</p><p>Note 11 – Debt</p>'
        '<p>Allowed debt disclosure.</p><h3>Operating outlook</h3>'
        '<p>Ordinary management outlook.</p>')
    old = {c.chunk_id for c in eligible(source, None) if 'Ordinary management outlook' in c.body}
    assert old and old <= {c.chunk_id for c in eligible(source)}


@pytest.mark.parametrize('paragraph', ['12 month financing arrangements remain relevant.',
    '12.0 million remains outstanding.', '12–24 month financing arrangements remain relevant.',
    '(12.0 million remains outstanding.)', '(12–24 month financing arrangements remain relevant.)',
    '( (12.0 million remains outstanding.) )', '( (12–24 month financing arrangements remain relevant.) )',
    '12‑24 month financing arrangements remain relevant.', '12−24 month financing arrangements remain relevant.',
    '12,000 units remain outstanding.'])
def test_ordinary_numeric_note_paragraph_is_not_a_numbered_note_boundary(paragraph):
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 8. Financial Statements</h2><p>Note 11 – Debt</p>'
        f'<p>{paragraph}</p>')
    assert paragraph in ' '.join(c.body for c in eligible(source))


def test_financial_subsection_does_not_consume_ordinary_sibling_mda():
    source=_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        '<h2>Item 7. Management Discussion</h2>'
        '<h3>Consolidated Statements of Operations</h3>'
        '<table><tr><td>Statement data.</td></tr></table>'
        '<h3>Operating outlook</h3><p>Ordinary sibling outlook remains eligible.</p>')
    assert 'Ordinary sibling outlook' in ' '.join(c.body for c in eligible(source))


@pytest.mark.parametrize('item,matched,cutoff,original_allowed,amendment_allowed', [
    ('8', True, CUTOFF, False, True),
    ('8', False, CUTOFF, False, False),
    ('7', True, CUTOFF, True, True),
    ('8', True, '2026-01-02T00:00:00.000000Z', True, False),
])
def test_annual_item_8_amendment_replaces_notes_or_fails_closed(
        item, matched, cutoff, original_allowed, amendment_allowed):
    from datetime import date, datetime, timezone
    from tests.test_whole_filing_coverage import _filing_fixture
    from stock_mates.research.report_planner_led import eligible_topic_chunks, build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    annual = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Original business remains eligible.</p>'
        '<h2>Item 16. Financial Statements</h2><h3>Note 11 – Debt</h3>'
        '<p>Original debt disclosure.</p>')
    amendment = _filing_fixture(form='10-K/A', accession='0000999001-26-000003',
        accepted_at=datetime(2026, 1, 3, tzinfo=timezone.utc),
        report_date=date(2025 if matched else 2024, 12, 27),
        content=f'<h2>Item {item}. Financial Statements</h2><h3>Note 11 – Debt</h3>'
        '<p>Amended debt disclosure.</p>')
    sources = (annual, amendment)
    chunks = eligible_topic_chunks(sources, cutoff=cutoff, report_scope_policy=POLICY)
    text = ' '.join(c.body for c in chunks)
    assert ('Original debt disclosure' in text) == original_allowed
    assert ('Amended debt disclosure' in text) == amendment_allowed
    assert 'Original business remains eligible' in text
    # Historical scope still admits the original alternate-caption note.
    assert 'Original debt disclosure' in ' '.join(c.body for c in
        eligible_topic_chunks(sources, cutoff=cutoff))
    ranks = {'T1': [c.chunk_id for c in chunks if 'debt disclosure' in c.body]}
    pool = build_candidate_pool(sources=sources, cutoff=cutoff, rankings=ranks,
        retain_inputs=True, report_scope_policy=POLICY, byte_limit=655360)
    retained = tuple(s for s in sources if s.metadata.acceptance_time <= cutoff)
    inputs, _, _, ids, _ = replay_pool_inputs(retained, cutoff=cutoff, rankings=ranks,
        report_scope_policy=POLICY)
    assert ids == {c.chunk_id for c in chunks}
    assert inputs == pool['inputs']


@pytest.mark.parametrize('item,allowed', [('16', True), ('15', False)])
@pytest.mark.parametrize('tail', [
    '<h5>Consolidated Balance Sheets</h5><p>Later statement data.</p>',
    '<table><tr><td>Item 8.</td><td>Financial Statements</td></tr></table>'
    '<p>Later statement data.</p>',
])
def test_signatures_end_flattened_financial_and_note_regions(item, allowed, tail):
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p>'
        f'<h2>Item {item}. Financial Statements</h2>'
        '<h3>REPORT OF INDEPENDENT REGISTERED PUBLIC ACCOUNTING FIRM</h3>'
        '<p>Auditor disclosure remains excluded.</p>'
        '<h4>Notes to Financial Statements</h4>'
        '<h5>Note 11 – Debt</h5><p>Selected debt disclosure.</p>'
        '<h4>SIGNATURES</h4><p>Ordinary signature disclosure remains eligible.</p>' + tail)
    # Separate whole signature spans from later financial spans; mixed chunks
    # remain excluded under the existing policy.
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy,
        max_body_utf8_bytes=64)})
    text = ' '.join(c.body for c in eligible(source))
    assert ('Ordinary signature disclosure remains eligible' in text) == allowed
    assert ('Selected debt disclosure' in text) == allowed
    assert 'Auditor disclosure' not in text
    assert 'Later statement data' not in text


LABELLED_MIDDLE = '<p>Note: XIIA.</p><p>' + 'Labelled qualifier disclosure. ' * 12 + '</p>'


@pytest.mark.parametrize('middle', ['', LABELLED_MIDDLE])
def test_new_scope_pool_replay_and_capacity_share_identical_eligible_inventory(middle):
    from stock_mates.research.report_planner_led import build_candidate_pool, factor_candidates
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    from stock_mates.research.report_pool_direct_writer import (
        PoolDirectConfiguration, pool_capacity_forecast, pool_package, pool_writer_request,
        NUMERIC_REPAIR_POLICY)
    from stock_mates.research.report_planner_led_packing import packing_structure
    source = note_source(middle=middle)
    chunks = eligible(source)
    labelled = {c.chunk_id for c in source.chunks if 'Labelled qualifier disclosure.' in c.body}
    assert bool(labelled) == bool(middle)
    assert not labelled & {c.chunk_id for c in chunks}
    note = next(c for c in chunks if 'Contractual litigation' in c.body)
    ranks = {'T1': [note.chunk_id]}
    pool = build_candidate_pool(sources=(source,), cutoff=CUTOFF, rankings=ranks,
        retain_inputs=True, report_scope_policy=POLICY, byte_limit=655360)
    inputs, _, _, ids, _ = replay_pool_inputs((source,), cutoff=CUTOFF, rankings=ranks,
        report_scope_policy=POLICY)
    assert set(ids) == {c.chunk_id for c in chunks}
    assert inputs == pool['inputs']
    assert note.chunk_id in {r['chunk_id'] for r in pool['expanded']}
    config = pool_configuration()
    forecast, _ = pool_capacity_forecast(capacity_policy='report-adaptive-capacity.v3',
        sources=(source,), cutoff=CUTOFF, configuration=config,
        numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
        report_scope_policy=POLICY, writer_variant='report-section-writer.adaptive.v2',
        repair_policy=NUMERIC_REPAIR_POLICY)
    for rows in (pool['expanded'], pool['expanded'][:1], pool['expanded'][1::2]):
        subset={**pool, 'expanded':rows, 'factored':factor_candidates(rows)}
        package = pool_package(pool=subset,plan={'topics': [{'id': 'T1'}]},
            structure=packing_structure((source,)))
        for repair in (None, 'writer_numeric_invalid'):
            _, _, raw = pool_writer_request(**variant(), status_policy='report-status-freshness.v1',
                context={'needs': [{'id': 'T1'}]}, package=package,
                configuration=config, numeric_policy='numeric-claim-policy.v11', repair_code=repair)
            assert len(raw) <= forecast






def test_receipt_policy_tamper_and_legacy_replay(tmp_path):
    import copy
    from datetime import datetime, timezone
    from tests.test_report_pool_direct_product import product_fixture
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt, seal_record
    from pathlib import Path
    engine, factory, build, directory, client = product_fixture(tmp_path)
    try:
        producer = ProductPlannerLedReports(session_factory=factory, client=client,
            receipt_directory=directory, repository_root=Path(__file__).resolve().parents[1], build_id=build,
            report_section_policy='report-section-writer.adaptive.v2', configuration=pool_configuration())
        receipt = producer.generate('AAPL', clock=lambda: datetime(2026, 10, 9, tzinfo=timezone.utc))
        assert receipt.record['report_scope_policy'] == PRODUCER
        assert verify_planner_receipt(receipt) == receipt
        for value in ('report-notes-scope.v999', None, 'absent'):
            record = copy.deepcopy(receipt.record)
            if value == 'absent':record.pop('report_scope_policy')
            else:record['report_scope_policy'] = value
            changed = receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)})
            with pytest.raises(ValueError, match='planner_receipt_retired'):
                verify_planner_receipt(changed)
    finally:
        engine.dispose()


def test_new_policy_capacity_failure_precedes_all_model_dispatch(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from pathlib import Path
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    from stock_mates.research import report_pool_direct_writer
    engine, factory, build, directory, client = product_tests.product_fixture(tmp_path)
    real = report_pool_direct_writer.pool_capacity_forecast
    def over_capacity(**kwargs):
        assert kwargs['report_scope_policy'] == PRODUCER
        return 786433, real(**kwargs)[1]
    monkeypatch.setattr(report_pool_direct_writer, 'pool_capacity_forecast', over_capacity)
    try:
        producer=ProductPlannerLedReports(session_factory=factory, client=client,
            receipt_directory=directory, repository_root=Path(__file__).resolve().parents[1], build_id=build,
            report_section_policy='report-section-writer.adaptive.v2', configuration=pool_configuration())
        with pytest.raises(ValueError, match='pool_exceeds_writer_capacity'):
            producer.generate('AAPL', clock=lambda: datetime(2026,10,9,tzinfo=timezone.utc))
        assert client.calls == [] and not product_tests.report_entries(directory)
    finally:
        engine.dispose()


def test_admitted_note_amounts_remain_prohibited_by_numeric_v8():
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    rules=numeric_violations_v8(VERBATIM_DEBT_SENTENCE, VERBATIM_DEBT_SENTENCE)
    assert any(v['rule']=='N2' for v in rules)


def _quarter(middle='', tail=None):
    """A 10-Q whose Item headings are table rows, MD&A under an inherited statement heading (#1097)."""
    def row(a, b):
        return f'<table><tr><td>{a}</td><td>{b}</td></tr></table>'
    tail = (row('Item 3.', 'Market Risk') + '<p>Rates matter.</p><h2>PART II. OTHER INFORMATION</h2>'
            if tail is None else tail)
    return _filing('10-Q', '0000999001-26-000002', 2,
        '<h2>PART I. FINANCIAL INFORMATION</h2>' + row('Item 1.', 'Financial Statements')
        + '<h3>CONSOLIDATED STATEMENTS OF CASH FLOWS</h3><h4>Note 1 — SEGMENT INFORMATION</h4><p>Segment note.</p>'
        + row('Item 2.', 'Management’s Discussion and Analysis') + '<p>Sales rose 12% in the quarter.</p>'
        + middle + tail)


@pytest.mark.parametrize('case', ['valid', 'statement_title', 'note_marker', 'path_break', 'unclosed', 'out_of_order'])
def test_quarterly_mdna_regions_fail_closed(case):
    from stock_mates.research.report_notes_scope import quarterly_mdna_regions
    def row(a, b):
        return f'<table><tr><td>{a}</td><td>{b}</td></tr></table>'
    source = _quarter(**{
        'valid': {}, 'statement_title': {'middle': '<p>Acme Condensed Consolidated Statements of Income</p>'},
        'note_marker': {'middle': '<p>Note 5 — Debt</p>'}, 'path_break': {'middle': '<h3>Other schedules</h3>'},
        'unclosed': {'tail': ''},
        'out_of_order': {'tail': row('Item 4.', 'Controls') + '<p>Controls work.</p>'
                                 + row('Item 3.', 'Market Risk') + '<p>Rates matter.</p><h2>PART II. OTHER INFORMATION</h2>'},
    }[case])
    regions = quarterly_mdna_regions(source)
    text = {b.block_id: ' '.join((b.content or '').split()) for b in source.document.blocks}
    items = {text[k]: v for k, v in regions.items()}
    if case in {'statement_title', 'note_marker', 'path_break', 'unclosed'}:
        assert regions == {}
    else:
        assert items['Sales rose 12% in the quarter.'] == '2' and 'Segment note.' not in items
        # Items 3 and 4 continue the region in order; an Item 3 after Item 4 ends it.
        expected = {'Controls work.': '4'} if case == 'out_of_order' else {'Rates matter.': '3'}
        assert {k: items.get(k) for k in ('Controls work.', 'Rates matter.') if k in items} == expected


@pytest.mark.parametrize('labelled', [True, False])
def test_pool_v5_quarter_rows_are_capped_and_cover_labelled_mdna(labelled):
    from types import SimpleNamespace
    from stock_mates.research.report_planner_led import quarterly_figure_ids
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    body = ''.join(f'<p>Segment {n} sales rose {n}% in the quarter.</p>' for n in range(1, 10))
    source = (_filing('10-Q', '0000999001-26-000002', 2,
                      '<h2>Part I</h2><h3>Item 2. Management Discussion and Analysis</h3>' + body
                      + '<h3>Item 3. Market Risk</h3><p>Rates rose 4% in the quarter.</p>')
              if labelled else _quarter(middle=body))
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=48)})
    ids = quarterly_figure_ids(source, {c.chunk_id for c in source.chunks})
    bodies = {c.chunk_id: c.body for c in source.chunks}
    assert len(ids) == 8 and all('Rates' not in bodies[k] for k in ids)


# #1109 slice 2: validated MD&A is ordinary text. Recovery cases admit the chunk holding PHRASE; adversarial
# layouts keep it out.
_K7 = '<h2>Item 7. Management’s Discussion and Analysis of Financial Condition and Results of Operations</h2>'
_Q = ('<h1>Part I</h1><h2>Item 1. Financial Statements</h2><p>Interim statement text.</p>'
      '<h2>Item 2. Management’s Discussion and Analysis</h2>')
_PHRASE = 'Our revolving credit facility remains available for liquidity.'
_REF = '<p>Note 2. Summary of Significant Accounting Policies (“Note 2”) to our consolidated financial statements describes our policies.</p>'


@pytest.mark.parametrize('form, html, expected', [
    # Recoveries: v3 read these MD&A sentences as note markers and rejected the rest of MD&A.
    ('10-K', _K7 + _REF + f'<p>{_PHRASE}</p>', (False, True)),
    ('10-K', _K7 + '<p>(Income) losses from equity investments were lower.</p>' + f'<p>{_PHRASE}</p>', (False, True)),
    # v3's in-body region is rejected by a short statement-naming paragraph; v4's heading region survives.
    ('10-Q', _Q + '<p>Summary of statements of cash flows.</p><p>(Income) losses from equity investments were lower.</p>'
     + f'<p>{_PHRASE}</p>', (False, True)),
    # Adversarial: each region closes (or never opens), so v4 equals v3.
    ('10-K', '<h2>Item 7.</h2>' + _REF + f'<p>{_PHRASE}</p>', (False, False)),  # no MD&A title
    ('10-K', _K7 + '<p>Revenue grew.</p><h2>Item 7A. Market Risk</h2>' + _REF + f'<p>{_PHRASE}</p>', (False, False)),
    ('10-K', _K7 + '<p>Revenue grew.</p><p>Item 8. Example Corp statements and data</p>' + _REF + f'<p>{_PHRASE}</p>',
     (False, False)),  # a paragraph-printed Item 8 with a non-standard title
    ('10-K', _K7 + '<p>Revenue grew.</p><h3>Example Corp Consolidated Statements of Operations</h3>' + _REF
     + f'<p>{_PHRASE}</p>', (False, False)),  # a name-prefixed statement heading
    ('10-K', _K7 + '<p>Revenue grew.</p><p>Note 1 — The accompanying statements include the company accounts.</p>'
     + _REF + f'<p>{_PHRASE}</p>', (False, False)),  # an untitled Note 1 closes; v3 poisoning applies again
    ('10-K', _K7 + '<p>Revenue grew.</p><p>Note 5 – Debt</p>' + _REF + f'<p>{_PHRASE}</p>', (False, False)),  # valid note title
    ('10-Q', _Q + '<p>Results improved.</p><p>Items 3 and 4 — Not applicable.</p>'
     '<p>Example Corp Condensed Statements of Cash Flows</p>' + _REF + f'<p>{_PHRASE}</p>', (False, False)),
    ('10-Q', '<h1>Part I</h1><h2>Item 2. Management’s Discussion and Analysis</h2>' + _REF + f'<p>{_PHRASE}</p>',
     (False, False)),  # no preceding Part I Item 1
])
def test_mdna_is_ordinary_text_and_fails_closed(form, html, expected):
    from stock_mates.research.report_notes_scope import note_scoped_chunks
    from stock_mates.research.report_planner_led import _topic_chunks_from_window
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    source = _filing(form, '0000999001-26-000001', 1, html + '<h2>Item 9. Other</h2><p>Tail.</p>')
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=96)})
    legacy = {c.chunk_id for c in _topic_chunks_from_window((source,))}
    scoped = {c.chunk_id for c in note_scoped_chunks(source, legacy, policy=POLICY)}
    target = next(c.chunk_id for c in source.chunks if 'revolving credit facility' in c.body)
    if expected == (False, True):
        assert target in legacy and target in scoped
    else:
        assert target not in scoped


def test_table_cell_items_never_open_an_mdna_region():
    """The scope never opens an MD&A region from table-cell Items."""
    from stock_mates.research.report_notes_scope import mdna_text_blocks
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    cells = ('<table><tr><td>PART I</td></tr><tr><td>Item 1.</td><td>Financial Statements</td></tr></table><p>Interim.</p>'
             '<table><tr><td>Item 2.</td><td>Management’s Discussion and Analysis</td></tr></table>'
             f'<p>{_PHRASE}</p><table><tr><td>Item 3.</td><td>Market Risk</td></tr></table><p>Tail.</p>')
    source = _filing('10-Q', '0000999001-26-000001', 1, cells)
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=96)})
    assert mdna_text_blocks(source) == set()


@pytest.mark.parametrize('kind, text, path, closes', [
    ('paragraph', 'Revenue grew.', ('A', 'B'), False),
    ('paragraph', 'Note 2. Summary of Significant Accounting Policies (“Note 2”) describes our policies.', ('A',), False),
    ('paragraph', '(Income) losses from equity investments were lower.', ('A',), False),
    ('paragraph', 'Summary of statements of cash flows', ('A',), False),  # MD&A captions name statements
    ('paragraph', 'Revenue grew.', ('Z',), True),  # the heading path stops extending the opener's
    ('paragraph', 'Note 5 – Debt', ('A',), True),  # a valid note title
    ('paragraph', 'Note 1 — The accompanying statements include the company accounts.', ('A',), True),
    ('heading', 'Note 7 — Leases and other long arrangements, described below.', ('A',), True),
    ('table_data_cell', 'Consolidated Statements of Operations', ('A',), True),
    ('heading', 'Example Corp Consolidated Statements of Operations', ('A',), True),
    ('paragraph', 'Items 3 and 4 — Not applicable.', ('A',), True),
    ('paragraph', 'Part II — Other Information', ('A',), True),
])
def test_v4_mdna_region_closure(kind, text, path, closes):
    from stock_mates.research.report_notes_scope import _mdna_closes
    assert _mdna_closes(SimpleNamespace(kind=kind), text, path, ('A',)) is closes


# --- legal-proceedings notes reach report pools (#1117; kept by v8) ---


def P(text):
    # One paragraph per chunk: longer than the 160-byte chunk bound, so no chunk spans two notes.
    return f'<p>{text} ' + 'The detail remains relevant here. ' * 6 + '</p>'


_HEAD = '<h2>Item 1. Business</h2>' + P('Core business.') + '<h2>Item 8. Financial Statements</h2>'
_RUN = '<h3>ACME CORP</h3><h3>Notes to Consolidated Financial Statements (Continued)</h3>'
_QUARTER_HEAD = '<h2>Part I. Financial Information</h2><h3>Item 1. Financial Statements</h3>'


def v7_source(body, form='10-K', head=_HEAD):
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    source = _filing(form, '0000999001-26-000002', 2, head + body)
    chunks = chunk_sec_structural_document_v3(document=source.document,
        source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)
    return SimpleNamespace(**{**vars(source), 'chunks': chunks})


def words(source, policy, *names):
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    sources = (source,)
    if source.metadata.form == '10-Q':
        sources = (_filing('10-K', '0000999001-26-000001', 1, _HEAD + P('Annual anchor.')), source)
    text = ' '.join(c.body for c in eligible_topic_chunks(sources, cutoff=CUTOFF, report_scope_policy=policy))
    return {name for name in names if name in text}


_TITLES = {'a': 'Purchase Commitments', 'b': 'Other Commitments', 'c': 'Product Warranties',
           'C': 'Product Warranties', 'd': 'Guarantees', 'e': 'Indemnifications', 'f': 'Legal Proceedings'}


def _lettered(letters):
    return ''.join(f'<p>({x}) {_TITLES[x]}</p>' + P(f'Text{x.upper()} disclosure.') for x in letters)


def lettered_note(middle=_RUN):
    return v7_source('<h3>ACME CORP</h3><h3>Notes to Consolidated Financial Statements</h3>'
        '<p>13. Commitments and Contingencies</p>' + _lettered('ab') + '<p>85</p><p>Table of Contents</p>'
        + middle + _lettered('cdef') + _RUN + '<p>14. Related Party Transactions</p>' + P('Excluded related.'))


def test_v8_running_header_and_lettered_subsections_reach_legal_subsection():
    source = lettered_note()
    names = ('TextA', 'TextB', 'TextC', 'TextF', 'Excluded related')
    # The next note after a running header still ends admission.
    assert words(source, V8, *names) == {'TextA', 'TextB', 'TextC', 'TextF'}


@pytest.mark.parametrize('middle', [
    '<h3>Notes to Consolidated Financial Statements</h3>',  # no registrant line and no "Continued"
    _RUN + '<h3>Quarterly Financial Data</h3>',             # an unmarked sibling heading after the header
])
def test_v8_header_without_anchor_or_followed_by_sibling_heading_ends_the_note(middle):
    assert words(lettered_note(middle=middle), V8, 'TextA', 'TextC', 'TextF') == {'TextA'}


def test_v8_header_inside_an_unselected_note_admits_nothing():
    source = v7_source('<h3>ACME CORP</h3><h3>Notes to Consolidated Financial Statements</h3>'
        '<p>12. Related Party Transactions</p>' + P('Excluded before.') + '<p>9</p>' + _RUN
        + P('Excluded after header.') + _RUN + '<p>13. Debt</p>' + P('Selected debt.'))
    assert words(source, V8, 'Excluded before', 'Excluded after', 'Selected debt') == {'Selected debt'}


@pytest.mark.parametrize('letters,expected', [
    ('acf', {'TextA'}),         # a skipped letter keeps (c), a Roman-like label, a boundary
    ('abCf', {'TextA', 'TextB'}),  # uppercase is never a subsection
])
def test_v8_lettered_subsections_need_strict_lowercase_order(letters, expected):
    source = v7_source('<p>Note 13 – Commitments and Contingencies</p>' + _lettered(letters))
    assert words(source, V8, 'TextA', 'TextB', 'TextC', 'TextF') == expected


def test_v8_sentence_lettered_line_and_later_unselected_note_stay_boundaries():
    # (d) is Roman-like, a boundary; as a sentence it is no subsection, so it stays one.
    source = v7_source('<p>Note 13 – Commitments and Contingencies</p>' + _lettered('abc')
        + f'<p>(d) Other than {SPACED_LOSS_AMOUNT} of losses, none were recorded.</p>'
        + P('After sentence label.') + '<p>Note 14 – Related Party Transactions</p><p>(a) Leases</p>'
        + P('Excluded related.'))
    assert words(source, V8, 'TextC', 'After sentence', 'Excluded related') == {'TextC'}


@pytest.mark.parametrize('title', ['Legal proceedings', 'Litigation', 'Legal Matters',
    'Legal and Regulatory Proceedings', 'Contingencies and Legal Matters', 'Contingencies and Commitments',
    'Commitments, Contingencies and Guarantees', 'Contingencies, Commitments and Guarantees',
    'Contingent Liabilities', 'Contingent Liabilities and Guarantees', 'Commitments and Contingent Liabilities'])
def test_v8_legal_and_contingency_families_are_admitted(title):
    source = v7_source(f'<p>Note 11 – {title}</p>' + P('Selected legal.')
        + '<p>Note 12 – Related Party Transactions</p>' + P('Excluded related.'))
    assert words(source, V8, 'Selected legal', 'Excluded related') == {'Selected legal'}


@pytest.mark.parametrize('title,admitted', [('U.S. and Europe Retrospective Plans', True),
                                            ('Plans. Other matters', False)])
def test_v8_dotted_abbreviations_are_not_sentence_punctuation(title, admitted):
    source = v7_source(f'<p>Note 5 – {title}</p>' + P('Plan text.')
        + '<p>Note 6 – Legal Matters</p>' + P('Selected legal.'))
    assert words(source, V8, 'Selected legal') == ({'Selected legal'} if admitted else set())


_FOOT = '<p>(1) These amounts are recorded in other liabilities and remain subject to litigation.</p>'


@pytest.mark.parametrize('line,admitted', [
    (_FOOT, True),
    ('<p>(2) Other Matters</p>', False),  # a title-like "(N) Title" is a boundary
    ('<p>(3)</p>', False),
    ('<p>(4) ' + 'These amounts remain subject to litigation. ' * 50 + '</p>', False),  # over 2,048 bytes
])
def test_v8_prose_footnotes_are_interior_but_titles_stay_boundaries(line, admitted):
    source = v7_source('<p>Note 11 – Commitments and Contingencies</p>' + P('Before footnote.') + line
        + P('After footnote.') + '<p>Note 12 – Related Party Transactions</p>' + P('Excluded related.'))
    assert words(source, V8, 'Before footnote', 'After footnote', 'Excluded related') == (
        {'Before footnote', 'After footnote'} if admitted else {'Before footnote'})


def test_v8_filer_numbering_notes_in_parentheses_keeps_footnote_and_title_boundaries():
    source = v7_source('<p>(13) Leases</p>' + P('Lease text.') + '<p>Note 14 – Commitments and Contingencies</p>'
        + P('Before footnote.') + _FOOT + P('After footnote.') + '<p>(15) Related Party Transactions</p>'
        + P('Excluded related.') + '<p>(16) Subsequent Events</p>')
    assert words(source, V8, 'Before footnote', 'After footnote', 'Excluded related') == {'Before footnote'}


def test_v8_footnote_outside_an_admitted_note_admits_nothing():
    source = v7_source('<p>Note 13 – Related Party Transactions</p>' + _FOOT + P('Excluded after.'))
    assert words(source, V8, 'Excluded after', 'remain subject to litigation') == set()


@pytest.mark.parametrize('first,admitted', [
    ('Note 1 – The accompanying unaudited statements should be read with the annual report.', True),
    ('1. The accompanying unaudited statements should be read with the annual report.', False),
])
def test_v8_untitled_explicit_note_1_does_not_poison_its_group(first, admitted):
    source = v7_source(f'<p>{first}</p>' + P('Basis text.') + '<p>Note 2 – Inventories</p>' + P('Stock text.')
        + '<p>Note 3 – Legal proceedings</p>' + P('Selected legal.'), form='10-Q', head=_QUARTER_HEAD)
    assert words(source, V8, 'Selected legal', 'Basis text') == ({'Selected legal'} if admitted else set())


@pytest.mark.parametrize('numbers,admitted', [((1, 2, 3), True), ((1, 2, 1), False), ((1, 2, 4), False)])
def test_v8_notes_split_across_two_heading_depths_need_continuous_numbering(numbers, admitted):
    a, b, c = numbers
    source = v7_source(f'<h3>Note {a} – Organization</h3>' + P('Org text.') + f'<h3>Note {b} – Debt</h3>'
        + P('Debt text.') + f'<h4>Note {c} – Legal proceedings</h4>' + P('Selected legal.'))
    assert words(source, V8, 'Selected legal', 'Debt text') == (
        {'Selected legal', 'Debt text'} if admitted else set())


def test_v8_notes_across_three_heading_depths_stay_poisoned():
    source = v7_source('<h3>Note 1 – Organization</h3>' + P('Org text.') + '<h4>Note 2 – Debt</h4>'
        + P('Debt text.') + '<h5>Note 3 – Legal proceedings</h5>' + P('Selected legal.'))
    assert words(source, V8, 'Selected legal', 'Debt text') == set()


def test_v8_statements_after_admitted_legal_note_stay_rejected():
    source = v7_source('<p>Note 20 – Legal Matters</p>' + P('Selected legal.')
        + '<h3>Report of Independent Registered Public Accounting Firm</h3>' + P('Auditor opinion.')
        + '<h3>Consolidated Balance Sheets</h3>' + P('Statement line.'))
    assert words(source, V8, 'Selected legal', 'Auditor opinion', 'Statement line') == {'Selected legal'}


def test_v8_lettered_line_over_120_bytes_stays_a_boundary():
    source = v7_source('<p>Note 13 – Commitments and Contingencies</p>' + _lettered('ab')
        + '<p>(c) ' + 'Product Warranties And Guarantees ' * 4 + '</p>' + P('After long label.'))
    assert words(source, V8, 'TextB', 'After long label') == {'TextB'}



# --- report-notes-scope.v8 (#1169, kept by v9): a contents-led 10-Q MD&A region ---
V8 = POLICY


def _contents(rows):
    cells = ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in row) + '</tr>' for row in rows)
    return f'<h3>TABLE OF CONTENTS</h3><table>{cells}</table>'


_CONTENTS_ROWS = [
    ('Part I – Financial information', 'Page'),
    ('Item 1.', 'Financial Statements', ''),
    ('', 'Consolidated statements of income (unaudited)', '40'),
    ('', 'Note 1 – Litigation', '45'),
    ('Item 2.', 'Management’s Discussion and Analysis of Financial Condition and Results of Operations.'),
    ('', 'Consolidated Financial Highlights', '3'),
    ('', 'Liquidity Risk Management', '20'),
    ('Item 3.', 'Quantitative and Qualitative Disclosures About Market Risk.', '60'),
    ('Item 4.', 'Controls and Procedures', '60'),
    ('Part II – Other information',),
    ('Item 1.', 'Legal Proceedings.', '60'),
    ('Item 6.', 'Exhibits.', '61'),
]
_MDNA = ('<h3>Consolidated financial highlights (unaudited)</h3>' + P('Quarterly net revenue rose 12% from a year earlier.')
         + '<h3>Liquidity</h3>' + P('Liquidity remained strong in the quarter.'))
_STATEMENTS = ('<h3>Consolidated statements of income (unaudited)</h3>' + P('Statement line items.')
               + '<h3>Notes to consolidated financial statements (unaudited)</h3><p>Note 1 – Litigation</p>'
               + P('Litigation note text.'))
_ITEMS = ('<h1>Item 3. Quantitative and Qualitative Disclosures About Market Risk.</h1>' + P('Market risk text.')
          + '<h1>Item 4. Controls and Procedures.</h1>' + P('Controls text.')
          + '<h1>Part II – Other Information</h1><h2>Item 1. Legal Proceedings.</h2>' + P('Legal proceedings text.')
          + '<h2>Item 6. Exhibits.</h2>' + P('Exhibit list text.'))


def contents_quarter(*, rows=None, before='<h3>Acme Corp.</h3>', mdna=_MDNA, statements=_STATEMENTS, items=_ITEMS,
                     form='10-Q'):
    """A 10-Q laid out like the #1148 issuer's: contents table, then MD&A under the cover path, no Part I headings."""
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    html = ('<h1>FORM 10-Q</h1>' + _contents(_CONTENTS_ROWS if rows is None else rows) + before + mdna
            + statements + items)
    source = _filing(form, '0000999001-26-000002', 2, html)
    chunks = chunk_sec_structural_document_v3(document=source.document,
        source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)
    return SimpleNamespace(**{**vars(source), 'chunks': chunks})


def scoped_text(source, policy):
    from stock_mates.research.report_notes_scope import note_scoped_chunks
    from stock_mates.research.report_planner_led import _topic_chunks_from_window
    legacy = {c.chunk_id for c in _topic_chunks_from_window((source,))}
    return ' '.join(c.body for c in note_scoped_chunks(source, legacy, policy=policy))


MDNA_WORDS = ('Quarterly net revenue rose', 'Liquidity remained strong')
OTHER_WORDS = ('Statement line items', 'Exhibit list text')


@pytest.mark.parametrize('form', ['10-Q', '10-Q/A'])
def test_v8_admits_contents_led_mdna(form):
    source = contents_quarter(form=form)
    text = scoped_text(source, V8)
    assert all(w in text for w in MDNA_WORDS)
    # Statements and exhibits stay out; Items 3-4 and Part II Item 1 stay in (v9: the legal note is admitted).
    assert not any(w in text for w in OTHER_WORDS)
    for word in ('Market risk text', 'Controls text', 'Legal proceedings text', 'Litigation note text'):
        assert word in text


def _drop(rows, *firsts):
    return [r for r in rows if r[0] not in firsts]


@pytest.mark.parametrize('case', [
    'no_mdna_row', 'no_part_one_row', 'no_item_one_row', 'no_caption', 'body_part_one', 'body_item_two',
    'first_body_part_two', 'first_body_item_five', 'unclosed', 'path_escape', 'note_marker', 'contents_inside',
    'text_before_opener', 'caption_mismatch', 'annual'])
def test_v8_contents_led_region_fails_closed(case):
    from stock_mates.research.report_notes_scope import contents_led_mdna_blocks
    rows = list(_CONTENTS_ROWS)
    kwargs = {}
    if case == 'no_mdna_row':
        rows[4] = ('Item 2.', 'Other matters')
    elif case == 'no_part_one_row':
        rows = rows[1:]
    elif case == 'no_item_one_row':
        rows = [r for i, r in enumerate(rows) if i != 1]
    elif case == 'no_caption':
        rows = [r for i, r in enumerate(rows) if i not in {5, 6}]
    elif case == 'body_part_one':
        kwargs['before'] = '<h3>Acme Corp.</h3><h1>Part I – Financial Information</h1>'
    elif case == 'body_item_two':
        kwargs['before'] = '<h1>Item 2. Management’s Discussion and Analysis</h1>'
    elif case == 'first_body_part_two':
        kwargs['items'] = '<h1>Part II – Other Information</h1><h2>Item 6. Exhibits.</h2>' + P('Exhibit list text.')
    elif case == 'first_body_item_five':
        kwargs['items'] = '<h1>Item 5. Other Information.</h1>' + P('Other text.')
    elif case == 'unclosed':
        kwargs['statements'] = ''
    elif case == 'path_escape':
        # The opener nests under the registrant heading; a sibling of that heading leaves its parent.
        kwargs['mdna'] = ('<h4>Consolidated financial highlights (unaudited)</h4>' + P('Quarterly net revenue rose.')
                          + '<h3>Supplementary schedules</h3>' + P('Schedule text.'))
    elif case == 'note_marker':
        kwargs['mdna'] = _MDNA + '<p>Note 2 – Fair value measurement</p>' + P('Fair value text.')
    elif case == 'contents_inside':
        kwargs['mdna'] = _MDNA + _contents([('Item 1.', 'Financial Statements')])
    elif case == 'text_before_opener':
        kwargs['before'] = '<h3>Acme Corp.</h3>' + P('Forward-looking statements boilerplate.')
    elif case == 'caption_mismatch':
        kwargs['before'] = '<h3>Glossary</h3>' + P('Glossary text.')
        kwargs['mdna'] = '<h3>Executive overview</h3>' + P('Quarterly net revenue rose 12% from a year earlier.')
    source = contents_quarter(form='10-K' if case == 'annual' else '10-Q', rows=rows, **kwargs)
    assert contents_led_mdna_blocks(source) == set()


def test_v8_region_closes_early_at_a_statement_naming_heading():
    """Known recall limit: an MD&A heading naming a statement closes the region (fail closed, recall only)."""
    mdna = (_MDNA + '<h3>Consolidated Balance Sheets Analysis</h3>' + P('Balance sheet analysis text.'))
    text = scoped_text(contents_quarter(mdna=mdna), V8)
    assert all(w in text for w in MDNA_WORDS) and 'Balance sheet analysis text' not in text


def test_v8_figure_rows_cover_the_contents_led_region_capped_in_order():
    from stock_mates.research.report_planner_led import quarterly_figure_ids, figure_row_ids
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY
    mdna = ('<h3>Consolidated financial highlights (unaudited)</h3>'
            + ''.join(P(f'Segment {n} revenue rose {n}% in the quarter.') for n in range(1, 11)))
    source = contents_quarter(mdna=mdna)
    eligible_ids = {c.chunk_id for c in source.chunks}
    bodies = {c.chunk_id: c.body for c in source.chunks}
    order = [c.chunk_id for c in source.chunks]
    ids = quarterly_figure_ids(source, eligible_ids, scope_policy=V8)
    assert len(ids) == 8 and ids == sorted(ids, key=order.index)
    assert all('Segment' in bodies[k] for k in ids) and 'Segment 1 revenue' in bodies[ids[0]]
    # The unmarked default gives empty rows on this layout.
    assert quarterly_figure_ids(source, eligible_ids, scope_policy=None) == quarterly_figure_ids(source, eligible_ids) == []
    assert figure_row_ids((source,), eligible_ids, POOL_PRIORITY_POLICY, scope_policy=V8)[:8] == ids


def test_v8_pool_figure_rows_replay_from_sources():
    from stock_mates.research.report_planner_led import build_candidate_pool, POOL_PRIORITY_POLICY
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    annual = _filing('10-K', '0000999001-26-000001', 1, _HEAD + P('Annual anchor.'))
    mdna = ('<h3>Consolidated financial highlights (unaudited)</h3>'
            + ''.join(P(f'Segment {n} revenue rose {n}% in the quarter.') for n in range(1, 4)))
    quarter = contents_quarter(mdna=mdna)
    sources = (annual, quarter)
    for policy in (V8,):
        pool = build_candidate_pool(sources=sources, cutoff=CUTOFF, rankings={}, retain_inputs=True,
                                    report_scope_policy=policy, priority_policy=POOL_PRIORITY_POLICY, byte_limit=655360)
        inputs, *_ = replay_pool_inputs(sources, cutoff=CUTOFF, rankings={}, report_scope_policy=policy, priority_policy=POOL_PRIORITY_POLICY)
        assert inputs == pool['inputs']
        segment = [r for r in pool['expanded'] if 'Segment' in r['body']]
        assert len(segment) == 3


def test_v8_product_run_records_v8_and_its_receipt_verifies(tmp_path):
    from datetime import datetime, timezone
    from pathlib import Path
    from tests.test_report_pool_direct_product import product_fixture
    from tests.test_report_planner_led_runtime import prepared
    from stock_mates.research.report_planner_led_runtime import ProductPlannerLedReports
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    from stock_mates.research.report_notes_scope import contents_led_mdna_blocks
    annual, _, _ = prepared()
    mdna = ('<h3>Consolidated financial highlights (unaudited)</h3>'
            + ''.join(P(f'Segment {n} revenue rose {n}% in the quarter.') for n in range(1, 4)))
    quarter = contents_quarter(mdna=mdna)
    region = contents_led_mdna_blocks(quarter)
    assert region
    engine, factory, build, directory, client = product_fixture(tmp_path, source=(annual, quarter))
    try:
        producer = ProductPlannerLedReports(session_factory=factory, client=client,
            receipt_directory=directory, repository_root=Path(__file__).resolve().parents[1], build_id=build,
            report_section_policy='report-section-writer.adaptive.v2', configuration=pool_configuration())
        receipt = producer.generate('AAPL', clock=lambda: datetime(2026, 10, 9, tzinfo=timezone.utc))
        record = receipt.record
        assert record['report_scope_policy'] == V8
        assert verify_planner_receipt(receipt) == receipt
        inputs = {r['chunk_id'] for r in record['pool_inputs']}
        region_chunks = {c.chunk_id for c in quarter.chunks
                         if c.body_source_spans and all(s.block_id in region for s in c.body_source_spans)}
        assert region_chunks & inputs  # the figure rows reached the pool and replay
    finally:
        engine.dispose()


@pytest.mark.parametrize('title', ['Acme Corp. Consolidated statements of income',
                                   'Acme Bancorp, Inc. and Subsidiaries Consolidated Balance Sheets (Unaudited)',
                                   'Acme Corp. – Consolidated Balance Sheets', 'Acme Corp. — Consolidated Balance Sheets',
                                   'Acme Corp.: Consolidated Balance Sheets', 'Acme Corp. | Consolidated Balance Sheets',
                                   'Bank of the Acme Consolidated Balance Sheets',
                                   'Acme Corp. and subsidiaries Consolidated Balance Sheets',
                                   'Acme Corp. and its Subsidiaries Consolidated Balance Sheets'])
@pytest.mark.parametrize('tag', ['p', 'td'])
def test_v8_region_closes_at_a_name_prefixed_statement_title(tag, title):
    """A statement title printed after the registrant name, as a paragraph or cell, closes the region."""
    block = f'<p>{title}</p>' if tag == 'p' else f'<table><tr><td>{title}</td></tr></table>'
    text = scoped_text(contents_quarter(mdna=_MDNA + block + P('Unlabelled statement line items.')), V8)
    assert all(w in text for w in MDNA_WORDS) and 'Unlabelled statement line items' not in text


def test_v8_prose_ending_in_a_statement_name_stays_inside_the_region():
    mdna = (_MDNA + P('The exposure is reflected in investment securities on the Consolidated balance sheets.')
            + '<table><tr><td>Selected balance sheet data (period-end)</td></tr></table>'
            + '<p>Effects on financial statements</p>' + P('Later MD&A analysis text.'))
    assert 'Later MD&A analysis text' in scoped_text(contents_quarter(mdna=mdna), V8)


def test_v8_top_level_opener_admits_nothing():
    from stock_mates.research.report_notes_scope import contents_led_mdna_blocks
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    # No cover heading: the contents title and the opener are both top-level headings.
    html = (_contents(_CONTENTS_ROWS) + '<h3>Consolidated financial highlights (unaudited)</h3>'
            + P('Quarterly net revenue rose.') + _STATEMENTS + _ITEMS)
    source = _filing('10-Q', '0000999001-26-000002', 2, html)
    source = SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)})
    opener = next(b for b in source.document.blocks if (b.content or '').startswith('Consolidated financial'))
    assert len(opener.heading_path) == 1
    assert contents_led_mdna_blocks(source) == set()


# --- report-notes-scope.v9 (#1215): a contents-table "Item 6." cell never hides an admitted note ---


def _chunk_paths(source, word):
    sections = {s.section_id: s.heading_path for s in source.document.sections}
    return [tuple(sections[c.section_id]) for c in source.chunks if word in c.body]


def test_v9_contents_item_six_admits_the_litigation_note_with_its_heading_path():
    source = contents_quarter(before='<h3>Acme Corp.</h3>' + P('Forward-looking statements boilerplate.'))
    text = scoped_text(source, V8)
    assert 'Litigation note text' in text
    assert all(p[-1].startswith('Notes to consolidated financial statements')
               for p in _chunk_paths(source, 'Litigation note text'))
    # Front matter and statements under the contents-set Item 6 stay prohibited; body exhibits too.
    assert not any(w in text for w in ('Forward-looking statements boilerplate', 'Statement line items',
                                       'Exhibit list text'))


@pytest.mark.parametrize('case', ['body_item_six_note', 'unselected_note', 'running_contents_title',
                                  'running_contents_title_then_sibling', 'index_to_exhibits'])
def test_v9_guards_keep_exhibits_and_other_blocks_prohibited(case):
    """Regression guards (they pass on v8 too): only a contents-set Item 6 relaxes, and only for admitted notes."""
    statements, items, out = _STATEMENTS, _ITEMS, 'Guarded text'
    if case == 'body_item_six_note':
        items = _ITEMS + '<p>Note 9 – Litigation</p>' + P('Guarded text.')
    elif case == 'unselected_note':
        statements = _STATEMENTS + '<p>Note 2 – Fair value measurement</p>' + P('Guarded text.')
    elif case == 'running_contents_title':
        items = (_ITEMS.split('<h2>Item 6.')[0] + '<h2>Table of Contents</h2><h3>Item 6. Exhibits.</h3>'
                 + '<p>Note 9 – Litigation</p>' + P('Guarded text.'))
    elif case == 'running_contents_title_then_sibling':
        # After the body starts, a running contents title prints an Item 6 cell; a sibling heading then leaves that path.
        items = (_ITEMS.split('<h2>Item 6.')[0] + _contents([('Item 6.', 'Exhibits.', '61')])
                 + '<h3>Other matters</h3><p>Note 9 – Litigation</p>' + P('Guarded text.'))
    elif case == 'index_to_exhibits':
        statements = _STATEMENTS + '<h3>Index to Exhibits</h3>' + P('Guarded text.')
    text = scoped_text(contents_quarter(statements=statements, items=items), V8)
    assert out not in text


# The #1148 issuer's retained layout, anonymised: cover headings nest everything up to Item 3; the contents table
# ends at Part II Item 6; registrant lines precede each statement; notes are paragraphs under one notes heading with
# page numbers between them; the litigation note sits mid-sequence before an unselected segments note.
_COVER = '<h1>UNITED STATES</h1><h2>FORM 10-Q</h2><h3>Quarterly report pursuant to Section 13 or 15(d)</h3>'
_REPLAY_ROWS = [('Part I – Financial information',), ('Item 1.', 'Financial Statements', ''),
                ('', 'Consolidated statements of income (unaudited)', '90'),
                ('Item 2.', 'Management’s Discussion and Analysis of Financial Condition and Results of Operations.'),
                ('', 'Consolidated Financial Highlights', '3'), ('Item 3.', 'Market Risk.', '200'),
                ('Item 4.', 'Controls and Procedures.', '200'), ('Part II – Other information',),
                ('Item 1.', 'Legal Proceedings.', '201'), ('Item 1A.', 'Risk Factors.', '201'),
                ('Item 5.', 'Other Information.', '202'), ('Item 6.', 'Exhibits.', '203')]


_REPLAY_NOTES = [('1', 'Basis of presentation', 'Basis text.'), ('2', 'Fair value measurement', 'Fair value text.'),
                 ('3', 'Litigation', 'Replay litigation text.'),
                 ('4', 'Business segments & Corporate', 'Segment detail text.')]


def replay_quarter(notes=_REPLAY_NOTES, exhibits='Exhibit list text.'):
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    body = ''.join(f'<p>{90 + int(n)}</p><p>Note {n} – {title}</p>'
                   + ('<p>Contingencies</p>' if title == 'Litigation' else '')
                   + (text if text.startswith('<') else P(text)) for n, title, text in notes)
    html = (_COVER + '<h4>TABLE OF CONTENTS</h4>' + _contents(_REPLAY_ROWS).removeprefix('<h3>TABLE OF CONTENTS</h3>')
            + '<h4>Acme Corp.</h4><h4>Consolidated financial highlights (unaudited)</h4>' + P('Quarterly highlights.')
            + '<h4>Acme Corp.</h4><h4>Consolidated statements of income (unaudited)</h4>' + P('Statement line items.')
            + '<h4>NOTES TO CONSOLIDATED FINANCIAL STATEMENTS (unaudited)</h4>' + body
            + '<h4>Report of Independent Registered Public Accounting Firm</h4>' + P('Review report text.')
            + '<h2>Item 3. Quantitative and Qualitative Disclosures About Market Risk.</h2>' + P('Market risk text.')
            + '<h1>Part II – Other Information</h1><h2>Item 1. Legal Proceedings.</h2>' + P('Legal proceedings text.')
            + '<h2>Item 6. Exhibits.</h2>' + P(exhibits))
    source = _filing('10-Q', '0000999001-26-000002', 2, html)
    chunks = chunk_sec_structural_document_v3(document=source.document,
        source_policy=source.snapshot.source_policy, max_body_utf8_bytes=160)
    return SimpleNamespace(**{**vars(source), 'chunks': chunks})


def test_v9_replays_the_retained_contents_table_layout():
    source = replay_quarter()
    text = scoped_text(source, V8)
    assert 'Replay litigation text' in text
    assert all(p[-1].startswith('NOTES TO CONSOLIDATED') for p in _chunk_paths(source, 'Replay litigation text'))
    # v12 (#1262): notes 1-4 form a run, so the untitled-family notes are default notes inside the deferred Item 6.
    for word in ('Basis text', 'Fair value text', 'Segment detail text'):
        assert word in text
    for word in ('Statement line items', 'Review report text', 'Exhibit list text'):
        assert word not in text
    for word in ('Market risk text', 'Legal proceedings text'):
        assert word in text


# --- report-pool-priority.v7 (#1215): an admitted legal or contingencies note is a legal area row ---


def _pool_and_coverage(quarter):
    from stock_mates.research.report_planner_led import (build_candidate_pool, coverage_area_classes,
                                                         POOL_PRIORITY_POLICY, _window)
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    annual = _filing('10-K', '0000999001-26-000001', 1, _HEAD + P('Annual anchor.'))
    sources = (annual, quarter)
    pool = build_candidate_pool(sources=sources, cutoff=CUTOFF, rankings={}, retain_inputs=True,
                                report_scope_policy=V8, priority_policy=POOL_PRIORITY_POLICY, byte_limit=655360)
    inputs, *_ = replay_pool_inputs(sources, cutoff=CUTOFF, rankings={}, report_scope_policy=V8, priority_policy=POOL_PRIORITY_POLICY)
    assert inputs == pool['inputs']
    body = {c.chunk_id: c.body for s in sources for c in s.chunks}
    classes = coverage_area_classes(_window(sources, CUTOFF, V8)[0], note_window=sources, report_scope_policy=V8)
    pooled = ' '.join(r['body'] for r in pool['expanded'] if not r['foundation'] and not r['topic_ranks'])
    legal = ' '.join(body[k] for k, area in classes.items() if area == 'legal')
    return pooled, legal


def test_pool_v7_admitted_litigation_note_reaches_the_pool_as_legal_coverage():
    pooled, legal = _pool_and_coverage(replay_quarter())
    assert 'Replay litigation text' in pooled and 'Replay litigation text' in legal
    # Part II Item 1 stays a legal coverage row.
    assert 'Legal proceedings text' in legal


@pytest.mark.parametrize('title', ['Commitments and contingencies', 'Contingencies', 'Legal proceedings'])
def test_pool_v7_contingencies_and_legal_families_are_legal_rows(title):
    notes = [*_REPLAY_NOTES[:2], ('3', title, 'Replay litigation text.'), _REPLAY_NOTES[3]]
    pooled, legal = _pool_and_coverage(replay_quarter(notes))
    assert 'Replay litigation text' in pooled and 'Replay litigation text' in legal


@pytest.mark.parametrize('title', ['Debt', 'Commitments', 'Segment information', 'Fair value measurement'])
def test_pool_v7_guards_non_legal_notes_and_exhibits(title):
    """Admitted debt, commitments-only, segment and (v12) default notes never become legal rows, even when their
    text names litigation. The body Item 6 exhibit text is never eligible, so that half guards scope, not the label."""
    notes = [*_REPLAY_NOTES[:2], ('3', title, 'Guarded lawsuit text in a court.'), _REPLAY_NOTES[3]]
    quarter = replay_quarter(notes, exhibits='Exhibit lawsuit settlement agreement with a court.')
    # Every guard is admitted note text (v12: the fair value note is a default note in the 1-4 run), so only the
    # legal label keeps them out.
    assert 'Guarded lawsuit text' in scoped_text(quarter, V8)
    pooled, legal = _pool_and_coverage(quarter)
    for word in ('Guarded lawsuit text', 'Exhibit lawsuit'):
        assert word not in legal
        # Pool priority v12 (#1243): an admitted debt note reaches the pool as a debt row, never as a legal row.
        assert (word in pooled) is (title == 'Debt' and word == 'Guarded lawsuit text')


def test_pool_v7_legal_note_rows_are_capped_at_eight_in_document_order():
    from stock_mates.research.report_planner_led import area_row_kinds, _topic_chunks_from_window
    from stock_mates.research.report_notes_scope import legal_note_chunk_ids
    lines = ''.join(P(f'Lawsuit number {n} is pending in a court.') for n in range(1, 12))
    notes = [*_REPLAY_NOTES[:2], ('3', 'Contingencies', lines), _REPLAY_NOTES[3]]
    quarter = replay_quarter(notes)
    eligible = {c.chunk_id for c in _topic_chunks_from_window((quarter,), report_scope_policy=V8)}
    order = [c.chunk_id for c in quarter.chunks]
    texts = {c.chunk_id: c.body for c in quarter.chunks}
    assert len(legal_note_chunk_ids(quarter) & eligible) > 8
    legal = [k for k, v in area_row_kinds((quarter,), eligible, V8).items() if v == 'legal_note']
    assert len(legal) == 8 and legal == sorted(legal, key=order.index)
    assert 'Lawsuit number 1 ' in texts[legal[0]] and not any('Lawsuit number 11' in texts[k] for k in legal)


# --- report-notes-scope.v10 (#1242): composed debt and segment note titles ---

V10_DEBT_TITLES = [
    'INDEBTEDNESS', 'Long-Term Debt and Short-Term Borrowings', 'Borrowings and Indebtedness', 'LONG-TERM BORROWINGS',
    'SHORT-TERM BORROWINGS', 'Short-term borrowings', 'Debt and Credit Facilities', 'Debt Facilities',
    'DEBT AND BORROWING ARRANGEMENTS', 'Notes Payable and Long-Term Debt', 'Notes payable and other borrowings',
    'Short-term Borrowings and Long-term Debt', 'Short-Term Borrowings and Borrowing Arrangements',
    'Long-term and Short-term Debt',
    # Kept from v9: the prefixed finance-lease forms.
    'Long-Term Debt and Finance Leases', 'Short-term debt and finance leases', 'Debt and Finance Leases']
V10_SEGMENT_TITLES = [
    'Segment and Geographic Information', 'SEGMENT AND GEOGRAPHICAL INFORMATION',
    'Business Segments and Geographic Information', 'Segment Information and Geographic Data',
    'SEGMENT INFORMATION AND GEOGRAPHIC DATA', 'Segments of business and geographic areas',
    'Information about Segments and Geographic Areas', 'SEGMENT DATA', 'Business segment data',
    'Operating and Reporting Segments']
# Unrelated or mixed titles stay out: debt securities held, loans as assets, other families, mixed segment titles.
V10_EXCLUDED_TITLES = [
    'Indemnification', 'Investments in Debt Securities', 'Subordinated Debt Securities', 'Loans', 'Customer Loans',
    'Loan Portfolio', 'Financing Receivables', 'Allowance for Credit Losses', 'Credit Commitments',
    'Securities Financing Activities', 'Supplier Finance Programs', 'Financing Arrangements',
    'Homebuilding Senior Notes and Other Debts Payable', 'Segment Information and Major Customers',
    'Segments and Disaggregated Revenue', 'Segment and Other Information', 'Concentration of Risk and Segment Data',
    'Business segments & Corporate', 'Geographic Information']


def _v10_source(marker, form='10-K'):
    # The next note uses the marker's own block kind: mixed heading and paragraph notes form nested groups.
    tag = marker[1:3] if marker.startswith('<h') else 'p'
    return v7_source(marker + P('Selected v10.') + f'<{tag}>Note 15 – Related Party Transactions</{tag}>' + P('Excluded related.'),
                     form=form, head=_HEAD if form == '10-K' else _QUARTER_HEAD)


@pytest.mark.parametrize('marker', ['<p>Note 14 - INDEBTEDNESS</p>', '<h3>NOTE 14 - INDEBTEDNESS</h3>',
                                    '<p>14. Indebtedness</p>', '<h3>14. Indebtedness</h3>'])
def test_v10_indebtedness_note_is_admitted(marker):
    assert words(_v10_source(marker), POLICY, 'Selected v10', 'Excluded related') == {'Selected v10'}


@pytest.mark.parametrize('form', ['10-K', '10-Q'])
def test_v10_segment_and_geographical_information_note_is_admitted(form):
    source = _v10_source('<h4>NOTE 14 - SEGMENT AND GEOGRAPHICAL INFORMATION</h4>', form=form)
    assert words(source, POLICY, 'Selected v10', 'Excluded related') == {'Selected v10'}


@pytest.mark.parametrize('title', ['Segments of business and geographic areas', 'Segment Information'])
def test_v10_em_dash_segment_titles_are_admitted(title):
    # The em dash (U+2014) was never the cause: "Segment Information" is admitted under v9 too.
    source = _v10_source(f'<p>Note 9 — {title}</p>', form='10-Q')
    assert words(source, POLICY, 'Selected v10', 'Excluded related') == {'Selected v10'}


@pytest.mark.parametrize('title', V10_DEBT_TITLES + V10_SEGMENT_TITLES)
def test_v10_composed_debt_and_segment_titles_are_admitted(title):
    assert words(_v10_source(f'<p>Note 14 – {title}</p>'), POLICY, 'Selected v10', 'Excluded related') == {'Selected v10'}


@pytest.mark.parametrize('title', V10_EXCLUDED_TITLES)
def test_v10_unrelated_and_mixed_titles_stay_excluded(title):
    assert words(_v10_source(f'<p>Note 14 – {title}</p>'), POLICY, 'Selected v10', 'Excluded related') == set()


def test_v10_numbered_sibling_after_a_new_title_stays_excluded():
    # Outside a statement region a newly selected title seeds numbered-title recognition; the sibling stays a boundary.
    source = v7_source('<h3>Supplementary information</h3><p>Note 14 – Indebtedness</p>' + P('Selected v10.')
                       + '<p>15. Indemnification</p>' + P('Excluded sibling.'),
                       head='<h2>Item 1. Business</h2>' + P('Core business.') + '<h2>Item 16. Other Information</h2>')
    assert words(source, POLICY, 'Selected v10', 'Excluded sibling') == {'Selected v10'}


@pytest.mark.parametrize('punctuation', ['.', ''])
def test_v10_indebtedness_sentence_in_item_7_text_keeps_legacy_scope(punctuation):
    source = _filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 7. Management Discussion</h2>'
        f'<p>Note 11 – Indebtedness was refinanced during the year{punctuation}</p>'
        '<p>Ordinary management discussion remains eligible.</p>')
    assert eligible(source) == eligible(source, None)


# --- report-notes-scope.v11 (#1250): per-share, equity, repurchase and acquisition titles; capital subsections ---

V11_PER_SHARE_TITLES = [
    'Earnings Per Share', 'Net Income Per Share', 'Earnings Per Common Share', 'Earnings per share',
    'NET INCOME (LOSS) PER SHARE', 'Net Income Per Common Share', 'EARNINGS (LOSS) PER SHARE', 'NET LOSS PER SHARE',
    'Net Income per Common and Common Equivalent Share', 'Profit per share', 'Basic and Diluted Net Loss Per Share',
    'Net Earnings Per Share', 'Loss per share']
V11_EQUITY_TITLES = ['Stockholders’ Equity', 'STOCKHOLDERS’ EQUITY', 'Shareholders’ Equity', "Shareholders' Equity",
                     "STOCKHOLDERS' EQUITY", 'Shareholders’ equity']
V11_REPURCHASE_TITLES = ['STOCK REPURCHASE PROGRAM', 'Share Repurchases', 'Common Stock Repurchase Program',
                         'Share Repurchase Programs', 'Stock Repurchases']
V11_ACQUISITION_TITLES = [
    'Acquisitions', 'Acquisition', 'ACQUISITIONS AND DIVESTITURES', 'Acquisitions and divestitures',
    'BUSINESS COMBINATIONS', 'BUSINESS COMBINATION', 'Business Acquisition', 'Business acquisitions',
    'Business Acquisitions and Divestitures', 'Acquisitions and Dispositions', 'Acquisitions & Divestitures',
    'Business Combinations and Divestitures']
# Fail closed: a bare "Equity" (Q1), "Dividends" (Q2), mixed titles, other families and broken extraction stay out.
V11_EXCLUDED_TITLES = [
    'Equity', 'EQUITY', 'Equity (continued)', 'Dividends', 'Equity Method Investments',
    'Equity Method Investments and Variable Interest Entities', 'Equity-Based Compensation', 'Share-Based Compensation',
    'Equity Award Plans', 'Equity Incentive Plans', 'Investments in Equity Securities', 'Equity Investments',
    'Changes in Equity', 'Supplemental Equity and Comprehensive Income Information',
    'Equity and Noncontrolling Interests', 'Common Stock and Stockholders’ Equity', 'Capital Stock',
    'Capital Stock and Net Income Per Share', 'Earnings Per Share - Acme plc Shareholders', 'Acquisition of Acme',
    'Acquisitions & Discontinued Operations', 'Business Combinations and Asset Acquisitions',
    'Acquisitions, Goodwill, and Other Intangible Assets', 'Goodwill and Acquired Intangible Assets',
    'Acquired Intangible Assets', 'Deferred Policy Acquisition Costs', 'Gain on Business Divestitures', 'Divestitures',
    'E ARNINGS PER COMMON SHARE OR UNIT', 'Acquisitions and Disposition s', 'Stock Repurchase Program and Dividends',
    'Earnings Per Share and Dividends']
V11_TITLES = V11_PER_SHARE_TITLES + V11_EQUITY_TITLES + V11_REPURCHASE_TITLES + V11_ACQUISITION_TITLES


@pytest.mark.parametrize('title', ['Earnings Per Share', 'Stockholders’ Equity', 'Stock Repurchase Program',
                                   'Acquisitions and Divestitures'])
@pytest.mark.parametrize('form', ['10-K', '10-Q'])
@pytest.mark.parametrize('shape', ['<p>Note 14 - {}</p>', '<h3>NOTE 14 – {}</h3>', '<p>14. {}</p>', '<h3>14. {}</h3>'])
def test_v11_each_family_is_admitted_in_every_marker_form(shape, form, title):
    source = _v10_source(shape.format(title), form=form)
    assert words(source, POLICY, 'Selected v10', 'Excluded related') == {'Selected v10'}


@pytest.mark.parametrize('title', V11_TITLES)
def test_v11_per_share_equity_repurchase_and_acquisition_titles_are_admitted(title):
    assert words(_v10_source(f'<p>Note 14 – {title}</p>'), POLICY, 'Selected v10', 'Excluded related') == {'Selected v10'}


@pytest.mark.parametrize('title', V11_EXCLUDED_TITLES)
def test_v11_bare_mixed_and_other_titles_stay_excluded(title):
    assert words(_v10_source(f'<p>Note 14 – {title}</p>'), POLICY, 'Selected v10', 'Excluded related') == set()


def test_v11_new_families_are_neither_legal_nor_debt_rows():
    from stock_mates.research.report_notes_scope import _debt_family, _family, _legal_family
    assert all(_family(t) and not _legal_family(t) and not _debt_family(t) for t in V11_TITLES)


def test_v11_numbered_sibling_after_a_new_title_stays_excluded():
    source = v7_source('<h3>Supplementary information</h3><p>Note 14 – Earnings Per Share</p>' + P('Selected v11.')
                       + '<p>15. Indemnification</p>' + P('Excluded sibling.'),
                       head='<h2>Item 1. Business</h2>' + P('Core business.') + '<h2>Item 16. Other Information</h2>')
    assert words(source, POLICY, 'Selected v11', 'Excluded sibling') == {'Selected v11'}


_CAPITALS = {'A': 'Notes', 'B': 'Revolving Credit Facility', 'C': 'Lines of Credit', 'D': 'Warehouse Funding Facilities',
             'E': 'Other Facilities'}


def _capital_note(items, title='Indebtedness', wrap='{}) {}'):
    body = ''.join(f'<p>{wrap.format(x, _CAPITALS[x])}</p>' + P(f'Cap{x} disclosure.') if x.isupper()
                   else f'<p>({x}) {_TITLES[x]}</p>' + P(f'Low{x}{n} disclosure.')
                   for n, x in items)
    return v7_source(f'<p>Note 12 – {title}</p>' + body + '<p>Note 13 – Related Party Transactions</p>'
                     + P('Excluded related.'))


def _items(spec):
    # 'A:ab B:ab' -> [(0, 'A'), (0, 'a'), (0, 'b'), (1, 'B'), (1, 'a'), (1, 'b')]
    out = []
    for n, group in enumerate(spec.split()):
        head, _, lows = group.partition(':')
        out += [(n, head)] + [(n, x) for x in lows]
    return out


CAP_NAMES = ('CapA', 'CapB', 'CapC', 'CapD', 'Excluded related')


@pytest.mark.parametrize('wrap', ['{}) {}', '({}) {}'])
def test_v11_capital_subsections_in_order_stay_inside_a_selected_note(wrap):
    source = _capital_note(_items('A B C D'), wrap=wrap)
    assert words(source, POLICY, *CAP_NAMES) == {'CapA', 'CapB', 'CapC', 'CapD'}


def test_v11_lowercase_subsections_restart_under_each_capital():
    source = _capital_note(_items('A:abc B:abc C'))
    names = ('CapB', 'CapC', 'Lowc0', 'Lowc1', 'Excluded related')
    assert words(source, POLICY, *names) == {'CapB', 'CapC', 'Lowc0', 'Lowc1'}


@pytest.mark.parametrize('spec,expected', [
    ('C D', set()),                     # a lone "C)" is Roman-like: it ends the note
    ('A C D', {'CapA'}),                 # a skipped letter stays a boundary
    ('B A C', {'CapB', 'CapA'}),         # "B)" is unconsumed but neutral, "A)" is consumed, "C)" (expected B) ends it
    ('A B D', {'CapA', 'CapB'}),         # "D)" after "B)" is a boundary
])
def test_v11_capital_subsections_need_strict_order_from_a(spec, expected):
    assert words(_capital_note(_items(spec)), POLICY, *CAP_NAMES) == expected


def test_v11_an_in_order_capital_restarts_the_lowercase_run():
    # Deliberate v11 change: "(c)" after "(a) (b) A)" is no longer next (the run restarted at "(a)"), and as a
    # Roman-like label it ends the note. v10 consumed it. No retained filing prints this sequence.
    source = _capital_note([(0, 'a'), (0, 'b'), (0, 'A'), (0, 'c')])
    assert words(source, POLICY, 'Lowb0', 'CapA', 'Lowc0', 'Excluded related') == {'Lowb0', 'CapA'}


def test_v11_capital_line_over_120_bytes_stays_a_boundary():
    long_title = 'Lines of Credit ' + 'and Other Facilities ' * 6
    source = v7_source('<p>Note 12 – Indebtedness</p><p>A) Notes</p>' + P('CapA disclosure.') + '<p>B) Revolving</p>'
                       + P('CapB disclosure.') + f'<p>C) {long_title.strip()}</p>' + P('CapC disclosure.'))
    assert words(source, POLICY, 'CapA', 'CapB', 'CapC') == {'CapA', 'CapB'}


def test_v11_numbered_sibling_after_capital_subsections_stays_a_boundary():
    source = v7_source('<p>Note 12 – Indebtedness</p><p>A) Notes</p>' + P('CapA disclosure.')
                       + '<p>B) Revolving Credit Facility</p>' + P('CapB disclosure.')
                       + '<p>Note 13 – Related Party Transactions</p>' + P('Excluded related.'))
    assert words(source, POLICY, 'CapA', 'CapB', 'Excluded related') == {'CapA', 'CapB'}


def test_v11_capital_subsections_inside_an_unselected_note_admit_nothing():
    source = _capital_note(_items('A B C D'), title='Related Party Transactions')
    assert words(source, POLICY, *CAP_NAMES) == set()


_ROMAN_NOTE_LINE = '(i) Net carrying value disclosed as current portion of long-term debt on the balance sheet.'


def _footnote_note(line, title='Indebtedness'):
    return v7_source(f'<p>Note 12 – {title}</p><p>A) Notes</p>' + P('CapA disclosure.') + f'<p>{line}</p>'
                     + P('After footnote.') + '<p>B) Revolving Credit Facility</p>' + P('CapB disclosure.')
                     + '<p>C) Lines of Credit</p>' + P('CapC disclosure.')
                     + '<p>Note 13 – Related Party Transactions</p>' + P('Excluded related.'))


FOOT_NAMES = ('CapA', 'After footnote', 'CapB', 'CapC', 'Excluded related')


@pytest.mark.parametrize('line', [_ROMAN_NOTE_LINE, '(iv) Amounts are net of unamortized debt issuance costs;',
                                  '(x) Includes the current portion of the notes due within one year:'])
def test_v11_roman_footnote_sentence_keeps_a_selected_note_open(line):
    assert words(_footnote_note(line), POLICY, *FOOT_NAMES) == {'CapA', 'After footnote', 'CapB', 'CapC'}


@pytest.mark.parametrize('line', [
    '(i) Leases',                                            # a title, not a sentence
    '(ii) Revolving credit',                                 # under three lowercase words
    '(xi) Net carrying value disclosed as current portion of long-term debt.',  # beyond (x)
    '(I) Net carrying value disclosed as current portion of long-term debt.',   # uppercase Roman
])
def test_v11_roman_titles_and_other_numerals_stay_boundaries(line):
    assert words(_footnote_note(line), POLICY, *FOOT_NAMES) == {'CapA'}


def test_v11_roman_footnote_inside_an_unselected_note_admits_nothing():
    assert words(_footnote_note(_ROMAN_NOTE_LINE, title='Related Party Transactions'), POLICY, *FOOT_NAMES) == set()


def test_v11_roman_footnote_follows_the_paren_numbered_titles_guard():
    # A filing that numbers its notes "(N) Title" keeps every footnote-shaped line a boundary, Roman ones included.
    guard = '<p>(1) Organization</p>' + P('Org.') + '<p>(2) Basis of Presentation</p>' + P('Basis.') + '<p>(3) Leases</p>'
    source = v7_source(guard + P('Leases.') + '<p>Note 12 – Indebtedness</p>' + P('Debt body.') + f'<p>{_ROMAN_NOTE_LINE}</p>'
                       + P('After footnote.'))
    assert words(source, POLICY, 'Debt body', 'After footnote') == {'Debt body'}


# --- report-notes-scope.v12 (#1262, kept by v13): default-eligible numbered notes ---------------------------------------------

_NOTES_TITLE = '<h3>Notes to Consolidated Financial Statements</h3>'
_QUARTER_NOTES_TITLE = '<h3>Notes to Condensed Consolidated Financial Statements (Unaudited)</h3>'
V12_TITLES = {1: 'Organization and Basis of Presentation', 2: 'Income Taxes', 3: 'Leases', 4: 'Inventories',
              5: 'Fair Value Measurements', 6: 'Revenue', 7: 'Subsequent Events'}


def _v12_notes(markers, *, form='10-K', notes_title=True, head=None, tail=''):
    """Notes in document order; `markers` is [(marker text, body word)]. One paragraph per note body."""
    if head is None:
        head = _HEAD if form == '10-K' else _QUARTER_HEAD
    title = (_NOTES_TITLE if form == '10-K' else _QUARTER_NOTES_TITLE) if notes_title else ''
    body = ''.join(f'{m if m.startswith("<") else f"<p>{m}</p>"}' + P(f'{w}.') for m, w in markers)
    return v7_source(title + body + tail, form=form, head=head)


def _run(numbers, shape='Note {n} – {t}'):
    return [(shape.format(n=n, t=V12_TITLES[n]), f'Body{n}') for n in numbers]


NAMES = tuple(f'Body{n}' for n in range(1, 8))


def test_v12_is_the_only_notes_scope_version():
    from stock_mates.research.report_notes_scope import POLICY as current, validate_scope_policy
    from stock_mates.research.report_coverage import SCOPE_POLICY
    assert current == SCOPE_POLICY == POLICY == 'report-notes-scope.v16'
    for old in ('report-notes-scope.v15', 'report-notes-scope.v14', 'report-notes-scope.v13', 'report-notes-scope.v11', 'report-notes-scope.v10'):
        with pytest.raises(ValueError, match='report_scope_policy_invalid'):
            validate_scope_policy(old)


@pytest.mark.parametrize('form', ['10-K', '10-Q'])
@pytest.mark.parametrize('shape', ['Note {n} – {t}', 'NOTE {n}. {t}', 'Note {n}: {t}', '<h3>Note {n} - {t}</h3>'])
def test_v12_explicit_numbered_notes_are_eligible_whatever_their_title(shape, form):
    source = _v12_notes(_run([1, 2, 3, 4], shape), form=form)
    assert words(source, POLICY, *NAMES) == {'Body1', 'Body2', 'Body3', 'Body4'}


@pytest.mark.parametrize('form', ['10-K', '10-Q'])
@pytest.mark.parametrize('shape', ['{n}. {t}', '{n}) {t}', '<h3>{n}. {t}</h3>'])
def test_v12_bare_numbered_notes_under_a_notes_title_are_eligible(shape, form):
    source = _v12_notes(_run([1, 2, 3], shape), form=form)
    assert words(source, POLICY, *NAMES) == {'Body1', 'Body2', 'Body3'}


def test_v12_bare_numbers_without_a_notes_title_admit_only_v11_families():
    # Under an Item 8 heading alone a bare "N. Title" is not a default note; a v11 family title still is.
    source = _v12_notes([('1. Organization', 'Body1'), ('2. Leases', 'Body2'), ('3. Debt', 'Body3')], notes_title=False)
    assert words(source, POLICY, *NAMES) == {'Body3'}


@pytest.mark.parametrize('numbers,expected', [
    ([1, 2], set()),                                  # under three notes
    ([2, 3, 4], set()),                               # no note 1
    ([1, 2, 3, 5, 6, 7], {'Body1', 'Body2', 'Body3'}),  # a gap ends the run; 5 cannot start one
])
def test_v12_run_rule(numbers, expected):
    assert words(_v12_notes(_run(numbers)), POLICY, *NAMES) == expected


def test_v12_trailing_numbered_list_after_the_notes_admits_nothing():
    # Retained shape: notes 1..N then "2. Exhibits". The repeated "2" makes v11's group invalid, so nothing is admitted.
    source = _v12_notes(_run([1, 2, 3]) + [('2. Exhibits', 'Body7')])
    assert words(source, POLICY, *NAMES) == set()


def test_v12_run_may_start_at_two_after_an_untitled_note_one():
    first = 'Note 1 – The accompanying statements are unaudited and should be read with the annual report.'
    source = _v12_notes([(first, 'Body1')] + _run([2, 3, 4]))
    assert words(source, POLICY, *NAMES) == {'Body2', 'Body3', 'Body4'}


def test_v12_a_bare_invalid_note_one_still_invalidates_its_group():
    # "1. A. Nature of operations" is not v11's untitled explicit Note 1, so v11 marks the whole group invalid.
    source = _v12_notes([('1. A. Nature of operations', 'Body1')] + _run([2, 3, 4], '{n}. {t}'))
    assert words(source, POLICY, *NAMES) == set()


def test_v12_start_at_two_needs_the_invalid_one_directly_before():
    source = _v12_notes(_run([2, 3, 4]))
    assert words(source, POLICY, *NAMES) == set()


def test_v12_title_checks_skip_one_note_but_keep_the_run():
    long_title = ' '.join(['Supplemental'] * 17)
    source = _v12_notes(_run([1]) + [(f'Note 2 – {long_title}', 'Body2')] + _run([3, 4]))
    assert words(source, POLICY, *NAMES) == {'Body1', 'Body3', 'Body4'}


@pytest.mark.parametrize('title', ['Describes the leases below', 'See accompanying information'])
def test_v12_reference_verb_titles_are_not_default_notes(title):
    source = _v12_notes(_run([1]) + [(f'Note 2 – {title}', 'Body2')] + _run([3, 4]))
    assert 'Body2' not in words(source, POLICY, *NAMES)


def test_v12_interior_lines_of_a_default_note_parse_as_in_a_selected_note():
    interior = ('<p>(a) Purchase Commitments</p>' + P('Low a.') + '<p>(b) Other Commitments</p>' + P('Low b.')
                + '<p>A) Operating Leases</p>' + P('Cap A.')
                + '<p>(1) Amounts are net of sublease income received during the period.</p>' + P('After footnote.'))
    source = _v12_notes(_run([1, 2]) + [('Note 3 – Leases', 'Body3')], tail=interior + '<p>Note 4 – Inventories</p>' + P('Body4.'))
    assert words(source, POLICY, 'Body3', 'Low a', 'Low b', 'Cap A', 'After footnote', 'Body4') == {
        'Body3', 'Low a', 'Low b', 'Cap A', 'After footnote', 'Body4'}


def test_v12_numbered_mdna_after_the_notes_is_never_a_note():
    # Retained 10-Q shape: notes 1..N, then "2. Management's Discussion ..." under the same parent. The "2" makes the
    # v11 group invalid, so the notes and the MD&A text both stay out (fail closed).
    mdna = '<p>2. Management’s Discussion and Analysis of Financial Condition and Results of Operations</p>' + P('Mdna text.')
    source = _v12_notes(_run([1, 2, 3]), form='10-Q', tail=mdna)
    assert words(source, POLICY, *NAMES, 'Mdna text') == set()


def test_v12_exhibit_lists_under_item_15_stay_out():
    exhibits = ('<h2>Item 15. Exhibits and Financial Statement Schedules</h2>'
                '<p>1. Financial Statements</p>' + P('Statement list.') + '<p>2. Financial Statement Schedules</p>'
                + P('Schedule text.') + '<p>3. Exhibits</p>' + P('Exhibit text.'))
    source = _v12_notes(_run([1, 2, 3]), tail=exhibits)
    assert words(source, POLICY, *NAMES, 'Statement list', 'Schedule text', 'Exhibit text') == {'Body1', 'Body2', 'Body3'}


def test_v12_notes_printed_under_item_15_stay_prohibited():
    head = '<h2>Item 1. Business</h2>' + P('Core business.') + '<h2>Item 15. Exhibits and Financial Statement Schedules</h2>'
    source = _v12_notes(_run([1, 2, 3]), head=head)
    assert words(source, POLICY, *NAMES, 'Core business') == {'Core business'}


def test_v12_contents_entries_and_cross_references_admit_nothing():
    contents = '<h3>Table of Contents</h3>' + ''.join(f'<p>Note {n} – {V12_TITLES[n]}</p>' for n in (1, 2, 3)) + P('Navigation.')
    source = v7_source(contents + '<h2>Item 7. Management Discussion</h2><p>Note 3 describes our leases.</p>'
                       + P('Ordinary discussion.'))
    assert words(source, POLICY, 'Navigation', 'Ordinary discussion') == {'Ordinary discussion'}


def test_v12_v11_family_notes_outside_a_run_stay_admitted():
    # Union: a selected-family note keeps its v11 admission even where the default run rule fails.
    source = _v12_notes([('Note 11 – Indebtedness', 'Body1'), ('Note 13 – Leases', 'Body2')])
    assert words(source, POLICY, *NAMES) == {'Body1'}


def test_v12_default_notes_are_neither_legal_nor_debt_rows():
    from stock_mates.research.report_notes_scope import debt_note_chunk_ids, legal_note_chunk_ids
    source = _v12_notes(_run([1, 2, 3]) + [('Note 4 – Commitments and Contingencies', 'Legal4'), ('Note 5 – Debt', 'Debt5')])
    by_id = {c.chunk_id: c.body for c in source.chunks}
    legal = ' '.join(by_id[k] for k in legal_note_chunk_ids(source))
    debt = ' '.join(by_id[k] for k in debt_note_chunk_ids(source))
    assert 'Legal4' in legal and 'Debt5' in debt
    assert not any(f'Body{n}' in legal + debt for n in (1, 2, 3))
    assert words(source, POLICY, *NAMES, 'Legal4', 'Debt5') == {'Body1', 'Body2', 'Body3', 'Legal4', 'Debt5'}


def test_v12_union_keeps_every_v11_block_whatever_the_default_pass_says(monkeypatch):
    # Pin the union itself: even a default pass that admits nothing cannot take a v11 block away.
    from stock_mates.research import report_notes_scope as ns
    source = _v12_notes([('Note 11 – Indebtedness', 'Body1'), ('Note 13 – Leases', 'Body2')])
    v11 = ns._note_pass(source, admit_notes=True, default=False)[0]
    assert any(v is True for v in v11.values())
    original = ns._note_pass
    monkeypatch.setattr(ns, '_note_pass', lambda src, *, admit_notes, default: (
        ({k: None for k in v11}, set(), set()) if default else original(src, admit_notes=admit_notes, default=False)))
    states = ns._note_states(source, admit_notes=True, policy=POLICY)[0]
    assert states == v11


def test_v12_default_pass_admits_what_v11_does_not():
    from stock_mates.research import report_notes_scope as ns
    source = _v12_notes(_run([1, 2, 3]))
    v11 = ns._note_pass(source, admit_notes=True, default=False)[0]
    v12 = ns._note_states(source, admit_notes=True, policy=POLICY)[0]
    assert not any(v is True for v in v11.values())
    assert sum(v is True for v in v12.values()) > 0


def _seeded(seed=True):
    # Item 16 is not a financial region and there is no notes title, so bare numbers need a seeded region: an explicit
    # family-titled note under the same parent.
    head = '<h2>Item 1. Business</h2>' + P('Core business.') + '<h2>Item 16. Other Information</h2>'
    first = '<p>Note 1 – Commitments and Contingencies</p>' if seed else '<p>Note 1 – Related Party Transactions</p>'
    return v7_source('<h3>Supplementary information</h3>' + first + P('Seed body.')
                     + ''.join(f'<p>{n}. {V12_TITLES[n]}</p>' + P(f'Body{n}.') for n in (2, 3, 4)), head=head)


def test_v12_bare_markers_in_a_seeded_region_are_default_notes():
    assert words(_seeded(True), POLICY, 'Seed body', *NAMES) == {'Seed body', 'Body2', 'Body3', 'Body4'}


def test_v12_bare_markers_outside_a_notes_title_or_seeded_region_are_not():
    # The explicit Note 1 is itself a default note in the 1-4 run; the unseeded bare markers are not.
    assert words(_seeded(False), POLICY, 'Seed body', *NAMES) == {'Seed body'}


@pytest.mark.parametrize('title', ['Consolidated Balance Sheets', 'Notes to Consolidated Financial Statements',
                                   'Consolidated Statements of Cash Flows'])
def test_v12_statement_and_notes_titles_are_not_default_notes(title):
    source = _v12_notes(_run([1]) + [(f'Note 2 – {title}', 'Body2')] + _run([3, 4]))
    found = words(source, POLICY, *NAMES)
    assert 'Body2' not in found and {'Body1'} <= found


def test_v12_paragraph_auditor_report_after_the_last_default_note_ends_it():
    report = '<p>Report of Independent Registered Public Accounting Firm</p>' + P('Review report text.')
    source = _v12_notes(_run([1, 2, 3]), tail=report)
    assert words(source, POLICY, *NAMES, 'Review report text') == {'Body1', 'Body2', 'Body3'}


def _counted_note_passes(monkeypatch):
    # #844: _running_headers runs once at the top of every _note_pass, so it counts the passes actually computed.
    from stock_mates.research import report_notes_scope as scope
    calls = []
    real = scope._running_headers
    monkeypatch.setattr(scope, '_PASSES', {}, raising=False)
    monkeypatch.setattr(scope, '_running_headers', lambda *a: calls.append(1) or real(*a))
    return scope, calls


def test_note_pass_is_computed_once_per_frozen_document_and_mode(monkeypatch):
    scope, calls = _counted_note_passes(monkeypatch)
    source = note_source()
    first = scope._note_states_and_markers(source, admit_notes=True, policy=POLICY)
    assert len(calls) == 2  # the v11 pass and the default pass
    for _ in range(3):
        assert scope._note_states_and_markers(source, admit_notes=True, policy=POLICY) == first
    assert len(calls) == 2
    scope._note_states_and_markers(source, admit_notes=False, policy=POLICY)
    assert len(calls) == 4  # admit_notes is part of the key


def test_note_pass_results_are_fresh_copies(monkeypatch):
    scope, _calls = _counted_note_passes(monkeypatch)
    source = note_source()
    states, legal, debt, markers, prohibited = scope._note_pass(source, admit_notes=True, default=False)
    expected = (dict(states), set(legal), set(debt), dict(markers), set(prohibited))
    states.clear(); legal.add('mutated'); debt.add('mutated'); markers.clear(); prohibited.add('mutated')
    assert scope._note_pass(source, admit_notes=True, default=False) == expected


def test_note_pass_recomputes_for_another_document_and_never_caches_a_mutable_one(monkeypatch):
    scope, calls = _counted_note_passes(monkeypatch)
    source = note_source()
    scope._note_pass(source, admit_notes=True, default=False)
    scope._note_pass(note_source(), admit_notes=True, default=False)  # equal content, another document object
    assert len(calls) == 2
    loose = SimpleNamespace(**{**vars(source), 'document': SimpleNamespace(**dict(source.document))})
    scope._note_pass(loose, admit_notes=True, default=False)
    scope._note_pass(loose, admit_notes=True, default=False)
    assert len(calls) == 4  # a document that is not a frozen model is computed every time


def test_note_pass_never_caches_a_frozen_copy_holding_a_list(monkeypatch):
    # #844 review: model_copy(update=...) stores a list unvalidated; mutating it later must not leave a stale pass.
    scope, calls = _counted_note_passes(monkeypatch)
    source = note_source()
    listed = source.document.model_copy(update={'blocks': list(source.document.blocks)})
    loose = SimpleNamespace(**{**vars(source), 'document': listed})
    scope._note_pass(loose, admit_notes=True, default=False)
    scope._note_pass(loose, admit_notes=True, default=False)
    assert len(calls) == 2


# --- report-notes-scope.v14 (#1464): a title-text fault never poisons its group; word-based legal family ---


def _legal_words(source):
    from stock_mates.research.report_notes_scope import legal_note_chunk_ids
    return ' '.join(c.body for c in source.chunks if c.chunk_id in legal_note_chunk_ids(source))


def test_v14_in_sequence_title_fault_leaves_only_its_own_note_unselected():
    # An issuer suffix ("Acme Inc.") is sentence punctuation to the title check; before v14 it poisoned every note.
    source = v7_source('<p>Note 1 – Organization</p>' + P('Org text.') + '<p>Note 2 – Debt</p>' + P('Debt text.')
        + '<p>Note 3 – Earnings Per Share Attributable to Acme Inc. Common Shareholders</p>' + P('Share text.')
        + '<p>Note 4 – Legal proceedings</p>' + P('Selected legal.'))
    assert words(source, POLICY, 'Selected legal', 'Debt text', 'Share text') == {'Selected legal', 'Debt text'}


def test_v14_title_fault_keeps_a_default_run_going():
    # Notes 1-5 under a notes title: note 3's faulty title neither joins the run nor breaks it.
    source = _v12_notes(_run([1, 2]) + [('Note 3 – Amounts Due to Acme Inc. Affiliates', 'Body3')] + _run([4, 5]))
    assert words(source, POLICY, *NAMES) == {'Body1', 'Body2', 'Body4', 'Body5'}


def test_v14_behaviour_change_an_in_sequence_sentence_title_no_longer_invalidates_its_group():
    # Before v14 a sentence title in sequence ("Note 3. Revenue is recognised ...") invalidated every note of its
    # group; v14 leaves only that note unselected (it admits nothing itself) and keeps its siblings. Out-of-sequence
    # and bare faulty markers still poison the group (next test).
    source = v7_source('<p>Note 1 – Organization</p>' + P('Org text.') + '<p>Note 2 – Debt</p>' + P('Debt text.')
        + '<p>Note 3 – Revenue is recognised when control transfers.</p>' + P('Sentence text.')
        + '<p>Note 4 – Legal proceedings</p>' + P('Selected legal.'))
    assert words(source, POLICY, 'Selected legal', 'Debt text', 'Sentence text') == {'Selected legal', 'Debt text'}


@pytest.mark.parametrize('bad', [
    'Note 2 – Revenue is recognised when control transfers.',  # out of sequence: 2 after 3
    '3. Earnings attributable to Acme Inc. holders',             # in sequence, but bare: not explicit
])
def test_v14_out_of_sequence_or_bare_faulty_marker_still_poisons(bad):
    source = v7_source('<p>Note 1 – Organization</p>' + P('Org text.') + '<p>Note 2 – Debt</p>' + P('Debt text.')
        + f'<p>{bad}</p>' + P('Bad text.') + '<p>Note 4 – Legal proceedings</p>' + P('Selected legal.'))
    assert words(source, POLICY, 'Selected legal', 'Debt text', 'Bad text') == set()


def test_v14_an_over_long_in_sequence_note_line_admits_nothing_and_keeps_its_siblings():
    # A "Note 3 – ..." line over the 256-byte title bound (a body sentence opening with a note label) is a title fault:
    # it admits nothing itself, and the group's other notes stay admitted.
    long_line = 'Note 3 – The company ' + 'reviews its estimates every period and records adjustments ' * 5
    assert len(long_line.encode()) > 256
    source = v7_source('<p>Note 1 – Organization</p>' + P('Org text.') + '<p>Note 2 – Debt</p>' + P('Debt text.')
        + f'<p>{long_line}</p>' + P('Long text.') + '<p>Note 4 – Legal proceedings</p>' + P('Selected legal.'))
    assert words(source, POLICY, 'Selected legal', 'Debt text', 'Long text') == {'Selected legal', 'Debt text'}


@pytest.mark.parametrize('title,legal', [
    ('Contingencies and Certain Commitments', True),
    ('Commitments, Contingent Liabilities, and Guarantees', True),
    ('Commitments, Guarantees, Product Warranties, and Other Loss Contingencies', True),
    ('Contingency', True),
    ('Commitments', False),
    ('Contingent Consideration', False),
    ('Income Tax Contingencies', False),
    ('Non-income Tax Contingencies', True),
    ('Commitments, Contingencies and Contingent Consideration', True),
    ('Leases', False),
])
def test_v14_legal_family_is_any_title_naming_contingencies(title, legal):
    source = v7_source('<p>Note 1 – Organization</p>' + P('Org text.') + f'<p>Note 2 – {title}</p>'
        + P('Plaintiffs filed a lawsuit in court.') + '<p>Note 3 – Leases</p>' + P('Lease text.'))
    assert ('Plaintiffs filed' in _legal_words(source)) is legal
    assert 'Lease text' not in _legal_words(source)
