"""Extractive company context for the adaptive v2 report planner (#978, #1290).

Exact excerpts and headings from the issuer's own locally eligible filings,
selected by fixed SEC-structure rules. The context is untrusted planning
guidance, never evidence: it reaches only the planner request, and the writer
still cites admitted passages. A rebuild from a receipt's retained sources,
identity block and configuration must reproduce it byte for byte.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile

from stock_mates.research.canonical import canonical_json_bytes_v1, canonical_json_digest_v1
from stock_mates.retrieval.artifact_publication import is_link, replace_file

# v2 (#1129), the only version since #1185: the quarter question and topic guidance name the latest quarterly
# filing's quarter by its fiscal label (or, failing that, by the month it ended), never "latest", "most
# recent" or "current", and the financial context names the verified figure quarter by month when it is
# older than that filing.
# v3 (#1465): the research questions are the eight required report areas (report_coverage.AREAS), one code need
# each and whatever the filing text says; the trigger regexes, the four-question cap and their trimming are gone.
POLICY = 'report-company-context.v3'
POLICIES = frozenset({POLICY})
# Contract: the section policies whose receipts may carry this context, whatever is active now.
SECTION_POLICIES = frozenset({'report-section-writer.adaptive.v2'})
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
           'November', 'December')


def _month(value):
    from datetime import date
    return _MONTHS[date.fromisoformat(str(value)[:10]).month - 1]


def _month_end(value):
    """(year, month) of the month end within 7 days of an ISO date (52/53-week years), else None."""
    import calendar
    from datetime import date, timedelta
    day = date.fromisoformat(str(value)[:10])
    last = date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])
    if (last - day).days <= 7:
        return day.year, day.month
    previous = day.replace(day=1) - timedelta(days=1)
    return (previous.year, previous.month) if (day - previous).days <= 7 else None


def fiscal_quarter(anchor_end, report_date):
    """1-3 for a 10-Q period ending 3, 6 or 9 months after the anchor 10-K's, else None."""
    anchor, period = _month_end(anchor_end), _month_end(report_date)
    if anchor is None or period is None:
        return None
    months = (period[0] * 12 + period[1]) - (anchor[0] * 12 + anchor[1])
    return {3: 1, 6: 2, 9: 3}.get(months)


def quarter_question(anchor_end, quarter):
    """v2's quarter question: the filing's fiscal quarter, else its month; the fiscal year with no 10-Q."""
    if quarter is None:
        return "What drove the company's fiscal-year results, growth and margins?"
    ordinal = fiscal_quarter(anchor_end, quarter['report_date'])
    if ordinal is None:
        return f"What drove the results, growth and margins of the quarter ended in {_month(quarter['report_date'])}?"
    return f"What drove the company's {('first', 'second', 'third')[ordinal - 1]}-quarter results, growth and margins?"
# Optional entries are removed in this order until the complete planner request fits.
# The area questions are never dropped (#1465): they are the report's required coverage.
DROP_ORDER = ('later_filings', 'business_headings', 'quarter_headings',
              'risks', 'risk_updates', 'business', 'financial_context')
_KEEP = {'later_filings': 2, 'business_headings': 6, 'quarter_headings': 0,
         'risks': 5, 'risk_updates': 0, 'business': 1, 'financial_context': None}
# One question per required area, in report_coverage.AREAS order; performance is the dynamic quarter question.
QUESTIONS = (
    ('summary', "What do the filings show about the company's results, financial position and main risks?"),
    ('economics', 'What does the company sell, to which customers, through which segments, and how does it make money?'),
    ('performance', None),
    ('liquidity', 'How does the company fund itself: liquidity, cash flows, borrowings and capital allocation?'),
    ('competition', 'Which competitive factors and rivals does the company describe as material?'),
    ('risks', 'Which company-specific risks does the filing describe as material?'),
    ('legal', 'Which legal and regulatory proceedings, investigations, approvals and contingencies does the company '
              'disclose, and what is the latest status of each?'),
    ('outlook', 'What does the company expect for the coming periods, as stated in its filings?'),
)
_ITEM = re.compile(r'\bitem\s+(\d{1,2}(?:\.\d{2}|[a-z])?)\b', re.I)
_PART = re.compile(r'\bpart\s+(iv|iii|ii|i)\b', re.I)
_SENTENCE = re.compile(r'[.?!](?:\s+|$)')  # the sec-structure-sentence-splitter.v1 boundary
_OFFICERS = re.compile(
    r'\bexecutive officers\s+(?:of\s+the\s+(?:registrant|company|corporation)|are\b|serve\b|as\s+of\b)'
    r'|\b(?:information\s+about|listed\s+below\s+are)\s+(?:our\s+|the\s+)?executive\s+officers\b', re.I)
_ROLES = (re.compile(r'\b(?:chief|principal) executive officer\b', re.I),
          re.compile(r'\bchair(?:man|woman|person)?\b', re.I),
          re.compile(r'\bchief financial officer\b', re.I),
          re.compile(r'\bpresident\b', re.I))
_RESULTS = re.compile(r'results of operations|overview|executive summary|highlights', re.I)
_QUARTER = re.compile(r'\bquarter\b|\bthree months\b', re.I)
_RESULT_TERMS = re.compile(r'\b(?:revenues?|sales|operating margin|margins?|operating income|net income|earnings|'
                           r'organic|growth|volumes?|pric(?:e|es|ing))\b', re.I)
_LIMITS = {'business': 500, 'quarter': 500, 'unit': 300, 'heading': 80, 'risk': 160}


def _time(value):
    from stock_mates.research.report_source_first import _time as parse
    return parse(value)


def _structure(source):
    """Section ID -> (part, item, heading path) under the eligibility selector's own rules."""
    form = source.metadata.form.removesuffix('/A')
    result, part = {}, None
    for section in source.document.sections:
        headings = tuple(section.heading_path)
        if form == '10-Q':
            if headings and (m := _PART.search(headings[-1])):
                part = m.group(1).lower()
            section_part = part
        else:
            section_part = next((m.group(1).lower() for h in reversed(headings) if (m := _PART.search(h))), None)
        item = next((m.group(1).lower() for h in reversed(headings) if (m := _ITEM.search(h))), None)
        result[section.section_id] = (section_part, item, headings)
    return result


def _items(source):
    from stock_mates.research.report_source_first import annual_layout_chunk_items
    structure = _structure(source)
    layout = annual_layout_chunk_items(source) if source.metadata.form == '10-K' else {}
    from stock_mates.research.report_section_map import section_map
    smap = section_map(source)

    def item_of(chunk):
        part, item, headings = structure[chunk.section_id]
        if item is None and len(layout.get(chunk.chunk_id, ())) == 1:
            item = layout[chunk.chunk_id][0]
        elif item is None and (mapped := smap.chunk_label(chunk)):
            part, item = mapped
        if (mapped := smap.chunk_override(chunk)):
            part, item = mapped
        return part, item, headings
    return item_of


def _prefix(text, limit):
    """End of the longest whole-sentence prefix within ``limit`` UTF-8 bytes, or None."""
    end = None
    for match in _SENTENCE.finditer(text):
        stop = match.start() + 1
        if len(text[:stop].encode()) > limit:
            break
        end = stop
    if end is None and len(text.encode()) <= limit and text.strip():
        end = len(text)
    return end


def _first_sentence(text, limit):
    match = _SENTENCE.search(text)
    end = match.start() + 1 if match else len(text)
    return end if text[:end].strip() and len(text[:end].encode()) <= limit else None


def _cut(text, limit):
    """Whitespace-bounded prefix within ``limit`` bytes (table rows have no sentences)."""
    if len(text.encode()) <= limit:
        return len(text)
    end = len(text.encode()[:limit].decode('utf-8', 'ignore'))
    space = text.rfind(' ', 0, end)
    return space if space > 0 else end


def _locator(source, chunk, headings):
    return {'form': source.metadata.form, 'accession': source.metadata.accession,
            'acceptance_time': source.metadata.acceptance_time, 'report_date': str(source.metadata.report_date),
            'heading': headings[-1] if headings else None,
            'chunk_id': chunk.chunk_id, 'snapshot_id': chunk.snapshot_id, 'body_digest': chunk.body_digest}


def _excerpt(source, chunk, headings, start, end):
    text = chunk.body[start:end].strip()
    start = chunk.body.index(text, start)
    return {'text': text, **_locator(source, chunk, headings), 'start': start, 'end': start + len(text)}


def _heading(source, chunk, headings, limit):
    text = headings[-1].strip() if headings else ''
    if (not text or _ITEM.search(text) or _PART.search(text) or len(text.encode()) > limit
            or not re.search(r'[A-Za-z]', text)):
        return None
    return {'text': text, 'form': source.metadata.form, 'accession': source.metadata.accession,
            'section_id': chunk.section_id}


def _distinct(values, limit):
    result, seen = [], set()
    for value in values:
        if value is not None and value['text'].casefold() not in seen:
            seen.add(value['text'].casefold())
            result.append(value)
    return result[:limit]


def _units(body):
    """Exact (start, end) units: table rows, or sentences of long narrative lines."""
    units, offset = [], 0
    for line in body.split('\n'):
        if line.strip():
            if len(line.encode()) <= _LIMITS['unit']:
                units.append((offset, offset + len(line)))
            else:
                start = 0
                for match in [*_SENTENCE.finditer(line), None]:
                    stop = match.start() + 1 if match else len(line)
                    if line[start:stop].strip():
                        units.append((offset + start, offset + start + _cut(line[start:stop], _LIMITS['unit'])))
                    start = match.end() if match else len(line)
        offset += len(line) + 1
    return units


def _leadership(anchor, chunks, item_of):
    """Officer rows naming the CEO, Chair, CFO or President, after the list's introduction."""
    ordered = sorted(chunks, key=lambda c: c.chunk_ordinal)
    found = []
    for index, chunk in enumerate(ordered):
        if not _OFFICERS.search(chunk.body):
            continue
        section = [c for c in ordered[index:] if c.section_id == chunk.section_id][:3]
        for role in _ROLES:
            for candidate in section:
                for start, end in _units(candidate.body):
                    if (role.search(candidate.body[start:end]) and len(found) < 4
                            and (candidate.chunk_id, start) not in {(f['chunk_id'], f['start']) for f in found}):
                        found.append(_excerpt(anchor, candidate, item_of(candidate)[2], start, end))
        if found:
            return found
    for chunk in ordered:
        if '/s/' in chunk.body:
            for start, end in _units(chunk.body):
                if _ROLES[0].search(chunk.body[start:end]):
                    return [_excerpt(anchor, chunk, item_of(chunk)[2], start, end)]
    return []


def identity_block(identity):
    """The verified identity fields the context may use; SIC is coarse classification only."""
    from datetime import timezone
    from stock_mates.research.canonical import format_canonical_utc_timestamp_v1
    observed = identity.metadata.fetched_at
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    return {'symbol': identity.symbol, 'cik': identity.cik, 'name': identity.company_name,
            'tickers': sorted({t.strip().upper() for t in identity.tickers if t.strip()}),
            'sic': identity.sic, 'sic_description': identity.sic_description,
            'observed_at': format_canonical_utc_timestamp_v1(observed)}


def build_company_context(*, sources, identity, cutoff, eligible_ids, target=None, inventory=None, policy=POLICY):
    """Deterministic extractive context over verified sources; missing fields stay unknown."""
    if policy not in POLICIES:
        raise ValueError('company_context_invalid')
    eligible_ids = set(eligible_ids)
    if set(identity) != {'symbol', 'cik', 'name', 'tickers', 'sic', 'sic_description', 'observed_at'}:
        raise ValueError('company_context_invalid')
    window = [s for s in sources if _time(s.metadata.acceptance_time) <= _time(cutoff)]
    if any(s.metadata.cik != identity['cik'] for s in window):
        raise ValueError('company_context_invalid')
    annual = [s for s in window if s.metadata.form == '10-K']
    if not annual:
        raise ValueError('annual_anchor_unavailable')
    anchor = max(annual, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    later = sorted((s for s in window if s.metadata.acceptance_time > anchor.metadata.acceptance_time),
                   key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    def eligible(source):
        return [c for c in sorted(source.chunks, key=lambda c: c.chunk_ordinal) if c.chunk_id in eligible_ids]
    unknowns = []
    sic_known = bool(identity['sic']) and _time(identity['observed_at']) <= _time(cutoff)
    if not identity['sic']:
        unknowns.append('sic_unavailable')
    elif not sic_known:
        unknowns.append('sic_observed_after_cutoff')
    # The issuer block keeps the observed identity so a rebuild from it is idempotent;
    # only the planner-visible industry block is qualified by the cutoff.
    issuer = dict(identity)

    item_of = _items(anchor)
    annual_chunks = eligible(anchor)
    item_one = [c for c in annual_chunks if item_of(c)[1] == '1']
    business = []
    for chunk in item_one:
        if chunk.body_kind == 'narrative' and len(business) < 2 and (end := _prefix(chunk.body, _LIMITS['business'])):
            business.append(_excerpt(anchor, chunk, item_of(chunk)[2], 0, end))
    business_headings = _distinct((_heading(anchor, c, item_of(c)[2], _LIMITS['heading']) for c in item_one), 12)
    risk_chunks = [c for c in annual_chunks if item_of(c)[1] == '1a']
    risks = _distinct((_heading(anchor, c, item_of(c)[2], _LIMITS['risk']) for c in risk_chunks), 10)
    if not risks:
        # Unstyled captions: each risk paragraph's opening sentence, when it is short enough to be one.
        risks = _distinct((_excerpt(anchor, c, item_of(c)[2], 0, end) for c in risk_chunks
                           if c.body_kind == 'narrative' and (end := _first_sentence(c.body, _LIMITS['risk']))), 5)
    leadership = _leadership(anchor, annual_chunks, item_of)
    for source in later:
        if source.metadata.form.removesuffix('/A') != '8-K':
            continue
        item = _items(source)
        for chunk in eligible(source):
            if item(chunk)[1] == '5.02' and (end := _prefix(chunk.body, _LIMITS['unit'])):
                leadership.append(_excerpt(source, chunk, item(chunk)[2], 0, end))
                break
    if not business:
        unknowns.append('business_not_found')
    if not risks:
        unknowns.append('risk_headings_not_found')
    if not leadership:
        unknowns.append('leadership_not_found')

    quarters = [s for s in later if s.metadata.form == '10-Q' and eligible(s)]
    quarter, quarter_headings, risk_updates = None, [], []
    if quarters:
        latest = quarters[-1]
        item = _items(latest)
        chunks = eligible(latest)
        mdna = [c for c in chunks if item(c)[:2] == ('i', '2')]
        # The section's own title, never the Item heading ("...Results of Operations") every MD&A chunk inherits.
        preferred = [c for c in mdna if c.body_kind == 'narrative' and item(c)[2]
                     and not _ITEM.search(item(c)[2][-1]) and _RESULTS.search(item(c)[2][-1])]
        excerpt = None
        # The first sentence that states a quarter's results, preferring results-titled sections.
        for chunk in [*preferred, *(c for c in mdna if c.body_kind == 'narrative' and c not in preferred)]:
            start = 0
            for match in [*_SENTENCE.finditer(chunk.body), None]:
                stop = match.start() + 1 if match else len(chunk.body)
                sentence = chunk.body[start:stop]
                if _QUARTER.search(sentence) and _RESULT_TERMS.search(sentence):
                    end = _prefix(chunk.body[start:], _LIMITS['quarter'])
                    if end:
                        excerpt = _excerpt(latest, chunk, item(chunk)[2], start, start + end)
                    break
                start = match.end() if match else len(chunk.body)
            if excerpt:
                break
        for chunk in ([] if excerpt else [*preferred, *(c for c in mdna if c.body_kind == 'narrative')]):
            if end := _prefix(chunk.body, _LIMITS['quarter']):
                excerpt = _excerpt(latest, chunk, item(chunk)[2], 0, end)
                break
        quarter = {'form': latest.metadata.form, 'accession': latest.metadata.accession,
                   'report_date': str(latest.metadata.report_date),
                   'acceptance_time': latest.metadata.acceptance_time, 'excerpt': excerpt}
        quarter_headings = _distinct((_heading(latest, c, item(c)[2], _LIMITS['heading']) for c in mdna), 8)
        for chunk in chunks:
            if item(chunk)[:2] == ('ii', '1a') and (end := _prefix(chunk.body, _LIMITS['unit'])):
                risk_updates.append(_excerpt(latest, chunk, item(chunk)[2], 0, end))
                break
    else:
        unknowns.append('no_quarterly_report_after_annual')
    periodic = quarters[-1] if quarters else anchor
    later_filings = []
    for source in reversed(later):
        if source.metadata.form.removesuffix('/A') != '8-K' or source.metadata.acceptance_time <= periodic.metadata.acceptance_time:
            continue
        item = _items(source)
        headings = _distinct((_heading(source, c, item(c)[2], _LIMITS['heading']) for c in eligible(source)), 3)
        labels = sorted({item(c)[1] for c in eligible(source) if item(c)[1]})
        if labels or headings:
            later_filings.append({'form': source.metadata.form, 'accession': source.metadata.accession,
                                  'acceptance_time': source.metadata.acceptance_time,
                                  'items': labels, 'headings': [h['text'] for h in headings]})
        if len(later_filings) == 4:
            break
    if target is None:
        unknowns.append('verified_quarter_unavailable')

    latest_local = max(window, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    local = {s.metadata.accession for s in sources}
    announced = []
    if inventory is not None and inventory.get('status') in {'available', 'partial'}:
        for row in inventory['entries']:
            if (row['accession'] not in local and row['form'] in {'10-K', '10-Q', '8-K', '10-K/A', '10-Q/A', '8-K/A'}
                    and latest_local.metadata.acceptance_time[:10] < row['filing_date'] <= cutoff[:10]):
                announced.append({'form': row['form'], 'filing_date': row['filing_date']})
        announced = sorted(announced, key=lambda r: (r['filing_date'], r['form']), reverse=True)[:3]
    questions = [quarter_question(str(anchor.metadata.report_date), quarter) if q is None else q
                 for _area, q in QUESTIONS]
    financial = ({'verified_quarter': dict(target), 'amounts': 'verified_lines_appended_by_code'}
                 if target is not None else None)
    if financial is not None and quarter is not None:
        from datetime import date
        if (date.fromisoformat(quarter['report_date'][:10]) - date.fromisoformat(target['period_end'])).days > 7:
            financial['figure_period'] = (f"Verified figures are for the quarter ended in {_month(target['period_end'])}; "
                                          f"the latest quarterly filing is for the quarter ended in "
                                          f"{_month(quarter['report_date'])}.")
    return {
        'schema_version': policy, 'cutoff': cutoff, 'issuer': issuer,
        'basis': 'latest_locally_eligible_sec_filings',
        'industry': {'sic': identity['sic'] if sic_known else None,
                     'sic_description': identity['sic_description'] if sic_known else None,
                     'current_conditions': 'not_verified'},
        'business': business, 'business_headings': business_headings, 'risks': risks,
        'risk_updates': risk_updates, 'leadership': leadership, 'latest_quarter': quarter,
        'quarter_headings': quarter_headings, 'later_filings': later_filings,
        'financial_context': financial,
        'freshness': {'basis': 'latest_locally_eligible', 'latest_local_form': latest_local.metadata.form,
                      'latest_local_acceptance_time': latest_local.metadata.acceptance_time,
                      'inventory_status': inventory['status'] if inventory else 'unavailable',
                      'announced_not_local': announced, 'announced_contents': 'not_local'},
        'research_questions': questions, 'unknowns': unknowns, 'omitted_for_capacity': [],
    }


def planner_view(context):
    """What the planner sees: text, form and dates only; locators stay in the receipt."""
    def excerpt(value):
        return {'text': value['text'], 'form': value['form'], 'filed': value['acceptance_time'][:10],
                'period': value['report_date'], 'heading': value['heading']}
    quarter = context['latest_quarter']
    return {
        'policy': context['schema_version'], 'cutoff': context['cutoff'],
        'issuer': {k: context['issuer'][k] for k in ('symbol', 'name', 'tickers')},
        'industry': context['industry'],
        'business': [excerpt(e) for e in context['business']],
        'business_headings': [h['text'] for h in context['business_headings']],
        'risk_headings': [h['text'] for h in context['risks']],
        'risk_updates': [excerpt(e) for e in context['risk_updates']],
        'leadership': [excerpt(e) for e in context['leadership']],
        'latest_quarter': None if quarter is None else {
            'form': quarter['form'], 'period': quarter['report_date'], 'filed': quarter['acceptance_time'][:10],
            'excerpt': excerpt(quarter['excerpt']) if quarter['excerpt'] else None,
            'headings': [h['text'] for h in context['quarter_headings']]},
        'later_filings': [{'form': f['form'], 'filed': f['acceptance_time'][:10], 'items': f['items'],
                           'headings': f['headings']} for f in context['later_filings']],
        'financial_context': context['financial_context'],
        'freshness': context['freshness'], 'research_questions': context['research_questions'],
        'unknowns': context['unknowns'],
    }


def fit_company_context(context, *, measure, limit=40_960):
    """Drop optional entries in DROP_ORDER until ``measure(context)`` fits; None if it never does."""
    context = json.loads(canonical_json_bytes_v1(context))
    for key in (None, *DROP_ORDER):
        if key is not None:
            keep = _KEEP[key]
            if keep is None:
                if context[key] is None:
                    continue
                context[key] = None
            elif len(context[key]) > keep:
                context[key] = context[key][:keep]
            else:
                continue
            context['omitted_for_capacity'].append(key)
        if measure(context) <= limit:
            return context
    return None


def prepare_company_context(*, sources, identity, cutoff, eligible_ids, target, inventory, request, configuration,
                            policy=POLICY):
    """Build and fit against the configured planner request without the inventory view (the window inventory
    reads the fitted context, #1290), or return None."""
    from stock_mates.research.report_planner import research_request
    from stock_mates.research.report_pool_direct_writer import configured_request_bytes
    full = build_company_context(sources=sources, identity=identity, cutoff=cutoff, eligible_ids=eligible_ids,
                                 target=target, inventory=inventory, policy=policy)
    def measure(context):
        return len(configured_request_bytes(*research_request(request, context, None, configuration),
                                            configuration.planner))
    return fit_company_context(full, measure=measure)


def company_context_digest(context):
    if context['schema_version'] not in POLICIES:
        raise ValueError('company_context_invalid')
    return canonical_json_digest_v1(context['schema_version'], context)


def verify_company_context(retained, *, sources, eligible_ids, record, request, configuration):
    """Rebuild from retained sources and the bound identity; any difference fails closed."""
    try:
        if retained.get('policy') not in POLICIES:
            raise ValueError
        if retained['context'] is None:
            # Only the bound planner request (no context) is re-verifiable for the capacity limitation.
            if set(retained) != {'policy', 'context', 'limitation'} or retained['limitation'] != 'company_context_capacity':
                raise ValueError
            return None
        if set(retained) != {'policy', 'context'} or retained['context'].get('schema_version') != retained['policy']:
            raise ValueError
        identity = retained['context']['issuer']
        if (identity['symbol'] != record['issuer'] or identity['cik'] != record['cik']
                or [identity['name']] != list(record['trusted_subject_aliases'])):
            raise ValueError
        inventory = record.get('filing_freshness', {}).get('inventory')
        rebuilt = prepare_company_context(sources=sources, identity=identity, cutoff=record['cutoff'],
            eligible_ids=eligible_ids, target=record['target'], inventory=inventory,
            request=request, configuration=configuration, policy=retained['policy'])
        if rebuilt is None or canonical_json_bytes_v1(rebuilt) != canonical_json_bytes_v1(retained['context']):
            raise ValueError
        return retained['context']
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise ValueError('company_context_invalid') from None


def write_company_context(directory, context, *, repository_root):
    """Atomic write-through inspection copy keyed by CIK; generation never reads it back."""
    target = Path(directory)
    repository = Path(repository_root).resolve(strict=True)
    if (not target.is_absolute() or is_link(target) or not target.is_dir()
            or target.resolve().is_relative_to(repository)):
        raise ValueError('company_context_directory_invalid')
    path = target / f"{context['issuer']['cik']}.json"
    raw = json.dumps(context, indent=2, sort_keys=True, ensure_ascii=False).encode() + b'\n'
    if is_link(path):
        raise ValueError('company_context_directory_invalid')
    if path.exists() and path.read_bytes() == raw:
        return path
    fd, name = tempfile.mkstemp(prefix='.company-context-', dir=target)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    return path
