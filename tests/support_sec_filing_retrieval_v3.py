"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from enum import StrEnum
from pydantic import field_validator
from pydantic import model_validator
from stock_mates.retrieval.document_retrieval import DocumentRetrievalQuery
from stock_mates.retrieval.document_retrieval_v3 import DocumentEvidencePackageV3
from stock_mates.retrieval.document_retrieval_v3 import verify_document_evidence_package_v3
from stock_mates.retrieval.sec_filing_extraction import TypedAvailability
from stock_mates.retrieval.sec_filing_extraction import TypedSectionOutcomeV1
from typing import Literal
import hashlib
import json
import re
from stock_mates.retrieval.sec_filing_retrieval_v3 import BoundQuoteableSpanV1
from stock_mates.retrieval.sec_filing_retrieval_v3 import SecFilingRetrievalScopeV3
from stock_mates.retrieval.sec_filing_retrieval_v3 import SelectedEvidenceRoute
from stock_mates.retrieval.sec_filing_retrieval_v3 import TypedSectionSelectorV3
from stock_mates.retrieval.sec_filing_retrieval_v3 import V3TypedRouteBindingV1
from stock_mates.retrieval.sec_filing_retrieval_v3 import _FrozenModel


class SecFilingRetrievalMode(StrEnum):
    VERIFIED_ONLY = "verified_only"
    GENERIC_ONLY = "generic_only"
    VERIFIED_THEN_GENERIC = "verified_then_generic"


class SecFilingRetrievalQueryV3(_FrozenModel):
    schema_version: Literal["sec-filing-retrieval-query.v3"] = (
        "sec-filing-retrieval-query.v3"
    )
    snapshot_id: str
    acceptance_at_lte: str
    mode: SecFilingRetrievalMode = SecFilingRetrievalMode.VERIFIED_THEN_GENERIC
    selector: TypedSectionSelectorV3 | None = None
    query: DocumentRetrievalQuery

    @field_validator("snapshot_id")
    @classmethod
    def _snapshot_id(cls, value: str) -> str:
        if not _DIGEST_RE.fullmatch(value):
            raise ValueError("snapshot_id must be a canonical digest")
        return value

    @model_validator(mode="after")
    def _route_shape(self) -> "SecFilingRetrievalQueryV3":
        if self.mode is SecFilingRetrievalMode.GENERIC_ONLY:
            if self.selector is not None:
                raise ValueError("generic_only must not include a typed selector")
        elif self.selector is None:
            raise ValueError("verified routes require a typed selector")
        return self


class SecFilingRoutingResultV3(_FrozenModel):
    schema_version: Literal["sec-filing-routing-result.v3"] = (
        "sec-filing-routing-result.v3"
    )
    query: SecFilingRetrievalQueryV3
    scope: SecFilingRetrievalScopeV3
    selected_route: SelectedEvidenceRoute
    typed_outcome: TypedSectionOutcomeV1 | None
    fallback_reason: TypedAvailability | None
    package: DocumentEvidencePackageV3
    typed_binding: V3TypedRouteBindingV1 | None
    routing_digest: str


_DIGEST_RE = re.compile(r"[0-9a-f]{64}")


def _digest(domain: str, value: object) -> str:
    payload = json.dumps(
        {"domain": domain, "value": value},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_sec_filing_routing_result_v3(
    *,
    query: SecFilingRetrievalQueryV3,
    scope: SecFilingRetrievalScopeV3,
    typed_outcome: TypedSectionOutcomeV1 | None,
    fallback_reason: TypedAvailability | None,
    package: DocumentEvidencePackageV3,
    typed_binding: V3TypedRouteBindingV1 | None,
) -> SecFilingRoutingResultV3:
    selected, expected_reason = select_sec_filing_route(query.mode, typed_outcome)
    if fallback_reason is not expected_reason:
        raise ValueError("V3 filing fallback reason mismatch")
    values = {
        "schema_version": "sec-filing-routing-result.v3",
        "query": query.model_dump(mode="json"),
        "scope": scope.model_dump(mode="json"),
        "selected_route": selected.value,
        "typed_outcome": typed_outcome.model_dump(mode="json") if typed_outcome else None,
        "fallback_reason": fallback_reason.value if fallback_reason else None,
        "package": package.model_dump(mode="json"),
        "typed_binding": typed_binding.model_dump(mode="json") if typed_binding else None,
    }
    result = SecFilingRoutingResultV3(
        **values,
        routing_digest=_digest("sec-filing-routing-result.v3", values),
    )
    verify_sec_filing_routing_result_v3(result)
    return result


def select_sec_filing_route(
    mode: SecFilingRetrievalMode,
    outcome: TypedSectionOutcomeV1 | None,
) -> tuple[SelectedEvidenceRoute, TypedAvailability | None]:
    if mode is SecFilingRetrievalMode.GENERIC_ONLY:
        if outcome is not None:
            raise ValueError("generic route must not include a typed outcome")
        return SelectedEvidenceRoute.GENERIC, None
    if outcome is None:
        raise ValueError("verified route requires a typed outcome")
    if (
        mode is SecFilingRetrievalMode.VERIFIED_ONLY
        or outcome.availability is TypedAvailability.EXTRACTED
    ):
        return SelectedEvidenceRoute.VERIFIED, None
    if outcome.availability in {
        TypedAvailability.MISSING,
        TypedAvailability.AMBIGUOUS,
        TypedAvailability.MALFORMED,
        TypedAvailability.UNSUPPORTED,
    }:
        return SelectedEvidenceRoute.GENERIC, outcome.availability
    raise ValueError("typed outcome has an invalid availability")


def verify_sec_filing_routing_result_v3(result: SecFilingRoutingResultV3) -> None:
    verify_document_evidence_package_v3(result.package)
    selected, reason = select_sec_filing_route(result.query.mode, result.typed_outcome)
    if (
        selected is not result.selected_route
        or reason is not result.fallback_reason
        or result.package.query != result.query.query
        or result.package.build_id != result.scope.build_id
        or result.package.build_digest != result.scope.build_digest
        or any(
            item.snapshot_id != result.scope.snapshot_id
            or item.snapshot_digest != result.scope.snapshot_digest
            or item.citation.document_id != result.scope.document_id
            or item.citation.structural_document_digest
            != result.scope.structural_document_digest
            for item in result.package.evidence
        )
    ):
        raise ValueError("V3 filing routing integrity failed")
    if selected is SelectedEvidenceRoute.VERIFIED:
        binding = result.typed_binding
        if (
            binding is None
            or result.query.selector is None
            or binding.build_id != result.scope.build_id
            or binding.snapshot_id != result.scope.snapshot_id
            or binding.selector != result.query.selector
            or result.typed_outcome is None
            or binding.typed_section_digest != result.typed_outcome.section_digest
        ):
            raise ValueError("V3 typed route binding mismatch")
        expected = {
            BoundQuoteableSpanV1(
                chunk_id=item.chunk_id,
                block_id=span.block_id,
                source_start_utf8=span.source_start_utf8,
                source_end_utf8=span.source_end_utf8,
                body_start_utf8=span.body_start_utf8,
                body_end_utf8=span.body_end_utf8,
            )
            for item in result.package.evidence
            for span in item.body_source_spans
        }
        if not expected.issubset(set(binding.quoteable_spans)):
            raise ValueError("V3 verified route has unbound quoteable content")
    elif result.typed_binding is not None:
        raise ValueError("generic V3 route must not carry a typed binding")
    values = result.model_dump(mode="json", exclude={"routing_digest"})
    if result.routing_digest != _digest("sec-filing-routing-result.v3", values):
        raise ValueError("V3 filing routing digest mismatch")
