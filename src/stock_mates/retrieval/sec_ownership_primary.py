"""Fail-closed ownership primary-document resolution for path-bearing XSL names.

SEC submissions often declare Form 4 / SCHEDULE 13D-G primaries as
``xslF345X05/form4.xml``. That archive path returns XSL-rendered HTML, while the
machine-readable ownership XML lives at the accession root under the same
basename. This module resolves the declared path against ``index.json`` and
admits exactly one matching root-level ``.xml`` file.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any


_ROOT_PRIMARY_DOCUMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}")
_PATH_BEARING_XSL_PRIMARY_RE = re.compile(
    r"xsl[A-Za-z0-9][A-Za-z0-9._-]{0,63}/"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}"
)


class SecOwnershipPrimaryResolutionError(ValueError):
    """Raised when ownership primary resolution cannot admit exactly one XML."""


def is_root_ownership_primary_document(primary_document: str) -> bool:
    return bool(_ROOT_PRIMARY_DOCUMENT_RE.fullmatch(primary_document))


def is_path_bearing_xsl_primary_document(primary_document: str) -> bool:
    return bool(_PATH_BEARING_XSL_PRIMARY_RE.fullmatch(primary_document))


def ownership_primary_basename(primary_document: str) -> str:
    if is_path_bearing_xsl_primary_document(primary_document):
        return primary_document.rsplit("/", 1)[1]
    if is_root_ownership_primary_document(primary_document):
        return primary_document
    raise SecOwnershipPrimaryResolutionError(
        "SEC ownership primary document declaration is invalid."
    )


def parse_sec_accession_index_root_names(payload: Any) -> tuple[str, ...]:
    """Return root-level file names from an SEC accession ``index.json`` payload."""
    if not isinstance(payload, dict):
        raise SecOwnershipPrimaryResolutionError(
            "SEC accession index payload must be a JSON object."
        )
    directory = payload.get("directory")
    if not isinstance(directory, dict):
        raise SecOwnershipPrimaryResolutionError(
            "SEC accession index directory is invalid."
        )
    items = directory.get("item")
    if items is None:
        return ()
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        raise SecOwnershipPrimaryResolutionError(
            "SEC accession index item list is invalid."
        )

    names: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            raise SecOwnershipPrimaryResolutionError(
                "SEC accession index item is invalid."
            )
        name = item.get("name")
        item_type = item.get("type")
        if not isinstance(name, str) or not name or name in {".", ".."}:
            raise SecOwnershipPrimaryResolutionError(
                "SEC accession index item name is invalid."
            )
        if isinstance(item_type, str) and item_type.casefold() == "directory":
            continue
        if "/" in name:
            continue
        if not _ROOT_PRIMARY_DOCUMENT_RE.fullmatch(name):
            raise SecOwnershipPrimaryResolutionError(
                "SEC accession index item name is invalid."
            )
        names.append(name)
    return tuple(names)


def resolve_ownership_xml_primary(
    *,
    declared_primary: str,
    index_root_names: Sequence[str],
) -> str:
    """Resolve a path-bearing XSL primary to exactly one root-level XML name."""
    if not is_path_bearing_xsl_primary_document(declared_primary):
        raise SecOwnershipPrimaryResolutionError(
            "SEC ownership primary document does not require XSL resolution."
        )
    basename = ownership_primary_basename(declared_primary)
    if not basename.casefold().endswith(".xml"):
        raise SecOwnershipPrimaryResolutionError(
            "SEC ownership XSL primary basename must be an XML document."
        )

    root_xml_names = [
        name
        for name in index_root_names
        if name.casefold().endswith(".xml")
        and _ROOT_PRIMARY_DOCUMENT_RE.fullmatch(name)
    ]
    matches = [name for name in root_xml_names if name == basename]
    if len(matches) != 1:
        raise SecOwnershipPrimaryResolutionError(
            "SEC ownership primary document resolution did not admit exactly "
            "one matching root-level XML file."
        )
    return matches[0]
