"""Source-free dense profile, query identity, and accounting values. No NumPy."""
from __future__ import annotations

import hashlib
import json
import math
import struct
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class FrozenDenseModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DenseIndexEntryV1(FrozenDenseModel):
    chunk_id: str
    candidate_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    rendered_input_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def digest(domain: str, value: object) -> str:
    return hashlib.sha256(json.dumps(
        [domain, value], sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


class EmbeddingProfileV1(FrozenDenseModel):
    schema_version: Literal["embedding-profile.v1"] = "embedding-profile.v1"
    model: str
    dimensions: int = Field(gt=0, strict=True)
    document_renderer: Literal["context-newlines-body.v1"] = "context-newlines-body.v1"
    query_renderer: Literal["approved-objective.v1"] = "approved-objective.v1"
    normalization: Literal["l2-float32.v1"] = "l2-float32.v1"
    metric: Literal["cosine-fsum-float64.v1"] = "cosine-fsum-float64.v1"

    @property
    def profile_digest(self) -> str:
        return digest("embedding-profile.v1", self.model_dump(mode="json"))


class EmbeddingProfileV2(FrozenDenseModel):
    """A local llama.cpp profile (#1121). Weights, pooling, renderers and special tokens are its identity."""

    schema_version: Literal["embedding-profile.v2"] = "embedding-profile.v2"
    model: str = Field(min_length=1)
    runtime: Literal["llama.cpp-server.v1"] = "llama.cpp-server.v1"
    weights_format: Literal["gguf"] = "gguf"
    weights_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    quantization: str = Field(min_length=1)
    dimensions: int = Field(gt=0, strict=True)
    pooling: Literal["last-token.v1", "mean.v1"]
    # Qwen3's last-token pooling reads the end-of-text token the server appends; Voyage adds none.
    end_of_text: Literal["server-appended.v1", "none.v1"]
    # Tokens the server adds to every input beyond its text (preflight-checked).
    special_tokens: int = Field(ge=0, strict=True)
    input_normalization: Literal["none.v1", "nfc.v1"]
    # Renderer names from the catalog's renderer tables (#1181); a name it does not list refuses.
    document_renderer: str
    query_renderer: str
    normalization: Literal["l2-float32.v1"] = "l2-float32.v1"
    metric: Literal["cosine-fsum-float64.v1"] = "cosine-fsum-float64.v1"

    @field_validator("document_renderer")
    @classmethod
    def _document_renderer(cls, value):
        if value not in DOCUMENT_PREFIXES or value == "approved-objective.v1":
            raise ValueError("embedding_renderer_unknown")
        return value

    @field_validator("query_renderer")
    @classmethod
    def _query_renderer(cls, value):
        if value not in QUERY_PREFIXES or value == "approved-objective.v1":
            raise ValueError("embedding_renderer_unknown")
        return value

    @property
    def profile_digest(self) -> str:
        return digest("embedding-profile.v2", self.model_dump(mode="json"))


# The approved embedding models are data (#1181): llm/embedding_profiles.json, read once at import. Its renderer
# tables are the prefix each renderer name adds (a profile records only the name, so a changed prefix needs a new
# renderer name); everything model-specific is an entry there. Provenance of the two
# local models (#1121 decision C): Voyage-4-nano is the official MongoDB/voyage-4-nano-GGUF Q8_0 at revision
# 03547551689253732502486d62de4cd0970d6564 (Apache-2.0; needs llama.cpp b11729+); Qwen3-Embedding-4B is the official
# Qwen/Qwen3-Embedding-4B-GGUF Q8_0. Their sha256 values are the Hugging Face LFS metadata.
CATALOG_PATH = Path(__file__).resolve().parents[1] / "llm" / "embedding_profiles.json"
CATALOG_SCHEMA = "stock-mates-embedding-profiles.v1"
_RAW = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
_RENDERERS = _RAW.get("renderers") if type(_RAW) is dict else None
if (type(_RENDERERS) is not dict or set(_RENDERERS) != {"query", "document"}
        or any(type(v) is not dict or any(type(k) is not str or type(s) is not str for k, s in v.items())
               for v in _RENDERERS.values())):
    raise ValueError("embedding_profiles_invalid")
QUERY_PREFIXES = dict(_RENDERERS["query"])
DOCUMENT_PREFIXES = dict(_RENDERERS["document"])
# Bytes NFC may add to a bounded input before the wire bound refuses it.
NFC_GROWTH_BYTES = 256
# Leading components of a local profile's fingerprint pin (retrieval/local_fingerprints.py).
FINGERPRINT_COMPONENTS = 256


def _wire(profile, text: str) -> str:
    if getattr(profile, "input_normalization", "none.v1") == "nfc.v1":
        text = unicodedata.normalize("NFC", text)
    if len(text.encode("utf-8")) > wire_limit(profile):
        raise ValueError("embedding_input_invalid")
    return text


def wire_limit(profile) -> int:
    """UTF-8 bytes a profile may send for one input: the base bound, its prefix and NFC growth."""
    if profile.schema_version == "embedding-profile.v1":
        return MAX_INPUT_BYTES
    prefix = max(len(QUERY_PREFIXES[profile.query_renderer].encode()),
                 len(DOCUMENT_PREFIXES[profile.document_renderer].encode()))
    return MAX_INPUT_BYTES + prefix + (NFC_GROWTH_BYTES if profile.input_normalization == "nfc.v1" else 0)


def context_tokens(profile) -> int:
    """The smallest server context that holds any one input (tokens never exceed UTF-8 bytes)."""
    return wire_limit(profile) + profile.special_tokens


def input_token_ceiling(profile, text: str) -> int:
    """Most tokens a server may count for one rendered chunk: its wire bytes plus added tokens.

    Tokens never exceed UTF-8 bytes; for OpenAI this is the chunk's bytes, as before.
    """
    return len(wire_document(profile, text).encode("utf-8")) + getattr(profile, "special_tokens", 0)


# NFC at most triples a string's UTF-8 bytes (e.g. U+1D160, 4 bytes, becomes 12).
NFC_MAX_GROWTH = 3


def query_token_bound(profile, objective_bytes: int) -> int:
    """Most tokens one query of an objective of at most ``objective_bytes`` may count."""
    if profile.schema_version == "embedding-profile.v1":
        return objective_bytes
    growth = NFC_MAX_GROWTH if profile.input_normalization == "nfc.v1" else 1
    return (len(QUERY_PREFIXES[profile.query_renderer].encode()) + objective_bytes * growth
            + profile.special_tokens)


def render_query(profile, objective: str) -> str:
    """The exact text a profile embeds for a query; OpenAI embeds the objective unchanged."""
    validate_input(objective)
    return _wire(profile, QUERY_PREFIXES[profile.query_renderer] + objective)


def wire_document(profile, text: str) -> str:
    """The exact text a profile embeds for a rendered chunk; the base chunk keeps its bound."""
    validate_input(text)
    return _wire(profile, DOCUMENT_PREFIXES[profile.document_renderer] + text)


NORMALIZATION_TOLERANCE = 1e-5
MAX_INPUT_BYTES = 8191
DENSE_STRATEGY = "dense-objective-cosine-rrf60.v1"


def validate_input(text: str) -> str:
    if type(text) is not str or not text.strip() or len(text.encode("utf-8")) > MAX_INPUT_BYTES:
        raise ValueError("embedding_input_invalid")
    return text


def render_document(context: str, body: str) -> str:
    return validate_input(context + "\n\n" + body)


def vector_bytes(values: tuple[float, ...]) -> bytes:
    return struct.pack("<" + "f" * len(values), *values)


def normalized_vector(values, dimensions: int, *, normalize: bool = False) -> tuple[float, ...]:
    if len(values) != dimensions or any(
        type(v) not in (float, int) or not math.isfinite(v) for v in values
    ):
        raise ValueError("embedding_vector_invalid")
    norm = math.sqrt(math.fsum(float(v) * float(v) for v in values))
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("embedding_vector_invalid")
    try:
        raw = vector_bytes(tuple(float(v) / norm if normalize else float(v) for v in values))
        result = struct.unpack("<" + "f" * dimensions, raw)
    except (OverflowError, struct.error) as error:
        raise ValueError("embedding_vector_invalid") from error
    actual = math.sqrt(math.fsum(v * v for v in result))
    if not math.isfinite(actual) or abs(actual - 1) > NORMALIZATION_TOLERANCE:
        raise ValueError("embedding_vector_not_normalized")
    return result


class DenseQueryV1(FrozenDenseModel):
    request_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    binding_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    need_id: str = Field(min_length=1)
    objective: str
    profile: EmbeddingProfileV1

    @model_validator(mode="after")
    def _input(self):
        validate_input(self.objective)
        return self

    @property
    def query_digest(self) -> str:
        return digest("dense-query.v1", self.model_dump(mode="json"))


class DenseQueryV2(DenseQueryV1):
    """A query on a local profile (#1121); DenseQueryV1's schema and digests stay unchanged."""

    profile: EmbeddingProfileV2

    @property
    def query_digest(self) -> str:
        return digest("dense-query.v2", self.model_dump(mode="json"))


def dense_query(*, profile, **values):
    """The query model for a profile: V1 for OpenAI exactly as before, V2 for local."""
    if profile.schema_version == "embedding-profile.v1":
        return DenseQueryV1(profile=profile, **values)
    return DenseQueryV2(profile=profile, **values)


def load_dense_query(payload):
    profile = payload.get("profile") if isinstance(payload, dict) else None
    if isinstance(profile, dict) and profile.get("schema_version") == "embedding-profile.v2":
        return DenseQueryV2.model_validate(payload)
    return DenseQueryV1.model_validate(payload)


class BoundQueryVectorV1(FrozenDenseModel):
    query_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    values: tuple[float, ...]
    vector_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    def verify(self, query: DenseQueryV1) -> None:
        if normalized_vector(self.values, query.profile.dimensions) != self.values:
            raise ValueError("query_vector_not_float32")
        if (self.query_digest != query.query_digest
            or self.profile_digest != query.profile.profile_digest
            or self.vector_digest != hashlib.sha256(vector_bytes(self.values)).hexdigest()):
            raise ValueError("query_vector_identity_mismatch")


class EmbeddingPricingV1(FrozenDenseModel):
    schema_version: Literal["embedding-pricing.v1"] = "embedding-pricing.v1"
    model: str
    observed_on: str
    source: str
    currency: Literal["USD"] = "USD"
    micro_usd_per_million_tokens: int = Field(ge=0)


class _CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class _CatalogPricing(_CatalogModel):
    observed_on: str = Field(min_length=1)
    source: str = Field(min_length=1)
    micro_usd_per_million_tokens: int = Field(ge=0)


class _CatalogLocal(_CatalogModel):
    model_file: str = Field(min_length=1)
    runtime: Literal["llama.cpp-server-http.v1"]
    # The piece the server must append for last-token pooling; null when the profile appends none.
    end_of_text_piece: str | None = Field(min_length=1)
    sanity_margin_floor: float = Field(gt=0, lt=1)
    fingerprint: list[float]


class _CatalogPolicy(_CatalogModel):
    name: str = Field(min_length=1)
    unknown_usage_reservation_micro_usd: int = Field(ge=0)


class _CatalogEntry(_CatalogModel):
    id: str = Field(pattern=r"^(openai|local)/[^/\s]+$")
    profile: dict[str, Any]
    pricing: _CatalogPricing
    effort: str = Field(min_length=1)
    service_tier: str = Field(min_length=1)
    max_batch_inputs: int = Field(gt=0)
    local: _CatalogLocal | None = None
    receipt_policy: _CatalogPolicy
    # Recorded verbatim in every receipt's model metadata; cross-checked below, never derived.
    receipt_metadata: dict[str, Any]


@dataclass(frozen=True)
class EmbeddingModel:
    """One approved embedding model, selected by STOCK_MATES_EMBEDDING_MODEL=<provider>/<model_name> (#1123).

    Built from its catalog entry (#1181). The profile and pricing keep the model's recorded identity (receipts and
    indexes record ``pricing.model``, never the selection id); ``policy`` is the receipt embedding policy (name,
    provider, model, runtime, tariff, unknown-usage reservation) and ``metadata`` the receipt's recorded model
    metadata; a local model also has its default GGUF path under the external artifacts root, its end-of-text
    piece, fingerprint pin and sanity margin floor.
    """
    provider: Literal["openai", "local"]
    model_name: str
    profile: EmbeddingProfileV1 | EmbeddingProfileV2
    pricing: EmbeddingPricingV1
    policy_name: str
    policy: dict
    metadata: dict
    max_batch_inputs: int
    effort: str
    service_tier: str
    model_file: str | None = None
    end_of_text_piece: str | None = None
    fingerprint: tuple[float, ...] | None = None
    sanity_margin_floor: float | None = None


def _catalog_entry(raw):
    item = _CatalogEntry.model_validate(raw)
    provider, _, name = item.id.partition("/")
    local = item.local
    profile_type = EmbeddingProfileV2 if provider == "local" else EmbeddingProfileV1
    if item.profile.get("schema_version") != profile_type.model_fields["schema_version"].default or (
            (local is None) != (provider == "openai")):
        raise ValueError("embedding_profiles_invalid")
    profile = profile_type.model_validate(item.profile)
    pricing = EmbeddingPricingV1(model=profile.model, **item.pricing.model_dump())
    metadata = item.receipt_metadata
    rate = metadata.get("input_usd_per_million")
    if (type(rate) is not str or Decimal(rate) * 1_000_000 != pricing.micro_usd_per_million_tokens
            or metadata.get("dimensions") != profile.dimensions or metadata.get("max_input_bytes") != MAX_INPUT_BYTES
            or any(type(metadata.get(key)) is not list or not all(type(v) is str for v in metadata[key])
                   for key in ("efforts", "tiers"))
            or ("provider" in metadata) != (provider == "local")
            or metadata.get("provider", "local") != "local"
            or pricing.micro_usd_per_million_tokens == 0 and provider != "local"
            or item.effort not in metadata.get("efforts", ()) or item.service_tier not in metadata.get("tiers", ())):
        raise ValueError("embedding_profiles_invalid")
    policy = {"provider": provider, "model": profile.model}
    if local is not None:
        if (len(local.fingerprint) != FINGERPRINT_COMPONENTS or not all(map(math.isfinite, local.fingerprint))
                or (local.end_of_text_piece is not None) != (profile.end_of_text == "server-appended.v1")):
            raise ValueError("embedding_profiles_invalid")
        policy["runtime"] = local.runtime
    policy.update(micro_usd_per_million_tokens=pricing.micro_usd_per_million_tokens,
                  unknown_usage_reservation_micro_usd=item.receipt_policy.unknown_usage_reservation_micro_usd)
    return item.id, EmbeddingModel(
        provider=provider, model_name=name, profile=profile, pricing=pricing, policy_name=item.receipt_policy.name,
        policy=policy, metadata=json.loads(json.dumps(metadata)), max_batch_inputs=item.max_batch_inputs,
        effort=item.effort, service_tier=item.service_tier,
        **({} if local is None else dict(model_file=local.model_file, end_of_text_piece=local.end_of_text_piece,
                                         fingerprint=tuple(local.fingerprint), sanity_margin_floor=local.sanity_margin_floor)))


def _load_catalog(raw):
    if type(raw) is not dict or set(raw) != {"schema", "renderers", "models"} or raw["schema"] != CATALOG_SCHEMA:
        raise ValueError("embedding_profiles_invalid")
    try:
        entries = dict(_catalog_entry(entry) for entry in raw["models"])
    except (TypeError, ValueError, InvalidOperation):
        raise ValueError("embedding_profiles_invalid") from None
    values = list(entries.values())
    if (len(entries) != len(raw["models"])
            or any(len({key(e) for e in values}) != len(values) for key in (
                lambda e: e.profile.model, lambda e: e.profile.profile_digest, lambda e: e.policy_name))):
        raise ValueError("embedding_profiles_invalid")
    return entries


EMBEDDING_MODELS = _load_catalog(_RAW)
# The OpenAI-hosted profiles (#1230): the adapter, the dense index and the LanceDB v1 manifest accept any of them.
OPENAI_PROFILES = tuple(entry.profile for entry in EMBEDDING_MODELS.values() if entry.provider == "openai")
LOCAL_PROFILES = tuple(entry.profile for entry in EMBEDDING_MODELS.values() if entry.provider == "local")
LOCAL_PRICINGS = {entry.profile.model: entry.pricing for entry in EMBEDDING_MODELS.values() if entry.provider == "local"}
# Every approved (profile, pricing) pair. No fallback between them.
EMBEDDINGS = tuple((entry.profile, entry.pricing) for entry in EMBEDDING_MODELS.values())


def catalog_entry(profile):
    """The approved catalog entry of a profile; anything else fails closed."""
    entry = next((e for e in EMBEDDING_MODELS.values() if e.profile == profile), None)
    if entry is None:
        raise ValueError("embedding_profile_unsupported")
    return entry


def max_batch_inputs(profile) -> int:
    """Inputs one embedding request of this profile may carry."""
    return catalog_entry(profile).max_batch_inputs


def model_id(profile) -> str:
    """The `<provider>/<id>` a profile is selected by (STOCK_MATES_EMBEDDING_MODEL)."""
    return next(key for key, entry in EMBEDDING_MODELS.items() if entry is catalog_entry(profile))


def settings_embedding(settings):
    """The profile and pricing the settings select (#1121, #1123); refuses a missing or unknown model."""
    from stock_mates.config import embedding_model_selection
    entry = embedding_model_selection(settings)
    return entry.profile, entry.pricing


def model_file(profile):
    """A local profile's default GGUF path under the external artifacts root, else None."""
    return next((entry.model_file for entry in EMBEDDING_MODELS.values() if entry.profile == profile), None)


class EmbeddingModelMismatch(ValueError):
    """A search index or report configuration on another embedding model than the one selected (#1181).

    ``str()`` is the stable code callers record; ``message`` names both models for the person who must rebuild.
    An index is never queried with another model and nothing migrates between models.
    """

    def __init__(self, code, *, built, selected, subject="search index"):
        super().__init__(code)
        self.code = code
        built, selected = _model_label(built), _model_label(selected)
        self.message = (f"search index built with {built}; selected {selected}; rebuild the index (Generate Report "
                        "prepares one for the selected model)" if subject == "search index" else
                        f"{subject} names embedding model {built}; selected {selected}; use the selected model")


def _model_label(value):
    """The `<provider>/<id>` of an approved profile or recorded model string, else the recorded string itself."""
    try:
        return model_id(value if hasattr(value, "schema_version") else profile_for_model(value))
    except ValueError:
        return f"{getattr(value, 'model', value)} (not an approved embedding model)"


def refuse_model_mismatch(code, *, built, selected, subject="search index", log=None):
    """Raise EmbeddingModelMismatch, logging its message first when a logger is given."""
    error = EmbeddingModelMismatch(code, built=built, selected=selected, subject=subject)
    if log is not None:
        log.warning("%s", error.message)
    raise error


def end_of_text_piece(profile):
    """The piece the server must append to every input of this profile, else None."""
    return catalog_entry(profile).end_of_text_piece


def profile_for_pricing(pricing):
    """The approved profile an approved pricing embeds with; anything else fails closed."""
    for profile, approved in EMBEDDINGS:
        if (pricing.model, pricing.source) == (approved.model, approved.source):
            return profile
    raise ValueError("dense_operation_spec_invalid")


def profile_for_model(model):
    for profile, pricing in EMBEDDINGS:
        if pricing.model == model:
            return profile
    raise ValueError("embedding_profile_unsupported")


class EmbeddingCallAccountingV1(FrozenDenseModel):
    call_kind: Literal["embedding"] = "embedding"
    operation_id: str
    query_digests: tuple[str, ...]
    profile_digest: str
    call_count: Literal[1] = 1
    provider_attempt_count: int = Field(ge=0)
    retry_count: Literal[0] = 0
    input_tokens: int | None = Field(default=None, ge=0, strict=True)
    outcome: Literal["succeeded", "failed"]
    code: str
    pricing: EmbeddingPricingV1

    @property
    def cost_micro_usd(self) -> Fraction | None:
        if self.input_tokens is None:
            return None
        return Fraction(self.input_tokens * self.pricing.micro_usd_per_million_tokens, 1_000_000)


def embedding_totals(records: tuple[EmbeddingCallAccountingV1, ...]) -> dict:
    if len({r.operation_id for r in records}) != len(records):
        raise ValueError("duplicate_embedding_accounting")
    known = all(r.input_tokens is not None for r in records)
    cost = sum((r.cost_micro_usd for r in records), Fraction()) if known else None
    return {
        "calls": sum(r.call_count for r in records),
        "attempts": sum(r.provider_attempt_count for r in records),
        "input_tokens": sum(r.input_tokens for r in records) if known else None,
        "cost_numerator": cost.numerator if cost is not None else None,
        "cost_denominator": cost.denominator if cost is not None else None,
    }


class DenseUnavailable(ValueError):
    def __init__(self, code: str, *, coverage_available: int | None = None):
        super().__init__(code)
        self.code = code
        self.coverage_available = coverage_available


def fuse_dense_rankings(rankings: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
    if len(rankings) == 1:
        return rankings[0][:10]
    scores: dict[str, Fraction] = {}
    for ranking in rankings:
        if len(ranking) != len(set(ranking)):
            raise ValueError("duplicate_dense_ranking")
        for rank, chunk_id in enumerate(ranking, 1):
            scores[chunk_id] = scores.get(chunk_id, Fraction()) + Fraction(1, 60 + rank)
    return tuple(sorted(scores, key=lambda key: (-scores[key], key))[:10])
