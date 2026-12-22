"""The analysis stage in a real report run (#1490): additive, sealed, replayed, resolved on open, never refusing."""
import json

import pytest

from stock_mates.research.canonical import canonical_json_bytes_v1, load_canonical_json_v1
from tests.test_report_planner_led_runtime import AdaptiveClient, run_v2

FACTUAL = ('report', 'saved_report', 'writer_attempts', 'package', 'plan', 'planner_events', 'financial_observations')


def _timeless(value):
    """The record without wall-clock latency, which differs between any two runs."""
    if isinstance(value, dict):
        return {k: _timeless(v) for k, v in value.items() if k != 'latency_ms'}
    return [_timeless(v) for v in value] if isinstance(value, list) else value


def _item_reply(payload):
    """One valid item from the request itself: the first section's first claim and the first figure as premises,
    citing a passage that claim cites."""
    section = payload['sections'][0]['id']
    claim = next(c for c in payload['validated_claims'] if c['section_id'] == section)
    passage = next(i for i in claim['citation_ids'] if i.startswith('P'))
    figure = payload['figure_lines'][0]['ID']
    return json.dumps({'items': [{'section_id': section, 'basis': 'interpretation', 'claim_ids': [claim['ID']],
                                  'citation_ids': [passage, figure],
                                  'text': f'The filing frames the business around long customer agreements, '
                                          f'which may make reported revenue [{figure}] depend on renewal terms '
                                          f'[{passage}].'}]})


def _run(tmp_path, reply):
    client = AdaptiveClient()
    client.analysis_reply = reply
    receipt, client, directory = run_v2(tmp_path, client)
    return receipt, client, directory


def _verified(directory):
    from stock_mates.research import report_planner_led_receipt as receipts
    receipts._VERIFIED_FILES.clear()
    path = next(p for p in directory.glob('*.json'))
    return receipts.load_planner_receipt(path), receipts.open_planner_receipt(path), path


def test_kept_item_is_sealed_replayed_and_resolved_and_the_factual_record_is_identical(tmp_path):
    with_items, client, directory = _run(tmp_path / 'a', _item_reply)
    without, _, _ = _run(tmp_path / 'b', '{"items":[]}')
    block = with_items.record['analysis']
    assert block['outcome'] == 'items' and len(block['items']) == 1 and block['dropped'] == []
    assert set(block) == {'policy', 'outcome', 'reason', 'items', 'dropped', 'event'}  # no selection record
    assert all(_timeless(with_items.record[k]) == _timeless(without.record[k]) for k in FACTUAL)
    assert without.record['analysis']['reason'] == 'analysis_no_items'
    assert with_items.record['accounting']['calls'] == without.record['accounting']['calls']
    loaded, opened, _ = _verified(directory)
    assert loaded.record['analysis'] == block and opened.record['analysis']['items'] == block['items']
    assert len(client.analysis_calls) == 1
    journal = [json.loads(line) for line in next(directory.glob('*.writer.jsonl')).read_text().splitlines()]
    assert [(e['outcome'], e.get('step')) for e in journal[-2:]] == [('reserved', 'analysis'),
                                                                    ('returned_unvalidated', 'analysis')]


@pytest.mark.parametrize('reply,reason', [
    ('not json', 'analysis_schema_invalid'),
    (RuntimeError('provider detail'), 'analysis_unavailable'),
])
def test_a_failed_analysis_saves_the_report_factual_only(tmp_path, reply, reason):
    receipt, _, directory = _run(tmp_path, reply)
    block = receipt.record['analysis']
    assert (block['outcome'], block['reason'], block['items']) == ('none', reason, [])
    loaded, _, _ = _verified(directory)
    assert loaded.record['analysis'] == block


@pytest.mark.parametrize('attempts,usage,failure', [
    (1, {}, False),                                                              # returned, usage missing
    (2, {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120}, False),  # a hidden provider retry
    (None, {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120}, False),  # attempt count unknown
    (None, None, True),                                                          # a failure without usage
])
def test_an_analysis_call_with_unknown_usage_saves_the_report_at_its_worst_case_cost(tmp_path, attempts, usage,
                                                                                     failure):
    """Owner decision A (#1490): an analysis call whose usage is unknown never costs the report. It is recorded at its
    worst-case cost limit (its recorded request bound and completion cap), as Q&A does, and the report saves without
    analysis. Unknown usage is allowed in a report receipt only for this call."""
    client_reply = RuntimeError('provider detail') if failure else _item_reply
    from tests.test_report_planner_led_runtime import AdaptiveClient
    client = AdaptiveClient()
    client.analysis_reply = client_reply
    if not failure:
        client.analysis_attempts, client.analysis_usage = attempts, usage
    receipt, client, directory = run_v2(tmp_path / 'a', client)
    plain, _, _ = _run(tmp_path / 'b', '{"items":[]}')
    block, accounting = receipt.record['analysis'], receipt.record['accounting']
    assert (block['outcome'], block['items']) == ('none', [])
    assert block['reason'] == ('analysis_unavailable' if failure else 'analysis_response_invalid')
    assert all(_timeless(receipt.record[k]) == _timeless(plain.record[k]) for k in FACTUAL)
    if attempts is None and usage:  # known usage, unknown attempt count: counted once and recorded as unknown
        assert (accounting['unknown_attempt_count_records'], accounting['unknown_usage_attempts']) == (1, 0)
    else:
        assert accounting['unknown_usage_attempts'] >= 1
        assert accounting['unknown_cost_reservation_micro_usd'] > 0  # the worst case, never zero or unknown
    # The call is counted (the comparison run's own analysis call has known usage 100/20); at its worst case it costs
    # more, and with known usage but an unknown attempt count it costs the same.
    assert accounting['calls'] >= plain.record['accounting']['calls']  # a hidden retry counts both attempts
    reserved = accounting['unknown_cost_reservation_micro_usd'] > 0
    assert (accounting['cost_micro_usd'] > plain.record['accounting']['cost_micro_usd']) == reserved
    assert accounting['cost_micro_usd'] >= plain.record['accounting']['cost_micro_usd']
    loaded, opened, _ = _verified(directory)  # verifies in full and opens
    assert loaded.record['accounting'] == accounting and opened.record['analysis'] == block


def test_a_skipped_call_makes_no_request(tmp_path, monkeypatch):
    from stock_mates.research import report_analysis
    monkeypatch.setattr(report_analysis, 'analysis_byte_limit', lambda model: 10)
    receipt, client, directory = _run(tmp_path, _item_reply)
    assert receipt.record['analysis'] == {'policy': report_analysis.POLICY, 'outcome': 'none',
                                          'reason': 'analysis_request_too_large', 'items': [], 'dropped': []}
    assert client.analysis_calls == []
    assert all(json.loads(line).get('step') != 'analysis'
               for line in next(directory.glob('*.writer.jsonl')).read_text().splitlines())


def _reseal(path, edit):
    from stock_mates.research.report_planner_led_receipt import _seal_compact, _VERIFIED_FILES
    _VERIFIED_FILES.clear()
    raw = load_canonical_json_v1(path.read_bytes())
    edit(raw['record'])
    raw['receipt_digest'] = _seal_compact(raw['record'])
    path.write_bytes(canonical_json_bytes_v1(raw))


def test_an_edited_item_fails_replay_and_an_unresolvable_one_fails_open(tmp_path):
    from stock_mates.research import report_planner_led_receipt as receipts
    _, _, directory = _run(tmp_path, _item_reply)
    path = next(directory.glob('*.json'))

    def edit_text(record):
        record['analysis']['items'][0]['text'] += ' Also more.'
    _reseal(path, edit_text)
    receipts.open_planner_receipt(path)  # the citations still resolve: open has no replay
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        receipts.load_planner_receipt(path)

    def edit_citation(record):
        item = record['analysis']['items'][0]
        item['citations'] = {'F1': 'f' * 64}
    _reseal(path, edit_citation)
    with pytest.raises(ValueError):
        receipts.open_planner_receipt(path)


def test_a_block_carrying_a_selection_record_fails_replay(tmp_path):
    """Revision 3 removes the selector's sealed record: a block carrying one (an unmerged v3 receipt) refuses."""
    from stock_mates.research import report_planner_led_receipt as receipts
    _, _, directory = _run(tmp_path, _item_reply)
    path = next(directory.glob('*.json'))

    def add_selection(record):
        record['analysis']['selection'] = {'passages': 1}
    _reseal(path, add_selection)
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        receipts.load_planner_receipt(path)


@pytest.mark.parametrize('outcome', [None, 'reserved', 'not_an_outcome'])
def test_a_dispatched_call_without_its_counted_event_fails_replay(tmp_path, outcome):
    """A call that was not skipped always seals an event accounting counts, so its spend is counted: a block without
    one, or with an event of an uncounted outcome (accounting resealed to match), refuses."""
    from stock_mates.research import report_planner_led_receipt as receipts
    _, _, directory = _run(tmp_path, RuntimeError('provider detail'))
    path = next(directory.glob('*.json'))

    def drop_event(record):
        if outcome is None:
            del record['analysis']['event']
        else:
            record['analysis']['event']['outcome'] = outcome
        record['accounting'] = receipts.usage_accounting(
            [*record['planner_events'], *record['writer_attempts']],
            [*(record['retrieval']['embedding_accounting'] if record['retrieval'] is not None else ()),
             *record['plan']['retrieval']['embedding_accounting']],
            policy=record['llm_backend_policy'], embedding_policy=record['embedding_backend_policy'])
    _reseal(path, drop_event)
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        receipts.load_planner_receipt(path)


def test_the_report_view_carries_each_kept_item_under_its_section_with_resolved_markers(tmp_path):
    """#1490: the view's sections carry the kept items, each marker read as its record identity (a passage keeps its
    P#, an F# its figure's sealed citation id); every factual field is unchanged and a receipt without an analysis
    block gives the same view with no items."""
    import copy
    from types import SimpleNamespace
    from stock_mates.research.planner_led_report_view import planner_led_report_view
    with_items, _, directory = _run(tmp_path / 'a', _item_reply)
    without, _, _ = _run(tmp_path / 'b', '{"items":[]}')
    _, opened, _ = _verified(directory)
    view = planner_led_report_view(opened)
    item = with_items.record['analysis']['items'][0]
    section = next(s for s in view.sections if s.section_id == item['section_id'])
    figure = item['citations']['F1']
    assert [(a.display_text, a.basis, a.citation_ids) for a in section.analysis] == [
        (item['text'].replace('[F1]', f'[{figure}]'), 'interpretation', ('P1', figure))]
    assert all(s.analysis == () for s in view.sections if s is not section)

    def factual(v):
        dump = v.model_dump()
        for s in dump['sections']:
            s.pop('analysis')
        return dump
    plain = planner_led_report_view(without)
    assert factual(view) == factual(plain) and all(s.analysis == () for s in plain.sections)
    record = {k: v for k, v in with_items.record.items() if k != 'analysis'}
    assert planner_led_report_view(SimpleNamespace(record=record)) == plain  # an older receipt: no analysis key

    record = copy.deepcopy(with_items.record)
    figure = next(o.citation_ids[0] for o in view.outputs if o.section_id is None)
    record['analysis']['items'][0].update(text='The reported figures [F1] sit against renewal terms [P1].',
                                          citation_ids=['F1', 'P1'], citations={'F1': figure, 'P1': 'P1'})
    marked = planner_led_report_view(SimpleNamespace(record=record))
    analysed = next(s for s in marked.sections if s.analysis).analysis[0]
    assert analysed.display_text == f'The reported figures [{figure}] sit against renewal terms [P1].'
    assert analysed.citation_ids == (figure, 'P1')
