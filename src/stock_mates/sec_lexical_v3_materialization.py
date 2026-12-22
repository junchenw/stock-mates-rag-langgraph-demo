"""Create-only application V3 materialization from a verified GR-01A admission."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from stock_mates import file_lock
from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.grounded_research.corpus_admission import (
    ADMISSION_ROOT,
    AcquisitionReceiptV1,
    CorpusAdmissionCandidateV1,
    CorpusAdmissionError,
    CorpusAdmissionManifestV1,
    CorpusAdmissionPlanV1,
    CorpusAdmissionPlanV2,
    InventoryArtifact,
    InventoryV1,
    OperationInventoryV1,
    OperationReceiptV1,
    parse_admission_plan,
    verify_admission,
)
from stock_mates.research.sec_freshness_preflight import LocalReadinessV1
from stock_mates.retrieval import document_index_v3, sec_structural_extraction
from stock_mates.retrieval.artifact_publication import PublishRefused, rename_directory
from stock_mates.retrieval.document_index_v3 import DocumentChunkV3
from stock_mates.retrieval.documents import DocumentSnapshot, build_document_snapshot
from stock_mates.retrieval.sec_8k_events import (
    SEC_8K_PARSER_VERSION,
    Sec8KDeclaration,
    build_sec_8k_declaration,
)
from stock_mates.retrieval.sec_item_1a import SEC_ITEM_1A_PARSER_VERSION
from stock_mates.retrieval.sec_10q_narrative import SEC_10Q_NARRATIVE_PARSER_VERSION
from stock_mates.retrieval.sec_filing_extraction import (
    GENERIC_EXTRACTOR_PROFILE,
    GENERIC_EXTRACTOR_VERSION,
    GenericDocumentSectionV1,
    SecFilingExtractionManifestV1,
    extract_sec_filing,
)
from stock_mates.retrieval.sec_primary_filing import (
    SecPrimaryFilingMetadataV2,
    build_sec_primary_filing_metadata,
)
from stock_mates.retrieval.sec_structural_extraction import SecStructuralDocumentV1
from stock_mates.sec_lexical_materialization import TypedRouteMappingError, materialize_sec_lexical_evidence
from stock_mates.storage.application_document_index_v3 import (
    ApplicationDocumentIndexV3Repository,
)
from stock_mates.storage.db import (
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.sec_filing_extraction import SecFilingExtractionRepository
from stock_mates.storage.sec_primary_filing import SecPrimaryFilingMetadataV2Repository

if TYPE_CHECKING:
    from stock_mates.config import Settings

DATABASE_NAME = "application-v3.sqlite3"
RECEIPT_NAME = "application-v3-materialization-receipt-v1.json"
_RECEIPT_DOMAIN = b"stock-mates:application-v3-materialization-receipt:v1\0"
_INPUT_KEY_DOMAIN = b"stock-mates:application-v3-input-key:v1\0"
ALLOWLISTED_FORMS = frozenset({"10-K", "10-Q", "8-K", "8-K/A"})
BINDINGS_DIRECTORY = "bindings"
LOCKS_DIRECTORY = ".locks"
# Reuse is compatible only when every processing step that shapes saved rows is unchanged.
PROCESSING_VERSIONS = {
    "materialization": "application-v3-incremental.v1",
    "generic_extractor": GENERIC_EXTRACTOR_VERSION,
    "generic_extractor_profile": GENERIC_EXTRACTOR_PROFILE,
    "item_1a_parser": SEC_ITEM_1A_PARSER_VERSION,
    "10q_narrative_parser": SEC_10Q_NARRATIVE_PARSER_VERSION,
    "8k_parser": SEC_8K_PARSER_VERSION,
    "structural_extractor": sec_structural_extraction.STRUCTURAL_EXTRACTOR_VERSION,
    "annual_layout_extractor": sec_structural_extraction.ANNUAL_LAYOUT_EXTRACTOR_VERSION,
    "linked_annual_extractor": sec_structural_extraction.LINKED_ANNUAL_EXTRACTOR_VERSION,
    "visible_exclusion": sec_structural_extraction.VISIBLE_EXCLUSION_VERSION,
    "source_location": sec_structural_extraction.SOURCE_LOCATION_VERSION,
    "chunker": document_index_v3.CHUNKER_VERSION,
    "sentence_splitter": document_index_v3.SENTENCE_SPLITTER_VERSION,
    "normalization": document_index_v3.NORMALIZATION_VERSION,
    "context_renderer": document_index_v3.CONTEXT_RENDERER_VERSION,
}


class ApplicationV3MaterializationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ApplicationV3MaterializationReceiptV1(_FrozenModel):
    schema_version: Literal["application-v3-materialization-receipt.v1"] = (
        "application-v3-materialization-receipt.v1"
    )
    plan_digest: str
    admission_manifest_digest: str
    inventory_sha256: str
    forms: tuple[str, ...]
    document_count: int
    build_id: str
    build_digest: str
    database_sha256: str

    @field_validator(
        "plan_digest",
        "admission_manifest_digest",
        "inventory_sha256",
        "build_id",
        "build_digest",
        "database_sha256",
    )
    @classmethod
    def _digest(cls, value: str) -> str:
        if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
            raise ValueError("digest fields must be lowercase sha256 hex")
        return value


class ApplicationV3BindingV1(_FrozenModel):
    """Create-only link from one admission input to the verified build it resolved to."""

    schema_version: Literal["application-v3-binding.v1"] = "application-v3-binding.v1"
    input_key: str
    plan_digest: str
    admission_manifest_digest: str
    forms: tuple[str, ...]
    ciks: tuple[str, ...]
    scope_key: str
    processing_versions: dict[str, str]
    receipt_digest: str
    build_id: str
    published_at: str
    reused_from: str | None


class ApplicationV3MaterializationResult(_FrozenModel):
    directory: Path
    receipt_digest: str
    receipt: ApplicationV3MaterializationReceiptV1
    reused: bool = False
    binding: ApplicationV3BindingV1 | None = None
    processed_snapshot_ids: tuple[str, ...] = ()
    reused_snapshot_ids: tuple[str, ...] = ()
    storage: dict[str, int | None] = {}
    retention: dict[str, object] | None = None
    skipped_accessions: tuple[str, ...] = ()


# Opt-in (#1013 report preparation): an admitted 8-K whose typed sections cannot be
# mapped to unique structural blocks is left out of the build instead of failing the
# whole issuer. Every other form and every other error still fails closed. The policy
# is part of the binding input, so strict and skipping builds never share a binding.
UNMAPPABLE_8K_POLICY = {"unmappable_8k": "skip.v1"}
# Switch (#1552, on by default since the 2026-12-15 switch-on): new 10-Q documents read MD&A headings (extractor 10q-mda.v6, #1562). The key joins the
# binding input and the reuse check, so v1 and v6 builds never share a binding or each other's documents.
# Its chunks pack short MD&A sections (#1558), so the packing version joins the key too: a stale unpacked v6 build is
# never reused.
MDA_HEADINGS_POLICY = {"mda_headings_extractor": sec_structural_extraction.MDA_HEADINGS_EXTRACTOR_VERSION,
                       "mda_packing": document_index_v3.MDA_PACKING_VERSION}


def processing_versions(*, mda_headings: bool = False) -> dict[str, str]:
    """Today's processing versions, with the MD&A headings key when the switch is on."""
    return {**PROCESSING_VERSIONS, **(MDA_HEADINGS_POLICY if mda_headings else {})}
_SKIPPABLE_FORMS = frozenset({"8-K", "8-K/A"})


def materialize_application_v3(
    *,
    corpus_root: Path,
    plan_relative_path: str,
    expected_plan_digest: str,
    expected_admission_manifest_digest: str,
    output_parent: Path,
    forms: frozenset[str] | None = None,
    reuse_from: Path | None = None,
    expected_reuse_receipt_digest: str | None = None,
    retention_settings: Settings | None = None,
    clock: Callable[[], datetime] | None = None,
    skip_unmappable_8k: bool = False,
    mda_headings: bool = False,
) -> ApplicationV3MaterializationResult:
    """Create, or reuse, a verified external application V3 database for one admission.

    Equal inputs resolve through a create-only binding. With a verified prior build,
    only new or incompatible snapshots are extracted and chunked; every published
    database is still complete and immutable.
    """

    selected_forms = forms if forms is not None else ALLOWLISTED_FORMS
    if not selected_forms or not selected_forms.issubset(ALLOWLISTED_FORMS):
        raise ApplicationV3MaterializationError(
            "forms_invalid", "Materialization forms must be a non-empty admitted subset."
        )
    if (reuse_from is None) != (expected_reuse_receipt_digest is None):
        raise ApplicationV3MaterializationError(
            "reuse_arguments_invalid",
            "A reuse source needs both its directory and its receipt digest.",
        )
    try:
        root = corpus_root.resolve(strict=True)
        parent = output_parent.resolve(strict=True)
    except FileNotFoundError as error:
        raise ApplicationV3MaterializationError(
            "input_path_missing",
            "A required materialization input path is missing.",
        ) from error
    if not parent.is_dir():
        raise ApplicationV3MaterializationError(
            "output_parent_invalid", "The materialization output parent must be a directory."
        )
    _reject_inside_repository(parent)

    try:
        verification = verify_admission(
            root,
            plan_relative_path=plan_relative_path,
            expected_plan_digest=expected_plan_digest,
        )
    except CorpusAdmissionError as error:
        raise ApplicationV3MaterializationError(error.code, str(error)) from error
    if verification.manifest_digest != expected_admission_manifest_digest:
        raise ApplicationV3MaterializationError(
            "admission_manifest_digest_mismatch",
            "The admission manifest digest does not match.",
        )
    try:
        plan = _load_plan(root, plan_relative_path)
        admission = _load_admission(root, expected_plan_digest)
        artifacts = _load_inventory_by_role(root, plan)
        aliases = _load_issuer_aliases(root, plan)
    except ApplicationV3MaterializationError:
        raise
    except CorpusAdmissionError as error:
        raise ApplicationV3MaterializationError(error.code, str(error)) from error
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ApplicationV3MaterializationError(
            "input_invalid",
            "Materialization inputs failed validation.",
        ) from error

    now = clock or (lambda: datetime.now(timezone.utc))
    sorted_forms = tuple(sorted(selected_forms))
    ciks = tuple(sorted({
        entry.candidate.cik for entry in admission.entries
        if entry.disposition == "admitted" and entry.candidate.form in selected_forms
    }))
    versions = {**processing_versions(mda_headings=mda_headings),
                **(UNMAPPABLE_8K_POLICY if skip_unmappable_8k else {})}
    input_key = _input_key(expected_plan_digest, expected_admission_manifest_digest, sorted_forms,
                           versions)
    with parent_lock(parent):
        bound = _bound_result(
            parent, input_key, plan_digest=expected_plan_digest,
            admission_digest=expected_admission_manifest_digest, forms=sorted_forms,
            versions=versions)
        if bound is not None:
            return bound
        prior = None
        if reuse_from is not None and expected_reuse_receipt_digest is not None:
            prior = _load_prior_build(parent, reuse_from, expected_reuse_receipt_digest,
                                      expected_versions=processing_versions(mda_headings=mda_headings))
        prepared = tuple(
            _prepare_candidate(root, plan=plan, candidate=entry.candidate,
                               artifacts=artifacts, issuers=aliases)
            for entry in sorted(admission.entries, key=lambda item: item.candidate.candidate_id)
            if entry.disposition == "admitted" and entry.candidate.form in selected_forms
        )
        if not prepared:
            raise ApplicationV3MaterializationError(
                "no_eligible_filings",
                "SEC lexical materialization requires eligible filings.",
            )
        reusable = {
            item.snapshot.snapshot_id
            for item in prepared
            if prior is not None and prior.compatible(item)
        }
        source_bytes = sum(item.primary.byte_count for item in prepared)

        def binding_for(receipt_digest: str, build_id: str) -> ApplicationV3BindingV1:
            return ApplicationV3BindingV1(
                input_key=input_key, plan_digest=expected_plan_digest,
                admission_manifest_digest=expected_admission_manifest_digest,
                forms=sorted_forms, ciks=ciks, scope_key=_scope_key(ciks, sorted_forms),
                processing_versions=versions, receipt_digest=receipt_digest,
                build_id=build_id, published_at=_utc(now()),
                reused_from=prior.receipt_digest if prior is not None else None,
            )

        if (
            prior is not None
            and prior.binding.forms == sorted_forms
            and reusable == set(prior.documents)
            and len(reusable) == len(prepared)
        ):
            binding = binding_for(prior.receipt_digest, prior.receipt.build_id)
            _write_binding(parent, binding)
            return ApplicationV3MaterializationResult(
                directory=prior.directory, receipt_digest=prior.receipt_digest,
                receipt=prior.receipt, reused=True, binding=binding,
                reused_snapshot_ids=tuple(sorted(reusable)),
                storage={"retained_source_bytes": source_bytes,
                         "database_bytes": (prior.directory / DATABASE_NAME).stat().st_size,
                         "temporary_bytes_at_publish": 0, "copied_chunk_rows": 0,
                         "copied_chunk_json_bytes": 0},
            )
        skipped: list[str] = []
        while True:
            try:
                result = _publish_new_build(
                    parent=parent, plan=plan, admission=admission, prepared=prepared,
                    prior=prior, reusable=reusable, forms=selected_forms, mda_headings=mda_headings,
                    expected_plan_digest=expected_plan_digest,
                    expected_admission_manifest_digest=expected_admission_manifest_digest,
                )
                break
            except TypedRouteMappingError as error:
                failing = next((item for item in prepared
                                if item.snapshot.snapshot_id == error.snapshot_id), None)
                if (not skip_unmappable_8k or failing is None
                        or failing.filing_metadata.form not in _SKIPPABLE_FORMS):
                    raise ApplicationV3MaterializationError(
                        "typed_route_mapping_failed",
                        "A filing's typed sections could not be mapped uniquely.") from error
                skipped.append(failing.filing_metadata.accession)
                prepared = tuple(item for item in prepared if item is not failing)
                reusable.discard(error.snapshot_id)
                if not prepared:
                    raise ApplicationV3MaterializationError(
                        "no_eligible_filings", "SEC lexical materialization requires eligible filings.",
                    ) from error
        result = result.model_copy(update={"skipped_accessions": tuple(sorted(skipped))})
        binding = binding_for(result.receipt_digest, result.receipt.build_id)
        _write_binding(parent, binding)
        storage = dict(result.storage, retained_source_bytes=source_bytes)
        retention = None
        if retention_settings is not None:
            retention = _run_retention(parent, retention_settings, result.receipt_digest)
        return result.model_copy(update={
            "binding": binding, "storage": storage, "retention": retention})


def _publish_new_build(
    *,
    parent: Path,
    plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2,
    admission: CorpusAdmissionManifestV1,
    prepared: tuple[_PreparedCandidate, ...],
    prior: _PriorBuild | None,
    reusable: set[str],
    forms: frozenset[str],
    mda_headings: bool,
    expected_plan_digest: str,
    expected_admission_manifest_digest: str,
) -> ApplicationV3MaterializationResult:
    temporary = parent / f".tmp-application-v3-{uuid4().hex}"
    temporary.mkdir(mode=0o700)
    database_path = temporary / DATABASE_NAME
    try:
        build = _build_database(
            database_path=database_path,
            prepared=prepared,
            prior=prior,
            reusable=reusable,
            forms=forms,
            mda_headings=mda_headings,
        )
        database_sha256 = hashlib.sha256(database_path.read_bytes()).hexdigest()
        receipt = ApplicationV3MaterializationReceiptV1(
            plan_digest=expected_plan_digest,
            admission_manifest_digest=expected_admission_manifest_digest,
            inventory_sha256=plan.inventory_sha256,
            forms=tuple(sorted(forms)),
            document_count=_count_admitted(admission, forms),
            build_id=build.build_id,
            build_digest=build.build_digest,
            database_sha256=database_sha256,
        )
        receipt_bytes = _receipt_bytes(receipt)
        receipt_digest = hashlib.sha256(_RECEIPT_DOMAIN + receipt_bytes).hexdigest()
        receipt_path = temporary / RECEIPT_NAME
        with receipt_path.open("xb") as handle:
            handle.write(receipt_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        storage = _database_storage(database_path, reusable)
        storage["temporary_bytes_at_publish"] = tree_bytes(temporary)
        final = parent / receipt_digest
        if final.exists():
            # A rebuild under new processing versions that reproduced a published build byte for byte (the
            # receipt digest covers the database) is that build (#1523); anything else at the path refuses.
            try:
                verify_application_v3(directory=final, expected_receipt_digest=receipt_digest)
            except ApplicationV3MaterializationError:
                raise ApplicationV3MaterializationError(
                    "output_exists", "The materialization output already exists."
                ) from None
            shutil.rmtree(temporary, ignore_errors=True)
            return ApplicationV3MaterializationResult(
                directory=final, receipt_digest=receipt_digest, receipt=receipt,
                processed_snapshot_ids=tuple(sorted(
                    item.snapshot.snapshot_id for item in prepared
                    if item.snapshot.snapshot_id not in reusable)),
                reused_snapshot_ids=tuple(sorted(reusable)), storage=storage)
        try:
            rename_directory(temporary, final)
        except PublishRefused as error:
            if final.exists():
                raise ApplicationV3MaterializationError(
                    "output_exists", "The materialization output already exists."
                ) from None
            raise ApplicationV3MaterializationError(
                error.code,
                "The materialization output could not be published: a file is in use or access is denied.",
            ) from error
        except OSError as error:
            if final.exists():
                raise ApplicationV3MaterializationError(
                    "output_exists", "The materialization output already exists."
                ) from None
            raise ApplicationV3MaterializationError(
                "output_write_failed",
                "The materialization output could not be published.",
            ) from error
        return ApplicationV3MaterializationResult(
            directory=final,
            receipt_digest=receipt_digest,
            receipt=receipt,
            processed_snapshot_ids=tuple(sorted(
                item.snapshot.snapshot_id for item in prepared
                if item.snapshot.snapshot_id not in reusable)),
            reused_snapshot_ids=tuple(sorted(reusable)),
            storage=storage,
        )
    except Exception:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        raise


def verify_application_v3(
    *,
    directory: Path,
    expected_receipt_digest: str,
) -> ApplicationV3MaterializationReceiptV1:
    try:
        root, database_path, receipt = load_verified_application_v3_files(
            directory=directory,
            expected_receipt_digest=expected_receipt_digest,
        )
    except ApplicationV3MaterializationError:
        raise
    except FileNotFoundError as error:
        raise ApplicationV3MaterializationError(
            "input_path_missing",
            "A required materialization input path is missing.",
        ) from error
    del root
    engine = create_engine_for_path(database_path)
    try:
        session = create_session_factory(engine)()
        try:
            connection = session.connection().connection.driver_connection
            build, chunks, bindings = ApplicationDocumentIndexV3Repository(
                connection
            ).load(receipt.build_id)
            if (
                build.build_id != receipt.build_id
                or build.build_digest != receipt.build_digest
                or not chunks
            ):
                raise ApplicationV3MaterializationError(
                    "materialization_integrity_failed",
                    "The materialization output failed integrity verification.",
                )
            del bindings
            return receipt
        finally:
            session.close()
    finally:
        engine.dispose()


def load_verified_application_v3_files(
    *,
    directory: Path,
    expected_receipt_digest: str,
) -> tuple[Path, Path, ApplicationV3MaterializationReceiptV1]:
    root = directory.resolve(strict=True)
    if root.name != expected_receipt_digest:
        raise ApplicationV3MaterializationError(
            "materialization_directory_mismatch",
            "The materialization directory identity does not match.",
        )
    receipt_path = root / RECEIPT_NAME
    database_path = root / DATABASE_NAME
    for suffix in ("-wal", "-shm"):
        if Path(f"{database_path}{suffix}").exists():
            raise ApplicationV3MaterializationError(
                "unexpected_sqlite_sidecar",
                "The materialization has an unexpected SQLite sidecar.",
            )
    try:
        receipt_bytes = receipt_path.read_bytes()
        receipt = ApplicationV3MaterializationReceiptV1.model_validate_json(
            receipt_bytes
        )
        if hashlib.sha256(_RECEIPT_DOMAIN + receipt_bytes).hexdigest() != (
            expected_receipt_digest
        ):
            raise ApplicationV3MaterializationError(
                "receipt_digest_mismatch",
                "The materialization receipt digest does not match.",
            )
        if hashlib.sha256(database_path.read_bytes()).hexdigest() != (
            receipt.database_sha256
        ):
            raise ApplicationV3MaterializationError(
                "database_digest_mismatch",
                "The materialization database digest does not match.",
            )
        return root, database_path, receipt
    except ApplicationV3MaterializationError:
        raise
    except Exception as error:
        raise ApplicationV3MaterializationError(
            "materialization_integrity_failed",
            "The materialization output failed integrity verification.",
        ) from error


@dataclass(frozen=True)
class _PreparedCandidate:
    """Cheap, deterministic identity of one admitted filing before extraction."""

    primary: InventoryArtifact
    snapshot: DocumentSnapshot
    filing_metadata: SecPrimaryFilingMetadataV2
    declaration: Sec8KDeclaration | None


@dataclass(frozen=True)
class _SavedSnapshot:
    snapshot: DocumentSnapshot
    filing_metadata: SecPrimaryFilingMetadataV2
    manifest: SecFilingExtractionManifestV1
    sections: tuple[GenericDocumentSectionV1, ...]


@dataclass(frozen=True)
class _PriorBuild:
    directory: Path
    receipt_digest: str
    receipt: ApplicationV3MaterializationReceiptV1
    binding: ApplicationV3BindingV1
    documents: Mapping[str, SecStructuralDocumentV1]
    chunks: Mapping[str, tuple[DocumentChunkV3, ...]]
    saved: Mapping[str, _SavedSnapshot]

    def compatible(self, item: _PreparedCandidate) -> bool:
        """Reuse needs identical content, policy, metadata and declaration, never accession alone."""
        saved = self.saved.get(item.snapshot.snapshot_id)
        return (
            saved is not None
            and item.snapshot.snapshot_id in self.documents
            and saved.snapshot == item.snapshot
            and saved.filing_metadata == item.filing_metadata
            and saved.manifest.typed_declaration == item.declaration
        )


def _build_database(
    *,
    database_path: Path,
    prepared: tuple[_PreparedCandidate, ...],
    prior: _PriorBuild | None,
    reusable: set[str],
    forms: frozenset[str],
    mda_headings: bool = False,
):
    engine = create_engine_for_path(database_path)
    init_database(engine)
    session = create_session_factory(engine)()
    try:
        with session.begin():
            precomputed = {}
            for item in prepared:
                snapshot_id = item.snapshot.snapshot_id
                if prior is not None and snapshot_id in reusable:
                    saved = prior.saved[snapshot_id]
                    DocumentSnapshotRepository(session).save(saved.snapshot)
                    SecPrimaryFilingMetadataV2Repository(session).save(saved.filing_metadata)
                    SecFilingExtractionRepository(session).save(saved.manifest, saved.sections)
                    precomputed[snapshot_id] = (prior.documents[snapshot_id], prior.chunks[snapshot_id])
                else:
                    _persist_candidate(session, item)
            build = materialize_sec_lexical_evidence(
                session, forms=forms, precomputed=precomputed, mda_headings=mda_headings)
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        return build
    finally:
        session.close()
        engine.dispose()


def _prepare_candidate(
    root: Path,
    *,
    plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2,
    candidate: CorpusAdmissionCandidateV1,
    artifacts: dict[str, InventoryArtifact],
    issuers: dict[str, str],
) -> _PreparedCandidate:
    primary = artifacts.get(candidate.artifact_role)
    if primary is None:
        raise ApplicationV3MaterializationError(
            "primary_artifact_missing", "An admitted primary artifact is missing."
        )
    submissions_role = f"issuers/CIK{candidate.cik}/submissions"
    submissions = artifacts.get(submissions_role)
    if submissions is None:
        raise ApplicationV3MaterializationError(
            "submissions_artifact_missing",
            "Retained Submissions metadata is missing.",
        )
    submission_artifacts = (submissions,) + tuple(
        artifacts[role]
        for role in sorted(artifacts)
        if role.startswith(f"{submissions_role}-history/")
    )
    metadata = _resolve_submission_metadata(root, submission_artifacts, candidate)
    symbol = issuers.get(candidate.cik)
    if symbol is None:
        raise ApplicationV3MaterializationError(
            "issuer_alias_missing", "An acquisition issuer alias is missing."
        )
    content = _verified_artifact_bytes(root, primary)
    captured_at = _parse_datetime(primary.acquired_at, "captured_at_invalid")
    acceptance_time = _parse_datetime(
        metadata["acceptance_time"], "acceptance_time_invalid"
    )
    filing = SecFiling(
        symbol=symbol,
        cik=candidate.cik,
        form_type=candidate.form,
        accession_number=candidate.accession,
        filing_date=candidate.filing_date,
        report_date=_parse_report_date(metadata["report_date"]),
        acceptance_datetime=acceptance_time,
        primary_document=candidate.primary_filename,
        metadata=ProviderMetadata(
            provider="sec_edgar",
            source="gr-01a-retained-admission",
            fetched_at=captured_at,
        ),
    )
    snapshot = build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id=candidate.cik,
        document_id=(
            f"sec-edgar:{candidate.cik}:{candidate.accession}:"
            f"{candidate.form.lower()}:primary"
        ),
        source_version_id=candidate.accession,
        published_at=acceptance_time,
        captured_at=captured_at,
        media_type=candidate.media_type,
        source_url=candidate.source_url,
        content=content.decode("utf-8"),
        source_policy=plan.source_policy,
    )
    filing_metadata = build_sec_primary_filing_metadata(
        snapshot=snapshot, filing=filing
    )
    declaration = None
    if candidate.form in {"8-K", "8-K/A"}:
        try:
            declaration = build_sec_8k_declaration(filing, items=metadata["items"])
        except ValueError as error:
            raise ApplicationV3MaterializationError(
                "item_declaration_invalid",
                "A retained SEC item declaration is invalid.",
            ) from error
    return _PreparedCandidate(
        primary=primary, snapshot=snapshot, filing_metadata=filing_metadata,
        declaration=declaration)


def _persist_candidate(session: Session, item: _PreparedCandidate) -> None:
    extraction, generic_sections = extract_sec_filing(
        item.snapshot,
        item.filing_metadata,
        declaration=item.declaration,
    )
    DocumentSnapshotRepository(session).save(item.snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save(item.filing_metadata)
    SecFilingExtractionRepository(session).save(extraction, generic_sections)


def _load_prior_build(parent: Path, directory: Path, receipt_digest: str, *,
                      expected_versions: Mapping[str, str] = PROCESSING_VERSIONS) -> _PriorBuild | None:
    """Verified prior rows, or None when processing versions changed; tampering fails closed."""
    try:
        root, database_path, receipt = load_verified_application_v3_files(
            directory=directory, expected_receipt_digest=receipt_digest)
        if root.parent != parent:
            raise ApplicationV3MaterializationError(
                "reuse_source_invalid", "The reuse source is outside the output parent.")
        bindings = [item for item in load_bindings(parent) if item.receipt_digest == receipt_digest]
        if not bindings or any(item.build_id != receipt.build_id for item in bindings):
            raise ApplicationV3MaterializationError(
                "reuse_source_invalid", "The reuse source has no matching binding.")
    except ApplicationV3MaterializationError as error:
        raise ApplicationV3MaterializationError(
            "reuse_source_invalid", "The reuse source failed verification.") from error
    except Exception as error:
        raise ApplicationV3MaterializationError(
            "reuse_source_invalid", "The reuse source failed verification.") from error
    binding = max(bindings, key=lambda item: (item.published_at, item.input_key))
    # The skip policy decides membership, not processing; reuse needs equal processing versions.
    if any({k: v for k, v in item.processing_versions.items() if k not in UNMAPPABLE_8K_POLICY}
           != expected_versions for item in bindings):
        return None
    engine = _read_only_engine(database_path)
    try:
        session = create_session_factory(engine)()
        try:
            connection = session.connection().connection.driver_connection
            repository = ApplicationDocumentIndexV3Repository(connection)
            build, chunks, _bindings = repository.load(receipt.build_id)
            if build.build_digest != receipt.build_digest:
                raise ValueError("prior build digest")
            documents = {item.snapshot_id: item for item in repository.load_structural_documents(build.build_id)}
            extraction = SecFilingExtractionRepository(session)
            saved = {}
            for manifest_id in extraction.list_manifest_ids_for_forms(ALLOWLISTED_FORMS):
                manifest, sections = extraction.load(manifest_id)
                saved[manifest.snapshot_id] = _SavedSnapshot(
                    snapshot=DocumentSnapshotRepository(session).load(manifest.snapshot_id),
                    filing_metadata=SecPrimaryFilingMetadataV2Repository(session).load(manifest.snapshot_id),
                    manifest=manifest, sections=sections)
        finally:
            session.close()
    except Exception as error:
        raise ApplicationV3MaterializationError(
            "reuse_source_invalid", "The reuse source failed verification.") from error
    finally:
        engine.dispose()
    return _PriorBuild(
        directory=root, receipt_digest=receipt_digest, receipt=receipt, binding=binding,
        documents=documents,
        chunks={key: tuple(item for item in chunks if item.snapshot_id == key) for key in documents},
        saved=saved)


def _read_only_engine(database_path: Path):
    """Open a sealed database without creating sidecars or changing its bytes."""
    uri = f"{database_path.as_uri()}?mode=ro&immutable=1"
    return create_engine(
        "sqlite://", creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False))


def _input_key(plan_digest: str, admission_digest: str, forms: tuple[str, ...],
               versions: Mapping[str, str] = PROCESSING_VERSIONS) -> str:
    payload = json.dumps(
        {"plan_digest": plan_digest, "admission_manifest_digest": admission_digest,
         "forms": list(forms), "processing_versions": dict(versions)},
        sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(_INPUT_KEY_DOMAIN + payload).hexdigest()


def _scope_key(ciks: tuple[str, ...], forms: tuple[str, ...]) -> str:
    payload = json.dumps({"ciks": list(ciks), "forms": list(forms)}, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@contextmanager
def parent_lock(parent: Path) -> Iterator[None]:
    """Serialize preparations and retention under one output parent.

    An equivalent waiter then finds the binding, and retention never removes a
    build that a running preparation is about to bind.
    """
    path = parent / LOCKS_DIRECTORY / "output-parent.lock"
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        file_lock.lock(handle.fileno())
        try:
            yield
        finally:
            file_lock.unlock(handle.fileno())


def load_bindings(parent: Path) -> tuple[ApplicationV3BindingV1, ...]:
    """Every binding under the output parent; any unreadable binding fails closed."""
    directory = parent / BINDINGS_DIRECTORY
    if not directory.exists():
        return ()
    bindings = []
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix != ".json":
            raise ApplicationV3MaterializationError(
                "binding_invalid", "A materialization binding is invalid.")
        try:
            binding = ApplicationV3BindingV1.model_validate_json(path.read_bytes())
        except Exception as error:
            raise ApplicationV3MaterializationError(
                "binding_invalid", "A materialization binding is invalid.") from error
        if path.stem != binding.input_key:
            raise ApplicationV3MaterializationError(
                "binding_invalid", "A materialization binding is invalid.")
        bindings.append(binding)
    return tuple(bindings)


def binding_matches_receipt(
    binding: ApplicationV3BindingV1, receipt: ApplicationV3MaterializationReceiptV1
) -> bool:
    """A binding names its own build, or the prior build it reused unchanged."""
    return receipt.build_id == binding.build_id and (
        (receipt.plan_digest, receipt.admission_manifest_digest)
        == (binding.plan_digest, binding.admission_manifest_digest)
        or binding.reused_from == binding.receipt_digest
    )


def _bound_result(
    parent: Path,
    input_key: str,
    *,
    plan_digest: str,
    admission_digest: str,
    forms: tuple[str, ...],
    versions: Mapping[str, str] = PROCESSING_VERSIONS,
) -> ApplicationV3MaterializationResult | None:
    path = parent / BINDINGS_DIRECTORY / f"{input_key}.json"
    if not path.exists():
        return None
    try:
        binding = ApplicationV3BindingV1.model_validate_json(path.read_bytes())
        if (binding.input_key, binding.plan_digest, binding.admission_manifest_digest,
                binding.forms, binding.processing_versions) != (
                input_key, plan_digest, admission_digest, forms, dict(versions)):
            raise ValueError("binding input")
        receipt = verify_application_v3(
            directory=parent / binding.receipt_digest,
            expected_receipt_digest=binding.receipt_digest)
        if not binding_matches_receipt(binding, receipt):
            raise ValueError("binding build")
    except Exception as error:
        raise ApplicationV3MaterializationError(
            "binding_invalid", "A materialization binding is invalid.") from error
    return ApplicationV3MaterializationResult(
        directory=parent / binding.receipt_digest, receipt_digest=binding.receipt_digest,
        receipt=receipt, reused=True, binding=binding)


def _write_binding(parent: Path, binding: ApplicationV3BindingV1) -> None:
    directory = parent / BINDINGS_DIRECTORY
    directory.mkdir(mode=0o700, exist_ok=True)
    content = json.dumps(binding.model_dump(mode="json"), sort_keys=True, indent=2).encode() + b"\n"
    with (directory / f"{binding.input_key}.json").open("xb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ApplicationV3MaterializationError("clock_invalid", "The clock must be timezone-aware.")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def tree_bytes(path: Path) -> int:
    """Apparent bytes of regular files below path, without following links."""
    total = 0
    for current, _directories, files in os.walk(path):
        for name in files:
            try:
                info = os.lstat(os.path.join(current, name))
            except FileNotFoundError:
                continue  # A concurrent temporary directory moved; it is not retained.
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def _database_storage(database_path: Path, reusable: set[str]) -> dict[str, int | None]:
    """Measured sizes of one sealed database; FTS bytes need SQLite dbstat."""
    connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
    try:
        chunk_bytes = connection.execute(
            "SELECT COALESCE(SUM(length(CAST(chunk_json AS BLOB))), 0) FROM application_document_chunk_v3"
        ).fetchone()[0]
        marks = ",".join("?" for _ in reusable)
        copied_rows, copied_bytes = (0, 0)
        if reusable:
            copied_rows, copied_bytes = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(length(CAST(chunk_json AS BLOB))), 0) "
                f"FROM application_document_chunk_v3 WHERE snapshot_id IN ({marks})",
                tuple(sorted(reusable))).fetchone()
        try:
            fts_bytes = connection.execute(
                "SELECT COALESCE(SUM(pgsize), 0) FROM dbstat "
                "WHERE name LIKE 'application_document_chunk_v3_fts%'").fetchone()[0]
        except sqlite3.Error:
            fts_bytes = None
    finally:
        connection.close()
    return {
        "database_bytes": database_path.stat().st_size,
        "chunk_json_bytes": chunk_bytes,
        "fts_bytes": fts_bytes,
        "copied_chunk_rows": copied_rows,
        "copied_chunk_json_bytes": copied_bytes,
    }


def _run_retention(parent: Path, settings: Settings, new_receipt_digest: str) -> dict[str, object]:
    """Automatic cleanup after a new build, under the caller's parent lock.

    A failure is reported in the result and never unpublishes that build.
    """
    from stock_mates.sec_lexical_v3_retention import RetentionError, apply_retention_locked, plan_retention

    try:
        plan = plan_retention(parent, settings=settings, protect_receipt_digests=(new_receipt_digest,))
        return apply_retention_locked(parent, plan, settings=settings,
                                      protect_receipt_digests=(new_receipt_digest,)).model_dump(mode="json")
    except RetentionError as error:
        return {"status": "skipped", "code": error.code}
    except Exception:
        return {"status": "failed", "code": "retention_failed"}


def application_v3_readiness(
    raw: LocalReadinessV1,
    *,
    corpus_root: Path,
    plan_relative_path: str,
    expected_plan_digest: str,
    directory: Path,
    expected_receipt_digest: str,
) -> LocalReadinessV1:
    """Add verified admission, extraction and V3 membership to raw-only readiness."""
    root = corpus_root.resolve(strict=True)
    try:
        verify_admission(root, plan_relative_path=plan_relative_path,
                         expected_plan_digest=expected_plan_digest)
        admission = _load_admission(root, expected_plan_digest)
    except CorpusAdmissionError as error:
        raise ApplicationV3MaterializationError(error.code, str(error)) from error
    admitted = {entry.candidate.accession for entry in admission.entries if entry.disposition == "admitted"}
    try:
        _root, database_path, receipt = load_verified_application_v3_files(
            directory=directory, expected_receipt_digest=expected_receipt_digest)
        engine = _read_only_engine(database_path)
        try:
            session = create_session_factory(engine)()
            try:
                connection = session.connection().connection.driver_connection
                repository = ApplicationDocumentIndexV3Repository(connection)
                repository.load(receipt.build_id)
                members = set()
                extracted = set()
                for document in repository.load_structural_documents(receipt.build_id):
                    metadata = SecPrimaryFilingMetadataV2Repository(session).load(document.snapshot_id)
                    members.add(metadata.accession)
                extraction = SecFilingExtractionRepository(session)
                for manifest_id in extraction.list_manifest_ids_for_forms(ALLOWLISTED_FORMS):
                    manifest, _sections = extraction.load(manifest_id)
                    extracted.add(SecPrimaryFilingMetadataV2Repository(session).load(
                        manifest.snapshot_id).accession)
            finally:
                session.close()
        finally:
            engine.dispose()
        index_status = "compatible"
    except Exception:
        members, extracted, index_status = set(), set(), "incompatible"
    return raw.model_copy(update={
        "filings": tuple(
            item.model_copy(update={
                "admitted": item.admitted or item.accession in admitted,
                "extracted": item.extracted or item.accession in extracted,
                "v3_member": item.v3_member or item.accession in members,
            })
            for item in raw.filings),
        "index_status": index_status,
    })


def _load_plan(
    root: Path, plan_relative_path: str
) -> CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2:
    path = _safe_join(root, plan_relative_path)
    return parse_admission_plan(path.read_bytes())


def _load_admission(root: Path, plan_digest: str) -> CorpusAdmissionManifestV1:
    path = root / ADMISSION_ROOT / "admissions" / plan_digest / (
        "corpus-admission-manifest-v1.json"
    )
    return CorpusAdmissionManifestV1.model_validate_json(path.read_bytes())


def _load_inventory_by_role(
    root: Path, plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2
) -> dict[str, InventoryArtifact]:
    if isinstance(plan, CorpusAdmissionPlanV2):
        return _load_operation_inventories(root, plan)
    inventory_bytes = (root / plan.inventory_relative_path).read_bytes()
    if hashlib.sha256(inventory_bytes).hexdigest() != plan.inventory_sha256:
        raise ApplicationV3MaterializationError(
            "inventory_digest_mismatch",
            "The corpus inventory digest does not match.",
        )
    inventory = InventoryV1.model_validate_json(inventory_bytes)
    artifacts: dict[str, InventoryArtifact] = {}
    for item in inventory.artifacts:
        if item.artifact_role in artifacts:
            raise ApplicationV3MaterializationError(
                "inventory_role_conflict",
                "The corpus inventory has duplicate artifact roles.",
            )
        artifacts[item.artifact_role] = item
    return artifacts


def _load_operation_inventories(
    root: Path, plan: CorpusAdmissionPlanV2
) -> dict[str, InventoryArtifact]:
    """Merge pinned operation inventories; later refreshed metadata wins, filings must agree."""
    artifacts: dict[str, InventoryArtifact] = {}
    for reference in plan.operations:
        inventory_bytes = _safe_join(root, reference.inventory_relative_path).read_bytes()
        if hashlib.sha256(inventory_bytes).hexdigest() != reference.inventory_sha256:
            raise ApplicationV3MaterializationError(
                "inventory_digest_mismatch",
                "The corpus inventory digest does not match.",
            )
        for item in OperationInventoryV1.model_validate_json(inventory_bytes).artifacts:
            artifact = InventoryArtifact.model_validate(item.model_dump(exclude={"state"}))
            existing = artifacts.get(artifact.artifact_role)
            if (
                existing is not None
                and "/filings/" in artifact.artifact_role
                and existing.sha256 != artifact.sha256
            ):
                raise ApplicationV3MaterializationError(
                    "inventory_role_conflict",
                    "The corpus inventory has duplicate artifact roles.",
                )
            artifacts[artifact.artifact_role] = artifact
    return artifacts


def _load_issuer_aliases(
    root: Path, plan: CorpusAdmissionPlanV1 | CorpusAdmissionPlanV2
) -> dict[str, str]:
    aliases: dict[str, str] = {}
    if isinstance(plan, CorpusAdmissionPlanV2):
        for reference in plan.operations:
            receipt_bytes = _safe_join(root, reference.receipt_relative_path).read_bytes()
            if hashlib.sha256(receipt_bytes).hexdigest() != reference.receipt_sha256:
                raise ApplicationV3MaterializationError(
                    "acquisition_receipt_digest_mismatch",
                    "An acquisition receipt digest does not match.",
                )
            receipt = OperationReceiptV1.model_validate_json(receipt_bytes)
            if receipt.symbol is None:
                continue
            if aliases.get(receipt.cik, receipt.symbol) != receipt.symbol:
                raise ApplicationV3MaterializationError(
                    "issuer_alias_conflict", "Acquisition issuer aliases conflict."
                )
            aliases[receipt.cik] = receipt.symbol
        return aliases
    for reference in plan.receipts:
        receipt_path = _safe_join(root, reference.relative_path)
        receipt_bytes = receipt_path.read_bytes()
        if hashlib.sha256(receipt_bytes).hexdigest() != reference.sha256:
            raise ApplicationV3MaterializationError(
                "acquisition_receipt_digest_mismatch",
                "An acquisition receipt digest does not match.",
            )
        receipt = AcquisitionReceiptV1.model_validate_json(receipt_bytes)
        for request in receipt.requests:
            if set(request) != {
                "symbol",
                "cik",
                "company_name",
                "selected_filings",
                "filings",
                "status",
            }:
                continue
            symbol = request["symbol"]
            cik = request["cik"]
            if not isinstance(symbol, str) or not isinstance(cik, str):
                raise ApplicationV3MaterializationError(
                    "issuer_alias_invalid", "An acquisition issuer alias is invalid."
                )
            existing = aliases.get(cik)
            if existing is not None and existing != symbol:
                raise ApplicationV3MaterializationError(
                    "issuer_alias_conflict", "Acquisition issuer aliases conflict."
                )
            aliases[cik] = symbol
    return aliases


def _resolve_submission_metadata(
    root: Path,
    artifacts: tuple[InventoryArtifact, ...],
    candidate: CorpusAdmissionCandidateV1,
) -> dict[str, str]:
    tables = []
    for artifact in artifacts:
        payload = json.loads(_verified_artifact_bytes(root, artifact))
        if artifact.artifact_role.endswith("/submissions"):
            try:
                tables.append(payload["filings"]["recent"])
            except (KeyError, TypeError) as error:
                raise ApplicationV3MaterializationError(
                    "submissions_metadata_invalid",
                    "Retained Submissions metadata is invalid.",
                ) from error
        else:
            tables.append(payload)
    matches: list[dict[str, str]] = []
    for recent in tables:
        matches.extend(_matching_submission_rows(recent, candidate))
    if len(matches) != 1:
        raise ApplicationV3MaterializationError(
            "submissions_metadata_ambiguous",
            "Retained Submissions metadata is missing or ambiguous.",
        )
    return matches[0]


def _matching_submission_rows(
    recent: object, candidate: CorpusAdmissionCandidateV1
) -> list[dict[str, str]]:
    if not isinstance(recent, dict):
        raise ApplicationV3MaterializationError(
            "submissions_metadata_invalid", "Retained Submissions metadata is invalid."
        )
    try:
        arrays = {
            name: recent[name]
            for name in (
                "accessionNumber",
                "filingDate",
                "reportDate",
                "acceptanceDateTime",
                "form",
                "primaryDocument",
                "items",
            )
        }
    except KeyError as error:
        raise ApplicationV3MaterializationError(
            "submissions_metadata_invalid", "Retained Submissions metadata is invalid."
        ) from error
    if not all(isinstance(value, list) for value in arrays.values()) or len(
        {len(value) for value in arrays.values()}
    ) != 1:
        raise ApplicationV3MaterializationError(
            "submissions_metadata_invalid", "Retained Submissions metadata is invalid."
        )
    matches: list[dict[str, str]] = []
    for index, accession in enumerate(arrays["accessionNumber"]):
        if (
            accession == candidate.accession
            and arrays["form"][index] == candidate.form
            and arrays["primaryDocument"][index] == candidate.primary_filename
            and arrays["filingDate"][index] == candidate.filing_date.isoformat()
        ):
            matches.append(
                {
                    "report_date": arrays["reportDate"][index],
                    "acceptance_time": arrays["acceptanceDateTime"][index],
                    "items": arrays["items"][index],
                }
            )
    for match in matches:
        if not all(isinstance(value, str) for value in match.values()):
            raise ApplicationV3MaterializationError(
                "submissions_metadata_invalid",
                "Retained Submissions metadata is invalid.",
            )
    return matches


def _verified_artifact_bytes(root: Path, artifact: InventoryArtifact) -> bytes:
    relative = PurePosixPath(artifact.relative_path)
    if (
        "\\" in artifact.relative_path
        or relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise ApplicationV3MaterializationError(
            "unsafe_artifact_path", "A retained artifact path is unsafe."
        )
    path = root.joinpath(*relative.parts)
    current = root
    try:
        for part in relative.parts:
            current /= part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & 0x400
            ):
                raise ApplicationV3MaterializationError(
                    "unsafe_artifact_path", "A retained artifact path is unsafe."
                )
        info = path.stat()
    except ApplicationV3MaterializationError:
        raise
    except OSError as error:
        raise ApplicationV3MaterializationError(
            "unsafe_artifact_path", "A retained artifact path is unsafe."
        ) from error
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ApplicationV3MaterializationError(
            "unsafe_artifact_path", "A retained artifact path is unsafe."
        )
    content = path.read_bytes()
    if (
        len(content) != artifact.byte_count
        or hashlib.sha256(content).hexdigest() != artifact.sha256
    ):
        raise ApplicationV3MaterializationError(
            "artifact_integrity_failed",
            "A retained artifact failed integrity verification.",
        )
    return content


def _parse_datetime(value: str, code: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as error:
        raise ApplicationV3MaterializationError(
            code, "Retained timestamp metadata is invalid."
        ) from error
    if parsed.tzinfo is None:
        raise ApplicationV3MaterializationError(
            code, "Retained timestamp metadata is invalid."
        )
    return parsed


def _parse_report_date(value: str) -> date | None:
    if value == "":
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError) as error:
        raise ApplicationV3MaterializationError(
            "report_date_invalid", "Retained report-date metadata is invalid."
        ) from error


def _count_admitted(
    admission: CorpusAdmissionManifestV1, forms: frozenset[str]
) -> int:
    return sum(
        1
        for entry in admission.entries
        if entry.disposition == "admitted" and entry.candidate.form in forms
    )


def _receipt_bytes(receipt: ApplicationV3MaterializationReceiptV1) -> bytes:
    return json.dumps(
        receipt.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _safe_join(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative)
    if (
        "\\" in relative
        or parts.is_absolute()
        or not parts.parts
        or any(part in {"", ".", ".."} for part in parts.parts)
    ):
        raise ApplicationV3MaterializationError(
            "unsafe_relative_path", "A relative corpus path is unsafe."
        )
    path = root.joinpath(*parts.parts)
    if not path.is_file():
        raise ApplicationV3MaterializationError(
            "missing_relative_path", "A required corpus path is missing."
        )
    return path


def _reject_inside_repository(path: Path) -> None:
    try:
        import subprocess

        # Resolve the worktree that contains this package source, not the
        # shared git-common-dir / primary checkout root.
        result = subprocess.run(
            [
                "git",
                "-C",
                str(Path(__file__).resolve().parent),
                "rev-parse",
                "--path-format=absolute",
                "--show-toplevel",
            ],
            check=True,
            capture_output=True,
            text=True, encoding="utf-8",
        )
        worktree_root = Path(result.stdout.strip()).resolve(strict=True)
        resolved = path.resolve(strict=True)
        if resolved == worktree_root or worktree_root in resolved.parents:
            raise ApplicationV3MaterializationError(
                "destination_inside_repository",
                "The materialization destination must be outside the repository.",
            )
    except ApplicationV3MaterializationError:
        raise
    except Exception:
        # Fail closed only when we can prove the destination is inside the repo.
        # Missing git metadata in unusual layouts should not invent a destination.
        return
