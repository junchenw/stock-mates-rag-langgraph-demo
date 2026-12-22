"""Deterministic claim-grounding check for adaptive v2 claims under numeric repair v4 (#984).

G1: a sentence's period label (quarter or three months, six months, nine months, fiscal year)
must match the period that governs the content it cites. The governing period of a location in
a cited body is the period phrase of its own sentence, else of the latest earlier sentence in its
paragraph, else the nearest preceding standalone period-heading line; when the body has such
lines but the location precedes the first, it has no stated period. Only a body without heading
lines falls back to its heading path and context, which can name a section that began before the
passage. A sentence without its own label continues the claim's previous label. A figure
locates its content; a figure-less sentence is checked against the periods its cited bodies
state and against the period of the body segment its content words align with.

#1384 (report-numeric-repair.v10, report-answer-mode.v5): a caveat is not a period claim. In a sentence without a
percent figure, a period phrase that names what the evidence lacks ("the passages do not give ... for fiscal 2025",
", not a forecast for the full year", "the full-year figure is not covered") gives no label. The exemption only clears:
a sentence fails only when both its literal label and its caveat-free label fail. In the figure-less alignment, the
block before a body's first heading line is governed by the period it states itself when it states exactly one kind,
as a figure's own sentence already governs it; otherwise it has no stated period.

The check is lexical, not entailment. Findings only reject: a claim that fails becomes a withheld
item that the single numeric patch may repair; nothing here admits or rewrites text. A lexical
support floor (G3) was measured with it and dropped: it hit 87 of 427 clean held-out claims.
"""
import re

REASON = 'period_label_not_governing'
ALIGN_MIN = 5  # shared content tokens for a figure-less sentence to align with one body segment
ALIGN_MARGIN = 1.5  # ... and at least this multiple of the next best segment's overlap

_KINDS = {
    'Q': r'\b(?:first|second|third|fourth)\s+(?:fiscal\s+)?quarters?\b|\bthree[- ]months?\b|\bQ[1-4]\b',
    'H': r'\bsix[- ]months?\b|\bfirst\s+half\b',
    'N': r'\bnine[- ]months?\b',
    'Y': r'\bfiscal\s+(?:year\s+)?(?:19|20)\d{2}\b|\b(?:full|fiscal)[- ]years?\b|\btwelve[- ]months?\b|\byears?\s+ended\b',
}
_YEAR_TO_DATE = re.compile(r'\byear[- ]to[- ]date\b', re.I)
_FIGURE = re.compile(r'(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(?:%|(?:percent(?:age)?(?:\s+points?)?|basis\s+points?|bps)\b)', re.I)
_SENTENCE = re.compile(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])')
_MARKER = re.compile(r'\[[PF]\d+\]')
_TOKEN = re.compile(r"[A-Za-z][A-Za-z\-]{3,}|\d[\d,.]*\d|\d")
_STOP = frozenset(
    'the a an and or of to in for on by with as at from that this these those is are was were be been its it their his '
    'her which who whom while also not no than then into over under per more most less such other can could may might '
    'will would should has have had including include includes primarily mainly due partly offset company companys '
    'report reports quarterly annual filing says states said stated describes noted notes according fiscal quarter '
    'months month year years ended period periods compared higher lower increased decreased increase decrease'.split())


_PERIOD = '(?:' + '|'.join(_KINDS.values()) + r'|\byear[- ]to[- ]date\b)'
_CLAUSE = re.compile(r'\s*[;:]\s*|,?\s+\b(?:and|but|so|while|whereas|although|though|because|which)\b\s+', re.I)
_EVIDENCE = r'(?:passages?|filings?|10-[KQ]s?|sources?|evidence|documents?|excerpts?)'
_COVER = (r'(?:state|give|include|provide|disclose|report|show|contain|cover|break\s+out|quantify|specify|mention|'
          r'address|explain|separate)')
_META = (r'(?:forecasts?|estimates?|projections?|guidance|amounts?|figures?|totals?|results?|numbers?|values?|data|'
         r'information|details?|breakdowns?)')
# Caveat spans, each cut at the next comma: an evidence noun with a negated coverage verb; a negated period
# (", not fiscal 2025", "are not full-year amounts"); a meta noun phrase that is not covered or cannot be determined.
_ABSENT = re.compile(rf'\b{_EVIDENCE}\s+(?:do|does|did)\s+not\s+(?:\w+ly\s+)?{_COVER}\b[^,]*', re.I)
_NOT_PERIOD = re.compile(rf'(?:,|\b(?:is|are|was|were|be)\b)\s+not\s+(?:(?:a|an|the)\s+)?(?:{_META}\s+(?:for|of)\s+)?'
                         rf'(?:the\s+)?(?={_PERIOD})[^,]*', re.I)
_NOT_COVERED = re.compile(rf'^(?:(?:and|but|so)\s+)?(?:the|this|that|these|those)\b[^,]{{0,60}}?\b{_META}\s+'
                          r'(?:(?:is|are|was|were)\s+not|cannot\s+be)\s+(?:covered|stated|given|disclosed|provided|'
                          r'included|shown|available|reported|determined|calculated|derived|computed|confirmed)\b.*', re.I)


def period_kinds(text):
    kinds = {k for k, pattern in _KINDS.items() if re.search(pattern, text, re.I)}
    return kinds | {'H', 'N'} if _YEAR_TO_DATE.search(text) else kinds


def _headings(body):
    """Standalone period-heading lines as (start, end, kinds), in body order."""
    found, offset = [], 0
    for line in body.split('\n'):
        stripped = line.strip()
        kinds = period_kinds(stripped)
        if kinds and len(stripped) <= 100 and len(stripped.split()) <= 14 and not stripped.endswith('.'):
            found.append((offset, offset + len(line), kinds))
        offset += len(line) + 1
    return found


def _governing(row, index, headings):
    """The governing period kinds at body[index]; 'unstated' or None (no period anywhere)."""
    body = row['body']
    start = max(body.rfind('. ', 0, index), body.rfind('\n', 0, index)) + 1
    ends = [e for e in (body.find('. ', index), body.find('\n', index)) if e >= 0]
    own = period_kinds(body[start:min(ends) if ends else len(body)])
    if own:
        return own
    before = [h for h in headings if h[1] <= index]
    # A paragraph's lead sentence governs the sentences after it, up to a blank line or heading.
    paragraph = max(body.rfind('\n\n', 0, start) + 2, before[-1][1] if before else 0)
    for sentence in reversed(_SENTENCE.split(body[paragraph:start])):
        if period_kinds(sentence):
            return period_kinds(sentence)
    if before:
        return before[-1][2]
    if headings:
        return 'unstated'
    return period_kinds(' '.join(row['heading_path']) + '\n' + row['context']) or None


def claimed_kinds(sentence):
    """The period kinds a sentence claims: its literal kinds without caveat spans; a percent-figure sentence keeps all."""
    if _FIGURE.search(sentence):
        return period_kinds(sentence)
    kept = [_NOT_PERIOD.sub('', _ABSENT.sub('', clause)) for clause in _CLAUSE.split(sentence)
            if not _NOT_COVERED.match(clause.strip())]
    return period_kinds(' '.join(kept))


def _lead_kinds(text):
    kinds = period_kinds(text)
    return kinds if len(kinds) == 1 else 'unstated'


def _tokens(text):
    return {t.lower().rstrip('.,')[:7] for t in _TOKEN.findall(text) if t.lower() not in _STOP}


def sentences(text):
    return [s.strip() for s in _SENTENCE.split(re.sub(r'\s+', ' ', _MARKER.sub('', text))) if s.strip()]


def _period_finding(sentence, rows, label):
    if not label:
        return None
    figures = {m.group(1).replace(',', '') for m in _FIGURE.finditer(sentence)}
    layouts = [(row, _headings(row['body'])) for row in rows]
    if figures:
        for figure in sorted(figures):
            governing = [_governing(row, m.start(), headings) for row, headings in layouts
                         for m in _FIGURE.finditer(row['body']) if m.group(1).replace(',', '') == figure]
            if governing and not any(g is None or g != 'unstated' and g & label for g in governing):
                stated = set().union(*(g for g in governing if g != 'unstated'))
                return {'figure': figure, 'label': sorted(label), 'governing': sorted(stated) or 'unstated'}
        return None
    stated = set()
    for row, headings in layouts:
        stated |= period_kinds(row['body']) | period_kinds(' '.join(row['heading_path']) + '\n' + row['context'])
    if stated and not stated & label:
        return {'label': sorted(label), 'governing': sorted(stated)}
    own = _tokens(sentence)
    segments = []
    for row, headings in layouts:
        if not headings:
            continue
        cuts = [0, *(h[0] for h in headings), len(row['body'])]
        for i in range(len(cuts) - 1):
            kinds = headings[i - 1][2] if i else _lead_kinds(row['body'][cuts[0]:cuts[1]])
            segments.append((len(own & _tokens(row['body'][cuts[i]:cuts[i + 1]])), kinds))
    if not segments:
        return None
    segments.sort(key=lambda s: -s[0])
    best, runner_up = segments[0], segments[1][0] if len(segments) > 1 else 0
    if (best[0] >= ALIGN_MIN and best[0] >= ALIGN_MARGIN * max(runner_up, 1)
            and (best[1] == 'unstated' or not best[1] & label)):
        return {'label': sorted(label), 'governing': 'unstated' if best[1] == 'unstated' else sorted(best[1])}
    return None


def grounding_findings(text, rows):
    """Per-sentence G1 findings for one claim: [{'rule', 'sentence', 'label', 'governing', ...}]."""
    found, literal, label = [], set(), set()
    for sentence in sentences(text):
        # A sentence without its own period label continues the claim's previous one (literal and claimed alike).
        literal, label = period_kinds(sentence) or literal, claimed_kinds(sentence) or label
        period = _period_finding(sentence, rows, label)
        # The caveat exemption only clears: the literal label must fail too.
        if period and (literal == label or _period_finding(sentence, rows, literal)):
            found.append({'rule': 'G1', 'sentence': sentence, **period})
    return found


def grounding_violations(text, rows):
    """numeric_check-shaped violations: at most one G1 violation per claim."""
    return [dict(rule='G1', reason=REASON)] if grounding_findings(text, rows) else []
