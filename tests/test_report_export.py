"""Report export (#1433): one saved report as Markdown or PDF, from the same verified (view, answer) as `open`.

The Markdown is exactly what `open` prints. The PDF lays out that Markdown literally: receipt text is never parsed for
emphasis, every line is shown, a character the embedded fonts cannot draw refuses, and two renders are byte-identical.
No model call, no network.
"""
from __future__ import annotations

import io

import pytest

from tests.test_cli import run_cli
from tests.test_cli_readable import _opened


def _squash(text):
    """Text with every whitespace run removed: robust to PDF line wrapping, long-word splits and cell layout."""
    return ''.join(str(text).split())


_FOOTER = r'^\S+ · report \S+ · evidence as of \S+$|^page \d+$'


def _pdf_text(data):
    """The PDF's text without the page footers, so a paragraph that crosses a page break reads as one."""
    import re
    from pypdf import PdfReader
    return _squash(''.join(line for page in PdfReader(io.BytesIO(data)).pages
                           for line in page.extract_text().splitlines() if not re.match(_FOOTER, line)))


@pytest.fixture
def opened(tmp_path):
    return _opened(tmp_path)


def _with_text(view, answer, text):
    """The view with its first narrative claim's text replaced (display only; nothing re-verified)."""
    first = next(o for o in view.outputs if o.section_id is not None)
    outputs = [o.model_copy(update={'display_text': text}) if o is first else o for o in view.outputs]
    return view.model_copy(update={'outputs': outputs}), answer


def test_markdown_export_is_exactly_what_open_prints_for_both_views(opened):
    from stock_mates.workbench.cli.export import export_report
    from stock_mates.workbench.cli.readable import render_readable
    from stock_mates.workbench.cli.render import render_markdown
    view, answer, _, conversation_id = opened
    data, media, name = export_report(view, answer, (), fmt='markdown')
    assert data == render_readable(view, answer).encode('utf-8')
    assert media == 'text/markdown; charset=utf-8' and name == f'{answer.symbol}-{conversation_id}.md'
    data, _, name = export_report(view, answer, (), fmt='markdown', evidence=True)
    assert data == render_markdown(view, answer).encode('utf-8')
    assert name == f'{answer.symbol}-{conversation_id}-evidence.md'


def test_pdf_export_is_a_pdf_and_two_renders_are_byte_identical(opened):
    from stock_mates.workbench.cli.export import export_report
    view, answer, _, conversation_id = opened
    first, media, name = export_report(view, answer, (), fmt='pdf')
    again, _, _ = export_report(view, answer, (), fmt='pdf')
    assert first.startswith(b'%PDF-') and first == again
    assert media == 'application/pdf' and name == f'{answer.symbol}-{conversation_id}.pdf'
    assert b'/CreationDate' not in first or b"D:20000101000000+00'00'" in first  # no wall clock


NARRATIVE_SCOPE = 'Narrative evidence only, excluding separately appended verified financial figures: '
NOTICE_MARKER = ' Earliest cited filing: '  # code-appended filing notice; the readable view may move it out of the claim


def _visible(cell):
    """A table cell as a reader sees it: the renderer's [[P1](#p1)] shows as [P1], [F1](#f1) as F1."""
    import re
    return re.sub(r'\[([PF]\d+)\]\(#[pf]\d+\)', r'\1', cell)


def test_the_readable_pdf_keeps_every_claim_label_figure_limitation_and_the_notice(opened):
    """Layout-independent: what the readable Markdown shows (claims, table cells, labels, limitations) is in the PDF."""
    import re
    from stock_mates.workbench.cli.export import _cells, _is_table, export_report
    from stock_mates.workbench.cli.readable import (
        _shown_limitations, _single_stop, citation_labels, reader_limitation, relabel,
    )
    from stock_mates.workbench.cli.render import OLDER_POLICY_NOTE, compact_figure_text
    view, answer, _, conversation_id = opened
    differences = [('numeric_policy', 'old.v1', 'new.v2')]
    text = _pdf_text(export_report(view, answer, differences, fmt='pdf')[0])
    markdown = export_report(view, answer, differences, fmt='markdown')[0].decode('utf-8')
    labels = citation_labels(view, answer)
    for output in view.outputs:
        if output.section_id is not None:  # the claim's own text, with short citation labels
            # less the period code adds before a notice after a stop and citations (#1458)
            claim = _single_stop(relabel(compact_figure_text(output.display_text), labels).split(NOTICE_MARKER)[0])
            assert _squash(claim) in text, claim
    lines = markdown.split('\n')
    cells = []
    for i, line in enumerate(lines):
        if _is_table(lines, i):
            rows = [line]
            for row in lines[i + 2:]:  # the rows after the |---| rule, up to the first line that is not a row
                if not (row.startswith('| ') and row.endswith(' |')):
                    break
                rows.append(row)
            cells.extend(cell for row in rows for cell in _cells(row))
    assert cells  # the figures table
    for cell in cells:
        assert _squash(_visible(cell)) in text, cell
    for label in labels.values():
        assert _squash(label) in text, label
    for line in _shown_limitations(view)[0]:
        assert _squash(relabel(reader_limitation(line.removeprefix(NARRATIVE_SCOPE)), labels)) in text, line
    for item in (view.notice, OLDER_POLICY_NOTE, 'numeric policy: old.v1 (now new.v2)', view.original_request,
                 f'{answer.symbol} company research brief'):
        assert _squash(item) in text, item
    for section in view.sections:
        for question in section.questions:
            if question.declared_status != 'answered':
                assert _squash(question.question) in text
    assert not re.search(r'\]\(#|<a id=|\*\*', text)  # no renderer markup is left as text


def test_the_evidence_pdf_keeps_every_claim_source_line_gap_and_limitation(opened):
    from stock_mates.workbench.cli.export import export_report
    from stock_mates.workbench.cli.render import _evidence, compact_figure_text
    view, answer, _, _ = opened
    text = _pdf_text(export_report(view, answer, (), fmt='pdf', evidence=True)[0])
    for output in view.outputs:
        assert _squash(compact_figure_text(output.display_text)) in text, output.display_text
    cited = {cid for o in view.outputs for cid in o.citation_ids}
    for citation in answer.citations:
        if citation.citation_id in cited:
            assert _squash(f'[{citation.citation_id}] Source') in text
            for line in _evidence(citation):  # indented evidence lines and indented quotes, verbatim
                assert _squash(line.removeprefix('> ')) in text, line
    for item in view.obligations:
        assert _squash(item.explanation) in text
    for line in view.limitations:
        assert _squash(line) in text, line
    assert _squash(view.notice) in text and _squash(view.original_request) in text


@pytest.mark.parametrize('claim', [
    'An id_with_under_scores and *stars* and _underscored_ words stay as written [P1].',
    'Markup <b>bold</b> & </para> <font name="x">stays</font> literal [P1].',
    '*Fact* a whole line between asterisks stays literal',
    '_A whole line between underscores stays literal_',
    '**Bold-looking** text stays literal',
    'A table bar | inside a claim stays literal',
])
def test_receipt_text_is_never_parsed_for_markup(opened, claim):
    from stock_mates.workbench.cli.export import export_report
    view, answer = _with_text(*opened[:2], claim)
    for evidence in (False, True):
        assert _squash(claim) in _pdf_text(export_report(view, answer, (), fmt='pdf', evidence=evidence)[0])


def test_an_escaped_bar_stays_inside_its_figures_cell():
    from stock_mates.workbench.cli.export import pdf_from_markdown
    markdown = '\n'.join(['# T', '', '| Figure | Value | Source |', '|---|---|---|',
                          '| Revenue \\| segment A | 12.5M | [F1] |', ''])
    assert _squash('Revenue | segment A') in _pdf_text(pdf_from_markdown(markdown, title='T', footer='f'))


@pytest.mark.parametrize('char', ['状', '가', 'क', '\U0001f9d1'])  # CJK, Hangul, Devanagari, emoji
def test_a_character_the_fonts_cannot_draw_refuses(opened, char):
    from stock_mates.workbench.cli.export import ExportError, export_report
    view, answer = _with_text(*opened[:2], f'A claim with {char} in it [P1].')
    with pytest.raises(ExportError) as raised:
        export_report(view, answer, (), fmt='pdf')
    assert str(raised.value) == 'pdf_glyph_unavailable'
    assert export_report(view, answer, (), fmt='markdown')[0]  # Markdown has no font: it still exports


def test_filing_symbols_the_default_font_lacked_render(opened):
    from stock_mates.workbench.cli.export import export_report
    claim = 'Cover page ☐ ☒ ☑ ■ ◦ non‑breaking α β − … · [P1].'
    view, answer = _with_text(*opened[:2], claim)
    assert _squash(claim) in _pdf_text(export_report(view, answer, (), fmt='pdf')[0])


def test_export_makes_no_model_call(opened, monkeypatch):
    import sys
    from stock_mates.workbench.cli.export import export_report
    for name in ('litellm', 'openai', 'anthropic'):  # any model client import now fails
        monkeypatch.setitem(sys.modules, name, None)
    view, answer, _, _ = opened
    for fmt in ('markdown', 'pdf'):
        for evidence in (False, True):
            assert export_report(view, answer, (), fmt=fmt, evidence=evidence)[0]


# --- the CLI: `open --format pdf|markdown --out` ---------------------------------------------------------------------

def test_open_writes_a_pdf_or_markdown_file_create_only(opened, tmp_path):
    from stock_mates.workbench.cli.export import export_report
    view, answer, directory, conversation_id = opened
    target = tmp_path / 'brief.pdf'
    code, out, err = run_cli(['open', conversation_id, '--format', 'pdf', '--out', str(target)], directory=directory)
    assert code == 0, err
    assert target.read_bytes() == export_report(view, answer, (), fmt='pdf')[0] and out == ''
    assert 'brief.pdf' in err
    code, _, err = run_cli(['open', conversation_id, '--format', 'pdf', '--out', str(target)], directory=directory)
    assert code != 0 and 'export_target_exists' in err
    notes = tmp_path / 'brief.md'
    code, _, err = run_cli(['open', conversation_id, '--format', 'markdown', '--evidence', '--out', str(notes)],
                           directory=directory)
    assert code == 0, err
    assert notes.read_bytes() == export_report(view, answer, (), fmt='markdown', evidence=True)[0]


@pytest.mark.parametrize('args,code', [
    (['--format', 'pdf'], 'export_needs_out'),
    (['--format', 'json', '--out', 'x.json'], 'export_out_format_invalid'),
    (['--format', 'text', '--out', 'x.txt'], 'export_out_format_invalid'),
])
def test_open_refuses_a_pdf_without_out_and_out_for_text_or_json(opened, tmp_path, args, code):
    _, _, directory, conversation_id = opened
    status, out, err = run_cli(['open', conversation_id, *[str(tmp_path / a) if a.startswith('x.') else a
                                                           for a in args]], directory=directory)
    assert status != 0 and code in err and out == '' and 'Traceback' not in err
    assert not list(tmp_path.glob('x.*'))


def test_a_refused_pdf_leaves_no_file(opened, tmp_path, monkeypatch):
    from stock_mates.workbench.cli import export
    _, _, directory, conversation_id = opened
    def refuse(*args, **kwargs):
        raise export.ExportError('pdf_glyph_unavailable')
    monkeypatch.setattr(export, 'pdf_from_markdown', refuse)
    target = tmp_path / 'brief.pdf'
    code, _, err = run_cli(['open', conversation_id, '--format', 'pdf', '--out', str(target)], directory=directory)
    assert code != 0 and 'pdf_glyph_unavailable' in err and not target.exists()


def test_a_pdf_without_the_pdf_extra_refuses_with_the_install_line(opened, tmp_path, monkeypatch):
    import importlib.util
    _, _, directory, conversation_id = opened
    find = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name, *a: None if name == 'reportlab' else find(name, *a))
    target = tmp_path / 'brief.pdf'
    code, _, err = run_cli(['open', conversation_id, '--format', 'pdf', '--out', str(target)], directory=directory)
    assert code != 0 and 'pdf_export_unavailable' in err and 'uv sync --locked --extra pdf' in err
    assert not target.exists()


def test_a_multi_line_request_keeps_every_character_and_only_renderer_lines_are_structure(opened):
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import export_report
    view, answer = opened[:2]
    request = '# not a title\n## not a heading\n> not a quote\n>\n- not a bullet\n    indented'
    view = view.model_copy(update={'original_request': request})
    for evidence in (False, True):
        data = export_report(view, answer, (), fmt='pdf', evidence=evidence)[0]
        lines = [' '.join(line.split()) for page in PdfReader(io.BytesIO(data)).pages
                 for line in page.extract_text().splitlines()]
        for expected in ('# not a title', '## not a heading', '> not a quote', '>', '- not a bullet', 'indented'):
            assert expected in lines, (expected, evidence)


def test_a_claim_shaped_like_a_heading_or_quote_keeps_its_marker_characters(opened):
    from stock_mates.workbench.cli.export import export_report
    for claim in ('## A claim that looks like a heading [P1].', '> A claim that looks like a quote [P1].'):
        view, answer = _with_text(*opened[:2], claim)
        assert _squash(claim) in _pdf_text(export_report(view, answer, (), fmt='pdf', evidence=True)[0])


def test_a_layout_failure_refuses_with_a_typed_code(opened, monkeypatch):
    from reportlab.platypus import SimpleDocTemplate
    from reportlab.platypus.doctemplate import LayoutError
    from stock_mates.workbench.cli.export import ExportError, export_report
    def fail(self, *args, **kwargs):
        raise LayoutError('too tall')
    monkeypatch.setattr(SimpleDocTemplate, 'build', fail)
    with pytest.raises(ExportError, match='pdf_layout_failed'):
        export_report(*opened[:2], (), fmt='pdf')


def test_a_relative_out_is_the_invocation_folder_even_when_the_cli_moves(opened, tmp_path, monkeypatch):
    import os
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    from stock_mates.workbench import cli
    _, _, directory, conversation_id = opened
    here, elsewhere = tmp_path / 'here', tmp_path / 'elsewhere'
    here.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(here)
    def reader():  # stands in for main() moving to the checkout before the report is read
        os.chdir(elsewhere)
        return PlannerReceiptReader(directory)
    err = io.StringIO()
    code = cli.main(['open', conversation_id, '--format', 'markdown', '--out', 'brief.md'], reader=reader,
                    out=io.StringIO(), err=err, stdin=io.StringIO(''))
    assert code == 0, err.getvalue()
    assert (here / 'brief.md').is_file() and not (elsewhere / 'brief.md').exists()
    assert str(here / 'brief.md') in err.getvalue()


@pytest.mark.parametrize('fault', ['missing-folder', 'write'])
def test_a_write_failure_refuses_and_leaves_no_file(opened, tmp_path, monkeypatch, fault):
    import builtins
    _, _, directory, conversation_id = opened
    target = (tmp_path / 'no-such-folder' / 'brief.pdf') if fault == 'missing-folder' else tmp_path / 'brief.pdf'
    if fault == 'write':
        real = builtins.open
        class Full:
            def __init__(self, handle): self.handle = handle
            def __enter__(self): return self
            def __exit__(self, *exc): self.handle.close()
            def write(self, data):
                self.handle.write(data[:10])
                raise OSError(28, 'No space left on device')
        monkeypatch.setattr(builtins, 'open', lambda path, mode='r', *a, **k:
                            Full(real(path, mode, *a, **k)) if mode == 'xb' else real(path, mode, *a, **k))
    code, _, err = run_cli(['open', conversation_id, '--format', 'pdf', '--out', str(target)], directory=directory)
    assert code != 0 and 'export_write_failed' in err and 'Traceback' not in err
    assert not target.exists()


READABLE_SHAPES = '\n'.join([
    '# T company research brief', '', '## Business snapshot', '',
    '- A claim [[P1](#p1)] and another [[P2](#p2)] *(dated history)* *(Filing note: 10-Q accepted 1 Oct 2026.)*', '',
    '*Filing dates:* earliest cited filings: 10-K accepted 2 Feb 2026.', '',
    '## Financial highlights', '', '| Metric | Type | Period | Value | Source |', '|---|---|---|---|---|',
    '| Revenue \\| total | Quarter (3 months) | 1 Jul 2026 – 30 Sep 2026 | 12.5M | [F1](#f1) |', '',
    '## Sources', '', '**10-K accepted 2 Feb 2026 · 0000000000-26-000001**', '',
    '- <a id="p1"></a>**P1** Item 1. Business · "An excerpt."',
    '- <a id="p2"></a>**P2** Risk factors · "Another."', '', '**Financial highlights**', '',
    '- <a id="f1"></a>**F1** Revenue: 12.5M (10-K 0000000000-26-000001)', '',
    '## Limitations', '', '- Caveats on the narrative (the verified figures are checked separately):',
    '  - A nested limitation [P1].', '', '## Original report request', '', 'Explain [[P1](#p1)] **as written**', ''])


def test_the_readable_presentation_shapes_render_without_markup_and_with_working_links():
    import re
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import pdf_from_markdown
    structure = {'italic': set(), 'quotes': set(), 'headings': {
        '# T company research brief', '## Business snapshot', '## Financial highlights', '## Sources',
        '## Limitations', '## Original report request'}}
    data = pdf_from_markdown(READABLE_SHAPES, title='T', footer='f', structure=structure)
    text = _pdf_text(data)
    for shown in ('A claim [P1] and another [P2] (dated history) (Filing note: 10-Q accepted 1 Oct 2026.)',
                  'Filing dates: earliest cited filings: 10-K accepted 2 Feb 2026.',
                  'Revenue | total', 'Quarter (3 months)', '1 Jul 2026 – 30 Sep 2026', '12.5M', 'F1',
                  '10-K accepted 2 Feb 2026 · 0000000000-26-000001', 'P1 Item 1. Business · "An excerpt."',
                  'F1 Revenue: 12.5M (10-K 0000000000-26-000001)', 'A nested limitation [P1].',
                  'Explain [[P1](#p1)] **as written**'):  # the request stays literal
        assert _squash(shown) in text, shown
    body = text.split(_squash('Original report request'))[0]
    assert not re.search(r'\]\(#|<a id=|\*\*|\*\(|\*Filing', body)
    reader = PdfReader(io.BytesIO(data))
    page = reader.pages[0]
    spans = []  # (baseline y on the page, text) of each drawn run
    page.extract_text(visitor_text=lambda text, cm, tm, font, size: spans.append((cm[5] + tm[5], text))
                      if text.strip() else None)
    links = [a.get_object() for a in page.get('/Annots') or []]
    links = [a for a in links if a.get('/Subtype') == '/Link']
    entries = {text: y for y, text in spans if text in ('P1', 'P2', 'F1')}  # the bold labels of the source entries
    assert set(entries) == {'P1', 'P2', 'F1'}
    # Links are annotated in drawing order: [P1] and [P2] in the claim, then F1 in the table. Each lands on the top
    # of its own entry's line (one 14 pt line above its baseline), not on another entry.
    assert len(links) == 3
    for label, link in zip(('P1', 'P2', 'F1'), links):
        assert link['/Dest'][1] == '/XYZ' and 0 < float(link['/Dest'][3]) - entries[label] <= 16, (label, entries)


def test_a_link_without_an_anchor_stays_literal_and_never_breaks_the_pdf(opened):
    from stock_mates.workbench.cli.export import export_report, pdf_from_markdown
    claim = 'A writer claim that cites [P1](#p1) and [[P2](#p2)] literally.'
    view, answer = _with_text(*opened[:2], claim)
    for evidence in (True, False):  # the evidence view has no anchors at all
        assert _squash(claim) in _pdf_text(export_report(view, answer, (), fmt='pdf', evidence=evidence)[0])
    once = '\n'.join(['## Sources', '', '- <a id="p1"></a>**P1** first', '- <a id="p1"></a>**P1** again', '',
                      'See [[P1](#p1)].', ''])
    assert pdf_from_markdown(once, title='t', footer='f')  # a repeated anchor is kept once


def test_a_link_whose_target_is_not_its_own_label_stays_literal():
    from stock_mates.workbench.cli.export import _with_links
    assert _with_links('regular', 'x [[P1](#p2)] y') == [('regular', 'x [[P1](#p2)] y')]
    assert _with_links('regular', '[[P1](#p1)]') == [('link', '[P1]', 'p1', '[[P1](#p1)]', 'regular')]


def test_the_footer_fits_beside_the_page_number_on_every_page(opened):
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import export_report
    view, answer, _, conversation_id = opened
    reader = PdfReader(io.BytesIO(export_report(view, answer, (), fmt='pdf')[0]))
    for number, page in enumerate(reader.pages, 1):
        spans = []
        page.extract_text(visitor_text=lambda text, cm, tm, font, size: spans.append((tm[4], tm[5], text))
                          if text.strip() else None)
        footer = [s for s in spans if s[1] < 50]  # the footer baseline sits at half an inch
        texts = ''.join(s[2] for s in footer)
        assert f'report {conversation_id}' in texts and f'page {number}' in texts
        page_x = min(x for x, _, text in footer if text.startswith('page'))
        assert all(x < page_x for x, _, text in footer if not text.startswith('page'))


@pytest.mark.parametrize('filler', range(0, 60, 3))
def test_the_highlights_table_never_splits_across_pages(filler):
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import pdf_from_markdown
    rows = [f'| Metric number {i} | Quarter (3 months) | 1 Jul 2026 – 30 Sep 2026 | {i}.5M | [F{i}](#f{i}) |'
            for i in range(1, 13)]
    text = '\n'.join(['# T company research brief', '', *['A filler paragraph of plain text.', ''] * filler,
                      '## Financial highlights', '', 'Intro line.', '',
                      '| Metric | Type | Period | Value | Source |', '|---|---|---|---|---|', *rows, '',
                      '## Sources', '', 'End.', ''])
    structure = {'italic': set(), 'quotes': set(), 'headings': {'# T company research brief',
                                                                 '## Financial highlights', '## Sources'}}
    pages = [_squash(page.extract_text()) for page in
             PdfReader(io.BytesIO(pdf_from_markdown(text, title='T', footer='f', structure=structure))).pages]
    holding = [i for i, page in enumerate(pages) if 'Metricnumber' in page]
    assert len(holding) == 1  # every row, and so the header, on one page
    assert all(f'Metricnumber{i}Quarter' in pages[holding[0]] for i in range(1, 13))
    assert 'Financialhighlights' in pages[holding[0]]  # the heading travels with it


def test_a_highlights_table_with_long_segment_row_names_still_fits_one_page():
    """#1476: segment rows are named by the figure line's own words, which wrap in the Metric column."""
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import pdf_from_markdown
    name = 'Segment revenue (Revenue from contracts with customers, excluding assessed tax), Upper Meridian Unit segment'
    rows = [f'| {name} {i} | Full year (12 months) | 1 Apr 2031 – 31 Mar 2032 | 31.41 USD per share | [F{i}](#f{i}) |'
            for i in range(1, 5)]
    rows += [f'| Cash and cash equivalents {i} | Point in time | at 31 Mar 2032 | 11.1M | [F{i}](#f{i}) |'
             for i in range(5, 16)]
    text = '\n'.join(['# T company research brief', '', '## Financial highlights', '', 'Intro line. ' * 30, '',
                      '| Metric | Type | Period | Value | Source |', '|---|---|---|---|---|', *rows, ''])
    structure = {'italic': set(), 'quotes': set(),
                 'headings': {'# T company research brief', '## Financial highlights'}}
    pages = [_squash(page.extract_text()) for page in
             PdfReader(io.BytesIO(pdf_from_markdown(text, title='T', footer='f', structure=structure))).pages]
    assert sum('MetricTypePeriod' in page for page in pages) == 1  # a split table repeats its header


def test_two_tables_in_a_row_still_export():
    from stock_mates.workbench.cli.export import pdf_from_markdown
    table = ['| A | B |', '|---|---|', '| 1 | 2 |']
    text = '\n'.join(['# T', '', *table, '', *table, '', 'End.', ''])
    assert pdf_from_markdown(text, title='T', footer='f', structure={'italic': set(), 'quotes': set(),
                                                                    'headings': {'# T'}}).startswith(b'%PDF')


_NOTICE = 'This report is informational research only.'


def _notice_pdf(top):
    from stock_mates.workbench.cli.export import pdf_from_markdown
    lines = ['# T', '', *([f'> {_NOTICE}', ''] if top else []), '## Original report request', '', 'Explain.', '',
             f'_{_NOTICE}_', '']
    structure = {'italic': {f'_{_NOTICE}_'}, 'quotes': {f'> {_NOTICE}'}, 'headings': {'# T', '## Original report request'}}
    return _pdf_text(pdf_from_markdown('\n'.join(lines), title='T', footer='f', structure=structure))


def test_the_closing_notice_is_dropped_from_the_pdf_only_when_it_already_appears_earlier():
    assert _notice_pdf(top=True).count(_squash(_NOTICE)) == 1  # a lone trailing page is not worth the repeat
    assert _notice_pdf(top=False).count(_squash(_NOTICE)) == 1  # nothing earlier: the closing notice stays


def test_the_analysis_paragraph_exports_with_its_label_links_and_analysis_only_sources(opened):
    """#1490: the Markdown export is what open prints; the PDF bolds the label, links each marker to its source entry
    and lists the analysis-only sources under their own subheading."""
    from stock_mates.workbench.cli.export import _blocks, _resolve_links, _structure, export_report
    from stock_mates.workbench.cli.readable import render_readable
    from tests.test_cli_readable import with_analysis
    view, answer = with_analysis(*opened[:2])
    markdown = render_readable(view, answer)
    assert export_report(view, answer, (), fmt='markdown')[0] == markdown.encode('utf-8')
    blocks = _resolve_links(_blocks(markdown, _structure(view, answer, ())))
    analysis = [content for kind, content in blocks if kind == 'body' and content and content[0] == ('bold', 'Analysis.')]
    assert len(analysis) == 2
    assert {run[2] for content in analysis for run in content if run[0] == 'link'} >= {'p1', 'f3'}
    assert ('subheading', [('bold', 'Cited only in the analysis')]) in blocks
    text = _pdf_text(export_report(view, answer, (), fmt='pdf')[0])
    assert _squash('Analysis. One reading is that the margin may depend on mix') in text
