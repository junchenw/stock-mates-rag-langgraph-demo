"""Export one verified saved report as Markdown or PDF (#1433).

Display only. The Markdown is exactly what `stockmates open` prints: the readable view, or the evidence view with
``evidence=True``. The PDF lays out that same Markdown with reportlab (the ``pdf`` extra) and the DejaVu Sans fonts in
``fonts/``. Every run of text is XML-escaped, so receipt text can never become reportlab markup, and no line is
skipped. Layout comes from the line shapes the two views emit: headings and quotes only from the exact lines the
renderer wrote (the title, the fixed and section headings, the notice and older-policy quote), indented source lines
only under Sources, and the original request always literally. The renderers' inline markers (``*Outlook.* ``,
``**P1** ``, ``*Not fully answered:*``, `` *(dated history)*``, ``**Analysis.** ``) are styled by their exact shape,
as a Markdown viewer would; a receipt line that begins with exactly such a marker is styled the same way. A character the fonts cannot
draw refuses (``pdf_glyph_unavailable``) instead of being dropped or replaced. Output is byte-stable: reportlab's
invariant mode fixes the date and document ID. No model call, no retrieval, nothing re-derived.
"""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path
import re
from xml.sax.saxutils import escape


class ExportError(ValueError):
    """An export cannot be made; ``str()`` is the typed code."""


MARKDOWN_MEDIA = 'text/markdown; charset=utf-8'
PDF_MEDIA = 'application/pdf'
FORMATS = ('pdf', 'markdown')
FONTS = Path(__file__).with_name('fonts')
FACES = {'regular': 'DejaVuSans.ttf', 'bold': 'DejaVuSans-Bold.ttf', 'italic': 'DejaVuSans-Oblique.ttf'}
_FONT_NAMES = {'regular': 'StockMatesSans', 'bold': 'StockMatesSans-Bold', 'italic': 'StockMatesSans-Oblique'}

# The exact markers the two renderers add (readable.py, render.py). Nothing else is ever styled.
_KINDS = '(?:Fact|Outlook|Interpretation)'
_TEMPORAL = '(?:current status|dated history|not time sensitive)'
_KIND_LINE = re.compile(rf'\*({_KINDS}(?: · {_TEMPORAL})?)\*')            # evidence view: *Fact · dated history*
_KIND_PREFIX = re.compile(rf'\*({_KINDS}\.)\* ')                           # readable view: *Outlook.* text
_DATED_SUFFIX = ' *(dated history)*'                                       # readable view
_OPEN_QUESTION = '*Not fully answered:* '                                  # readable view
_SOURCE_LABEL = re.compile(r'\*\*([PF]\d+)\*\* ')                          # readable sources: - **P1** ...
_COVERAGE_ROW = re.compile(r'\*\*(.+? · [a-z ]+)\*\*: ')                    # evidence: - **label · status**: ...
_TABLE_RULE = re.compile(r'\|(?:-{3,}\|)+')                                # any renderer table: |---|---|...
_ANCHOR = re.compile(r'<a id="([pf]\d+)"></a>')                             # readable sources: a link target
_LINKS = re.compile(r'\[\[([PF]\d+)\]\(#([pf]\d+)\)\]|\[([PF]\d+)\]\(#([pf]\d+)\)')  # [[P1](#p1)] or [F1](#f1)
_FILING_DATES = '*Filing dates:* '                                         # readable view: a section's filings
_FILING_NOTE = ' *(Filing note: '                                          # readable view: a claim's own note
_SUBHEADING = re.compile(  # a filing group, or a group of figures or analysis-only sources
    r'\*\*([^*]+ · \d{10}-\d{2}-\d{6}|Other sources|Financial highlights|Cited only in the analysis)\*\*')
_ANALYSIS = '**Analysis.** '                                                # both views: a section's analysis (#1490)


def pdf_available() -> bool:
    return importlib.util.find_spec('reportlab') is not None


def export_report(view, answer, differences=(), *, fmt, evidence=False, highlight_rules=False):
    """(bytes, media type, file name) of one opened report in ``fmt`` ('pdf' or 'markdown')."""
    from stock_mates.workbench.cli.readable import render_readable
    from stock_mates.workbench.cli.render import render_markdown
    text = (render_markdown(view, answer, policy_differences=differences) if evidence
            else render_readable(view, answer, policy_differences=differences, highlight_rules=highlight_rules))
    stem = re.sub(r'[^A-Za-z0-9.-]', '_', f'{answer.symbol}-{view.conversation_id}') + ('-evidence' if evidence else '')
    if fmt == 'markdown':
        return text.encode('utf-8'), MARKDOWN_MEDIA, f'{stem}.md'
    if fmt != 'pdf':
        raise ExportError('export_format_invalid')
    footer = f'{answer.symbol} · report {view.conversation_id} · evidence as of {str(view.evidence_cutoff)[:10]}'
    return pdf_from_markdown(text, title=f'{answer.symbol} company research brief', footer=footer,
                             structure=_structure(view, answer, differences, highlight_rules)), PDF_MEDIA, f'{stem}.pdf'


ORIGINAL_REQUEST = 'Original report request'
_FIXED_HEADINGS = ('Executive summary', 'Business snapshot', 'Key financial figures', 'Financial highlights',
                   'Exact financial results', 'Coverage', 'Sources', 'Core coverage and gaps', 'Limitations',
                   ORIGINAL_REQUEST)


def _structure(view, answer, differences, highlight_rules=False):
    """The exact structural lines the two renderers write for this report: whole italic lines (the coverage badge,
    the notice and the highlights note between underscores), headings and quote lines. Any other line with the same
    shape is text."""
    from stock_mates.workbench.cli.readable import highlights, highlights_note
    from stock_mates.workbench.cli.render import OLDER_POLICY_NOTE, coverage_badge
    badges = {coverage_badge(gaps=g, open_questions=q, limitations=0) for g, q in ((1, 0), (0, 1), (0, 0))}
    headings = {f'# {answer.symbol} company research brief',
                *(f'## {name}' for name in _FIXED_HEADINGS), *(f'## {s.title}' for s in view.sections)}
    quotes = {f'> {view.notice}', f'> **{OLDER_POLICY_NOTE}**', '>',
              *(f'> - {name}: {recorded} (now {current or "none"})' for name, recorded, current in differences)}
    figures = sum(1 for output in view.outputs if output.section_id is None)
    note = {highlights_note(len(highlights(view, answer, rules=highlight_rules)), figures)} if figures else set()
    return {'italic': {f'_{text}_' for text in (*badges, view.notice)} | note, 'headings': headings, 'quotes': quotes}


# --- layout ----------------------------------------------------------------------------------------------------------

def _runs_to_markup(runs):
    """Paragraph markup from (face, text) runs, plus ('link', text, target) and ('anchor', '', target) runs for the
    readable view's own citation links. Every text is XML-escaped, so receipt text can add no markup; a target is
    always one the renderer wrote ([pf] and digits)."""
    tags = {'regular': ('', ''), 'bold': ('<b>', '</b>'), 'italic': ('<i>', '</i>')}
    out = []
    for run in runs:
        face, text = run[0], run[1]
        if face == 'anchor':
            out.append(f'<a name="{run[2]}"/>')
        elif face == 'link':
            out.append(f'<a href="#{run[2]}" color="#1a4e8a">{escape(text)}</a>')
        else:
            out.append(f'{tags[face][0]}{escape(text)}{tags[face][1]}')
    return ''.join(out)


def _with_links(face, text):
    """Runs for ``text`` with the renderer's citation links ([[P1](#p1)] shows as [P1], [F1](#f1) as F1) made into
    in-document links; a link whose target does not name its own label stays literal text."""
    runs, at = [], 0
    for match in _LINKS.finditer(text):
        label, target = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        if target != label.lower():
            continue
        if match.start() > at:
            runs.append((face, text[at:match.start()]))
        runs.append(('link', f'[{label}]' if match.group(1) else label, target, match.group(0), face))
        at = match.end()
    if at < len(text) or not runs:
        runs.append((face, text[at:]))
    return runs


def _inline(text, *, kind_prefix=False):
    """Runs for one bullet or claim line: only the renderer's own leading or trailing markers are styled."""
    head = []
    anchor = _ANCHOR.match(text)
    if anchor:
        head.append(('anchor', '', anchor.group(1)))
        text = text[anchor.end():]
    if text.startswith(_OPEN_QUESTION):
        return [*head, ('italic', 'Not fully answered:'), *_with_links('regular', ' ' + text[len(_OPEN_QUESTION):])]
    if text.startswith(_FILING_DATES):
        return [*head, ('italic', 'Filing dates:'), *_with_links('regular', ' ' + text[len(_FILING_DATES):])]
    if text.startswith(_ANALYSIS):
        return [*head, ('bold', 'Analysis.'), *_with_links('regular', ' ' + text[len(_ANALYSIS):])]
    for pattern in (_SOURCE_LABEL, _COVERAGE_ROW):
        match = pattern.match(text)
        if match:
            return [*head, ('bold', match.group(1) + (':' if pattern is _COVERAGE_ROW else '')),
                    *_with_links('regular', ' ' + text[match.end():])]
    if kind_prefix:
        match = _KIND_PREFIX.match(text)
        if match:
            head.append(('italic', match.group(1) + ' '))
            text = text[match.end():]
    tail = []
    note = text.rfind(_FILING_NOTE)
    if note >= 0 and text.endswith(')*'):
        text, tail = text[:note], [('italic', ' (' + text[note + len(_FILING_NOTE) - len('Filing note: '):-2] + ')')]
    if text.endswith(_DATED_SUFFIX):
        text, tail = text[:-len(_DATED_SUFFIX)], [('italic', ' (dated history)'), *tail]
    return [*head, *_with_links('regular', text), *tail]


def _resolve_links(blocks):
    """Keep a link only when its anchor is in this document, and each anchor only once (its first entry): a link with
    no anchor (the evidence view has none, or receipt text shaped like a link) stays the literal text it was."""
    anchors, seen = set(), set()
    for kind, content in blocks:
        for run in (r for row in content for cell in row for r in cell) if kind == 'table' else (content or []):
            if run[0] == 'anchor':
                anchors.add(run[2])

    def fix(runs):
        out = []
        for run in runs:
            if run[0] == 'link' and run[2] not in anchors:
                out.append((run[4], run[3]))
            elif run[0] == 'anchor':
                if run[2] not in seen:
                    seen.add(run[2])
                    out.append(run)
            else:
                out.append(run)
        return out
    return [(kind, [[fix(cell) for cell in row] for row in content] if kind == 'table'
             else fix(content) if content else content) for kind, content in blocks]


def _cells(row):
    """The cells of one table row: split on unescaped bars only; '\\|' is a literal bar."""
    inner = row.strip()[1:-1]
    return [cell.strip().replace('\\|', '|') for cell in re.split(r'(?<!\\)\|', inner)]


def _is_table(lines, index):
    """A renderer table starts at lines[index]: a | row followed by its |---| rule with the same column count."""
    line = lines[index]
    return (line.startswith('| ') and line.endswith(' |') and index + 1 < len(lines)
            and _TABLE_RULE.fullmatch(lines[index + 1]) is not None
            and lines[index + 1].count('|') - 1 == len(_cells(line)))


def _blocks(text, structure=None):
    """('kind', runs-or-rows) blocks from the Markdown, one per line; no line is dropped. With ``structure`` (from
    `export_report`), headings and quotes come only from its exact lines; without it, from their shape."""
    lines = text.split('\n')
    italic = (structure or {}).get('italic', set())
    def is_heading(line):
        return line in structure['headings'] if structure else line.startswith(('# ', '## '))
    def is_quote(line):
        return line in structure['quotes'] if structure else (line == '>' or line.startswith('> '))
    blocks, index, section = [], 0, None
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line.strip():
            continue
        if is_heading(line):
            section = line[3:] if line.startswith('## ') else None
            blocks.append(('title' if line.startswith('# ') else 'heading', [('bold', line.split(' ', 1)[1])]))
        elif line in italic:
            blocks.append(('body', [('italic', line[1:-1])]))
        elif section == ORIGINAL_REQUEST:  # the reader's own words: always literal
            blocks.append(('body', [('regular', line)]))
        elif _is_table(lines, index - 1):
            width = len(_cells(line))
            rows = [[[('bold', cell)] for cell in _cells(line)]]
            index += 1
            while (index < len(lines) and lines[index].startswith('| ') and lines[index].endswith(' |')
                   and len(_cells(lines[index])) == width):
                rows.append([_with_links('regular', cell) for cell in _cells(lines[index])])
                index += 1
            blocks.append(('table', rows))
        elif section == 'Sources' and line.startswith('    > '):  # evidence view: an indented source excerpt
            blocks.append(('indent_quote', [('regular', line[6:])]))
        elif section == 'Sources' and line.startswith('    '):  # evidence view: an indented source line
            blocks.append(('indent', [('regular', line[4:])]))
        elif section == 'Sources' and _SUBHEADING.fullmatch(line):  # readable view: a filing group
            blocks.append(('subheading', [('bold', line[2:-2])]))
        elif is_quote(line):
            if line == '>':
                blocks.append(('spacer', None))
            elif line.startswith('> - '):
                blocks.append(('quote_bullet', [('regular', line[4:])]))
            else:
                body = line[2:]
                blocks.append(('quote', [('bold', body[2:-2])] if body == _older_policy_line()
                               else [('regular', body)]))
        elif line.startswith('- '):
            blocks.append(('bullet', _inline(line[2:], kind_prefix=True)))
        elif line.startswith('  - '):  # readable view: a nested bullet
            blocks.append(('bullet2', _inline(line[4:])))
        elif _KIND_LINE.fullmatch(line):
            blocks.append(('kind', [('italic', line[1:-1])]))
        else:
            blocks.append(('body', _inline(line, kind_prefix=True)))
    return blocks


def _older_policy_line():
    from stock_mates.workbench.cli.render import OLDER_POLICY_NOTE
    return f'**{OLDER_POLICY_NOTE}**'


# --- PDF -------------------------------------------------------------------------------------------------------------

def _fonts():
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    registered = set(pdfmetrics.getRegisteredFontNames())
    faces = {}
    for face, file in FACES.items():
        name = _FONT_NAMES[face]
        if name not in registered:
            pdfmetrics.registerFont(TTFont(name, str(FONTS / file)))
        faces[face] = pdfmetrics.getFont(name)
    family = _FONT_NAMES['regular']
    addMapping(family, 0, 0, _FONT_NAMES['regular'])
    addMapping(family, 1, 0, _FONT_NAMES['bold'])
    addMapping(family, 0, 1, _FONT_NAMES['italic'])
    addMapping(family, 1, 1, _FONT_NAMES['bold'])
    return faces


_COLUMN_SHARES = {3: [0.5, 0.3, 0.2], 4: [0.34, 0.3, 0.2, 0.16], 5: [0.36, 0.17, 0.23, 0.15, 0.09]}


def _check_glyphs(faces, runs):
    """Refuse when any character lacks a glyph in the face that draws it (only plain spaces, tabs and line breaks
    are laid out rather than drawn)."""
    for face, text in runs:
        mapped = faces[face].face.charToGlyph
        if any(ord(ch) not in mapped for ch in text if ch not in ' \t\r\n'):
            raise ExportError('pdf_glyph_unavailable')


def pdf_from_markdown(text, *, title, footer, structure=None) -> bytes:
    """The PDF of one report's Markdown (see the module docstring); refuses ``pdf_glyph_unavailable``."""
    if not pdf_available():
        raise ExportError('pdf_export_unavailable')
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    faces = _fonts()
    blocks = _resolve_links(_blocks(text, structure))
    if len(blocks) > 1 and blocks[-1][0] == 'body' and blocks[-1][1] and blocks[-1][1][0][0] == 'italic':
        closing = ''.join(run[1] for run in blocks[-1][1])  # the closing notice already printed near the top is not
        if any(kind == 'quote' and ''.join(run[1] for run in content) == closing for kind, content in blocks[:-1]):
            blocks.pop()  # repeated: it would otherwise sit alone on a nearly empty last page
    runs = [('regular', footer), ('regular', title), ('regular', 'page 0123456789•◦')]
    for kind, content in blocks:
        if kind == 'table':
            runs.extend(run for row in content for cell in row for run in cell)
        elif content:
            runs.extend(content)
    _check_glyphs(faces, [('regular' if run[0] in ('link', 'anchor') else run[0], run[1]) for run in runs])

    family = _FONT_NAMES['regular']
    base = ParagraphStyle('base', fontName=family, bulletFontName=family, fontSize=10, leading=14, alignment=TA_LEFT,
                          spaceAfter=6)
    styles = {
        'title': ParagraphStyle('title', parent=base, fontSize=18, leading=23, spaceAfter=10),
        'heading': ParagraphStyle('heading', parent=base, fontSize=13, leading=17, spaceBefore=10, spaceAfter=6),
        'body': base,
        'kind': ParagraphStyle('kind', parent=base, textColor=colors.HexColor('#555555'), spaceAfter=2),
        'bullet': ParagraphStyle('bullet', parent=base, leftIndent=14, bulletIndent=4, spaceAfter=4),
        'bullet2': ParagraphStyle('bullet2', parent=base, leftIndent=28, bulletIndent=18, spaceAfter=3),
        'subheading': ParagraphStyle('subheading', parent=base, spaceBefore=6, spaceAfter=4),
        'quote': ParagraphStyle('quote', parent=base, leftIndent=12, borderPadding=(4, 6, 4, 6),
                                backColor=colors.HexColor('#F2F2F2'), spaceAfter=2),
        'quote_bullet': ParagraphStyle('quote_bullet', parent=base, leftIndent=24, bulletIndent=14,
                                       backColor=colors.HexColor('#F2F2F2'), spaceAfter=2),
        'indent': ParagraphStyle('indent', parent=base, fontSize=9, leading=12, leftIndent=18, spaceAfter=2),
        'indent_quote': ParagraphStyle('indent_quote', parent=base, fontSize=9, leading=12, leftIndent=30,
                                       textColor=colors.HexColor('#333333'), spaceAfter=2),
        'cell': ParagraphStyle('cell', parent=base, fontSize=9, leading=12, spaceAfter=0),
    }
    story = []
    width = LETTER[0] - 1.5 * inch
    for kind, content in blocks:
        if kind == 'spacer':
            story.append(Spacer(1, 4))
        elif kind == 'table':
            rows = [[Paragraph(_runs_to_markup(cell), styles['cell']) for cell in row] for row in content]
            shares = _COLUMN_SHARES.get(len(content[0]), [1 / len(content[0])] * len(content[0]))
            table = Table(rows, colWidths=[width * share for share in shares], repeatRows=1)
            table.setStyle(TableStyle([
                ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#BBBBBB')),
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#EEEEEE')),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ]))
            # One page when it fits (with the heading and intro lines just above it); a table longer than a page
            # splits with its header row repeated (repeatRows).
            lead = []
            for back in range(1, min(len(story), 4) + 1):  # only paragraphs, and only back to the nearest heading
                item = story[-back]
                if not isinstance(item, Paragraph):
                    break
                if item.style.name == 'heading':
                    lead = story[-back:]
                    del story[-back:]
                    break
            story.extend([KeepTogether([*lead, table]), Spacer(1, 8)])
        else:
            bullet = '•' if kind in ('bullet', 'quote_bullet') else '◦' if kind == 'bullet2' else None
            story.append(Paragraph(_runs_to_markup(content), styles[kind], bulletText=bullet))

    def on_page(canvas, doc):
        from reportlab.pdfbase.pdfmetrics import stringWidth
        page = f'page {doc.page}'
        room = LETTER[0] - 1.5 * inch - stringWidth(page, family, 8) - 12  # the footer never runs into the page number
        size = min(8.0, 8.0 * room / max(stringWidth(footer, family, 8), 1))
        canvas.saveState()
        canvas.setFillColor(colors.HexColor('#666666'))
        canvas.setFont(family, size)
        canvas.drawString(0.75 * inch, 0.5 * inch, footer)
        canvas.setFont(family, 8)
        canvas.drawRightString(LETTER[0] - 0.75 * inch, 0.5 * inch, page)
        canvas.restoreState()

    out = io.BytesIO()
    document = SimpleDocTemplate(out, pagesize=LETTER, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                                 topMargin=0.75 * inch, bottomMargin=0.85 * inch, title=title, author='',
                                 subject='', creator='Stock Mates', producer='Stock Mates', invariant=1)
    from reportlab.platypus.doctemplate import LayoutError
    try:
        document.build(story, onFirstPage=on_page, onLaterPages=on_page)
    except LayoutError:
        raise ExportError('pdf_layout_failed') from None
    return out.getvalue()
