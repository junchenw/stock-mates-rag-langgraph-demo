"""Segment revenue and earnings lines, per-share lines and pick-driven lines, from the filing's own inline XBRL (#1001,
#1267, #1286).

Generation reads the verified primary-document snapshots of two filings only: the
quarter target's 10-Q and, when it is newer than the target, the 10-K of the annual
lines (the per-share part always reads the 10-K of the annual lines). The accepted segment-axis facts are retained in the receipt as bounded records.
Replay never re-reads a filing: it verifies each record's digest, shape and source
identity, ties its displayed text to the retained structural table cell, and replays
the selection. As elsewhere in the receipt, hashes establish integrity, not authenticity.
"""
from __future__ import annotations

import copy
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from html import unescape
import re
import unicodedata

from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
from stock_mates.research.canonical import canonical_json_bytes_v1, canonical_json_digest_v1
from stock_mates.research.prompts import _TRADE_ACTION, answer_has_safety_issues
from stock_mates.retrieval.sec_structural_extraction import (
    _TreeParser, _ancestors, _assign_paths, _descendants, _mark_exclusions, _normalized_text,
)

_XBRLI = 'http://www.xbrl.org/2003/instance'
_IX = {'http://www.xbrl.org/2013/inlineXBRL', 'http://www.xbrl.org/2008/inlineXBRL'}
_ISO = 'http://www.xbrl.org/2003/iso4217'
_SEC = 'http://www.sec.gov/CIK'
_XSI = 'http://www.w3.org/2001/XMLSchema-instance'
_DECIMAL = re.compile(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?\Z')
MAX_LABEL_CHARS = 512
_UNSAFE = re.compile(r'[\[\]<>`*_{}\\#|]|https?\s*:|mailto\s*:|www\.|\w+://|\[[^\]]*\]|!\[', re.I)
_CLAUSE_BOUNDARY = re.compile(r'[;:,(\u2013\u2014]|\s-\s|\b(?:and|then)\s+', re.I)
_LABEL_TRADE_ACTION = re.compile(
    rf'\b(?:{_TRADE_ACTION}|short(?:ing)?|liquidat(?:e|ing)|acquir(?:e|ing)|divest(?:ing)?|'
    r'invest(?:ing)?|trad(?:e|ing)|cover(?:ing)?|rebalanc(?:e|ing)|exit(?:ing)?|enter(?:ing)?|'
    r'trim(?:ming)?|go\s+(?:long|short))\b', re.I)
_NOMINAL_ACTION_TERM = re.compile(
    r'\b(?:from|of|for)\s+(?P<financing>buy[\s-]+now[\s-]+pay[\s-]+later|'
    r'(?:trade|trading)\s+(?:receivables|payables|sales|services|activities|revenues?)|'
    r'investing\s+activities)\b|(?P<duration>\bshort[\s-]+term\b)', re.I)


def _expanded(node, qname=None):
    name = qname if qname is not None else node.tag
    prefix, sep, local = name.partition(':')
    key = 'xmlns:' + prefix if sep else 'xmlns'
    for ancestor in (node, *_ancestors(node)):
        if key in ancestor.attrs:
            return ancestor.attrs[key], local if sep else prefix
    return None, local if sep else prefix


def _nodes(node, namespace, local):
    return [n for n in _descendants(node) if _expanded(n) == (namespace, local)]


def _one(nodes):
    if len(nodes) != 1:
        _fail()
    return nodes[0]


def _number(text, scale, sign):
    if (not isinstance(text, str) or not _DECIMAL.fullmatch(text)
            or not isinstance(scale, str) or not re.fullmatch(r'-?\d{1,2}', scale)
            or abs(int(scale)) > 18 or sign not in ('', '-')):
        _fail()
    with localcontext() as context:
        context.prec = max(50, len(text) + 20)
        value = Decimal(text.replace(',', '')) * Decimal(10) ** int(scale)
        return -value if sign == '-' else value


def _unit(node):
    measure = _one(_nodes(node, _XBRLI, 'measure'))
    if len(tuple(_descendants(node))) != 1:
        _fail()
    return {'measure': list(_expanded(measure, _normalized_text(measure)))}


def _safe_label(text):
    """Issuer-owned label text (segment and geography member names), or None when unsafe.

    Checked before whitespace folding so normalization cannot hide instructions, line breaks,
    directional controls or citation delimiters. Unqualified trading-action verbs are unsafe anywhere;
    established financing nouns and duration adjectives remain labels."""
    if (not isinstance(text, str) or not text.strip() or len(text) > MAX_LABEL_CHARS
            or any(unicodedata.category(c).startswith('C') or c in '\r\n\t\u2028\u2029' for c in text)):
        return None
    normalized = unicodedata.normalize('NFKC', unescape(text)).strip()
    if (unescape(normalized) != normalized or len(normalized) > MAX_LABEL_CHARS
            or any(unicodedata.category(c).startswith('C') or c in '\r\n\t\u2028\u2029' for c in normalized)):
        return None
    if _UNSAFE.search(normalized):
        return None
    if any(answer_has_safety_issues(clause.strip() + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)
           for clause in (normalized, *_CLAUSE_BOUNDARY.split(normalized))):
        return None
    nominal_terms = [m.span(m.lastgroup) for m in _NOMINAL_ACTION_TERM.finditer(normalized)]
    if any(not any(start <= action.start() and action.end() <= end for start, end in nominal_terms)
           for action in _LABEL_TRADE_ACTION.finditer(normalized)):
        return None
    return ' '.join(normalized.split())

# v3 (#1267): v2's (#1098) segment records and lines and revenue by geographic area, plus a
# per-share part selected by where the filing presents a fact, not by a concept list: the non-dimensional per-share
# (USD/shares) and share-count (shares) duration facts that a densely tagged table presents first. Its periods are
# the quarter target's three months and fiscal year-to-date, and the latest 10-K's fiscal year (shown even when
# 10-Qs follow it); each period shows at most three per-share and two share-count lines (meant as 15 lines in all, but
# every year-to-date period ending with the quarter counted until v5).
# v4 (#1286): v3 plus a picked part, one line per picked inventory figure (report-filing-inventory.v2,
# one entry per member), at most MAX_PICK_LINES per report, printed under the first plan section citing a chunk
# that holds the figure's cells.
# v5 (#1402): v4 with the quarter showing at most one year-to-date period (15 per-share lines in all, as v3 meant),
# and a cap on every code-printed figure line: research needs plus figure lines, as an answer request sends them,
# stay within FIGURE_LINE_ALLOWANCE, trimmed in a fixed order with one limitation line.
# v6 (#1395), the only version: v5 plus, in the per-share part, the same filing's prior-year column of diluted
# weighted-average shares (PRIOR_CONCEPTS) for the block's own quarter and fiscal year: an operand of the derived
# diluted share change only, never a line of its own; and the derived block inside the figure-line cap.
POLICY = 'report-segment-lines.v6'
POLICIES = frozenset({POLICY})
_SEGMENT_AXIS = 'us-gaap:StatementBusinessSegmentsAxis'
_GEO_AXIS = 'srt:StatementGeographicalAxis'
_COUNTRY = re.compile(r'https?://xbrl\.sec\.gov/country/20\d{2}\Z')
_PARTS = ('segments', 'geography', 'per_share', 'picked')
_RECORD = 'report-segment-observation.v1'
MAX_RECORDS = 192
MAX_RECORD_BYTES = 2048
MAX_MEMBERS = 12
_US_GAAP = re.compile(r'https?://fasb\.org/us-gaap/20\d{2}\Z')
_SRT = re.compile(r'https?://fasb\.org/srt/20\d{2}\Z')
_TRANSFORM = re.compile(r'https?://www\.xbrl\.org/inlineXBRL/transformation/\d{4}-\d{2}-\d{2}\Z')
# Revenue concepts follow the total-revenue v2 priority; each earnings concept is its own measure.
_MEASURES = {
    'Revenues': ('revenue', 3, 'Revenue'),
    'RevenuesNetOfInterestExpense': ('revenue', 2, 'Revenue, net of interest expense'),
    'RevenueFromContractWithCustomerExcludingAssessedTax': (
        'revenue', 1, 'Revenue from contracts with customers, excluding assessed tax'),
    'OperatingIncomeLoss': ('operating_income', 1, 'Operating income (loss)'),
    'GrossProfit': ('gross_profit', 1, 'Gross profit'),
    'IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest': (
        'pretax_income', 1, 'Income (loss) before income taxes'),
}
_NAMES = {'revenue': 'revenue', 'operating_income': 'operating income',
          'gross_profit': 'gross profit', 'pretax_income': 'pre-tax income'}
_ORDER = tuple(_NAMES)
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
           'September', 'October', 'November', 'December')
_FIELDS = frozenset({'record_id', 'schema_version', 'cik', 'accession', 'form', 'snapshot_id', 'snapshot_digest',
                     'acceptance_time', 'concept', 'measure', 'axis', 'member', 'companion', 'unit',
                     'period_start', 'period_end', 'fact_path', 'text', 'scale', 'sign', 'value'})
_FORMS = {'quarter': ('10-Q', '10-Q/A'), 'fiscal_year': ('10-K', '10-K/A')}


def policy_for_period(period_policy):
    """The segment policy a run records beside its financial-period policy (or none).
    The segment block exists only beside the period policy that decides which block shows."""
    return POLICY if period_policy == 'report-financial-period.v5' else None


def segment_receipt_bound(policy=POLICY):
    """Two filings at the record cap, each record repeated as record, evidence, line, text, claim, citation.
    Two parts (segments, geography) with their own cap, plus the per-share and picked parts at their own caps."""
    _check_policy(policy)
    return (2 * 2 * MAX_RECORDS * MAX_RECORD_BYTES * 6 + 2 * MAX_PER_SHARE_RECORDS * MAX_RECORD_BYTES * 6
            + MAX_PICKED_RECORDS * MAX_RECORD_BYTES * 6 + 64 * 1024)


def _check_policy(policy):
    if policy not in POLICIES:
        raise ValueError('financial_segment_policy_invalid')


def _fail():
    raise ValueError('financial_segment_records_invalid')


def _day(value):
    return f'{_MONTHS[value.month - 1]} {value.day}, {value.year}'


# ---------------------------------------------------------------- scope

def _scope(financial, cutoff):
    """Which filing and current period each block reads, recomputed from the verified financial lines."""
    target = financial['target']
    blocks = {'quarter': None}
    if target is None:
        return blocks  # #1129: no verified quarter; financial period v5 omits segment lines and says so
    quarter_rows = [e for e in financial['evidence'] if e['metric'] == 'revenues'] or list(financial['evidence'])
    if quarter_rows:
        row = quarter_rows[0]
        blocks['quarter'] = (row['accession'], (target['period_start'], target['period_end']))
    annual = financial.get('annual')
    if annual is not None:
        current = {v['current'] for v in annual['selected'].values() if v['current'] is not None}
        rows = sorted((e for e in annual['evidence'] if e.get('observation_id') in current),
                      key=lambda e: e['metric'] != 'revenues')
        if rows and rows[0]['period_end'] > target['period_end']:
            blocks['fiscal_year'] = (rows[0]['accession'], (rows[0]['period_start'], rows[0]['period_end']))
    return blocks


def _prior(block, current, period):
    start, end = (date.fromisoformat(v) for v in period)
    cur_start, cur_end = (date.fromisoformat(v) for v in current)
    if block == 'quarter':
        return 69 <= (end - start).days <= 110 and 364 <= (cur_end - end).days <= 371
    return (end + timedelta(days=1) == cur_start and 330 <= (end - start).days <= 400
            and 364 <= (cur_end - end).days <= 371)


def _in_scope(block, current, period):
    return tuple(period) == tuple(current) or _prior(block, current, period)


def _source(sources, block, accession, cik, cutoff):
    found = [s for s in sources if s.metadata.accession == accession and s.metadata.form in _FORMS[block]
             and s.metadata.cik == cik and s.metadata.acceptance_time <= cutoff]
    return found[0] if len(found) == 1 else None


# ---------------------------------------------------------------- extraction

def _cell_matches(document, path, text):
    """The fact's text is the visible table cell's content, or one of its tokens around $ and parentheses."""
    cells = [b for b in document.blocks if b.kind in ('table_data_cell', 'table_header_cell')
             and list(path[:len(b.source_location.element_path)]) == list(b.source_location.element_path)]
    if len(cells) != 1 or cells[0].content is None:
        return False
    content = cells[0].content
    return content == text or text in re.split(r'[\s$()]+', content)


def _context(node):
    """A duration context with SEC entity, no scenario and only explicit segment members."""
    entity = _one(_nodes(node, _XBRLI, 'entity'))
    identifier = _one(_nodes(entity, _XBRLI, 'identifier'))
    period = _one(_nodes(node, _XBRLI, 'period'))
    start = _one(_nodes(period, _XBRLI, 'startdate'))
    end = _one(_nodes(period, _XBRLI, 'enddate'))
    segments = _nodes(entity, _XBRLI, 'segment')
    segment = _one(segments) if segments else None
    members = [n for n in _descendants(segment)] if segment is not None else []
    allowed = {id(n) for n in (entity, identifier, period, start, end, *(segment and [segment] or []), *members)}
    if any(id(n) not in allowed for n in _descendants(node)):
        _fail()
    dims = {}
    for member in members:
        if _expanded(member) != ('http://xbrl.org/2006/xbrldi', 'explicitmember') or tuple(_descendants(member)):
            _fail()
        axis = _expanded(member, member.attrs.get('dimension', ''))
        qname = _normalized_text(member)
        if axis in dims or not re.fullmatch(r'[A-Za-z_][\w.-]*:[A-Za-z_][\w.-]*', qname):
            _fail()
        dims[axis] = (*_expanded(member, qname), qname)
    if identifier.attrs.get('scheme') != _SEC:
        _fail()
    return _normalized_text(identifier), _normalized_text(start), _normalized_text(end), dims


def _shape(dims):
    """(member QName, companion) for the two accepted dimension shapes, else None."""
    axis = [k for k in dims if k[1] == 'StatementBusinessSegmentsAxis' and _US_GAAP.match(k[0] or '')]
    if len(axis) != 1:
        return None
    member = dims[axis[0]]
    # Issuer-defined members only, plus the standard "all other segments" member. Other standard
    # members (corporate, eliminations, reconciling items) are not segments and give no line.
    standard = re.match(r'https?://(?:fasb\.org|xbrl\.sec\.gov|xbrl\.org|www\.xbrl\.org)/', member[0] or '')
    all_other = _US_GAAP.match(member[0] or '') and member[1] == 'AllOtherSegmentsMember'
    if member[0] is None or (standard and not all_other):
        return None
    others = {k: v for k, v in dims.items() if k != axis[0]}
    if not others:
        return member[2], 'none'
    if len(others) == 1:
        (key, value), = others.items()
        if (key[1] == 'ConsolidationItemsAxis' and _SRT.match(key[0] or '')
                and value[1] == 'OperatingSegmentsMember' and _US_GAAP.match(value[0] or '')):
            return member[2], 'operating_segments'
    return None


def _geo_shape(dims):
    """(member QName, 'none') for a geography-axis fact with no other dimension, else None.

    Accepted members: srt regions, us-gaap's Non-US member, SEC country codes (namespace checked,
    stored under the canonical country: prefix) and issuer-defined members."""
    if len(dims) != 1:
        return None
    (axis, member), = dims.items()
    if axis[1] != 'StatementGeographicalAxis' or not _SRT.match(axis[0] or '') or member[0] is None:
        return None
    namespace, local, qname = member
    if _COUNTRY.match(namespace):
        return ('country:' + local, 'none') if re.fullmatch(r'[A-Z]{2}', local) else None
    if qname.split(':', 1)[0] in {'country', 'us-gaap', 'srt', 'dei'} and not (
            _SRT.match(namespace) or _US_GAAP.match(namespace)):
        return None  # a standard-looking prefix bound to another namespace; replay could not tell
    if _SRT.match(namespace):
        return qname, 'none'
    if _US_GAAP.match(namespace):
        return (qname, 'none') if local == 'NonUsMember' else None
    if re.match(r'https?://(?:fasb\.org|xbrl\.sec\.gov|xbrl\.org|www\.xbrl\.org)/', namespace):
        return None
    return qname, 'none'


def _fact(fact, contexts, units, cik):
    hidden = {(ns, local) for ns in _IX for local in ('hidden', 'exclude')}
    if (any(n.excluded or _expanded(n) in hidden for n in (fact, *_ancestors(fact)))
            or tuple(_descendants(fact)) or 'continuedat' in fact.attrs
            or any(_expanded(fact, k) == (_XSI, 'nil') for k in fact.attrs if ':' in k)):
        return None
    if 'format' in fact.attrs:
        namespace, local = _expanded(fact, fact.attrs['format'])
        if not _TRANSFORM.match(namespace or '') or local not in ('num-dot-decimal', 'numdotdecimal'):
            return None
    elif not re.fullmatch(r'\d+(?:\.\d+)?', _normalized_text(fact)):
        return None  # without a transformation the text is a plain XBRL number
    namespace, concept = _expanded(fact, fact.attrs.get('name', ''))
    if not _US_GAAP.match(namespace or '') or concept not in _MEASURES:
        return None
    context = contexts.get(fact.attrs.get('contextref'))
    unit = units.get(fact.attrs.get('unitref'))
    if context is None or unit is None or unit['measure'] != [_ISO, 'USD']:
        return None
    entity, start, end, dims = context
    axis = _SEGMENT_AXIS
    shape = _shape(dims)
    if shape is None and _MEASURES[concept][0] == 'revenue':
        axis, shape = _GEO_AXIS, _geo_shape(dims)
    if entity != cik or shape is None:
        return None
    text = _normalized_text(fact)
    scale, sign = fact.attrs.get('scale', '0'), fact.attrs.get('sign', '')
    value = _number(text, scale, sign)
    date.fromisoformat(start); date.fromisoformat(end)
    return dict(concept=concept, measure=_MEASURES[concept][0], axis=axis,
                member=shape[0], companion=shape[1], unit='USD', period_start=start, period_end=end,
                fact_path=list(fact.path), text=text, scale=scale, sign=sign, value=format(value, 'f'))


def _record(source, fields):
    body = dict(schema_version=_RECORD, cik=source.metadata.cik, accession=source.metadata.accession,
                form=source.metadata.form, snapshot_id=source.metadata.snapshot_id,
                snapshot_digest=source.metadata.snapshot_digest, acceptance_time=source.metadata.acceptance_time,
                **fields)
    return {'record_id': canonical_json_digest_v1(_RECORD, body), **body}


def extract_segment_records(source, *, cik):
    """Every accepted segment-axis fact and geography-axis revenue fact of one verified
    primary-document snapshot (any period)."""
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
    records = []
    for node in nodes:
        if _expanded(node) not in {(ns, 'nonfraction') for ns in _IX}:
            continue
        try:
            fields = _fact(node, contexts, units, cik)
        except (ValueError, TypeError, InvalidOperation):
            continue
        if fields is not None and _cell_matches(source.document, fields['fact_path'], fields['text']):
            records.append(_record(source, fields))
    return sorted({r['record_id']: r for r in records}.values(), key=lambda r: r['record_id'])


# ---------------------------------------------------------------- retention and verification

def _retain_part(records, block, scope):
    records = [r for r in records if _in_scope(block, scope[1], (r['period_start'], r['period_end']))]
    if len(records) > MAX_RECORDS or any(len(canonical_json_bytes_v1(r)) > MAX_RECORD_BYTES for r in records):
        return dict(status='over_limit', records=[])
    return dict(status='retained', records=records)


def retain_segment_observations(sources, *, financial, cik, cutoff, policy, picks=None):
    """``picks`` ({'inventory', 'metric_picks'}, the receipt's plan record) drives the picked part; None means no picks."""
    _check_policy(policy)
    parts = {part: {} for part in _PARTS}
    for block, scope in _scope(financial, cutoff).items():
        source = _source(sources, block, scope[0], cik, cutoff) if scope is not None else None
        if source is None:
            for part in _PARTS[:2]:
                parts[part][block] = dict(status='source_unavailable', records=[])
            continue
        records = extract_segment_records(source, cik=cik)
        for part, axis in zip(_PARTS, (_SEGMENT_AXIS, _GEO_AXIS)):
            parts[part][block] = _retain_part([r for r in records if r['axis'] == axis], block, scope)
    for block, scope in _per_share_scope(financial).items():
        source = _source(sources, block, scope[0], cik, cutoff) if scope is not None else None
        if source is None:
            parts['per_share'][block] = dict(status='source_unavailable', records=[])
            continue
        records = [r for r in extract_per_share_records(source, cik=cik) if _retained_per_share(block, scope[1], r)]
        parts['per_share'][block] = (
            dict(status='over_limit', records=[]) if len(records) > MAX_PER_SHARE_RECORDS
            or any(len(canonical_json_bytes_v1(r)) > MAX_RECORD_BYTES for r in records)
            else dict(status='retained', records=records))
    parts['picked'] = retain_picked(sources, picks=picks, cik=cik, cutoff=cutoff)
    result = parts
    verify_segment_observations(result, sources=sources, financial=financial, cik=cik, cutoff=cutoff, policy=policy,
                                picks=picks)
    if len(canonical_json_bytes_v1(result)) * 6 > segment_receipt_bound(policy):
        _fail()
    return result


def verify_segment_observations(observations, *, sources, financial, cik, cutoff, policy, picks=None):
    """Source-free replay checks: shape, digests, source identity, scope and the visible table cell."""
    _check_policy(policy)
    try:
        if not isinstance(observations, dict) or set(observations) != set(_PARTS):
            _fail()
        _verify_part(observations['segments'], sources, financial, cik, cutoff, _SEGMENT_AXIS)
        _verify_part(observations['geography'], sources, financial, cik, cutoff, _GEO_AXIS)
        _verify_per_share_part(observations['per_share'], sources, financial, cik, cutoff)
        verify_picked(observations['picked'], sources=sources, picks=picks, cik=cik, cutoff=cutoff)
    except (ValueError, TypeError, KeyError, AttributeError, InvalidOperation):
        _fail()
    return observations


def _verify_part(observations, sources, financial, cik, cutoff, axis):
    scopes = _scope(financial, cutoff)
    if not isinstance(observations, dict) or set(observations) != set(scopes):
        _fail()
    for block, scope in scopes.items():
        item = observations[block]
        if not isinstance(item, dict) or set(item) != {'status', 'records'} or not isinstance(item['records'], list):
            _fail()
        source = _source(sources, block, scope[0], cik, cutoff) if scope is not None else None
        records = item['records']
        if ((source is None) != (item['status'] == 'source_unavailable')
                or item['status'] not in {'source_unavailable', 'over_limit', 'retained'}
                or (item['status'] != 'retained' and records) or len(records) > MAX_RECORDS
                or [r.get('record_id') for r in records] != sorted({r.get('record_id') for r in records})):
            _fail()
        for record in records:
            _verify_record(record, source, block, scope[1], axis)


def _member_allowed(member, axis):
    """Best effort without namespaces (replay sees only the QName)."""
    prefix, local = member.split(':', 1)
    if axis == _SEGMENT_AXIS:
        # Standard prefixes only for "all other segments".
        return prefix not in {'us-gaap', 'srt', 'dei'} or member == 'us-gaap:AllOtherSegmentsMember'
    if prefix == 'country':
        return re.fullmatch(r'[A-Z]{2}', local) is not None
    return prefix not in {'dei'} and (prefix != 'us-gaap' or local == 'NonUsMember')


def _verify_record(record, source, block, current, axis=_SEGMENT_AXIS):
    if (not isinstance(record, dict) or set(record) != _FIELDS or len(canonical_json_bytes_v1(record)) > MAX_RECORD_BYTES
            or record['schema_version'] != _RECORD
            or record['record_id'] != canonical_json_digest_v1(_RECORD, {k: v for k, v in record.items() if k != 'record_id'})):
        _fail()
    metadata = source.metadata
    if ((record['cik'], record['accession'], record['form'], record['snapshot_id'], record['snapshot_digest'],
         record['acceptance_time']) != (metadata.cik, metadata.accession, metadata.form, metadata.snapshot_id,
                                         metadata.snapshot_digest, metadata.acceptance_time)
            or record['concept'] not in _MEASURES or record['measure'] != _MEASURES[record['concept']][0]
            or record['axis'] != axis
            or record['companion'] not in ({'none', 'operating_segments'} if axis == _SEGMENT_AXIS else {'none'})
            or (axis == _GEO_AXIS and record['measure'] != 'revenue') or record['unit'] != 'USD'
            or not isinstance(record['member'], str)
            or not re.fullmatch(r'[A-Za-z_][\w.-]*:[A-Za-z_][\w.-]*', record['member'])
            or not _member_allowed(record['member'], axis)
            or format(_number(record['text'], record['scale'], record['sign']), 'f') != record['value']
            or not isinstance(record['fact_path'], list) or not record['fact_path']
            or any(type(i) is not int or i < 0 for i in record['fact_path'])
            or not _in_scope(block, current, (record['period_start'], record['period_end']))
            or not _cell_matches(source.document, record['fact_path'], record['text'])):
        _fail()


# ---------------------------------------------------------------- selection

def member_label(member):
    """The member's local name in words; issuer text, so screened by _safe_label. None = no line."""
    local = member.split(':', 1)[1]
    if local == 'AllOtherSegmentsMember':
        return 'All other segments'
    local = re.sub(r'Member\Z', '', local)
    local = re.sub(r'(?:Operating)?Segments?\Z', '', local)
    words = re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', local)
    label = ' '.join(words)
    if (not label or ''.join(words) != local or len(label) > 80 or not re.search(r'[A-Za-z]', label)
            or _safe_label(label) != label):
        return None
    return label


def geography_label(member):
    """An area's name in words: ISO code for SEC country members, else the humanised local name."""
    prefix, local = member.split(':', 1)
    if prefix == 'country':
        return f'country code {local}' if re.fullmatch(r'[A-Z]{2}', local) else None
    if member == 'us-gaap:NonUsMember':
        return 'Non-US'
    local = re.sub(r'Member\Z', '', local)
    words = re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', local)
    label = ' '.join(words)
    if (not label or ''.join(words) != local or len(label) > 80 or not re.search(r'[A-Za-z]', label)
            or _safe_label(label) != label):
        return None
    return label


def _named(label):
    return label if label.endswith(' segments') else label + ' segment'


def _citation(record):
    return canonical_json_digest_v1('report-segment-citation.v1', {'record_id': record['record_id']})


def _line(record, label, block, role, kind='segment'):
    end = date.fromisoformat(record['period_end'])
    measure = record['measure']
    period = (f'for the three months ended {_day(end)}' if block == 'quarter'
              else f'for the fiscal year ended {_day(end)}')
    tail = ('' if role == 'current' else ', as the prior-year comparative in the same '
            + ('filing' if block == 'quarter' else 'annual report'))
    if block == 'fiscal_year' and role == 'current':
        tail = ' (annual report)'
    if kind == 'geography':
        line = (f"Reported revenue by geographic area ({_MEASURES[record['concept']][2]}), {label}, "
                f"{period}{tail}: {record['value']} USD. [{_citation(record)}]")
    else:
        line = (f"Reported segment {_NAMES[measure]} ({_MEASURES[record['concept']][2]}), {_named(label)}, "
                f"{period}{tail}: {record['value']} USD. [{_citation(record)}]")
    if (re.findall(r'\[([^\[\]]+)\]', line) != [_citation(record)]
            or answer_has_safety_issues(line + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)):
        return None
    return line


def _evidence(record, label, block, role, kind='segment'):
    return dict(metric=f"{kind}:{record['measure']}:{record['member']}", measure=record['measure'],
                concept=record['concept'], concept_label=_MEASURES[record['concept']][2],
                axis=record['axis'], member=record['member'], member_label=label, companion=record['companion'],
                cik=record['cik'], value=record['value'], unit='USD', currency='USD', status='actual',
                period_start=record['period_start'], period_end=record['period_end'], form=record['form'],
                accession=record['accession'], snapshot_id=record['snapshot_id'], record_id=record['record_id'],
                basis=block, role=role, citation_id=_citation(record))


_REASONS = {'unavailable': 'unavailable', 'conflicting': 'conflicting', 'sign_invalid': 'negative'}


def _limit(text, fallback):
    """A limitation naming issuer text is shown only when the whole sentence passes the safety screen."""
    return fallback if answer_has_safety_issues(text + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER) else text


def _pick(candidates):
    """Equal Decimal values collapse to the lowest record id; differing values conflict."""
    if not candidates:
        return None, 'unavailable'
    if len({Decimal(r['value']) for r in candidates}) > 1:
        return None, 'conflicting'
    return min(candidates, key=lambda r: r['record_id']), None


# Wording per axis: segment lines (v1) and geographic revenue lines (v2).
_WORDS = {
    'segment': dict(lines='segment lines', figures='segment figures', unit='segment', units='segments',
                    limit='segment record limit'),
    'geography': dict(lines='geographic revenue lines', figures='geographic revenue figures', unit='area',
                      units='areas', limit='geographic record limit'),
}


def _select_block(block, item, scope, kind='segment', duplicates=frozenset()):
    words = _WORDS[kind]
    result = dict(selected={}, lines=[], evidence=[], limitations=[])
    current = tuple(scope[1]) if scope is not None else None
    what = ('the three months ended ' if block == 'quarter' else 'the fiscal year ended ')
    if item['status'] != 'retained':
        reason = ('no verified quarter figure is selected' if current is None
                  else 'its filing is not among the report sources' if item['status'] == 'source_unavailable'
                  else f"the filing exceeds the {words['limit']}")
        period = what + _day(date.fromisoformat(current[1])) if current else 'the latest quarter'
        result['limitations'].append(f"Verified {words['lines']} are unavailable for {period}: {reason}.")
        return result
    period = what + _day(date.fromisoformat(current[1]))
    records = item['records']
    now = [r for r in records if (r['period_start'], r['period_end']) == current]
    members = sorted({r['member'] for r in now})
    if not members:
        result['limitations'].append(f"No verified {words['figures']} are tagged in the filing for {period}.")
        return result
    if len(members) > MAX_MEMBERS:
        result['limitations'].append(f"{words['lines'].capitalize()} are omitted for {period}: the filing reports "
                                     f"more than {MAX_MEMBERS} {words['units']}.")
        return result
    if kind == 'geography':
        # Areas whose current revenue equals a retained segment revenue figure repeat the segment lines.
        repeated = sorted(m for m in members if any(Decimal(r['value']) in duplicates
                                                    for r in now if r['member'] == m))
        if repeated:
            result['limitations'].append(f"{words['lines'].capitalize()} are omitted for {len(repeated)} area(s) "
                                         f"for {period}: the same amounts are reported as segment revenue.")
        members = [m for m in members if m not in repeated]
    labels = {m: (geography_label(m) if kind == 'geography' else member_label(m)) for m in members}
    counts = {}
    for label in labels.values():
        counts[label] = counts.get(label, 0) + 1
    for member in members:
        label = labels[member]
        name = member.split(':', 1)[1]
        if label is None or counts[label] > 1:
            result['limitations'].append(f"{words['lines'].capitalize()} are omitted for one {words['unit']} "
                                         f"({len(name)}-character member name) for {period}: its name cannot be "
                                         f"shown safely or is ambiguous.")
            continue
        named = label if kind == 'geography' else 'the ' + _named(label)
        noun = (lambda m: 'geographic revenue') if kind == 'geography' else (lambda m: 'segment ' + _NAMES[m])
        for measure in _ORDER:
            concepts = [r['concept'] for r in now if r['member'] == member and r['measure'] == measure]
            if not concepts:
                continue
            concept = max(concepts, key=lambda c: _MEASURES[c][1])
            same = [r for r in records if r['member'] == member and r['concept'] == concept]
            row, reason = _pick([r for r in same if (r['period_start'], r['period_end']) == current])
            if row is not None and measure == 'revenue' and Decimal(row['value']) < 0:
                row, reason = None, 'sign_invalid'
            key = f'{measure}:{member}' if kind == 'segment' else f'geography:{measure}:{member}'
            result['selected'][key] = {'current': row['record_id'] if row else None, 'prior': None}
            if row is None:
                result['limitations'].append(_limit(
                    f'Verified {noun(measure)} for {named} is {_REASONS[reason]} for {period}.',
                    f"Verified {noun(measure)} for one {words['unit']} is {_REASONS[reason]} for {period}."))
                continue
            line = _line(row, label, block, 'current', kind)
            if line is None:
                result['selected'][key]['current'] = None
                result['limitations'].append(
                    f"Verified {noun(measure)} for one {words['unit']} cannot be shown safely for {period}.")
                continue
            result['lines'].append(line); result['evidence'].append(_evidence(row, label, block, 'current', kind))
            prior_rows = [r for r in same if (r['period_start'], r['period_end']) != current]
            if len({(r['period_start'], r['period_end']) for r in prior_rows}) > 1:
                prior, reason = None, 'conflicting'
            else:
                prior, reason = _pick(prior_rows)
            if prior is not None and measure == 'revenue' and Decimal(prior['value']) < 0:
                prior, reason = None, 'sign_invalid'
            line = _line(prior, label, block, 'prior', kind) if prior is not None else None
            if line is None:
                why = 'not shown safely' if prior is not None else _REASONS[reason or 'unavailable']
                result['limitations'].append(_limit(
                    f'Verified prior-year {noun(measure)} for {named} is {why} in the same filing.',
                    f"Verified prior-year {noun(measure)} for one {words['unit']} is {why} in the same filing."))
                continue
            result['selected'][key]['prior'] = prior['record_id']
            result['lines'].append(line); result['evidence'].append(_evidence(prior, label, block, 'prior', kind))
    return result


def _segment_revenues(item, scope):
    """Non-zero current-period segment revenue values among the retained records (not only shown lines).

    When the segment part is not retained (source unavailable or over its cap) there is nothing to
    compare, so geography shows in full; the segment part's own limitation explains its absence."""
    if item['status'] != 'retained' or scope is None:
        return frozenset()
    return frozenset(Decimal(r['value']) for r in item['records'] if r['measure'] == 'revenue'
                     and (r['period_start'], r['period_end']) == tuple(scope[1]) and Decimal(r['value']) != 0)


def select_segment_lines(observations, *, financial, cutoff, policy):
    """One block per scoped filing: 'quarter' always, 'fiscal_year' when the annual report is newer."""
    _check_policy(policy)
    scopes = _scope(financial, cutoff)
    # Each axis is selected on its own, then the block shows segment lines followed by geography.
    if set(observations) != set(_PARTS) or any(set(observations[p]) != set(scopes) for p in _PARTS[:2]):
        _fail()
    if set(observations['per_share']) != set(_PER_SHARE_BLOCKS):
        _fail()
    result = {'policy': policy}
    for block, scope in scopes.items():
        segment = _select_block(block, observations['segments'][block], scope)
        geography = _select_block(block, observations['geography'][block], scope, 'geography',
                                  _segment_revenues(observations['segments'][block], scope))
        # The quarter block shows the quarter's per-share periods and the latest fiscal year; the fiscal-year block
        # (shown when the quarter is omitted) shows only the fiscal year.
        per_share = _select_per_share(observations['per_share'], _per_share_scope(financial),
                                      ('quarter', 'fiscal_year') if block == 'quarter' else ('fiscal_year',))
        result[block] = {k: ({**segment[k], **geography[k], **per_share[k]} if k == 'selected'
                             else segment[k] + geography[k] + per_share[k]) for k in segment}
    return result


# ---------------------------------------------------------------- per-share part (v3, #1267)

_PER_SHARE_RECORD = 'report-per-share-observation.v1'
_PER_SHARE_FIELDS = frozenset({'record_id', 'schema_version', 'cik', 'accession', 'form', 'snapshot_id',
                               'snapshot_digest', 'acceptance_time', 'concept', 'measure', 'unit', 'period_start',
                               'period_end', 'fact_path', 'text', 'scale', 'sign', 'value'})
_PER_SHARE_BLOCKS = ('quarter', 'fiscal_year')
_PER_SHARE_UNITS = {'USD/shares': 'per_share', 'shares': 'share_count'}
MAX_PER_SHARE_RECORDS = 48
# Lines per period, in the order the filing presents them; the quarter, at most one year-to-date period (v5) and the
# fiscal year give at most 15 lines.
PER_SHARE_CAPS = {'per_share': 3, 'share_count': 2}
_DENSE = (4, 5)  # a presenting table: at least 4 of every 5 numeric data cells carry a visible fact
_YTD_DAYS = ((170, 195, 'six'), (260, 285, 'nine'))
_CONCEPT = re.compile(r'[A-Z][A-Za-z0-9]{2,150}\Z')


def _per_share_scope(financial):
    """The quarter target's 10-Q and the 10-K of the latest verified annual lines, whatever their order."""
    quarter = _scope(financial, None)['quarter']
    fiscal_year = None
    annual = financial.get('annual')
    if annual is not None:
        current = {v['current'] for v in annual['selected'].values() if v['current'] is not None}
        rows = sorted((e for e in annual['evidence'] if e.get('observation_id') in current),
                      key=lambda e: e['metric'] != 'revenues')
        if rows:
            fiscal_year = (rows[0]['accession'], (rows[0]['period_start'], rows[0]['period_end']))
    return {'quarter': quarter, 'fiscal_year': fiscal_year}


def _ytd_months(period):
    start, end = (date.fromisoformat(v) for v in period)
    return next((name for low, high, name in _YTD_DAYS if low <= (end - start).days <= high), None)


def _per_share_period(block, current, period):
    """The block's own periods only: the fiscal year, or the quarter and the year-to-date ending with it."""
    if tuple(period) == tuple(current):
        return True
    return block == 'quarter' and period[1] == current[1] and _ytd_months(period) is not None


# Concepts whose same-filing prior-year column is retained too (v5, #1395): operands of a derived line, never shown.
PRIOR_CONCEPTS = frozenset({'WeightedAverageNumberOfDilutedSharesOutstanding'})


def _prior_period(block, current, period):
    """The prior-year column of the block's own quarter or fiscal year: it ends 364-371 days earlier and lasts as long
    (within a week). Year-to-date prior columns are not retained: no derived line reads them."""
    start, end = (date.fromisoformat(v) for v in period)
    own_start, own_end = (date.fromisoformat(v) for v in current)
    return (364 <= (own_end - end).days <= 371
            and abs((own_end - own_start).days - (end - start).days) <= 7)


def _retained_per_share(block, current, record):
    period = (record['period_start'], record['period_end'])
    return _per_share_period(block, current, period) or (
        record['concept'] in PRIOR_CONCEPTS and record['measure'] == 'share_count'
        and _prior_period(block, current, period))


def _per_share_unit(node):
    """'USD/shares', 'shares' or 'USD' for those exact units, else None."""
    def measures(parent):
        found = _nodes(parent, _XBRLI, 'measure')
        return [_expanded(m, _normalized_text(m)) for m in found]
    divide = _nodes(node, _XBRLI, 'divide')
    if divide:
        num, den = _nodes(divide[0], _XBRLI, 'unitnumerator'), _nodes(divide[0], _XBRLI, 'unitdenominator')
        if (len(num), len(den)) == (1, 1) and measures(num[0]) == [(_ISO, 'USD')] \
                and measures(den[0]) == [(_XBRLI, 'shares')]:
            return 'USD/shares'
        return None
    found = measures(node)
    return {(_XBRLI, 'shares'): 'shares', (_ISO, 'USD'): 'USD'}.get(found[0]) if len(found) == 1 else None


def _numeric_cell(block):
    return (block.kind == 'table_data_cell' and block.content is not None and re.search(r'\d', block.content)
            and not re.search(r'[A-Za-z]{3}', block.content))


def extract_per_share_records(source, *, cik):
    """The per-share and share-count duration facts the filing presents first, in a densely tagged table.

    Selection by presentation, not by concept: every visible fact is tied to its table cell; a candidate is a
    non-dimensional us-gaap fact in USD/shares or shares, the first visible fact of its concept, period and
    dimensions in document order, in a table where at least four of five numeric data cells carry a visible fact.
    For each period and measure only the first such table counts."""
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
                units[node.attrs['id']] = _per_share_unit(node)
        except (ValueError, TypeError):
            continue
    cells = {tuple(b.source_location.element_path): b for b in source.document.blocks
             if b.kind in ('table_data_cell', 'table_header_cell')}
    hidden = {(ns, local) for ns in _IX for local in ('hidden', 'exclude')}
    visible = []
    for node in nodes:
        if _expanded(node) not in {(ns, 'nonfraction') for ns in _IX}:
            continue
        if any(n.excluded or _expanded(n) in hidden for n in (node, *_ancestors(node))):
            continue
        cell = next((cells[node.path[:i]] for i in range(len(node.path), 0, -1) if node.path[:i] in cells), None)
        if cell is not None:
            visible.append((node, cell, contexts.get(node.attrs.get('contextref'))))
    tagged, first = {}, {}
    for node, cell, context in visible:  # every visible fact counts toward its table's density
        tagged.setdefault(cell.table_block_id, set()).add(cell.block_id)
        if context is not None:
            _entity, start, end, dims = context
            key = (_expanded(node, node.attrs.get('name', '')), start, end, tuple(sorted(dims.items())))
            first.setdefault(key, node)  # nodes are in document order
    numeric = {}
    for block in source.document.blocks:
        if _numeric_cell(block):
            numeric.setdefault(block.table_block_id, set()).add(block.block_id)
    records = []
    for node, cell, context in visible:
        if context is None:
            continue
        entity, start, end, dims = context
        namespace, concept = _expanded(node, node.attrs.get('name', ''))
        unit = units.get(node.attrs.get('unitref'))
        if (entity != cik or dims or not _US_GAAP.match(namespace or '') or not _CONCEPT.fullmatch(concept)
                or unit not in _PER_SHARE_UNITS
                or first[((namespace, concept), start, end, ())] is not node):
            continue
        table = numeric.get(cell.table_block_id, set())
        if not table or len(tagged[cell.table_block_id] & table) * _DENSE[1] < len(table) * _DENSE[0]:
            continue
        if (tuple(_descendants(node)) or 'continuedat' in node.attrs
                or any(_expanded(node, k) == (_XSI, 'nil') for k in node.attrs if ':' in k)):
            continue
        if 'format' in node.attrs:
            fmt_ns, fmt = _expanded(node, node.attrs['format'])
            if not _TRANSFORM.match(fmt_ns or '') or fmt not in ('num-dot-decimal', 'numdotdecimal'):
                continue
        elif not re.fullmatch(r'\d+(?:\.\d+)?', _normalized_text(node)):
            continue
        text = _normalized_text(node)
        scale, sign = node.attrs.get('scale', '0'), node.attrs.get('sign', '')
        try:
            value = _number(text, scale, sign)
            date.fromisoformat(start); date.fromisoformat(end)
        except (ValueError, TypeError, InvalidOperation):
            continue
        if not _cell_matches(source.document, list(node.path), text):
            continue
        body = dict(schema_version=_PER_SHARE_RECORD, cik=source.metadata.cik, accession=source.metadata.accession,
                    form=source.metadata.form, snapshot_id=source.metadata.snapshot_id,
                    snapshot_digest=source.metadata.snapshot_digest, acceptance_time=source.metadata.acceptance_time,
                    concept=concept, measure=_PER_SHARE_UNITS[unit], unit=unit, period_start=start, period_end=end,
                    fact_path=list(node.path), text=text, scale=scale, sign=sign, value=format(value, 'f'))
        records.append((cell.table_block_id, {'record_id': canonical_json_digest_v1(_PER_SHARE_RECORD, body), **body}))
    # Per period and measure, only the first table presenting such a fact (the face statement); later dense tables,
    # such as share-based compensation notes, never add lines.
    first_table = {}
    for table, record in sorted(records, key=lambda tr: tr[1]['fact_path']):
        first_table.setdefault((record['period_start'], record['period_end'], record['measure']), table)
    kept = [r for t, r in records if first_table[(r['period_start'], r['period_end'], r['measure'])] == t]
    return sorted({r['record_id']: r for r in kept}.values(), key=lambda r: r['record_id'])


def _verify_per_share_part(observations, sources, financial, cik, cutoff):
    scopes = _per_share_scope(financial)
    if not isinstance(observations, dict) or set(observations) != set(_PER_SHARE_BLOCKS):
        _fail()
    for block, scope in scopes.items():
        item = observations[block]
        if not isinstance(item, dict) or set(item) != {'status', 'records'} or not isinstance(item['records'], list):
            _fail()
        source = _source(sources, block, scope[0], cik, cutoff) if scope is not None else None
        records = item['records']
        if ((source is None) != (item['status'] == 'source_unavailable')
                or item['status'] not in {'source_unavailable', 'over_limit', 'retained'}
                or (item['status'] != 'retained' and records) or len(records) > MAX_PER_SHARE_RECORDS
                or [r.get('record_id') for r in records] != sorted({r.get('record_id') for r in records})):
            _fail()
        seen = set()
        for record in records:
            _verify_per_share_record(record, source, block, scope[1])
            key = (record['concept'], record['period_start'], record['period_end'])
            if key in seen:
                _fail()  # one fact per concept and period: the filing's first presentation
            seen.add(key)


def _verify_per_share_record(record, source, block, current):
    if (not isinstance(record, dict) or set(record) != _PER_SHARE_FIELDS
            or len(canonical_json_bytes_v1(record)) > MAX_RECORD_BYTES or record['schema_version'] != _PER_SHARE_RECORD
            or record['record_id'] != canonical_json_digest_v1(
                _PER_SHARE_RECORD, {k: v for k, v in record.items() if k != 'record_id'})):
        _fail()
    metadata = source.metadata
    if ((record['cik'], record['accession'], record['form'], record['snapshot_id'], record['snapshot_digest'],
         record['acceptance_time']) != (metadata.cik, metadata.accession, metadata.form, metadata.snapshot_id,
                                         metadata.snapshot_digest, metadata.acceptance_time)
            or not isinstance(record['concept'], str) or not _CONCEPT.fullmatch(record['concept'])
            or _PER_SHARE_UNITS.get(record['unit']) != record['measure']
            or format(_number(record['text'], record['scale'], record['sign']), 'f') != record['value']
            or not isinstance(record['fact_path'], list) or not record['fact_path']
            or any(type(i) is not int or i < 0 for i in record['fact_path'])
            or not _retained_per_share(block, current, record)
            or not _cell_matches(source.document, record['fact_path'], record['text'])):
        _fail()


def concept_label(concept):
    """A us-gaap concept's local name in lower-case words, or None when it cannot be shown safely."""
    words = re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', concept)
    label = ' '.join(w if w.isupper() and len(w) > 1 else w.lower() for w in words)
    if not label or ''.join(words) != concept or _safe_label(label) != label:
        return None
    return label


def _per_share_basis(block, current, period):
    if block == 'fiscal_year':
        return 'fiscal_year', f'for the fiscal year ended {_day(date.fromisoformat(period[1]))} (annual report)'
    day = _day(date.fromisoformat(period[1]))
    if tuple(period) == tuple(current):
        return 'quarter', f'for the three months ended {day}'
    return 'year_to_date', f'for the {_ytd_months(period)} months ended {day} (fiscal year-to-date)'


def _per_share_line(record, label, words):
    unit = 'USD per share' if record['measure'] == 'per_share' else 'shares'
    line = (f"Reported {label} ({record['concept']}), {words}: {record['value']} {unit}. "
            f"[{_citation(record)}]")
    if (re.findall(r'\[([^\[\]]+)\]', line) != [_citation(record)]
            or answer_has_safety_issues(line + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)):
        return None
    return line


def _select_per_share(part, scopes, blocks):
    """Per period, the first three per-share and first two share-count facts in document order; one limitation
    line counts what the cap leaves out."""
    result = dict(selected={}, lines=[], evidence=[], limitations=[])
    left_out = unsafe = other_ytd = 0
    for block in blocks:
        item, scope = part[block], scopes[block]
        if item['status'] == 'over_limit':
            result['limitations'].append(
                f'Verified per-share lines are unavailable for the {"latest quarter" if block == "quarter" else "fiscal year"}'
                ': the filing exceeds the per-share record limit.')
        if item['status'] != 'retained':
            continue
        own = [r for r in item['records'] if _per_share_period(block, scope[1], (r['period_start'], r['period_end']))]
        periods = sorted({(r['period_start'], r['period_end']) for r in own},
                         key=lambda p: (tuple(p) != tuple(scope[1]), p))
        shown_ytd = False
        for period in periods:
            basis, words = _per_share_basis(block, scope[1], period)
            rows = sorted((r for r in own if (r['period_start'], r['period_end']) == period),
                          key=lambda r: r['fact_path'])
            if basis == 'year_to_date':
                # v5: the first (longest) year-to-date period only; another one's facts are counted, not shown.
                if shown_ytd:
                    other_ytd += sum(1 for r in rows if r['measure'] in PER_SHARE_CAPS)
                    continue
                shown_ytd = True
            for measure, cap in PER_SHARE_CAPS.items():
                same = [r for r in rows if r['measure'] == measure]
                left_out += max(0, len(same) - cap)
                for record in same[:cap]:
                    label = concept_label(record['concept'])
                    line = _per_share_line(record, label, words) if label is not None else None
                    if line is None:
                        unsafe += 1
                        continue
                    result['selected'][f"per_share:{basis}:{record['concept']}"] = record['record_id']
                    result['lines'].append(line)
                    result['evidence'].append(dict(
                        metric=f"per_share:{record['concept']}", measure=measure, concept=record['concept'],
                        concept_label=label, axis='none', cik=record['cik'], value=record['value'],
                        unit=record['unit'], status='actual', period_start=record['period_start'],
                        period_end=record['period_end'], form=record['form'], accession=record['accession'],
                        snapshot_id=record['snapshot_id'], record_id=record['record_id'], basis=basis,
                        role='current', citation_id=_citation(record)))
    if left_out:
        result['limitations'].append(
            f'{left_out} more per-share or share-count figure(s) presented on the financial statements are not shown: '
            f"each period shows at most {PER_SHARE_CAPS['per_share']} per-share and "
            f"{PER_SHARE_CAPS['share_count']} share-count lines.")
    if other_ytd:
        result['limitations'].append(
            f'{other_ytd} more per-share or share-count figure(s) for another year-to-date period are not shown: '
            'the quarter shows at most one year-to-date period.')
    if unsafe:
        result['limitations'].append(f'{unsafe} per-share line(s) cannot be shown safely.')
    return result


# ---------------------------------------------------------------- figure-line cap (v5, #1402)

# Research needs plus figure lines, as an answer request sends them. Needs fit by construction: they sit inside the
# research context (at most RESEARCH_CONTEXT_BYTES canonical), and the request escapes each byte at most twice.
FIGURE_LINE_ALLOWANCE = 24 * 1024
# The blocks in the order the report view lists figure lines (planner_led_report_view): one line per evidence item.
_FIGURE_BLOCKS = ((), ('key_metrics',), ('derived',), ('comparatives',), ('segments',), ('picked',), ('annual',),
                  ('annual', 'comparisons'))
# Trim order, least important first: per-share (year-to-date, fiscal year, quarter), geography, segment, key-metric
# and picked lines, then the derived lines (#1395: segment margins, then fiscal-year, year-to-date and quarter ones),
# the quarter's comparatives, the annual comparisons, the annual lines and last the quarter's own revenue and net
# income. Within a group, lines marked prior (segment and geography) go before current ones, then later lines before
# earlier.
_TRIM = (('segments', 'per_share'), ('segments', 'geography'), ('segments', 'segment'), ('key_metrics',),
         ('picked',), ('derived',), ('comparatives',), ('annual', 'comparisons'), ('annual',), ())
_PER_SHARE_TRIM = {'year_to_date': 0, 'fiscal_year': 1, 'quarter': 2}


def _figure_block(financial, path):
    node = financial
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) and 'evidence' in node else None


def figure_line_texts(financial):
    """The report's code-printed figure lines in the report view's order: for each evidence item, the first line of
    its block that cites it."""
    out = []
    for path in _FIGURE_BLOCKS:
        block = _figure_block(financial, path)
        for evidence in (block or {}).get('evidence', []):
            out.append(next(line for line in block['lines'] if f"[{evidence['citation_id']}]" in line))
    return out


def cap_limitation(count):
    return (f'{count} verified figure line(s) are not shown: a report keeps its figure lines and research needs within '
            f'{FIGURE_LINE_ALLOWANCE:,} bytes so every question about it fits the answering model.')


def _trim_group(path, evidence):
    if path == ('segments',):
        if evidence.get('measure') in PER_SHARE_CAPS:
            return ('segments', 'per_share'), _PER_SHARE_TRIM.get(evidence.get('basis'), 3)
        return ('segments', 'geography' if str(evidence.get('metric', '')).startswith('geography:') else 'segment'), 0
    if path == ('derived',):
        from stock_mates.research.report_derived_metrics import _TRIM_RANK
        return path, _TRIM_RANK.get(evidence.get('group'), len(_TRIM_RANK))
    return path, 0


def _identity(evidence):
    return next((evidence[k] for k in ('record_id', 'observation_id', 'calculation_id', 'comparison_id')
                 if isinstance(evidence.get(k), str)), None)


def _without(financial, removed, picked_part):
    """``financial`` without the evidence items ``removed`` ({block path: indices}) and the lines only they cite. The
    segment-block, key-metric and picked selections drop them too; the headline selections stay, and a trimmed headline
    line shows its obligation as unavailable beside the cap limitation. A metric pick stays printed while its own line
    or another surviving line prints its fact (select_picked_lines' rule, against the trimmed lines)."""
    result = copy.deepcopy(financial)
    for path, indices in removed.items():
        block = _figure_block(result, path)
        gone = [e for n, e in enumerate(block['evidence']) if n in indices]
        kept = [e for n, e in enumerate(block['evidence']) if n not in indices]
        cut = {e['citation_id'] for e in gone} - {e['citation_id'] for e in kept}
        block['evidence'] = kept
        block['lines'] = [line for line in block['lines'] if not any(f'[{c}]' in line for c in cut)]
        if path in (('segments',), ('key_metrics',), ('picked',)):
            ids = {_identity(e) for e in gone}
            block['selected'] = {k: kept_value for k, v in block.get('selected', {}).items()
                                 if (kept_value := _kept_selection(v, ids)) is not None}
    picked = _figure_block(result, ('picked',))
    if picked is not None and 'printed' in picked:
        own = {e.get('figure_id') for e in picked['evidence']}
        records = {r['figure_id']: r for r in (picked_part or {}).get('records', [])}
        shapes = _printed_shapes(result)

        def still(figure_id):
            record = records.get(figure_id)
            if figure_id in own:
                return True
            if record is None:
                return False
            shape = (record['accession'], record['period_start'], record['period_end'],
                     tuple(tuple(m) for m in record['members']), _amount(record['value']))
            return _printed(shape, _local(record['concept']), shapes)
        picked['printed'] = [f for f in picked['printed'] if still(f)]
    return result


def _kept_selection(value, ids):
    """A selection without the trimmed record IDs: a string ID, or a {'current', 'prior'} map of them (segment and
    geography); None when nothing of it is left."""
    if isinstance(value, str):
        return None if value in ids else value
    if isinstance(value, dict):
        kept = {k: v for k, v in value.items() if not (isinstance(v, str) and v in ids)}
        return kept if any(isinstance(v, str) for v in kept.values()) else None
    return value


def cap_figure_lines(financial, *, plan, picked, policy):
    """``financial`` with its figure lines trimmed, in the fixed order, until the plan's research needs plus its figure
    lines take at most FIGURE_LINE_ALLOWANCE bytes as an answer request sends them; one limitation line in the segment
    block counts the trimmed lines. ``picked`` is the retained picked part (its records decide which picks stay printed).
    Unchanged (the same object) when it fits."""
    _check_policy(policy)
    from stock_mates.research.report_evidence_view import research_needs
    from stock_mates.research.report_pool_direct_writer import sent_bytes
    needs = sent_bytes(research_needs({'plan': plan}))

    def size(value):
        lines = figure_line_texts(value)
        return needs + sent_bytes([{'ID': f'F{n}', 'text': t} for n, t in enumerate(lines, 1)])
    if size(financial) <= FIGURE_LINE_ALLOWANCE:
        return financial
    candidates = []
    for path in _FIGURE_BLOCKS:
        block = _figure_block(financial, path)
        for n, evidence in enumerate((block or {}).get('evidence', [])):
            group, rank = _trim_group(path, evidence)
            candidates.append(((_TRIM.index(group), rank, evidence.get('role') == 'current', -n), path, n))
    removed, result = {}, financial
    for _key, path, n in sorted(candidates):
        removed.setdefault(path, set()).add(n)
        result = _without(financial, removed, picked)
        if size(result) <= FIGURE_LINE_ALLOWANCE:
            break
    segments = result.get('segments')
    if not isinstance(segments, dict):
        raise ValueError('financial_segment_policy_invalid')
    segments['limitations'] = [*segments.get('limitations', []), cap_limitation(sum(map(len, removed.values())))]
    return result


# ---------------------------------------------------------------- picked part (v4, #1286)

_PICKED_RECORD = 'report-picked-observation.v1'
_PICKED_FIELDS = frozenset({'record_id', 'schema_version', 'cik', 'accession', 'form', 'snapshot_id',
                            'snapshot_digest', 'acceptance_time', 'figure_id', 'concept', 'unit', 'members',
                            'period_type', 'period_start', 'period_end', 'fact_path', 'text', 'scale', 'sign', 'value'})
MAX_PICKED_RECORDS = 48
# At most this many pick-driven lines per report, the same for every model; existing lines sit outside it.
MAX_PICK_LINES = 20
_PRINTED_UNITS = {'USD': 'USD', 'USD/shares': 'USD per share', 'shares': 'shares'}
_REFUSALS = ('unit_not_printed', 'conflicting', 'no_fact')
_PRIORITY = {'high': 0, 'medium': 1, 'low': 2}
_PERIOD_WORDS = {'three_months': 'three', 'six_months': 'six', 'nine_months': 'nine'}
# The operating-segments companion a segment fact may also carry (#1001): a consolidation qualifier, not a breakdown.
_COMPANION = ('srt:ConsolidationItemsAxis', 'us-gaap:OperatingSegmentsMember')


def _picked_figures(picks):
    """The picked metric figures in line order (priority, then reply order): [(figure, period, filing)]."""
    if picks is None:
        return []
    found = {}
    for f in picks['inventory']['filings']:
        for period in f['periods']:
            for figure in period['figures']:
                found[figure['id']] = (figure, period, f['filing'])
    metric = list(enumerate(picks['metric_picks']))
    ordered = sorted(metric, key=lambda ip: (_PRIORITY[ip[1]['priority']], ip[0]))
    out = [found[p['id']] for _i, p in ordered]
    if len(out) > MAX_PICKED_RECORDS or len({x[0]['id'] for x in out}) != len(out):
        _fail()
    return out


def _picked_source(sources, accession, cik, cutoff):
    found = [s for s in sources if s.metadata.accession == accession and s.metadata.cik == cik
             and s.metadata.acceptance_time <= cutoff]
    return found[0] if len(found) == 1 else None


def retain_picked(sources, *, picks, cik, cutoff):
    """Each picked metric figure's one fact from its filing's snapshot: the first visible, cell-tied occurrence of the
    figure's shape, or a stated refusal (a unit with no line, conflicting values, no verified fact)."""
    if picks is None:
        return {'status': 'no_picks', 'records': [], 'refused': []}
    from stock_mates.research import report_filing_inventory as inventory
    records, refused, facts_of = [], [], {}
    for figure, period, filing in _picked_figures(picks):
        if figure['unit'] not in _PRINTED_UNITS:
            refused.append({'figure_id': figure['id'], 'reason': 'unit_not_printed'})
            continue
        source = _picked_source(sources, filing['accession'], cik, cutoff)
        if source is None:
            _fail()
        if filing['accession'] not in facts_of:
            facts_of[filing['accession']] = _visible_facts(source, inventory)
        key = (figure['concept'], period['start'], period['end'], figure['unit'],
               tuple(tuple(m) for m in figure['members']))
        found = facts_of[filing['accession']].get(key, [])
        values = {format(f[1], 'f') for f in found}
        if len(values) > 1:
            refused.append({'figure_id': figure['id'], 'reason': 'conflicting'})
            continue
        first = next((f for f in found if f[2] in figure['cells']), None)
        if first is None:
            refused.append({'figure_id': figure['id'], 'reason': 'no_fact'})
            continue
        node, value, _cell = first
        body = dict(schema_version=_PICKED_RECORD, cik=source.metadata.cik, accession=source.metadata.accession,
                    form=source.metadata.form, snapshot_id=source.metadata.snapshot_id,
                    snapshot_digest=source.metadata.snapshot_digest, acceptance_time=source.metadata.acceptance_time,
                    figure_id=figure['id'], concept=figure['concept'], unit=figure['unit'],
                    members=[list(m) for m in figure['members']], period_type=period['type'],
                    period_start=period['start'], period_end=period['end'], fact_path=list(node.path),
                    text=_normalized_text(node), scale=node.attrs.get('scale', '0'), sign=node.attrs.get('sign', ''),
                    value=format(value, 'f'))
        records.append({'record_id': canonical_json_digest_v1(_PICKED_RECORD, body), **body})
    return {'status': 'retained', 'records': sorted(records, key=lambda r: r['record_id']), 'refused': refused}


def _visible_facts(source, inventory):
    """{(concept, start, end, unit, members): [(node, value, cell block id)]} over the filing's visible, cell-tied,
    own-entity facts whose text parses as the per-share part requires, in document order."""
    parser = _TreeParser()
    parser.feed(source.snapshot.content)
    parser.close()
    if parser.malformed:
        return {}
    _assign_paths(parser.root)
    _mark_exclusions(parser.root, [])
    nodes = tuple(_descendants(parser.root))
    contexts, units = {}, {}
    for node in nodes:
        kind = _expanded(node)
        try:
            if kind == (_XBRLI, 'context') and node.attrs.get('id'):
                contexts[node.attrs['id']] = inventory._context(node)
            elif kind == (_XBRLI, 'unit') and node.attrs.get('id'):
                units[node.attrs['id']] = inventory._unit(node)
        except (ValueError, TypeError, IndexError):
            continue
    cells = inventory._cells(source.document)
    out = {}
    for node in nodes:
        if _expanded(node) not in {(ns, 'nonfraction') for ns in _IX}:
            continue
        context, unit = contexts.get(node.attrs.get('contextref')), units.get(node.attrs.get('unitref'))
        if context is None or unit is None or context[0] != source.metadata.cik or tuple(_descendants(node)):
            continue
        text = _normalized_text(node)
        cell = inventory._visible_cell(node, cells, text)
        if cell is None:
            continue
        if 'format' in node.attrs:
            fmt_ns, fmt = _expanded(node, node.attrs['format'])
            if not _TRANSFORM.match(fmt_ns or '') or fmt not in ('num-dot-decimal', 'numdotdecimal'):
                continue
        try:
            value = _number(text, node.attrs.get('scale', '0'), node.attrs.get('sign', ''))
        except (ValueError, InvalidOperation):
            continue
        _entity, start, end, dims = context
        key = (node.attrs.get('name', ''), start, end, unit, tuple(sorted(dims.items())))
        out.setdefault(key, []).append((node, value, cell.block_id))
    return out


def verify_picked(part, *, sources, picks, cik, cutoff):
    """Source-free replay checks of the picked part: every picked metric figure has one record or one refusal; each
    record's digest, source identity, shape (the picked figure's), value and visible table cell (one of the figure's
    cells). Without the snapshot, replay cannot check the fact's scale and sign attributes or its concept and members
    beyond the inventory's (whose own replay checks IDs, names and cells, not the facts behind them), nor that a
    no_fact or conflicting refusal is true; a swapped refusal fails safe (no line, a stated limitation). As
    elsewhere in the receipt, hashes establish integrity, not authenticity."""
    try:
        if picks is None:
            if part != {'status': 'no_picks', 'records': [], 'refused': []}:
                _fail()
            return part
        if (not isinstance(part, dict) or set(part) != {'status', 'records', 'refused'} or part['status'] != 'retained'
                or not isinstance(part['records'], list) or not isinstance(part['refused'], list)
                or [r.get('record_id') for r in part['records']] != sorted({r.get('record_id') for r in part['records']})):
            _fail()
        figures = {figure['id']: (figure, period, filing) for figure, period, filing in _picked_figures(picks)}
        covered = [r.get('figure_id') for r in part['records']] + [x.get('figure_id') for x in part['refused']]
        if sorted(covered) != sorted(figures):
            _fail()
        for refusal in part['refused']:
            figure = figures[refusal['figure_id']][0]
            if (set(refusal) != {'figure_id', 'reason'} or refusal['reason'] not in _REFUSALS
                    or (refusal['reason'] == 'unit_not_printed') != (figure['unit'] not in _PRINTED_UNITS)):
                _fail()
        for record in part['records']:
            figure, period, filing = figures[record['figure_id']]
            _verify_picked_record(record, figure, period, _picked_source(sources, filing['accession'], cik, cutoff))
    except (ValueError, TypeError, KeyError, AttributeError, InvalidOperation):
        _fail()
    return part


def _verify_picked_record(record, figure, period, source):
    if (source is None or not isinstance(record, dict) or set(record) != _PICKED_FIELDS
            or len(canonical_json_bytes_v1(record)) > MAX_RECORD_BYTES or record['schema_version'] != _PICKED_RECORD
            or record['record_id'] != canonical_json_digest_v1(
                _PICKED_RECORD, {k: v for k, v in record.items() if k != 'record_id'})):
        _fail()
    metadata = source.metadata
    path = record['fact_path']
    if ((record['cik'], record['accession'], record['form'], record['snapshot_id'], record['snapshot_digest'],
         record['acceptance_time']) != (metadata.cik, metadata.accession, metadata.form, metadata.snapshot_id,
                                         metadata.snapshot_digest, metadata.acceptance_time)
            or (record['concept'], record['unit'], record['members']) != (figure['concept'], figure['unit'],
                                                                          figure['members'])
            or (record['period_type'], record['period_start'], record['period_end']) != (
                period['type'], period['start'], period['end'])
            or record['unit'] not in _PRINTED_UNITS
            or format(_number(record['text'], record['scale'], record['sign']), 'f') != record['value']
            or not isinstance(path, list) or not path or any(type(i) is not int or i < 0 for i in path)
            or not _cell_matches(source.document, path, record['text'])):
        _fail()
    cell = [b.block_id for b in source.document.blocks if b.kind in ('table_data_cell', 'table_header_cell')
            and list(path[:len(b.source_location.element_path)]) == list(b.source_location.element_path)]
    if cell != [cell[0]] or cell[0] not in figure['cells']:
        _fail()


def _local(name):
    return str(name or '').split(':')[-1]


def _amount(value):
    try:
        return Decimal(str(value)).normalize()
    except (InvalidOperation, ValueError, TypeError):
        return None


def _printed_shapes(financial):
    """(accession, start, end, members, amount, concept) of every value an existing line prints. The concept is the
    row's local tag or concept name when it names one (key metrics keep the tag in `tag`; their `concept` is a display
    label), else None: the headline quarter and annual rows name only a metric and are matched by amount. An instant's
    start is None."""
    out = set()

    def walk(node):
        if isinstance(node, dict):
            if {'accession', 'period_end', 'value'} <= set(node) and _amount(node['value']) is not None:
                members = (((node['axis'], node['member']),) if node.get('axis') not in (None, 'none')
                           and node.get('member') else ())
                if members and node.get('companion') == 'operating_segments':
                    members = tuple(sorted((*members, _COMPANION)))
                named = node.get('tag') or node.get('concept')
                concept = _local(named) if named and _CONCEPT.fullmatch(_local(named)) else None
                out.add((node['accession'], node.get('period_start'), node['period_end'], members,
                         _amount(node['value']), concept))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk({k: v for k, v in financial.items() if k != 'picked'})
    return out


def _printed(shape, concept, printed):
    """A fact an existing line prints: the same filing, period, members and amount, and the same concept when the
    line names one."""
    return (*shape, concept) in printed or (*shape, None) in printed


def _axis_label(axis):
    local = re.sub(r'Axis\Z', '', axis.split(':')[-1])
    label = concept_label(local) if _CONCEPT.fullmatch(local) else None
    return label


def _picked_line(record):
    """The line for one picked record, or None when a name cannot be shown safely."""
    concept = concept_label(_local(record['concept'])) if _CONCEPT.fullmatch(_local(record['concept'])) else None
    if concept is None:
        return None
    parts = []
    axes = {m[0] for m in record['members']}
    # The companion is hidden only beside the segment axis (as segment lines treat it); elsewhere it has no safe label.
    shown_members = ([m for m in record['members'] if tuple(m) != _COMPANION]
                     if _SEGMENT_AXIS in axes else record['members'])
    for axis, member in shown_members:
        axis_words = _axis_label(axis)
        member_words = geography_label(member) if axis == _GEO_AXIS else member_label(member)
        if axis_words is None or member_words is None:
            return None
        parts.append(f'{axis_words}: {member_words}')
    end = _day(date.fromisoformat(record['period_end']))
    words = (f'as of {end}' if record['period_type'] == 'instant'
             else f'for the fiscal year ended {end}' if record['period_type'] == 'fiscal_year'
             else f"for the {_PERIOD_WORDS[record['period_type']]} months ended {end}")
    shown = ''.join(f', {p}' for p in parts)
    citation = canonical_json_digest_v1('report-picked-citation.v1', {'record_id': record['record_id']})
    line = (f"Reported {concept}{shown} ({record['concept']}), {words} (Form {record['form']}): "
            f"{record['value']} {_PRINTED_UNITS[record['unit']]}. [{citation}]")
    if (re.findall(r'\[([^\[\]]+)\]', line) != [citation]
            or answer_has_safety_issues(line + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)):
        return None
    return line, citation


def select_picked_lines(part, *, picks, financial, sources, held):
    """At most MAX_PICK_LINES lines in pick order, one per picked figure; a fact an existing line already prints is
    skipped outside the cap. Each line's evidence names the chunks that hold its figure's cells. ``printed`` lists
    the picked figures whose fact code prints, by a pick line or an existing line (#1292's research context).
    ``held`` (report_key_metrics.held_facts): operating-income values whose presentation is not verified and filings
    with a conflicting one (key metrics v11, #1605). A company-level operating-income pick of a held value, or from a
    held filing, or whose own sealed cell is not a verified operating-income row (any filing in the window, retained
    key-metric record or not), never prints under the tag's standard name: it is refused with a stated limitation
    unless a key-metric line naming the tag prints that very value (an unverified one, marked)."""
    from stock_mates.research.report_key_metric_presentation import picked_state
    result = dict(selected={}, lines=[], evidence=[], limitations=[], printed=[])
    if part['status'] == 'no_picks':
        return result
    records = {r['figure_id']: r for r in part['records']}
    printed = _printed_shapes(financial)
    chunks_of = {}
    for source in sources:
        for chunk in source.chunks:
            for span in chunk.body_source_spans:
                chunks_of.setdefault(span.block_id, []).append(chunk.chunk_id)
    omitted = unsafe = unchecked = 0
    for figure, _period, _filing in _picked_figures(picks):
        record = records.get(figure['id'])
        if record is None:
            continue
        shape = (record['accession'], record['period_start'], record['period_end'],
                 tuple(tuple(m) for m in record['members']), _amount(record['value']))
        if (_local(record['concept']) == 'OperatingIncomeLoss' and not record['members']
                and (*shape, 'OperatingIncomeLoss') not in printed
                and (record['accession'] in held['filings'] or (*shape[:3], shape[4]) in held['facts']
                     or picked_state(record, sources) != 'verified')):
            unchecked += 1
            continue
        if _printed(shape, _local(record['concept']), printed):
            result['printed'].append(figure['id'])  # #1292: code already prints this fact
            continue
        made = _picked_line(record)
        if made is None:
            unsafe += 1
            continue
        if len(result['lines']) >= MAX_PICK_LINES:
            omitted += 1
            continue
        line, citation = made
        result['selected'][figure['id']] = record['record_id']
        result['printed'].append(figure['id'])
        result['lines'].append(line)
        result['evidence'].append(dict(
            metric=f"picked:{_local(record['concept'])}", concept=record['concept'], members=record['members'],
            cik=record['cik'], value=record['value'], unit=record['unit'], status='actual',
            period_start=record['period_start'], period_end=record['period_end'], form=record['form'],
            accession=record['accession'], snapshot_id=record['snapshot_id'], record_id=record['record_id'],
            figure_id=figure['id'], chunk_ids=list(dict.fromkeys(c for b in figure['cells'] for c in chunks_of.get(b, ()))),
            citation_id=citation))
    reasons = {'unit_not_printed': 'their unit is not a currency, per-share or share amount',
               'conflicting': 'the filing presents conflicting values', 'no_fact': 'no verified fact was found'}
    for reason, words in reasons.items():
        count = sum(r['reason'] == reason for r in part['refused'])
        if count:
            result['limitations'].append(f'{count} picked figure(s) are not printed as lines: {words}.')
    if unchecked:
        result['limitations'].append(
            f'{unchecked} picked figure(s) are not printed as lines: the value tagged as operating income (loss) is '
            "not verified against the filing's presentation.")
    if unsafe:
        result['limitations'].append(f'{unsafe} picked figure line(s) cannot be shown safely.')
    if omitted:
        result['limitations'].append(
            f'{omitted} more picked figure line(s) are omitted: a report prints at most {MAX_PICK_LINES}.')
    return result
