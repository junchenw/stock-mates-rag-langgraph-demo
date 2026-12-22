"""Default-off planner-led report preparation; no Workbench or evaluator inputs.

The plan is intent, never evidence. Ranking preserves authoritative native chunk
identities, and lossless factoring does not merge repeated filing occurrences.
"""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import re

from stock_mates.research.bindings import ResolvedCorpusBindingV1
from stock_mates.research.canonical import canonical_json_bytes_v1, canonical_json_digest_v1
from stock_mates.research.query_plan import build_query_variants
from stock_mates.research.report_planner import NEED_IDS, PRIORITIES
from stock_mates.research.report_source_first import (
    select_scoped_chunks, amendment_provenance, annual_layout_chunk_items, _time,
)
from stock_mates.retrieval.dense_contracts import DenseQueryV1
from stock_mates.retrieval.hybrid import HybridComponentRankingV1
from stock_mates.retrieval.product_fusion_v3 import fuse_product_rankings
from stock_mates.retrieval.ranked_documents import rank_hybrid_documents

TOPIC_RETRIEVAL_POLICY = 'report-topic-retrieval.v2'
DENSE_RETRIEVAL_UNAVAILABLE = 'report_dense_retrieval_unavailable'
# Pool admission order (#979): report-pool-priority.v16 (#1481), the only version. Must-keep rows come first, in
# document order. Every other row is claimed by research objectives: each planner pick (high, medium, low, then need
# number; its rows by need rank), the four structural streams POOL_STREAMS (v15's promoted rows: the added area and
# figure rows, the latest 10-Q's Item 2, Item 1A and Part II Item 1 foundation rows, the debt-note rows; each in source
# order), and each topic (its rows by topic rank). The floor reads only each objective's first PICK_ROWS positions:
# position 1 of every objective in that order, then position 2, and so on, taking each row not yet taken, so where
# objectives share rows one can add fewer than PICK_ROWS new rows. Then every other claimed row follows by value,
# highest first: the sum over its objectives of 1/(RANK_FUSION_K + position), where position is the row's 1-based
# place in that objective's list (must-keep rows are left out of the lists), not its stored need or topic rank or any
# retrieval score; divided by 1 + the newer 10-K and 10-Q filings in the window; ties newest filing first,
# then chunk ID (_value_order). A row's value never changes as rows are taken, so this is one sort (CL, #1481: the
# owner adopted it over the registered order C, which also weighed objective gap, novel text and byte cost, on a
# paid pool-level check where C showed no advantage, 2026-12-01). Unclaimed rows come last in v15's background
# order. The restated-copy fixed point (v11), the byte fit, must-keep kinds and their gap lines are unchanged.
# #1243's owner decision now reads (2026-11-30): debt rows never displace must-keep rows; as the debt stream's floor
# rows they may come before topic rows.
# v15 (#1394), retired, admitted by tier: must-keep rows; topic rows by rank; picks; the promoted tier; background.
# Its history, kept for the parts v16 still uses:
# v15 is v14 (retired; admission order
# unchanged) plus the annual-notes limitation (`annual_notes_limitations`). v14 (#1310) was v13 (retired) with a row a pick
# ranks at high priority admitted after topic ranks 1 to 5 and ahead of the rest of the topic tier, the
# promoted tier and the other need rows; must-keep rows stay first, and the restated-copy rule's early rows are
# unchanged. v13 (#1269) was v12 (retired) plus one tier for the planner's needs: a row a text or metric pick of the
# plan ranks (`need_ranks`, {need id: [priority, rank]}, #1290) and that would otherwise be background (the remaining
# foundation, or no tier at all) is admitted after the promoted tier and before the background, high before medium
# before low, then by rank, newest filing first. Under v13 rows in an earlier tier kept it (v14 moves high-priority
# rows up), and figure and area rows carry no need ranks. The byte limit is unchanged and the writer never sees the
# ranks (`_HIDDEN_FIELDS`). v12 (#1243) was v11 (retired) plus debt-note rows:
# chunks wholly inside an admitted debt-family note (report_notes_scope.debt_note_chunk_ids) of the latest 10-K and a
# newer latest 10-Q, the first four per filing in document order and only chunks no other area kind takes, are area rows
# at the end of the promoted tier (debt_row_ids, bound_candidate_rows' required `debt_rows`), in source order: never
# must-keep, so they never displace must-keep, topic or other promoted rows (the other figure and area rows and the
# latest 10-Q's MD&A, Item 1A and Part II Item 1), only the remaining foundation, and a trimmed one adds no gap line
# (owner decision on #1243). Coverage classes never count them. A chunk that names litigation where area_kind reads a
# legal note (10-K Item 8, 10-Q Part I Item 1, an admitted 10-Q legal note) stays a legal row. v11 (#1220) is v10
# (retired) with restated copies admitted last (restated_ids): a non-must-keep row with a period date whose 6-word
# shingles (lower-cased words, digits kept) are at least 80% inside the rows of newer-period filings in the early tiers
# (must-keep, topic, promoted) that are not copies themselves; a copy is demoted only while that newer text is admitted
# (a bounded fixed point in bound_candidate_rows), so the byte limit trims the older copy first only while its newer
# copy is in the pool.
# v10 (#1221) is v9 (#1219, retired) with page furniture (a table row of two words or fewer, or a page footer: a page
# number plus a filing or document name) out of topic eligibility; v9 is v8's order with lean writer rows
# (writer_row) and the byte limit counted on the bytes those rows take in the raw writer request (visible_bytes).
# v8 (#1216), retired, was v7 (#1215) plus a must-keep tier
# (must_keep_kinds): the latest periodic filing's figure rows, liquidity rows and legal rows (Item 3, litigation-note
# rows and a 10-Q's Part II Item 1, at most four) are admitted first, in document order, so the byte limit trims them
# last; then topic rows by rank (a rank tie admits the newest filing first), then the rest of the promoted tier, then
# everything else. A trimmed row records its must-keep kind (or null), and each trimmed kind adds one count-free
# limitation token `candidate_pool_omitted:<kind>:<form>` after `candidate_pool_truncated`, which the report renders
# as an evidence-gap line. v7, the only version from #1215 to #1216, is retired. v7 is v6 (#1109) plus one area label: a
# latest 10-Q's chunk wholly inside an admitted legal or contingencies note (report_notes_scope.legal_note_chunk_ids)
# that names litigation is a legal-note area row whatever its Part/Item label. The latest 10-Q's
# Part I Item 2 and Item 1A foundation rows are promoted (#979). Beyond foundation and topic rows it admits figure
# rows: when the latest periodic filing is the 10-K, its Item 7 MD&A tables that state a percent figure (#1091);
# when it is a 10-Q, that 10-Q's MD&A chunks that state one (#1097), MD&A being a Part I Item 2 heading path, a
# validated in-body region (report_notes_scope.quarterly_mdna_regions) or, since report-notes-scope.v9, a
# contents-led region (#1169); at most eight, document order. It also admits area rows (area_row_ids): the latest
# 10-K's Item 3, MD&A liquidity passages and litigation-bearing notes passages of the latest 10-K and a newer 10-Q;
# and the latest 10-Q's foundation Part II Item 1 rows join the promoted tier.
# v14 (#1310): rows a pick ranks at high priority are admitted after topic ranks 1 to 5 and ahead of the
# topic tail, so a larger topic tier no longer pushes them out under the byte limit.
POOL_PRIORITY_POLICY = 'report-pool-priority.v16'
# Retrieval's rank-fusion constant (`rrf_k: Literal[60]`, retrieval/hybrid_contracts.py): a row's claim at position i
# of an objective's list is worth 1/(RANK_FUSION_K + i).
RANK_FUSION_K = 60
POOL_STREAMS = ('area', 'mdna', 'risk', 'debt')
RESTATED_SHINGLE_WORDS = 6
RESTATED_CONTAINMENT = (4, 5)  # at least 80% of a row's shingles
MUST_KEEP_KINDS = ('figure', 'liquidity', 'legal')
PRIORITY_ORDER = {'high': 0, 'medium': 1, 'low': 2}
PART_II_ITEM_1_LIMIT = 4
FIGURE_ROW_POLICIES = frozenset({POOL_PRIORITY_POLICY})
POOL_PRIORITY_POLICIES = FIGURE_ROW_POLICIES
FIGURE_TABLE_LIMIT = 8
_FIGURE = re.compile(r'(?<![\w.])\d[\d,]*(?:\.\d+)?\s*(?:%|(?:percent(?:age)?(?:\s+points?)?|basis\s+points?|bps)\b)', re.I)
POOL_PRIORITY_SECTION_POLICIES = frozenset({'report-section-writer.adaptive.v2'})
_ITEM = re.compile(r'\bitem\s+(\d{1,2}(?:\.\d{2}|[a-z])?)\b', re.I)
_PART = re.compile(r'\bpart\s+(iv|iii|ii|i)\b', re.I)


def _window(sources, cutoff, report_scope_policy=None):
    eligible = tuple(s for s in sources if _time(s.metadata.acceptance_time) <= _time(cutoff))
    annual = tuple(s for s in eligible if s.metadata.form == '10-K')
    if not annual:
        raise ValueError('annual_anchor_unavailable')
    anchor = max(annual, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    try:
        # Bounded pool reports verify snapshot/metadata/structure/chunks in
        # this selector; exhaustive summary inventory limits do not apply.
        foundation = select_scoped_chunks(eligible, cutoff=cutoff, verify_parents=False,
                                          allow_annual_layout_items=True, scope_policy=report_scope_policy)
    except ValueError as error:
        if str(error) != 'amendment_unresolved':
            raise
        return (anchor,), select_scoped_chunks(
            (anchor,), cutoff=cutoff, annual_only=True, verify_parents=False,
            allow_annual_layout_items=True, scope_policy=report_scope_policy), True, ()
    chosen = tuple(s for s in eligible if s is anchor or (
        s.metadata.form in {'10-K/A','10-Q','10-Q/A'}  # 10-K/10-Q only (#1145)
        and s.metadata.acceptance_time > anchor.metadata.acceptance_time))
    return chosen, foundation, False, amendment_provenance(eligible, cutoff=cutoff)


def eligible_topic_chunks(sources, *, cutoff, report_scope_policy=None, window=None):
    """One verified annual-window scope shared by lexical and dense retrieval.

    ``window`` is this run's own ``_window`` result for the same arguments, passed to avoid recomputing it."""
    chosen, _foundation, _annual_only, _amendments = (
        _window(sources, cutoff, report_scope_policy) if window is None else window)
    return _topic_chunks_from_window(chosen, report_scope_policy=report_scope_policy,
        note_window=tuple(s for s in sources if _time(s.metadata.acceptance_time) <= _time(cutoff)))


_PAGE_OF = re.compile(r'^page \d{1,4} of \d{1,4}$', re.I)
_DOC_NAME = re.compile(r'\b(?:annual report|form 10-?[kq])$', re.I)
_NAME_WORD = re.compile(r"^(?:[A-Za-z][A-Za-z&.,'\-]*|&|(?:19|20)\d\d|10-?[KQ])$")
_DATA_WORDS = frozenset({'change', 'total', 'net', 'revenue', 'revenues', 'sales', 'income', 'million', 'millions',
                         'billion', 'billions', 'thousand', 'thousands', 'percent', 'dollars', 'expense', 'expenses',
                         'shares', 'assets', 'cash', 'loans', 'margin', 'debt', 'equity', 'earnings', 'deposits'})


def _is_page_footer(body):
    """A single table row of at most seven words that is a page number plus a filing or document name ("2025 Annual
    Report 45", "Acme Corp./2025 Form 10-K 303", "Page 3 of 120"), the document name ending the name. Positive only: the name may hold letters, a year and
    10-K or 10-Q; any other token (a figure, %, $, a decimal) or a data word (Change, Total, Revenue...) keeps the row."""
    words = body.split()
    if not words or len(words) > 7:
        return False
    if _PAGE_OF.match(' '.join(words)):
        return True
    if '\n' in body:
        return False
    if re.fullmatch(r'\d{1,3}', words[-1]):
        name = words[:-1]
    elif re.fullmatch(r'\d{1,3}', words[0]):
        name = words[1:]
    else:
        return False
    text = ' '.join(name)
    tokens = re.split(r'[\s/]+', text)
    return bool(name and _DOC_NAME.search(text) and all(_NAME_WORD.match(t) for t in tokens)
                and not any(t.lower().strip('.,') in _DATA_WORDS for t in tokens))


def is_page_furniture(chunk):
    """v10 (#1221): a table row of two words or fewer (a page number), or a page footer (_is_page_footer), counted on
    the row body only."""
    return chunk.body_kind == 'table' and (len(chunk.body.split()) <= 2 or _is_page_footer(chunk.body))


def topic_scope(chunks):
    """The chunks a topic may rank: the window's eligible chunks less page furniture. Company context, foundation,
    figure and area rows keep the full window, so only topic eligibility changes."""
    return tuple(c for c in chunks if not is_page_furniture(c))


def _topic_chunks_from_window(chosen, *, report_scope_policy=None, note_window=None):
    from stock_mates.research.report_notes_scope import validate_scope_policy, note_scoped_chunks, annual_note_exclusions
    validate_scope_policy(report_scope_policy)
    if report_scope_policy is not None:
        # Keep unresolved amendments visible to note exclusion even when the
        # existing foundation selector falls back to the original annual.
        excluded = annual_note_exclusions(chosen if note_window is None else note_window)
        chunks = []
        for source in chosen:
            legacy = {c.chunk_id for c in _topic_chunks_from_window((source,))}
            chunks.extend(note_scoped_chunks(source, legacy,
                admit_notes=source.metadata.snapshot_id not in excluded, policy=report_scope_policy))
        if len({c.chunk_id for c in chunks}) != len(chunks):
            raise ValueError('topic_candidate_duplicate')
        return tuple(chunks)
    chunks = []
    for source in chosen:
        form = source.metadata.form.removesuffix('/A')
        layout_items=annual_layout_chunk_items(source)
        if layout_items:
            chunks.extend(c for c in source.chunks
                          if c.chunk_id in layout_items
                          and not set(layout_items[c.chunk_id])&{'8','15'})
            continue
        allowed, part = set(), None
        for section in source.document.sections:
            headings = section.heading_path
            found_parts = [m.group(1).lower() for h in headings if (m := _PART.search(h))]
            if found_parts:
                part = found_parts[-1]
            item = next((m.group(1).lower() for h in reversed(headings)
                         if (m := _ITEM.search(h))), None)
            exhibit_heading = any(re.match(r'^\s*exhibits?\b', h, re.I) for h in headings)
            excluded = (exhibit_heading or (form == '10-K' and item in {'8','15'})
                        or (form == '10-Q' and ((part != 'ii' and item == '1')
                                               or item == '6'))
                        or (form == '8-K' and item in {'2.02','9.01'}))
            if not excluded:
                allowed.add(section.section_id)
        chunks.extend(c for c in source.chunks if c.section_id in allowed)
    if len({c.chunk_id for c in chunks}) != len(chunks):
        raise ValueError('topic_candidate_duplicate')
    return tuple(chunks)


def fuse_topic_rankings(*, lexical, dense, eligible_ids, unavailable_code='hybrid_dense_unavailable'):
    """A hybrid failure selects the already computed lexical arm for every topic. Retrieval refuses that outcome when
    a dense configuration was given (v2, #1394 M8: `_fused_or_refused`); only a run with none ranks lexically."""
    eligible_ids = tuple(eligible_ids)
    if len(set(eligible_ids)) != len(eligible_ids) or not lexical:
        raise ValueError('topic_lexical_scope_invalid')
    eligible = set(eligible_ids)
    lexical = {key: HybridComponentRankingV1.model_validate(value) for key,value in lexical.items()}
    scopes = {value.scope_digest for value in lexical.values()}
    if (len(scopes) != 1 or any(c.kind != 'ranking'
            or c.strategy_id != 'existing-variant-rrf-k60.v1'
            or not set(c.ranking) <= eligible for c in lexical.values())):
        raise ValueError('topic_lexical_scope_invalid')
    components, rankings = {}, {}
    failure = None if dense is not None and set(dense) == set(lexical) else unavailable_code
    for key, lex in lexical.items():
        raw_dense = dense.get(key) if dense is not None else None
        try:
            den = HybridComponentRankingV1.model_validate(raw_dense) if raw_dense is not None else None
        except (ValueError, TypeError):
            den = None
            failure = failure or 'hybrid_component_invalid'
        components[key] = {'lexical': lex.model_dump(mode='json'),
                           'dense': den.model_dump(mode='json') if den is not None else None}
        if den is not None:
            fused = rank_hybrid_documents(lexical=lex, dense=den,
                                           eligible_candidate_identities=eligible_ids)
            if fused.kind == 'ranking':
                rankings[key] = list(fused.evidence.top_10_chunk_ids)
            else:
                failure = failure or fused.code
    if failure:
        rankings = {key:list(value.ranking) for key,value in lexical.items()}
    return {'policy': TOPIC_RETRIEVAL_POLICY,
            'mode': 'lexical_fallback' if failure else 'hybrid',
            'unavailable_code': failure, 'rankings': rankings,
            'scope_digest': next(iter(scopes)), 'components': components}


def factor_candidates(rows):
    bodies, contexts, occurrences = {}, {}, []
    for row in rows:
        body, context = row['body'], row['context']
        body_ref = sha256(body.encode('utf-8')).hexdigest()
        context_ref = sha256(context.encode('utf-8')).hexdigest()
        bodies[body_ref], contexts[context_ref] = body, context
        if 'scale_source' in row:  # #1567: the scale's source text is sealed among the bodies under its sha256
            bodies[row['scale_source']['ref']] = row['scale_source_text']
        occurrences.append({**{k:v for k,v in row.items() if k not in {'body','context','scale_source_text'}},
                            'body_ref':body_ref, 'context_ref':context_ref,
                            'expanded_digest':canonical_json_digest_v1('report-candidate.v1',row)})
    return {'bodies':bodies,'contexts':contexts,'occurrences':occurrences}


def expand_candidates(factored):
    try:
        if set(factored) != {'bodies','contexts','occurrences'}:
            raise ValueError
        for group in ('bodies','contexts'):
            if any(sha256(text.encode('utf-8')).hexdigest()!=key
                   for key,text in factored[group].items()):
                raise ValueError
        rows=[]
        for item in factored['occurrences']:
            row={k:v for k,v in item.items() if k not in {'body_ref','context_ref','expanded_digest'}}
            row.update(body=factored['bodies'][item['body_ref']],
                       context=factored['contexts'][item['context_ref']])
            if 'scale_source' in row:
                row['scale_source_text']=factored['bodies'][row['scale_source']['ref']]
                if row['scale'] not in row['scale_source_text']:
                    raise ValueError
            if canonical_json_digest_v1('report-candidate.v1',row)!=item['expanded_digest']:
                raise ValueError
            rows.append(row)
        if (len({r['chunk_id'] for r in rows}) != len(rows)
                or len({r['id'] for r in rows}) != len(rows)):
            raise ValueError
        if factor_candidates(rows) != factored:
            raise ValueError
        return rows
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError('candidate_factoring_integrity') from error


def package_passage(row, *, aliases, latest, info):
    """One stored package passage (pool_package and the v9 count share it); the writer sees writer_row of it."""
    requires = info.get('requires', [])
    return {**row, 'id': aliases[row['chunk_id']], 'topics': list(row['topic_ranks']), 'role': 'unreviewed',
            'latest_for_topics': [t for t in row['topic_ranks'] if row['acceptance_time'] == latest.get(t)],
            'structural_context': {**info, 'requires': [aliases[k] for k in requires if k in aliases],
                                   'missing_dependency_count': sum(k not in aliases for k in requires)}}


def latest_by_topic(rows, topic_ids):
    return {t: max((r['acceptance_time'] for r in rows if t in r['topic_ranks']), default=None) for t in topic_ids}


_HIDDEN_FIELDS = frozenset({'chunk_id', 'snapshot_id', 'section_id', 'snapshot_digest', 'role', 'need_ranks',
                            'scale_source', 'scale_source_text', 'notes_caption'})
_DEFAULT_FIELDS = {'amendments': [], 'topics': [], 'topic_ranks': {}, 'latest_for_topics': [], 'foundation': False}


def _default(value):
    return value is None or value == [] or value == {} or type(value) is int and value == 0


def writer_row(passage):
    """v9 (#1219): the lean row the writer reads. Native ids, the snapshot digest, the constant role, default-valued
    fields and HEADING lines that repeat the heading path are dropped; the body is unchanged byte for byte. Checks and
    citations keep reading the stored passage. The citation alias is keyed ``ID`` so canonical (sorted) JSON opens each
    row with its own alias, never leaving the previous row's alias as the nearest label before a body (#1219 review)."""
    headings = set(passage['heading_path']).union(*passage.get('heading_paths', ()))
    row = {}
    for key, value in passage.items():
        if key in _HIDDEN_FIELDS or key in _DEFAULT_FIELDS and type(value) is type(_DEFAULT_FIELDS[key]) and (
                value == _DEFAULT_FIELDS[key]):
            continue
        if key == 'amendments':
            value = [{k: v for k, v in a.items() if not k.endswith('snapshot_id')} for a in value]
        elif key == 'structural_context':
            value = {k: v for k, v in value.items() if not _default(v)}
            if not value:
                continue
        elif key == 'context':
            value = '\n'.join(line for line in value.split('\n')
                              if not (line.startswith('HEADING\t') and line[len('HEADING\t'):] in headings))
            if not value:
                continue
        row['ID' if key == 'id' else key] = value
    return row


def _sent_bytes(value):
    # The bytes a canonical JSON value takes inside the raw request, where the user message escapes it once more.
    return len(canonical_json_bytes_v1(canonical_json_bytes_v1(value).decode())) - 2


def visible_bytes(writer_rows):
    return _sent_bytes(list(writer_rows))


def admission_row(row):
    """#1567: admission counts a row without its ``scale``, so a scale never displaces a pool row; the capacity
    forecast reserves every eligible row's scale bytes instead (scale_reserve_bytes)."""
    return {k: v for k, v in row.items() if k != 'scale'}


def scale_reserve_bytes(rows):
    """The bytes the rows' ``scale`` fields add to their lean rows in the raw request: the key, its value and a
    comma."""
    return sum(_sent_bytes({'scale': row['scale']}) - 1 for row in rows if 'scale' in row)


def writer_row_bound_bytes(row, structure, row_count):
    """An upper bound on the row's lean bytes in any pool of at most row_count rows: the widest alias, every topic
    latest, and both every dependency alias and the full missing count; without its scale (admission_row)."""
    alias = f'P{max(row_count, 1)}'
    info = structure.get(row['chunk_id'], {})
    requires = info.get('requires', [])
    passage = {**admission_row(row), 'id': alias, 'topics': list(row['topic_ranks']), 'role': 'unreviewed',
               'latest_for_topics': list(row['topic_ranks']),
               'structural_context': {**info, 'requires': [alias] * len(requires),
                                      'missing_dependency_count': len(requires)}}
    return _sent_bytes(writer_row(passage))


def figure_table_ids(chosen, eligible):
    """v4: when the latest periodic filing is the 10-K, its Item 7 MD&A tables stating a percent figure."""
    periodic = [s for s in chosen if s.metadata.form in {'10-K', '10-Q'}]
    if not periodic:
        return []
    latest = max(periodic, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    if latest.metadata.form != '10-K':
        return []  # 10-Q Item 2 is ambiguous without Part context; Part I Item 2 is v3 foundation
    target = '7'
    headings = {section.section_id: section.heading_path for section in latest.document.sections}
    ids = []
    for chunk in latest.chunks:
        if chunk.chunk_id not in eligible or chunk.body_kind != 'table' or not _FIGURE.search(chunk.body):
            continue
        item = next((m.group(1).lower() for h in reversed(headings[chunk.section_id]) if (m := _ITEM.search(h))), None)
        if item == target:
            ids.append(chunk.chunk_id)
            if len(ids) == FIGURE_TABLE_LIMIT:
                break
    return ids


def quarterly_figure_ids(latest, eligible, scope_policy=None):
    """v5: a latest 10-Q's MD&A chunks stating a percent figure (heading-path or in-body Part I Item 2;
    under scope v8 also a contents-led region; under v13 (#1252) also the section map's Part I Item 2)."""
    from stock_mates.research.report_notes_scope import POLICY, contents_led_mdna_blocks, quarterly_mdna_regions
    from stock_mates.research.report_section_map import section_map
    regions = quarterly_mdna_regions(latest)
    contents = contents_led_mdna_blocks(latest) if scope_policy == POLICY else set()
    smap = section_map(latest) if scope_policy == POLICY else None  # scope v13 (#1252)
    labelled, part = set(), None
    for section in latest.document.sections:
        parts = [m.group(1).lower() for h in section.heading_path if (m := _PART.search(h))]
        if parts:
            part = parts[-1]
        item = next((m.group(1).lower() for h in reversed(section.heading_path) if (m := _ITEM.search(h))), None)
        if part == 'i' and item == '2':
            labelled.add(section.section_id)
    ids = []
    for chunk in latest.chunks:
        if chunk.chunk_id not in eligible or not _FIGURE.search(chunk.body):
            continue
        if chunk.section_id in labelled or smap and smap.chunk_label(chunk) == ('i', '2') or chunk.body_source_spans and (
                all(regions.get(span.block_id) == '2' for span in chunk.body_source_spans)
                or all(span.block_id in contents for span in chunk.body_source_spans)):
            ids.append(chunk.chunk_id)
            if len(ids) == FIGURE_TABLE_LIMIT:
                break
    return ids


AREA_ROW_LIMITS = {'item3': 4, 'liquidity': 8, 'legal_note': 8, 'debt_note': 4}
LIQUIDITY_TEXT = re.compile(r'\b(?:liquidity|capital resources|credit facilit(?:y|ies)|commercial paper|revolving credit|'
                            r'borrowing capacity|cash requirements)\b', re.I)
LITIGATION_TEXT = re.compile(r'\b(?:legal proceedings|litigation|lawsuits?|plaintiffs?|complaints?|class actions?|subpoenas?|'
                             r'antitrust|courts?)\b', re.I)


def chunk_items(source):
    """(part, item) per chunk: layout labels for layout 10-Ks, else sequential heading-path Part/Item;
    a 10-Q chunk wholly inside a validated in-body MD&A region is Part I Item 2; scope v13 (#1252): any other chunk with no
    Item takes the section map's label, and a chunk inside a numbered-heading override takes the override."""
    from stock_mates.research.report_notes_scope import quarterly_mdna_regions
    from stock_mates.research.report_section_map import section_map
    smap = section_map(source)
    layout = annual_layout_chunk_items(source)
    regions = quarterly_mdna_regions(source)
    part, items = None, {}
    for section in source.document.sections:
        parts = [m.group(1).lower() for h in section.heading_path if (m := _PART.search(h))]
        if parts:
            part = parts[-1]
        items[section.section_id] = (part, next((m.group(1).lower() for h in reversed(section.heading_path)
                                                 if (m := _ITEM.search(h))), None))
    out = {}
    for chunk in source.chunks:
        label = items.get(chunk.section_id, (None, None))
        if chunk.chunk_id in layout:
            label = (label[0], layout[chunk.chunk_id][0])
        elif chunk.body_source_spans and all(regions.get(s.block_id) == '2' for s in chunk.body_source_spans):
            label = ('i', '2')
        elif label[1] is None and (mapped := smap.chunk_label(chunk)):
            label = mapped
        if (mapped := smap.chunk_override(chunk)):
            label = mapped  # a numbered Item heading's extent replaces the inherited heading-path label
        out[chunk.chunk_id] = label
    return out


def annual_notes_limitations(chosen, report_scope_policy):
    """v15 (#1394): ['annual_notes_unavailable'] when the window's 10-K has an Item 8 but the notes scope admits none
    of its notes, so no annual note reaches the planner, the pool, the writer or Q&A; else []. Only under a notes
    scope, which is what admits notes."""
    if report_scope_policy is None:
        return []
    from stock_mates.research.report_notes_scope import admitted_notes
    for source in chosen:
        if (source.metadata.form == '10-K' and any(item == '8' for _part, item in chunk_items(source).values())
                and not admitted_notes(source)):
            return ['annual_notes_unavailable']
    return []


def area_kind(form, label, body, legal_note=False):
    """The area class of one chunk, or None; v7: `legal_note` marks a 10-Q chunk inside an admitted legal note."""
    part, item = label
    if form == '10-K' and item == '3':
        return 'item3'
    if ((form == '10-K' and item == '7') or (form == '10-Q' and part == 'i' and item == '2')) and LIQUIDITY_TEXT.search(body):
        return 'liquidity'
    if (((form == '10-K' and item == '8') or (form == '10-Q' and (part == 'i' and item == '1' or legal_note)))
            and LITIGATION_TEXT.search(body)):
        return 'legal_note'
    return None


def area_row_kinds(chosen, eligible, scope_policy=None):
    """Area rows {chunk_id: kind} in document order: the latest 10-K, then a newer latest 10-Q, capped per filing.
    v7: under a notes-scope policy a 10-Q's admitted legal-note chunks are legal-note rows. v12: under a notes-scope
    policy a chunk no other kind takes that lies inside an admitted debt-family note is a debt-note row."""
    from stock_mates.research.report_notes_scope import debt_note_chunk_ids, legal_note_chunk_ids
    periodic = [s for s in chosen if s.metadata.form in {'10-K', '10-Q'}]
    if not periodic:
        return {}
    latest = max(periodic, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    annual = [s for s in periodic if s.metadata.form == '10-K']
    targets = []
    if annual:
        targets.append(max(annual, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession)))
    if latest.metadata.form == '10-Q':
        targets.append(latest)
    kinds = {}
    for source in targets:
        labels, counts = chunk_items(source), {}
        notes = (legal_note_chunk_ids(source, policy=scope_policy)
                 if scope_policy is not None and source.metadata.form == '10-Q' else set())
        debts = debt_note_chunk_ids(source, policy=scope_policy) if scope_policy is not None else set()
        for chunk in source.chunks:
            if chunk.chunk_id not in eligible:
                continue
            kind = area_kind(source.metadata.form, labels[chunk.chunk_id], chunk.body, chunk.chunk_id in notes)
            if kind is None and chunk.chunk_id in debts:
                kind = 'debt_note'
            if kind and counts.get(kind, 0) < AREA_ROW_LIMITS[kind]:
                counts[kind] = counts.get(kind, 0) + 1
                kinds.setdefault(chunk.chunk_id, kind)
    return kinds


def figure_row_ids(chosen, eligible, policy, scope_policy=None):
    """The rows the pool admits beyond foundation and topic rows: figure rows, then area rows."""
    if policy != POOL_PRIORITY_POLICY:
        raise ValueError('pool_priority_policy_invalid')
    rows = _figure_rows(chosen, eligible, scope_policy)
    return rows + [key for key in area_row_kinds(chosen, eligible, scope_policy) if key not in set(rows)]


def _figure_rows(chosen, eligible, scope_policy):
    periodic = [s for s in chosen if s.metadata.form in {'10-K', '10-Q'}]
    if not periodic:
        return []
    latest = max(periodic, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    if latest.metadata.form == '10-K':
        return figure_table_ids(chosen, eligible)
    return quarterly_figure_ids(latest, eligible, scope_policy)


def debt_row_ids(chosen, eligible, scope_policy=None):
    """v12 (#1243): the debt-note area rows, which bound_candidate_rows admits at the end of the promoted tier."""
    return frozenset(key for key, kind in area_row_kinds(chosen, eligible, scope_policy).items() if kind == 'debt_note')


def must_keep_kinds(chosen, eligible, scope_policy=None):
    """v8 (#1216): {chunk_id: 'figure'|'liquidity'|'legal'} for the latest periodic filing only, in document order:
    its figure rows, its liquidity area rows, its Item 3 and legal-note area rows and, for a 10-Q, its Part II Item 1
    rows (at most four). v12 (#1243): debt-note area rows are never must-keep. Run and source-free replay pass the
    same window and eligibility."""
    periodic = [s for s in chosen if s.metadata.form in {'10-K', '10-Q'}]
    if not periodic:
        return {}
    latest = max(periodic, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    figures = set(_figure_rows(chosen, eligible, scope_policy))
    areas = area_row_kinds(chosen, eligible, scope_policy)
    labels = chunk_items(latest) if latest.metadata.form == '10-Q' else {}
    kinds, part_ii = {}, 0
    for chunk in latest.chunks:
        key = chunk.chunk_id
        if key not in eligible:
            continue
        if key in figures:
            kinds[key] = 'figure'
        elif key in areas and areas[key] != 'debt_note':
            kinds[key] = 'liquidity' if areas[key] == 'liquidity' else 'legal'
        elif labels.get(key) == ('ii', '1') and part_ii < PART_II_ITEM_1_LIMIT:
            part_ii += 1
            kinds[key] = 'legal'
    return kinds


def coverage_area_classes(chosen, *, note_window, report_scope_policy):
    """Coverage v2 area classes {chunk_id: area} over the pool's own window and eligibility:
    legal = area Item 3 and notes rows plus a newer latest 10-Q's Part II Item 1; liquidity = area
    liquidity rows; risks = 10-K Item 1A and 10-Q Part II Item 1A (heading or layout labels).
    Run passes `_window`'s choice; source-free replay passes `replay_window`'s, which equals it."""
    eligible = {c.chunk_id for c in _topic_chunks_from_window(chosen, report_scope_policy=report_scope_policy,
        note_window=note_window)}
    classes = {key: 'liquidity' if kind == 'liquidity' else 'legal'
               for key, kind in area_row_kinds(chosen, eligible, report_scope_policy).items() if kind != 'debt_note'}
    periodic = [s for s in chosen if s.metadata.form in {'10-K', '10-Q'}]
    latest = max(periodic, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession)) if periodic else None
    for source in chosen:
        form = source.metadata.form.removesuffix('/A')
        if form not in {'10-K', '10-Q'}:
            continue
        for key, (part, item) in chunk_items(source).items():
            if key not in eligible:
                continue
            if form == '10-Q' and source is latest and part == 'ii' and item == '1':
                classes.setdefault(key, 'legal')
            elif item == '1a' and (form == '10-K' or part == 'ii'):
                classes.setdefault(key, 'risks')
    return classes


# ---------------------------------------------------------------- the plan's need retrieval (#1269, #1290, #1292)
# Each text or metric pick of the plan is one need, its ID after the plan's topic IDs in one namespace (T#, text picks
# then metric picks; report_planner.pick_need_ids); its rows are its entry's chunks inside topic scope (a metric's
# cells mapped to the chunks that hold them; a face-statement cell sits outside topic scope, so such a pick has no
# row). The pool ranks them by priority (v14).
NEED_RETRIEVAL_POLICY = 'report-need-retrieval.v3'  # v3 (#1394 M8): a dense failure refuses
PICK_ROWS = 3


def plan_picks(plan):
    """The plan's picks in need order: text picks, then metric picks."""
    return [*plan['text_picks'], *plan['metric_picks']]


def _entries(inventory):
    out = {}
    for f in inventory['filings']:
        for family in ('notes', 'sections'):
            out.update({e['id']: e for e in f[family]})
        out.update({x['id']: x for p in f['periods'] for x in p['figures']})
    return out


def pick_scopes(plan, inventory, *, topic_ids, cell_chunks):
    """{pick need ID: chunk IDs} for the plan's picks in order: a text entry's chunks, or a metric's cell chunks
    (``cell_chunks``: {block id: chunk IDs}), inside topic scope, in inventory order. An empty list is a pick with no
    row route (a face-statement cell, or an entry wholly outside the window's topic scope)."""
    from stock_mates.research.report_planner import pick_need_ids
    entries = _entries(inventory)
    out = {}
    for need_id, pick in zip(pick_need_ids(plan), plan_picks(plan), strict=True):
        entry = entries[pick['id']]
        ids = (entry['chunk_ids'] if pick['kind'] != 'metric'
               else [c for b in entry['cells'] for c in cell_chunks.get(b, ())])
        out[need_id] = [c for c in dict.fromkeys(ids) if c in topic_ids]
    return out


def need_specs(plan, *, scopes):
    """Each pick need with its scope (``scopes``, from pick_scopes)."""
    from stock_mates.research.report_planner import pick_need_ids
    return [{'id': need_id, 'objective': p['objective'], 'priority': p['priority'], 'scope': list(scopes[need_id])}
            for need_id, p in zip(pick_need_ids(plan), plan_picks(plan), strict=True)]


def need_rows(fused, scope):
    """A need's rows: the top PICK_ROWS of its fused ranking, then the rest of its scope in order."""
    return [*dict.fromkeys([*fused, *scope])][:PICK_ROWS]


def pool_needs(specs, retrieval):
    """{need id: {'priority', 'ids'}} for the pool from the specs and the need retrieval record."""
    return {s['id']: {'priority': s['priority'], 'ids': list(retrieval['needs'][s['id']]['ids'])} for s in specs}


def cell_chunks(sources):
    """{block id: chunk IDs} over the sources' chunk spans (a metric pick's cells)."""
    out = {}
    for source in sources:
        for chunk in source.chunks:
            for span in chunk.body_source_spans:
                out.setdefault(span.block_id, []).append(chunk.chunk_id)
    return out


def need_request_digest(plan):
    """The request a need retrieval's dense queries bind: the plan."""
    return canonical_json_digest_v1('report-need-request.v3', {'plan_digest': plan['plan_digest']})


def need_ranks(needs, *, topic_ok, exclude):
    """v13 (#1269): {chunk id: {need id: [priority, rank]}} from ``needs`` ({need id: {'priority', 'ids'}}), each
    need's ids ranked 1.. in order, inside the topic scope. Figure and area rows (``exclude``) take none."""
    if needs is None:
        return {}
    if type(needs) is not dict:
        raise ValueError('candidate_pool_needs_invalid')
    out = {}
    for key, need in needs.items():
        if (key not in NEED_IDS or type(need) is not dict or set(need) != {'priority', 'ids'}
                or need['priority'] not in PRIORITIES or type(need['ids']) is not list or len(need['ids']) > PICK_ROWS
                or len(set(need['ids'])) != len(need['ids']) or not set(need['ids']) <= topic_ok):
            raise ValueError('candidate_pool_needs_invalid')
        for rank, chunk_id in enumerate(need['ids'], 1):
            if chunk_id not in exclude:
                out.setdefault(chunk_id, {})[key] = [need['priority'], rank]
    return out


def build_candidate_pool(*, sources, cutoff, rankings, byte_limit,
                         retain_inputs=False, report_scope_policy=None,
                         priority_policy=None, needs=None, window=None):
    # #1227: the caller's limit is the forecast's (the writer profile's budget or request room), admitted again by
    # pool_preflight; only the empty pool is a floor here.
    if type(byte_limit) is not int or byte_limit < len(canonical_json_bytes_v1(factor_candidates([]))):
        raise ValueError('candidate_pool_limit_invalid')
    chosen, foundation, annual_only, provenance = (
        _window(sources,cutoff,report_scope_policy) if window is None else window)
    eligible = {c.chunk_id:c for c in _topic_chunks_from_window(chosen, report_scope_policy=report_scope_policy,
        note_window=tuple(s for s in sources if _time(s.metadata.acceptance_time) <= _time(cutoff)))}
    topic_scope_ids = {c.chunk_id for c in topic_scope(eligible.values())}
    foundation_ids = {c.chunk_id for c in foundation}
    topic_ranks = {}
    for topic, ids in rankings.items():
        if len(ids)>10 or len(set(ids))!=len(ids) or not set(ids)<=topic_scope_ids:
            raise ValueError('topic_candidate_outside_scope')
        for rank,chunk_id in enumerate(ids,1):
            topic_ranks.setdefault(chunk_id,{})[topic]=rank
    selected = {c.chunk_id:c for c in foundation if c.chunk_id in eligible}
    selected.update({key:eligible[key] for key in topic_ranks})
    added = ()
    if priority_policy in FIGURE_ROW_POLICIES:
        added = figure_row_ids(chosen, eligible, priority_policy, report_scope_policy)
        for key in added:
            selected.setdefault(key, eligible[key])
    picked = (need_ranks(needs, topic_ok=topic_scope_ids, exclude=set(added))
              if priority_policy == POOL_PRIORITY_POLICY else {})
    for key in picked:
        selected.setdefault(key, eligible[key])
    source_by_snapshot = {s.metadata.snapshot_id:s for s in chosen}
    amendments = [{**a, 'changed_sections':list(a['changed_sections'])}
                  for a in provenance]
    rows=[]
    for key,chunk in selected.items():
        source = source_by_snapshot[chunk.snapshot_id]
        rows.append(candidate_row(chunk,source,amendments=amendments,
            topic_ranks=topic_ranks.get(key,{}),foundation=key in foundation_ids))
        if key in picked:
            rows[-1]['need_ranks']=picked[key]
    result=bound_candidate_rows(rows, byte_limit=byte_limit,
        limitations=(['amendment_unresolved_annual_snapshot'] if annual_only else [])
                    + annual_notes_limitations(chosen, report_scope_policy),
        excluded_foundation_chunk_count=len(foundation_ids-set(eligible)),priority_policy=priority_policy,
        must_keep=(must_keep_kinds(chosen, eligible, report_scope_policy)
                   if priority_policy == POOL_PRIORITY_POLICY else None),
        structure=_pool_structure(sources, priority_policy),
        debt_rows=(debt_row_ids(chosen, eligible, report_scope_policy)
                   if priority_policy == POOL_PRIORITY_POLICY else None))
    if retain_inputs:
        result['inputs']=rows
    return result


def _pool_structure(sources, priority_policy):
    if priority_policy != POOL_PRIORITY_POLICY:
        return None
    from stock_mates.research.report_planner_led_packing import packing_structure
    return packing_structure(sources)


def heading_fields(chunk, document):
    """A pool row's section headings: the chunk's own section path (Part/Item labels and topic eligibility read it) and,
    for a packed v6 MD&A chunk only (#1558), every sub-heading path it holds, which the writer and citation labels show."""
    heading=next(s.heading_path for s in document.sections if s.section_id==chunk.section_id)
    fields={'heading_path':list(heading)}
    if chunk.heading_paths is not None:
        fields['heading_paths']=[list(path) for path in chunk.heading_paths]
    return fields


def packed_paths(row):
    """A passage citation's sub-heading paths (#1558): present only for a packed v6 MD&A passage."""
    return {'heading_paths': row['heading_paths']} if 'heading_paths' in row else {}


def notes_caption_fields(chunk, source):
    """#1608: ``{'notes_caption': caption}`` for a passage that opens inside a notes region governed by the notes
    section's scale caption (report_presentation_context.notes_caption), else ``{}``. Hidden from the writer; only the
    withholding check reads it (rule N7). It grants no scale."""
    from stock_mates.research.report_presentation_context import notes_caption
    spans = chunk.body_source_spans
    found = notes_caption(source.document, spans[0].block_id) if spans else None
    return {} if found is None else {'notes_caption': found['caption']}


def candidate_row(chunk, source, *, amendments, topic_ranks, foundation):
    from stock_mates.research.report_scale import scale_fields
    return {'chunk_id':chunk.chunk_id,'body':chunk.body,'context':chunk.context,
                     'snapshot_id':chunk.snapshot_id,'snapshot_digest':chunk.snapshot_digest,
                     'body_kind':chunk.body_kind,
                     'amendments':[a for a in amendments if a['original_snapshot_id']==chunk.snapshot_id
                                   or a['amendment_snapshot_id']==chunk.snapshot_id],
                     'section_id':chunk.section_id,**heading_fields(chunk, source.document),
                     **scale_fields(chunk, source),**notes_caption_fields(chunk, source),
                     'form':source.metadata.form,'accession':source.metadata.accession,
                     'report_date':str(source.metadata.report_date),
                     'acceptance_time':source.metadata.acceptance_time,
                     'topic_ranks':topic_ranks,'foundation':foundation}


def bound_candidate_rows(rows, *, byte_limit, limitations=(),
                         excluded_foundation_chunk_count=0, priority_policy=None, must_keep=None, structure=None,
                         debt_rows=None):
    """The pool priority/byte policy, also used for source-free replay.

    ``None`` is the original policy. v2 (#979) admits the 10-Q non-risk rows
    newest period first, so the byte limit drops the oldest quarter's text, then
    lists the admitted and omitted rows in the original order; an untruncated
    pool is therefore identical under both.

    v9 (#1219) counts ``byte_limit`` on the lean writer rows as they sit in the raw writer request: admission uses
    each row's upper bound (writer_row_bound_bytes), and ``visible_bytes`` records the exact count of the admitted
    rows, which pool_package checks again. ``structure`` is the pool's packing_structure. ``None`` (tests only)
    still counts the stored factored form.
    """
    if type(byte_limit) is not int or byte_limit<len(canonical_json_bytes_v1(factor_candidates([]))):
        raise ValueError('candidate_pool_limit_invalid')
    if priority_policy not in {None, *POOL_PRIORITY_POLICIES}:
        raise ValueError('candidate_pool_policy_invalid')
    if (priority_policy == POOL_PRIORITY_POLICY) != isinstance(must_keep, dict) or must_keep and (
            not set(must_keep.values()) <= set(MUST_KEEP_KINDS)):
        raise ValueError('candidate_pool_must_keep_invalid')
    if (priority_policy == POOL_PRIORITY_POLICY) != isinstance(structure, dict):
        raise ValueError('candidate_pool_structure_invalid')
    # v12 (#1243): the debt-note rows are required, so a caller that leaves them out fails rather than reverting to v11.
    if (priority_policy == POOL_PRIORITY_POLICY) != isinstance(debt_rows, frozenset):
        raise ValueError('candidate_pool_debt_rows_invalid')
    priority,admitted_order,costs,_=_admission(rows,byte_limit=byte_limit,priority_policy=priority_policy,
                                               must_keep=must_keep,structure=structure,debt_rows=debt_rows)
    ordered=sorted(rows,key=priority)
    accepted, omitted = [], []
    used=1  # v9: the array's brackets, less the first row's comma
    for row in (ordered if priority_policy is None else admitted_order):
        candidate={**row,'id':f'c{len(accepted)+1}'}
        if priority_policy is None:
            fits=len(canonical_json_bytes_v1(factor_candidates([*accepted,candidate])))<=byte_limit
        else:
            cost=costs[row['chunk_id']]
            fits=used+cost<=byte_limit
        if fits:
            accepted.append(candidate)
            if priority_policy is not None:used+=cost
        else:
            omitted.append({'chunk_id':row['chunk_id'],'form':row['form'],
                            'accession':row['accession'],'section_id':row['section_id'],
                            'topic_ranks':row['topic_ranks'],
                            **({} if must_keep is None else {'kind':must_keep.get(row['chunk_id'])}),
                            **({'need_ranks':row['need_ranks']} if row.get('need_ranks') else {})})
    if priority_policy is not None:
        kept={row['chunk_id'] for row in accepted}
        accepted=[{**row,'id':f'c{i}'} for i,row in enumerate((r for r in ordered if r['chunk_id'] in kept),1)]
        position={row['chunk_id']:i for i,row in enumerate(ordered)}
        omitted.sort(key=lambda row:position[row['chunk_id']])
        sent=pool_visible_bytes(accepted,structure)
        if sent>byte_limit:
            raise ValueError('candidate_pool_limit_invalid')
    factored=factor_candidates(accepted)
    limitations=list(limitations)
    if omitted:
        limitations.append('candidate_pool_truncated')
        for kind in MUST_KEEP_KINDS:
            # Count-free (numeric N3): the writer sees package limitations.
            form=next((row['form'] for row in omitted if row.get('kind')==kind),None)
            if form is not None:
                limitations.append(f'candidate_pool_omitted:{kind}:{form}')
    return {'expanded':accepted,'factored':factored,'omitted':omitted,
            'serialized_bytes':len(canonical_json_bytes_v1(factored)),
            **({} if priority_policy is None else {'visible_bytes':sent}),
            'excluded_foundation_chunk_count':excluded_foundation_chunk_count,
            'limitations':limitations}


def _admission(rows, *, byte_limit, priority_policy, must_keep, structure, debt_rows):
    """bound_candidate_rows' admission order: (priority, v11 admission order, row costs, demoted copies)."""
    admitted_order=costs=None;demoted=set()
    debt_rows = debt_rows or frozenset()
    def priority(row):
        if row['topic_ranks']:
            return (0,min(row['topic_ranks'].values()),row['acceptance_time'],row['chunk_id'])
        if row['form'].startswith('10-K'):
            order=1
        elif row['form'].startswith('10-Q'):
            order=2 if any(re.search(r'\bitem\s+1a\b',h,re.I) for h in row['heading_path']) else 3
        else:
            order=4
        timestamp = _time(row['acceptance_time']).timestamp()
        if order==4:
            timestamp = -timestamp
        return (order,0,timestamp,row['chunk_id'])
    def admission(row):
        key=priority(row)
        if key[0]==3:
            # Newest period first; a late amendment of an older quarter does not outrank it,
            # and a filing without a period date ranks as the oldest.
            try:
                period=date.fromisoformat(row['report_date']).toordinal()
            except (TypeError, ValueError):
                period=0
            return (3,-period,-key[2],row['chunk_id'])
        return key
    def period(row):
        try:return date.fromisoformat(row['report_date']).toordinal()
        except (TypeError,ValueError):return 0
    latest=max((period(r) for r in rows if r['form'].removesuffix('/A')=='10-Q'),default=0)
    source_positions={r['chunk_id']:i for i,r in enumerate(rows)}
    def item_of(row):
        return next((m.group(1).lower() for h in reversed(row['heading_path']) if (m:=_ITEM.search(h))),None)
    def quarter_item(row):
        # The latest 10-Q's foundation Item 2, Item 1A and Part II Item 1 rows: v15's promoted rows and v16's streams.
        # Foundation eligibility already used sequential Part context; retained
        # heading paths can omit/inherit Part incorrectly. Do not reinterpret it here.
        item=item_of(row)
        latest_quarter=(row['foundation'] and row['form'].removesuffix('/A')=='10-Q'
                        and latest>0 and period(row)==latest)
        return item if latest_quarter and (item in {'2','1a'} or priority_policy==POOL_PRIORITY_POLICY and item=='1') else None
    def admission_v3(row):
        key=admission(row)
        item=item_of(row)
        promoted=quarter_item(row) is not None
        # Figure and area rows are the only rows neither foundation, topic-ranked nor need-ranked (they take no need
        # ranks, v13).
        added=(priority_policy in FIGURE_ROW_POLICIES and not row['foundation'] and not row['topic_ranks']
               and not row.get('need_ranks'))
        promoted=promoted or added
        position=source_positions[row['chunk_id']]
        if promoted and priority_policy==POOL_PRIORITY_POLICY:
            # Since v6 (kept by v7): the capped area/figure rows and the latest 10-Q's Part II Item 1 lead the promoted tier, so a
            # full quarter pool trims the latest-quarter MD&A tail before them. v12 (#1243): debt-note rows end the
            # promoted tier, so they displace only the remaining foundation.
            position=(2 if row['chunk_id'] in debt_rows else 0 if added or item=='1' else 1,position)
        return (0 if key[0]==0 else 1 if promoted else 2,key if key[0]==0 or not promoted else position)
    keep_positions={key:i for i,key in enumerate(must_keep or {})}
    def admission_v8(row):
        # v8 (#1216): must-keep rows first, in document order; a topic-rank tie admits the newest filing first.
        if row['chunk_id'] in keep_positions:
            return (0,keep_positions[row['chunk_id']])
        tier,key=admission_v3(row)
        newest=-_time(row['acceptance_time']).timestamp()
        best=min((PRIORITY_ORDER[p],r) for p,r in row['need_ranks'].values()) if row.get('need_ranks') else None
        if tier==0:
            key=(0,key[1],newest,row['chunk_id'])
        if best is not None and best[0]==PRIORITY_ORDER['high']:
            # v14 (#1310): a high-priority need row ranks ahead of the promoted tier (v16 reads only tiers 0, 4 and 6:
            # must-keep rows, the promoted rows its streams take, and the background order of unclaimed rows).
            return (2,(*best,newest,row['chunk_id']))
        if tier==0:
            return (3,key)
        if tier==2:
            # v13 (#1269): a need-ranked background row comes after promoted, ahead of the other background rows.
            if best is not None:
                return (5,(*best,newest,row['chunk_id']))
            return (6,key)
        return (4,key)
    if priority_policy is not None:
        # The restated-copy rule's early rows stay must-keep, topic and promoted rows (v11 to v13).
        early={row['chunk_id'] for row in rows if row['chunk_id'] in keep_positions or admission_v3(row)[0]<=1}
        costs={row['chunk_id']:writer_row_bound_bytes(row,structure,len(rows))+1 for row in rows}
        must=sorted((row for row in rows if row['chunk_id'] in keep_positions),key=admission_v8)
        def stream(row):
            tier,key=admission_v8(row)
            if tier==4:  # a promoted row (v12 position key: 0 area and figure rows, 1 the quarter's text, 2 debt rows)
                return 'debt' if key[0]==2 else 'area' if key[0]==0 else 'risk' if item_of(row)=='1a' else 'mdna'
            item=quarter_item(row)
            return None if item is None else 'area' if item=='1' else 'risk' if item=='1a' else 'mdna'
        picks,topics,streams={},{},{name:[] for name in POOL_STREAMS}
        for row in rows:
            chunk=row['chunk_id']
            if chunk in keep_positions:
                continue
            if (name:=stream(row)) is not None:
                streams[name].append(row)  # source order
            for need,(level,rank) in (row.get('need_ranks') or {}).items():
                picks.setdefault((PRIORITY_ORDER[level],int(need[1:])),[]).append((rank,chunk,row))
            for topic,rank in row['topic_ranks'].items():
                topics.setdefault(int(topic[1:]),[]).append((rank,chunk,row))
        def ranked(claims):
            return [row for _rank,_chunk,row in sorted(claims,key=lambda claim:claim[:2])]
        objectives=[*(ranked(picks[key]) for key in sorted(picks)),*(streams[name] for name in POOL_STREAMS),
                    *(ranked(topics[key]) for key in sorted(topics))]
        taken=_value_order(rows,must=must,objectives=[o for o in objectives if o])
        chosen={row['chunk_id'] for row in (*must,*taken)}
        base=[*must,*taken,*sorted((row for row in rows if row['chunk_id'] not in chosen),key=admission_v8)]
        def admit(demoted):
            order=[r for r in base if r['chunk_id'] not in demoted]+[r for r in base if r['chunk_id'] in demoted]
            room,kept=byte_limit-1,set()
            for r in order:
                if costs[r['chunk_id']]<=room:
                    kept.add(r['chunk_id']);room-=costs[r['chunk_id']]
            return order,kept
        # v11 (#1220): a copy is demoted only while the newer text covering it is admitted. Start from every copy
        # and restore, each round, the copies whose admitted early, non-demoted newer rows no longer cover them; the
        # demoted set only shrinks, so this stops within len(rows)+1 rounds, and it reads sets only (order-free).
        index=_shingle_index(rows,period)
        demoted=restated_ids(rows,early=early,must_keep=keep_positions,period=period,index=index)
        for _ in range(len(rows)+1):
            admitted_order,kept=admit(demoted)
            covered=covered_ids(demoted,covering=(kept&early)-demoted,index=index)
            if covered==demoted:break
            demoted=covered
    return priority,admitted_order,costs,demoted


def restated_copy_ids(rows, *, byte_limit, must_keep, structure, debt_rows):
    """#1246: the restated copies (v11, #1220) that bound_candidate_rows demotes for these candidate rows, at its
    fixed point: a copy is in the set only while the newer text covering it is admitted. Same arguments as the
    pool builder under POOL_PRIORITY_POLICY; reads the rows only."""
    return _admission(rows,byte_limit=byte_limit,priority_policy=POOL_PRIORITY_POLICY,must_keep=must_keep,
                      structure=structure,debt_rows=debt_rows)[3]


def _value_order(rows, *, must, objectives):
    """v16 (#1481): the floor, then the value order, of the claimed rows (must-keep rows are placed by the caller)."""
    by_id={row['chunk_id']:row for row in rows}
    filings={row['accession']:_time(row['acceptance_time']) for row in rows
             if row['form'].removesuffix('/A') in ('10-K','10-Q')}
    age={chunk:sum(1 for t in filings.values() if t>_time(row['acceptance_time'])) for chunk,row in by_id.items()}
    claims={}
    for objective in objectives:
        for rank,row in enumerate(objective,1):
            claims.setdefault(row['chunk_id'],[]).append(rank)
    done={row['chunk_id'] for row in must};out=[]
    for k in range(PICK_ROWS):
        for objective in objectives:
            if k<len(objective) and (chunk:=objective[k]['chunk_id']) not in done:
                done.add(chunk);out.append(objective[k])
    def key(chunk):
        value=sum(1/(RANK_FUSION_K+rank) for rank in claims[chunk])/(1+age[chunk])
        return (-value,-_time(by_id[chunk]['acceptance_time']).timestamp(),chunk)
    out.extend(by_id[chunk] for chunk in sorted((chunk for chunk in claims if chunk not in done),key=key))
    return out


_WORD = re.compile(r'\w+')


def _shingles(body):
    words = _WORD.findall(body.lower())
    n = RESTATED_SHINGLE_WORDS
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def _shingle_index(rows, period):
    return ({row['chunk_id']: _shingles(row['body']) for row in rows}, {row['chunk_id']: period(row) for row in rows})


def restated_ids(rows, *, early, must_keep, period, index=None):
    """v11 (#1220): the rows whose text a newer filing restates. A row is a copy when it is not must-keep, has a
    period date (period > 0) and at least one shingle, and at least 80% of its shingles are in the union of the
    shingles of the rows in ``early`` from a strictly newer period that are not copies themselves. Periods are taken
    newest first. Digits are kept, so a changed figure counts as changed wording. Reads only the rows: no byte limit,
    profile or model. bound_candidate_rows then keeps only the copies whose covering rows are admitted, which
    reads the limit."""
    shingles, periods = index or _shingle_index(rows, period)
    num, den = RESTATED_CONTAINMENT
    copies, newer = set(), set()
    for value in sorted({p for p in periods.values() if p > 0}, reverse=True):
        keys = [k for k in shingles if periods[k] == value]
        copies.update(k for k in keys if k not in must_keep and shingles[k]
                      and den * len(shingles[k] & newer) >= num * len(shingles[k]))
        newer = newer.union(*(shingles[k] for k in keys if k in early and k not in copies))
    return copies


def covered_ids(keys, *, covering, index):
    """The keys at least 80% covered by the shingles of ``covering`` rows from a strictly newer period."""
    shingles, periods = index
    num, den = RESTATED_CONTAINMENT
    def union(value):
        return set().union(*(shingles[k] for k in covering if periods[k] > value))
    unions = {value: union(value) for value in {periods[k] for k in keys}}
    return {k for k in keys if den * len(shingles[k] & unions[periods[k]]) >= num * len(shingles[k])}


def pool_visible_bytes(rows, structure, topic_ids=None):
    """The exact v9 count: the admitted rows' lean writer rows, aliased P1.. in pool order, each without its scale
    (admission_row, #1567)."""
    aliases={r['chunk_id']:f'P{i}' for i,r in enumerate(rows,1)}
    topics=topic_ids if topic_ids is not None else {t for r in rows for t in r['topic_ranks']}
    latest=latest_by_topic(rows,topics)
    return visible_bytes(writer_row(package_passage(admission_row(r),aliases=aliases,latest=latest,
                                                    info=structure.get(r['chunk_id'],{}))) for r in rows)


# Pure request construction and ranking replay: shared by the producers and the
# source-free receipt verifier, which never imports executable orchestration (#1024).
def _component(*, strategy, scope, ranking, lineage):
    return HybridComponentRankingV1(
        kind='ranking', strategy_id=strategy, scope_digest=scope,
        ranking=tuple(ranking), lineage_digest=canonical_json_digest_v1(
            'report-topic-ranking-lineage.v1',lineage),
        coverage_complete=True, availability_code='ok')


def replay_report_topic_rankings(*, root, plan, record, profile):
    """Recompute retained component lineage and fusion without sources or indexes.

    Each retained dense query must carry the receipt policy's embedding profile (#1121).
    """
    from stock_mates.retrieval.dense_contracts import load_dense_query
    from stock_mates.research.bindings import verify_resolved_corpus_narrowing_v1
    try:
        if (record['plan_digest'] != plan['plan_digest']
                or record['plan_content_digest'] != canonical_json_digest_v1('report-topic-plan-binding.v1', plan)):
            raise ValueError
        if isinstance(root, dict):
            root=ResolvedCorpusBindingV1.model_validate(root)
        selected=ResolvedCorpusBindingV1.model_validate(record['selected_binding'])
        verify_resolved_corpus_narrowing_v1(root=root,child=selected)
        ids=tuple(c.chunk_id for c in selected.candidates)
        eligible=set(ids)
        lexical,dense={},{}
        topic_ids={t['id']for t in plan['topics']}
        if set(record['components'])!=topic_ids or set(record['lexical_variants'])!=topic_ids:
            raise ValueError
        for topic in plan['topics']:
            key=topic['id']
            variants=record['lexical_variants'][key]
            if variants['queries']!=list(build_query_variants(topic['objective'],symbol=record['symbol'])):
                raise ValueError
            rankings=tuple(tuple(r)for r in variants['rankings'])
            if len(rankings)!=len(variants['queries']) or any(
                    len(r)>10 or len(set(r))!=len(r) or not set(r)<=eligible for r in rankings):
                raise ValueError
            lexical[key]=_component(strategy='existing-variant-rrf-k60.v1',
                scope=selected.binding_digest,ranking=fuse_product_rankings(rankings),
                lineage={'objective':topic['objective'],'scope_digest':selected.binding_digest,
                         'variants':variants})
            if lexical[key].model_dump(mode='json')!=record['components'][key]['lexical']:
                raise ValueError
            raw=record['components'][key]['dense']
            if raw is not None:
                lineage=record['dense_lineage'][key]
                query=load_dense_query(lineage['query'])
                if (query.profile!=profile or query.objective!=topic['objective'] or query.need_id!=key
                        or query.binding_digest!=selected.binding_digest
                        or query.request_digest!=plan['plan_digest']
                        or lineage['index_digest']!=record['index_digest']):
                    raise ValueError
                dense[key]=_component(strategy='dense-objective-cosine-rrf60.v1',
                    scope=selected.binding_digest,ranking=lineage['ranking'],lineage=lineage)
                if dense[key].model_dump(mode='json')!=raw:
                    raise ValueError
        computed=fuse_topic_rankings(lexical=lexical,dense=dense or None,
            eligible_ids=ids,unavailable_code=record['unavailable_code'] or 'dense_index_unavailable')
        if any(computed[k]!=record[k] for k in computed):
            raise ValueError
        return computed['rankings']
    except (ValueError,KeyError,TypeError,AttributeError) as error:
        raise ValueError('topic_replay_integrity') from error


def replay_report_needs(*, root, specs, record, profile, symbol, request_digest):
    """#1269: recompute a need retrieval record's lineage, fusion and rows without sources or indexes. Each need's
    child binding is rebuilt from the root and its scope; its lexical variants must be today's, its rankings inside
    its scope, and its dense query bound to its own objective, need ID, scope binding and request."""
    from stock_mates.research.bindings import build_child_resolved_corpus_binding_v1
    from stock_mates.retrieval.dense_contracts import load_dense_query
    try:
        if isinstance(root, dict):
            root = ResolvedCorpusBindingV1.model_validate(root)
        if (record['policy'] != NEED_RETRIEVAL_POLICY or record['symbol'] != symbol
                or record['request_digest'] != request_digest
                or set(record['needs']) != {s['id'] for s in specs}):
            raise ValueError
        candidates = {c.chunk_id: c for c in root.candidates}
        if record['unavailable_code'] is not None and not any(s['scope'] for s in specs):
            raise ValueError
        for spec in specs:
            need = record['needs'][spec['id']]
            scope = list(spec['scope'])
            if not scope:
                if need != {'objective': spec['objective'], 'scope': [], 'ids': []}:
                    raise ValueError
                continue
            if not set(scope) <= set(candidates) or len(set(scope)) != len(scope):
                raise ValueError
            chosen = tuple(c for k, c in candidates.items() if k in set(scope))
            snapshots = {c.snapshot_id for c in chosen}
            child = build_child_resolved_corpus_binding_v1(root=root, candidates=chosen,
                documents=tuple(d for d in root.documents if d.snapshot_id in snapshots))
            variants = need['lexical_variants']
            try:
                expected = list(build_query_variants(spec['objective'], symbol=symbol))
            except ValueError:
                expected = []
            rankings = tuple(tuple(r) for r in variants['rankings'])
            if (variants['queries'] != expected or len(rankings) != len(expected)
                    or any(len(r) > 10 or len(set(r)) != len(r) or not set(r) <= set(scope) for r in rankings)
                    or need['binding_digest'] != child.binding_digest or need['scope'] != scope
                    or need['objective'] != spec['objective']):
                raise ValueError
            lexical = _component(strategy='existing-variant-rrf-k60.v1', scope=child.binding_digest,
                ranking=fuse_product_rankings(rankings) if rankings else (),
                lineage={'objective': spec['objective'], 'scope_digest': child.binding_digest, 'variants': variants})
            dense = None
            lineage = need['dense_lineage']
            if lineage is not None:
                query = load_dense_query(lineage['query'])
                if (query.profile != profile or query.objective != spec['objective'] or query.need_id != spec['id']
                        or query.binding_digest != child.binding_digest or query.request_digest != request_digest
                        or lineage['index_digest'] != record['index_digest']):
                    raise ValueError
                dense = _component(strategy='dense-objective-cosine-rrf60.v1', scope=child.binding_digest,
                                   ranking=lineage['ranking'], lineage=lineage)
            elif record['unavailable_code'] is None:
                raise ValueError
            fused = fuse_topic_rankings(lexical={spec['id']: lexical.model_dump(mode='json')},
                dense={spec['id']: dense.model_dump(mode='json')} if dense is not None else None,
                eligible_ids=tuple(scope), unavailable_code=record['unavailable_code'] or 'dense_index_unavailable')
            if (need['components'] != fused['components'] or need['mode'] != fused['mode']
                    or need['fused'] != fused['rankings'][spec['id']]
                    or need['ids'] != need_rows(fused['rankings'][spec['id']], scope)):
                raise ValueError
        return {s['id']: list(record['needs'][s['id']]['ids']) for s in specs}
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError('need_replay_integrity') from error
