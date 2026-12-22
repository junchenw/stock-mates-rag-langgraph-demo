"""#1567: a pool passage's money scale, the filing's own caption such as "(amounts in millions, except per share data)".

A scale needs evidence that its caption applies to the passage (S11). A passage whose text crosses an Item-title line
takes none; otherwise, in order: a caption in the passage's own section heading, else one in its own text (a table's
column-header caption counts; context lines that repeat the heading path are headings, not text), else its Item's
explicit declaration: a caption on the Item's title line, as an ancestor heading or as a line in an earlier chunk of the
Item, walking back never past the Item's start. Nothing else reaches another passage: a table's caption, a financial
statement's header and an Item's first chunk establish no wider scope, so an ambiguous scale stays unresolved. A caption
counts only as a money scale: no quantity noun (shares, units, members, ...) before the scale word, and either it names
dollars, amounts, $ or a per-share or par exception, or it stands alone on its line or heads a table row. A general
caption names no measure before its scale (only unaudited, amounts, dollars, U.S. or $); one that does, such as a
chart's "(Sales In Millions)", labels that measure in its own chunk only (S10), and an Item's declaration is always
general. Of a passage's own captions, a general one is shown over a measure's label and one that declares amounts over a
stand-alone label, the last of the best kind; captions naming two different scale words give none. The source text (the
heading path, or the source chunk's context and body) is sealed beside the pool.

#1571 (N1): where S11 sees no caption at all, a notes passage may take the financial statements' scale word, only when
the filing's own inline XBRL (the source's sealed ``xbrl_figures``) confirms every amount; a source without them gives
nothing. All of: (1) no caption of any kind in the passage's heading path from its Item down, its own text (repeated
heading lines aside), no Item-title line in its own text, and no packed sub-headings; (2) its nearest Item ancestor
heading is the financial-statements Item (a 10-Q's Item 1 or a 10-K's Item 8 naming financial statements), and its own
heading is no Item title; (3) every money caption in that Item's headings and chunk text (its sections by heading path,
and by position up to the next Item title) names one scale word, and one is a general caption that declares amounts: the
first such in document order is carried, sourced by its chunk's text, or for a section heading by the heading path of
the first chunk under it; (4) among the figures whose block offset lies inside the passage's own spans, there is a USD
figure and every figure is of a unit the caption's scale can stand beside: USD at that word's display scale (thousands
3, millions 6, billions 9; decimals never read); shares (with a share-count exception in the caption, "except share ..."
before any "per") or USD per share (with any share exception), each shown unscaled; or a pure figure that shows its own
percent sign; a day or any other unit refuses; every "$" amount in the body not followed by a scale word or a per-share
phrase ("per share", "a share", "/share") maps through its span to the offset where a USD figure with the same text
starts; and every other number in the body is such a figure by position or is clearly not money: its own percent sign or
scale word, a 1900-2099 year, an ungrouped number after a month name or a reference word (Note, Item, Part, ASC,
ASU, Topic, Section, Level) across spaces only, the passage's first or last prose line when it is only a number (a page
number; "Table of Contents" lines do not count when finding those lines), or an ungrouped number in a table cell that
holds a word outside letter markers such as "(a)" (a label); any other number may be money and refuses; (5) a number
before a share noun needs the share-count exception, a per-share "$" phrase a share exception of any kind, and any
other quantity noun refuses. N1 never changes a row S11 scaled.
"""
import re
from hashlib import sha256

_QTY_NOUNS = (r'shares?|units?|barrels?|boe|tons?|customers?|subscribers?|employees?|members?|memberships?|'
              r'square|feet|ounces?|MWh|gallons?')
_QTY = r'(?!\b(?:' + _QTY_NOUNS + r')\b)'
_CAPTION = re.compile(r'\((?:' + _QTY + r'[^()\n]){0,60}?\bin\s+(thousands|millions|billions)\b[^()\n]{0,80}\)', re.I)
_MONEY = re.compile(r'dollars|amounts|\$|except\s+(?:for\s+)?(?:per\b|share|par\b)', re.I)
_ITEM = re.compile(r'^\s*(?:PART\s+[IV]+\W+)?Item\s+\d+[A-Z]?\b', re.I)
_ITEM_LINE = re.compile(_ITEM.pattern, re.I | re.M)
_FURNITURE = re.compile(r'\s*(?:\d{1,4}|Table of Contents|HEADING\t.*)\s*', re.I)
_GENERAL = re.compile(r'[\s;,:$]*(?:(?:unaudited|amounts?|dollars?|U\.?S\.?)[\s;,:$]*)*in\s+', re.I)


def _captions(text):
    found = []
    for match in _CAPTION.finditer(text):
        start = text.rfind('\n', 0, match.start()) + 1
        end = text.find('\n', match.end())
        rest = text[match.end():len(text) if end < 0 else end]
        alone = text[start:match.start()].strip(' \t') == '' and (rest.strip(' \t:') == '' or rest.startswith('\t'))
        if _MONEY.search(match.group(0)) or alone:
            found.append(match)
    return found


def _general(match):
    """True when the caption names no measure before its scale word ("(amounts in millions)", "(Unaudited, in
    millions, ...)"); False for a measure's label such as "(Sales In Millions)"."""
    return _GENERAL.fullmatch(match.string, match.start() + 1, match.start(1)) is not None


def _declaration(title_line):
    """The general captions on an Item's title line, its explicit declaration for the whole Item."""
    return [m for m in _CAPTION.finditer(title_line) if _general(m)] if _ITEM.match(title_line) else []


def _crosses_items(text):
    """True when the text holds an Item-title line after other content (page numbers, "Table of Contents" and heading
    lines aside), or two Item-title lines: one caption cannot govern both Items' text."""
    lines = [line for line in text.split('\n') if line.strip() and not _FURNITURE.fullmatch(line)]
    starts = [n for n, line in enumerate(lines) if _ITEM.match(line)]
    return bool(starts) and (starts[0] > 0 or len(starts) > 1)


def _pick(found):
    """Of the captions found, the last general one that declares amounts (names dollars, amounts, $ or a per-share or
    par exception), else the last general one, else the last; None when there are none or they name two scale words.
    So a chart's label never stands in for the declaration beside it."""
    if not found or len({m.group(1).lower() for m in found}) > 1:
        return None
    best = [m for m in found if _general(m)] or found
    return ([m for m in best if _MONEY.search(m.group(0))] or best)[-1].group(0)


def chunk_text(chunk):
    return f'{chunk.context}\n{chunk.body}'


def _found(found, chunk_id, text):
    caption = _pick(found)
    return {} if caption is None else _fields(caption, chunk_id, text)


def scale_fields(chunk, source):
    """``{'scale', 'scale_source': {'chunk_id', 'ref'}, 'scale_source_text'}`` for a pool row, or ``{}``. ``ref`` is the
    sha256 of the source text; factor_candidates stores the text among the pool's bodies and expand_candidates checks
    that the caption is in it. The writer sees ``scale`` only."""
    return _caption_scale(chunk, source) or _statements_scale(chunk, source)


def _caption_scale(chunk, source):
    """S11: the passage's own heading, its own text, else its Item's declaration."""
    sections = {s.section_id: s for s in source.document.sections}
    path = sections[chunk.section_id].heading_path
    heading = '\n'.join(path)
    text = chunk_text(chunk)
    if _crosses_items(text):
        return {}
    if path and (found := _captions(path[-1])):
        return _found(found, chunk.chunk_id, heading)
    repeated = {f'HEADING\t{h}' for h in path}
    if found := _captions('\n'.join(line for line in text.split('\n') if line not in repeated)):
        return _found(found, chunk.chunk_id, text)
    for title in reversed(path[:-1]):
        if _ITEM.match(title):
            return _found(_declaration(title), chunk.chunk_id, heading)
    if _ITEM.search(chunk.body):
        return {}
    ordered = sorted(source.chunks, key=lambda c: (sections[c.section_id].ordinal, c.chunk_ordinal))
    at = next(i for i, c in enumerate(ordered) if c.chunk_id == chunk.chunk_id)
    item_section = sections[chunk.section_id].ordinal if path and _ITEM.search(path[-1]) else None
    for candidate in reversed(ordered[:at]):
        section = sections[candidate.section_id]
        if item_section is not None and section.ordinal < item_section:
            return {}
        if section.heading_path and _ITEM.search(section.heading_path[-1]):
            item_section = section.ordinal
        text = chunk_text(candidate)
        if starts := list(_ITEM_LINE.finditer(text)):
            line = text[text.rfind('\n', 0, starts[-1].end()) + 1:].split('\n', 1)[0]
            return _found(_declaration(line), candidate.chunk_id, text)
    return {}


def _fields(caption, chunk_id, text):
    return {'scale': caption, 'scale_source': {'chunk_id': chunk_id, 'ref': sha256(text.encode('utf-8')).hexdigest()},
            'scale_source_text': text}


# #1571 (N1): the financial statements' scale for a notes passage, behind a per-amount inline-XBRL gate.
_STATEMENTS_ITEM = {'10-Q': re.compile(r'^\s*(?:PART\s+I\W+)?Item\s+1\b[^\n]*\bfinancial\s+statements\b', re.I),
                    '10-K': re.compile(r'^\s*(?:PART\s+II\W+)?Item\s+8\b[^\n]*\bfinancial\s+statements\b', re.I)}
_POWER = {'thousands': 3, 'millions': 6, 'billions': 9}
_AMOUNT = re.compile(r'\$\s*\(?\s*(\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)')
_NOT_BARE = re.compile(r'\s*\)?\s*(?:(?:thousand|million|billion|trillion)s?\b|per\s+share\b|a\s+share\b|/\s*share\b)',
                       re.I)
_QUANTITY = re.compile(r'\d(?:[\d,]*\d)?(?:\.\d+)?\s+(?:(?:thousand|million|billion)\s+)?(' + _QTY_NOUNS + r')\b', re.I)
_SHARE_COUNT_EXCEPTION = re.compile(r'\bexcept\b(?:(?!\bper\b)[^)])*?\bshares?\b', re.I)
_SHARE_EXCEPTION = re.compile(r'\bexcept\b[^)]*\bshares?\b', re.I)
_PER_SHARE = re.compile(r'\s*\)?\s*(?:per\s+share\b|a\s+share\b|/\s*share\b)', re.I)
_NUMBER = re.compile(r'(?<![\w.,])(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?!\w|[.,]\d)')
_PERCENT_AFTER = re.compile(r'[ \t]*\)?[ \t]*(?:%|percent\b)', re.I)
_SCALE_AFTER = re.compile(r'[ \t]*(?:thousand|million|billion|trillion)s?\b', re.I)
_DOLLAR_BEFORE = re.compile(r'\$\s*\(?\s*$')
_MONTH_OR_REFERENCE_BEFORE = re.compile(
    r'\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|'
    r'Nov(?:ember)?|Dec(?:ember)?|Notes?|Items?|Parts?|ASC|ASU|Topics?|Sections?|Levels?)\.? *$', re.I)
_PAGE_NUMBER = re.compile(r'\s*\d{1,4}\s*')
_TABLE_OF_CONTENTS = re.compile(r'\s*Table of Contents\s*', re.I)
_MARKER = re.compile(r'\([A-Za-z]{1,4}\)')
_YEAR = re.compile(r'(?:19|20)\d\d')
_EVIDENCE: dict = {}


def _evidence(source):
    """The source's sealed figures indexed by block and by block offset, with a memo of its Items' statement
    captions; None when the source carries no figures."""
    figures = getattr(source, 'xbrl_figures', None)
    if not figures:
        return None
    key = (id(figures), id(source.document), id(source.chunks))
    entry = _EVIDENCE.get(key)
    if entry is None or any(a is not b for a, b in zip(entry['refs'], (figures, source.document, source.chunks))):
        if len(_EVIDENCE) >= 64:
            _EVIDENCE.clear()
        by_block = {}
        for row in figures:
            by_block.setdefault(row[0], []).append(row)
        entry = _EVIDENCE[key] = {'refs': (figures, source.document, source.chunks), 'by_block': by_block,
                                  'at': {(row[0], row[1]): row for row in figures}, 'items': {}}
    return entry


def _statements_caption(source, item, memo):
    """Rule 3: ``(caption, word, chunk_id, source_text)`` when every money caption in the Item's headings and chunk text
    names one scale word and one is a general caption that declares amounts (the first such in document order is
    carried), else None. The Item's sections are those under its heading path and, so that a statement header the
    extractor nested elsewhere still counts, every section from the Item's first up to the next Item title."""
    if item in memo:
        return memo[item]
    n = len(item)
    ordered = sorted(source.document.sections, key=lambda s: s.ordinal)
    inside = [tuple(s.heading_path[:n]) == item for s in ordered]
    first_at = inside.index(True)
    end = next((i for i in range(first_at, len(ordered)) if not inside[i] and ordered[i].heading_path
                and _ITEM.match(ordered[i].heading_path[-1])), len(ordered))
    sections = [s for i, s in enumerate(ordered) if inside[i] or first_at <= i < end]
    chunks = {}
    for chunk in sorted(source.chunks, key=lambda c: c.chunk_ordinal):
        chunks.setdefault(chunk.section_id, []).append(chunk)
    words, first = set(), None

    def under(path):
        """The heading-path text of the first chunk under a section heading, the caption's source."""
        holder = next((s for s in sections if tuple(s.heading_path[:len(path)]) == path and chunks.get(s.section_id)),
                      None)
        return None if holder is None else (chunks[holder.section_id][0].chunk_id, '\n'.join(holder.heading_path))

    for section in sections:
        own = section.heading_path[n:] if tuple(section.heading_path[:n]) == item else section.heading_path
        for heading in own:
            words |= {m.group(1).lower() for m in _captions(heading)}
        if own:
            for match in _captions(section.heading_path[-1]):
                if first is None and _general(match) and _MONEY.search(match.group(0)):
                    first = (match, under(tuple(section.heading_path)))
        for chunk in chunks.get(section.section_id, ()):
            text = chunk_text(chunk)
            for match in _captions(text):
                words.add(match.group(1).lower())
                if first is None and _general(match) and _MONEY.search(match.group(0)):
                    first = (match, (chunk.chunk_id, text))
    result = None
    if first is not None and first[1] is not None and len(words) == 1:
        result = (first[0].group(0), first[0].group(1).lower(), *first[1])
    memo[item] = result
    return result


def _statements_scale(chunk, source):
    """N1 (see the module docstring): the statements' caption for a financial-statements-Item passage whose own XBRL
    figures all confirm it, else ``{}``."""
    evidence = _evidence(source)
    form = source.metadata.form.removesuffix('/A')
    if evidence is None or form not in _STATEMENTS_ITEM or getattr(chunk, 'heading_paths', None) is not None:
        return {}
    sections = {s.section_id: s for s in source.document.sections}
    path = tuple(sections[chunk.section_id].heading_path)
    item = next((i for i in range(len(path) - 2, -1, -1) if _ITEM.match(path[i])), None)
    text = chunk_text(chunk)
    repeated = {f'HEADING\t{h}' for h in path}
    own = '\n'.join(line for line in text.split('\n') if line not in repeated)
    # Rules 1 and 2.
    if (item is None or _ITEM.match(path[-1]) or not _STATEMENTS_ITEM[form].match(path[item])
            or any(_CAPTION.search(t) for t in (*path[item:], own)) or _ITEM_LINE.search(own)):
        return {}
    statement = _statements_caption(source, path[:item + 1], evidence['items'])
    if statement is None:
        return {}
    caption, word, source_id, source_text = statement
    # Rules 4 and 5: every figure inside the passage's own spans is of a unit the caption can govern.
    spans = chunk.body_source_spans
    body = chunk.body
    raw = body.encode('utf-8')
    inside = [(span, row) for span in spans for row in evidence['by_block'].get(span.block_id, ())
              if span.source_start_utf8 <= row[1] < span.source_end_utf8]
    if not any(row[4] == 'USD' for _, row in inside):
        return {}
    for span, row in inside:
        if not _compatible(row, _POWER[word], caption, raw, span):
            return {}

    def figure_at(match, group):
        """The sealed figure that starts where ``match.group(group)`` starts, with the same text, else None."""
        start = len(body[:match.start(group)].encode('utf-8'))
        end = start + len(match.group(group).encode('utf-8'))
        span = next((s for s in spans if s.body_start_utf8 <= start and end <= s.body_end_utf8), None)
        row = None if span is None else evidence['at'].get(
            (span.block_id, span.source_start_utf8 + start - span.body_start_utf8))
        return row if row is not None and row[2] == match.group(group) else None

    per_share = False
    for match in _AMOUNT.finditer(body):
        if _PER_SHARE.match(body, match.end(1)):
            per_share = True  # a per-share "$" phrase, tagged or not, needs the caption's share exception
        if _NOT_BARE.match(body, match.end(1)):
            continue
        row = figure_at(match, 1)
        if row is None or row[4] != 'USD':
            return {}
    # Every other number is a sealed figure by position, or clearly not money: it shows its own percent sign or scale
    # word, is a year, follows a month name or a reference word (Note, Item, ASC, ...) across spaces and has no
    # thousands separator, stands alone on the passage's first or last prose line (a page number; "Table of Contents"
    # lines do not count when finding those), or has no thousands separator and sits in a table cell that holds a word
    # of two letters outside letter markers (a row or column label). Any other number may be money.
    table = chunk.body_kind == 'table'
    lines = [line for line in re.finditer(r'[^\n]+', body)
             if line.group(0) not in repeated and not _TABLE_OF_CONTENTS.fullmatch(line.group(0))]
    for at, line in enumerate(lines):
        edge = at in (0, len(lines) - 1)
        for match in _NUMBER.finditer(body, line.start(), line.end()):
            if not (figure_at(match, 0) is not None or _not_money(body, match, line, table, edge)):
                return {}
    # Rule 5: quantities.
    nouns = {m.group(1).lower() for m in _QUANTITY.finditer(own)}
    if nouns - {'share', 'shares'}:
        return {}
    if nouns and not _SHARE_COUNT_EXCEPTION.search(caption):
        return {}
    if per_share and not _SHARE_EXCEPTION.search(caption):
        return {}
    return _fields(caption, source_id, source_text)


def _compatible(row, power, caption, raw, span):
    """A figure the caption's scale can stand beside: USD at that scale; shares or USD per share shown unscaled where
    the caption excepts them; a pure figure that shows its own percent sign. Any other (day, other) is not."""
    unit, scale = row[4], row[3]
    if unit == 'USD':
        return scale == power
    if unit == 'shares':
        return scale == 0 and _SHARE_COUNT_EXCEPTION.search(caption) is not None
    if unit == 'USD/share':
        return scale == 0 and _SHARE_EXCEPTION.search(caption) is not None
    if unit == 'pure':
        end = span.body_start_utf8 + row[1] - span.source_start_utf8 + len(row[2].encode('utf-8'))
        return _PERCENT_AFTER.match(raw[end:end + 16].decode('utf-8', 'ignore')) is not None
    return False


def _not_money(body, match, line, table, edge):
    """An untagged number that is clearly not money: a "$" amount (judged by its own rule), one with its own percent
    sign or scale word, a year, a number without a thousands separator after a month name or a reference word across
    spaces only, a prose line that is only a number at the passage's first or last line (``edge``: a page number), or
    a number without a thousands separator in a table cell that holds a word outside letter markers like "(a)" (a
    label)."""
    start, end = match.start(), match.end()
    grouped = ',' in match.group(0)  # a comma-grouped number reads as an amount or a count wherever it sits
    if (_DOLLAR_BEFORE.search(body, line.start(), start) or _PERCENT_AFTER.match(body, end, line.end())
            or _SCALE_AFTER.match(body, end, line.end()) or _YEAR.fullmatch(match.group(0))
            or not grouped and _MONTH_OR_REFERENCE_BEFORE.search(body, line.start(), start)):
        return True
    if not table:
        return edge if _PAGE_NUMBER.fullmatch(line.group(0)) else _FURNITURE.fullmatch(line.group(0)) is not None
    if grouped:
        return False
    cell_start = max(body.rfind('\t', line.start(), start), line.start() - 1) + 1
    cell_end = body.find('\t', end, line.end())
    cell = _MARKER.sub(' ', body[cell_start:line.end() if cell_end < 0 else cell_end])
    return re.search(r'[A-Za-z]{2}', cell) is not None
