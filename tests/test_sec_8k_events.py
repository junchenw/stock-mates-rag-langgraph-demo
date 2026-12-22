from datetime import date, datetime, timezone

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import text

from stock_mates.config import Settings
from stock_mates.data.exceptions import ProviderDataValidationError
from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider
from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval.catalog import build_static_registry
from stock_mates.retrieval.contracts import PolicyDecision
from stock_mates.retrieval.documents import build_document_snapshot
from stock_mates.retrieval.document_index import DocumentIndexCode, DocumentIndexError
from tests.support_document_index import chunk_parsed_section
from stock_mates.retrieval.sec_html import parse_sec_html_blocks
from stock_mates.retrieval.sec_8k_events import SEC_8K_TAXONOMY, Sec8KEventTarget, Sec8KExhibitTarget, Sec8KItemStatus, Sec8KRetrievalQuery, build_sec_accession_manifest, build_sec_8k_declaration, parse_sec_8k_events, parse_sec_8k_html_exhibit, parse_sec_filing_detail_manifest, scan_sec_8k_html_structure, validate_sec_8k_exhibit_reference
from stock_mates.storage.db import DocumentStorageSchemaError, create_engine_for_path, init_database


def _policy():
    policy = next(
        item for item in build_static_registry().source_policies if item.policy_id == "sec-edgar.public-data"
    )
    return policy.model_copy(
        update={"storage": PolicyDecision.ALLOWED, "internal_analysis": PolicyDecision.ALLOWED}
    )


def _filing(*, accession="0000000001-26-000001", form="8-K", cik="0000000001", accepted_hour=12):
    return SecFiling(
        symbol="AAPL",
        cik=cik,
        accession_number=accession,
        form_type=form,
        filing_date=date(2026, 2, 3),
        report_date=date(2026, 2, 2),
        acceptance_datetime=datetime(2026, 2, 3, accepted_hour, tzinfo=timezone.utc),
        primary_document="form8k.htm",
        metadata=ProviderMetadata(provider="sec_edgar", source="fixture"),
    )


def _snapshot(html: str, *, filing=None):
    filing = filing or _filing()
    return build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id=filing.cik,
        document_id=f"sec-edgar:{filing.cik}:{filing.accession_number}:{filing.form_type.lower()}:primary",
        source_version_id=filing.accession_number,
        published_at=filing.acceptance_datetime,
        captured_at=datetime(2026, 2, 3, 13, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=f"https://www.sec.gov/Archives/edgar/data/1/{filing.accession_number.replace('-', '')}/form8k.htm",
        content=html,
        source_policy=_policy(),
    )


def _declaration(filing=None, items="8.01"):
    return build_sec_8k_declaration(filing or _filing(), items=items)


def test_taxonomy_is_pinned_to_current_form_revision_and_cybersecurity_item() -> None:
    assert SEC_8K_TAXONOMY.taxonomy_id == "sec-form-8-k-items"
    assert SEC_8K_TAXONOMY.source_form_revision == "SEC 873 (02-25)"
    cyber = next(item for item in SEC_8K_TAXONOMY.items if item.item_number == "1.05")
    assert cyber.official_caption == "Material Cybersecurity Incidents"
    assert cyber.section_number == 1


def test_dedicated_scanner_handles_div_table_and_ignores_hidden_inline_xbrl() -> None:
    blocks = scan_sec_8k_html_structure(
        "<html><body><div style='display:none'>Item 9.99 Hidden</div>"
        "<div>Item 2.02 Results of Operations and Financial Condition</div>"
        "<table><tr><td>Revenue increased.</td></tr></table></body></html>"
    )
    assert [block.text for block in blocks] == [
        "Item 2.02 Results of Operations and Financial Condition",
        "Revenue increased.",
    ]

    nested = scan_sec_8k_html_structure(
        "<div><div><span>Item 1.05 Material Cybersecurity Incidents</span></div>"
        "<div><span>Incident details.</span></div></div>"
    )
    assert [block.text for block in nested] == [
        "Item 1.05 Material Cybersecurity Incidents",
        "Incident details.",
    ]


def test_dedicated_scanner_treats_void_start_and_self_closing_syntax_equivalently() -> None:
    start_tag_blocks = scan_sec_8k_html_structure(
        "<html><head><meta charset='utf-8'></head><body><div>First<br>second</div></body></html>"
    )
    self_closing_blocks = scan_sec_8k_html_structure(
        "<html><head><meta charset='utf-8'/></head><body><div>First<br/>second</div></body></html>"
    )

    assert self_closing_blocks == start_tag_blocks
    assert [(block.ordinal, block.tag, block.text) for block in self_closing_blocks] == [
        (0, "div", "First second"),
    ]


def test_dedicated_scanner_balances_self_closing_non_void_elements_for_item_901_references() -> None:
    manifest = build_sec_accession_manifest(
        accession="0000000001-26-000001",
        documents=({"sequence": "2", "filename": "release.htm", "document_type": "EX-99.1"},),
    )
    primary = _snapshot(
        "<html><head><meta charset='utf-8'/></head><body>"
        "<div>Item 9.01 Financial Statements and Exhibits</div>"
        "<table><tr><td/><td>EX-99.1</td><td><a href='release.htm'>release.htm</a></td></tr></table>"
        "</body></html>"
    )

    blocks = scan_sec_8k_html_structure(primary.content)

    assert [(block.ordinal, block.tag, block.text) for block in blocks] == [
        (0, "div", "Item 9.01 Financial Statements and Exhibits"),
        (1, "td", "EX-99.1"),
        (2, "td", "release.htm"),
    ]
    assert validate_sec_8k_exhibit_reference(primary, manifest, "EX-99.1").filename == "release.htm"


@pytest.mark.parametrize("content", ("<div><span>broken</div></span>", "<div>unterminated"))
def test_dedicated_scanner_rejects_genuine_mismatched_or_unclosed_structure(content: str) -> None:
    with pytest.raises(DocumentIndexError) as error:
        scan_sec_8k_html_structure(content)

    assert error.value.code is DocumentIndexCode.MALFORMED_INPUT


def test_existing_html_tokenizer_contract_is_unchanged() -> None:
    blocks = parse_sec_html_blocks("<div>ignored</div><h2>Item 1A</h2><p>Risk.</p>")
    assert [(block.ordinal, block.tag, block.text) for block in blocks] == [
        (0, "h2", "Item 1A"),
        (1, "p", "Risk."),
    ]


def test_allowlisted_html_exhibit_builds_indexable_section() -> None:
    filing = _filing()
    snapshot = build_document_snapshot(
        source_id="sec-edgar", subject_type="cik", subject_id=filing.cik,
        document_id=f"sec-edgar:{filing.cik}:{filing.accession_number}:8-k:exhibit:ex-99.1",
        source_version_id=filing.accession_number, published_at=filing.acceptance_datetime,
        captured_at=datetime(2026, 2, 3, 13, tzinfo=timezone.utc), media_type="text/html",
        source_url="https://www.sec.gov/Archives/edgar/data/1/000000000126000001/release.htm",
        content="<div>Quarterly Results</div><table><tr><td>Revenue increased.</td></tr></table>",
        source_policy=_policy(),
    )
    section = parse_sec_8k_html_exhibit(snapshot, exhibit_type="EX-99.1")
    chunks = chunk_parsed_section(section)
    assert section.section_key == "exhibit_ex99_1"
    assert chunks[0].parser_version == "sec-8-k-html-structure.v1"


def test_declared_item_without_heading_is_a_typed_missing_outcome() -> None:
    result = parse_sec_8k_events(
        _snapshot("<html><body><div>Material agreement disclosed under Item 2.01.</div></body></html>"),
        declaration=_declaration(items="1.01,2.01"),
    )
    assert [outcome.item_number for outcome in result.outcomes] == ["1.01", "2.01"]
    assert result.outcomes[0].status is Sec8KItemStatus.MISSING_HEADING


def test_manifest_type_and_filename_are_authoritative_and_unique() -> None:
    manifest = build_sec_accession_manifest(
        accession="0000000001-26-000001",
        documents=(
            {"sequence": "1", "filename": "form8k.htm", "document_type": "8-K"},
            {"sequence": "2", "filename": "release.htm", "document_type": "EX-99.1"},
        ),
    )
    assert manifest.require_exhibit("EX-99.1").filename == "release.htm"
    with pytest.raises(ValueError):
        build_sec_accession_manifest(
            accession="0000000001-26-000001",
            documents=(
                {"sequence": "2", "filename": "one.htm", "document_type": "EX-99.1"},
                {"sequence": "3", "filename": "two.htm", "document_type": "EX-99.1"},
            ),
        )


def test_filing_detail_manifest_and_primary_reference_must_agree() -> None:
    manifest = parse_sec_filing_detail_manifest(
        "<table class='tableFile'><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>"
        "<tr><td>1</td><td>Current report</td><td><a href='form8k.htm'>form8k.htm</a></td><td>8-K</td></tr>"
        "<tr><td>2</td><td>Exhibit</td><td><a href='release.htm'>release.htm</a></td><td>EX-99.1</td></tr></table>",
        accession="0000000001-26-000001",
    )
    primary = _snapshot(
        "<div>Item 9.01 Financial Statements and Exhibits</div>"
        "<table><tr><td>EX-99.1</td><td><a href='release.htm'>release.htm</a></td></tr></table>"
    )
    assert validate_sec_8k_exhibit_reference(primary, manifest, "EX-99.1").filename == "release.htm"
    mismatched = primary.model_copy(update={"content": primary.content.replace("release.htm", "ex99-1.htm")})
    with pytest.raises(ValueError):
        validate_sec_8k_exhibit_reference(mismatched, manifest, "EX-99.1")

    no_item_901 = _snapshot(
        "<table><tr><td>EX-99.1</td><td><a href='release.htm'>release.htm</a></td></tr></table>"
    )
    with pytest.raises(ValueError):
        validate_sec_8k_exhibit_reference(no_item_901, manifest, "EX-99.1")


def test_filing_detail_manifest_accepts_canonical_inline_viewer_link() -> None:
    accession = "0000000001-26-000001"
    manifest = parse_sec_filing_detail_manifest(
        "<table class='tableFile'><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>"
        "<tr><td>1</td><td>Current report</td><td><a href='/ix?doc=/Archives/edgar/data/1/000000000126000001/form8k.htm'>form8k.htm <span>iXBRL</span></a></td><td>8-K</td><td>1 MB</td></tr>"
        "<tr><td>2</td><td>Exhibit</td><td><a href='/Archives/edgar/data/1/000000000126000001/release.htm'>release.htm</a></td><td>EX-99.1</td><td>2 KB</td></tr>"
        "<tr><td></td><td>Complete submission text file</td><td><a href='/Archives/edgar/data/1/000000000126000001/0000000001-26-000001.txt'>0000000001-26-000001.txt</a></td><td></td><td>2 MB</td></tr></table>",
        accession=accession,
    )

    assert [(item.filename, item.document_type) for item in manifest.documents] == [
        ("form8k.htm", "8-K"),
        ("release.htm", "EX-99.1"),
    ]

    with pytest.raises(ValueError):
        parse_sec_filing_detail_manifest(
            "<table><tr><td>1</td><td>Exhibit</td><td><a href='release.htm'>release.htm iXBRL</a></td><td>EX-99.1</td></tr></table>",
            accession=accession,
        )


@pytest.mark.parametrize(
    "href",
    [
        "/ix?doc=/Archives/edgar/data/1/000000000126999999/form8k.htm",
        "/ix?doc=/Archives/edgar/data/1/000000000126000001/form8k.htm&extra=1",
        "/ix?doc=%2FArchives%2Fedgar%2Fdata%2F1%2F000000000126000001%2Fform8k.htm",
        "/ix?doc=form8k.htm",
        "https://evil.test/ix?doc=/Archives/edgar/data/1/000000000126000001/form8k.htm",
    ],
)
def test_filing_detail_manifest_rejects_unsafe_inline_viewer_links(href: str) -> None:
    with pytest.raises(ValueError):
        parse_sec_filing_detail_manifest(
            "<table class='tableFile'><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>"
            f"<tr><td>1</td><td>Current report</td><td><a href='{href}'>form8k.htm</a></td><td>8-K</td></tr></table>",
            accession="0000000001-26-000001",
        )


def test_filing_detail_manifest_rejects_partially_identified_document_row() -> None:
    with pytest.raises(ValueError):
        parse_sec_filing_detail_manifest(
            "<table class='tableFile'><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>"
            "<tr><td></td><td>Exhibit</td><td><a href='release.htm'>release.htm</a></td><td>EX-99.1</td></tr></table>",
            accession="0000000001-26-000001",
        )


@pytest.mark.parametrize(
    "href",
    [
        "../release.htm",
        "release.htm#x",
        "release.htm?q=1",
        "%2e%2e/release.htm",
        "https://evil.test/release.htm",
        "https://www.sec.gov/Archives/edgar/data/1/000000000126999999/release.htm",
    ],
)
def test_primary_exhibit_reference_rejects_unsafe_links(href: str) -> None:
    manifest = build_sec_accession_manifest(
        accession="0000000001-26-000001",
        documents=({"sequence": "2", "filename": "release.htm", "document_type": "EX-99.1"},),
    )
    primary = _snapshot(
        f"<div>Item 9.01 Financial Statements and Exhibits</div>"
        f"<table><tr><td>EX-99.1</td><td><a href='{href}'>release.htm</a></td></tr></table>"
    )
    with pytest.raises(ValueError):
        validate_sec_8k_exhibit_reference(primary, manifest, "EX-99.1")


def test_provider_acquires_manifest_before_allowlisted_exhibit() -> None:
    requests: list[str] = []
    detail = (
        "<table class='tableFile'><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>"
        "<tr><td>1</td><td>Current report</td><td><a href='form8k.htm'>form8k.htm</a></td><td>8-K</td></tr>"
        "<tr><td>2</td><td>Exhibit</td><td><a href='release.htm'>release.htm</a></td><td>EX-99.1</td></tr></table>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        content = detail if request.url.path.endswith("-index.html") else (
            "<div>Item 9.01 Financial Statements and Exhibits</div>"
            "<table><tr><td>EX-99.1</td><td><a href='release.htm'>release.htm</a></td></tr></table>"
            if request.url.path.endswith("form8k.htm") else "<html><p>Release.</p></html>"
        )
        return httpx.Response(200, headers={"Content-Type": "text/html; charset=utf-8"}, text=content)

    provider = SecEdgarProvider(
        Settings(sec_user_agent="Stock Mates test", provider_max_retries=0, _env_file=None),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )
    filing = _filing()
    primary = provider.acquire_8k_snapshot(
        filing, source_policy=_policy(), captured_at=datetime(2026, 2, 3, 13, tzinfo=timezone.utc)
    )
    manifest = provider.acquire_8k_manifest(filing, source_policy=_policy())
    exhibit = provider.acquire_8k_exhibit_snapshot(
        filing, primary_snapshot=primary, manifest=manifest, exhibit_type="EX-99.1",
        source_policy=_policy(), captured_at=datetime(2026, 2, 3, 13, tzinfo=timezone.utc),
    )
    assert requests[1].endswith("0000000001-26-000001-index.html")
    assert requests[2].endswith("/release.htm")
    assert exhibit.document_id.endswith(":8-k:exhibit:ex-99.1")


def test_exhibit_acquisition_resolves_the_shared_document_byte_limit(monkeypatch) -> None:
    provider = SecEdgarProvider(
        Settings(sec_user_agent="Stock Mates test", provider_max_retries=0, _env_file=None),
        request_delay_seconds=0,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Type": "text/html", "Content-Length": "33"},
                content=b"x" * 33,
            )
        ),
    )
    filing = _filing()
    primary = _snapshot(
        "<div>Item 9.01 Financial Statements and Exhibits</div>"
        "<table><tr><td>EX-99.1</td><td><a href='release.htm'>release.htm</a></td></tr></table>",
        filing=filing,
    )
    manifest = build_sec_accession_manifest(
        accession=filing.accession_number,
        documents=(
            {"sequence": "2", "filename": "release.htm", "document_type": "EX-99.1"},
        ),
    )
    monkeypatch.setattr("stock_mates.retrieval.documents.MAX_DOCUMENT_UTF8_BYTES", 32)

    with pytest.raises(ProviderDataValidationError):
        provider.acquire_8k_exhibit_snapshot(
            filing,
            primary_snapshot=primary,
            manifest=manifest,
            exhibit_type="EX-99.1",
            source_policy=_policy(),
            captured_at=datetime(2026, 2, 3, 13, tzinfo=timezone.utc),
        )

    provider.close()


def test_provider_resolves_declared_items_from_exact_sec_submission_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "filings": {
                    "recent": {
                        "accessionNumber": ["0000000001-26-000001"],
                        "form": ["8-K"],
                        "items": ["1.01,2.02"],
                    }
                }
            },
        )

    provider = SecEdgarProvider(
        Settings(sec_user_agent="Stock Mates test", provider_max_retries=0, _env_file=None),
        request_delay_seconds=0,
        transport=httpx.MockTransport(handler),
    )
    declaration = provider.acquire_8k_declaration(_filing(), source_policy=_policy())
    assert declaration.item_numbers == ("1.01", "2.02")


def test_retrieval_target_is_a_discriminated_one_of() -> None:
    item = Sec8KRetrievalQuery(
        symbol="aapl", cik="1", form_scope=("8-K",), acceptance_at_lte="2026-02-03T12:00:00Z",
        target={"target_kind": "item", "item_number": "2.02"},
    )
    assert isinstance(item.target, Sec8KEventTarget)
    assert item.document_query().parser_profiles == ("sec-8-k-event.v1",)
    exhibit = item.model_copy(update={"target": Sec8KExhibitTarget(exhibit_type="EX-99.1")})
    assert isinstance(exhibit.target, Sec8KExhibitTarget)
    exact_exhibit = exhibit.model_copy(update={"accession": "0000000001-26-000001"})
    assert exact_exhibit.document_query().document_ids == (
        "sec-edgar:0000000001:0000000001-26-000001:8-k:exhibit:ex-99.1",
    )
    both = item.model_copy(update={"form_scope": ("8-K", "8-K/A")})
    assert both.document_query().parser_profiles == (
        "sec-8-k-a-event.v1",
        "sec-8-k-event.v1",
    )
    with pytest.raises(ValidationError):
        Sec8KRetrievalQuery(
            symbol="AAPL", cik="1", form_scope=("8-K",),
            acceptance_at_lte="2026-02-03T12:00:00Z",
            target={"target_kind": "item", "item_number": "2.02", "exhibit_type": "EX-99.1"},
        )






def test_declaration_is_bound_to_authoritative_accession_and_form() -> None:
    declaration = build_sec_8k_declaration(_filing(), items="1.01, 2.02")
    assert declaration.source == "sec-submissions"
    assert declaration.item_numbers == ("1.01", "2.02")
    other = _filing(accession="0000000001-26-000009")
    with pytest.raises(ValueError):
        parse_sec_8k_events(_snapshot("<div>Item 1.01 Agreement</div><p>Text.</p>", filing=other), declaration=declaration)


def test_partial_8k_event_schema_fails_closed(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "events.sqlite3")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE sec_8k_event (record_id VARCHAR(64) PRIMARY KEY)")
    with pytest.raises(DocumentStorageSchemaError, match="8-K event storage schema is incompatible"):
        init_database(engine)
