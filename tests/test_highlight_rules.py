"""Highlight display rules (STOCK_MATES_REPORT_HIGHLIGHT_RULES, on by default): display-only changes to the readable
view's financial highlights. Growth to one decimal marked calculated; free cash flow inputs at a precision that
reproduces the shown result; net cash hidden when its debt is the single long-term debt total; a segment's
non-revenue measure named as tagged."""
from __future__ import annotations

from types import SimpleNamespace as N

from stock_mates.workbench.cli.render import compact_value as v
from tests.synthetic_money import (
    AMT_1100_0,
    AMT_120_0,
    AMT_1_00,
    AMT_1_50,
    AMT_1_88,
    AMT_2_50,
    AMT_5_52,
    AMT_5_544,
    AMT_7_40,
    AMT_7_426,
    AMT_980_0,
)
from tests.test_cli_readable import _figure, _one_section_view


def _render(*figures, rules):
    from stock_mates.workbench.cli.readable import render_readable
    view, answer = _one_section_view([f[0] for f in figures], [f[1] for f in figures])
    return render_readable(view, answer, highlight_rules=rules)


def _growth(value, prior='3000000000', current='3191700000'):
    return _figure('g1', 'revenues_yoy', '2026-07-01', '2026-09-30',
                   f'Calculated year-over-year change in revenue (FY2026 Q3 filing): {value}%, from {prior} USD in the '
                   f'three months ended September 30, 2025 to {current} USD in the three months ended September 30, '
                   '2026.', calculation_version='x.v1', unit='percent', value=value, result=value,
                   inputs=[{'role': 'current', 'value': current}, {'role': 'prior', 'value': prior}])


def _fcf(ocf, capex):
    result = str(int(ocf) - int(capex))
    return _figure('f1', 'free_cash_flow', '2026-01-01', '2026-09-30',
                   'Calculated free cash flow (operating cash flow less payments for property, plant and equipment) '
                   f'for the nine months ended September 30, 2026 (FY2026 Q3 filing): {result} USD, from {ocf} USD '
                   f'less {capex} USD.', calculation_version='x.v1', value=result, result=result,
                   inputs=[{'role': 'operating_cash_flow', 'value': ocf},
                           {'role': 'capital_expenditures', 'value': capex}])


def _net(basis):
    detail = ('long-term debt total, including any current portion' if basis == 'total' else
              'current portion of long-term debt 250000000 USD plus noncurrent portion 1040000000 USD')
    return _figure('d1', 'net_cash_net_debt', None, '2026-09-30',
                   'Calculated net cash as of 2026-09-30 (FY2026 Q3 filing): 4610000000 USD, from cash and cash '
                   'equivalents 4450000000 USD plus current marketable securities 160000000 USD, less debt '
                   f'1290000000 USD ({detail}). Lease liabilities are not included.', calculation_version='x.v2',
                   basis=basis, value='4610000000')


def _segment(measure, label):
    return _figure(f's_{measure}', f'segment:{measure}:x:AcmeRetailMember', '2026-07-01', '2026-09-30',
                   f'Reported segment {measure.replace("_", " ")} ({label}), the Acme Retail segment, for the three '
                   'months ended September 30, 2026: 1610000000 USD.', measure=measure, concept_label=label,
                   member_label='Acme Retail')


def test_growth_shows_one_decimal_marked_calculated_only_with_the_rules():
    inputs = f'from {v("3000000000", "USD")} a year earlier to {v("3191700000", "USD")}'
    assert f'| 6.39% ({inputs}) |' in _render(_growth('6.39'), rules=False)
    assert f'| 6.4% (calculated {inputs}) |' in _render(_growth('6.39'), rules=True)
    assert '| 29.2% (calculated ' in _render(_growth('29.23'), rules=True)
    assert '| 6.0% (calculated ' in _render(_growth('6.00'), rules=True)  # never a whole percent
    assert '| 0.1% (calculated ' in _render(_growth('0.05'), rules=True)  # half up
    assert '| -0.2% (calculated ' in _render(_growth('-0.17', '28100000000', '28050000000'), rules=True)


def test_free_cash_flow_inputs_reproduce_the_shown_result_only_with_the_rules():
    # 7.43 less 5.54 is 1.89, not the shown 1.88: the rules print one more decimal.
    off = _render(_fcf('7426000000', '5544000000'), rules=False)
    assert f'| {v("1882000000", "USD")} (operating cash flow {v("7426000000", "USD")} less capital ' in off
    on = _render(_fcf('7426000000', '5544000000'), rules=True)
    assert f'| {AMT_1_88}B (operating cash flow {AMT_7_426}B less capital expenditures {AMT_5_544}B) |' in on
    # Already consistent at the result's own precision: two decimals of the result's scale.
    assert (f'| {AMT_1_88}B (operating cash flow {AMT_7_40}B less capital expenditures {AMT_5_52}B) |'
            in _render(_fcf('7400000000', '5520000000'), rules=True))
    # Inputs of another scale are written in the result's scale.
    assert (f'| {AMT_120_0}M (operating cash flow {AMT_1100_0}M less capital expenditures {AMT_980_0}M) |'
            in _render(_fcf('1100000000', '980000000'), rules=True))
    # A negative result keeps its sign.
    assert (f'| −{AMT_1_50}B (operating cash flow {AMT_1_00}B less capital expenditures {AMT_2_50}B) |'
            in _render(_fcf('1000000000', '2500000000'), rules=True))


def test_net_cash_on_the_long_term_debt_total_leaves_the_highlights_only_with_the_rules():
    from stock_mates.workbench.cli.readable import highlights
    for basis, shown in (('total', False), ('current_plus_noncurrent', True)):
        line, cite = _net(basis)
        assert [k for k, _ in highlights(N(outputs=[line]), N(citations=[cite]))] == ['net_cash_net_debt']
        chosen = highlights(N(outputs=[line]), N(citations=[cite]), rules=True)
        assert bool(chosen) is shown
    text = _render(_net('total'), _growth('6.39'), rules=True)
    assert '| Net cash |' not in text
    assert "_1 of the report's 2 verified figures" in text  # still counted; kept in the evidence view
    assert '| Net cash |' in _render(_net('total'), rules=False)
    assert '| Net cash |' in _render(_net('current_plus_noncurrent'), rules=True)


def test_a_segment_non_revenue_measure_is_named_as_tagged_only_with_the_rules():
    off = _render(_segment('operating_income', 'Operating income (loss)'), _segment('revenue', 'Revenue'), rules=False)
    assert '| Segment operating income (Operating income (loss)), the Acme Retail segment |' in off
    on = _render(_segment('operating_income', 'Operating income (loss)'), _segment('revenue', 'Revenue'), rules=True)
    assert '| Segment result tagged as operating income (loss), the Acme Retail segment |' in on
    assert '| Segment revenue (Revenue), the Acme Retail segment |' in on
    assert ('| Segment result tagged as gross profit, the Acme Retail segment |'
            in _render(_segment('gross_profit', 'Gross profit'), rules=True))


def test_the_rules_default_on_and_reach_open_through_the_receipt_reader(tmp_path, monkeypatch):
    from stock_mates.config import Settings
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    monkeypatch.delenv('STOCK_MATES_REPORT_HIGHLIGHT_RULES', raising=False)
    assert Settings(_env_file=None).report_highlight_rules is True
    monkeypatch.setenv('STOCK_MATES_REPORT_HIGHLIGHT_RULES', 'false')
    assert Settings(_env_file=None).report_highlight_rules is False
    assert PlannerReceiptReader(tmp_path).highlight_rules is False
    assert PlannerReceiptReader(tmp_path, highlight_rules=True).highlight_rules is True


def test_open_and_export_render_with_the_reader_rules(tmp_path):
    import io
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    from stock_mates.workbench import cli
    from stock_mates.workbench.cli.readable import render_readable
    from tests.test_cli_readable import _opened
    view, answer, directory, reference = _opened(tmp_path)
    calls = []
    import stock_mates.workbench.cli.readable as readable
    original = readable.render_readable

    def spy(*args, **kwargs):
        calls.append(kwargs.get('highlight_rules'))
        return original(*args, **kwargs)
    readable.render_readable = spy
    try:
        for rules in (False, True):
            out = io.StringIO()
            code = cli.main(['open', reference, '--format', 'markdown'],
                            reader=lambda: PlannerReceiptReader(directory, highlight_rules=rules),
                            out=out, err=io.StringIO(), stdin=io.StringIO(''))
            assert code == 0
            code = cli.main(['open', reference, '--format', 'markdown', '--out', str(tmp_path / f'b{rules}.md')],
                            reader=lambda: PlannerReceiptReader(directory, highlight_rules=rules),
                            out=io.StringIO(), err=io.StringIO(), stdin=io.StringIO(''))
            assert code == 0
    finally:
        readable.render_readable = original
    assert calls == [False, False, True, True]
    assert render_readable(view, answer) == render_readable(view, answer, highlight_rules=False)


def test_a_hidden_net_cash_row_frees_its_label_and_a_claim_citing_it_still_gets_a_source_entry():
    from stock_mates.workbench.cli.readable import render_readable
    net_line, net_cite = _net('total')
    growth_line, growth_cite = _growth('6.39')
    alias = N(citation_id='F7', access_class='structured_observations',
              evidence={'metric': 'net_cash_net_debt', 'calculation_id': 'd1'})
    claim = N(output_id='c1', section_id='s1', citation_ids=['F7'], kind='fact', temporal=None,
              display_text='The company held net cash at quarter end [F7].')
    view, answer = _one_section_view([net_line, growth_line, claim], [net_cite, growth_cite, alias])
    view.sections[0].output_ids = ['c1']
    text = render_readable(view, answer, highlight_rules=True)
    assert '| Revenue growth, year over year | Quarter (3 months) | 1 Jul 2026 – 30 Sep 2026 | 6.4% ' in text
    assert '[F1](#f1) |' in text and '| Net cash |' not in text
    assert 'held net cash at quarter end [[F2](#f2)]' in text  # the next free label, not the hidden row's F1
    assert '<a id="f2"></a>**F2**' in text and 'Calculated net cash as of 2026-09-30' in text
