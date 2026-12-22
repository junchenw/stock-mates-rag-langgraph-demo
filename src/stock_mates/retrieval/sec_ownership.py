from __future__ import annotations

from types import MappingProxyType


from stock_mates.retrieval.documents import MAX_DOCUMENT_UTF8_BYTES


SEC_OWNERSHIP_ADMISSION_REGISTRY = MappingProxyType(
    {
        "4": ("application/xml", "text/xml"),
        "13F-HR": ("application/xml", "text/xml"),
        # Legacy HTML-era names remain admitted for discovery compatibility.
        "SC 13D": ("application/xml", "text/xml"),
        "SC 13G": ("application/xml", "text/xml"),
        # Post-2024-12-18 structured XML submission types (non-amendment only).
        "SCHEDULE 13D": ("application/xml", "text/xml"),
        "SCHEDULE 13G": ("application/xml", "text/xml"),
    }
)
SEC_OWNERSHIP_MAX_UTF8_BYTES = MAX_DOCUMENT_UTF8_BYTES
SEC_OWNERSHIP_DOCUMENT_KIND = "ownership-xml"


def ownership_document_id(*, cik: str, accession: str, form: str) -> str:
    return (
        f"sec-edgar:{cik}:{accession}:{form.lower()}:{SEC_OWNERSHIP_DOCUMENT_KIND}"
    )
