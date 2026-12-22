from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tests.synthetic_money import (
    AMT_5,
)
from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_structural_extraction import (
    StructuralExtractionCode,
    StructuralExtractionError,
    extract_sec_structural_document,
    verify_sec_structural_document,
)


def _snapshot(content: str):
    policy = next(
        item
        for item in build_static_registry().source_policies
        if item.policy_id == "sec-edgar.public-data"
    )
    return build_document_snapshot(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id="0000999001",
        document_id="sec-edgar:0000999001:fixture:10-k:primary",
        source_version_id="fixture",
        captured_at=datetime(2026, 8, 8, tzinfo=timezone.utc),
        media_type="text/html",
        content=content,
        source_policy=policy,
    )


def _leaf_texts(document) -> list[str]:
    leaves = set(document.admissible_leaf_block_ids)
    return [block.content for block in document.blocks if block.block_id in leaves]


def _annual_layout_heading(text: str) -> str:
    return (
        '<table><tr><td></td><td></td><td></td></tr><tr>'
        '<td colspan="3"><span style="font-weight:700">'
        + text + '</span></td></tr></table>'
    )


def _annual_layout_html() -> str:
    return (
        '<html><body><nav>' + _annual_layout_heading('Item 1. Business') + '</nav>'
        + _annual_layout_heading('PART I')
        + _annual_layout_heading('Item\u00a01.\u00a0\u00a0Business')
        + '<p>Enterprise software contracts.</p>'
        + _annual_layout_heading('Item\u00a01A.\u00a0Risk Factors')
        + '<p>Supply concentration creates material risk.</p>'
        + _annual_layout_heading('Item 1B. Unresolved Staff Comments')
        + '<p>Excluded staff comments.</p>'
        + _annual_layout_heading('PART II')
        + _annual_layout_heading('Item 7. Management Discussion')
        + '<p>Excluded operating discussion.</p>'
        + _annual_layout_heading('Item 8. Financial Statements')
        + '<p>Excluded financial notes.</p></body></html>'
    )


def test_annual_layout_recovery_is_versioned_and_preserves_source_locations():
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3

    snapshot = _snapshot(_annual_layout_html())
    historical = extract_sec_structural_document(snapshot)
    recovered = extract_sec_structural_document(snapshot, recover_annual_item_headings=True)
    assert historical.extractor_version == 'sec-structural-visible-extractor.v1'
    assert not any(b.kind == 'heading' for b in historical.blocks)
    assert recovered.extractor_version == 'sec-structural-visible-extractor.v2'
    assert [b.content for b in recovered.blocks if b.kind == 'heading'] == [
        'PART I', 'Item 1. Business', 'Item 1A. Risk Factors',
        'Item 1B. Unresolved Staff Comments', 'PART II',
        'Item 7. Management Discussion', 'Item 8. Financial Statements',
    ]
    old_locations = {b.content: b.source_location for b in historical.blocks if b.content}
    assert all(b.source_location == old_locations[b.content]
               for b in recovered.blocks if b.content)
    chunks = chunk_sec_structural_document_v3(
        document=recovered, source_policy=snapshot.source_policy)
    assert all(c.extractor_version == recovered.extractor_version for c in chunks)
    verify_sec_structural_document(snapshot, historical)
    verify_sec_structural_document(snapshot, recovered)
    assert extract_sec_structural_document(snapshot) == historical


@pytest.mark.parametrize('change', [
    'duplicate', 'reordered', 'no_boundary', 'no_part', 'wrong_part',
    'data_table', 'nested_table', 'no_emphasis', 'navigation', 'hidden',
    'overlong', 'malformed_boundary',
])
def test_ambiguous_annual_layout_recovery_preserves_v1_refusal(change):
    html = _annual_layout_html()
    risk = _annual_layout_heading('Item\u00a01A.\u00a0Risk Factors')
    if change == 'duplicate':
        html = html.replace(risk, risk + risk)
    elif change == 'reordered':
        html = html.replace('Item\u00a01.\u00a0\u00a0Business', 'Item 2. Properties')
    elif change == 'no_boundary':
        html = html[:html.index(_annual_layout_heading('Item 1B. Unresolved Staff Comments'))] + '</body></html>'
    elif change == 'no_part':
        html = html.replace(_annual_layout_heading('PART I'), '')
    elif change == 'wrong_part':
        html = html.replace(_annual_layout_heading('PART I'), _annual_layout_heading('PART II'))
    elif change == 'data_table':
        html = html.replace(risk, risk.replace('</span></td>', '</span></td><td>42</td>'))
    elif change == 'nested_table':
        html = html.replace(risk, '<table><tr><td>' + risk + '</td></tr></table>')
    elif change == 'no_emphasis':
        html = html.replace('font-weight:700', 'font-weight:400')
    elif change == 'navigation':
        html = html.replace(risk, risk.replace('Risk Factors', '<a href="#risk">Risk Factors</a>'))
    elif change == 'hidden':
        html = html.replace(risk, '<div hidden="hidden">' + risk + '</div>')
    elif change == 'overlong':
        html = html.replace('Unresolved Staff Comments', 'X' * 257)
    else:
        html = html.replace('Item 1B. Unresolved Staff Comments', 'Item 1B:')
    snapshot = _snapshot(html)
    historical = extract_sec_structural_document(snapshot)
    assert extract_sec_structural_document(
        snapshot, recover_annual_item_headings=True).model_dump_json() == historical.model_dump_json()


@pytest.mark.parametrize('html', [
    '<h2>Item 1. Business</h2><p>Business overview.</p>' + _annual_layout_html(),
    '<div>PART I</div><table><tr><td>Item 1.</td><td>BUSINESS</td></tr></table>'
    '<p>Business overview.</p><table><tr><td>Item 1A.</td><td>RISK FACTORS</td></tr></table>',
    '<h1>Risk Factors</h1><p>Unidentifiable annual structure.</p>',
])
def test_annual_recovery_leaves_existing_structural_bytes_unchanged(html):
    snapshot = _snapshot('<html><body>' + html + '</body></html>')
    historical = extract_sec_structural_document(snapshot)
    assert extract_sec_structural_document(
        snapshot, recover_annual_item_headings=True).model_dump_json() == historical.model_dump_json()


def test_existing_heading_documents_and_chunks_keep_their_v1_bytes():
    from hashlib import sha256
    import json
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3

    snapshot = _snapshot(
        '<html><body><h1>Annual Report</h1><h2>Item 1. Business</h2>'
        '<p>Enterprise software contracts.</p><h2>Item 1A. Risk Factors</h2>'
        '<p>Supply concentration creates material risk.</p></body></html>')
    document = extract_sec_structural_document(snapshot, recover_annual_item_headings=True)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)
    # Frozen from the pre-change extractor, not recomputed by the implementation.
    assert sha256(document.model_dump_json().encode()).hexdigest() == (
        '1905e824ad576de3f0f0e0fe5188b6e4b34a555ca36a4963d85aa2ac932c2534')
    assert sha256(json.dumps([c.model_dump_json() for c in chunks], separators=(',', ':')).encode()).hexdigest() == (
        '16cc20034d80df65ee4962832cd84d85195868a852f60ff1ee5a187d49ac546b')


def test_extraction_accounts_for_each_admissible_leaf_once_after_exclusions() -> None:
    snapshot = _snapshot(
        """
        <html><body>
          <nav><p>Navigation text</p></nav>
          <div id="table-of-contents"><p>Contents entry</p></div>
          <div style="display: none"><p>Hidden display</p></div>
          <div aria-hidden="true"><p>Hidden aria</p></div>
          <p>First admissible leaf</p><p>Second admissible leaf</p>
        </body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)

    assert _leaf_texts(document) == [
        "First admissible leaf",
        "Second admissible leaf",
    ]
    assert [item.code for item in document.exclusion_diagnostics] == [
        "excluded_navigation_tag",
        "excluded_navigation_marker",
        "excluded_inline_display_none",
        "excluded_aria_hidden",
    ]
    assert [item.excluded_leaf_count for item in document.exclusion_diagnostics] == [
        1,
        1,
        1,
        1,
    ]
    assert all(not hasattr(item, "content") for item in document.exclusion_diagnostics)


def test_heading_rules_are_exact_and_ambiguous_candidates_remain_text() -> None:
    snapshot = _snapshot(
        """
        <html><body>
          <h1>Annual Report</h1>
          <div>PART I</div>
          <p>ITEM 1A. RISK FACTORS</p>
          <div style="text-align:center"><strong>Company Risks</strong></div>
          <div style="text-align:center"><strong>This candidate contains enough words and ends like a sentence.</strong></div>
          <p>Ordinary disclosure text.</p>
          <table><tr><th>ITEM 7. TABLE HEADING</th><td>Value</td></tr></table>
        </body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)
    blocks = {block.content: block for block in document.blocks if block.content}

    assert blocks["Annual Report"].kind == "heading"
    assert blocks["PART I"].kind == "heading"
    assert blocks["ITEM 1A. RISK FACTORS"].kind == "heading"
    assert blocks["Company Risks"].kind == "heading"
    assert (
        blocks[
            "This candidate contains enough words and ends like a sentence."
        ].kind
        == "paragraph"
    )
    assert blocks["Ordinary disclosure text."].heading_path == (
        "PART I",
        "ITEM 1A. RISK FACTORS",
        "Company Risks",
    )
    assert blocks["ITEM 7. TABLE HEADING"].kind == "table_header_cell"


def test_heading_style_signals_use_inheritance_and_character_ratios() -> None:
    snapshot = _snapshot(
        """
        <html><body>
          <div align="center"><p><b>Mostly Bold</b> x</p></div>
          <div style="text-align:left"><p style="font-weight:700">OPERATING RISKS</p></div>
          <p style="text-align:center;font-weight:500">Not Enough Signals</p>
          <div style="text-align:center;font-weight:700"><p>Inherited Weight Signal</p></div>
          <div style="text-align:center;font-weight:700"><p style="font-weight:400">Inherited Weight Is Overridden</p></div>
        </body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)
    blocks = {block.content: block for block in document.blocks if block.content}

    assert blocks["Mostly Bold x"].kind == "heading"
    assert blocks["OPERATING RISKS"].kind == "heading"
    assert blocks["Not Enough Signals"].kind == "paragraph"
    assert blocks["Inherited Weight Signal"].kind == "heading"
    assert blocks["Inherited Weight Is Overridden"].kind == "paragraph"


def test_table_rows_bind_applicable_headers_without_quoting_context() -> None:
    snapshot = _snapshot(
        """
        <html><body><h2>Operating data</h2>
        <table>
          <tr><th scope="col">Metric</th><th scope="col">2026</th></tr>
          <tr><th scope="row">Revenue</th><td>100</td></tr>
        </table></body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)
    cells = {block.content: block for block in document.blocks if "cell" in block.kind}

    assert cells["Revenue"].applicable_header_block_ids == ()
    assert cells["100"].applicable_header_block_ids == (
        cells["2026"].block_id,
        cells["Revenue"].block_id,
    )
    assert cells["100"].content == "100"
    assert cells["100"].heading_path == ("Operating data",)


def test_extraction_is_deterministic_and_verification_detects_tampering() -> None:
    snapshot = _snapshot("<html><body><h1>Risk Factors</h1><p>Risk text.</p></body></html>")

    first = extract_sec_structural_document(snapshot)
    second = extract_sec_structural_document(snapshot)

    assert first.model_dump_json() == second.model_dump_json()
    verify_sec_structural_document(snapshot, first)
    tampered = first.model_copy(update={"document_digest": "0" * 64})
    with pytest.raises(StructuralExtractionError) as error:
        verify_sec_structural_document(snapshot, tampered)
    assert error.value.code is StructuralExtractionCode.INTEGRITY_FAILED


def test_invalid_table_spans_fail_closed() -> None:
    snapshot = _snapshot(
        """
        <html><body><table>
          <tr><td rowspan="0">A</td><td>B</td></tr>
        </table></body></html>
        """
    )

    with pytest.raises(StructuralExtractionError) as error:
        extract_sec_structural_document(snapshot)
    assert error.value.code is StructuralExtractionCode.MALFORMED_TABLE


def test_decorative_table_rows_without_cells_are_not_evidence_rows() -> None:
    snapshot = _snapshot(
        """
        <html><body><table>
          <tr></tr>
          <tr><td>Visible cell</td></tr>
          <tr><span>layout only</span></tr>
        </table></body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)

    assert _leaf_texts(document) == ["Visible cell"]
    rows = [block for block in document.blocks if block.kind == "table_row"]
    assert len(rows) == 1
    assert rows[0].row_ordinal == 1


def test_nested_exclusions_do_not_remove_or_duplicate_admissible_parent_text() -> None:
    snapshot = _snapshot(
        """
        <html><body>
          <p>Visible before <span style="visibility:hidden">secret</span> visible after</p>
        </body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)

    assert _leaf_texts(document) == ["Visible before visible after"]
    assert [item.code for item in document.exclusion_diagnostics] == [
        "excluded_inline_visibility_hidden"
    ]


def test_nested_tables_have_separate_leaf_ownership() -> None:
    snapshot = _snapshot(
        """
        <html><body><table><tr><td>
          Outer value
          <table><tr><th>Inner metric</th><td>Inner value</td></tr></table>
        </td></tr></table></body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)

    assert _leaf_texts(document) == ["Outer value", "Inner metric", "Inner value"]
    assert sum(block.kind == "table" for block in document.blocks) == 2


def test_nested_table_wrapper_cell_without_own_text_is_not_an_evidence_leaf() -> None:
    snapshot = _snapshot(
        """
        <html><body><table><tr><td>
          <table><tr><td>Only inner value</td></tr></table>
        </td></tr></table></body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)

    assert _leaf_texts(document) == ["Only inner value"]
    assert sum(block.kind == "table_data_cell" for block in document.blocks) == 2


def test_rowgroup_headers_apply_to_later_rows_in_the_same_group() -> None:
    snapshot = _snapshot(
        """
        <html><body><table><tbody>
          <tr><th scope="rowgroup" rowspan="2">Region</th><td>North</td></tr>
          <tr><td>South</td></tr>
        </tbody></table></body></html>
        """
    )

    document = extract_sec_structural_document(snapshot)
    cells = {block.content: block for block in document.blocks if "cell" in block.kind}

    assert cells["North"].applicable_header_block_ids == (cells["Region"].block_id,)
    assert cells["South"].applicable_header_block_ids == (cells["Region"].block_id,)


def test_overlong_semantic_heading_remains_text_with_sanitized_diagnostic() -> None:
    heading = "H" * 513
    snapshot = _snapshot(f"<html><body><h1>{heading}</h1></body></html>")

    document = extract_sec_structural_document(snapshot)

    assert _leaf_texts(document) == [heading]
    assert document.blocks[0].kind == "paragraph"
    assert [item.code for item in document.classification_diagnostics] == [
        "heading_candidate_too_long"
    ]
    assert all(
        not hasattr(item, "content") for item in document.classification_diagnostics
    )


def test_direct_visible_text_nodes_receive_distinct_source_locations() -> None:
    snapshot = _snapshot(
        "<html><body>Direct one<div>Before<p>Inside</p>After</div>Direct two</body></html>"
    )

    document = extract_sec_structural_document(snapshot)
    leaf_blocks = [
        block
        for block in document.blocks
        if block.block_id in set(document.admissible_leaf_block_ids)
    ]

    assert [block.content for block in leaf_blocks] == [
        "Direct one",
        "Before",
        "Inside",
        "After",
        "Direct two",
    ]
    assert len({block.source_location for block in leaf_blocks}) == 5


def test_structural_extraction_contracts_are_available_from_retrieval_package() -> None:
    from stock_mates import retrieval

    assert retrieval.SecStructuralDocumentV1.__name__ == "SecStructuralDocumentV1"
    assert retrieval.StructuralSectionV1.__name__ == "StructuralSectionV1"
    assert retrieval.extract_sec_structural_document is extract_sec_structural_document


def _linked_annual_html():
    toc = '<div style="text-align:center;font-weight:bold">Contents</div><table>'
    body = _annual_layout_heading('PART I')
    for item, caption, prose in [('1', 'Business', 'Enterprise software contracts.'),
                                 ('1A', 'Risk Factors', 'Supply concentration creates material risk.'),
                                 ('1B', 'Unresolved Staff Comments', 'Excluded staff comments.')]:
        toc += f'<tr><td>Item {item}.</td><td><a href="#i{item}">{caption}</a></td></tr>'
        body += f'<div id="i{item}"></div>' + _annual_layout_heading(f'Item {item}. {caption}') + f'<p>{prose}</p>'
    return '<html><body>' + toc + '</table>' + body + '</body></html>'


def test_linked_annual_recovery_requires_explicit_v3_selection():
    snapshot = _snapshot(_linked_annual_html())
    old = extract_sec_structural_document(snapshot)
    assert extract_sec_structural_document(snapshot, recover_annual_item_headings=True) == old
    recovered = extract_sec_structural_document(snapshot, annual_recovery_version='v3')
    assert recovered.extractor_version == 'sec-structural-visible-extractor.v3'
    assert len(recovered.blocks) == len(old.blocks)
    assert [(b.content, b.source_location) for b in recovered.blocks] == [
        (b.content, b.source_location) for b in old.blocks]
    assert {'Item 1. Business', 'Item 1A. Risk Factors', 'Item 1B. Unresolved Staff Comments'} <= {
        b.content for b in recovered.blocks if b.kind == 'heading'}
    verify_sec_structural_document(snapshot, recovered)
    assert extract_sec_structural_document(snapshot) == old


@pytest.mark.parametrize('change', ['duplicate_id', 'missing_target', 'intervening_prose', 'wrong_target', 'navigation_only'])
def test_linked_annual_recovery_refuses_ambiguous_targets(change):
    html = _linked_annual_html()
    if change == 'duplicate_id':
        html = html.replace('<div id="i1A"></div>', '<div id="i1A"></div>' * 2)
    elif change == 'missing_target':
        html = html.replace('id="i1A"', 'id="missing"')
    elif change == 'intervening_prose':
        html = html.replace('<div id="i1A"></div>', '<div id="i1A"></div><p>Unrelated intervening narrative.</p>')
    elif change == 'wrong_target':
        html = html.replace('href="#i1A"', 'href="#i1B"')
    else:
        html = html[:html.index('</table>') + 8] + '</body></html>'
    snapshot = _snapshot(html)
    assert extract_sec_structural_document(snapshot, annual_recovery_version='v3') == extract_sec_structural_document(snapshot)


def test_linked_annual_page_top_backlink_must_resolve_before_toc():
    html = _linked_annual_html().replace('<body>', '<body><div id="toc"></div>')
    html = html.replace('<div id="i1A"></div>', '<div id="i1A"></div><p><a href="#toc">Table of Contents</a></p>')
    snapshot = _snapshot(html)
    assert extract_sec_structural_document(snapshot, annual_recovery_version='v3').extractor_version.endswith('.v3')
    invalid = _snapshot(html.replace('href="#toc"', 'href="#i1B"'))
    assert extract_sec_structural_document(invalid, annual_recovery_version='v3') == extract_sec_structural_document(invalid)


@pytest.mark.parametrize('insertion', ['new_contents', 'risk_contents', 'nested_span', 'nested_named_anchor', 'hidden_target'])
def test_linked_recovery_preserves_navigation_and_target_gap_refusals(insertion):
    html = _linked_annual_html()
    if insertion == 'new_contents':
        html = html.replace('<div id="i1A"></div>', '<h1>Contents</h1><p>Navigation summary masquerades as prose.</p><div id="i1A"></div>')
    elif insertion == 'risk_contents':
        html = html.replace('<p>Supply concentration', '<h1>Contents</h1><p>Supply concentration')
    elif insertion == 'hidden_target':
        html = html.replace('<div id="i1A"></div>', '<div hidden><span id="i1A"></span></div>')
    else:
        anchor = '<span id="i1A"></span>' if insertion == 'nested_span' else '<a name="i1A"></a>'
        html = html.replace('<div id="i1A"></div>', '<p>' + anchor + 'Unrelated intervening narrative.</p>')
    snapshot = _snapshot(html)
    assert extract_sec_structural_document(snapshot, annual_recovery_version='v3') == extract_sec_structural_document(snapshot)


def test_linked_recovery_accepts_later_item_two_boundary():
    snapshot = _snapshot(_linked_annual_html().replace('i1B', 'i2').replace('Item 1B.', 'Item 2.').replace('Unresolved Staff Comments', 'Properties'))
    assert extract_sec_structural_document(snapshot, annual_recovery_version='v3').extractor_version.endswith('.v3')


@pytest.mark.parametrize('navigation', ['other_contents', 'hidden_links', 'hidden_link_wrappers'])
def test_linked_recovery_rejects_untrusted_navigation_witnesses(navigation):
    html = _linked_annual_html()
    if navigation == 'other_contents':
        html = html.replace('<div id="i1A"></div>', '<h1>Other Contents</h1><p>Navigation summary masquerades as prose.</p><div id="i1A"></div>')
    elif navigation == 'hidden_links':
        html = html.replace('<a href=', '<a hidden href=')
    else:
        html = html.replace('<a href=', '<span hidden><a href=').replace('</a>', '</a></span>')
    snapshot = _snapshot(html)
    assert extract_sec_structural_document(snapshot, annual_recovery_version='v3') == extract_sec_structural_document(snapshot)


@pytest.mark.parametrize('kind,recover,document_hash,chunks_hash', [
    ('boundary', False, 'c5f12a1c104645bc77df4b869cf0055a7ac875b482680d3b56d48ca13e85be3b', '112b0288ceedbc34b9507b65fb021d1f2ff670e08ece3da6a2a15b4492136708'),
    ('boundary', True, '237018dafd10865e3845f7338d6043fcf8ae75fd9f8b271be24472fa66def6d5', 'cb99d80dfc320193db4919bb46d449e085a26f091adce4f9048e1905e28a53dd'),
    ('hidden_link', False, '9f7298da82eaedec3b395219dc7cf3a7170350ce8fc1b2168d6435c87b20a432', 'c7cabc04bb6c441bc5c0a774fc4209cd4c7ecce2c6de0fa8a1aef3a71096a883'),
    ('hidden_link', True, 'dfcbdf469ad4ae7519a5b6648adbb60dd3a22c734a967918d26e858e57a466ee', '9ca845a50aa4d4a4daf621cc13b073840d6abb8482335305e2762e751f2a6243'),
])
def test_v3_review_fixes_preserve_historical_v1_v2_bytes(kind, recover, document_hash, chunks_hash):
    import hashlib
    import json
    from stock_mates.retrieval.document_index_v3 import chunk_sec_structural_document_v3

    # Frozen from 35475f4a before the prospective v3 corrections.
    html = _annual_layout_html()
    if kind == 'boundary':
        html = html.replace('Supply concentration creates material risk.',
            'Supply concentration creates material risk.<br><b>It</b><span>em 1B. Unresolved Staff Comments</span> STAFF_COMMENT_SENTINEL.')
    else:
        html = html.replace('<p>Supply concentration',
            '<p>Table of Contents<a hidden href="#toc">Table of Contents</a></p><p>NAVIGATION_SENTINEL.</p><p>Supply concentration')
    snapshot = _snapshot(html)
    document = extract_sec_structural_document(snapshot, recover_annual_item_headings=recover)
    chunks = chunk_sec_structural_document_v3(document=document, source_policy=snapshot.source_policy)
    assert hashlib.sha256(document.model_dump_json().encode()).hexdigest() == document_hash
    assert hashlib.sha256(json.dumps([c.model_dump_json() for c in chunks], separators=(',', ':')).encode()).hexdigest() == chunks_hash
    verify_sec_structural_document(snapshot, document)


# Issue #1552: extractor v4 (10-Q Part I Item 2 only). Synthetic labels in the inline-XBRL shape real filings use:
# block divs whose visible text sits in styled spans, with page numbers and "Table of Contents" back-links at page breaks.
# v5 (#1562) replaced v4, and 10q-mda.v6 (#1562 round 2) replaced v5; every v4 and v5 rule below still holds under v6.
_V4 = 'sec-structural-visible-extractor.10q-mda.v6'


def _label(text, *, italic=False, underline=False, indent=None, bold=True):
    style = 'font-family:Times New Roman;font-size:10pt' + (';font-weight:700' if bold else '')
    style += ';font-style:italic' if italic else ''
    style += ';text-decoration:underline' if underline else ''
    block = 'margin-top:6pt' + (f';margin-left:{indent}' if indent else '')
    return f'<div style="{block}"><span style="{style}">{text}</span></div>'


def _body(text):
    return f'<div><span style="font-family:Times New Roman;font-size:10pt">{text}</span></div>'


def _page_break(number, header='Discussion of Quarterly Results'):
    return (f'<div style="text-align:center"><span>{number}</span></div><hr style="page-break-after:always"/>'
            '<div><a href="#toc"><span style="font-weight:700;text-decoration:underline">Table of Contents</span></a></div>'
            + _label(header))


def _quarterly_html():
    sentence = 'The segment reported steady quarterly results across its markets during the period. '
    return (
        '<html><body>'
        '<div><span style="font-weight:700">PART I. FINANCIAL INFORMATION</span></div>'
        '<div><span style="font-weight:700">Item 1. Financial Statements</span></div>'
        + _label('Basis of Presentation') + _body('NOTES_SENTINEL ' + sentence)
        + '<div><span style="font-weight:700">Item 2. Management Discussion and Analysis</span></div>'
        + _label('Business Overview') + _body('OVERVIEW_SENTINEL ' + sentence)
        + _page_break(10)
        + _label('Results of Operations') + _label('Segment Results and Corporate Items', italic=True)
        + _label('Alpha Segment', italic=True, underline=True, indent='9pt') + _body('ALPHA_SENTINEL ' + sentence)
        + _page_break(11)
        + _label('WXYZ', italic=True, underline=True, indent='9pt') + _body('WXYZ_SENTINEL ' + sentence)
        + _label('Volume Growth', italic=True, indent='27pt') + _body('VOLUME_SENTINEL ' + sentence)
        + _label('Margin Expansion', italic=True, indent='27pt') + _body('MARGIN_SENTINEL ' + sentence)
        + _page_break(12)
        + _label('Corporate Items', italic=True, underline=True, indent='9pt') + _body('CORPORATE_SENTINEL ' + sentence)
        + _label('Investments') + _label('Overview', italic=True) + _body('INVESTMENTS_SENTINEL ' + sentence)
        + _label('Liquidity and Capital Resources') + _label('Overview', italic=True)
        + _body('LIQUIDITY_SENTINEL ' + sentence)
        + '<div><span style="font-weight:700">Lead-in label.</span><span> LEADIN_SENTINEL ' + sentence + '</span></div>'
        + _label('Capital', italic=True) + _label('Overview', italic=True) + _body('CAPITAL_SENTINEL ' + sentence)
        + '<div><span style="font-weight:700">Item 3. Quantitative and Qualitative Disclosures</span></div>'
        + _label('Interest Rate Risk') + _body('MARKET_SENTINEL ' + sentence)
        + '<div><span style="font-weight:700">PART II. OTHER INFORMATION</span></div>'
        + '<div><span style="font-weight:700">Item 2. Unregistered Sales of Equity Securities</span></div>'
        + _label('Issuer Purchases') + _body('PURCHASES_SENTINEL ' + sentence)
        + '</body></html>'
    )


def _path_of(document, sentinel):
    return next(block.heading_path for block in document.blocks
                if block.kind == 'paragraph' and sentinel in (block.content or ''))


def _kind_of(document, text):
    return [block.kind for block in document.blocks if block.content == text]


def test_v4_mda_headings_are_explicit_and_versioned():
    snapshot = _snapshot(_quarterly_html())
    v1 = extract_sec_structural_document(snapshot)
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert v1.extractor_version == 'sec-structural-visible-extractor.v1'
    assert v4.extractor_version == _V4
    verify_sec_structural_document(snapshot, v1)
    verify_sec_structural_document(snapshot, v4)
    # Same leaves and the same text, only headings and paths differ.
    assert [b.content for b in v1.blocks] == [b.content for b in v4.blocks]
    with pytest.raises(StructuralExtractionError) as error:
        verify_sec_structural_document(snapshot, v4.model_copy(update={'extractor_version': 'sec-structural-visible-extractor.v1'}))
    assert error.value.code is StructuralExtractionCode.INTEGRITY_FAILED


def test_v4_does_not_compose_with_annual_recovery():
    snapshot = _snapshot(_quarterly_html())
    with pytest.raises(ValueError):
        extract_sec_structural_document(snapshot, mda_headings=True, recover_annual_item_headings=True)
    with pytest.raises(ValueError):
        extract_sec_structural_document(snapshot, mda_headings=True, annual_recovery_version='v3')


def test_v4_bold_labels_become_mda_headings_with_style_levels():
    document = extract_sec_structural_document(_snapshot(_quarterly_html()), mda_headings=True)
    part, item = 'PART I. FINANCIAL INFORMATION', 'Item 2. Management Discussion and Analysis'
    assert _path_of(document, 'OVERVIEW_SENTINEL') == (part, item, 'Business Overview')
    segments = (part, item, 'Results of Operations', 'Segment Results and Corporate Items')
    assert _path_of(document, 'ALPHA_SENTINEL') == segments + ('Alpha Segment',)
    # A caps acronym in the same visual style is a sibling of its title-case peers, not their parent.
    assert _path_of(document, 'WXYZ_SENTINEL') == segments + ('WXYZ',)
    # An indented bold-italic label is its own deeper style, not the outer bold-italic level.
    assert _path_of(document, 'MARGIN_SENTINEL') == segments + ('WXYZ', 'Margin Expansion')
    assert _path_of(document, 'CORPORATE_SENTINEL') == segments + ('Corporate Items',)
    assert _path_of(document, 'INVESTMENTS_SENTINEL') == (part, item, 'Investments', 'Overview')
    assert _path_of(document, 'LIQUIDITY_SENTINEL') == (part, item, 'Liquidity and Capital Resources', 'Overview')
    # Same style, so siblings: the later label replaces the earlier one.
    assert _path_of(document, 'CAPITAL_SENTINEL') == (part, item, 'Liquidity and Capital Resources', 'Overview')


def test_v4_skips_navigation_running_headers_and_lead_ins():
    document = extract_sec_structural_document(_snapshot(_quarterly_html()), mda_headings=True)
    assert set(_kind_of(document, 'Table of Contents')) == {'paragraph'}
    # Repeated after every page break: page furniture, never a heading.
    assert set(_kind_of(document, 'Discussion of Quarterly Results')) == {'paragraph'}
    # Repeated mid-page in the body: still a heading each time.
    assert set(_kind_of(document, 'Overview')) == {'heading'}
    assert any('LEADIN_SENTINEL' in (b.content or '') and b.kind == 'paragraph' for b in document.blocks)


def test_v4_leaves_everything_outside_part_one_item_two_as_v1():
    snapshot = _snapshot(_quarterly_html())
    v1 = extract_sec_structural_document(snapshot)
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    for label, sentinel in (('Basis of Presentation', 'NOTES_SENTINEL'), ('Interest Rate Risk', 'MARKET_SENTINEL'),
                            ('Issuer Purchases', 'PURCHASES_SENTINEL')):
        assert _kind_of(v4, label) == _kind_of(v1, label) == ['paragraph']
        assert _path_of(v4, sentinel) == _path_of(v1, sentinel)


def test_v4_without_an_mda_item_matches_v1_apart_from_the_version():
    snapshot = _snapshot('<html><body><div><span style="font-weight:700">Item 1. Financial Statements</span></div>'
                         + _label('Basis of Presentation') + _body('Statements text.') + '</body></html>')
    v1 = extract_sec_structural_document(snapshot)
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert [(b.kind, b.heading_path) for b in v4.blocks] == [(b.kind, b.heading_path) for b in v1.blocks]
    assert v4.extractor_version == _V4


def test_v4_caps_title_keeps_title_case_children():
    item = 'Item 2. Management Discussion and Analysis'
    document = extract_sec_structural_document(_snapshot(
        '<html><body><div><span style="font-weight:700">' + item + '</span></div>'
        + _label('CRITICAL ESTIMATES') + _label('Reserves') + _body('RESERVES_SENTINEL text.')
        + _label('OTHER MATTERS') + _label('Timing') + _body('TIMING_SENTINEL text.') + '</body></html>'),
        mda_headings=True)
    assert _path_of(document, 'RESERVES_SENTINEL') == (item, 'CRITICAL ESTIMATES', 'Reserves')
    assert _path_of(document, 'TIMING_SENTINEL') == (item, 'OTHER MATTERS', 'Timing')


def test_v4_running_header_after_mixed_page_furniture_is_text():
    item = 'Item 2. Management Discussion and Analysis'
    footer = '<div><span>Quarterly Report Form</span></div>'
    html = ('<html><body><div><span style="font-weight:700">' + item + '</span></div>' + _label('Business Overview')
            + _body('FIRST_SENTINEL text.'))
    for page in range(4):
        html += (f'<table><tr><td>{20 + page}</td></tr></table>' if page % 2 else footer) + _label('Company Name Line') + _label('Running Title')
        html += _body(f'PAGE{page}_SENTINEL text.')
    document = extract_sec_structural_document(_snapshot(html + '</body></html>'), mda_headings=True)
    assert set(_kind_of(document, 'Running Title')) == {'paragraph'}
    assert _path_of(document, 'PAGE3_SENTINEL')[-1] != 'Running Title'


# Issue #1556: in v4's MD&A region a caption, a period or unit line or a bullet is never a heading, so it is never an
# ancestor of the discussion that follows it. Real filings mark these centred and bold, which v1 already calls a heading.
_MDA_ITEM = 'Item 2. Management Discussion and Analysis'


def _centred(text):
    return f'<div style="text-align:center"><span style="font-weight:700">{text}</span></div>'


def _mda(*parts):
    return _snapshot('<html><body><div><span style="font-weight:700">' + _MDA_ITEM + '</span></div>'
                     + ''.join(parts) + '</body></html>')


@pytest.mark.parametrize('caption', [
    'Table 22: Accruing Loans Past Due (a)', 'Figure 5. Assets Under Management', 'Chart 3 Net Sales by Region',
    'Exhibit 2 - Segment Results', 'TABLE IV Deposits',
])
def test_v4_caption_is_not_an_ancestor_of_the_discussion(caption):
    snapshot = _mda(_label('Credit Risk'), _centred(caption), _body('CAPTION_SENTINEL text.'))
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert set(_kind_of(v4, caption)) == {'paragraph'}
    assert _path_of(v4, 'CAPTION_SENTINEL') == (_MDA_ITEM, 'Credit Risk')
    verify_sec_structural_document(snapshot, v4)


@pytest.mark.parametrize('period', [
    'Three Months Ended September 30, 2026', 'Nine months ended', 'Six Months Ended June 30,',
    '(Unaudited)', '(in millions, except per share amounts)', '(Dollars in millions)', 'September 30, 2026',
    'As of December 31, 2025', '2026', '$',
])
def test_v4_period_line_does_not_nest_the_next_section(period):
    snapshot = _mda(_label('Results of Operations'), _centred(period), _body('FIRST_SENTINEL text.'),
                    _label('Liquidity'), _body('SECOND_SENTINEL text.'))
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert set(_kind_of(v4, period)) == {'paragraph'}
    assert _path_of(v4, 'FIRST_SENTINEL') == (_MDA_ITEM, 'Results of Operations')
    assert _path_of(v4, 'SECOND_SENTINEL') == (_MDA_ITEM, 'Liquidity')


@pytest.mark.parametrize('bullet', ['• Potential Product Standards', '▪ Potential Product Standards',
                                    '● Higher Volume', '◦ Lower Costs', '■ Pricing', '□ Mix'])
def test_v4_bullet_is_not_a_heading(bullet):
    snapshot = _mda(_label('Regulation'), _label(bullet), _body('BULLET_SENTINEL text.'))
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert set(_kind_of(v4, bullet)) == {'paragraph'}
    assert _path_of(v4, 'BULLET_SENTINEL') == (_MDA_ITEM, 'Regulation')


@pytest.mark.parametrize('heading', [
    'In Summary', '2026 Outlook', f'{AMT_5} Billion Notes Offering', 'Year in Review', '– Segment Results',
    'Threats and Opportunities', 'Sixth Generation Platform', 'Tables and Charts Overview', 'Table Games Revenue',
    'Three Segments Overview', 'Figure Skating Division',
])
def test_v4_keeps_real_headings_that_look_like_captions(heading):
    snapshot = _mda(_label('Overview'), _centred(heading), _body('KEEP_SENTINEL text.'))
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert set(_kind_of(v4, heading)) == {'heading'}
    assert _path_of(v4, 'KEEP_SENTINEL')[-1] == heading


def test_v4_caption_rule_leaves_v1_and_text_outside_mda_unchanged():
    html = ('<html><body><div><span style="font-weight:700">Item 1. Financial Statements</span></div>'
            + _centred('Three Months Ended September 30, 2026') + _body('NOTES_SENTINEL text.')
            + '<div><span style="font-weight:700">' + _MDA_ITEM + '</span></div>'
            + _centred('Table 1: Net Sales') + _body('MDA_SENTINEL text.') + '</body></html>')
    snapshot = _snapshot(html)
    v1 = extract_sec_structural_document(snapshot)
    v4 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert _kind_of(v1, 'Table 1: Net Sales') == ['heading']
    assert _kind_of(v4, 'Table 1: Net Sales') == ['paragraph']
    assert _kind_of(v4, 'Three Months Ended September 30, 2026') == _kind_of(v1, 'Three Months Ended September 30, 2026') == ['heading']
    assert _path_of(v4, 'NOTES_SENTINEL') == _path_of(v1, 'NOTES_SENTINEL')


def test_v4_capitalised_style_after_its_title_case_twin_is_a_sibling_not_a_child():
    # A multi-word capitalised heading in the same visual style as the title-case heading above it is that heading's
    # peer (filings capitalise their top sections), so it does not nest; a lesser style after it nests under it, and
    # the title-case twin returns to the shared level.
    document = extract_sec_structural_document(_mda(
        _label('Consolidated Results', underline=True), _body('RESULTS_SENTINEL text.'),
        _label('RESTRUCTURING COSTS', underline=True), _body('RESTRUCTURING_SENTINEL text.'),
        _label('LIQUIDITY AND CAPITAL RESOURCES', underline=True), _label('Sources of Funds'),
        _body('SOURCES_SENTINEL text.'), _label('Forward-looking Statements', underline=True),
        _body('FORWARD_SENTINEL text.')), mda_headings=True)
    assert _path_of(document, 'RESULTS_SENTINEL') == (_MDA_ITEM, 'Consolidated Results')
    assert _path_of(document, 'RESTRUCTURING_SENTINEL') == (_MDA_ITEM, 'RESTRUCTURING COSTS')
    assert _path_of(document, 'SOURCES_SENTINEL') == (_MDA_ITEM, 'LIQUIDITY AND CAPITAL RESOURCES', 'Sources of Funds')
    assert _path_of(document, 'FORWARD_SENTINEL') == (_MDA_ITEM, 'Forward-looking Statements')


# Issue #1562: extractor v5. In the same MD&A region a short standalone italic or underlined label is a heading like a
# bold one (underline inside a link does not count), a larger bold or capitalised heading closes smaller open headings,
# and a trailing period or unit caption ("(in millions)") never joins a heading's path text.


def _styled(text, *, size='10pt', bold=False, italic=False, underline=False):
    style = f'font-family:Times New Roman;font-size:{size};font-weight:{700 if bold else 400}'
    style += ';font-style:italic' if italic else ''
    style += ';text-decoration:underline' if underline else ''
    return f'<div style="margin-top:6pt"><span style="{style}">{text}</span></div>'


@pytest.mark.parametrize('style', [{'italic': True}, {'underline': True}, {'italic': True, 'underline': True}])
def test_v5_normal_weight_italic_or_underlined_label_is_a_child_heading(style):
    snapshot = _mda(_label('Noninterest expense'), _body('PARENT_SENTINEL text.'), _styled('Personnel', **style),
                    _body('LEAF_SENTINEL text.'), _styled('Occupancy', **style), _body('SIBLING_SENTINEL text.'))
    v5 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert _kind_of(v5, 'Personnel') == ['heading']
    assert _path_of(v5, 'PARENT_SENTINEL') == (_MDA_ITEM, 'Noninterest expense')
    assert _path_of(v5, 'LEAF_SENTINEL') == (_MDA_ITEM, 'Noninterest expense', 'Personnel')
    assert _path_of(v5, 'SIBLING_SENTINEL') == (_MDA_ITEM, 'Noninterest expense', 'Occupancy')
    # v1 never reads it as a heading.
    assert _kind_of(extract_sec_structural_document(snapshot), 'Personnel') == ['paragraph']


def test_v5_underlined_link_is_not_a_heading():
    link = ('<div style="margin-top:6pt"><a href="https://www.example.com/investors">'
            '<span style="font-size:10pt;color:#0000ff;text-decoration:underline">Investor Relations Website</span></a></div>')
    v5 = extract_sec_structural_document(_mda(_label('Available Information'), link, _body('AFTER_SENTINEL text.')),
                                         mda_headings=True)
    assert _kind_of(v5, 'Investor Relations Website') == ['paragraph']
    assert _path_of(v5, 'AFTER_SENTINEL') == (_MDA_ITEM, 'Available Information')


@pytest.mark.parametrize('text', ['(unaudited)', 'Source: Industry data', 'Note: Amounts may not sum due to rounding',
                                  '(1) Excludes discontinued operations',
                                  'We continue to expect demand to remain strong through the end of the year.'])
def test_v5_italic_notes_captions_and_sentences_are_not_headings(text):
    v5 = extract_sec_structural_document(_mda(_label('Outlook'), _styled(text, italic=True),
                                              _body('AFTER_SENTINEL text.')), mda_headings=True)
    assert _kind_of(v5, text) == ['paragraph']
    assert _path_of(v5, 'AFTER_SENTINEL') == (_MDA_ITEM, 'Outlook')


def test_v5_larger_bold_heading_closes_smaller_open_headings():
    # 10pt capitalised overview with a child, then an 11pt capitalised section: the 11pt section is the overview's
    # peer, not its child, and a later 10pt capitalised section returns to that shared level.
    v5 = extract_sec_structural_document(_mda(
        _styled('EXECUTIVE OVERVIEW', bold=True), _styled('Financial Highlights', bold=True),
        _body('HIGHLIGHTS_SENTINEL text.'),
        _styled('RESULTS OF OPERATIONS', size='11pt', bold=True), _styled('Operating Costs', bold=True, underline=True),
        _styled('Product Development', bold=True), _body('PRODUCT_SENTINEL text.'),
        _styled('NON-OPERATING ITEMS', bold=True), _body('NONOP_SENTINEL text.')), mda_headings=True)
    assert _path_of(v5, 'HIGHLIGHTS_SENTINEL') == (_MDA_ITEM, 'EXECUTIVE OVERVIEW', 'Financial Highlights')
    assert _path_of(v5, 'PRODUCT_SENTINEL') == (_MDA_ITEM, 'RESULTS OF OPERATIONS', 'Operating Costs', 'Product Development')
    assert _path_of(v5, 'NONOP_SENTINEL') == (_MDA_ITEM, 'NON-OPERATING ITEMS')


def test_v5_larger_heading_never_closes_a_larger_one_above():
    # 10pt, then 12pt (closes the 10pt), then 11pt: the 12pt heading is not smaller, so it stays open.
    v5 = extract_sec_structural_document(_mda(
        _styled('Overview', bold=True), _body('OVERVIEW_SENTINEL text.'),
        _styled('Results', size='12pt', bold=True), _body('RESULTS_SENTINEL text.'),
        _styled('Revenue', size='11pt', bold=True), _body('REVENUE_SENTINEL text.')), mda_headings=True)
    assert _path_of(v5, 'RESULTS_SENTINEL') == (_MDA_ITEM, 'Results')
    assert _path_of(v5, 'REVENUE_SENTINEL') == (_MDA_ITEM, 'Results', 'Revenue')


def test_v5_larger_italic_label_is_not_promoted():
    # Only a bold or capitalised heading closes others: an 11pt italic label under a 10pt bold heading stays a child.
    v5 = extract_sec_structural_document(_mda(
        _styled('Liquidity', bold=True), _styled('Credit Facilities', size='11pt', italic=True),
        _body('FACILITY_SENTINEL text.')), mda_headings=True)
    assert _path_of(v5, 'FACILITY_SENTINEL') == (_MDA_ITEM, 'Liquidity', 'Credit Facilities')


def test_v5_size_rule_needs_comparable_sizes():
    # Different units or no stated size: no change from the plain nesting rule.
    v5 = extract_sec_structural_document(_mda(
        _styled('Overview', bold=True), _styled('Results', size='14px', bold=True), _body('PX_SENTINEL text.')),
        mda_headings=True)
    assert _path_of(v5, 'PX_SENTINEL') == (_MDA_ITEM, 'Overview', 'Results')


def test_v5_unit_caption_is_left_out_of_the_heading_path_only():
    snapshot = _mda(_styled('Results of Operations (in millions)', bold=True), _body('RESULTS_SENTINEL text.'),
                    _styled('Operating Expenses', underline=True), _body('EXPENSES_SENTINEL text.'),
                    _styled('Segment Results (Florida)', bold=True), _body('SEGMENT_SENTINEL text.'))
    v5 = extract_sec_structural_document(snapshot, mda_headings=True)
    # The block keeps its full text; only the path drops the caption.
    assert _kind_of(v5, 'Results of Operations (in millions)') == ['heading']
    assert _path_of(v5, 'RESULTS_SENTINEL') == (_MDA_ITEM, 'Results of Operations')
    assert _path_of(v5, 'EXPENSES_SENTINEL') == (_MDA_ITEM, 'Results of Operations', 'Operating Expenses')
    # A parenthesised group that is not period or unit vocabulary stays.
    assert _path_of(v5, 'SEGMENT_SENTINEL') == (_MDA_ITEM, 'Segment Results (Florida)')
    verify_sec_structural_document(snapshot, v5)


def test_v5_new_rules_leave_v1_unchanged():
    snapshot = _snapshot('<html><body><div><span style="font-weight:700">Item 1. Financial Statements</span></div>'
                         + _styled('Basis of Presentation', italic=True) + _body('NOTES_SENTINEL text.')
                         + '<div><span style="font-weight:700">' + _MDA_ITEM + '</span></div>'
                         + _styled('Results of Operations (in millions)', bold=True) + _styled('Personnel', italic=True)
                         + _body('MDA_SENTINEL text.') + '</body></html>')
    v1 = extract_sec_structural_document(snapshot)
    v5 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert _kind_of(v5, 'Basis of Presentation') == _kind_of(v1, 'Basis of Presentation') == ['paragraph']
    assert _path_of(v5, 'NOTES_SENTINEL') == _path_of(v1, 'NOTES_SENTINEL')
    assert _kind_of(v1, 'Personnel') == ['paragraph']
    assert _path_of(v5, 'MDA_SENTINEL')[-3:] == (_MDA_ITEM, 'Results of Operations', 'Personnel')


# Issue #1562 round 2: extractor 10q-mda.v6. In the same MD&A region the style key reads one effective indent
# (margin-left + padding-left + text-indent, in pt) when every part is empty, 0 or pt and text-indent is not a hanging
# indent, so the same visible indent written in different CSS is the same style.


def _indented(text, block_style, *, italic=True, bold=False):
    style = 'font-family:Times New Roman;font-size:10pt' + (';font-weight:700' if bold else '')
    style += ';font-style:italic' if italic else ''
    return f'<div style="margin-top:6pt;{block_style}"><span style="{style}">{text}</span></div>'


def test_v6_is_the_mda_headings_version():
    snapshot = _mda(_label('Results of Operations'), _body('RESULTS_SENTINEL text.'))
    v6 = extract_sec_structural_document(snapshot, mda_headings=True)
    assert v6.extractor_version == 'sec-structural-visible-extractor.10q-mda.v6' == _V4
    verify_sec_structural_document(snapshot, v6)


@pytest.mark.parametrize('second', ['padding-left:18pt', 'text-indent:18pt', 'margin-left:18pt;text-indent:-0.01pt',
                                    'margin-left:9pt;padding-left:9pt', 'margin-left:0;padding-left:18.4pt',
                                    'margin-left:8.25pt;padding-left:9.25pt', 'margin-left:18.5pt;text-indent:-0.5pt',
                                    'margin-left:-18pt;padding-left:36pt'])
def test_v6_same_effective_indent_written_differently_is_a_sibling(second):
    v6 = extract_sec_structural_document(_mda(
        _label('Results of Operations'), _indented('Revenue', 'margin-left:18pt'), _body('REVENUE_SENTINEL text.'),
        _indented('Operating Expenses', second), _body('EXPENSES_SENTINEL text.')), mda_headings=True)
    assert _path_of(v6, 'REVENUE_SENTINEL') == (_MDA_ITEM, 'Results of Operations', 'Revenue')
    assert _path_of(v6, 'EXPENSES_SENTINEL') == (_MDA_ITEM, 'Results of Operations', 'Operating Expenses')


@pytest.mark.parametrize('second', ['padding-left:24px', 'text-indent:1.5em', 'margin-left:0.25in',
                                    'padding-left:36pt;text-indent:-18pt'])
def test_v6_other_units_and_hanging_indents_keep_the_raw_indent(second):
    # 24px, 1.5em and 0.25in can equal 18pt on a page, and 36pt with a hanging -18pt sums to 18pt, but none is read as
    # one number: a different style nests under the heading above it, as in v5.
    v6 = extract_sec_structural_document(_mda(
        _label('Results of Operations'), _indented('Revenue', 'margin-left:18pt'), _body('REVENUE_SENTINEL text.'),
        _indented('Operating Expenses', second), _body('EXPENSES_SENTINEL text.')), mda_headings=True)
    assert _path_of(v6, 'EXPENSES_SENTINEL') == (_MDA_ITEM, 'Results of Operations', 'Revenue', 'Operating Expenses')


def test_v6_effective_indent_rounds_half_up():
    # 17.5pt rounds up to 18 (a sibling of 18pt); 17.49pt rounds down to 17 (a new style, so a child).
    def path(second):
        return _path_of(extract_sec_structural_document(_mda(
            _label('Results of Operations'), _indented('Revenue', 'margin-left:18pt'), _body('REVENUE_SENTINEL text.'),
            _indented('Operating Expenses', second), _body('EXPENSES_SENTINEL text.')), mda_headings=True),
            'EXPENSES_SENTINEL')
    assert path('margin-left:17.5pt') == (_MDA_ITEM, 'Results of Operations', 'Operating Expenses')
    assert path('margin-left:17.49pt') == (_MDA_ITEM, 'Results of Operations', 'Revenue', 'Operating Expenses')


def test_v6_hanging_indent_never_collapses_onto_a_flush_heading():
    v6 = extract_sec_structural_document(_mda(
        _label('Results of Operations'), _indented('Revenue', ''), _body('REVENUE_SENTINEL text.'),
        _indented('Operating Expenses', 'padding-left:36pt;text-indent:-36pt'), _body('EXPENSES_SENTINEL text.')),
        mda_headings=True)
    assert _path_of(v6, 'EXPENSES_SENTINEL') == (_MDA_ITEM, 'Results of Operations', 'Revenue', 'Operating Expenses')


_ELEVEN = 'Critical Accounting Estimates and Recent Developments Affecting Our Regional Operating Segments'


def test_v6_styled_label_cap_stays_at_10_words():
    # A 15-word cap failed its precision check (#1562 round 2): longer styled lines are table and index titles too.
    ten = ' '.join(_ELEVEN.split()[:10])
    v6 = extract_sec_structural_document(_mda(_label('Overview'), _styled(ten, bold=True), _body('TEN_SENTINEL text.'),
                                              _styled(_ELEVEN, bold=True), _body('ELEVEN_SENTINEL text.')),
                                         mda_headings=True)
    assert _kind_of(v6, ten) == ['heading'] and _kind_of(v6, _ELEVEN) == ['paragraph']
    assert _path_of(v6, 'ELEVEN_SENTINEL')[-1] == ten


def test_v6_leaves_blocks_outside_mda_unchanged():
    # Mixed indent encodings outside Item 2: every block outside MD&A has the same kind, path
    # and text with the switch's extractor as under v1.
    outside = (_label('Results') + _body('A_SENTINEL text.') + _indented('Revenue', 'margin-left:18pt')
               + _body('B_SENTINEL text.') + _indented('Costs', 'text-indent:18pt') + _body('C_SENTINEL text.'))
    snapshot = _snapshot('<html><body><div><span style="font-weight:700">PART I. FINANCIAL INFORMATION</span></div>'
                         '<div><span style="font-weight:700">Item 1. Financial Statements</span></div>' + outside
                         + '<div><span style="font-weight:700">' + _MDA_ITEM + '</span></div>'
                         + _label('Results') + _indented('Revenue', 'margin-left:18pt') + _body('MDA_SENTINEL text.')
                         + '<div><span style="font-weight:700">Item 3. Quantitative and Qualitative Disclosures</span></div>'
                         + outside + '</body></html>')
    v1 = extract_sec_structural_document(snapshot)
    v6 = extract_sec_structural_document(snapshot, mda_headings=True)
    item2 = next(i for i, b in enumerate(v1.blocks) if b.content == _MDA_ITEM)
    item3 = next(i for i, b in enumerate(v1.blocks) if (b.content or '').startswith('Item 3.'))
    def shape(blocks):
        return [(b.kind, b.heading_path, b.content) for b in blocks]
    assert shape(v6.blocks[:item2 + 1]) == shape(v1.blocks[:item2 + 1])
    assert shape(v6.blocks[item3:]) == shape(v1.blocks[item3:])
    assert shape(v6.blocks[item2 + 1:item3]) != shape(v1.blocks[item2 + 1:item3])
