"""Deterministic same-filing prior-year comparatives for the current-quarter financial lines (#980)."""
from __future__ import annotations

from decimal import Decimal
import json
import re

from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
from stock_mates.research.prompts import answer_has_safety_issues
from stock_mates.research.report_source_first_financial import CANONICAL_LABELS
from stock_mates.research.report_source_first_financial import (
    financial_citation_id, financial_evidence, verify_scoped_observations,
)

POLICY = 'report-financial-comparatives.v1'
# Receipts that carry the policy verify against this set, not the runtime mapping.
SECTION_POLICIES = frozenset({'report-section-writer.adaptive.v2'})
_METRICS = ('revenues', 'net_income')
_NAMES = {'revenues': 'revenue', 'net_income': 'net income'}
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
           'September', 'October', 'November', 'December')


def _filing_period(row):
    payload = json.loads(row.observation_json)
    return payload['fiscal_year'], payload['fiscal_period']


def _comparative(row, current):
    """The issuer's own prior-year column in the current line's filing: never another filing or tag."""
    return (row.schema_version == current.schema_version and row.observation_kind == 'direct_quarter'
            and (row.metric, row.taxonomy, row.tag, row.unit, row.accession_number)
                == (current.metric, current.taxonomy, current.tag, current.unit, current.accession_number)
            and 364 <= (current.period_end - row.period_end).days <= 371)


def _line(row, year, quarter):
    end = row.period_end
    line = (f"Reported {CANONICAL_LABELS[row.tag]} for FY{year - 1} {quarter}, the three months ended "
            f"{_MONTHS[end.month - 1]} {end.day}, {end.year}, as the prior-year comparative in the "
            f"FY{year} {quarter} filing: {financial_evidence(row)['value']} {row.unit}. [{financial_citation_id(row)}]")
    if (re.findall(r'\[([^\[\]]+)\]', line) != [financial_citation_id(row)]
            or answer_has_safety_issues(line + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER)):
        return None
    return line


def select_financial_comparatives(records, *, issuer, cik, cutoff, selected, policy):
    if policy != POLICY:
        raise ValueError('financial_comparative_policy_invalid')
    rows = verify_scoped_observations(tuple(records), issuer=issuer, cik=cik, cutoff=cutoff)
    by_id = {row.observation_id: row for row in rows}
    chosen = {}; lines = []; evidence = []; limitations = []
    for metric in _METRICS:
        chosen[metric] = None
        current = by_id[selected[metric]] if selected.get(metric) is not None else None
        if current is None:
            continue
        year, quarter = _filing_period(current)
        # Only 10-Q quarters with a canonical concept label can be worded; anything else stays absent.
        labelled = quarter in {'Q1', 'Q2', 'Q3'} and current.tag in CANONICAL_LABELS
        candidates = [row for row in rows if labelled and _comparative(row, current)]
        reason = ('unavailable' if not candidates else 'conflicting'
                  if len({Decimal(json.loads(row.observation_json)['value']) for row in candidates}) > 1 else None)
        row = min(candidates, key=lambda row: row.observation_id) if reason is None else None
        line = _line(row, year, quarter) if row is not None else None
        if line is None:
            limitations.append(f'Verified prior-year {_NAMES[metric]} comparative is {reason or "unavailable"} '
                               f'in the FY{year} {quarter} filing.')
            continue
        chosen[metric] = row.observation_id
        lines.append(line)
        evidence.append({**financial_evidence(row), 'fiscal_year': year - 1, 'fiscal_period': quarter,
                         'filing_fiscal_year': year, 'filing_fiscal_period': quarter,
                         'comparative_of': current.observation_id, 'citation_id': financial_citation_id(row)})
    return dict(selected=chosen, lines=lines, evidence=evidence, limitations=limitations)


def comparative_receipt_bound():
    """At most two lines, duplicated in report, answer text and native claims and citations."""
    return 64 * 1024
