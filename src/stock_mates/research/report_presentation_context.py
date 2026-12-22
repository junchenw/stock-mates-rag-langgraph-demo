"""The presentation context of one block of a parsed filing document (#1605): facts only.

Given the structural document a receipt already seals (``retain_sources`` keeps the full parsed document), this reads
how the issuer presents a figure: the table cell that holds it, that cell's row label, and the nearest title line
before its table with the kind of title it is (a primary statement, a note, MD&A). It reads only the sealed document,
so runtime and offline replay give the same answer. It decides nothing: each consumer owns its own rules.
"""
from __future__ import annotations

import re

# The title look-back: the nearest short heading or paragraph line before a table that names a kind of title, at most
# TITLE_LOOKBACK heading or paragraph blocks back; past that, the cell's own heading path decides.
TITLE_LOOKBACK = 12
TITLE_MAX_CHARS = 160
_CELLS = ('table_data_cell', 'table_header_cell')
_LINES = ('paragraph', 'heading')
_PREFIXES = ('the', 'interim', 'condensed', 'consolidated', 'combined', 'unaudited')
_STATEMENT_BODY = re.compile(r'operations|income|earnings|cashflow|financialposition|financialcondition|comprehensive')


def _squeezed(text):
    """Lower case with every non-letter, non-digit removed: some issuers letter-space their titles."""
    return re.sub(r'[^a-z0-9]', '', (text or '').lower())


def title_class(text):
    """'statement', 'note', 'mdna' or None for one title line."""
    line = _squeezed(text)
    changed = True
    while changed:
        changed = False
        for word in _PREFIXES:
            if line.startswith(word):
                line, changed = line[len(word):], True
    if line.startswith('balancesheet') or (line.startswith(('statementof', 'statementsof'))
                                          and _STATEMENT_BODY.search(line[:90])):
        return 'statement'
    if line.startswith('notesto') or re.match(r'note\d', line) or re.match(r'\d{1,2}[a-z]', line):
        return 'note'
    if 'managementsdiscussion' in line or re.match(r'item(2|7|7a)(?![0-9])', line):
        return 'mdna'
    return None


def heading_path_class(heading_path):
    """The title kind that appears last in a heading path, or 'other'."""
    kind = 'other'
    for heading in heading_path or ():
        kind = title_class(heading) or kind
    return kind


def fact_cell(document, path, text):
    """The one table cell whose element path holds ``path`` and whose content is ``text`` or holds it as a token
    around spaces, "$" and parentheses; None otherwise."""
    cells = [b for b in document.blocks if b.kind in _CELLS
             and list(path[:len(b.source_location.element_path)]) == list(b.source_location.element_path)]
    if len(cells) != 1 or cells[0].content is None:
        return None
    content = cells[0].content
    return cells[0] if content == text or text in re.split(r'[\s$()]+', content) else None


def row_label(document, cell):
    """The row label of a table cell: the first cell to its left in the same row that holds a letter, or None."""
    row = sorted((b for b in document.blocks if b.kind in _CELLS and b.row_block_id == cell.row_block_id),
                 key=lambda b: b.logical_column)
    labels = [b.content for b in row if b.logical_column < cell.logical_column
              and b.content and re.search(r'[A-Za-z]', b.content)]
    return ' '.join(labels[0].split()) if labels else None


def title_location(document, cell):
    """(kind, title line) of the table holding ``cell``: the nearest title line within the look-back, else the cell's
    heading path with no line."""
    order = {b.block_id: i for i, b in enumerate(document.blocks)}
    start = order.get(cell.table_block_id, order[cell.block_id])
    seen = 0
    for block in reversed(document.blocks[:start]):
        if block.kind not in _LINES:
            continue
        seen += 1
        line = ' '.join((block.content or '').split())
        if len(line) < TITLE_MAX_CHARS and title_class(line):
            return title_class(line), line
        if seen >= TITLE_LOOKBACK:
            break
    return heading_path_class(cell.heading_path), None


# #1608: the notes section's scale caption. After a "Notes to ... financial statements" title line, before note 1, the
# first caption-only line ("(in thousands, except ...)") within NOTES_CAPTION_WINDOW heading or paragraph lines, with no
# table between; a caption on the title line itself counts. The region runs to the next Item title (or the next distinct
# notes title); a repeated notes title inside one Item (a running page header) starts no new region. A caption that names
# two scale words, or a statement or MD&A title, gives none.
NOTES_CAPTION_WINDOW = 6
_NOTES_CAPTION = re.compile(r'\s*\([^()]*?\bin\s+(?:thousands|millions|billions)\b[^()]*\)\s*', re.I)
_NOTES_TITLE = re.compile(r'(?:the)?(?:interim|condensed|consolidated|combined|unaudited)*notesto(?:the)?'
                          r'(?:interim|condensed|consolidated|combined|unaudited)*financialstatements')
_TABLE_KINDS = ('table', 'table_row', 'table_data_cell', 'table_header_cell')


def _scale_words(text):
    return {w.lower() for w in re.findall(r'\bin\s+(thousands|millions|billions)\b', text, re.I)}


def _notes_regions(document):
    from stock_mates.research.report_scale import _ITEM
    blocks = document.blocks
    titles, last = [], None
    for i, block in enumerate(blocks):
        if block.kind not in _LINES or not block.content:
            continue
        if _ITEM.match(block.content):
            last = None
        elif len(block.content) < 200 and _NOTES_TITLE.match(squeezed := _squeezed(block.content)) and squeezed != last:
            titles.append(i)
            last = squeezed
    regions = []
    for n, at in enumerate(titles):
        end = titles[n + 1] if n + 1 < len(titles) else len(blocks)
        end = next((j for j in range(at + 1, end) if blocks[j].kind in _LINES and blocks[j].content
                    and _ITEM.match(blocks[j].content)), end)
        caption = None
        if own := _NOTES_CAPTION.search(blocks[at].content):
            caption = (own.group(0).strip(), at)
        seen = 0
        for j in range(at + 1, end):
            if caption is not None:
                break
            block = blocks[j]
            if block.kind in _TABLE_KINDS:
                break
            if block.kind not in _LINES or not block.content:
                continue
            seen += 1
            line = ' '.join(block.content.split())
            if re.match(r'(?:note)?1(?![0-9])[a-z]', _squeezed(line)):
                break
            if _NOTES_CAPTION.fullmatch(line) and title_class(line) is None:
                caption = (line, j)
            elif seen >= NOTES_CAPTION_WINDOW:
                break
        if caption is not None and len(_scale_words(caption[0])) == 1:
            regions.append((at, end, *caption))
    return regions


def notes_caption(document, block_id):
    """The notes scale caption governing a block: ``{'caption', 'caption_block_id', 'notes_block_id', 'end_block_id'}``
    (the end block is the first block past the region, or None at the document's end), or None. Facts only."""
    order = next((i for i, b in enumerate(document.blocks) if b.block_id == block_id), None)
    if order is None:
        return None
    for at, end, caption, caption_at in _notes_regions(document):
        if at < order < end:
            blocks = document.blocks
            return {'caption': caption, 'caption_block_id': blocks[caption_at].block_id,
                    'notes_block_id': blocks[at].block_id,
                    'end_block_id': blocks[end].block_id if end < len(blocks) else None}
    return None
