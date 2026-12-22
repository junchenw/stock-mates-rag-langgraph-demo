"""Meaning checks for report claims and limitations (#1463, writer-claim-withholding.v5), enforced only where a real
error was found (owner decision D3, "Enforce only proven meaning checks"):

- M1 direction: a claim's "from A to B" must not run from a change line's current operand to its prior one, or from
  the later of two same-measure, same-entity lines to the earlier one;
- M4 contradicted limitation: a writer limitation must not call a key-metric measure unavailable that an F# item or a
  retained claim states for the period it names.

Both read the figure items' sealed structure (``figure_alias_items``: metric, period, value, member and, for a change
line, its signed result and its ``current``/``prior`` operands), never the printed line text, and fire only on an
unambiguous match (a value with at least three significant digits inside the claim's own rounding; an unqualified
measure). A period check and a segment-attribution check found no real error in the pre-registered 100-claim sample,
so they are not enforced (#1463); a rise or fall word against a signed result is the existing N6 check's class and is
not duplicated here. Findings join the numeric findings of the same item, so the single item patch repairs them or
the item is withheld; nothing here admits a claim.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import re

__all__ = ['claim_findings', 'figure_facts', 'limitation_findings', 'repair_figures', 'violations']

REASONS = {'M1': 'direction_contradicts_figure_line', 'M4': 'limitation_contradicted_by_report'}
_MONTHS = ('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october',
           'november', 'december')
_DATE = r'(' + '|'.join(_MONTHS) + r')\s+(\d{1,2}),\s+(\d{4})'
_SCALE = {'thousand': 10 ** 3, 'million': 10 ** 6, 'billion': 10 ** 9, 'trillion': 10 ** 12}
_QUANTITY = re.compile(r'(?P<cur>\$|\bUSD\s)?(?P<num>(?<![\w.])-?\d[\d,]*(?:\.\d+)?)(?:\s?(?P<pct>%|percent\b))?'
                       r'(?:\s?(?P<scale>thousand|million|billion|trillion)\b)?(?:\s(?P<unit>USD|dollars|shares)\b)?',
                       re.I)
_DURATIONS = {'three': 3, 'six': 6, 'nine': 9, 'twelve': 12}
_PERIODS = (
    (re.compile(r'\b(three|six|nine|twelve)[- ]months?\s+(?:period\s+)?ended\s+' + _DATE, re.I), 'months'),
    (re.compile(r'\b(quarter)\s+ended\s+' + _DATE, re.I), 'quarter'),
    (re.compile(r'\b(fiscal\s+year|year)\s+ended\s+' + _DATE, re.I), 'year'),
    (re.compile(r'\b(as\s+of|at)\s+' + _DATE, re.I), 'instant'),
    (re.compile(r'\b(?:fiscal|full[- ]year|fiscal\s+year)\s+(\d{4})\b', re.I), 'fiscal'),
)
_ABSENCE = re.compile(r'\b(?:(?:was|were|is|are)\s+not\s+(?:supplied|provided|available|included|disclosed|reported|'
                      r'stated|given|found|shown)|unavailable|no\s+(?:supplied\s+)?passages?\s+'
                      r'(?:gives?|states?|provides?|reports?|shows?))\b', re.I)
_FORWARD = re.compile(r'\b(?:guidance|outlook|forecasts?|targets?|expectations?|projections?|plans?)\b', re.I)
# A limitation about the code-appended figure lines themselves ("verified structured values are appended by code and
# not stated in this narrative") states scope, not an absence: never a contradiction (#1463 replay, unseen set).
_SCOPE = re.compile(r'\b(?:appended|verified\s+(?:structured|financial)|figure\s+lines?|structured\s+(?:financial\s+)?'
                    r'(?:values?|lines?|figures?))\b', re.I)
_SENTENCE = re.compile(r'(?<=[.;!?])\s+')
_MARKER = re.compile(r'\[[PF]\d+\]')
_CHANGE = frozenset({'diluted_share_change'})


def _number(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _months(start, end):
    """0 for an instant, else the length class in months, or None for an unusual period."""
    if start is None:
        return 0
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    return next((m for m, lo, hi in ((3, 80, 100), (6, 170, 190), (9, 260, 285), (12, 355, 375)) if lo <= days <= hi),
                None)


def _is_change(metric, path):
    return path == ('annual', 'comparisons') or metric.endswith('_yoy') or metric in _CHANGE


def figure_facts(financial, citable=()):
    """The report's figure items as JSON-safe facts, in F# order. ``citable`` names the aliases a writer item may
    cite (the derived lines); an alias is shown in a repair only for those."""
    from stock_mates.research.report_derived_metrics import figure_alias_items
    from stock_mates.research.report_key_metrics import _METRICS_V4
    aliases = figure_alias_items(financial)
    by_record = {item.get('record_id'): item for _, item in aliases.values() if item.get('record_id')}
    facts = []
    for alias, (path, item) in aliases.items():
        metric = item.get('metric') or ''
        if _number(item.get('value')) is None or not item.get('period_end'):
            continue
        kind, entity, names = 'usd', None, []
        if path == ('derived',) or path == ('annual', 'comparisons'):
            kind = 'pct' if path != ('derived',) or item.get('unit') == 'percent' else 'usd'
            if metric.startswith('segment_'):
                numerator = by_record.get(next((i.get('record_id') for i in item.get('inputs', ())
                                                if i.get('role') == 'numerator'), None)) or {}
                entity = numerator.get('member_label')
            names = ['free cash flow'] if metric == 'free_cash_flow' else []
        elif metric.startswith(('segment:', 'geography:')):
            entity = item.get('member_label')
            names = ['revenue'] if ':revenue:' in metric else ['operating income', 'operating loss']
        elif metric.startswith('per_share:'):
            if 'Shares' not in metric:
                continue  # per-share amounts are too short to match safely
            kind, names = 'shares', ['shares']
        elif metric.startswith('picked:'):
            continue  # picked lines carry no member, period words or measure name to check against
        elif path == ('key_metrics',):
            entry = _METRICS_V4.get(metric)
            names = sorted({entry[0], entry[3]}) if entry else []
        else:
            names = {'revenues': ['revenue'], 'net_income': ['net income', 'net loss', 'net earnings']}.get(metric, [])
        fact = dict(alias=alias, citable=alias in citable, path=list(path), kind=kind, metric=metric,
                    value=str(item['value']), start=item.get('period_start'), end=item['period_end'],
                    months=_months(item.get('period_start'), item['period_end']), entity=entity, names=names)
        if _is_change(metric, path):
            fact['change'] = {i['role']: str(i['value']) for i in item.get('inputs', ())
                              if i.get('role') in ('current', 'prior')}
        facts.append(fact)
    return facts


def _quantities(text):
    out = []
    for m in _QUANTITY.finditer(text):
        num = m['num'].replace(',', '')
        if re.fullmatch(r'(?:19|20)\d\d', num) and not (m['cur'] or m['pct'] or m['scale']):
            continue
        unit = (m['unit'] or '').lower()
        if m['pct']:
            kind = 'pct'
        elif unit == 'shares':
            kind = 'shares'
        elif m['cur'] or unit in ('usd', 'dollars'):
            kind = 'usd'
        elif len(num.lstrip('-').split('.')[0]) >= 7:
            kind = 'raw'  # a code line's unscaled amount copied without its unit
        else:
            continue
        scale = Decimal(_SCALE.get((m['scale'] or '').lower(), 1))
        places = len(num.split('.')[1]) if '.' in num else 0
        tolerance = Decimal(5) * Decimal(10) ** (-places - 1) * scale
        out.append(dict(kind=kind, value=Decimal(num) * scale, tolerance=tolerance,
                        digits=len(num.lstrip('-').replace('.', '').lstrip('0')), start=m.start(), end=m.end(),
                        token=m.group().strip()))
    return out


def _near(quantity, value):
    return quantity['digits'] >= 3 and abs(abs(quantity['value']) - abs(Decimal(value))) <= quantity['tolerance']


def _matches(quantity, facts, cited):
    out = []
    for fact in facts:
        if quantity['kind'] == 'pct':
            if fact['kind'] != 'pct' or fact['alias'] not in cited:
                continue
        elif fact['kind'] not in (('usd', 'shares') if quantity['kind'] == 'raw' else (quantity['kind'],)):
            continue
        if _near(quantity, fact['value']):
            out.append(fact)
    return out


def _periods(text):
    """Absolute period phrases in ``text``: [{'months', 'end', 'year'}], in text order (0 months for an instant;
    no end for "fiscal <year>")."""
    out = []
    for pattern, kind in _PERIODS:
        for m in pattern.finditer(text):
            groups = m.groups()
            if kind == 'fiscal':
                out.append(dict(months=12, end=None, year=int(groups[0]), start=m.start()))
                continue
            month, day, year = groups[-3:]
            try:
                end = date(int(year), _MONTHS.index(month.lower()) + 1, int(day)).isoformat()
            except ValueError:
                continue
            months = (_DURATIONS[groups[0].lower()] if kind == 'months' else 3 if kind == 'quarter'
                      else 12 if kind == 'year' else 0)
            out.append(dict(months=months, end=end, year=int(year), start=m.start()))
    return sorted(out, key=lambda p: p['start'])


def _sentence_findings(sentence, facts, cited):
    found = []
    quantities = _quantities(sentence)
    # M1 (a): "from A to B" with A the change's current operand and B its prior one, or A the later of two lines.
    for m in re.finditer(r'\bfrom\s+', sentence):
        first = next((q for q in quantities if 0 <= q['start'] - m.end() <= 3), None)
        if first is None:
            continue
        second = next((q for q in quantities if q['start'] > first['end']
                       and re.search(r'\bto\s*$', sentence[first['end']:q['start']])
                       and q['start'] - first['end'] < 90), None)
        if second is None:
            continue
        for fact in facts:
            change = fact.get('change') or {}
            if (set(change) == {'current', 'prior'} and Decimal(change['current']) != Decimal(change['prior'])
                    and _near(first, change['current']) and _near(second, change['prior'])
                    and not (_near(first, change['prior']) and _near(second, change['current']))):
                found.append(dict(rule='M1', figure=fact['alias'], token=f"{first['token']} / {second['token']}"))
        for a in _matches(first, facts, cited):
            for b in _matches(second, facts, cited):
                if ((a['metric'], a['entity'], a['months']) == (b['metric'], b['entity'], b['months'])
                        and 'change' not in a and a['end'] > b['end']
                        and not (_near(first, b['value']) and _near(second, a['value']))):
                    found.append(dict(rule='M1', figure=a['alias'], token=f"{first['token']} / {second['token']}"))
    return found


def claim_findings(text, facts, citation_ids=()):
    """M1 findings for one claim or sentence: [{'rule', 'figure', 'token'}], in text order (empty when it passes).
    ``citation_ids`` are the item's own citations; a percent is matched only to a row it cites."""
    if not facts:
        return []
    cited = set(citation_ids) | set(re.findall(r'\[(F\d+)\]', text))
    plain = _MARKER.sub('', text)
    found = []
    for sentence in (s for s in _SENTENCE.split(plain) if s.strip()):
        for finding in _sentence_findings(sentence, facts, cited):
            if finding not in found:
                found.append(finding)
    return found


def _stems(text):
    return ' '.join(re.sub(r's$', '', w) for w in re.findall(r'[a-z]+', text.lower()))


def _stated_months(text):
    m = re.search(r'\b(three|six|nine|twelve)[- ]months?\b', text, re.I)
    if m:
        return _DURATIONS[m.group(1).lower()]
    if re.search(r'\bquarter(?:ly)?\b', text, re.I):
        return 3
    if re.search(r'\b(?:fiscal|full)[- ]year\b|\bannual\b', text, re.I):
        return 12
    return None


# A measure qualified by one of these words right before it, by a breakdown right after it ("by segment"), or by a
# segment or geography name on either side is a part or another figure, never the line's total.
_QUALIFIERS = ('segment geographic geographical regional region product program business unit division divisional '
               'subsidiary international domestic country countries brand per current noncurrent restricted portion '
               'timing breakdown composition component maturity maturities schedule')
_BREAKDOWN_NOUNS = 'segment geography geographic region product program business unit division country countries brand'


def _stem_words(words):
    """Word lists compared with ``_stems`` output are stemmed the same way ("business" -> "busines")."""
    return sorted(set(_stems(words).split()))


_QUALIFIERS = frozenset(_stem_words(_QUALIFIERS))
_BREAKDOWN = re.compile(r'\s*for\s+each\b|\s*(?:\w+\s+)?(?:for|of|in|at|within)\s+(?:the\s+|each\s+|a\s+)?'
                        r'(?:\w+\s+)?(?:' + '|'.join(_stem_words(_BREAKDOWN_NOUNS)) + r')\b')
_BREAKDOWN_WORDS = frozenset(_stem_words('by per across'))
# A relative period ("prior-year", "previous quarter") is never matched to a line's own period.
_RELATIVE = re.compile(r'\b(?:prior[- ]year|prior\s+(?:period|quarter|fiscal)|previous|preceding|year[- ]earlier|'
                       r'comparative|historical)\b', re.I)
_CLAUSE = re.compile(r'(?<=[;.!?])\s+|,\s+(?:and|but|while|whereas)\s+')


def _unqualified(stems, name, entities):
    """Whether the stemmed measure ``name`` occurs in ``stems`` with no qualifier before or breakdown after it."""
    for m in re.finditer(r'\b' + re.escape(_stems(name)) + r'\b', stems):
        before, after = stems[:m.start()].split()[-3:], stems[m.end():]
        if (any(w in _QUALIFIERS for w in before[-2:]) or _BREAKDOWN.match(after)
                or _BREAKDOWN_WORDS & set(after.split()[:3])):
            continue
        if any(re.search(r'\b' + re.escape(e) + r'$', ' '.join(before))
               or re.match(r'\s*(?:for|of|in|at|within)\s+(?:the\s+)?' + re.escape(e) + r'\b', after)
               for e in entities):
            continue
        return True
    return False


def _period_named(clause):
    """The period a clause names: ('relative',), ('absolute', [(months, end, year)]), ('length', months) or None."""
    if _RELATIVE.search(clause):
        return ('relative',)
    periods = _periods(clause)
    if periods:
        return ('absolute', [(p['months'], p['end'], p['year']) for p in periods])
    months = _stated_months(clause)
    return ('length', months) if months is not None else None


def _covers(named, months, end):
    """Whether a period of ``months`` ending ``end`` is the one ``named`` (any period when nothing is named)."""
    if named is None:
        return True
    if named[0] == 'relative':
        return False
    if named[0] == 'length':
        return named[1] == months
    for length, stated_end, year in named[1]:
        if length != months:
            continue
        if stated_end is None:  # "fiscal 2025": a December year end only
            if end[5:7] == '12' and int(end[:4]) == year:
                return True
        elif abs((date.fromisoformat(stated_end) - date.fromisoformat(end)).days) <= 7:
            return True
    return False


def _claim_covers(named, sentence):
    """Whether a claim sentence states its figure for the period ``named``."""
    if named is None:
        return True
    if named[0] == 'relative':
        return False
    periods = _periods(sentence)
    if named[0] == 'length':
        return len(periods) == 1 and periods[0]['months'] == named[1]
    return len(periods) == 1 and periods[0]['end'] is not None and _covers(named, periods[0]['months'],
                                                                           periods[0]['end'])


def limitation_findings(text, facts, claims=()):
    """M4 for one writer limitation: one of its clauses calls a key-metric measure unavailable although an F# item
    for that measure, or a retained claim sentence stating it with a number, covers the period that clause names
    (length and end date; a relative period never matches; any period when it names none). Forward-looking wording,
    a limitation about the appended figure lines themselves and a qualified measure never count. ``claims`` are the
    retained claim texts."""
    if not facts or _FORWARD.search(text) or _SCOPE.search(text):
        return []
    entities = {_stems(f['entity']) for f in facts if f['entity'] and _stems(f['entity'])}
    from stock_mates.research.report_key_metrics import _METRICS_V4
    names = sorted({n for entry in _METRICS_V4.values() for n in (entry[0], entry[3])})
    sentences = [s for c in claims for s in _SENTENCE.split(_MARKER.sub('', c)) if s.strip()]
    for clause in (c for c in _CLAUSE.split(_MARKER.sub('', text)) if c.strip()):
        if not _ABSENCE.search(clause):
            continue
        stated, named = _stems(clause), _period_named(clause)
        for fact in facts:
            if fact['path'] != ['key_metrics']:
                continue
            for name in fact['names']:
                if _unqualified(stated, name, entities) and _covers(named, fact['months'], fact['end']):
                    return [dict(rule='M4', figure=fact['alias'], token=name)]
        # A retained claim may state any key-metric measure, printed as a line or not (the key-metric vocabulary).
        for name in names:
            if not _unqualified(stated, name, entities):
                continue
            for sentence in sentences:
                if (_unqualified(_stems(sentence), name, entities) and _quantities(sentence)
                        and _claim_covers(named, sentence)):
                    return [dict(rule='M4', figure=None, claim=True, token=name)]
    return []


def violations(findings):
    """numeric_check-shaped violations: one per rule that fires, in rule order."""
    rules = {f['rule'] for f in findings}
    return [dict(rule=rule, reason=REASONS[rule]) for rule in ('M1', 'M4') if rule in rules]


def repair_figures(findings, facts):
    """What a repair item is told about each finding, from structure only: the figure's measure, period and value
    and, for a change, its prior and current values in that order. The alias is given only for a row the writer
    may cite; another row is described, never named, so a patch cannot cite it."""
    by_alias = {f['alias']: f for f in facts}
    out = []
    for finding in findings:
        entry = dict(rule=finding['rule'], reason=REASONS[finding['rule']], flagged=finding['token'])
        fact = by_alias.get(finding.get('figure'))
        if fact is not None:
            if fact['citable']:
                entry['figure_id'] = fact['alias']
            entry.update(measure=(fact['names'] or [fact['metric'].replace('_', ' ')])[0], value=fact['value'],
                         period_start=fact['start'], period_end=fact['end'])
            if fact['entity']:
                entry['entity'] = fact['entity']
            if set(fact.get('change') or ()) == {'current', 'prior'}:
                entry.update(prior_value=fact['change']['prior'], current_value=fact['change']['current'],
                             signed_change=fact['value'])
            elif 'change' in fact:
                entry['signed_change'] = fact['value']
        if finding.get('claim'):
            entry['stated_by'] = 'a retained claim'
        if entry not in out:
            out.append(entry)
    return out
