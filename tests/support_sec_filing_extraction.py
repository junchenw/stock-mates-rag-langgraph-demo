"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from stock_mates.retrieval.documents import DocumentSnapshot
from stock_mates.retrieval.sec_filing_extraction import GenericDocumentSectionV1
from stock_mates.retrieval.sec_filing_extraction import _build_generic_document_sections_from_blocks
from stock_mates.retrieval.sec_filing_extraction import scan_generic_visible_structure


def build_generic_document_sections(
    snapshot: DocumentSnapshot,
) -> tuple[GenericDocumentSectionV1, ...]:
    blocks, _ = scan_generic_visible_structure(snapshot)
    return _build_generic_document_sections_from_blocks(snapshot, blocks)
