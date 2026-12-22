"""Open a verified saved report and render it for the terminal (#1323).

Display only: claim text, numbers, citations, limitations and the notice come verbatim from
the verified receipt's report view and root answer, laid out like Workbench's adaptive
report view. Nothing is re-derived, rewritten or summarized, except that the internal term "figure line(s)" reads
"figure(s)" in report text (``reader_text``, #1491).
"""
from __future__ import annotations

import json
import re


# #1491: "figure line" is internal vocabulary (the writer's prompt and the receipt use it); a reader sees "figure(s)".
# The same rule as the web's readerText and as V2 Stage 0's disclosed substitution.
_INTERNAL_TERM = re.compile(r'(?i)\b(figure)\s+line(s?)\b')


def reader_text(text):
    """Display only: report text (writer prose, limitations, questions) with "figure line(s)" read as "figure(s)",
    keeping the word's own case. Filing excerpts and the user's request are never passed through it. Like D-a it is
    lexical: the rare verb ("the figure lines up") or a quoted filing phrase inside a claim reads the same way."""
    return _INTERNAL_TERM.sub(lambda m: m.group(1) + ('S' if m.group(2) == 'S' else 's' if m.group(2) else ''), text)


class ReportOpenError(ValueError):
    """A saved report cannot be opened; ``str()`` is the typed code."""


def load_report(reader, conversation_id):
    """The (report view, root answer, policy differences) of one saved report, as the Workbench GET opens it.

    ``reader`` returns a receipt that passed the open checks, or None (#1390). A report made under an earlier
    policy opens; ``policy_differences`` names each (field, recorded, current).
    """
    from stock_mates.research.answer_views import IntegratedResearchAnswerDetail
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    from stock_mates.research.report_planner_led_receipt import OpenedReceipt, RetiredReceiptError
    from stock_mates.research.report_source_first_runtime import ScopedReceiptIntegrityError
    from stock_mates.research.saved_journey import SavedResearchJourneyV2
    try:
        receipt = reader(conversation_id)
    except RetiredReceiptError:
        raise ReportOpenError('report_format_retired') from None
    except ScopedReceiptIntegrityError:
        raise ReportOpenError('conversation_integrity_failed') from None
    if receipt is None:
        raise ReportOpenError('conversation_not_found')
    if not isinstance(receipt, OpenedReceipt):
        raise ReportOpenError('conversation_integrity_failed')
    try:
        saved = SavedResearchJourneyV2.model_validate(receipt.record['saved_report'])
        view = planner_led_report_view(receipt)
        answer = IntegratedResearchAnswerDetail.model_validate(saved.root_answer)
    except (ValueError, LookupError, TypeError, AttributeError):
        raise ReportOpenError('report_policy_unrenderable' if receipt.older_policy
                              else 'conversation_integrity_failed') from None
    if (view is None or saved.conversation_id != conversation_id
            or view.root_answer_id != answer.answer_id or view.root_artifact_digest != answer.artifact_digest):
        raise ReportOpenError('conversation_integrity_failed')
    return view, answer, receipt.policy_differences


def latest_reference(reader, symbol):
    """The newest current saved report of ``symbol`` from the receipt catalog alone (no database)."""
    from stock_mates.research.report_source_first_runtime import ScopedReceiptIntegrityError
    from stock_mates.workbench.modules.companies.service import latest_report_reference, supported_reports
    try:
        found, failed, ciks = reader.catalog_many([symbol])
    except ScopedReceiptIntegrityError:
        raise ReportOpenError('conversation_integrity_failed') from None
    if symbol in failed:
        raise ReportOpenError('conversation_integrity_failed')
    every = list(found[symbol].values())
    items = supported_reports(every)
    if every and not items:
        raise ReportOpenError('report_only_retired_formats')
    # Without the identity database a reused ticker cannot be told apart: refuse, never guess.
    if len({ciks[symbol].get(item['report_ref']) for item in items}) > 1:
        raise ReportOpenError('report_reference_ambiguous')
    latest = latest_report_reference(items)
    if latest is None:
        raise ReportOpenError('conversation_not_found')
    return latest.report_ref


def _label(value):
    return value.replace('_', ' ')


def _evidence(citation):
    """One citation's source lines, as Workbench's IntegratedCitationEvidence shows them."""
    evidence = citation.evidence
    get = evidence.get
    lines = []
    if citation.access_class == 'structured_observations':
        if not get('metric'):
            lines.append(f"{get('source_id')} observation {get('observation_id')} · observed {get('observed_at')}")
        else:
            # Only the keys present, as Workbench's JSX shows them; segment, per-share and comparison
            # evidence carries no fiscal year or period.
            period = ' '.join(p for p in (f"FY{get('fiscal_year')}" if get('fiscal_year') else '',
                                          str(get('fiscal_period') or '')) if p)
            line = ' · '.join(p for p in (str(get('metric')), period,
                                          ' '.join(str(v) for v in (get('value'), get('unit')) if v is not None)) if p)
            if get('form') and get('accession'):
                line += f" · {get('form')} {get('accession')}"
            if get('period_start') and get('period_end'):
                line += f" · {get('period_start')} to {get('period_end')}"
            lines.append(line)
    elif citation.access_class == 'ranked_documents':
        if get('excerpt'):
            lines.append(f"> {get('excerpt')}")
        if get('context'):
            lines.append(f"Context: {get('context')}")
        place = ' · '.join(str(v) for v in (get('document_id'), get('section_id')) if v)
        if place:
            lines.append(place)
    else:
        filing = ' '.join(str(v) for v in (get('form'), get('accession')) if v)
        if get('acceptance_time'):
            filing += f" · accepted {get('acceptance_time')}"
        if filing:
            lines.append(filing.lstrip(' ·'))
        for item in get('components') or ():
            lines.append(f"{item.get('section_id')}: {item.get('body')}")
        for excerpt in get('excerpts') or ():
            lines.append(f"> {excerpt}")
        if get('excerpt'):
            lines.append(f"> {get('excerpt')}")
    if get('source_url'):
        lines.append(f"Source document: {get('source_url')}")
    return lines


def coverage_badge(*, gaps: int, open_questions: int, limitations: int) -> str:
    """The summary line, derived from the report's own gaps, open questions and limitations (the web
    page applies the same rule in coverageBadge.ts)."""
    if gaps:
        return 'Requested coverage has gaps.'
    if open_questions or limitations:
        return 'Requested areas are mapped to evidence; open questions and limitations remain.'
    return 'Requested areas are mapped to evidence.'


OLDER_POLICY_NOTE = 'Made with an earlier version. Its sources still check out. A new report may differ.'


def render_markdown(view, answer, *, policy_differences=()) -> str:
    """The report as Markdown: sections, claims (their text already carries [citation] markers), the
    sources in order of first citation, gaps, limitations and the notice. A report made under an earlier
    policy (#1390) starts with a note naming each recorded and current version."""
    citations = {item.citation_id: item for item in answer.citations}
    outputs = {item.output_id: item for item in view.outputs}
    cited: dict[str, None] = {}
    analysed: dict[str, None] = {}
    badge = coverage_badge(
        gaps=sum(1 for item in view.obligations if item.status != 'mapped_supported'),
        open_questions=sum(1 for section in view.sections for q in section.questions if q.declared_status != 'answered'),
        limitations=len(view.limitations))
    out = [f'# {answer.symbol} company research brief', '', f'Evidence as of {view.evidence_cutoff}',
           '', f'_{badge}_', '']
    if policy_differences:
        out.extend([f'> **{OLDER_POLICY_NOTE}**', '>'])
        out.extend(f'> - {name}: {recorded} (now {current or "none"})' for name, recorded, current in policy_differences)
        out.append('')

    def claim(output):
        kind = output.kind[0].upper() + output.kind[1:]
        cited.update((cid, None) for cid in output.citation_ids if cid in citations)
        temporal = f' · {_label(output.temporal)}' if output.temporal else ''
        out.extend([f'*{kind}{temporal}*', '', reader_text(compact_figure_text(output.display_text)), ''])

    for section in view.sections:
        out.extend([f'## {section.title}', ''])
        if not section.output_ids:
            out.extend(['No validated claims; evidence gap remains.', ''])
        for output_id in section.output_ids:
            if output_id in outputs:
                claim(outputs[output_id])
        if section.analysis:
            analysed.update((cid, None) for item in section.analysis for cid in item.citation_ids)
            out.extend([analysis_paragraph(section.analysis), ''])
        open_questions = [q for q in section.questions if q.declared_status != 'answered']
        for question in open_questions:
            out.append(f'- This report does not establish a complete answer to: {reader_text(question.question)}')
        if open_questions:
            out.append('')
    financial = [o for o in view.outputs if o.section_id is None]
    out.extend(['## Exact financial results', ''])
    for output in financial:
        claim(output)
    # Limitations can cite passages too ([id] markers); list those sources as well.
    cited.update((cid, None) for cid in citations
                 if any(f'[{cid}]' in text for text in view.limitations))
    out.extend(['## Sources', ''])
    # #1490: a source only the analysis cites follows every factual one.
    if analysed:
        cited.update((cid, None) for cid in analysed if cid in citations)
    for citation_id in cited:
        citation = citations[citation_id]
        out.append(f'[{citation_id}] Source · {_label(citation.access_class)}')
        out.extend(f'    {line}' for line in _evidence(citation))
        out.append('')
    out.extend(['## Core coverage and gaps', '',
                'Structural mapping, not verified coverage. Writer declarations do not establish semantic coverage.',
                ''])
    for item in view.obligations:
        out.append(f'- **{item.label} · {_label(item.status)}**: {reader_text(item.explanation)}')
    out.extend(['', '## Limitations', ''])
    out.extend(f'- {reader_text(text)}' for text in view.limitations)
    out.extend(['', '## Original report request', '', view.original_request, '', f'_{view.notice}_', ''])
    return '\n'.join(out)


ANALYSIS_LABEL = '**Analysis.** '


def analysis_paragraph(items, relabel=None):
    """One section's kept analysis items (#1490) as one labelled paragraph after its factual statements: the items'
    text in order, read like claim text (reader_text, compact figures), markers relabelled by ``relabel`` if given."""
    texts = [reader_text(compact_figure_text(item.display_text)) for item in items]
    return ANALYSIS_LABEL + ' '.join(relabel(text) if relabel else text for text in texts)


def render_json(view, answer, *, policy_differences=()) -> str:
    return json.dumps({'report_view': view.model_dump(mode='json'), 'root_answer': answer.model_dump(mode='json'),
                       'older_policy': bool(policy_differences),
                       'policy_differences': [dict(name=name, recorded=recorded, current=current)
                                              for name, recorded, current in policy_differences]},
                      indent=2, sort_keys=True)


_RAW_AMOUNT = re.compile(r'(^|[^\d.,])(-?\d{7,}(?:\.\d+)?) (USD|shares)\b')
_SCALES = ((12, 'T'), (9, 'B'), (6, 'M'))


def compact_value(value, unit):
    """The web's compactValue for an amount of seven or more digits: a dollar sign (after a minus sign when negative)
    and a T, B or M suffix for USD; the same scaling with the unit after it otherwise ("21.7B shares"). At least three
    significant figures: two decimals below ten units, one from ten. Exact decimal arithmetic, half-up, promoted when
    rounding reaches the next scale."""
    from decimal import ROUND_HALF_UP, Decimal

    def scaled(size, power):
        units = size / Decimal(10) ** power
        two = units.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return two if two < 10 else units.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
    number = Decimal(value)
    size = abs(number)
    text = None
    for index, (power, suffix) in enumerate(_SCALES):
        if size >= Decimal(10) ** power:
            units = scaled(size, power)
            if units >= 1000 and index:
                units, suffix = scaled(size, _SCALES[index - 1][0]), _SCALES[index - 1][1]
            text = f'{units}{suffix}'
            break
    if text is None:
        return f'{value} {unit}'
    sign = '\u2212' if number < 0 else ''
    return f'{sign}${text}' if unit == 'USD' else f'{sign}{text} {unit}'


def compact_figure_text(text):
    """Display only, as the web's compactFigureText: raw engine amounts of seven or more digits read in scaled units;
    the exact value stays in the cited source."""
    return _RAW_AMOUNT.sub(lambda m: m.group(1) + compact_value(m.group(2), m.group(3)), text)



# retrieve and ask (#1500) ---------------------------------------------------------------------

_RANKS = (('fused', 'fused'), ('lexical', 'keywords'), ('dense', 'meaning'))


def _one_line(text, limit=240):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def render_retrieval(result, *, top=10):
    """`stockmates retrieve`: the evidence boundary, then the fused top passages with all three ranks."""
    rankings, passages = result['rankings'], result['passages']
    ranks = {name: {chunk: i + 1 for i, chunk in enumerate(rankings[name])} for name, _ in _RANKS}

    def where(chunk):
        p = passages[chunk]
        return f"{p['form']} filed {p['filing_date']} (period {p['report_date']}) · {p['section']}"
    filings = '; '.join(f"{f['form']} filed {f['filing_date']} (period {f['report_date']})" for f in result['filings'])
    lines = [f"{result['symbol']}: hybrid search of the prepared filings (no model answer, nothing saved)",
             f"Evidence cutoff: {result['cutoff']}",
             f"Filings searched: {filings}; {result['scope_passages']:,} passages in scope",
             f"Question: {result['question']}", '']
    shown = rankings['fused'][:top]
    if not shown:
        lines.append('No passage matched.')
    for position, chunk in enumerate(shown, 1):
        rank_text = ' · '.join(f'{label} {ranks[name].get(chunk, "—")}' for name, label in _RANKS)
        lines += [f'{position:>2}. {where(chunk)}', f'    ranks: {rank_text}   [{chunk[:12]}]',
                  f"    {passages[chunk]['excerpt']}"]
    for name, label in _RANKS[1:]:
        extra = [chunk for chunk in rankings[name][:top] if chunk not in shown]
        if extra:
            lines += ['', f'Ranked by {label} alone but not in the fused top {top}:']
            lines += [f'  {label} {ranks[name][chunk]}: {where(chunk)}   [{chunk[:12]}]' for chunk in extra]
    lines += ['', 'Ranks: keywords = BM25 over every question word; meaning = the dense query; fused = their RRF. '
                  'Use --json for every ranking in full, with the report\'s keyword and fused rankings as a baseline.']
    return '\n'.join(lines)


def render_answer(body):
    """`stockmates ask`: the checked answer as the Workbench shows it, then each cited item resolved."""
    lines = [body['rendered_answer'].rstrip()]
    if body['sources']:
        lines += ['', 'Sources:']
    for item in body['sources']:
        if item['kind'] == 'passage':
            lines += [f"  [{item['id']}] {item.get('form') or 'filing'} (period {item.get('report_date') or 'unknown'})"
                      f" · {item.get('heading') or 'untitled section'}", f"      {_one_line(item.get('text'))}"]
        elif item['kind'] == 'figure_line':
            lines.append(f"  [{item['id']}] figure: {_one_line(item.get('text'))}")
        else:
            lines.append(f"  [{item['id']}] not found in this report's evidence")
    usage = body.get('usage')
    if usage:
        lines += ['', f"Tokens: {usage['input_tokens']:,} in, {usage['output_tokens']:,} out"]
    return '\n'.join(lines)
