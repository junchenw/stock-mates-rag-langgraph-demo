"""UI projection for a verified planner-led receipt; no generation or scoring."""
import re

from stock_mates.research.canonical import canonical_json_digest_v1
from stock_mates.research.report_view import ReportObligationView


def planner_led_report_view(receipt):
    """Verified receipts are adaptive v2 only (#1052); retired formats never reach this view."""
    if receipt.record.get('report_section_policy')!='report-section-writer.adaptive.v2':
        raise ValueError('planner_led_report_view_retired')
    return _adaptive_report_view(receipt)


def _adaptive_report_view(receipt):
    from stock_mates.research.report_view import (CompanyReportViewV2, AdaptiveReportOutputView, ReportAnalysisView,
                                                  ReportSectionView)
    from stock_mates.research.report_planner import CORE_IDS
    r=receipt.record;saved=r['saved_report'];outputs=[];sections=[]
    shown=[c['text'] for c in r['report']['claims']]
    if 'notice_grouping_policy' in r:
        # #1163: a run of identical filing notices is shown once; the claim and its digest are unchanged.
        from stock_mates.research.report_status_freshness import group_notice_texts
        shown=group_notice_texts(r['report']['claims'],r['notice_grouping_policy'])
    for claim,text in zip(r['report']['claims'],shown):
        identity=canonical_json_digest_v1('report-planner-led-claim.v1',claim)
        outputs.append(AdaptiveReportOutputView(output_id=identity,section_id=claim['section'],kind=claim['kind'],
            temporal=claim['temporal'],display_text=text,citation_ids=tuple(claim['citation_ids']),result_digest=identity))
    resolutions={(v['section_id'],v['question_id']):v['status'] for v in r['report']['resolutions']}
    analysis=_analysis(r)
    for section in r['plan']['structure']['plan']['sections']:
        sections.append(ReportSectionView(section_id=section['id'],title=section['title'],core_ids=tuple(section['core']),
            questions=tuple(dict(question_id=q['id'],question=q['question'],declared_status=resolutions[(section['id'],q['id'])])
                            for q in section['questions']),
            output_ids=tuple(o.output_id for o in outputs if o.section_id==section['id']),
            analysis=tuple(ReportAnalysisView(**item) for item in analysis.get(section['id'],()))))
    financial=r['report']['financials'];financial_ids={}
    for evidence in financial['evidence']:
        key='revenue' if evidence['metric']=='revenues' else 'net_income'
        financial_ids.setdefault(key,[]).append(evidence['observation_id'])
        line=next(line for line in financial['lines'] if f"[{evidence['citation_id']}]" in line)
        outputs.append(AdaptiveReportOutputView(output_id=evidence['observation_id'],section_id=None,kind='fact',temporal=None,
            display_text=line,citation_ids=(evidence['citation_id'],),result_digest=evidence['observation_digest'],
            periods=(r['target']['period_start']+'/'+r['target']['period_end'],)))
    for evidence in financial.get('key_metrics',{}).get('evidence',[]):
        line=next(line for line in financial['key_metrics']['lines'] if f"[{evidence['citation_id']}]" in line)
        if 'calculation_version' in evidence:
            # #1110: the net cash / net debt calculation, as of its operands' period end.
            outputs.append(AdaptiveReportOutputView(output_id=evidence['calculation_id'],section_id=None,kind='fact',
                temporal=None,display_text=line,citation_ids=(evidence['citation_id'],),
                result_digest=evidence['calculation_id'],periods=(evidence['period_end'],)))
            continue
        period=(evidence['period_start']+'/'+evidence['period_end'] if evidence['shape']=='ytd' else evidence['period_end'])
        outputs.append(AdaptiveReportOutputView(output_id=evidence['observation_id'],section_id=None,kind='fact',temporal=None,
            display_text=line,citation_ids=(evidence['citation_id'],),result_digest=evidence['observation_digest'],periods=(period,)))
    for evidence in financial.get('derived',{}).get('evidence',[]):
        # #1395: a derived figure, over its operands' period.
        line=next(line for line in financial['derived']['lines'] if f"[{evidence['citation_id']}]" in line)
        outputs.append(AdaptiveReportOutputView(output_id=evidence['calculation_id'],section_id=None,kind='fact',
            temporal=None,display_text=line,citation_ids=(evidence['citation_id'],),
            result_digest=evidence['calculation_id'],periods=(evidence['period_start']+'/'+evidence['period_end'],)))
    for evidence in financial.get('comparatives',{}).get('evidence',[]):
        line=next(line for line in financial['comparatives']['lines'] if f"[{evidence['citation_id']}]" in line)
        outputs.append(AdaptiveReportOutputView(output_id=evidence['observation_id'],section_id=None,kind='fact',temporal=None,
            display_text=line,citation_ids=(evidence['citation_id'],),result_digest=evidence['observation_digest'],
            periods=(evidence['period_start']+'/'+evidence['period_end'],)))
    for evidence in financial.get('segments',{}).get('evidence',[]):
        line=next(line for line in financial['segments']['lines'] if f"[{evidence['citation_id']}]" in line)
        outputs.append(AdaptiveReportOutputView(output_id=evidence['record_id'],section_id=None,kind='fact',temporal=None,
            display_text=line,citation_ids=(evidence['citation_id'],),result_digest=evidence['record_id'],
            periods=(evidence['period_start']+'/'+evidence['period_end'],)))
    for evidence in financial.get('picked',{}).get('evidence',[]):
        line=next(line for line in financial['picked']['lines'] if f"[{evidence['citation_id']}]" in line)
        outputs.append(AdaptiveReportOutputView(output_id=evidence['record_id'],section_id=None,kind='fact',temporal=None,
            display_text=line,citation_ids=(evidence['citation_id'],),result_digest=evidence['record_id'],
            periods=((evidence['period_start']+'/' if evidence['period_start'] else '')+evidence['period_end'],)))
    if financial.get('period',{}).get('quarter_omitted'):
        # The annual lines carry revenue and net income when the stale quarter is omitted (#1091).
        current={v['current'] for v in financial['annual']['selected'].values()}
        for evidence in financial['annual']['evidence']:
            if evidence['observation_id'] in current:
                key='revenue' if evidence['metric']=='revenues' else 'net_income'
                financial_ids.setdefault(key,[]).append(evidence['observation_id'])
    for data in (financial.get('annual',{}),financial.get('annual',{}).get('comparisons',{})):
        for evidence in data.get('evidence',[]):
            line=next(line for line in data['lines'] if f"[{evidence['citation_id']}]" in line)
            identity=evidence.get('observation_id',evidence.get('comparison_id'))
            outputs.append(AdaptiveReportOutputView(output_id=identity,section_id=None,kind='fact',temporal=None,
                display_text=line,citation_ids=(evidence['citation_id'],),
                result_digest=evidence.get('observation_digest',evidence.get('comparison_id')),
                periods=(evidence['period_start']+'/'+evidence['period_end'],)))
    obligations=[]
    for key in CORE_IDS:
        mapped=[s for s in sections if key in s.core_ids]
        ids=tuple(o for s in mapped for o in s.output_ids)
        obligations.append(ReportObligationView(obligation_id=key,label=key.title(),output_ids=ids,
            status='mapped_supported' if ids else 'omitted' if mapped else 'not_planned',
            explanation='Structural mapping of retained cited claims; not verified semantic coverage.'))
    for key in ('revenue','net_income'):
        ids=tuple(financial_ids.get(key,()))
        obligations.append(ReportObligationView(obligation_id=key,label=key.replace('_',' ').title(),output_ids=ids,
            status='mapped_supported' if ids else 'unavailable',explanation='Retained verified financial observation association.'))
    return CompanyReportViewV2(conversation_id=saved['conversation_id'],root_answer_id=saved['root_answer_id'],
        root_artifact_digest=saved['root_artifact_digest'],original_request=r['request']['question'],evidence_cutoff=r['cutoff'],
        sections=tuple(sections),outputs=tuple(outputs),obligations=tuple(obligations),limitations=tuple(r['report']['limitations']))


def _analysis(r):
    """{section_id: [kept analysis items]} from the receipt's analysis block (#1490); empty without one. Each [P#]/[F#]
    marker reads as its record identity (the item's citation map), so the analysis cites a source under the same
    identity a claim does. Every passage an item cites is cited by one of its premise claims, so the root answer
    already holds it."""
    items=(r.get('analysis') or {}).get('items',())
    if not items:
        return {}
    by_section={}
    for item in items:
        identity=item['citations']
        text=re.sub(r'\[([PF][1-9][0-9]*)\]',lambda m:f'[{identity.get(m.group(1),m.group(1))}]',item['text'])
        by_section.setdefault(item['section_id'],[]).append(dict(display_text=text,basis=item['basis'],
            citation_ids=tuple(identity[i] for i in item['citation_ids'])))
    return by_section
