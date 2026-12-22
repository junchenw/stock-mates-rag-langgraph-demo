from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stock_mates.research.canonical import (
    canonical_json_digest_v1,
    parse_canonical_utc_timestamp_v1,
)


_QUESTION_MAX_BYTES = 1024
_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.-]{0,15}$")
_CIK_RE = re.compile(r"^[0-9]{10}$")
_QUESTION_ROUTING_INPUT_DIGEST_DOMAIN = b"stock-mates:question-routing-input:v1"


class ResearchQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["research-question.v1"] = "research-question.v1"
    symbol: str
    question: str

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not _SYMBOL_RE.fullmatch(normalized):
            raise ValueError("symbol must be a bounded ticker symbol")
        return normalized

    @field_validator("question")
    @classmethod
    def _normalize_question(cls, value: str) -> str:
        normalized = unicodedata.normalize("NFC", value).strip()
        encoded = normalized.encode("utf-8")
        if not normalized or len(encoded) > _QUESTION_MAX_BYTES:
            raise ValueError("question must be between 1 and 1024 UTF-8 bytes")
        return normalized


def _question_routing_input_digest(*, symbol: str, question: str) -> str:
    value = {
        "schema_version": "research-question.v1",
        "symbol": symbol,
        "question": question,
    }
    return hashlib.sha256(
        _QUESTION_ROUTING_INPUT_DIGEST_DOMAIN
        + b"\0"
        + json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


class QuestionRoutingInputV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["question-routing-input.v1"] = (
        "question-routing-input.v1"
    )
    symbol: str
    question: str
    normalized_question: str
    question_digest: str

    @model_validator(mode="after")
    def _validate_consistency(self) -> "QuestionRoutingInputV1":
        validated = ResearchQuestion(symbol=self.symbol, question=self.question)
        if validated.symbol != self.symbol or validated.question != self.question:
            raise ValueError("routing input must preserve a normalized research question")
        if self.normalized_question != self.question.casefold():
            raise ValueError("normalized_question does not match the pinned policy")
        if self.question_digest != _question_routing_input_digest(
            symbol=self.symbol,
            question=self.question,
        ):
            raise ValueError("question_digest mismatch")
        return self


def build_question_routing_input(
    question: ResearchQuestion,
) -> QuestionRoutingInputV1:
    return QuestionRoutingInputV1(
        symbol=question.symbol,
        question=question.question,
        normalized_question=question.question.casefold(),
        question_digest=_question_routing_input_digest(
            symbol=question.symbol,
            question=question.question,
        ),
    )


class _NarrativeFrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _require_bounded_text(value: str, *, maximum_bytes: int = 512) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError("value must be non-empty and have no surrounding whitespace")
    if len(value.encode("utf-8")) > maximum_bytes:
        raise ValueError("value exceeds its UTF-8 byte limit")
    return value


def _require_bounded_tuple(
    value: tuple[str, ...], *, maximum_items: int = 16, maximum_bytes: int = 256
) -> tuple[str, ...]:
    if len(value) > maximum_items:
        raise ValueError("too many values")
    for item in value:
        _require_bounded_text(item, maximum_bytes=maximum_bytes)
    if len(set(value)) != len(value):
        raise ValueError("values must be unique")
    return value


class NarrativeRequestContext(_NarrativeFrozenModel):
    schema_version: Literal["narrative-request-context.v1"] = (
        "narrative-request-context.v1"
    )
    request_id: str
    symbol: str
    question: str
    requested_at: str
    context_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("request_id")
    @classmethod
    def _request_id(cls, value: str) -> str:
        return _require_bounded_text(value, maximum_bytes=128)

    @field_validator("symbol")
    @classmethod
    def _symbol(cls, value: str) -> str:
        if _SYMBOL_RE.fullmatch(value) is None:
            raise ValueError("symbol must be canonical")
        return value

    @field_validator("question")
    @classmethod
    def _question(cls, value: str) -> str:
        return _require_bounded_text(value, maximum_bytes=_QUESTION_MAX_BYTES)

    @field_validator("requested_at")
    @classmethod
    def _timestamp(cls, value: str) -> str:
        parse_canonical_utc_timestamp_v1(value)
        return value

    @model_validator(mode="after")
    def _digest(self) -> "NarrativeRequestContext":
        if self.context_digest != _contract_digest("narrative-request-context.v1", self, "context_digest"):
            raise ValueError("request context digest mismatch")
        return self


class PolicyApprovedKnowledgeScope(_NarrativeFrozenModel):
    schema_version: Literal["policy-approved-knowledge-scope.v1"] = (
        "policy-approved-knowledge-scope.v1"
    )
    policy_decision: QuestionPolicyDecisionV1
    subject_type: Literal["cik"] = "cik"
    subject_id: str
    source_ids: tuple[str, ...]
    allowed_filing_forms: tuple[str, ...]
    period_expressions: tuple[str, ...] = ()
    cutoff_at: str
    allowed_answer_form: str
    source_policy_id: str
    source_policy_review_version: str
    source_policy_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("subject_id")
    @classmethod
    def _subject_id(cls, value: str) -> str:
        if _CIK_RE.fullmatch(value) is None:
            raise ValueError("subject_id must be a zero-padded 10-digit CIK")
        return value

    @field_validator("source_ids", "allowed_filing_forms", "period_expressions")
    @classmethod
    def _scope_values(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _require_bounded_tuple(value)

    @field_validator("allowed_answer_form", "source_policy_id", "source_policy_review_version")
    @classmethod
    def _scope_text(cls, value: str) -> str:
        return _require_bounded_text(value, maximum_bytes=128)

    @field_validator("cutoff_at")
    @classmethod
    def _cutoff(cls, value: str) -> str:
        parse_canonical_utc_timestamp_v1(value)
        return value

    @model_validator(mode="after")
    def _shape_and_digest(self) -> "PolicyApprovedKnowledgeScope":
        _require_ready_narrative_policy(self.policy_decision)
        if not self.source_ids or not self.allowed_filing_forms:
            raise ValueError("approved scope requires sources and filing forms")
        if self.scope_digest != _contract_digest("policy-approved-knowledge-scope.v1", self, "scope_digest"):
            raise ValueError("approved scope digest mismatch")
        return self


class PolicyApprovedKnowledgeScopeV2(_NarrativeFrozenModel):
    schema_version: Literal["policy-approved-knowledge-scope.v2"] = (
        "policy-approved-knowledge-scope.v2"
    )
    question_understanding_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    policy_decision: QuestionPolicyDecisionV1
    subject_type: Literal["cik"] = "cik"
    subject_id: str
    source_ids: tuple[str, ...]
    allowed_filing_forms: tuple[str, ...]
    period_expressions: tuple[str, ...] = ()
    cutoff_at: str
    allowed_answer_form: str
    source_policy_id: str
    source_policy_review_version: str
    source_policy_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("subject_id")
    @classmethod
    def _subject_id(cls, value: str) -> str:
        if _CIK_RE.fullmatch(value) is None:
            raise ValueError("subject_id must be a zero-padded 10-digit CIK")
        return value

    @field_validator("source_ids", "allowed_filing_forms", "period_expressions")
    @classmethod
    def _scope_values(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _require_bounded_tuple(value)

    @field_validator(
        "allowed_answer_form", "source_policy_id", "source_policy_review_version"
    )
    @classmethod
    def _scope_text(cls, value: str) -> str:
        return _require_bounded_text(value, maximum_bytes=128)

    @field_validator("cutoff_at")
    @classmethod
    def _cutoff(cls, value: str) -> str:
        parse_canonical_utc_timestamp_v1(value)
        return value

    @model_validator(mode="after")
    def _shape_and_digest(self) -> "PolicyApprovedKnowledgeScopeV2":
        _require_ready_narrative_policy(self.policy_decision)
        if (
            self.policy_decision.reason_code
            is not QuestionRouteReasonCodeV1.SEC_NARRATIVE_RESEARCH_FALLBACK
        ):
            raise ValueError("policy decision is not ready SEC narrative research")
        if not self.source_ids or not self.allowed_filing_forms:
            raise ValueError("approved scope requires sources and filing forms")
        if self.scope_digest != _contract_digest(
            "policy-approved-knowledge-scope.v2", self, "scope_digest"
        ):
            raise ValueError("approved scope digest mismatch")
        return self


def _contract_digest(domain: str, value: BaseModel, digest_field: str) -> str:
    payload = value.model_dump(mode="json", exclude={digest_field})
    return canonical_json_digest_v1(domain, payload)


def build_narrative_request_context(**values: object) -> NarrativeRequestContext:
    payload = {"schema_version": "narrative-request-context.v1", **values}
    digest = canonical_json_digest_v1(
        "narrative-request-context.v1", _canonical_contract_value(payload)
    )
    return NarrativeRequestContext(**payload, context_digest=digest)


def build_policy_approved_knowledge_scope(
    **values: object,
) -> PolicyApprovedKnowledgeScope:
    payload = {
        "schema_version": "policy-approved-knowledge-scope.v1",
        "subject_type": "cik",
        "period_expressions": (),
        **values,
    }
    digest = canonical_json_digest_v1(
        "policy-approved-knowledge-scope.v1", _canonical_contract_value(payload)
    )
    return PolicyApprovedKnowledgeScope(**payload, scope_digest=digest)


def _canonical_contract_value(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if type(value) is tuple:
        return [_canonical_contract_value(item) for item in value]
    if type(value) is list:
        return [_canonical_contract_value(item) for item in value]
    if type(value) is dict:
        return {key: _canonical_contract_value(item) for key, item in value.items()}
    return value


def _require_ready_narrative_policy(decision: QuestionPolicyDecisionV1) -> None:
    if (
        decision.disposition is not QuestionRouteDispositionV1.READY
        or decision.capabilities != (QuestionCapabilityV1.SEC_NARRATIVE_RESEARCH,)
    ):
        raise ValueError("policy decision is not ready SEC narrative research")


# Imported only after the established V3/V4 contracts and digest functions are
# initialized.  The policy package retains compatibility imports that refer back
# to this module, so importing it at module start would create a cycle.
from stock_mates.research.policy.contracts import (
    QuestionCapabilityV1,
    QuestionPolicyDecisionV1,
    QuestionRouteDispositionV1,
    QuestionRouteReasonCodeV1,
)

PolicyApprovedKnowledgeScope.model_rebuild()
PolicyApprovedKnowledgeScopeV2.model_rebuild()
