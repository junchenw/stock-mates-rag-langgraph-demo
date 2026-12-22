"""Read-only company report view models and reader presentation for verified saved reports."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportObligationView(_View):
    obligation_id: str
    label: str
    periods: tuple[str, ...] = ()
    status: str
    output_ids: tuple[str, ...] = ()
    explanation: str


class ReportSectionQuestionView(_View):
    question_id: str
    question: str
    declared_status: Literal['answered', 'partial', 'conflicting', 'gap']


class ReportAnalysisView(_View):
    """One kept analysis item (#1490): its text with each inline marker resolved to the record identity a claim
    citing the same source uses (a passage keeps its P#, a figure its sealed citation id)."""
    display_text: str
    basis: str
    citation_ids: tuple[str, ...]


class ReportSectionView(_View):
    section_id: str
    title: str
    core_ids: tuple[str, ...]
    questions: tuple[ReportSectionQuestionView, ...]
    output_ids: tuple[str, ...]
    analysis: tuple[ReportAnalysisView, ...] = ()


class AdaptiveReportOutputView(_View):
    output_id: str
    section_id: str | None
    kind: Literal['fact', 'outlook', 'interpretation']
    temporal: Literal['current_status', 'dated_history', 'not_time_sensitive'] | None
    display_text: str
    citation_ids: tuple[str, ...]
    result_digest: str
    periods: tuple[str, ...] = ()


class CompanyReportViewV2(_View):
    schema_version: Literal['company-report-view.v2'] = 'company-report-view.v2'
    conversation_id: str
    root_answer_id: str
    root_artifact_digest: str
    original_request: str
    evidence_cutoff: str
    coverage_status: Literal['gaps'] = 'gaps'
    sections: tuple[ReportSectionView, ...]
    obligations: tuple[ReportObligationView, ...]
    outputs: tuple[AdaptiveReportOutputView, ...]
    limitations: tuple[str, ...]
    notice: str = CANONICAL_ENGLISH_DISCLAIMER


READER_LIMITATIONS = 5
NOT_COVERED_PREFIX = 'Not covered in depth: '


def reader_presentation(*, reference, cutoff, limitations, coverage=None):
    """Read-time display only. Call after native proof verification.

    Canonical claims, snapshots and resolution metadata never pass through a
    rewrite. Recognize only the exact generated scaffolding for this report.
    Unknown prose remains a prominent limitation.
    """
    from stock_mates.research.report_status_freshness import LIMITATION
    coverage = coverage or {}
    unresolved = []
    resolution_lines = {}
    for section in coverage.get('sections', ()):
        for question in section['questions']:
            status = question['declared_status']
            if status not in {'answered', 'partial', 'gap', 'conflicting'}:
                raise ValueError('report_presentation_invalid')
            line = f"{section['title']}: {question['question']} — writer-declared {status}."
            resolution_lines[line] = question['question'] if status != 'answered' else None
            if status != 'answered':
                unresolved.append('This report does not establish a complete answer to: '+question['question'])
    scope = 'Narrative evidence only, excluding separately appended verified financial figures: '
    method_notices = {LIMITATION, *(f'Evidence selection: {label}; unreviewed passages may contain material qualifications.'
        for label in ('pool_direct', 'local', 'local_degraded', 'local_selection_incomplete', 'deterministic_fallback', 'deterministic'))}
    material = []; narrative = []; details = []
    for original in limitations:
        text = original.removeprefix(f'Report {reference}: ')
        if text in resolution_lines:
            continue
        if text.startswith(scope):
            narrative.append(text[len(scope):])
        elif text in method_notices:
            details.append(text)
        else:
            material.append(text)
    # v2 (#1398) adds, for the web reader, shown_limitations: at most READER_LIMITATIONS plain limitations in a fixed
    # order (the not-covered line, then the other material lines, then the writer's narrative limitations, which keep
    # their narrative-only scope); every other line stays in more_limitations, shown collapsed with the open questions
    # and the method details. Nothing is dropped. v1's fields keep their meaning (the CLI readable view reads them).
    ordered = list(dict.fromkeys([*(t for t in material if t.startswith(NOT_COVERED_PREFIX)),
                                  *(t for t in material if not t.startswith(NOT_COVERED_PREFIX)),
                                  *(scope + t for t in narrative)]))
    return dict(schema_version='report-reader-presentation.v2', reference=reference,
        coverage_note=f'Evidence as of {cutoff}; completeness and currentness are unverified.',
        limitations=list(dict.fromkeys(material)), narrative_limitations=list(dict.fromkeys(narrative)),
        shown_limitations=ordered[:READER_LIMITATIONS], more_limitations=ordered[READER_LIMITATIONS:],
        narrative_scope='Narrative evidence limits; verified financial results are shown separately.',
        unresolved_questions=list(dict.fromkeys(unresolved)), details=list(dict.fromkeys(details)))
