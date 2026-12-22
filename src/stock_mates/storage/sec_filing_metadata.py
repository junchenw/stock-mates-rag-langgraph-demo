from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.sec_filing_metadata import (
    SecFilingMetadata,
    SecFilingMetadataCode,
    SecFilingMetadataError,
    verify_sec_filing_metadata,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import SecFilingMetadataRow


class SecFilingMetadataRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save(self, metadata: SecFilingMetadata) -> SecFilingMetadata:
        verify_sec_filing_metadata(metadata)
        try:
            snapshot = DocumentSnapshotRepository(self.session).load(metadata.snapshot_id)
            if snapshot.source_policy.storage is not PolicyDecision.ALLOWED:
                raise SecFilingMetadataError(SecFilingMetadataCode.POLICY_BLOCKED)
            if snapshot.snapshot_digest != metadata.snapshot_digest:
                raise SecFilingMetadataError(SecFilingMetadataCode.DIGEST_MISMATCH)
            if self.session.get(SecFilingMetadataRow, metadata.snapshot_id) is not None:
                raise SecFilingMetadataError(SecFilingMetadataCode.DUPLICATE_METADATA)
            self.session.add(SecFilingMetadataRow(**metadata.model_dump(mode="json")))
            self.session.flush()
        except SecFilingMetadataError:
            raise
        except IntegrityError:
            raise SecFilingMetadataError(SecFilingMetadataCode.DUPLICATE_METADATA) from None
        except SQLAlchemyError:
            raise SecFilingMetadataError(SecFilingMetadataCode.STORAGE_FAILURE) from None
        except Exception as error:
            from stock_mates.retrieval.documents import DocumentIntegrityCode, DocumentIntegrityError

            if isinstance(error, DocumentIntegrityError) and error.code is DocumentIntegrityCode.SNAPSHOT_NOT_FOUND:
                raise SecFilingMetadataError(SecFilingMetadataCode.SNAPSHOT_NOT_FOUND) from None
            raise
        return metadata

    def load(self, snapshot_id: str) -> SecFilingMetadata:
        try:
            row = self.session.scalar(
                select(SecFilingMetadataRow).where(
                    SecFilingMetadataRow.snapshot_id == snapshot_id
                )
            )
            if row is None:
                raise SecFilingMetadataError(SecFilingMetadataCode.SNAPSHOT_NOT_FOUND)
            values = {
                column.name: getattr(row, column.name)
                for column in SecFilingMetadataRow.__table__.columns
            }
            metadata = SecFilingMetadata(**values)
            verify_sec_filing_metadata(metadata)
            snapshot = DocumentSnapshotRepository(self.session).load(snapshot_id)
            if snapshot.snapshot_digest != metadata.snapshot_digest:
                raise SecFilingMetadataError(SecFilingMetadataCode.DIGEST_MISMATCH)
            return metadata
        except SecFilingMetadataError:
            raise
        except SQLAlchemyError:
            raise SecFilingMetadataError(SecFilingMetadataCode.STORAGE_FAILURE) from None
        except Exception:
            raise SecFilingMetadataError(SecFilingMetadataCode.STRUCTURE_MISMATCH) from None
