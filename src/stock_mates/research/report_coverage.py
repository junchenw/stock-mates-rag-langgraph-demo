"""Required coverage areas for the structure stage (#1109, #1292); plan prose is never evidence.

The coverage policy gives the section planner a fixed list of areas. For each area the
planner lists the IDs of its company-specific questions, or declares a visible gap when no
supplied passage addresses it (the summary is always planned). The map is recorded beside the
plan, so the plan shape and every writer-side check are unchanged. Code moves the summary's
section first and derives a per-area record from the plan, the writer's declarations and the
delivered claims. "Answered" stays writer-declared; nothing here is verified semantic coverage.
"""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# v3 (#1129; the base of v5 below). Over the area map (v1) it adds one prompt sentence on what addresses
# an area, per-area evidence counts (pool rows of the area's class and the claims citing them) and gap lines that
# state only those counts (v2, recorded only beside report-pool-priority.v14 and report-notes-scope.v12); and period
# wording: the prompt names a quarter by the month its period ends, parsing rewrites "latest/most recent/current
# quarter" in titles, questions and descriptions to "quarter ended in <Month>" (the month of the report's newest
# original 10-K or 10-Q, re-derived from the retained sources on replay), and the section-plan payload carries the
# report as-of date (the recorded cutoff, labelled as such).
# v5 (#1318) adds business economics and competitive position as required areas (a planned question or a visible
# gap); their claims are those in sections the plan files under that core ID, as for performance. v4 was a closed,
# unmerged Anthropic-only variant (#1168), so the name is not reused. v3 receipts refuse (pre-release).
# v6 (#1464): a planned risks, legal or liquidity area whose sections hold no validated claim and whose pool held no
# passage its rule selects names that on its line, so an empty planned area says why; an area answered from other rows
# prints nothing more. The plan, the prompts and every model input are unchanged.
POLICY = 'report-section-coverage.v6'
POLICIES = frozenset({POLICY})
# Upper bound on what the v3 rewrite adds to one plan: every rewritten phrase spans at least 13 characters
# plus a separator ("latest period"; a bare "latest" needs its noun, "latest margins"), so at most
# 3 + 5 + 4 x 8 = 40 fit in a section's title (48), description (80), three questions and derived main
# question (112 each); each grows by at most 20 ASCII bytes (a bare "latest" -> "quarter ended in
# September"): 40 x 20 x 8 sections = 6,400 bytes.
REWRITE_GROWTH = 20
REWRITE_GROWTH_BYTES = 8192
POOL_POLICY = 'report-pool-priority.v16'
SCOPE_POLICY = 'report-notes-scope.v16'
AREAS = ('summary', 'economics', 'performance', 'liquidity', 'competition', 'risks', 'legal', 'outlook')
# #1129 Q19: the performance label never says "latest", beside figures that may be older.
LABELS = {
    'summary': 'Research summary',
    'economics': 'Business economics',
    'performance': 'Performance in the periods covered',
    'liquidity': 'Liquidity and capital allocation',
    'competition': 'Competitive position',
    'risks': 'Material risks',
    'legal': 'Legal and regulatory matters',
    'outlook': 'Filing-stated outlook',
}
MAX_AREA_QUESTIONS = 2


_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
           'November', 'December')
# latest / most recent(ly) / current, an optional fixed modifier, then quarter or period (#1129 Q17).
_PERIOD_PHRASE = re.compile(r'\b(?:latest|most\s+recent(?:ly)?|current)'
                            r'(?:[ -](?:supplied|reported|available|filed|fiscal|completed|interim))?'
                            r'[ -](?P<kind>quarter|period)\b', re.I)
# Q21 A / Q22 A: latest / most recent(ly) / current before another noun. With supplied, reported, available or
# disclosed (an optional "quarterly" consumed) any noun but annual, 10-K or fiscal-year phrases; bare, only
# before results, performance, figures, financials, margins or trends. "filed" is left out: "latest filed"
# would grow by 14 characters, and filings named latest are filing references, not periods.
_LATEST_NOUN = re.compile(
    r'\b(?:latest|most\s+recent(?:ly)?|current)(?:[ -](?:supplied|reported|available|disclosed)(?:[ -]quarterly)?\b'
    r'(?![ -](?:quarter|period)\b)(?![ -](?:annual|(?:form[ -])?10-K|fiscal[ -]year)\b)'
    r'|(?=[ -](?:results|performance|figures|financials|margins|trends)\b))', re.I)
REWRITTEN = re.compile(r'\b(?:quarter|period|year) ended in (?:' + '|'.join(_MONTHS) + r')\b', re.I)


def _newest(filings):
    from datetime import date
    try:
        return max((date.fromisoformat(f['report_date']), f['form']) for f in filings if f['form'] in ('10-K', '10-Q'))
    except (ValueError, TypeError, KeyError):
        raise ValueError('report_plan_invalid') from None


def period_month(filings):
    """v3's month: the period end of the newest original 10-K or 10-Q (report_planner_led_writer.period_filings)."""
    return _MONTHS[_newest(filings)[0].month - 1]


def period_noun(filings):
    """What a latest-results phrase names: the newest original filing's quarter, or its fiscal year for a 10-K."""
    return 'year' if _newest(filings)[1] == '10-K' else 'quarter'


def rewrite_period_text(text, month, noun='quarter'):
    """'latest/most recent/current [modifier] quarter|period' -> '<kind> ended in <Month>', a leading capital kept."""
    if month not in _MONTHS or noun not in ('quarter', 'year'):
        raise ValueError('report_plan_invalid')
    def replace(match):
        kind = match['kind'].lower()
        return (kind[0].upper() if match.group()[0].isupper() else kind[0]) + kind[1:] + ' ended in ' + month
    def replace_noun(match):
        # "latest results" names the newest filing's period: its quarter, or the fiscal year when it is a 10-K.
        return (noun[0].upper() if match.group()[0].isupper() else noun[0]) + noun[1:] + ' ended in ' + month
    return _LATEST_NOUN.sub(replace_noun, _PERIOD_PHRASE.sub(replace, text))


def rewrite_period_plan(plan, month, noun='quarter'):
    """Every title and question of a derived plan, main questions re-derived."""
    sections = []
    for section in plan['sections']:
        questions = [{**q, 'question': rewrite_period_text(q['question'], month, noun)} for q in section['questions']]
        sections.append({**section, 'title': rewrite_period_text(section['title'], month, noun),
                         'main_question': questions[0]['question'], 'questions': questions})
    return {**plan, 'sections': sections}


def unrewritten_length_view(plan):
    """For length checks only: each rewritten phrase counted up to REWRITE_GROWTH characters shorter.

    A phrase keeps at least one character, so the discount is min(REWRITE_GROWTH, len - 1); that is never less
    than its real growth, since the rewrite adds at most REWRITE_GROWTH characters to a trigger of at least six
    ("latest"), and "<noun> ended in May" is longer than its growth."""
    def shrink(text):
        return REWRITTEN.sub(lambda m: m.group()[:max(1, len(m.group()) - REWRITE_GROWTH)], text)
    return {**plan, 'sections': [{**s, 'title': shrink(s['title']), 'main_question': shrink(s['main_question']),
                                  'questions': [{**q, 'question': shrink(q['question'])} for q in s['questions']]}
                                 for s in plan['sections']]}


class _Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


_QuestionId = Annotated[str, Field(min_length=1, max_length=20, pattern=r'^[a-z][a-z0-9-]*$')]


class CoverageArea(_Strict):
    status: Literal['planned', 'gap']
    question_ids: list[_QuestionId] = Field(max_length=MAX_AREA_QUESTIONS)


class SummaryArea(_Strict):
    status: Literal['planned']
    question_ids: list[_QuestionId] = Field(max_length=MAX_AREA_QUESTIONS)


class CoverageMap(_Strict):
    summary: SummaryArea
    economics: CoverageArea
    performance: CoverageArea
    liquidity: CoverageArea
    competition: CoverageArea
    risks: CoverageArea
    legal: CoverageArea
    outlook: CoverageArea


def validate_policy(policy):
    if policy is not None and policy not in POLICIES:
        raise ValueError('report_coverage_policy_invalid')
    return policy


SPECIFICS_POLICY = 'report-writer-specifics.v17'
SAFETY_POLICY = 'report-writer-safety.v4'


def validate_policy_triple(coverage_policy, specifics_policy, writer_safety_policy):
    """Run and replay: coverage, specifics v17 and safety v4 are recorded together."""
    if (coverage_policy not in POLICIES or specifics_policy != SPECIFICS_POLICY
            or writer_safety_policy != SAFETY_POLICY):
        raise ValueError('report_coverage_policy_invalid')


def validate_reach_pairing(coverage_policy, pool_priority_policy, report_scope_policy):
    """Run and replay: coverage counts v6 area rows, so it needs pool priority v6 and notes scope v8."""
    if coverage_policy not in POLICIES or pool_priority_policy != POOL_POLICY or report_scope_policy != SCOPE_POLICY:
        raise ValueError('report_coverage_policy_invalid')


def validate_coverage(value, plan):
    """The exact map: planned areas name 1-2 distinct plan question IDs, gaps name none."""
    value = CoverageMap.model_validate(value).model_dump(mode='json')
    questions = {q['id'] for s in plan['sections'] for q in s['questions']}
    for area in AREAS:
        entry = value[area]
        ids = entry['question_ids']
        if (len(set(ids)) != len(ids) or not set(ids) <= questions
                or (entry['status'] == 'planned') != bool(ids)):
            raise ValueError('report_coverage_invalid')
    return value


def summary_first(plan, coverage):
    """Move the section holding the summary's first question to the front (stable otherwise)."""
    first = coverage['summary']['question_ids'][0]
    sections = plan['sections']
    index = next(i for i, s in enumerate(sections) if any(q['id'] == first for q in s['questions']))
    return {**plan, 'sections': [sections[index], *sections[:index], *sections[index + 1:]]}


CLASS_AREAS = ('risks', 'legal', 'liquidity')
# Areas whose claims are those in sections the plan files under the same core ID (report_planner.CORE_IDS).
CORE_AREAS = ('economics', 'performance', 'competition')


def coverage_record(*, coverage, plan, generated, package, policy=POLICY, area_classes=None):
    """Per area: status, questions, writer-declared resolutions, and the claims of their sections.

    Per area also `evidence_rows` (pool rows in the area's class, from
    report_planner_led.coverage_area_classes) and `cited_by` (validated claims citing such a row,
    or for performance, economics, competition and outlook the claims a fixed rule ties to the area).
    """
    from stock_mates.research.report_planner_led import expand_candidates
    if policy not in POLICIES:
        raise ValueError('report_coverage_policy_invalid')
    passages = expand_candidates(package['passages'])
    forms = {p['id']: p['form'] for p in passages}
    section_of = {q['id']: s['id'] for s in plan['sections'] for q in s['questions']}
    resolutions = {(r['section_id'], r['question_id']): r['status'] for r in generated['resolutions']}
    areas = []
    for area in AREAS:
        entry = coverage[area]
        sections = sorted({section_of[q] for q in entry['question_ids']})
        claims = [c for c in generated['claims'] if c['section'] in sections]
        areas.append({
            'area': area, 'status': entry['status'], 'question_ids': list(entry['question_ids']),
            'sections': sections,
            'writer_resolutions': [resolutions[(section_of[q], q)] for q in entry['question_ids']],
            'section_claims': len(claims),
            'cited_forms': sorted({forms[i] for c in claims for i in c['citation_ids'] if i in forms}),
        })
    if area_classes is None:
        raise ValueError('report_coverage_invalid')
    area_of = {p['id']: area_classes.get(p['chunk_id']) for p in passages}
    cores = {s['id']: set(s['core']) for s in plan['sections']}
    for entry in areas:
        area = entry['area']
        if area in CLASS_AREAS:
            rows = [p for p in passages if area_of[p['id']] == area]
            entry['evidence_rows'] = {'count': len(rows), 'forms': sorted({p['form'] for p in rows})}
            cited = [c for c in generated['claims'] if any(area_of.get(i) == area for i in c['citation_ids'])]
            # Only the area-class citations: the line names the forms of the passages the rule selects.
            cited_forms = sorted({forms[i] for c in cited for i in c['citation_ids'] if area_of.get(i) == area})
        else:
            entry['evidence_rows'] = None
            if area in CORE_AREAS:
                cited = [c for c in generated['claims'] if area in cores.get(c['section'], ())]
            elif area == 'outlook':
                cited = [c for c in generated['claims'] if c.get('kind') == 'outlook']
            else:
                cited = []
            cited_forms = sorted({forms[i] for c in cited for i in c['citation_ids'] if i in forms})
        entry['cited_by'] = {'count': len(cited), 'forms': cited_forms}
    return {'policy': policy, 'areas': areas}


def _forms(forms):
    names = {'10-K': 'the annual report', '10-K/A': 'an annual report amendment',
             '10-Q': 'a quarterly report', '10-Q/A': 'a quarterly report amendment',
             '8-K': 'a current report', '8-K/A': 'a current report amendment'}
    return ', '.join(names.get(f, f) for f in forms)


RULE_NAMES = {'risks': 'risk-factor', 'legal': 'legal', 'liquidity': 'liquidity'}
RULE_TEXT = {
    'risks': 'annual-report Item 1A, and quarterly Part II Item 1A where its Items are headings',
    'legal': ("the latest annual report's Item 3, the latest quarterly report's Part II Item 1 where its "
              'Items are headings, and up to eight notes passages per latest filing that name litigation'),
    'liquidity': ('MD&A passages of the latest annual and quarterly reports that name liquidity, capital '
                  'resources, credit facilities, commercial paper, revolving credit, borrowing capacity or '
                  'cash requirements, up to eight per report'),
}


def _plural(count, word):
    return f"{count} {word}{'s' if count != 1 else ''}"


def _gap_line_v2(area, label):
    """Only what the code counted: area-class pool rows and the claims tied to the area."""
    head = f'Required coverage, {label}: the section planner planned no question for it'
    cited, rows, name = area['cited_by'], area['evidence_rows'], area['area']
    if name in CLASS_AREAS:
        rule = RULE_NAMES[name]
        if cited['count']:
            return (f"{head}; {_plural(cited['count'], 'validated claim')} cite"
                    f"{'s' if cited['count'] == 1 else ''} passages the {rule} area rule selects "
                    f"({_forms(cited['forms'])}).")
        if rows['count']:
            return (f"{head}; the evidence pool held {_plural(rows['count'], 'passage')} the {rule} area rule "
                    f"selects ({_forms(rows['forms'])}), and no validated claim cites them.")
        return (f'{head}, and the evidence pool held no passage the {rule} area rule selects '
                f'({RULE_TEXT[name]}).')
    if name in CORE_AREAS:
        if cited['count']:
            return (f"{head}; {_plural(cited['count'], 'validated claim')} sit in sections the plan files "
                    f"under {name} ({_forms(cited['forms'])}).")
        return f'{head}, and no validated claim sits in a section the plan files under {name}.'
    if cited['count']:
        return (f"{head}; {_plural(cited['count'], 'validated claim')} "
                f"{'is marked as an outlook statement' if cited['count'] == 1 else 'are marked as outlook statements'} "
                f"({_forms(cited['forms'])}).")
    return f'{head}, and no validated claim is marked as an outlook statement.'


def coverage_lines(record):
    """One attributed line per area; never an unverified claim about the filings themselves."""
    lines = []
    for area in record['areas']:
        label = LABELS[area['area']]
        if area['status'] == 'gap':
            lines.append(_gap_line_v2(area, label))
            continue
        count = len(area['question_ids'])
        line = (f"Required coverage, {label}: {count} planned question{'s' if count > 1 else ''}, "
                f"the writer declared it {', '.join(area['writer_resolutions'])}; ")
        if area['section_claims']:
            line += (f"its sections hold {area['section_claims']} validated claim"
                     f"{'s' if area['section_claims'] > 1 else ''} citing {_forms(area['cited_forms'])}.")
        else:
            line += 'its sections hold no validated claims.'
        rows = area['evidence_rows']
        if rows is not None and not rows['count'] and not area['section_claims']:
            # v6 (#1464): planned, its sections hold no validated claim, and the pool admitted before the structure
            # stage held none of the area's rule rows; an area answered from other rows prints nothing more.
            line += (f" Evidence gap: the evidence pool held no passage the {RULE_NAMES[area['area']]} area rule "
                     'selects.')
        lines.append(line)
    return lines


def receipt_bound(policy=POLICY):
    """The map twice (plan record and derived record) plus the rendered lines, generously, with the per-area
    evidence fields and longer lines, and the rewrite growth in each stored and rendered copy of the plan."""
    if policy not in POLICIES:
        raise ValueError('report_coverage_policy_invalid')
    return 4 * len(AREAS) * 1024 + len(AREAS) * 1024 + 4 * REWRITE_GROWTH_BYTES
