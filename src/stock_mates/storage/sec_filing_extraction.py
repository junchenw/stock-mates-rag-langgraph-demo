from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.document_index import DocumentIndexCode, DocumentIndexError
from stock_mates.retrieval.sec_filing_extraction import (
    GenericDocumentSectionV1,
    GenericExtractionCode,
    GenericExtractionError,
    SecFilingExtractionManifestV1,
    verify_sec_filing_extraction_manifest,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.db import _sec_extraction_schema_state
from stock_mates.storage.models import (
    GenericDocumentSectionV1Row,
    SecFilingExtractionManifestV1Row,
    SecPrimaryFilingMetadataV2Row,
)
from stock_mates.storage.sec_primary_filing import (
    SecPrimaryFilingMetadataV2Repository,
)


class SecFilingExtractionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save(
        self,
        manifest: SecFilingExtractionManifestV1,
        sections: tuple[GenericDocumentSectionV1, ...],
    ) -> SecFilingExtractionManifestV1:
        self._verify_schema()
        try:
            snapshot = DocumentSnapshotRepository(self.session).load(
                manifest.snapshot_id
            )
            metadata = SecPrimaryFilingMetadataV2Repository(self.session).load(
                manifest.snapshot_id
            )
        except Exception as error:
            raise GenericExtractionError(
                GenericExtractionCode.ORPHAN_ARTIFACT
            ) from error
        if snapshot.source_policy.storage is not PolicyDecision.ALLOWED:
            raise DocumentIndexError(DocumentIndexCode.POLICY_BLOCKED)
        verify_sec_filing_extraction_manifest(
            snapshot, metadata, manifest, sections
        )
        if (
            self.session.get(
                SecFilingExtractionManifestV1Row, manifest.manifest_id
            )
            is not None
            or self.session.scalar(
                select(SecFilingExtractionManifestV1Row).where(
                    SecFilingExtractionManifestV1Row.snapshot_id
                    == manifest.snapshot_id
                )
            )
            is not None
            or any(
                self.session.get(GenericDocumentSectionV1Row, section.section_id)
                is not None
                for section in sections
            )
        ):
            raise GenericExtractionError(
                GenericExtractionCode.DUPLICATE_ARTIFACT
            )
        try:
            self.session.add(
                SecFilingExtractionManifestV1Row(
                    manifest_id=manifest.manifest_id,
                    snapshot_id=manifest.snapshot_id,
                    schema_version=manifest.schema_version,
                    metadata_id=manifest.metadata_id,
                    manifest_json=_canonical_json(manifest),
                    manifest_digest=manifest.manifest_digest,
                )
            )
            self.session.add_all(
                [
                    GenericDocumentSectionV1Row(
                        section_id=section.section_id,
                        manifest_id=manifest.manifest_id,
                        snapshot_id=section.snapshot_id,
                        schema_version=section.schema_version,
                        section_ordinal=section.section_ordinal,
                        section_json=_canonical_json(section),
                        section_digest=section.section_digest,
                    )
                    for section in sections
                ]
            )
            self.session.flush()
        except IntegrityError:
            raise GenericExtractionError(
                GenericExtractionCode.DUPLICATE_ARTIFACT
            ) from None
        except SQLAlchemyError:
            raise GenericExtractionError(
                GenericExtractionCode.STORAGE_FAILURE
            ) from None
        return manifest

    def save_or_verify_exact(
        self,
        manifest: SecFilingExtractionManifestV1,
        sections: tuple[GenericDocumentSectionV1, ...],
    ) -> tuple[SecFilingExtractionManifestV1, tuple[GenericDocumentSectionV1, ...]]:
        """Save new extraction artifacts, or reuse an exact persisted match.

        Never overwrites. A different manifest already bound to the snapshot, or
        an unequal same-identity artifact set, is an integrity failure.
        """

        self._verify_schema()
        try:
            existing_by_id = self.session.get(
                SecFilingExtractionManifestV1Row, manifest.manifest_id
            )
            existing_by_snapshot = self.session.scalar(
                select(SecFilingExtractionManifestV1Row).where(
                    SecFilingExtractionManifestV1Row.snapshot_id
                    == manifest.snapshot_id
                )
            )
        except SQLAlchemyError:
            raise GenericExtractionError(
                GenericExtractionCode.STORAGE_FAILURE
            ) from None

        if (
            existing_by_snapshot is not None
            and existing_by_snapshot.manifest_id != manifest.manifest_id
        ):
            raise GenericExtractionError(GenericExtractionCode.IDENTITY_MISMATCH)

        if existing_by_id is None and existing_by_snapshot is None:
            self.save(manifest, sections)
            return self.load(manifest.manifest_id)

        loaded_manifest, loaded_sections = self.load(manifest.manifest_id)
        if loaded_manifest != manifest or loaded_sections != sections:
            raise GenericExtractionError(GenericExtractionCode.INTEGRITY_FAILED)
        return loaded_manifest, loaded_sections

    def list_manifest_ids_for_forms(
        self, forms: frozenset[str]
    ) -> tuple[str, ...]:
        """Return persisted extraction manifest ids for the given SEC forms.

        Joins primary-filing metadata for form filtering. Ordered by
        snapshot_id then manifest_id for deterministic rebuild union order.
        Read-only; never mutates storage.
        """

        self._verify_schema()
        if not forms:
            return ()
        try:
            rows = self.session.execute(
                select(
                    SecFilingExtractionManifestV1Row.manifest_id,
                    SecFilingExtractionManifestV1Row.snapshot_id,
                )
                .join(
                    SecPrimaryFilingMetadataV2Row,
                    SecPrimaryFilingMetadataV2Row.snapshot_id
                    == SecFilingExtractionManifestV1Row.snapshot_id,
                )
                .where(SecPrimaryFilingMetadataV2Row.form.in_(tuple(forms)))
                .order_by(
                    SecFilingExtractionManifestV1Row.snapshot_id,
                    SecFilingExtractionManifestV1Row.manifest_id,
                )
            ).all()
        except SQLAlchemyError:
            raise GenericExtractionError(
                GenericExtractionCode.STORAGE_FAILURE
            ) from None
        return tuple(manifest_id for manifest_id, _snapshot_id in rows)

    def load(
        self, manifest_id: str
    ) -> tuple[
        SecFilingExtractionManifestV1, tuple[GenericDocumentSectionV1, ...]
    ]:
        self._verify_schema()
        try:
            row = self.session.get(
                SecFilingExtractionManifestV1Row, manifest_id
            )
            if row is None:
                raise GenericExtractionError(
                    GenericExtractionCode.ORPHAN_ARTIFACT
                )
            section_rows = tuple(
                self.session.scalars(
                    select(GenericDocumentSectionV1Row)
                    .where(
                        GenericDocumentSectionV1Row.manifest_id == manifest_id
                    )
                    .order_by(GenericDocumentSectionV1Row.section_ordinal)
                )
            )
            manifest = SecFilingExtractionManifestV1.model_validate_json(
                row.manifest_json
            )
            sections = tuple(
                GenericDocumentSectionV1.model_validate_json(
                    section_row.section_json
                )
                for section_row in section_rows
            )
            if (
                row.manifest_digest != manifest.manifest_digest
                or any(
                    section_row.section_digest != section.section_digest
                    for section_row, section in zip(
                        section_rows, sections, strict=True
                    )
                )
            ):
                raise GenericExtractionError(
                    GenericExtractionCode.INTEGRITY_FAILED
                )
            snapshot = DocumentSnapshotRepository(self.session).load(
                manifest.snapshot_id
            )
            metadata = SecPrimaryFilingMetadataV2Repository(self.session).load(
                manifest.snapshot_id
            )
            verify_sec_filing_extraction_manifest(
                snapshot, metadata, manifest, sections
            )
            return manifest, sections
        except GenericExtractionError:
            raise
        except (ValueError, TypeError):
            raise GenericExtractionError(
                GenericExtractionCode.INTEGRITY_FAILED
            ) from None
        except SQLAlchemyError:
            raise GenericExtractionError(
                GenericExtractionCode.STORAGE_FAILURE
            ) from None
        except Exception:
            raise GenericExtractionError(
                GenericExtractionCode.ORPHAN_ARTIFACT
            ) from None

    def _verify_schema(self) -> None:
        try:
            if (
                _sec_extraction_schema_state(self.session.connection())
                != "current"
            ):
                raise GenericExtractionError(
                    GenericExtractionCode.SCHEMA_INCOMPATIBLE
                )
        except GenericExtractionError:
            raise
        except SQLAlchemyError:
            raise GenericExtractionError(
                GenericExtractionCode.STORAGE_FAILURE
            ) from None


def _canonical_json(value) -> str:
    return json.dumps(
        value.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
