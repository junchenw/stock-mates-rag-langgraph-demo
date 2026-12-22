from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from stock_mates.retrieval.documents import DocumentIntegrityCode, DocumentIntegrityError
from stock_mates.retrieval.sec_primary_filing import (
    SecPrimaryFilingMetadataCode,
    SecPrimaryFilingMetadataError,
    SecPrimaryFilingMetadataV2,
    verify_sec_primary_filing_metadata,
    verify_sec_primary_filing_snapshot_binding,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import SecPrimaryFilingMetadataV2Row


class SecPrimaryFilingMetadataV2Repository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save(
        self, metadata: SecPrimaryFilingMetadataV2
    ) -> SecPrimaryFilingMetadataV2:
        verify_sec_primary_filing_metadata(metadata)
        try:
            snapshot = DocumentSnapshotRepository(self.session).load(
                metadata.snapshot_id
            )
            verify_sec_primary_filing_snapshot_binding(metadata, snapshot)
            if (
                self.session.get(
                    SecPrimaryFilingMetadataV2Row, metadata.snapshot_id
                )
                is not None
            ):
                raise SecPrimaryFilingMetadataError(
                    SecPrimaryFilingMetadataCode.DUPLICATE_METADATA
                )
            self.session.add(
                SecPrimaryFilingMetadataV2Row(**metadata.model_dump(mode="json"))
            )
            self.session.flush()
        except SecPrimaryFilingMetadataError:
            raise
        except DocumentIntegrityError as error:
            if error.code is DocumentIntegrityCode.SNAPSHOT_NOT_FOUND:
                raise SecPrimaryFilingMetadataError(
                    SecPrimaryFilingMetadataCode.SNAPSHOT_NOT_FOUND
                ) from None
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.DIGEST_MISMATCH
            ) from None
        except IntegrityError:
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.DUPLICATE_METADATA
            ) from None
        except SQLAlchemyError:
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.STORAGE_FAILURE
            ) from None
        return metadata

    def save_or_verify_exact(
        self, metadata: SecPrimaryFilingMetadataV2
    ) -> SecPrimaryFilingMetadataV2:
        """Save new metadata, or reuse an exact persisted match for the identity.

        Never overwrites. Unequal same-identity state is an integrity failure.
        """

        verify_sec_primary_filing_metadata(metadata)
        try:
            existing = self.session.get(
                SecPrimaryFilingMetadataV2Row, metadata.snapshot_id
            )
        except SQLAlchemyError:
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.STORAGE_FAILURE
            ) from None
        if existing is None:
            return self.save(metadata)
        loaded = self.load(metadata.snapshot_id)
        if loaded != metadata:
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.DIGEST_MISMATCH
            )
        return loaded

    def load(self, snapshot_id: str) -> SecPrimaryFilingMetadataV2:
        try:
            row = self.session.scalar(
                select(SecPrimaryFilingMetadataV2Row).where(
                    SecPrimaryFilingMetadataV2Row.snapshot_id == snapshot_id
                )
            )
            if row is None:
                raise SecPrimaryFilingMetadataError(
                    SecPrimaryFilingMetadataCode.SNAPSHOT_NOT_FOUND
                )
            values = {
                column.name: getattr(row, column.name)
                for column in SecPrimaryFilingMetadataV2Row.__table__.columns
            }
            metadata = SecPrimaryFilingMetadataV2(**values)
            verify_sec_primary_filing_metadata(metadata)
            snapshot = DocumentSnapshotRepository(self.session).load(snapshot_id)
            verify_sec_primary_filing_snapshot_binding(metadata, snapshot)
            return metadata
        except SecPrimaryFilingMetadataError:
            raise
        except DocumentIntegrityError as error:
            if error.code is DocumentIntegrityCode.SNAPSHOT_NOT_FOUND:
                raise SecPrimaryFilingMetadataError(
                    SecPrimaryFilingMetadataCode.SNAPSHOT_NOT_FOUND
                ) from None
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.DIGEST_MISMATCH
            ) from None
        except SQLAlchemyError:
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.STORAGE_FAILURE
            ) from None
        except Exception:
            raise SecPrimaryFilingMetadataError(
                SecPrimaryFilingMetadataCode.INVALID_IDENTITY
            ) from None
