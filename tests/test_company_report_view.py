"""Report presentation over verified native outputs, never acceptance tuning."""
import json

import pytest

from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
from stock_mates.config import Settings
from tests.synthetic_source import seed_synthetic_source


def client_context(capture):
    return sum(call["provider_attempts"] for call in capture["provider_calls"])


@pytest.mark.parametrize('status', ['answered', 'partial', 'conflicting', 'gap'])
def test_reader_presentation_preserves_specific_gaps_and_internal_evidence(status):
    from copy import deepcopy
    from stock_mates.research.report_view import reader_presentation
    coverage = dict(reportView='synthetic', sections=[dict(title='Growth', questions=[
        dict(question='What determines service availability?', declared_status=status)])])
    limitations = ['Narrative evidence only, excluding separately appended verified financial figures: The future service effect is unverified. [P1]',
                  'Narrative evidence only, excluding separately appended verified financial figures: Narrative inventory is unknown.',
                  'Verified revenue is unavailable for the requested period.']
    before = deepcopy((coverage, limitations))
    result = reader_presentation(reference='root', cutoff='2026-10-01', limitations=limitations, coverage=coverage)
    assert result['reference'] == 'root'
    assert result['schema_version'] == 'report-reader-presentation.v2'
    assert result['limitations'] == [limitations[2]]
    assert result['narrative_limitations'] == ['The future service effect is unverified. [P1]', 'Narrative inventory is unknown.']
    assert result['narrative_scope'] == 'Narrative evidence limits; verified financial results are shown separately.'
    assert result['shown_limitations'] == [limitations[2], *limitations[:2]]  # narrative lines keep their scope (#1398)
    assert result['more_limitations'] == []
    assert result['unresolved_questions'] == ([] if status == 'answered' else [
        'This report does not establish a complete answer to: What determines service availability?'])
    assert 'writer-declared' not in str(result)
    assert (coverage, limitations) == before


def test_reader_keeps_unknown_evidence_selection_warning_prominent():
    from stock_mates.research.report_view import reader_presentation
    warning = 'Evidence selection: The current annual filing could not be read; service status is unassessed.'
    result = reader_presentation(reference='r', cutoff='date', limitations=[warning])
    assert result['limitations'] == [warning]
    assert result['details'] == []


def test_the_reader_shows_five_plain_limitations_first_and_keeps_every_other_line():
    """#1398: at most five plain limitations, the not-covered line first; the rest stay in more_limitations."""
    from stock_mates.research.report_view import reader_presentation
    from stock_mates.research.report_status_freshness import LIMITATION
    scope = 'Narrative evidence only, excluding separately appended verified financial figures: '
    material = [f'Coverage line {i}.' for i in range(4)]
    narrative = [f'Writer limitation {i}.' for i in range(3)]
    not_covered = 'Not covered in depth: the filings hold evidence for planned topics in Risks, but no validated claim covers them.'
    limitations = [*material, not_covered, *(scope + n for n in narrative), LIMITATION]
    result = reader_presentation(reference='r', cutoff='date', limitations=limitations)
    assert result['shown_limitations'] == [not_covered, *material]
    assert result['more_limitations'] == [scope + n for n in narrative]
    assert result['limitations'] == [*material, not_covered] and result['narrative_limitations'] == narrative  # v1 meaning
    assert result['details'] == [LIMITATION]
    assert set(result['shown_limitations'] + result['more_limitations'] + result['details']) == set(limitations)
