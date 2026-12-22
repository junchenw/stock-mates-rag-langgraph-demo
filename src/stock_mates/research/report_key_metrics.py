"""Prospective, deterministic key-metric lines with source-free lineage verification."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import json

from stock_mates.financials.periods import fundamental_period_key, own_period_rows
from stock_mates.research.canonical import canonical_json_bytes_v1
from stock_mates.research.report_source_first_financial import (
    financial_citation_id, verify_scoped_observations,
)
from stock_mates.storage.models import QuarterlyKeyMetricObservationRow
from stock_mates.storage.quarterly_key_metric import _verify_row

# v8 (#1267), the only version: v7's (#1217) quarter rows' key metrics plus, when the latest verified annual
# period ends after the quarter target, the 10-K's own fiscal-year key metrics ending on that annual end, over 13
# company-level metrics with a preferred tag for two-tag metrics; each block's net cash / net debt figure
# (net-debt-calculation.v2, which adds short-term borrowings) or one explicit gap; and the two honestly labelled
# stand-in lines of _FALLBACKS. v8 drops v7's year-to-date diluted EPS: per-share figures are segment lines v3's
# per-share part. v9 (#1395), the only version: v8 plus retained, verified gross profit (GrossProfit, year-to-date),
# an operand of the derived gross margin only, never a line or gap of its own. v10 (#1131), the only version: v9
# with an unavailable total long-term debt stated as available only in parts when both its current and noncurrent portions
# are printed (_debt_parts_gap). v11 (#1605), the only version: v10 with each retained operating-income record carrying
# a sealed presentation record (report_key_metric_presentation): a conflicting one is never a line, only a stated note;
# an unverified one stays a line whose evidence names its state; neither prints as a planner pick line (held_facts). Recorded only beside report-financial-period.v5.
POLICY = 'report-key-metrics.v11'
POLICIES = frozenset({POLICY})


def policy_for_period(period_policy):
    """The key-metric policy a run records beside its financial-period policy (or none)."""
    return POLICY if period_policy == 'report-financial-period.v5' else None


# The four anchor metrics: they establish each filing's own period end (_own_ids).
_METRICS = {
    'operating_cash_flow': (
        'net cash provided by (used in) operating activities',
        'Year-to-date as filed; not a single-quarter amount.'),
    'capital_expenditures': (
        'payments to acquire property, plant and equipment',
        'Payments for PP&E only; other capex-like tags are not included; year-to-date.'),
    'cash_and_equivalents': (
        'cash and cash equivalents',
        'Excludes restricted cash; restricted-inclusive totals are never substituted.'),
    'remaining_performance_obligations': (
        'remaining performance obligations',
        "RPO is not necessarily the issuer's reported backlog; no timing breakdown."),
}
_ANNUAL_LIMITS = {
    'operating_cash_flow': 'Fiscal-year total as filed in the annual report.',
    'capital_expenditures': 'Payments for PP&E only; other capex-like tags are not included; fiscal-year total.',
    'cash_and_equivalents': _METRICS['cash_and_equivalents'][1],
    'remaining_performance_obligations': _METRICS['remaining_performance_obligations'][1],
}
_DURATIONS = frozenset({'operating_cash_flow', 'capital_expenditures'})
_SIGNED = frozenset({'operating_cash_flow'})

_YTD = 'Year-to-date as filed; not a single-quarter amount.'
_FY = 'Fiscal-year total as filed in the annual report.'
_DEBT = ('Carrying amount as filed. Total long-term debt normally includes the current portion, so the '
         'debt lines overlap and are not summed.')
# metric -> (line label, quarter-block comparability note, fiscal-year comparability note, gap name)
_METRICS_V4 = {
    **{m: (label, limit, _ANNUAL_LIMITS[m], m.replace('_', ' ')) for m, (label, limit) in _METRICS.items()},
    'operating_income': ('operating income (loss)', _YTD, _FY, 'operating income'),
    'research_and_development': ('research and development expense', _YTD, _FY,
                                 'research and development expense'),
    'selling_general_and_administrative': ('selling, general and administrative expense', _YTD, _FY,
                                           'selling, general and administrative expense'),
    'share_repurchases': ('payments for repurchase of common stock',
                          'Cash paid for common-stock repurchases as filed; year-to-date.',
                          'Cash paid for common-stock repurchases as filed; fiscal-year total.', 'share repurchases'),
    'dividends_paid': ('payments of dividends', 'Cash dividends paid as filed; year-to-date.',
                       'Cash dividends paid as filed; fiscal-year total.', 'dividends paid'),
    'long_term_debt': ('long-term debt, including any current portion', _DEBT, _DEBT, 'long-term debt'),
    'long_term_debt_current': ('current portion of long-term debt', _DEBT, _DEBT,
                               'current portion of long-term debt'),
    'long_term_debt_noncurrent': ('long-term debt, excluding current portion', _DEBT, _DEBT,
                                  'noncurrent long-term debt'),
    'current_marketable_securities': (
        'current marketable securities', 'Current securities as filed; non-current investments are not included.',
        'Current securities as filed; non-current investments are not included.', 'current marketable securities'),
}
# Stand-ins (#1217), the one declaration of the concept set: a filing that reports revenue only under the utility
# total concept, or profit only including noncontrolling interests, shows that figure on its own labelled line. A
# stand-in is retained and shown only for a period whose standard figure (the named anchor metric) is absent, and
# is never a limitation when absent. Other utility revenue concepts (electric-only, gas-only) are partial and are
# deliberately not mapped. metric -> (tag, line label, quarter note, fiscal-year note, gap name, standard metric)
_FALLBACKS = {
    'regulated_operating_revenue': (
        'RegulatedAndUnregulatedOperatingRevenue', 'regulated and unregulated operating revenue',
        'Utility operating revenue as filed under its own concept; not the standard revenue line and not '
        'substituted for it. Year-to-date as filed; not a single-quarter amount.',
        'Utility operating revenue as filed under its own concept; not the standard revenue line and not '
        'substituted for it. Fiscal-year total as filed in the annual report.',
        'regulated and unregulated operating revenue', 'revenues'),
    'profit_loss': (
        'ProfitLoss', 'profit (loss) including noncontrolling interests',
        'Includes the share attributable to noncontrolling interests; not net income attributable to the parent '
        'and not substituted for it. Year-to-date as filed; not a single-quarter amount.',
        'Includes the share attributable to noncontrolling interests; not net income attributable to the parent '
        'and not substituted for it. Fiscal-year total as filed in the annual report.',
        'profit including noncontrolling interests', 'net_income'),
}
_DURATIONS_V4 = _DURATIONS | {'operating_income', 'research_and_development',
                              'selling_general_and_administrative', 'share_repurchases', 'dividends_paid',
                              *_FALLBACKS, 'gross_profit'}
_SIGNED_V4 = _SIGNED | {'operating_income', 'profit_loss'}
# Net-debt components (#1110, #1196): retained and verified like any key-metric row, never a line or gap of their
# own; each is shown as a cited line only when the block's figure adds or checks it (_net_debt_parts).
_SHORT = 'Carrying amount as filed at the period end.'
_GATE = {'commercial_paper': 'commercial paper', 'short_term_borrowings': 'short-term borrowings',
         'other_short_term_borrowings': 'other short-term borrowings', 'debt_current': 'current debt'}
_COMPONENT_LIMITS = {
    **{m: _SHORT for m in _GATE},
    'debt_current': ("Carrying amount as filed. The issuer's current debt line, which can include the current "
                     'portion of long-term debt, short-term borrowings and other current obligations.')}
# Derived-metric operands (#1395): retained and verified like any key-metric row, never a line or gap of their own.
_OPERANDS = {'gross_profit': 'gross profit'}
_RETAINED = frozenset(_METRICS_V4) | frozenset(_GATE) | frozenset(_FALLBACKS) | frozenset(_OPERANDS)
# Two-tag metrics: the earlier tag wins within the top-ranked filing; each line names its own concept.
_TAG_ORDER = {'dividends_paid': ('PaymentsOfDividendsCommonStock', 'PaymentsOfDividends'),
              'current_marketable_securities': ('MarketableSecuritiesCurrent', 'ShortTermInvestments')}
_TAG_LABELS = {'PaymentsOfDividendsCommonStock': 'payments of dividends on common stock',
               'PaymentsOfDividends': 'payments of dividends',
               'MarketableSecuritiesCurrent': 'current marketable securities',
               'ShortTermInvestments': 'short-term investments'}


def concept_label(metric, tag):
    """The concept a key-metric observation reports (None if unknown)."""
    if metric in _METRICS:
        return _METRICS[metric][0]
    if metric in _FALLBACKS:
        return _FALLBACKS[metric][1]
    if metric in _METRICS_V4:
        return _TAG_LABELS.get(tag, _METRICS_V4[metric][0])
    return _GATE.get(metric) or _OPERANDS.get(metric)


def _check(policy):
    if policy not in POLICIES:
        raise ValueError('financial_key_metric_policy_invalid')


_FIELDS = (
    'observation_id', 'schema_version', 'symbol', 'cik', 'metric', 'taxonomy',
    'tag', 'unit', 'observation_kind', 'fiscal_year', 'fiscal_period',
    'period_start', 'period_end', 'filed_date', 'accession_number', 'form_type',
    'observation_digest', 'observation_json', 'source_policy_id',
    'source_policy_review_version', 'source_policy_digest', 'source_policy_json',
)
_DATES = ('period_start', 'period_end', 'filed_date')


def _order(record):
    return record['metric'], record['period_end'], record['filed_date'], record['observation_id']


def retain_key_metric_observations(rows, *, issuer, cik, cutoff, target=None,
                                   financial_records=(), policy=POLICY, sources):
    """Retain verified facts under the receipt policy; ``sources`` are the run's verified filing sources, from which
    each operating-income record's presentation record is read (v11)."""
    _check(policy)
    date.fromisoformat(cutoff[:10])
    metrics = _RETAINED
    verified = []
    for row in rows:
        if row.symbol != issuer or row.cik != cik:
            continue
        _verify_row(row)
        if row.metric in metrics:
            verified.append(row)
    verified = _scoped_rows(verified, issuer=issuer, cik=cik, cutoff=cutoff,
        target=target, financial_records=financial_records)
    records = [{field: (getattr(row, field).isoformat()
            if field in _DATES and getattr(row, field) is not None else getattr(row, field))
            for field in _FIELDS} for row in verified]
    from stock_mates.research.report_key_metric_presentation import METRIC, presentation_record
    records = [{**r, 'presentation': presentation_record(r, sources)} if r['metric'] == METRIC else r
               for r in records]
    return tuple(sorted(records, key=_order))


def verify_key_metric_observations(records, *, issuer, cik, cutoff, target=None,
                                   financial_records=(), policy=POLICY):
    _check(policy)
    date.fromisoformat(cutoff[:10])
    records = tuple(records)
    if (records != tuple(sorted(records, key=_order))
            or len({r['observation_id'] for r in records}) != len(records)):
        raise ValueError('key_metric_order_invalid')
    rows = []
    for record in records:
        # v11: an operating-income record carries its presentation record; no other record has one.
        if set(record) != set(_FIELDS) | ({'presentation'} if record.get('metric') == 'operating_income' else set()):
            raise ValueError('key_metric_record_invalid')
        record = {field: record[field] for field in _FIELDS}
        values = {**record, **{field: date.fromisoformat(record[field])
            if record[field] is not None else None for field in _DATES}}
        row = QuarterlyKeyMetricObservationRow(**values)
        _verify_row(row)
        if row.symbol != issuer or row.cik != cik or row.metric not in _RETAINED:
            raise ValueError('key_metric_scope_invalid')
        rows.append(row)
    if tuple(rows) != _scoped_rows(rows, issuer=issuer, cik=cik,
            cutoff=cutoff, target=target, financial_records=financial_records):
        raise ValueError('key_metric_scope_invalid')
    return tuple(rows)


def presentations(records):
    """observation id -> the sealed presentation record of each operating-income record (v11)."""
    return {r['observation_id']: r['presentation'] for r in records if 'presentation' in r}


def held_facts(records):
    """What no other line may print under the operating-income tag's standard name (v11, #1605): ``facts``, the
    (accession, period start, period end, amount) of each operating-income record whose presentation is not
    verified; ``filings``, the accessions with a conflicting one, since a filing that labels the tag as another measure
    does so in every column of that row (another period's value is the same measure)."""
    held = [r for r in records if r.get('presentation', {}).get('state', 'verified') != 'verified']
    return dict(facts=frozenset((r['accession_number'], r['period_start'], r['period_end'],
                                 Decimal(str(json.loads(r['observation_json'])['value'])).normalize()) for r in held),
                filings=frozenset(r['accession_number'] for r in held if r['presentation']['state'] == 'conflicting'))


def verify_key_metric_presentation(records, *, sources):
    """Offline replay only (never on open): every presentation record against the sealed documents."""
    from stock_mates.research.report_key_metric_presentation import verify_presentation_record
    for record in records:
        if 'presentation' in record:
            verify_presentation_record(record['presentation'], record, sources)


def _held_note(presentation, block, period):
    """The stated note that replaces a conflicting operating-income line (#1605)."""
    from stock_mates.research.report_key_metric_presentation import labelled
    prefix = 'Fiscal-year operating income' if block == 'fiscal_year' else 'Operating income'
    return f"{prefix} is not shown {period}: the value tagged as operating income (loss) {labelled(presentation)}."


def _own_ids(anchors, rows):
    """Own-period rows. The period end of each filing comes from the anchors and the four anchor metrics
    only; another metric's row is kept when it ends on that period end, so a stray fact with a later
    date can never displace a filing's existing lines."""
    base = own_period_rows((*anchors, *(row for row in rows if row.metric in _METRICS)))
    ids = {row.observation_id for row in base}
    ends = {fundamental_period_key(row.observation_json): row.period_end for row in base}
    ids |= {row.observation_id for row in rows if row.metric not in _METRICS
            and ends.get(fundamental_period_key(row.observation_json)) == row.period_end}
    return ids


def _scoped_rows(rows, *, issuer, cik, cutoff, target, financial_records):
    if target is None:
        return ()  # #1129: no verified quarter, so no quarterly or fiscal-year key metrics are retained
    rows = tuple(row for row in rows if row.metric in _RETAINED)
    quarter = set(_relevant_rows(tuple(row for row in rows if row.fiscal_period != 'FY'), issuer=issuer,
        cik=cik, cutoff=cutoff, target=target, financial_records=financial_records))
    annual = set(_annual_rows(rows, issuer=issuer, cik=cik, cutoff=cutoff, target=target,
        financial_records=financial_records))
    return tuple(row for row in rows if row in quarter or row in annual)


def _annual_end(anchors, cutoff):
    """The latest verified annual period end, from the rows the annual lines select from."""
    through = date.fromisoformat(cutoff[:10])
    return max((row.period_end for row in anchors
                if row.schema_version == 'annual_fundamental_observation.v1' and row.period_end <= through),
               default=None)


def _annual_rows(rows, *, issuer, cik, cutoff, target, financial_records):
    """The 10-K's own fiscal-year key metrics, only when that year ends after the quarter target."""
    _, end, through = _target_period(target, cutoff)
    anchors = verify_scoped_observations(tuple(financial_records), issuer=issuer, cik=cik, cutoff=cutoff)
    annual_end = _annual_end(anchors, cutoff)
    if annual_end is None or annual_end <= end:
        return ()
    fiscal = [row for row in rows if row.fiscal_period == 'FY' and row.filed_date <= through]
    own = _own_ids(anchors, fiscal)
    return tuple(row for row in fiscal if row.observation_id in own and row.period_end == annual_end
                 and row.metric in _RETAINED and row.form_type in {'10-K', '10-K/A'}
                 and _stand_in_open(row, anchors))


def _label(row):
    if row.metric in _FALLBACKS:
        return _FALLBACKS[row.metric][1]
    return _GATE[row.metric] if row.metric in _GATE else _TAG_LABELS.get(row.tag, _METRICS_V4[row.metric][0])


def _limit(row, annual=False):
    if row.metric in _FALLBACKS:
        return _FALLBACKS[row.metric][3 if annual else 2]
    return _COMPONENT_LIMITS[row.metric] if row.metric in _GATE else _METRICS_V4[row.metric][2 if annual else 1]


def _stand_in_open(row, anchors):
    """False for a stand-in row whose period already has its standard figure: the quarter block's stand-in
    against a quarterly anchor on the same period end, the fiscal-year block's against an annual one. Every
    other row is open. Retention and verification both apply this, so a receipt replays identically."""
    if row.metric not in _FALLBACKS:
        return True
    schema = ('annual_fundamental_observation.v1' if row.fiscal_period == 'FY'
              else 'quarterly_fundamental_observation.v1')
    standard = _FALLBACKS[row.metric][5]
    return not any(a.metric == standard and a.schema_version == schema and a.period_end == row.period_end
                   for a in anchors)


def key_metric_evidence(row, presentation=None):
    value = json.loads(row.observation_json)['value']
    shown = {} if presentation is None else {'presentation': {'state': presentation['state'],
                                                             'reason': presentation['reason']}}
    return dict(**shown, metric=row.metric, tag=row.tag, issuer=row.symbol, cik=row.cik,
        value=value, unit=row.unit, currency='USD', shape=row.observation_kind,
        status='actual', fiscal_year=row.fiscal_year, fiscal_period=row.fiscal_period,
        period_start=row.period_start.isoformat() if row.period_start is not None else None,
        period_end=row.period_end.isoformat(), form=row.form_type, accession=row.accession_number,
        observation_id=row.observation_id, observation_digest=row.observation_digest,
        source_policy_digest=row.source_policy_digest, comparability_limit=_limit(row),
        citation_id=financial_citation_id(row))


def key_metric_line(row):
    evidence = key_metric_evidence(row)
    period = (f"fiscal year-to-date {evidence['period_start']} through {evidence['period_end']}"
              if row.observation_kind == 'ytd' else f"as of {evidence['period_end']}")
    return (f"Reported {_label(row)}, {period} "
            f"(FY{row.fiscal_year} {row.fiscal_period} filing): {evidence['value']} {row.unit}. "
            f"[{evidence['citation_id']}]")


def _target_period(target, cutoff):
    try:
        if set(target) != {'period_start', 'period_end'}:
            raise ValueError
        start = date.fromisoformat(target['period_start'])
        end = date.fromisoformat(target['period_end'])
        through = date.fromisoformat(cutoff[:10])
        # Preserve the established native target contract, measured in elapsed days.
        if start > end or (end-start).days not in range(69, 111) or end > through:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ValueError('key_metric_target_invalid') from None
    return start, end, through


def _target_eligible(row, start, end):
    return (row.metric in _RETAINED and row.period_end == end
        and (row.metric not in _DURATIONS_V4
            or (row.period_start <= start
                and (row.fiscal_period != 'Q1' or row.period_start == start))))


def _relevant_rows(rows, *, issuer, cik, cutoff, target, financial_records):
    start, end, through = _target_period(target, cutoff)
    anchors = verify_scoped_observations(tuple(financial_records), issuer=issuer, cik=cik, cutoff=cutoff)
    # Establish own periods before removing off-target or start-ineligible facts.
    filed = tuple(row for row in rows if row.filed_date <= through)
    own = _own_ids(anchors, filed)
    eligible = {row.observation_id for row in filed
                if row.observation_id in own and _target_eligible(row, start, end) and _stand_in_open(row, anchors)}
    return tuple(row for row in rows if row.observation_id in eligible
        or (row.period_end == end and row.filed_date > through and _stand_in_open(row, anchors)))


def _top(candidates, rank, metric):
    """The best-ranked filing's rows; a two-tag metric keeps only its preferred tag present."""
    top = [row for row in candidates if rank(row) == max(map(rank, candidates))] if candidates else []
    order = _TAG_ORDER.get(metric)
    if top and order:
        best = min(order.index(row.tag) for row in top)
        top = [row for row in top if order.index(row.tag) == best]
    return top


def select_key_metrics(records, *, issuer, cik, cutoff, target, industry_sic, financial_records=(), policy=POLICY):
    """``industry_sic`` is the verified company context's SIC code, or None when unknown."""
    from decimal import Decimal
    _check(policy)
    if target is None:
        # #1129: no verified quarter; financial period v5 states the omission.
        verify_key_metric_observations(records, issuer=issuer, cik=cik, cutoff=cutoff, target=None,
            financial_records=financial_records, policy=policy)
        return dict(selected={metric: None for metric in _METRICS_V4}, lines=[], evidence=[], limitations=[],
                    later_observation_ids=[])
    start, end, through = _target_period(target, cutoff)
    financial_records = tuple(financial_records)
    verified = verify_key_metric_observations(records, issuer=issuer, cik=cik, cutoff=cutoff,
        target=target, financial_records=financial_records, policy=policy)
    anchors = verify_scoped_observations(tuple(financial_records), issuer=issuer, cik=cik, cutoff=cutoff)
    held = presentations(records)
    # A partial filing can carry only comparative key metrics. Its existing
    # revenue/net-income facts still anchor the filing's own fiscal period.
    # Fiscal-year rows never enter the quarter selection.
    quarter = tuple(row for row in verified if row.filed_date <= through and row.fiscal_period != 'FY')
    own = _own_ids(anchors, quarter)
    rows = [row for row in quarter if row.observation_id in own]
    selected = {}; lines = []; evidence = []; limitations = []; reasons = {}
    for metric in _METRICS_V4:
        duration = metric in _DURATIONS_V4
        candidates = [row for row in rows if row.metric == metric and _target_eligible(row, start, end)]
        top = _top(candidates, lambda row: (row.form_type == '10-Q/A', row.filed_date), metric)
        values = {json.loads(row.observation_json)['value'] for row in top}
        # Decimal equality, rather than lexical spelling, defines a conflicting value.
        reason = ('unavailable' if not top else 'conflicting'
                  if len({Decimal(v) for v in values}) > 1 else None)
        row = min(top, key=lambda row: row.observation_id) if reason is None else None
        if row is not None and metric not in _SIGNED_V4 and Decimal(next(iter(values))) < 0:
            row = None; reason = 'sign_invalid'
        presentation = held.get(row.observation_id) if row is not None else None
        if presentation is not None and presentation['state'] == 'conflicting':
            selected[metric] = None; reasons[metric] = 'presentation_conflicting'
            limitations.append(_held_note(presentation, 'quarter', f'for fiscal year-to-date ending {end.isoformat()}'))
            continue
        selected[metric] = row.observation_id if row is not None else None
        reasons[metric] = reason
        if row is None:
            period = ('fiscal year-to-date ending ' if duration else 'as of ') + end.isoformat()
            name = _METRICS_V4[metric][3]
            limitations.append(f"Verified {name} is {reason} for {period}.")
        else:
            lines.append(key_metric_line(row)); evidence.append(key_metric_evidence(row, presentation))
    _debt_parts_gap(limitations, selected, reasons, 'Verified long-term debt is unavailable for as of ',
                    'Verified long-term debt', f'as of {end.isoformat()}')
    _stand_ins(dict(selected=selected, lines=lines, evidence=evidence, limitations=limitations),
               [row for row in rows if row.metric in _FALLBACKS and _target_eligible(row, start, end)],
               # quarter rows share one period end and are year-to-date, so the value alone decides a conflict
               rank=lambda row: (row.form_type == '10-Q/A', row.filed_date), shape=lambda row: ('', _value_of(row)),
               shown=lambda row: (key_metric_line(row), key_metric_evidence(row)),
               gap=lambda name, reason: f"Verified {name} is {reason} for fiscal year-to-date ending {end.isoformat()}.")
    by_id = {row.observation_id: row for row in rows}
    gate = [row for row in rows if row.metric in _GATE and _target_eligible(row, start, end)]
    _net_debt(dict(selected=selected, lines=lines, evidence=evidence, limitations=limitations),
              {m: by_id.get(i) for m, i in selected.items()}, reasons, gate, industry_sic,
              at=f'as of {end.isoformat()}', filing=lambda row: f'FY{row.fiscal_year} {row.fiscal_period} filing',
              shown=lambda row: (key_metric_line(row), key_metric_evidence(row)))
    result = dict(selected=selected, lines=lines, evidence=evidence, limitations=limitations,
        later_observation_ids=sorted(row.observation_id for row in verified if row.filed_date > through))
    annual_end = _annual_end(anchors, cutoff)
    if annual_end is not None and annual_end > end:
        result['annual'] = _select_annual(verified, annual_end, industry_sic, held)
    return result


def _select_annual(rows, annual_end, industry_sic, held):
    """One fiscal-year line or gap per metric from the retained 10-K rows."""
    from decimal import Decimal
    end = annual_end.isoformat()
    result = dict(selected={}, lines=[], evidence=[], limitations=[])
    reasons = {}; chosen = {}
    for metric in _METRICS_V4:
        duration = metric in _DURATIONS_V4
        candidates = [row for row in rows if row.fiscal_period == 'FY' and row.metric == metric]
        top = _top(candidates, lambda row: (row.form_type == '10-K/A', row.filed_date), metric)
        shapes = {(row.period_start, Decimal(json.loads(row.observation_json)['value'])) for row in top}
        reason = 'unavailable' if not top else 'conflicting' if len(shapes) > 1 else None
        row = min(top, key=lambda row: row.observation_id) if reason is None else None
        if row is not None and metric not in _SIGNED_V4 and next(iter(shapes))[1] < 0:
            row = None; reason = 'sign_invalid'
        presentation = held.get(row.observation_id) if row is not None else None
        if presentation is not None and presentation['state'] == 'conflicting':
            result['selected'][metric] = None; reasons[metric] = 'presentation_conflicting'; chosen[metric] = None
            result['limitations'].append(_held_note(presentation, 'fiscal_year', f'for the fiscal year ended {end}'))
            continue
        result['selected'][metric] = row.observation_id if row is not None else None
        reasons[metric] = reason; chosen[metric] = row
        name = _METRICS_V4[metric][3]
        if row is None:
            period = ('for the fiscal year ended ' if duration else 'as of the fiscal year end ') + end
            result['limitations'].append(f"Verified fiscal-year {name} is {reason} {period}.")
            continue
        line, item = _annual_line(row, presentation)
        result['lines'].append(line); result['evidence'].append(item)
    _debt_parts_gap(result['limitations'], result['selected'], reasons,
                    'Verified fiscal-year long-term debt is unavailable as of the fiscal year end ',
                    'Verified fiscal-year long-term debt', f'as of the fiscal year end {end}')
    _stand_ins(result, [row for row in rows if row.fiscal_period == 'FY' and row.metric in _FALLBACKS],
               rank=lambda row: (row.form_type == '10-K/A', row.filed_date),
               shape=lambda row: (row.period_start, _value_of(row)), shown=_annual_line,
               gap=lambda name, reason: f"Verified fiscal-year {name} is {reason} for the fiscal year ended {end}.")
    gate = [row for row in rows if row.fiscal_period == 'FY' and row.metric in _GATE and row.period_end == annual_end]
    _net_debt(result, chosen, reasons, gate, industry_sic, at=f'as of the fiscal year end {end}',
              filing=lambda row: f'FY{row.fiscal_year} annual report', shown=_annual_line)
    return result


def _debt_parts_gap(limitations, selected, reasons, gap_prefix, name, at):
    """v10 (#1131): an unavailable total long-term debt whose current and noncurrent portions are both printed is
    stated as available only in parts, never as an unavailable figure the block's own lines and net-cash sum contradict."""
    if reasons.get('long_term_debt') != 'unavailable' or not (
            selected.get('long_term_debt_current') and selected.get('long_term_debt_noncurrent')):
        return
    [index] = [i for i, line in enumerate(limitations) if line.startswith(gap_prefix)]
    limitations[index] = (f'{name} is not available as one total {at}; its current and noncurrent portions are shown '
                          'as separate lines.')


def _value_of(row):
    return Decimal(json.loads(row.observation_json)['value'])


def _stand_ins(block, candidates, *, rank, shape, shown, gap):
    """The stand-in lines of one block (#1217). Only rows retained for a period without its standard figure
    arrive, so no candidates means nothing to say: no line, no selected key, no limitation. A conflicting or
    negative-revenue stand-in is stated as a gap, because the standard figure is absent too."""
    for metric, (_, _, _, _, name, _) in _FALLBACKS.items():
        top = _top([row for row in candidates if row.metric == metric], rank, metric)
        if not top:
            continue
        shapes = {shape(row) for row in top}
        row = min(top, key=lambda row: row.observation_id) if len(shapes) == 1 else None
        reason = 'conflicting' if row is None else (
            'sign_invalid' if metric not in _SIGNED_V4 and _value_of(row) < 0 else None)
        if reason is not None:
            block['limitations'].append(gap(name, reason))
            continue
        line, item = shown(row)
        block['selected'][metric] = row.observation_id
        block['lines'].append(line); block['evidence'].append(item)


def _annual_line(row, presentation=None):
    """One fiscal-year line and its evidence."""
    end = row.period_end.isoformat()
    item = {**key_metric_evidence(row, presentation), 'comparability_limit': _limit(row, annual=True)}
    period = (f"for the fiscal year {item['period_start']} through {end}" if row.observation_kind == 'ytd'
              else f"as of the fiscal year end {end}")
    return (f"Reported {_label(row)}, {period} (FY{row.fiscal_year} annual report): "
            f"{item['value']} {row.unit}. [{item['citation_id']}]"), item


NET_DEBT_CALCULATION = 'net-debt-calculation.v2'
NET_DEBT_METRIC = 'net_cash_net_debt'
_NONE_NOTE = 'No commercial paper or short-term borrowings are reported in this filing.'
_LEASE_NOTE = 'Lease liabilities are not included.'
_AS_FILED_NOTE = ('Current debt is as filed and may include other current obligations (such as current lease '
                  'liabilities).')
_ST_ORDER = ('commercial_paper', 'short_term_borrowings', 'other_short_term_borrowings')
_FILINGS = 'its figures come from different filings'


def industry_sic(company_context):
    """The SIC code of the identity the verified company context records (None without a context or code).

    The identity's own code, not the planner-visible industry block: preparation fetches the identity seconds
    after the report's cutoff, so that block withholds it as observed after the cutoff on almost every new
    report. SIC is coarse and near-static, and here it only decides a figure or the stated gap, never a value
    (owner decision, #1110)."""
    return (company_context.get('issuer') or {}).get('sic') if isinstance(company_context, dict) else None


def _finance_sic(sic):
    """True for SIC 6000-6499 (banks, credit, brokers, insurers), False otherwise, None when unknown."""
    import re
    if not isinstance(sic, str) or not re.fullmatch(r'[0-9]{4}', sic):
        return None
    return 6000 <= int(sic) <= 6499


def _value(row):
    from decimal import Decimal
    return Decimal(json.loads(row.observation_json)['value'])


def _components(gate, cash):
    """The operand filing's own component rows (metric -> row), or a gap reason.

    Components come only from the filing that holds the cash and debt operands. Another own filing for the same
    period end that tags a component differently, or tags a non-zero one the operand filing omits, is a gap, so an
    amendment or an older filing can never be silently dropped (v5's any-filing safety, kept)."""
    from decimal import Decimal
    own, others = {}, {}
    for row in gate:
        if row.period_end != cash.period_end:
            continue
        target = own if row.accession_number == cash.accession_number else others.setdefault(row.accession_number, {})
        target.setdefault(row.metric, []).append(row)
    chosen = {}
    for metric, rows in own.items():
        values = {_value(row) for row in rows}
        if len(values) > 1 or min(values) < 0:
            return None, 'its short-term borrowing or current debt figures are not verified'
        chosen[metric] = min(rows, key=lambda row: row.observation_id)
    for filing in others.values():
        for metric, rows in filing.items():
            values = {_value(row) for row in rows}
            # An omitted tag reads as zero, so another filing's zero agrees and a non-zero one does not.
            if values != ({_value(chosen[metric])} if metric in chosen else {Decimal(0)}):
                return None, _FILINGS
    return chosen, None


def _net_debt_parts(chosen, reasons, gate, industry_sic):
    """The operands, roles and basis of one block's figure, or the gap reason. Never a partial figure.

    Roles: cash, securities, debt (added), short_term (added), check (cited and bound, never added)."""
    finance = _finance_sic(industry_sic)
    if finance is None:
        return None, "the issuer's industry classification is unavailable"
    if finance:
        return None, 'it is not calculated for banks, brokers or insurers'
    cash, securities = chosen.get('cash_and_equivalents'), chosen.get('current_marketable_securities')
    if cash is None:
        return None, 'cash and cash equivalents are unavailable'
    if securities is None and reasons.get('current_marketable_securities') != 'unavailable':
        return None, 'current marketable securities are not verified'  # conflicting or sign_invalid
    current, noncurrent, total = (chosen.get(m) for m in
                                  ('long_term_debt_current', 'long_term_debt_noncurrent', 'long_term_debt'))
    # The balance-sheet pair first; the total includes the current portion, so it is never added to either part.
    if current is not None and noncurrent is not None:
        basis, debt = 'current_plus_noncurrent', [current, noncurrent]
    elif total is not None:
        basis, debt = 'total', [total]
    else:
        return None, 'no complete long-term debt figure is available'
    head = [cash, *([securities] if securities is not None else []), *debt]
    if len({row.accession_number for row in head}) != 1 or len({row.period_end for row in head}) != 1:
        return None, _FILINGS
    parts, reason = _components(gate, cash)
    if parts is None:
        return None, reason
    # Short-term borrowings (#1196). A zero tag is absent. Commercial paper and other short-term borrowings are
    # siblings and are summed; short-term borrowings beside either is their total only when it equals them exactly
    # (real filings use it both as that total and as a separate line), otherwise the overlap is unresolved.
    short = {m: parts[m] for m in _ST_ORDER if m in parts and _value(parts[m]) != 0}
    if 'short_term_borrowings' in short and len(short) > 1:
        others = [short[m] for m in _ST_ORDER if m != 'short_term_borrowings' and m in short]
        if _value(short['short_term_borrowings']) != sum(_value(row) for row in others):
            return None, 'its short-term borrowing lines overlap and cannot be added without double counting'
        added, checks = [short['short_term_borrowings']], others
    else:
        added, checks = list(short.values()), []
    amount = sum((_value(row) for row in added), 0)
    if basis == 'total' and amount:
        return None, 'its total long-term debt may already include its short-term borrowings'
    roles = ['cash', *(['securities'] if securities is not None else []), *(['debt'] * len(debt))]
    current_debt = parts.get('debt_current')
    if current_debt is None:
        return (head + added + checks, roles + ['short_term'] * len(added) + ['check'] * len(checks),
                basis, securities is not None), None
    # Current debt is an issuer-specific bucket, so it is never added on top of its parts: it is a check when it
    # equals them, and (owner decision Q2) the whole current figure when it is larger. A total already holds the
    # current portion, so current debt cannot be split from it.
    if basis == 'total' or _value(current_debt) < _value(current) + amount:
        return None, 'its current debt does not reconcile with its separately tagged parts'
    if _value(current_debt) == _value(current) + amount:
        return (head + added + checks + [current_debt],
                roles + ['short_term'] * len(added) + ['check'] * (len(checks) + 1), basis, securities is not None), None
    operands = [cash, *([securities] if securities is not None else []), current_debt, noncurrent, current,
                *added, *checks]
    return (operands, roles + ['check'] * (1 + len(added) + len(checks)), 'debt_current_plus_noncurrent',
            securities is not None), None


def _detail(basis, rows, roles):
    """The debt part of the line: its basis and every added or checking component."""
    money = lambda row: f'{format(_value(row), "f")} USD'
    debt = [r for r, role in zip(rows, roles) if role == 'debt']
    added = [r for r, role in zip(rows, roles) if role == 'short_term']
    checks = [r for r, role in zip(rows, roles) if role == 'check']
    if basis == 'debt_current_plus_noncurrent':
        # Checks: the current portion, the borrowings counted inside current debt, then a reconciled total's parts.
        current, borrowings = checks[0], checks[1:]
        total = [r for r in borrowings if r.metric == 'short_term_borrowings']
        counted = total or borrowings
        text = (f'current debt as filed {money(debt[0])} plus noncurrent portion {money(debt[1])}; current debt '
                f'exceeds the current portion of long-term debt {money(current)}')
        if counted:
            text += ' plus ' + ' plus '.join(f'{_label(r)} {money(r)}' for r in counted)
        if total and len(borrowings) > 1:
            text += ', which equal ' + ' plus '.join(f'{_label(r)} {money(r)}' for r in borrowings if r not in total)
        return text
    text = (f'current portion of long-term debt {money(debt[0])} plus noncurrent portion {money(debt[1])}'
            if basis == 'current_plus_noncurrent' else 'long-term debt total, including any current portion')
    if added:
        text += ', plus ' + ' plus '.join(f'{_label(r)} {money(r)}' for r in added)
    short_checks = [r for r in checks if r.metric != 'debt_current']
    if short_checks:
        text += ', which equal ' + ' plus '.join(f'{_label(r)} {money(r)}' for r in short_checks)
    current_debt = [r for r in checks if r.metric == 'debt_current']
    if current_debt:
        text += (f'; current debt as filed, {money(current_debt[0])}, equals the current portion'
                 + (' plus these borrowings' if added else ''))
    return text


def _net_debt(block, chosen, reasons, gate, industry_sic, *, at, filing, shown):
    """Append one block's component lines, net cash / net debt line and evidence, or its one gap line."""
    from stock_mates.research.canonical import canonical_json_digest_v1
    parts, reason = _net_debt_parts(chosen, reasons, gate, industry_sic)
    if parts is None:
        block['limitations'].append(f'Net cash or net debt is not calculated {at}: {reason}.')
        return
    operands, roles, basis, with_securities = parts
    # Components are cited by their own lines, shown only beside the figure that adds or checks them.
    for row in operands:
        if row.metric in _GATE:
            line, item = shown(row)
            block['lines'].append(line); block['evidence'].append(item)
    inputs = [next(e for e in block['evidence'] if e['observation_id'] == row.observation_id) for row in operands]
    cash = _value(operands[0]); securities = _value(operands[1]) if with_securities else 0
    debt = sum((_value(row) for row, role in zip(operands, roles) if role in ('debt', 'short_term')), 0)
    result = debt - cash - securities
    label = 'net_debt' if result > 0 else 'net_cash' if result < 0 else 'zero'
    value = format(abs(result), 'f')
    identity = canonical_json_digest_v1('report-net-debt-calculation.v2', {
        'calculation_version': NET_DEBT_CALCULATION, 'basis': basis, 'result': format(result, 'f'), 'label': label,
        'inputs': [{'observation_id': i['observation_id'], 'observation_digest': i['observation_digest'], 'role': role}
                   for i, role in zip(inputs, roles)]})
    row = operands[0]
    item = dict(metric=NET_DEBT_METRIC, calculation_version=NET_DEBT_CALCULATION, calculation_id=identity,
        citation_id=identity, basis=basis, securities_included=with_securities, label=label,
        result=format(result, 'f'), value=value, unit='USD', currency='USD', issuer=row.symbol, cik=row.cik,
        fiscal_year=row.fiscal_year, fiscal_period=row.fiscal_period, period_end=row.period_end.isoformat(),
        form=row.form_type, accession=row.accession_number, inputs=inputs, roles=list(roles))
    amount = {'net_debt': f'net debt {at}', 'net_cash': f'net cash {at}',
              'zero': f'net cash or net debt {at}'}[label]
    figure = f'{value} USD' if label != 'zero' else '0 USD (neither net cash nor net debt)'
    sources = f"cash and cash equivalents {inputs[0]['value']} USD"
    if with_securities:
        sources += f" plus current marketable securities {inputs[1]['value']} USD"
    line = (f'Calculated {amount} ({filing(row)}): {figure}, from {sources}, '
            f'less debt {format(debt, "f")} USD ({_detail(basis, operands, roles)}).')
    if not with_securities:
        line += ' Current marketable securities are not reported in this filing and are not subtracted.'
    if basis == 'debt_current_plus_noncurrent':
        note = _AS_FILED_NOTE  # current debt as filed may hold current leases; never claim they are excluded
    elif any(r.metric in _GATE and role == 'short_term' for r, role in zip(operands, roles)):
        note = _LEASE_NOTE
    else:
        note = f'{_NONE_NOTE} {_LEASE_NOTE}'
    block['lines'].append(f'{line} {note} [{identity}]')
    block['evidence'].append(item)


def key_metric_receipt_bound(records):
    """Cover retained facts plus duplicated selected evidence, lines and native claims."""
    return 16 * len(canonical_json_bytes_v1(list(records))) + 64 * 1024
