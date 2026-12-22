"""Reader vocabulary (#1491): the internal term "figure line" never reaches a reader-facing view or export.

Display only: the writer's prose, code-generated limitations and open questions render "figure line(s)" as
"figure(s)"; the renderers' own text avoids the term. The sealed receipt view is unchanged.
"""
from __future__ import annotations

import io
import re

import pytest

from tests.test_cli_readable import _opened

TERM = re.compile(r'(?i)figure\s+lines?')


def test_reader_text_renders_the_term_as_figures_and_changes_nothing_else():
    from stock_mates.workbench.cli.render import reader_text
    assert reader_text('Supported only by figure lines, table rows.') == 'Supported only by figures, table rows.'
    assert reader_text('2 derived figure line(s) are not shown: derived figures are kept within 10 bytes.') == \
        '2 derived figure(s) are not shown: derived figures are kept within 10 bytes.'
    assert reader_text('Figure lines and one figure line.') == 'Figures and one figure.'
    assert reader_text('FIGURE LINE') == 'FIGURE'
    assert reader_text('A figure lineage; figures; lines.') == 'A figure lineage; figures; lines.'
    assert reader_text(reader_text('figure lines')) == 'figures'


@pytest.fixture
def jargon(tmp_path):
    """An opened report whose writer claim, limitations and an open question all use the internal term."""
    view, answer, _, _ = _opened(tmp_path)
    first = next(o for o in view.outputs if o.section_id is not None)
    outputs = [o.model_copy(update={'display_text': 'Segment comparisons rely on the figure lines. ' + o.display_text})
               if o is first else o for o in view.outputs]
    section = view.sections[-1]
    question = section.questions[0].model_copy(update={'question': 'Which figure line shows margin?',
                                                       'declared_status': 'gap'})
    sections = [*view.sections[:-1], section.model_copy(update={'questions': (question, *section.questions[1:])})]
    limitations = ('2 derived figure line(s) are not shown: derived figures are kept within 10 bytes.',
                   '1 more picked figure line(s) are omitted: a report prints at most 1.',
                   'Structured financial Figure lines are outside the narrative scope.')  # all shown: at most 5
    view = view.model_copy(update={'outputs': outputs, 'sections': sections, 'limitations': limitations})
    return view, answer


def test_no_readable_or_evidence_view_contains_the_term(jargon):
    from stock_mates.workbench.cli.readable import render_readable
    from stock_mates.workbench.cli.render import render_markdown
    view, answer = jargon
    for render in (render_readable, render_markdown):
        text = render(view, answer)
        assert not TERM.search(text), (render.__name__, TERM.search(text))
    readable = render_readable(view, answer)
    assert '2 derived figure(s) are not shown' in readable and 'Structured financial Figures are outside' in readable
    assert 'Which figure shows margin?' in readable
    evidence = render_markdown(view, answer)
    assert 'Segment comparisons rely on the figures.' in evidence
    assert '2 derived figure(s) are not shown' in evidence and 'Which figure shows margin?' in evidence
    # display only: the sealed view keeps the writer's words
    assert any(TERM.search(o.display_text) for o in view.outputs) and TERM.search(view.limitations[0])


def test_no_export_contains_the_term(jargon):
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import export_report
    view, answer = jargon
    for evidence in (False, True):
        markdown = export_report(view, answer, (), fmt='markdown', evidence=evidence)[0].decode('utf-8')
        assert not TERM.search(markdown), evidence
        pdf = export_report(view, answer, (), fmt='pdf', evidence=evidence)[0]
        text = ' '.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        assert not re.search(r'(?i)figure\s*lines?', text), evidence


def test_the_highlights_note_is_a_whole_italic_line_without_internal_terms(tmp_path):
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import export_report
    from stock_mates.workbench.cli.readable import render_readable
    view, answer, _, _ = _opened(tmp_path)
    text = render_readable(view, answer)
    note = text.split('## Financial highlights\n\n', 1)[1].split('\n', 1)[0]
    # one whole italic line (no inner underscore), so it reads as a note, not a claim
    assert re.fullmatch(r'_[^_]+_', note), note
    assert not re.search(r'(?i)figure lines?|printed by code', note)
    figures = sum(1 for o in view.outputs if o.section_id is None)
    assert f'All {figures} are in the evidence view' in note
    pdf = export_report(view, answer, (), fmt='pdf')[0]
    pdf_text = ''.join(''.join(page.extract_text().split()) for page in PdfReader(io.BytesIO(pdf)).pages)
    assert ''.join(note.strip('_').split()) in pdf_text and '_' + ''.join(note.split())[1:12] not in pdf_text


def test_a_filing_excerpt_is_quoted_verbatim():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.render import _evidence
    cite = N(access_class='ranked_documents', evidence={'excerpt': 'The figure line items below are unaudited.'})
    assert any('The figure line items below are unaudited.' in line for line in _evidence(cite))


def test_analysis_text_reads_figures_in_every_view_and_export(tmp_path):
    """#1490: the analysis paragraph goes through the same reader_text as claims."""
    from pypdf import PdfReader
    from stock_mates.workbench.cli.export import export_report
    from tests.test_cli_readable import with_analysis
    view, answer, _, _ = _opened(tmp_path)
    view, answer = with_analysis(view, answer, text='The figure lines show the result against renewals [P1].')
    assert TERM.search(view.sections[0].analysis[0].display_text)  # the sealed view keeps the words
    for evidence in (False, True):
        markdown = export_report(view, answer, (), fmt='markdown', evidence=evidence)[0].decode('utf-8')
        assert not TERM.search(markdown) and 'The figures show the result against renewals' in markdown, evidence
        pdf = export_report(view, answer, (), fmt='pdf', evidence=evidence)[0]
        text = ' '.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        assert not re.search(r'(?i)figure\s*lines?', text) and 'Analysis.' in text, evidence
