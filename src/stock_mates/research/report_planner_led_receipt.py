"""Planner-led receipt: open checks, source-free deterministic replay and atomic save.

Opening a saved report (#1390, owner decision D1 B) checks the schema, the seal, every referenced source object and
that every citation resolves in the receipt's own ``sources/``; it never replays. Full deterministic replay
(``verify_planner_receipt``) runs at save, offline (``stockmates verify-receipt``) and in tests. Retained structural
documents/chunks supply replay; no raw filing, provider, index, current registry or Workbench reader is required.
Digests bind integrity, not authenticity or semantic truth.

Receipt v2 (#1069) stores each retained source record and the corpus root once,
as ``sources/<sha256>.json`` beside the receipts, and seals only their hashes.
The selected binding is rebuilt from the root and the replayed eligible set.
"""
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from threading import Lock
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stock_mates import file_lock
from stock_mates.research.canonical import canonical_json_bytes_v1, canonical_json_digest_v1, load_canonical_json_v1
from stock_mates.research.conversation_contracts import canonical_digest
from stock_mates.research.report_planner_led import (
    bound_candidate_rows, expand_candidates, factor_candidates, candidate_row, _topic_chunks_from_window, topic_scope, _PART,
    figure_row_ids, FIGURE_ROW_POLICIES, must_keep_kinds, POOL_PRIORITY_POLICY, debt_row_ids,
    packed_paths,
)
from stock_mates.research.report_planner import MAX_METRIC_PICKS, MAX_TEXT_PICKS, MAX_TOPICS, OBJECTIVE_BYTES
from stock_mates.research.report_source_first import _section_allowed, amendment_section_labels
from stock_mates.research.report_planner_led_packing import packing_structure
from stock_mates.research.report_planner_led_writer import target_financials
from stock_mates.retrieval.artifact_publication import fsync_directory, is_link, link_file
from stock_mates.retrieval.document_index_v3 import DocumentChunkV3, verify_document_chunks_v3
from stock_mates.retrieval.sec_structural_extraction import (
    SecStructuralDocumentV1, _digest as structural_digest, validate_xbrl_figures, validate_xbrl_tagged_ranges)
from stock_mates.retrieval.sec_primary_filing import SecPrimaryFilingMetadataV2, verify_sec_primary_filing_metadata

MAX_RECEIPT_BYTES=160*1024*1024
# #1134: the saved receipt holds only source hashes (#1069), so it keeps the 160 MiB cap above,
# each referenced object keeps it too, and the referenced closure (sources plus root) has its own.
MAX_SOURCE_CLOSURE_BYTES=512*1024*1024
RECEIPT_CAPACITY_POLICY='report-receipt-capacity.v1'
# One reference in the saved form: a 64-hex key plus JSON framing.
SOURCE_REF_BYTES=128


# v3 (#1349): the saved journey is the report alone (research-journey.v2) and capacity drops the selector placeholder.
RECEIPT_SCHEMA='report-planner-led-receipt.v3'
RETIRED_RECEIPT_SCHEMAS=frozenset({'report-planner-led-receipt.v1','report-planner-led-receipt.v2'})
SOURCE_STORE_DIRECTORY='sources'


class PlannerLedReceiptV3(BaseModel):
    """The saved, sealed form: sources and root are referenced by content hash."""
    model_config=ConfigDict(extra='forbid',frozen=True)
    schema_version: Literal['report-planner-led-receipt.v3']=RECEIPT_SCHEMA
    record: dict
    receipt_digest: str


class PlannerReceipt(BaseModel):
    """A receipt in memory: the complete record and the seal of its saved form."""
    model_config=ConfigDict(extra='forbid',frozen=True)
    record: dict
    receipt_digest: str

    def sealed(self):
        compact,_objects=compact_record(self.record)
        return PlannerLedReceiptV3(record=compact,receipt_digest=self.receipt_digest)


def seal_record(record):
    """Seal of a complete record: the digest of its saved form, which holds only source hashes."""
    return _seal_compact(compact_record(record)[0])


def _seal_compact(compact):
    return canonical_json_digest_v1(RECEIPT_SCHEMA,compact)


class ReceiptSourceStore:
    """Write-once content-addressed objects: the file name is the SHA-256 of its bytes."""
    def __init__(self, directory):
        self.directory=Path(directory)

    def _path(self, key):
        if type(key) is not str or not re.fullmatch(r'[0-9a-f]{64}',key):raise ValueError('planner_receipt_source_invalid')
        if is_link(self.directory):raise ValueError('planner_receipt_source_invalid')
        return self.directory/(key+'.json')

    def get(self, key, budget=None):
        """One verified object; ``budget`` (a one-item list) bounds the total bytes a receipt loads."""
        return load_canonical_json_v1(self.raw(key,budget))

    def raw(self, key, budget=None):
        """One object's bytes, checked against its content hash and the budget, without parsing them."""
        raw=self._read(self._path(key))
        if budget is not None:
            budget[0]-=len(raw)
            if budget[0]<0:raise ValueError('planner_receipt_source_invalid')
        if sha256(raw).hexdigest()!=key:raise ValueError('planner_receipt_source_invalid')
        return raw

    @staticmethod
    def _read(path):
        fd=file_lock.open_nofollow(path,os.O_RDONLY)
        with os.fdopen(fd,'rb') as stream:
            raw=stream.read(MAX_RECEIPT_BYTES+1)
        if len(raw)>MAX_RECEIPT_BYTES:raise ValueError('planner_receipt_source_invalid')
        return raw

    def put(self, key, raw):
        path=self._path(key)
        if sha256(raw).hexdigest()!=key:raise ValueError('planner_receipt_source_invalid')
        self.directory.mkdir(exist_ok=True)
        try:
            _publish_bytes(path,raw)
        except FileExistsError:
            # Reuse by content: an existing object must hold exactly these bytes.
            try:
                same=self._read(path)==raw
            except (OSError,ValueError):
                same=False
            if not same:raise ValueError('planner_receipt_source_conflict') from None


def compact_record(record):
    """Pure split of a complete record into its sealed form and referenced objects."""
    objects={}
    def ref(value):
        raw=canonical_json_bytes_v1(value);key=sha256(raw).hexdigest();objects[key]=raw
        return key
    if record.get('root') is None or record.get('retrieval') is None or not record.get('sources'):
        raise ValueError('planner_receipt_integrity_failed')
    compact={k:v for k,v in record.items() if k not in {'sources','root','retrieval'}}
    compact['source_refs']=[ref(s) for s in record['sources']]
    compact['root_ref']=ref(record['root'])
    retrieval={k:v for k,v in record['retrieval'].items() if k!='selected_binding'}
    retrieval['selected_binding_digest']=record['retrieval']['selected_binding']['binding_digest']
    compact['retrieval']=retrieval
    return load_canonical_json_v1(canonical_json_bytes_v1(compact)),objects


def expand_record(compact, store):
    """Resolve every reference; a missing or altered object fails closed."""
    from stock_mates.research.bindings import ResolvedCorpusBindingV1, build_child_resolved_corpus_binding_v1
    refs=compact['source_refs']
    if ({'sources','root'}&set(compact) or type(refs) is not list or not refs or len(set(refs))!=len(refs)):
        raise ValueError('planner_receipt_integrity_failed')
    record={k:v for k,v in compact.items() if k not in {'source_refs','root_ref','retrieval'}}
    # The referenced closure has its own total ceiling (#1134); each object keeps the receipt ceiling.
    budget=[MAX_SOURCE_CLOSURE_BYTES]
    record['sources']=[store.get(key,budget) for key in refs]
    record['root']=store.get(compact['root_ref'],budget)
    retrieval=dict(compact['retrieval']);digest=retrieval.pop('selected_binding_digest')
    sources=source_views(record['sources'],cik=record['cik'],cutoff=record['cutoff'])
    eligible=replay_pool_inputs(sources,cutoff=record['cutoff'],rankings={},report_scope_policy=record.get('report_scope_policy'))[3]
    root=ResolvedCorpusBindingV1.model_validate(record['root'])
    eligible=topic_scope_ids(sources,eligible)
    candidates=tuple(c for c in root.candidates if c.chunk_id in eligible)
    snapshots={c.snapshot_id for c in candidates}
    selected=build_child_resolved_corpus_binding_v1(root=root,candidates=candidates,
        documents=tuple(d for d in root.documents if d.snapshot_id in snapshots))
    if selected.binding_digest!=digest:raise ValueError('planner_receipt_integrity_failed')
    record['retrieval']={**retrieval,'selected_binding':selected.model_dump(mode='json')}
    return record


def seal_receipt(record):
    return PlannerReceipt(record=record,receipt_digest=seal_record(record))


def _retired(record):
    from stock_mates.research.report_pool_direct_writer import ADAPTIVE_WRITER_VARIANT_V2
    if record.get('report_section_policy')!=ADAPTIVE_WRITER_VARIANT_V2:
        raise RetiredReceiptError('planner_receipt_retired')
    # Receipts saved before the source-closure accounting (#1134) are retired, never expanded.
    capacity=record.get('capacity')
    if not isinstance(capacity,dict) or capacity.get('receipt_policy')!=RECEIPT_CAPACITY_POLICY:
        raise RetiredReceiptError('planner_receipt_retired')
    # #1178 keeps one current profile and parameter set per model: receipts with no backend policy name, under
    # writer parameters other than v3 (#1227 retired v1), or with a profile label other than the writer model's
    # current one (every report model records one since #1227) are retired.
    from stock_mates.llm.model_profiles import profile
    from stock_mates.research.report_pool_direct_writer import PARAMETERS_V3
    stage=record.get('writer_stage')
    configuration=stage.get('configuration') if isinstance(stage,dict) else None
    writer=configuration.get('writer') if isinstance(configuration,dict) else None
    model=writer.get('model') if isinstance(writer,dict) else None
    item=profile(model)
    if ('llm_backend_policy' not in record
            or configuration.get('parameter_policy')!=PARAMETERS_V3
            or item is None or capacity.get('model_profile')!=item.id):
        raise RetiredReceiptError('planner_receipt_retired')


def _retired_version(record):
    """#1185: only the policy versions current code writes verify; a receipt with any older (or missing) one is
    retired, never replayed. It runs after the seal check: such a receipt carries the current seal format, so an
    unresealed edit of a versioned field stays an integrity failure. Capacity v3 is the only capacity policy
    (#1224)."""
    from stock_mates.research.report_pool_direct_writer import ADAPTIVE_CAPACITY_POLICY
    capacity=record['capacity']
    if (capacity.get('policy')!=ADAPTIVE_CAPACITY_POLICY
            or record.get('embedding_backend_policy') not in EMBEDDING_POLICIES
            or any(_recorded(record,path)!=value for path,value in current_policies().items())
            # #1107 deleted filing captions: a receipt recorded under the caption policy is retired.
            or 'financial_caption_policy' in record):
        raise RetiredReceiptError('planner_receipt_retired')


def current_policies():
    """The one value current code records for each versioned receipt field (#1185). Read from each policy's own
    module, never the runtime, so verifying a receipt imports no orchestration."""
    from stock_mates.research.report_pool_direct_writer import ADAPTIVE_WRITER_VARIANT_V2 as variant
    from stock_mates.research.report_pool_direct_writer import (
        ADAPTIVE_V2_SPECIFICS_POLICY, ADAPTIVE_REPAIR_POLICIES, NUMERIC_POLICY)
    from stock_mates.research.report_planner_led_writer import (
        WITHHOLDING_POLICY, TABLE_INTRO_COUNT_POLICY, FINANCIAL_PERIOD_POLICY, ANNUAL_FINANCIAL_POLICY)
    from stock_mates.research.report_notes_scope import POLICY as scope_policy
    from stock_mates.research.report_coverage import POLICY as coverage_policy
    from stock_mates.research.report_key_metrics import policy_for_period as key_metric_policy
    from stock_mates.research.report_segment_lines import policy_for_period as segment_policy
    from stock_mates.research.report_derived_metrics import policy_for_period as derived_policy
    from stock_mates.research.report_financial_comparatives import POLICY as comparative_policy
    from stock_mates.research.report_planner_led import POOL_PRIORITY_POLICY
    from stock_mates.research.prompts import WRITER_SAFETY_POLICY
    from stock_mates.research.report_company_context import POLICY as context_policy
    from stock_mates.research.report_pool_freshness import FRESHNESS_POLICY
    from stock_mates.research.report_status_freshness import POLICY_V1 as status_policy, NOTICE_GROUPING_POLICY
    from stock_mates.research.report_source_first_financial import TOTAL_REVENUE_POLICY
    from stock_mates.research.report_planner import POLICY as plan_policy, VIEW_POLICY
    from stock_mates.research.report_planner_led import NEED_RETRIEVAL_POLICY, TOPIC_RETRIEVAL_POLICY
    from stock_mates.research.report_analysis import POLICY as analysis_policy
    return {('analysis','policy'):analysis_policy,('plan','policy'):plan_policy,('plan','retrieval','policy'):NEED_RETRIEVAL_POLICY,
            ('retrieval','policy'):TOPIC_RETRIEVAL_POLICY,('plan','view_policy'):VIEW_POLICY,('report_section_policy',):variant,('writer_specifics_policy',):ADAPTIVE_V2_SPECIFICS_POLICY,
            ('repair_policy',):ADAPTIVE_REPAIR_POLICIES[variant],('withholding','policy'):WITHHOLDING_POLICY,
            ('numeric_policy',):NUMERIC_POLICY,('report_scope_policy',):scope_policy,
            ('report_coverage','policy'):coverage_policy,
            ('financial_period_policy',):FINANCIAL_PERIOD_POLICY,
            ('financial_key_metric_policy',):key_metric_policy(FINANCIAL_PERIOD_POLICY),
            ('financial_segment_policy',):segment_policy(FINANCIAL_PERIOD_POLICY),
            ('financial_derived_policy',):derived_policy(FINANCIAL_PERIOD_POLICY),
            ('financial_annual_policy',):ANNUAL_FINANCIAL_POLICY,
            ('financial_comparative_policy',):comparative_policy,
            ('pool_priority_policy',):POOL_PRIORITY_POLICY,('writer_safety_policy',):WRITER_SAFETY_POLICY,
            ('company_context','policy'):context_policy,('notice_grouping_policy',):NOTICE_GROUPING_POLICY,
            ('filing_freshness','policy'):FRESHNESS_POLICY,('status_freshness','policy'):status_policy,
            ('financial_revenue_policy',):TOTAL_REVENUE_POLICY,
            ('report_limitation_policy',):TABLE_INTRO_COUNT_POLICY}


def _recorded(record,path):
    for key in path:
        if not isinstance(record,dict):return None
        record=record.get(key)
    return record


def _structure_policy(structure):
    """The structure stage's recorded planner policy (v6, or v7 or v8 under the reliability switch), refused otherwise."""
    from stock_mates.research.report_planner import STRUCTURE_POLICIES
    policy=structure.get('policy') if isinstance(structure,dict) else None
    if policy not in STRUCTURE_POLICIES:raise ValueError
    return policy


def policy_differences(record):
    """#1390: (name, recorded, current) for each versioned field whose recorded value is not the one current code
    writes, in the order the retirement checks read them. "Older" means only "differs from current": a value no code
    ever wrote is listed too. Opening shows these with the report; full replay still needs none (_retired_version).
    Values are strings or None (absent, or no current value)."""
    from stock_mates.llm.model_profiles import profile
    from stock_mates.research.report_pool_direct_writer import ADAPTIVE_CAPACITY_POLICY, PARAMETERS_V3
    model=_recorded(record,('writer_stage','configuration','writer','model'))
    item=profile(model) if isinstance(model,str) else None
    expected=[*current_policies().items(),
              (('capacity','policy'),ADAPTIVE_CAPACITY_POLICY),
              (('capacity','receipt_policy'),RECEIPT_CAPACITY_POLICY),
              (('capacity','model_profile'),item.id if item is not None else None),
              (('writer_stage','configuration','parameter_policy'),PARAMETERS_V3)]
    found=[(path,_recorded(record,path),value) for path,value in expected
           # A writer model with no current profile differs even when the receipt recorded none either.
           if _recorded(record,path)!=value or (path==('capacity','model_profile') and item is None)]
    if record.get('embedding_backend_policy') not in EMBEDDING_POLICIES:
        found.append((('embedding_backend_policy',),record.get('embedding_backend_policy'),None))
    if 'llm_backend_policy' not in record:
        found.append((('llm_backend_policy',),None,None))
    if 'financial_caption_policy' in record:
        found.append((('financial_caption_policy',),record['financial_caption_policy'],None))
    def text(value):
        return value if value is None or isinstance(value,str) else json.dumps(value,sort_keys=True)
    return tuple(('.'.join(path),text(recorded),text(current)) for path,recorded,current in found)


def retain_sources(sources):
    # report-notes-scope.v15 (#1543): a 10-Q also retains its inline-XBRL tagged ranges, a sealed claim made from the
    # verified snapshot (receipts hold no raw filing), so eligibility replays offline. v16 (#1545): a 10-K too.
    def record(s):
        result={'metadata':s.metadata.model_dump(mode='json'),
                'document':s.document.model_dump(mode='json'),
                'chunks':[c.model_dump(mode='json') for c in s.chunks]}
        if s.metadata.form.removesuffix('/A') in {'10-Q','10-K'}:
            ranges=getattr(s,'xbrl_tagged_ranges',None)
            if ranges is None:raise ValueError('report_xbrl_ranges_missing')
            result['xbrl_tagged_ranges']=[list(r) for r in ranges]
            # #1571: and its visible inline-XBRL figures, so the notes scale rule (report_scale N1) replays offline.
            figures=getattr(s,'xbrl_figures',None)
            if figures is None:raise ValueError('report_xbrl_figures_missing')
            result['xbrl_figures']=[list(r) for r in figures]
        return result
    return [record(s) for s in sources]


def source_views(records, *, cik, cutoff):
    result=[]; snapshots=set()
    for record in records:
        if set(record)-{'xbrl_tagged_ranges','xbrl_figures'}!={'metadata','document','chunks'}:
            raise ValueError('planner_receipt_source_invalid')
        metadata=SecPrimaryFilingMetadataV2.model_validate(record['metadata'])
        verify_sec_primary_filing_metadata(metadata)
        document=SecStructuralDocumentV1.model_validate(record['document'])
        if (metadata.snapshot_id in snapshots or metadata.cik!=cik or metadata.acceptance_time>cutoff
                or metadata.snapshot_id!=document.snapshot_id or metadata.snapshot_digest!=document.snapshot_digest
                or document.document_digest!=structural_digest('sec-structural-document.v1',
                    document.model_dump(mode='json',exclude={'document_digest'}))):
            raise ValueError('planner_receipt_source_invalid')
        chunks=tuple(DocumentChunkV3.model_validate(c) for c in record['chunks'])
        verify_document_chunks_v3(document=document,chunks=chunks)
        view=SimpleNamespace(metadata=metadata,document=document,chunks=chunks)
        if 'xbrl_tagged_ranges' in record:
            # v15 (#1543), v16 (#1545): only a 10-Q or 10-K carries ranges, shape-checked; one without them refuses when
            # eligibility replays (an older receipt still opens, read-only).
            if metadata.form.removesuffix('/A') not in {'10-Q','10-K'}:raise ValueError('planner_receipt_source_invalid')
            try:view.xbrl_tagged_ranges=validate_xbrl_tagged_ranges(record['xbrl_tagged_ranges'],document)
            except ValueError:raise ValueError('planner_receipt_source_invalid') from None
        if 'xbrl_figures' in record:
            # #1571: only a 10-Q or 10-K carries figures, shape-checked against its own blocks; a source without them
            # gives the notes scale rule no evidence.
            if metadata.form.removesuffix('/A') not in {'10-Q','10-K'}:raise ValueError('planner_receipt_source_invalid')
            try:view.xbrl_figures=validate_xbrl_figures(record['xbrl_figures'],document)
            except ValueError:raise ValueError('planner_receipt_source_invalid') from None
        result.append(view)
        snapshots.add(metadata.snapshot_id)
    if not result:
        raise ValueError('planner_receipt_source_invalid')
    return tuple(result)


def replay_window(sources):
    """The retained window (chosen, amendments, annual_only), as the run's `_window` chose it."""
    annual=[s for s in sources if s.metadata.form=='10-K']
    if not annual:raise ValueError('annual_anchor_unavailable')
    anchor=max(annual,key=lambda s:(s.metadata.acceptance_time,s.metadata.accession))
    chosen=[s for s in sources if s is anchor or (s.metadata.form in {'10-K/A','10-Q','10-Q/A'}  # #1145
            and s.metadata.acceptance_time>anchor.metadata.acceptance_time)]
    amendments=[]; annual_only=False
    for source in sorted(chosen,key=lambda s:(s.metadata.acceptance_time,s.metadata.accession)):
        if source.metadata.form not in {'10-K/A','10-Q/A'}:continue
        parents=[s for s in sources if s.metadata.form==source.metadata.form.removesuffix('/A')
                 and s.metadata.report_date==source.metadata.report_date
                 and s.metadata.acceptance_time<source.metadata.acceptance_time]
        changed=list(amendment_section_labels(source.document))
        if not parents or not changed:
            annual_only=True;break
        parent=max(parents,key=lambda s:(s.metadata.acceptance_time,s.metadata.accession))
        amendments.append({'original_accession':parent.metadata.accession,'original_snapshot_id':parent.metadata.snapshot_id,
            'amendment_accession':source.metadata.accession,'amendment_snapshot_id':source.metadata.snapshot_id,
            'amendment_document_digest':source.document.document_digest,'changed_sections':changed})
    if annual_only:chosen=[anchor];amendments=[]
    return chosen,amendments,annual_only


def topic_scope_ids(sources,eligible):
    """The replayed window's chunk ids a topic may rank (#1221): the eligible ids less page furniture."""
    return {c.chunk_id for c in topic_scope(c for s in sources for c in s.chunks if c.chunk_id in eligible)}


def replay_pool_inputs(sources, *, cutoff, rankings, report_scope_policy=None, priority_policy=None,
                       needs=None):
    """Recompute eligibility/provenance from retained verified native structures."""
    chosen,amendments,annual_only=replay_window(sources)
    foundation=set()
    for source in chosen:
        part=None;allowed=set()
        for section in source.document.sections:
            if source.metadata.form in {'10-Q','10-Q/A'} and section.heading_path:
                if m:=_PART.search(section.heading_path[-1]):part=m.group(1).lower()
            if _section_allowed(source.metadata.form,section.heading_path,part):allowed.add(section.section_id)
        foundation.update(c.chunk_id for c in source.chunks if c.section_id in allowed)
        from stock_mates.research.report_source_first import mapped_foundation_ids
        foundation.update(mapped_foundation_ids(source))  # scope v13 (#1252)
        if not allowed:
            from stock_mates.research.report_source_first import annual_layout_chunk_items
            foundation.update(key for key,items in annual_layout_chunk_items(
                source,scope_policy=report_scope_policy).items()
                              if set(items)<={'1','1a'})
    eligible={c.chunk_id:c for c in _topic_chunks_from_window(chosen, report_scope_policy=report_scope_policy,
        note_window=sources)}
    ranks={}
    topic_ok={c.chunk_id for c in topic_scope(eligible.values())}
    for topic,ids in rankings.items():
        if len(ids)>10 or len(set(ids))!=len(ids) or not set(ids)<=topic_ok:
            raise ValueError('topic_candidate_outside_scope')
        for rank,key in enumerate(ids,1):ranks.setdefault(key,{})[topic]=rank
    selected=(foundation & set(eligible)) | set(ranks)
    source_by_id={s.metadata.snapshot_id:s for s in chosen}
    rows=[]
    # Original construction keeps foundation source order, followed by new hits.
    order=[c.chunk_id for s in sorted(chosen,key=lambda s:(s.metadata.acceptance_time,s.metadata.accession))
           for c in s.chunks if c.chunk_id in foundation and c.chunk_id in eligible]
    order+= [k for k in ranks if k not in set(order) and k in selected]
    added=()
    if priority_policy in FIGURE_ROW_POLICIES:
        # The build excludes figure and area rows from need ranks in both arms (#1276), so replay does too.
        added=figure_row_ids(chosen,eligible,priority_policy,report_scope_policy)
        order+= [k for k in added if k not in set(order)]
    picked={}
    if priority_policy==POOL_PRIORITY_POLICY:
        from stock_mates.research.report_planner_led import need_ranks
        picked=need_ranks(needs,topic_ok=topic_ok,exclude=set(added))
        order+= [k for k in picked if k not in set(order)]
    for key in order:
        c=eligible[key]
        rows.append(candidate_row(c,source_by_id[c.snapshot_id],amendments=amendments,topic_ranks=ranks.get(key,{}),
                                  foundation=key in foundation))
        if key in picked:
            rows[-1]['need_ranks']=picked[key]
    from stock_mates.research.report_planner import NEED_IDS
    worst=[]
    for c in eligible.values():
        worst.append({**candidate_row(c,source_by_id[c.snapshot_id],amendments=amendments,
            topic_ranks={f'T{n}':10 for n in range(1,MAX_TOPICS+1)},foundation=False),
            'need_ranks':{k:['medium',3] for k in NEED_IDS[MAX_TOPICS:]},'id':f'c{len(eligible)}'})
    from stock_mates.research.report_planner_led import annual_notes_limitations
    limits=(['amendment_unresolved_annual_snapshot'] if annual_only else [])+annual_notes_limitations(chosen,report_scope_policy)
    return rows,limits,len(foundation-set(eligible)),set(eligible),worst


def receipt_forecast(*, source_records, sources, cutoff, financial_records=(),freshness_policy=None,status_policy=None,report_scope_policy=None,
                     key_metric_records=(),financial_key_metric_policy=None,report_section_policy=None,financial_comparative_policy=None,financial_annual_policy=None,
                     financial_segment_policy=None,coverage_policy=None,financial_period_policy=None):
    # The saved form (#1069, #1134): one reference per retained source and the root
    # (their bytes are admitted by source_closure), plus a complete worst-case candidate
    # inventory. Four inventory copies cover input rows, expanded pool, expanded package
    # and native citations. Fixed bounded planner/writer/report fields, factored
    # pool/package and journals have 8 MiB headroom. No raw filing is retained.
    annual_bytes=0
    if financial_annual_policy is not None:
        from stock_mates.research.report_planner_led_writer import ANNUAL_FINANCIAL_POLICY, ANNUAL_SECTION_POLICIES, annual_receipt_bound
        if financial_annual_policy!=ANNUAL_FINANCIAL_POLICY or report_section_policy not in ANNUAL_SECTION_POLICIES:
            raise ValueError('financial_annual_policy_invalid')
        annual_bytes=annual_receipt_bound(financial_records)
    comparative_bytes=0
    if financial_comparative_policy is not None:
        from stock_mates.research.report_financial_comparatives import POLICY, SECTION_POLICIES, comparative_receipt_bound
        if financial_comparative_policy!=POLICY or report_section_policy not in SECTION_POLICIES:
            raise ValueError('financial_comparative_policy_invalid')
        comparative_bytes=comparative_receipt_bound()
    from stock_mates.research.report_filing_inventory import inventory_bound
    *_,worst=replay_pool_inputs(sources,cutoff=cutoff,rankings={},report_scope_policy=report_scope_policy)
    freshness_bytes=0
    if freshness_policy is not None:
        from stock_mates.research.report_pool_freshness import freshness_receipt_bound, POLICIES
        if freshness_policy not in POLICIES:raise ValueError('freshness_policy_invalid')
        freshness_bytes=freshness_receipt_bound(sources)
    status_bytes=0
    if status_policy is not None:
        from stock_mates.research.report_status_freshness import POLICY_V1, status_receipt_bound
        if status_policy!=POLICY_V1 or freshness_policy is None:raise ValueError('status_policy_invalid')
        status_bytes=status_receipt_bound(sources)
    key_metric_bytes=0
    if financial_key_metric_policy is not None:
        from stock_mates.research.report_key_metrics import POLICIES, key_metric_receipt_bound
        if financial_key_metric_policy not in POLICIES:raise ValueError('financial_key_metric_policy_invalid')
        key_metric_bytes=key_metric_receipt_bound(key_metric_records)
    elif key_metric_records:
        raise ValueError('financial_key_metric_policy_required')
    segment_bytes=0
    if financial_segment_policy is not None:
        from stock_mates.research.report_segment_lines import POLICIES, segment_receipt_bound
        if financial_segment_policy not in POLICIES:raise ValueError('financial_segment_policy_invalid')
        segment_bytes=segment_receipt_bound(financial_segment_policy)
    period_bytes=0
    if financial_period_policy=='report-financial-period.v5':
        # #1129: v5's period lines (at most three, each naming a bounded number of filings), repeated
        # in the report, its answer text, the saved report and its native projection.
        period_bytes=3*4*2048
        # #1395: the derived block beside period v5, at its line cap.
        from stock_mates.research.report_derived_metrics import derived_receipt_bound
        period_bytes+=derived_receipt_bound()
    section_bytes=0
    if report_section_policy is not None:
        from stock_mates.research.report_pool_direct_writer import ADAPTIVE_WRITER_VARIANT_V2
        from stock_mates.research.report_planner import structure_receipt_bound
        if report_section_policy!=ADAPTIVE_WRITER_VARIANT_V2:raise ValueError('report_section_policy_invalid')
        section_bytes=structure_receipt_bound()
        # #1490: the analysis block (its reply and the kept items).
        from stock_mates.research.report_analysis import receipt_bound as analysis_receipt_bound
        section_bytes+=analysis_receipt_bound()
    if coverage_policy is not None:
        # #1109: the planner's area map, its derived record and the rendered area lines.
        from stock_mates.research.report_coverage import validate_policy, receipt_bound
        validate_policy(coverage_policy)
        if report_section_policy is None:raise ValueError('report_coverage_policy_invalid')
        section_bytes+=receipt_bound(coverage_policy)
    scope_bytes=(len(canonical_json_bytes_v1({'report_scope_policy':report_scope_policy}))
                 if report_scope_policy is not None else 0)
    return (period_bytes+segment_bytes+annual_bytes+comparative_bytes+section_bytes+key_metric_bytes+scope_bytes+status_bytes+freshness_bytes
            +(len(source_records)+1)*SOURCE_REF_BYTES
            +len(canonical_json_bytes_v1(list(financial_records)))
            +4*len(canonical_json_bytes_v1(worst))+8*1024*1024
            # #1269: the planner's inventory and its view (never larger than the inventory).
            +2*inventory_bound(len(source_records)))


def _closure_sizes(source_records, root):
    """Canonical bytes of each source record, then the root."""
    return [len(canonical_json_bytes_v1(record)) for record in source_records]+[len(canonical_json_bytes_v1(root))]


def source_closure(source_records, root):
    """Exact referenced bytes (total, largest object) of retained sources and root (#1134)."""
    sizes=_closure_sizes(source_records, root)
    return sum(sizes),max(sizes)


# Chat backend policies (#1120): the name every receipt records; a receipt without one is retired (#1178). Each
# report model's profile names its one policy (#1179), and the tariff lives in that profile; the provider and its
# client come from the profile too (llm/chat_providers.py). Tariffs are ceilings in micro-USD per million tokens, in
# two tiers by prompt length: the input rate is the cache-write rate (GPT-6: 0.125 / 0.25; Haiku: 0.125 / 0.625), so
# reservations never underprice; recorded costs price reads, writes and uncached input at their own rates (#1260).
# #1227, #1299: an unknown-usage attempt reserves its own call's recorded token bounds (request bytes + framing in,
# its cap out) priced at that tariff (stage_reservation). The recorded tariff is compared with the profile's at replay, so a
# changed price refuses older receipts.
def backend_policy_for(configuration):
    """The policy name of a run's writer model, from its profile."""
    from stock_mates.llm.model_profiles import profile_value
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration, chat_provider
    config=PoolDirectConfiguration.model_validate(configuration)
    chat_provider(config.writer.model)
    return profile_value(config.writer.model,'backend_policy')


def _policy_value(policy, field):
    from stock_mates.llm.model_profiles import profile_for_policy, profile_value
    item=profile_for_policy(policy)
    if item is None:raise ValueError('report_backend_policy_unknown')
    return profile_value(item.id,field)


def policy_tariff(policy):
    """The tariff a named backend policy prices with, from its model profile."""
    return _policy_value(policy,'tariff')


def stage_reservation(event, policy):
    """#1299: the micro-USD an unknown-usage attempt reserves: its own call's recorded bound (request bytes plus
    framing in, the call's cap out, as its reservation record states) at the policy's tariff. Bytes bound tokens
    under the counter, and a returned or settled call above that bound is refused. None when the bound is not
    recorded, so the reservation is unknown rather than guessed. An unknown policy refuses either way."""
    tariff=policy_tariff(policy)
    a,b=event.get('input_token_reservation'),event.get('output_token_reservation')
    if type(a) is not int or type(b) is not int or min(a,b)<0:
        return None
    from stock_mates.llm.model_profiles import price_micro_usd
    return price_micro_usd(tariff,a,b)


# Report topic bounds the runtime enforces before any query (report_topic_queries_invalid): the plan's topics (code
# needs and questions) and its pick needs (text and metric picks), each at most 512 bytes (#1290).
REPORT_QUERY_TOPICS=MAX_TOPICS
REPORT_OBJECTIVE_BYTES=OBJECTIVE_BYTES
REPORT_QUERY_CALL_LIMIT=max(REPORT_QUERY_TOPICS,MAX_TEXT_PICKS+MAX_METRIC_PICKS)


def _embedding_policies():
    """Embedding backend policies (#1121), keyed by the name every receipt records (a receipt without one is
    retired, #1185). Each binds the embedding model, profile, tariff (micro-USD per million tokens) and the
    reservation an unknown-usage attempt carries; a local runtime is free. From the embedding catalog (#1181)."""
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    return {entry.policy_name:dict(entry.policy) for entry in EMBEDDING_MODELS.values()}


EMBEDDING_POLICIES=_embedding_policies()


def local_embedding_record_keys(record, entry):
    """The local-runtime keys a receipt carries: the llama.cpp build and, from #1121's re-pin
    support on, which reference pin preflight used. A receipt without a pin used the shipped one."""
    if entry['provider']!='local':return set()
    build=record['embedding_runtime_build']
    if type(build) is not str or not 1<=len(build)<=128:raise ValueError('embedding_runtime_build_invalid')
    if 'embedding_pin' not in record:return {'embedding_runtime_build'}
    pin=record['embedding_pin']
    if (type(pin) is not dict or set(pin)!={'source','digest'} or pin['source'] not in {'shipped','machine'}
            or type(pin['digest']) is not str or len(pin['digest'])!=64
            or any(c not in '0123456789abcdef' for c in pin['digest'])):
        raise ValueError('embedding_pin_invalid')
    return {'embedding_runtime_build','embedding_pin'}


def embedding_policy_for(configuration):
    """The current embedding policy name for a run's configured embedding model."""
    from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration
    model=PoolDirectConfiguration.model_validate(configuration).embedding.model
    for name,entry in EMBEDDING_POLICIES.items():
        if entry['model']==model:return name
    raise ValueError('report_model_metadata_unavailable')


def embedding_policy_profile(name):
    """The approved profile a policy embeds with."""
    from stock_mates.retrieval.dense_contracts import profile_for_model
    return profile_for_model(EMBEDDING_POLICIES[name]['model'])


def wire_request_digest(identity, messages, controls):
    """SHA-256 of the exact request body for a provider that exposes it (Anthropic); None otherwise (OpenAI)."""
    from stock_mates.llm.chat_providers import CHAT_PROVIDERS
    provider,model,_route=identity
    wire_body=CHAT_PROVIDERS[provider].wire_body
    if wire_body is None:
        return None
    from hashlib import sha256
    return sha256(wire_body(model,messages,controls)).hexdigest()


def call_cost(prompt_tokens, completion_tokens, policy):
    """The upper-bound micro-USD for one call at the policy's tariff (every prompt token at the cache-write rate),
    rounded up; the prompt length picks the tier. Reservations price with it."""
    from stock_mates.llm.model_profiles import price_micro_usd
    return price_micro_usd(policy_tariff(policy),prompt_tokens,completion_tokens)


def usage_cost(usage, policy):
    """#1260: the recorded micro-USD for one call's known usage at the policy's tariff: cache reads, cache writes
    and uncached input at their own rates (llm/model_profiles.settle_micro_usd)."""
    from stock_mates.llm.model_profiles import settle_micro_usd
    return settle_micro_usd(policy_tariff(policy),usage)


def usage_accounting(events, embeddings=(), policy=None, embedding_policy=None):
    """The accounting a receipt records: run_usage without its view-only token fields."""
    totals=run_usage(events,embeddings,policy=policy,embedding_policy=embedding_policy)
    return {k:v for k,v in totals.items() if k not in RUN_VIEW_TOKENS}


# #1383: the token fields a run's progress view reads and no receipt records: known language-model input tokens
# (embedding tokens excluded) and the recorded bounds, in tokens, of the attempts whose usage is unknown.
RUN_VIEW_TOKENS=('llm_input_tokens','reserved_tokens')


def run_usage(events, embeddings=(), policy=None, embedding_policy=None):
    calls=inputs=outputs=unknown=cost=reserved=unknown_counts=reads=writes=held=0
    embeddings=tuple(embeddings)
    if embeddings:
        # Embedding calls are priced under the policy the run names (#1121).
        if embedding_policy not in EMBEDDING_POLICIES:raise ValueError('planner_receipt_embedding_accounting_invalid')
        embedding=EMBEDDING_POLICIES[embedding_policy]
        embedding_profile=embedding_policy_profile(embedding_policy)
        # One query call holds at most 8 topics of at most 512 objective bytes: 4,096 tokens for
        # OpenAI; local profiles add their prefix, NFC growth and added tokens (#1121).
        from stock_mates.retrieval.dense_contracts import query_token_bound
        query_call_cap=REPORT_QUERY_CALL_LIMIT*query_token_bound(embedding_profile,REPORT_OBJECTIVE_BYTES)
    for event in events:
        if event.get('outcome') not in {'returned_unvalidated','provider_exception_usage_known','provider_exception_usage_unknown'}:
            continue
        count=event.get('provider_attempt_count')
        if type(count) is not int or count<0:
            count=1;unknown_counts+=1
        calls+=count
        usage=event.get('usage_metadata',{})
        a,b=usage.get('prompt_tokens'),usage.get('completion_tokens')
        if (type(a) is not int or type(b) is not int or min(a,b)<0 or usage.get('total_tokens')!=a+b):
            unknown+=count
            reserved,held=_reserve(reserved,count,event,policy),_hold(held,count,event)
            continue
        if count==0 and a+b:raise ValueError('planner_receipt_attempt_count_invalid')
        if count>1:
            # Native aggregate usage cannot establish charges for hidden retry
            # responses. Carry their full reservations, never erase attempts.
            unknown+=count-1
            reserved,held=_reserve(reserved,count-1,event,policy),_hold(held,count-1,event)
        inputs+=a;outputs+=b
        r,w=usage.get('cache_read_tokens',0),usage.get('cache_write_tokens',0)
        # Counted only when they fit inside the prompt; otherwise the call prices at the upper bound (#1260).
        if type(r) is int and type(w) is int and r>=0 and w>=0 and r+w<=a:
            reads+=r;writes+=w
        cost+=usage_cost(usage,policy)
    llm_inputs=inputs
    from stock_mates.retrieval.dense_contracts import EmbeddingCallAccountingV1
    operations=set()
    for raw in embeddings:
        event=EmbeddingCallAccountingV1.model_validate(raw)
        if event.operation_id in operations:
            raise ValueError('planner_receipt_embedding_accounting_invalid')
        if event.profile_digest!=embedding_profile.profile_digest or event.pricing.model!=embedding['model']:
            raise ValueError('planner_receipt_embedding_accounting_invalid')
        operations.add(event.operation_id);calls+=event.provider_attempt_count
        if event.input_tokens is None:
            unknown+=event.provider_attempt_count
            if reserved is not None:
                reserved+=event.provider_attempt_count*embedding['unknown_usage_reservation_micro_usd']
        else:
            if event.input_tokens>query_call_cap:raise ValueError('capacity_assumption_violated')
            inputs+=event.input_tokens
            rate=event.pricing.micro_usd_per_million_tokens
            if rate!=embedding['micro_usd_per_million_tokens']:raise ValueError('planner_receipt_embedding_tariff_invalid')
            cost+=(event.input_tokens*rate+999999)//1000000
    return {'calls':calls,'input_tokens':inputs,'output_tokens':outputs,'cache_read_tokens':reads,
            'cache_write_tokens':writes,'unknown_usage_attempts':unknown,
            'unknown_attempt_count_records':unknown_counts,'unknown_cost_reservation_micro_usd':reserved,
            'known_cost_micro_usd':cost,'cost_micro_usd':None if reserved is None else cost+reserved,
            'llm_input_tokens':llm_inputs,'reserved_tokens':held}


def _reserve(reserved, attempts, event, policy):
    """The running reservation plus ``attempts`` of this event's recorded bound; None (unknown) once any attempt has no
    recorded bound (#1299)."""
    reservation=stage_reservation(event,policy)
    if reserved is None or reservation is None:
        return None
    return reserved+attempts*reservation


def _hold(held, attempts, event):
    """The same attempts' recorded bounds in tokens (input + output); None once any attempt has none (#1383)."""
    a,b=event.get('input_token_reservation'),event.get('output_token_reservation')
    if held is None or type(a) is not int or type(b) is not int or min(a,b)<0:
        return None
    return held+attempts*(a+b)


def native_saved_report(record):
    """Pure native report projection; UI models validate this at the boundary."""
    report=record['report'];passages={p['id']:p for p in expand_candidates(record['package']['passages'])}
    claims=[];citations={}
    from stock_mates.research.report_derived_metrics import figure_alias_items
    figure_aliases=figure_alias_items(report['financials'])

    def figure_citation(alias):
        # #1395: a writer item citing a derived figure line (F#, the report's own figure numbering).
        path,item=figure_aliases[alias]
        if path!=('derived',):raise ValueError('writer_figure_citation_invalid')
        return {'citation_type':'integrated_research','citation_id':alias,'access_class':'structured_observations',
                'need_id':'planner-led-derived-'+item['metric'],'evidence':{k:v for k,v in item.items() if k!='citation_id'}}
    for claim in report['claims']:
        identity=canonical_json_digest_v1('report-planner-led-claim.v1',claim)
        claims.append({'claim_id':identity,'text':claim['text'],'citation_ids':claim['citation_ids']})
        for alias in claim['citation_ids']:
            if alias.startswith('F'):
                citations[alias]=figure_citation(alias)
                continue
            row=passages[alias]
            citations[alias]={'citation_type':'integrated_research','citation_id':alias,
                'access_class':'ranked_documents','need_id':'planner-led-narrative',
                'evidence':{'component_id':row['chunk_id'],'excerpt':row['body'],'context':row['context'],
                            'snapshot_id':row['snapshot_id'],'accession':row['accession'],**packed_paths(row)}}
    for limitation in report['limitations']:
        for alias in re.findall(r'\[(F\d+)\]',limitation):
            citations[alias]=figure_citation(alias)
        for alias in re.findall(r'\[(P\d+)\]',limitation):
            row=passages[alias]
            citations[alias]={'citation_type':'integrated_research','citation_id':alias,
                'access_class':'ranked_documents','need_id':'planner-led-narrative',
                'evidence':{'component_id':row['chunk_id'],'excerpt':row['body'],'context':row['context'],
                            'snapshot_id':row['snapshot_id'],'accession':row['accession'],**packed_paths(row)}}
    from stock_mates.research.report_source_first_financial import verify_scoped_observations
    observation_rows={row.observation_id:row for row in verify_scoped_observations(
        tuple(record['financial_observations']),issuer=record['issuer'],cik=record['cik'],cutoff=record['cutoff'])}
    for item in report['financials']['evidence']:
        citation=item['citation_id'];evidence={k:v for k,v in item.items() if k!='citation_id'}
        citations[citation]={'citation_type':'integrated_research','citation_id':citation,
            'access_class':'structured_observations','need_id':'planner-led-'+item['metric'],'evidence':evidence}
        line=next(line for line in report['financials']['lines'] if f'[{citation}]' in line)
        from stock_mates.research.report_source_first_financial import canonical_financial_statement
        line=canonical_financial_statement(observation_rows[item['observation_id']])
        from stock_mates.research.report_source_first_financial import qualify_revenue_line
        line=qualify_revenue_line(observation_rows[item['observation_id']],line,record['financial_revenue_policy'])
        claims.append({'claim_id':item['observation_id'],'text':line,'citation_ids':[citation]})
    for item in report['financials']['key_metrics']['evidence']:
        citation=item['citation_id']
        citations[citation]={'citation_type':'integrated_research','citation_id':citation,
            'access_class':'structured_observations','need_id':'planner-led-'+item['metric'],
            'evidence':{k:v for k,v in item.items() if k!='citation_id'}}
        line=next(line for line in report['financials']['key_metrics']['lines'] if f'[{citation}]' in line)
        # #1110: the net cash / net debt calculation is its own claim; its operands stay cited by their own lines.
        identity=item['calculation_id'] if 'calculation_version' in item else item['observation_id']
        claims.append({'claim_id':identity,'text':line,'citation_ids':[citation]})
    for item in report['financials'].get('derived',{}).get('evidence',[]):
        # #1395: each derived figure is its own claim; its operands are bound in its inputs.
        citation=item['citation_id']
        citations[citation]={'citation_type':'integrated_research','citation_id':citation,
            'access_class':'structured_observations','need_id':'planner-led-derived-'+item['metric'],
            'evidence':{k:v for k,v in item.items() if k!='citation_id'}}
        line=next(line for line in report['financials']['derived']['lines'] if f'[{citation}]' in line)
        claims.append({'claim_id':item['calculation_id'],'text':line,'citation_ids':[citation]})
    for item in report['financials']['comparatives']['evidence']:
        citation=item['citation_id']
        citations[citation]={'citation_type':'integrated_research','citation_id':citation,
            'access_class':'structured_observations','need_id':'planner-led-'+item['metric']+'-prior-year',
            'evidence':{k:v for k,v in item.items() if k!='citation_id'}}
        line=next(line for line in report['financials']['comparatives']['lines'] if f'[{citation}]' in line)
        claims.append({'claim_id':item['observation_id'],'text':line,'citation_ids':[citation]})
    annual=report['financials']['annual']
    for data in (annual,annual['comparisons']):
        for item in data['evidence']:
            citation=item['citation_id']
            citations[citation]={'citation_type':'integrated_research','citation_id':citation,
                'access_class':'structured_observations','need_id':'planner-led-annual-'+item['metric'],
                'evidence':{k:v for k,v in item.items() if k!='citation_id'}}
            line=next(line for line in data['lines'] if f'[{citation}]' in line)
            claims.append({'claim_id':item.get('observation_id',item.get('comparison_id')),
                           'text':line,'citation_ids':[citation]})
    segments=report['financials']['segments']
    for item in segments['evidence']:
        citation=item['citation_id']
        citations[citation]={'citation_type':'integrated_research','citation_id':citation,
            'access_class':'structured_observations','need_id':('planner-led-geography-' if item['axis']=='srt:StatementGeographicalAxis'
                                      else 'planner-led-' if item['axis']=='none'  # #1267 per-share lines
                                      else 'planner-led-segment-')+item['measure'],
            'evidence':{k:v for k,v in item.items() if k!='citation_id'}}
        line=next(line for line in segments['lines'] if f'[{citation}]' in line)
        claims.append({'claim_id':item['record_id'],'text':line,'citation_ids':[citation]})
    for item in report['financials'].get('picked',{}).get('evidence',[]):
        # #1286: pick-driven figure lines, one per picked inventory figure.
        citation=item['citation_id']
        citations[citation]={'citation_type':'integrated_research','citation_id':citation,
            'access_class':'structured_observations','need_id':'planner-led-'+item['metric'],
            'evidence':{k:v for k,v in item.items() if k!='citation_id'}}
        line=next(line for line in report['financials']['picked']['lines'] if f'[{citation}]' in line)
        claims.append({'claim_id':item['record_id'],'text':line,'citation_ids':[citation]})
    answer={'schema_version':'integrated-research-answer.v1','symbol':record['issuer'],
        'subject_id':record['cik'],'question':record['request']['question'],
        'status':'partially_answered','recorded_at':record['cutoff'],
        'limitation_count':len(report['limitations']),'citation_count':len(citations),
        'answer_text':report['answer_text'],'citations':list(citations.values()),
        'claims':claims,'limitations':report['limitations']}
    digest=canonical_json_digest_v1('report-planner-led-native-answer.v1',answer)
    root={**answer,'answer_id':digest,'artifact_digest':digest}
    conversation=canonical_json_digest_v1('stock-mates:research-journey-id:v1',{'root_answer_id':digest,'artifact_digest':digest})
    saved={'schema_version':'research-journey.v2','conversation_id':conversation,'root_answer_id':digest,
        'root_artifact_digest':digest,'symbol':record['issuer'],'subject_id':record['cik'],
        'evidence_cutoff':record['cutoff'],'root_answer':root}
    return {**saved,'journey_digest':canonical_digest('stock-mates:saved-journey:v2',saved)}


class RetiredReceiptError(ValueError):
    """Only adaptive v2 receipts in receipt format v2 with the source-closure accounting, under the current
    policy versions, are verified; older ones are retired (#1052, #1069, #1134, #1178, #1185)."""


def verify_planner_receipt(receipt, *, store=None):
    """Verify a receipt in memory, or a saved payload against its source store."""
    try:
        if isinstance(receipt,PlannerReceipt):
            # Classify retired families before seal checks, so a tampered v2 receipt still fails integrity;
            # retired policy versions after it (#1185), so an unresealed edit of one fails integrity too.
            _retired(receipt.record)
            sealed=receipt.sealed()
            if receipt.receipt_digest!=_seal_compact(sealed.record):raise ValueError
            _retired_version(receipt.record)
            _verify_report_record(receipt.record,
                serialized_size=len(canonical_json_bytes_v1(sealed.model_dump(mode='json'))))
            return receipt
        raw=receipt.model_dump(mode='json') if isinstance(receipt,BaseModel) else receipt
        if isinstance(raw,dict) and raw.get('schema_version') in RETIRED_RECEIPT_SCHEMAS:
            raise RetiredReceiptError('planner_receipt_retired')
        sealed=PlannerLedReceiptV3.model_validate(raw)
        _retired(sealed.record)
        if sealed.receipt_digest!=_seal_compact(sealed.record):raise ValueError
        _retired_version(sealed.record)
        if store is None:raise ValueError
        record=expand_record(sealed.record,store)
        _verify_report_record(record,serialized_size=len(canonical_json_bytes_v1(sealed.model_dump(mode='json'))))
        return PlannerReceipt(record=record,receipt_digest=sealed.receipt_digest)
    except RetiredReceiptError:
        raise
    except (ValueError,KeyError,TypeError,AttributeError,IndexError,OSError,RecursionError):
        raise ValueError('planner_receipt_integrity_failed') from None


def _verify_report_record(r, *, serialized_size):
    """Pure shared execution verification; publication wrappers own domains."""
    from stock_mates.research.contracts import build_narrative_request_context
    from stock_mates.research.report_planner_led import replay_report_topic_rankings
    try:
        from stock_mates.research.report_pool_direct_writer import (
            PoolDirectConfiguration, configuration_record, configured_request_bytes,
            pool_package, pool_writer_request, parse_pool_writer, pool_preflight, pool_capacity_forecast,
            numeric_patch_route, NUMERIC_POLICY,
        )
        numeric_policy=r['numeric_policy']
        if numeric_policy!=NUMERIC_POLICY:raise ValueError
        config=PoolDirectConfiguration.model_validate(r['writer_stage']['configuration'])
        if r['writer_stage']!=configuration_record(config):raise ValueError
        # #1120: the named backend policy is the writer model's current one (#1179); its profile prices the run.
        from stock_mates.research.report_pool_direct_writer import chat_identity, framing_tokens
        backend_policy=r['llm_backend_policy']
        planner_identity,writer_identity=chat_identity(config.planner.model),chat_identity(config.writer.model)
        if planner_identity!=writer_identity or backend_policy!=backend_policy_for(config):raise ValueError
        framing=framing_tokens(config.writer.model)
        # #1185: _retired_version admitted only the policy versions current code records, so each versioned key below is
        # present and holds its one current value; the check is repeated here, fail-closed, before any replay.
        if any(_recorded(r,path)!=value for path,value in current_policies().items()):raise ValueError
        # #1121: the named embedding policy binds model, profile and tariff.
        embedding_policy=r['embedding_backend_policy']
        if embedding_policy not in EMBEDDING_POLICIES:raise ValueError
        embedding_entry=EMBEDDING_POLICIES[embedding_policy]
        if config.embedding.model!=embedding_entry['model']:raise ValueError
        embedding_profile=embedding_policy_profile(embedding_policy)
        keys={'issuer','cik','cutoff','target','arm','request','trusted_subject_aliases','plan',
              'planner_events','sources','pool_inputs','pool','rankings','root',
              'retrieval','package','writer_attempts','financial_observations','capacity','numeric_policy',
              'report','accounting','saved_report','tariff','withholding','writer_stage','llm_backend_policy',
              'embedding_backend_policy','report_scope_policy','financial_key_metric_policy','key_metric_observations',
              'filing_freshness','financial_revenue_policy','report_limitation_policy',
              'status_freshness','notice_grouping_policy','report_section_policy','research_context',
              'writer_specifics_policy','component_retention','company_context','pool_priority_policy',
              'financial_annual_policy','financial_period_policy','financial_segment_policy','segment_observations',
              'financial_comparative_policy','repair_policy','cited_component_audit','writer_safety_policy',
              'report_coverage','financial_derived_policy','analysis'}
        keys|=local_embedding_record_keys(r,embedding_entry)
        report_scope_policy=r['report_scope_policy']
        financial_key_metric_policy=r['financial_key_metric_policy']
        key_metric_records=r['key_metric_observations']
        from stock_mates.research.report_key_metrics import verify_key_metric_observations
        verify_key_metric_observations(key_metric_records,issuer=r['issuer'],cik=r['cik'],cutoff=r['cutoff'],
            target=r['target'],financial_records=r['financial_observations'],policy=financial_key_metric_policy)
        freshness_policy=r['filing_freshness']['policy']
        preparation_gaps=None
        if 'preparation_gaps' in r:
            # #1013: skipped unmappable 8-Ks, named in the package limitations on replay.
            from stock_mates.research.report_pool_freshness import validate_preparation_gaps
            preparation_gaps=validate_preparation_gaps(r['preparation_gaps'])
            keys.add('preparation_gaps')
        # Writer section-tag rule v2 (the reliability switch): absent is v1; the recorded value replays, never the switch.
        from stock_mates.research.report_pool_direct_writer import SECTION_TAG_POLICIES, retag_sections
        section_tag_policy=r.get('writer_section_tag_policy')
        if 'writer_section_tag_policy' in r:
            if section_tag_policy not in SECTION_TAG_POLICIES or section_tag_policy is None:raise ValueError
            keys.add('writer_section_tag_policy')
        revenue_policy=r['financial_revenue_policy']
        limitation_policy=r['report_limitation_policy']
        status_policy=r['status_freshness']['policy']
        # #1163: display grouping of the status notices.
        notice_grouping=r['notice_grouping_policy']
        report_section_policy=r['report_section_policy']
        specifics_policy=r['writer_specifics_policy']
        pool_priority_policy=r['pool_priority_policy']
        financial_annual_policy=r['financial_annual_policy']
        financial_period_policy=r['financial_period_policy']
        financial_segment_policy=r['financial_segment_policy']
        financial_comparative_policy=r['financial_comparative_policy']
        financial_derived_policy=r['financial_derived_policy']
        repair_policy=r['repair_policy']
        writer_safety_policy=r['writer_safety_policy']
        coverage_policy=r['report_coverage']['policy']
        from stock_mates.research.report_coverage import validate_policy_triple, validate_reach_pairing
        validate_policy_triple(coverage_policy,specifics_policy,writer_safety_policy)
        validate_reach_pairing(coverage_policy,pool_priority_policy,report_scope_policy)
        # Withholding is validated by exact deterministic reconstruction below, not an extensible violations enum;
        # nothing records the claim-grounding check (repair v4, never selected).
        reasons={v.get('reason') for item in r['withholding'].get('items',[]) for v in item['violations']}
        if 'period_label_not_governing' in reasons or 'grounding' in r['withholding']:
            raise ValueError
        if (set(r)!=keys
                or r['arm']!='foundation_topics'
                or r['tariff']!=policy_tariff(backend_policy)):
            raise ValueError
        sources=source_views(r['sources'],cik=r['cik'],cutoff=r['cutoff'])
        request=build_narrative_request_context(**r['request'])
        from stock_mates.research.report_company_context import verify_company_context
        eligible_ids=replay_pool_inputs(sources,cutoff=r['cutoff'],rankings={},
            report_scope_policy=report_scope_policy)[3]
        company_context=verify_company_context(r['company_context'],sources=sources,eligible_ids=eligible_ids,
            record=r,request=request,configuration=config)
        if request.symbol!=r['issuer'] or request.requested_at!=r['cutoff']:raise ValueError
        # #1290: the plan is re-derived from the stored replies by the planner's own pure function.
        from stock_mates.llm.model_profiles import OTHER_STAGE_INPUT_BYTES, profile_value
        from stock_mates.research import report_planner
        from stock_mates.research.report_filing_inventory import verify_window_inventory
        from stock_mates.research.report_planner_led import (
            cell_chunks, need_request_digest, need_specs, pick_scopes, pool_needs, replay_report_needs)
        planned=r['plan']
        planner_model=config.planner.model
        inventory=verify_window_inventory(planned['inventory'],sources,cutoff=r['cutoff'],context=company_context)
        view=report_planner.inventory_view(inventory,budget_bytes=profile_value(planner_model,'planner_view_bytes'))
        planner_events=r['planner_events']
        if len(planner_events) not in {4,6,8}:raise ValueError
        sent=[]
        def stored_reply(messages,controls,ordinal,*,step,offset,limit):
            # #1292: one planner journal, research ordinals first, then the structure stage's.
            raw=configured_request_bytes(messages,controls,config.planner)
            ordinal+=offset
            reservation,returned=planner_events[2*ordinal],planner_events[2*ordinal+1]
            usage=returned.get('usage_metadata') or {}
            cap=controls.max_completion_tokens
            if (cap!=report_planner.completion_cap(step,planner_model)
                    or reservation!={'stage':'planner','step':step,'ordinal':ordinal,'outcome':'reserved','request_bytes':len(raw),
                              'configuration':config.model_dump(mode='json'),'capacity_admission':r['capacity'],
                              'request_digest':canonical_json_digest_v1('report-planner-request.v3',{
                                  'messages':[m.model_dump(mode='json') for m in messages],
                                  'controls':controls.model_dump(mode='json')}),
                              'input_token_reservation':len(raw)+framing,'output_token_reservation':cap}
                    or len(raw)>limit
                    or returned.get('stage')!='planner' or returned.get('step')!=step or returned.get('ordinal')!=ordinal
                    or returned.get('outcome')!='returned_unvalidated'
                    or (returned['provider'],returned['model'],returned['route'])!=planner_identity
                    or returned['returned_service_tier']!=config.planner.service_tier
                    or returned.get('wire_request_digest')!=wire_request_digest(planner_identity,messages,controls)
                    or returned['finish_reason']!='stop' or returned['refusal'] or returned['provider_attempt_count']!=1
                    or not re.fullmatch(re.escape(planner_model)+r'(?:-[A-Za-z0-9._-]+)?',returned['returned_model'] or '')
                    or type(returned['response']) is not str
                    or len(returned['response'].encode())>profile_value(planner_model,'planner').reply_limit_bytes
                    or type(usage.get('prompt_tokens')) is not int or type(usage.get('completion_tokens')) is not int
                    or usage['prompt_tokens']>len(raw)+framing or usage['completion_tokens']>cap):raise ValueError
            sent.append(raw)
            return returned['response']
        plan=report_planner.plan('research',{'request':request,'company_context':company_context,
            'inventory':inventory,'view':view,'configuration':config,
            'reply':lambda m,c,o:stored_reply(m,c,o,step='research',offset=0,limit=OTHER_STAGE_INPUT_BYTES)})
        research_calls=len(sent)
        if planned!={**plan,'inventory':inventory,'view':view,'retrieval':planned['retrieval'],
                     'structure':planned['structure']}:
            raise ValueError
        planner_raw=sent[0]
        if r['root'] is None or r['retrieval'] is None:raise ValueError
        rankings=replay_report_topic_rankings(root=r['root'],plan=plan,record=r['retrieval'],
                                              profile=embedding_profile)
        if rankings!=r['rankings'] or set(rankings)-{t['id'] for t in plan['topics']}:
            raise ValueError
        # #1269: the plan's picks and their retrieval, replayed before the pool.
        topic_ok=topic_scope_ids(sources,eligible_ids)
        specs=need_specs(plan,scopes=pick_scopes(plan,inventory,topic_ids=topic_ok,
                                                       cell_chunks=cell_chunks(sources)))
        replay_report_needs(root=r['root'],specs=specs,record=planned['retrieval'],profile=embedding_profile,
            symbol=r['retrieval']['symbol'],request_digest=need_request_digest(plan))
        needs=pool_needs(specs,planned['retrieval'])
        inputs,limits,excluded,eligible,_worst=replay_pool_inputs(sources,cutoff=r['cutoff'],rankings=rankings,report_scope_policy=report_scope_policy,
            priority_policy=pool_priority_policy,needs=needs)
        if {c['chunk_id'] for c in r['retrieval']['selected_binding']['candidates']}!=topic_scope_ids(sources,eligible):
            raise ValueError
        from stock_mates.research.ranked_corpus import resolved_candidate
        bound={c['chunk_id']:c for c in r['root']['candidates']}
        documents={d['snapshot_id']:d for d in r['root']['documents']}
        for source in sources:
            document=documents.get(source.metadata.snapshot_id)
            if document is None or any(document[key]!=value for key,value in {
                'metadata_id':source.metadata.metadata_id,'metadata_digest':source.metadata.metadata_digest,
                'form':source.metadata.form,'acceptance_at':source.metadata.acceptance_time,
                'snapshot_digest':source.metadata.snapshot_digest,
                'structural_document_digest':source.document.document_digest}.items()):raise ValueError
            for chunk in source.chunks:
                if resolved_candidate(chunk).model_dump(mode='json')!=bound.get(chunk.chunk_id):raise ValueError
        # Input order is provenance, while the bound policy defines selection.
        if sorted(inputs,key=lambda x:x['chunk_id'])!=sorted(r['pool_inputs'],key=lambda x:x['chunk_id']):
            raise ValueError
        writer_bound,pool_capacity=pool_capacity_forecast(capacity_policy=r['capacity']['policy'],
            model_profile=r['capacity'].get('model_profile'),sources=sources,cutoff=r['cutoff'],configuration=config,numeric_policy=numeric_policy,
            freshness_policy=freshness_policy,status_policy=status_policy,
            report_scope_policy=report_scope_policy,writer_variant=report_section_policy,repair_policy=repair_policy,specifics_policy=specifics_policy,
            coverage_policy=coverage_policy)
        pool=bound_candidate_rows(inputs,limitations=limits,excluded_foundation_chunk_count=excluded,
            byte_limit=pool_capacity['pool_byte_limit'],priority_policy=pool_priority_policy,
            must_keep=(must_keep_kinds(replay_window(sources)[0],eligible,report_scope_policy)
                       if pool_priority_policy==POOL_PRIORITY_POLICY else None),
            structure=packing_structure(sources) if pool_priority_policy==POOL_PRIORITY_POLICY else None,
            debt_rows=(debt_row_ids(replay_window(sources)[0],eligible,report_scope_policy)
                       if pool_priority_policy==POOL_PRIORITY_POLICY else None))
        if pool!=r['pool']:raise ValueError
        from stock_mates.research.report_pool_freshness import classify_pool_freshness, validate_inventory
        f=r['filing_freshness']
        validate_inventory(f['inventory'],cik=r['cik'])
        freshness=classify_pool_freshness(sources=sources,cutoff=r['cutoff'],pool=pool,
            inventory=f['inventory'],local_rows=f['local_rows'],report_scope_policy=report_scope_policy,
            policy=freshness_policy)
        if canonical_json_bytes_v1(freshness)!=canonical_json_bytes_v1(f):raise ValueError
        package=pool_package(pool=pool,plan=plan,structure=packing_structure(sources),freshness=freshness,
                             preparation_gaps=preparation_gaps)
        if package!=r['package']:raise ValueError
        financial=target_financials(r['financial_observations'],issuer=r['issuer'],cik=r['cik'],cutoff=r['cutoff'],target=r['target'],
            revenue_policy=revenue_policy)
        from stock_mates.research.report_key_metrics import (
            industry_sic, select_key_metrics, verify_key_metric_presentation)
        # v11 (#1605): each operating-income presentation record against the sealed documents (replay only).
        verify_key_metric_presentation(key_metric_records,sources=sources)
        financial['key_metrics']=select_key_metrics(key_metric_records,issuer=r['issuer'],cik=r['cik'],cutoff=r['cutoff'],
            target=r['target'],financial_records=r['financial_observations'],industry_sic=industry_sic(company_context),
            policy=financial_key_metric_policy)
        from stock_mates.research.report_planner_led_writer import select_annual_financials
        financial['annual']=select_annual_financials(r['financial_observations'],issuer=r['issuer'],cik=r['cik'],
            cutoff=r['cutoff'],policy=financial_annual_policy,revenue_policy=revenue_policy)
        from stock_mates.research.report_financial_comparatives import select_financial_comparatives
        financial['comparatives']=select_financial_comparatives(r['financial_observations'],issuer=r['issuer'],cik=r['cik'],
            cutoff=r['cutoff'],selected=financial['selected'],policy=financial_comparative_policy)
        from stock_mates.research.report_segment_lines import select_segment_lines, verify_segment_observations
        verify_segment_observations(r['segment_observations'],sources=sources,financial=financial,cik=r['cik'],
            cutoff=r['cutoff'],policy=financial_segment_policy,picks=planned)
        financial['segments']=select_segment_lines(r['segment_observations'],financial=financial,
            cutoff=r['cutoff'],policy=financial_segment_policy)
        from stock_mates.research.report_planner_led_writer import apply_financial_period, period_filings
        before_period=financial
        financial=apply_financial_period(financial,financial_period_policy,filings=period_filings(sources))
        from stock_mates.research.report_segment_lines import select_picked_lines
        from stock_mates.research.report_key_metrics import held_facts
        financial['picked']=select_picked_lines(r['segment_observations']['picked'],picks=planned,
            financial=financial,sources=sources,held=held_facts(key_metric_records))
        from stock_mates.research.report_derived_metrics import select_derived_metrics
        financial['derived']=select_derived_metrics(before_period,financial_records=r['financial_observations'],
            key_metric_records=key_metric_records,segment_observations=r['segment_observations'],issuer=r['issuer'],
            cik=r['cik'],cutoff=r['cutoff'],industry_sic=industry_sic(company_context),
            quarter_omitted=financial['period']['quarter_omitted'],policy=financial_derived_policy)
        from stock_mates.research.report_segment_lines import cap_figure_lines
        financial=cap_figure_lines(financial,plan=plan,picked=r['segment_observations']['picked'],
                                   policy=financial_segment_policy)
        from stock_mates.research.report_coverage import period_month, period_noun
        from stock_mates.research.report_planner_led_writer import period_filings
        from stock_mates.research.report_pool_direct_writer import as_of_payload
        # #1129: the month and the as-of block are re-derived from the retained sources, cutoff and target.
        as_of=as_of_payload(r['cutoff'],period_filings(sources),r['target'])
        # #1292: the research context and the structure stage, re-derived from the stored replies.
        context=report_planner.research_context(plan,view,package,company_context,
                                                financial.get('picked',{}).get('printed',[]),
                                                need_ids=report_planner.retrieved_need_ids(planned['retrieval']))
        if context!=r['research_context']:raise ValueError
        writer_view=report_planner.writer_context(context)
        from stock_mates.research.report_pool_direct_writer import writer_package
        writer_pkg=writer_package(package,financial)  # #1395: the writer also reads the derived figure lines (F#)
        structure=report_planner.plan('structure',{'context':context,'package':package,'as_of':as_of,
            'period_month':period_month(period_filings(sources)),'period_noun':period_noun(period_filings(sources)),
            'configuration':config,'policy':_structure_policy(planned['structure']),
            'reply':lambda m,c,o:stored_reply(m,c,o,step='structure',offset=research_calls,
                                                                     limit=r['capacity']['section_plan_request_bytes'])})
        if 2*len(sent)!=len(planner_events) or structure!=planned['structure']:raise ValueError
        report_plan=structure['plan']
        if len(r['writer_attempts']) not in {1,2}:raise ValueError
        def writer_text(attempt):
            return retag_sections(attempt['response'],report_plan,section_tag_policy)
        # A receipt replays with the added-sentence cap it recorded, never the current setting.
        from stock_mates.research.report_pool_direct_writer import extension_sentence_cap
        recorded=r['cited_component_audit'].get('extension_sentences') if isinstance(r['cited_component_audit'],dict) else None
        if recorded is None:raise ValueError
        extension_sentences=extension_sentence_cap(recorded,repair_policy)
        error=None
        writer_model=config.writer.model
        for ordinal,attempt in enumerate(r['writer_attempts']):
            guidance=attempt.get('repair_guidance_policy')
            if guidance is not None and ordinal!=1:raise ValueError
            patch=bool(ordinal) and numeric_patch_route(error,repair_policy=repair_policy,
                initial_response=writer_text(r['writer_attempts'][0])[0],context=writer_view,package=writer_pkg,status_policy=status_policy,
                numeric_policy=numeric_policy,writer_variant=report_section_policy,report_plan=report_plan,
                writer_safety_policy=writer_safety_policy)
            messages,controls,raw=(pool_writer_request(context=writer_view,package=writer_pkg,configuration=config,repair_code=error,numeric_policy=numeric_policy,
                                      status_policy=status_policy,
                                      repair_guidance_policy=guidance,writer_variant=report_section_policy,report_plan=report_plan,
                                      repair_policy=repair_policy,specifics_policy=specifics_policy,writer_safety_policy=writer_safety_policy,
                                      initial_response=(writer_text(r['writer_attempts'][0])[0] if patch else None),
                                      extension_sentences=extension_sentences,
                                      as_of=as_of,trusted_subject_aliases=tuple(r['trusted_subject_aliases'])))
            if attempt['writer_parameters']!=r['writer_stage']:raise ValueError
            if (attempt['request_digest']!=sha256(raw).hexdigest() or attempt['request_bytes']!=len(raw)
                    or attempt['prompt_digest']!=sha256(messages[0].content.encode()).hexdigest()
                    or attempt['controls']!=controls.model_dump(mode='json')
                    or attempt['ordinal']!=ordinal or attempt['outcome']!='returned_unvalidated'
                    or type(attempt['latency_ms']) is not int or attempt['latency_ms']<0
                    or (attempt['provider'],attempt['model'],attempt['route'])!=writer_identity
                    or attempt['returned_service_tier']!=config.writer.service_tier
                    or attempt.get('wire_request_digest')!=wire_request_digest(writer_identity,messages,controls)
                    or attempt['finish_reason']!='stop'
                    or not re.fullmatch(re.escape(writer_model)+r'(?:-[A-Za-z0-9._-]+)?',attempt['returned_model'] or '')
                    or attempt['refusal'] or attempt['provider_attempt_count']!=1
                    or attempt['usage_metadata']['prompt_tokens']>len(raw)+framing
                    or attempt['usage_metadata']['completion_tokens']>config.max_completion_tokens):raise ValueError
            text,retags=writer_text(attempt)
            if attempt.get('section_retags',[])!=retags or attempt.get('section_retags')==[]:raise ValueError
            try:
                generated=(parse_pool_writer(text,context=writer_view,package=writer_pkg,
                    numeric_policy=numeric_policy,allow_withholding=ordinal==1,status_policy=status_policy,writer_variant=report_section_policy,report_plan=report_plan,
                    repair_policy=repair_policy,writer_safety_policy=writer_safety_policy,
                    initial_response=(writer_text(r['writer_attempts'][0])[0] if patch else None),
                    extension_sentences=extension_sentences));error=None
            except ValueError as failure:
                error=str(failure)
            if attempt['validation']!=(error or 'accepted') or (error is None)!=(ordinal==len(r['writer_attempts'])-1):
                raise ValueError
        if r['withholding']!=generated['withholding']:raise ValueError
        from stock_mates.research.report_component_retention import retention_findings, retention_policy
        retention=retention_findings(generated,package=package,report_plan=report_plan,policy=retention_policy(repair_policy))
        if r['component_retention']!=retention:raise ValueError
        from stock_mates.research.report_pool_direct_writer import cited_component_audit
        audit=cited_component_audit(generated,initial_response=writer_text(r['writer_attempts'][0])[0] if patch else None,
            repair_policy=repair_policy,context=writer_view,package=writer_pkg,status_policy=status_policy,numeric_policy=numeric_policy,
            writer_variant=report_section_policy,report_plan=report_plan,writer_safety_policy=writer_safety_policy,
            extension_sentences=extension_sentences)
        if r['cited_component_audit']!=audit:raise ValueError
        from stock_mates.research.report_status_freshness import qualify_status_claims
        generated,status=qualify_status_claims(generated=generated,package=package,freshness=freshness)
        if canonical_json_bytes_v1(status)!=canonical_json_bytes_v1(r['status_freshness']):raise ValueError
        from stock_mates.research.report_coverage import coverage_record
        from stock_mates.research.report_planner_led import coverage_area_classes
        report_coverage=coverage_record(coverage=structure['coverage'],plan=report_plan,
            generated=generated,package=package,policy=coverage_policy,
            area_classes=coverage_area_classes(replay_window(sources)[0],note_window=sources,report_scope_policy=report_scope_policy))
        if r['report_coverage']!=report_coverage:raise ValueError
        from stock_mates.research.report_planner_led_writer import compose_section_report
        composed=compose_section_report(generated=generated,package=package,financials=financial,
            report_plan=report_plan,context=context,metric_needs=report_planner.metric_need_ids(plan),
            limitation_policy=limitation_policy,
            component_retention=retention,report_coverage=report_coverage,notice_grouping=notice_grouping)
        if composed!=r['report']:raise ValueError
        # #1490: the analysis call after composition, replayed from the record's own material.
        from stock_mates.research.report_analysis import counted_event, replay_block
        replay_block(r,model=writer_model,identity=writer_identity,framing=framing,
                     completion_cap=config.max_completion_tokens,service_tier=config.writer.service_tier,
                     backend_policy=backend_policy)
        counted=counted_event(r['analysis'],framing=framing,completion_cap=config.max_completion_tokens)
        embeddings=[*(r['retrieval']['embedding_accounting'] if r['retrieval'] is not None else ()),
                    *planned['retrieval']['embedding_accounting']]
        accounting=usage_accounting([*planner_events,*r['writer_attempts'],*([counted] if counted is not None else [])],
            embeddings,policy=backend_policy,embedding_policy=embedding_policy)
        # Unknown usage is allowed only for the analysis call, priced at its recorded bound (owner decision A, #1490).
        factual=usage_accounting([*planner_events,*r['writer_attempts']],embeddings,policy=backend_policy,
            embedding_policy=embedding_policy)
        if (accounting!=r['accounting'] or factual['unknown_usage_attempts'] or factual['unknown_attempt_count_records']
                or accounting['cost_micro_usd'] is None):raise ValueError
        closure,largest=source_closure(r['sources'],r['root'])
        capacity=(pool_preflight(planner_request_bytes=len(planner_raw),
            writer_request_bytes=writer_bound,
            section_plan_request_bytes=writer_bound+report_planner.structure_forecast_extra(),
            receipt_bytes=receipt_forecast(coverage_policy=coverage_policy,source_records=r['sources'],sources=sources,cutoff=r['cutoff'],
                financial_records=r['financial_observations'],key_metric_records=key_metric_records,
                financial_key_metric_policy=financial_key_metric_policy,freshness_policy=freshness_policy,status_policy=status_policy,report_scope_policy=report_scope_policy,report_section_policy=report_section_policy,
                financial_comparative_policy=financial_comparative_policy,financial_annual_policy=financial_annual_policy,
                financial_segment_policy=financial_segment_policy,financial_period_policy=financial_period_policy),
            source_closure_bytes=closure,largest_source_object_bytes=largest,configuration=config,**pool_capacity))
        if capacity!=r['capacity']:raise ValueError
        if r['saved_report']!=native_saved_report(r):raise ValueError
        if serialized_size>min(MAX_RECEIPT_BYTES,capacity['receipt_bytes']):raise ValueError
        return r
    except (ValueError,KeyError,TypeError,AttributeError,IndexError):
        raise ValueError('planner_receipt_integrity_failed') from None


def save_planner_receipt(path, receipt, *, repository_root):
    """Verify, store referenced objects once by content, then publish the sealed receipt."""
    receipt=verify_planner_receipt(receipt)
    target=Path(path);parent=target.parent.resolve(strict=True);repository=Path(repository_root).resolve(strict=True)
    if (not target.is_absolute() or is_link(target) or is_link(target.parent)
            or parent==repository or parent.is_relative_to(repository)):
        raise ValueError('planner_receipt_destination_invalid')
    compact,objects=compact_record(receipt.record)
    store=source_store(target.parent)
    for key,raw in objects.items():
        store.put(key,raw)
    # The saved form must reopen to exactly this record before it is published.
    if canonical_json_bytes_v1(expand_record(compact,store))!=canonical_json_bytes_v1(receipt.record):
        raise ValueError('planner_receipt_integrity_failed')
    sealed=PlannerLedReceiptV3(record=compact,receipt_digest=receipt.receipt_digest)
    _publish_bytes(target,canonical_json_bytes_v1(sealed.model_dump(mode='json')))


def source_store(receipt_directory):
    return ReceiptSourceStore(Path(receipt_directory)/SOURCE_STORE_DIRECTORY)


def _publish_bytes(target, raw):
    """Create-only durable publication: FileExistsError when the target exists."""
    parent=target.parent
    fd,name=tempfile.mkstemp(prefix='.planner-',dir=parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        link_file(name,target)
        fsync_directory(parent)
    finally:
        os.unlink(name)


# Receipt files that passed the open checks in this process (#958, #1390), keyed by their bytes and source store
# directory (#1069); failures are never recorded. A hit re-parses the receipt but reads no source object, so a source
# object changed under unchanged receipt bytes is not noticed until the process restarts.
_VERIFIED_FILES=OrderedDict()
_VERIFIED_LIMIT=64
_VERIFIED_LOCK=Lock()


def _receipt_bytes(path):
    path=Path(path)
    if path.is_symlink() or path.stat().st_size>MAX_RECEIPT_BYTES:
        raise ValueError('planner_receipt_file_invalid')
    return path.read_bytes()


def _remember(key):
    with _VERIFIED_LOCK:
        _VERIFIED_FILES[key]=None
        _VERIFIED_FILES.move_to_end(key)
        while len(_VERIFIED_FILES)>_VERIFIED_LIMIT:
            _VERIFIED_FILES.popitem(last=False)


def load_planner_receipt(path):
    """The saved receipt, expanded and fully replayed (verify_planner_receipt): save, Continue and offline checks."""
    raw=_receipt_bytes(path)
    return verify_planner_receipt(load_canonical_json_v1(raw),store=source_store(Path(path).parent))


@dataclass(frozen=True)
class OpenedReceipt:
    """A saved receipt that passed the open checks (#1390). ``record`` is the sealed record as saved: sources and root
    stay referenced by hash. ``policy_differences`` lists the versioned fields recorded under another policy."""
    record: dict
    receipt_digest: str
    policy_differences: tuple

    @property
    def older_policy(self):
        return bool(self.policy_differences)


def open_planner_receipt(path, raw=None):
    """Open checks (#1390): schema, seal, every referenced source object and citation resolution. No replay.

    ``raw`` is the file's bytes when the caller already read them. Identical bytes beside the same store are checked
    once per process.
    """
    raw=_receipt_bytes(path) if raw is None else raw
    store=source_store(Path(path).parent)
    key=sha256(raw).digest()+str(store.directory.resolve()).encode()
    with _VERIFIED_LOCK:
        known=key in _VERIFIED_FILES
    try:
        data=load_canonical_json_v1(raw)
        if isinstance(data,dict) and data.get('schema_version') in RETIRED_RECEIPT_SCHEMAS:
            raise RetiredReceiptError('planner_receipt_retired')
        sealed=PlannerLedReceiptV3.model_validate(data)
        record=sealed.record
        if not known and sealed.receipt_digest!=_seal_compact(record):raise ValueError
        # Pre-adaptive-v2 section families are another report format (#1052), not a policy version: retired.
        from stock_mates.research.report_pool_direct_writer import ADAPTIVE_WRITER_VARIANT_V2
        if record.get('report_section_policy')!=ADAPTIVE_WRITER_VARIANT_V2:
            raise RetiredReceiptError('planner_receipt_retired')
        if not known:
            refs=record['source_refs']
            if ({'sources','root'}&set(record) or type(refs) is not list or not refs or len(set(refs))!=len(refs)):
                raise ValueError
            budget=[MAX_SOURCE_CLOSURE_BYTES]
            sources=[store.get(ref,budget) for ref in refs]
            store.raw(record['root_ref'],budget)
            _resolve_citations(record,sources)
            from stock_mates.research.saved_journey import SavedResearchJourneyV2
            SavedResearchJourneyV2.model_validate(record['saved_report'])
        opened=OpenedReceipt(record=record,receipt_digest=sealed.receipt_digest,
                             policy_differences=policy_differences(record))
    except RetiredReceiptError:
        raise
    except (ValueError,KeyError,TypeError,AttributeError,IndexError,OSError,RecursionError):
        raise ValueError('planner_receipt_integrity_failed') from None
    _remember(key)
    return opened


def _resolve_citations(record, sources):
    """Every citation in the report and its saved answer resolves in the receipt itself (#1390).

    A passage alias (P#) resolves to its package passage (whose bodies and digests ``expand_candidates`` checks), and
    that passage to a chunk with the same snapshot, body and context in a hash-verified source object, and its scale's
    source text (#1567) to that source's heading path or chunk text. A figure
    citation resolves to a sealed observation row (id and digest), segment or picked record, or, for a calculation,
    to the rows of its inputs. The saved answer's citations carry exactly that evidence: a passage citation its
    passage's chunk, excerpt, context, snapshot and accession; a figure citation its report evidence item.
    """
    chunks={chunk['chunk_id']:chunk for source in sources for chunk in source['chunks']}

    def chunk_matches(chunk_id, snapshot_id, body, context):
        chunk=chunks.get(chunk_id)
        return chunk is not None and (chunk['snapshot_id'],chunk['body'],chunk['context'])==(snapshot_id,body,context)

    def scale_texts(chunk_id):
        # #1567: a passage's scale source is its chunk's section heading path or a chunk's context and body.
        chunk=chunks.get(chunk_id)
        if chunk is None:return ()
        source=next(source for source in sources if any(c is chunk for c in source['chunks']))
        heading=next(('\n'.join(section['heading_path']) for section in source['document']['sections']
                      if section['section_id']==chunk['section_id']),None)
        return heading,f"{chunk['context']}\n{chunk['body']}"

    passages={row['id']:row for row in expand_candidates(record['package']['passages'])}
    report=record['report']
    aliases=[alias for claim in report['claims'] for alias in claim['citation_ids']]
    aliases+=[alias for limitation in report['limitations'] for alias in re.findall(r'\[([PF]\d+)\]',limitation)]
    from stock_mates.research.report_derived_metrics import figure_alias_items
    figure_aliases=figure_alias_items(report['financials'])
    for alias in aliases:
        if alias.startswith('F'):
            # #1395: a derived figure line under the report's own numbering; its row resolves below.
            if figure_aliases[alias][0]!=('derived',):raise ValueError
            continue
        row=passages[alias]
        if not chunk_matches(row['chunk_id'],row['snapshot_id'],row['body'],row['context']):raise ValueError
        if 'scale_source' in row and row['scale_source_text'] not in scale_texts(row['scale_source']['chunk_id']):
            raise ValueError
    rows={row['observation_id']:row['observation_digest']
          for row in (*record['financial_observations'],*(record.get('key_metric_observations') or ()))}
    records=set(_record_ids(record.get('segment_observations')))

    def observed(item):
        if 'observation_digest' in item:
            return rows.get(item['observation_id'])==item['observation_digest']
        return item['observation_id'] in rows

    def resolves(item):
        if 'calculation_version' in item:
            inputs=list(item.get('inputs') or ())
            # #1395: every input is bound to a sealed observation or (a derived figure's) segment or per-share record.
            if any(not isinstance(i,dict) or ('observation_id' in i)==('record_id' in i) for i in inputs):
                return False
            operands=[i for i in inputs if 'observation_id' in i]
            operands+=[{'observation_id':item[k]} for k in ('current_observation_id','prior_observation_id') if k in item]
            bound=[i for i in inputs if 'record_id' in i]
            return (bool(operands) or bool(bound)) and all(observed(i) for i in operands) and all(
                i['record_id'] in records for i in bound)
        if 'observation_id' in item:
            return observed(item)
        return 'record_id' in item and item['record_id'] in records

    financials=report['financials'];annual=financials.get('annual',{})
    figures={}
    for block in (financials,financials.get('key_metrics',{}),financials.get('derived',{}),financials.get('comparatives',{}),annual,
                  annual.get('comparisons',{}),financials.get('segments',{}),financials.get('picked',{})):
        for item in block.get('evidence',()):
            if not resolves(item):raise ValueError
            figures[item['citation_id']]=item
    for alias,(path,item) in figure_aliases.items():
        if path==('derived',):figures.setdefault(alias,item)  # citation IDs are digests, never F#
    # #1490: every analysis item's marker resolves like a claim's: a passage to its chunk, a figure to its evidence.
    for item in (record.get('analysis') or {}).get('items',()):
        for marker,identity in item['citations'].items():
            if marker.startswith('P'):
                row=passages[identity]
                if marker!=identity or not chunk_matches(row['chunk_id'],row['snapshot_id'],row['body'],row['context']):
                    raise ValueError
            elif not marker.startswith('F') or identity not in figures:
                raise ValueError
    answer=record['saved_report']['root_answer']
    for citation in answer['citations']:
        evidence=citation['evidence']
        if citation['access_class']=='ranked_documents':
            row=passages[citation['citation_id']]
            if (evidence!={'component_id':row['chunk_id'],'excerpt':row['body'],'context':row['context'],
                           'snapshot_id':row['snapshot_id'],'accession':row['accession'],**packed_paths(row)}
                    or not chunk_matches(row['chunk_id'],row['snapshot_id'],row['body'],row['context'])):
                raise ValueError
        elif citation['access_class']=='structured_observations':
            item=figures[citation['citation_id']]
            if evidence!={k:v for k,v in item.items() if k!='citation_id'}:raise ValueError
        else:
            raise ValueError
    known={citation['citation_id'] for citation in answer['citations']}
    if any(alias not in known for claim in answer['claims'] for alias in claim['citation_ids']):raise ValueError


def _record_ids(value):
    if isinstance(value,dict):
        if 'record_id' in value:
            yield value['record_id']
        for item in value.values():
            yield from _record_ids(item)
    elif isinstance(value,list):
        for item in value:
            yield from _record_ids(item)


# Source-free readers: no generation, provider, index or LangGraph imports (#1024).
def reopen_planner_receipt(directory, conversation_id):
    """The conversation's saved receipt after the open checks (open_planner_receipt), or None.

    A file whose bytes do not contain the conversation ID cannot be attributable to it and is never parsed (#1390).
    """
    import warnings
    from stock_mates.research.report_source_first_runtime import ScopedReceiptIntegrityError, ScopedReceiptFileWarning
    if not re.fullmatch(r'[0-9a-f]{64}',conversation_id):raise ValueError('planner_conversation_identity_invalid')
    needle=conversation_id.encode()
    found=None
    for path in sorted(Path(directory).glob('*.json')):
        attributable=False
        try:
            if path.is_symlink() or path.stat().st_size>MAX_RECEIPT_BYTES:raise ValueError
            data=path.read_bytes()
            if needle not in data:
                continue
            raw=load_canonical_json_v1(data)
            saved=raw.get('record',{}).get('saved_report',{}) if isinstance(raw,dict) else {}
            attributable=isinstance(saved,dict) and saved.get('conversation_id')==conversation_id
            if raw.get('schema_version')==RECEIPT_SCHEMA:
                if not attributable:
                    continue
                receipt=open_planner_receipt(path,data)
                matches=receipt.record['saved_report']['conversation_id']==conversation_id
            elif raw.get('schema_version') in RETIRED_RECEIPT_SCHEMAS:
                # Receipts that embed their sources are retired (#1069): named, never opened.
                if not attributable:continue
                raise RetiredReceiptError('planner_receipt_retired')
            else:
                # #1390: a receipt naming the conversation under a schema no version wrote fails its schema check.
                if attributable:raise ValueError
                # Pre-adaptive scoped and qualified receipts are retired (#1052): named, never opened.
                try:
                    old=json.loads(raw.get('saved_report_json','null'))
                    attributable=isinstance(old,dict) and old.get('conversation_id')==conversation_id
                except (ValueError,TypeError):pass
                if not attributable:continue
                raise RetiredReceiptError('planner_receipt_retired')
        except RetiredReceiptError:
            if attributable:raise
            continue
        except (OSError,ValueError,TypeError,LookupError,RecursionError,AttributeError):
            if attributable:raise ScopedReceiptIntegrityError('scoped_receipt_integrity_failed') from None
            warnings.warn('scoped_receipt_file_invalid',ScopedReceiptFileWarning,stacklevel=2);continue
        if matches:
            if found is not None:raise ScopedReceiptIntegrityError('scoped_receipt_integrity_failed')
            found=receipt
    return found


class PlannerReceiptReader:
    """Read-only receipt access independent of generation configuration. ``highlight_rules`` is the display-only
    STOCK_MATES_REPORT_HIGHLIGHT_RULES setting the readable view uses when a report opens; it never changes a check."""
    def __init__(self, directory, *, highlight_rules=False):
        if not isinstance(highlight_rules, bool):
            raise ValueError('report_highlight_rules_invalid')
        self.directory, self.highlight_rules = directory, highlight_rules

    def __call__(self, conversation_id):
        """An OpenedReceipt that passed the open checks, or None (reopen_planner_receipt); callers do not repeat them."""
        return reopen_planner_receipt(self.directory, conversation_id)

    @property
    def source_store(self):
        return source_store(self.directory)

    def file_key(self, conversation_id):
        """#1289: the memo key (receipt bytes digest and source store) of the one current receipt file attributable to
        the conversation, or None when reopening must decide (no file, several, a retired or unreadable one)."""
        if not re.fullmatch(r'[0-9a-f]{64}',conversation_id):return None
        found=None
        for path in sorted(Path(self.directory).glob('*.json')):
            try:
                if path.is_symlink() or path.stat().st_size>MAX_RECEIPT_BYTES:return None
                data=path.read_bytes()
                if conversation_id.encode() not in data:continue
                raw=load_canonical_json_v1(data)
                saved=raw.get('record',{}).get('saved_report',{}) if isinstance(raw,dict) else {}
            except (OSError,ValueError,TypeError,AttributeError,RecursionError):
                return None
            if not isinstance(saved,dict) or saved.get('conversation_id')!=conversation_id:continue
            if raw.get('schema_version')!=RECEIPT_SCHEMA or found is not None:return None
            found=sha256(data).digest()+str(source_store(self.directory).directory.resolve()).encode()
        return found

    def catalog(self, symbol, *, cik=None):
        from stock_mates.research.report_source_first_runtime import ScopedReceiptIntegrityError
        found, failed, ciks = self.catalog_many([symbol])
        if failed:
            raise ScopedReceiptIntegrityError('scoped_receipt_integrity_failed')
        return [item for reference, item in found[symbol].items()
                if cik is None or ciks[symbol].get(reference) == cik]

    def catalog_many(self, symbols):
        """One pass over the receipt directory: ({symbol: {reference: item}}, symbols with an attributable invalid file, {symbol: {reference: receipt cik}})."""
        import warnings
        from stock_mates.research.report_source_first_runtime import ScopedReceiptFileWarning
        from stock_mates.research.canonical import utc
        symbols = set(symbols)
        found = {symbol: {} for symbol in symbols}
        ciks = {symbol: {} for symbol in symbols}
        failed = set()
        for path in sorted(Path(self.directory).glob('*.json')):
            owners = set()
            try:
                if path.is_symlink() or path.stat().st_size > MAX_RECEIPT_BYTES:
                    raise ValueError
                data = path.read_bytes()
                raw = load_canonical_json_v1(data)
                record = raw.get('record', {})
                saved = record.get('saved_report', {})
                if not saved and 'saved_report_json' in raw:
                    saved = json.loads(raw['saved_report_json'])
                owners = {value for value in (saved.get('symbol'), record.get('issuer'))
                          if isinstance(value, str) and value in symbols}
                supported = raw.get('schema_version') == RECEIPT_SCHEMA
                if supported:
                    try:
                        # #1390: the open checks; a report under an older policy still opens.
                        open_planner_receipt(path, data)
                    except RetiredReceiptError:
                        supported = False
                if not owners:
                    if not isinstance(saved,dict) or not saved.get('symbol'):
                        raise ValueError
                    continue
                reference = saved['conversation_id']
                if not re.fullmatch(r'[0-9a-f]{64}',reference):
                    raise ValueError
                for symbol in sorted(owners):
                    if reference in found[symbol]:
                        failed.add(symbol)
                        continue
                    found[symbol][reference] = {'report_ref':reference,'symbol':symbol,'family':'research',
                        'schema_version':raw.get('schema_version'),
                        'generated_at':utc(saved['root_answer']['recorded_at']),
                        'evidence_cutoff':saved['evidence_cutoff'],
                        'eligibility':'unverified' if supported else 'unsupported_schema',
                        'reason':'Open verified detail to establish eligibility' if supported else 'Historical format has no supported closed evidence verifier'}
                    # Scoped-format receipts have no record; their saved report names the issuer.
                    ciks[symbol][reference] = record.get('cik') if record else saved.get('subject_id')
            except (OSError,ValueError,TypeError,LookupError,RecursionError,AttributeError):
                if owners:
                    failed |= owners
                else:
                    warnings.warn('scoped_receipt_file_invalid',ScopedReceiptFileWarning,stacklevel=2)
        return found, failed, ciks
