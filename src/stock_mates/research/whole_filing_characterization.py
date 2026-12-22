from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_ACCESSION_RE = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_RESULT_DOMAIN = b"stock-mates:whole-filing-characterization-result:v1\0"


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WholeFilingChunkWorkloadV1(_FrozenModel):
    schema_version: Literal["whole-filing-chunk-workload.v1"] = (
        "whole-filing-chunk-workload.v1"
    )
    chunk_id: str
    chunk_ordinal: int
    section_id: str
    body_utf8_bytes: int
    context_utf8_bytes: int

    @field_validator("chunk_id")
    @classmethod
    def _digest(cls, value: str) -> str:
        if not _DIGEST_RE.fullmatch(value):
            raise ValueError("whole_filing_identity_invalid")
        return value

    @model_validator(mode="after")
    def _bounds(self) -> "WholeFilingChunkWorkloadV1":
        if (
            self.chunk_ordinal < 0
            or not self.section_id
            or self.body_utf8_bytes < 1
            or self.context_utf8_bytes < 0
        ):
            raise ValueError("whole_filing_workload_invalid")
        return self

    @property
    def payload_utf8_bytes(self) -> int:
        return self.body_utf8_bytes + self.context_utf8_bytes


class WholeFilingWorkloadV1(_FrozenModel):
    schema_version: Literal["whole-filing-workload.v1"] = "whole-filing-workload.v1"
    snapshot_id: str
    snapshot_digest: str
    structural_document_digest: str
    accession: str
    form: Literal["10-K", "10-Q"]
    source_utf8_bytes: int
    normalized_utf8_bytes: int
    admissible_utf8_bytes: int
    section_count: int
    block_count: int
    chunks: tuple[WholeFilingChunkWorkloadV1, ...]

    @field_validator("snapshot_id", "snapshot_digest", "structural_document_digest")
    @classmethod
    def _digest(cls, value: str) -> str:
        if not _DIGEST_RE.fullmatch(value):
            raise ValueError("whole_filing_identity_invalid")
        return value

    @field_validator("accession")
    @classmethod
    def _accession(cls, value: str) -> str:
        if not _ACCESSION_RE.fullmatch(value):
            raise ValueError("whole_filing_identity_invalid")
        return value

    @model_validator(mode="after")
    def _coverage(self) -> "WholeFilingWorkloadV1":
        if (
            self.source_utf8_bytes < 1
            or self.normalized_utf8_bytes < 1
            or self.normalized_utf8_bytes > self.source_utf8_bytes
            or self.admissible_utf8_bytes < 1
            or self.section_count < 1
            or self.block_count < 1
            or not self.chunks
            or tuple(chunk.chunk_ordinal for chunk in self.chunks)
            != tuple(range(len(self.chunks)))
            or len({chunk.chunk_id for chunk in self.chunks}) != len(self.chunks)
            or sum(chunk.body_utf8_bytes for chunk in self.chunks)
            != self.admissible_utf8_bytes
        ):
            raise ValueError("whole_filing_coverage_invalid")
        return self


@dataclass(frozen=True)
class WholeFilingVerifiedCorpusV1:
    build: Any
    chunks: tuple[Any, ...]
    snapshots: tuple[Any, ...]
    filing_metadata: tuple[Any, ...]
    structural_documents: tuple[Any, ...]
    workloads: tuple[WholeFilingWorkloadV1, ...]


class WholeFilingWorkloadMaximaV1(_FrozenModel):
    source_utf8_bytes: int
    normalized_utf8_bytes: int
    admissible_utf8_bytes: int
    section_count: int
    block_count: int
    chunk_count: int
    chunk_payload_utf8_bytes: int
    filing_payload_utf8_bytes: int


class WholeFilingBatchProfileV1(_FrozenModel):
    batch_input_utf8_bytes: int
    max_batch_count: int
    max_map_calls: int


class WholeFilingCharacterizationResultV1(_FrozenModel):
    schema_version: Literal["whole-filing-characterization-result.v1"] = (
        "whole-filing-characterization-result.v1"
    )
    characterization_id: Literal["qr-02a-whole-filing-characterization.v1"] = (
        "qr-02a-whole-filing-characterization.v1"
    )
    router_policy_id: Literal["question-router-policy.v1"] = (
        "question-router-policy.v1"
    )
    filing_recognizer_policy_id: Literal["filing-summary-recognizer.v1"] = (
        "filing-summary-recognizer.v1"
    )
    filing_route_plan_digests: tuple[str, str]
    database_sha256: str
    build_id: str
    build_digest: str
    case_count: int
    form_counts: dict[Literal["10-K", "10-Q"], int]
    workloads: tuple[WholeFilingWorkloadV1, ...]
    observed_maxima: WholeFilingWorkloadMaximaV1
    coverage_ceilings: WholeFilingWorkloadMaximaV1
    candidate_batch_profiles: tuple[WholeFilingBatchProfileV1, ...]
    max_repair_calls: Literal[1] = 1
    coverage_decision: Literal["go_to_qr02b_complete_coverage"] = (
        "go_to_qr02b_complete_coverage"
    )
    summary_execution_decision: Literal["insufficient_evidence"] = (
        "insufficient_evidence"
    )
    missing_summary_execution_constraints: tuple[
        Literal[
            "batch_input_ceiling",
            "reduction_fan_in",
            "intermediate_output_ceiling",
            "final_output_ceiling",
        ],
        ...,
    ]
    result_digest: str

    @field_validator(
        "database_sha256",
        "build_id",
        "build_digest",
        "result_digest",
    )
    @classmethod
    def _digest(cls, value: str) -> str:
        if not _DIGEST_RE.fullmatch(value):
            raise ValueError("whole_filing_identity_invalid")
        return value

    @field_validator("filing_route_plan_digests")
    @classmethod
    def _route_digests(cls, value: tuple[str, str]) -> tuple[str, str]:
        if any(not _DIGEST_RE.fullmatch(item) for item in value):
            raise ValueError("whole_filing_identity_invalid")
        return value


def characterize_whole_filing_workloads(
    *,
    database_sha256: str,
    build_id: str,
    build_digest: str,
    workloads: tuple[WholeFilingWorkloadV1, ...],
) -> WholeFilingCharacterizationResultV1:
    route_plans = verify_filing_summary_characterization_route_contract()
    for value in (database_sha256, build_id, build_digest):
        if not _DIGEST_RE.fullmatch(value):
            raise ValueError("whole_filing_identity_invalid")
    ordered = tuple(
        sorted(workloads, key=lambda item: (item.form, item.accession, item.snapshot_id))
    )
    if (
        not ordered
        or {item.form for item in ordered} != {"10-K", "10-Q"}
        or len({item.snapshot_id for item in ordered}) != len(ordered)
    ):
        raise ValueError("whole_filing_cohort_invalid")
    maxima = WholeFilingWorkloadMaximaV1(
        source_utf8_bytes=max(item.source_utf8_bytes for item in ordered),
        normalized_utf8_bytes=max(item.normalized_utf8_bytes for item in ordered),
        admissible_utf8_bytes=max(item.admissible_utf8_bytes for item in ordered),
        section_count=max(item.section_count for item in ordered),
        block_count=max(item.block_count for item in ordered),
        chunk_count=max(len(item.chunks) for item in ordered),
        chunk_payload_utf8_bytes=max(
            chunk.payload_utf8_bytes for item in ordered for chunk in item.chunks
        ),
        filing_payload_utf8_bytes=max(
            sum(chunk.payload_utf8_bytes for chunk in item.chunks)
            for item in ordered
        ),
    )
    ceilings = WholeFilingWorkloadMaximaV1(
        **{
            field: _next_power_of_two(value)
            for field, value in maxima.model_dump().items()
        }
    )
    candidate_batch_profiles = _candidate_batch_profiles(
        ordered,
        minimum=ceilings.chunk_payload_utf8_bytes,
        maximum=ceilings.filing_payload_utf8_bytes,
    )
    values = {
        "schema_version": "whole-filing-characterization-result.v1",
        "characterization_id": "qr-02a-whole-filing-characterization.v1",
        "router_policy_id": "question-router-policy.v1",
        "filing_recognizer_policy_id": "filing-summary-recognizer.v1",
        "filing_route_plan_digests": tuple(
            plan.plan_digest for plan in route_plans
        ),
        "database_sha256": database_sha256,
        "build_id": build_id,
        "build_digest": build_digest,
        "case_count": len(ordered),
        "form_counts": {
            "10-K": sum(item.form == "10-K" for item in ordered),
            "10-Q": sum(item.form == "10-Q" for item in ordered),
        },
        "workloads": [item.model_dump(mode="json") for item in ordered],
        "observed_maxima": maxima.model_dump(mode="json"),
        "coverage_ceilings": ceilings.model_dump(mode="json"),
        "candidate_batch_profiles": [
            item.model_dump(mode="json") for item in candidate_batch_profiles
        ],
        "max_repair_calls": 1,
        "coverage_decision": "go_to_qr02b_complete_coverage",
        "summary_execution_decision": "insufficient_evidence",
        "missing_summary_execution_constraints": (
            "batch_input_ceiling",
            "reduction_fan_in",
            "intermediate_output_ceiling",
            "final_output_ceiling",
        ),
    }
    return WholeFilingCharacterizationResultV1(
        **values,
        result_digest=_digest(values),
    )


def verify_filing_summary_characterization_route_contract():
    from types import SimpleNamespace

    from stock_mates.research.policy import (
        QuestionCapabilityV1,
        QuestionRouteDispositionV1,
        QuestionRouteReasonCodeV1,
    )

    plans = (
        SimpleNamespace(
            router_policy_id="question-router-policy.v1",
            disposition=QuestionRouteDispositionV1.READY,
            capabilities=(QuestionCapabilityV1.SEC_FILING_SUMMARY,),
            reason_code=QuestionRouteReasonCodeV1.SEC_FILING_SUMMARY_SELECTED,
            plan_digest="60557d0b3c5552a9cdc98641f949568a1a993d1ae9f87f7cce68d2bcfc0d8a99",
        ),
        SimpleNamespace(
            router_policy_id="question-router-policy.v1",
            disposition=QuestionRouteDispositionV1.READY,
            capabilities=(QuestionCapabilityV1.SEC_FILING_SUMMARY,),
            reason_code=QuestionRouteReasonCodeV1.SEC_FILING_SUMMARY_SELECTED,
            plan_digest="7078df8d9e425838d8304970a4fa7ae2958e6d134a56e6df675bfdcff60540e1",
        )
    )
    if any(
        plan.router_policy_id != "question-router-policy.v1"
        or plan.disposition is not QuestionRouteDispositionV1.READY
        or plan.capabilities != (QuestionCapabilityV1.SEC_FILING_SUMMARY,)
        or plan.reason_code
        is not QuestionRouteReasonCodeV1.SEC_FILING_SUMMARY_SELECTED
        for plan in plans
    ):
        raise ValueError("whole_filing_route_contract_mismatch")
    return plans


def _next_power_of_two(value: int) -> int:
    if value < 1:
        raise ValueError("whole_filing_workload_invalid")
    return 1 << (value - 1).bit_length()


def _candidate_batch_profiles(
    workloads: tuple[WholeFilingWorkloadV1, ...],
    *,
    minimum: int,
    maximum: int,
) -> tuple[WholeFilingBatchProfileV1, ...]:
    profiles = []
    ceiling = minimum
    while ceiling <= maximum:
        maximum_batches = max(_batch_count(item, ceiling) for item in workloads)
        profiles.append(
            WholeFilingBatchProfileV1(
                batch_input_utf8_bytes=ceiling,
                max_batch_count=maximum_batches,
                max_map_calls=maximum_batches,
            )
        )
        ceiling *= 2
    return tuple(profiles)


def _batch_count(workload: WholeFilingWorkloadV1, ceiling: int) -> int:
    batches = 1
    current = 0
    for chunk in workload.chunks:
        payload = chunk.payload_utf8_bytes
        if payload > ceiling:
            raise ValueError("whole_filing_batch_envelope_invalid")
        if current and current + payload > ceiling:
            batches += 1
            current = 0
        current += payload
    return batches


def read_only_database_uri(path: Path) -> str:
    """SQLite file URI for an absolute path: percent-encoded, with a drive letter on Windows."""
    return f"{path.as_uri()}?mode=ro&immutable=1"


def load_whole_filing_workloads_from_database(
    *,
    database_path: Path,
    expected_database_sha256: str,
    expected_build_id: str,
    expected_build_digest: str,
    include_verified_corpus: bool = False,
) -> tuple[WholeFilingWorkloadV1, ...] | WholeFilingVerifiedCorpusV1:
    import sqlite3
    from stock_mates.retrieval.contracts import PolicyDecision
    from stock_mates.retrieval.document_index_v3 import verify_document_chunks_v3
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
        verify_sec_structural_document,
    )
    from stock_mates.storage.application_document_index_v3 import (
        ApplicationDocumentIndexV3Repository,
    )

    for value in (
        expected_database_sha256,
        expected_build_id,
        expected_build_digest,
    ):
        if not _DIGEST_RE.fullmatch(value):
            raise ValueError("whole_filing_identity_invalid")
    if not database_path.is_absolute():
        raise ValueError("whole_filing_database_path_invalid")
    try:
        resolved = database_path.resolve(strict=True)
    except (FileNotFoundError, OSError) as error:
        raise ValueError("whole_filing_database_unavailable") from error
    if not resolved.is_file():
        raise ValueError("whole_filing_database_path_invalid")
    if any(
        resolved.with_name(resolved.name + suffix).exists()
        for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ValueError("whole_filing_database_sidecar_present")
    if _file_sha256(resolved) != expected_database_sha256:
        raise ValueError("whole_filing_database_digest_mismatch")

    connection = sqlite3.connect(read_only_database_uri(resolved), uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        if connection.execute("PRAGMA query_only").fetchone() != (1,):
            raise ValueError("whole_filing_query_only_unavailable")
        repository = ApplicationDocumentIndexV3Repository(connection)
        build, chunks, _bindings = repository.load(expected_build_id)
        if (
            build.build_id != expected_build_id
            or build.build_digest != expected_build_digest
        ):
            raise ValueError("whole_filing_build_identity_mismatch")
        documents = repository.load_structural_documents(build.build_id)
        documents_by_snapshot = {item.snapshot_id: item for item in documents}
        if len(documents_by_snapshot) != len(documents):
            raise ValueError("whole_filing_build_integrity_failed")

        metadata_rows = connection.execute(
            "SELECT snapshot_id, schema_version, metadata_id, snapshot_digest, "
            "cik, accession, form, filing_date, report_date, acceptance_time, "
            "primary_document, media_type, metadata_digest "
            "FROM sec_primary_filing_v2 ORDER BY form, accession, snapshot_id"
        ).fetchall()
        workloads = []
        verified_snapshots = []
        verified_metadata = []
        verified_documents = []
        build_snapshot_ids = {item.snapshot_id for item in build.source_scope}
        metadata_by_snapshot = {
            row[0]: SecPrimaryFilingMetadataV2(
                **dict(zip(_PRIMARY_METADATA_COLUMNS, row, strict=True))
            )
            for row in metadata_rows
            if row[0] in build_snapshot_ids
        }
        if (
            set(documents_by_snapshot) != build_snapshot_ids
            or set(metadata_by_snapshot) != build_snapshot_ids
        ):
            raise ValueError("whole_filing_build_integrity_failed")
        for metadata in sorted(
            metadata_by_snapshot.values(),
            key=lambda item: (item.form, item.accession, item.snapshot_id),
        ):
            verify_sec_primary_filing_metadata(metadata)
            eligible = metadata.form in {"10-K", "10-Q"}
            if not eligible and not include_verified_corpus:
                continue
            document = documents_by_snapshot.get(metadata.snapshot_id)
            if document is None:
                raise ValueError("whole_filing_build_integrity_failed")
            snapshot = _load_snapshot(
                connection,
                metadata.snapshot_id,
                model=DocumentSnapshot,
                policy_model=DocumentSourcePolicySnapshot,
            )
            verify_document_snapshot(snapshot)
            verify_sec_primary_filing_snapshot_binding(metadata, snapshot)
            if snapshot.source_policy.internal_analysis is not PolicyDecision.ALLOWED:
                raise ValueError("whole_filing_policy_blocked")
            verify_sec_structural_document(snapshot, document)
            document_chunks = tuple(
                item for item in chunks if item.snapshot_id == snapshot.snapshot_id
            )
            verify_document_chunks_v3(
                document=document,
                chunks=document_chunks,
            )
            verified_snapshots.append(snapshot)
            verified_metadata.append(metadata)
            verified_documents.append(document)
            if not eligible:
                continue
            workloads.append(
                WholeFilingWorkloadV1(
                    snapshot_id=snapshot.snapshot_id,
                    snapshot_digest=snapshot.snapshot_digest,
                    structural_document_digest=document.document_digest,
                    accession=metadata.accession,
                    form=metadata.form,
                    source_utf8_bytes=len(snapshot.content.encode("utf-8")),
                    normalized_utf8_bytes=sum(
                        len(block.content.encode("utf-8"))
                        for block in document.blocks
                        if block.content
                    ),
                    admissible_utf8_bytes=sum(
                        len(chunk.body.encode("utf-8"))
                        for chunk in document_chunks
                    ),
                    section_count=len(document.sections),
                    block_count=len(document.blocks),
                    chunks=tuple(
                        WholeFilingChunkWorkloadV1(
                            chunk_id=chunk.chunk_id,
                            chunk_ordinal=chunk.chunk_ordinal,
                            section_id=chunk.section_id,
                            body_utf8_bytes=len(chunk.body.encode("utf-8")),
                            context_utf8_bytes=len(chunk.context.encode("utf-8")),
                        )
                        for chunk in document_chunks
                    ),
                )
            )
        if not workloads:
            raise ValueError("whole_filing_cohort_invalid")
        if include_verified_corpus:
            return WholeFilingVerifiedCorpusV1(
                build=build,
                chunks=chunks,
                snapshots=tuple(verified_snapshots),
                filing_metadata=tuple(verified_metadata),
                structural_documents=tuple(verified_documents),
                workloads=tuple(workloads),
            )
        return tuple(workloads)
    except sqlite3.Error as error:
        raise ValueError("whole_filing_database_invalid") from error
    finally:
        connection.close()


_PRIMARY_METADATA_COLUMNS = (
    "snapshot_id",
    "schema_version",
    "metadata_id",
    "snapshot_digest",
    "cik",
    "accession",
    "form",
    "filing_date",
    "report_date",
    "acceptance_time",
    "primary_document",
    "media_type",
    "metadata_digest",
)

_SNAPSHOT_COLUMNS = (
    "snapshot_id",
    "schema_version",
    "source_id",
    "document_id",
    "source_version_id",
    "subject_id",
    "subject_type",
    "published_at_utc",
    "captured_at_utc",
    "media_type",
    "source_url",
    "content",
    "content_digest",
    "policy_schema_version",
    "policy_id",
    "policy_review_version",
    "policy_review_status",
    "policy_storage",
    "policy_internal_analysis",
    "policy_derived_report_text",
    "policy_raw_redistribution",
    "policy_outbound_export",
    "snapshot_digest",
)


def _load_snapshot(connection, snapshot_id, *, model, policy_model):
    row = connection.execute(
        "SELECT " + ", ".join(_SNAPSHOT_COLUMNS) + " FROM document_snapshot "
        "WHERE snapshot_id = ?",
        (snapshot_id,),
    ).fetchone()
    if row is None:
        raise ValueError("whole_filing_snapshot_unavailable")
    values = dict(zip(_SNAPSHOT_COLUMNS, row, strict=True))
    policy = policy_model(
        schema_version=values.pop("policy_schema_version"),
        policy_id=values.pop("policy_id"),
        policy_review_version=values.pop("policy_review_version"),
        policy_review_status=values.pop("policy_review_status"),
        storage=values.pop("policy_storage"),
        internal_analysis=values.pop("policy_internal_analysis"),
        derived_report_text=values.pop("policy_derived_report_text"),
        raw_redistribution=values.pop("policy_raw_redistribution"),
        outbound_export=values.pop("policy_outbound_export"),
    )
    values["published_at"] = values.pop("published_at_utc")
    values["captured_at"] = values.pop("captured_at_utc")
    values["source_policy"] = policy
    return model(**values)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _digest(value: object) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(_RESULT_DOMAIN + encoded).hexdigest()
