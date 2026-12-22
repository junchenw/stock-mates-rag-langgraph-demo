from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from stock_mates.retrieval import PolicyDecision, build_document_snapshot, build_static_registry
from stock_mates.retrieval.document_index import (
    DocumentIndexCode,
    DocumentIndexError,
    ParsedDocumentSection,
    normalize_extracted_text,
    verify_parsed_document_section,
)
from tests.support_document_index import DocumentChunk, chunk_parsed_section, verify_document_chunk
from stock_mates.retrieval.sec_item_1a import (
    SEC_ITEM_1A_PROFILE,
    SecItem1AProfile,
    parse_sec_item_1a,
)


def _policy(
    *, internal_analysis: PolicyDecision = PolicyDecision.ALLOWED,
    storage: PolicyDecision = PolicyDecision.ALLOWED,
):
    return build_static_registry().source_policies[0].model_copy(
        update={"internal_analysis": internal_analysis, "storage": storage}
    )


def _snapshot(
    content: str,
    *,
    media_type: str = "text/html",
    internal_analysis: PolicyDecision = PolicyDecision.ALLOWED,
    storage: PolicyDecision = PolicyDecision.ALLOWED,
):
    return build_document_snapshot(
        source_id="fixture.sec",
        document_id="0000000000-26-000001",
        source_version_id="v1",
        subject_id="0000000000",
        subject_type="cik",
        captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        media_type=media_type,
        content=content,
        source_policy=_policy(internal_analysis=internal_analysis, storage=storage),
    )


def _html(*paragraphs: str) -> str:
    body = "".join(f"<p>{paragraph}</p>" for paragraph in paragraphs)
    return (
        "<html><body>"
        '<nav><h2>Item 1A. Risk Factors</h2></nav>'
        '<div class="table-of-contents"><h2>Item 1A Risk Factors</h2></div>'
        '<h2>Item 1A. Risk Factors</h2>'
        f"{body}"
        '<h2>Item 1B. Unresolved Staff Comments</h2>'
        "<p>Not part of Item 1A.</p>"
        "</body></html>"
    )


def test_extraction_normalization_has_a_public_pinned_version() -> None:
    normalized = normalize_extracted_text("  Caf\u00e9\u00a0 risk\t factors \r\n next  ")

    assert normalized.version == "extraction-text-normalization.v1"
    assert normalized.text == "Caf\u00e9 risk factors next"


def test_parser_returns_frozen_versioned_verified_section_contract() -> None:
    snapshot = _snapshot(_html("Supply\u00a0 chain   risk.", "Cybersecurity risk."))

    section = parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE)

    assert section.schema_version == "parsed-document-section.v1"
    assert section.snapshot_id == snapshot.snapshot_id
    assert section.snapshot_digest == snapshot.snapshot_digest
    assert section.parser_profile == "sec-item-1a.v1"
    assert section.parser_version == "sec-item-1a-parser.v1"
    assert section.normalization_version == "extraction-text-normalization.v1"
    assert section.section_key == "item_1a"
    assert section.heading == "Item 1A. Risk Factors"
    assert section.paragraphs == ("Supply chain risk.", "Cybersecurity risk.")
    assert section.start_boundary.heading == "Item 1A. Risk Factors"
    assert section.end_boundary.heading == "Item 1B. Unresolved Staff Comments"
    assert section.start_boundary.block_ordinal < section.end_boundary.block_ordinal
    assert section.safe_diagnostics == ()
    assert len(section.content_digest) == 64
    verify_parsed_document_section(section)
    with pytest.raises(ValidationError):
        ParsedDocumentSection(**section.model_dump(), unexpected=True)
    with pytest.raises(ValidationError):
        section.heading = "changed"


def test_parser_ignores_documented_hidden_and_navigation_structures() -> None:
    snapshot = _snapshot(
        """
        <html><body>
          <script><h2>Item 1A. Risk Factors</h2></script>
          <style>.x { display: none; }</style>
          <noscript><h2>Item 1A. Risk Factors</h2></noscript>
          <div hidden><h2>Item 1A. Risk Factors</h2></div>
          <div aria-hidden="true"><h2>Item 1A. Risk Factors</h2></div>
          <div style="display:none"><h2>Item 1A. Risk Factors</h2></div>
          <div style="visibility: hidden"><h2>Item 1A. Risk Factors</h2></div>
          <div id="toc"><h2>Item 1A. Risk Factors</h2></div>
          <div class="navigation"><h2>Item 1A. Risk Factors</h2></div>
          <h2>Item 1A. Risk Factors</h2>
          <p>Visible risk.</p>
          <h2>Item 2. Properties</h2>
        </body></html>
        """
    )

    section = parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE)

    assert section.paragraphs == ("Visible risk.",)
    assert section.end_boundary.heading == "Item 2. Properties"


def test_parser_supports_documented_void_elements_and_role_navigation() -> None:
    snapshot = _snapshot(
        """
        <html><head><meta charset="utf-8"><link rel="stylesheet"></head><body>
          <div role="navigation"><h2>Item 1A. Risk Factors</h2></div>
          <h2>Item 1A. Risk Factors</h2>
          <p>Supply<br>chain <img alt="ignored">risk.</p>
          <hr>
          <h2>Item 1B. Unresolved Staff Comments</h2>
        </body></html>
        """
    )

    section = parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE)

    assert section.paragraphs == ("Supply chain risk.",)


def test_parser_supports_self_closing_void_elements() -> None:
    snapshot = _snapshot(
        """
        <html><head><meta charset="utf-8"/><link rel="stylesheet"/></head><body>
          <h2>Item 1A. Risk Factors</h2>
          <p>Supply<br/>chain <img alt="ignored"/>risk.</p>
          <hr/>
          <table><tr><td/></tr></table>
          <h2>Item 1B. Unresolved Staff Comments</h2>
        </body></html>
        """
    )

    section = parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE)

    assert section.paragraphs == ("Supply chain risk.",)


@pytest.mark.parametrize(
    ("snapshot", "profile", "expected"),
    [
        (_snapshot("plain", media_type="text/plain"), SEC_ITEM_1A_PROFILE, DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE),
        (_snapshot(_html("Risk.")), SecItem1AProfile(profile_id="other-profile", form="10-K"), DocumentIndexCode.UNSUPPORTED_PROFILE),
        (_snapshot(_html("Risk.")), SecItem1AProfile(profile_id="sec-item-1a.v1", form="10-K/A"), DocumentIndexCode.UNSUPPORTED_FORM),
        (_snapshot(_html("Risk.")), SecItem1AProfile(profile_id="sec-item-1a.v1", form="8-K"), DocumentIndexCode.UNSUPPORTED_FORM),
    ],
)
def test_parser_rejects_unsupported_media_profile_and_forms(snapshot, profile, expected) -> None:
    with pytest.raises(DocumentIndexError) as error:
        parse_sec_item_1a(snapshot, profile)

    assert error.value.code is expected
    assert "10-K/A" not in str(error.value)


def test_parser_requires_internal_analysis_policy_immediately() -> None:
    snapshot = _snapshot(
        _html("Risk."), internal_analysis=PolicyDecision.REQUIRES_REVIEW
    )

    with pytest.raises(DocumentIndexError) as error:
        parse_sec_item_1a(snapshot, SEC_ITEM_1A_PROFILE)

    assert error.value.code is DocumentIndexCode.POLICY_BLOCKED
    assert str(error.value) == "Document operation is not permitted by source policy."


@pytest.mark.parametrize(
    "html",
    [
        "<html><body><p>No supported heading.</p></body></html>",
        "<html><body><h2>Item 1A. Risk Factors</h2><p>No end heading.</p></body></html>",
        (
            "<html><body><h2>Item 1A. Risk Factors</h2><p>One.</p>"
            "<h2>Item 1A. Risk Factors</h2><p>Two.</p><h2>Item 1B.</h2></body></html>"
        ),
    ],
)
def test_parser_fails_closed_outside_documented_structure(html: str) -> None:
    with pytest.raises(DocumentIndexError) as error:
        parse_sec_item_1a(_snapshot(html), SEC_ITEM_1A_PROFILE)

    assert error.value.code in {
        DocumentIndexCode.MALFORMED_INPUT,
        DocumentIndexCode.SECTION_NOT_FOUND,
        DocumentIndexCode.SECTION_AMBIGUOUS,
    }


def test_parser_requires_the_item_1a_risk_factors_heading() -> None:
    html = (
        "<html><body><h2>Item 1A</h2><p>Ambiguous section.</p>"
        "<h2>Item 1B.</h2></body></html>"
    )

    with pytest.raises(DocumentIndexError) as error:
        parse_sec_item_1a(_snapshot(html), SEC_ITEM_1A_PROFILE)

    assert error.value.code is DocumentIndexCode.SECTION_NOT_FOUND


def test_chunk_contract_has_stable_source_locations_and_order_independent_identity() -> None:
    section = parse_sec_item_1a(
        _snapshot(_html("First risk paragraph.", "Second risk paragraph.")),
        SEC_ITEM_1A_PROFILE,
    )

    chunks = chunk_parsed_section(section, max_utf8_bytes=25)

    assert section.content_digest == "6ef238bd5602e1d5ceed620b82025d8240f6af379af90619d79254c6411afe27"
    assert section.start_boundary.block_ordinal == 0
    assert section.end_boundary.block_ordinal == 3
    assert [chunk.chunk_id for chunk in chunks] == [
        "700469aea070f065b45a242add75e9eb1b71d39dcdb0fdbc8bbf53f690fa25d5",
        "4ffb7f24c42d7f889246bf09a0bdeed0b8a1dc9e844a1ee075993d1d675231bf",
    ]
    assert [chunk.chunk_ordinal for chunk in chunks] == [0, 1]
    assert [chunk.first_paragraph_ordinal for chunk in chunks] == [0, 1]
    assert [chunk.last_paragraph_ordinal for chunk in chunks] == [0, 1]
    assert all(chunk.snapshot_id == section.snapshot_id for chunk in chunks)
    assert all(chunk.snapshot_digest == section.snapshot_digest for chunk in chunks)
    assert all(chunk.parsed_section_digest == section.content_digest for chunk in chunks)
    assert all(chunk.parser_profile == section.parser_profile for chunk in chunks)
    assert all(chunk.parser_version == section.parser_version for chunk in chunks)
    assert all(chunk.normalization_version == section.normalization_version for chunk in chunks)
    assert all(chunk.chunker_version == "paragraph-byte-chunker.v1" for chunk in chunks)
    assert all(chunk.section_key == "item_1a" for chunk in chunks)
    assert all(chunk.heading_path == ("Item 1A. Risk Factors",) for chunk in chunks)
    assert all(len(chunk.content_digest) == 64 for chunk in chunks)
    assert all(len(chunk.chunk_id) == 64 for chunk in chunks)
    assert chunk_parsed_section(section, max_utf8_bytes=25) == chunks
    for chunk in chunks:
        verify_document_chunk(chunk)


def test_chunk_contract_rejects_unknown_version() -> None:
    section = parse_sec_item_1a(_snapshot(_html("Risk.")), SEC_ITEM_1A_PROFILE)
    chunk = chunk_parsed_section(section)[0]
    forged = DocumentChunk.model_construct(**{**chunk.model_dump(), "schema_version": "chunk.v9"})

    with pytest.raises(DocumentIndexError) as error:
        verify_document_chunk(forged)

    assert error.value.code is DocumentIndexCode.UNKNOWN_CHUNK_VERSION


def test_parsed_section_rejects_unknown_parser_version() -> None:
    section = parse_sec_item_1a(_snapshot(_html("Risk.")), SEC_ITEM_1A_PROFILE)
    forged = ParsedDocumentSection.model_construct(
        **{**section.model_dump(), "parser_version": "sec-item-1a-parser.v9"}
    )

    with pytest.raises(DocumentIndexError) as error:
        verify_parsed_document_section(forged)

    assert error.value.code is DocumentIndexCode.UNKNOWN_PARSER_VERSION


def test_public_retrieval_api_exports_document_index_contracts() -> None:
    import stock_mates.retrieval as retrieval

    assert retrieval.ParsedDocumentSection is ParsedDocumentSection
    assert retrieval.parse_sec_item_1a is parse_sec_item_1a
    assert retrieval.normalize_extracted_text is normalize_extracted_text
