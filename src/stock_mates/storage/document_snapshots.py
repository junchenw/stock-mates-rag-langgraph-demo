from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.documents import (
    DocumentIntegrityCode,
    DocumentIntegrityError,
    DocumentSnapshot,
    DocumentSourcePolicySnapshot,
    verify_document_snapshot,
)
from stock_mates.storage.models import DocumentSnapshotRow


class DocumentSnapshotRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save(self, snapshot: DocumentSnapshot) -> DocumentSnapshot:
        verify_document_snapshot(snapshot)
        if snapshot.source_policy.storage is not PolicyDecision.ALLOWED:
            raise DocumentIntegrityError(DocumentIntegrityCode.POLICY_BLOCKED)
        try:
            existing = self.session.scalar(
                select(DocumentSnapshotRow.snapshot_id).where(
                    DocumentSnapshotRow.snapshot_id == snapshot.snapshot_id
                )
            )
            if existing is not None:
                raise DocumentIntegrityError(DocumentIntegrityCode.DUPLICATE_SNAPSHOT)
            policy = snapshot.source_policy
            self.session.add(
                DocumentSnapshotRow(
                    snapshot_id=snapshot.snapshot_id,
                    schema_version=snapshot.schema_version,
                    source_id=snapshot.source_id,
                    document_id=snapshot.document_id,
                    source_version_id=snapshot.source_version_id,
                    subject_id=snapshot.subject_id,
                    subject_type=snapshot.subject_type,
                    published_at_utc=snapshot.published_at,
                    captured_at_utc=snapshot.captured_at,
                    media_type=snapshot.media_type,
                    source_url=snapshot.source_url,
                    content=snapshot.content,
                    content_digest=snapshot.content_digest,
                    policy_schema_version=policy.schema_version,
                    policy_id=policy.policy_id,
                    policy_review_version=policy.policy_review_version,
                    policy_review_status=policy.policy_review_status.value,
                    policy_storage=policy.storage.value,
                    policy_internal_analysis=policy.internal_analysis.value,
                    policy_derived_report_text=policy.derived_report_text.value,
                    policy_raw_redistribution=policy.raw_redistribution.value,
                    policy_outbound_export=policy.outbound_export.value,
                    snapshot_digest=snapshot.snapshot_digest,
                )
            )
            self.session.flush()
        except DocumentIntegrityError:
            raise
        except IntegrityError:
            raise DocumentIntegrityError(DocumentIntegrityCode.DUPLICATE_SNAPSHOT) from None
        except SQLAlchemyError:
            raise DocumentIntegrityError(DocumentIntegrityCode.STORAGE_FAILURE) from None
        return snapshot

    def save_or_verify_exact(self, snapshot: DocumentSnapshot) -> DocumentSnapshot:
        """Save a new snapshot, or reuse an exact persisted match for the identity.

        Never overwrites. Unequal same-identity state is an integrity failure.
        """

        verify_document_snapshot(snapshot)
        if snapshot.source_policy.storage is not PolicyDecision.ALLOWED:
            raise DocumentIntegrityError(DocumentIntegrityCode.POLICY_BLOCKED)
        try:
            existing = self.session.scalar(
                select(DocumentSnapshotRow.snapshot_id).where(
                    DocumentSnapshotRow.snapshot_id == snapshot.snapshot_id
                )
            )
        except SQLAlchemyError:
            raise DocumentIntegrityError(DocumentIntegrityCode.STORAGE_FAILURE) from None
        if existing is None:
            return self.save(snapshot)
        loaded = self.load(snapshot.snapshot_id)
        if loaded != snapshot:
            raise DocumentIntegrityError(DocumentIntegrityCode.DIGEST_MISMATCH)
        return loaded

    def load(self, snapshot_id: str) -> DocumentSnapshot:
        try:
            row = self.session.scalar(
                select(DocumentSnapshotRow).where(
                    DocumentSnapshotRow.snapshot_id == snapshot_id
                )
            )
            if row is None:
                raise DocumentIntegrityError(DocumentIntegrityCode.SNAPSHOT_NOT_FOUND)
        except DocumentIntegrityError:
            raise
        except SQLAlchemyError:
            raise DocumentIntegrityError(DocumentIntegrityCode.STORAGE_FAILURE) from None

        if row.schema_version != "document-snapshot.v1":
            raise DocumentIntegrityError(DocumentIntegrityCode.UNKNOWN_SNAPSHOT_VERSION)
        if row.policy_schema_version != "document-source-policy.v1":
            raise DocumentIntegrityError(DocumentIntegrityCode.UNKNOWN_POLICY_SNAPSHOT_VERSION)
        try:
            policy = DocumentSourcePolicySnapshot(
                schema_version=row.policy_schema_version,
                policy_id=row.policy_id,
                policy_review_version=row.policy_review_version,
                policy_review_status=row.policy_review_status,
                storage=row.policy_storage,
                internal_analysis=row.policy_internal_analysis,
                derived_report_text=row.policy_derived_report_text,
                raw_redistribution=row.policy_raw_redistribution,
                outbound_export=row.policy_outbound_export,
            )
            snapshot = DocumentSnapshot(
                schema_version=row.schema_version,
                snapshot_id=row.snapshot_id,
                source_id=row.source_id,
                document_id=row.document_id,
                source_version_id=row.source_version_id,
                subject_id=row.subject_id,
                subject_type=row.subject_type,
                published_at=row.published_at_utc,
                captured_at=row.captured_at_utc,
                media_type=row.media_type,
                source_url=row.source_url,
                content=row.content,
                content_digest=row.content_digest,
                source_policy=policy,
                snapshot_digest=row.snapshot_digest,
            )
        except Exception:
            raise DocumentIntegrityError(DocumentIntegrityCode.STRUCTURE_MISMATCH) from None
        verify_document_snapshot(snapshot)
        if snapshot.source_policy.storage is not PolicyDecision.ALLOWED:
            raise DocumentIntegrityError(DocumentIntegrityCode.POLICY_BLOCKED)
        return snapshot
