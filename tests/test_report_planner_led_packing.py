"""Synthetic support-presence checks, not semantic report coverage."""
from tests.test_report_source_first import _filing, _v6_annual


def sources():
    return (_v6_annual(_filing('10-K', '0000999001-26-000001', 1,
        '<h2>Item 1. Business</h2><p>Amounts in thousands in the following table.</p>'
        '<table><tr><th>Region</th><th>Share</th></tr><tr><td>North</td><td>38%</td></tr></table>'
        '<p>Later table introduction.</p><table><tr><th>Type</th></tr><tr><td>Other</td></tr></table>')) ,)


def test_structural_table_introductions_use_blocks_not_chunk_order():
    from stock_mates.research.report_planner_led_packing import packing_structure
    s = sources()
    structure = packing_structure(s)
    tables = [c for c in s[0].chunks if c.body_kind == 'table']
    assert len(tables) == 2
    by_id = {c.chunk_id: c for c in s[0].chunks}
    for table, text in zip(tables, ('Amounts in thousands', 'Later table introduction')):
        intro = structure[table.chunk_id]['requires']
        assert intro and any(text in by_id[c].body for c in intro)
    assert structure[tables[0].chunk_id]['table_intro'] == 'explicit_reference'
