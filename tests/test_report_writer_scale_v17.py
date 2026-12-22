"""#1567: the writer keeps the filing's scale word. A pool row carries ``scale``, the filing's own money-scale caption
for the passage (from its section heading, its own text, or the Item's title-line declaration), and a hidden
``scale_source`` whose text is sealed in the factored pool; checklist v17 tells the writer to write a prose amount
from such a passage with that scale word, digits unchanged. Synthetic names and numbers only."""
from types import SimpleNamespace

import pytest

from tests.synthetic_money import (
    AMT_100,
    AMT_111_222,
    AMT_1_234,
    AMT_2_10,
    AMT_2_468,
    AMT_3_210,
    AMT_450,
    AMT_4_321,
    AMT_5,
    AMT_56,
    AMT_6_543,
    AMT_9_876,
)
_PART = 'PART II'
_ITEM7 = 'Item 7. Management Discussion and Analysis'


def _doc(sections, chunks):
    """sections: [(heading_path, [(body, context, kind, heading_paths)])] in document order."""
    secs, out = [], []
    for s, (path, bodies) in enumerate(sections):
        sid = f's{s}'
        secs.append(SimpleNamespace(section_id=sid, heading_path=tuple(path), ordinal=s))
        for n, (body, context, kind, paths) in enumerate(bodies):
            out.append(SimpleNamespace(chunk_id=f'{sid}c{n}', section_id=sid, chunk_ordinal=n, body=body,
                                       context=context, body_kind=kind, heading_paths=paths,
                                       snapshot_id='snap', snapshot_digest='d' * 64, body_source_spans=()))
    metadata = SimpleNamespace(form='10-K', accession='0000999001-26-000001', report_date='2026-06-30',
                               acceptance_time='2026-08-01T00:00:00Z')
    return SimpleNamespace(document=SimpleNamespace(sections=secs), metadata=metadata, chunks=out)


def _row(source, chunk_id):
    from stock_mates.research.report_planner_led import candidate_row
    chunk = next(c for c in source.chunks if c.chunk_id == chunk_id)
    return candidate_row(chunk, source, amendments=[], topic_ranks={}, foundation=False)


def _annual():
    return _doc([
        ([_PART], [('Item 5. Market for Equity\nMembers at year end (in thousands):\nTotal 1,234', '', 'narrative', None),
                   (f'{_ITEM7} (amounts in millions, except per share data)', '', 'narrative', None)]),
        ([_PART, 'OVERVIEW'], [(f'Net sales were {AMT_1_234}, up 5%. Earnings were {AMT_2_10} per share.', '', 'narrative', None)]),
        ([_PART, 'Item 8. Financial Statements'], [('Statement title', '', 'narrative', None)]),
        ([_PART, 'Item 8. Financial Statements', 'BALANCE SHEETS', '(in thousands)'],
         [('Cash\t$\t1,234', '', 'table', None)]),
        (['PART I'], [(f'Item 1A. Risk Factors\nCosts may rise by {AMT_5} a unit.', '', 'narrative', None)]),
    ], None)


def test_a_prose_row_carries_its_items_scale_caption_and_its_source():
    source = _annual()
    row = _row(source, 's1c0')
    assert row['scale'] == '(amounts in millions, except per share data)'
    assert row['scale_source']['chunk_id'] == 's0c1'


def test_b_a_table_under_a_scale_heading_carries_it_and_the_cell_rule_stays():
    from stock_mates.research import report_pool_direct_writer as writer
    row = _row(_annual(), 's3c0')
    assert row['scale'] == '(in thousands)'
    assert 'never write such a cell as an amount, with or without a scale word' in writer.NUMERIC_CHECKLIST


def test_c_no_false_scale():
    source = _annual()
    # A count caption ("Members ... (in thousands):" inside prose) is no money scale, and no caption crosses an Item.
    assert 'scale' not in _row(source, 's4c0')
    assert 'scale' not in _row(source, 's0c0')
    # A section with no caption anywhere in its Item.
    plain = _doc([([_PART, 'Item 7. MD&A'], [(f'Revenue was {AMT_1_234}.', '', 'narrative', None)])], None)
    assert 'scale' not in _row(plain, 's0c0') and 'scale_source' not in _row(plain, 's0c0')


def test_c_a_packed_chunk_with_two_scales_gets_none_and_one_scale_gets_it():
    two = _doc([([_PART, _ITEM7], [(f'Sub A (in millions)\nRevenue {AMT_1_234}\nSub B (in thousands)\nCosts {AMT_56}', '',
                                    'narrative', ((_PART, _ITEM7, 'A'), (_PART, _ITEM7, 'B')))])], None)
    assert 'scale' not in _row(two, 's0c0')
    one = _doc([([_PART, _ITEM7], [(f'Sub A\n(in millions)\nRevenue {AMT_1_234}\nSub B\nCosts {AMT_56}', '', 'narrative',
                                    ((_PART, _ITEM7, 'A'), (_PART, _ITEM7, 'B')))])], None)
    assert _row(one, 's0c0')['scale'] == '(in millions)'


def test_d_the_v17_checklist_states_the_prose_rule_and_keeps_v16():
    from stock_mates.research import report_pool_direct_writer as writer
    assert writer.WRITER_SPECIFICS_POLICY == 'report-writer-specifics.v17'
    checklist = writer.NUMERIC_CHECKLIST
    assert "A passage's scale is the filing's statement of the unit of its amounts" in checklist
    assert f'put that scale word after its printed digits, such as {AMT_1_234} million' in checklist
    assert 'Never change the digits' in checklist
    # v16 sentences, word for word.
    assert ('When a passage states a scale for its table (in millions), a bare cell of that table, other than a '
            'per-share amount, has no form the check accepts: never write such a cell as an amount, with or without '
            'a scale word') in checklist
    assert "Always keep a per-share amount's $ and sign as printed, such as $(0.47)." in checklist
    assert 'per share, per unit' in checklist


def test_d_the_writer_reads_scale_but_not_its_source():
    from stock_mates.research.report_planner_led import writer_row
    row = {**_row(_annual(), 's1c0'), 'id': 'P1', 'topics': [], 'role': 'unreviewed', 'latest_for_topics': []}
    lean = writer_row(row)
    assert lean['scale'] == '(amounts in millions, except per share data)'
    assert 'scale_source' not in lean


@pytest.mark.parametrize('claim', [f'Net sales were {AMT_1_234} million.', f'Net sales were {AMT_1_234}.'])
def test_e_validation_is_unchanged(claim):
    from stock_mates.research.report_claim_checks import numeric_violations_v11
    assert numeric_violations_v11(claim, f'Net sales were {AMT_1_234}, up 5%.') == []


def _factored():
    from stock_mates.research.report_planner_led import factor_candidates
    row = {**_row(_annual(), 's1c0'), 'id': 'c1'}
    return factor_candidates([row])


def test_f_the_scale_source_is_sealed_in_the_factored_pool():
    from stock_mates.research.report_planner_led import expand_candidates
    factored = _factored()
    occurrence = factored['occurrences'][0]
    assert occurrence['scale'] in factored['bodies'][occurrence['scale_source']['ref']]
    assert expand_candidates(factored)[0]['scale'] == occurrence['scale']


@pytest.mark.parametrize('tamper', ['text', 'ref', 'source_text'])
def test_f_an_altered_scale_or_source_refuses(tamper):
    from stock_mates.research.report_planner_led import expand_candidates
    factored = _factored()
    occurrence = factored['occurrences'][0]
    if tamper == 'text':
        occurrence['scale'] = '(in billions)'
    elif tamper == 'ref':
        occurrence['scale_source'] = {**occurrence['scale_source'], 'ref': '0' * 64}
    else:
        ref = occurrence['scale_source']['ref']
        factored['bodies'][ref] = factored['bodies'][ref].replace('millions', 'billions')
    with pytest.raises(ValueError):
        expand_candidates(factored)


# (f) at the receipt level: open (and so verify-receipt) refuses a saved receipt whose cited passage's scale or scale
# source was altered, even when the file was resealed and the candidate digests recomputed, as a writer of the file
# could. The scale's source must resolve to a chunk (or its section's heading path) in the receipt's own sources/.

@pytest.fixture
def saved(tmp_path):
    from stock_mates.research import report_planner_led_receipt as receipts
    from tests.test_report_adaptive_sections import run_adaptive
    receipts._VERIFIED_FILES.clear()
    _, _, directory = run_adaptive(tmp_path)
    return next(directory.glob('*.json'))


def _with_scale(path, scale_of):
    """Reseal the receipt with ``scale_of(chunk_text, heading)`` -> (scale, source_chunk_id, source_text) on the first
    cited passage, digests recomputed."""
    from hashlib import sha256
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    from tests.test_report_receipt_open import _reseal

    def edit(record):
        from stock_mates.research.report_planner_led_receipt import source_store
        alias = record['report']['claims'][0]['citation_ids'][0]
        rows = expand_candidates(record['package']['passages'])
        row = next(r for r in rows if r['id'] == alias)
        store = source_store(path.parent)
        sources = [store.get(ref, [1 << 40]) for ref in record['source_refs']]
        chunk = next(c for s in sources for c in s['chunks'] if c['chunk_id'] == row['chunk_id'])
        section = next(x for s in sources for x in s['document']['sections'] if x['section_id'] == chunk['section_id'])
        scale, chunk_id, text = scale_of(f"{chunk['context']}\n{chunk['body']}", '\n'.join(section['heading_path']),
                                         chunk['chunk_id'])
        row.update(scale=scale, scale_source={'chunk_id': chunk_id, 'ref': sha256(text.encode()).hexdigest()},
                   scale_source_text=text)
        record['package']['passages'] = factor_candidates(rows)
    _reseal(path, edit)


def _opens(path):
    from stock_mates.research import report_planner_led_receipt as receipts
    receipts._VERIFIED_FILES.clear()
    try:
        receipts.open_planner_receipt(path)
    except ValueError:
        return False
    return True


def test_f_receipt_with_a_true_scale_source_opens(saved):
    _with_scale(saved, lambda text, heading, cid: (text[:12], cid, text))
    assert _opens(saved)


def test_f_receipt_with_a_heading_path_scale_source_opens(saved):
    _with_scale(saved, lambda text, heading, cid: (heading[:5], cid, heading))
    assert _opens(saved)


@pytest.mark.parametrize('tamper', [
    # scale text not in its (true) source
    lambda text, heading, cid: ('(in billions)', cid, text),
    # source text and ref invented together, holding the invented caption
    lambda text, heading, cid: ('(in billions)', cid, text + '\n(in billions)'),
    # a source chunk id that is not in the receipt's sources
    lambda text, heading, cid: (text[:12], 'no-such-chunk', text),
])
def test_f_receipt_with_an_altered_scale_refuses_open_and_verify(saved, tamper):
    from tests.test_report_receipt_open import _cli
    _with_scale(saved, tamper)
    assert not _opens(saved)
    code, message = _cli(saved)
    assert code == 4 and 'failed its open checks' in message


# Replay rebuilds the pool inputs, including each row's scale, from the receipt's sources: a fresh receipt whose pool
# holds a scale row replays in full.

# The fixture's annual scope admits Items 1 and 1A, so the caption sits on the Item 1 title line.
_CAPTIONED = ('<div>PART I</div><table><tr><td>Item 1.</td><td>BUSINESS (dollars in millions)</td></tr></table>'
              f'<p>Contract revenue was {AMT_1_234}, up 5%.</p>'
              '<table><tr><td>Item 1A.</td><td>RISK FACTORS</td></tr></table><p>Issuer supply risk.</p>'
              '<div>PART IV</div><table><tr><td>Item 15.</td><td>EXHIBITS</td></tr></table><p>Exhibit list.</p>')


def _captioned_annual():
    from tests.test_report_source_first import _filing
    return _filing('10-K', '0000999001-26-000001', 1, _CAPTIONED)


def test_replayed_pool_inputs_carry_the_same_scale():
    from stock_mates.research.report_planner_led import build_candidate_pool
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    from tests.test_report_planner_led import request
    annual = _captioned_annual()
    pool = build_candidate_pool(sources=(annual,), cutoff=request().requested_at, rankings={}, retain_inputs=True,
                                byte_limit=655360)
    assert any(r.get('scale') == '(dollars in millions)' for r in pool['inputs'])
    replayed, *_ = replay_pool_inputs((annual,), cutoff=request().requested_at, rankings={})
    assert sorted(replayed, key=lambda r: r['chunk_id']) == sorted(pool['inputs'], key=lambda r: r['chunk_id'])


def test_a_receipt_whose_pool_holds_a_scale_row_replays_in_full(tmp_path):
    from stock_mates.research import report_planner_led_receipt as receipts
    from tests.test_report_adaptive_sections import run_adaptive
    receipts._VERIFIED_FILES.clear()
    receipt, _, directory = run_adaptive(tmp_path, variant='report-section-writer.adaptive.v2',
                                         source=(_captioned_annual(),))
    rows = receipt.record['pool']['expanded']
    assert any(r.get('scale') == '(dollars in millions)' for r in rows)
    assert receipts.load_planner_receipt(next(directory.glob('*.json'))) == receipt


# Admission (PLAN #1567 §2.2 hard limit): `scale` never displaces a pool row. Admission and the recorded visible bytes
# count each lean row without its scale; the capacity forecast reserves the scale bytes of every eligible row instead,
# so the writer request stays within its forecast.

def _large(caption):
    from tests.test_report_source_first import _filing
    paragraphs = ''.join('<p>' + str(i) + ' ' + (f'Contract qualifier condition at {AMT_1_234}. ' * 100) + '</p>'
                         for i in range(190))
    return (_filing('10-K', '0000999001-26-000001', 1, f'<h2>Item 1. Business{caption}</h2>' + paragraphs),)


def _forecast_options(sources):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    from tests.model_selection import pool_configuration
    return dict(sources=sources, cutoff='2026-10-09T00:00:00.000000Z', configuration=pool_configuration(),
                numeric_policy='numeric-claim-policy.v11', status_policy='report-status-freshness.v1',
                report_scope_policy=notes_policy, writer_variant='report-section-writer.adaptive.v2',
                repair_policy=writer.NUMERIC_REPAIR_POLICY, specifics_policy=writer.WRITER_SPECIFICS_POLICY)


def _pool(sources, limit):
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY, build_candidate_pool
    from stock_mates.research.report_notes_scope import POLICY as notes_policy
    return build_candidate_pool(sources=sources, cutoff='2026-10-09T00:00:00.000000Z', rankings={},
                                report_scope_policy=notes_policy, byte_limit=limit, priority_policy=POOL_PRIORITY_POLICY)


def _no_scale(monkeypatch):
    from stock_mates.research import report_scale
    monkeypatch.setattr(report_scale, 'scale_fields', lambda chunk, source: {})


def test_scale_never_changes_admission(monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    sources = _large(' (dollars in millions)')
    _, capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY,
                                                **_forecast_options(sources))
    with_scale = _pool(sources, capacity['pool_byte_limit'])
    assert with_scale['omitted'] and all(r['scale'] == '(dollars in millions)' for r in with_scale['expanded'])
    _no_scale(monkeypatch)
    without = _pool(sources, capacity['pool_byte_limit'])
    assert [r['chunk_id'] for r in with_scale['expanded']] == [r['chunk_id'] for r in without['expanded']]
    assert with_scale['visible_bytes'] == without['visible_bytes']


def test_the_forecast_reserves_every_eligible_rows_scale_bytes(monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led import _sent_bytes, writer_row
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    sources = _large(' (dollars in millions)')
    options = _forecast_options(sources)
    forecast, capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, **options)
    *_, worst = replay_pool_inputs(sources, cutoff=options['cutoff'], rankings={},
                                   report_scope_policy=options['report_scope_policy'])
    lean = [{**r, 'id': 'P1', 'role': 'unreviewed', 'topics': [], 'latest_for_topics': []} for r in worst]
    reserve = sum(_sent_bytes(writer_row(r)) - _sent_bytes(writer_row({k: v for k, v in r.items() if k != 'scale'}))
                  for r in lean)
    assert reserve > 0
    _no_scale(monkeypatch)
    plain, plain_capacity = writer.pool_capacity_forecast(capacity_policy=writer.ADAPTIVE_CAPACITY_POLICY, **options)
    # The reserve is taken once: from the pool limit where the request limit binds, else added to the request bound.
    assert (forecast - plain) + (plain_capacity['pool_byte_limit'] - capacity['pool_byte_limit']) == reserve


def test_a_declaring_caption_is_shown_over_a_chart_label_of_the_same_scale():
    # One chunk holds the Item title's declaration and, later, a chart's stand-alone label with the same scale word:
    # the passage shows the declaration.
    source = _doc([
        ([_PART], [(f'{_ITEM7} (amounts in millions, except per share data)\nAverage Output Per Site\n'
                    '(Output In Millions)\nYear\t# of Sites\n2026\t40\t$\t123', '', 'narrative', None)]),
        ([_PART, 'OVERVIEW'], [(f'Net sales were {AMT_1_234}, up 5%.', '', 'narrative', None)]),
    ], None)
    assert _row(source, 's1c0')['scale'] == '(amounts in millions, except per share data)'


# S10 (Chen, 17 Dec): a caption that names one measure, such as a chart's "(Output In Millions)", labels that measure in
# its own chunk only. Outside that chunk the nearest general money declaration of the Item applies, and a passage's own
# heading or text still wins over the Item's. Item boundaries hold inside a chunk too.
_DECL = '(amounts in millions, except per share data)'


def _chart_item(chart_scale='Millions', declaration=_DECL, prose=f'Service fees were {AMT_4_321} and capital '
                f'expenditures were {AMT_3_210}.'):
    return _doc([
        ([_PART], [(f'Item 5. Market for Equity\nRepurchases (dollars in thousands, except per share data)\n'
                    f'Total\t$\t1,234\nItem 6. Reserved\n{_ITEM7} {declaration}'.rstrip(), '', 'narrative', None),
                   (f'Average Output Per Site\n(Output In {chart_scale})\nYear\t# of Sites\n2026\t40\t$\t123', '',
                    'table', None)]),
        ([_PART, 'OVERVIEW'], [(prose, '', 'narrative', None)]),
    ], None)


def test_s10_non_sales_amounts_after_a_sales_chart_label_get_the_items_declaration():
    row = _row(_chart_item(), 's1c0')
    assert row['scale'] == _DECL
    assert row['scale_source']['chunk_id'] == 's0c0'


def test_s10_a_chart_label_with_another_scale_word_never_scales_other_passages():
    # Chart in billions, Item in millions: other passages take millions, the chart's own chunk keeps its label.
    source = _chart_item(chart_scale='Billions')
    assert _row(source, 's1c0')['scale'] == _DECL
    assert _row(source, 's0c1')['scale'] == '(Output In Billions)'


def test_s10_a_local_declaration_still_wins_over_the_items():
    source = _doc([
        ([_PART], [(f'{_ITEM7} {_DECL}', '', 'narrative', None),
                   ('Average Output Per Site\n(Output In Millions)\n2026\t$\t123', '', 'table', None)]),
        ([_PART, 'LIQUIDITY', '(in thousands)'], [('Cash\t$\t1,234', '', 'table', None)]),
        ([_PART, 'CONTRACTUAL OBLIGATIONS'], [(f'Leases (dollars in thousands)\nTotal leases were {AMT_9_876}.', '',
                                               'narrative', None)]),
    ], None)
    assert _row(source, 's1c0')['scale'] == '(in thousands)'
    assert _row(source, 's2c0')['scale'] == '(dollars in thousands)'


def test_s10_the_per_share_exception_reaches_the_writer_with_the_declaration():
    row = _row(_chart_item(prose=f'Earnings were {AMT_2_10} per share; net income was {AMT_6_543}.'), 's1c0')
    assert row['scale'] == _DECL and 'except per share' in row['scale']


def test_s10_genuinely_unscaled_amounts_get_no_scale():
    # The Item declares nothing in general (its title has no caption; the earlier Item's caption is not its own): a
    # chart label of one measure does not stand in.
    source = _chart_item(declaration='')
    assert 'scale' not in _row(source, 's1c0')
    # The chart's own chunk keeps its label (a valid local declaration).
    assert _row(source, 's0c1')['scale'] == '(Output In Millions)'


def test_s10_a_general_caption_is_any_that_names_no_measure_before_its_scale():
    from stock_mates.research.report_scale import _CAPTION, _general
    general = ['(in millions)', '(In thousands, except share and per share data)', _DECL,
               '(Unaudited, in millions, except per share data)', '(unaudited; in thousands)',
               '(dollars in millions, except per share data)', '( amounts in millions)', '(in millions of dollars)']
    specific = ['(Output In Millions)', '(Revenue in billions)', '(Net sales in thousands, except per share data)']
    assert all(_general(_CAPTION.search(c)) for c in general)
    assert not any(_general(_CAPTION.search(c)) for c in specific)


# S11 (Chen, 17 Dec): a scale needs evidence that its caption applies. A passage takes the caption in its own section
# heading or its own text (a table's column-header caption counts); beyond that, only a caption on its Item's title
# line, as a line in an earlier chunk of the Item or as an ancestor heading. A table's caption, a financial statement's
# header and an Item's first chunk establish no wider scope, so an ambiguous scale stays unresolved.
_ITEM2 = 'Item 2. Management Discussion and Analysis'
_STATEMENTS = 'Item 1. Financial Statements'


def test_s11_a_tables_own_column_header_caption_wins_over_another_tables():
    # R050: a cash-flow table's own header row "(in thousands)\t2026\t2025" lost to an earlier results table's header.
    source = _doc([
        (['PART I', _ITEM2], [('Overview text.', '', 'narrative', None)]),
        (['PART I', _ITEM2, 'Results of Operations'],
         [('Nine Months Ended\n(in millions, except percentages)\t2026\t2025\t% Change\nRevenue\t$\t120\t$\t100\t20\t%',
           '', 'table', None)]),
        (['PART I', _ITEM2, 'Cash Flows'],
         [('Nine Months Ended\n(in thousands)\t2026\t2025\nOperating activities\t$\t(111,222)\t$\t(99,888)', '',
           'table', None)]),
    ], None)
    row = _row(source, 's2c0')
    assert row['scale'] == '(in thousands)' and row['scale_source']['chunk_id'] == 's2c0'


def test_s11_except_percentages_is_no_per_share_exception():
    from stock_mates.research.report_scale import _MONEY
    assert not _MONEY.search('(in thousands, except percentages)')
    assert all(_MONEY.search(c) for c in ('(in millions, except per share data)', '(in thousands, except par value)',
                                          '(in millions, except per-share amounts)', '(in thousands, except share)'))


def test_s11_a_results_tables_header_does_not_stand_in_for_the_items_declaration():
    # Class 1: the Item title declares nothing; a results table's column header scales only its own table.
    source = _doc([
        (['PART I', _ITEM2], [('Overview text.', '', 'narrative', None)]),
        (['PART I', _ITEM2, 'Results of Operations'],
         [('Three Months Ended\n(in thousands, except percentages)\t2026\t2025\t% Change\nRevenue\t$\t120\t$\t100'
           '\t20\t%', '', 'table', None)]),
        (['PART I', _ITEM2, 'Liquidity'], [(f'Cash used in operations was {AMT_111_222}.', '', 'narrative', None)]),
        (['PART I', _ITEM2, 'Contractual Obligations'], [('Leases\t$\t9,876', '', 'table', None)]),
    ], None)
    assert _row(source, 's1c0')['scale'] == '(in thousands, except percentages)'
    assert 'scale' not in _row(source, 's2c0') and 'scale' not in _row(source, 's3c0')


def test_s11_a_statements_header_does_not_scale_the_notes_or_mdna_content_after_it():
    # Class 2: a 10-Q statement header in an earlier chunk or section of Item 1 reaches no notes passage.
    source = _doc([
        (['PART I', _STATEMENTS, 'BALANCE SHEETS'],
         [('(amounts in millions, except per share data)\nCash\t$\t1,234', '', 'table', None)]),
        (['PART I', _STATEMENTS, 'STATEMENTS OF EQUITY'],
         [('(amounts in millions, except per share data; shares in actual amounts)\n\n9\n\nTable of Contents', '',
           'narrative', None)]),
        (['PART I', _STATEMENTS, 'Notes to Financial Statements'],
         [(f'Proposed tariffs would raise revenue by {AMT_450}.', '', 'narrative', None),
          ('Grant revenue\t$\t11\t$\t13', '', 'table', None)]),
    ], None)
    assert _row(source, 's0c0')['scale'] == '(amounts in millions, except per share data)'
    assert 'scale' not in _row(source, 's2c0') and 'scale' not in _row(source, 's2c1')


def test_s11_a_statement_caption_heading_scales_only_its_own_section():
    # Class 2, heading form: the extractor made a statement's caption a heading and nested later sections under it.
    caption = '(Unaudited, in millions, except per share data)'
    statement = ['UNITED STATES', _STATEMENTS, 'BALANCE SHEETS', caption]
    source = _doc([
        (statement, [('Cash\t$\t1,234', '', 'table', None)]),
        (statement + ['NOTES TO CONDENSED FINANCIAL STATEMENTS'], [(f'Revenue was {AMT_450}.', '', 'narrative', None)]),
        (statement + ['2. MANAGEMENT DISCUSSION AND ANALYSIS'], [(f'Net loss was {AMT_2_468}.', '', 'narrative', None)]),
    ], None)
    assert _row(source, 's0c0')['scale'] == caption
    assert 'scale' not in _row(source, 's1c0') and 'scale' not in _row(source, 's2c0')
    # Nor through the chunk's context, which repeats the heading path as HEADING lines.
    nested = statement + ['NOTES TO CONDENSED FINANCIAL STATEMENTS']
    context = '\n'.join(f'HEADING\t{h}' for h in reversed(nested))
    in_context = _doc([(statement, [('Cash\t$\t1,234', '', 'table', None)]),
                       (nested, [(f'Revenue was {AMT_450}.', context, 'narrative', None)])], None)
    assert 'scale' not in _row(in_context, 's1c0')


def test_s11_a_notes_lead_in_caption_does_not_scale_a_later_table():
    # Class 3: one note's "as follows (in millions, except per share data):" reaches no other table of the notes.
    source = _doc([
        (['PART II', 'Item 8. Financial Statements', 'NOTES'],
         [('15. Loss per Share\nBasic and diluted EPS were calculated as follows (in millions, except per share data):'
           '\n16. Geographic Information\nTotal revenue by geographic area was as follows (in millions):', '',
           'narrative', None),
          ('Years Ended\n2025\t2024\nGrant A\t$\t7\t$\t19', '', 'table', None)]),
    ], None)
    assert 'scale' not in _row(source, 's0c1')


def test_s11_an_item_title_declaration_still_reaches_its_item():
    # The Item's explicit declaration, as a title line in an earlier chunk or as an ancestor heading, still applies.
    as_line = _doc([
        ([_PART], [(f'Item 6. Reserved\n{_ITEM7} {_DECL}', '', 'narrative', None),
                   ('Average Output Per Site\n(Output In Millions)\n2026\t$\t123', '', 'table', None)]),
        ([_PART, 'LIQUIDITY'], [('Leases\t$\t9,876', '', 'table', None)]),
    ], None)
    assert _row(as_line, 's1c0')['scale'] == _DECL and _row(as_line, 's1c0')['scale_source']['chunk_id'] == 's0c0'
    as_heading = _doc([([_PART, f'{_ITEM7} {_DECL}', 'LIQUIDITY'], [('Leases\t$\t9,876', '', 'table', None)])], None)
    assert _row(as_heading, 's0c0')['scale'] == _DECL
    # A caption in the Item's first chunk that is not on its title line establishes nothing.
    first_chunk = _doc([
        ([_PART, _ITEM7], [(f'Overview\n(in millions)', '', 'narrative', None)]),
        ([_PART, _ITEM7, 'LIQUIDITY'], [(f'Cash was {AMT_1_234}.', '', 'narrative', None)]),
    ], None)
    assert 'scale' not in _row(first_chunk, 's1c0')


def test_s11_a_passage_that_crosses_an_item_title_line_takes_no_scale():
    # R028/R014: an Item's title-line declaration in a chunk does not scale the earlier Item's text in that chunk.
    source = _doc([
        ([_PART], [(f'Item 5. Market for Equity\nThe graph assumes {AMT_100} invested.\nItem 6. Reserved\n{_ITEM7} {_DECL}',
                    '', 'narrative', None),
                   (f'Critical estimates text.\nItem 7A. Market Risk (amounts in millions)', '', 'narrative', None),
                   (f'22\n\nTable of Contents\n\n{_ITEM7} {_DECL}\nNet sales were {AMT_1_234}.', 'HEADING\tOther', 'narrative',
                    None)]),
    ], None)
    assert 'scale' not in _row(source, 's0c0') and 'scale' not in _row(source, 's0c1')
    # Page furniture before the title line is no earlier Item's text.
    assert _row(source, 's0c2')['scale'] == _DECL
