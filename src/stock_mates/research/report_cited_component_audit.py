"""Deterministic audit of components a claim's cited passages state and the report omits (#1049).

writer-cited-component-audit.v1 reads each sentence of the passages a section's claims cite and
lists the items no claim of that section states and no limitation declares:

- numerals: counts, percentages, percentage points and basis points that numeric-claim-policy.v8
  allows in a narrative claim. Currency amounts, scale-word quantities, years, dates and filing
  references are never items, and a monetary sentence yields only its percent and basis-point
  figures. Figures compare without separators;
- names: runs of capitalised words, carried anywhere in the report (an issuer named once is not
  an omission) or by their initials, so a passage's legal name matches the report's acronym;
- list members: a series of three or more short members joined by commas and a final and/or;
- the report-component-retention.v2 modality cues, carried when the section states the cue.

It never reads semantics, never rewrites text and never blocks delivery. Repair v5 offers the
findings to the existing item patch as optional extension items; the receipt records every
finding with its outcome and what the delivered claims still omit.
"""
import re

from stock_mates.research.report_component_retention import MODALITY, _SENTENCE, _alias_order
from stock_mates.research.report_planner_led import expand_candidates

POLICY = 'writer-cited-component-audit.v1'
KINDS = ('numeral', 'name', 'list', 'cue')
MISSING_LIMIT = 8  # item values listed per offered sentence
MIN_WORDS = 4  # shorter lines are headings, page numbers and table cells

_UNIT = r'(?:%|percent(?:age)?(?:\s+points?)?\b|basis\s+points?\b|bps\b)'
_NUMERAL = re.compile(r'(?<![\w.$,])(\d[\d,]*(?:\.\d+)?)(\s*' + _UNIT + r')?', re.I)
_SCALE = re.compile(r'\s*(?:million|billion|thousand|trillion|mn|bn)\b', re.I)
_MONTH = r'(?:January|February|March|April|May|June|July|August|September|October|November|December)'
_DATE = re.compile(_MONTH + r'\s+\d{1,2}(?:,?\s+(?:19|20)\d{2})?|\b' + _MONTH + r'\s+(?:19|20)\d{2}', re.I)
_FILING = re.compile(r'\b(?:Item|Items|Note|Notes|Part|Form|Rule|Section|Topic|ASU|No\.|Table|Exhibit|page|Article|Schedule)\s*$', re.I)
_NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')
_NAME = re.compile(r"[A-Z][\w&'’\-]*(?:\s+(?:(?:of|for|&)\s+)?[A-Z][\w&'’\-]*)*")
_WORD = re.compile(r"[a-z0-9][a-z0-9'’\-]*")
_TRIGGER = re.compile(r'.*\b(?:including|include[sd]?|such\s+as|consist(?:s|ing)?\s+of|compris(?:e[sd]?|ing)|are|is|was|were|as)\s+', re.I)
_MEMBER_END = re.compile(r'\s+(?:that|which|who|with|to|in|for|by|as|from|at|on|including|because)\b.*', re.I)
# Function words stripped from a name's edges.
_EDGE = frozenset('''a an the we our us its it in on at for of by as to this these those such each other if when while
although however additionally also further furthermore moreover some many most all any certain during after before
since under through with without from into over and or but because accordingly therefore thus there they he she
his her their see per'''.split())
# A name made only of these is document structure, not an identity.
_STRUCTURE = frozenset('''item items part note notes table contents form annual quarterly report reports exchange act
securities commission sec management management's management’s discussion analysis risk factors financial statements
consolidated condensed results operations united states u.s inc corporation corp ltd llc plc company company's company’s
board directors gaap fiscal quarter year years total net sales revenue revenues income period periods ended
january february march april may june july august september october november december'''.split())


def _sentences(body):
    return [s.strip() for s in _SENTENCE.split(body) if s.strip()]


def _numbers(text):
    return {n.replace(',', '') for n in _NUMBER.findall(text)}


def numeral_items(sentence):
    """Surface forms of the numerals policy v8 lets a claim carry from this sentence."""
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    # Evidence equal to the sentence: only non-containment rules can fire, i.e. a monetary sentence.
    monetary = any(v['rule'] != 'N3' for v in numeric_violations_v8(sentence, sentence))
    dates = [m.span() for m in _DATE.finditer(sentence)]
    found = []
    for match in _NUMERAL.finditer(sentence):
        core, unit = match.group(1).rstrip(','), match.group(2)
        before, after = sentence[:match.start()], sentence[match.end():]
        if (_SCALE.match(after) or any(a <= match.start() < b for a, b in dates) or _FILING.search(before)
                or re.match(r'-[KQ]\b', after) or not unit and (monetary or re.fullmatch(r'(?:19|20)\d{2}', core))):
            continue
        found.append(core + (unit or ''))
    return found


def _name_tokens(run):
    tokens = [re.sub(r"['’]s$", '', t) for t in run.split()]
    while tokens and tokens[0].lower() in _EDGE:tokens.pop(0)
    while tokens and tokens[-1].lower() in _EDGE:tokens.pop()
    return tokens


def name_items(sentence):
    """Capitalised runs that name an identity; a lone capitalised word counts only mid-sentence."""
    found = []
    for match in _NAME.finditer(sentence):
        tokens = _name_tokens(match.group())
        if not tokens or all(t.lower() in _STRUCTURE or t.lower() in _EDGE for t in tokens):
            continue
        if len(tokens) == 1 and (match.start() == 0 or len(tokens[0]) < 3):
            continue
        found.append(' '.join(tokens))
    return found


def _member(text):
    text = _MEMBER_END.sub('', text.strip(' .;:'))
    text = re.sub(r'^(?:the|a|an)\s+', '', text, flags=re.I).lower()
    words = text.split()
    return ' '.join(words) if 0 < len(words) <= 4 and not re.search(r'\d', text) else None


def list_items(sentence):
    """Members of every series of three or more: `x, y(,) and z` with short, figure-free members."""
    found = []
    for clause in re.split(r'[;:()]', sentence):
        parts = re.split(r',\s*', clause)
        for start in range(len(parts) - 1):
            lead = _TRIGGER.sub('', parts[start])
            first = _member(lead if lead != parts[start] else ' '.join(parts[start].split()[-3:]))
            members = [first] if first else []
            for part in parts[start + 1:]:
                if not members:break
                closing = re.match(r'(?:and|or)\s+(.*)', part, re.I)
                if closing:
                    members.append(_member(closing.group(1)))
                    break
                split = re.split(r'\s+(?:and|or)\s+', part, maxsplit=1)
                if len(split) == 2:
                    members += [_member(split[0]), _member(split[1])]
                    break
                members.append(_member(part))
            else:
                members = []
            if len(members) >= 3 and all(members):
                found += [m for m in members if m not in found]
                break
    return found


def _content(member):
    return [w for w in _WORD.findall(member) if len(w) >= 3 and w not in _EDGE]


def _carried(kind, value, section_text, report_text):
    if kind == 'numeral':
        return _numbers(value) <= _numbers(section_text)
    if kind == 'name':
        initials = ''.join(t[0] for t in value.split() if t[0].isupper())
        return (value.lower() in report_text.lower()
                or len(initials) >= 2 and re.search(r'\b' + re.escape(initials) + r'\b', report_text) is not None)
    if kind == 'list':
        words = set(_WORD.findall(section_text.lower()))
        return all(w in words for w in _content(value))
    return re.search(r'\b' + re.escape(value), section_text.lower()) is not None


def sentence_items(sentence):
    """Every candidate item of one passage sentence, before the carried check, deduplicated in order."""
    if len(re.findall(r'[A-Za-z]+', sentence)) < MIN_WORDS:
        return []
    candidates = ([('numeral', v) for v in numeral_items(sentence)] + [('name', v) for v in name_items(sentence)]
                  + [('list', v) for v in list_items(sentence) if _content(v)])
    for pattern, key in MODALITY:
        if pattern.search(sentence):
            candidates.append(('cue', key.strip()))
    seen, items = set(), []
    for kind, value in candidates:
        if (kind, value) not in seen:
            seen.add((kind, value))
            items.append({'kind': kind, 'value': value})
    return items


def uncarried(items, *, section_text, report_text):
    return [i for i in items if not _carried(i['kind'], i['value'], section_text, report_text)]


def _texts(claims, limitations, section_id=None):
    chosen = [c['text'] for c in claims if section_id is None or c['section'] == section_id]
    return '\n'.join(chosen + [str(item) for item in limitations])


def audit_findings(claims, *, limitations, package, report_plan):
    """Uncarried items per cited passage sentence, as {'section_id', 'alias', 'sentence_index',
    'sentence', 'items'}; deterministic order.

    Per plan section, its claims' cited passages (plan-listed first, then by alias); within a
    passage, sentences carrying a numeral first, then a name, a list member, a cue, each group in
    sentence order.
    """
    passages = {row['id']: row for row in expand_candidates(package['passages'])}
    report_text = _texts(claims, limitations)
    found = []
    for section in report_plan['sections']:
        section_text = _texts(claims, limitations, section['id'])
        cited = {alias for c in claims if c['section'] == section['id'] for alias in c['citation_ids']} & set(passages)
        planned = set(section['rows'])
        for alias in sorted(cited, key=lambda a: (a not in planned, _alias_order(a))):
            rows = []
            for index, sentence in enumerate(_sentences(passages[alias]['body'])):
                items = uncarried(sentence_items(sentence), section_text=section_text, report_text=report_text)
                if items:
                    rank = min(KINDS.index(i['kind']) for i in items)
                    rows.append((rank, index, {'section_id': section['id'], 'alias': alias, 'sentence_index': index,
                                               'sentence': sentence, 'items': items}))
            found += [row for _, _, row in sorted(rows, key=lambda r: r[:2])]
    return found


def remaining(finding, *, claims, limitations):
    """The finding's item values the given claims still omit."""
    items = uncarried(finding['items'], section_text=_texts(claims, limitations, finding['section_id']),
                      report_text=_texts(claims, limitations))
    return [i['value'] for i in items]


def _plain_name(value):
    return re.sub(r'[\s\-‐-―]+', ' ', value).lower()


def added_names_supported(old_text, new_text, evidence):
    """v5 extension rule: every name in each added sentence appears in the cited evidence or the original
    claim, compared case-insensitively with hyphens as spaces, or is the initials of a name there."""
    known = _plain_name(evidence + '\n' + old_text)
    initials = {''.join(t[0] for t in _name_tokens(run) if t[0].isupper())
                for text in (evidence, old_text) for s in _sentences(text) for run in name_items(s)}
    for sentence in _sentences(re.sub(r'\[[^\[\]]*\]', '', new_text)):
        for name in name_items(sentence):
            if _plain_name(name) not in known and name not in initials:
                return False
    return True
