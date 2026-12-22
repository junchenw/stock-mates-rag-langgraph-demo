"""The writer's analysis mode (#1490): one additive call after the factual report has passed every check.

It reads only the report's established facts (validated claims and sealed figure lines), the passages those claims
cite and the limitations (fact-first, no selector). It returns 0 to 3 short items, at most one per section: each
summarises and connects at least two established facts (its premises) and states their implication, hedged, and is
checked and kept or dropped on its own. Nothing
here changes the factual record: a failed, skipped or empty call leaves the report exactly as it would be without
this mode.
"""
import json
import math
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from stock_mates.llm.schemas import LLMMessage
from stock_mates.research.canonical import canonical_json_bytes_v1
from stock_mates.research.report_pool_direct_writer import WRITER_CORE, PoolCompletionControls, restates

POLICY = 'report-analysis-mode.v5'  # v5: one hedged section synthesis, no unstated link (simplified writer)
SCHEMA_NAME = 'report_analysis_v1'
MAX_ITEMS = 3
MAX_PER_SECTION = 1
MAX_SENTENCES = 2
# The request is skipped, never trimmed, above this forecast (the profile's answer tokens-per-byte ceiling).
FORECAST_TOKEN_LIMIT = 85_000
MAX_REPLY_BYTES = 32 * 1024
BASES = ('computed', 'interpretation')

# A closed list of explanation cues (#1490 S0): causal wording in an item needs a cited passage carrying one.
CUE = re.compile(r'\b(due to|driven by|drove|primarily|principally|mainly|offset by|partially offset|offsets?|'
                 r'as a result of|result(?:ed|ing)? from|reflect(?:s|ed|ing)?|attributable to|attributed to|'
                 r'because of|caused by|led to)\b', re.I)
CAUSAL = re.compile(r'\b(due to|driven by|drove|drive[sn]?|because|as a result|led to|leading to|lead to|'
                    r'reflect(?:s|ed|ing)?|contribut(?:ed|es|ing) to|caus(?:ed|es|ing)|result(?:ed|s|ing)? (?:in|from)|'
                    r'attributable|attribut(?:es|ed) to|owing to|thanks to)\b', re.I)
_HASH = re.compile(r'\s*\[[0-9a-f]{64}\]')
_MARK = re.compile(r'\[([PF][1-9][0-9]*)\]')
_BRACKET = re.compile(r'\[[^\[\]]*\]')
_END = re.compile(r'[.!?](?=\s|$)')
_INTERNAL = re.compile(r'figure[ -]lines?\b|\b[FC][1-9][0-9]*\b|\bP[1-9][0-9]*\b', re.I)

RULES = (
    'You add a short synthesis to sections of one company research report that has already been written and checked. '
    "The report's established facts are validated_claims (C#, its own statements, each checked against the passages "
    "it cites) and figure_lines (F#, figures printed from the filings' structured data). evidence_package holds the "
    'passages (P#) the claims cite: they show where a claim comes from and what it means, never the source of a '
    'fact, number, date or period no claim or figure states. limitations_context_only is context, never evidence.\n'
    'For a section where it helps the reader, write one item that summarises and connects at least two facts the '
    "report already establishes there (that section's claims in claim_ids, figures in citation_ids) and states what "
    'they imply together. Hedge any implication the filing does not state itself ("may", "suggests").\n'
    "1. Every fact the item states is stated by one of its premises, with that premise's wording, numbers, period, "
    'scope, units, conditions and qualifiers. Keep outlook as outlook.\n'
    '2. Do not introduce a cause-and-effect link, or any other link between facts, that the cited facts do not state '
    'themselves. A hedge does not supply a missing link.\n'
    '3. Never state an inferred cause, ranking, trend or outcome as fact.\n'
    '4. Write at most one item per section and 3 in all. None is fine. Write nothing for a section where the only '
    'possible item would restate a claim, or would need a fact or link the report does not establish.\n'
    'Each item: section_id (one sections id exactly), text (at most 2 sentences, plain prose, inline [F#] or [P#] '
    'markers; a P# only if a premise claim cites it), basis (computed: a comparison of printed figures named in '
    'words, never a number you work out; interpretation: a hedged reading), claim_ids, citation_ids (every F# and P# '
    'it uses, at least one, matching its markers). Copy every number exactly as its premise states it; keep each '
    "premise's period, scope, units, conditions and qualifiers; keep outlook as outlook. No buy, sell or hold "
    'instructions, no personal financial advice, no price targets, no forecast stated as certain. Never write an ID '
    'outside its square-bracket marker. Return only the strict JSON schema.')
PROMPT = WRITER_CORE + RULES


def receipt_bound():
    """Receipt bytes the analysis block may take: the reply in its event and once more as items (each with its
    citation map), plus the event's fields. A reply over MAX_REPLY_BYTES is still stored whole in its event (it parses
    to no items, so it is never stored twice); like a writer attempt's reply, it falls under the receipt's general
    headroom rather than this bound."""
    return 3 * MAX_REPLY_BYTES + 16 * 1024


class AnalysisItem(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    section_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=1500)
    basis: str = Field(min_length=1, max_length=32)
    claim_ids: list[str] = Field(max_length=16)
    citation_ids: list[str] = Field(min_length=1, max_length=16)


class AnalysisOutput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    items: list[AnalysisItem] = Field(max_length=16)


class AnalysisSkipped(ValueError):
    """The call is not made (deterministic refusal before any spend); the report stays factual-only."""
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def analysis_inputs(view):
    """The request payload from a report's evidence view: its established facts (validated claims, figure lines),
    every passage a claim cites, whole and in view order, and the limitations. No uncited passage is sent."""
    return {
        'report_as_of': view['evidence_cutoff'],
        'sections': [{'id': s['id'], 'title': s['title']} for s in view['sections']],
        'validated_claims': [{'ID': c['id'], 'section_id': c['section_id'], 'kind': c['kind'], 'text': c['text'],
                              'citation_ids': list(c['citation_ids'])} for c in view['claims']],
        'figure_lines': [{'ID': f['id'], 'text': _HASH.sub('', f['text'])} for f in view['figure_lines']],
        'evidence_package': [{'ID': p['id'], 'heading': p['heading'], 'form': p['form'],
                              'report_date': p['report_date'], 'text': p['text']}
                             for p in view['passages'] if p['cited']],
        'limitations_context_only': list(view['limitations']),
    }


def analysis_byte_limit(model):
    """The largest analysis request in bytes on ``model``: the forecast bound at the profile's answer tokens-per-byte
    ceiling plus its framing allowance."""
    from stock_mates.llm.model_profiles import profile
    item = profile(model)
    if item is None or item.answer_tokens_per_byte_ceiling is None:
        raise AnalysisSkipped('analysis_model_unavailable')
    return math.ceil((FORECAST_TOKEN_LIMIT - item.framing_tokens) / item.answer_tokens_per_byte_ceiling) - 1


def analysis_request(view, *, model):
    """(messages, controls, raw request bytes): the writer's profile values (writer effort, completion cap, service
    tier). Refuses above the forecast bound; nothing is trimmed."""
    from stock_mates.llm.model_profiles import profile
    item = profile(model)
    if item is None or item.stage_efforts is None:
        raise AnalysisSkipped('analysis_model_unavailable')
    payload = analysis_inputs(view)
    messages = (LLMMessage(role='system', content=PROMPT),
                LLMMessage(role='user', content=canonical_json_bytes_v1(payload).decode()))
    controls = PoolCompletionControls(max_completion_tokens=item.writer_completion_cap,
        reasoning_effort=item.stage_efforts['writer'], service_tier=item.service_tier,
        response_format={'type': 'json_schema', 'json_schema': {'name': SCHEMA_NAME, 'strict': True,
                                                                'schema': AnalysisOutput.model_json_schema()}})
    raw = json.dumps({'model': model, 'messages': [m.model_dump() for m in messages], **controls.model_dump(mode='json')},
                     ensure_ascii=False, separators=(',', ':')).encode()
    if len(raw) > analysis_byte_limit(model):
        raise AnalysisSkipped('analysis_request_too_large')
    return messages, controls, raw


def _item_reasons(item, view, kept_in_section, facts):
    from stock_mates.research.report_claim_checks import answer_claim_findings, claim_safety_issues
    sections = {s['id'] for s in view['sections']}
    passages = {p['id']: p for p in view['passages'] if p['cited']}  # the package: passages a claim cites
    figures = {f['id']: f for f in view['figure_lines'] if f['citation_ids']}
    claims = {c['id']: c for c in view['claims']}
    bare = _MARK.sub(' ', item.text)
    if item.section_id not in sections:
        return ['analysis_section_unknown']
    if item.basis not in BASES:
        return ['analysis_basis_invalid']
    if len(set(item.citation_ids)) != len(item.citation_ids) or any(
            i not in passages and i not in figures for i in item.citation_ids):
        return ['analysis_citation_unknown']
    if any(i not in claims for i in item.claim_ids):
        return ['analysis_claim_unknown']
    if not set(_MARK.findall(item.text)) <= set(item.citation_ids) or _BRACKET.search(bare):
        return ['analysis_marker_uncited']
    if _INTERNAL.search(bare):
        return ['analysis_internal_term']
    if len(_END.findall(bare.strip())) > MAX_SENTENCES:
        return ['analysis_too_long']
    # The premise rule (rev. 3): an item rests on at least two established facts (claims, figures); a passage is
    # support only, cited by one of its premise claims; numbers, dates and periods come from the premises alone.
    premise_figures = [i for i in item.citation_ids if i in figures]
    if len(set(item.claim_ids)) + len(premise_figures) < 2:
        return ['analysis_premises_too_few']
    supported = {i for c in item.claim_ids for i in claims[c]['citation_ids']}
    if any(i in passages and i not in supported for i in item.citation_ids):
        return ['analysis_passage_unsupported']
    rows = ([{'body': figures[i]['text'], 'context': ''} for i in premise_figures]
            + [{'body': claims[i]['text'], 'context': ''} for i in dict.fromkeys(item.claim_ids)])
    found = answer_claim_findings(bare, rows)
    if found['numbers']:
        return ['analysis_numeric']
    if found['dates']:
        return ['analysis_dates']
    if found['grounding']:
        return ['analysis_period']
    if claim_safety_issues(item.text):
        return ['analysis_safety']
    # #1463 meaning checks against the report's own figures (M1 direction, M4 contradicting a limitation). Markers
    # are view ids, never the facts' aliases, so the check reads the bare text and cites nothing.
    if facts:
        from stock_mates.research.report_claim_semantics import claim_findings, limitation_findings
        if claim_findings(bare, facts) or any(limitation_findings(text, facts, [bare]) for text in view['limitations']):
            return ['analysis_meaning']
    own = [claims[i]['text'] for i in item.claim_ids]
    others = [c['text'] for c in view['claims'] if c['section_id'] == item.section_id and c['id'] not in item.claim_ids]
    if restates(bare, own, others):
        return ['analysis_restates']
    if CAUSAL.search(bare) and not any(i in passages and CUE.search(passages[i]['text']) for i in item.citation_ids):
        return ['analysis_cause_unstated']
    if kept_in_section >= MAX_PER_SECTION:
        return ['analysis_section_cap']
    return []


def analysis_facts(record):
    """The report's figure items as meaning-check facts (#1463), from the sealed record."""
    from stock_mates.research.report_claim_semantics import figure_facts
    return figure_facts(record['report']['financials'])


def parse_analysis(text, view, facts=()):
    """{'outcome': 'items'|'none', 'reason', 'items', 'dropped'}. An invalid reply is no analysis; a failing item is
    dropped alone with its reason code; items beyond the caps are dropped."""
    empty = {'items': [], 'dropped': []}
    if not isinstance(text, str) or len(text.encode()) > MAX_REPLY_BYTES:
        return {'outcome': 'none', 'reason': 'analysis_schema_invalid', **empty}
    try:
        output = AnalysisOutput.model_validate(json.loads(text))
    except (ValueError, RecursionError, ValidationError):
        return {'outcome': 'none', 'reason': 'analysis_schema_invalid', **empty}
    if not output.items:
        return {'outcome': 'none', 'reason': 'analysis_no_items', **empty}
    kept, dropped, per_section = [], [], {}
    for index, item in enumerate(output.items):
        reasons = (['analysis_total_cap'] if len(kept) >= MAX_ITEMS
                   else _item_reasons(item, view, per_section.get(item.section_id, 0), facts))
        if reasons:
            dropped.append({'index': index, 'reasons': reasons})
            continue
        per_section[item.section_id] = per_section.get(item.section_id, 0) + 1
        # The record identity each marker cites: a passage keeps its P#; a figure its sealed citation id.
        identities = {f['id']: f['citation_ids'][0] for f in view['figure_lines'] if f['citation_ids']}
        kept.append({'section_id': item.section_id, 'text': item.text.strip(), 'basis': item.basis,
                     'claim_ids': list(item.claim_ids), 'citation_ids': list(item.citation_ids),
                     'citations': {i: identities.get(i, i) for i in item.citation_ids}})
    if not kept:
        return {'outcome': 'none', 'reason': 'analysis_all_dropped', 'items': [], 'dropped': dropped}
    return {'outcome': 'items', 'reason': None, 'items': kept, 'dropped': dropped}


def reply_outcome(event, view, *, raw_bytes, model, identity, framing, completion_cap, service_tier, backend_policy,
                  facts=()):
    """A returned reply's checks in the writer's order (#1120), then item validation. A reply failing a check is
    outcome none (``analysis_response_invalid``): the analysis never refuses the report."""
    from stock_mates.research.report_planner_led_receipt import usage_accounting
    accounting = usage_accounting([event], policy=backend_policy)
    usage = event['usage_metadata']
    if (accounting['unknown_usage_attempts'] or accounting['unknown_attempt_count_records']
            or usage['prompt_tokens'] > raw_bytes + framing or usage['completion_tokens'] > completion_cap
            or (event['provider'], event['model'], event['route']) != identity or event['model'] != model
            or event['returned_service_tier'] != service_tier
            or not re.fullmatch(re.escape(model) + r'(?:-[A-Za-z0-9._-]+)?', event['returned_model'] or '')
            or event['provider_attempt_count'] != 1 or event['refusal'] or event['finish_reason'] != 'stop'):
        return {'outcome': 'none', 'reason': 'analysis_response_invalid', 'items': [], 'dropped': []}
    return parse_analysis(event['response'], view, facts)


def counted_event(block, *, framing, completion_cap):
    """The analysis event a receipt's accounting counts: every dispatched call, with its recorded bound (request bytes
    plus framing in, the completion cap out). A call whose usage is unknown (including a hidden retry's extra attempts)
    is priced at that bound, its worst case (owner decision A, #1490); known usage with an unknown attempt count counts
    once and is recorded as such. The receipt allows unknown usage only here. Accounting only: the sealed event is
    unchanged."""
    event = block.get('event')
    if event is None:
        return None
    return {**event, 'input_token_reservation': event['request_bytes'] + framing,
            'output_token_reservation': completion_cap}


def replay_block(record, *, model, identity, framing, completion_cap, service_tier, backend_policy):
    """Offline replay of a saved ``analysis`` block (verify-receipt): the request rebuilt from the record's own
    material, the stored reply's checks and item validation; any difference raises ValueError."""
    from hashlib import sha256
    from types import SimpleNamespace
    from stock_mates.research.report_evidence_view import evidence_view
    block = record['analysis']
    if not isinstance(block, dict) or block.get('policy') != POLICY:
        raise ValueError('analysis_block_invalid')
    view = evidence_view(SimpleNamespace(record=record))
    try:
        messages, controls, raw = analysis_request(view, model=model)
    except AnalysisSkipped as skip:
        if block != {'policy': POLICY, 'outcome': 'none', 'reason': skip.reason, 'items': [], 'dropped': []}:
            raise ValueError('analysis_block_invalid') from None
        return
    event = block.get('event')
    if set(block) - {'event'} != {'policy', 'outcome', 'reason', 'items', 'dropped'}:
        raise ValueError('analysis_block_invalid')
    if event is None:
        # A call that was not skipped was dispatched, and its event is what counts its spend (#1490, decision A).
        raise ValueError('analysis_block_invalid')
    if event['outcome'] != 'returned_unvalidated':
        # A provider failure: factual-only, the call counted from its event.
        if (block['outcome'], block['reason'], block['items'], block['dropped']) != ('none', 'analysis_unavailable', [], []):
            raise ValueError('analysis_block_invalid')
        if (event['outcome'] not in {'provider_exception_usage_known', 'provider_exception_usage_unknown'}
                or event.get('step') != 'analysis' or event['request_bytes'] != len(raw)):
            raise ValueError('analysis_block_invalid')
        return
    if (event.get('step') != 'analysis' or event['request_digest'] != sha256(raw).hexdigest()
            or event['request_bytes'] != len(raw)
            or event['prompt_digest'] != sha256(messages[0].content.encode()).hexdigest()
            or event['controls'] != controls.model_dump(mode='json')):
        raise ValueError('analysis_block_invalid')
    outcome = reply_outcome(event, view, raw_bytes=len(raw), model=model, identity=identity, framing=framing,
                            completion_cap=completion_cap, service_tier=service_tier, backend_policy=backend_policy,
                            facts=analysis_facts(record))
    if {k: block[k] for k in outcome} != outcome:
        raise ValueError('analysis_block_invalid')
