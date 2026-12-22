from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, inspect, select, text

from stock_mates.retrieval import PolicyReviewStatus, build_document_snapshot, build_static_registry
from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval.document_index import DocumentIndexCode, DocumentIndexError
from stock_mates.retrieval.sec_8k_events import build_sec_8k_declaration
from stock_mates.retrieval.sec_8k_events import Sec8KItemStatus
from stock_mates.retrieval.sec_10q_narrative import Sec10QSectionStatus
from stock_mates.retrieval.sec_filing_extraction import (
    GenericExtractionCode,
    GenericExtractionError,
    TypedAvailability,
    build_sec_filing_extraction_manifest,
    extract_sec_filing,
    load_verified_document_sections,
    project_10q_status,
    project_8k_status,
    project_document_error,
    verify_generic_document_sections,
    verify_sec_filing_extraction_manifest,
)
from tests.support_sec_filing_extraction import build_generic_document_sections
from stock_mates.retrieval.sec_primary_filing import (
    build_sec_primary_filing_metadata,
    canonical_sec_archive_url,
)
from stock_mates.storage.db import (
    DocumentStorageSchemaError,
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import (
    GenericDocumentSectionV1Row,
    SecFilingExtractionManifestV1Row,
)
from stock_mates.storage.sec_filing_extraction import (
    SecFilingExtractionRepository,
)
from stock_mates.storage.sec_primary_filing import (
    SecPrimaryFilingMetadataV2Repository,
)


def _policy(**updates):
    policy = next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )
    return policy.model_copy(update=updates)


def _filing(form: str = "10-K", **updates):
    values = {
        "symbol": "AAPL",
        "cik": "0000999001",
        "form_type": form,
        "accession_number": "0000999001-26-000001",
        "filing_date": date(2026, 1, 1),
        "report_date": date(2025, 12, 31),
        "acceptance_datetime": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "primary_document": "a10k.htm",
        "metadata": ProviderMetadata(provider="sec_edgar", source="fixture"),
    }
    values.update(updates)
    return SecFiling(**values)


def _snapshot(
    content: str, *, media_type: str = "text/html", policy=None, filing=None
):
    filing = filing or _filing()
    return build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id=filing.cik,
        document_id=(
            f"sec-edgar:{filing.cik}:{filing.accession_number}:"
            f"{filing.form_type.lower()}:primary"
        ),
        source_version_id=filing.accession_number,
        published_at=filing.acceptance_datetime,
        captured_at=datetime(2026, 7, 24, tzinfo=timezone.utc),
        media_type=media_type,
        source_url=canonical_sec_archive_url(
            cik=filing.cik,
            accession=filing.accession_number,
            primary_document=filing.primary_document or "",
        ),
        content=content,
        source_policy=policy or _policy(),
    )


def test_generic_sections_cover_visible_blocks_once_with_preamble_and_lists() -> None:
    snapshot = _snapshot(
        """
        <html><body>
          <div>Preface <span>inline fact</span></div>
          <h1>First heading</h1>
          <ul><li>First item</li><li>Second item</li></ul>
          <h2>Second heading</h2><table><tr><td>A</td><td>B</td></tr></table>
        </body></html>
        """
    )

    sections = build_generic_document_sections(snapshot)

    assert [section.section_ordinal for section in sections] == [0, 1, 2]
    assert [(section.first_block_ordinal, section.last_block_ordinal) for section in sections] == [
        (0, 0),
        (1, 3),
        (4, 6),
    ]
    assert [section.heading for section in sections] == [None, "First heading", "Second heading"]
    assert sections[0].content == ("Preface inline fact",)
    assert sections[1].content == ("First heading", "First item", "Second item")
    assert sections[2].content == ("Second heading", "A", "B")
    assert all(section.evidence_kind == "generic_unstructured" for section in sections)
    verify_generic_document_sections(snapshot, sections)


def test_generic_sections_preserve_inline_xbrl_and_exclude_hidden_content() -> None:
    snapshot = _snapshot(
        """
        <div>
          Revenue <ix:nonNumeric>rose</ix:nonNumeric>.
          <ix:hidden>hidden fact</ix:hidden>
          <span aria-hidden="true">also hidden</span>
        </div>
        """
    )

    sections = build_generic_document_sections(snapshot)

    assert sections[0].content == ("Revenue rose.",)


def test_plain_text_is_one_whole_document_section() -> None:
    sections = build_generic_document_sections(
        _snapshot("First paragraph.\n\nSecond paragraph.", media_type="text/plain")
    )

    assert len(sections) == 1
    assert sections[0].heading is None
    assert sections[0].content == ("First paragraph.", "Second paragraph.")
    assert sections[0].first_block_ordinal == 0
    assert sections[0].last_block_ordinal == 1


def test_empty_visible_content_is_a_typed_failure() -> None:
    with pytest.raises(GenericExtractionError) as error:
        build_generic_document_sections(_snapshot("<script>hidden</script>"))

    assert error.value.code is GenericExtractionCode.EMPTY_VISIBLE_CONTENT


def test_safe_nonhidden_recovery_is_manifest_bound() -> None:
    filing = _filing()
    snapshot = _snapshot("<div><p>Visible.</div>", filing=filing)
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)

    manifest, sections = extract_sec_filing(snapshot, metadata)

    assert sections[0].content == ("Visible.",)
    assert manifest.safe_diagnostics == (
        "recovered_non_hidden_container_mismatch",
    )


def test_recovery_crossing_hidden_state_fails_closed() -> None:
    with pytest.raises(GenericExtractionError) as error:
        build_generic_document_sections(
            _snapshot("<div hidden><p>Hidden.</div>")
        )

    assert error.value.code is GenericExtractionCode.MALFORMED_STRUCTURE


def test_aggregate_normalized_output_limit_is_utf8_bytes(monkeypatch) -> None:
    monkeypatch.setattr(
        "stock_mates.retrieval.sec_filing_extraction.MAX_DOCUMENT_UTF8_BYTES",
        4,
    )

    with pytest.raises(GenericExtractionError) as error:
        build_generic_document_sections(_snapshot("<p>ééé</p>"))

    assert error.value.code is GenericExtractionCode.OUTPUT_LIMIT_EXCEEDED


def test_internal_analysis_policy_denial_is_terminal() -> None:
    denied = _policy(internal_analysis="prohibited")

    with pytest.raises(DocumentIndexError) as error:
        build_generic_document_sections(_snapshot("<p>Visible.</p>", policy=denied))

    assert error.value.code is DocumentIndexCode.POLICY_BLOCKED


@pytest.mark.parametrize(
    ("code", "availability"),
    [
        (DocumentIndexCode.SECTION_NOT_FOUND, TypedAvailability.MISSING),
        (DocumentIndexCode.SECTION_AMBIGUOUS, TypedAvailability.AMBIGUOUS),
        (DocumentIndexCode.MALFORMED_INPUT, TypedAvailability.MALFORMED),
        (DocumentIndexCode.UNSUPPORTED_MEDIA_TYPE, TypedAvailability.UNSUPPORTED),
        (DocumentIndexCode.UNSUPPORTED_PROFILE, TypedAvailability.UNSUPPORTED),
        (DocumentIndexCode.UNSUPPORTED_FORM, TypedAvailability.UNSUPPORTED),
    ],
)
def test_document_level_parser_errors_have_exhaustive_nonterminal_projection(
    code: DocumentIndexCode, availability: TypedAvailability
) -> None:
    assert project_document_error(DocumentIndexError(code)) is availability


@pytest.mark.parametrize(
    ("status", "availability"),
    [
        (Sec10QSectionStatus.EXTRACTED, TypedAvailability.EXTRACTED),
        (Sec10QSectionStatus.MISSING, TypedAvailability.MISSING),
        (Sec10QSectionStatus.AMBIGUOUS, TypedAvailability.AMBIGUOUS),
        (Sec10QSectionStatus.MALFORMED, TypedAvailability.MALFORMED),
    ],
)
def test_10q_status_mapping_is_exhaustive(status, availability) -> None:
    assert project_10q_status(status) is availability


@pytest.mark.parametrize(
    ("status", "availability"),
    [
        (Sec8KItemStatus.EXTRACTED, TypedAvailability.EXTRACTED),
        (Sec8KItemStatus.MISSING_HEADING, TypedAvailability.MISSING),
        (Sec8KItemStatus.AMBIGUOUS_HEADING, TypedAvailability.AMBIGUOUS),
        (Sec8KItemStatus.MALFORMED_SECTION, TypedAvailability.MALFORMED),
    ],
)
def test_8k_status_mapping_is_exhaustive(status, availability) -> None:
    assert project_8k_status(status) is availability


@pytest.mark.parametrize(
    "code",
    [
        DocumentIndexCode.POLICY_BLOCKED,
        DocumentIndexCode.INTEGRITY_FAILED,
        DocumentIndexCode.UNKNOWN_SECTION_VERSION,
        DocumentIndexCode.UNKNOWN_PARSER_VERSION,
    ],
)
def test_terminal_parser_errors_are_not_projected(code: DocumentIndexCode) -> None:
    with pytest.raises(DocumentIndexError) as error:
        project_document_error(DocumentIndexError(code))

    assert error.value.code is code


def test_section_verifier_rejects_gap_or_overlap() -> None:
    snapshot = _snapshot("<p>One.</p><p>Two.</p>")
    sections = build_generic_document_sections(snapshot)
    forged = (
        sections[0].model_copy(update={"last_block_ordinal": 0}),
    )

    with pytest.raises(GenericExtractionError) as error:
        verify_generic_document_sections(snapshot, forged)

    assert error.value.code is GenericExtractionCode.INTEGRITY_FAILED


def test_unreviewed_policy_is_terminal() -> None:
    with pytest.raises(DocumentIndexError) as error:
        build_generic_document_sections(
            _snapshot(
                "<p>Visible.</p>",
                policy=_policy(policy_review_status=PolicyReviewStatus.UNREVIEWED),
            )
        )

    assert error.value.code is DocumentIndexCode.POLICY_BLOCKED


def test_10k_manifest_has_exact_one_item_1a_outcome_and_reexecutes_parser() -> None:
    filing = _filing()
    snapshot = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Risk.</p><h1>Item 1B Other</h1>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)

    manifest, sections = extract_sec_filing(snapshot, metadata)

    assert [(item.section_key, item.availability) for item in manifest.typed_outcomes] == [
        ("item_1a", TypedAvailability.EXTRACTED)
    ]
    assert manifest.typed_outcomes[0].section_digest is not None
    assert manifest.generic_section_ids == tuple(section.section_id for section in sections)
    verify_sec_filing_extraction_manifest(snapshot, metadata, manifest, sections)


def test_10q_document_failure_projects_to_all_four_fixed_outcomes_in_order() -> None:
    filing = _filing("10-Q")
    snapshot = _snapshot("<div>Table-heavy visible text.</div>", filing=filing)
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)

    manifest, _ = extract_sec_filing(snapshot, metadata)

    assert [item.section_key for item in manifest.typed_outcomes] == [
        "mda",
        "liquidity_and_capital_resources",
        "risk_factors",
        "controls_and_procedures",
    ]
    assert {item.availability for item in manifest.typed_outcomes} == {
        TypedAvailability.MALFORMED
    }
    assert {item.source_status for item in manifest.typed_outcomes} == {
        "malformed_input"
    }


def test_10q_parsed_document_projects_each_fixed_outcome_with_its_status() -> None:
    filing = _filing("10-Q")
    snapshot = _snapshot(
        "<h1>Part I</h1><h2>Item 2. Management's Discussion and Analysis</h2><p>Quarterly discussion.</p>"
        "<h3>Liquidity and Capital Resources</h3><p>Cash remained adequate.</p>"
        "<h2>Item 3. Quantitative and Qualitative Disclosures</h2><p>Market risk.</p>"
        "<h2>Item 4. Controls and Procedures</h2><p>Controls were evaluated.</p>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)

    manifest, sections = extract_sec_filing(snapshot, metadata)

    outcomes = {item.section_key: item for item in manifest.typed_outcomes}
    assert list(outcomes) == ["mda", "liquidity_and_capital_resources", "risk_factors", "controls_and_procedures"]
    for key in ("mda", "liquidity_and_capital_resources", "controls_and_procedures"):
        assert outcomes[key].availability is TypedAvailability.EXTRACTED
        assert outcomes[key].source_status == "extracted" and outcomes[key].section_digest is not None
    # No Part II: risk factors are missing, never inferred.
    assert outcomes["risk_factors"].source_status == "missing" and outcomes["risk_factors"].section_digest is None
    verify_sec_filing_extraction_manifest(snapshot, metadata, manifest, sections)


def test_8k_manifest_uses_declaration_order_and_exact_status_mapping() -> None:
    filing = _filing("8-K")
    snapshot = _snapshot(
        """
        <div>Item 2.02 Results of Operations and Financial Condition</div>
        <p>Results.</p>
        """,
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    declaration = build_sec_8k_declaration(filing, items="2.02,9.01")

    manifest, _ = extract_sec_filing(snapshot, metadata, declaration=declaration)

    assert [item.section_key for item in manifest.typed_outcomes] == [
        "item_2_02",
        "item_9_01",
    ]
    assert [item.availability for item in manifest.typed_outcomes] == [
        TypedAvailability.EXTRACTED,
        TypedAvailability.MISSING,
    ]
    assert manifest.typed_declaration_digest == declaration.declaration_digest


def test_8ka_uses_amendment_profile_with_declaration_cardinality() -> None:
    filing = _filing("8-K/A")
    snapshot = _snapshot(
        "<div>Item 8.01 Other Events</div><p>Amended event.</p>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    declaration = build_sec_8k_declaration(filing, items="8.01")

    manifest, _ = extract_sec_filing(snapshot, metadata, declaration=declaration)

    assert len(manifest.typed_outcomes) == 1
    assert manifest.typed_outcomes[0].parser_profile == "sec-8-k-a-event.v1"
    assert manifest.typed_outcomes[0].section_key == "item_8_01"
    assert manifest.typed_outcomes[0].availability is TypedAvailability.EXTRACTED


def test_8k_missing_or_mismatched_declaration_is_terminal() -> None:
    filing = _filing("8-K")
    snapshot = _snapshot("<p>Visible.</p>", filing=filing)
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)

    with pytest.raises(GenericExtractionError) as missing:
        extract_sec_filing(snapshot, metadata)
    other = _filing(
        "8-K",
        accession_number="0000999001-26-000002",
        primary_document="other.htm",
    )
    declaration = build_sec_8k_declaration(other, items="2.02")
    with pytest.raises(GenericExtractionError) as mismatch:
        extract_sec_filing(snapshot, metadata, declaration=declaration)

    assert missing.value.code is GenericExtractionCode.DECLARATION_REQUIRED
    assert mismatch.value.code is GenericExtractionCode.IDENTITY_MISMATCH


def test_def_14a_extracts_generic_sections_with_empty_typed_outcomes() -> None:
    filing = _filing("DEF 14A", primary_document="def14a.htm")
    snapshot = _snapshot(
        """
        <html><body>
        <p>Notice of Annual Meeting of Shareholders.</p>
        <h1>Proposal 1 Election of Directors</h1>
        <p>The Board recommends a vote for the nominees listed below.</p>
        <h1>Executive Compensation</h1>
        <p>Summary compensation narrative for named executive officers.</p>
        </body></html>
        """,
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)

    manifest, sections = extract_sec_filing(snapshot, metadata)
    verified = load_verified_document_sections(snapshot, metadata, manifest)
    again, again_sections = extract_sec_filing(snapshot, metadata)

    assert metadata.form == "DEF 14A"
    assert snapshot.document_id.endswith(":def 14a:primary")
    assert manifest.form == "DEF 14A"
    assert manifest.typed_outcomes == ()
    assert manifest.typed_declaration is None
    assert verified == ()
    assert sections
    assert all(section.evidence_kind == "generic_unstructured" for section in sections)
    assert any(
        section.heading == "Proposal 1 Election of Directors" for section in sections
    )
    assert any(section.heading == "Executive Compensation" for section in sections)
    joined = "\n".join(
        block for section in sections for block in section.content
    )
    assert "Board recommends a vote" in joined
    assert "named executive officers" in joined
    assert manifest.generic_section_ids == tuple(
        section.section_id for section in sections
    )
    assert again == manifest
    assert again_sections == sections
    verify_sec_filing_extraction_manifest(snapshot, metadata, manifest, sections)


@pytest.mark.parametrize("form", ["10-K/A", "10-Q/A"])
def test_amendment_preserves_generic_sections_without_claiming_typed_parser(form):
    filing = _filing(form, primary_document="amendment.htm")
    snapshot = _snapshot(
        "<h2>Item 15. Exhibits</h2><p>Amended exhibit listing.</p>",
        filing=filing)
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    assert manifest.form == form
    assert manifest.typed_outcomes == ()
    assert sections
    assert load_verified_document_sections(snapshot, metadata, manifest) == ()
    verify_sec_filing_extraction_manifest(snapshot, metadata, manifest, sections)


def test_def_14a_rejects_unexpected_8k_declaration() -> None:
    filing = _filing("DEF 14A", primary_document="def14a.htm")
    snapshot = _snapshot("<p>Proxy narrative.</p>", filing=filing)
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    declaration = build_sec_8k_declaration(
        _filing("8-K", primary_document="a8k.htm"), items="2.02"
    )

    with pytest.raises(GenericExtractionError) as error:
        extract_sec_filing(snapshot, metadata, declaration=declaration)

    assert error.value.code is GenericExtractionCode.IDENTITY_MISMATCH


def test_manifest_verification_rejects_typed_digest_tampering() -> None:
    filing = _filing()
    snapshot = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Risk.</p><h1>Item 1B Other</h1>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    forged_outcome = manifest.typed_outcomes[0].model_copy(
        update={"section_digest": "0" * 64}
    )
    forged = build_sec_filing_extraction_manifest(
        snapshot=snapshot,
        metadata=metadata,
        typed_outcomes=(forged_outcome,),
        generic_sections=sections,
    )

    with pytest.raises(GenericExtractionError) as error:
        verify_sec_filing_extraction_manifest(
            snapshot, metadata, forged, sections
        )

    assert error.value.code is GenericExtractionCode.INTEGRITY_FAILED


def test_repository_atomically_round_trips_and_reexecutes_typed_parser(tmp_path) -> None:
    filing = _filing()
    snapshot = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Risk.</p><h1>Item 1B Other</h1>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    engine = create_engine_for_path(tmp_path / "extraction.db")
    init_database(engine)
    session = create_session_factory(engine)()
    DocumentSnapshotRepository(session).save(snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save(metadata)
    repository = SecFilingExtractionRepository(session)

    repository.save(manifest, sections)

    assert repository.load(manifest.manifest_id) == (manifest, sections)
    assert session.scalar(
        select(func.count()).select_from(GenericDocumentSectionV1Row)
    ) == len(sections)
    assert session.scalar(
        select(func.count()).select_from(SecFilingExtractionManifestV1Row)
    ) == 1
    with pytest.raises(GenericExtractionError) as duplicate:
        repository.save(manifest, sections)
    assert duplicate.value.code is GenericExtractionCode.DUPLICATE_ARTIFACT
    session.rollback()
    assert session.scalar(
        select(func.count()).select_from(GenericDocumentSectionV1Row)
    ) == 0
    session.close()
    engine.dispose()


def test_list_manifest_ids_for_forms_filters_and_orders(tmp_path) -> None:
    filing_10k = _filing()
    filing_10q = _filing(
        form="10-Q",
        accession_number="0000999001-26-000010",
        filing_date=date(2026, 5, 1),
        report_date=date(2026, 3, 31),
        acceptance_datetime=datetime(2026, 5, 1, tzinfo=timezone.utc),
        primary_document="a10q.htm",
    )
    snapshot_10k = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Risk.</p><h1>Item 1B Other</h1>",
        filing=filing_10k,
    )
    snapshot_10q = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Quarter risk.</p>",
        filing=filing_10q,
    )
    metadata_10k = build_sec_primary_filing_metadata(
        snapshot=snapshot_10k, filing=filing_10k
    )
    metadata_10q = build_sec_primary_filing_metadata(
        snapshot=snapshot_10q, filing=filing_10q
    )
    manifest_10k, sections_10k = extract_sec_filing(snapshot_10k, metadata_10k)
    manifest_10q, sections_10q = extract_sec_filing(snapshot_10q, metadata_10q)
    engine = create_engine_for_path(tmp_path / "extraction-list.db")
    init_database(engine)
    session = create_session_factory(engine)()
    DocumentSnapshotRepository(session).save_or_verify_exact(snapshot_10k)
    DocumentSnapshotRepository(session).save_or_verify_exact(snapshot_10q)
    SecPrimaryFilingMetadataV2Repository(session).save_or_verify_exact(metadata_10k)
    SecPrimaryFilingMetadataV2Repository(session).save_or_verify_exact(metadata_10q)
    repository = SecFilingExtractionRepository(session)
    repository.save_or_verify_exact(manifest_10k, sections_10k)
    repository.save_or_verify_exact(manifest_10q, sections_10q)
    session.commit()

    assert repository.list_manifest_ids_for_forms(frozenset()) == ()
    only_10k = repository.list_manifest_ids_for_forms(frozenset({"10-K"}))
    assert only_10k == (manifest_10k.manifest_id,)
    both = repository.list_manifest_ids_for_forms(frozenset({"10-K", "10-Q"}))
    assert both == tuple(
        sorted(
            (manifest_10k.manifest_id, manifest_10q.manifest_id),
            key=lambda manifest_id: (
                (
                    snapshot_10k.snapshot_id
                    if manifest_id == manifest_10k.manifest_id
                    else snapshot_10q.snapshot_id
                ),
                manifest_id,
            ),
        )
    )
    session.close()
    engine.dispose()


def test_save_or_verify_exact_reuses_identical_extraction(tmp_path) -> None:
    filing = _filing()
    snapshot = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Risk.</p><h1>Item 1B Other</h1>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    engine = create_engine_for_path(tmp_path / "extraction-idempotent.db")
    init_database(engine)
    session = create_session_factory(engine)()
    DocumentSnapshotRepository(session).save_or_verify_exact(snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save_or_verify_exact(metadata)
    repository = SecFilingExtractionRepository(session)

    first = repository.save_or_verify_exact(manifest, sections)
    session.commit()
    reused = repository.save_or_verify_exact(manifest, sections)

    assert first == (manifest, sections)
    assert reused == (manifest, sections)
    assert session.scalar(
        select(func.count()).select_from(SecFilingExtractionManifestV1Row)
    ) == 1
    session.close()
    engine.dispose()


def test_save_or_verify_exact_rejects_foreign_manifest_for_snapshot(tmp_path) -> None:
    filing = _filing()
    snapshot = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Risk.</p><h1>Item 1B Other</h1>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    engine = create_engine_for_path(tmp_path / "extraction-conflict.db")
    init_database(engine)
    session = create_session_factory(engine)()
    DocumentSnapshotRepository(session).save_or_verify_exact(snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save_or_verify_exact(metadata)
    repository = SecFilingExtractionRepository(session)
    repository.save_or_verify_exact(manifest, sections)
    session.commit()

    forged_id = "a" * 64
    assert forged_id != manifest.manifest_id
    forged = manifest.model_copy(update={"manifest_id": forged_id})
    with pytest.raises(GenericExtractionError) as error:
        repository.save_or_verify_exact(forged, sections)
    assert error.value.code is GenericExtractionCode.IDENTITY_MISMATCH
    session.rollback()
    assert repository.load(manifest.manifest_id) == (manifest, sections)
    session.close()
    engine.dispose()


def test_save_or_verify_exact_rejects_unequal_sections(tmp_path) -> None:
    filing = _filing()
    snapshot = _snapshot(
        "<h1>Item 1A Risk Factors</h1><p>Risk.</p><h1>Item 1B Other</h1>",
        filing=filing,
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    engine = create_engine_for_path(tmp_path / "extraction-unequal.db")
    init_database(engine)
    session = create_session_factory(engine)()
    DocumentSnapshotRepository(session).save_or_verify_exact(snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save_or_verify_exact(metadata)
    repository = SecFilingExtractionRepository(session)
    repository.save_or_verify_exact(manifest, sections)
    session.commit()

    tampered_sections = (
        sections[0].model_copy(
            update={"content": ("tampered",), "section_digest": sections[0].section_digest}
        ),
        *sections[1:],
    )
    with pytest.raises(GenericExtractionError) as error:
        repository.save_or_verify_exact(manifest, tampered_sections)
    assert error.value.code in {
        GenericExtractionCode.INTEGRITY_FAILED,
        GenericExtractionCode.IDENTITY_MISMATCH,
    }
    session.rollback()
    assert repository.load(manifest.manifest_id) == (manifest, sections)
    session.close()
    engine.dispose()


def test_partial_extraction_schema_fails_before_database_mutation(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "partial.db")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE sec_filing_extraction_manifest_v1 "
                "(manifest_id VARCHAR(64) PRIMARY KEY)"
            )
        )
    before = set(inspect(engine).get_table_names())

    with pytest.raises(DocumentStorageSchemaError):
        init_database(engine)

    assert set(inspect(engine).get_table_names()) == before
    engine.dispose()


def test_repository_requires_storage_allowed_before_mutation(
    tmp_path, monkeypatch
) -> None:
    filing = _filing()
    snapshot = _snapshot("<p>Visible.</p>", filing=filing)
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    engine = create_engine_for_path(tmp_path / "denied.db")
    init_database(engine)
    session = create_session_factory(engine)()
    DocumentSnapshotRepository(session).save(snapshot)
    SecPrimaryFilingMetadataV2Repository(session).save(metadata)
    denied_snapshot = snapshot.model_copy(
        update={"source_policy": _policy(storage="prohibited")}
    )
    monkeypatch.setattr(
        DocumentSnapshotRepository,
        "load",
        lambda self, snapshot_id: denied_snapshot,
    )
    monkeypatch.setattr(
        SecPrimaryFilingMetadataV2Repository,
        "load",
        lambda self, snapshot_id: metadata,
    )

    with pytest.raises(DocumentIndexError) as error:
        SecFilingExtractionRepository(session).save(manifest, sections)

    assert error.value.code is DocumentIndexCode.POLICY_BLOCKED
    assert session.scalar(
        select(func.count()).select_from(GenericDocumentSectionV1Row)
    ) == 0
    session.rollback()
    session.close()
    engine.dispose()


def test_extraction_contracts_are_public_retrieval_exports() -> None:
    import stock_mates.retrieval as retrieval

    assert retrieval.GenericDocumentSectionV1 is not None
    assert retrieval.SecFilingExtractionManifestV1 is not None
    assert retrieval.TypedSectionOutcomeV1 is not None
    assert retrieval.extract_sec_filing is extract_sec_filing
