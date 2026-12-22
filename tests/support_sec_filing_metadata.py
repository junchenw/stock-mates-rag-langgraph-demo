"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from stock_mates.data.schemas import SecFiling
from stock_mates.retrieval.documents import DocumentSnapshot
from stock_mates.retrieval.documents import verify_document_snapshot
from stock_mates.retrieval.sec_filing_metadata import SecFilingMetadata
from stock_mates.retrieval.sec_filing_metadata import SecFilingMetadataCode
from stock_mates.retrieval.sec_filing_metadata import SecFilingMetadataError
from stock_mates.retrieval.sec_filing_metadata import _ACCESSION_RE
from stock_mates.retrieval.sec_filing_metadata import _PRIMARY_DOCUMENT_RE
from stock_mates.retrieval.sec_filing_metadata import _canonical_utc
from stock_mates.retrieval.sec_filing_metadata import _digest
from stock_mates.retrieval.sec_filing_metadata import verify_sec_filing_metadata


def _matches_snapshot(snapshot: DocumentSnapshot, filing: SecFiling) -> bool:
    if (
        filing.form_type != "10-Q"
        or filing.report_date is None
        or filing.acceptance_datetime is None
        or filing.acceptance_datetime.tzinfo is None
        or filing.primary_document is None
        or not _PRIMARY_DOCUMENT_RE.fullmatch(filing.primary_document)
        or not _ACCESSION_RE.fullmatch(filing.accession_number)
    ):
        return False
    document_id = f"sec-edgar:{filing.cik}:{filing.accession_number}:10-q:primary"
    return (
        snapshot.source_id == "sec-edgar"
        and snapshot.subject_type == "cik"
        and snapshot.subject_id == filing.cik
        and snapshot.document_id == document_id
        and snapshot.source_version_id == filing.accession_number
        and snapshot.published_at == _canonical_utc(filing.acceptance_datetime)
        and snapshot.source_url is not None
        and snapshot.source_url.endswith(f"/{filing.primary_document}")
    )


def build_sec_filing_metadata(
    *, snapshot: DocumentSnapshot, filing: SecFiling
) -> SecFilingMetadata:
    verify_document_snapshot(snapshot)
    try:
        filing = SecFiling.model_validate(filing.model_dump())
    except Exception:
        raise SecFilingMetadataError(SecFilingMetadataCode.STRUCTURE_MISMATCH) from None
    if not _matches_snapshot(snapshot, filing):
        raise SecFilingMetadataError(SecFilingMetadataCode.STRUCTURE_MISMATCH)
    values = {
        "schema_version": "sec-filing-metadata.v1",
        "metadata_id": snapshot.snapshot_id,
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_digest": snapshot.snapshot_digest,
        "cik": filing.cik,
        "accession": filing.accession_number,
        "form": "10-Q",
        "filing_date": filing.filing_date.isoformat(),
        "report_date": filing.report_date.isoformat(),
        "acceptance_time": _canonical_utc(filing.acceptance_datetime),
        "primary_document": filing.primary_document,
        "symbol_alias": filing.symbol or None,
    }
    metadata = SecFilingMetadata(
        **values,
        metadata_digest=_digest("sec-filing-metadata.v1", values),
    )
    verify_sec_filing_metadata(metadata)
    return metadata
