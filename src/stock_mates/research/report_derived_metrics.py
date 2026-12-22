"""Deterministic derived figure lines (#1395): margins, free cash flow, year-over-year change and diluted share change,
computed in code from the report's own sealed figures. No new source, no model call and no guess: a missing,
misaligned or out-of-sign input gives no line and is named in one limitation line per period block."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
import json
import re

from stock_mates.research.canonical import canonical_json_bytes_v1, canonical_json_digest_v1

# v1 (#1395). Every operand is a sealed observation (financial or key-metric) or a sealed segment or
# per-share record of one filing and one period; a prior-year operand is that same filing's prior-year column, so a
# restated or split-adjusted comparative is used as the latest filing presents it. Margins round half-up to one
# decimal; year-over-year changes follow annual-financial-comparison.v1 (both values above zero, two decimals).
# The block's lines take at most MAX_DERIVED_BYTES as an answer request sends them; trimmed lines are counted.
# v2 (#1458), the only version: v1 with the change lines worded "from <prior> in <prior period> to <current> in
# <current period>" (v1 printed "from <current> and <prior>", which a writer paraphrased backwards).
POLICY = 'report-derived-metrics.v2'
POLICIES = frozenset({POLICY})
CALCULATION_VERSION = 'report-derived-calculation.v1'
MAX_DERIVED_BYTES = 4 * 1024
MAX_SEGMENT_MARGINS = 6
_DILUTED = 'WeightedAverageNumberOfDilutedSharesOutstanding'
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
           'September', 'October', 'November', 'December')
_YTD_WORDS = {'Q1': 'three', 'Q2': 'six', 'Q3': 'nine'}
_NAMES = {'revenues': 'revenue', 'net_income': 'net income'}
# Trim order, least important first (#1412 budget): segment margins, then fiscal-year, year-to-date and quarter lines;
# within a group, later lines go first.
_TRIM_RANK = {'segment': 0, 'fiscal_year': 1, 'year_to_date': 2, 'quarter': 3}


def policy_for_period(period_policy):
    """The derived policy a run records beside its financial-period policy (or none)."""
    return POLICY if period_policy == 'report-financial-period.v5' else None


def _check(policy):
    if policy not in POLICIES:
        raise ValueError('financial_derived_policy_invalid')


def _day(value):
    value = date.fromisoformat(value) if isinstance(value, str) else value
    return f'{_MONTHS[value.month - 1]} {value.day}, {value.year}'


def _percent(numerator, denominator, places):
    return (numerator / denominator * 100).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _text(value):
    return format(value, 'f')


def _operand(item, role):
    """The calculation's binding to one sealed input: an observation (with its digest) or a record."""
    if 'observation_id' in item:
        return {'observation_id': item['observation_id'], 'observation_digest': item['observation_digest'],
                'role': role, 'value': item['value']}
    return {'record_id': item['record_id'], 'role': role, 'value': item['value']}


def _calculation(metric, basis, result, unit, operands, period_start, period_end, accession):
    body = {'calculation_version': CALCULATION_VERSION, 'metric': metric, 'basis': basis, 'result': _text(result),
            'unit': unit, 'period_start': period_start, 'period_end': period_end, 'accession': accession,
            'inputs': operands}
    identity = canonical_json_digest_v1(CALCULATION_VERSION, body)
    return {**body, 'value': _text(result), 'calculation_id': identity, 'citation_id': identity}


def _row_item(row):
    payload = json.loads(row.observation_json)
    return {'observation_id': row.observation_id, 'observation_digest': row.observation_digest,
            'value': payload['value'], 'accession': row.accession_number, 'tag': row.tag,
            'period_start': row.period_start.isoformat() if row.period_start else None,
            'period_end': row.period_end.isoformat()}


def _period_words(basis, start, end, fiscal_period=None):
    if basis == 'quarter':
        return f'the three months ended {_day(end)}'
    if basis == 'year_to_date':
        return f'the {_YTD_WORDS[fiscal_period]} months ended {_day(end)}'
    return f'the fiscal year ended {_day(end)}'


class _Block:
    def __init__(self):
        self.lines, self.evidence, self.gaps = [], [], []

    def add(self, line, item, group):
        from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
        from stock_mates.research.prompts import answer_has_safety_issues
        if (re.findall(r'\[([^\[\]]+)\]', line) != [item['citation_id']]
                or answer_has_safety_issues(line + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)):
            self.gaps.append(f"{item['metric'].replace('_', ' ')} (its line cannot be shown safely)")
            return
        self.lines.append(line)
        self.evidence.append({**item, 'group': group})


# ---------------------------------------------------------------- operands

def _unique(rows):
    """One value among same-filing duplicates, else None (conflicting)."""
    if not rows:
        return None
    if len({Decimal(json.loads(r.observation_json)['value']) for r in rows}) > 1:
        return None
    return min(rows, key=lambda r: r.observation_id)


def _prior_column(rows, current):
    """The same filing's own prior-year column for ``current``: same metric, tag, unit and filing, a period ending
    364-371 days earlier with the same length (within a week)."""
    length = (current.period_end - current.period_start).days
    return _unique([r for r in rows if r.metric == current.metric and r.tag == current.tag and r.unit == current.unit
                    and r.accession_number == current.accession_number and r.schema_version == current.schema_version
                    and 364 <= (current.period_end - r.period_end).days <= 371
                    and abs((r.period_end - r.period_start).days - length) <= 7])


def _ytd_rows(rows, quarter_row):
    """The quarter filing's own fiscal year-to-date row for the same metric and tag (Q3 nine months only: SEC
    fundamentals keep no six-month rows), or None."""
    return _unique([r for r in rows if r.metric == quarter_row.metric and r.tag == quarter_row.tag
                    and r.accession_number == quarter_row.accession_number
                    and getattr(r, 'observation_kind', None) == 'q3_ytd' and r.period_end == quarter_row.period_end])


def _key_row(key_rows, metric, accession, start, end):
    return _unique([r for r in key_rows if r.metric == metric and r.accession_number == accession
                    and r.period_start == start and r.period_end == end])


# ---------------------------------------------------------------- calculations

def _margin(block, name, metric, numerator, denominator, num_label, basis, words, filing, group):
    """numerator / denominator, both one filing and one period; revenue above zero."""
    num, den = Decimal(numerator['value']), Decimal(denominator['value'])
    if den <= 0:
        block.gaps.append(f'{name} (revenue is not positive)')
        return
    result = _percent(num, den, 1)
    item = _calculation(metric, basis, result, 'percent', [_operand(numerator, 'numerator'),
                        _operand(denominator, 'denominator')], denominator['period_start'],
                        denominator['period_end'], denominator['accession'])
    line = (f'Calculated {name} for {words} ({filing}): {_text(result)}%, {num_label} {numerator["value"]} USD '
            f'divided by revenue {denominator["value"]} USD. [{item["citation_id"]}]')
    block.add(line, item, group)


def _growth(block, name, metric, current, prior, unit, basis, words, prior_words, filing, group):
    """(current - prior) / prior, both from one filing; both above zero, as annual comparisons."""
    now, then = Decimal(current['value']), Decimal(prior['value'])
    if now <= 0 or then <= 0:
        block.gaps.append(f"{'year-to-date ' if basis == 'year_to_date' else ''}{name} year-over-year change "
                          '(a value is not positive)')
        return
    result = _percent(now - then, then, 2)
    item = _calculation(metric, basis, result, 'percent', [_operand(current, 'current'), _operand(prior, 'prior')],
                        current['period_start'], current['period_end'], current['accession'])
    # v2 (#1458 item 4): prior-year value first, each value with its own period, whatever the sign. A check of a
    # claim's direction reads the item's signed result and its 'current' and 'prior' operands, never this text.
    line = (f'Calculated year-over-year change in {name} ({filing}): {_text(result)}%, from {prior["value"]} {unit} '
            f'in {prior_words} to {current["value"]} {unit} in {words}. [{item["citation_id"]}]')
    block.add(line, item, group)


def _free_cash_flow(block, ocf, capex, basis, words, filing, group):
    if Decimal(capex['value']) < 0:
        block.gaps.append('free cash flow (capital expenditure is negative)')
        return
    result = Decimal(ocf['value']) - Decimal(capex['value'])
    item = _calculation('free_cash_flow', basis, result, 'USD', [_operand(ocf, 'operating_cash_flow'),
                        _operand(capex, 'capital_expenditures')], ocf['period_start'], ocf['period_end'],
                        ocf['accession'])
    line = (f'Calculated free cash flow (operating cash flow less payments for property, plant and equipment) for '
            f'{words} ({filing}): {_text(result)} USD, from {ocf["value"]} USD less {capex["value"]} USD. '
            f'[{item["citation_id"]}]')
    block.add(line, item, group)


def _company_block(block, *, revenue, net_income, key_rows, basis, words, filing, finance, group, held, net=True,
                   key_metrics=True):
    """Margins and free cash flow of one period of one filing. ``key_metrics`` False: the report retains no key
    metrics for the period (fiscal-year key metrics are retained only when the 10-K is newer than the quarter), so
    only the net margin is calculated and nothing else is a gap."""
    ytd = 'year-to-date ' if basis == 'year_to_date' else ''
    start = date.fromisoformat(revenue['period_start']) if revenue else None
    end = date.fromisoformat(revenue['period_end']) if revenue else None
    accession = revenue['accession'] if revenue else None
    if revenue is None:
        block.gaps.append(f'{ytd}margins (revenue is unavailable)')
    else:
        if not finance and key_metrics:
            for metric, name, label in (('gross_profit', 'gross margin', 'gross profit'),
                                        ('operating_income', 'operating margin', 'operating income')):
                row = _key_row(key_rows, metric, accession, start, end)
                presentation = held.get(row.observation_id) if row is not None else None
                if presentation is not None:
                    # Key metrics v11 (#1605): a conflicting or unverified operating income is never an operand.
                    from stock_mates.research.report_key_metric_presentation import labelled
                    block.gaps.append(f'{ytd}{name} (' + (
                        f"the value tagged as operating income {labelled(presentation)}"
                        if presentation['state'] == 'conflicting'
                        else "operating income not checked against the filing's presentation") + ')')
                elif row is None:
                    block.gaps.append(f'{ytd}{name} ({label} is unavailable)')
                else:
                    _margin(block, name, f'{metric}_margin', _row_item(row), revenue, label, basis, words, filing,
                            group)
        if not net:
            pass
        elif net_income is not None and net_income['accession'] == accession and \
                (net_income['period_start'], net_income['period_end']) == (revenue['period_start'],
                                                                         revenue['period_end']):
            _margin(block, 'net margin', 'net_margin', net_income, revenue, 'net income', basis, words, filing, group)
        else:
            block.gaps.append(f'{ytd}net margin (net income is unavailable)')
    if basis == 'quarter' or finance or not key_metrics:
        return  # cash flows are year-to-date only; banks and insurers get no free cash flow
    ocf_rows = [r for r in key_rows if r.metric == 'operating_cash_flow' and r.period_end == end
                and (accession is None or r.accession_number == accession)]
    ocf = _unique(ocf_rows)
    capex = (_key_row(key_rows, 'capital_expenditures', ocf.accession_number, ocf.period_start, ocf.period_end)
             if ocf is not None else None)
    if ocf is None or capex is None:
        block.gaps.append(f'{ytd}free cash flow (operating cash flow or capital expenditure is unavailable)')
    else:
        _free_cash_flow(block, _row_item(ocf), _row_item(capex), basis, words, filing, group)


def _same_value(records):
    """Records of one figure: equal values collapse to the lowest record id; differing values stay (a conflict)."""
    if len({Decimal(r['value']) for r in records}) == 1:
        return [min(records, key=lambda r: r['record_id'])]
    return records


def _share_change(block, per_share, *, basis, current_period, words, prior_words, filing, group):
    """Diluted weighted-average shares against the same filing's prior-year column."""
    current = _same_value([r for r in per_share if r['concept'] == _DILUTED
                           and (r['period_start'], r['period_end']) == tuple(current_period)])
    if len(current) != 1:
        block.gaps.append('diluted share change (diluted shares are unavailable)')
        return
    now = current[0]
    end = date.fromisoformat(now['period_end'])
    length = (end - date.fromisoformat(now['period_start'])).days
    prior = _same_value([r for r in per_share if r['concept'] == _DILUTED and r['accession'] == now['accession']
                         and 364 <= (end - date.fromisoformat(r['period_end'])).days <= 371
                         and abs((date.fromisoformat(r['period_end'])
                                  - date.fromisoformat(r['period_start'])).days - length) <= 7])
    if len(prior) != 1:
        block.gaps.append('diluted share change (the prior-year diluted shares are unavailable)')
        return
    item = {k: now[k] for k in ('record_id', 'value', 'period_start', 'period_end', 'accession')}
    before = {k: prior[0][k] for k in ('record_id', 'value', 'period_start', 'period_end', 'accession')}
    _growth(block, 'diluted weighted-average shares', 'diluted_share_change', item, before, 'shares', basis, words,
            prior_words(before), filing, group)


# ---------------------------------------------------------------- selection

def select_derived_metrics(financial, *, financial_records, key_metric_records, segment_observations, issuer, cik,
                           cutoff, industry_sic, quarter_omitted, policy=POLICY):
    """The derived block from the report's pre-period ``financial`` dict and its sealed records. The quarter part
    is shown only while the quarter is (``quarter_omitted`` False); the fiscal-year part whenever annual lines exist."""
    _check(policy)
    from stock_mates.research.report_key_metrics import _finance_sic, verify_key_metric_observations
    from stock_mates.research.report_source_first_financial import verify_scoped_observations
    rows = verify_scoped_observations(tuple(financial_records), issuer=issuer, cik=cik, cutoff=cutoff)
    key_rows = verify_key_metric_observations(key_metric_records, issuer=issuer, cik=cik, cutoff=cutoff,
                                              target=financial['target'], financial_records=financial_records) \
        if key_metric_records is not None else ()
    finance = _finance_sic(industry_sic) is True
    # The operating-income records whose presentation is not verified (key metrics v11, #1605), read here because
    # this stage re-verifies key rows itself and matches them by accession and period.
    from stock_mates.research.report_key_metrics import presentations
    held = {i: p for i, p in presentations(key_metric_records or ()).items() if p['state'] != 'verified'}
    by_id = {r.observation_id: r for r in rows}
    result = dict(lines=[], evidence=[], limitations=[], trimmed=0)
    blocks = []
    target = financial.get('target')
    per_share = segment_observations.get('per_share', {}) if isinstance(segment_observations, dict) else {}
    if target is not None and not quarter_omitted:
        blocks.append(_quarter_part(financial, rows, by_id, key_rows, per_share.get('quarter'), finance, held))
    annual = _annual_part(financial, by_id, key_rows, per_share.get('fiscal_year'), finance, held)
    if annual is not None:
        blocks.append(annual)
    segments = financial.get('segments')
    if isinstance(segments, dict) and not finance:
        basis = 'fiscal_year' if quarter_omitted else 'quarter'
        part = segments.get(basis)
        if isinstance(part, dict):
            blocks.append(_segment_part(part, basis))
    if finance:
        result['limitations'].append('Gross, operating and segment margins and free cash flow are not calculated for '
                                     'banks, brokers or insurers.')
    for label, block in blocks:
        result['lines'] += block.lines
        result['evidence'] += block.evidence
        if block.gaps:
            result['limitations'].append(f'Derived figures not calculated for {label}: ' + '; '.join(block.gaps) + '.')
    return _capped(result)


def _quarter_part(financial, rows, by_id, key_rows, per_share_item, finance, held):
    block = _Block()
    target = financial['target']
    end = target['period_end']
    revenue = by_id.get(financial['selected'].get('revenues'))
    income = by_id.get(financial['selected'].get('net_income'))
    filing_row = revenue or income
    fiscal_period = json.loads(filing_row.observation_json)['fiscal_period'] if filing_row else None
    filing = (f"FY{json.loads(filing_row.observation_json)['fiscal_year']} {fiscal_period} filing"
              if filing_row else 'the quarterly report')
    quarter_words = _period_words('quarter', None, end)
    rev, inc = (_row_item(r) if r is not None else None for r in (revenue, income))
    # Net margin is the only quarter margin: operating income and gross profit are year-to-date key metrics.
    if (rev is not None and inc is not None and inc['accession'] == rev['accession']
            and (inc['period_start'], inc['period_end']) == (rev['period_start'], rev['period_end'])):
        _margin(block, 'net margin', 'net_margin', inc, rev, 'net income', 'quarter', quarter_words, filing, 'quarter')
    else:
        block.gaps.append('net margin (revenue or net income is unavailable)')
    prior_words = lambda item: _period_words('quarter', None, item['period_end'])
    for row in (revenue, income):
        if row is None:
            continue
        name = _NAMES[row.metric]
        prior = _prior_column(rows, row)
        if prior is None:
            block.gaps.append(f'{name} year-over-year change (no same-filing prior-year figure)')
        else:
            _growth(block, name, f'{row.metric}_yoy', _row_item(row), _row_item(prior), 'USD', 'quarter',
                    quarter_words, prior_words(_row_item(prior)), filing, 'quarter')
    # Year-to-date: Q1 is the quarter itself; Q2 has no six-month fundamentals; Q3 uses the nine-month rows.
    if fiscal_period == 'Q3' and revenue is not None:
        ytd_rev = _ytd_rows(rows, revenue)
        ytd_inc = _ytd_rows(rows, income) if income is not None else None
        words = _period_words('year_to_date', None, end, 'Q3')
        if ytd_rev is None:
            block.gaps.append('year-to-date figures (nine-month revenue is unavailable)')
        else:
            _company_block(block, revenue=_row_item(ytd_rev), net_income=_row_item(ytd_inc) if ytd_inc else None,
                           key_rows=key_rows, held=held, basis='year_to_date', words=words, filing=filing, finance=finance,
                           group='year_to_date')
            for row in (ytd_rev, ytd_inc):
                if row is None:
                    continue
                prior = _prior_column(rows, row)
                if prior is None:
                    block.gaps.append(f'year-to-date {_NAMES[row.metric]} year-over-year change '
                                      '(no same-filing prior-year figure)')
                else:
                    _growth(block, _NAMES[row.metric], f'{row.metric}_ytd_yoy', _row_item(row), _row_item(prior),
                            'USD', 'year_to_date', words,
                            _period_words('year_to_date', None, prior.period_end, 'Q3'), filing, 'year_to_date')
    elif fiscal_period == 'Q1' and rev is not None:
        # Q1's year-to-date is the quarter itself, whose net margin is above.
        _company_block(block, revenue=rev, net_income=None, key_rows=key_rows, held=held, basis='year_to_date',
                       words=quarter_words, filing=filing, finance=finance, group='year_to_date', net=False)
    elif fiscal_period == 'Q2':
        block.gaps.append('year-to-date margins and free cash flow (no six-month revenue is retained)')
    if per_share_item and per_share_item.get('status') == 'retained' and revenue is not None:
        records = per_share_item['records']
        current = (target['period_start'], target['period_end'])
        _share_change(block, records, basis='quarter', current_period=current, words=quarter_words,
                      prior_words=prior_words, filing=filing, group='quarter')
    elif revenue is not None:
        block.gaps.append('diluted share change (per-share figures are unavailable)')
    return f'the quarter ended {_day(end)}', block


def _annual_part(financial, by_id, key_rows, per_share_item, finance, held):
    annual = financial.get('annual')
    if not isinstance(annual, dict):
        return None
    selected = annual.get('selected', {})
    current = {m: by_id.get((v or {}).get('current')) for m, v in selected.items()}
    revenue, income = current.get('revenues'), current.get('net_income')
    anchor = revenue or income
    if anchor is None:
        return None
    block = _Block()
    end = anchor.period_end.isoformat()
    words = _period_words('fiscal_year', None, end)
    filing = 'annual report'
    fiscal = [r for r in key_rows if r.fiscal_period == 'FY']
    _company_block(block, revenue=_row_item(revenue) if revenue else None,
                   net_income=_row_item(income) if income else None, key_rows=fiscal, held=held, basis='fiscal_year',
                   words=words, filing=filing, finance=finance, group='fiscal_year', key_metrics=bool(fiscal))
    if per_share_item and per_share_item.get('status') == 'retained':
        _share_change(block, per_share_item['records'], basis='fiscal_year',
                      current_period=(anchor.period_start.isoformat(), end), words=words,
                      prior_words=lambda item: _period_words('fiscal_year', None, item['period_end']), filing=filing,
                      group='fiscal_year')
    else:
        block.gaps.append('diluted share change (per-share figures are unavailable)')
    return f'the fiscal year ended {_day(end)}', block


def _segment_part(part, basis):
    """Segment operating margin (else gross margin) per segment member from the shown segment lines."""
    block = _Block()
    current = [e for e in part.get('evidence', []) if e.get('role') == 'current'
               and str(e.get('metric', '')).startswith('segment:')]
    members = sorted({e['member'] for e in current})
    words_end = None
    shown = 0
    for member in members:
        rows = {e['measure']: e for e in current if e['member'] == member}
        revenue = rows.get('revenue')
        numerator = rows.get('operating_income') or rows.get('gross_profit')
        if revenue is None or numerator is None:
            continue
        if (numerator['period_start'], numerator['period_end'], numerator['accession']) != \
                (revenue['period_start'], revenue['period_end'], revenue['accession']):
            continue
        if shown >= MAX_SEGMENT_MARGINS:
            block.gaps.append(f'segment margins beyond the first {MAX_SEGMENT_MARGINS} segments')
            break
        words_end = revenue['period_end']
        measure = 'operating margin' if numerator['measure'] == 'operating_income' else 'gross margin'
        label = 'operating income' if numerator['measure'] == 'operating_income' else 'gross profit'
        name = f"segment {measure}, {revenue['member_label']}"
        words = _period_words('quarter' if basis == 'quarter' else 'fiscal_year', None, revenue['period_end'])
        filing = 'same filing' if basis == 'quarter' else 'annual report'
        before = len(block.lines)
        _margin(block, name, f"segment_{numerator['measure']}_margin", numerator, revenue, f'segment {label}',
                'segment', words, filing, 'segment')
        if len(block.lines) > before:
            block.evidence[-1]['member'] = member
            shown += 1
    label = f"segments for {_period_words(basis, None, words_end)}" if words_end else 'segments'
    return label, block


def _sent_rows(lines):
    return len(canonical_json_bytes_v1([{'ID': f'F{n}', 'text': t} for n, t in enumerate(lines, 1)]))


def _capped(result):
    """At most MAX_DERIVED_BYTES as an answer request sends the block's rows; trimmed in _TRIM_RANK order."""
    if _sent_rows(result['lines']) <= MAX_DERIVED_BYTES:
        return result
    order = sorted(range(len(result['lines'])),
                   key=lambda n: (_TRIM_RANK[result['evidence'][n]['group']], -n))
    removed = set()
    for n in order:
        removed.add(n)
        kept = [line for i, line in enumerate(result['lines']) if i not in removed]
        if _sent_rows(kept) <= MAX_DERIVED_BYTES:
            break
    result['lines'] = [line for i, line in enumerate(result['lines']) if i not in removed]
    result['evidence'] = [item for i, item in enumerate(result['evidence']) if i not in removed]
    result['trimmed'] = len(removed)
    result['limitations'].append(f'{len(removed)} derived figure line(s) are not shown: derived figures are kept '
                                 f'within {MAX_DERIVED_BYTES:,} bytes.')
    return result


def derived_receipt_bound():
    """Lines at their cap, repeated as line, evidence, native claim and citation, plus limitations."""
    return 6 * MAX_DERIVED_BYTES + 64 * 1024


# ---------------------------------------------------------------- writer figure rows (#1395 PR B)

def figure_alias_items(financial):
    """{'F#': (block path, evidence item)} for every code-printed figure line, numbered as the report view and the
    evidence view number them (segment lines' _FIGURE_BLOCKS order, one line per evidence item)."""
    from stock_mates.research.report_segment_lines import _FIGURE_BLOCKS, _figure_block
    out = {}
    for path in _FIGURE_BLOCKS:
        for item in (_figure_block(financial, path) or {}).get('evidence', []):
            out[f'F{len(out) + 1}'] = (path, item)
    return out


def writer_figure_rows(financial):
    """The derived lines the report writer may cite, as [{'ID': 'F#', 'text': line}] under the report's own F#
    numbering; each text is the line without its calculation-digest marker."""
    derived = financial.get('derived') or {}
    lines = {item['citation_id']: line for item, line in zip(derived.get('evidence', []), derived.get('lines', []))}
    rows = []
    for alias, (path, item) in figure_alias_items(financial).items():
        if path == ('derived',):
            line = lines[item['citation_id']]
            suffix = f" [{item['citation_id']}]"
            if not line.endswith(suffix):
                raise ValueError('financial_derived_line_invalid')
            rows.append({'ID': alias, 'text': line[:-len(suffix)]})
    return rows
