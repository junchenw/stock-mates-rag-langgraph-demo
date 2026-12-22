"""#1395 PR B (report-writer-specifics.v14): the report writer reads the derived figure lines as citable [F#] rows under
the report's own figure numbering; the stored package and the structure stage never see them."""
from copy import deepcopy
import json

import pytest

from tests.test_report_adaptive_sections import run_adaptive
from tests.test_report_section_plan import candidate_output


def _writer_payloads(client):
    return [c for c in client.calls if 'report_plan' in c]


@pytest.fixture(scope='module')
def first(tmp_path_factory):
    receipt, client, directory = run_adaptive(tmp_path_factory.mktemp('figures'))
    return receipt, client


def _figure(first):
    receipt, client = first
    rows = _writer_payloads(client)[0]['evidence_package']['figure_lines']
    return rows[0]


def _claim(row, percent=None):
    period = row['text'].split(' for ', 1)[1].split(' (')[0]
    percent = percent or row['text'].split(': ', 1)[1].split('%')[0]
    return dict(section='economics', kind='fact', temporal='dated_history',
                text=f"The net margin for {period} was {percent}%. [{row['ID']}]", citation_ids=[row['ID']],
                topic_ids=['T1'])


def test_the_writer_reads_the_derived_lines_and_nothing_else_does(first):
    from stock_mates.research.report_derived_metrics import figure_alias_items
    receipt, client = first
    record = receipt.record
    payloads = _writer_payloads(client)
    rows = payloads[0]['evidence_package']['figure_lines']
    derived = record['report']['financials']['derived']
    aliases = figure_alias_items(record['report']['financials'])
    assert [r['ID'] for r in rows] == [a for a, (path, _) in aliases.items() if path == ('derived',)]
    # The report's own numbering: the same IDs the evidence view gives these lines.
    from stock_mates.research.report_evidence_view import evidence_view
    view = {f['id']: f['text'] for f in evidence_view(receipt)['figure_lines']}
    assert [view[r['ID']] for r in rows] == derived['lines']
    assert all(f"[{e['citation_id']}]" not in r['text'] and r['text'] + f" [{e['citation_id']}]" == line
               for r, e, line in zip(rows, derived['evidence'], derived['lines']))
    # The stored package and every non-writer call never carry them.
    assert 'figure_lines' not in record['package']
    assert not any('figure_lines' in json.dumps(c.get('evidence_package', {})) for c in client.calls
                   if 'report_plan' not in c)


def test_a_claim_citing_a_derived_line_is_kept_opens_and_replays(first, tmp_path):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    from stock_mates.research.report_evidence_view import evidence_view
    row = _figure(first)
    output = candidate_output()
    output['claims'].append(_claim(row))
    receipt, _, directory = run_adaptive(tmp_path, output=output)
    record = receipt.record
    kept = [c for c in record['report']['claims'] if row['ID'] in c['citation_ids']]
    assert len(kept) == 1 and not record['report'].get('withholding', {}).get('items')
    verify_planner_receipt(receipt)
    saved = record['saved_report']['root_answer']
    citation = next(c for c in saved['citations'] if c['citation_id'] == row['ID'])
    item = record['report']['financials']['derived']['evidence'][0]
    assert citation['access_class'] == 'structured_observations'
    assert citation['evidence'] == {k: v for k, v in item.items() if k != 'citation_id'}
    # The web resolves the marker through the evidence view: the same derived line.
    view = evidence_view(receipt)
    assert next(f for f in view['figure_lines'] if f['id'] == row['ID'])['text'].startswith(row['text'])
    pytest.importorskip('stock_mates.workbench.app')  # the CLI-only demo copy has no Workbench app
    from tests.test_report_receipt_open import _get
    from stock_mates.research import report_planner_led_receipt as receipts
    receipts._VERIFIED_FILES.clear()
    detail = _get(tmp_path, record['saved_report']['conversation_id'])
    assert detail.older_policy is False


def test_a_wrong_percentage_is_withheld_and_a_non_derived_figure_is_not_citable(first, tmp_path):
    from stock_mates.research.report_pool_direct_writer import cited_rows, writer_package
    from stock_mates.research.report_derived_metrics import figure_alias_items
    row = _figure(first)
    output = candidate_output()
    output['claims'].append(_claim(row, percent='31.5'))
    receipt, _, _ = run_adaptive(tmp_path, output=output)
    assert not any(row['ID'] in c['citation_ids'] for c in receipt.record['report']['claims'])
    record = first[0].record
    package = writer_package(record['package'], record['report']['financials'])
    aliases = figure_alias_items(record['report']['financials'])
    other = next(a for a, (path, _) in aliases.items() if path != ('derived',))
    assert row['ID'] in cited_rows(package) and other not in cited_rows(package)


def test_no_derived_lines_means_the_stored_package_unchanged():
    from stock_mates.research.report_pool_direct_writer import writer_package
    package = {'passages': {'occurrences': []}}
    assert writer_package(package, {'derived': {'lines': [], 'evidence': []}}) is package


def test_a_figure_only_claim_sets_no_status_floor():
    from stock_mates.research.report_planner_led import factor_candidates
    from stock_mates.research.report_status_freshness import qualify_status_claims
    generated = {'claims': [dict(section='economics', kind='fact', temporal='current_status', text='A. [F3]',
                                 citation_ids=['F3'], topic_ids=['T1'])], 'limitations': [], 'resolutions': []}
    package = {'passages': factor_candidates([])}
    freshness = {'filings': [], 'inventory': {'entries': [], 'status': 'complete', 'oldest_listed_filing_date': None},
                 'local_rows': []}
    result, status = qualify_status_claims(generated=deepcopy(generated), package=package, freshness=freshness)
    assert result['claims'] == generated['claims']


def test_a_figure_marker_adds_no_number_to_its_claim():
    """#1398: an [F#] marker's own digits are never a claimed number, a date or a grounding token (as for [P#])."""
    from stock_mates.research.report_claim_checks import numeric_violations_v11
    from stock_mates.research.report_claim_dates import date_findings
    from stock_mates.research.report_claim_grounding import sentences
    line = 'Net margin for the fiscal year: 7.5%'
    assert numeric_violations_v11('The net margin for the fiscal year was 7.5%. [F17]', line) == []
    assert numeric_violations_v11('The net margin for the fiscal year was 7.5%. [F17]', '') != []
    assert date_findings('The net margin was 7.5%. [F2025]', [{'body': line, 'context': ''}]) == []
    assert sentences('Margin rose. [F17]') == sentences('Margin rose. [P17]') == ['Margin rose.']


def test_a_limitation_citing_a_derived_line_is_kept_saved_and_resolved(first, tmp_path):
    """#1398: a limitation may cite [F#]; the saved report resolves it to the sealed derived figure."""
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    row = _figure(first)
    percent = row['text'].split(': ', 1)[1].split('%')[0]
    output = candidate_output()
    output['limitations'] = [f'The net margin of {percent}% is not broken down by segment. [{row["ID"]}]']
    receipt, _, _ = run_adaptive(tmp_path, output=output)
    record = receipt.record
    assert any(f'[{row["ID"]}]' in text for text in record['report']['limitations'])
    verify_planner_receipt(receipt)
    citation = next(c for c in record['saved_report']['root_answer']['citations'] if c['citation_id'] == row['ID'])
    assert citation['access_class'] == 'structured_observations'


def test_a_numeric_patch_repairs_a_claim_citing_a_derived_line(first):
    """#1398: an F#-citing claim with a number its line does not print is flagged and its patch is checked against the
    line (repair v12)."""
    from stock_mates.research import report_planner
    from stock_mates.research import report_pool_direct_writer as w
    record = first[0].record
    row = _figure(first)
    package = w.writer_package(record['package'], record['report']['financials'])
    args = dict(context=report_planner.writer_context(record['research_context']), package=package,
                status_policy=record['status_freshness']['policy'], numeric_policy=w.NUMERIC_POLICY,
                writer_variant=record['report_section_policy'], report_plan=record['plan']['structure']['plan'],
                writer_safety_policy=record['writer_safety_policy'], repair_policy=w.NUMERIC_REPAIR_POLICY)
    output = candidate_output()
    output['claims'].append(_claim(row, percent='31.5'))
    text = json.dumps(output)
    with pytest.raises(ValueError, match='^writer_numeric_invalid$'):
        w.parse_pool_writer(text, **args)
    ordinal = len(output['claims'])
    assert ordinal in {i['ordinal'] for i in w.numeric_repair_items(text, **args)['items']}
    fixed = _claim(row)
    patch = json.dumps({'items': [{'kind': 'claim', 'ordinal': ordinal, 'text': fixed['text'], 'citation_ids': [row['ID']]}]})
    result = w.parse_pool_writer(patch, initial_response=text, allow_withholding=True, **args)
    assert any(c['text'] == fixed['text'] and c['citation_ids'] == [row['ID']] for c in result['claims'])
