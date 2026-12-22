"""Per-model report profiles (#1176-#1178).

The values live in ``model_profiles.json`` beside this module, one current profile per model id: the pool budget,
writer cap and timeout, the other report values, the Library values (#1180), the report metadata a receipt records,
the tariff and per-call report cost ceiling its backend policy prices with, and the model's sourced capacity row with
its byte-bound counter. The request limit is derived from those values (#1227); an unknown-usage reservation is the
call's recorded bound within it (#1299).

Stock Mates keeps no older versions (#1178): a changed value is an edit of the one profile, pinned by a test so it
is deliberate. Receipts built before such an edit refuse wherever the value is recomputed and compared; receipts
from retired profile, parameter or policy versions are named retired. A value a reader needs that is absent
refuses (``profile_value``); nothing falls back to a default.
"""
from decimal import Decimal
from functools import cache
import json
import math
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA = 'stock-mates-model-profiles.v2'
PATH = Path(__file__).with_name('model_profiles.json')
# Report stage bounds that are not the writer request (#1227): the planner's request bytes and reply tokens, and
# the bound every other report stage is reserved at. A report profile's ceiling must afford both.
PLANNER_STAGE_INPUT_BYTES = 40960
PLANNER_STAGE_OUTPUT_TOKENS = 8192
OTHER_STAGE_INPUT_BYTES = 262144
OTHER_STAGE_OUTPUT_TOKENS = 16384


def _tier(tariff, prompt_tokens):
    return next(t for t in tariff['tiers'] if t['max_prompt_tokens'] is None or prompt_tokens <= t['max_prompt_tokens'])


def price_micro_usd(tariff, prompt_tokens, completion_tokens):
    """The upper bound for one call, rounded up: every prompt token at the tier's input rate, the highest input-side
    rate (the cache write). Reservations, ceilings and request limits price with it; the tier whose prompt bound
    holds prices the whole call."""
    tier = _tier(tariff, prompt_tokens)
    return (prompt_tokens * tier['input_micro_usd_per_million']
            + completion_tokens * tier['output_micro_usd_per_million'] + 999999) // 1000000


def settle_micro_usd(tariff, usage):
    """#1260: the recorded price of one call with known prompt and completion tokens, rounded up. Cache reads take
    the read rate. With a known write count, writes take the input (write) rate and the rest the uncached rate;
    without one, every non-read token takes the input rate. Counts that do not fit inside the prompt price at the
    upper bound. The tier is chosen by the whole prompt, reads and writes included."""
    prompt, completion = usage['prompt_tokens'], usage['completion_tokens']
    read, write = usage.get('cache_read_tokens', 0), usage.get('cache_write_tokens')
    if (any(type(v) is not int or v < 0 for v in (read, 0 if write is None else write))
            or read + (write or 0) > prompt):
        return price_micro_usd(tariff, prompt, completion)
    tier = _tier(tariff, prompt)
    if write is None:
        uncached, write = 0, prompt - read
    else:
        uncached = prompt - read - write
    return (uncached * tier['uncached_input_micro_usd_per_million'] + write * tier['input_micro_usd_per_million']
            + read * tier['cache_read_micro_usd_per_million']
            + completion * tier['output_micro_usd_per_million'] + 999999) // 1000000


class ProfileCapacity(BaseModel):
    """Exact sourced capacity metadata for the model's own route, not a routing default or an immutable snapshot."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    provider: str = Field(min_length=1)
    total_context: int = Field(gt=0)
    max_output: int = Field(gt=0)
    # GPT-6 and Haiku max_input are conservative derived ceilings: context minus the full published max output.
    max_input: int | None = Field(default=None, gt=0)
    metadata_identity: str = Field(min_length=1)
    source: str = Field(min_length=1)
    verified_on: str = Field(min_length=1)
    # An owner-approved declaration that UTF-8 bytes bound this route's tokens (not a guessed tokenizer mapping).
    # Haiku 5.5 (#1120 A1): real report and Library requests measured at most 0.423 tokens per byte, against 0.5.
    counter: Literal['utf8-byte-upper-bound.v1'] | None = None


class PlannerGroup(BaseModel):
    """The planner's values (#1292): its reduced inventory view in this model's tokens, its reply bound in bytes and
    one completion cap per stage."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    view_token_budget: int = Field(gt=0)
    # #1394 M7: the view's own tokens per byte, which converts the budget to bytes. The view is mostly hex IDs and
    # tokenizes more densely than the pool (Haiku research calls fit 0.481 for the view, 0.456-0.482 per request).
    view_tokens_per_byte: Decimal = Field(gt=0, le=1)
    reply_limit_bytes: int = Field(gt=0)
    completion_caps: dict[Literal['research', 'structure'], int]

    @model_validator(mode='after')
    def _caps(self):
        # The research call is reserved and priced at PLANNER_STAGE_OUTPUT_TOKENS, so its cap may not exceed it.
        if (set(self.completion_caps) != {'research', 'structure'} or min(self.completion_caps.values()) <= 0
                or self.completion_caps['research'] > PLANNER_STAGE_OUTPUT_TOKENS):
            raise ValueError('model_profile_planner_invalid')
        return self


class ModelProfile(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    id: str = Field(min_length=1)
    # The pool group (#1227): every report model carries all of it and its writer cap; other profiles carry none.
    # The whole-request input size above which the model's provider bills the call at a higher rate.
    price_step_input_tokens: int | None = Field(default=None, gt=0)
    # The evidence pool, in this model's tokens, converted to bytes at a measured ceiling.
    pool_token_budget: int | None = Field(default=None, gt=0)
    # #1269, #1292: the planner group (view budget, reply bound, completion cap per stage).
    planner: PlannerGroup | None = None
    tokens_per_byte_ceiling: Decimal | None = Field(default=None, gt=0, le=1)
    # The same bound for an answer request, which carries the question and earlier pairs besides the pool; only the
    # answer request limit reads it, so report requests do not move with it.
    answer_tokens_per_byte_ceiling: Decimal | None = Field(default=None, gt=0, le=1)
    # The largest measured non-pool part of a request (framing, plan, draft, diagnostics).
    request_overhead_tokens: int | None = Field(default=None, ge=0)
    # #1177: the writer and repair completion cap (adaptive thinking counts toward it) and the writer client's
    # timeout for one non-streaming call; a cap needs its timeout.
    writer_completion_cap: int | None = Field(default=None, gt=0)
    writer_timeout_seconds: int | None = Field(default=None, gt=0)
    # #1177 2b: tokens beyond the request bytes that a call reserves, and the report stages' effort defaults with
    # the efforts the client accepts.
    framing_tokens: int | None = Field(default=None, ge=0)
    stage_efforts: dict[str, str] | None = None
    allowed_efforts: tuple[str, ...] | None = None
    # #1178: the sourced capacity row; the report metadata every receipt records verbatim (rates as decimal
    # strings, kept as plain JSON); the backend tariff in micro-USD per million tokens (two price tiers by
    # prompt length, equal to the metadata rates times the long multipliers). #1227: the most one report LLM call may reserve at that tariff (owner-set); the request limit
    # is derived from it, and no call's recorded bound exceeds it (#1299).
    capacity: ProfileCapacity | None = None
    report_metadata: dict[str, Any] | None = None
    tariff: dict[str, Any] | None = None
    report_call_cost_ceiling_micro_usd: int | None = Field(default=None, gt=0)
    # #1179: a report model (one with framing) names the backend policy its receipts record, the service tier its
    # stages run at, and its stage efforts; its provider is capacity.provider, which picks the client
    # (llm/chat_providers.py). litellm_forwarded_efforts are the efforts LiteLLM must be told to pass through.
    backend_policy: str | None = Field(default=None, min_length=1)
    service_tier: str | None = Field(default=None, min_length=1)
    litellm_forwarded_efforts: tuple[str, ...] | None = None
    # #1260: the prompt-cache lifetime the provider adapter writes at a caching hint; None never caches. Anthropic
    # only (OpenAI caches automatically).
    prompt_cache_ttl: Literal['5m'] | None = None

    @model_validator(mode='after')
    def _consistent(self):
        pool = (self.price_step_input_tokens, self.pool_token_budget, self.tokens_per_byte_ceiling,
                self.request_overhead_tokens, self.planner, self.answer_tokens_per_byte_ceiling)
        report_model = self.framing_tokens is not None
        if (any(v is None for v in (*pool, self.writer_completion_cap)) if report_model
                else any(v is not None for v in pool)):
            raise ValueError('model_profile_pool_invalid')
        # A declared price step is the metadata's long-input threshold, and the pool plus overhead stays below it.
        if self.price_step_input_tokens is not None and (
                self.report_metadata is None
                or self.price_step_input_tokens != self.report_metadata.get('long_input_threshold')):
            raise ValueError('model_profile_price_step_invalid')
        if report_model and max(self.pool_token_budget, self.planner.view_token_budget) + self.request_overhead_tokens >= (
                self.price_step_input_tokens):
            raise ValueError('model_profile_over_price_step')
        if self.writer_completion_cap is not None and self.writer_timeout_seconds is None:
            raise ValueError('model_profile_writer_parameters_invalid')
        if (self.stage_efforts is None) != (self.allowed_efforts is None) or self.stage_efforts is not None and (
                set(self.stage_efforts) != {'planner', 'writer'}
                or not set(self.stage_efforts.values()) <= set(self.allowed_efforts)):
            raise ValueError('model_profile_efforts_invalid')
        if (self.planner is not None and self.writer_completion_cap is not None
                and max(self.planner.completion_caps.values()) > self.writer_completion_cap):
            raise ValueError('model_profile_planner_invalid')
        metadata = self.report_metadata
        if metadata is not None and self.capacity is not None and (
                metadata.get('context_tokens') != self.capacity.total_context
                or metadata.get('max_output_tokens') != self.capacity.max_output):
            raise ValueError('model_profile_capacity_invalid')
        report = (self.backend_policy, self.service_tier, self.stage_efforts, self.capacity, metadata, self.tariff)
        if (self.report_call_cost_ceiling_micro_usd is None) != (self.framing_tokens is None):
            raise ValueError('model_profile_request_limit_invalid')
        if self.framing_tokens is not None and any(v is None for v in report) or (
                self.framing_tokens is None and (self.backend_policy is not None or self.service_tier is not None)):
            raise ValueError('model_profile_report_invalid')
        if self.service_tier is not None and self.service_tier not in metadata.get('tiers', ()):
            raise ValueError('model_profile_report_invalid')
        if self.prompt_cache_ttl is not None and (self.capacity is None or self.capacity.provider != 'anthropic'):
            raise ValueError('model_profile_prompt_cache_invalid')
        if self.litellm_forwarded_efforts is not None and not set(self.litellm_forwarded_efforts) <= set(
                self.allowed_efforts or ()):
            raise ValueError('model_profile_efforts_invalid')
        # A tiered tariff steps at the same prompt length the metadata and the pool budget name.
        tiers = self.tariff.get('tiers') if self.tariff is not None else None
        if tiers is not None:
            first = tiers[0].get('max_prompt_tokens') if type(tiers) is list and tiers and type(tiers[0]) is dict else None
            if (metadata is None or first != metadata.get('long_input_threshold')
                    or self.price_step_input_tokens is not None and first != self.price_step_input_tokens):
                raise ValueError('model_profile_price_step_invalid')
        if report_model:
            if self.tariff != _metadata_tariff(metadata):
                raise ValueError('model_profile_tariff_invalid')
            # Bytes bound tokens only under the declared counter; the ceiling must afford an empty writer request
            # and the planner and other stage bounds.
            if (self.capacity.counter != 'utf8-byte-upper-bound.v1' or self.capacity.max_input is None
                    or self.request_limit_bytes < 0 or any(
                        price_micro_usd(self.tariff, size + self.framing_tokens, out)
                        > self.report_call_cost_ceiling_micro_usd
                        for size, out in ((PLANNER_STAGE_INPUT_BYTES, PLANNER_STAGE_OUTPUT_TOKENS),
                                          (OTHER_STAGE_INPUT_BYTES, OTHER_STAGE_OUTPUT_TOKENS)))):
                raise ValueError('model_profile_request_limit_invalid')
        return self

    @property
    def request_limit_bytes(self):
        """The largest writer request L (bytes, which bound tokens under the counter) with L + framing within the
        max input, L + framing + writer cap within the context, and that call's price within the cost ceiling;
        -1 when none fits. Price never falls as the prompt grows (tier multipliers are at least 1), so it bisects."""
        values = (self.framing_tokens, self.writer_completion_cap, self.report_call_cost_ceiling_micro_usd,
                  self.tariff, self.capacity and self.capacity.max_input)
        if any(v is None for v in values):
            raise ValueError('model_profile_value_missing')
        framing, cap, ceiling = self.framing_tokens, self.writer_completion_cap, self.report_call_cost_ceiling_micro_usd
        low, high = -1, min(self.capacity.max_input - framing, self.capacity.total_context - framing - cap)
        while low < high:
            middle = (low + high + 1) // 2
            if price_micro_usd(self.tariff, middle + framing, cap) <= ceiling:
                low = middle
            else:
                high = middle - 1
        return low

    @property
    def pool_byte_budget(self):
        if self.pool_token_budget is None:
            raise ValueError('model_profile_value_missing')
        return math.floor(Decimal(self.pool_token_budget) / self.tokens_per_byte_ceiling)

    @property
    def planner_view_bytes(self):
        if self.planner is None:
            raise ValueError('model_profile_value_missing')
        return math.floor(Decimal(self.planner.view_token_budget) / self.planner.view_tokens_per_byte)


def _metadata_tariff(metadata):
    """The two tiers a report tariff must equal: up to the long-input threshold at the cache-write (the upper-bound
    input), output, uncached-input and cache-read rates (#1260), above it at those rates times the long-input (input
    sides) and long-output multipliers (each at least 1)."""
    keys = ('cache_write_usd_per_million', 'output_usd_per_million', 'input_usd_per_million',
            'cache_read_usd_per_million')
    try:
        rates = [Decimal(metadata[k]) * 1000000 for k in keys]
        long_in, long_out = (Decimal(metadata[k]) for k in ('long_input_multiplier', 'long_output_multiplier'))
        if min(long_in, long_out) < 1 or not rates[3] <= rates[2] <= rates[0]:
            raise ValueError
        multipliers = (long_in, long_out, long_in, long_in)
        tiers = [(metadata['long_input_threshold'], rates),
                 (None, [rate * multiplier for rate, multiplier in zip(rates, multipliers)])]
        if any(v != v.to_integral_value() for _, values in tiers for v in values):
            raise ValueError
    except (KeyError, TypeError, ArithmeticError, ValueError):
        raise ValueError('model_profile_tariff_invalid') from None
    return {'tiers': [{'max_prompt_tokens': bound, 'input_micro_usd_per_million': int(values[0]),
                       'output_micro_usd_per_million': int(values[1]),
                       'uncached_input_micro_usd_per_million': int(values[2]),
                       'cache_read_micro_usd_per_million': int(values[3])} for bound, values in tiers]}


@cache
def _load():
    raw = json.loads(PATH.read_text(encoding='utf-8'))
    if type(raw) is not dict or set(raw) != {'schema', 'profiles'} or raw['schema'] != SCHEMA:
        raise ValueError('model_profiles_invalid')
    profiles = {}
    for entry in raw['profiles']:
        try:
            item = ModelProfile.model_validate(entry)
        except ValueError:
            raise ValueError('model_profiles_invalid') from None
        if item.id in profiles or item.backend_policy is not None and any(
                other.backend_policy == item.backend_policy for other in profiles.values()):
            raise ValueError('model_profiles_invalid')
        profiles[item.id] = item
    return profiles


def _profiles():
    return _load()


def profile(model):
    """The model's one current profile, or None when the model has none."""
    return _profiles().get(model) if type(model) is str else None


def profile_value(model, field):
    """A value from the model's profile (dicts as fresh copies); refuses when the model or the value is absent."""
    item = profile(model)
    value = getattr(item, field, None) if item is not None else None
    if value is None:
        raise ValueError('model_profile_value_missing')
    return json.loads(json.dumps(value)) if isinstance(value, dict) else value


def profile_for_policy(policy):
    """The report profile whose receipts record this backend policy name, or None."""
    if type(policy) is not str:
        return None
    return next((item for item in _profiles().values() if item.backend_policy == policy), None)
