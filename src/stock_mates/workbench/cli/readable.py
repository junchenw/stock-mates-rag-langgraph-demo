"""The readable report view (#1378): the default `stockmates open` Markdown.

Display only, from the same verified (report view, root answer) as the evidence view (`render_markdown`, shown by
`stockmates open --evidence`). Claim text, figures, citations, notices, open questions, limitations and the notice
come verbatim from the receipt. This module only selects and orders them, moves the code-appended filing notices out
of each claim into one line per section (with the period code added before a notice, when the claim already ends with
a stop and its citations, #1458), shortens citation labels (passages keep their P#, the highlighted figure
observations become F1, F2, ...; a figure line's own digest marker is not shown), shortens source excerpts and counts
what it does not show. Report text reads "figure(s)" for the internal "figure line(s)" (``reader_text``, #1491). A
section's kept analysis items (#1490) follow its factual statements as one "Analysis." paragraph; the sources only
they cite are listed after every factual source, and no factual label moves. No
model call, no retrieval, nothing re-derived.

Interface (also used by the report export, #1433):
``render_readable(view, answer, *, policy_differences=(), highlight_rules=False) -> str``.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from stock_mates.workbench.cli.render import (
    OLDER_POLICY_NOTE, _evidence, _label, analysis_paragraph, compact_figure_text, compact_value, coverage_badge,
    reader_text,
)

SHOWN_LIMITATIONS = 5
EXCERPT_CHARS = 160
EVIDENCE_COMMAND = 'stockmates open --evidence'
COVERAGE_PREFIX = 'Required coverage, '
NOTICE_MARKER = ' Earliest cited filing: '  # report_status_freshness.ANNOTATION_MARKER: code-appended, never writer text
NARRATIVE_SCOPE = 'Narrative evidence only, excluding separately appended verified financial figures: '
NARRATIVE_HEADING = 'Caveats on the narrative (the verified figures are checked separately):'  # #1498

# Financial highlights: for each metric key, in this order, the line with the latest period end (then the shortest
# period, a quarter before a year to date, then a reported line before a calculated one, then receipt order), followed
# by the latest full-year reported line when that is a different line. After these keys, every reported segment:* and
# geography:* metric follows the same rule, in receipt order, its row named by the figure line's own text. Keys a
# report lacks are skipped. The evidence view keeps every figure line.
HIGHLIGHTS = (
    ('revenues', 'Revenue'),
    ('revenues_yoy', 'Revenue growth, year over year'),
    ('operating_income', 'Operating income'),
    ('net_income', 'Net income attributable to the company'),  # always NetIncomeLoss (#1498)
    ('per_share:EarningsPerShareDiluted', 'Diluted earnings per share'),
    ('operating_cash_flow', 'Operating cash flow'),
    ('capital_expenditures', 'Capital expenditures'),
    ('free_cash_flow', 'Free cash flow'),
    ('cash_and_equivalents', 'Cash and cash equivalents'),
    ('long_term_debt_noncurrent', 'Long-term debt, noncurrent'),
    ('net_cash_net_debt', 'Net cash or net debt'),
    ('remaining_performance_obligations', 'Remaining performance obligations'),
)
_MEMBER_METRICS = ('segment:', 'geography:')
# Key metrics v11 (#1605): an operating income not checked against the filing's presentation keeps its row, marked;
# a conflicting one has no figure line, and its stated note takes the row.
UNVERIFIED_MARK = "not checked against the filing's presentation"
_HELD_NOTE = re.compile(r"(Fiscal-year operating income|Operating income) is not shown (?:for (?:the )?fiscal year-to-date ending|"
                        r"for the fiscal year ended) (\d{4}-\d{2}-\d{2}): (the value tagged as operating income "
                        r"\(loss\) (?:is labelled '.+'|carries another label) in the filing\.)")
_LINE_LABEL = re.compile(r'Reported (.+?), for the (?:three months|fiscal year) ended ')
_CODE_PREFIX = re.compile(r'^[a-z]+(?:_[a-z]+)+: ')  # "numeric_containment_only: ..." (#1498)
# A parenthesised XBRL concept name: prefixed (us-gaap:CostOfRevenue) or three or more capitalised parts
# (EarningsPerShareDiluted). Two-part names such as a brand "(YouTube)" are kept.
_XBRL_TAG = re.compile(r'\s*\((?:[a-z][a-z0-9-]*:[A-Z][A-Za-z0-9]+|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+){2,})\)')
_NON_US = 'us-gaap:NonUsMember'
_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def citation_labels(view, answer, *, rules=False):
    """citation_id -> the short label the readable view prints: passage IDs (P#) cited by a claim or a limitation stay
    as they are, and the financial-highlight figure observations become F1, F2, ... in table order."""
    citations = {item.citation_id for item in answer.citations}
    labels = {item.citation_id: item.citation_id for item in answer.citations  # receipt order: stable
              if re.fullmatch(r'P\d+', item.citation_id) and (
                  any(item.citation_id in o.citation_ids for o in view.outputs if o.section_id is not None)
                  or any(f'[{item.citation_id}]' in text for text in view.limitations))}
    chosen = highlights(view, answer, rules=rules)
    for index, (_, output) in enumerate(chosen, 1):
        if output.citation_ids[0] in citations:
            labels.setdefault(output.citation_ids[0], f'F{index}')
    # #1465: a claim's [F#] is the writer's own figure numbering, which the highlights table does not share. Each F#
    # names one derived line, whose citation_id its evidence keeps as calculation_id: a highlight row keeps that row's
    # label; any other line takes the next free label (cited_figures).
    following = len(chosen)
    for alias, item in _cited_figure_aliases(view, answer):
        line = item.evidence.get('calculation_id')
        if line not in labels:
            following += 1
            labels[line] = f'F{following}'
        labels[alias] = labels[line]
    return labels


def analysis_labels(view, labels):
    """(labels with every analysis citation, the analysis-only labels in order) (#1490). A source a claim, highlight
    row or limitation already labels keeps that label, and a figure only it cites takes the next F# after every
    factual one, so no factual label moves. A passage is always labelled already: every passage an item cites is cited
    by one of its premise claims; the P# branch only keeps a passage's own label."""
    out, extra = dict(labels), {}
    following = max((int(label[1:]) for label in labels.values() if re.fullmatch(r'F\d+', label)), default=0)
    for cid in (cid for section in view.sections for item in section.analysis for cid in item.citation_ids):
        if cid not in out:
            if not re.fullmatch(r'P\d+', cid):
                following += 1
            out[cid] = extra[cid] = cid if re.fullmatch(r'P\d+', cid) else f'F{following}'
    return out, extra


def _cited_figure_aliases(view, answer):
    """(alias, citation) of each writer F# figure citation a claim or limitation cites, in receipt order."""
    claimed = {cid for o in view.outputs if o.section_id is not None for cid in o.citation_ids}
    return [(c.citation_id, c) for c in answer.citations if re.fullmatch(r'F\d+', c.citation_id)
            and (c.citation_id in claimed or any(f'[{c.citation_id}]' in t for t in view.limitations))]


def cited_figures(view, answer, labels, *, rules=False):
    """(label, figure line output or None, citation) of each claim-cited figure that is not a highlight row, once each
    and in label order: the Sources entries the highlights table does not already give."""
    shown = {labels[o.citation_ids[0]] for _, o in highlights(view, answer, rules=rules)
             if o.citation_ids[0] in labels}
    lines = {o.citation_ids[0]: o for o in view.outputs if o.section_id is None and o.citation_ids}
    out = {}
    for alias, item in _cited_figure_aliases(view, answer):
        label = labels[alias]
        if label not in shown and label not in out:
            out[label] = (label, lines.get(item.evidence.get('calculation_id')), item)
    return sorted(out.values(), key=lambda entry: int(entry[0][1:]))


def relabel(text, labels, *, link=False):
    """Replace each known [citation_id] marker with its short label; ``link`` makes it a link to its source entry."""
    def one(match):
        label = labels.get(match.group(1))
        if label is None:
            return match.group(0)
        return f'[[{label}](#{label.lower()})]' if link else f'[{label}]'
    return re.sub(r'\[([^\[\]\s]+)\]', one, text)


def split_notice(text):
    """(writer text, code-appended filing notice or '') of one claim's display text."""
    at = text.find(NOTICE_MARKER)
    return (text, '') if at < 0 else (text[:at], text[at:].strip())


def notice_sentences(notice):
    """A notice's sentences, verbatim, without the positional 'also applies to the next N claims' sentence."""
    parts = re.split(r'(?<=\.)\s+(?=[A-Z])', notice)
    return [p for p in parts if p and not p.startswith('This filing notice also applies to the next')]


_FILING = re.compile(r'(10-[KQ](?:/A)?) \d{10}-\d{2}-\d{6} accepted on (\d{4}-\d{2}-\d{2})')
_EARLIEST = re.compile(r'^Earliest cited filing: (10-[KQ](?:/A)?) \d{10}-\d{2}-\d{6} accepted on (\d{4}-\d{2}-\d{2})\.$')


def plain_notice(sentence):
    """A notice sentence with the filing's accession dropped (it stays in the source groups) and a readable date."""
    return _FILING.sub(lambda m: f'{m.group(1)} accepted {_day(m.group(2))}', sentence)


def filing_dates_line(notices):
    """One section's earliest-cited filings, listed once. Every other notice sentence (a later filing, an uncertain
    inventory) stays with the claim it belongs to."""
    earliest = [f'{m.group(1)} accepted {_day(m.group(2))}' for m in map(_EARLIEST.match, notices) if m]
    return ('earliest cited filings: ' + '; '.join(dict.fromkeys(earliest)) + '.') if earliest else ''


def shared_notes(outputs):
    """Each claim's own notes. The engine prints one notice for a run of claims on the first of them, with "This
    filing notice also applies to the next N claims in this section."; the run's other claims get the same notes."""
    result, pending, left = [], [], 0
    for output in outputs:
        notice = split_notice(output.display_text)[1]
        if notice:
            pending = claim_notes(notice)
            match = re.search(r'also applies to the next (?:claim|(\d+) claims) in this section', notice)
            left = (int(match.group(1)) if match and match.group(1) else 1) if match else 0
            result.append(pending)
        elif left:
            result.append(pending)
            left -= 1
        else:
            result.append([])
    return result


def claim_notes(notice):
    """The notice sentences that belong to one claim: everything but its earliest-cited filing and the positional
    'also applies to the next N claims' sentence."""
    return [plain_notice(s) for s in notice_sentences(notice) if not _EARLIEST.match(s)]


def _source_heading(evidence):
    """A passage source's heading: its first context heading, or for a packed v6 MD&A passage (#1558) each sub-heading
    it holds, in order."""
    paths = evidence.get('heading_paths')
    if not paths:
        return _heading(evidence.get('context'))
    return '; '.join(dict.fromkeys(h.rstrip('.') for h in (_heading('HEADING\t' + p[-1]) for p in paths if p) if h))


def _heading(context):
    """A source's first heading, readable: all-caps headings in sentence case, the MD&A title shortened, bare
    parenthetical captions such as "(Unaudited)" dropped."""
    heading = next((p.split('\t', 1)[-1] for p in str(context or '').splitlines() if p), '').strip()
    if re.fullmatch(r'\([^()]*\)', heading):
        return ''
    if heading.isupper():
        heading = heading[0] + heading[1:].lower()
        heading = re.sub(r'^Item (\w+)\. (\w)', lambda m: f'Item {m.group(1).upper()}. {m.group(2).upper()}', heading)
    return re.sub(r'(?i)management.s discussion and analysis of financial condition and results of operations', 'MD&A',
                  heading)


def _day(iso):
    match = re.match(r'(\d{4})-(\d{2})-(\d{2})', str(iso or ''))
    if not match:
        return str(iso or '')
    year, month, day = match.groups()
    return f'{int(day)} {_MONTHS[int(month) - 1]} {year}'


def _cutoff(iso):
    match = re.match(r'(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})', str(iso))
    return f'{_day(match.group(1))}, {match.group(2)} UTC' if match else str(iso)


def _period(evidence):
    """The figure's own period dates, reformatted only: "1 Jul 2026 – 30 Sep 2026", or "at 30 Sep 2026"."""
    start, end = evidence.get('period_start'), evidence.get('period_end')
    if not end:
        return ''
    return f'{_day(start)} – {_day(end)}' if start else f'at {_day(end)}'


def _period_type(evidence):
    """What kind of period the figure covers, from its own dates only: "Point in time" (no start date: a balance-sheet
    date), "Quarter (3 months)", "Year to date (6 months)" or "(9 months)", "Full year (12 months)"; any other span is
    shown as "Period (N months)". Never from model text."""
    start, end = evidence.get('period_start'), evidence.get('period_end')
    if not end:
        return ''
    if not start:
        return 'Point in time'
    try:
        days = (date.fromisoformat(str(end)[:10]) - date.fromisoformat(str(start)[:10])).days + 1
    except ValueError:
        return ''
    months = max(1, round(days / 30.44))
    kind = 'Quarter' if months <= 3 else 'Year to date' if months <= 9 else 'Full year' if months == 12 else 'Period'
    return f'{kind} ({months} months)'


def _weeks(evidence):
    """The number of weeks of a 52/53-week-style period (#1498), or None: a duration that is a whole number of weeks
    and is not a calendar period (a calendar period starts on the 1st and ends on a month end). The filing states such
    a period as "52 weeks ended <date>"; its start date is the XBRL context's, printed in no filing text."""
    start, end = evidence.get('period_start'), evidence.get('period_end')
    try:
        first, last = date.fromisoformat(str(start)[:10]), date.fromisoformat(str(end)[:10])
    except ValueError:
        return None
    days = (last - first).days + 1
    if days <= 0 or days % 7 or (first.day == 1 and (last + timedelta(days=1)).day == 1):
        return None
    return days // 7


def period_cells(evidence):
    """(Type, Period) cells of one highlights row. Display only: row selection reads _period_type, never this."""
    weeks = _weeks(evidence) if evidence.get('period_start') else None
    if weeks is None:
        return _period_type(evidence), _period(evidence)
    return _period_type(evidence).split(' (', 1)[0], f'{weeks} weeks ended {_day(evidence.get("period_end"))}'


def _week_text(text, evidence):
    """A figure's source text with its own start-end span read as "N weeks ended <end>" for a week-count period."""
    weeks = _weeks(evidence) if evidence.get('period_start') else None
    if weeks is None:
        return text
    start, end = str(evidence['period_start'])[:10], str(evidence['period_end'])[:10]
    text = re.sub(rf'(fiscal year(?:-to-date| to date)?) {start} through {end}', rf'\1 of {weeks} weeks ended {end}', text)
    return re.sub(rf'{start} (?:through|to) {end}', f'{weeks} weeks ended {end}', text)


def _decimal(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def partial_non_us(view, answer):
    """citation_ids of Non-US area lines that cover only part of non-US revenue (#1498, ledger L26): for the identical
    period the report also has a country:US line, another area line and a reported total revenue line, and US plus
    Non-US is below that total. Exact recorded values only; any missing piece leaves the line as it is."""
    citations = {item.citation_id: item for item in answer.citations}
    lines = [citations[o.citation_ids[0]].evidence for o in view.outputs
             if o.section_id is None and o.citation_ids and o.citation_ids[0] in citations]
    out = set()
    for item in lines:
        metric = str(item.get('metric'))
        if not metric.startswith('geography:revenue:') or not metric.endswith(_NON_US):
            continue
        span = (item.get('period_start'), item.get('period_end'))
        same = [e for e in lines if (e.get('period_start'), e.get('period_end')) == span]
        areas = [e for e in same if str(e.get('metric')).startswith('geography:revenue:')]
        us = [_decimal(e.get('value')) for e in areas if str(e.get('metric')).endswith(':country:US')]
        others = [e for e in areas if not str(e.get('metric')).endswith((':country:US', _NON_US))]
        totals = [_decimal(e.get('value')) for e in same if e.get('metric') == 'revenues'
                  and not e.get('calculation_version')]
        part = _decimal(item.get('value'))
        if (len(us) == 1 and others and len(totals) == 1 and None not in (us[0], totals[0], part)
                and us[0] + part < totals[0]):
            out.add(next(o.citation_ids[0] for o in view.outputs
                         if o.citation_ids and citations.get(o.citation_ids[0]) is not None
                         and citations[o.citation_ids[0]].evidence is item))
    return out


def _other_areas(text):
    return re.sub(r'(\(Revenue\)), Non-US\b', r'\1, other non-US areas', text)


def highlights(view, answer, *, rules=False):
    """The (metric key, output) pairs of the financial highlights, by the rule above HIGHLIGHTS. With the highlight
    rules (``rules``), a net cash or net debt line whose debt is the single long-term debt total (basis 'total') is
    left out: that tag can be one instrument rather than the company's whole debt."""
    citations = {item.citation_id: item for item in answer.citations}
    figures = [o for o in view.outputs if o.section_id is None and o.citation_ids and o.citation_ids[0] in citations]
    lines = [(position, output, citations[output.citation_ids[0]].evidence) for position, output in enumerate(figures)]

    def latest(line):
        position, _, evidence = line
        end = str(evidence.get('period_end') or '')
        start = str(evidence.get('period_start') or end)  # an instant is the shortest period
        return end, start, not evidence.get('calculation_version'), -position

    def reported(line):
        return not line[2].get('calculation_version')
    members = [str(line[2].get('metric')) for line in lines
               if str(line[2].get('metric')).startswith(_MEMBER_METRICS) and reported(line)]
    chosen = []
    for key in [key for key, _ in HIGHLIGHTS] + list(dict.fromkeys(members)):
        matching = [line for line in lines if line[2].get('metric') == key
                    and (reported(line) or not key.startswith(_MEMBER_METRICS))
                    and not (rules and key == 'net_cash_net_debt' and line[2].get('basis') == 'total')]
        if not matching:
            continue
        first = max(matching, key=latest)
        chosen.append((key, first[1]))
        years = [line for line in matching if reported(line) and _period_type(line[2]).startswith('Full year')]
        if years and max(years, key=latest)[1] is not first[1]:
            chosen.append((key, max(years, key=latest)[1]))
    return chosen


def _row_name(key, output):
    """A segment or geography row's name: the figure line's own words before its period."""
    match = _LINE_LABEL.match(output.display_text)
    if not match:
        return _label(key)
    return match.group(1)[0].upper() + match.group(1)[1:]


def _figure_value(output):
    """The figure of a figure line: the text before its own marker (a note may follow it, #1458), after the last ': '."""
    body = compact_figure_text(output.display_text).partition(f'[{output.citation_ids[0]}]')[0].rstrip()
    return body.rpartition(': ')[2].rstrip('.').split(', ', 1)[0]  # a calculation's inputs stay in the evidence view


def _reproducing_inputs(result, first, second):
    """``first`` less ``second`` written in the scale of the shown ``result`` (compact_value), with the fewest decimals
    (at least the result's own) whose rounded difference rounds to the shown result; None when it is not scaled."""
    match = re.fullmatch(r'(\u2212?)\$(\d+)(?:\.(\d+))?([TBM])', compact_value(result, 'USD'))
    if not match:
        return None
    sign, whole, fraction, suffix = match.groups()
    power = {'T': 12, 'B': 9, 'M': 6}[suffix]
    shown_places = len(fraction or '')
    shown = Decimal(f"{'-' if sign else ''}{whole}.{fraction or '0'}")
    scale = Decimal(10) ** power
    places = shown_places
    while True:  # at ``power`` decimals both inputs are exact, so their difference is the result itself
        step = Decimal(1).scaleb(-places)
        a, b = ((Decimal(v) / scale).quantize(step, rounding=ROUND_HALF_UP) for v in (first, second))
        if (a - b).quantize(Decimal(1).scaleb(-shown_places), rounding=ROUND_HALF_UP) == shown or places >= power:
            break
        places += 1
    return tuple(('\u2212' if x < 0 else '') + f'${abs(x)}{suffix}' for x in (a, b))


def _inputs(key, output, evidence, rules=False):
    """A calculated highlight's named inputs (#1498), from its recorded operands or its own line; '' when absent.
    With the highlight rules, free cash flow inputs reproduce the shown result and a growth reads as calculated."""
    unit = 'USD'
    roles = {str(i.get('role')): i.get('value') for i in evidence.get('inputs') or () if isinstance(i, dict)}
    if key == 'free_cash_flow' and {'operating_cash_flow', 'capital_expenditures'} <= set(roles):
        ocf, capex = compact_value(roles['operating_cash_flow'], unit), compact_value(roles['capital_expenditures'], unit)
        if rules and evidence.get('value') is not None:
            ocf, capex = _reproducing_inputs(evidence['value'], roles['operating_cash_flow'],
                                             roles['capital_expenditures']) or (ocf, capex)
        return f"operating cash flow {ocf} less capital expenditures {capex}"
    if key.endswith('_yoy') and {'current', 'prior'} <= set(roles):
        return (f"{'calculated ' if rules else ''}from {compact_value(roles['prior'], unit)} a year earlier to "
                f"{compact_value(roles['current'], unit)}")
    if key == 'net_cash_net_debt':
        match = re.search(r', from (cash and cash equivalents -?\d+(?:\.\d+)? USD(?: plus current marketable securities '
                          r'-?\d+(?:\.\d+)? USD)?, less debt -?\d+(?:\.\d+)? USD)', output.display_text)
        return compact_figure_text(match.group(1)) if match else ''
    return ''


def _figure_entry(output):
    """A highlighted figure line for its source entry: the full line without its own marker, any note after it kept."""
    text = compact_figure_text(output.display_text).replace(f' [{output.citation_ids[0]}]', '', 1)
    return re.sub(r'(\s*\[[^\[\]\s]+\])+\s*$', '', text)


def _ruled(key, name, value, evidence):
    """A highlight row's (name, value) under the highlight rules: a calculated growth to one decimal (half up, never a
    whole percent), and a segment's non-revenue measure named as tagged rather than asserted as that measure."""
    if key.endswith('_yoy') and evidence.get('calculation_version'):
        try:
            value = f"{Decimal(str(evidence['value'])).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"
        except (KeyError, InvalidOperation):
            pass
    label = evidence.get('concept_label')
    if key.startswith('segment:') and evidence.get('measure') not in (None, 'revenue') and label:
        _, sep, tail = name.partition(f'({label}), ')
        if sep:
            name = f'Segment result tagged as {label[0].lower()}{label[1:]}, {tail}'
    return name, value


_CODE_STOP = re.compile(r'([.!?])((?:\s*\[[^\[\]\s]+\])+)\.\s*$')


def highlights_note(shown, total):
    """The note under "Financial highlights" (#1491: no internal terms). One whole italic line, so readers and the
    report export read it as a note, not as a claim."""
    if not shown:
        return f'_No figure matches a key metric; all {total} are in the evidence view._'
    return (f'_{shown} of the report\'s {total} verified figures, chosen by a fixed rule (for each key metric, segment '
            'and geographic area: the latest-period figure and, when it is a different one, the latest full-year '
            'reported figure). They come from the filings\' tagged XBRL values, or are calculated in code from them. '
            f'All {total} are in the evidence view._')


def reader_limitation(text):
    """A limitation without a leading internal code ("numeric_containment_only: ..."), first letter capitalised."""
    match = _CODE_PREFIX.match(text)
    return text if not match else text[match.end():][:1].upper() + text[match.end() + 1:]


def _single_stop(writer):
    """Writer text without the period code appends before a filing notice when the claim already ends with a stop
    and its citations ("... Officer). [P1]." reads "... Officer). [P1]"); any other text unchanged (#1458 item 7)."""
    return _CODE_STOP.sub(r'\1\2', writer.rstrip())


def _shown_limitations(view):
    """The first SHOWN_LIMITATIONS distinct limitations, verbatim, ranked by rank() below; every other line is
    counted, never dropped."""
    from stock_mates.research.report_view import reader_presentation
    every = list(dict.fromkeys(view.limitations))
    sorted_ = reader_presentation(reference=view.conversation_id, cutoff=view.evidence_cutoff, limitations=every)
    prefix = f'Report {view.conversation_id}: '
    material = set(sorted_['limitations'])
    narrative = set(sorted_['narrative_limitations'])

    def rank(text):
        """Quality warnings (unmeasured or unverified) first, then the writer's narrative caveats, then the other
        material lines; coverage-status lines last among the material, since the coverage section sums them."""
        bare = text.removeprefix(prefix)
        if bare in material:
            if bare.startswith(COVERAGE_PREFIX):
                return 3
            return 0 if re.search(r'\b(unmeasured|unverified)\b', bare) else 2
        return 1 if bare.startswith(NARRATIVE_SCOPE) and bare[len(NARRATIVE_SCOPE):] in narrative else 4
    ordered = sorted(every, key=rank)  # stable: the receipt's order within each group
    return ordered[:SHOWN_LIMITATIONS], len(every) - min(len(every), SHOWN_LIMITATIONS)


def _words(text):
    return set(re.findall(r'[a-z0-9]+(?:[.,][0-9]+)*', str(text).lower()))


def _excerpt(text, claims=()):
    """A verbatim window of the cited excerpt, starting at the sentence that shares the most words with the claims
    citing it (the excerpt's start when none does), cut at about EXCERPT_CHARS."""
    flat = ' '.join(str(text).split())
    starts = [0] + [m.end() for m in re.finditer(r'(?<=[.;:!?])\s+(?=\S)', flat)]
    wanted = set().union(*map(_words, claims)) if claims else set()
    ends = starts[1:] + [len(flat)]
    scored = [(len(_words(flat[i:j]) & wanted), -i) for i, j in zip(starts, ends)] if wanted else [(0, 0)]
    best = -max(scored)[1] if max(scored)[0] else 0
    window = flat[best:]
    clipped = window if len(window) <= EXCERPT_CHARS else window[:EXCERPT_CHARS].rsplit(' ', 1)[0] + ' …'
    return ('… ' if best else '') + clipped


def _filings(view):
    """accession -> 'form accepted <day>' from the receipt's own filing notices."""
    found = {}
    for output in view.outputs:
        for form, accession, accepted in re.findall(
                r'(\b10-[KQ](?:/A)?) (\d{10}-\d{2}-\d{6}) accepted on (\d{4}-\d{2}-\d{2})', output.display_text):
            found.setdefault(accession, (accepted, f'{form} accepted {_day(accepted)}'))
    return found


def render_readable(view, answer, *, policy_differences=(), highlight_rules=False) -> str:
    """The report for reading: a business snapshot, financial highlights, the sections with one filing-date line
    each, one coverage section, sources grouped by filing and the main limitations; everything else is counted and
    kept in the evidence view."""
    citations = {item.citation_id: item for item in answer.citations}
    outputs = {item.output_id: item for item in view.outputs}
    chosen = highlights(view, answer, rules=highlight_rules)
    partial = partial_non_us(view, answer)
    labels = citation_labels(view, answer, rules=highlight_rules)
    every, analysis_only = analysis_labels(view, labels)
    gaps = sum(1 for item in view.obligations if item.status != 'mapped_supported')
    open_q = [(s.title, q.question) for s in view.sections for q in s.questions if q.declared_status != 'answered']
    badge = coverage_badge(gaps=gaps, open_questions=len(open_q), limitations=len(view.limitations))
    figures = [o for o in view.outputs if o.section_id is None]
    out = [f'# {answer.symbol} company research brief', '',
           f'Evidence as of {_cutoff(view.evidence_cutoff)} · {badge}', '', f'> {view.notice}', '']
    if policy_differences:
        out.extend([f'> **{OLDER_POLICY_NOTE}**', '>'])
        out.extend(f'> - {_label(name)}: {recorded} (now {current or "none"})'
                   for name, recorded, current in policy_differences)
        out.append('')

    def text_of(output, notes):
        mark = '' if output.kind == 'fact' else f'*{output.kind[0].upper() + output.kind[1:]}.* '
        dated = ' *(dated history)*' if output.temporal == 'dated_history' else ''
        writer, _ = split_notice(reader_text(compact_figure_text(output.display_text)))
        note = f' *(Filing note: {" ".join(notes)})*' if notes else ''
        return f'{mark}{relabel(_single_stop(writer), labels, link=True)}{dated}{note}'

    def section_body(section, bullets=False):
        shown = [outputs[i] for i in section.output_ids if i in outputs]
        if not shown:
            out.extend(['No validated claims; evidence gap remains.', ''])
        for output, notes in zip(shown, shared_notes(shown)):
            out.extend([f'- {text_of(output, notes)}'] if bullets else [text_of(output, notes), ''])
        if bullets and shown:
            out.append('')
        notices = list(dict.fromkeys(sentence for output in shown
                                     for sentence in notice_sentences(split_notice(output.display_text)[1])))
        if filing_dates_line(notices):
            out.extend([f'*Filing dates:* {filing_dates_line(notices)}', ''])
        if section.analysis:
            out.extend([analysis_paragraph(section.analysis, lambda text: relabel(text, every, link=True)), ''])

    out.extend(['## Business snapshot', ''])
    if view.sections:
        section_body(view.sections[0], bullets=True)
    else:
        out.extend(['No validated summary claims; evidence gap remains.', ''])

    if chosen:
        out.extend(['## Financial highlights', '', highlights_note(len(chosen), len(figures)), '',
                    '| Metric | Type | Period | Value | Source |', '|---|---|---|---|---|'])
        names = dict(HIGHLIGHTS)
        for key, output in chosen:
            label = labels[output.citation_ids[0]]
            name = names.get(key) or _XBRL_TAG.sub('', _row_name(key, output))
            if output.citation_ids[0] in partial:
                name = _other_areas(name)
            if key == 'net_cash_net_debt':  # the line itself says which; its value is unsigned
                name = 'Net debt' if re.search(r'\bnet debt as of\b', output.display_text, re.I) else 'Net cash'
            evidence = citations[output.citation_ids[0]].evidence
            value = _figure_value(output)
            if highlight_rules:
                name, value = _ruled(key, name, value, evidence)
            inputs = _inputs(key, output, evidence, highlight_rules) if evidence.get('calculation_version') else ''
            if key == 'operating_income' and (evidence.get('presentation') or {}).get('state') == 'unverified':
                name = f'{name} ({UNVERIFIED_MARK})'
            cells = (name, *period_cells(evidence), f'{value} ({inputs})' if inputs else value,
                     f'[{label}](#{label.lower()})')
            out.append('| ' + ' | '.join(c.replace('|', '\\|').replace('\n', ' ') for c in cells) + ' |')
        for fiscal, end, note in dict.fromkeys(m.groups() for m in map(_HELD_NOTE.search, view.limitations) if m):
            cells = (names['operating_income'], 'Full year' if fiscal.startswith('Fiscal') else 'Year to date',
                     f'ended {_day(end)}', f'Not shown: {note[:1].lower()}{note[1:]}', '')
            out.append('| ' + ' | '.join(c.replace('|', '\\|').replace('\n', ' ') for c in cells) + ' |')
        out.append('')

    elif figures:
        out.extend(['## Financial highlights', '', highlights_note(0, len(figures)), ''])

    for section in view.sections[1:]:
        out.extend([f'## {section.title}', ''])
        section_body(section)

    out.extend(['## Coverage', '',
                f'{len(view.obligations) - gaps} of {len(view.obligations)} requested areas are structurally mapped to '
                'supported evidence: a structural mapping, not verified coverage.'])
    if open_q:
        out.extend(['', 'The writer marked these questions as not fully answered:', ''])
        out.extend(f'- {title}: {reader_text(question)}' for title, question in open_q)
    out.append('')

    out.extend(['## Sources', '',
                'Short excerpts, grouped by filing; the full cited text of every source is in the evidence view '
                f'(`{EVIDENCE_COMMAND}`).', ''])
    citing = {}
    for output in view.outputs:
        for cid in output.citation_ids:
            citing.setdefault(cid, []).append(output.display_text)
    filings = _filings(view)
    groups = {}
    for cid in sorted((c for c in labels if re.fullmatch(r'P\d+', c)), key=lambda c: int(c[1:])):
        groups.setdefault(citations[cid].evidence.get('accession'), []).append(cid)
    for accession in sorted(groups, key=lambda a: (filings.get(a, ('', ''))[0], str(a)), reverse=True):
        title = filings.get(accession, ('', 'Filing'))[1]
        out.extend([f'**{title} · {accession}**' if accession else '**Other sources**', ''])
        for cid in groups[accession]:
            get = citations[cid].evidence.get
            heading = _source_heading(citations[cid].evidence)
            quote = f'"{_excerpt(get("excerpt"), citing.get(cid, ()))}"' if get('excerpt') else ''
            out.append(f'- <a id="{cid.lower()}"></a>**{cid}** ' + ' · '.join(p for p in (heading.rstrip('.'), quote) if p))
        out.append('')
    if chosen:
        out.extend(['**Financial highlights**', ''])
        for _, output in chosen:
            cid = output.citation_ids[0]
            evidence = citations[cid].evidence
            text = _week_text(_XBRL_TAG.sub('', _figure_entry(output)), evidence)
            if cid in partial:
                text = _other_areas(text)
            filing = _evidence(citations[cid])
            # #1498: the evidence view's leading metric key is an internal code; the readable entry drops it.
            parts = filing[0].split(' · ') if filing else []
            if parts and parts[0] == str(evidence.get('metric')):
                parts = parts[1:]
            where = f' ({_week_text(compact_figure_text(" · ".join(parts)), evidence)})' if parts else ''
            out.append(f'- <a id="{labels[cid].lower()}"></a>**{labels[cid]}** {text}{where}')
        out.append('')
    extra = cited_figures(view, answer, labels, rules=highlight_rules)
    if extra:
        out.extend(['**Figures cited in the report**', ''])
        for label, output, item in extra:
            # The writer reads only the derived lines (report_derived_metrics.writer_figure_rows), all calculated.
            metric = str(item.evidence.get('metric'))
            text = (_XBRL_TAG.sub('', _figure_entry(output)) if output is not None
                    else dict(HIGHLIGHTS).get(metric) or _label(metric.split(':', 1)[0]))
            out.append(f'- <a id="{label.lower()}"></a>**{label}** {text} (calculated)')
        out.append('')

    if analysis_only:
        # #1490: after every factual source, the sources only the analysis cites, in label order.
        lines = {o.citation_ids[0]: o for o in view.outputs if o.section_id is None and o.citation_ids}
        out.extend(['**Cited only in the analysis**', ''])
        for cid, label in sorted(analysis_only.items(), key=lambda entry: (entry[1][0] != 'P', int(entry[1][1:]))):
            if cid in lines:
                out.append(f'- <a id="{label.lower()}"></a>**{label}** {_figure_entry(lines[cid])}')
                continue
            get = citations[cid].evidence.get  # a cited figure with no printed figure line: its own evidence
            where = filings.get(get('accession'), ('', ''))[1]
            quote = f'"{_excerpt(get("excerpt"))}"' if get('excerpt') else ''
            out.append(f'- <a id="{label.lower()}"></a>**{label}** '
                       + ' · '.join(p for p in (where, _source_heading(citations[cid].evidence).rstrip('.'), quote) if p))
        out.append('')

    shown, more = _shown_limitations(view)
    out.extend(['## Limitations', ''])
    out.extend(f'- {relabel(reader_text(reader_limitation(text)), labels)}' for text in shown
               if not text.startswith(NARRATIVE_SCOPE))
    scoped = [text[len(NARRATIVE_SCOPE):] for text in shown if text.startswith(NARRATIVE_SCOPE)]
    if scoped:
        out.append(f'- {NARRATIVE_HEADING}')
        out.extend(f'  - {relabel(reader_text(reader_limitation(text)), labels)}' for text in scoped)
    out.extend(['', f'{more} more limitations and the method details are in the evidence view: '
                f'`{EVIDENCE_COMMAND}`.' if more else
                f'The method details are in the evidence view: `{EVIDENCE_COMMAND}`.'])
    out.extend(['', '## Original report request', '', view.original_request, '', f'_{view.notice}_', ''])
    return '\n'.join(out)
