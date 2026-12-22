from __future__ import annotations

from datetime import datetime, timezone

import pytest

from stock_mates.retrieval import PolicyDecision, build_document_snapshot, build_static_registry
from stock_mates.retrieval.document_index import DocumentIndexCode, DocumentIndexError
from stock_mates.retrieval.document_index import verify_parsed_document_section
from tests.support_document_index import build_document_index_metadata, chunk_parsed_section
from stock_mates.retrieval.sec_10q_narrative import (
    SEC_10Q_NARRATIVE_PROFILE,
    Sec10QSectionDiagnostic,
    Sec10QSectionStatus,
    parse_sec_10q_narratives,
)
from stock_mates.retrieval.sec_html import parse_sec_html_blocks


def _policy(*, internal_analysis: PolicyDecision = PolicyDecision.ALLOWED):
    return next(
        policy
        for policy in build_static_registry().source_policies
        if policy.policy_id == "sec-edgar.public-data"
    ).model_copy(update={"internal_analysis": internal_analysis})


def _snapshot(content: str, *, internal_analysis: PolicyDecision = PolicyDecision.ALLOWED):
    return build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id="0000999001",
        document_id="sec-edgar:0000999001:0000999001-26-000004:10-q:primary",
        source_version_id="0000999001-26-000004",
        published_at=datetime(2026, 5, 2, 10, 30, tzinfo=timezone.utc),
        captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=(
            "https://www.sec.gov/Archives/edgar/data/999001/"
            "000099900126000004/a10q.htm"
        ),
        content=content,
        source_policy=_policy(internal_analysis=internal_analysis),
    )


def _complete_html(*, liquidity_headings: tuple[str, ...] = ("Liquidity and Capital Resources",), risk_text: str = "Cybersecurity risks increased.") -> str:
    liquidity = "".join(
        f"<h3>{heading}</h3><p>Cash and liquidity remained adequate.</p>"
        for heading in liquidity_headings
    )
    return (
        "<html><body>"
        '<div id="toc"><h2>Part I</h2><h2>Item 2.</h2></div>'
        "<h1>Part I</h1>"
        "<h2>Item 2. Management's Discussion and Analysis</h2>"
        "<p>Quarterly operating discussion.</p>"
        f"{liquidity}"
        "<h2>Item 3. Quantitative and Qualitative Disclosures</h2>"
        "<p>Market risk.</p>"
        "<h2>Item 4. Controls and Procedures</h2>"
        "<p>Disclosure controls were evaluated.</p>"
        "<h1>Part II</h1>"
        "<h2>Item 1. Legal Proceedings</h2><p>None.</p>"
        "<h2>Item 1A. Risk Factors</h2>"
        f"<p>{risk_text}</p>"
        "<h2>Item 2. Unregistered Sales</h2><p>None.</p>"
        "</body></html>"
    )


def test_shared_html_blocks_preserve_tag_level_ordinal_and_filter_toc() -> None:
    blocks = parse_sec_html_blocks(_complete_html())

    assert blocks[0].model_dump() == {
        "ordinal": 0,
        "kind": "heading",
        "tag": "h1",
        "heading_level": 1,
        "text": "Part I",
    }
    assert all("toc" not in block.text.lower() for block in blocks)
    assert [block.ordinal for block in blocks] == list(range(len(blocks)))


def test_parser_returns_fixed_ordered_outcomes_and_preserves_overlap() -> None:
    result = parse_sec_10q_narratives(_snapshot(_complete_html()), SEC_10Q_NARRATIVE_PROFILE)

    assert [outcome.section_key for outcome in result.outcomes] == [
        "mda",
        "liquidity_and_capital_resources",
        "risk_factors",
        "controls_and_procedures",
    ]
    assert all(outcome.status is Sec10QSectionStatus.EXTRACTED for outcome in result.outcomes)
    sections = {outcome.section_key: outcome.section for outcome in result.outcomes}
    assert sections["mda"].paragraphs == (
        "Quarterly operating discussion.",
        "Cash and liquidity remained adequate.",
    )
    assert sections["liquidity_and_capital_resources"].paragraphs == (
        "Cash and liquidity remained adequate.",
    )
    assert all(
        section.parser_version == "sec-10-q-narrative-parser.v1"
        for section in sections.values()
    )


@pytest.mark.parametrize(
    ("headings", "expected"),
    [
        ((), Sec10QSectionStatus.MISSING),
        (
            ("Liquidity and Capital Resources", "Liquidity and Capital Resources"),
            Sec10QSectionStatus.AMBIGUOUS,
        ),
    ],
)
def test_liquidity_heading_allowlist_returns_missing_or_ambiguous_outcome(
    headings: tuple[str, ...], expected: Sec10QSectionStatus
) -> None:
    result = parse_sec_10q_narratives(
        _snapshot(_complete_html(liquidity_headings=headings)),
        SEC_10Q_NARRATIVE_PROFILE,
    )
    outcome = result.outcomes[1]

    assert outcome.status is expected
    assert outcome.section is None
    assert outcome.diagnostic_code is not None


def test_risk_factors_preserve_explicit_no_material_changes_text() -> None:
    result = parse_sec_10q_narratives(
        _snapshot(_complete_html(risk_text="There have been no material changes.")),
        SEC_10Q_NARRATIVE_PROFILE,
    )

    assert result.outcomes[2].section.paragraphs == (
        "There have been no material changes.",
    )


def test_missing_part_ii_item_1a_is_not_inferred_as_unchanged() -> None:
    html = _complete_html().replace(
        "<h2>Item 1A. Risk Factors</h2><p>Cybersecurity risks increased.</p>", ""
    )
    result = parse_sec_10q_narratives(_snapshot(html), SEC_10Q_NARRATIVE_PROFILE)

    outcome = result.outcomes[2]
    assert outcome.status is Sec10QSectionStatus.MISSING
    assert outcome.section is None


def test_duplicate_item_numbers_are_resolved_by_part_context() -> None:
    result = parse_sec_10q_narratives(_snapshot(_complete_html()), SEC_10Q_NARRATIVE_PROFILE)

    assert result.outcomes[0].section.heading.startswith("Item 2.")
    assert result.outcomes[2].section.heading == "Item 1A. Risk Factors"


def test_item_4_may_end_at_supported_end_of_document() -> None:
    html = _complete_html().split("<h1>Part II</h1>", 1)[0] + "</body></html>"
    result = parse_sec_10q_narratives(_snapshot(html), SEC_10Q_NARRATIVE_PROFILE)

    assert result.outcomes[3].status is Sec10QSectionStatus.EXTRACTED
    assert result.outcomes[2].status is Sec10QSectionStatus.MISSING


def test_document_level_malformed_html_raises_safe_parser_error() -> None:
    with pytest.raises(DocumentIndexError) as error:
        parse_sec_10q_narratives(
            _snapshot("<html><body><h1>Part I</h1><h2>Item 2.</h3></body></html>"),
            SEC_10Q_NARRATIVE_PROFILE,
        )

    assert error.value.code is DocumentIndexCode.MALFORMED_INPUT


def test_parser_requires_internal_analysis_policy() -> None:
    with pytest.raises(DocumentIndexError) as error:
        parse_sec_10q_narratives(
            _snapshot(
                _complete_html(),
                internal_analysis=PolicyDecision.REQUIRES_REVIEW,
            ),
            SEC_10Q_NARRATIVE_PROFILE,
        )

    assert error.value.code is DocumentIndexCode.POLICY_BLOCKED


def test_parser_verifier_accepts_only_pinned_versions() -> None:
    result = parse_sec_10q_narratives(_snapshot(_complete_html()), SEC_10Q_NARRATIVE_PROFILE)
    section = result.outcomes[0].section
    verify_parsed_document_section(section)
    forged = section.model_copy(update={"parser_version": "sec-arbitrary-parser.v1"})

    with pytest.raises(DocumentIndexError) as error:
        verify_parsed_document_section(forged)

    assert error.value.code is DocumentIndexCode.UNKNOWN_PARSER_VERSION


def test_v1_index_rejects_mixed_10k_and_10q_parser_versions() -> None:
    from stock_mates.retrieval.sec_item_1a import SEC_ITEM_1A_PROFILE, parse_sec_item_1a

    ten_q_snapshot = _snapshot(_complete_html())
    ten_q_section = parse_sec_10q_narratives(
        ten_q_snapshot, SEC_10Q_NARRATIVE_PROFILE
    ).outcomes[0].section
    ten_k_snapshot = build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id="0000999001",
        document_id="sec-edgar:0000999001:0000999001-26-000003:10-k:primary",
        source_version_id="0000999001-26-000003",
        published_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        captured_at=datetime(2026, 7, 17, tzinfo=timezone.utc),
        media_type="text/html",
        content=(
            "<html><body><h2>Item 1A. Risk Factors</h2><p>Annual risk.</p>"
            "<h2>Item 1B.</h2></body></html>"
        ),
        source_policy=_policy(),
    )
    ten_k_section = parse_sec_item_1a(ten_k_snapshot, SEC_ITEM_1A_PROFILE)

    with pytest.raises(DocumentIndexError) as error:
        build_document_index_metadata(
            (
                *chunk_parsed_section(ten_k_section),
                *chunk_parsed_section(ten_q_section),
            ),
            snapshots=(ten_k_snapshot, ten_q_snapshot),
            sqlite_version="3.45.0",
        )

    assert error.value.code is DocumentIndexCode.INTEGRITY_FAILED


@pytest.mark.parametrize("html", [
    # MD&A heading with no paragraph before Item 3.
    _complete_html(liquidity_headings=()).replace("<p>Quarterly operating discussion.</p>", ""),
    # MD&A heading with no Item 3 end heading.
    _complete_html().replace("<h2>Item 3. Quantitative and Qualitative Disclosures</h2>", ""),
])
def test_bounded_section_without_paragraphs_or_end_heading_is_malformed(html) -> None:
    mda = parse_sec_10q_narratives(_snapshot(html), SEC_10Q_NARRATIVE_PROFILE).outcomes[0]

    assert mda.section_key == "mda"
    assert mda.status is Sec10QSectionStatus.MALFORMED
    assert mda.diagnostic_code is Sec10QSectionDiagnostic.SECTION_MALFORMED
    assert mda.section is None
    # Liquidity is a subsection of MD&A: it inherits MD&A's failure instead of being parsed alone.
    liquidity = parse_sec_10q_narratives(_snapshot(html), SEC_10Q_NARRATIVE_PROFILE).outcomes[1]
    assert (liquidity.section_key, liquidity.status, liquidity.diagnostic_code) == (
        "liquidity_and_capital_resources", Sec10QSectionStatus.MALFORMED, Sec10QSectionDiagnostic.SECTION_MALFORMED)
