"""Receipt v2 (#1069): sources and root stored once by content hash beside the receipts."""
from hashlib import sha256
import json
import subprocess
import sys

import pytest

from stock_mates.research.canonical import canonical_json_bytes_v1, load_canonical_json_v1
from tests.test_report_adaptive_sections import run_adaptive


def _saved(directory):
    path = next(directory.glob('*.json'))
    return path, load_canonical_json_v1(path.read_bytes())


def _refs(raw):
    return [*raw['record']['source_refs'], raw['record']['root_ref']]


_CLOSURE_KEYS = ('receipt_policy', 'source_closure_bytes', 'largest_source_object_bytes')


def _retired_forms(receipt):
    """The retired saved formats, sources embedded (#1069) and receipt format v2, whose saved journey carried the
    turn-chain fields (#1349), plus the current format whose capacity predates the source-closure accounting (#1134),
    which opens under an older policy (#1390); each as an older install wrote it."""
    from stock_mates.research.canonical import canonical_json_digest_v1
    from stock_mates.research.report_planner_led_receipt import _seal_compact
    record = load_canonical_json_v1(canonical_json_bytes_v1(receipt.record))
    embedded = {'schema_version': 'report-planner-led-receipt.v1', 'record': record,
                'receipt_digest': canonical_json_digest_v1('report-planner-led-receipt.v1', record)}
    compact = load_canonical_json_v1(canonical_json_bytes_v1(receipt.sealed().record))
    for capacity in (compact['capacity'], compact['planner_events'][0]['capacity_admission']):
        for key in _CLOSURE_KEYS:
            del capacity[key]
    # The pre-closure capacity under the current format (v3), so the capacity rule itself refuses it.
    slim = {'schema_version': 'report-planner-led-receipt.v3', 'record': compact, 'receipt_digest': _seal_compact(compact)}
    current = load_canonical_json_v1(canonical_json_bytes_v1(receipt.sealed().record))
    v2 = {'schema_version': 'report-planner-led-receipt.v2', 'record': current,
          'receipt_digest': canonical_json_digest_v1('report-planner-led-receipt.v2', current)}
    return {'embedded': embedded, 'pre-closure': slim, 'v2': v2}


def test_saved_receipt_references_each_source_once_by_content_hash(tmp_path):
    receipt, _, directory = run_adaptive(tmp_path)
    path, raw = _saved(directory)
    assert raw['schema_version'] == 'report-planner-led-receipt.v3'
    record = raw['record']
    # #1349: the saved journey is the report alone; the turn-chain fields and the selector placeholder are gone.
    assert record['saved_report']['schema_version'] == 'research-journey.v2'
    assert not {'kind', 'legacy', 'dependencies', 'head_turn_id', 'turn_count'} & set(record['saved_report'])
    assert 'selector_request_bytes' not in record['capacity']
    assert not {'sources', 'root'} & set(record) and 'selected_binding' not in record['retrieval']
    assert record['retrieval']['selected_binding_digest'] == receipt.record['retrieval']['selected_binding']['binding_digest']
    store = directory / 'sources'
    assert sorted(p.name for p in store.iterdir()) == sorted(k + '.json' for k in _refs(raw))
    for key in _refs(raw):
        assert sha256((store / (key + '.json')).read_bytes()).hexdigest() == key
    assert record['source_refs'] == [sha256(canonical_json_bytes_v1(s)).hexdigest() for s in receipt.record['sources']]
    # The full record never reaches the saved file.
    full = canonical_json_bytes_v1({'schema_version': 'report-planner-led-receipt.v1',
                                    'record': receipt.record, 'receipt_digest': receipt.receipt_digest})
    assert path.stat().st_size < len(full)


def test_two_reports_share_one_file_per_content_hash(tmp_path):
    from tests.test_report_planner_led_runtime import copy_receipt
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    first, _, directory = run_adaptive(tmp_path / 'a')
    second, _, other = run_adaptive(tmp_path / 'b', day=11)
    before = {p.name: p.read_bytes() for p in (directory / 'sources').iterdir()}
    copy_receipt(next(other.glob('*.json')), directory / 'second.json')
    after = {p.name: p.read_bytes() for p in (directory / 'sources').iterdir()}
    raws = [load_canonical_json_v1(p.read_bytes()) for p in sorted(directory.glob('*.json'))]
    assert raws[0]['record']['source_refs'] == raws[1]['record']['source_refs']
    assert after.keys() == {k + '.json' for raw in raws for k in _refs(raw)}
    assert len(after) == len({k for raw in raws for k in _refs(raw)})
    assert all(after[name] == data for name, data in before.items())
    reader = PlannerReceiptReader(directory)
    for receipt in (first, second):
        ref = receipt.record['saved_report']['conversation_id']
        assert reader(ref).record == load_canonical_json_v1(canonical_json_bytes_v1(receipt.sealed().record))


def test_store_reuses_identical_bytes_and_refuses_conflicts(tmp_path):
    from stock_mates.research.report_planner_led_receipt import ReceiptSourceStore
    store = ReceiptSourceStore(tmp_path / 'sources')
    raw = canonical_json_bytes_v1({'value': 1}); key = sha256(raw).hexdigest()
    store.put(key, raw); store.put(key, raw)
    assert [p.name for p in (tmp_path / 'sources').iterdir()] == [key + '.json']
    with pytest.raises(ValueError, match='planner_receipt_source_invalid'):
        store.put(key, canonical_json_bytes_v1({'value': 2}))
    other = canonical_json_bytes_v1({'value': 3}); other_key = sha256(other).hexdigest()
    (tmp_path / 'sources' / (other_key + '.json')).write_bytes(b'{"value":4}')
    with pytest.raises(ValueError, match='planner_receipt_source_conflict'):
        store.put(other_key, other)
    assert (tmp_path / 'sources' / (other_key + '.json')).read_bytes() == b'{"value":4}'
    assert store.get(key) == {'value': 1}
    with pytest.raises(ValueError):
        store.get(other_key)


_FRESH = '''import ssl,socket,sqlite3,sys
def denied(*a,**k):raise AssertionError('source access forbidden')
socket.socket=socket.getaddrinfo=sqlite3.connect=sqlite3.dbapi2.connect=denied
from stock_mates.llm import LiteLLMClient
LiteLLMClient.complete=denied
from pathlib import Path
from stock_mates.research.report_planner_led_receipt import load_planner_receipt
from stock_mates.research.report_planner_led import expand_candidates
receipt=load_planner_receipt(Path(sys.argv[1]))
passages={p['id']:p for p in expand_candidates(receipt.record['package']['passages'])}
for claim in receipt.record['report']['claims']:
 for alias in claim['citation_ids']:assert passages[alias]['body']
print(receipt.record['saved_report']['conversation_id'])
'''


def test_fresh_process_reopens_with_network_databases_and_providers_denied(tmp_path):
    receipt, _, directory = run_adaptive(tmp_path)
    path, _ = _saved(directory)
    child = subprocess.run([sys.executable, '-B', '-c', _FRESH, str(path)], capture_output=True, text=True)
    assert child.returncode == 0, child.stderr[-2000:]
    assert child.stdout.strip() == receipt.record['saved_report']['conversation_id']


@pytest.mark.parametrize('fault', ['symlink', 'oversize', 'total'])
def test_symlinked_or_oversized_source_objects_fail_closed(tmp_path, monkeypatch, fault):
    from stock_mates.research import report_planner_led_receipt as receipts
    receipt, _, directory = run_adaptive(tmp_path)
    path, raw = _saved(directory)
    store = receipts.source_store(directory)
    if fault == 'symlink':
        target = directory / 'sources' / (raw['record']['source_refs'][0] + '.json')
        moved = tmp_path / 'moved.json'; target.rename(moved); target.symlink_to(moved)
        with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
            receipts.load_planner_receipt(path)
        return
    sizes = [(directory / 'sources' / (k + '.json')).stat().st_size for k in _refs(raw)]
    # One object over the per-object ceiling, or each within it but the closure over the same total.
    if fault == 'oversize':
        monkeypatch.setattr(receipts, 'MAX_RECEIPT_BYTES', max(sizes) - 1)
    else:
        monkeypatch.setattr(receipts, 'MAX_SOURCE_CLOSURE_BYTES', sum(sizes) - 1)
        assert max(sizes) <= receipts.MAX_RECEIPT_BYTES
    with pytest.raises(ValueError, match='planner_receipt_source_invalid'):
        receipts.expand_record(raw['record'], store)


def test_file_verification_memo_is_keyed_by_source_store(tmp_path):
    import shutil
    from stock_mates.research import report_planner_led_receipt as receipts
    receipt, _, directory = run_adaptive(tmp_path)
    path, _ = _saved(directory)
    receipts._VERIFIED_FILES.clear()
    receipts.open_planner_receipt(path)
    # The same receipt bytes beside a different (empty) store have not passed the open checks.
    other = tmp_path / 'other'; other.mkdir(); copy = other / path.name
    shutil.copyfile(path, copy)
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        receipts.open_planner_receipt(copy)


