"""#1608 (narrow E′, writer-claim-withholding.v6): a claim sentence that prints a bare "$" amount copied from a notes
passage governed by the notes section's scale caption, whose row has no ``scale``, is withheld (rule N7). Nothing is
converted, no scale is granted and the report is not refused.

The notes caption is a fact the shared presentation reader reads from the sealed document: the caption-only line after
a "Notes to ... financial statements" title and before note 1, within a fixed window of heading or paragraph lines and
with no table between. The region runs to the next Item title; a repeated notes title (a running header) inside one Item
starts no new region. It is issuer-independent: no names, only document structure.

Synthetic filings in the inline-XBRL shape of tests/test_report_notes_scale.py; invented values only."""
import json

import pytest

from tests.synthetic_money import AMT_100, AMT_1_000, AMT_1_5, AMT_25, AMT_2_345
from tests.test_report_notes_scale import chunk_with, fig, note, quarter

CAPTION = '(in thousands, except share and per share data)'
DATES = '<p>September 30, 2026 and December 31, 2025</p><p>(unaudited)</p>'
UNTAGGED = 'The notes bear interest at a price of ' + AMT_25 + ' per ' + AMT_1_000 + ' of principal.'
NOTE1 = note(1, 'Basis of Presentation', 'The interim statements follow the annual policies and are unaudited.')


def notes(before=DATES + f'<p>{CAPTION}</p>', *paragraphs, after=''):
    """The notes section of a 10-Q: lines before note 1, then notes 1 to 3."""
    return (before + NOTE1 + note(2, 'Debt', *(paragraphs or (UNTAGGED,)))
            + after + note(3, 'Commitments', 'There were no new commitments in the period.'))


def filing(notes_html, **kwargs):
    """A 10-Q chunked small enough that each note is its own passage, as in real filings."""
    return quarter(notes_html=notes_html, size=120, **kwargs)


def caption_of(source, phrase):
    from stock_mates.research.report_presentation_context import notes_caption
    chunk = chunk_with(source, phrase)
    found = notes_caption(source.document, chunk.body_source_spans[0].block_id)
    return None if found is None else found['caption']


def row(source, phrase, alias='P1'):
    from stock_mates.research.report_planner_led import candidate_row
    return {**candidate_row(chunk_with(source, phrase), source, amendments=[], topic_ranks={}, foundation=False),
            'id': alias}


# --- the reader: facts only ------------------------------------------------------------------------------------------

def test_a_caption_after_the_notes_title_and_date_lines_governs_the_notes():
    source = filing(notes())
    assert caption_of(source, 'bear interest') == CAPTION
    assert caption_of(source, 'no new commitments') == CAPTION


def test_the_reader_returns_the_caption_line_and_the_region_bounds():
    from stock_mates.research.report_presentation_context import notes_caption
    source = filing(notes())
    found = notes_caption(source.document, chunk_with(source, 'bear interest').body_source_spans[0].block_id)
    order = {b.block_id: i for i, b in enumerate(source.document.blocks)}
    assert set(found) == {'caption', 'caption_block_id', 'notes_block_id', 'end_block_id'}
    assert order[found['notes_block_id']] < order[found['caption_block_id']] < order[found['end_block_id']]
    assert source.document.blocks[order[found['end_block_id']]].content.startswith('Item 2')


def test_a_caption_on_the_notes_title_line_itself_counts():
    assert caption_of(filing(notes('')), 'bear interest') is None  # the default title carries no caption
    from tests.test_report_notes_scale import HEADER, statements
    from tests.test_report_section_map import chunked
    from tests.test_report_source_first import _filing
    body = (HEADER + '<h2>PART I. FINANCIAL INFORMATION</h2><h3>Item 1. Financial Statements</h3>' + statements()
            + f'<h4>Notes to Condensed Financial Statements {CAPTION}</h4>' + notes('')
            + '<h3>Item 2. Management Discussion and Analysis</h3><p>Revenue rose on demand.</p>')
    assert caption_of(chunked(_filing('10-Q', '0000999001-26-000002', 2, body), 120), 'bear interest') == CAPTION


def test_missing_caption_gives_nothing():
    assert caption_of(filing(notes(DATES)), 'bear interest') is None


def test_a_caption_past_the_window_of_intervening_lines_gives_nothing():
    lines = ''.join(f'<p>Line {n} of the preamble text.</p>' for n in range(6))
    assert caption_of(filing(notes(lines + f'<p>{CAPTION}</p>')), 'bear interest') is None


def test_a_table_before_the_caption_gives_nothing():
    table = '<table><tr><td>Segment</td><td>Region</td></tr></table>'
    assert caption_of(filing(notes(table + f'<p>{CAPTION}</p>')), 'bear interest') is None


def test_a_caption_inside_a_note_is_not_a_section_caption():
    source = filing(notes(DATES, UNTAGGED, f'{CAPTION}'))
    assert caption_of(source, 'bear interest') is None
    assert caption_of(source, 'no new commitments') is None


def test_a_caption_naming_two_scale_words_gives_nothing():
    two = '(in thousands, except debt amounts in millions)'
    assert caption_of(filing(notes(DATES + f'<p>{two}</p>')), 'bear interest') is None


def test_mdna_after_the_next_item_title_is_outside_the_region():
    source = filing(notes(), mdna='Interest was paid at ' + AMT_25 + ' per note in the quarter.')
    assert caption_of(source, 'Interest was paid') is None


def test_a_running_notes_header_inside_the_item_starts_no_new_region():
    header = '<p>Notes to Condensed Financial Statements</p>'
    source = filing(notes(DATES + f'<p>{CAPTION}</p>', UNTAGGED, after=header + '<p>(unaudited)</p>'))
    assert caption_of(source, 'no new commitments') == CAPTION


# --- the pool row: a hidden fact; the writer's input is unchanged -----------------------------------------------------

def test_the_row_carries_the_caption_hidden_from_the_writer():
    from stock_mates.research.report_planner_led import writer_row
    with_caption = row(filing(notes()), 'bear interest')
    without = row(filing(notes(DATES)), 'bear interest')
    assert with_caption['notes_caption'] == CAPTION and 'notes_caption' not in without
    lean = writer_row({**with_caption, 'topics': [], 'role': 'unreviewed', 'latest_for_topics': []})
    assert lean == writer_row({**without, 'topics': [], 'role': 'unreviewed', 'latest_for_topics': []})


def test_the_caption_survives_factoring():
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    r = row(filing(notes()), 'bear interest')
    assert expand_candidates(factor_candidates([r]))[0]['notes_caption'] == CAPTION


def test_a_conflicting_local_caption_keeps_its_own_scale_and_is_not_withheld():
    from stock_mates.research.report_claim_checks import notes_scale_findings
    local = '(in millions)'
    r = row(filing(notes(DATES + f'<p>{CAPTION}</p>', local, 'Debt was ' + AMT_2_345 + ' at the period end.')),
            'Debt was')
    assert r['scale'] == local and r['notes_caption'] == CAPTION
    assert notes_scale_findings('Debt was ' + AMT_2_345 + ' at the period end. [P1]', [r]) == []


# --- the check: N7 ---------------------------------------------------------------------------------------------------

def _row(body, *, caption=CAPTION, scale=None):
    r = {'id': 'P1', 'body': body, 'context': ''}
    if caption:
        r['notes_caption'] = caption
    if scale:
        r['scale'] = scale
    return r


MIXED = ('Debt was $' + fig('2,345') + ' at the period end. The notes bear interest at a price of ' + AMT_25
         + ' per ' + AMT_1_000 + ' of principal, and fees were ' + AMT_1_5 + ' per share.')
MIXED_TEXT = MIXED.replace('$' + fig('2,345'), AMT_2_345)


@pytest.mark.parametrize('claim', [
    'The notes were priced at ' + AMT_25 + ' per ' + AMT_1_000 + ' of principal. [P1]',   # literal denomination
    'Debt was ' + AMT_2_345 + ' at the period end. [P1]',                                   # tagged amount, bare
])
def test_a_bare_copy_from_a_caption_governed_row_without_scale_is_withheld(claim):
    from stock_mates.research.report_claim_checks import notes_scale_findings
    found = notes_scale_findings(claim, [_row(MIXED_TEXT)])
    assert found and {f['rule'] for f in found} == {'N7'}
    assert found[0]['reason'] == 'bare_amount_under_notes_scale_caption'


@pytest.mark.parametrize('claim', [
    'Fees were ' + AMT_1_5 + ' per share. [P1]',                     # per-share
    'Fees were ' + AMT_1_5 + ' per unit. [P1]',                      # per-unit
    'Debt was ' + AMT_2_345 + ' thousand at the period end. [P1]',  # prints a scale word: not bare
    'Debt was ' + AMT_2_345 + ' million at the period end. [P1]',   # a wrong word is #1612, never converted here
    'Debt was ' + AMT_100 + ' at the period end. [P1]',             # not copied from the passage: N3's job
    'Debt rose 12% at the period end. [P1]',                         # no amount
])
def test_amounts_that_are_not_bare_copies_are_left_alone(claim):
    from stock_mates.research.report_claim_checks import notes_scale_findings
    assert notes_scale_findings(claim, [_row(MIXED_TEXT)]) == []


def test_missing_caption_or_a_row_scale_leaves_the_claim_alone():
    from stock_mates.research.report_claim_checks import notes_scale_findings
    claim = 'Debt was ' + AMT_2_345 + ' at the period end. [P1]'
    assert notes_scale_findings(claim, [_row(MIXED_TEXT, caption=None)]) == []
    assert notes_scale_findings(claim, [_row(MIXED_TEXT, scale='(in thousands)')]) == []


def test_only_a_governed_row_that_holds_the_amount_counts():
    from stock_mates.research.report_claim_checks import notes_scale_findings
    claim = 'Debt was ' + AMT_2_345 + ' at the period end. [P1] [P2]'
    governed = {**_row('Fees were stable.'), 'id': 'P1'}
    other = {**_row(MIXED_TEXT, caption=None), 'id': 'P2'}
    assert notes_scale_findings(claim, [governed, other]) == []


# --- end to end through the writer parse: withheld, never reworded, never refused ------------------------------------

def _package(body):
    from stock_mates.research.report_planner_led import factor_candidates
    return {'passages': factor_candidates([{**_row(body), 'chunk_id': 'native'}]),
            'gaps': [], 'omissions': [], 'limitations': [], 'unreviewed_sections': []}


def _parse(text):
    from tests.section_writer import output, parse
    return parse(output(text), context={'needs': [{'id': 'T1'}]}, package=_package(MIXED_TEXT),
                 allow_withholding=True)


def test_the_policy_is_v6():
    from stock_mates.research.report_planner_led_writer import WITHHOLDING_POLICY
    assert WITHHOLDING_POLICY == 'writer-claim-withholding.v6'


def test_a_bare_copy_is_withheld_whole_and_the_report_is_kept():
    text = 'The notes were priced at ' + AMT_25 + ' per ' + AMT_1_000 + ' of principal. [P1]'
    result = _parse(text)
    assert result['claims'] == []
    [item] = result['withholding']['items']
    assert item['text'] == text and item['violations'][0]['rule'] == 'N7'
    assert result['withholding']['policy'] == 'writer-claim-withholding.v6'


def test_only_the_failing_sentence_is_dropped_and_nothing_is_reworded():
    kept = 'Fees were ' + AMT_1_5 + ' per share.'
    dropped = 'Debt was ' + AMT_2_345 + ' at the period end.'
    result = _parse(f'{kept} {dropped} [P1]')
    assert [c['text'] for c in result['claims']] == [f'{kept} [P1]']
    assert result['withholding']['items'][0]['text'] == f'{dropped} [P1]'
    assert json.dumps(result).count('not disclosed') == 0


def test_an_extension_adding_a_bare_copy_reverts_instead_of_withholding():
    from types import SimpleNamespace
    from stock_mates.research.report_pool_direct_writer import _extension_valid
    old = dict(text='Fees were ' + AMT_1_5 + ' per share. [P1]', citation_ids=['P1'])
    clean = SimpleNamespace(text='Fees were ' + AMT_1_5 + ' per share. The fees were paid in cash. [P1]',
                            citation_ids=['P1'])
    bare = SimpleNamespace(text='Fees were ' + AMT_1_5 + ' per share. Debt was ' + AMT_2_345
                           + ' at the period end. [P1]', citation_ids=['P1'])
    package = _package(MIXED_TEXT)
    assert _extension_valid(old, clean, package) is True
    assert _extension_valid(old, bare, package) is False


# --- the repair path (#1608 fix): an N7-only item never reaches the model's patch, on either route, nor the cap ------

N7_CLAIM = 'Debt was ' + AMT_2_345 + ' at the period end. [P1]'
N3_CLAIM = 'There are 999 customers. [P1]'
CLEAN_CLAIM = 'Fees were ' + AMT_1_5 + ' per share. [P1]'
UNCITED_CLAIM = 'Fees were stable. [P2]'


def _draft(*texts):
    from tests.section_writer import output
    value = json.loads(output())
    claim = value['claims'][0]
    value['claims'] = [{**claim, 'text': t, 'citation_ids': [c for c in ('P1', 'P2') if f'[{c}]' in t]} for t in texts]
    return json.dumps(value)


def _repair_args():
    from tests.section_writer import section
    from stock_mates.research.report_pool_direct_writer import NUMERIC_REPAIR_POLICY
    return {**section(), 'context': {'needs': [{'id': 'T1'}]}, 'package': _package(MIXED_TEXT),
            'repair_policy': NUMERIC_REPAIR_POLICY}


def _patch(initial, *items):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    return parse_pool_writer(json.dumps({'items': [dict(kind='claim', ordinal=o, text=t, citation_ids=['P1'] if t else [])
                                                   for o, t in items]}),
                             **_repair_args(), initial_response=initial, allow_withholding=True)


def test_n7_only_items_stay_out_of_the_cap_so_the_draft_needs_no_repair():
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    initial = _draft(*[N7_CLAIM] * 4, CLEAN_CLAIM)     # four withheld items, over the cap of three
    result = parse_pool_writer(initial, **_repair_args(), allow_withholding=True)
    assert [c['text'] for c in result['claims']] == [CLEAN_CLAIM]
    assert [{v['rule'] for v in i['violations']} for i in result['withholding']['items']] == [{'N7'}] * 4


def test_numeric_route_sends_the_other_items_and_withholds_the_n7_item_deterministically():
    from stock_mates.research.report_pool_direct_writer import (
        numeric_patch_route, numeric_repair_items, parse_pool_writer,
    )
    initial = _draft(N7_CLAIM, *[N3_CLAIM] * 4)        # four N3 items: over the cap, as before
    with pytest.raises(ValueError, match='writer_numeric_invalid'):
        parse_pool_writer(initial, **_repair_args(), allow_withholding=True)
    assert numeric_patch_route('writer_numeric_invalid', initial_response=initial, **_repair_args())
    items = numeric_repair_items(initial, **_repair_args())['items']
    assert [i['ordinal'] for i in items] == [2, 3, 4, 5]
    assert AMT_2_345 not in json.dumps(items)
    # The patch fixes the N3 items; an answer for the N7 item is unrequested, ignored and recorded.
    result = _patch(initial, (1, CLEAN_CLAIM), *[(n, CLEAN_CLAIM) for n in (2, 3, 4, 5)])
    assert [c['text'] for c in result['claims']] == [CLEAN_CLAIM] * 4
    [held] = result['withholding']['items']
    assert held['ordinal'] == 1 and held['text'] == N7_CLAIM and [v['rule'] for v in held['violations']] == ['N7']
    assert result['withholding']['repair_ignored'] == [dict(kind='claim', ordinal=1, reason='repair_item_unrequested')]


def test_citation_route_sends_only_the_citation_item_and_withholds_the_n7_item():
    from stock_mates.research.report_pool_direct_writer import (
        numeric_patch_route, numeric_repair_items, parse_pool_writer,
    )
    initial = _draft(N7_CLAIM, UNCITED_CLAIM, CLEAN_CLAIM)
    with pytest.raises(ValueError, match='writer_citation_invalid'):
        parse_pool_writer(initial, **_repair_args(), allow_withholding=True)
    assert numeric_patch_route('writer_citation_invalid', initial_response=initial, **_repair_args())
    items = numeric_repair_items(initial, **_repair_args())['items']
    assert [(i['ordinal'], i['violations'][0]['rule']) for i in items] == [(2, 'citation')]
    assert AMT_2_345 not in json.dumps(items)
    result = _patch(initial, (1, CLEAN_CLAIM), (2, None))
    assert [c['text'] for c in result['claims']] == [CLEAN_CLAIM]
    assert [(i['ordinal'], [v['rule'] for v in i['violations']]) for i in result['withholding']['items']] == [
        (1, ['N7']), (2, ['citation'])]


def test_an_n7_only_claim_is_never_an_extension_target(monkeypatch):
    import stock_mates.research.report_cited_component_audit as audit
    from stock_mates.research.report_pool_direct_writer import numeric_repair_items
    finding = dict(section_id='economics', alias='P1', sentence='Fees were stable.', items=[dict(value='x')])
    monkeypatch.setattr(audit, 'audit_findings', lambda *a, **k: [finding])
    initial = _draft(N7_CLAIM, UNCITED_CLAIM, CLEAN_CLAIM)
    items = numeric_repair_items(initial, **_repair_args())['items']
    assert [(i['ordinal'], i['violations'][0]['rule']) for i in items] == [(2, 'citation'), (3, 'retention')]
    # The receipt's audit record names the same target, and the N7 claim is withheld again after the patch.
    from stock_mates.research.report_pool_direct_writer import cited_component_audit
    monkeypatch.setattr(audit, 'remaining', lambda *a, **k: [])
    result = _patch(initial, (2, None), (3, None))
    record = cited_component_audit(result, initial_response=initial, **_repair_args())
    assert [(f['ordinal'], f['outcome']) for f in record['findings']] == [(3, 'kept')]
    assert [i['ordinal'] for i in result['withholding']['items']] == [1, 2]


# --- the first pass (#1614): a draft whose only findings are N7-only is accepted with them withheld, no repair call ---

def _answered(initial):
    """The draft with its first section declared answered, so a status downgrade is visible."""
    value = json.loads(initial)
    value['resolutions'][0]['status'] = 'answered'
    return json.dumps(value)


def _first_pass(initial, **overrides):
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    return parse_pool_writer(initial, **{**_repair_args(), **overrides}, allow_withholding=False)


@pytest.mark.parametrize('texts,status', [((N7_CLAIM, CLEAN_CLAIM), 'partial'), ((N7_CLAIM,), 'gap')])
def test_an_all_n7_first_draft_is_accepted_with_the_item_withheld_and_its_section_downgraded(texts, status):
    result = _first_pass(_answered(_draft(*texts)))
    assert [c['text'] for c in result['claims']] == [t for t in texts if t != N7_CLAIM]
    [held] = result['withholding']['items']
    assert held['ordinal'] == 1 and held['text'] == N7_CLAIM and [v['rule'] for v in held['violations']] == ['N7']
    assert result['withholding']['policy'] == 'writer-claim-withholding.v6'
    assert [r['status'] for r in result['resolutions']] == [status, 'gap', 'gap']
    # The same result the repair path's re-parse gives the same draft.
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    assert parse_pool_writer(_answered(_draft(*texts)), **_repair_args(), allow_withholding=True)['withholding'] == (
        result['withholding'])


def test_a_mixed_first_draft_still_takes_the_patch_with_only_the_other_items():
    from stock_mates.research.report_pool_direct_writer import numeric_patch_route, numeric_repair_items
    initial = _draft(N7_CLAIM, N3_CLAIM, CLEAN_CLAIM)
    with pytest.raises(ValueError, match='writer_numeric_invalid'):
        _first_pass(initial)
    assert numeric_patch_route('writer_numeric_invalid', initial_response=initial, **_repair_args())
    items = numeric_repair_items(initial, **_repair_args())['items']
    assert [(i['ordinal'], i['violations'][0]['rule']) for i in items] == [(2, 'N3')]
    assert AMT_2_345 not in json.dumps(items)


def test_without_a_repair_policy_an_all_n7_first_draft_is_still_refused():
    with pytest.raises(ValueError, match='writer_numeric_invalid'):
        _first_pass(_draft(N7_CLAIM, CLEAN_CLAIM), repair_policy=None)


def test_a_clean_first_draft_is_unchanged():
    initial = _answered(_draft(CLEAN_CLAIM))
    result = _first_pass(initial)
    assert [c['text'] for c in result['claims']] == [CLEAN_CLAIM]
    assert result['withholding']['items'] == []
    assert result['resolutions'] == json.loads(initial)['resolutions']


def test_an_n7_only_claim_keeps_its_clean_sentence_on_the_first_pass():
    kept = 'Fees were ' + AMT_1_5 + ' per share.'
    dropped = 'Debt was ' + AMT_2_345 + ' at the period end.'
    result = _first_pass(_answered(_draft(f'{kept} {dropped} [P1]')))
    assert [c['text'] for c in result['claims']] == [f'{kept} [P1]']
    [held] = result['withholding']['items']
    assert held['text'] == f'{dropped} [P1]' and held['partial'] is True
    assert [r['status'] for r in result['resolutions']] == ['partial', 'gap', 'gap']


SENTINEL = 'Enterprise software contracts renew each year. [P1]'


def test_an_all_n7_first_draft_becomes_a_saved_report_that_opens_and_replays(tmp_path, monkeypatch):
    """End to end (#1614): one writer call, the N7 item withheld, the section downgraded, seal and replay intact."""
    from copy import deepcopy
    from stock_mates.research import report_claim_checks, report_pool_direct_writer
    from stock_mates.research.report_planner_led_receipt import (
        load_planner_receipt, seal_record, verify_planner_receipt)
    from tests.test_report_adaptive_sections import run_adaptive
    from tests.test_report_section_plan import candidate_output
    rule = [dict(rule='N7', reason=report_claim_checks.NOTES_SCALE_REASON)]
    monkeypatch.setattr(report_claim_checks, 'notes_scale_violations',
                        lambda text, rows: rule if 'renew each year' in text else [])
    def unreachable(*a, **k):
        raise AssertionError('numeric_repair_items reached')
    monkeypatch.setattr(report_pool_direct_writer, 'numeric_repair_items', unreachable)
    draft = candidate_output()
    draft['claims'].append({**draft['claims'][0], 'section': 'risks', 'text': SENTINEL})
    receipt, client, directory = run_adaptive(tmp_path, writer_outputs=[draft])
    record = receipt.record
    assert [a['validation'] for a in record['writer_attempts']] == ['accepted']
    [held] = record['withholding']['items']
    assert (held['section'], held['text'], held['violations']) == ('risks', SENTINEL, rule)
    assert record['withholding']['policy'] == 'writer-claim-withholding.v6'
    assert [c['text'] for c in record['report']['claims'] if 'renew' in c['text']] == []
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    statuses = {s.section_id: s.questions[0].declared_status for s in planner_led_report_view(receipt).sections}
    assert statuses == dict(economics='answered', drivers='answered', risks='gap')
    assert load_planner_receipt(next(directory.glob('*.json'))) == receipt
    assert verify_planner_receipt(receipt) == receipt
    changed = deepcopy(record)
    changed['withholding']['items'][0]['text'] = 'Invented. [P1]'
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)}))
