"""#1252: one fail-closed section map from blocks to Items, over synthetic native structures shaped like the diagnosed
layouts (no corpus access, no names or amounts)."""
from types import SimpleNamespace

import pytest

from tests.test_report_source_first import _filing

CUTOFF = '2026-10-09T00:00:00.000000Z'
POLICY = 'report-notes-scope.v16'
LIQUIDITY = 'Our revolving credit facility remains available for liquidity needs.'


def row(*cells):
    return '<table><tr>' + ''.join(f'<td>{c}</td>' for c in cells) + '</tr></table>'


def index(rows, heading='INDEX'):
    body = ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in r) + '</tr>' for r in rows)
    return f'<h3>{heading}</h3><table>{body}</table>'


QUARTER_INDEX = [('PART I', ''), ('Item 1', 'Financial Statements', '3'),
                 ('Item 2', 'Management’s Discussion and Analysis of Financial Condition and Results of Operations', '20'),
                 ('Item 3', 'Quantitative and Qualitative Disclosures About Market Risk', '30'),
                 ('Item 4', 'Controls and Procedures', '31'), ('PART II', ''), ('Item 1', 'Legal Proceedings', '32'),
                 ('Item 1A', 'Risk Factors', '32'), ('Item 6', 'Exhibits', '40')]
ANNUAL = _filing('10-K', '0000999001-26-000001', 1,
                 '<h2>Item 1. Business</h2><p>Core business.</p><h2>Item 1A. Risk Factors</h2><p>Core risk.</p>')


def chunked(source, size=200):
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3
    return SimpleNamespace(**{**vars(source), 'chunks': chunk_sec_structural_document_v3(
        document=source.document, source_policy=source.snapshot.source_policy, max_body_utf8_bytes=size)})


def quarter(html):
    return chunked(_filing('10-Q', '0000999001-26-000002', 2, html), size=72)


def labels(source):
    from stock_mates.research.report_section_map import section_map
    smap = section_map(source)
    return {c.body: smap.chunk_label(c) for c in source.chunks}


def label_of(source, phrase):
    return next(v for k, v in labels(source).items() if phrase in k)


def eligible_text(source):
    from stock_mates.research.report_planner_led import eligible_topic_chunks
    return ' '.join(c.body for c in eligible_topic_chunks((ANNUAL, source), cutoff=CUTOFF, report_scope_policy=POLICY))


def foundation_text(source):
    from stock_mates.research.report_source_first import select_scoped_chunks
    return ' '.join(c.body for c in select_scoped_chunks((ANNUAL, source), cutoff=CUTOFF, verify_parents=False,
                                                         allow_annual_layout_items=True, scope_policy=POLICY))


# Cause 1: MD&A printed as a two-cell Item row under an inherited statement heading path; its own sub-headings break
# the path, so the validated-region rule rejects it and the statement path makes it financial text.
def statement_path_quarter(middle=''):
    return quarter(
        index(QUARTER_INDEX) + '<h2>PART I. FINANCIAL INFORMATION</h2>' + row('ITEM 1.', 'FINANCIAL STATEMENTS')
        + '<h3>Condensed Consolidated Statements of Operations</h3><h4>(Unaudited)</h4>'
        + row('Net revenue', '1,000') + '<p>Notes to Condensed Consolidated Financial Statements</p>'
        + '<p>Note 1 – Basis of Presentation</p><p>' + 'The statements are prepared on a consistent basis. ' * 4 + '</p>'
        + row('ITEM 2.', 'MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS')
        + '<p>Revenue rose 12% in the quarter on higher demand.</p><h4>FINANCIAL CONDITION</h4>'
        + f'<p>{LIQUIDITY}</p>' + middle
        + row('ITEM 3.', 'QUANTITATIVE AND QUALITATIVE DISCLOSURES ABOUT MARKET RISK') + '<p>Rates matter to our results across the whole reporting period.</p>'
        + row('ITEM 4.', 'CONTROLS AND PROCEDURES') + '<p>Controls are effective as of the end of the reporting period.</p>'
        + '<h2>PART II. OTHER INFORMATION</h2>' + row('ITEM 1.', 'LEGAL PROCEEDINGS')
        + '<p>We are party to ordinary litigation arising in the normal course.</p>' + row('ITEM 6.', 'EXHIBITS') + '<p>Exhibit list text describing each exhibit filed with it.</p>')


def test_cause1_mdna_row_under_statement_path_is_mapped_eligible_and_foundation():
    source = statement_path_quarter()
    assert label_of(source, LIQUIDITY) == ('i', '2')
    assert label_of(source, 'Rates matter') == ('i', '3')
    assert label_of(source, 'ordinary litigation') == ('ii', '1')
    assert LIQUIDITY in eligible_text(source)
    assert LIQUIDITY in foundation_text(source)
    assert 'Exhibit list text' not in eligible_text(source)


def test_cause1_feeds_area_figure_must_keep_and_company_context_readers():
    from stock_mates.research.report_company_context import _items
    from stock_mates.research.report_planner_led import (
        area_row_kinds, chunk_items, must_keep_kinds, quarterly_figure_ids,
    )
    source = statement_path_quarter()
    ids = {c.chunk_id for c in source.chunks}
    body = {c.chunk_id: c.body for c in source.chunks}
    items = chunk_items(source)
    assert {items[k] for k in ids if LIQUIDITY in body[k]} == {('i', '2')}
    assert any('Revenue rose 12%' in body[k] for k in quarterly_figure_ids(source, ids, scope_policy=POLICY))
    assert any(LIQUIDITY in body[k] and kind == 'liquidity'
               for k, kind in area_row_kinds((ANNUAL, source), ids, POLICY).items())
    keep = must_keep_kinds((ANNUAL, source), ids, POLICY)
    assert any(LIQUIDITY in body[k] and kind == 'liquidity' for k, kind in keep.items())
    assert any('ordinary litigation' in body[k] and kind == 'legal' for k, kind in keep.items())
    context_item = _items(source)
    assert {context_item(c)[:2] for c in source.chunks if LIQUIDITY in c.body} == {('i', '2')}


def test_statement_title_inside_mapped_mdna_closes_it():
    source = statement_path_quarter(middle='<h4>Condensed Consolidated Balance Sheets</h4>'
                                           + row('Total assets', '9,999') + '<p>Balance detail follows here.</p>')
    assert label_of(source, LIQUIDITY) == ('i', '2')
    assert label_of(source, 'Balance detail follows') is None
    assert 'Balance detail follows' not in eligible_text(source)


def test_exhibits_mapped_by_row_stay_prohibited_and_statements_stay_financial():
    source = statement_path_quarter()
    assert label_of(source, 'Exhibit list text') == ('ii', '6')
    text = eligible_text(source)
    assert 'Exhibit list text' not in text and 'Net revenue' not in text


# Cause 2: an index outside any "table of contents" path; the body prints no MD&A label, only the index's own
# MD&A sub-captions (letter-spaced small caps), before the statements.
def index_quarter(sub=('Financial Review', 'Executive Summary'), body_titles=None, prose='', after=''):
    rows = [('Item 1. Financial Statements', ''), ('Consolidated Income Statement', '39'), ('Consolidated Balance Sheet', '40'),
            ('Item 2. Management’s Discussion and Analysis of Financial Condition and Results of Operations', ''),
            *[(s, str(3 + n)) for n, s in enumerate(sub)],
            ('Item 3. Quantitative and Qualitative Disclosures about Market Risk', '21'),
            ('Item 4. Controls and Procedures', '22'), ('Item 1. Legal Proceedings', '50'),
            ('Item 1A. Risk Factors', '50'), ('Item 6. Exhibits', '51')]
    titles = body_titles if body_titles is not None else ('F INANCIAL R EVIEW', 'E XECUTIVE S UMMARY')
    return quarter(
        index(rows, heading='FORM 10-Q CROSS-REFERENCE INDEX') + f'<h2>{titles[0]}</h2><p>Revenue rose 8% this quarter.</p>'
        + f'<h2>{titles[1]}</h2><p>{LIQUIDITY}</p>' + prose
        + '<h2>CONSOLIDATED INCOME STATEMENT</h2>' + row('Total interest income', '6,444')
        + '<p>See accompanying Notes to Consolidated Financial Statements.</p>'
        + '<h2>CONSOLIDATED BALANCE SHEET</h2>' + row('Total assets', '9,999') + after
        + '<h2>PART II – OTHER INFORMATION</h2><h3>ITEM 1. LEGAL PROCEEDINGS</h3><p>Ordinary litigation.</p>'
        + '<h3>ITEM 6. EXHIBITS</h3><p>Exhibit list text.</p>')


def test_cause2_index_rows_never_ban_the_body_and_captions_map_mdna():
    source = index_quarter()
    assert label_of(source, LIQUIDITY) == ('i', '2')
    assert label_of(source, 'Revenue rose 8%') == ('i', '2')
    assert LIQUIDITY in eligible_text(source)
    assert LIQUIDITY in foundation_text(source)
    # Statements the map labels Part I Item 1 stay financial, whatever their title.
    text = eligible_text(source)
    assert 'Total assets' not in text and 'Total interest income' not in text and 'See accompanying' not in text


def test_duplicate_caption_maps_nothing():
    source = index_quarter(sub=('Executive Summary',), body_titles=('EXECUTIVE SUMMARY', 'EXECUTIVE SUMMARY'))
    assert label_of(source, LIQUIDITY) is None


def test_caption_in_prose_or_out_of_order_maps_nothing():
    prose = index_quarter(body_titles=('Our financial review covers results.', 'Other matters'))
    assert label_of(prose, LIQUIDITY) is None
    # Item 2 captions resumed after an Item 1 caption: the per-Item runs are not contiguous, so captions map nothing.
    revisit = index_quarter(after='<h2>MORE REVIEW</h2><p>Late review text.</p>',
                            sub=('Financial Review', 'Executive Summary', 'More Review'))
    assert label_of(revisit, LIQUIDITY) is None


def test_contents_table_alone_maps_nothing():
    source = quarter(index(QUARTER_INDEX) + '<p>Cover page text only.</p>')
    assert set(labels(source).values()) == {None}


# Cause 3: "2. Management's Discussion..." after notes 1-15 under the same statement path invalidated the notes group.
def numbered_quarter():
    notes = ''.join(f'<h3>{n}. {t}</h3><p>{t} detail text for this note.</p>'
                    for n, t in enumerate(['Basis of Presentation', 'Revenue', 'Debt', 'Income Taxes'], 1))
    return quarter(
        index(QUARTER_INDEX, heading='Table of Contents') + '<h2>CONDENSED CONSOLIDATED BALANCE SHEETS</h2>'
        + '<h3>(Unaudited, in millions)</h3>' + row('Total assets', '9,999')
        + '<h3>Notes to Condensed Consolidated Financial Statements</h3>' + notes
        + '<h3>2. MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS</h3>'
        + f'<p>{LIQUIDITY}</p><h2>PART II. OTHER INFORMATION</h2><h3>Item 1. Legal Proceedings</h3><p>None.</p>')


def test_cause3_numbered_mdna_is_a_boundary_not_a_note():
    source = numbered_quarter()
    assert label_of(source, LIQUIDITY) == ('i', '2')
    text = eligible_text(source)
    assert 'Debt detail text' in text and LIQUIDITY in text


def test_caption_under_statement_path_needs_its_item_number():
    # Without the "2." prefix, an MD&A title under a statement path is not an opener.
    source = quarter(
        index(QUARTER_INDEX, heading='Table of Contents') + '<h2>CONDENSED CONSOLIDATED BALANCE SHEETS</h2>'
        + row('Total assets', '9,999')
        + '<h3>MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS</h3>'
        + f'<p>{LIQUIDITY}</p>')
    assert label_of(source, LIQUIDITY) is None


def test_labelled_filings_map_nothing_new():
    source = quarter('<h2>Part I</h2><h3>Item 1. Financial Statements</h3><p>Interim.</p>'
                     '<h3>Item 2. Management’s Discussion and Analysis</h3>' f'<p>{LIQUIDITY}</p>'
                     '<h2>Part II</h2><h3>Item 1A. Risk Factors</h3><p>Risk text.</p>')
    assert set(labels(source).values()) == {None}


def test_policy_is_v13():
    from stock_mates.research.report_notes_scope import POLICY as current
    assert current == POLICY


# Cause 3 as filed: the numbered MD&A heading sits under an inherited "Item 1. Financial Statements" heading.
def inherited_item_1_quarter(mdna_title='2. MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF '
                                        'OPERATIONS'):
    notes = ''.join(f'<h4>{n}. {t}</h4><p>{t} detail text for this note.</p>'
                    for n, t in enumerate(['Basis of Presentation', 'Revenue', 'Debt', 'Income Taxes'], 1))
    return quarter(
        index(QUARTER_INDEX, heading='Table of Contents') + '<h1>PART I</h1><h2>Item 1. Financial Statements</h2>'
        + '<h3>CONDENSED CONSOLIDATED BALANCE SHEETS</h3>' + row('Total assets', '9,999')
        + '<h3>Notes to Condensed Consolidated Financial Statements</h3>' + notes
        + f'<h4>{mdna_title}</h4><p>{LIQUIDITY}</p>'
        + '<h2>Item 3. Quantitative and Qualitative Disclosures About Market Risk</h2>'
        + '<p>Rates matter to our results across the whole reporting period.</p>'
        + '<h1>PART II</h1><h2>Item 1. Legal Proceedings</h2><p>None.</p>')


def test_numbered_mdna_heading_overrides_an_inherited_item_1():
    from stock_mates.research.report_planner_led import chunk_items
    source = inherited_item_1_quarter()
    items = chunk_items(source)
    assert {items[c.chunk_id] for c in source.chunks if LIQUIDITY in c.body} == {('i', '2')}
    text = eligible_text(source)
    assert LIQUIDITY in text and 'Debt detail text' in text
    assert LIQUIDITY in foundation_text(source)
    assert {items[c.chunk_id] for c in source.chunks if 'Rates matter' in c.body} == {('i', '3')}


def test_unnumbered_mdna_heading_never_overrides_an_inherited_item_1():
    from stock_mates.research.report_planner_led import chunk_items
    source = inherited_item_1_quarter('MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF '
                                      'OPERATIONS')
    items = chunk_items(source)
    assert {items[c.chunk_id] for c in source.chunks if LIQUIDITY in c.body} == {('i', '1')}
    assert LIQUIDITY not in eligible_text(source)


def test_item_headings_never_override_their_own_section_even_when_body_rows_refuse():
    # An overlong Item 3 heading makes the body-row step refuse; the "Item N." headings still match their contents
    # captions, but only an "N." heading without the word Item may override an inherited label.
    long_item_3 = 'ITEM 3. QUANTITATIVE AND QUALITATIVE DISCLOSURES ABOUT MARKET RISK . ' + 'We are exposed to risk. ' * 12
    source = quarter(index(QUARTER_INDEX, heading='Table of Contents') + '<h1>PART I</h1>'
                     + '<h2>ITEM 1. FINANCIAL STATEMENTS</h2>' + row('Total assets', '9,999')
                     + f'<h2>{long_item_3}</h2><p>Rates matter to our results across the whole reporting period.</p>'
                     + '<h2>ITEM 4. CONTROLS AND PROCEDURES</h2><p>Controls are effective at period end.</p>')
    assert set(labels(source).values()) == {None}


def refused_rows_quarter(item_6_row=True):
    # A repeated Item 2 row refuses the body-row step; a caption opener (Risk Factors) precedes the exhibits row.
    tail = (row('ITEM 6.', 'EXHIBITS') + '<p>Exhibit list text describing each exhibit filed with it.</p>'
            if item_6_row else '')
    return quarter(
        index(QUARTER_INDEX) + '<h2>PART I. FINANCIAL INFORMATION</h2>' + row('ITEM 1.', 'FINANCIAL STATEMENTS')
        + '<h3>Condensed Consolidated Statements of Operations</h3>' + row('Net revenue', '1,000')
        + row('ITEM 2.', 'MANAGEMENT’S DISCUSSION AND ANALYSIS') + f'<p>{LIQUIDITY}</p>'
        + row('ITEM 2.', 'MANAGEMENT’S DISCUSSION AND ANALYSIS') + '<p>Repeated row text for the quarter period.</p>'
        + '<h2>PART II. OTHER INFORMATION</h2><h3>Risk Factors</h3>'
        + '<p>Competition risk remains material to our results this quarter.</p>' + tail)


def test_refused_body_rows_still_end_caption_extents_and_exhibits_stay_out():
    source = refused_rows_quarter()
    assert label_of(source, 'Competition risk') == ('ii', '1a')
    assert label_of(source, 'Exhibit list text') is None
    assert 'Exhibit list text' not in eligible_text(source)
    assert 'Exhibit list text' not in foundation_text(source)


def test_a_repeated_part_marker_never_resets_the_item_order():
    from stock_mates.research.report_section_map import section_map
    source = quarter('<h2>PART I. FINANCIAL INFORMATION</h2>' + row('ITEM 2.', 'MD&A') + '<p>First pass text here.</p>'
                     + '<h2>PART I. FINANCIAL INFORMATION</h2>' + row('ITEM 1.', 'FINANCIAL STATEMENTS')
                     + '<p>Second pass text here for the period.</p>')
    assert section_map(source).labels == {}


def test_a_body_item_6_prohibits_whatever_the_map_says(monkeypatch):
    # The notes pass's own safety net: even a (hypothetical) map label after a body Item 6 row never admits its text.
    from stock_mates.research import report_section_map as SM
    source = statement_path_quarter()
    real = SM.section_map(source)
    exhibit = {b.block_id for b in source.document.blocks if 'Exhibit list text' in (b.content or '')}
    forged = SM.SectionMap({**real.labels, **{k: ('ii', '1a') for k in exhibit}}, real.navigation, real.openers)
    monkeypatch.setattr(SM, 'section_map', lambda s: forged)
    assert 'Exhibit list text' not in eligible_text(source)
