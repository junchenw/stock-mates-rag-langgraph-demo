"""#1571: a notes passage takes the financial statements' scale word (rule N1) only when the filing's own inline XBRL
confirms every amount in it. N1 runs only where S11 sees no caption at all; the passage must sit under the
financial-statements Item by its heading path; every money caption of that Item must name one scale word, with a
statement header among them; every USD figure in the passage's own spans must carry that scale and every bare "$"
amount must be such a figure by position; share quantities need the caption's share exception, and any other unit
refuses. The figures are sealed on the receipt source (``xbrl_figures``), so replay recomputes N1 offline.

Synthetic filings in the real inline-XBRL shape (hidden ix:header, ixt:num-dot-decimal, colspan cells, "$" in its own
cell); invented labels and 1,234-style values only."""
from types import SimpleNamespace

import pytest

from tests.test_report_section_map import ANNUAL, CUTOFF, chunked
from tests.test_report_source_first import _filing

from tests.synthetic_money import (
    AMT_1_000,
    AMT_1_5,
    AMT_25,
    AMT_2_345,
)
UNITS = ('<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
         '<xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>'
         '<xbrli:unit id="usdPerShare"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure>'
         '</xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure>'
         '</xbrli:unitDenominator></xbrli:divide></xbrli:unit>'
         '<xbrli:unit id="pure"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>'
         '<xbrli:unit id="eur"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>'
         '<xbrli:unit id="day"><xbrli:measure>utr:D</xbrli:measure></xbrli:unit>')
HEADER = ('<div style="display:none"><ix:header><ix:hidden>'
          '<ix:nonNumeric name="dei:DocumentType" contextRef="c0">10-Q</ix:nonNumeric>'
          '<ix:nonFraction name="us-gaap:Revenues" contextRef="c1" unitRef="usd" decimals="-3" scale="3">9,876'
          '</ix:nonFraction></ix:hidden><ix:resources><xbrli:context id="c0"></xbrli:context>' + UNITS
          + '</ix:resources></ix:header></div>')
CAPTION = '(unaudited; in thousands, except share and per share data)'


def fig(text, scale='3', unit='usd', decimals='-3', extra=''):
    return (f'<ix:nonFraction name="us-gaap:AmountOfItem" contextRef="c1" unitRef="{unit}" decimals="{decimals}" '
            f'scale="{scale}" format="ixt:num-dot-decimal"{extra}>{text}</ix:nonFraction>')


CLEAN = 'Revenue was $' + fig('2,345') + ' and fees were $' + fig('3,456') + ' in the quarter.'


def statements(caption=CAPTION, extra=''):
    """A balance sheet whose header caption the extractor makes a section heading, "$" in its own cell."""
    return (f'<h4>Condensed Balance Sheets</h4><h5>{caption}</h5>'
            '<table><tr><td colspan="3">Total assets</td><td>$</td><td>' + fig('1,234') + '</td></tr></table>'
            + extra)


def note(n, title, *paragraphs):
    return (f'<ix:nonNumeric name="us-gaap:NoteTextBlock" contextRef="c{n}"><p>Note {n}. {title}</p>'
            + ''.join(f'<p>{p}</p>' for p in paragraphs) + '</ix:nonNumeric>')


def quarter(*paragraphs, statements_html=None, notes_html=None, mdna='Revenue rose on demand across every region.',
            mdna_extra='', form='10-Q', size=None):
    item = ('Item 1. Financial Statements' if form == '10-Q'
            else 'Item 8. Financial Statements and Supplementary Data')
    part = 'PART I. FINANCIAL INFORMATION' if form == '10-Q' else 'PART II'
    notes = notes_html if notes_html is not None else (
        note(1, 'Basis of Presentation', 'The interim statements follow the annual policies and are unaudited.')
        + note(2, 'Revenue', *paragraphs) + note(3, 'Commitments', 'There were no new commitments in the period.'))
    html = (HEADER + f'<h2>{part}</h2><h3>{item}</h3>' + (statements() if statements_html is None else statements_html)
            + '<h4>Notes to Condensed Financial Statements</h4>' + notes
            + '<h3>Item 2. Management Discussion and Analysis</h3>' + f'<p>{mdna}</p>' + mdna_extra
            + '<h2>PART II. OTHER INFORMATION</h2><h3>Item 1. Legal Proceedings</h3>'
            + '<p>We are party to ordinary litigation in the normal course of business.</p>')
    source = _filing(form, '0000999001-26-000002', 2, html)
    return chunked(source, size) if size else source


def chunk_with(source, phrase):
    return next(c for c in source.chunks if phrase in c.body)


def fields(source, phrase):
    from stock_mates.research.report_scale import scale_fields
    return scale_fields(chunk_with(source, phrase), source)


def without_figures(source):
    return SimpleNamespace(**{k: v for k, v in vars(source).items() if k != 'xbrl_figures'})


def scaled(source, phrase='Note 2.'):
    return fields(source, phrase).get('scale')


# --- the sealed figures ---------------------------------------------------------------------------------------------

def test_xbrl_figures_has_one_row_per_visible_figure_at_its_exact_offset():
    from stock_mates.retrieval.sec_structural_extraction import xbrl_figures
    source = quarter('Fees were $' + fig('1,000') + f' and holders convert per {AMT_1_000} principal amount; fees were $'
                     + fig('1,000') + ' again, a margin of ' + fig('12.5', scale='-2', unit='pure') + '%, '
                     + fig('1,234', scale='0', unit='shares', decimals='INF') + ' shares, '
                     + fig('0.47', scale='0', unit='usdPerShare', decimals='2') + ' a share, '
                     + fig('5,678', unit='eur') + ' euro, ' + fig('30', scale='0', unit='day', decimals='INF')
                     + ' days, a nil ' + fig('', extra=' xsi:nil="true"') + 'figure.')
    rows = xbrl_figures('10-Q', source.snapshot, source.document)
    assert rows == source.xbrl_figures
    blocks = {b.block_id: b for b in source.document.blocks}
    for block_id, start, text, scale, unit in rows:
        assert blocks[block_id].content.encode()[start:start + len(text.encode())] == text.encode()
        assert type(scale) is int and unit in {'USD', 'USD/share', 'shares', 'pure', 'day', 'other'}
    note_block = next(b for b in source.document.blocks if b.content and 'principal amount' in b.content)
    mine = [r for r in rows if r[0] == note_block.block_id]
    # No deduplication: the two tagged "1,000" figures are two rows at their own offsets, and the untagged "1,000"
    # between them (an earlier occurrence than the second figure) is never taken for a figure.
    content = note_block.content.encode()
    tagged = [r[1] for r in mine if r[2] == '1,000']
    untagged = content.index(f'per {AMT_1_000}'.encode()) + len('per $')
    assert len(tagged) == 2 and untagged not in tagged
    assert [r[4] for r in mine] == ['USD', 'USD', 'pure', 'shares', 'USD/share', 'other', 'day']
    assert [r[3] for r in mine] == [3, 3, -2, 0, 0, 3, 0]
    # The statement figure, the hidden ix:header figure left out, and the nil figure left out.
    assert sum(1 for r in rows if r[2] == '9,876') == 0
    assert len(rows) == 1 + len(mine)


def test_xbrl_figures_offsets_hold_through_sign_wrappers_split_text_and_nested_cells():
    from stock_mates.retrieval.sec_structural_extraction import xbrl_figures
    nested = ('<table><tr><td colspan="2">Outer label <table><tr><td>$</td><td>' + fig('4,567')
              + '</td></tr></table></td><td>(' + fig('2,345', extra=' sign="-"') + ')</td></tr></table>')
    source = quarter(notes_html=note(1, 'First', 'Plain first note text for the run of notes here.')
                     + note(2, 'Revenue', 'A loss of $(' + fig('1,234', extra=' sign="-"') + ') and a split figure of $'
                            + fig('3,<span>456</span>') + ' in the quarter.') + nested
                     + note(3, 'Third', 'Plain third note text for the run of notes here.'))
    rows = xbrl_figures('10-Q', source.snapshot, source.document)
    blocks = {b.block_id: b for b in source.document.blocks}
    texts = {r[2]: blocks[r[0]] for r in rows}
    assert {'1,234', '3, 456', '4,567', '2,345'} <= set(texts)
    assert texts['4,567'].content == '4,567' and texts['2,345'].content == '( 2,345 )'
    assert xbrl_figures('8-K', source.snapshot, source.document) is None


def test_nested_figures_with_one_displayed_scale_and_unit_are_one_row_and_otherwise_none():
    from stock_mates.retrieval.sec_structural_extraction import xbrl_figures
    agree = quarter('Revenue was $' + fig(fig('2,345')) + ' and fees were $' + fig('3,456') + ' in the quarter.')
    rows = xbrl_figures('10-Q', agree.snapshot, agree.document)
    assert [r[2] for r in rows if r[2] != '1,234'] == ['2,345', '3,456']
    assert scaled(agree) == CAPTION
    disagree = quarter('Revenue was $' + fig(fig('2,345', scale='0')) + ' and fees were $' + fig('3,456')
                       + ' in the quarter.')
    rows = xbrl_figures('10-Q', disagree.snapshot, disagree.document)
    assert [r[2] for r in rows if r[2] != '1,234'] == ['3,456']
    assert scaled(disagree) is None  # its "$" amount maps to no figure


def test_xbrl_figures_drops_a_figure_whose_text_straddles_two_blocks():
    from stock_mates.retrieval.sec_structural_extraction import xbrl_figures
    straddle = ('<ix:nonFraction name="us-gaap:AmountOfItem" contextRef="c1" unitRef="usd" decimals="-3" scale="3">'
                '<p>1,234</p><p>5,678</p></ix:nonFraction>')
    source = quarter(notes_html=note(1, 'First', 'Plain first note text for the run of notes here.')
                     + note(2, 'Revenue', 'Plain second note text here.') + straddle
                     + note(3, 'Third', 'Plain third note text for the run of notes here.'))
    rows = xbrl_figures('10-Q', source.snapshot, source.document)
    statement_cell = next(b for b in source.document.blocks if b.content == '1,234')
    assert [(r[0], r[2]) for r in rows] == [(statement_cell.block_id, '1,234')]


# --- N1 inheritance --------------------------------------------------------------------------------------------------

def _heading_text(source, chunk_id):
    sections = {s.section_id: s for s in source.document.sections}
    chunk = next(c for c in source.chunks if c.chunk_id == chunk_id)
    return '\n'.join(sections[chunk.section_id].heading_path)


def test_a_notes_passage_inherits_the_statement_header_when_its_xbrl_confirms_every_amount():
    source = quarter(CLEAN)
    got = fields(source, 'Note 2.')
    assert got['scale'] == CAPTION
    # The source is the statement header's chunk, by its heading path, exactly as open's scale_texts resolves it.
    header_chunk = chunk_with(source, 'Total assets')
    assert got['scale_source']['chunk_id'] == header_chunk.chunk_id
    assert got['scale_source_text'] == _heading_text(source, header_chunk.chunk_id)
    assert CAPTION in got['scale_source_text']
    # The header's own chunk keeps S11's own-heading scale.
    assert fields(source, 'Total assets')['scale'] == CAPTION


def test_a_10k_item_8_notes_passage_inherits_too():
    source = quarter(CLEAN, form='10-K')
    assert scaled(source) == CAPTION


def test_a_caption_in_statement_text_is_sourced_by_its_chunk_text():
    text_caption = ('<h4>Condensed Balance Sheets</h4><p>' + CAPTION + '</p>'
                    '<table><tr><td colspan="3">Total assets</td><td>$</td><td>' + fig('1,234') + '</td></tr></table>')
    source = quarter(CLEAN, statements_html=text_caption)
    got = fields(source, 'Note 2.')
    caption_chunk = next(c for c in source.chunks if CAPTION in c.body)
    from stock_mates.research.report_scale import chunk_text
    assert got['scale'] == CAPTION and got['scale_source']['chunk_id'] == caption_chunk.chunk_id
    assert got['scale_source_text'] == chunk_text(caption_chunk)


# --- every case where N1 must not scale (PLAN-1571 §1, 20 plants) -----------------------------------------------------

def test_plant_01_whole_dollar_prose_amount_tagged_scale_0_with_decimals_minus_3():
    planted = CLEAN + ' A fee of $' + fig('1,234', scale='0', decimals='-3') + ' was paid.'
    assert scaled(quarter(CLEAN)) == CAPTION
    assert scaled(quarter(planted)) is None


def test_plant_02_untagged_whole_dollar_amount_beside_tagged_amounts():
    assert scaled(quarter(CLEAN + f' The notes convert per {AMT_1_000} principal amount of Notes.')) is None


def test_plant_03_text_collision_same_digits_tagged_and_untagged_in_one_block():
    clean = 'Proceeds were $' + fig('1,000') + ' in the quarter.'
    assert scaled(quarter(clean)) == CAPTION
    assert scaled(quarter(clean + f' The notes convert per {AMT_1_000} principal amount of Notes.')) is None


_SPLIT = ('Revenue was $' + fig('2,345') + ' in the quarter under the revised contract terms. Fees were $'
          + fig('3,456') + f' and the notes convert per {AMT_2_345} principal amount of Notes.')


def _split():
    source = quarter(_SPLIT, size=120)
    first, second = chunk_with(source, 'revised contract'), chunk_with(source, 'principal amount')
    assert first.chunk_id != second.chunk_id
    assert first.body_source_spans[-1].block_id == second.body_source_spans[0].block_id  # one block, two chunks
    return source


def test_plant_04_split_block_untagged_amount_here_same_digits_tagged_in_the_siblings_part():
    assert scaled(_split(), 'principal amount') is None


def test_plant_05_split_block_converse_a_clean_part_scales_beside_a_siblings_untagged_phrase():
    assert scaled(_split(), 'revised contract') == CAPTION


def test_a_siblings_figures_in_a_split_block_vouch_for_nothing_here():
    source = quarter('Revenue was $' + fig('2,345') + ' in the quarter under the revised contract terms. The carrying '
                     'value approximated its fair value at period end for every class.', size=120)
    first, second = chunk_with(source, 'revised contract'), chunk_with(source, 'carrying value')
    assert first.chunk_id != second.chunk_id
    assert scaled(source, 'revised contract') == CAPTION and scaled(source, 'carrying value') is None


def test_plant_06_untagged_per_note_amount():
    assert scaled(quarter(CLEAN + f' Holders receive {AMT_25} per Note on conversion.')) is None


def test_plant_07_misnested_mdna_under_a_statement_caption_heading_with_facts_at_another_scale():
    def misnested(scale):
        nested = statements(extra='<h6>Management Discussion and Analysis</h6><p>Net revenue rose to $'
                            + fig('1,234', scale=scale) + ' and costs were $' + fig('2,345', scale=scale)
                            + ' in the period.</p>')
        return quarter(CLEAN, statements_html=nested)
    path = next(s.heading_path for s in misnested('6').document.sections
                if s.heading_path[-1] == 'Management Discussion and Analysis')
    assert 'Item 1. Financial Statements' in path and CAPTION in path
    assert scaled(misnested('6'), 'Net revenue rose') is None
    assert scaled(misnested('3'), 'Net revenue rose') is None  # the caption heading in its own path stops it (rule 1)


def test_plant_08_mixed_scales_in_one_passage():
    planted = 'Revenue was $' + fig('1.5', scale='6') + ' million and fees were $' + fig('2,345') + '.'
    assert scaled(quarter(planted)) is None


def test_plant_09_a_note_table_with_its_own_unit_keeps_s11():
    table = ('<table><tr><td colspan="2">(in millions)</td><td>2026</td></tr>'
             '<tr><td colspan="2">Contract revenue</td><td>$</td><td>' + fig('1.5', scale='6') + '</td></tr></table>')
    source = quarter(notes_html=note(1, 'First', 'Plain first note text for the run of notes here.')
                     + note(2, 'Revenue', 'Revenue by contract type was as follows (dollars in thousands): $' + fig('2,345') + '.')
                     + table + note(3, 'Third', 'Plain third note text for the run of notes here.'))
    plain = without_figures(source)
    for phrase, scale in (('Contract revenue', '(in millions)'), ('Note 2.', '(dollars in thousands)')):
        assert fields(source, phrase) == fields(plain, phrase) and fields(source, phrase)['scale'] == scale


def test_plant_10_a_different_scale_word_elsewhere_in_the_item():
    table = ('<table><tr><td>(in millions)</td><td>2026</td></tr>'
             '<tr><td>Lease cost</td><td>$</td><td>' + fig('1.5', scale='6') + '</td></tr></table>')

    def filing(extra):
        return quarter(notes_html=note(1, 'First', 'Plain first note text for the run of notes here.')
                       + note(2, 'Revenue', CLEAN) + note(3, 'Leases', 'Lease costs were as follows.') + extra)
    assert scaled(filing('')) == CAPTION
    assert scaled(filing(table)) is None


def test_plant_11_two_statement_headers_with_different_words():
    two = statements() + statements(caption='(unaudited; in millions)')
    assert scaled(quarter(CLEAN, statements_html=two)) is None


def test_a_statement_header_inside_the_item_by_position_counts_even_off_its_heading_path():
    # The extractor nested a later statement's header outside the Item's heading path: it still sits between the Item's
    # title and the next Item, so its other scale word breaks unanimity.
    source = quarter(CLEAN, statements_html=statements() + statements(caption='(unaudited; in millions)').replace(
        'Condensed Balance Sheets', 'Condensed Statements of Operations'))
    item = 'Item 1. Financial Statements'
    sections = [s.model_copy(update={'heading_path': tuple(h for h in s.heading_path if h != item)})
                if 'Condensed Statements of Operations' in s.heading_path else s for s in source.document.sections]
    moved = SimpleNamespace(**{**vars(source), 'document': SimpleNamespace(sections=tuple(sections),
                                                                         blocks=source.document.blocks)})
    assert not any(item in s.heading_path and '(unaudited; in millions)' in s.heading_path for s in sections)
    assert scaled(moved) is None
    alone = quarter(CLEAN)
    assert scaled(SimpleNamespace(**{**vars(alone), 'document': SimpleNamespace(
        sections=alone.document.sections, blocks=alone.document.blocks)})) == CAPTION


def test_plant_12_per_share_amount_and_unit_price():
    eps = CLEAN + ' Earnings were $' + fig('0.47', scale='0', unit='usdPerShare', decimals='2') + ' per share.'
    assert scaled(quarter(eps)) == CAPTION  # the caption excepts per-share data; v17 keeps it as printed
    assert scaled(quarter(eps, statements_html=statements(caption='(unaudited; dollars in thousands)'))) is None
    price = CLEAN + ' Stock was sold at a price of $' + fig('12.34', scale='0', unit='usdPerShare', decimals='2') + '.'
    assert scaled(quarter(price)) is None


def test_plant_13_share_counts_without_a_share_exception():
    no_exception = statements(caption='(unaudited; dollars in thousands, except per share data)')
    untagged = CLEAN + ' We issued 1,234,567 shares in the quarter.'
    tagged = CLEAN + ' We issued ' + fig('1,234,567', scale='0', unit='shares', decimals='INF') + ' shares.'
    assert scaled(quarter(tagged)) == CAPTION
    assert scaled(quarter(untagged)) is None  # an untagged comma-grouped number maps to no figure
    assert scaled(quarter(untagged, statements_html=no_exception)) is None
    assert scaled(quarter(tagged, statements_html=no_exception)) is None
    # Any other quantity noun refuses, whatever the caption.
    assert scaled(quarter(CLEAN + ' We had 1,234 employees.')) is None


def test_plant_14_percentages():
    assert scaled(quarter('Revenue grew ' + fig('12.5', scale='-2', unit='pure') + '% in the quarter.')) is None
    assert scaled(quarter(CLEAN + ' Margin grew ' + fig('12.5', scale='-2', unit='pure') + '%.')) == CAPTION


def test_plant_15_no_xbrl_fact_in_the_passage():
    assert scaled(quarter(f'Revenue was {AMT_2_345} in the quarter.')) is None


def test_plant_16_facts_present_but_the_source_field_absent():
    source = quarter(CLEAN)
    assert scaled(source) == CAPTION
    assert scaled(without_figures(source)) is None
    assert scaled(SimpleNamespace(**{**vars(source), 'xbrl_figures': ()})) is None


def test_plant_17_mdna_or_another_item():
    # Item 2 even with its own unanimous declaring caption and scale-3 facts: rule 2 alone stops it.
    results = ('<h4>Results of Operations</h4><h5>(dollars in thousands)</h5>'
               '<table><tr><td>Revenue</td><td>$</td><td>' + fig('2,345') + '</td></tr></table>'
               '<h4>Liquidity</h4><p>Cash was $' + fig('3,456') + ' at quarter end, up on demand.</p>')
    assert scaled(quarter(CLEAN, mdna_extra=results), 'up on demand') is None


def test_plant_18_a_passage_crossing_an_item_title_line():
    source = quarter(CLEAN)
    chunk = chunk_with(source, 'Note 2.')
    crossing = chunk.model_copy(update={'body': chunk.body + '\n\nItem 2. Management Discussion and Analysis'})
    from stock_mates.research.report_scale import scale_fields
    assert scale_fields(chunk, source)['scale'] == CAPTION
    assert scale_fields(crossing, source) == {}


def test_plant_19_fact_scale_disagreeing_with_the_caption_word():
    assert scaled(quarter('Revenue was $' + fig('2,345', scale='6') + ' and fees were $' + fig('3,456', scale='6')
                          + ' in the quarter.')) is None


def test_plant_20_non_usd_currency():
    assert scaled(quarter(CLEAN + ' Euro debt was ' + fig('1,234', unit='eur') + ' euros.')) is None


def test_an_untagged_per_share_dollar_phrase_needs_the_captions_share_exception():
    per_share = CLEAN + f' The warrants are exercisable at {AMT_25} per share.'
    assert scaled(quarter(per_share, statements_html=statements(caption='(dollars in thousands)'))) is None
    assert scaled(quarter(per_share, statements_html=statements(
        caption='(in thousands, except per share data)'))) == '(in thousands, except per share data)'


def _note_table(*rows):
    cells = ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in row) + '</tr>' for row in rows)
    return quarter(notes_html=note(1, 'First', 'Plain first note text for the run of notes here.')
                   + note(2, 'Revenue', 'Revenue by contract type was as follows.') + f'<table>{cells}</table>'
                   + note(3, 'Third', 'Plain third note text for the run of notes here.'))


_YEARS = ('', '2026', '2025')


def test_a_note_table_whose_every_number_is_a_figure_at_the_scale_scales():
    source = _note_table(_YEARS, ('Contract revenue', '$', fig('2,345'), '$', fig('1,234')),
                         ('Service revenue', '', fig('4,567'), '', '(' + fig('3,456') + ')'))
    assert scaled(source, 'Contract revenue') == CAPTION


def test_an_untagged_number_cell_beside_tagged_thousands_cells_refuses():
    for cell in ('1,000', '(1,234)', '12'):
        source = _note_table(_YEARS, ('Contract revenue', '$', fig('2,345'), '$', fig('1,234')),
                             ('Service revenue', '', cell, '', fig('3,456')))
        assert scaled(source, 'Contract revenue') is None, cell


def test_year_and_percent_cells_need_no_figure():
    source = _note_table(_YEARS, ('Contract revenue', '$', fig('2,345'), '$', fig('1,234')),
                         ('Growth', '', '12.5%', '', '9 %'))
    assert scaled(source, 'Contract revenue') == CAPTION


def test_an_untagged_comma_grouped_number_in_prose_refuses():
    assert scaled(quarter(CLEAN + ' Backlog rose to 1,234 in the quarter.')) is None
    assert scaled(quarter(CLEAN + ' We issued 1,234,567 shares in the quarter.')) is None


def test_a_caption_in_the_middle_of_the_heading_path_stops_n1():
    # As if the extractor nested the note under a caption heading between its Item and its own heading.
    source = quarter(CLEAN)
    section_id = chunk_with(source, 'Note 2.').section_id

    def nested(heading):
        sections = tuple(s.model_copy(update={'heading_path': (*s.heading_path[:2], heading, *s.heading_path[2:])})
                         if s.section_id == section_id else s for s in source.document.sections)
        return SimpleNamespace(**{**vars(source), 'document': SimpleNamespace(sections=sections,
                                                                            blocks=source.document.blocks)})
    assert scaled(nested('Other Disclosures')) == CAPTION
    assert scaled(nested('(in thousands)')) is None


def test_a_passage_whose_only_figure_was_dropped_is_refused():
    # A dropped figure (here a nested group whose members disagree) vouches for nothing: its "$" amount then maps to no
    # figure, so the passage is refused rather than scaled on the evidence that remains.
    dropped = quarter('Revenue was $' + fig(fig('2,345', scale='0')) + ' in the quarter.')
    assert scaled(dropped) is None
    assert scaled(quarter('Revenue was $' + fig(fig('2,345')) + ' in the quarter.')) == CAPTION


def test_any_caption_in_the_passages_own_text_stops_n1():
    # Rule 1: any caption at all in the passage's own text (even one S11 does not take as money) stops N1.
    assert scaled(quarter(CLEAN + ' Volumes (in thousands) rose.')) is None


# --- S11 untouched -------------------------------------------------------------------------------------------------

def test_a_row_s11_scaled_keeps_its_scale_and_source_when_n1_evidence_is_present():
    from stock_mates.research.report_scale import scale_fields
    own = note(3, 'Leases', 'Lease costs (dollars in thousands) were $' + fig('4,567') + ' in the quarter.')
    source = quarter(notes_html=note(1, 'First', 'Plain first note text for the run of notes here.')
                     + note(2, 'Revenue', CLEAN) + own, size=120)
    plain = without_figures(source)
    s11 = [c for c in source.chunks if scale_fields(c, plain)]
    assert len(s11) >= 2 and all(scale_fields(c, source) == scale_fields(c, plain) for c in s11)
    assert scaled(source, 'Revenue was') == CAPTION


# --- seal, open and replay -----------------------------------------------------------------------------------------

def _records(source):
    from stock_mates.research.report_planner_led_receipt import retain_sources
    return retain_sources((ANNUAL, source))


def _views(records):
    from stock_mates.research.report_planner_led_receipt import source_views
    return source_views(records, cik=ANNUAL.metadata.cik, cutoff=CUTOFF)


def test_sources_seal_their_figures_and_the_view_recomputes_n1():
    source = quarter(CLEAN)
    records = _records(source)
    assert records[0]['xbrl_figures'] == [] and records[1]['xbrl_figures'] == [list(r) for r in source.xbrl_figures]
    view = _views(records)[1]
    assert view.xbrl_figures == source.xbrl_figures
    assert fields(view, 'Note 2.') == fields(source, 'Note 2.')


def test_a_build_source_without_figures_refuses():
    from stock_mates.research.report_planner_led_receipt import retain_sources
    with pytest.raises(ValueError, match='report_xbrl_figures_missing'):
        retain_sources((without_figures(quarter(CLEAN)),))


def test_a_retained_source_without_the_field_replays_with_no_n1():
    records = _records(quarter(CLEAN))
    del records[1]['xbrl_figures']
    view = _views(records)[1]
    assert not hasattr(view, 'xbrl_figures') and scaled(view) is None


def _malformed(records, how):
    rows = records[1]['xbrl_figures']
    first = rows[0]
    if how == 'unknown_block':
        first[0] = '0' * 64
    elif how == 'text_not_at_offset':
        first[1] += 1
    elif how == 'text_altered':
        first[2] = '9,999'
    elif how == 'scale_float':
        first[3] = 3.0
    elif how == 'scale_bool':
        first[3] = True
    elif how == 'scale_text':
        first[3] = '3'
    elif how == 'unit_class':
        first[4] = 'EUR'
    elif how == 'duplicate_offset':
        rows.append(list(first))
    elif how == 'short_row':
        rows[0] = first[:4]
    elif how == 'negative_offset':
        first[1] = -1
    elif how == 'not_a_list':
        records[1]['xbrl_figures'] = {'rows': rows}
    elif how == 'empty_text':
        first[2] = ''
    elif how == 'another_sources_rows':
        records[0]['xbrl_figures'] = rows


@pytest.mark.parametrize('how', ['unknown_block', 'text_not_at_offset', 'text_altered', 'scale_float', 'scale_bool',
                                 'scale_text', 'unit_class', 'duplicate_offset', 'short_row', 'negative_offset',
                                 'not_a_list', 'empty_text', 'another_sources_rows'])
def test_a_malformed_field_refuses(how):
    records = _records(quarter(CLEAN))
    _malformed(records, how)
    with pytest.raises(ValueError, match='planner_receipt_source_invalid'):
        _views(records)


def test_replay_rebuilds_the_n1_rows_and_a_receipt_without_the_field_replays_without_them():
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    from stock_mates.research.report_notes_scope import POLICY
    source = quarter(CLEAN)
    rankings = {'T1': [chunk_with(source, 'Note 2.').chunk_id]}
    pool = build_candidate_pool(sources=(ANNUAL, source), cutoff=CUTOFF, rankings=rankings, retain_inputs=True,
                                report_scope_policy=POLICY, byte_limit=655360)
    n1 = [r for r in pool['inputs'] if r.get('scale') == CAPTION and 'Note 2.' in r['body']]
    assert n1
    records = _records(source)
    replayed, *_ = replay_pool_inputs(_views(records), cutoff=CUTOFF, rankings=rankings, report_scope_policy=POLICY)
    assert sorted(replayed, key=lambda r: r['chunk_id']) == sorted(pool['inputs'], key=lambda r: r['chunk_id'])
    del records[1]['xbrl_figures']
    old, *_ = replay_pool_inputs(_views(records), cutoff=CUTOFF, rankings=rankings, report_scope_policy=POLICY)
    assert any('Note 2.' in r['body'] for r in old)
    assert not any(r.get('scale') == CAPTION and 'Note 2.' in r['body'] for r in old)


def test_the_factored_pool_seals_the_header_text_and_an_altered_n1_scale_refuses():
    from stock_mates.research.report_planner_led import candidate_row, expand_candidates, factor_candidates
    source = quarter(CLEAN)
    chunk = chunk_with(source, 'Note 2.')
    row = {**candidate_row(chunk, source, amendments=[], topic_ranks={}, foundation=False), 'id': 'c1'}
    factored = factor_candidates([row])
    occurrence = factored['occurrences'][0]
    assert factored['bodies'][occurrence['scale_source']['ref']] == _heading_text(source, row['scale_source']
                                                                                     ['chunk_id'])
    assert expand_candidates(factored)[0]['scale'] == CAPTION
    occurrence['scale'] = '(unaudited; in millions)'
    with pytest.raises(ValueError):
        expand_candidates(factored)


def test_a_receipt_with_an_n1_row_opens_replays_and_refuses_an_altered_source(tmp_path):
    from hashlib import sha256
    from stock_mates.research import report_planner_led_receipt as receipts
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    from tests.test_report_adaptive_sections import run_adaptive
    from tests.test_report_receipt_open import _reseal
    receipts._VERIFIED_FILES.clear()
    receipt, _, directory = run_adaptive(tmp_path, variant='report-section-writer.adaptive.v2',
                                         source=(ANNUAL, quarter(CLEAN)))
    path = next(directory.glob('*.json'))
    # The capacity forecast reserved the N1 rows' scale bytes from the sealed figures, and full replay reproduces it.
    record = receipt.record
    views = receipts.source_views(record['sources'], cik=record['cik'], cutoff=record['cutoff'])
    *_, worst = receipts.replay_pool_inputs(views, cutoff=record['cutoff'], rankings={},
                                            report_scope_policy=record['report_scope_policy'])
    assert any(r.get('scale') == CAPTION and 'Note 2.' in r['body'] for r in worst)
    assert receipts.load_planner_receipt(path) == receipt

    def cite_header(record, tamper):
        """Give the first cited passage an N1-shaped scale sourced by another chunk's heading path."""
        store = receipts.source_store(path.parent)
        sources = [store.get(ref, [1 << 40]) for ref in record['source_refs']]
        rows = expand_candidates(record['package']['passages'])
        alias = record['report']['claims'][0]['citation_ids'][0]
        row = next(r for r in rows if r['id'] == alias)
        header = next((s, c) for s in sources for c in s['chunks'] if 'Total assets' in c['body'])
        section = next(x for x in header[0]['document']['sections'] if x['section_id'] == header[1]['section_id'])
        text = '\n'.join(section['heading_path'])
        scale = '(unaudited; in billions)' if tamper else CAPTION
        row.update(scale=scale, scale_source={'chunk_id': header[1]['chunk_id'],
                                              'ref': sha256(text.encode()).hexdigest()}, scale_source_text=text)
        if tamper:
            row['scale_source_text'] = text + '\n' + scale
            row['scale_source']['ref'] = sha256(row['scale_source_text'].encode()).hexdigest()
        record['package']['passages'] = factor_candidates(rows)

    from tests.test_report_writer_scale_v17 import _opens
    _reseal(path, lambda record: cite_header(record, False))
    assert _opens(path)
    _reseal(path, lambda record: cite_header(record, True))
    assert not _opens(path)


# --- admission and the forecast reserve ----------------------------------------------------------------------------

def _large_quarter():
    sentence = 'Contract qualifier condition at $' + fig('1,234') + '. '
    notes = ''.join(note(n, f'Topic {n}', sentence * 100) for n in range(1, 81))
    return (ANNUAL, quarter(notes_html=notes))


def _options(sources):
    from tests.test_report_writer_scale_v17 import _forecast_options
    return _forecast_options(sources)


def _no_scale(monkeypatch):
    from stock_mates.research import report_scale
    monkeypatch.setattr(report_scale, 'scale_fields', lambda chunk, source: {})


def _ranked_pool(sources, limit):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    from stock_mates.research.report_notes_scope import POLICY
    ids = [c.chunk_id for c in sources[1].chunks if 'Contract qualifier' in c.body][:40]
    rankings = {f'T{n + 1}': ids[n * 10:(n + 1) * 10] for n in range(4)}
    return build_candidate_pool(sources=sources, cutoff=CUTOFF, rankings=rankings, report_scope_policy=POLICY,
                                byte_limit=limit, priority_policy=POOL_PRIORITY_POLICY)


def test_n1_scale_never_changes_admission(monkeypatch):
    # The extension of test_scale_never_changes_admission (#1567) to N1 rows: at a fixed limit that omits rows, the
    # admitted rows and their recorded visible bytes are the same with and without the scale.
    sources = _large_quarter()
    with_scale = _ranked_pool(sources, 40000)
    notes = [r for r in with_scale['expanded'] if 'Contract qualifier' in r['body']]
    assert with_scale['omitted'] and notes and all(r['scale'] == CAPTION for r in notes)
    _no_scale(monkeypatch)
    without = _ranked_pool(sources, 40000)
    assert [r['chunk_id'] for r in with_scale['expanded']] == [r['chunk_id'] for r in without['expanded']]
    assert with_scale['visible_bytes'] == without['visible_bytes']


def test_the_forecast_reserves_the_n1_rows_scale_bytes(monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led import _sent_bytes, writer_row
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    sources = _large_quarter()
    options = _options(sources)
    forecast, capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, **options)
    *_, worst = replay_pool_inputs(sources, cutoff=options['cutoff'], rankings={},
                                   report_scope_policy=options['report_scope_policy'])
    assert any(r.get('scale') == CAPTION and 'Contract qualifier' in r['body'] for r in worst)
    lean = [{**r, 'id': 'P1', 'role': 'unreviewed', 'topics': [], 'latest_for_topics': []} for r in worst]
    reserve = sum(_sent_bytes(writer_row(r)) - _sent_bytes(writer_row({k: v for k, v in r.items() if k != 'scale'}))
                  for r in lean)
    assert reserve > 0
    _no_scale(monkeypatch)
    plain, plain_capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, **options)
    assert (forecast - plain) + (plain_capacity['pool_byte_limit'] - capacity['pool_byte_limit']) == reserve


# --- every number is a figure of a compatible unit or clearly not money (build 3) -----------------------------------

_SHARES = ' We issued ' + fig('1,234,567', scale='0', unit='shares', decimals='INF') + ' shares.'
_MONEY_ROW = ('Contract revenue', '$', fig('2,345'), '$', fig('1,234'))


@pytest.mark.parametrize('caption, scale', [('(in thousands, except per common share amounts)', '3'),
                                            ('(in thousands, except per diluted share data)', '3'),
                                            ('(in millions, except per basic and diluted share amounts)', '6')])
def test_a_per_share_exception_is_no_share_count_exception(caption, scale):
    money = ('Revenue was $' + fig('2,345', scale=scale) + ' and fees were $' + fig('3,456', scale=scale)
             + ' in the quarter.')
    assert scaled(quarter(money, statements_html=statements(caption=caption))) == caption
    assert scaled(quarter(money + _SHARES, statements_html=statements(caption=caption))) is None


@pytest.mark.parametrize('caption', ['(in thousands, except share and per share data)',
                                     '(in thousands, except shares and per share amounts)',
                                     '(in thousands, except shares, per share and par value data)'])
def test_a_share_count_exception_before_any_per_share_phrase_counts(caption):
    assert scaled(quarter(CLEAN + _SHARES, statements_html=statements(caption=caption))) == caption


def test_a_pure_or_day_figure_refuses_unless_it_shows_its_own_percent_sign():
    pure = fig('1,234', scale='0', unit='pure', decimals='INF')
    assert scaled(quarter(CLEAN + ' The company operates ' + pure + ' restaurants.')) is None
    assert scaled(quarter(CLEAN + ' The term runs over ' + fig('1,234', scale='0', unit='day', decimals='INF')
                          + ' days.')) is None
    rate = fig('12.5', scale='-2', unit='pure', decimals='3')
    assert scaled(quarter(CLEAN + ' Margin was ' + rate + ' percent.')) == CAPTION
    assert scaled(quarter(CLEAN + ' Margin was ' + rate + ' in the quarter.')) is None


def test_rate_cells_tagged_pure_need_their_own_percent_sign_not_one_in_the_label():
    rate = lambda t: fig(t, scale='-2', unit='pure', decimals='3')
    label_only = _note_table(_YEARS, _MONEY_ROW, ('Effective tax rate (%)', '', rate('25.0'), '', rate('21.0')))
    assert scaled(label_only, 'Contract revenue') is None
    in_cell = _note_table(_YEARS, _MONEY_ROW, ('Effective tax rate', '', rate('25.0') + '%', '', rate('21.0') + '%'))
    assert scaled(in_cell, 'Contract revenue') == CAPTION
    own_cell = _note_table(_YEARS, _MONEY_ROW, ('Effective tax rate', rate('25.0'), '%', rate('21.0'), '%'))
    assert scaled(own_cell, 'Contract revenue') == CAPTION


def test_figures_the_caption_excepts_must_be_shown_unscaled():
    assert scaled(quarter(CLEAN + ' We issued ' + fig('1,234', scale='3', unit='shares') + ' shares.')) is None
    assert scaled(quarter(CLEAN + ' Earnings were $' + fig('0.47', scale='3', unit='usdPerShare', decimals='2')
                          + ' per share.')) is None


def test_a_dollar_amount_without_a_leading_digit_is_an_amount():
    no_share = statements(caption='(unaudited; dollars in thousands)')
    assert scaled(quarter(CLEAN + ' The warrants are exercisable at $.50 per share.', statements_html=no_share)) is None
    for statements_html in (None, no_share):
        assert scaled(quarter(CLEAN + ' A fee of $.75 applied to each unit sold.',
                              statements_html=statements_html)) is None


@pytest.mark.parametrize('text', ['The company operates 500 restaurants.', 'Backlog rose by 500 in the quarter.',
                                  'Holders may redeem on 120 days notice.', 'Notes 9 and 11 give details.'])
def test_an_untagged_number_that_may_be_money_refuses(text):
    assert scaled(quarter(CLEAN + ' ' + text)) is None


def test_an_untagged_value_cell_with_a_footnote_marker_refuses():
    source = _note_table(_YEARS, _MONEY_ROW, ('Backlog', '', '500 (1)', '', '400 (1)'))
    assert scaled(source, 'Contract revenue') is None


@pytest.mark.parametrize('text', ['At March 31, 2026 the balance was settled.', 'See Note 5 and Item 7 for details.',
                                  'Rates rose 12.5% and 3 percent.', f'Proceeds were {AMT_1_5} million in total.'])
def test_dates_years_references_and_percents_are_not_money(text):
    assert scaled(quarter(CLEAN + ' ' + text)) == CAPTION


def test_a_page_number_line_and_numbers_in_label_cells_are_not_money():
    plain = note(1, 'Basis of Presentation', 'The interim statements follow the annual policies.')
    rest = note(2, 'Revenue', CLEAN) + note(3, 'Commitments', 'There were no new commitments in the period.')
    assert scaled(quarter(notes_html='<p>12</p>' + plain + rest)) == CAPTION
    assert scaled(quarter(notes_html=plain + rest + '<p>12</p>')) == CAPTION
    labels = _note_table(_YEARS, ('Contract revenue (1)', '$', fig('2,345'), '$', fig('1,234')),
                         ('Level 2 assets', '', fig('4,567'), '', fig('3,456')))
    assert scaled(labels, 'Contract revenue') == CAPTION


def test_a_comma_grouped_number_in_a_label_cell_may_be_money():
    labels = _note_table(_YEARS, ('Notes of 1,234 face value', '$', fig('2,345'), '$', fig('1,234')))
    assert scaled(labels, 'face value') is None


def test_a_number_alone_on_an_interior_prose_line_may_be_money():
    assert scaled(quarter(CLEAN, '12', 'Plain text after the page break.')) is None
    assert scaled(quarter(CLEAN, 'Total', '45', '38', 'Plain text after the totals.')) is None


def test_a_table_of_contents_line_does_not_count_when_finding_the_passage_edge():
    notes = (note(1, 'Basis of Presentation', 'The interim statements follow the annual policies.')
             + note(2, 'Revenue', CLEAN) + note(3, 'Commitments', 'There were no new commitments in the period.'))
    footer = '<p>Table of Contents</p>'
    assert scaled(quarter(notes_html=notes + '<p>12</p>' + footer)) == CAPTION
    assert scaled(quarter(notes_html=footer + '<p>12</p>' + notes)) == CAPTION
    assert scaled(quarter(notes_html=notes + '<p>Total</p><p>45</p><p>38</p>' + footer)) is None
    assert scaled(quarter(notes_html=notes + '<p>12</p>' + footer + '<p>Plain text after the page break.</p>')) is None


@pytest.mark.parametrize('label', ['Senior notes', 'Other items', 'Spare parts', 'Balance at end of March'])
def test_a_reference_word_in_the_label_cell_exempts_no_value_cell(label):
    single = _note_table(('', '', '2026'), ('Contract revenue', '$', fig('2,345')), (label, '', '1,500'))
    assert scaled(single, 'Contract revenue') is None
    first = _note_table(_YEARS, _MONEY_ROW, (label, '1,500', '$', fig('900')))
    assert scaled(first, 'Contract revenue') is None
    ungrouped = _note_table(('', '', '2026'), ('Contract revenue', '$', fig('2,345')), (label, '', '700'))
    assert scaled(ungrouped, 'Contract revenue') is None


@pytest.mark.parametrize('text', ['Interest on the notes 2,500 was paid.', 'Of the Items 1,500 were repaid.',
                                  'In March 1,500 was paid.'])
def test_a_reference_word_never_exempts_a_comma_grouped_number(text):
    assert scaled(quarter(CLEAN + ' ' + text)) is None


@pytest.mark.parametrize('cell', ['45 (a)', '45 (iv)', '45 a', '(b) 45'])
def test_a_letter_marker_does_not_make_a_value_cell_a_label(cell):
    source = _note_table(_YEARS, _MONEY_ROW, ('Backlog', '', cell, '', fig('3,456')))
    assert scaled(source, 'Contract revenue') is None


def test_a_label_cell_with_a_letter_marker_is_still_a_label():
    source = _note_table(_YEARS, _MONEY_ROW, ('Level 2 assets (a)', '', fig('4,567'), '', fig('3,456')))
    assert scaled(source, 'Contract revenue') == CAPTION
