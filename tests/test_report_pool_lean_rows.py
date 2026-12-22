"""report-pool-priority.v9 (#1219): lean writer rows and a pool budget counted on writer-visible bytes.

Deterministic and zero-network: no provider, embedding or LLM call.
"""
from tests.plan_replies import as_context
import json

import pytest
from tests.section_writer import parse as section_parse, section

from tests.model_selection import pool_configuration
from tests.test_report_source_first import _filing, _v6_annual


def _passage(**changes):
    passage = {
        'id': 'P3', 'chunk_id': 'k' * 64, 'snapshot_id': 's' * 8, 'section_id': 'x' * 16,
        'snapshot_digest': 'd' * 64, 'role': 'unreviewed', 'body': 'Revenue rose 12% on demand.\n',
        'body_kind': 'narrative', 'form': '10-Q', 'accession': '0000999001-26-000009',
        'report_date': '2026-09-30', 'acceptance_time': '2026-11-01T21:00:00.000000Z',
        'heading_path': ['Part I', 'Item 2. Discussion'],
        'context': 'HEADING\tItem 2. Discussion\nHEADING\tSegment results\nTABLE_HEADER\tQuarter\nHEADING\tPart I',
        'topic_ranks': {}, 'topics': [], 'latest_for_topics': [], 'foundation': False, 'amendments': [],
        'structural_context': {'amendment_metadata': {}, 'missing_dependency_count': 0, 'omitted_header_count': 0,
                               'requires': [], 'table_intro': None},
    }
    passage.update(changes)
    return passage


def test_lean_writer_row_drops_exactly_the_listed_fields():
    from stock_mates.research.report_planner_led import writer_row
    assert writer_row(_passage()) == {
        'ID': 'P3', 'body': 'Revenue rose 12% on demand.\n', 'body_kind': 'narrative', 'form': '10-Q',
        'accession': '0000999001-26-000009', 'report_date': '2026-09-30',
        'acceptance_time': '2026-11-01T21:00:00.000000Z', 'heading_path': ['Part I', 'Item 2. Discussion'],
        # Only the HEADING lines that repeat the heading path go; other lines keep their order.
        'context': 'HEADING\tSegment results\nTABLE_HEADER\tQuarter'}


def test_lean_writer_row_keeps_non_default_hints_and_markers():
    from stock_mates.research.report_planner_led import writer_row
    row = writer_row(_passage(
        context='HEADING\tPart I', topic_ranks={'T1': 2}, topics=['T1'], latest_for_topics=['T1'], foundation=True,
        amendments=[{'original_snapshot_id': 's' * 8, 'amendment_snapshot_id': 'a' * 8,
                     'amendment_accession': '0000999001-26-000010', 'changed_sections': ['Item 2']}],
        structural_context={'amendment_metadata': {}, 'missing_dependency_count': 1, 'omitted_header_count': 0,
                            'requires': ['P2'], 'table_intro': 'adjacency_structural'}))
    assert 'context' not in row
    assert row['topic_ranks'] == {'T1': 2} and row['topics'] == ['T1'] and row['latest_for_topics'] == ['T1']
    assert row['foundation'] is True
    assert row['amendments'] == [{'amendment_accession': '0000999001-26-000010', 'changed_sections': ['Item 2']}]
    assert row['structural_context'] == {'missing_dependency_count': 1, 'requires': ['P2'],
                                         'table_intro': 'adjacency_structural'}
    assert not {'chunk_id', 'snapshot_id', 'section_id', 'snapshot_digest', 'role'} & set(row)


def _sources():
    return (_v6_annual(_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Enterprise software contracts.</p>'
        '<h2>Item 7. Discussion</h2><p>Revenue grew 12% as demand held.</p>'
        '<h2>Item 7A. Market risk</h2><p>Rates moved 25 basis points.</p>')),)


def _package(byte_limit=None, sources=None):
    from stock_mates.research.report_planner_led import (
        POOL_PRIORITY_POLICY, build_candidate_pool)
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_pool_direct_writer import pool_package
    from tests.plan_replies import plan_record
    from tests.test_report_planner_led import request
    sources = sources or _sources()
    brief = plan_record()
    chunks = sources[0].chunks
    pool = build_candidate_pool(sources=sources, cutoff=request().requested_at,
                                rankings={'T1': [c.chunk_id for c in chunks]},
                                priority_policy=POOL_PRIORITY_POLICY,
                                byte_limit=655360 if byte_limit is None else byte_limit)
    return brief, pool, pool_package(pool=pool,plan=brief, structure=packing_structure(sources))


def _sent_pool_bytes(raw, package):
    """The bytes the passages array takes inside the raw writer request."""
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_pool_direct_writer import visible_pool
    occurrences = canonical_json_bytes_v1(visible_pool(package)['passages']['occurrences'])
    sent = canonical_json_bytes_v1(occurrences.decode())[1:-1]
    assert raw.count(sent) == 1
    return len(sent)


def test_pool_budget_counts_the_bytes_sent_to_the_writer():
    from stock_mates.research.report_pool_direct_writer import pool_writer_request
    brief, pool, package = _package()
    assert len(pool['expanded']) == 3 and not pool['omitted']
    _, _, raw = pool_writer_request(**section(),context=as_context(brief,package), package=package, configuration=pool_configuration())
    assert pool['visible_bytes'] == _sent_pool_bytes(raw, package)


def test_pool_budget_omits_a_row_one_byte_short():
    _, full, _ = _package()
    brief, pool, package = _package(byte_limit=full['visible_bytes'] - 1)
    assert len(pool['expanded']) < len(full['expanded']) and pool['omitted']
    assert pool['visible_bytes'] <= full['visible_bytes'] - 1
    assert 'candidate_pool_truncated' in pool['limitations']


def test_admission_bound_covers_set_dependent_hints():
    from stock_mates.research.report_planner_led import (
        POOL_PRIORITY_POLICY, bound_candidate_rows, writer_row_bound_bytes)
    rows = [{'chunk_id': k * 64, 'body': k * 300, 'context': 'HEADING\tPart I', 'snapshot_id': k * 8,
             'snapshot_digest': k * 64, 'body_kind': 'narrative', 'amendments': [], 'section_id': k * 16,
             'heading_path': ['Part I'], 'form': '10-K', 'accession': k * 20, 'report_date': '2025-12-31',
             'acceptance_time': '2026-02-13T00:00:00.000000Z', 'topic_ranks': {'T1': i, 'T2': i},
             'foundation': True} for i, k in enumerate('abc', 1)]
    # Row a depends on b and on a chunk outside the pool; only one row is latest per topic.
    structure = {rows[0]['chunk_id']: {'requires': [rows[1]['chunk_id'], 'z' * 64], 'table_intro': None,
                                       'omitted_header_count': 0, 'amendment_metadata': {}}}
    pool = bound_candidate_rows(rows, byte_limit=655360, priority_policy=POOL_PRIORITY_POLICY, must_keep={},
                                structure=structure, debt_rows=frozenset())
    assert len(pool['expanded']) == 3
    assert pool['visible_bytes'] <= sum(writer_row_bound_bytes(r, structure, len(rows)) for r in rows) + 1


def test_each_visible_row_opens_with_its_own_citation_id():
    from stock_mates.research.canonical import canonical_json_bytes_v1
    from stock_mates.research.report_pool_direct_writer import pool_writer_request
    brief, pool, package = _package()
    messages, _, _ = pool_writer_request(**section(),context=as_context(brief,package), package=package, configuration=pool_configuration())
    content = messages[-1].content
    sent = json.loads(content)['evidence_package']['passages']['occurrences']
    assert len(sent) == 3 and all(next(iter(row)) == 'ID' for row in sent)
    for row in sent:
        encoded = canonical_json_bytes_v1(row).decode()
        assert encoded.startswith('{"ID":"' + row['ID'] + '",') and encoded in content
        # The row's own alias is the nearest alias label before its body.
        before_body = content[:content.index(encoded) + encoded.index('"body":')]
        assert before_body.rindex('"ID":"') == before_body.rindex('"ID":"' + row['ID'] + '"')
    assert [row['ID'] for row in sent] == ['P1', 'P2', 'P3'] and not any('id' in row for row in sent)


def test_writer_sees_the_stored_body_byte_for_byte():
    from stock_mates.research.report_planner_led import expand_candidates
    from stock_mates.research.report_pool_direct_writer import pool_writer_request
    brief, pool, package = _package()
    messages, _, _ = pool_writer_request(**section(),context=as_context(brief,package), package=package, configuration=pool_configuration())
    sent = json.loads(messages[-1].content)['evidence_package']['passages']['occurrences']
    stored = expand_candidates(package['passages'])
    chunks = {c.chunk_id: c.body for c in _sources()[0].chunks}
    assert [r['body'] for r in sent] == [r['body'] for r in stored] == [chunks[r['chunk_id']] for r in stored]
    # The stored package keeps every field and the full context the checks read.
    assert all(r['role'] == 'unreviewed' and 'snapshot_digest' in r and r['context'] for r in stored)


def test_numeric_check_still_reads_the_stored_context():
    """Regression guard: a number found only in a HEADING line the lean row drops still passes the writer's numeric
    check, because the check reads the stored passage (body and full context)."""
    from stock_mates.research.report_planner_led import expand_candidates, writer_row
    from stock_mates.research.report_claim_checks import numeric_violations_v8
    from tests.test_report_planner_led_writer import output
    sources = (_v6_annual(_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><h3>Operations in 14 regions</h3><p>Demand held across the regions.</p>')),)
    brief, _, package = _package(sources=sources)
    stored = next(r for r in expand_candidates(package['passages']) if 'Operations in 14 regions' in r['heading_path'])
    assert 'HEADING\tOperations in 14 regions' in stored['context'] and '14' not in stored['body']
    assert 'context' not in writer_row(stored)
    claim = f"Demand held across 14 regions. [{stored['id']}]"
    assert numeric_violations_v8(claim, stored['body'])  # without the stored context the number is unsupported
    parsed = section_parse(output(claim).replace('"P1"', f'"{stored["id"]}"'), context=as_context(brief,package), package=package)
    assert parsed['claims'][0]['citation_ids'] == [stored['id']]


def test_pool_priority_is_v9_only():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICIES, POOL_PRIORITY_POLICY
    from stock_mates.research.report_coverage import POOL_POLICY
    from stock_mates.research.report_planner_led_runtime import ADAPTIVE_POOL_PRIORITY_POLICIES
    assert POOL_PRIORITY_POLICY == 'report-pool-priority.v16'
    assert POOL_PRIORITY_POLICIES == {POOL_PRIORITY_POLICY} and POOL_POLICY == POOL_PRIORITY_POLICY
    assert set(ADAPTIVE_POOL_PRIORITY_POLICIES.values()) == {POOL_PRIORITY_POLICY}


def test_v9_pool_requires_its_structure():
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, bound_candidate_rows
    with pytest.raises(ValueError, match='candidate_pool_structure_invalid'):
        bound_candidate_rows([], byte_limit=655360, priority_policy=POOL_PRIORITY_POLICY, must_keep={})


def test_package_refuses_a_pool_whose_visible_count_drifted():
    from stock_mates.research.report_planner_led_packing import packing_structure
    from stock_mates.research.report_pool_direct_writer import pool_package
    brief, pool, _ = _package()
    with pytest.raises(ValueError, match='candidate_pool_limit_invalid'):
        pool_package(pool={**pool, 'visible_bytes': pool['visible_bytes'] - 1}, plan=brief,
                     structure=packing_structure(_sources()))


def test_haiku_ceiling_is_the_lean_pool_measurement():
    from stock_mates.llm.model_profiles import profile
    haiku = profile('claude-haiku-5-5')
    assert str(haiku.tokens_per_byte_ceiling) == '0.36'
    assert haiku.pool_byte_budget == 205555  # floor(74,000 / 0.36 tokens per writer-visible byte)


def test_a_v8_receipt_is_retired(tmp_path):
    from stock_mates.research.report_planner_led_receipt import (
        RetiredReceiptError, seal_record, verify_planner_receipt)
    from tests.test_report_planner_led_runtime import run_v2
    receipt = run_v2(tmp_path)[0]
    assert receipt.record['pool_priority_policy'] == 'report-pool-priority.v16'
    assert 'visible_bytes' in receipt.record['pool']
    assert verify_planner_receipt(receipt) == receipt
    record = {**receipt.record, 'pool_priority_policy': 'report-pool-priority.v8'}
    with pytest.raises(RetiredReceiptError, match='planner_receipt_retired'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))


@pytest.mark.parametrize('model', ['gpt', 'haiku'])
@pytest.mark.parametrize('paragraphs', [60, 190])
def test_forecast_bounds_the_built_writer_request(model, paragraphs):
    """The forecast stays an upper bound on a trimmed and an untrimmed v9 pool, under both report profiles."""
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    from stock_mates.research.report_planner_led_packing import packing_structure
    from tests.test_report_model_profile import _haiku, _options
    configuration = _haiku() if model == 'haiku' else pool_configuration()
    options = _options(paragraphs, configuration)
    forecast, capacity = writer.pool_capacity_forecast(capacity_policy=writer.capacity_policy_for(configuration),
                                                       **options)
    pool = build_candidate_pool(sources=options['sources'], cutoff=options['cutoff'], rankings={},
                                byte_limit=capacity['pool_byte_limit'], priority_policy=POOL_PRIORITY_POLICY,
                                report_scope_policy=options['report_scope_policy'])
    assert pool['visible_bytes'] <= capacity['pool_byte_limit']
    brief = {'topics': [{'id': f'T{i}'} for i in range(1, 9)]}
    package = writer.pool_package(pool=pool,plan=brief, structure=packing_structure(options['sources']))
    _, _, raw = writer.pool_writer_request(**section(),context=as_context(brief,package), package=package, configuration=configuration,
                                           repair_code=max(writer.REPAIR_CODES, key=len), admit=False)
    assert len(raw) <= forecast
    sent = writer.visible_pool(package)['passages']['occurrences']
    # The fixture's rows are foundation rows split across chunks, so the lean rows carry the fields the forecast's
    # worst-case rows must reserve: foundation true and, once trimmed, missing dependencies.
    assert all(r.get('foundation') is True for r in sent)
    if pool['omitted']:
        assert any(r.get('structural_context', {}).get('missing_dependency_count') for r in sent)

