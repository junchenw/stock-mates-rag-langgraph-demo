"""Operating income checked against the issuer's presented row label (#1605, key metrics v11).

companyfacts keeps a fact's concept, period and value but drops the row label, table and place the issuer printed it
in, so an issuer can tag a non-standard measure with ``OperatingIncomeLoss`` and the report would assert the standard
meaning. Each retained operating-income observation is located in the same accession's verified primary document
(concept, period, value with scale and sign, no dimension, visible) and given one state:

* ``verified``: an operating-income label on a primary financial statement, which governs when present; with no
  statement occurrence, every non-generic label is an operating-income label (rev1 rule 4: some issuers' statement
  titles are not recognised by the title look-back, and their correct labels must stay verified).
* ``conflicting``: a non-generic label that is not an operating-income label (a qualified measure such as
  "Adjusted operating income", another measure, a segment total). The value is never used as operating income.
* ``unverified``: the document is not among the report's sources, the fact is not located in a table, every label
  is generic ("Total" or blank). The value is kept and marked; it is never described as absent.

An operating-income label is a whole-label match of a closed phrase grammar (``_OPERATING``), never a substring:
"Operating expenses", "Operating revenues", "Net cash provided by operating activities" and "Income from continuing
operations" are not operating-income labels.

Owner exception (Chen, 20 Dec 2026, #1604 rev1 decision D1a): on the development set this rule changes one issuer
(DEV-21, whose ``OperatingIncomeLoss`` fact is a segment-note adjusted-earnings total with no statement line), so it
is shipped as a rule that fires on one development issuer. It is checked on every development receipt and every sweep
issuer with the tag; any further genuine conflict is a finding for the owner, never a reason to retune this rule.

The sealed presentation record holds each located occurrence (fact path, text, scale, sign, label, place). Offline
replay re-reads every occurrence's cell, label and title from the sealed document, recomputes the state and fails
closed on any difference. It never re-reads a raw filing and never runs on open.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

from stock_mates.research.report_presentation_context import fact_cell, row_label, title_location

SCHEMA = 'report-key-metric-presentation.v1'
METRIC = 'operating_income'
TAG = 'OperatingIncomeLoss'
STATES = ('verified', 'conflicting', 'unverified')
REASONS = ('document_not_in_sources', 'not_located', 'generic_label')
MAX_OCCURRENCES = 16
MAX_LABEL_CHARS = 200
_FIELDS = frozenset({'schema_version', 'state', 'reason', 'label', 'occurrences'})
_OCCURRENCE_FIELDS = frozenset({'fact_path', 'text', 'scale', 'sign', 'label', 'location'})
_LOCATIONS = frozenset({'statement', 'note', 'mdna', 'other'})
_MEASURE = r'(?:income|loss|profit|earnings)'
# Whole-label grammar on the label's lower-case letters: "operating income (loss)", "operating (loss) income",
# "operating profit", "income (loss) from operations", "loss from operations", each optionally after "total".
_OPERATING = re.compile(rf'(?:total )?(?:operating {_MEASURE}(?: {_MEASURE})?|{_MEASURE}(?: {_MEASURE})? from operations)')
_GENERIC = frozenset({'', 'total', 'subtotal'})
# A parenthesised footnote marker: one letter, a short roman numeral or one or two digits ("(a)", "(ii)", "(1)").
_FOOTNOTE = re.compile(r'\(\s*(?:[a-z]|[ivx]{1,4}|\d{1,2})\s*\)')


def _fail():
    raise ValueError('key_metric_presentation_invalid')


def label_kind(label):
    """'operating', 'generic' or 'other' for one row label."""
    words = ' '.join(re.sub(r'[^a-z]+', ' ', _FOOTNOTE.sub(' ', (label or '').lower())).split())
    if words in _GENERIC:
        return 'generic'
    return 'operating' if _OPERATING.fullmatch(words) else 'other'


def _shown_label(label):
    """A label as the record keeps and the report prints it: whitespace collapsed, letters, digits and plain
    punctuation only, at most MAX_LABEL_CHARS."""
    if label is None:
        return None
    return ' '.join(re.sub(r"[^A-Za-z0-9 ,.&()'%/-]", ' ', label).split())[:MAX_LABEL_CHARS] or None


def labelled(presentation):
    """How a stated note or gap names a conflicting value's label: the issuer's label when it passes the segment-label
    safety screen (issuer text is untrusted), else without it."""
    from stock_mates.research.report_segment_lines import _safe_label
    label = _safe_label(presentation['label'])
    return f"is labelled '{label}' in the filing" if label else 'carries another label in the filing'


def _number(text, scale, sign):
    if (not isinstance(text, str) or not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?', text)
            or not isinstance(scale, str) or not re.fullmatch(r'-?\d{1,2}', scale) or sign not in ('', '-')):
        _fail()
    value = Decimal(text.replace(',', '')) * Decimal(10) ** int(scale)
    return -value if sign == '-' else value


def _occurrence(document, path, text, scale, sign):
    """One located occurrence read from the document, or None when the fact is not in exactly one table cell."""
    cell = fact_cell(document, path, text)
    if cell is None:
        return None
    location, _ = title_location(document, cell)
    return dict(fact_path=list(path), text=text, scale=scale, sign=sign,
                label=_shown_label(row_label(document, cell)), location=location)


def classify(occurrences, *, document_present):
    """(state, reason, label) from the located occurrences."""
    if not document_present:
        return 'unverified', 'document_not_in_sources', None
    if not occurrences:
        return 'unverified', 'not_located', None
    kinds = [(label_kind(o['label']), o) for o in occurrences]
    for kind, o in kinds:
        if kind == 'operating' and o['location'] == 'statement':
            return 'verified', None, o['label']
    named = [(kind, o) for kind, o in kinds if kind != 'generic']
    if not named:
        return 'unverified', 'generic_label', None
    other = sorted((o['location'] != 'statement', o['label']) for kind, o in named if kind != 'operating')
    if other:
        return 'conflicting', None, other[0][1]
    return 'verified', None, named[0][1]['label']


def _record(occurrences, *, document_present):
    occurrences = sorted(occurrences, key=lambda o: o['fact_path'])[:MAX_OCCURRENCES]
    state, reason, label = classify(occurrences, document_present=document_present)
    return dict(schema_version=SCHEMA, state=state, reason=reason, label=label, occurrences=occurrences)


def _source(sources, accession):
    found = [s for s in sources if s.metadata.accession == accession]
    return found[0] if len(found) == 1 else None


def _raw_facts(source, cik):
    """Visible, non-dimensional ``OperatingIncomeLoss`` facts of one raw inline-XBRL primary document:
    (fact path, text, scale, sign, period start, period end, value)."""
    from stock_mates.research.report_segment_lines import (
        _ISO, _IX, _TRANSFORM, _US_GAAP, _XBRLI, _XSI, _context, _expanded, _unit,
    )
    from stock_mates.retrieval.sec_structural_extraction import (
        _TreeParser, _ancestors, _assign_paths, _descendants, _mark_exclusions, _normalized_text,
    )
    parser = _TreeParser()
    parser.feed(source.snapshot.content)
    parser.close()
    if parser.malformed:
        return []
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
        except (ValueError, TypeError):
            continue
    hidden = {(ns, local) for ns in _IX for local in ('hidden', 'exclude')}
    facts = []
    for node in nodes:
        if _expanded(node) not in {(ns, 'nonfraction') for ns in _IX}:
            continue
        namespace, concept = _expanded(node, node.attrs.get('name', ''))
        if concept != TAG or not _US_GAAP.match(namespace or ''):
            continue
        if (any(n.excluded or _expanded(n) in hidden for n in (node, *_ancestors(node)))
                or tuple(_descendants(node)) or 'continuedat' in node.attrs
                or any(_expanded(node, k) == (_XSI, 'nil') for k in node.attrs if ':' in k)):
            continue
        if 'format' in node.attrs:
            fmt_ns, fmt = _expanded(node, node.attrs['format'])
            if not _TRANSFORM.match(fmt_ns or '') or fmt not in ('num-dot-decimal', 'numdotdecimal'):
                continue
        context = contexts.get(node.attrs.get('contextref'))
        unit = units.get(node.attrs.get('unitref'))
        if context is None or unit is None or unit['measure'] != [_ISO, 'USD']:
            continue
        entity, start, end, dims = context
        if entity != cik or dims:
            continue
        text = _normalized_text(node)
        scale, sign = node.attrs.get('scale', '0'), node.attrs.get('sign', '')
        try:
            value = _number(text, scale, sign)
        except (ValueError, InvalidOperation):
            continue
        facts.append((tuple(node.path), text, scale, sign, start, end, value))
    return facts


def picked_state(record, sources):
    """The state of one picked company-level operating-income fact from its own sealed cell (#1605 review): its row
    label and place, through ``classify``. Reads only the sealed document, so replay reproduces it; a pick has one
    recorded occurrence, so a statement line elsewhere cannot rescue another label (this only ever refuses more)."""
    source = _source(sources, record['accession'])
    if source is None:
        return 'unverified'
    occurrence = _occurrence(source.document, record['fact_path'], record['text'], record['scale'], record['sign'])
    return classify([occurrence] if occurrence else [], document_present=True)[0]


def presentation_record(record, sources):
    """The sealed presentation record of one retained operating-income key-metric record, read at runtime from the
    same accession's verified raw primary document and its parsed structural document."""
    source = _source(sources, record['accession_number'])
    if source is None:
        return _record([], document_present=False)
    start = record['period_start']; end = record['period_end']
    import json
    value = Decimal(json.loads(record['observation_json'])['value'])
    found = []
    for path, text, scale, sign, f_start, f_end, f_value in _raw_facts(source, record['cik']):
        if (f_start, f_end) == (start, end) and f_value == value:
            occurrence = _occurrence(source.document, path, text, scale, sign)
            if occurrence is not None:
                found.append(occurrence)
    unique = {tuple(o['fact_path']): o for o in found}
    return _record(list(unique.values()), document_present=True)


def verify_presentation_record(presentation, record, sources):
    """Offline replay: the record's shape, each occurrence's value, cell, label and place against the sealed
    document, and the state recomputed from them. Any difference fails closed."""
    import json
    try:
        if (not isinstance(presentation, dict) or set(presentation) != _FIELDS
                or presentation['schema_version'] != SCHEMA or presentation['state'] not in STATES
                or presentation['reason'] not in (None, *REASONS)
                or not isinstance(presentation['occurrences'], list)
                or len(presentation['occurrences']) > MAX_OCCURRENCES):
            _fail()
        source = _source(sources, record['accession_number'])
        occurrences = presentation['occurrences']
        if source is None and occurrences:
            _fail()
        value = Decimal(json.loads(record['observation_json'])['value'])
        for o in occurrences:
            if (not isinstance(o, dict) or set(o) != _OCCURRENCE_FIELDS or o['location'] not in _LOCATIONS
                    or not isinstance(o['fact_path'], list) or not o['fact_path']
                    or any(type(i) is not int or i < 0 for i in o['fact_path'])
                    or _number(o['text'], o['scale'], o['sign']) != value):
                _fail()
            if _occurrence(source.document, o['fact_path'], o['text'], o['scale'], o['sign']) != o:
                _fail()
        if presentation != _record(occurrences, document_present=source is not None):
            _fail()
    except (ValueError, TypeError, KeyError, AttributeError, InvalidOperation):
        _fail()
    return presentation
