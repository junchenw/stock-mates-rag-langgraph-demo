from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from stock_mates.data.schemas import CompanyIdentity
from stock_mates.research.contracts import QuestionRoutingInputV1
from stock_mates.research.whole_filing_characterization import WholeFilingWorkloadV1
from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_index_v3 import (
    DocumentChunkV3,
    DocumentIndexBuildV3,
    verify_document_chunk_v3,
    verify_document_chunks_v3,
    verify_document_index_build_v3,
)
from stock_mates.retrieval.documents import (
    DocumentSnapshot,
    DocumentSourcePolicySnapshot,
    verify_document_snapshot,
)
from stock_mates.retrieval.sec_primary_filing import (
    SecPrimaryFilingMetadataV2,
    verify_sec_primary_filing_metadata,
    verify_sec_primary_filing_snapshot_binding,
)
from stock_mates.retrieval.sec_structural_extraction import (
    SecStructuralDocumentV1,
    verify_sec_structural_document,
)


class VerifiedFilingSelectorV4(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    cik: str
    form: Literal["10-K", "10-Q"]
    accession: str
    snapshot_id: str
    snapshot_digest: str
    acceptance_time: str
    build_id: str
    build_digest: str

    @model_validator(mode="after")
    def _verify_digests(self):
        if not re.fullmatch(r"[0-9a-f]{64}", self.snapshot_digest) or not re.fullmatch(
            r"[0-9a-f]{64}", self.build_digest
        ):
            raise ValueError("invalid filing selector digest")
        return self


_INVENTORY_DOMAIN = b"stock-mates:whole-filing-coverage-inventory:v1\0"
_INVENTORY_V5_DOMAIN = b"stock-mates:whole-filing-coverage-inventory:v5\0"
_INVENTORY_V6_DOMAIN = b"stock-mates:whole-filing-coverage-inventory:v6\0"
_INVENTORY_V7_DOMAIN = b"stock-mates:whole-filing-coverage-inventory:v7\0"
_ASSEMBLED_SELECTION_DOMAIN = (
    b"stock-mates:assembled-research-engine-whole-filing-selection:v1\0"
)
_ASSEMBLED_SELECTION_V2_DOMAIN = (
    b"stock-mates:assembled-research-engine-whole-filing-selection:v2\0"
)
_UPSTREAM_BOUNDS_DOMAIN = b"stock-mates:whole-filing-coverage-upstream-bounds:v1\0"
_POLICY_SPEC_V2_DOMAIN = b"stock-mates:whole-filing-coverage-policy-spec:v2\0"
_CALIBRATION_RESULT_V2_DOMAIN = (
    b"stock-mates:whole-filing-coverage-calibration-result:v2\0"
)
_PROVIDER_SCHEMA_BOUNDS_DOMAIN = (
    b"stock-mates:whole-filing-summary-provider-schema-bounds:v1\0"
)
ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V1 = (
    "assembled-research-engine-whole-filing-selector.v1"
)
ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V2 = (
    "assembled-research-engine-whole-filing-selector.v2"
)


class WholeFilingCoverageCode(StrEnum):
    REQUEST_INVALID = "request_invalid"
    ISSUER_IDENTITY_INVALID = "issuer_identity_invalid"
    BUILD_INTEGRITY_FAILED = "build_integrity_failed"
    FILING_UNAVAILABLE = "filing_unavailable"
    FILING_INTEGRITY_FAILED = "filing_integrity_failed"
    POLICY_BLOCKED = "policy_blocked"
    COVERAGE_LIMIT_EXCEEDED = "coverage_limit_exceeded"
    INVENTORY_INTEGRITY_FAILED = "inventory_integrity_failed"


class WholeFilingCoverageError(Exception):
    def __init__(self, code: WholeFilingCoverageCode) -> None:
        self.code = code
        super().__init__(f"whole_filing_coverage_{code.value}")


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WholeFilingCoverageLimitsV1(_FrozenModel):
    source_utf8_bytes: int = 2_097_152
    normalized_utf8_bytes: int = 262_144
    admissible_utf8_bytes: int = 262_144
    filing_payload_utf8_bytes: int = 524_288
    chunk_payload_utf8_bytes: int = 4_096
    section_count: int = 64
    block_count: int = 8_192
    chunk_count: int = 256


class WholeFilingCoverageLimitsV2(WholeFilingCoverageLimitsV1):
    """Synthetic defaults until a separately authorized calibration is frozen."""


class WholeFilingCoverageUpstreamBoundsV1(_FrozenModel):
    schema_version: Literal["whole-filing-coverage-upstream-bounds.v1"] = (
        "whole-filing-coverage-upstream-bounds.v1"
    )
    identity: Literal["whole-filing-coverage-upstream-bounds.v1"] = (
        "whole-filing-coverage-upstream-bounds.v1"
    )
    document_utf8_byte_ceiling: int
    extraction_utf8_byte_ceiling: int
    document_index_schema_version: Literal["document-index-build.v3"] = (
        "document-index-build.v3"
    )
    chunker_identity: str
    normalization_identity: str
    context_renderer_identity: str
    plan_identity: Literal["whole-filing-summary-execution-plan.v6"] = (
        "whole-filing-summary-execution-plan.v6"
    )
    graph_verifier_identity: Literal[
        "whole-filing-summary-plan-v6-graph-verifier.v1"
    ] = "whole-filing-summary-plan-v6-graph-verifier.v1"
    execution_profile_identity: Literal[
        "whole-filing-summary-execution-profile.v4"
    ] = "whole-filing-summary-execution-profile.v4"
    execution_profile_digest: str
    request_utf8_byte_ceiling: int
    reduction_fan_in: int
    intermediate_output_utf8_byte_ceiling: int
    final_output_utf8_byte_ceiling: int
    repair_call_cap: int
    provider_retry_cap: int
    provider_schema_bounds_identity: Literal[
        "whole-filing-summary-provider-schema-bounds.v1"
    ] = "whole-filing-summary-provider-schema-bounds.v1"
    provider_schema_enum_value_ceiling: int
    provider_schema_large_enum_value_threshold: int
    provider_schema_large_enum_character_ceiling: int
    provider_schema_total_character_ceiling: int
    provider_schema_property_ceiling: int
    provider_schema_object_depth_ceiling: int
    provider_schema_compact_reference_ceiling: int
    provider_schema_bounds_digest: str
    call_cap_rule: Literal["len(nodes)+repair_call_cap"] = (
        "len(nodes)+repair_call_cap"
    )
    bounds_digest: str


class WholeFilingCoveragePolicySpecV2(_FrozenModel):
    schema_version: Literal["whole-filing-coverage-policy-spec.v2"] = (
        "whole-filing-coverage-policy-spec.v2"
    )
    policy_id: Literal["whole-filing-complete-coverage.v2"] = (
        "whole-filing-complete-coverage.v2"
    )
    database_sha256: str
    build_id: str
    build_digest: str
    limits: WholeFilingCoverageLimitsV2
    calibration_result_digest: str
    upstream_bounds_identity: Literal[
        "whole-filing-coverage-upstream-bounds.v1"
    ] = "whole-filing-coverage-upstream-bounds.v1"
    upstream_bounds_digest: str
    policy_spec_digest: str


class WholeFilingCoverageExecutionEnvelopeMaximaV2(_FrozenModel):
    node_count: int
    derived_call_cap: int
    initial_request_utf8_bytes: int
    repair_request_utf8_bytes: int
    worst_case_input_tokens: int
    worst_case_output_tokens: int


class WholeFilingCoverageCalibrationResultV2(_FrozenModel):
    schema_version: Literal["whole-filing-coverage-calibration-result.v2"] = (
        "whole-filing-coverage-calibration-result.v2"
    )
    calibration_id: Literal["whole-filing-coverage-v2-calibration.v1"] = (
        "whole-filing-coverage-v2-calibration.v1"
    )
    policy_id: Literal["whole-filing-complete-coverage.v2"] = (
        "whole-filing-complete-coverage.v2"
    )
    database_sha256: str
    build_id: str
    build_digest: str
    upstream_bounds_identity: Literal[
        "whole-filing-coverage-upstream-bounds.v1"
    ] = "whole-filing-coverage-upstream-bounds.v1"
    upstream_bounds_digest: str
    eligible_filing_count: int
    form_counts: dict[str, int]
    observed_maxima: WholeFilingCoverageLimitsV2
    selected_limits: WholeFilingCoverageLimitsV2
    execution_envelope_maxima: WholeFilingCoverageExecutionEnvelopeMaximaV2
    pass_fail_reason_counts: dict[str, int]
    result_digest: str


class WholeFilingCoverageMeasurementsV1(_FrozenModel):
    source_utf8_bytes: int
    normalized_utf8_bytes: int
    admissible_utf8_bytes: int
    filing_payload_utf8_bytes: int
    chunk_payload_utf8_bytes: int
    section_count: int
    block_count: int
    chunk_count: int


class WholeFilingIssuerIdentityV1(_FrozenModel):
    schema_version: Literal["whole-filing-issuer-identity.v1"] = (
        "whole-filing-issuer-identity.v1"
    )
    symbol: str
    cik: str
    company_name: str
    tickers: tuple[str, ...]
    exchanges: tuple[str, ...]
    sic: str | None = None
    sic_description: str | None = None
    entity_type: str | None = None
    fiscal_year_end: str | None = None
    provider: str
    source: str | None = None
    source_url: str | None = None
    fetched_at: str


class WholeFilingCoverageInventoryV1(_FrozenModel):
    schema_version: Literal["whole-filing-coverage-inventory.v1"] = (
        "whole-filing-coverage-inventory.v1"
    )
    coverage_policy_id: Literal["whole-filing-complete-coverage.v1"] = (
        "whole-filing-complete-coverage.v1"
    )
    router_policy_id: Literal["question-router-policy.v1"] = (
        "question-router-policy.v1"
    )
    filing_recognizer_policy_id: Literal["sec-filing-summary-recognizer.v1"] = (
        "sec-filing-summary-recognizer.v1"
    )
    question_digest: str
    route_plan_digest: str
    issuer_identity: WholeFilingIssuerIdentityV1
    build_id: str
    build_digest: str
    filing: SecPrimaryFilingMetadataV2
    structural_document_digest: str
    source_policy: DocumentSourcePolicySnapshot
    measurements: WholeFilingCoverageMeasurementsV1
    ceilings: WholeFilingCoverageLimitsV1
    components: tuple[DocumentChunkV3, ...]
    inventory_digest: str


class WholeFilingCoverageInventoryV2(_FrozenModel):
    """Additive V4 routing provenance over the frozen whole-filing coverage graph."""

    schema_version: Literal["whole-filing-coverage-inventory.v2"] = (
        "whole-filing-coverage-inventory.v2"
    )
    coverage_policy_id: Literal["whole-filing-complete-coverage.v1"] = (
        "whole-filing-complete-coverage.v1"
    )
    router_policy_id: Literal["qr-u3-unified-question-route-policy.v4"] = (
        "qr-u3-unified-question-route-policy.v4"
    )
    filing_selector_form: Literal["10-K", "10-Q"]
    question_digest: str
    route_plan_digest: str
    issuer_identity: WholeFilingIssuerIdentityV1
    build_id: str
    build_digest: str
    filing: SecPrimaryFilingMetadataV2
    structural_document_digest: str
    source_policy: DocumentSourcePolicySnapshot
    measurements: WholeFilingCoverageMeasurementsV1
    ceilings: WholeFilingCoverageLimitsV1
    components: tuple[DocumentChunkV3, ...]
    inventory_digest: str


class WholeFilingCoverageInventoryV3(_FrozenModel):
    """Exact V4 filing-selector provenance over the frozen coverage graph."""

    schema_version: Literal["whole-filing-coverage-inventory.v3"] = "whole-filing-coverage-inventory.v3"
    coverage_policy_id: Literal["whole-filing-complete-coverage.v1"] = "whole-filing-complete-coverage.v1"
    router_policy_id: Literal["qr-u3-unified-question-route-policy.v4"] = "qr-u3-unified-question-route-policy.v4"
    filing_selector_form: Literal["10-K", "10-Q"]
    filing_selector_accession: str
    filing_selector_snapshot_id: str
    filing_selector_snapshot_digest: str
    question_digest: str
    route_plan_digest: str
    issuer_identity: WholeFilingIssuerIdentityV1
    build_id: str
    build_digest: str
    filing: SecPrimaryFilingMetadataV2
    structural_document_digest: str
    source_policy: DocumentSourcePolicySnapshot
    measurements: WholeFilingCoverageMeasurementsV1
    ceilings: WholeFilingCoverageLimitsV1
    components: tuple[DocumentChunkV3, ...]
    inventory_digest: str


class WholeFilingCoverageInventoryV4(WholeFilingCoverageInventoryV3):
    """Route-policy v5 provenance with the frozen V3 coverage payload."""

    schema_version: Literal["whole-filing-coverage-inventory.v4"] = (
        "whole-filing-coverage-inventory.v4"
    )
    router_policy_id: Literal["qr-u3-unified-question-route-policy.v5"] = (
        "qr-u3-unified-question-route-policy.v5"
    )


class WholeFilingCoverageInventoryV5(WholeFilingCoverageInventoryV4):
    """Verified-route inventory bound to Coverage V2."""

    schema_version: Literal["whole-filing-coverage-inventory.v5"] = (
        "whole-filing-coverage-inventory.v5"
    )
    coverage_policy_id: Literal["whole-filing-complete-coverage.v2"] = (
        "whole-filing-complete-coverage.v2"
    )
    router_policy_id: Literal[
        "qr-u3-unified-question-route-policy.v5",
        "qr-u3-unified-question-route-policy.v6",
    ] = "qr-u3-unified-question-route-policy.v5"
    ceilings: WholeFilingCoverageLimitsV2


class WholeFilingCoverageInventoryV6(_FrozenModel):
    """Assembled-engine selection over a verified build and frozen Coverage V2."""

    schema_version: Literal["whole-filing-coverage-inventory.v6"] = (
        "whole-filing-coverage-inventory.v6"
    )
    coverage_policy_id: Literal["whole-filing-complete-coverage.v2"] = (
        "whole-filing-complete-coverage.v2"
    )
    selector_policy_id: Literal[
        "assembled-research-engine-whole-filing-selector.v1"
    ] = ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V1
    filing_selector_form: Literal["10-K", "10-Q"]
    filing_selector_accession: str
    filing_selector_snapshot_id: str
    filing_selector_snapshot_digest: str
    question_digest: str
    selection_digest: str
    issuer_identity: WholeFilingIssuerIdentityV1
    build_id: str
    build_digest: str
    filing: SecPrimaryFilingMetadataV2
    structural_document_digest: str
    source_policy: DocumentSourcePolicySnapshot
    measurements: WholeFilingCoverageMeasurementsV1
    ceilings: WholeFilingCoverageLimitsV2
    calibration_result_digest: str
    components: tuple[DocumentChunkV3, ...]
    inventory_digest: str


class WholeFilingCoverageInventoryV7(_FrozenModel):
    """Prospective assembled selection bound to its separate Coverage V2 freeze."""

    schema_version: Literal["whole-filing-coverage-inventory.v7"] = (
        "whole-filing-coverage-inventory.v7"
    )
    coverage_policy_id: Literal["whole-filing-complete-coverage.v2"] = (
        "whole-filing-complete-coverage.v2"
    )
    selector_policy_id: Literal[
        "assembled-research-engine-whole-filing-selector.v2"
    ] = ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V2
    filing_selector_form: Literal["10-K", "10-Q"]
    filing_selector_accession: str
    filing_selector_snapshot_id: str
    filing_selector_snapshot_digest: str
    question_digest: str
    selection_digest: str
    issuer_identity: WholeFilingIssuerIdentityV1
    build_id: str
    build_digest: str
    filing: SecPrimaryFilingMetadataV2
    structural_document_digest: str
    source_policy: DocumentSourcePolicySnapshot
    measurements: WholeFilingCoverageMeasurementsV1
    ceilings: WholeFilingCoverageLimitsV2
    calibration_result_digest: str
    components: tuple[DocumentChunkV3, ...]
    inventory_digest: str


def build_whole_filing_coverage_upstream_bounds_v1(
) -> WholeFilingCoverageUpstreamBoundsV1:
    return _build_whole_filing_coverage_upstream_bounds_v1()


def build_whole_filing_coverage_policy_spec_v2(
    *,
    database_sha256: str,
    build_id: str,
    build_digest: str,
    limits: WholeFilingCoverageLimitsV2,
    calibration_result_digest: str,
    upstream_bounds: WholeFilingCoverageUpstreamBoundsV1,
) -> WholeFilingCoveragePolicySpecV2:
    verified_bounds = verify_whole_filing_coverage_upstream_bounds_v1(upstream_bounds)
    values = {
        "schema_version": "whole-filing-coverage-policy-spec.v2",
        "policy_id": "whole-filing-complete-coverage.v2",
        "database_sha256": database_sha256,
        "build_id": build_id,
        "build_digest": build_digest,
        "limits": WholeFilingCoverageLimitsV2.model_validate(
            limits.model_dump()
        ).model_dump(mode="json"),
        "calibration_result_digest": calibration_result_digest,
        "upstream_bounds_identity": verified_bounds.identity,
        "upstream_bounds_digest": verified_bounds.bounds_digest,
    }
    if any(
        re.fullmatch(r"[0-9a-f]{64}", value) is None
        for value in (
            database_sha256,
            build_id,
            build_digest,
            calibration_result_digest,
        )
    ):
        raise ValueError("whole_filing_coverage_policy_spec_invalid")
    return WholeFilingCoveragePolicySpecV2(
        **values,
        policy_spec_digest=_digest_for_domain(_POLICY_SPEC_V2_DOMAIN, values),
    )


def verify_whole_filing_coverage_upstream_bounds_v1(
    bounds: WholeFilingCoverageUpstreamBoundsV1,
) -> WholeFilingCoverageUpstreamBoundsV1:
    validated = WholeFilingCoverageUpstreamBoundsV1.model_validate(bounds.model_dump())
    values = validated.model_dump(mode="json", exclude={"bounds_digest"})
    if (
        validated.bounds_digest
        != _digest_for_domain(_UPSTREAM_BOUNDS_DOMAIN, values)
        or validated != _build_whole_filing_coverage_upstream_bounds_v1()
    ):
        raise ValueError("whole_filing_coverage_upstream_bounds_invalid")
    return validated


def _build_whole_filing_coverage_upstream_bounds_v1(
) -> WholeFilingCoverageUpstreamBoundsV1:
    from stock_mates.research.whole_filing_summary import (
        default_whole_filing_summary_execution_profile_v4,
        whole_filing_summary_execution_profile_digest_v4,
    )
    from stock_mates.retrieval.document_index_v3 import (
        CHUNKER_VERSION,
        CONTEXT_RENDERER_VERSION,
        NORMALIZATION_VERSION,
    )
    from stock_mates.retrieval.documents import MAX_DOCUMENT_UTF8_BYTES

    profile = default_whole_filing_summary_execution_profile_v4()
    provider_schema_values = {
        "identity": "whole-filing-summary-provider-schema-bounds.v1",
        "enum_value_ceiling": 1_000,
        "large_enum_value_threshold": 250,
        "large_enum_character_ceiling": 15_000,
        "total_character_ceiling": 120_000,
        "property_ceiling": 5_000,
        "object_depth_ceiling": 10,
        "compact_reference_ceiling": 997,
    }
    values = {
        "schema_version": "whole-filing-coverage-upstream-bounds.v1",
        "identity": "whole-filing-coverage-upstream-bounds.v1",
        "document_utf8_byte_ceiling": MAX_DOCUMENT_UTF8_BYTES,
        "extraction_utf8_byte_ceiling": MAX_DOCUMENT_UTF8_BYTES,
        "document_index_schema_version": "document-index-build.v3",
        "chunker_identity": CHUNKER_VERSION,
        "normalization_identity": NORMALIZATION_VERSION,
        "context_renderer_identity": CONTEXT_RENDERER_VERSION,
        "plan_identity": "whole-filing-summary-execution-plan.v6",
        "graph_verifier_identity": "whole-filing-summary-plan-v6-graph-verifier.v1",
        "execution_profile_identity": "whole-filing-summary-execution-profile.v4",
        "execution_profile_digest": whole_filing_summary_execution_profile_digest_v4(),
        "request_utf8_byte_ceiling": profile.request_utf8_byte_ceiling,
        "reduction_fan_in": profile.reduction_fan_in,
        "intermediate_output_utf8_byte_ceiling": profile.intermediate_output_utf8_byte_ceiling,
        "final_output_utf8_byte_ceiling": profile.final_output_utf8_byte_ceiling,
        "repair_call_cap": profile.repair_call_cap,
        "provider_retry_cap": profile.provider_retry_cap,
        "provider_schema_bounds_identity": provider_schema_values["identity"],
        "provider_schema_enum_value_ceiling": provider_schema_values[
            "enum_value_ceiling"
        ],
        "provider_schema_large_enum_value_threshold": provider_schema_values[
            "large_enum_value_threshold"
        ],
        "provider_schema_large_enum_character_ceiling": provider_schema_values[
            "large_enum_character_ceiling"
        ],
        "provider_schema_total_character_ceiling": provider_schema_values[
            "total_character_ceiling"
        ],
        "provider_schema_property_ceiling": provider_schema_values[
            "property_ceiling"
        ],
        "provider_schema_object_depth_ceiling": provider_schema_values[
            "object_depth_ceiling"
        ],
        "provider_schema_compact_reference_ceiling": provider_schema_values[
            "compact_reference_ceiling"
        ],
        "provider_schema_bounds_digest": _digest_for_domain(
            _PROVIDER_SCHEMA_BOUNDS_DOMAIN, provider_schema_values
        ),
        "call_cap_rule": "len(nodes)+repair_call_cap",
    }
    return WholeFilingCoverageUpstreamBoundsV1(
        **values, bounds_digest=_digest_for_domain(_UPSTREAM_BOUNDS_DOMAIN, values)
    )


def verify_whole_filing_coverage_policy_spec_v2(
    policy_spec: WholeFilingCoveragePolicySpecV2,
) -> WholeFilingCoveragePolicySpecV2:
    validated = WholeFilingCoveragePolicySpecV2.model_validate(policy_spec.model_dump())
    canonical = build_whole_filing_coverage_policy_spec_v2(
        database_sha256=validated.database_sha256,
        build_id=validated.build_id,
        build_digest=validated.build_digest,
        limits=validated.limits,
        calibration_result_digest=validated.calibration_result_digest,
        upstream_bounds=build_whole_filing_coverage_upstream_bounds_v1(),
    )
    if validated != canonical:
        raise ValueError("whole_filing_coverage_policy_spec_invalid")
    return validated


def frozen_whole_filing_coverage_calibration_result_v2(
) -> WholeFilingCoverageCalibrationResultV2:
    values = {
        "schema_version": "whole-filing-coverage-calibration-result.v2",
        "calibration_id": "whole-filing-coverage-v2-calibration.v1",
        "policy_id": "whole-filing-complete-coverage.v2",
        "database_sha256": "7c369b2dceb5c689a9b48075acab4e05c16d79bf188d46fef1f049f79769c06b",
        "build_id": "562e97f4a7886f248c811b15cd10379b290c6d6c5160d37a2cf585dabe4be8b9",
        "build_digest": "fc026511c076e379e27590d5aa47547d90adee44a35403e712e628ac3600c7bb",
        "upstream_bounds_identity": "whole-filing-coverage-upstream-bounds.v1",
        "upstream_bounds_digest": "708139094ba1938d6c58d43b246e714d5479e5686ed711d277fc0c7e264146e9",
        "eligible_filing_count": 7,
        "form_counts": {"10-K": 3, "10-Q": 4},
        "observed_maxima": {
            "source_utf8_bytes": 3_721_084,
            "normalized_utf8_bytes": 632_943,
            "admissible_utf8_bytes": 637_710,
            "filing_payload_utf8_bytes": 727_541,
            "chunk_payload_utf8_bytes": 2_364,
            "section_count": 203,
            "block_count": 16_308,
            "chunk_count": 521,
        },
        "selected_limits": {
            "source_utf8_bytes": 4_194_304,
            "normalized_utf8_bytes": 1_048_576,
            "admissible_utf8_bytes": 1_048_576,
            "filing_payload_utf8_bytes": 1_048_576,
            "chunk_payload_utf8_bytes": 4_096,
            "section_count": 256,
            "block_count": 16_384,
            "chunk_count": 1_024,
        },
        "execution_envelope_maxima": {
            "node_count": 7,
            "derived_call_cap": 8,
            "initial_request_utf8_bytes": 261_304,
            "repair_request_utf8_bytes": 261_557,
            "worst_case_input_tokens": 1_129_764,
            "worst_case_output_tokens": 40_960,
        },
        "pass_fail_reason_counts": {"passed": 7},
    }
    result = WholeFilingCoverageCalibrationResultV2(
        **values,
        result_digest="c44507ae12dee4190a7e9b9fad534a0755d9f5b2ea025e1a68d4e42d818b9c7f",
    )
    if result.result_digest != _digest_for_domain(_CALIBRATION_RESULT_V2_DOMAIN, values):
        raise RuntimeError("whole_filing_coverage_frozen_calibration_invalid")
    return result


def frozen_whole_filing_coverage_policy_spec_v2(
) -> WholeFilingCoveragePolicySpecV2:
    result = frozen_whole_filing_coverage_calibration_result_v2()
    spec = build_whole_filing_coverage_policy_spec_v2(
        database_sha256=result.database_sha256,
        build_id=result.build_id,
        build_digest=result.build_digest,
        limits=result.selected_limits,
        calibration_result_digest=result.result_digest,
        upstream_bounds=build_whole_filing_coverage_upstream_bounds_v1(),
    )
    if spec.policy_spec_digest != "9ea3b42f8307d28f8c7f3ca3bef9013f84f387169fc3697885ec569e25ad1ef7":
        raise RuntimeError("whole_filing_coverage_frozen_policy_invalid")
    return spec


def prospective_whole_filing_coverage_calibration_result_v2(
) -> WholeFilingCoverageCalibrationResultV2:
    """Freeze the authorized offline post-v3 single-anchor calibration.

    This aggregate supports prospective V7 parent inventories. It does not
    replace the historical calibration or establish final acceptance.
    """
    values = {
        "schema_version": "whole-filing-coverage-calibration-result.v2",
        "calibration_id": "whole-filing-coverage-v2-calibration.v1",
        "policy_id": "whole-filing-complete-coverage.v2",
        "database_sha256": "9aac367d471577c3a5ed2f3d9d3c14fb0feeb3c612c6bccdc3397cdad33fb518",
        "build_id": "522c0d8aad195de9ceaafbf10431c242b06bb836652c9019f915d966c824f28b",
        "build_digest": "c316fd90e644b1fe2b85863621d357a750d405ed5d1b3bebc508a1b6c9ffb7b6",
        "upstream_bounds_identity": "whole-filing-coverage-upstream-bounds.v1",
        "upstream_bounds_digest": "708139094ba1938d6c58d43b246e714d5479e5686ed711d277fc0c7e264146e9",
        "eligible_filing_count": 1,
        "form_counts": {"10-K": 1, "10-Q": 0},
        "observed_maxima": {
            "source_utf8_bytes": 3_989_696,
            "normalized_utf8_bytes": 444_220,
            "admissible_utf8_bytes": 450_346,
            "filing_payload_utf8_bytes": 485_649,
            "chunk_payload_utf8_bytes": 2_118,
            "section_count": 36,
            "block_count": 18_712,
            "chunk_count": 432,
        },
        "selected_limits": {
            "source_utf8_bytes": 4_194_304,
            "normalized_utf8_bytes": 1_048_576,
            "admissible_utf8_bytes": 1_048_576,
            "filing_payload_utf8_bytes": 1_048_576,
            "chunk_payload_utf8_bytes": 4_096,
            "section_count": 256,
            "block_count": 32_768,
            "chunk_count": 1_024,
        },
        "execution_envelope_maxima": {
            "node_count": 6,
            "derived_call_cap": 7,
            "initial_request_utf8_bytes": 261_699,
            "repair_request_utf8_bytes": 261_952,
            "worst_case_input_tokens": 865_066,
            "worst_case_output_tokens": 36_864,
        },
        "pass_fail_reason_counts": {"passed": 1},
    }
    result = WholeFilingCoverageCalibrationResultV2(
        **values,
        result_digest="499b2935936c4e6837000126da4e7c5c0d16dd40761647a0c993ba1bee3a216a",
    )
    if result.result_digest != _digest_for_domain(_CALIBRATION_RESULT_V2_DOMAIN, values):
        raise RuntimeError("whole_filing_coverage_prospective_calibration_invalid")
    return result


def prospective_whole_filing_coverage_policy_spec_v2(
) -> WholeFilingCoveragePolicySpecV2:
    result = prospective_whole_filing_coverage_calibration_result_v2()
    spec = build_whole_filing_coverage_policy_spec_v2(
        database_sha256=result.database_sha256,
        build_id=result.build_id,
        build_digest=result.build_digest,
        limits=result.selected_limits,
        calibration_result_digest=result.result_digest,
        upstream_bounds=build_whole_filing_coverage_upstream_bounds_v1(),
    )
    if spec.policy_spec_digest != "2f8d03b46097b9b6c513299dbbae041c16238c925ebf3065e5f1a07d2da13634":
        raise RuntimeError("whole_filing_coverage_prospective_policy_invalid")
    return spec


def enforce_whole_filing_coverage_limits(
    measurements: WholeFilingCoverageMeasurementsV1,
    *,
    limits: WholeFilingCoverageLimitsV1 | WholeFilingCoverageLimitsV2 | None = None,
) -> WholeFilingCoverageMeasurementsV1:
    validated = WholeFilingCoverageMeasurementsV1.model_validate(
        measurements.model_dump()
    )
    ceilings = limits or WholeFilingCoverageLimitsV1()
    if any(
        getattr(validated, field_name) > getattr(ceilings, field_name)
        for field_name in WholeFilingCoverageMeasurementsV1.model_fields
    ):
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.COVERAGE_LIMIT_EXCEEDED
        )
    return validated


def build_whole_filing_coverage_inventory_for_assembled_engine_v1(
    *,
    routing_input: QuestionRoutingInputV1,
    verified_filing_selector: VerifiedFilingSelectorV4,
    issuer_identity: CompanyIdentity,
    build: DocumentIndexBuildV3,
    build_chunks: tuple[DocumentChunkV3, ...],
    snapshots: tuple[DocumentSnapshot, ...],
    filing_metadata: tuple[SecPrimaryFilingMetadataV2, ...],
    structural_documents: tuple[SecStructuralDocumentV1, ...],
) -> WholeFilingCoverageInventoryV6:
    if type(verified_filing_selector) is not VerifiedFilingSelectorV4:
        raise WholeFilingCoverageError(WholeFilingCoverageCode.REQUEST_INVALID)
    selection_digest = _digest_for_domain(
        _ASSEMBLED_SELECTION_DOMAIN,
        {
            "question_digest": routing_input.question_digest,
            "selector": verified_filing_selector.model_dump(mode="json"),
        },
    )
    return _build_whole_filing_coverage_inventory(
        routing_input=routing_input,
        verified_target_form=verified_filing_selector.form,
        verified_filing_selector=verified_filing_selector,
        issuer_identity=issuer_identity,
        build=build,
        build_chunks=build_chunks,
        snapshots=snapshots,
        filing_metadata=filing_metadata,
        structural_documents=structural_documents,
        canonical_workload=None,
        require_routing_identity_match=True,
        coverage_policy_spec_v2=frozen_whole_filing_coverage_policy_spec_v2(),
        assembled_selection_digest=selection_digest,
    )


def _build_whole_filing_coverage_inventory(
    *,
    routing_input: QuestionRoutingInputV1,
    verified_target_form: Literal["10-K", "10-Q"],
    verified_filing_selector=None,
    verified_route_digest: str | None = None,
    verified_route_policy_identity: str | None = None,
    issuer_identity: CompanyIdentity,
    build: DocumentIndexBuildV3,
    build_chunks: tuple[DocumentChunkV3, ...],
    snapshots: tuple[DocumentSnapshot, ...],
    filing_metadata: tuple[SecPrimaryFilingMetadataV2, ...],
    structural_documents: tuple[SecStructuralDocumentV1, ...],
    canonical_workload: WholeFilingWorkloadV1 | None,
    require_routing_identity_match: bool,
    coverage_policy_spec_v2: WholeFilingCoveragePolicySpecV2 | None = None,
    source_database_sha256: str | None = None,
    assembled_selection_digest: str | None = None,
    assembled_engine_version: Literal[1, 2] = 1,
) -> (
    WholeFilingCoverageInventoryV1
    | WholeFilingCoverageInventoryV2
    | WholeFilingCoverageInventoryV4
    | WholeFilingCoverageInventoryV5
    | WholeFilingCoverageInventoryV6
    | WholeFilingCoverageInventoryV7
):
    if assembled_engine_version not in {1, 2} or (
        assembled_engine_version == 2 and assembled_selection_digest is None
    ):
        raise WholeFilingCoverageError(WholeFilingCoverageCode.REQUEST_INVALID)
    if coverage_policy_spec_v2 is not None:
        try:
            policy_spec = verify_whole_filing_coverage_policy_spec_v2(
                coverage_policy_spec_v2
            )
        except Exception as error:
            raise WholeFilingCoverageError(
                WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED
            ) from error
        if assembled_selection_digest is not None:
            expected_policy = (
                prospective_whole_filing_coverage_policy_spec_v2()
                if assembled_engine_version == 2
                else frozen_whole_filing_coverage_policy_spec_v2()
            )
            if policy_spec != expected_policy:
                raise WholeFilingCoverageError(
                    WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED
                )
        elif source_database_sha256 != policy_spec.database_sha256:
            raise WholeFilingCoverageError(
                WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED
            )
    else:
        policy_spec = None
    target_form = verified_target_form

    try:
        identity = CompanyIdentity.model_validate(issuer_identity.model_dump())
    except Exception as error:
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.ISSUER_IDENTITY_INVALID
        ) from error
    aliases = {identity.symbol, *(item.strip().upper() for item in identity.tickers)}
    if require_routing_identity_match and routing_input.symbol not in aliases:
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.ISSUER_IDENTITY_INVALID
        )
    frozen_identity = WholeFilingIssuerIdentityV1(
        symbol=identity.symbol,
        cik=identity.cik,
        company_name=identity.company_name,
        tickers=tuple(identity.tickers),
        exchanges=tuple(identity.exchanges),
        sic=identity.sic,
        sic_description=identity.sic_description,
        entity_type=identity.entity_type,
        fiscal_year_end=identity.fiscal_year_end,
        provider=identity.metadata.provider,
        source=identity.metadata.source,
        source_url=identity.metadata.source_url,
        fetched_at=identity.metadata.fetched_at.isoformat(),
    )

    try:
        verify_document_index_build_v3(build=build, chunks=build_chunks)
    except Exception as error:
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED
        ) from error
    if policy_spec is not None and assembled_selection_digest is None and (
        build.build_id != policy_spec.build_id
        or build.build_digest != policy_spec.build_digest
    ):
        raise WholeFilingCoverageError(WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED)
    scope_ids = tuple(item.snapshot_id for item in build.source_scope)
    snapshots_by_id = _unique_by_snapshot(snapshots)
    metadata_by_id = _unique_by_snapshot(filing_metadata)
    documents_by_id = _unique_by_snapshot(structural_documents)
    if (
        set(snapshots_by_id) != set(scope_ids)
        or set(metadata_by_id) != set(scope_ids)
        or set(documents_by_id) != set(scope_ids)
    ):
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED
        )

    candidates = tuple(
        item
        for item in filing_metadata
        if item.form == target_form and item.cik == identity.cik
    )
    if not candidates:
        raise WholeFilingCoverageError(WholeFilingCoverageCode.FILING_UNAVAILABLE)
    try:
        for candidate in candidates:
            verify_sec_primary_filing_metadata(candidate)
        if verified_filing_selector is not None:
            matches = tuple(
                item for item in candidates
                if item.accession == verified_filing_selector.accession
                and item.snapshot_id == verified_filing_selector.snapshot_id
                and item.snapshot_digest == verified_filing_selector.snapshot_digest
            )
            if len(matches) != 1:
                raise ValueError
            selected = matches[0]
            if (
                verified_filing_selector.cik != identity.cik
                or verified_filing_selector.build_id != build.build_id
                or verified_filing_selector.build_digest != build.build_digest
                or verified_filing_selector.acceptance_time != selected.acceptance_time
            ):
                raise ValueError
        elif canonical_workload is None:
            selected = max(
                candidates,
                key=lambda item: (
                    _acceptance_time(item.acceptance_time),
                    item.accession,
                    item.snapshot_id,
                ),
            )
        else:
            matches = tuple(
                item
                for item in candidates
                if item.form == canonical_workload.form
                and item.accession == canonical_workload.accession
                and item.snapshot_id == canonical_workload.snapshot_id
                and item.snapshot_digest == canonical_workload.snapshot_digest
            )
            if len(matches) != 1:
                raise ValueError
            selected = matches[0]
    except Exception as error:
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.FILING_INTEGRITY_FAILED
        ) from error
    snapshot = snapshots_by_id[selected.snapshot_id]
    document = documents_by_id[selected.snapshot_id]
    components = tuple(
        item for item in build_chunks if item.snapshot_id == selected.snapshot_id
    )
    if snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED:
        raise WholeFilingCoverageError(WholeFilingCoverageCode.POLICY_BLOCKED)
    try:
        verify_document_snapshot(snapshot)
        verify_sec_primary_filing_snapshot_binding(selected, snapshot)
        verify_sec_structural_document(snapshot, document)
        verify_document_chunks_v3(document=document, chunks=components)
    except Exception as error:
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.FILING_INTEGRITY_FAILED
        ) from error

    measurements = WholeFilingCoverageMeasurementsV1(
        source_utf8_bytes=len(snapshot.content.encode("utf-8")),
        normalized_utf8_bytes=sum(
            len(block.content.encode("utf-8"))
            for block in document.blocks
            if block.content
        ),
        admissible_utf8_bytes=sum(
            len(component.body.encode("utf-8")) for component in components
        ),
        filing_payload_utf8_bytes=sum(
            len(component.body.encode("utf-8"))
            + len(component.context.encode("utf-8"))
            for component in components
        ),
        chunk_payload_utf8_bytes=max(
            len(component.body.encode("utf-8"))
            + len(component.context.encode("utf-8"))
            for component in components
        ),
        section_count=len(document.sections),
        block_count=len(document.blocks),
        chunk_count=len(components),
    )
    measurements = enforce_whole_filing_coverage_limits(
        measurements,
        limits=(policy_spec.limits if policy_spec is not None else None),
    )
    if canonical_workload is not None:
        actual_chunks = tuple(
            (
                component.chunk_id,
                component.chunk_ordinal,
                component.section_id,
                len(component.body.encode("utf-8")),
                len(component.context.encode("utf-8")),
            )
            for component in components
        )
        expected_chunks = tuple(
            (
                component.chunk_id,
                component.chunk_ordinal,
                component.section_id,
                component.body_utf8_bytes,
                component.context_utf8_bytes,
            )
            for component in canonical_workload.chunks
        )
        if (
            canonical_workload.form != selected.form
            or canonical_workload.accession != selected.accession
            or canonical_workload.snapshot_id != snapshot.snapshot_id
            or canonical_workload.snapshot_digest != snapshot.snapshot_digest
            or canonical_workload.structural_document_digest
            != document.document_digest
            or canonical_workload.source_utf8_bytes
            != measurements.source_utf8_bytes
            or canonical_workload.normalized_utf8_bytes
            != measurements.normalized_utf8_bytes
            or canonical_workload.admissible_utf8_bytes
            != measurements.admissible_utf8_bytes
            or canonical_workload.section_count != measurements.section_count
            or canonical_workload.block_count != measurements.block_count
            or actual_chunks != expected_chunks
        ):
            raise WholeFilingCoverageError(
                WholeFilingCoverageCode.FILING_INTEGRITY_FAILED
            )
    ceilings = (
        policy_spec.limits
        if policy_spec is not None
        else WholeFilingCoverageLimitsV1()
    )
    is_legacy_evaluation = canonical_workload is not None
    if assembled_selection_digest is not None:
        schema_version = (
            "whole-filing-coverage-inventory.v7"
            if assembled_engine_version == 2
            else "whole-filing-coverage-inventory.v6"
        )
    elif policy_spec is not None:
        schema_version = "whole-filing-coverage-inventory.v5"
    elif verified_filing_selector is not None:
        schema_version = "whole-filing-coverage-inventory.v4"
    elif is_legacy_evaluation:
        schema_version = "whole-filing-coverage-inventory.v1"
    else:
        schema_version = "whole-filing-coverage-inventory.v2"
    values = {
        "schema_version": schema_version,
        "coverage_policy_id": (
            "whole-filing-complete-coverage.v2"
            if policy_spec is not None
            else "whole-filing-complete-coverage.v1"
        ),
        "question_digest": routing_input.question_digest,
        "issuer_identity": frozen_identity.model_dump(mode="json"),
        "build_id": build.build_id,
        "build_digest": build.build_digest,
        "filing": selected.model_dump(mode="json"),
        "structural_document_digest": document.document_digest,
        "source_policy": snapshot.source_policy.model_dump(mode="json"),
        "measurements": measurements.model_dump(mode="json"),
        "ceilings": ceilings.model_dump(mode="json"),
        "components": [item.model_dump(mode="json") for item in components],
    }
    if assembled_selection_digest is not None:
        values["selector_policy_id"] = (
            ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V2
            if assembled_engine_version == 2
            else ASSEMBLED_ENGINE_FILING_SELECTOR_ID_V1
        )
        values["selection_digest"] = assembled_selection_digest
    elif is_legacy_evaluation:
        values["router_policy_id"] = "question-router-policy.v1"
        values["filing_recognizer_policy_id"] = (
            "sec-filing-summary-recognizer.v1"
        )
        values["route_plan_digest"] = verified_route_digest
    else:
        values["router_policy_id"] = (
            verified_route_policy_identity
            if verified_filing_selector is not None
            else "qr-u3-unified-question-route-policy.v4"
        )
        values["route_plan_digest"] = verified_route_digest
    if not is_legacy_evaluation:
        values["filing_selector_form"] = target_form
    if verified_filing_selector is not None:
        values["filing_selector_accession"] = verified_filing_selector.accession
        values["filing_selector_snapshot_id"] = verified_filing_selector.snapshot_id
        values["filing_selector_snapshot_digest"] = verified_filing_selector.snapshot_digest
        if assembled_selection_digest is not None:
            values["calibration_result_digest"] = policy_spec.calibration_result_digest
            model = (
                WholeFilingCoverageInventoryV7
                if assembled_engine_version == 2
                else WholeFilingCoverageInventoryV6
            )
        else:
            model = WholeFilingCoverageInventoryV5 if policy_spec is not None else WholeFilingCoverageInventoryV4
    else:
        model = (
            WholeFilingCoverageInventoryV1
            if is_legacy_evaluation
            else WholeFilingCoverageInventoryV2
        )
    return model(
        **values,
        inventory_digest=(
            _digest_for_domain(
                (
                    _INVENTORY_V7_DOMAIN
                    if assembled_engine_version == 2
                    else _INVENTORY_V6_DOMAIN
                ) if assembled_selection_digest is not None else _INVENTORY_V5_DOMAIN,
                values,
            )
            if policy_spec is not None
            else _digest(values)
        ),
    )


def verify_whole_filing_coverage_inventory(
    inventory,
    *,
    coverage_policy_spec_v2: WholeFilingCoveragePolicySpecV2 | None = None,
):
    try:
        schema_version = getattr(inventory, "schema_version", None)
        models = {
            "whole-filing-coverage-inventory.v1": WholeFilingCoverageInventoryV1,
            "whole-filing-coverage-inventory.v2": WholeFilingCoverageInventoryV2,
            "whole-filing-coverage-inventory.v3": WholeFilingCoverageInventoryV3,
            "whole-filing-coverage-inventory.v4": WholeFilingCoverageInventoryV4,
            "whole-filing-coverage-inventory.v5": WholeFilingCoverageInventoryV5,
            "whole-filing-coverage-inventory.v6": WholeFilingCoverageInventoryV6,
            "whole-filing-coverage-inventory.v7": WholeFilingCoverageInventoryV7,
        }
        model = models[schema_version]
        validated = model.model_validate(
            inventory.model_dump()
        )
        is_v2_policy = (
            isinstance(validated, WholeFilingCoverageInventoryV5)
            or type(validated) is WholeFilingCoverageInventoryV6
            or type(validated) is WholeFilingCoverageInventoryV7
        )
        is_product_v7 = type(validated) is WholeFilingCoverageInventoryV7
        is_assembled = type(validated) in {
            WholeFilingCoverageInventoryV6, WholeFilingCoverageInventoryV7
        }
        if is_v2_policy:
            if coverage_policy_spec_v2 is None:
                raise ValueError
            policy_spec = verify_whole_filing_coverage_policy_spec_v2(
                coverage_policy_spec_v2
            )
            expected_limits = policy_spec.limits
            if is_assembled:
                expected_policy = (
                    prospective_whole_filing_coverage_policy_spec_v2()
                    if is_product_v7
                    else frozen_whole_filing_coverage_policy_spec_v2()
                )
                if (
                    policy_spec != expected_policy
                    or validated.calibration_result_digest
                    != policy_spec.calibration_result_digest
                ):
                    raise ValueError
            elif (
                validated.build_id != policy_spec.build_id
                or validated.build_digest != policy_spec.build_digest
            ):
                raise ValueError
        else:
            if coverage_policy_spec_v2 is not None:
                raise ValueError
            expected_limits = WholeFilingCoverageLimitsV1()
        components = validated.components
        if (
            not components
            or validated.ceilings != expected_limits
            or validated.issuer_identity.cik != validated.filing.cik
            or validated.filing.snapshot_id
            != components[0].snapshot_id
            or validated.filing.snapshot_digest
            != components[0].snapshot_digest
            or validated.structural_document_digest
            != components[0].structural_document_digest
            or any(
                component.snapshot_id != validated.filing.snapshot_id
                or component.snapshot_digest != validated.filing.snapshot_digest
                or component.structural_document_digest
                != validated.structural_document_digest
                or component.source_policy != validated.source_policy
                for component in components
            )
            or tuple(component.chunk_ordinal for component in components)
            != tuple(range(len(components)))
            or len({component.chunk_id for component in components})
            != len(components)
            or (
                (
                    isinstance(validated, WholeFilingCoverageInventoryV3)
                    or is_assembled
                )
                and (
                    validated.filing_selector_form != validated.filing.form
                    or validated.filing_selector_accession != validated.filing.accession
                    or validated.filing_selector_snapshot_id != validated.filing.snapshot_id
                    or validated.filing_selector_snapshot_digest
                    != validated.filing.snapshot_digest
                )
            )
            or not all(
                re.fullmatch(r"[0-9a-f]{64}", value)
                for value in (
                    validated.question_digest,
                    (
                        validated.selection_digest
                        if is_assembled
                        else validated.route_plan_digest
                    ),
                    validated.build_id,
                    validated.build_digest,
                    validated.inventory_digest,
                )
            )
        ):
            raise ValueError
        if is_assembled:
            selector = VerifiedFilingSelectorV4(
                cik=validated.filing.cik,
                form=validated.filing_selector_form,
                accession=validated.filing_selector_accession,
                snapshot_id=validated.filing_selector_snapshot_id,
                snapshot_digest=validated.filing_selector_snapshot_digest,
                acceptance_time=validated.filing.acceptance_time,
                build_id=validated.build_id,
                build_digest=validated.build_digest,
            )
            if validated.selection_digest != _digest_for_domain(
                _ASSEMBLED_SELECTION_V2_DOMAIN if is_product_v7 else _ASSEMBLED_SELECTION_DOMAIN,
                {
                    "question_digest": validated.question_digest,
                    "selector": selector.model_dump(mode="json"),
                },
            ):
                raise ValueError
        component_measurements = {
            "admissible_utf8_bytes": sum(
                len(component.body.encode("utf-8")) for component in components
            ),
            "filing_payload_utf8_bytes": sum(
                len(component.body.encode("utf-8"))
                + len(component.context.encode("utf-8"))
                for component in components
            ),
            "chunk_payload_utf8_bytes": max(
                len(component.body.encode("utf-8"))
                + len(component.context.encode("utf-8"))
                for component in components
            ),
            "chunk_count": len(components),
        }
        for component in components:
            verify_document_chunk_v3(component)
        if any(
            getattr(validated.measurements, field_name) != expected
            for field_name, expected in component_measurements.items()
        ) or any(
            getattr(validated.measurements, field_name)
            > getattr(validated.ceilings, field_name)
            for field_name in WholeFilingCoverageMeasurementsV1.model_fields
        ):
            raise ValueError
        values = validated.model_dump(mode="json", exclude={"inventory_digest"})
        expected_digest = _digest_for_domain(
            _INVENTORY_V7_DOMAIN if is_product_v7 else (
                _INVENTORY_V6_DOMAIN if is_assembled else (
                    _INVENTORY_V5_DOMAIN if is_v2_policy else _INVENTORY_DOMAIN
                )
            ),
            values,
        )
        if validated.inventory_digest != expected_digest:
            raise ValueError
        return validated
    except WholeFilingCoverageError:
        raise
    except Exception as error:
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.INVENTORY_INTEGRITY_FAILED
        ) from error


def _unique_by_snapshot(values):
    result = {item.snapshot_id: item for item in values}
    if len(result) != len(values):
        raise WholeFilingCoverageError(
            WholeFilingCoverageCode.BUILD_INTEGRITY_FAILED
        )
    return result


def _acceptance_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _digest(value: object) -> str:
    return _digest_for_domain(_INVENTORY_DOMAIN, value)


def _digest_for_domain(domain: bytes, value: object) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(domain + payload).hexdigest()
