"""The readable report view (#1378): display only, from the same verified (view, answer) as the evidence view.

Every claim's text, every figure, every cited source and every limitation must stay reachable: shown, or counted with
a pointer to the evidence view (`stockmates open --evidence`), which is the unchanged full Markdown.
"""
from __future__ import annotations

import re

from tests.test_cli import _cli_report, run_cli


def _opened(tmp_path):
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    from stock_mates.workbench.cli.render import load_report
    code, done, err, directory, engine, _, _ = _cli_report(tmp_path)
    engine.dispose()
    assert code == 0, err
    view, answer, _ = load_report(PlannerReceiptReader(directory), done['conversation_id'])
    return view, answer, directory, done['conversation_id']


def test_the_readable_view_keeps_every_claim_notice_source_question_and_limitation(tmp_path):
    from stock_mates.workbench.cli.readable import (
        NARRATIVE_SCOPE, _day, _single_stop, highlights, notice_sentences, reader_limitation, relabel,
        render_readable, split_notice,
    )
    from stock_mates.workbench.cli.render import compact_figure_text
    view, answer, _, _ = _opened(tmp_path)
    text = render_readable(view, answer)
    assert view.outputs and view.limitations and view.sections
    passages = {cid: cid for o in view.outputs for cid in o.citation_ids if re.fullmatch(r'P\d+', cid)}
    for output in (o for o in view.outputs if o.section_id is not None):
        writer, notice = split_notice(compact_figure_text(output.display_text))
        # The writer's text verbatim, less the period code adds before a notice after a stop and citations (#1458).
        assert relabel(_single_stop(writer), passages, link=True) in text, output.display_text
        for sentence in notice_sentences(notice):  # every code notice kept, once per section, accession-free
            match = re.match(r'Earliest cited filing: (\S+) \S+ accepted on (\d{4}-\d{2}-\d{2})\.$', sentence)
            if match:
                assert f'{match.group(1)} accepted {_day(match.group(2))}' in text, sentence
            else:
                assert re.sub(r' \d{10}-\d{2}-\d{6} accepted on (\d{4}-\d{2}-\d{2})',
                              lambda m: f' accepted {_day(m.group(1))}', sentence) in text, sentence
    for cid in passages:  # every cited passage has a source entry the claim links to
        assert f'<a id="{cid.lower()}"></a>**{cid}** ' in text and f'[[{cid}](#{cid.lower()})]' in text
    chosen = highlights(view, answer)
    keys = [key for key, _ in chosen]
    assert all(keys.count(key) <= 2 for key in keys) and len({o.output_id for _, o in chosen}) == len(chosen)
    for index, (_, output) in enumerate(chosen, 1):
        assert f'[F{index}](#f{index})' in text and f'<a id="f{index}"></a>**F{index}** ' in text
    if any(o.section_id is None for o in view.outputs):
        assert f'All {sum(1 for o in view.outputs if o.section_id is None)} are in the evidence view' in text
    assert not re.search(r'\[[0-9a-f]{64}\]', text)  # no technical IDs in the readable view
    for section in view.sections:
        for question in section.questions:
            if question.declared_status != 'answered':
                assert f'- {section.title}: {question.question}' in text
    body = text.split('## Limitations', 1)[1].split('## Original report request')[0]
    shown = [line[2:] for line in body.splitlines() if line.startswith('- ') and not line.endswith(':')]
    shown += [NARRATIVE_SCOPE + line[4:] for line in body.splitlines() if line.startswith('  - ')]
    more = int(re.search(r'(\d+) more limitations', body).group(1)) if 'more limitations' in body else 0
    assert 1 <= len(shown) <= 5 and set(shown) <= {reader_limitation(t) for t in view.limitations}  # less a code prefix
    assert len(shown) + more == len(set(view.limitations))  # nothing dropped: the rest is counted
    assert view.notice in text and '## Business snapshot' in text and '## Coverage' in text


def _figure_rows(*specs):
    """(view outputs, answer citations) of figure lines from (citation id, metric, start, end, calculated, text)."""
    from types import SimpleNamespace as N
    outputs, citations = [], []
    for cid, metric, start, end, calculated, text in specs:
        evidence = {'metric': metric, 'period_start': start, 'period_end': end}
        if calculated:
            evidence['calculation_version'] = 'x.v1'
        outputs.append(N(output_id=cid, section_id=None, citation_ids=[cid], kind='fact', temporal=None,
                         display_text=f'{text or "Reported figure: 1 USD."} [{cid}]'))
        citations.append(N(citation_id=cid, evidence=evidence, access_class='structured_observations'))
    return outputs, citations


Q = ('2026-07-01', '2026-09-30')
FY = ('2025-01-01', '2025-12-31')


def test_highlights_add_the_latest_full_year_line_and_every_reported_segment_and_area_metric():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import highlights
    cloud, retail, area = 'segment:revenue:x:Cloud', 'segment:operating_income:x:Retail', 'geography:revenue:country:US'
    outputs, citations = _figure_rows(
        # the segment and area lines come first in the report, to show the table's own order
        ('s_prior', cloud, '2025-07-01', '2025-09-30', False, ''),
        ('s_quarter', cloud, *Q, False, ''),
        ('s_year', cloud, *FY, False, ''),
        ('s_old_year', cloud, '2024-01-01', '2024-12-31', False, ''),
        ('g_quarter', area, *Q, False, ''),
        ('r_year', retail, *FY, False, ''),
        ('s_calculated', 'segment:margin:x:Cloud', *Q, True, ''),
        ('a_ytd', 'revenues', '2026-01-01', '2026-09-30', False, ''),
        ('b_quarter', 'revenues', *Q, False, ''),
        ('c_prior', 'revenues', '2025-07-01', '2025-09-30', False, ''),
        ('d_calculated', 'revenues', *Q, True, ''),
        ('e_year', 'revenues', *FY, False, ''),
        ('f_old_year', 'revenues', '2024-01-01', '2024-12-31', False, ''),
        ('n_year', 'net_income', *FY, False, ''),  # today's line is already the full year: one row
        ('o_quarter', 'free_cash_flow', *Q, True, ''),
        ('o_year', 'free_cash_flow', *FY, True, ''),  # a calculated full year is not added
        ('cash', 'cash_and_equivalents', None, '2026-09-30', False, ''),
        ('x', 'unlisted_metric', *Q, False, ''),
        ('p', 'picked:us-gaap:Thing', *FY, False, ''))
    chosen = highlights(N(outputs=outputs), N(citations=citations))
    assert [(key, o.output_id) for key, o in chosen] == [
        ('revenues', 'b_quarter'), ('revenues', 'e_year'), ('net_income', 'n_year'),
        ('free_cash_flow', 'o_quarter'), ('cash_and_equivalents', 'cash'),
        (cloud, 's_quarter'), (cloud, 's_year'), (area, 'g_quarter'), (retail, 'r_year')]


def test_segment_and_area_rows_are_named_by_the_figure_line_itself():
    from stock_mates.workbench.cli.readable import render_readable
    from stock_mates.workbench.cli.render import compact_value
    outputs, citations = _figure_rows(
        ('s1', 'segment:revenue:x:AcmeCloudMember', *Q, False,
         'Reported segment revenue (Revenue, net of interest expense), the Acme Cloud segment, for the three months '
         'ended September 30, 2026: 7364000000 USD.'),
        ('s2', 'segment:revenue:x:AcmeCloudMember', *FY, False,
         'Reported segment revenue (Revenue, net of interest expense), the Acme Cloud segment, for the fiscal year '
         'ended December 31, 2025 (annual report): 24100000000 USD.'),
        ('g1', 'geography:revenue:country:US', *Q, False,
         'Reported revenue by geographic area (Revenue), country code US, for the three months ended '
         'September 30, 2026: 5000000 USD.'))
    view, answer = _one_section_view(outputs, citations)
    text = render_readable(view, answer)
    name = 'Segment revenue (Revenue, net of interest expense), the Acme Cloud segment'
    assert f'| {name} | Quarter (3 months) | 1 Jul 2026 – 30 Sep 2026 | {compact_value("7364000000", "USD")} | [F1](#f1) |' in text
    assert f'| {name} | Full year (12 months) | 1 Jan 2025 – 31 Dec 2025 | {compact_value("24100000000", "USD")} | [F2](#f2) |' in text
    assert '| Revenue by geographic area (Revenue), country code US | Quarter (3 months) |' in text
    assert ("_3 of the report's 3 verified figures, chosen by a fixed rule (for each key metric, segment and geographic "
            'area: the latest-period figure and, when it is a different one, the latest full-year reported figure).') in text


def test_an_older_policy_report_keeps_its_note_in_the_readable_view(tmp_path):
    from stock_mates.workbench.cli.readable import render_readable
    from stock_mates.workbench.cli.render import OLDER_POLICY_NOTE
    view, answer, _, _ = _opened(tmp_path)
    text = render_readable(view, answer, policy_differences=[('numeric_policy', 'old.v1', 'new.v2')])
    assert OLDER_POLICY_NOTE in text and 'numeric policy: old.v1 (now new.v2)' in text


def test_open_renders_the_readable_view_by_default_and_the_unchanged_evidence_view_on_request(tmp_path):
    from stock_mates.workbench.cli.readable import render_readable
    from stock_mates.workbench.cli.render import render_markdown
    view, answer, directory, reference = _opened(tmp_path)
    code, out, err = run_cli(['open', reference, '--format', 'markdown'], directory=directory)
    assert code == 0, err
    assert out == render_readable(view, answer) + '\n'
    code, out, err = run_cli(['open', reference, '--format', 'markdown', '--evidence'], directory=directory)
    assert code == 0, err
    assert out == render_markdown(view, answer) + '\n'
    assert 'stockmates open --evidence' in render_readable(view, answer)


def test_the_readable_view_makes_no_model_or_network_call():
    """It imports only the CLI's display helpers: no LLM client, no retrieval, no storage."""
    import ast
    import inspect
    from stock_mates.workbench.cli import readable
    tree = ast.parse(inspect.getsource(readable))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {'__future__', 'datetime', 'decimal', 're', 'stock_mates.workbench.cli.render', 'stock_mates.research.report_view'}


def test_source_excerpts_are_verbatim_windows_at_the_cited_sentence():
    from stock_mates.workbench.cli.readable import EXCERPT_CHARS, _excerpt
    passage = ('Our operations face many risks described below. ' * 6
               + 'We generated more than 70% of total revenues from online advertising in 2025. Other text follows.')
    shown = _excerpt(passage, ['Revenue from online advertising was more than 70% in 2025.'])
    assert shown.startswith('… We generated more than 70%')
    assert shown.removeprefix('… ').removesuffix(' …') in ' '.join(passage.split())
    assert len(_excerpt('word ' * 200)) <= EXCERPT_CHARS + 2 and _excerpt('Short text.') == 'Short text.'


def test_coverage_status_lines_rank_after_real_caveats():
    from types import SimpleNamespace
    from stock_mates.workbench.cli.readable import _shown_limitations
    coverage = [f'Required coverage, Area {i}: 1 planned question, the writer declared it partial.' for i in range(6)]
    view = SimpleNamespace(conversation_id='c' * 64, evidence_cutoff='2026-01-01',
                           limitations=[*coverage, 'The candidate pool omitted passages at its byte limit.'])
    shown, more = _shown_limitations(view)
    assert shown[0] == 'The candidate pool omitted passages at its byte limit.' and more == 2


def test_a_pipe_in_a_figure_value_cannot_break_the_table_row(tmp_path):
    from stock_mates.workbench.cli.readable import highlights, render_readable
    view, answer, _, _ = _opened(tmp_path)
    figure = highlights(view, answer)[0][1]
    piped = figure.model_copy(update={'display_text': figure.display_text.replace(': ', ': A|B', 1)})
    view = view.model_copy(update={'outputs': [piped if o is figure else o for o in view.outputs]})
    rows = [line for line in render_readable(view, answer).splitlines() if 'A\\|B' in line]
    assert rows and rows[0].count(' | ') == 4


def test_filing_dates_and_source_headings_read_plainly():
    from stock_mates.workbench.cli.readable import _heading, filing_dates_line
    line = filing_dates_line(['Earliest cited filing: 10-Q 0000000001-26-000901 accepted on 2026-10-29.',
                              'Earliest cited filing: 10-K 0000000001-26-000902 accepted on 2026-02-05.',
                              'An uncited supplied 10-Q 0000000001-26-000903 accepted on 2026-07-23 is later than some '
                              'cited evidence.'])
    assert line == 'earliest cited filings: 10-Q accepted 29 Oct 2026; 10-K accepted 5 Feb 2026.'
    from stock_mates.workbench.cli.readable import claim_notes
    assert claim_notes('Earliest cited filing: 10-Q 0000000001-26-000904 accepted on 2026-04-30. An uncited supplied '
                       '10-Q 0000000001-26-000901 accepted on 2026-10-29 is later than some cited evidence. This filing '
                       'notice also applies to the next claim in this section.') == [
        'An uncited supplied 10-Q accepted 29 Oct 2026 is later than some cited evidence.']
    assert _heading('HEADING\tITEM 2. MANAGEMENT\u2019S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF '
                    'OPERATIONS') == 'Item 2. MD&A'
    assert _heading('HEADING\tITEM 1A. RISK FACTORS') == 'Item 1A. Risk factors'
    assert _heading('TABLE\t(Unaudited)') == '' and _heading('HEADING\tRevenue Backlog') == 'Revenue Backlog'


def test_a_shared_filing_notice_qualifies_every_claim_it_covers():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import shared_notes
    later = 'An uncited supplied 10-Q 0000000001-26-000903 accepted on 2026-07-23 is later than some cited evidence.'
    first = N(display_text='A. [P1] Earliest cited filing: 10-Q 0000000001-26-000904 accepted on 2026-04-30. '
                           f'{later} This filing notice also applies to the next 2 claims in this section.')
    rest = [N(display_text='B. [P2]'), N(display_text='C. [P3]'), N(display_text='D. [P4]')]
    note = ['An uncited supplied 10-Q accepted 23 Jul 2026 is later than some cited evidence.']
    assert shared_notes([first, *rest]) == [note, note, note, []]


def test_highlight_rows_name_net_debt_and_print_the_figure_own_dates():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import _period, render_readable
    assert _period({'period_start': '2025-09-28', 'period_end': '2026-09-26'}) == '28 Sep 2025 – 26 Sep 2026'
    assert _period({'period_end': '2026-09-30'}) == 'at 30 Sep 2026' and _period({}) == ''
    line = N(output_id='o1', section_id=None, citation_ids=['n1'], kind='fact', temporal=None,
             display_text='Calculated net debt as of 2026-09-30 (FY2026 Q3 filing): 500000000 USD, from cash and '
                          'cash equivalents 100000000 USD less debt 600000000 USD. [n1]')
    cite = N(citation_id='n1', access_class='structured_observations',
             evidence={'metric': 'net_cash_net_debt', 'period_end': '2026-09-30', 'value': '500000000', 'unit': 'USD'})
    view = N(outputs=[line], sections=[], obligations=[], limitations=['A limitation.'], conversation_id='c' * 64,
             evidence_cutoff='2026-11-22T19:40:36Z', notice='Not advice.', original_request='Explain.')
    text = render_readable(view, N(symbol='ZZZ', citations=[cite]))
    from stock_mates.workbench.cli.render import compact_value
    assert f'| Net debt | Point in time | at 30 Sep 2026 | {compact_value("500000000", "USD")} | [F1](#f1) |' in text
    assert f'less debt {compact_value("600000000", "USD")}' in text  # the source entry shows the full line


def test_figure_lines_with_no_key_metric_are_still_counted():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import render_readable
    line = N(output_id='o1', section_id=None, citation_ids=['x1'], kind='fact', temporal=None,
             display_text='Reported loans: 1000000000 USD. [x1]')
    cite = N(citation_id='x1', access_class='structured_observations', evidence={'metric': 'loans'})
    view = N(outputs=[line], sections=[], obligations=[], limitations=['A limitation.'], conversation_id='c' * 64,
             evidence_cutoff='2026-11-22T19:40:36Z', notice='Not advice.', original_request='Explain.')
    assert '_No figure matches a key metric; all 1 are in the evidence view._' in render_readable(
        view, N(symbol='ZZZ', citations=[cite]))


def test_period_type_comes_from_the_figure_own_dates_only():
    from stock_mates.workbench.cli.readable import _period_type
    assert _period_type({'period_end': '2026-09-30'}) == 'Point in time'
    assert _period_type({'period_start': '2026-07-01', 'period_end': '2026-09-30'}) == 'Quarter (3 months)'
    assert _period_type({'period_start': '2026-01-01', 'period_end': '2026-06-30'}) == 'Year to date (6 months)'
    assert _period_type({'period_start': '2026-01-01', 'period_end': '2026-09-30'}) == 'Year to date (9 months)'
    assert _period_type({'period_start': '2025-09-28', 'period_end': '2026-09-26'}) == 'Full year (12 months)'
    assert _period_type({'period_start': '2026-01-01', 'period_end': '2026-11-30'}) == 'Period (11 months)'
    assert _period_type({'period_start': '2024-01-01', 'period_end': '2026-09-30'}) == 'Period (33 months)'
    assert _period_type({}) == '' and _period_type({'period_start': 'x', 'period_end': 'y'}) == ''


def test_highlights_table_labels_quarter_year_to_date_and_point_in_time_rows():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import render_readable
    spans = {'revenues': ('2026-07-01', '2026-09-30'), 'net_income': ('2026-01-01', '2026-09-30'),
             'cash_and_equivalents': (None, '2026-09-30')}
    lines, cites = [], []
    for index, (metric, (start, end)) in enumerate(spans.items(), 1):
        lines.append(N(output_id=f'o{index}', section_id=None, citation_ids=[f'n{index}'], kind='fact', temporal=None,
                       display_text=f'Reported {metric}: 5000000 USD. [n{index}]'))
        cites.append(N(citation_id=f'n{index}', access_class='structured_observations',
                       evidence={'metric': metric, 'period_start': start, 'period_end': end}))
    view = N(outputs=lines, sections=[], obligations=[], limitations=['A limitation.'], conversation_id='c' * 64,
             evidence_cutoff='2026-11-22T19:40:36Z', notice='Not advice.', original_request='Explain.')
    text = render_readable(view, N(symbol='ZZZ', citations=cites))
    assert '| Metric | Type | Period | Value | Source |' in text
    assert '| Revenue | Quarter (3 months) | 1 Jul 2026 – 30 Sep 2026 |' in text
    assert '| Net income attributable to the company | Year to date (9 months) | 1 Jan 2026 – 30 Sep 2026 |' in text
    assert '| Cash and cash equivalents | Point in time | at 30 Sep 2026 |' in text


def _one_section_view(outputs, citations):
    from types import SimpleNamespace as N
    section = N(section_id='s1', title='Business', output_ids=[o.output_id for o in outputs if o.section_id], questions=[],
                analysis=())
    view = N(outputs=outputs, sections=[section], obligations=[], limitations=['A limitation.'],
             conversation_id='c' * 64, evidence_cutoff='2026-11-22T19:40:36Z', notice='Not advice.',
             original_request='Explain.')
    return view, N(symbol='ZZZ', citations=citations)


def test_a_note_after_a_figure_marker_never_leaks_its_digest():
    """#1458 item 6: a figure line with a note after its marker shows only the figure in the highlights table; the
    source entry keeps the note but not the digest."""
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import render_readable
    from stock_mates.workbench.cli.render import compact_value
    digest = 'a' * 64
    line = N(output_id='o1', section_id=None, citation_ids=[digest], kind='fact', temporal=None,
             display_text=f'Reported revenue for FY2026 Q3: 7000000000 USD. [{digest}] This is revenue from contracts '
                          'with customers, excluding assessed tax.')
    cite = N(citation_id=digest, access_class='structured_observations',
             evidence={'metric': 'revenues', 'period_start': '2026-07-01', 'period_end': '2026-09-30'})
    text = render_readable(*_one_section_view([line], [cite]))
    value = compact_value('7000000000', 'USD')
    assert f'| Revenue | Quarter (3 months) | 1 Jul 2026 – 30 Sep 2026 | {value} | [F1](#f1) |' in text
    assert digest not in text
    assert (f'**F1** Reported revenue for FY2026 Q3: {value}. This is revenue from contracts with customers, '
            'excluding assessed tax.') in text


def test_a_value_is_cut_at_its_own_marker_not_at_bracketed_label_text():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import _figure_value
    line = N(citation_ids=['f1'], display_text='Reported loans [held for sale]: 12 USD. [f1] A note.')
    assert _figure_value(line) == '12 USD'


def test_a_code_appended_period_after_a_cited_sentence_is_not_doubled():
    """#1458 item 7: the filing notice adds '.' after a claim that already ends 'sentence. [P1]'; the readable view
    moves the notice out and drops that period, for the claim with the notice and for the claims sharing it. A claim
    with no stop before its markers keeps its period."""
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import render_readable
    notice = ('Earliest cited filing: 10-K 0000000001-26-000902 accepted on 2026-02-05. This filing notice also '
              'applies to the next claim in this section.')
    claims = [N(output_id='o1', section_id='s1', citation_ids=['P1'], kind='fact', temporal='dated_history',
                display_text=f'The officer (Principal Officer). [P1]. {notice}'),
              N(output_id='o2', section_id='s1', citation_ids=['P2', 'P3'], kind='fact', temporal='dated_history',
                display_text='Revenue rose! [P2][P3].'),
              N(output_id='o3', section_id='s1', citation_ids=['P4'], kind='fact', temporal='not_time_sensitive',
                display_text='The company has two segments [P4].')]
    cites = [N(citation_id=c, access_class='document_spans', evidence={'excerpt': 'x', 'accession': None})
             for c in ('P1', 'P2', 'P3', 'P4')]
    view, answer = _one_section_view(claims, cites)
    view.sections.insert(0, N(section_id='s0', title='Snapshot', output_ids=[], questions=[], analysis=()))
    text = render_readable(view, answer)
    assert 'The officer (Principal Officer). [[P1](#p1)] *(dated history)*' in text
    assert 'Revenue rose! [[P2](#p2)][[P3](#p3)] *(dated history)*' in text
    assert 'The company has two segments [[P4](#p4)].' in text
    assert not re.search(r'[.!?] (\[\[P\d+\]\(#p\d+\)\])+\.', text)
    assert '*Filing dates:* earliest cited filings: 10-K accepted 5 Feb 2026.' in text


def _claim_citing(alias_ids, figure_specs):
    """A one-section view: figure lines from figure_specs, one claim citing the writer's F# aliases alias_ids, each
    alias carrying the evidence of the figure line it names (as native_saved_report records a figure citation)."""
    from types import SimpleNamespace as N
    outputs, citations = _figure_rows(*figure_specs)
    by_id = {c.citation_id: c for c in citations}
    for alias, target in alias_ids:
        # native_saved_report keeps every evidence field but citation_id; a derived item's calculation_id is its
        # line's citation_id.
        citations.append(N(citation_id=alias, evidence={**by_id[target].evidence, 'calculation_id': target},
                           access_class='structured_observations'))
    markers = ' '.join(f'[{a}]' for a, _ in alias_ids)
    outputs.append(N(output_id='claim1', section_id='s1', citation_ids=[a for a, _ in alias_ids], kind='interpretation',
                     temporal=None, display_text=f'Revenue rose while cash fell {markers}.'))
    return _one_section_view(outputs, citations)


def test_a_claim_citing_a_highlight_line_shows_that_rows_label():
    """#1465: a claim's [F#] (the writer's own figure numbering) is relabelled into the readable view's one figure
    label space; a cited line that is a highlight row takes that row's label, never a raw F# that names another row."""
    from stock_mates.workbench.cli.readable import render_readable
    view, answer = _claim_citing([('F7', 'fcf_q')], [('cash', 'cash_and_equivalents', None, '2026-09-30', False, ''),
                                                     ('fcf_q', 'free_cash_flow', *Q, True, 'Calculated free cash flow: 9 USD.')])
    text = render_readable(view, answer)
    assert '| Free cash flow |' in text and '[F1](#f1)' in text  # free cash flow is the first highlight row
    assert '[F7]' not in text and 'Revenue rose while cash fell [[F1](#f1)].' in text
    assert '**Figures cited in the report**' not in text


def test_a_claim_citing_a_figure_outside_the_highlights_gets_its_own_label_and_source_entry():
    from stock_mates.workbench.cli.readable import render_readable
    view, answer = _claim_citing([('F3', 'margin')], [
        ('rev_q', 'revenues', *Q, False, 'Reported revenue: 9 USD.'),
        ('margin', 'segment_operating_income_margin', *Q, True, 'Calculated segment margin: 12.5%.')])
    text = render_readable(view, answer)
    assert '[F3]' not in text and 'Revenue rose while cash fell [[F2](#f2)].' in text
    assert '**Figures cited in the report**' in text
    assert '- <a id="f2"></a>**F2** Calculated segment margin: 12.5%. (calculated)' in text
    assert text.count('<a id="f2"></a>') == 1


def test_two_segment_margins_of_one_period_keep_their_own_labels_and_entries():
    """Derived segment margins share a metric and a period; each cited one keeps its own label and Sources entry."""
    from stock_mates.workbench.cli.readable import render_readable
    view, answer = _claim_citing([('F3', 'm_a'), ('F4', 'm_b')], [
        ('rev_q', 'revenues', *Q, False, 'Reported revenue: 9 USD.'),
        ('m_a', 'segment_operating_income_margin', *Q, True, 'Calculated Alpha segment margin: 10.0%.'),
        ('m_b', 'segment_operating_income_margin', *Q, True, 'Calculated Beta segment margin: 30.0%.')])
    text = render_readable(view, answer)
    assert 'Revenue rose while cash fell [[F2](#f2)] [[F3](#f3)].' in text
    assert '- <a id="f2"></a>**F2** Calculated Alpha segment margin: 10.0%. (calculated)' in text
    assert '- <a id="f3"></a>**F3** Calculated Beta segment margin: 30.0%. (calculated)' in text


def with_analysis(view, answer, *, text=None):
    """The opened view with invented analysis items (#1490): the first section cites a passage and a highlighted
    figure a claim also cites; the second (no claims) cites a figure outside the highlights and the same passage. A
    passage an item cites is always cited by one of its premise claims, so only a figure can be analysis-only."""
    from stock_mates.research.report_view import ReportAnalysisView
    from stock_mates.workbench.cli.readable import highlights
    shown = {o.citation_ids[0] for _, o in highlights(view, answer)}
    figures = [o.citation_ids[0] for o in view.outputs if o.section_id is None]
    highlighted = next(c for c in figures if c in shown)
    other = next(c for c in figures if c not in shown)
    first = ReportAnalysisView(display_text=text or f'The filing ties the result to renewals [P1], against the reported '
                               f'figure [{highlighted}].', basis='interpretation', citation_ids=('P1', highlighted))
    second = ReportAnalysisView(display_text=f'One reading is that the margin may depend on mix [{other}][P1].',
                                basis='interpretation', citation_ids=(other, 'P1'))
    sections = [view.sections[0].model_copy(update={'analysis': (first,)}),
                view.sections[1].model_copy(update={'analysis': (second,)}), *view.sections[2:]]
    return view.model_copy(update={'sections': sections}), answer


def strip_analysis(text):
    """The rendered text without its Analysis paragraphs and the sources only they cite."""
    lines, out, skip = text.split('\n'), [], False
    for index, line in enumerate(lines):
        if line.startswith('**Analysis.** ') or line == '**Cited only in the analysis**':
            skip = True
        elif skip and line == '' and not lines[index - 1].startswith('**Cited only'):
            skip = False
            continue
        if not skip:
            out.append(line)
    return '\n'.join(out)


def test_analysis_paragraphs_follow_the_factual_view_which_is_otherwise_unchanged(tmp_path):
    from stock_mates.workbench.cli.readable import citation_labels, render_readable
    from stock_mates.workbench.cli.render import render_markdown
    view, answer, _, _ = _opened(tmp_path)
    analysed, _ = with_analysis(view, answer)
    for render in (render_readable, render_markdown):
        before, after = render(view, answer), render(analysed, answer)
        assert 'Analysis' not in before and after != before
        assert strip_analysis(after) == before, render.__name__  # the factual view, byte for byte
    labels = citation_labels(view, answer)
    readable = render_readable(analysed, answer)
    figures = [o.citation_ids[0] for o in view.outputs if o.section_id is None]
    shared = labels[analysed.sections[0].analysis[0].citation_ids[1]]
    following = max(int(label[1:]) for label in labels.values() if label.startswith('F')) + 1
    # a shared source keeps its factual label; an analysis-only figure takes the next F# after every factual one
    assert (f'**Analysis.** The filing ties the result to renewals [[P1](#p1)], against the reported figure '
            f'[[{shared}](#{shared.lower()})].') in readable
    assert f'**Analysis.** One reading is that the margin may depend on mix [[F{following}](#f{following})][[P1](#p1)].' \
        in readable
    body = readable.split(f'## {view.sections[1].title}\n\n', 1)[1].split('\n## ', 1)[0]
    assert body.startswith('No validated claims; evidence gap remains.\n\n**Analysis.** ')
    entries = readable.split('**Cited only in the analysis**\n\n', 1)[1].split('\n\n', 1)[0].splitlines()
    assert entries[0].startswith(f'- <a id="f{following}"></a>**F{following}** ') and len(entries) == 1
    assert readable.index('**Cited only in the analysis**') > readable.index('## Sources')
    assert not re.search(r'\[[0-9a-f]{64}\]', readable) and len(figures) >= 2
    evidence = render_markdown(analysed, answer)
    sources = evidence.split('## Sources\n\n', 1)[1].split('\n## ', 1)[0]
    assert [line.split(']')[0][1:] for line in sources.splitlines() if line.startswith('[')][-1] == analysed.sections[1].analysis[0].citation_ids[0]
    assert 'net_margin' in [b for b in sources.split('\n\n') if b.strip()][-1]  # the analysis-only figure, listed last
    economics = evidence.split(f'## {view.sections[0].title}\n\n', 1)[1].split('\n## ', 1)[0]
    assert economics.rstrip().endswith('**Analysis.** The filing ties the result to renewals [P1], against the '
                                       f'reported figure [{analysed.sections[0].analysis[0].citation_ids[1]}].')


# #1498: display classes of code-printed figures (labels, periods, derivation inputs, geography, internal codes).

def _figure(cid, metric, start, end, text, **evidence):
    from types import SimpleNamespace as N
    line = N(output_id=f'o_{cid}', section_id=None, citation_ids=[cid], kind='fact', temporal=None,
             display_text=f'{text} [{cid}]')
    cite = N(citation_id=cid, access_class='structured_observations',
             evidence={'metric': metric, 'period_start': start, 'period_end': end, **evidence})
    return line, cite


def _render(*figures, limitations=('A limitation.',), policy_differences=()):
    from stock_mates.workbench.cli.readable import render_readable
    view, answer = _one_section_view([f[0] for f in figures], [f[1] for f in figures])
    view.limitations = list(limitations)
    return render_readable(view, answer, policy_differences=policy_differences)


def test_a_week_count_period_reads_as_the_filing_states_it_never_with_a_derived_start():
    from stock_mates.workbench.cli.readable import period_cells
    assert period_cells({'period_start': '2025-09-01', 'period_end': '2026-08-30'}) == ('Full year', '52 weeks ended 30 Aug 2026')
    assert period_cells({'period_start': '2025-08-31', 'period_end': '2026-09-05'}) == ('Full year', '53 weeks ended 5 Sep 2026')
    assert period_cells({'period_start': '2025-12-28', 'period_end': '2026-09-26'}) == ('Year to date', '39 weeks ended 26 Sep 2026')
    assert period_cells({'period_start': '2026-06-28', 'period_end': '2026-09-26'}) == ('Quarter', '13 weeks ended 26 Sep 2026')
    # Calendar periods keep their own dates, even a 91-day quarter that is a whole number of weeks.
    assert period_cells({'period_start': '2026-04-01', 'period_end': '2026-06-30'}) == ('Quarter (3 months)', '1 Apr 2026 – 30 Jun 2026')
    assert period_cells({'period_start': '2025-01-01', 'period_end': '2025-12-31'}) == ('Full year (12 months)', '1 Jan 2025 – 31 Dec 2025')
    assert period_cells({'period_end': '2026-08-30'}) == ('Point in time', 'at 30 Aug 2026')
    text = _render(_figure('r1', 'revenues', '2025-09-01', '2026-08-30',
                           'Reported revenue for the fiscal year ended August 30, 2026: 7000000000 USD.'),
                   _figure('c1', 'capital_expenditures', '2025-09-01', '2026-08-30',
                           'Reported payments to acquire property, plant and equipment, for the fiscal year 2025-09-01 '
                           'through 2026-08-30 (FY2026 annual report): 6000000000 USD.'))
    assert '| Revenue | Full year | 52 weeks ended 30 Aug 2026 |' in text
    assert 'for the fiscal year of 52 weeks ended 2026-08-30 (FY2026 annual report)' in text
    assert '2025-09-01' not in text and '1 Sep 2025' not in text


def test_week_wording_never_changes_which_rows_are_highlighted():
    from types import SimpleNamespace as N
    from stock_mates.workbench.cli.readable import highlights
    figures = [_figure('q', 'revenues', '2026-06-28', '2026-09-26', 'Reported revenue: 1 USD.'),
               _figure('y', 'revenues', '2024-09-29', '2025-09-27', 'Reported revenue: 2 USD.')]
    chosen = highlights(N(outputs=[f[0] for f in figures]), N(citations=[f[1] for f in figures]))
    assert [o.output_id for _, o in chosen] == ['o_q', 'o_y']


def test_net_income_is_labelled_as_attributable_to_the_company():
    text = _render(_figure('n1', 'net_income', '2026-07-01', '2026-09-30',
                           'Reported Net income (loss) attributable to parent for FY2026 Q3: 5000000 USD.'))
    assert '| Net income attributable to the company | Quarter (3 months) |' in text
    assert '| Net income |' not in text


def test_every_calculated_highlight_shows_its_inputs_beside_its_value():
    from stock_mates.workbench.cli.render import compact_value as v
    fcf = _figure('f1', 'free_cash_flow', '2026-01-01', '2026-09-30',
                  'Calculated free cash flow (operating cash flow less payments for property, plant and equipment) for '
                  'the nine months ended September 30, 2026 (FY2026 Q3 filing): 1880000000 USD, from 14900000000 USD '
                  'less 13020000000 USD.', calculation_version='x.v1',
                  inputs=[{'role': 'operating_cash_flow', 'value': '14900000000'},
                          {'role': 'capital_expenditures', 'value': '13020000000'}])
    growth = _figure('g1', 'revenues_yoy', '2026-07-01', '2026-09-30',
                     'Calculated year-over-year change in revenue (FY2026 Q3 filing): -0.17%, from 28100000000 USD in '
                     'the three months ended September 30, 2025 to 28050000000 USD in the three months ended '
                     'September 30, 2026.', calculation_version='x.v1', unit='percent',
                     inputs=[{'role': 'current', 'value': '28050000000'}, {'role': 'prior', 'value': '28100000000'}])
    net = _figure('d1', 'net_cash_net_debt', None, '2026-08-30',
                  'Calculated net cash as of the fiscal year end 2026-08-30 (FY2026 annual report): 15100000000 USD, '
                  'from cash and cash equivalents 20200000000 USD plus current marketable securities 1090000000 USD, '
                  'less debt 6160000000 USD (current portion of long-term debt 2250000000 USD plus noncurrent portion '
                  '3910000000 USD). Lease liabilities are not included.', calculation_version='x.v2')
    text = _render(fcf, growth, net)
    assert (f'| {v("1880000000", "USD")} (operating cash flow {v("14900000000", "USD")} less capital expenditures '
            f'{v("13020000000", "USD")}) |') in text
    assert f'| -0.17% (from {v("28100000000", "USD")} a year earlier to {v("28050000000", "USD")}) |' in text
    assert (f'| {v("15100000000", "USD")} (cash and cash equivalents {v("20200000000", "USD")} plus current marketable '
            f'securities {v("1090000000", "USD")}, less debt {v("6160000000", "USD")}) |') in text


def _area(cid, member, value, start='2026-07-01', end='2026-09-30'):
    return _figure(cid, f'geography:revenue:{member}', start, end,
                   f'Reported revenue by geographic area (Revenue), {"Non-US" if "NonUs" in member else "country code " + member[-2:]}, '
                   f'for the three months ended September 30, 2026: {value} USD.', value=value)


def test_a_partial_non_us_row_reads_as_the_other_non_us_areas():
    total = _figure('t', 'revenues', '2026-07-01', '2026-09-30', 'Reported revenue for FY2026 Q3: 28000000000 USD.',
                    value='28000000000')
    us, cn, non_us = (_area('u', 'country:US', '12500000000'), _area('c', 'country:CN', '5200000000'),
                      _area('n', 'us-gaap:NonUsMember', '10300000000'))
    text = _render(total, us, cn, non_us)
    assert '| Revenue by geographic area (Revenue), other non-US areas | Quarter (3 months) |' in text
    assert 'Reported revenue by geographic area (Revenue), other non-US areas, for the three months' in text
    assert 'Non-US' not in text


def test_a_non_us_row_keeps_its_label_unless_every_premise_holds():
    total = _figure('t', 'revenues', '2026-07-01', '2026-09-30', 'Reported revenue for FY2026 Q3: 28000000000 USD.',
                    value='28000000000')
    us, cn = _area('u', 'country:US', '12500000000'), _area('c', 'country:CN', '5200000000')
    full = _area('n', 'us-gaap:NonUsMember', '15500000000')  # US + Non-US = the total: all non-US revenue
    partial = _area('n', 'us-gaap:NonUsMember', '10300000000')
    other_period = _area('u', 'country:US', '12500000000', '2025-07-01', '2025-09-30')
    for figures in ((total, us, cn, full), (us, cn, partial), (total, cn, partial), (total, us, partial),
                    (total, other_period, cn, partial)):
        assert 'other non-US areas' not in _render(*figures), [f[1].citation_id for f in figures]


def test_reader_views_show_no_internal_codes():
    from stock_mates.workbench.cli.readable import reader_limitation
    assert reader_limitation('numeric_containment_only: numeric tokens occur in cited passages.') == (
        'Numeric tokens occur in cited passages.')
    assert reader_limitation('Long-context faithfulness is unmeasured.') == 'Long-context faithfulness is unmeasured.'
    eps = _figure('e1', 'per_share:EarningsPerShareDiluted', '2025-01-01', '2025-12-31',
                  'Reported earnings per share diluted (EarningsPerShareDiluted), for the fiscal year ended December 31, '
                  '2025 (annual report): 1.08 USD per share.')
    text = _render(eps, limitations=['numeric_containment_only: numeric tokens occur in cited passages.',
                                     'Narrative evidence only, excluding separately appended verified financial '
                                     'figures: A writer caveat.'],
                   policy_differences=[('numeric_policy', 'old.v1', 'new.v2')])
    assert '- Numeric tokens occur in cited passages.' in text
    assert '- Caveats on the narrative (the verified figures are checked separately):\n  - A writer caveat.' in text
    assert 'Narrative evidence only' not in text and 'numeric policy: old.v1 (now new.v2)' in text
    assert '(EarningsPerShareDiluted)' not in text and 'per_share:' not in text
    from stock_mates.workbench.cli.readable import _XBRL_TAG, _decimal
    assert _XBRL_TAG.sub('', 'segment (us-gaap:CostOfRevenue), the (YouTube) segment') == 'segment, the (YouTube) segment'
    assert _decimal('NaN') is None and _decimal('12.5') == 12.5
    body = text.split('## Original report request')[0]
    assert not re.search(r'\b[a-z]+(?:_[a-z]+)+\b', body.replace('`stockmates open --evidence`', ''))


def test_operating_income_states_read_plainly_in_the_highlights():
    """#1605: an unverified operating income keeps its row with a visible mark and no absence wording; a conflicting
    one has no figure line, and its stated note takes the row."""
    line = ('Reported operating income (loss), fiscal year-to-date 2026-01-01 through 2026-09-30 (FY2026 Q3 filing): '
            '450000000 USD.')
    unverified = _render(_figure('o1', 'operating_income', '2026-01-01', '2026-09-30', line,
                                 presentation={'state': 'unverified', 'reason': 'document_not_in_sources'}))
    assert "| Operating income (not checked against the filing's presentation) | Year to date" in unverified
    assert 'unavailable' not in unverified and 'not shown' not in unverified
    verified = _render(_figure('o1', 'operating_income', '2026-01-01', '2026-09-30', line,
                               presentation={'state': 'verified', 'reason': None}))
    assert '| Operating income | Year to date' in verified and 'not checked' not in verified
    note = ("Operating income is not shown for fiscal year-to-date ending 2026-09-30: the value tagged as operating "
            "income (loss) is labelled 'Total consolidated adjusted earnings' in the filing.")
    held = _render(_figure('r1', 'revenues', '2026-07-01', '2026-09-30', 'Reported revenue: 7000000000 USD.'),
                   limitations=(note,))
    assert ("| Operating income | Year to date | ended 30 Sep 2026 | Not shown: the value tagged as operating income (loss) is labelled "
            "'Total consolidated adjusted earnings' in the filing. |  |") in held


def test_operating_income_notes_keep_their_period_in_the_highlights():
    """#1605: a quarter and a fiscal-year note with the same issuer label are two rows, each with its type and end."""
    tail = "the value tagged as operating income (loss) is labelled 'Segment profit' in the filing."
    notes = (f'Operating income is not shown for fiscal year-to-date ending 2026-09-30: {tail}',
             f'Fiscal-year operating income is not shown for the fiscal year ended 2025-12-31: {tail}')
    held = _render(_figure('r1', 'revenues', '2026-07-01', '2026-09-30', 'Reported revenue: 7000000000 USD.'),
                   limitations=notes)
    rows = [x for x in held.splitlines() if x.startswith('| Operating income |')]
    assert rows == ["| Operating income | Year to date | ended 30 Sep 2026 | Not shown: the value tagged as operating "
                    "income (loss) is labelled 'Segment profit' in the filing. |  |",
                    "| Operating income | Full year | ended 31 Dec 2025 | Not shown: the value tagged as operating "
                    "income (loss) is labelled 'Segment profit' in the filing. |  |"]


def test_a_quarter_note_reworded_by_the_period_policy_keeps_its_highlights_row():
    """Review finding B2: report-financial-period.v5 rewrites "for fiscal year-to-date" to "for the fiscal
    year-to-date" when the quarter is kept; the held note still takes its row."""
    from stock_mates.research.report_planner_led_writer import _omit_stale_quarter
    note = ("Operating income is not shown for fiscal year-to-date ending 2026-09-30: the value tagged as operating "
            "income (loss) is labelled 'Segment profit' in the filing.")
    kept = _omit_stale_quarter({'target': {'period_end': '2026-09-30'}, 'annual': {'evidence': []},
                                'key_metrics': {'limitations': [note]}})
    [reworded] = kept['key_metrics']['limitations']
    assert 'for the fiscal year-to-date ending' in reworded
    held = _render(_figure('r1', 'revenues', '2026-07-01', '2026-09-30', 'Reported revenue: 7000000000 USD.'),
                   limitations=(reworded,))
    assert ("| Operating income | Year to date | ended 30 Sep 2026 | Not shown: the value tagged as operating income "
            "(loss) is labelled 'Segment profit' in the filing. |  |") in held
