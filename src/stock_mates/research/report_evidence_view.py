"""Read-only evidence view of one verified report receipt (#1289): what in-report search ranks and what the writer's
answer mode reads. No generation, retrieval or storage.

Every item has a short, stable identity within its report: ``C#`` claims and ``F#`` code-printed figure lines in report
order, and ``P#`` pool passages under the citation alias the writer saw. Passages are the writer's lean rows
(``visible_pool``), so the view never shows more or less of a passage than the writer read.
"""
from stock_mates.research.planner_led_report_view import planner_led_report_view
from stock_mates.research.report_pool_direct_writer import visible_pool

SCHEMA = 'report-evidence-view.v1'


def passage_heading(row):
    """A passage's citation label: its section path, or for a packed v6 MD&A passage (#1558) every sub-heading path it
    holds, in order."""
    return '; '.join(' > '.join(path) for path in row.get('heading_paths') or [row.get('heading_path', ())])


def evidence_view(receipt):
    """The view of a verified ``PlannerReceipt``; refuses a retired report format."""
    report = planner_led_report_view(receipt)
    record = receipt.record
    titles = {s.section_id: s.title for s in report.sections}
    claims, figure_lines = [], []
    for output in report.outputs:
        if output.section_id is None:
            figure_lines.append({'id': f'F{len(figure_lines) + 1}', 'text': output.display_text,
                                 'citation_ids': list(output.citation_ids), 'periods': list(output.periods)})
        else:
            claims.append({'id': f'C{len(claims) + 1}', 'section_id': output.section_id,
                           'section': titles.get(output.section_id, output.section_id), 'kind': output.kind,
                           'text': output.display_text, 'citation_ids': list(output.citation_ids)})
    cited = {i for claim in claims for i in claim['citation_ids']}
    pool = visible_pool(record['package'])
    passages = []
    for row in pool['passages']['occurrences']:
        passages.append({'id': row['ID'], 'form': row.get('form'), 'report_date': row.get('report_date'),
                         'accession': row.get('accession'), 'heading': passage_heading(row),
                         'text': row['body'], 'cited': row['ID'] in cited})
    return {'schema_version': SCHEMA, 'conversation_id': report.conversation_id,
            'evidence_cutoff': report.evidence_cutoff,
            'sections': [{'id': s.section_id, 'title': s.title} for s in report.sections],
            'claims': claims, 'figure_lines': figure_lines, 'passages': passages,
            'limitations': list(report.limitations), 'needs': research_needs(record),
            'filings': [{'form': f, 'report_date': d, 'accession': a} for f, d, a in sorted(
                {(p['form'], p['report_date'], p['accession']) for p in passages if p['accession']},
                key=lambda f: (f[1] or '', f[2]))],
            'pool': pool}


def research_needs(record):
    """What the planner asked for (context, never evidence): the plan's topics (code needs and questions), then its
    text picks and metric picks, each with its objective."""
    plan = record['plan']
    return [{'id': x['id'], 'text': x['objective']}
            for x in (*plan['topics'], *plan['text_picks'], *plan['metric_picks'])]


def evidence_item(view, identity):
    """One claim, figure line or passage by its view identity, or None."""
    for kind in ('claims', 'figure_lines', 'passages'):
        for item in view[kind]:
            if item['id'] == identity:
                return {'kind': kind[:-1], **item}
    return None


def admission_report(view):
    """The report as question admission reads it: its cutoff, the filing forms its evidence holds and its source."""
    return {'evidence_cutoff': view['evidence_cutoff'], 'forms': sorted({p['form'] for p in view['passages'] if p['form']}),
            'source_ids': ['sec-edgar']}
