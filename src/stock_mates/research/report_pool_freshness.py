"""Versioned, source-free narrative inventory disclosures for pool-direct reports.

This compares metadata and pool membership, never claim freshness or evidence
completeness. Admitted-source and pinned-build integrity is checked by the
native loader before this module is called.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
import re

from stock_mates.data.exceptions import FilingInventoryError, ProviderDataValidationError
from stock_mates.research.canonical import (
    canonical_json_bytes_v1, format_canonical_utc_timestamp_v1,
    parse_canonical_utc_timestamp_v1 as timestamp,
)

# report-pool-freshness.v3 (#1145), the only version: reports check 10-K and 10-Q filings only (8-K rows are
# dropped before validation). As in v2 (#1091), a partial recent page whose oldest listing is before the anchor's
# date covers the window.
FRESHNESS_POLICY = 'report-pool-freshness.v3'
POLICIES = (FRESHNESS_POLICY,)
FORMS = frozenset({'10-K', '10-K/A', '10-Q', '10-Q/A'})
MAX_ENTRIES = 256
REASONS = frozenset({'inventory_source_unconfigured', 'provider_disabled',
    'provider_unavailable', 'response_invalid', 'subject_mismatch', 'inventory_capacity'})
PHRASES = {
    'byte_omitted': 'not supplied because of the pool byte limit',
    'not_selected': 'eligible narrative was not selected into the pool',
    'policy_excluded': 'narrative sections were excluded by section policy',
    'window_excluded': 'not supplied under the annual-only amendment fallback',
    'unprocessed': 'local filing metadata exists without an admitted narrative source',
    'missing_locally': 'narrative filing is missing locally',
    'acceptance_unknown': 'acceptance time is unknown; cutoff eligibility is unverified',
}


def unknown_inventory(reason):
    if reason not in REASONS:
        raise ValueError('freshness_inventory_invalid')
    return dict(status='unavailable', reason=reason, provider=None, source=None,
                cik=None, as_of=None, older_pages=False,
                oldest_listed_filing_date=None, entries=[])


def _date(value):
    if type(value) is not str or date.fromisoformat(value).isoformat() != value:
        raise ValueError('freshness_inventory_invalid')
    return value


def _entries(entries):
    if type(entries) is not list or len(entries) > MAX_ENTRIES:
        raise ValueError('freshness_inventory_invalid')
    seen = set()
    for row in entries:
        if (type(row) is not dict or set(row) != {'form','accession','filing_date','acceptance_time'}
                or row['form'] not in FORMS or type(row['accession']) is not str
                or not re.fullmatch(r'[0-9]{10}-[0-9]{2}-[0-9]{6}', row['accession'])
                or row['accession'] in seen):
            raise ValueError('freshness_inventory_invalid')
        _date(row['filing_date'])
        if row['acceptance_time'] is not None:
            timestamp(row['acceptance_time'])
        seen.add(row['accession'])
    if entries != sorted(entries, key=lambda row: row['accession']):
        raise ValueError('freshness_inventory_invalid')
    return entries


def validate_inventory(value, *, cik=None):
    if (type(value) is not dict or set(value) != set(unknown_inventory('response_invalid'))
            or type(value['older_pages']) is not bool):
        raise ValueError('freshness_inventory_invalid')
    if value['status'] == 'unavailable':
        if value != unknown_inventory(value['reason']):
            raise ValueError('freshness_inventory_invalid')
        return value
    if (value['status'] not in {'available','partial'}
            or value['reason'] != ('older_pages_unchecked' if value['status']=='partial' else None)
            or value['older_pages'] != (value['status']=='partial')
            or value['provider'] != 'sec_edgar' or value['source'] != 'SEC submissions recent filings'
            or type(value['cik']) is not str or not re.fullmatch(r'[0-9]{10}', value['cik'])
            or int(value['cik']) == 0):
        raise ValueError('freshness_inventory_invalid')
    timestamp(value['as_of'])
    if value['oldest_listed_filing_date'] is not None:
        _date(value['oldest_listed_filing_date'])
    _entries(value['entries'])
    if cik is not None and value['cik'] != cik:
        raise FilingInventoryError('subject_mismatch')
    return value


def fetch_filing_inventory(source, *, cik, clock=None):
    """One source invocation. Only unavailable metadata degrades to disclosure."""
    if source is None:
        return unknown_inventory('inventory_source_unconfigured')
    try:
        value = source(cik)
        if type(value) is not dict:
            raise ValueError
        observed = (clock or (lambda: datetime.now(timezone.utc)))()
        # Workbench clocks historically return naive UTC.
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=timezone.utc)
        value = {**value, 'as_of': format_canonical_utc_timestamp_v1(observed)}
        if type(value.get('entries')) is list:
            # #1145: the provider lists 8-Ks too; reports check periodic filings only.
            value['entries'] = [row for row in value['entries'] if type(row) is not dict or row.get('form') in FORMS]
        return validate_inventory(value, cik=cik)
    except FilingInventoryError as error:
        return unknown_inventory(str(error) if str(error) in REASONS else 'response_invalid')
    except (ValueError, KeyError, TypeError, AttributeError, ProviderDataValidationError):
        return unknown_inventory('response_invalid')
    except Exception:
        return unknown_inventory('provider_unavailable')


def classify_pool_freshness(*, sources, cutoff, pool, inventory, local_rows, report_scope_policy=None,
                            policy=FRESHNESS_POLICY):
    """Pure replay of verified sources plus retained inventory and membership."""
    from stock_mates.research.report_planner_led_receipt import replay_pool_inputs
    if policy not in POLICIES:
        raise ValueError('freshness_policy_invalid')
    validate_inventory(inventory)
    _entries(local_rows)
    effective = timestamp(cutoff)
    anchor = max((s for s in sources if s.metadata.form=='10-K'
                  and timestamp(s.metadata.acceptance_time)<=effective),
                 key=lambda s:(timestamp(s.metadata.acceptance_time),s.metadata.accession))
    anchor_time = timestamp(anchor.metadata.acceptance_time)
    _, _, _, eligible, _ = replay_pool_inputs(sources,cutoff=cutoff,rankings={},report_scope_policy=report_scope_policy)
    source_map = {s.metadata.accession:s for s in sources}
    # Sources have already passed native provenance and pinned-build validation.
    rows = {s.metadata.accession:dict(form=s.metadata.form,accession=s.metadata.accession,
            filing_date=s.metadata.filing_date,acceptance_time=s.metadata.acceptance_time)
            for s in sources}
    origins = {key:'verified_local' for key in rows}
    mismatches = set()
    for origin, extra in (('local_metadata',local_rows),('sec_inventory',inventory['entries'])):
        for row in extra:
            key = row['accession']
            if key in rows:
                if any(rows[key][k]!=row[k] for k in ('form','acceptance_time')):
                    mismatches.add(key)
            else:
                rows[key]=row;origins[key]=origin
    counts=Counter(r['accession'] for r in pool['expanded'])
    omitted=Counter(r['accession'] for r in pool['omitted'])
    filings=[]
    annual_only='amendment_unresolved_annual_snapshot' in pool['limitations']
    for key,row in sorted(rows.items()):
        accepted=timestamp(row['acceptance_time']) if row['acceptance_time'] else None
        if accepted is not None and accepted < anchor_time:
            continue
        if accepted is None and date.fromisoformat(row['filing_date']) < anchor_time.date():
            continue
        if (accepted is not None and accepted > effective
                or accepted is None and date.fromisoformat(row['filing_date']) > effective.date()):
            state='after_cutoff'
        elif accepted is None:
            state='acceptance_unknown'
        elif counts[key]:
            state='in_pool'
        elif omitted[key]:
            state='byte_omitted'
        elif key not in source_map:
            state='unprocessed' if origins[key]=='local_metadata' else 'missing_locally'
        elif annual_only and key!=anchor.metadata.accession:
            state='window_excluded'
        elif not any(c.chunk_id in eligible for c in source_map[key].chunks):
            state='policy_excluded'
        else:
            state='not_selected'
        filings.append(dict(accession=key,form=row['form'],acceptance_time=row['acceptance_time'],
            origin=origins[key],state=state,pool_occurrences=counts[key],
            omitted_occurrences=omitted[key],inventory_mismatch=key in mismatches))
    # Retain only the anchored inventory. Filtering is idempotent on reopen.
    retained_keys={r['accession'] for r in filings}
    inventory={**inventory,'entries':[r for r in inventory['entries'] if r['accession'] in retained_keys]}
    local_rows=[r for r in local_rows if r['accession'] in retained_keys]
    gaps=sum(r['state'] in PHRASES for r in filings)
    oldest=inventory['oldest_listed_filing_date']
    covered=(inventory['status']=='available' or inventory['status']=='partial'
             # Strictly earlier: a page cut off on the anchor's own date may omit later same-day filings.
             and oldest is not None and date.fromisoformat(oldest)<anchor_time.date())
    unknown=not covered or any(r['inventory_mismatch'] for r in filings)
    checked=min(timestamp(inventory['as_of']),effective) if inventory['as_of'] else max(
        timestamp(s.metadata.acceptance_time) for s in sources)
    return dict(policy=policy,inventory=inventory,local_rows=local_rows,filings=filings,
        status='inventory_unknown' if unknown else 'gaps_disclosed' if gaps else 'no_gaps_in_checked_inventory',
        checked_through=format_canonical_utc_timestamp_v1(checked),gap_count=gaps)


def freshness_limitations(record):
    gaps=sorted((r for r in record['filings'] if r['state'] in PHRASES),
                key=lambda r:(r['acceptance_time'] or '',r['accession']),reverse=True)
    lines=[]
    for row in gaps[:8]:
        accepted=('accepted on '+row['acceptance_time'][:10]) if row['acceptance_time'] else 'acceptance date unavailable'
        lines.append(f"Narrative filing {row['form']} {row['accession']} ({accepted}): {PHRASES[row['state']]}.")
    if len(gaps)>8:
        # Counts and timestamp clock digits are not cited evidence. Keep exact
        # counts/times in the record and use numeric-safe visible wording.
        lines.append('Additional narrative filing gaps are retained in the receipt; per-filing notices are capped.')
    inv=record['inventory']
    if inv['status']=='unavailable':
        lines.append('Narrative filing inventory is unknown: '+inv['reason']+'.')
    elif inv['status']=='partial' and record['status']=='inventory_unknown':
        lines.append('Narrative filing inventory is partial; older SEC submission pages were not checked.')
    else:
        lines.append('Recent narrative filing inventory checked as of '+record['checked_through'][:10]+
                     '; this does not establish complete narrative coverage.')
    if any(r['inventory_mismatch'] for r in record['filings']):
        lines.append('SEC and verified local filing metadata disagree; local metadata governs and freshness is unknown.')
    lines.append('Verified structured financial values do not establish narrative filing coverage.')
    return lines


PREPARATION_GAPS_POLICY = 'report-preparation-gaps.v1'
_ACCESSION = re.compile(r'[0-9]{10}-[0-9]{2}-[0-9]{6}')


def validate_preparation_gaps(value):
    """The recorded #1013 preparation gaps: sorted unique skipped 8-K accessions."""
    if (not isinstance(value, dict) or set(value) != {'policy', 'skipped_8k'}
            or value['policy'] != PREPARATION_GAPS_POLICY or not isinstance(value['skipped_8k'], list)
            or not value['skipped_8k'] or len(value['skipped_8k']) > MAX_ENTRIES
            or value['skipped_8k'] != sorted(set(value['skipped_8k']))
            or any(not isinstance(a, str) or not _ACCESSION.fullmatch(a) for a in value['skipped_8k'])):
        raise ValueError('preparation_gaps_invalid')
    return value


def preparation_gap_limitation(value):
    """One line naming skipped 8-Ks; it fits a spare line of the freshness reserve below."""
    accessions = validate_preparation_gaps(value)['skipped_8k']
    named = ', '.join(accessions[:8]) + (' and further 8-K filings in the receipt' if len(accessions) > 8 else '')
    line = (f'Narrative filing 8-K {named}: skipped during evidence preparation because its item '
            'sections could not be mapped to the filing structure; not supplied.')
    if len(line.encode('ascii')) > 512:
        raise ValueError('preparation_gaps_invalid')
    return line


def freshness_reserve_limitations():
    """A conservative JSON/escaping bound, independent of observed inventory."""
    # Each real line is ASCII and shorter than this; all states fit in these
    # fourteen reserved lines (eight gaps, overflow, status, mismatch, disclaimer).
    return ['x'*512]*14


def freshness_receipt_bound(sources):
    # Inventory/local metadata are capped independently; verified source count
    # is already bounded by the source receipt. Every filing row fits in 1KiB.
    # Reserve repeated lines in package, report, saved root and answer text.
    return (2*MAX_ENTRIES+len(sources))*2048+16*sum(
        len(canonical_json_bytes_v1(line)) for line in freshness_reserve_limitations())
