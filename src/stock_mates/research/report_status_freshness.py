"""Versioned filing-date disclosures; writer declarations are not verified truth."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stock_mates.research.canonical import parse_canonical_utc_timestamp_v1 as timestamp
from stock_mates.research.report_pool_freshness import MAX_ENTRIES, PHRASES

POLICY_V1 = 'report-status-freshness.v1'
STATUS_POLICY = POLICY_V1
ANNOTATION_MARKER = ' Earliest cited filing: '
PROMPT_SUFFIX = (
    '\nDeclare temporal for every claim: current_status for current conditions or timing; '
    'dated_history for explicitly dated history; not_time_sensitive otherwise. '
    'For current status cite the latest supplied passage addressing it, and state the later '
    'statement when it materially changes or qualifies the earlier statement. Keep dates in '
    'dated history. A later filing is not a contradiction unless it says so. '
    'Code appends cited filing dates and neutral notices; these do not verify currentness '
    'or whether a material update was incorporated.'
)
LIMITATION = (
    'Claim dates are cited filing acceptance dates; the earliest cited date is a conservative '
    'notice threshold, not verified claim currentness. Temporal class and update incorporation '
    'are writer-declared and unverified.'
)


class StatusWriterClaim(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    section: Literal['business', 'risks']
    text: str = Field(min_length=1, max_length=3000)
    citation_ids: list[str] = Field(min_length=1, max_length=32)
    topic_ids: list[str] = Field(min_length=1, max_length=8)
    temporal: Literal['current_status', 'dated_history', 'not_time_sensitive']


# #1163: display only. Within a plan section, a run of consecutive claims carrying the identical
# code-appended suffix shows it once, on the run's first claim. Stored claims, the status record and
# the Library keep every claim's own notice; receipts without the key render each claim's text.
NOTICE_GROUPING_POLICY = 'report-notice-grouping.v1'


def group_notice_texts(claims, policy):
    """Display texts aligned with ``claims``: each run of identical notices once per section."""
    if policy != NOTICE_GROUPING_POLICY:
        raise ValueError('notice_grouping_policy_invalid')
    parts = []
    for claim in claims:
        position = claim['text'].rfind(ANNOTATION_MARKER)
        parts.append((claim['text'], None) if position < 0
                     else (claim['text'][:position], claim['text'][position:]))
    shown = [text for text, _ in parts]
    by_section = {}
    for index, claim in enumerate(claims):
        by_section.setdefault(claim['section'], []).append(index)
    for indexes in by_section.values():
        start = 0
        while start < len(indexes):
            suffix = parts[indexes[start]][1]
            end = start + 1
            while suffix is not None and end < len(indexes) and parts[indexes[end]][1] == suffix:
                end += 1
            if suffix is not None:
                rest = end - start - 1
                shown[indexes[start]] = parts[indexes[start]][0] + suffix + (
                    '' if not rest else ' This filing notice also applies to the next '
                    + ('claim' if rest == 1 else f'{rest} claims') + ' in this section.')
                for index in indexes[start + 1:end]:
                    shown[index] = parts[index][0].rstrip()
            start = end
    return shown


def active_status_policy(freshness_policy):
    from stock_mates.research.report_pool_direct_writer import NUMERIC_POLICY
    return STATUS_POLICY if freshness_policy is not None and NUMERIC_POLICY == 'numeric-claim-policy.v11' else None


def qualify_status_claims(*, generated, package, freshness):
    """Derive notices only from retained dates/membership, never semantic guesses.

    Inputs have passed native package, citation and freshness verification. All
    cited filings are excluded, but the earliest cited acceptance remains the
    threshold even when another citation is newer than an intervening filing.
    """
    from stock_mates.research.report_planner_led import expand_candidates
    passages = expand_candidates(package['passages'])
    by_id = {r['id']: r for r in passages}
    supplied = {r['accession']: r for r in passages}
    topics = {key: {t for r in passages if r['accession'] == key for t in r['topics']}
              for key in supplied}
    filings = {r['accession']: r for r in freshness['filings']}
    dates = {r['accession']: date.fromisoformat(r['filing_date'])
             for r in [*freshness['inventory']['entries'], *freshness['local_rows']]}
    claims = []; records = []; dated = False
    for claim in generated['claims']:
        temporal = claim['temporal']
        if temporal not in {'current_status', 'dated_history', 'not_time_sensitive'}:
            raise ValueError('status_policy_invalid')
        # #1395: figure lines (F#) carry their own period; only passages set the status floor.
        cited = sorted({by_id[key]['accession'] for key in claim['citation_ids'] if key in by_id})
        if not cited:
            records.append(dict(temporal=temporal, notice_floor=None, cited=[], later_supplied=[], later_unreviewed=[],
                                inventory_unknown=False, notices=[]))
            claims.append(claim)
            continue
        floor = min((supplied[key] for key in cited),
                    key=lambda r: (timestamp(r['acceptance_time']), r['accession']))
        floor_time = timestamp(floor['acceptance_time'])
        later_supplied = []; later_unreviewed = []; inventory_unknown = False
        def later(row):
            if row['accession'] in cited or row['state'] == 'after_cutoff':
                return False
            if row['acceptance_time'] is not None:
                return timestamp(row['acceptance_time']) > floor_time
            return row['state'] == 'acceptance_unknown' and dates[row['accession']] >= floor_time.date()
        if temporal == 'current_status':
            for key, row in sorted(filings.items()):
                if not later(row):
                    continue
                if key in supplied and row['state'] == 'in_pool':
                    relation = ('same' if topics[key].intersection(claim['topic_ids'])
                                else 'other' if topics[key] else 'none')
                    later_supplied.append(dict(accession=key, relation=relation))
                elif row['state'] in PHRASES:
                    later_unreviewed.append(key)
                inventory_unknown |= row['inventory_mismatch']
            inv = freshness['inventory']
            oldest = inv['oldest_listed_filing_date']
            inventory_unknown |= inv['status'] == 'partial' and (
                oldest is None or date.fromisoformat(oldest) >= floor_time.date())
        notices = ([*(['later_supplied_not_cited'] if later_supplied else []),
                    *(['later_filing_unreviewed'] if later_unreviewed else []),
                    *(['inventory_unknown'] if inventory_unknown else [])])
        records.append(dict(temporal=temporal, notice_floor=floor['accession'], cited=cited,
                            later_supplied=later_supplied, later_unreviewed=later_unreviewed,
                            inventory_unknown=bool(inventory_unknown), notices=notices))
        text = claim['text']
        if temporal != 'not_time_sensitive':
            dated = True
            text = text.rstrip()
            if not text.endswith('.'):
                text += '.'
            text += (f"{ANNOTATION_MARKER}{floor['form']} {floor['accession']} "
                     f"accepted on {floor_time.date().isoformat()}.")
            named = [(r['accession'], True) for r in later_supplied] + [(k, False) for k in later_unreviewed]
            for key, in_pool in named[:2]:
                row = filings[key]
                label = f"{row['form']} {key}"
                if row['acceptance_time'] is None:
                    text += (f" An unreviewed {label} filed on {dates[key].isoformat()} is possibly later; "
                             'acceptance time and cutoff eligibility unverified.')
                else:
                    accepted = timestamp(row['acceptance_time']).date().isoformat()
                    kind = 'uncited supplied' if in_pool else 'unreviewed'
                    text += f' An {kind} {label} accepted on {accepted} is later than some cited evidence.'
            if len(named) > 2:
                text += ' Notices also cover other later filings.'
            if inventory_unknown:
                text += ' Filing inventory is uncertain for later evidence.'
        claims.append({**claim, 'text': text})
    return ({**generated, 'claims': claims,
             'limitations': [*generated['limitations'], *([LIMITATION] if dated else [])]},
            dict(policy=POLICY_V1, claims=records))


def status_receipt_bound(sources):
    # At most 64 kept claims, 32 distinct cited filings per claim, and every
    # source/inventory/local filing in each notice list. Each record filing uses
    # <= 96 ASCII JSON bytes. Reserve 2 KiB of suffix/limitation per claim in
    # eight copies, covering report, answer, saved root, escaping and framing.
    return 64 * ((2 * MAX_ENTRIES + len(sources) + 32) * 96 + 2048 * 8)
