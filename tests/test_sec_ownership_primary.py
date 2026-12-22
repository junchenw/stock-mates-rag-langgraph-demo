from __future__ import annotations

import pytest

from stock_mates.retrieval.sec_ownership_primary import (
    SecOwnershipPrimaryResolutionError,
    is_path_bearing_xsl_primary_document,
    is_root_ownership_primary_document,
    ownership_primary_basename,
    parse_sec_accession_index_root_names,
    resolve_ownership_xml_primary,
)


def test_declares_root_and_path_bearing_xsl_primaries() -> None:
    assert is_root_ownership_primary_document("form4.xml")
    assert is_path_bearing_xsl_primary_document("xslF345X05/form4.xml")
    assert not is_path_bearing_xsl_primary_document("form4.xml")


def test_ownership_primary_basename_strips_xsl_directory() -> None:
    assert ownership_primary_basename("xslF345X05/form4.xml") == "form4.xml"
    assert ownership_primary_basename("primary_doc.xml") == "primary_doc.xml"


def test_parse_sec_accession_index_root_names_skips_directories() -> None:
    names = parse_sec_accession_index_root_names(
        {
            "directory": {
                "item": [
                    {
                        "name": "form4.xml",
                        "type": "text.gif",
                        "size": "1234",
                    },
                    {
                        "name": "xslF345X05",
                        "type": "directory",
                        "size": "",
                    },
                    {
                        "name": "0000999001-26-000003.txt",
                        "type": "text.gif",
                        "size": "999",
                    },
                ]
            }
        }
    )

    assert names == ("form4.xml", "0000999001-26-000003.txt")


def test_parse_sec_accession_index_root_names_accepts_single_item_object() -> None:
    names = parse_sec_accession_index_root_names(
        {
            "directory": {
                "item": {"name": "primary_doc.xml", "type": "text.gif", "size": "10"}
            }
        }
    )

    assert names == ("primary_doc.xml",)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {"directory": "bad"},
        {"directory": {"item": "bad"}},
        {"directory": {"item": [{"name": "", "type": "text.gif"}]}},
        {"directory": {"item": [{"name": ".", "type": "text.gif"}]}},
        {"directory": {"item": [{"name": "bad name.xml", "type": "text.gif"}]}},
    ],
)
def test_parse_sec_accession_index_root_names_rejects_invalid_payloads(
    payload: object,
) -> None:
    with pytest.raises(SecOwnershipPrimaryResolutionError):
        parse_sec_accession_index_root_names(payload)


def test_parse_sec_accession_index_root_names_ignores_nested_paths() -> None:
    names = parse_sec_accession_index_root_names(
        {
            "directory": {
                "item": [
                    {"name": "form4.xml", "type": "text.gif", "size": "1"},
                    {"name": "xslF345X05/form4.xml", "type": "text.gif", "size": "1"},
                    {"name": "../evil.xml", "type": "text.gif", "size": "1"},
                ]
            }
        }
    )

    assert names == ("form4.xml",)


def test_resolve_ownership_xml_primary_requires_exact_basename_match() -> None:
    resolved = resolve_ownership_xml_primary(
        declared_primary="xslF345X05/form4.xml",
        index_root_names=("form4.xml", "exhibit24.xml", "xslF345X05"),
    )

    assert resolved == "form4.xml"


@pytest.mark.parametrize(
    ("declared", "names"),
    [
        ("form4.xml", ("form4.xml",)),
        ("xslF345X05/form4.xml", ("ownership.xml",)),
        ("xslF345X05/form4.xml", ("form4.xml", "form4.xml")),
        ("xslF345X05/form4.htm", ("form4.htm",)),
        ("xslF345X05/form4.xml", ()),
    ],
)
def test_resolve_ownership_xml_primary_fails_closed(
    declared: str, names: tuple[str, ...]
) -> None:
    with pytest.raises(SecOwnershipPrimaryResolutionError):
        resolve_ownership_xml_primary(
            declared_primary=declared,
            index_root_names=names,
        )
