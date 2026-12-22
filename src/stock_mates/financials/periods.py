"""Period identity from a verified persisted fundamental observation."""

import json


def own_period_rows(rows):
    """Keep each filing tag's latest period across all metrics and accessions.

    Callers supply verified rows for one issuer and cutoff. Anchoring across
    metrics also excludes comparative-only metrics in a partial amendment.
    """
    tagged = tuple(
        (row, fundamental_period_key(row.observation_json)) for row in rows
    )
    ends = {}
    for row, tag in tagged:
        ends[tag] = max(ends.get(tag, row.period_end), row.period_end)
    return tuple(row for row, tag in tagged if row.period_end == ends[tag])


def fundamental_period_key(observation_json: str) -> str:
    value = json.loads(observation_json)
    fiscal_year = value.get("fiscal_year")
    fiscal_period = value.get("fiscal_period")
    if not isinstance(fiscal_year, int):
        raise ValueError("persisted observation fiscal year is unavailable")
    if isinstance(fiscal_period, str) and fiscal_period in {"Q1", "Q2", "Q3", "Q4"}:
        return f"issuer-fiscal:fy{fiscal_year}-{fiscal_period.casefold()}"
    return f"issuer-fiscal:fy{fiscal_year}"
