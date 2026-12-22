"""Form-aware SEC filing selection under a shared per-symbol cap.

Used at discovery (provider) and AnalysisContext truncation so high-frequency
Form 4 rows cannot crowd sparse narrative, proxy, or ownership forms out of
the capped window.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from stock_mates.data.schemas import SecFiling

SEC_MAX_FILINGS_PER_SYMBOL = 20
# Form-aware discovery budget: reserve recent slots per family so high-frequency
# Form 4 rows cannot crowd sparse proxy/ownership/primary forms out of the
# shared per-symbol cap (measured P2-0061 overflow). Form 4 is reserved last
# when the budget is tight.
SEC_DISCOVERY_FORM_FAMILY = {
    "10-K": "10-K",
    "10-Q": "10-Q",
    "8-K": "8-K",
    "DEF 14A": "DEF 14A",
    "4": "4",
    "13F-HR": "13F-HR",
    "SC 13D": "SC 13D/G",
    "SC 13G": "SC 13D/G",
    "SCHEDULE 13D": "SC 13D/G",
    "SCHEDULE 13G": "SC 13D/G",
}
SEC_DISCOVERY_FAMILY_PRIORITY = (
    "10-K",
    "10-Q",
    "8-K",
    "DEF 14A",
    "13F-HR",
    "SC 13D/G",
    "4",
)
SEC_DISCOVERY_MIN_PER_FAMILY = 1


def filing_recency_key(filing: SecFiling) -> tuple[date, float]:
    acceptance = (
        filing.acceptance_datetime.timestamp()
        if filing.acceptance_datetime is not None
        else float("-inf")
    )
    return (filing.filing_date, acceptance)


def select_sec_filings_with_form_aware_budget(
    records: Sequence[SecFiling],
    *,
    max_filings: int = SEC_MAX_FILINGS_PER_SYMBOL,
    min_per_family: int = SEC_DISCOVERY_MIN_PER_FAMILY,
) -> list[SecFiling]:
    """Select filings under a shared cap while reserving sparse form families.

    Candidates are sorted by recency. Each present discovery family receives up
    to ``min_per_family`` of its newest filings before remaining slots fill by
    global recency. Output is re-sorted newest-first.
    """
    if max_filings <= 0 or not records:
        return []

    sorted_records = sorted(records, key=filing_recency_key, reverse=True)
    if len(sorted_records) <= max_filings:
        return list(sorted_records)

    by_family: dict[str, list[SecFiling]] = {}
    for filing in sorted_records:
        family = SEC_DISCOVERY_FORM_FAMILY.get(filing.form_type, filing.form_type)
        by_family.setdefault(family, []).append(filing)

    selected: list[SecFiling] = []
    selected_keys: set[tuple[str, str]] = set()

    def _select(filing: SecFiling) -> None:
        key = (filing.accession_number, filing.form_type)
        if key in selected_keys or len(selected) >= max_filings:
            return
        selected.append(filing)
        selected_keys.add(key)

    for family in SEC_DISCOVERY_FAMILY_PRIORITY:
        family_filings = by_family.get(family)
        if not family_filings:
            continue
        for filing in family_filings[:min_per_family]:
            _select(filing)
            if len(selected) >= max_filings:
                break
        if len(selected) >= max_filings:
            break

    # Any unexpected family names (should not appear with SEC_TARGET_FORMS) still
    # receive a reserved slot after the known priority list.
    for family, family_filings in by_family.items():
        if family in SEC_DISCOVERY_FAMILY_PRIORITY:
            continue
        for filing in family_filings[:min_per_family]:
            _select(filing)
            if len(selected) >= max_filings:
                break
        if len(selected) >= max_filings:
            break

    for filing in sorted_records:
        if len(selected) >= max_filings:
            break
        _select(filing)

    selected.sort(key=filing_recency_key, reverse=True)
    return selected
