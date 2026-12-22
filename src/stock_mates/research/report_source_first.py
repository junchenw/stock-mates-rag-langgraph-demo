"""Default-off source selection for the bounded report experiment.

Selection uses existing structural documents and V3 chunks. It does not give a
selected section the authority of a complete-document inventory.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import re
import unicodedata

from stock_mates.research.report_notes_scope import POLICY
from stock_mates.retrieval.document_index_v3 import verify_document_chunks_v3
from stock_mates.retrieval.sec_structural_extraction import verify_sec_structural_document
from stock_mates.retrieval.sec_primary_filing import verify_sec_primary_filing_snapshot_binding
from stock_mates.research.whole_filing_coverage import (
    WholeFilingCoverageInventoryV6,
    WholeFilingCoverageInventoryV7,
    frozen_whole_filing_coverage_policy_spec_v2,
    prospective_whole_filing_coverage_policy_spec_v2,
    verify_whole_filing_coverage_inventory,
)


_ITEM = re.compile(r"\bitem\s+(\d{1,2}(?:\.\d{2})?|1a)\b", re.I)
_PART = re.compile(r"\bpart\s+(i{1,3}|iv)\b", re.I)
# report-notes-scope.v5 (#1126): an Item label printed alone, label and caption in one block.
_SINGLE_LABEL = re.compile(r"item\s+(\d{1,2})([a-z]?)\s*[-\u2013\u2014]\s*(\S.*)", re.I)
# Any block opening with an Item label, in any form the single-label grammar does not accept.
_LOOSE_ITEM = re.compile(r"^\W*(?:(?:part\s+[ivx]+|\d{1,3}[.)])\W*)?items?\s*\d{1,2}[a-z]?\b", re.I)
# report-notes-scope.v6 (#1128): the Item word split by one span-boundary space, and a period separator
# (not a decimal such as 5.02). Row labels print `Item N.` in a cell, the caption in at most one more cell.
_ITEM_WORD = r"(?:item|i tem|it em|ite m)"
_SINGLE_LABEL_V6 = re.compile(rf"{_ITEM_WORD}\s+(\d{{1,2}})([a-z]?)\s*([-–—]|\.(?!\d))\s*(\S.*)", re.I)
_ROW_LABEL = re.compile(rf"{_ITEM_WORD}\s+(\d{{1,2}})([a-z]?)\.", re.I)
# The v6 guard spells the word with any spacing, so it is always wider than the label grammar.
_LOOSE_ITEM_V6 = re.compile(r"^\W*(?:(?:part\s+[ivx]+|\d{1,3}[.)])\W*)?i\s*t\s*e\s*ms?\s*\d{1,2}[a-z]?\b", re.I)
_BARE_ITEM = re.compile(r"^\W*i\s*t\s*e\s*ms?\W*$", re.I)
_ITEM_NUMBER = re.compile(r"\d{1,2}[a-z]?\b", re.I)
_CAPTION_REFERENCE = re.compile(r"\b(?:see|refer|incorporated|included|discussed|described|"
                                r"this\s+(?:annual\s+)?report|this\s+form)\b|[.;:!?]\s*$", re.I)
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
_CELLS = frozenset({"table_data_cell", "table_header_cell"})


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _section_allowed(form: str, heading_path: tuple[str, ...], part: str | None) -> bool:
    item = next((m.group(1).lower() for text in reversed(heading_path)
                 if (m := _ITEM.search(text))), None)
    if item is None:
        return False
    if form in {"10-K", "10-K/A"}:
        return item in {"1", "1a"}
    if form in {"10-Q", "10-Q/A"}:
        return (part == "i" and item == "2") or (part == "ii" and item in {"1", "1a"})
    if form in {"8-K", "8-K/A"}:
        return item not in {"2.02", "9.01"}
    return False


def verify_scoped_parent(source) -> None:
    """Bind a selected 10-K/10-Q view to its exact versioned full parent."""
    inventory = getattr(source, "inventory", None)
    if type(inventory) is WholeFilingCoverageInventoryV6:
        policy = frozen_whole_filing_coverage_policy_spec_v2()
    elif type(inventory) is WholeFilingCoverageInventoryV7:
        policy = prospective_whole_filing_coverage_policy_spec_v2()
    else:
        raise ValueError("scoped_parent_unavailable")
    verify_whole_filing_coverage_inventory(
        inventory, coverage_policy_spec_v2=policy
    )
    if (inventory.filing != source.metadata
            or inventory.components != source.chunks
            or inventory.filing.snapshot_id != source.snapshot.snapshot_id
            or inventory.filing.snapshot_digest != source.snapshot.snapshot_digest
            or inventory.structural_document_digest != source.document.document_digest):
        raise ValueError("scoped_parent_mismatch")


def amendment_section_labels(document) -> tuple[str, ...]:
    """Historical amendment Item semantics, shared with source-free replay."""
    changed = []
    for section in document.sections:
        item = next((match.group(1).upper() for text in reversed(section.heading_path)
                     if (match := _ITEM.search(text))), None)
        if item is None:
            continue
        part = next((match.group(1).upper() for text in reversed(section.heading_path)
                     if (match := _PART.search(text))), None)
        label = f"Part {part} Item {item}" if part else f"Item {item}"
        if label not in changed:
            changed.append(label)
    return tuple(changed)


def amendment_provenance(sources: tuple, *, cutoff: str) -> tuple[dict, ...]:
    """Bind each post-anchor amendment to its original and enumerated sections."""
    eligible = tuple(source for source in sources
                     if _time(source.metadata.acceptance_time) <= _time(cutoff))
    annual = tuple(source for source in eligible if source.metadata.form == "10-K")
    if not annual:
        raise ValueError("annual_anchor_unavailable")
    anchor = max(annual, key=lambda source: (
        source.metadata.acceptance_time, source.metadata.accession))
    originals = tuple(source for source in eligible
                      if source.metadata.form in {"10-K", "10-Q"}
                      and source.metadata.cik == anchor.metadata.cik)
    rows = []
    for source in sorted(eligible, key=lambda value: (
        value.metadata.acceptance_time, getattr(value.metadata, "accession", ""),
    )):
        form = source.metadata.form
        if (form not in {"10-K/A", "10-Q/A"}
                or source.metadata.cik != anchor.metadata.cik
                or _time(source.metadata.acceptance_time)
                < _time(anchor.metadata.acceptance_time)):
            continue
        original_form = form.removesuffix("/A")
        matches = tuple(item for item in originals
                        if item.metadata.form == original_form
                        and item.metadata.report_date == getattr(source.metadata, "report_date", None)
                        and _time(item.metadata.acceptance_time)
                        < _time(source.metadata.acceptance_time))
        if not matches or not all(hasattr(source, field) for field in (
            "snapshot", "document", "chunks",
        )):
            raise ValueError("amendment_unresolved")
        original = max(matches, key=lambda item: (
            item.metadata.acceptance_time, item.metadata.accession))
        verify_sec_primary_filing_snapshot_binding(source.metadata, source.snapshot)
        verify_sec_structural_document(source.snapshot, source.document)
        verify_document_chunks_v3(document=source.document, chunks=source.chunks)
        changed = amendment_section_labels(source.document)
        if not changed:
            raise ValueError("amendment_unresolved")
        rows.append({
            "original_accession": original.metadata.accession,
            "original_snapshot_id": original.metadata.snapshot_id,
            "amendment_accession": source.metadata.accession,
            "amendment_snapshot_id": source.metadata.snapshot_id,
            "amendment_document_digest": source.document.document_digest,
            "changed_sections": changed,
        })
    return tuple(rows)


def select_scoped_chunks(
    sources: tuple, *, cutoff: str, annual_only: bool = False,
    verify_parents: bool = True, allow_annual_layout_items: bool = False,
    scope_policy: str | None = None,
) -> tuple:
    """Return every verified eligible chunk from a frozen source set in source order."""
    effective = _time(cutoff)
    eligible = tuple(source for source in sources
                     if _time(source.metadata.acceptance_time) <= effective)
    annual = tuple(source for source in eligible if source.metadata.form == "10-K")
    if not annual:
        raise ValueError("annual_anchor_unavailable")
    anchor = max(annual, key=lambda source: (
        source.metadata.acceptance_time, source.metadata.accession))
    if not annual_only:
        amendment_provenance(eligible, cutoff=cutoff)
    chosen = tuple(sorted((source for source in eligible
                           if source is anchor or (not annual_only and
                               source.metadata.form in {"10-K/A", "10-Q", "10-Q/A"}  # 10-K/10-Q only (#1145)
                               and source.metadata.acceptance_time > anchor.metadata.acceptance_time)),
                          key=lambda source: (
                              source.metadata.acceptance_time, source.metadata.accession)))
    cik = anchor.metadata.cik
    selected = []
    for source in chosen:
        verify_sec_primary_filing_snapshot_binding(source.metadata, source.snapshot)
        if source.metadata.cik != cik or source.document.snapshot_id != source.metadata.snapshot_id:
            raise ValueError("source_identity_mismatch")
        if verify_parents and source.metadata.form in {"10-K", "10-Q"}:
            verify_scoped_parent(source)
        verify_sec_structural_document(source.snapshot, source.document)
        verify_document_chunks_v3(document=source.document, chunks=source.chunks)
        allowed = set()
        part = None
        for section in source.document.sections:
            if source.metadata.form in {"10-Q", "10-Q/A"} and section.heading_path:
                part_heading = _PART.search(section.heading_path[-1])
                if part_heading:
                    part = part_heading.group(1).lower()
            if _section_allowed(source.metadata.form, section.heading_path, part):
                allowed.add(section.section_id)
        layout_items = (annual_layout_chunk_items(source, scope_policy=scope_policy)
                        if allow_annual_layout_items and not allowed else {})
        layout_ids = {key for key, items in layout_items.items() if set(items)<={'1', '1a'}}
        layout_ids |= mapped_foundation_ids(source)
        if source is anchor and not allowed and not layout_ids:
            raise ValueError("annual_sections_unavailable")
        selected.extend(chunk for chunk in source.chunks
                        if chunk.section_id in allowed or chunk.chunk_id in layout_ids)
    if not selected:
        raise ValueError("scoped_source_empty")
    if len({chunk.chunk_id for chunk in selected}) != len(selected):
        raise ValueError("scoped_source_duplicate")
    return tuple(selected)


def mapped_foundation_ids(source) -> set[str]:
    """Scope v13 (#1252): a 10-Q's chunks whose section-map label is a foundation Item (Part I Item 2, Part II Items 1
    and 1A), shared with source-free replay."""
    from stock_mates.research.report_section_map import section_map
    smap = section_map(source)
    return {c.chunk_id for c in source.chunks if smap.chunk_label(c) in {('i', '2'), ('ii', '1'), ('ii', '1a')}}


def annual_layout_chunk_items(source, *, scope_policy: str | None = POLICY) -> dict[str, tuple[str, ...]]:
    """Read split Item/caption layout rows without changing native evidence.

    Only otherwise unlabelled annuals qualify. Navigation, malformed/repeated
    labels and chunks with unlabelled source spans are never admitted. Callers
    admit a chunk only when every spanned Item is eligible for that scope.
    The caller verifies the source, structural document and chunks first.

    Rules, each tried only when the earlier ones find nothing: #962 split rows; under
    notes scope v8 also single Item labels (#1126), then the extended labels (#1128), then a
    cross-reference index read by printed page (C05 on #1131). That last rule labels only 10-Ks
    every earlier rule left unlabelled (as an anchor, each refused), so v13 stays the version.
    The unmarked selector reads split rows only.
    """
    if source.metadata.form != '10-K' or any(
            _ITEM.search(h) for s in source.document.sections for h in s.heading_path):
        return {}
    return (_split_row_items(source)
            or (_single_label_items(source) if scope_policy == POLICY else {})
            or (_single_label_items(source, extended=True) if scope_policy == POLICY else {})
            or (_page_index_items(source) if scope_policy == POLICY else {}))


_INDEX_ITEM = re.compile(r"item\s+(\d{1,2})([a-z]?)\s*\.?", re.I)
_PAGE_RANGE = re.compile(r"(\d{1,3})(?:\s*[-\u2013]\s*(\d{1,3}))?")
_MARK = r"\([a-z]\)"
_INDEX_PAGES = re.compile(rf"(?:pages?\s+)?(\d[\d\s,\-\u2013]*?)(?:\s*,?\s*{_MARK})*", re.I)
_INDEX_NO_PAGES = re.compile(rf"none|not applicable|n/a|{_MARK}(?:\s*,?\s*{_MARK})*", re.I)
# A printed page number: alone, or before or after one running label of at most 64 characters.
_FOOTER = re.compile(r"(\d{1,3})|(\d{1,3})\s+(\S.{0,63}?)|(\S.{0,63}?)\s+(\d{1,3})")


def _index_pages(text):
    """(first, last) per page entry in an index cell, last None for a single page; () for no pages; None when
    the cell is neither."""
    if _INDEX_NO_PAGES.fullmatch(text):
        return ()
    if not (match := _INDEX_PAGES.fullmatch(text)):
        return None
    entries = []
    for part in match[1].split(","):
        if not (bounds := _PAGE_RANGE.fullmatch(part.strip())):
            return None
        low, high = int(bounds[1]), bounds[2] and int(bounds[2])
        if high is not None and high < low:
            return None
        entries.append((low, high))
    return tuple(entries)


def _page_footers(blocks, texts, tables, listed):
    """(block index, page) per printed page number, from the one label group whose numbers run 1 apart in
    document order and include every ``listed`` page; None when no group or several do."""
    groups: dict[str, list[tuple[int, int]]] = {}
    for index, (block, text) in enumerate(zip(blocks, texts)):
        if not text:
            continue
        if block.kind in _CELLS:
            cells = tables[block.table_block_id]
            if len(cells) > 3 or cells[-1] != index:
                continue
        elif block.kind != "paragraph":
            continue
        if (match := _FOOTER.fullmatch(text)) and (match[1] or re.search(r"[A-Za-z]", match[3] or match[4])):
            label = (match[3] or match[4] or "").casefold()
            groups.setdefault(label, []).append((index, int(match[1] or match[2] or match[5])))
    runs = [footers for footers in groups.values()
            if [n for _i, n in footers] == list(range(footers[0][1], footers[0][1] + len(footers)))
            and listed <= {n for _i, n in footers}]
    return runs[0] if len(runs) == 1 else None


def _page_index_items(source) -> dict[str, tuple[str, ...]]:
    """Integrated-report 10-Ks (C05 on #1131): Items by printed page, from a cross-reference index; fail closed.

    The body prints no Item label. One table lists each Item (``Item <n><letter>.``, then its caption) with
    its pages (``Pages 3 - 5 , 18``, ``4-7, 9-10``, ``None``, ``Not applicable`` or footnote marks such as
    ``(a)``), in any cell order; a row with no Item cell adds its pages to the Item above. Items strictly
    increase and include 1 and 1A, each with readable pages; another Item's unreadable pages leave its pages
    unlabelled. When Item 1A is listed by one page the index lists start pages: each single page runs to the
    next listed start, and the index must then read every Item's pages and reach Item 15, since a missing
    start would stretch the Item above it. Every page ends with a printed number: a paragraph, or the last
    cell of a table with at most three filled cells, reading the number alone or beside one running label.
    Exactly one label group's numbers must run 1 apart in document order and cover every listed page. A
    block belongs to the page whose number follows it (blocks before a first number above 1 are unnumbered
    front matter and carry no label; an unnumbered page mid-filing joins the next one) and takes every Item
    listing that page, so a chunk on a page shared with another Item never reads as Item 1 or 1A alone. A
    block outside the footers that opens with the Item 1A caption must sit on 1A's first page, which refuses
    numbers printed in page headers, and Items 1 and 1A each need a 200-byte paragraph of their own. The
    index table and blocks after the last footer carry no label; footer blocks carry none of their own, so a
    chunk of footers alone is never labelled.
    """
    blocks = source.document.blocks
    texts = [_label_text(b.content) for b in blocks]
    tables: dict[str, list[int]] = {}
    for index, (block, text) in enumerate(zip(blocks, texts)):
        if block.kind in _CELLS and text:
            tables.setdefault(block.table_block_id, []).append(index)
    found = None
    for table, cells in tables.items():
        rows: dict[str, list[str]] = {}
        for index in cells:
            rows.setdefault(blocks[index].row_block_id, []).append(texts[index])
        entries, captions, order, current = {}, {}, [], None
        for row in rows.values():
            at = next((j for j, text in enumerate(row) if _INDEX_ITEM.fullmatch(text)), None)
            if at is not None:
                item = _INDEX_ITEM.fullmatch(row[at])
                current = f"{int(item[1])}{item[2].lower()}"
                order.append((int(item[1]), item[2].lower()))
                entries.setdefault(current, [])
                captions.setdefault(current, next((text for text in row[at + 1:] if _index_pages(text) is None), ""))
            rest = [text for j, text in enumerate(row) if j != at]
            listed = [found_pages for text in rest if (found_pages := _index_pages(text)) is not None]
            if current is None or entries[current] is None:
                continue
            if len(listed) > 1 or (not listed and len(rest) > 1):
                entries[current] = None  # two page cells, or a caption beside text that is not pages
            elif listed:
                entries[current].extend(listed[0])
        if not {"1", "1a"} <= set(entries):
            continue
        if found or order != sorted(set(order)) or not (entries["1"] and entries["1a"]):
            return {}
        found = (table, {item: listed for item, listed in entries.items() if listed}, captions["1a"].rstrip(":"),
                 None in entries.values() or "15" not in entries)
    if not found:
        return {}
    index_table, entries, caption, incomplete = found
    printed = {number for listed in entries.values() for entry in listed for number in entry if number is not None}
    footers = _page_footers(blocks, texts, tables, printed)
    if not footers:
        return {}
    # An Item 1A listed by one page lists start pages: each single page runs to the next listed start.
    starts = sorted({low for listed in entries.values() for low, _high in listed}) + [footers[-1][1] + 1]
    from_start = len(entries["1a"]) == 1 and entries["1a"][0][1] is None
    if from_start and incomplete:
        return {}  # a missing start (unreadable, or an index split before Item 15) would stretch the Item above
    pages = {item: {page for low, high in listed for page in range(
        low, (high if high is not None else next(s for s in starts if s > low) - 1 if from_start else low) + 1)}
        for item, listed in entries.items()}
    footer_blocks = {index for index, _number in footers}
    footer_tables = {blocks[index].table_block_id for index in footer_blocks if blocks[index].kind in _CELLS}
    items_on = {number: tuple(sorted(item for item, listed in pages.items() if number in listed)) or None
                for _index, number in footers}
    opener = re.compile(rf"{re.escape(caption)}(?:\s*[.:\-\u2013\u2014].*)?", re.I | re.S)
    by_block, long_paragraphs, caption_pages = {}, Counter(), set()
    footer_at = iter(footers)
    position, number = next(footer_at)
    if number > 1:
        number = None  # blocks before a first footer above page 1 span unnumbered front matter
    for index, (block, text) in enumerate(zip(blocks, texts)):
        while position is not None and index > position:
            position, number = next(footer_at, (None, None))
        if block.kind in _CELLS and block.table_block_id == index_table:
            by_block[block.block_id] = None
            continue
        in_footer = index in footer_blocks or (block.kind in _CELLS and block.table_block_id in footer_tables)
        items = items_on.get(number)
        by_block[block.block_id] = () if in_footer else items
        if (not in_footer and items in {("1",), ("1a",)} and block.kind == "paragraph"
                and len(text.encode("utf-8")) >= 200):
            long_paragraphs[items[0]] += 1
        if number is not None and caption and not in_footer and opener.fullmatch(text):
            caption_pages.add(number)
    if not (long_paragraphs["1"] and long_paragraphs["1a"] and min(pages["1a"]) in caption_pages):
        return {}
    result = {}
    for chunk in source.chunks:
        spanned = [by_block.get(span.block_id) for span in chunk.body_source_spans]
        if None not in spanned and (items := tuple(sorted(set().union(*spanned)))):
            result[chunk.chunk_id] = items
    return result


def _split_row_items(source) -> dict[str, tuple[str, ...]]:
    """#962 split rows: an ``Item N.`` cell plus one caption cell under a Part heading."""
    blocks=source.document.blocks
    rows={}
    for b in blocks:
        if b.kind in {'table_data_cell','table_header_cell'} and b.content:
            rows.setdefault(b.row_block_id,[]).append(b)
    markers={};previous=(0,'')
    for b in blocks:
        match=re.fullmatch(r'Item\s+(\d{1,2})([A-Za-z]?)\.',b.content or '',re.I)
        if not match or b.kind != 'table_data_cell':
            continue
        part=next((m.group(1).lower() for h in reversed(b.heading_path)
                   if (m:=_PART.search(h))),None)
        if not part or any('table of contents' in h.lower() for h in b.heading_path):
            continue
        cells=rows[b.row_block_id];order=(int(match[1]),match[2].lower())
        if (len(cells)!=2 or cells[0]!=b or len(cells[1].content.encode())>256
                or not re.search(r'[A-Za-z]',cells[1].content) or order<=previous):
            return {}
        markers[b.block_id]=(str(order[0])+order[1],part);previous=order
    if not {'1','1a'}<={item for item,_part in markers.values()}:
        return {}
    active=None;labels={}
    for b in blocks:
        active=markers.get(b.block_id,active)
        part=next((m.group(1).lower() for h in reversed(b.heading_path)
                   if (m:=_PART.search(h))),None)
        labels[b.block_id]=active[0] if active and part==active[1] else None
    result={}
    for chunk in source.chunks:
        items={labels.get(span.block_id) for span in chunk.body_source_spans}
        if items and None not in items:
            result[chunk.chunk_id]=tuple(sorted(items))
    return result


def _label_text(content) -> str:
    return " ".join(unicodedata.normalize("NFKC", content or "").translate(_ZERO_WIDTH).split())


def _single_label_items(source, extended: bool = False) -> dict[str, tuple[str, ...]]:
    """v5 single Item labels: one-cell banner tables or standalone paragraphs; fail closed.

    A label is a whole block reading ``Item <n><letter> <dash> <caption>`` (at most
    256 bytes, outside any contents heading): a cell that is its table's only
    non-empty cell, or a paragraph whose caption is a title, not a reference. One
    kind per filing. Labels strictly increase and start Item 1, 1A, then 1B/1C/2,
    so Item 1A always closes before any later Item. Every other block opening with
    an Item label refuses the filing, except cells of a contents table (two or more
    such cells) before the first label. Items 1 and 1A each need a paragraph of at
    least 200 bytes and together 2,048 bytes of paragraph text, so contents
    printed as labels admit nothing.

    ``extended`` (v6, #1128) also reads the word as ``I tem``/``It em``/``Ite m``,
    a period separator, and row labels: a cell reading ``Item <n><letter>.`` that is
    its table's first filled cell, with at most one caption cell (which may be
    empty) after it in the same row. A kind is the block kind and separator, still
    one per filing. Its guard spells the word with any spacing, and a block reading
    only ``Item`` whose next non-empty block opens with an Item number refuses.
    Known over-refusal: a contents table printed as ``ITEM`` | ``1.`` | caption.
    """
    grammar, loose = (_SINGLE_LABEL_V6, _LOOSE_ITEM_V6) if extended else (_SINGLE_LABEL, _LOOSE_ITEM)
    blocks = source.document.blocks
    texts = [_label_text(b.content) for b in blocks]
    filled, loose_cells, cells = Counter(), Counter(), {}
    for index, (block, text) in enumerate(zip(blocks, texts)):
        if block.kind in _CELLS and text:
            filled[block.table_block_id] += 1
            loose_cells[block.table_block_id] += bool(loose.match(text))
            cells.setdefault(block.table_block_id, []).append(index)
    labels, kinds = {}, set()
    for index, (block, text) in enumerate(zip(blocks, texts)):
        match = grammar.fullmatch(text)
        row = extended and block.kind == "table_data_cell" and _ROW_LABEL.fullmatch(text)
        if (not (match or row) or len(text.encode("utf-8")) > 256
                or any("table of contents" in h.lower() for h in block.heading_path)):
            continue
        caption = match[match.lastindex] if match else ""
        if match and re.search(r"[A-Za-z]", caption) and (
                (block.kind == "table_data_cell" and filled[block.table_block_id] == 1)
                or (block.kind == "paragraph" and not _CAPTION_REFERENCE.search(caption))):
            labels[index] = (int(match[1]), match[2].lower())
            kinds.add((block.kind, extended and match[3] == "."))
        elif row:
            first_cell, *rest = cells[block.table_block_id]
            if first_cell == index and len(rest) <= 1 and all(
                    blocks[j].row_block_id == block.row_block_id and re.search(r"[A-Za-z]", texts[j])
                    and len(texts[j].encode("utf-8")) <= 256 for j in rest):
                labels[index] = (int(row[1]), row[2].lower())
                kinds.add(("row", True))
    if not labels or len(kinds) != 1:
        return {}
    nonempty = [index for index, text in enumerate(texts) if text]
    following = dict(zip(nonempty, nonempty[1:]))
    first, order = min(labels), []
    for index, (block, text) in enumerate(zip(blocks, texts)):
        if index in labels:
            if order and labels[index] <= order[-1]:
                return {}
            order.append(labels[index])
        elif (loose.match(text) or (extended and _BARE_ITEM.match(text) and index in following
                                    and _ITEM_NUMBER.match(texts[following[index]]))) and not (
                block.kind in _CELLS and loose_cells[block.table_block_id] >= 2 and index < first):
            return {}
    names = [f"{number}{letter}" for number, letter in order]
    if names[:2] != ["1", "1a"] or len(names) < 3 or names[2] not in {"1b", "1c", "2"}:
        return {}
    active, by_block, long_paragraphs, body_bytes = None, {}, Counter(), 0
    for index, (block, text) in enumerate(zip(blocks, texts)):
        if index in labels:
            active = "%d%s" % labels[index]
        by_block[block.block_id] = active
        if active in {"1", "1a"} and block.kind == "paragraph" and index not in labels:
            size = len(text.encode("utf-8"))
            body_bytes += size
            long_paragraphs[active] += size >= 200
    if not (long_paragraphs["1"] and long_paragraphs["1a"] and body_bytes >= 2048):
        return {}
    result = {}
    for chunk in source.chunks:
        items = {by_block.get(span.block_id) for span in chunk.body_source_spans}
        if items and None not in items:
            result[chunk.chunk_id] = tuple(sorted(items))
    return result


