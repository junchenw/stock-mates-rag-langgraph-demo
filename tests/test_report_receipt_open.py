"""#1390 (D1 B): a saved report opens on its seal, schema and citation checks alone; full replay is offline.

A report-policy version bump never retires a receipt: the report opens read-only and names the recorded and current
versions. A broken seal, an unreadable schema, an altered source object or a citation that does not resolve in the
receipt's own ``sources/`` still refuses.
"""
from copy import deepcopy
from pathlib import Path
import warnings

import pytest

from stock_mates.research.canonical import canonical_json_bytes_v1, load_canonical_json_v1
from tests.test_report_adaptive_sections import run_adaptive

V2 = 'report-section-writer.adaptive.v2'
GET = '/api/v1/research/conversations/{conversation_id}'


@pytest.fixture
def saved(tmp_path):
    from stock_mates.research import report_planner_led_receipt as receipts
    receipts._VERIFIED_FILES.clear()
    receipt, _, directory = run_adaptive(tmp_path)
    path = next(directory.glob('*.json'))
    return receipt, directory, path, receipt.record['saved_report']['conversation_id']


def _bump_repair_policy(monkeypatch):
    """A report-policy version bump made after the receipt was sealed."""
    from stock_mates.research import report_pool_direct_writer as writer
    recorded = writer.ADAPTIVE_REPAIR_POLICIES[V2]
    monkeypatch.setitem(writer.ADAPTIVE_REPAIR_POLICIES, V2, recorded + '.later')
    return recorded


def _get(tmp_path, conversation):
    from stock_mates.workbench import lifecycle
    from stock_mates.workbench.app import create_app
    from tests.test_report_pool_direct_product import settings
    from tests.test_workbench_api import _endpoint
    deps = lifecycle.build_dependencies(settings(tmp_path, external_artifacts_root=tmp_path,
        report_receipt_directory='receipts'), replay_saved_receipts=True)
    try:
        app = create_app(deps, serve_spa=False, enabled_features=frozenset({'qa'}))
        return _endpoint(app, GET, 'GET')(conversation)
    finally:
        deps.shutdown()


def _refused(tmp_path, conversation):
    from stock_mates.workbench.errors import WorkbenchError
    with pytest.raises(WorkbenchError) as caught:
        _get(tmp_path, conversation)
    return caught.value.code, caught.value.status_code


def _reseal(path, edit):
    """Edit the saved (compact) record and reseal it, as a writer of the file could."""
    from stock_mates.research.report_planner_led_receipt import _seal_compact
    raw = load_canonical_json_v1(path.read_bytes())
    edit(raw['record'])
    raw['receipt_digest'] = _seal_compact(raw['record'])
    path.write_bytes(canonical_json_bytes_v1(raw))


def _cited_passage(record):
    from stock_mates.research.report_planner_led import expand_candidates
    alias = record['report']['claims'][0]['citation_ids'][0]
    rows = expand_candidates(record['package']['passages'])
    return rows, next(i for i, row in enumerate(rows) if row['id'] == alias)


def _edit_passage(field, value):
    def edit(record):
        from stock_mates.research.report_planner_led import factor_candidates
        rows, at = _cited_passage(record)
        rows[at][field] = value
        record['package']['passages'] = factor_candidates(rows)
    return edit


def _edit_observation(record):
    item = record['report']['financials']['evidence'][0]
    item['observation_digest'] = '0' * 64


def _edit_answer_excerpt(record):
    citation = next(c for c in record['saved_report']['root_answer']['citations']
                    if c['access_class'] == 'ranked_documents')
    citation['evidence']['excerpt'] += ' altered'


def test_reopen_reads_sources_once_per_receipt_bytes(saved, monkeypatch):
    from stock_mates.research import report_planner_led_receipt as receipts
    _, directory, path, conversation = saved
    reads = []
    real = receipts.ReceiptSourceStore.get
    monkeypatch.setattr(receipts.ReceiptSourceStore, 'get', lambda self, *a, **k: reads.append(1) or real(self, *a, **k))
    reader = receipts.PlannerReceiptReader(directory)
    first = reader(conversation)
    assert reads
    reads.clear()
    assert reader(conversation) == first and reads == []
    # Changed bytes are verified again.
    _reseal(path, lambda record: record['report'].update(answer_text=record['report']['answer_text'] + ' '))
    assert reader(conversation).record['report']['answer_text'].endswith(' ') and reads


def test_files_without_the_conversation_id_are_never_parsed(saved, monkeypatch):
    from stock_mates.research import report_planner_led_receipt as receipts
    _, directory, _, conversation = saved
    (directory / 'unparseable.json').write_text('{')
    parsed = []
    real = receipts.load_canonical_json_v1
    monkeypatch.setattr(receipts, 'load_canonical_json_v1', lambda raw: parsed.append(len(raw)) or real(raw))
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        assert receipts.PlannerReceiptReader(directory)(conversation) is not None
    assert 1 not in parsed
    # A malformed file that contains the ID is parsed; it cannot be attributed, so it is named and skipped as before.
    from stock_mates.research.report_source_first_runtime import ScopedReceiptFileWarning
    (directory / 'unparseable.json').write_text('{"conversation_id":"' + conversation + '"')
    with pytest.warns(ScopedReceiptFileWarning, match='scoped_receipt_file_invalid'):
        assert receipts.reopen_planner_receipt(directory, conversation) is not None


def _cli(path):
    from io import StringIO
    from stock_mates.workbench.cli import main
    out, err = StringIO(), StringIO()
    code = main(['verify-receipt', str(path)], out=out, err=err, compose=object(), reader=object(),
                settings=object(), env_file=object(), env_target=object(), checkout=lambda: None)
    return code, out.getvalue() + err.getvalue()


def test_verify_receipt_replays_a_fresh_receipt_in_full(saved, monkeypatch):
    from stock_mates.research import report_planner_led_receipt as receipts
    _, _, path, _ = saved
    calls = []
    real = receipts._verify_report_record
    monkeypatch.setattr(receipts, '_verify_report_record', lambda *a, **k: calls.append(1) or real(*a, **k))
    code, text = _cli(path)
    assert (code, len(calls)) == (0, 1) and 'full replay matches' in text


def test_verify_receipt_names_the_drifted_policy(saved, monkeypatch):
    _, _, path, _ = saved
    recorded = _bump_repair_policy(monkeypatch)
    code, text = _cli(path)
    assert code == 3 and f'repair_policy: {recorded} (now {recorded}.later)' in text


@pytest.mark.parametrize('fault', ['retired', 'tampered'])
def test_verify_receipt_refuses_retired_formats_and_broken_seals(saved, fault):
    _, _, path, _ = saved
    raw = load_canonical_json_v1(path.read_bytes())
    if fault == 'retired':
        raw['schema_version'] = 'report-planner-led-receipt.v2'
    else:
        raw['record']['report']['answer_text'] += ' altered'
    path.write_bytes(canonical_json_bytes_v1(raw))
    code, text = _cli(path)
    assert (code, 'retired format' in text) == ((3, True) if fault == 'retired' else (4, False))


def _synthetic():
    """A minimal record with one passage and one figure citation of each kind the report can carry."""
    from stock_mates.research.report_planner_led import factor_candidates
    row = {'id': 'P1', 'chunk_id': 'c1', 'body': 'Body.', 'context': 'Context.', 'snapshot_id': 's1', 'accession': 'a1'}
    figures = {
        'evidence': [{'citation_id': 'F1', 'observation_id': 'o1', 'observation_digest': 'd1'}],
        'key_metrics': [{'citation_id': 'F2', 'calculation_version': 'calc', 'calculation_id': 'k1', 'inputs': [
            {'observation_id': 'o1', 'observation_digest': 'd1'}, {'observation_id': 'o2', 'observation_digest': 'd2'}]}],
        'comparisons': [{'citation_id': 'F3', 'calculation_version': 'cmp', 'comparison_id': 'm1',
                         'current_observation_id': 'o1', 'prior_observation_id': 'o2'}],
        'segments': [{'citation_id': 'F4', 'record_id': 'r1'}],
        'picked': [{'citation_id': 'F5', 'record_id': 'r2'}],
    }
    financials = {'evidence': figures['evidence'], 'key_metrics': {'evidence': figures['key_metrics']},
                  'comparatives': {'evidence': []},
                  'annual': {'evidence': [], 'comparisons': {'evidence': figures['comparisons']}},
                  'segments': {'evidence': figures['segments']}, 'picked': {'evidence': figures['picked']}}
    items = [item for block in figures.values() for item in block]
    citations = [{'citation_id': 'P1', 'access_class': 'ranked_documents', 'evidence': {
        'component_id': 'c1', 'excerpt': 'Body.', 'context': 'Context.', 'snapshot_id': 's1', 'accession': 'a1'}}]
    citations += [{'citation_id': i['citation_id'], 'access_class': 'structured_observations',
                   'evidence': {k: v for k, v in i.items() if k != 'citation_id'}} for i in items]
    record = {'package': {'passages': factor_candidates([row])},
              'report': {'claims': [{'citation_ids': ['P1']}], 'limitations': ['A gap [P1].'], 'financials': financials},
              'financial_observations': [{'observation_id': 'o1', 'observation_digest': 'd1'},
                                         {'observation_id': 'o2', 'observation_digest': 'd2'}],
              'key_metric_observations': [],
              'segment_observations': {'segments': {'quarter': {'records': [{'record_id': 'r1'}]}},
                                       'picked': {'records': [{'record_id': 'r2'}]}},
              'saved_report': {'root_answer': {'citations': citations,
                                               'claims': [{'citation_ids': [c['citation_id']]} for c in citations]}}}
    sources = [{'chunks': [{'chunk_id': 'c1', 'snapshot_id': 's1', 'body': 'Body.', 'context': 'Context.'}]}]
    return record, sources


def _figure(record, citation_id):
    """The report evidence item and the saved answer's evidence for one figure citation, edited together."""
    blocks = record['report']['financials']
    pools = [blocks['evidence'], *(blocks[k]['evidence'] for k in ('key_metrics', 'segments', 'picked')),
             blocks['annual']['comparisons']['evidence']]
    item = next(i for pool in pools for i in pool if i['citation_id'] == citation_id)
    answer = next(c for c in record['saved_report']['root_answer']['citations'] if c['citation_id'] == citation_id)
    return item, answer['evidence']


def test_every_figure_kind_resolves_to_a_sealed_row():
    from stock_mates.research.report_planner_led_receipt import _resolve_citations
    _resolve_citations(*_synthetic())


@pytest.mark.parametrize('citation,field,value', [
    ('F1', 'observation_digest', 'other'), ('F1', 'observation_id', 'missing'),
    ('F3', 'prior_observation_id', 'missing'), ('F4', 'record_id', 'missing'), ('F5', 'record_id', 'missing')],
    ids=['observation_digest', 'observation_id', 'comparison_operand', 'segment_record', 'picked_record'])
def test_a_figure_whose_row_is_not_sealed_refuses_even_when_the_answer_agrees(citation, field, value):
    from stock_mates.research.report_planner_led_receipt import _resolve_citations
    record, sources = _synthetic()
    for target in _figure(record, citation):
        target[field] = value
    with pytest.raises((ValueError, KeyError)):
        _resolve_citations(record, sources)


def test_a_calculation_whose_input_row_is_not_sealed_refuses():
    from stock_mates.research.report_planner_led_receipt import _resolve_citations
    record, sources = _synthetic()
    for target in _figure(record, 'F2'):
        target['inputs'][1]['observation_digest'] = 'other'
    with pytest.raises(ValueError):
        _resolve_citations(record, sources)


def test_a_passage_citation_naming_another_accession_refuses():
    from stock_mates.research.report_planner_led_receipt import _resolve_citations
    record, sources = _synthetic()
    record['saved_report']['root_answer']['citations'][0]['evidence']['accession'] = 'a2'
    with pytest.raises(ValueError):
        _resolve_citations(record, sources)


def test_a_writer_model_with_no_current_profile_is_named_even_when_none_was_recorded(saved):
    from stock_mates.research import report_planner_led_receipt as receipts
    receipt, _, _, _ = saved
    record = deepcopy(receipt.sealed().record)
    record['writer_stage']['configuration']['writer']['model'] = 'retired-model'
    record['capacity'].pop('model_profile', None)
    assert ('capacity.model_profile', None, None) in receipts.policy_differences(record)


def _with_derived(record, inputs):
    """A derived figure (#1395) over ``inputs``, cited in the report and the saved answer."""
    item = {'citation_id': 'F6', 'calculation_version': 'report-derived-calculation.v1', 'calculation_id': 'x1',
            'inputs': inputs}
    record['report']['financials']['derived'] = {'evidence': [item]}
    record['saved_report']['root_answer']['citations'].append(
        {'citation_id': 'F6', 'access_class': 'structured_observations',
         'evidence': {k: v for k, v in item.items() if k != 'citation_id'}})
    return record


@pytest.mark.parametrize('inputs', [
    [{'observation_id': 'o1', 'observation_digest': 'd1'}, {'observation_id': 'o2', 'observation_digest': 'd2'}],
    [{'record_id': 'r1'}, {'record_id': 'r2'}]], ids=['observations', 'records'])
def test_a_derived_figure_resolves_to_sealed_observations_or_records(inputs):
    from stock_mates.research.report_planner_led_receipt import _resolve_citations
    record, sources = _synthetic()
    _resolve_citations(_with_derived(record, inputs), sources)


@pytest.mark.parametrize('inputs', [
    [{'observation_id': 'o1', 'observation_digest': 'other'}], [{'record_id': 'missing'}], [],
    [{'observation_id': 'o1', 'observation_digest': 'd1'}, {}], [{'record_id': 'r1'}, 'r2'],
    [{'observation_id': 'o1', 'observation_digest': 'd1', 'record_id': 'r1'}]],
    ids=['digest', 'record', 'no_inputs', 'unbound_input', 'non_dict_input', 'doubly_bound_input'])
def test_a_derived_figure_whose_input_is_not_sealed_refuses(inputs):
    from stock_mates.research.report_planner_led_receipt import _resolve_citations
    record, sources = _synthetic()
    with pytest.raises(ValueError):
        _resolve_citations(_with_derived(record, inputs), sources)


