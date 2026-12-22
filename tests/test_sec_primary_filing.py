from __future__ import annotations

from datetime import date, datetime, timezone
from html import escape

import httpx
import pytest
from sqlalchemy import func, inspect, select, text

from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import (
    DocumentIntegrityError,
    PolicyDecision,
    PolicyReviewStatus,
    build_document_snapshot,
    build_static_registry,
)
from stock_mates.retrieval.sec_primary_filing import (
    SecPrimaryFilingMetadataCode,
    SecPrimaryFilingMetadataError,
    build_sec_primary_filing_metadata,
    canonical_sec_archive_url,
    verify_sec_primary_filing_metadata,
)
from stock_mates.storage.db import (
    DocumentStorageSchemaError,
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.storage.document_snapshots import DocumentSnapshotRepository
from stock_mates.storage.models import SecPrimaryFilingMetadataV2Row
from stock_mates.storage.sec_primary_filing import (
    SecPrimaryFilingMetadataV2Repository,
)


_SEGMENT_SCHEMA = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
 xmlns:link="http://www.xbrl.org/2003/linkbase"
 xmlns:xlink="http://www.w3.org/1999/xlink" targetNamespace="https://example.test/2026">
 <xs:annotation><xs:appinfo><link:linkbaseRef xlink:type="simple"
 xlink:role="http://www.xbrl.org/2003/role/labelLinkbaseRef"
 xlink:href="issuer_lab.xml"/></xs:appinfo></xs:annotation>
 <xs:element name="DivisionMember" id="issuer_DivisionMember"/>
</xs:schema>'''
_SEGMENT_LABELS = '''<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase"
 xmlns:xlink="http://www.w3.org/1999/xlink">
 <link:labelLink xlink:type="extended">
 <link:loc xlink:type="locator" xlink:href="issuer.xsd#issuer_DivisionMember" xlink:label="member"/>
 <link:label xlink:type="resource" xlink:label="a" xml:lang="en">Division A</link:label>
 <link:label xlink:type="resource" xlink:label="b" xml:lang="en">Competing label</link:label>
 <link:labelArc xlink:type="arc" xlink:from="member" xlink:to="a"/>
 <link:labelArc xlink:type="arc" xlink:from="member" xlink:to="b"/>
 </link:labelLink></link:linkbase>'''


def _segment_primary(filing=None, *, href="issuer.xsd", extra=""):
    refs = (f'<link:schemaRef xlink:type="simple" xlink:href="{escape(href, quote=True)}"/>'
            if href is not None else "")
    return _snapshot(filing, content=f'''<html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
      xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
      <body><ix:header><ix:references>{refs}{extra}</ix:references></ix:header></body></html>''')


def _acquire_segment_sources(primary=None, *, filing=None, schema=_SEGMENT_SCHEMA,
                             labels=_SEGMENT_LABELS, requests=None, policy=None):
    from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider
    from tests.test_sec_edgar_provider import make_settings

    filing = filing or _filing()
    primary = primary or _segment_primary(filing)
    requests = [] if requests is None else requests

    def handler(request):
        requests.append(str(request.url))
        assert request.url.path.rsplit("/", 1)[-1] in {"issuer.xsd", "issuer_lab.xml"}
        content = schema if request.url.path.endswith(".xsd") else labels
        if isinstance(content, httpx.Response):
            return content
        return httpx.Response(200, headers={"Content-Type": "application/xml"},
                              content=content.encode("utf-8"))

    provider = SecEdgarProvider(make_settings(),
        request_delay_seconds=0, transport=httpx.MockTransport(handler))
    try:
        return provider.acquire_segment_label_sources(filing, primary_snapshot=primary,
            source_policy=policy or _policy(), captured_at=datetime(2026, 7, 24, tzinfo=timezone.utc))
    finally:
        provider.close()


def _verify_segment_sources(primary, sources, filing=None):
    from stock_mates.retrieval.sec_primary_filing import verify_segment_label_sources
    return verify_segment_label_sources(filing=filing or _filing(),
                                        primary_snapshot=primary, sources=sources)


@pytest.mark.parametrize("form", ["10-K", "10-Q"])
def test_segment_source_entrypoint_persistence_and_offline_closure(tmp_path, form):
    filing = _filing(form)
    primary = _segment_primary(filing)
    requests = []
    sources = _acquire_segment_sources(primary, filing=filing, requests=requests)
    base = "https://www.sec.gov/Archives/edgar/data/999001/000099900126000003/"
    assert requests == [base + "issuer.xsd", base + "issuer_lab.xml"]
    assert [s.document_id for s in sources] == [
        f"sec-edgar:0000999001:0000999001-26-000003:{form.lower()}:segment-schema:issuer.xsd",
        f"sec-edgar:0000999001:0000999001-26-000003:{form.lower()}:segment-labels:issuer_lab.xml"]
    assert [s.content for s in sources] == [_SEGMENT_SCHEMA, _SEGMENT_LABELS]
    engine, session, _ = _repository(tmp_path)
    try:
        repository = DocumentSnapshotRepository(session)
        for source in (primary, *sources):
            repository.save_or_verify_exact(source)
        session.commit()
        session.expunge_all()
        retained = tuple(repository.load(s.snapshot_id) for s in sources)
        assert _verify_segment_sources(repository.load(primary.snapshot_id), retained, filing) == retained
        assert "Competing label" in retained[1].content  # No semantic selection in the foundation.
        for source in retained:
            assert repository.save_or_verify_exact(source) == source
        changed = build_document_snapshot(**{
            "source_id": sources[0].source_id, "document_id": sources[0].document_id,
            "source_version_id": filing.accession_number, "subject_type": "cik",
            "subject_id": filing.cik, "published_at": filing.acceptance_datetime,
            "captured_at": datetime(2026, 7, 24, tzinfo=timezone.utc),
            "media_type": "application/xml", "source_url": sources[0].source_url,
            "content": _SEGMENT_SCHEMA.replace("DivisionMember", "OtherMember"),
            "source_policy": _policy()})
        with pytest.raises(DocumentIntegrityError, match="integrity"):
            repository.save_or_verify_exact(changed)
    finally:
        session.close()
        engine.dispose()


def test_segment_source_absent_external_and_embedded_declarations():
    primary = _segment_primary(href=None)
    requests = []
    assert _acquire_segment_sources(primary, requests=requests) == ()
    assert _verify_segment_sources(primary, ()) == ()
    assert not requests
    schema = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>'
    primary = _segment_primary()
    for content in (schema, schema.replace("/>", ">" + _SEGMENT_LABELS + "</xs:schema>")):
        requests = []
        sources = _acquire_segment_sources(primary, schema=content, requests=requests)
        assert len(sources) == len(requests) == 1
        assert _verify_segment_sources(primary, sources) == sources


@pytest.mark.parametrize("href", [
    "../issuer.xsd", "dir/issuer.xsd", "issuer%2exsd", "issuer.xsd?query=1", "issuer.xsd#part",
    "//other.test/issuer.xsd", "https://other.test/issuer.xsd", "issuer\\xsd",
    "https://www.sec.gov/Archives/edgar/data/999001/000099900126000004/issuer.xsd",
])
def test_segment_source_unsafe_primary_reference_prevents_http(href):
    from stock_mates.data.exceptions import ProviderDataValidationError
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(_segment_primary(href=href), requests=requests)
    assert requests == []


def test_segment_source_canonical_urls_and_identical_references_are_deduplicated():
    base = "https://www.sec.gov/Archives/edgar/data/999001/000099900126000003/"
    primary = _segment_primary(href=base + "issuer.xsd",
        extra='<link:schemaRef xlink:type="simple" xlink:href="issuer.xsd"/>')
    requests = []
    schema = _SEGMENT_SCHEMA.replace('xlink:href="issuer_lab.xml"', f'xlink:href="{base}issuer_lab.xml"')
    sources = _acquire_segment_sources(primary, schema=schema, requests=requests)
    assert len(requests) == 2
    assert _verify_segment_sources(primary, sources) == sources


@pytest.mark.parametrize("change", ["content", "source_url", "subject_id", "source_version_id", "published_at"])
def test_segment_source_primary_identity_rejected_before_http(change):
    from stock_mates.data.exceptions import ProviderDataValidationError
    primary = _segment_primary().model_copy(update={change: "changed"})
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(primary, requests=requests)
    assert requests == []


@pytest.mark.parametrize("sources_change", ["missing", "extra", "duplicate", "reversed", "content", "url", "identity"])
def test_segment_source_offline_closure_rejects_drift(sources_change):
    primary = _segment_primary()
    sources = _acquire_segment_sources(primary)
    variants = {
        "missing": sources[:1], "extra": (*sources, primary), "duplicate": (*sources, sources[0]),
        "reversed": tuple(reversed(sources)),
        "content": (sources[0].model_copy(update={"content": "<schema/>"}), sources[1]),
        "url": (sources[0].model_copy(update={"source_url": "https://other.test/issuer.xsd"}), sources[1]),
        "identity": (sources[0].model_copy(update={"subject_id": "0000000001"}), sources[1]),
    }
    with pytest.raises(ValueError, match="segment_label_source"):
        _verify_segment_sources(primary, variants[sources_change])


@pytest.mark.parametrize("resource", ["schema", "labels"])
@pytest.mark.parametrize("failure", ["missing", "redirect", "wrong_media", "malformed", "wrong_namespace", "dtd", "entity"])
def test_segment_source_resource_failures_do_not_become_absence(resource, failure):
    from stock_mates.data.exceptions import ProviderError
    content = {
        "missing": httpx.Response(404), "redirect": httpx.Response(302,
            headers={"Location": "https://other.test", "Content-Type": "application/xml"},
            content=(_SEGMENT_SCHEMA if resource == "schema" else _SEGMENT_LABELS).encode()),
        "wrong_media": httpx.Response(200, headers={"Content-Type": "text/html"}, content=b"<html/>"),
        "malformed": "<broken>", "wrong_namespace": "<schema/>",
        "dtd": '<!DOCTYPE schema><schema/>',
        "entity": '<!DOCTYPE schema [<!ENTITY value "test">]><schema>&value;</schema>',
    }[failure]
    requests = []
    with pytest.raises(ProviderError):
        _acquire_segment_sources(**{resource: content}, requests=requests)
    assert len(requests) == (1 if resource == "schema" else 2)


def _segment_bounded_xml(bound, amount):
    prefix = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
    suffix = "</xs:schema>"
    if bound == "depth":
        body = "<node>" * (amount - 1) + "</node>" * (amount - 1)
    elif bound == "elements":
        body = "<node/>" * (amount - 1)
    elif bound == "text":
        body = "é" * amount
    elif bound == "tail":
        body = "<node/>" + " " * amount
    elif bound == "attribute":
        body = '<node value="' + "é" * amount + '"/>'
    elif bound == "namespace":
        body = '<node xmlns:n="' + "u" * amount + '"/>'
    elif bound == "bytes":
        remaining = amount - len((prefix + "<!---->" + suffix).encode())
        body = "<!--" + "é" * (remaining // 2) + "x" * (remaining % 2) + "-->"
    return prefix + body + suffix


@pytest.mark.parametrize("resource", ["schema", "labels"])
@pytest.mark.parametrize("bound,limit", [
    ("depth", 64), ("elements", 50_000), ("text", 8_192),
    ("tail", 8_192), ("attribute", 8_192), ("namespace", 8_192), ("bytes", 16 * 1024 * 1024),
])
def test_segment_source_xml_inclusive_limits_and_offline_parity(tmp_path, resource, bound, limit):
    from stock_mates.data.exceptions import ProviderDataValidationError
    from stock_mates.retrieval.sec_primary_filing import segment_label_source_reference
    primary = _segment_primary()
    def content(amount):
        xml = _segment_bounded_xml(bound, amount)
        if resource == "labels":
            old = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
            new = '<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase">'
            if bound == "bytes":
                delta = len(new + "</link:linkbase>") - len(old + "</xs:schema>")
                xml = _segment_bounded_xml(bound, amount - delta)
            xml = xml.replace(old, new).replace("</xs:schema>", "</link:linkbase>")
        return xml
    sources = _acquire_segment_sources(primary, **{resource: content(limit)})
    engine, session, _ = _repository(tmp_path)
    try:
        repository = DocumentSnapshotRepository(session)
        for source in sources:
            repository.save(source)
        session.commit()
        session.expunge_all()
        retained = tuple(repository.load(s.snapshot_id) for s in sources)
        assert _verify_segment_sources(primary, retained) == sources
    finally:
        session.close()
        engine.dispose()
    rejected = content(limit + 1)
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(primary, **{resource: rejected}, requests=requests)
    assert len(requests) == (1 if resource == "schema" else 2)
    # Offline verification uses this same raw-content validator.
    with pytest.raises(ValueError, match="segment_label_source"):
        segment_label_source_reference(rejected, source_url=sources[-1].source_url, kind=resource)


@pytest.mark.parametrize("text", [" " * 8193, "&#8203;" * 8193, "a" * 4096 + "<!--split-->" + "a" * 4097,
                                 "a" * 4096 + "<?split data?>" + "a" * 4097])
def test_segment_source_xml_counts_decoded_unsanitized_text_across_callbacks(text):
    from stock_mates.data.exceptions import ProviderDataValidationError
    content = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">' + text + "</xs:schema>"
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(schema=content)


@pytest.mark.parametrize("declaration", [
    '<link:schemaRef xlink:type="simple" xlink:href="other.xsd"/>',
    '<link:schemaRef xlink:type="simple" xlink:href="issuer.xsd" xml:base="https://other.test/"/>',
    '<link:schemaRef xmlns:y="http://www.w3.org/1999/xlink" xlink:type="simple" '
    'xlink:href="other.xsd" y:href="issuer.xsd"/>',
])
def test_segment_source_primary_reference_structure_is_fail_closed(declaration):
    from stock_mates.data.exceptions import ProviderDataValidationError
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(_segment_primary(extra=declaration), requests=requests)
    assert not requests


@pytest.mark.parametrize("schema", [
    _SEGMENT_SCHEMA.replace('xlink:href="issuer_lab.xml"', 'xlink:href="../issuer_lab.xml"'),
    _SEGMENT_SCHEMA.replace('xlink:href="issuer_lab.xml"', 'xlink:href="issuer_lab.xml#part"'),
    _SEGMENT_SCHEMA.replace('targetNamespace=', 'xml:base="https://other.test/" targetNamespace='),
    _SEGMENT_SCHEMA.replace('</xs:appinfo>', '<link:linkbaseRef xlink:type="simple" '
        'xlink:role="http://www.xbrl.org/2003/role/labelLinkbaseRef" '
        'xlink:href="other_lab.xml"/></xs:appinfo>'),
])
def test_segment_source_invalid_schema_reference_prevents_second_fetch(schema):
    from stock_mates.data.exceptions import ProviderDataValidationError
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(schema=schema, requests=requests)
    assert len(requests) == 1


@pytest.mark.parametrize("policy_change", [
    {"policy_id": "unknown"}, {"policy_review_status": PolicyReviewStatus.UNREVIEWED},
    {"storage": PolicyDecision.PROHIBITED}, {"internal_analysis": PolicyDecision.PROHIBITED},
])
def test_segment_source_blocked_policy_prevents_http(policy_change):
    from stock_mates.data.exceptions import ProviderDataValidationError
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(policy=_policy().model_copy(update=policy_change), requests=requests)
    assert not requests


def test_segment_source_blocked_primary_analysis_prevents_http():
    from stock_mates.data.exceptions import ProviderDataValidationError
    from stock_mates.retrieval.contracts import PolicyDecision
    primary = _segment_primary()
    blocked = _snapshot(content=primary.content,
        source_policy=_policy().model_copy(update={"internal_analysis": PolicyDecision.PROHIBITED}))
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(blocked, requests=requests)
    assert not requests


def test_segment_source_other_taxonomy_dependencies_are_never_fetched():
    schema = _SEGMENT_SCHEMA.replace("<xs:annotation>", '''
      <xs:import namespace="https://other.test/" schemaLocation="https://other.test/external.xsd"/>
      <xs:include schemaLocation="other.xsd"/>
      <xs:annotation>''').replace("</xs:appinfo>", '''
      <link:linkbaseRef xlink:type="simple" xlink:href="issuer_pre.xml"
        xlink:role="http://www.xbrl.org/2003/role/presentationLinkbaseRef"/></xs:appinfo>''')
    requests = []
    sources = _acquire_segment_sources(schema=schema, requests=requests)
    assert len(requests) == 2
    assert _verify_segment_sources(_segment_primary(), sources) == sources


@pytest.mark.parametrize("slot", ["text", "tail", "attribute"])
def test_segment_source_decoded_character_boundary_includes_zero_width(slot):
    from stock_mates.data.exceptions import ProviderDataValidationError
    for count in (8192, 8193):
        value = "&#8203;" * count
        body = {"text": value, "tail": "<node/>" + value,
                "attribute": f'<node value="{value}"/>'}[slot]
        content = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">' + body + "</xs:schema>"
        if count == 8192:
            sources = _acquire_segment_sources(schema=content)
            assert _verify_segment_sources(_segment_primary(), sources) == sources
        else:
            with pytest.raises(ProviderDataValidationError):
                _acquire_segment_sources(schema=content)


def _segment_reseal(source, **updates):
    fields = {key: getattr(source, key) for key in (
        "source_id", "document_id", "source_version_id", "subject_id", "subject_type",
        "source_url", "media_type", "content")}
    fields.update(published_at=datetime.fromisoformat(source.published_at),
                  captured_at=datetime.fromisoformat(source.captured_at), source_policy=_policy())
    fields.update(updates)
    return build_document_snapshot(**fields)


@pytest.mark.parametrize("updates", [
    {"subject_id": "0000000001"}, {"subject_type": "security"}, {"source_id": "other"},
    {"source_version_id": "0000999001-26-000004"},
    {"document_id": "other"},
    {"source_url": "https://www.sec.gov/Archives/edgar/data/999001/000099900126000004/issuer.xsd"},
    {"published_at": datetime(2026, 2, 2, tzinfo=timezone.utc)},
    {"captured_at": datetime(2026, 1, 1, tzinfo=timezone.utc)},
    {"media_type": "text/html"},
    {"content": _SEGMENT_SCHEMA.replace('xlink:href="issuer_lab.xml"', 'xlink:href="other_lab.xml"')},
    {"content": _SEGMENT_SCHEMA.replace("http://www.w3.org/2001/XMLSchema", "https://other.test")},
])
def test_segment_source_resealed_identity_and_dependency_mismatch_is_rejected(updates):
    primary = _segment_primary()
    sources = _acquire_segment_sources(primary)
    changed = _segment_reseal(sources[0], **updates)
    with pytest.raises(ValueError, match="segment_label_source"):
        _verify_segment_sources(primary, (changed, sources[1]))


@pytest.mark.parametrize("updates", [
    {"policy_id": "other"}, {"policy_review_status": PolicyReviewStatus.UNREVIEWED},
    {"internal_analysis": PolicyDecision.PROHIBITED},
])
def test_segment_source_resealed_policy_failure_is_rejected(updates):
    primary = _segment_primary()
    sources = _acquire_segment_sources(primary)
    changed = _segment_reseal(sources[0], source_policy=_policy().model_copy(update=updates))
    with pytest.raises(ValueError, match="segment_label_source"):
        _verify_segment_sources(primary, (changed, sources[1]))


def test_segment_source_limits_precede_snapshot_unicode_normalization():
    from stock_mates.data.exceptions import ProviderDataValidationError
    content = _segment_bounded_xml("text", 8192).replace("é" * 8192, "e\u0301" * 4097)
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(schema=content)


@pytest.mark.parametrize("problem", ["early_capture", "xhtml_base"])
def test_segment_source_primary_temporal_and_namespaced_base_checks_precede_http(problem):
    from stock_mates.data.exceptions import ProviderDataValidationError
    primary = _segment_primary()
    if problem == "early_capture":
        primary = _segment_reseal(primary, captured_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    else:
        primary = _segment_reseal(primary, content=primary.content.replace("<body>", '''
            <body><x:base xmlns:x="http://www.w3.org/1999/xhtml" href="https://other.test/"/>'''))
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(primary, requests=requests)
    assert not requests
    with pytest.raises(ValueError, match="segment_label_source"):
        _verify_segment_sources(primary, ())


@pytest.mark.parametrize("content_change", [
    ("xmlns:link=", "xmlns:LINK="),
    ("link:schemaRef", "link:SCHEMAREF"),
    ("xlink:href", "xlink:HREF"),
])
def test_segment_source_primary_does_not_casefold_xml_names(content_change):
    from stock_mates.data.exceptions import ProviderDataValidationError
    primary = _segment_primary()
    primary = _segment_reseal(primary, content=primary.content.replace(*content_change))
    requests = []
    with pytest.raises(ProviderDataValidationError):
        _acquire_segment_sources(primary, requests=requests)
    assert not requests


def test_segment_source_primary_preserves_exact_case_of_valid_namespace_prefixes():
    primary = _segment_primary()
    primary = _segment_reseal(primary, content=primary.content.replace("xmlns:link=", "xmlns:LINK=")
        .replace("link:schemaRef", "LINK:schemaRef").replace("xmlns:xlink=", "xmlns:XLINK=")
        .replace("xlink:", "XLINK:"))
    sources = _acquire_segment_sources(primary)
    assert _verify_segment_sources(primary, sources) == sources


def _policy():
    return next(
        policy
        for policy in build_static_registry().source_policies
        if policy.policy_id == "sec-edgar.public-data"
    )


def _filing(form: str = "10-K", **updates: object) -> SecFiling:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "cik": "0000999001",
        "form_type": form,
        "accession_number": "0000999001-26-000003",
        "filing_date": date(2026, 2, 1),
        "report_date": date(2025, 12, 27),
        "acceptance_datetime": datetime(
            2026, 2, 1, 10, 30, tzinfo=timezone.utc
        ),
        "primary_document": "a10k.htm",
        "metadata": ProviderMetadata(
            provider="sec_edgar", source="mutable test fixture"
        ),
    }
    values.update(updates)
    return SecFiling(**values)


def _snapshot(
    filing: SecFiling | None = None,
    *,
    media_type: str = "text/html",
    **updates: object,
):
    filing = filing or _filing()
    values: dict[str, object] = {
        "source_id": "sec-edgar",
        "subject_type": "cik",
        "subject_id": filing.cik,
        "document_id": (
            f"sec-edgar:{filing.cik}:{filing.accession_number}:"
            f"{filing.form_type.lower()}:primary"
        ),
        "source_version_id": filing.accession_number,
        "published_at": filing.acceptance_datetime,
        "captured_at": datetime(2026, 7, 24, tzinfo=timezone.utc),
        "media_type": media_type,
        "source_url": canonical_sec_archive_url(
            cik=filing.cik,
            accession=filing.accession_number,
            primary_document=filing.primary_document or "",
        ),
        "content": (
            "<html><body>Primary filing.</body></html>"
            if media_type == "text/html"
            else "Primary filing."
        ),
        "source_policy": _policy(),
    }
    values.update(updates)
    return build_document_snapshot(**values)


def _repository(tmp_path):
    engine = create_engine_for_path(tmp_path / "sec-primary-filing.db")
    init_database(engine)
    session = create_session_factory(engine)()
    return engine, session, SecPrimaryFilingMetadataV2Repository(session)


@pytest.mark.parametrize("form", ["10-K", "10-K/A", "10-Q", "10-Q/A",
                                   "8-K", "8-K/A", "DEF 14A"])
@pytest.mark.parametrize("media_type", ["text/html", "text/plain"])
def test_metadata_binds_every_supported_form_and_media_type(
    form: str, media_type: str
) -> None:
    filing = _filing(form)
    snapshot = _snapshot(filing, media_type=media_type)

    metadata = build_sec_primary_filing_metadata(
        snapshot=snapshot, filing=filing
    )

    assert metadata.schema_version == "sec-primary-filing-metadata.v2"
    assert metadata.metadata_id == metadata.snapshot_id == snapshot.snapshot_id
    assert metadata.snapshot_digest == snapshot.snapshot_digest
    assert metadata.cik == filing.cik
    assert metadata.accession == filing.accession_number
    assert metadata.form == form
    assert metadata.acceptance_time == "2026-02-01T10:30:00.000000Z"
    assert metadata.media_type == media_type
    assert "symbol_alias" not in type(metadata).model_fields
    assert snapshot.document_id == (
        f"sec-edgar:{filing.cik}:{filing.accession_number}:"
        f"{form.lower()}:primary"
    )


def test_def_14a_document_identity_preserves_space_bearing_form_token() -> None:
    filing = _filing("DEF 14A", primary_document="def14a.htm")
    snapshot = _snapshot(filing)

    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)

    assert metadata.form == "DEF 14A"
    assert snapshot.document_id == (
        "sec-edgar:0000999001:0000999001-26-000003:def 14a:primary"
    )
    assert metadata.form.lower() == "def 14a"


def test_symbol_alias_cannot_change_canonical_metadata() -> None:
    filing = _filing(symbol="AAPL")
    snapshot = _snapshot(filing)
    renamed = _filing(symbol="APPL")

    first = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    second = build_sec_primary_filing_metadata(snapshot=snapshot, filing=renamed)

    assert first == second


def test_report_date_is_optional_for_generic_metadata() -> None:
    filing = _filing("10-Q", report_date=None)

    metadata = build_sec_primary_filing_metadata(
        snapshot=_snapshot(filing), filing=filing
    )

    assert metadata.report_date is None


@pytest.mark.parametrize("form", ["6-K", ""])
def test_metadata_rejects_unsupported_form(form: str) -> None:
    filing = _filing(form)
    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        build_sec_primary_filing_metadata(
            snapshot=_snapshot(_filing()), filing=filing
        )

    assert error.value.code is SecPrimaryFilingMetadataCode.UNSUPPORTED_FORM


def test_metadata_rejects_unsupported_media_type() -> None:
    snapshot = _snapshot().model_copy(update={"media_type": "application/pdf"})

    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        build_sec_primary_filing_metadata(snapshot=snapshot, filing=_filing())

    assert error.value.code is SecPrimaryFilingMetadataCode.UNSUPPORTED_MEDIA_TYPE


@pytest.mark.parametrize(
    ("snapshot_update", "code"),
    [
        ({"subject_id": "0000999002"}, SecPrimaryFilingMetadataCode.SNAPSHOT_MISMATCH),
        (
            {
                "published_at": datetime(
                    2026, 2, 1, 10, 31, tzinfo=timezone.utc
                )
            },
            SecPrimaryFilingMetadataCode.ACCEPTANCE_TIME_MISMATCH,
        ),
        (
            {
                "source_url": (
                    "https://www.sec.gov/Archives/edgar/data/999001/"
                    "000099900126000003/other.htm"
                )
            },
            SecPrimaryFilingMetadataCode.SOURCE_URL_MISMATCH,
        ),
    ],
)
def test_metadata_rejects_snapshot_binding_mismatch(
    snapshot_update: dict[str, object], code: SecPrimaryFilingMetadataCode
) -> None:
    snapshot = _snapshot(**snapshot_update)

    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        build_sec_primary_filing_metadata(snapshot=snapshot, filing=_filing())

    assert error.value.code is code


def test_metadata_rejects_snapshot_digest_tampering() -> None:
    snapshot = _snapshot().model_copy(update={"snapshot_digest": "0" * 64})

    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        build_sec_primary_filing_metadata(snapshot=snapshot, filing=_filing())

    assert error.value.code is SecPrimaryFilingMetadataCode.DIGEST_MISMATCH


def test_metadata_rejects_unreviewed_policy() -> None:
    unreviewed_policy = _policy().model_copy(
        update={"policy_review_status": PolicyReviewStatus.UNREVIEWED}
    )
    snapshot = _snapshot(source_policy=unreviewed_policy)

    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        build_sec_primary_filing_metadata(snapshot=snapshot, filing=_filing())

    assert error.value.code is SecPrimaryFilingMetadataCode.POLICY_BLOCKED


def test_metadata_verifier_rejects_unknown_version_and_digest() -> None:
    metadata = build_sec_primary_filing_metadata(
        snapshot=_snapshot(), filing=_filing()
    )
    unknown = metadata.model_copy(
        update={"schema_version": "sec-primary-filing-metadata.v3"}
    )
    forged = metadata.model_copy(update={"metadata_digest": "0" * 64})

    with pytest.raises(SecPrimaryFilingMetadataError) as unknown_error:
        verify_sec_primary_filing_metadata(unknown)
    with pytest.raises(SecPrimaryFilingMetadataError) as digest_error:
        verify_sec_primary_filing_metadata(forged)

    assert unknown_error.value.code is SecPrimaryFilingMetadataCode.UNKNOWN_VERSION
    assert digest_error.value.code is SecPrimaryFilingMetadataCode.DIGEST_MISMATCH


def test_repository_round_trip_duplicate_and_caller_rollback(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    metadata = build_sec_primary_filing_metadata(
        snapshot=snapshot, filing=_filing()
    )
    DocumentSnapshotRepository(session).save(snapshot)
    repository.save(metadata)

    assert repository.load(snapshot.snapshot_id) == metadata
    assert (
        session.scalar(
            select(func.count()).select_from(SecPrimaryFilingMetadataV2Row)
        )
        == 1
    )
    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        repository.save(metadata)
    assert error.value.code is SecPrimaryFilingMetadataCode.DUPLICATE_METADATA

    session.rollback()
    assert (
        session.scalar(
            select(func.count()).select_from(SecPrimaryFilingMetadataV2Row)
        )
        == 0
    )
    session.close()
    engine.dispose()


def test_save_or_verify_exact_reuses_identical_metadata(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    snapshot = _snapshot()
    metadata = build_sec_primary_filing_metadata(
        snapshot=snapshot, filing=_filing()
    )
    DocumentSnapshotRepository(session).save_or_verify_exact(snapshot)
    first = repository.save_or_verify_exact(metadata)
    session.commit()
    reused = repository.save_or_verify_exact(metadata)
    assert first == metadata
    assert reused == metadata
    assert (
        session.scalar(
            select(func.count()).select_from(SecPrimaryFilingMetadataV2Row)
        )
        == 1
    )
    session.close()
    engine.dispose()


def test_save_or_verify_exact_rejects_unequal_metadata(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    filing = _filing()
    snapshot = _snapshot(filing=filing)
    conflicting_snapshot = _snapshot(
        filing=filing,
        content="<html><body><p>Different primary filing body.</p></body></html>",
    )
    assert snapshot.snapshot_id == conflicting_snapshot.snapshot_id
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    conflicting = build_sec_primary_filing_metadata(
        snapshot=conflicting_snapshot, filing=filing
    )
    assert metadata != conflicting
    DocumentSnapshotRepository(session).save_or_verify_exact(snapshot)
    repository.save_or_verify_exact(metadata)
    session.commit()

    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        repository.save_or_verify_exact(conflicting)
    assert error.value.code is SecPrimaryFilingMetadataCode.DIGEST_MISMATCH
    session.rollback()
    assert repository.load(snapshot.snapshot_id) == metadata
    session.close()
    engine.dispose()


def test_repository_rejects_orphan_metadata(tmp_path) -> None:
    engine, session, repository = _repository(tmp_path)
    metadata = build_sec_primary_filing_metadata(
        snapshot=_snapshot(), filing=_filing()
    )

    with pytest.raises(SecPrimaryFilingMetadataError) as error:
        repository.save(metadata)

    assert error.value.code is SecPrimaryFilingMetadataCode.SNAPSHOT_NOT_FOUND
    session.close()
    engine.dispose()


def test_incompatible_v2_schema_fails_before_mutation(tmp_path) -> None:
    engine = create_engine_for_path(tmp_path / "partial-sec-primary.db")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE sec_primary_filing_v2 (snapshot_id VARCHAR(64))")
        )

    before = set(inspect(engine).get_table_names())
    with pytest.raises(DocumentStorageSchemaError):
        init_database(engine)

    assert set(inspect(engine).get_table_names()) == before
    assert [
        column["name"]
        for column in inspect(engine).get_columns("sec_primary_filing_v2")
    ] == ["snapshot_id"]
    engine.dispose()


def test_repository_load_refuses_an_unknown_snapshot(tmp_path) -> None:
    from stock_mates.retrieval.sec_primary_filing import SecPrimaryFilingMetadataError
    engine, session, repository = _repository(tmp_path)
    try:
        with pytest.raises(SecPrimaryFilingMetadataError) as caught:
            repository.load("0" * 64)
        assert caught.value.code.value == "snapshot_not_found"
    finally:
        session.close()
        engine.dispose()
