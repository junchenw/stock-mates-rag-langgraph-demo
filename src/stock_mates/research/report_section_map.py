"""report-notes-scope.v13 (#1252, kept by v14): one fail-closed map from a 10-Q's blocks to (Part, Item).

Built once per filing from its verified structural document and read by every stage that reads Item labels: eligibility
and notes scope, foundation, figure, area and must-keep rows, company context and coverage. It only fills blocks whose
section heading path names no Item, so a heading-labelled section never changes Item except under a numbered Item
heading (step 3). Ambiguous means unmapped. 10-Ks
are left to the annual layout rules (#962, #1126, #1128), which already label every retained unlabelled annual.

1. Navigation. A table with at least three Item rows and at least two page-number cells is an index or contents table,
   whether or not it sits under a "table of contents" heading. Its rows never set a body Item and are never openers.
2. Body Item rows. A heading, or a label cell leading a row of at most two non-empty cells, printing `Item N`, outside
   navigation. The Part is the last body Part marker; a filing printing none starts in Part I and moves to Part II
   once, when the Item order falls. Items must be valid 10-Q Items in strictly increasing order across the filing (a repeated
   Item or a revisited Part is ambiguous), or this step maps nothing; its Item rows and Part markers still end extents.
3. The filing's own captions. Each navigation Item row's caption, and each following page-numbered sub-row's caption in
   the same table, names that Item. A body title (a heading, a short paragraph, or a short cell alone in its row)
   whose folded text equals a caption exactly once in the body opens that Item. Under a statement heading path only the
   Item row's caption prefixed by its own number (`2.`, `Item 2.`) opens it. A caption naming two Items, or openers
   whose Items are not one contiguous run each, map nothing from this step. Inside a heading-labelled section only such
   a numbered heading opens, and its extent overrides the label inherited from an ancestor heading (a "2. MD&A"
   heading printed under "Item 1. Financial Statements").
4. Extent. A label runs to the next opener, body Item row, Part marker, signatures heading, navigation block or
   heading-labelled section. A label other than Part I Item 1 (the statements) also ends at a statement, notes or
   auditor-report title or a short valid note title, so statements never inherit a narrative label.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata

_ITEM_LABEL = re.compile(r'^\W*items?\s*(\d{1,2}[a-z]?)\b\.?\s*[:\-–—]?\s*(.*)$', re.I | re.S)
_PART_LABEL = re.compile(r'^\W*part\s+(iv|iii|ii|i)\b', re.I)
_PAGE = re.compile(r'^(?:pages?\s+)?(?:[A-Z]-)?\d{1,3}(?:\s*(?:[-–,]|and|to)\s*(?:[A-Z]-)?\d{1,3})*$', re.I)
_HEADING_ITEM = re.compile(r'\bitem\s+\d', re.I)
_NUMBER_PREFIX = re.compile(r'^\W*(?:items?\s*)?(\d{1,2}[a-z]?)\s*[.:\-–—]\s*(.*)$', re.I | re.S)
_TRAILER = re.compile(r'\s*\((?:unaudited|continued)\)\s*$', re.I)
_CELLS = frozenset({'table_data_cell', 'table_header_cell'})
_TITLE_BYTES = 160
_QUARTER = {'i': ('1', '2', '3', '4'), 'ii': ('1', '1a', '2', '3', '4', '5', '6')}
_STATEMENTS = ('i', '1')


@dataclass(frozen=True)
class SectionMap:
    labels: dict           # block_id -> (part, item) for mapped blocks
    navigation: frozenset  # block ids of index and contents tables
    openers: frozenset     # block ids that open a mapped label (body Item rows and caption openers)
    overridden: frozenset = frozenset()  # mapped blocks inside a heading-labelled section (numbered Item headings)

    def chunk_label(self, chunk):
        """The chunk's (part, item) when every body span carries the same mapped label, else None. Part I Item 1 (the
        statements) only bounds other labels; readers never see it, so notes keep their own legal and debt rules."""
        found = {self.labels.get(span.block_id) for span in chunk.body_source_spans}
        label = next(iter(found)) if len(found) == 1 else None
        return None if label == _STATEMENTS else label

    def chunk_override(self, chunk):
        """The mapped label of a chunk wholly inside one numbered-heading override, which replaces its inherited
        heading-path label; else None."""
        if chunk.body_source_spans and all(span.block_id in self.overridden for span in chunk.body_source_spans):
            return self.chunk_label(chunk)
        return None

    def narrative(self, block_id):
        """A mapped block outside the statements (Part I Item 1) and exhibits (Part II Item 6)."""
        label = self.labels.get(block_id)
        return label is not None and label not in {_STATEMENTS, ('ii', '6')}


_CACHE: dict = {}


def section_map(source) -> SectionMap:
    """The filing's map, built once per document (keyed by snapshot, digest and identity; the cache holds the document)."""
    document = source.document
    key = (getattr(document, 'snapshot_id', None), getattr(document, 'document_digest', None), id(document))
    if key not in _CACHE or _CACHE[key][0] is not document:  # the cache holds the document, so an id is never reused
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = (document, _build(document) if source.metadata.form.removesuffix('/A') == '10-Q'
                       else SectionMap({}, frozenset(), frozenset()))
    return _CACHE[key][1]


def _text(block):
    return ' '.join((block.content or '').split())


def _fold(text):
    text = unicodedata.normalize('NFKC', text).replace('’', "'")
    return re.sub(r'[^a-z0-9&]+', '', _TRAILER.sub('', text).lower())


def _order(part, item):
    if part in _QUARTER and item in _QUARTER[part]:
        return (('i', 'ii').index(part), _QUARTER[part].index(item))
    return None


def _rows(blocks):
    tables = defaultdict(lambda: defaultdict(list))
    for block in blocks:
        if block.kind in _CELLS:
            tables[block.table_block_id][block.row_block_id].append(block)
    return tables


def _navigation(tables):
    navigation = {}
    for table, rows in tables.items():
        items = sum(any(_ITEM_LABEL.match(_text(c)) for c in cells) for cells in rows.values())
        pages = sum(any(_PAGE.fullmatch(_text(c)) for c in cells) for cells in rows.values())
        if items >= 3 and pages >= 2:
            navigation[table] = rows
    return navigation


def _captions(navigation):
    """{folded caption: (label, number-prefixed Item row caption?)}; a caption naming two Items is dropped."""
    found, dropped = {}, set()
    for rows in navigation.values():
        part, last, entries, valid, current = 'i', None, [], True, None
        for cells in rows.values():
            texts = [_text(c) for c in cells if _text(c)]
            if not texts:
                continue
            item = next((m for t in texts if (m := _ITEM_LABEL.match(t))), None)
            if item is None and (marker := next((m for t in texts if (m := _PART_LABEL.match(t))), None)):
                part = marker[1].lower()
                continue
            words = [t for t in texts if not _PAGE.fullmatch(t) and not _ITEM_LABEL.match(t) and re.search('[A-Za-z]', t)]
            if item is not None:
                number = item[1].lower()
                if part == 'i' and last is not None and (_order('i', number) is None or _order('i', number) < last):
                    part = 'ii'
                order = _order(part, number)
                if order is None or (last is not None and order <= last):
                    valid = False
                    break
                last, current = order, (part, number)
                caption = item[2].strip() or (words[0] if words else '')
                if caption:
                    entries.append((_fold(caption), current, True))
            elif current is not None and words and any(_PAGE.fullmatch(t) for t in texts) and len(words) == 1:
                entries.append((_fold(words[0]), current, False))
        if not valid:
            continue
        for caption, label, item_row in entries:
            if label is None or len(caption) < 6:
                continue
            if caption in found and found[caption][0] != label:
                dropped.add(caption)
            found.setdefault(caption, (label, item_row))
    return {k: v for k, v in found.items() if k not in dropped}


def _build(document):
    from stock_mates.research.report_notes_scope import (
        _FINANCIAL, _NOTE, _STATEMENT_NAME, _name_prefixed_statement,
    )
    blocks = document.blocks
    tables = _rows(blocks)
    navigation_tables = _navigation(tables)
    navigation = frozenset(b.block_id for b in blocks
                           if getattr(b, 'table_block_id', None) in navigation_tables or b.block_id in navigation_tables)
    sections = {s.section_id: any(_HEADING_ITEM.search(h) for h in s.heading_path) for s in document.sections}
    unlabelled = {b.block_id for b in blocks if not sections.get(b.section_id, False)}
    inherited = {s.section_id: next((h for h in reversed(s.heading_path) if _HEADING_ITEM.search(h)), None)
                 for s in document.sections}

    def statement_title(block, text):
        return bool(block.kind in {'heading', 'paragraph', *_CELLS} and _FINANCIAL.fullmatch(text)
                    or block.kind == 'heading' and len(text) <= _TITLE_BYTES and _STATEMENT_NAME.search(text)
                    or _name_prefixed_statement(text))

    # Step 2: body Item rows and Part markers, in document order.
    candidates = []  # (block_id, 'part' | 'item', value) in document order, valid or not
    for block in blocks:
        if block.block_id in navigation:
            continue
        text = _text(block)
        if not text or len(text.encode('utf-8')) > 256:
            continue
        if block.kind in {'heading', *_CELLS} and (marker := _PART_LABEL.match(text)):
            if block.kind == 'heading' or _leads_row(block, tables):
                candidates.append((block.block_id, 'part', marker[1].lower()))
            continue
        match = _ITEM_LABEL.match(text)
        if match is None or block.kind not in {'heading', *_CELLS} or block.kind in _CELLS and not _leads_row(block, tables):
            continue
        candidates.append((block.block_id, 'item', match[1].lower()))
    boundaries, part, last, valid = {}, 'i', None, True
    marked = any(kind == 'part' for _, kind, _ in candidates)  # Part II is inferred only when no Part is printed
    for key, kind, value in candidates:
        if kind == 'part':
            part = value  # the order runs across Parts, so a repeated Part marker never resets it
            continue
        if not marked and part == 'i' and last is not None and (_order('i', value) is None or _order('i', value) < last):
            part = 'ii'
        order = _order(part, value)
        if order is None or (last is not None and order <= last):
            valid = False
            break
        last = order
        boundaries[key] = (part, value)
    if not valid:
        boundaries = {}
    parts = {key for key, kind, _ in candidates if kind == 'part'}
    # Every Item row and Part marker ends an extent, even when this step refuses to label from them.
    stops = {key for key, kind, _ in candidates if kind == 'item'}
    # A label cell's row (its caption cell) belongs to the opener.
    rowmates = frozenset(c.block_id for b in blocks if b.block_id in boundaries and b.kind in _CELLS
                         for c in tables[b.table_block_id][b.row_block_id])

    # Step 3: caption openers from the filing's own navigation.
    captions = _captions(navigation_tables)
    hits = defaultdict(list)
    for block in blocks:
        if block.block_id in navigation or block.block_id in boundaries:
            continue
        text = _text(block)
        if not text or len(text.encode('utf-8')) > _TITLE_BYTES:
            continue
        if block.kind in _CELLS and not _alone(block, tables):
            continue
        if block.kind not in {'heading', 'paragraph', *_CELLS}:
            continue
        folded = _fold(text)
        if folded in captions:
            hits[folded].append((block, False))
        elif (number := _NUMBER_PREFIX.match(text)) and (folded := _fold(number[2])) in captions:
            label, item_row = captions[folded]
            if item_row and label[1] == number[1].lower():
                hits[folded].append((block, True))
    openers = {}
    for caption, found in hits.items():
        if len(found) != 1:
            continue
        block, numbered = found[0]
        if block.block_id not in unlabelled and not (
                numbered and block.kind == 'heading' and not _HEADING_ITEM.search(_text(block))
                and captions[caption][0] != _STATEMENTS):
            continue  # inside a heading-labelled section only an "N." heading, never the statements, may open (override)
        financial_path = any(_FINANCIAL.fullmatch(h) or len(h) <= _TITLE_BYTES and _STATEMENT_NAME.search(h)
                             for h in block.heading_path[:-1] if block.kind == 'heading') or any(
            _FINANCIAL.fullmatch(h) or len(h) <= _TITLE_BYTES and _STATEMENT_NAME.search(h)
            for h in block.heading_path if block.kind != 'heading')
        if financial_path and not numbered:
            continue
        openers[block.block_id] = captions[caption][0]
    position = {b.block_id: i for i, b in enumerate(blocks)}
    run = [openers[k] for k in sorted(openers, key=position.get)]
    seen, previous = set(), None
    for label in run:
        if label != previous:
            if label in seen:
                openers = {}
                break
            seen.add(label)
            previous = label

    # Step 4: extents. An opener inside a heading-labelled section overrides the inherited label for its own extent.
    labels, current, override, overridden = {}, None, None, set()  # override: the inherited Item heading it replaces
    for block in blocks:
        key, text = block.block_id, _text(block)
        if override is not None and inherited.get(block.section_id) != override:
            current, override = None, None  # an override ends where the inherited Item heading changes
        if key in navigation or key in parts or key in stops and key not in boundaries:
            current, override = None, None
            continue
        if block.kind == 'heading' and text.lower() == 'signatures':
            current, override = None, None
            continue
        if key in boundaries or key in openers:
            current = boundaries.get(key) or openers[key]
            override = inherited.get(block.section_id) if key in openers and key not in unlabelled else None
        elif key not in unlabelled and override is None:
            current = None
            continue
        elif current is not None and current != _STATEMENTS and (
                statement_title(block, text)
                or block.kind in {'heading', 'paragraph'} and len(text.encode('utf-8')) <= 120
                and (note := _NOTE.fullmatch(text)) and not re.search(r'[.!?;]', note[2])):
            current, override = None, None
            continue
        if current is not None and (key in unlabelled or override is not None):
            labels[key] = current
            if key not in unlabelled:
                overridden.add(key)
    return SectionMap(labels, navigation, frozenset(boundaries) | frozenset(openers) | rowmates, frozenset(overridden))


def _leads_row(block, tables):
    cells = [c for c in tables[block.table_block_id][block.row_block_id] if _text(c)]
    return bool(cells) and cells[0].block_id == block.block_id and len(cells) <= 2


def _alone(block, tables):
    cells = [c for c in tables[block.table_block_id][block.row_block_id] if _text(c)]
    return len(cells) == 1
