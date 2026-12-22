"""Deterministic claim-date check for adaptive v2 claims (report-claim-dates.v2).

D1: a claim sentence may not state a calendar day its cited passages (body and context) never write. Checked forms:
"June 30, 2026" (comma optional, abbreviated month or ordinal day allowed), "30 June 2026", 2026-06-30 and 6/30/2026.
A full date fails when
1. it is no calendar date ("September 31, 2026"); or
2. it is not the last day of its month, no cited passage states that day of that month (the full date in a checked
   form, or "July 2", "2 July", "Jul. 2nd" with or without a year), and it is neither a cited filing's report_date
   nor that date less 52 or 53 weeks (a 52/53-week fiscal calendar's comparison period end).

v1 (#1115) checked every full date against the cited text, SEC column headers and filing metadata. Its zero-spend precision
study (owner direction "enforce only proven checks"; decision "N2/D1 B-only") found 1 real error in 79 sampled hits:
almost every hit was a correct period end, comparison period or status date (all month-ends, or a 52/53-week
filer's period ends). v2 keeps only the invented-day shape, which caught real errors at two issuers. What v1 caught
that v2 lets through: a wrong month-end (a period end the cited text does not state, a derived prior-year date, a
filing named for a period it does not cover); G1 grounding still owns period kinds.

Month-year, month-day without a year, bare years and quarter or fiscal labels are not checked. The check is lexical
and only rejects: a failing sentence goes through the numeric patch and sentence-level withholding.
"""
import calendar
import re
import unicodedata
from datetime import date, timedelta

POLICY = 'report-claim-dates.v2'
REASON = 'claim_date_not_in_cited_text'
FISCAL_WEEKS = (52, 53)

_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
           'October', 'November', 'December')
_MONTH = r'(?:' + '|'.join(_MONTHS) + r'|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?'
_DAY = r'(\d{1,2})(?:st|nd|rd|th)?'
_YEAR = r'((?:19|20)\d{2})'
_FORMS = (
    (re.compile(r'\b(' + _MONTH + r')\s+' + _DAY + r'(?:,\s*|\s+)' + _YEAR + r'\b', re.I), (3, 1, 2)),
    (re.compile(r'\b' + _DAY + r'\s+(?:of\s+)?(' + _MONTH + r'),?\s+' + _YEAR + r'\b', re.I), (3, 2, 1)),
    (re.compile(r'\b' + _YEAR + r'-(\d{2})-(\d{2})\b'), (1, 2, 3)),
    (re.compile(r'(?<![\d/])(\d{1,2})/(\d{1,2})/' + _YEAR + r'(?![\d/])'), (3, 1, 2)),
)
# The numeric guard's own sentence boundary, so patch items and sentence-level keeps agree.
_SENTENCE = re.compile(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])')


def _month(token):
    token = token.lower().rstrip('.')
    return next(i for i, m in enumerate(_MONTHS, 1) if m.lower().startswith(token))


def stated_dates(text, *, impossible=False):
    """(date, start, end) for every checked full date in text, in no particular order.

    With impossible=True a date-shaped match that is no calendar date ("September 31, 2026") is kept
    as (matched text, start, end): a claim stating it is never grounded.
    """
    found = []
    for pattern, (y, m, d) in _FORMS:
        for match in pattern.finditer(text):
            month = match[m] if match[m].isdigit() else _month(match[m])
            try:
                found.append((date(int(match[y]), int(month), int(match[d])), match.start(), match.end()))
            except ValueError:
                if impossible:
                    found.append((match.group(), match.start(), match.end()))
    return found


def _normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', text).split())


def _day_in_text(day, body):
    """Whether body states this day of this month: the full date in a checked form, or the month and day."""
    if any(found == day for found, _, _ in stated_dates(body)):
        return True
    name = _MONTHS[day.month - 1]
    month = r'(?:' + name + '|' + name[:3] + ('|Sept' if day.month == 9 else '') + r')\.?'
    number = str(day.day) + r'(?:st|nd|rd|th)?'
    return bool(re.search(r'\b' + month + r'\s+' + number + r'(?![\d])', body, re.I)
                or re.search(r'(?<![\w/.,-])' + number + r'\s+(?:of\s+)?' + month + r'(?![a-z])', body, re.I))


def _period_end(day, rows):
    """A cited filing's report_date, or that date less 52 or 53 weeks."""
    ends = {r.get('report_date') for r in rows}
    return any((day + timedelta(weeks=weeks)).isoformat() in ends for weeks in (0, *FISCAL_WEEKS))


def date_findings(text, rows):
    """Invented days of one claim: [{'sentence', 'date'}] in sentence order."""
    text = _normalize(re.sub(r'\[[PF]\d+\]', '', text))
    bodies = [_normalize(row['body'] + '\n' + row['context']) for row in rows]
    found = []
    for sentence in (s for s in _SENTENCE.split(text) if s):
        for day, _start, _end in sorted(stated_dates(sentence, impossible=True), key=lambda s: s[1]):
            if isinstance(day, str):
                found.append({'sentence': sentence, 'date': day})
            elif (day.day != calendar.monthrange(day.year, day.month)[1] and not _period_end(day, rows)
                  and not any(_day_in_text(day, body) for body in bodies)):
                found.append({'sentence': sentence, 'date': day.isoformat()})
    return found


def date_violations(text, rows):
    """numeric_check-shaped violations: at most one D1 violation per checked text."""
    return [dict(rule='D1', reason=REASON)] if date_findings(text, rows) else []
