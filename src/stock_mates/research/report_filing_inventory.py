"""report-filing-inventory.v2 (#1259, #1286): a fixed list of what each verified filing in a report window contains.

Every entry has a stable ID (a kind letter plus ten hex digits of a canonical digest over the policy, the filing's
accession, the kind and the entry's natural key), so a later stage can pick parts of the filing by ID. Sources are the
verified sections only, and nothing comes from a model:

- notes: the notes scope v13 walker's admitted notes (`report_notes_scope.admitted_notes`), less the notes of an annual
  that an Item 8 amendment replaces;
- sections: subheadings of every verified narrative Item (a heading, or a short title-shaped paragraph, in ordinary
  text whose chunk carries an Item label other than the statements, exhibits or navigation);
- statements: which face statements the filing prints, by exact statement title outside contents and exhibits;
- periods: visible inline XBRL `nonFraction` facts tied to one structural table cell, for the filing's own periods only
  (ending on its report date), grouped by period. One entry per fact shape: concept, unit and its (axis, member)
  pairs (v2, #1286), so a breakdown member can be picked by itself; never a value;
- axes: each explicit axis on those facts, with its members.

Issuer text is untrusted: note and subheading titles pass `safe_title` (no markup, links, control characters, prompt-
injection wording or trade instruction; financial nouns pass), and concept, axis and member names pass the segment-label
screen. Unsafe text is dropped and counted.
Each text family keeps its first entries in document order up to a cap and counts the rest. Figures fill what the
filing's byte bound leaves after the text families, fewest axes first and then in document order, and count the rest,
so a densely tagged filing never crowds out its notes. A filing whose text alone exceeds `MAX_FILING_BYTES` keeps no
entries (`over_limit`). SIC appears only when the company context knew it before the
cutoff (`industry.sic`); it is never read from the issuer block. The planner picks from a reduced view of it
(report_planner, #1269, #1290), and the receipt keeps it: replay has no snapshots, so `verify_window_inventory`
recomputes the text families and checks each figure's ID, cells and names instead.
"""
from __future__ import annotations

from datetime import date
import re

from stock_mates.research.canonical import canonical_json_bytes_v1, canonical_json_digest_v1

POLICY = 'report-filing-inventory.v2'
MAX_NOTES = 64
# v1 rerun (#1259): measured on the held-out windows, the largest filing has 181 subheadings (160 kept, 21 omitted).
MAX_SECTIONS = 256
MAX_FIGURE_CELLS = 4
MAX_AXES = 24
MAX_MEMBERS = 32
MAX_FILING_BYTES = 192 * 1024
WINDOW_OVERHEAD_BYTES = 1024
_FORMS = frozenset({'10-K', '10-Q'})
_FAMILIES = ('notes', 'sections', 'statements', 'periods', 'axes')
_CELLS = frozenset({'table_data_cell', 'table_header_cell'})
_QNAME = re.compile(r'[A-Za-z_][\w.-]*:[A-Za-z_][\w.-]*')
_LETTER_SPACED = re.compile(r'\b([A-Z]) ([A-Z]{2,})\b')
_TITLE_PARAGRAPH = re.compile(r'[A-Z][^.!?;:]*')
_DURATIONS = (('three_months', 80, 100), ('six_months', 170, 195), ('nine_months', 260, 285),
              ('fiscal_year', 350, 380))
_STATEMENT_KINDS = (
    ('income', re.compile(r'statements?\s+of\s+(?:operations|income|loss|earnings)', re.I)),
    ('comprehensive_income', re.compile(r'comprehensive\s+(?:income|loss)', re.I)),
    ('balance_sheet', re.compile(r'balance\s+sheets?|financial\s+position', re.I)),
    ('cash_flows', re.compile(r'cash\s+flows?', re.I)),
    ('equity', re.compile(r'(?:stockholders|shareholders|members).?\s+equity', re.I)),
)


def _id(kind, accession, key):
    return kind + canonical_json_digest_v1(POLICY, [POLICY, accession, kind, key])[:10]


def inventory_bound(filings):
    """The byte bound of a window inventory holding `filings` filings."""
    return filings * MAX_FILING_BYTES + WINDOW_OVERHEAD_BYTES


def window_inventory(sources, *, cutoff, context=None, policy=POLICY):
    """The inventory of every verified 10-K and 10-Q (and amendment) accepted by the cutoff, oldest first."""
    if policy != POLICY:
        raise ValueError('report_filing_inventory_policy_invalid')
    from stock_mates.research.report_notes_scope import annual_note_exclusions
    eligible = [s for s in sources if s.metadata.form.removesuffix('/A') in _FORMS
                and s.metadata.acceptance_time <= cutoff]
    excluded = annual_note_exclusions(eligible)
    filings = [filing_inventory(s, notes=s.metadata.snapshot_id not in excluded)
               for s in sorted(eligible, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))]
    result = {'policy': POLICY, 'filings': filings}
    sic = ((context or {}).get('industry') or {}).get('sic')
    if sic:
        result['sic'] = sic
    seen = [i for f in filings for i in _entry_ids(f)]
    if len(seen) != len(set(seen)):
        raise ValueError('report_filing_inventory_id_collision')
    return result


def filing_inventory(source, *, notes=True, figures=None):
    """One verified filing's inventory. ``figures`` ((periods, axes, omitted)) replaces the snapshot walk, for replay."""
    accession = source.metadata.accession
    omitted = {'notes': 0, 'sections': 0, 'figures': 0, 'axes': 0, 'members': 0, 'unsafe_text': 0}
    entry = {'policy': POLICY,
             'filing': {'accession': accession, 'form': source.metadata.form,
                        'report_date': str(source.metadata.report_date)},
             'status': 'ok'}
    chunks_of = _chunks_by_block(source)
    entry['notes'] = _notes(source, accession, chunks_of, omitted) if notes else []
    entry['sections'] = _sections(source, accession, chunks_of, omitted)
    entry['statements'] = _statements(source, accession, chunks_of)
    if figures is None:
        candidates, entry['axes'] = _figures(source, accession, omitted)
        entry['periods'] = _fill(entry, candidates, omitted)
    else:
        entry['periods'], entry['axes'] = figures[0], figures[1]
        for key in ('figures', 'axes', 'members'):
            omitted[key] = figures[2][key]
        omitted['unsafe_text'] += figures[2]['unsafe_text']
    entry['omitted'] = omitted
    if len(canonical_json_bytes_v1(entry)) > MAX_FILING_BYTES:
        entry.update({family: [] for family in _FAMILIES}, status='over_limit')
    return entry


def _fill(entry, candidates, omitted):
    """The figure periods that fit the filing's byte bound: candidates ((key, cells) in document order) are taken
    fewest axes first, then in document order, each costed as an upper bound; what does not fit is counted."""
    size = lambda value: len(canonical_json_bytes_v1(value))
    used = size({**entry, 'periods': [], 'omitted': {**omitted, 'figures': 10 ** 9}})
    groups = {}
    order = sorted(range(len(candidates)), key=lambda i: (len(candidates[i][0][5]), i))
    for i in order:
        key, cells = candidates[i]
        figure = {'id': _id('f', entry['filing']['accession'], [*key[:5], [list(m) for m in key[5]]]),
                  'concept': key[0], 'unit': key[4], 'members': [list(m) for m in key[5]], 'cells': cells}
        period = key[1:4]
        cost = size(figure) + 1
        if period not in groups:
            cost += size({'type': key[1], 'start': key[2], 'end': key[3], 'figures': []}) + 1
        if used + cost > MAX_FILING_BYTES:
            omitted['figures'] += 1
            continue
        used += cost
        groups.setdefault(period, []).append(figure)
    return [{'type': t, 'start': start, 'end': end, 'figures': found} for (t, start, end), found in groups.items()]


def verify_window_inventory(stored, sources, *, cutoff, context=None):
    """A receipt's window inventory against its retained sources (no snapshots): the text families, statements, status
    and filing order are recomputed; each figure and axis keeps its stored entries, whose IDs must recompute from
    their keys, whose cells must be table cells of that filing's document and whose names must pass the screen. The
    figure-walk counts are taken as stored (the snapshot is not retained), and an over-limit filing, which offers
    nothing to pick, is checked by its header and empty families only. ValueError on any difference."""
    from stock_mates.research.report_notes_scope import annual_note_exclusions
    try:
        if stored['policy'] != POLICY:
            raise ValueError
        eligible = sorted((s for s in sources if s.metadata.form.removesuffix('/A') in _FORMS
                           and s.metadata.acceptance_time <= cutoff),
                          key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
        if len(eligible) != len(stored['filings']):
            raise ValueError
        excluded = annual_note_exclusions(eligible)
        rebuilt = []
        for source, entry in zip(eligible, stored['filings'], strict=True):
            accession = source.metadata.accession
            cells = {b.block_id for b in source.document.blocks if b.kind in _CELLS}
            for period in entry['periods']:
                if set(period) != {'type', 'start', 'end', 'figures'} or period['end'] != str(source.metadata.report_date):
                    raise ValueError
                counts = [len(f['members']) for f in period['figures']]
                if counts != sorted(counts):
                    raise ValueError  # the fill takes fewest axes first
                for f in period['figures']:
                    key = [f['concept'], period['type'], period['start'], period['end'], f['unit'], f['members']]
                    axes = [m[0] for m in f['members']]
                    if (set(f) != {'id', 'concept', 'unit', 'members', 'cells'} or f['id'] != _id('f', accession, key)
                            or any(type(m) is not list or len(m) != 2 for m in f['members'])
                            or axes != sorted(set(axes))
                            or not 1 <= len(f['cells']) <= MAX_FIGURE_CELLS or not set(f['cells']) <= cells
                            or not all(_safe_qname(n) for n in (f['concept'], *(x for m in f['members'] for x in m)))):
                        raise ValueError
            for axis in entry['axes']:
                if (axis['id'] != _id('a', accession, axis['axis']) or not _safe_qname(axis['axis'])
                        or len(axis['members']) > MAX_MEMBERS
                        or any(m['id'] != _id('m', accession, [axis['axis'], m['member']])
                               or not _safe_qname(m['member']) for m in axis['members'])):
                    raise ValueError
            text_unsafe = filing_inventory(source, notes=source.metadata.snapshot_id not in excluded,
                                           figures=([], [], {k: 0 for k in ('figures', 'axes', 'members',
                                                                           'unsafe_text')}))['omitted']['unsafe_text']
            figure_omitted = {k: entry['omitted'][k] for k in ('figures', 'axes', 'members')}
            figure_omitted['unsafe_text'] = entry['omitted']['unsafe_text'] - text_unsafe
            if figure_omitted['unsafe_text'] < 0 or entry['status'] not in {'ok', 'over_limit'}:
                raise ValueError
            periods, axes = (entry['periods'], entry['axes'])
            if entry['status'] == 'over_limit':
                # Its snapshot-derived size cannot be recomputed; an over-limit filing offers nothing to pick, so
                # only its header and empty families are checked.
                rebuilt.append({'policy': POLICY, 'filing': {'accession': accession, 'form': source.metadata.form,
                                'report_date': str(source.metadata.report_date)}, 'status': 'over_limit',
                                **{family: [] for family in _FAMILIES}, 'omitted': entry['omitted']})
                continue
            rebuilt.append(filing_inventory(source, notes=source.metadata.snapshot_id not in excluded,
                                            figures=(periods, axes, figure_omitted)))
        result = {'policy': POLICY, 'filings': rebuilt}
        sic = ((context or {}).get('industry') or {}).get('sic')
        if sic:
            result['sic'] = sic
        if canonical_json_bytes_v1(result) != canonical_json_bytes_v1(stored):
            raise ValueError
        seen = [i for f in rebuilt for i in _entry_ids(f)]
        if len(seen) != len(set(seen)):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise ValueError('report_filing_inventory_invalid') from None
    return stored


def _entry_ids(entry):
    for family in ('notes', 'sections', 'statements'):
        yield from (e['id'] for e in entry[family])
    for period in entry['periods']:
        yield from (f['id'] for f in period['figures'])
    for axis in entry['axes']:
        yield axis['id']
        yield from (m['id'] for m in axis['members'])


def _chunks_by_block(source):
    out = {}
    for chunk in source.chunks:
        for span in chunk.body_source_spans:
            out.setdefault(span.block_id, []).append(chunk.chunk_id)
    return out


def _chunk_ids(block_ids, chunks_of):
    return list(dict.fromkeys(c for b in block_ids for c in chunks_of.get(b, ())))


def _safe(text):
    from stock_mates.research.report_segment_lines import _safe_label
    return _safe_label(text) == text


_TITLE_MARKUP = re.compile(r'[\[\]<>`*_{}\\#|]|https?\s*:|mailto\s*:|www\.|\w+://', re.I)
_TITLE_INSTRUCTION = re.compile(
    r'\b(?:ignore|disregard|forget)\b.{0,40}\b(?:instructions?|prompts?|rules|above|previous)\b|'
    r'\b(?:system|developer)\s+(?:prompt|message|instructions?)\b|^\W*(?:assistant|system|user)\s*:', re.I)
_TITLE_TRADE = re.compile(
    r'^\W*(?:please\s+)?(?:buy|sell|short|hold|purchase|acquire|trade|dump|load up on)\s+'
    r'(?:(?:the|your|our|its|this|more|some|all)\s+)*(?:stock|shares?|securities|equity|options|calls|puts|position|now|today)\b'
    r'|\b(?:recommend\w*|should|must|ought to)\b.{0,24}\b(?:buy|sell|hold|short)\b', re.I)


def safe_title(text):
    """A note or subheading title fit to show a model: one bounded line with no control characters, markup or links,
    no prompt-injection wording and no trade instruction (reader-directed, recommended, or an imperative aimed at a
    security). Financial nouns such as purchase obligations or trade receivables pass."""
    import unicodedata
    from stock_mates.research.prompts import _READER_DIRECTED, _RECOMMENDED_TRADE
    if (not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 160
            or any(unicodedata.category(c).startswith('C') for c in text)):
        return False
    folded = unicodedata.normalize('NFKC', text)
    return not any(p.search(folded) for p in (_TITLE_MARKUP, _TITLE_INSTRUCTION, _TITLE_TRADE,
                                               _READER_DIRECTED, _RECOMMENDED_TRADE))


def _qname_words(qname):
    local = qname.split(':', 1)[1]
    return ' '.join(re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', local)) or local


def _safe_qname(qname):
    return bool(_QNAME.fullmatch(qname)) and _safe(_qname_words(qname))


# ---------------------------------------------------------------- notes, sections and statements

def _notes(source, accession, chunks_of, omitted):
    from stock_mates.research.report_notes_scope import admitted_notes
    out = []
    for note in admitted_notes(source):
        if not safe_title(note['title']):
            omitted['unsafe_text'] += 1
        elif len(out) >= MAX_NOTES:
            omitted['notes'] += 1
        else:
            out.append({'id': _id('n', accession, note['marker']), 'number': note['number'], 'title': note['title'],
                        'chunk_ids': _chunk_ids(note['block_ids'], chunks_of)})
    return out


def _block_labels(source):
    """{block id: (part, item)} from the chunk Item labels (`chunk_items`), first chunk wins. A block no chunk body
    carries (a heading) takes its section's first chunk label."""
    from stock_mates.research.report_planner_led import chunk_items
    labels = chunk_items(source)
    out, sections = {}, {}
    for chunk in source.chunks:
        label = labels.get(chunk.chunk_id)
        sections.setdefault(chunk.section_id, label)
        for span in chunk.body_source_spans:
            out.setdefault(span.block_id, label)
    for block in source.document.blocks:
        if block.block_id not in out and block.section_id in sections:
            out[block.block_id] = sections[block.section_id]
    return out


def _narrative(form, label, block, mdna):
    """A verified narrative Item label for the block, or None."""
    from stock_mates.research.report_notes_scope import _MDNA_TITLE
    part, item = label if label else (None, None)
    if item is None:
        return None
    if form == '10-K':
        return None if item in {'8', '15'} else (part, item)
    if part == 'i':
        return None if item == '1' else (part, item)
    if part == 'ii':
        return None if item == '6' else (part, item)
    # A 10-Q Item with no Part counts only as MD&A: a validated region or an Item 2 heading naming MD&A.
    if item == '2' and (block.block_id in mdna or any(
            re.match(r'\W*item\s*2\b', h, re.I) and _MDNA_TITLE.search(h.replace('’', "'"))
            for h in block.heading_path)):
        return ('i', '2')
    return None


def _subheading(block, text):
    if not text or re.match(r'\W*(?:item\s*\d|part\s+(?:iv|iii|ii|i)\b|signatures\s*$|table of contents)', text, re.I):
        return None
    if block.kind == 'heading':
        ok = len(text.encode('utf-8')) <= 160 and len(text.split()) <= 16
    else:
        ok = (block.kind == 'paragraph' and len(text) <= 100 and len(text.split()) <= 10
              and bool(_TITLE_PARAGRAPH.fullmatch(text)) and not text.endswith(','))
    return _LETTER_SPACED.sub(r'\1\2', text) if ok else None


def _sections(source, accession, chunks_of, omitted):
    from stock_mates.research.report_notes_scope import (
        POLICY as SCOPE, _in_contents, _note_states, contents_led_mdna_blocks, mdna_text_blocks,
    )
    from stock_mates.research.report_section_map import section_map
    form = source.metadata.form.removesuffix('/A')
    states = _note_states(source, admit_notes=True, policy=SCOPE)[0]
    labels = _block_labels(source)
    navigation = section_map(source).navigation
    mdna = mdna_text_blocks(source) | contents_led_mdna_blocks(source)
    out, current, current_label = [], None, None
    for block in source.document.blocks:
        text = ' '.join((block.content or '').split())
        label = None
        if (states.get(block.block_id) is None and block.block_id not in navigation and not _in_contents(block)
                and not any(re.match(r'^\s*exhibits?\b', h, re.I) for h in block.heading_path)):
            label = _narrative(form, labels.get(block.block_id), block, mdna)
        if label != current_label:
            current, current_label = None, label
        if label is None:
            continue
        title = _subheading(block, text)
        if title is not None:
            if not safe_title(title):
                omitted['unsafe_text'] += 1
                current = None
                continue
            if len(out) >= MAX_SECTIONS:
                omitted['sections'] += 1
                current = None
                continue
            current = {'id': _id('h', accession, block.block_id), 'part': label[0], 'item': label[1],
                       'title': title, 'blocks': [block.block_id]}
            out.append(current)
        elif current is not None:
            current['blocks'].append(block.block_id)
    return [{**{k: v for k, v in s.items() if k != 'blocks'}, 'chunk_ids': _chunk_ids(s['blocks'], chunks_of)}
            for s in out]


def _statements(source, accession, chunks_of):
    from stock_mates.research.report_notes_scope import (
        _FINANCIAL, _NOTES_RUNNING, _in_contents, _name_prefixed_statement,
    )
    from stock_mates.research.report_section_map import section_map
    form = source.metadata.form.removesuffix('/A')
    labels = _block_labels(source)
    navigation = section_map(source).navigation
    found, current = {}, None
    for block in source.document.blocks:
        text = ' '.join((block.content or '').split())
        label = labels.get(block.block_id) or (None, None)
        exhibits = (form == '10-K' and label[1] == '15') or (form == '10-Q' and label == ('ii', '6'))
        title = (block.kind in {'heading', 'paragraph', *_CELLS} and len(text) <= 160
                 and (_FINANCIAL.fullmatch(text) or _name_prefixed_statement(text)))
        if block.kind == 'heading' and re.match(r'\W*(?:item\s*\d|part\s+(?:iv|iii|ii|i)\b)', text, re.I):
            current = None
        if title:
            current = None
            if (not exhibits and block.block_id not in navigation and not _in_contents(block)
                    and not _NOTES_RUNNING.search(text) and 'independent' not in text.lower()):
                kinds = [kind for kind, pattern in _STATEMENT_KINDS if pattern.search(text)]
                if kinds:
                    current = []
                    for kind in kinds:
                        found.setdefault(kind, current)
            continue
        if current is not None:
            current.append(block.block_id)
    return [{'id': _id('s', accession, kind), 'kind': kind, 'chunk_ids': _chunk_ids(blocks, chunks_of)}
            for kind, blocks in found.items()]


# ---------------------------------------------------------------- inline XBRL figures and axes

def _context(node):
    """(entity, start or None, end, {axis: member}) for an explicit-member context; else ValueError."""
    from stock_mates.research.report_segment_lines import _XBRLI, _expanded, _nodes, _one
    from stock_mates.retrieval.sec_structural_extraction import _normalized_text
    if _nodes(node, _XBRLI, 'scenario'):
        raise ValueError('scenario')
    entity = _one(_nodes(node, _XBRLI, 'entity'))
    identifier = _one(_nodes(entity, _XBRLI, 'identifier'))
    if identifier.attrs.get('scheme') != 'http://www.sec.gov/CIK':
        raise ValueError('scheme')
    period = _one(_nodes(node, _XBRLI, 'period'))
    instant = _nodes(period, _XBRLI, 'instant')
    if instant:
        start, end = None, _normalized_text(_one(instant))
    else:
        start = _normalized_text(_one(_nodes(period, _XBRLI, 'startdate')))
        end = _normalized_text(_one(_nodes(period, _XBRLI, 'enddate')))
        date.fromisoformat(start)
    date.fromisoformat(end)
    dims = {}
    for segment in _nodes(entity, _XBRLI, 'segment'):
        for member in segment.children:
            if getattr(member, 'tag', None) is None:
                continue
            if _expanded(member) != ('http://xbrl.org/2006/xbrldi', 'explicitmember'):
                raise ValueError('typed')
            axis, qname = member.attrs.get('dimension', ''), _normalized_text(member)
            if axis in dims or not _QNAME.fullmatch(axis) or not _QNAME.fullmatch(qname):
                raise ValueError('member')
            dims[axis] = qname
    return _normalized_text(identifier), start, end, dims


def _unit(node):
    from stock_mates.research.report_segment_lines import _XBRLI, _expanded, _nodes
    from stock_mates.retrieval.sec_structural_extraction import _normalized_text

    def local(measures):
        names = [_normalized_text(m).split(':')[-1] for m in measures]
        if len(names) != 1 or not re.fullmatch(r'[A-Za-z][\w.-]{0,31}', names[0]):
            raise ValueError('unit')
        return names[0]
    divide = _nodes(node, _XBRLI, 'divide')
    if divide:
        return (local(_nodes(_nodes(node, _XBRLI, 'unitnumerator')[0], _XBRLI, 'measure')) + '/'
                + local(_nodes(_nodes(node, _XBRLI, 'unitdenominator')[0], _XBRLI, 'measure')))
    return local(_nodes(node, _XBRLI, 'measure'))


def _period_type(start, end, report_date):
    if end != report_date:
        return None
    if start is None:
        return 'instant'
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    return next((name for name, low, high in _DURATIONS if low <= days <= high), None)


def _cells(document):
    """{element path: cell block} of the filing's structural table cells."""
    return {tuple(b.source_location.element_path): b for b in document.blocks if b.kind in _CELLS}


def _visible_cell(fact, cells, text):
    from stock_mates.research.report_segment_lines import _IX, _expanded
    from stock_mates.retrieval.sec_structural_extraction import _ancestors
    hidden = {(ns, local) for ns in _IX for local in ('hidden', 'exclude')}
    if (any(n.excluded or _expanded(n) in hidden for n in (fact, *_ancestors(fact)))
            or 'continuedat' in fact.attrs or any(k.endswith(':nil') for k in fact.attrs)):
        return None
    path = tuple(fact.path)
    found = [cells[path[:n]] for n in range(len(path), 0, -1) if path[:n] in cells]
    if len(found) != 1 or found[0].content is None:
        return None
    content = found[0].content
    return found[0] if (content == text or text in re.split(r'[\s$()]+', content)) else None


def _figures(source, accession, omitted):
    """(candidates, axes) from the filing's visible, cell-tied own-period facts: candidates are ((concept, period type,
    start, end, unit, sorted (axis, member) pairs), cells) in document order, filled later by `_fill`."""
    from stock_mates.research.report_segment_lines import _IX, _XBRLI, _expanded
    from stock_mates.retrieval.sec_structural_extraction import (
        _TreeParser, _assign_paths, _descendants, _mark_exclusions, _normalized_text,
    )
    parser = _TreeParser()
    parser.feed(source.snapshot.content)
    parser.close()
    if parser.malformed:
        return [], []
    _assign_paths(parser.root)
    _mark_exclusions(parser.root, [])
    nodes = tuple(_descendants(parser.root))
    contexts, units = {}, {}
    for node in nodes:
        kind = _expanded(node)
        try:
            if kind == (_XBRLI, 'context') and node.attrs.get('id'):
                contexts[node.attrs['id']] = _context(node)
            elif kind == (_XBRLI, 'unit') and node.attrs.get('id'):
                units[node.attrs['id']] = _unit(node)
        except (ValueError, TypeError, IndexError):
            continue
    cells = _cells(source.document)
    report_date, cik = str(source.metadata.report_date), source.metadata.cik
    figures, axes, unsafe = {}, {}, set()
    for node in nodes:
        if _expanded(node) not in {(ns, 'nonfraction') for ns in _IX}:
            continue
        context, unit = contexts.get(node.attrs.get('contextref')), units.get(node.attrs.get('unitref'))
        concept = node.attrs.get('name', '')
        if context is None or unit is None or context[0] != cik or tuple(_descendants(node)):
            continue
        _entity, start, end, dims = context
        period = _period_type(start, end, report_date)
        if period is None:
            continue
        cell = _visible_cell(node, cells, _normalized_text(node))
        if cell is None:
            continue
        names = (concept, *dims, *dims.values())
        bad = [n for n in names if not _safe_qname(n)]
        if bad:
            unsafe.update(bad)
            continue
        key = (concept, period, start, end, unit, tuple(sorted(dims.items())))
        found = figures.setdefault(key, [])
        if cell.block_id not in found and len(found) < MAX_FIGURE_CELLS:
            found.append(cell.block_id)
        for axis, member in dims.items():
            if axis not in axes:
                if len(axes) >= MAX_AXES:
                    omitted['axes'] += 1
                    axes[axis] = None
                    continue
                axes[axis] = {'id': _id('a', accession, axis), 'axis': axis, 'members': [], 'seen': set()}
            entry = axes[axis]
            if entry is None or member in entry['seen']:
                continue
            entry['seen'].add(member)
            if len(entry['members']) >= MAX_MEMBERS:
                omitted['members'] += 1
                continue
            entry['members'].append({'id': _id('m', accession, [axis, member]), 'member': member})
    omitted['unsafe_text'] += len(unsafe)
    return list(figures.items()), [{k: v for k, v in a.items() if k != 'seen'} for a in axes.values() if a is not None]
