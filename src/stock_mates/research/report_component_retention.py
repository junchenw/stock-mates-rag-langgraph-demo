"""Deterministic component-retention check over a validated adaptive writer output (#977).

A plan section fires when its title or a question carries a quantity cue, a passage its
claims cite or its listed rows state a percent, percentage-point or basis-point
figure in its body, and no claim anywhere in the report carries any of those figures. The
check records the finding beside the writer's declared `answered` status; it rewrites no
resolution, rejects nothing and runs no semantics. Figures are compared as normalized
numeric strings, so "7.7 %" and "7.7%" match; names, dates and modality are out of scope.
"""
import re

from stock_mates.research.report_planner_led import expand_candidates

POLICY = 'report-component-retention.v1'
FIGURE = re.compile(r'(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(?:%|(?:percent(?:age)?(?:\s+points?)?|basis\s+points?|bps)\b)', re.I)
CUE = re.compile(r'\b(?:grow(?:th|s|n)?|grew|margins?|rates?|percent(?:age)?|share|change[sd]?|changing'
                 r'|increas(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|trends?'
                 r'|performance|results?|volumes?|drivers?)\b', re.I)


# Each cue maps to the lowercase key a carrying claim must contain (read by the cited-component audit).
MODALITY = (
    (re.compile(r'\b(?:has|have|had)\s+(?:also\s+)?resulted\s+in\b', re.I), 'resulted'),
    (re.compile(r'\bmost\s+(?:significant|important)\b', re.I), 'most '),
    (re.compile(r'\b(?:second[- ])?largest\b', re.I), 'largest'),
    (re.compile(r'\bvirtually\s+all\b', re.I), 'virtually'),
    (re.compile(r'\bnumerous\b', re.I), 'numerous'),
    (re.compile(r'\bsubstantial(?:ly)?\b', re.I), 'substantial'),
    (re.compile(r'\boften\b', re.I), 'often'),
    (re.compile(r'\bescalat\w*', re.I), 'escalat'),
    (re.compile(r'\bcore\b', re.I), 'core'),
    (re.compile(r'\bdetermined\s+by\b', re.I), 'determined'),
    (re.compile(r'\bcontrolled\s+by\b', re.I), 'controlled'),
    (re.compile(r'\bexpos(?:ed|ure)\b', re.I), 'expos'),
)
_SENTENCE = re.compile(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])|\n+')


def figure_tokens(text):
    return {m.group(1).replace(',', '') for m in FIGURE.finditer(text)}


def _alias_order(alias):
    return int(alias[1:]) if alias[1:].isdigit() else 0


def retention_findings(generated, *, package, report_plan, policy=POLICY):
    """One record per fired section whose writer-declared status is answered; deterministic and pure."""
    if policy != POLICY:
        raise ValueError('component_retention_policy_invalid')
    passages = {row['id']: row for row in expand_candidates(package['passages'])}
    claims = generated['claims']
    carried = set().union(*(figure_tokens(claim['text']) for claim in claims)) if claims else set()
    declared = {(r['section_id'], r['question_id']): r['status'] for r in generated['resolutions']}
    sections = []
    for section in report_plan['sections']:
        cited = {alias for claim in claims if claim['section'] == section['id'] for alias in claim['citation_ids']
                 if alias in passages}  # #1395: figure lines are not passages
        planned = set(section['rows'])
        aliases = sorted(cited | planned, key=_alias_order)
        tokens = set().union(*(figure_tokens(passages[alias]['body']) for alias in aliases)) if aliases else set()
        cue = bool(CUE.search(section['title']) or any(CUE.search(q['question']) for q in section['questions']))
        questions = [q['id'] for q in section['questions'] if declared.get((section['id'], q['id'])) == 'answered']
        figure = bool(cue and tokens and not (tokens & carried))
        if figure and questions:
            sections.append({'section_id': section['id'], 'aliases': aliases, 'uncarried_tokens': sorted(tokens),
                             'question_ids': questions, 'checked_status': 'partial'})
    return {'policy': policy, 'sections': sections}


def retention_policy(repair_policy):
    """The one retention policy since #1185 (v2 was coupled to the never-selected numeric repair v4)."""
    return POLICY


def checked_questions(component_retention):
    if component_retention is None:
        return frozenset()
    if component_retention.get('policy') != POLICY:
        raise ValueError('component_retention_policy_invalid')
    return frozenset((s['section_id'], q) for s in component_retention['sections'] for q in s['question_ids'])
