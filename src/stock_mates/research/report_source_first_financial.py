"""#860 reuse of verified own-period fundamental observations; no new schema."""

from __future__ import annotations

from datetime import date
import json
import re

from stock_mates.financials.periods import fundamental_period_key
from stock_mates.research.canonical import canonical_json_digest_v1
from stock_mates.storage.fundamental_history import _verify_row as verify_annual_row
from stock_mates.storage.models import (
    AnnualFundamentalObservationRow, QuarterlyFundamentalObservationRow,
)
from stock_mates.storage.quarterly_fundamental import _verify_row as verify_quarterly_row


_COMMON_FIELDS = (
    "observation_id", "schema_version", "symbol", "cik", "metric", "taxonomy",
    "tag", "unit", "period_start", "period_end", "filed_date",
    "accession_number", "form_type", "observation_digest", "observation_json",
    "source_policy_id", "source_policy_review_version", "source_policy_digest",
    "source_policy_json",
)
_QUARTERLY_FIELDS = (
    "observation_kind", "fiscal_year", "fiscal_period", "inclusive_duration_days",
)
_DATE_FIELDS = ("period_start", "period_end", "filed_date")
# report-total-revenue.v2, the only version since #1185.
TOTAL_REVENUE_POLICY = 'report-total-revenue.v2'


def revenue_priority(row, policy):
    priority = ({'Revenues':3, 'RevenuesNetOfInterestExpense':2,
                 'RevenueFromContractWithCustomerExcludingAssessedTax':1}
                if policy == TOTAL_REVENUE_POLICY else
                {'Revenues':2, 'RevenuesNetOfInterestExpense':1})
    return (priority.get(row.tag,0)
            if row.metric=='revenues' and row.taxonomy=='us-gaap' else 0)


def qualify_revenue_line(row, line, policy):
    if policy is None:
        return line
    if policy != TOTAL_REVENUE_POLICY:
        raise ValueError('financial_revenue_policy_invalid')
    if (row.metric=='revenues' and row.taxonomy=='us-gaap'
            and row.tag=='RevenueFromContractWithCustomerExcludingAssessedTax'):
        return financial_statement(row)+' This is revenue from contracts with customers, excluding assessed tax.'
    return line


def _record(row) -> dict:
    verify = (verify_annual_row if isinstance(row, AnnualFundamentalObservationRow)
              else verify_quarterly_row)
    verify(row)
    fields = _COMMON_FIELDS + (_QUARTERLY_FIELDS if isinstance(
        row, QuarterlyFundamentalObservationRow) else ())
    return {field: (getattr(row, field).isoformat() if field in _DATE_FIELDS
                    else getattr(row, field)) for field in fields}


def retain_scoped_observations(rows, *, issuer: str, cik: str, cutoff: str) -> tuple[dict, ...]:
    """Retain all verified cutoff-eligible financial rows for source-free selection."""
    through = date.fromisoformat(cutoff[:10])
    selected = tuple(row for row in rows if row.symbol == issuer and row.cik == cik
                     and row.metric in {"revenues", "net_income"}
                     and row.filed_date <= through)
    records = tuple(_record(row) for row in selected)
    return tuple(sorted(records, key=lambda record: (
        record["metric"], record["period_end"], record["filed_date"],
        record["observation_id"],
    )))


def verify_scoped_observations(records: tuple[dict, ...], *, issuer: str,
                               cik: str, cutoff: str):
    expected = tuple(sorted(records, key=lambda record: (
        record["metric"], record["period_end"], record["filed_date"],
        record["observation_id"],
    )))
    if records != expected or len({item["observation_id"] for item in records}) != len(records):
        raise ValueError("scoped_financial_order_invalid")
    through = date.fromisoformat(cutoff[:10])
    rows = []
    for record in records:
        quarterly = record.get("schema_version") == "quarterly_fundamental_observation.v1"
        if set(record) != set(_COMMON_FIELDS + (_QUARTERLY_FIELDS if quarterly else ())):
            raise ValueError("scoped_financial_record_invalid")
        values = {**record, **{field: date.fromisoformat(record[field])
                               for field in _DATE_FIELDS}}
        row = (QuarterlyFundamentalObservationRow if quarterly
               else AnnualFundamentalObservationRow)(**values)
        (verify_quarterly_row if quarterly else verify_annual_row)(row)
        if (row.symbol != issuer or row.cik != cik
                or row.metric not in {"revenues", "net_income"}
                or row.filed_date > through):
            raise ValueError("scoped_financial_scope_invalid")
        rows.append(row)
    return tuple(rows)


def financial_citation_id(row) -> str:
    return canonical_json_digest_v1("report-source-first-financial-citation.v1", {
        "observation_id": row.observation_id,
        "observation_digest": row.observation_digest,
    })


def financial_evidence(row) -> dict:
    payload = json.loads(row.observation_json)
    return {
        "metric": row.metric, "value": payload["value"], "unit": row.unit,
        "fiscal_year": payload["fiscal_year"],
        "fiscal_period": payload["fiscal_period"],
        "period_start": row.period_start.isoformat(),
        "period_end": row.period_end.isoformat(),
        "form": row.form_type, "accession": row.accession_number,
        "observation_id": row.observation_id,
        "observation_digest": row.observation_digest,
        "source_policy_digest": row.source_policy_digest,
    }


def financial_statement(row) -> str:
    period = fundamental_period_key(row.observation_json).removeprefix(
        "issuer-fiscal:").upper().replace("-", " ")
    label = "revenue" if row.metric == "revenues" else "net income"
    evidence = financial_evidence(row)
    return (f"Reported {label} for {period}: {evidence['value']} {row.unit}. "
            f"[{financial_citation_id(row)}]")

# The exact accounting-concept labels of the quarter lines (#875). Filing captions are not shown (#1107).
CANONICAL_LABELS = {
    'Revenues': 'Revenue',
    'RevenuesNetOfInterestExpense': 'Revenue, net of interest expense',
    'SalesRevenueNet': 'Sales revenue, net',
    'RevenueFromContractWithCustomerExcludingAssessedTax': 'Revenue from contracts with customers, excluding assessed tax',
    'RevenueFromContractWithCustomerIncludingAssessedTax': 'Revenue from contracts with customers, including assessed tax',
    'NetIncomeLoss': 'Net income (loss) attributable to parent',
}


def canonical_financial_statement(row) -> str:
    """The quarter line under the canonical concept label; its only citation is the observation."""
    from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
    from stock_mates.research.prompts import answer_has_safety_issues
    if row.tag not in CANONICAL_LABELS:
        raise ValueError('financial_line_invalid')
    period = fundamental_period_key(row.observation_json).removeprefix('issuer-fiscal:').upper().replace('-', ' ')
    line = (f"Reported {CANONICAL_LABELS[row.tag]} for {period}: {financial_evidence(row)['value']} {row.unit}. "
            f"[{financial_citation_id(row)}]")
    if (re.findall(r'\[([^\[\]]+)\]', line) != [financial_citation_id(row)]
            or answer_has_safety_issues(line + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)):
        raise ValueError('financial_line_invalid')
    return line


def financial_concept_evidence(item, records):
    """Recover concept metadata from the exact receipt-bound observation, never narrative text."""
    from stock_mates.research.report_key_metrics import concept_label
    found = [r for r in records if r['observation_id'] == item.get('observation_id')
             and r['observation_digest'] == item.get('observation_digest')
             and r['accession_number'] == item.get('accession')]
    if len(found) != 1:
        raise ValueError('financial_line_binding_invalid')
    row = found[0]
    expected = json.loads(row['observation_json'])
    if any(item.get(k) != expected.get(source) for k, source in
           (('value', 'value'), ('metric', 'metric'), ('unit', 'unit'))):
        raise ValueError('financial_line_binding_invalid')
    return {**item, 'taxonomy': row['taxonomy'], 'tag': row['tag'],
            'concept': CANONICAL_LABELS.get(row['tag'], concept_label(row['metric'], row['tag']) or row['tag'])}


def annual_financial_evidence(row):
    """Own-period labels only when the observation establishes them; SEC fy labels its filing.

    A calendar frame establishes a fiscal year only for an exact calendar-year
    duration. Non-calendar/52-week years need issuer-specific fiscal evidence
    not carried by these rows, so retain their exact dates and an unknown year.
    """
    item=financial_evidence(row)
    year=row.period_end.year
    own_year=(year if json.loads(row.observation_json).get('frame')==f'CY{year}'
              and row.period_start==date(year,1,1) and row.period_end==date(year,12,31) else None)
    return {**item,'filing_fiscal_year':item['fiscal_year'],'filing_fiscal_period':item['fiscal_period'],
            'fiscal_year':own_year,'fiscal_period':'FY'}


def annual_comparison_evidence(current, prior):
    """Code-calculated annual percentage with both exact verified source observations."""
    from dataclasses import asdict
    from stock_mates.financials.comparisons import build_annual_financial_series, CALCULATION_VERSION
    from datetime import timedelta
    if (current.schema_version != 'annual_fundamental_observation.v1'
            or prior.schema_version != current.schema_version
            or any(getattr(current, k) != getattr(prior, k) for k in
                   ('metric', 'taxonomy', 'tag', 'unit', 'accession_number'))
            or current.period_start != prior.period_end + timedelta(days=1)
            or not 364 <= (current.period_end - prior.period_end).days <= 371):
        raise ValueError('financial_annual_comparison_invalid')
    series = build_annual_financial_series([current, prior])
    result = asdict(series.comparisons[0])
    if result['percentage_change'] is None:
        return None
    inputs = []
    for row in (current, prior):
        item = financial_concept_evidence(annual_financial_evidence(row), [_record(row)])
        inputs.append({**item, 'filed_at': row.filed_date.isoformat()})
    return {**result, 'calculation_version': CALCULATION_VERSION, 'metric': current.metric,
            'value': result['percentage_change'], 'unit': 'percent', 'inputs': inputs,
            'period_start': current.period_start.isoformat(), 'period_end': current.period_end.isoformat(),
            'citation_id': result['comparison_id']}


