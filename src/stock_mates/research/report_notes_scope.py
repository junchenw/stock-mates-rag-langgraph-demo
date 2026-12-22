"""Versioned report eligibility over retained native blocks, never new evidence.

Unmarked receipts keep the legacy selector. This policy narrows statement regions
to named note families; a chunk crossing a rejected region stays rejected.
"""
import re
import unicodedata
from collections import Counter

# v16 (#1545), the only version: v15 with the tag rule extended to 10-K (and 10-K/A). An annual's tagged ranges also
# cover its financial part, from its start to the last block (`sec_structural_extraction.xbrl_tagged_ranges`, annual):
# the first financial (non dei/ecd/cyd) text block or fact table, chained back over the auditor's and management's
# internal-control report titles (wording required by PCAOB AS 3101 and Item 308(a)) within 400 blocks, then back to
# the earliest such heading or paragraph title. So only untagged text before the financial part can be narrative, and
# Item 8 onward (Items 9 to 15, exhibits, appended statements) keeps the heading rules. It only adds eligibility; an
# annual with no text block keeps the heading rules, one with text blocks but no financial tag gains nothing, and 10-Q
# ranges are unchanged. A 10-K without ranges refuses.
# v15 (#1543), the only version until v16: v14 plus a 10-Q (and 10-Q/A) narrative rule from the filing's own inline-XBRL tags. A
# chunk v14 rejects is eligible when every block it spans lies outside the filing's tagged ranges (text blocks and their
# continuations, tables holding a fact, and the statement region; `sec_structural_extraction.xbrl_tagged_ranges`),
# outside section-map navigation, the body Item 6 and exhibits, is not page furniture and has at least 8 words. Filers
# tag every statement and note, so untagged quarterly text is narrative wherever its heading sits (an unrecognised Item 2
# heading, no Part I headings, a running "Table of Contents" back-link). It only adds eligibility; a 10-Q with no text
# block, and (until v16) every 10-K, keeps v14 exactly. The ranges ride on the source (`xbrl_tagged_ranges`); a 10-Q without them
# refuses.
# v14 (#1464), the only version until v15: v13 plus two generic repairs. An explicit "Note N" marker next in its group's sequence
# (N = the group's last number + 1) whose only fault is its title text (sentence punctuation, such as an issuer's
# "Inc.", or the 256-byte bound) is an unselected note: it ends the previous note and admits nothing itself, but no longer
# invalidates its group, and it neither joins nor breaks a v12 default run (v8 exempted an untitled Note 1 only). And a
# title naming a contingency, contingencies or contingent liabilities (beyond contingent consideration and tax
# contingencies) is a selected legal-family note (`_contingency_title`), beside v7's exact legal titles.
# v13 (#1252), the only version until v14: v12 read through the section map (`report_section_map`). Navigation tables found by
# shape count as contents, so an index outside a "table of contents" path never bans the body; a map label sets the
# current Item; a map opener (a body Item row or a caption from the filing's own navigation) ends notes, statement and
# financial regions like an Item boundary and is never a note marker; a block the map labels outside statements and
# exhibits is ordinary text, never financial, never a note marker, like validated MD&A; and a block it labels Part I
# Item 1 (the statements) is financial, as under an "Item 1. Financial Statements" heading.
# v12 (#1262), the only version until v13: v11 plus default-eligible numbered notes. A valid note is eligible whatever its title
# when it passes the default checks (`_default_title`, `_default_runs`): an explicit "Note N" marker, or a bare "N."
# marker under a "Notes to ... financial statements" title or a seeded region; a title of at most 16 words that is not
# a statement title or a reference; and a place in a filing-level run of valid markers stepping by exactly 1 from 1 (or
# from 2 right after an invalid "1"), at least 3 long. Interior lines of such a note parse as in a selected note. The
# result is the union with v11, so no v11-eligible block is lost; legal and debt notes are v11's exactly.
# v11 (#1250), the only version until v12: v10 plus composed per-share, stockholders' or shareholders' equity, share or stock
# repurchase, and acquisition or business-combination note titles (`_FAMILY`), and capital-letter subsections "A) Title"
# or "(A) Title" in strict order inside an open, valid, selected note (`_CAPITAL`), and lowercase Roman "(i)" to "(x)"
# prose footnotes beside v7's "(N) <sentence>" ones (`_ROMAN_FOOTNOTE`).
# v10 (#1242), the only version until v11: v9 plus composed debt and segment note titles (`_FAMILY`), such as an
# "Indebtedness" note or a "Segment and Geographical Information" note.
# v9 (#1215), the only version until v10: v8 plus one narrowing of the 10-Q Item 6 prohibition. An Item 6 set by a contents-table
# cell no longer prohibits blocks inside an admitted note (a valid selected-family note); every other block under it
# stays prohibited, and an Item 6 set in the body is unchanged.
# v8 (#1169), the only version since #1185 until v9. Over the v2 note grammar (an explicit Note label plus an uppercase
# identifier, #909) it adds: blocks inside a validated in-body 10-Q MD&A region are ordinary text (#1097); validated
# 10-K Item 7 and heading-bounded 10-Q Part I Item 2 MD&A is ordinary text (#1109); 10-K Item labels printed alone
# admit an otherwise unlabelled annual (#1126), with the extended labels where those find nothing (#1128); the
# legal-family note grammar (#1117); and a contents-led 10-Q MD&A region (#1169).
POLICY = 'report-notes-scope.v16'
POLICIES = frozenset({POLICY})
_NOTE = re.compile(r'^note\s+(\d{1,3})\s*[.\-–—:]\s*([A-Za-z].*)$', re.I)
_NUMBERED = re.compile(r'^(\d{1,3})[.)]\s+([A-Za-z].*)$')
# Wrappers and suffix groups are ambiguous numbering, not within-note prose.
# Keep decimal amounts and numeric ranges out of the rejection grammar.
_NUMBERED_LIKE = re.compile(r'^(?:[([{]\s*)*(?:\d+\w*|\d{1,3}\s+\w+)\s*'
    r'(?:[()[\]{}?;]|[.,:/–—-](?!\s*\d))')
_ROMAN_LIKE = re.compile(r'^[ivxlcdm]+(?:\d+)?'
    r'\s*[()[\]{}?:;.,/–—-]', re.I)
_DASHES = str.maketrans({c: '-' for c in '‐‑‒–—―−'})
_NOTE_LIKE = re.compile(r'^notes?\W*(?:(?:no|number)\W*)?'
    r'(?:\d|[ivxlcdm]+(?:\d+)?\b)', re.I)
# Alphabetic Roman suffixes need a bracket-delimited identifier field. Bare
# word-like fields (for example, LINE: or XIIAB:) cannot be distinguished here.
_QUALIFIED_NOTE = re.compile(r'^(?:notes?\W*(?:(?:no|number)\W*)?)?'
    r'[ivxlcdm]+\s*\w+\b\s*[)\]}]', re.I)
# v2 (owner disposition on #909): an explicit Note label plus an uppercase
# Roman identifier with a 1-2 letter suffix also ends admission. Bare forms
# such as XIIAB: stay indistinguishable from ordinary words (LINE:).
_ROMAN = r'(?=[MDCLXVI])(?>M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3}))'
_LABELED_QUALIFIED = re.compile(r'^(?i:notes?)\W*(?:(?i:no|number)\W*)?' + _ROMAN
    + r'[A-Z]{1,2}(?=\s*(?:[.:;#()[\]{}–—]|-(?![A-Za-z])|$))')
_NUMBER_WORD = (r'(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
    r'thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|'
    r'fifty|sixty|seventy|eighty|ninety|hundred|thousand)')
# Unsupported spelled numbering is a rejection boundary, never admission proof.
_SPELLED_NOTE = re.compile(rf'^notes?\W*(?:(?:no|number)\W*)?{_NUMBER_WORD}\w*\b', re.I)
_NOTE_REFERENCE = re.compile(r'^note\s+\d{1,3}\s+(?:describes?|discusses?|explains?|'
    r'provides?|presents?|refers?|contains?|includes?)\b', re.I)
_PREDICATE = re.compile(r'\b(?:is|are|was|were|has|have|had)\s+[a-z]')
_ITEM = re.compile(r'^item\s+(\d{1,2}[a-z]?)\b', re.I)
_BOUNDARY = re.compile(r'^(?:item\s+\d|part\s+(?:iv|iii|ii|i)\b|signatures\s*$)', re.I)
_FINANCIAL = re.compile(r'^(?:item\s+\d+[a-z]?[.\s]+)?(?:financial statements(?: and supplementary data)?|'
    r'notes to (?:the )?(?:condensed )?(?:consolidated )?financial statements|'
    r'(?:(?:condensed|consolidated|unaudited|audited)\s+)*(?:balance sheets?|statements? of '
    r'(?:(?:operations|income|loss|earnings)(?: and comprehensive (?:income|loss))?|'
    r'cash flows?|comprehensive (?:income|loss)|equity|financial position|'
    r'(?:changes in )?(?:stockholders.?|shareholders.?|members.?) equity))|'
    r'report of independent registered public accounting firm)(?:\s*\([^()]{1,128}\))*[.:;\s]*$', re.I)
# v10 (#1242): debt and segment titles are composed from terms. A debt title is one debt term, or two joined by
# "and", "&" or a comma (the second may read "other"), or the shared-head "long-term and short-term debt". A segment
# title is a segment term, optionally "and" a geographic term, or a shared-head "segment and geographic information"
# form. Debt securities held, loans as assets, mixed titles and geographic-only titles stay out.
_DEBT_TERM = (r'(?:(?:long|short)[ -]term )?(?:debt|borrowings|indebtedness|notes payable|credit facilities|'
              r'debt facilities|borrowing arrangements|loan agreements?)')
_SEGMENT_TERM = (r'(?:(?:(?:operating|reportable|business) )?segments?(?: (?:information|reporting|data))?|'
                 r'segments of business|operating and reporting segments)')
_GEOGRAPHIC_TERM = r'(?:geographic(?:al)? (?:information|areas|data)|information about geographic areas)'
# v12 pool priority (#1243): the debt titles, shared by `_FAMILY` and the debt-note rows (`_debt_family`).
_DEBT_TITLES = (rf'{_DEBT_TERM}(?:(?:,(?: and)?| and| &) (?:other )?{_DEBT_TERM})?|'
                r'(?:long|short)[ -]term and (?:short|long)[ -]term (?:debt|borrowings)|'
                r'(?:(?:long|short)[ -]term )?debt and finance leases')
# v11 (#1250): per-share, equity, repurchase and acquisition titles, whole titles only. A bare "Equity", "Dividends",
# equity-method, compensation and investment titles, and mixed titles stay out.
_PER_SHARE_TITLES = (r'(?:basic and diluted )?(?:net )?(?:income|earnings|loss|profit)(?: \(loss\))? per (?:common )?share|'
                     r'net (?:income|earnings) per common and common equivalent share')
_EQUITY_TITLES = r"(?:stockholders|shareholders)['’] equity"
_REPURCHASE_TITLES = r'(?:common )?(?:share|stock) repurchases?(?: programs?)?'
_ACQUISITION_TITLES = (r'(?:(?:business )?acquisitions?|business combinations?)'
                       r'(?: (?:and|&) (?:divestitures|dispositions))?')
_FAMILY = re.compile(r'(?:'
    rf'{_PER_SHARE_TITLES}|{_EQUITY_TITLES}|{_REPURCHASE_TITLES}|{_ACQUISITION_TITLES}|'
    rf'{_SEGMENT_TERM}(?: and {_GEOGRAPHIC_TERM})?|'
    r'segments? and geographic(?:al)? (?:information|data|areas)|information about segments and geographic areas|'
    r'commitments?(?: (?:and|&) contingencies)?|contingencies|'
    rf'{_DEBT_TITLES}|financing|customer financing'
    r')', re.I)
# v7 families, exact titles only: legal proceedings (#1117 list) and reordered contingency titles.
_FAMILY_V7 = re.compile(r'(?:'
    r'legal proceedings|litigation|legal matters|legal and regulatory (?:matters|proceedings)|'
    r'contingencies and (?:legal|litigation) matters|'
    r'contingencies,? and commitments|contingencies,? commitments,? and guarantees|'
    r'commitments,? contingencies,? and guarantees|commitments and contingent liabilities|'
    r'contingent liabilities(?: and (?:commitments|guarantees))?'
    r')', re.I)
# v7 running header: "Notes to ... financial statements", optionally "(Continued)"/"(Unaudited)".
_NOTES_RUNNING = re.compile(r'notes to (?:the )?(?:(?:interim|condensed|consolidated|combined|unaudited)\s+)*'
    r'financial statements(?:\s*[-–—]?\s*\((?:continued|unaudited|cont\.?)\))*', re.I)
_PAREN_ONLY = re.compile(r'\((?:unaudited|continued)\)', re.I)
_PAGE_LINE = re.compile(r'(?:[A-Z]-)?\d{1,3}|table of contents', re.I)
_LETTERED = re.compile(r'^\(([a-z])\)\s+([A-Z][^.!?;:]*)$')
# v11 (#1250): a capital-letter subsection "A) Title" or "(A) Title".
_CAPITAL = re.compile(r'^\(?([A-Z])\)\s+([A-Z][^.!?;:]*)$')
_ABBREVIATION = re.compile(r'\b(?:[A-Za-z]\.){2,}')
_FOOTNOTE = re.compile(r'^\((\d{1,2})\)\s+(.+)$')
# v11 (#1250): a lowercase Roman "(i)" to "(x)" table footnote, under the same sentence test.
_ROMAN_FOOTNOTE = re.compile(r'^\((i|ii|iii|iv|v|vi|vii|viii|ix|x)\)\s+(.+)$')
_PAREN_TITLE = re.compile(r'^\((\d{1,3})\)\s+([A-Z][^.!?;:]*)$')


# v14 (#1464): any note title naming a contingency or contingent liabilities is legal-family ("Contingencies and Certain
# Commitments", "Commitments, Contingent Liabilities, and Guarantees", "... and Other Loss Contingencies"). Contingent
# consideration (an acquisition liability) and tax contingencies (uncertain tax positions) do not count: they are
# removed first, so a title naming only them is not legal, while "Commitments, Contingencies and Contingent
# Consideration" still is.
_CONTINGENCY_TITLE = re.compile(r'\bcontingenc(?:y|ies)\b|\bcontingent liabilit(?:y|ies)\b', re.I)
# "Non-income tax contingencies" (sales, property and similar tax disputes) stays legal.
_NOT_LEGAL_CONTINGENCY = re.compile(r'\bcontingent consideration\b'
                                    r'|(?<!non-income )(?<!non income )(?<!non-)\b(?:income )?tax(?:es)? contingenc(?:y|ies)\b',
                                    re.I)


def _contingency_title(title):
    return bool(_CONTINGENCY_TITLE.search(_NOT_LEGAL_CONTINGENCY.sub(' ', title)))


def _family(title):
    return bool(_FAMILY.fullmatch(title) or _FAMILY_V7.fullmatch(title) or _contingency_title(title))


# v12 (#1262): a default note's title (abbreviations stripped) is at most 16 words, is not itself a statement or notes
# title, and does not open with a reference verb ("Note 5 – Describes ...").
_REFERENCE_VERB = re.compile(r'^(?:describes?|discusses?|explains?|provides?|presents?|refers?|contains?|includes?|'
                             r'see)\b', re.I)


def _default_title(title):
    title = title.strip()
    return (len(title.split()) <= 16 and not _FINANCIAL.fullmatch(title) and not _STATEMENT_NAME.fullmatch(title)
            and not _REFERENCE_VERB.match(title))


def _default_runs(sequence):
    """v12: block ids of the resolved markers inside a qualifying run. `sequence` is every resolved marker in document
    order as (block_id, number, valid, title_fault). A run steps by exactly 1 over valid markers, starts at 1 (or at 2
    directly after an invalid marker numbered 1, which stays unadmitted) and holds at least 3 markers; anything else
    breaks it. v14 (#1464): a title-fault marker next in the run's sequence keeps the run going without joining it."""
    runs, current, last, step = [], [], None, None
    for block_id, number, valid, title_fault in sequence:
        if valid and current and number == step + 1:
            current.append((block_id, number))
            step = number
        elif title_fault and current and number == step + 1:
            step = number
        else:
            if current:
                runs.append(current)
            starts = number == 1 or (number == 2 and last is not None and last[1] == 1 and not last[2])
            current = [(block_id, number)] if valid and starts else []
            step = number if current else None
        last = (block_id, number, valid)
    if current:
        runs.append(current)
    return {block_id for run in runs if len(run) >= 3 for block_id, _ in run}


# report-pool-priority.v7 (#1215): the legal subset of the selected families, a legal-family (v7) title or a
# contingencies title; commitments-only, debt and segment notes are never legal.
_CONTINGENCIES = re.compile(r'(?:commitments? (?:and|&) )?contingencies', re.I)


def _legal_family(title):
    return bool(_FAMILY_V7.fullmatch(title) or _CONTINGENCIES.fullmatch(title) or _contingency_title(title))


# report-pool-priority.v12 (#1243): the debt subset of the selected families, `_DEBT_TITLES` (also in `_FAMILY`).
# Financing titles are left out: customer financing is a receivable.
_DEBT_TITLE = re.compile(_DEBT_TITLES, re.I)


def _debt_family(title):
    return bool(_DEBT_TITLE.fullmatch(title))


def _running_headers(blocks, texts):
    """v7: {block index: last index of its run} for page running headers.

    A run is an optional registrant line (printed at least three times, at most 128 bytes, no marker,
    boundary, statement or page grammar), then a notes running title printed at least twice, then at most
    two "(Unaudited)"/"(Continued)" lines. It must hold the registrant line or say "Continued".
    """
    counts = Counter(t for b, t in zip(blocks, texts) if b.kind in {'heading', 'paragraph'} and t)
    runs, i, n = {}, 0, len(blocks)
    while i < n:
        j, registrant = i, False
        t = texts[j]
        stripped = t.lstrip('([{ ')
        if (blocks[j].kind in {'heading', 'paragraph'} and counts[t] >= 3 and len(t.encode('utf-8')) <= 128
                and not (_NOTES_RUNNING.fullmatch(t) or _FINANCIAL.fullmatch(t) or _BOUNDARY.match(t)
                         or _NOTE_LIKE.match(t) or _NUMBERED_LIKE.match(stripped) or _ROMAN_LIKE.match(stripped)
                         or _PAREN_ONLY.fullmatch(t) or _PAGE_LINE.fullmatch(t))):
            registrant, j = True, j + 1
        if (j < n and blocks[j].kind in {'heading', 'paragraph'} and _NOTES_RUNNING.fullmatch(texts[j])
                and counts[texts[j]] >= 2 and (registrant or 'cont' in texts[j].lower())):
            j += 1
            for _ in range(2):
                if not (j < n and blocks[j].kind in {'heading', 'paragraph'} and _PAREN_ONLY.fullmatch(texts[j])):
                    break
                j += 1
            for k in range(i, j):
                runs[k] = j - 1
            i = j
        else:
            i += 1
    return runs


def _prose_footnote(text):
    """v7: "(N) <sentence>" table footnote: at least three lowercase words, ending like a sentence or clause.

    v11 (#1250): "(i)" to "(x)" followed by such a sentence is one too.
    """
    match = _FOOTNOTE.match(text) or _ROMAN_FOOTNOTE.match(text)
    return bool(match and len(text.encode('utf-8')) <= 2048
                and len(re.findall(r'\b[a-z]{3,}\b', match[2])) >= 3 and re.search(r'[.:;)]\s*$', match[2]))


def _paren_numbered_titles(blocks, texts):
    """v7 guard: a filing printing three distinct short "(N) Title" lines may number its notes that way."""
    numbers = set()
    for block, text in zip(blocks, texts):
        if block.kind in {'heading', 'paragraph'} and len(text.encode('utf-8')) <= 128 and (m := _PAREN_TITLE.match(text)):
            numbers.add(int(m[1]))
    return len(numbers) >= 3


def validate_scope_policy(policy):
    if policy is not None and policy not in POLICIES:
        raise ValueError('report_scope_policy_invalid')


def annual_note_exclusions(sources):
    """An Item 8 amendment replaces original notes; unresolved annuals fail closed."""
    annuals = [s for s in sources if s.metadata.form == '10-K']
    if not annuals:
        return set()
    anchor = max(annuals, key=lambda s: (s.metadata.acceptance_time, s.metadata.accession))
    excluded = set()
    for amendment in sources:
        if (amendment.metadata.form != '10-K/A'
                or amendment.metadata.acceptance_time <= anchor.metadata.acceptance_time
                or not any(b.kind in {'heading', 'table_data_cell', 'table_header_cell'}
                    and (m := _ITEM.match(b.content or '')) and m[1].lower() == '8'
                    for b in amendment.document.blocks)):
            continue
        parents = [s for s in annuals if amendment.metadata.report_date is not None
            and s.metadata.cik == amendment.metadata.cik
            and s.metadata.report_date == amendment.metadata.report_date
            and s.metadata.acceptance_time < amendment.metadata.acceptance_time]
        if len(parents) != 1:
            return {s.metadata.snapshot_id for s in sources
                    if s.metadata.form in {'10-K', '10-K/A'}}
        excluded.add(parents[0].metadata.snapshot_id)
    return excluded


_PART_TEXT = re.compile(r'^part\s+(iv|iii|ii|i)\b', re.I)
_MDNA_TITLE = re.compile(r"management.s\s+discussion\s+and\s+analysis", re.I)
# A short title naming a statement or the notes ends trust in a region even when it is
# not an exact _FINANCIAL title (for example "<Registrant> Condensed Consolidated Statements of Income").
_STATEMENT_NAME = re.compile(r'\b(?:balance\s+sheets?|statements?\s+of\s+(?:operations|income|loss|earnings|'
    r'cash\s+flows?|comprehensive\s+(?:income|loss)|financial\s+position|'
    r'(?:changes\s+in\s+)?(?:stockholders|shareholders|members).?\s+equity)|'
    r'notes\s+to\s+(?:the\s+)?(?:condensed\s+)?(?:consolidated\s+)?financial\s+statements)\b', re.I)


def quarterly_mdna_regions(source):
    """Blocks of a 10-Q's in-body Part I Items 2-4, as {block_id: item}; fail closed.

    A region opens at a Part I Item 2 boundary (heading or table cell) after a Part I
    marker and a Part I Item 1 boundary, when its own text or a cell of the same table
    row names Management's Discussion and Analysis. It continues through Item 3 and
    Item 4 in increasing order and must close at another boundary. A note marker, a
    statement or notes title, or a block whose heading path stops extending the
    opening boundary's path rejects the whole region, as does a short block naming a
    statement or the notes. Known limit: notes numbered without "Note" printed after
    Item 4 inside the same heading path are not recognised as notes.
    """
    if source.metadata.form.removesuffix('/A') != '10-Q':
        return {}
    blocks = source.document.blocks
    rows = {}
    for block in blocks:
        if block.kind in {'table_data_cell', 'table_header_cell'} and block.parent_block_id:
            rows.setdefault(block.parent_block_id, []).append(' '.join((block.content or '').split()))
    regions = {}
    part, item_one, current = None, False, None
    for block in blocks:
        path = tuple(block.heading_path)
        text = ' '.join((block.content or '').split())
        boundary = block.kind in {'heading', 'table_data_cell', 'table_header_cell'} and _BOUNDARY.match(text)
        item_match = _ITEM.match(text) if boundary else None
        number = item_match[1].lower() if item_match else None
        if current is not None:
            start_path, members, last = current
            if boundary:
                if number in {'3', '4'} and int(number) > int(last):
                    members[block.block_id] = number
                    current = (start_path, members, number)
                    continue
                regions.update(members)
                current = None
            elif (path[:len(start_path)] != start_path
                    or block.kind in {'heading', 'paragraph'} and _NOTE.fullmatch(text)
                    or block.kind in {'heading', 'paragraph', 'table_data_cell', 'table_header_cell'}
                        and (_FINANCIAL.fullmatch(text)
                             or len(text) <= 160 and _STATEMENT_NAME.search(text))):
                current = None
            else:
                members[block.block_id] = last
                continue
        if not boundary:
            continue
        if (part_match := _PART_TEXT.match(text)):
            part, item_one = part_match[1].lower(), False
        elif part == 'i' and number == '1':
            item_one = True
        elif (part == 'i' and item_one and number == '2'
                and (_MDNA_TITLE.search(text.replace('’', "'"))
                     or any(_MDNA_TITLE.search(cell.replace('’', "'"))
                            for cell in rows.get(block.parent_block_id, ())))):
            current = (path, {block.block_id: '2'}, '2')
    return regions


def _in_contents(block):
    return any('table of contents' in h.lower() for h in block.heading_path)


def _folded(text):
    return ' '.join(text.split()).replace('’', "'").lower()


_NAME_WORD = re.compile(r"[A-Z0-9&(][\w.,&'’()]*[–—:-]?")
_NAME_JOINERS = frozenset({'and', 'of', 'the', 'its', 'subsidiaries', '-', '–', '—', ':', '|'})


def _name_prefixed_statement(text):
    """v8: a short block printing a statement or notes title after a registrant name: capitalised words,
    joined only by "and", "of", "the", "its", "subsidiaries" or a lone dash, colon or bar ("Acme Bancorp, Inc.
    and Subsidiaries Consolidated Balance Sheets"), never prose ending in a statement name."""
    if len(text) > 160:
        return False
    for start in re.finditer(r'\b\w', text):
        suffix = text[start.start():]
        if _FINANCIAL.fullmatch(suffix) and _STATEMENT_NAME.search(suffix):
            prefix = text[:start.start()].split()
            return bool(prefix) and all(_NAME_WORD.fullmatch(word) or word in _NAME_JOINERS for word in prefix)
    return False


def contents_led_mdna_blocks(source):
    """v8 (#1169): the block ids of a 10-Q's contents-led MD&A region; fail closed (empty).

    Applies only when the filing's own contents table and body agree. The contents table (blocks under a
    "table of contents" heading path) lists a Part I marker, Item 1, then an Item 2 row naming Management's
    Discussion and Analysis, followed by a caption row; the body's first boundary outside the contents is
    Item 3 or Item 4 (it prints no Part I marker and no Item 1 or 2). The region opens at the first heading
    after the contents whose text starts with that first Item 2 caption; only headings may come before it.
    It closes at the first exact statement or notes title, a short statement-naming heading, or a short block
    printing a statement or notes title after capitalised name words (`_name_prefixed_statement`). A top-level
    opener, any boundary, note title, contents block, or block whose heading path leaves the opener's parent
    before that close admits nothing. Known limit: an MD&A heading naming a statement closes the region early
    (recall only).
    """
    if source.metadata.form.removesuffix('/A') != '10-Q':
        return set()
    blocks = source.document.blocks
    rows = {}
    for block in blocks:
        if block.kind in {'table_data_cell', 'table_header_cell'} and block.parent_block_id:
            rows.setdefault(block.parent_block_id, []).append(' '.join((block.content or '').split()))
    part, item_one, item_two_row, caption, last, first_body = None, False, None, None, None, None
    for index, block in enumerate(blocks):
        text = ' '.join((block.content or '').split())
        boundary = block.kind in {'heading', 'table_data_cell', 'table_header_cell'} and _BOUNDARY.match(text)
        if not _in_contents(block):
            if boundary:
                item_match = _ITEM.match(text)
                first_body = item_match[1].lower() if item_match else 'other'
                break
            continue
        last = index
        if not boundary:
            if (item_two_row is not None and caption is None and block.parent_block_id != item_two_row
                    and block.kind in {'table_data_cell', 'table_header_cell'} and text):
                caption = text
            continue
        if item_two_row is not None and block.parent_block_id != item_two_row and caption is None:
            return set()  # the Item 2 row lists no caption before the next contents entry
        if (part_match := _PART_TEXT.match(text)):
            part, item_one = part_match[1].lower(), False
            continue
        item_match = _ITEM.match(text)
        number = item_match[1].lower() if item_match else None
        if part == 'i' and number == '1':
            item_one = True
        elif (part == 'i' and item_one and number == '2' and item_two_row is None
                and any(_MDNA_TITLE.search(cell.replace('’', "'")) for cell in rows.get(block.parent_block_id, ()))):
            item_two_row = block.parent_block_id
    if item_two_row is None or caption is None or last is None or first_body not in {'3', '4'}:
        return set()
    parent, region = None, set()
    for block in blocks[last + 1:]:
        text = ' '.join((block.content or '').split())
        path = tuple(block.heading_path)
        if _in_contents(block):
            return set()
        if parent is None:
            if block.kind != 'heading':
                return set()
            if not _folded(text).startswith(_folded(caption)):
                continue
            parent = path[:-1]
            if not parent:
                return set()  # a top-level opener has no parent to stay under
        if len(path) <= len(parent) or path[:len(parent)] != parent:
            return set()
        if (block.kind in {'heading', 'paragraph', 'table_data_cell', 'table_header_cell'}
                and (_FINANCIAL.fullmatch(text) or _name_prefixed_statement(text))
                or block.kind == 'heading' and len(text) <= 160 and _STATEMENT_NAME.search(text)):
            return region
        if (block.kind in {'heading', 'table_data_cell', 'table_header_cell'} and _BOUNDARY.match(text)
                or block.kind in {'heading', 'paragraph'} and _NOTE.fullmatch(text)):
            return set()
        region.add(block.block_id)
    return set()


_CLOSING_ITEM = re.compile(r'^items?\s+\d', re.I)


def _mdna_closes(block, text, path, start):
    """A v4 MD&A region ends here (fail closed: v3 grammar resumes)."""
    # Any block kind may close on a valid note title, so a cell such as "1. Overview" also closes: fail
    # closed, costing recall only.
    note = _NOTE.fullmatch(text) or _NUMBERED.fullmatch(text)
    named = block.kind in {'heading', 'paragraph'} and note
    return bool(
        path[:len(start)] != start
        or note and len(text.encode('utf-8')) <= 256 and not re.search(r'[.!?;]', note[2])
        or block.kind in {'heading', 'paragraph', 'table_data_cell', 'table_header_cell'} and _FINANCIAL.fullmatch(text)
        or block.kind == 'heading' and len(text) <= 160 and _STATEMENT_NAME.search(text)
        or named and (int(named[1]) == 1 or block.kind == 'heading' and _NOTE.fullmatch(text))
        or block.kind == 'paragraph' and len(text) <= 160 and (_CLOSING_ITEM.match(text) or _PART_TEXT.match(text)))


def mdna_text_blocks(source):
    """v4: blocks of a validated 10-K Item 7 or 10-Q Part I Item 2 MD&A region; fail closed.

    A region opens at a 10-K Item 7 boundary (heading or table cell) or at a 10-Q Part I
    Item 2 heading after a Part I Item 1 boundary, when its text or a cell of the same table
    row names Management's Discussion and Analysis. 10-Qs whose Items are table cells keep
    v3's in-body rule only. Item 7A and Items 3-4 never continue a region. It ends at the
    next boundary, when the heading path stops extending the opener's, at an exact statement
    or notes title, a short statement-naming heading, a valid note title, any note numbered 1
    or note heading, or a short paragraph printing an Item or Part label.
    """
    form = source.metadata.form.removesuffix('/A')
    if form not in {'10-K', '10-Q'}:
        return set()
    rows = {}
    for block in source.document.blocks:
        if block.kind in {'table_data_cell', 'table_header_cell'} and block.parent_block_id:
            rows.setdefault(block.parent_block_id, []).append(' '.join((block.content or '').split()))
    result = set()
    part, item_one, start = None, False, None
    for block in source.document.blocks:
        path = tuple(block.heading_path)
        text = ' '.join((block.content or '').split())
        if block.kind in {'heading', 'table_data_cell', 'table_header_cell'} and _BOUNDARY.match(text):
            start = None
            if (part_match := _PART_TEXT.match(text)):
                part, item_one = part_match[1].lower(), False
                continue
            item_match = _ITEM.match(text)
            number = item_match[1].lower() if item_match else None
            if form == '10-Q' and part == 'i' and number == '1':
                item_one = True
            opener = (form == '10-K' and number == '7') or (
                form == '10-Q' and part == 'i' and number == '2' and item_one and block.kind == 'heading')
            if opener and (_MDNA_TITLE.search(text.replace('’', "'")) or any(
                    _MDNA_TITLE.search(cell.replace('’', "'")) for cell in rows.get(block.parent_block_id, ()))):
                start = path
            continue
        if start is None:
            continue
        if _mdna_closes(block, text, path, start):
            start = None
            continue
        result.add(block.block_id)
    return result


def note_scoped_chunks(source, legacy_ids, *, admit_notes=True, policy=POLICY):
    """Classify whole retained body spans using bounded heading/paragraph titles.

    All peer titles, including unselected families, terminate the prior note.
    Number conflicts poison their enclosing marker group. An unresolvable or
    malformed marker can never carry a preceding admission forward.

    Since v7 (#1117): inside an open note a page running header (`_running_headers`) does not end it,
    and the note continues after the header only at the same depth under an unchanged heading or one
    of the header's own lines. Inside an open, valid, selected note, lettered subsections "(a) Title",
    "(b) Title", ... in strict order and prose footnotes "(N) <sentence>" are interior text, the latter
    unless the filing prints three "(N) Title" lines. Dotted abbreviations do not count as sentence
    punctuation in a title. An explicit "Note 1" whose only fault is its title text (sentence punctuation
    or the 256-byte bound) does not poison its
    group, and one outer group plus inner groups at one deeper depth whose resolved markers number
    exactly 1..N in document order is one valid sequence.

    v9 (#1215): a 10-Q Item 6 set by a contents-table boundary before any body boundary (a later running contents
    table counts as body) prohibits only blocks that are not admitted note text,
    so a contents-led layout's selected notes reach the pool; an Item 6 set by a body boundary prohibits everything.

    v11 (#1250): inside an open, valid, selected note, capital subsections "A) Title" or "(A) Title", "B) ...", ... in
    strict order from A are interior text too, and each restarts the lowercase run at "(a)", so a later "(c)" that
    v10 consumed after "(a) (b) A)" now ends the note (no retained filing prints that). An out-of-order capital keeps
    its v10 meaning (a Roman-like "C)" still ends the note). Prose footnotes "(i) <sentence>" to "(x) <sentence>"
    are interior text like "(N) <sentence>", under the same "(N) Title" guard, which deliberately counts only digit
    titles ("(i) Title" lines never open a note).
    """
    if source.metadata.form.removesuffix('/A') not in {'10-K', '10-Q'}:
        return tuple(c for c in source.chunks if c.chunk_id in legacy_ids)
    from stock_mates.research.report_section_map import section_map
    smap = section_map(source)
    # v13: a numbered Item heading's narrative extent replaces the inherited label the legacy selector excluded.
    legacy_ids = set(legacy_ids) | {c.chunk_id for c in source.chunks
                                    if (label := smap.chunk_override(c)) and label != ('ii', '6')}
    states, _legal, _debt = _note_states(source, admit_notes=admit_notes, policy=policy)
    untagged = (_untagged_narrative(source, smap) if source.metadata.form.removesuffix('/A') in {'10-Q', '10-K'}
                else None)
    result = []
    for chunk in source.chunks:
        if chunk.body_source_spans and (all(
                span.block_id in states and (states[span.block_id] is True or
                    states[span.block_id] is None and chunk.chunk_id in legacy_ids)
                for span in chunk.body_source_spans) or untagged is not None and untagged(chunk)):
            result.append(chunk)
    return tuple(result)


_MISSING = object()


def _untagged_narrative(source, smap):
    """v15 (#1543): a predicate for 10-Q chunks (v16, #1545: and 10-K chunks) whose every block is untagged narrative, or
    None when the filing has no tagged ranges (no text block), so the heading rules stand alone. A source without ranges
    refuses: never a silent fallback."""
    from stock_mates.research.report_planner_led import is_page_furniture
    ranges = getattr(source, 'xbrl_tagged_ranges', _MISSING)
    if ranges is _MISSING or ranges is None:
        raise ValueError('report_xbrl_ranges_missing')
    if not ranges:
        return None
    blocks = source.document.blocks
    position = {block.block_id: index for index, block in enumerate(blocks)}
    tagged = set()
    for start, end in ranges:
        tagged.update(range(start, end + 1))
    excluded = smap.navigation | _note_pass(source, admit_notes=True, default=False)[4] | {
        block.block_id for block in blocks
        if any(re.match(r'^\s*exhibits?\b', h, re.I) for h in block.heading_path)}

    def untagged(chunk):
        return (all(span.block_id in position and position[span.block_id] not in tagged
                    and span.block_id not in excluded for span in chunk.body_source_spans)
                and not is_page_furniture(chunk) and len(chunk.body.split()) >= 8)
    return untagged


def legal_note_chunk_ids(source, *, policy=POLICY):
    """report-pool-priority.v7 (#1215): chunks wholly inside admitted legal or contingencies notes (`_legal_family`)."""
    if source.metadata.form.removesuffix('/A') not in {'10-K', '10-Q'}:
        return set()
    _states, legal, _debt = _note_states(source, admit_notes=True, policy=policy)
    return {c.chunk_id for c in source.chunks
            if c.body_source_spans and all(span.block_id in legal for span in c.body_source_spans)}


def debt_note_chunk_ids(source, *, policy=POLICY):
    """report-pool-priority.v12 (#1243): chunks wholly inside admitted debt-family notes (`_debt_family`)."""
    if source.metadata.form.removesuffix('/A') not in {'10-K', '10-Q'}:
        return set()
    _states, _legal, debt = _note_states(source, admit_notes=True, policy=policy)
    return {c.chunk_id for c in source.chunks
            if c.body_source_spans and all(span.block_id in debt for span in c.body_source_spans)}


def _note_states(source, *, admit_notes, policy):
    """{block_id: True/False/None} note states, and the admitted blocks whose note has a legal-family title, then a
    debt-family title.

    v13 (#1252): both passes read the section map (`report_section_map.section_map`).

    v12 (#1262): the union of two passes over the same grammar. The v11 pass admits selected-family notes; the default
    pass also admits valid notes passing the default checks. A block is True when either pass admits it, otherwise it
    keeps its v11 state, so no v11-eligible block is lost. The legal and debt sets are the v11 pass's.
    """
    return _note_states_and_markers(source, admit_notes=admit_notes, policy=policy)[:3]


def _note_states_and_markers(source, *, admit_notes, policy):
    """`_note_states` plus {marker block id: (number, title) or None} for every note marker (both passes share them)."""
    if policy != POLICY:
        raise ValueError('report_scope_policy_invalid')
    states, legal, debt, markers, _prohibited = _note_pass(source, admit_notes=admit_notes, default=False)
    extra = _note_pass(source, admit_notes=admit_notes, default=True)[0]
    return {k: True if extra.get(k) is True else v for k, v in states.items()}, legal, debt, markers


def admitted_notes(source, *, policy=POLICY):
    """report-filing-inventory (#1259): the admitted notes in document order, as dicts of the marker block id,
    number, title and block ids. A note owns the admitted blocks from its marker up to the next marker of any kind, so
    every admitted block belongs to exactly one note."""
    if source.metadata.form.removesuffix('/A') not in {'10-K', '10-Q'}:
        return []
    states, _legal, _debt, markers = _note_states_and_markers(source, admit_notes=True, policy=policy)
    notes, current = [], None
    for block in source.document.blocks:
        if block.block_id in markers:
            title = markers[block.block_id]
            current = None
            if states.get(block.block_id) is True and title is not None:
                current = {'marker': block.block_id, 'number': title[0], 'title': title[1], 'block_ids': []}
                notes.append(current)
        if current is not None and states.get(block.block_id) is True:
            current['block_ids'].append(block.block_id)
    return notes


_PASSES: dict = {}


def _note_pass(source, *, admit_notes, default):
    """`_compute_note_pass`, computed once per immutable document object, form and mode (#844: a report reruns it for
    the same filing in retrieval, the pool and receipt verification). It reads only the document and the form. A
    document is cached only when it hashes: a frozen model hashes its fields, so a list or dict anywhere inside (for
    example a `model_copy(update=...)` copy) makes it unhashable and it is computed every time. The cache holds the
    document, so an id is never reused (the `section_map` pattern); callers get fresh copies."""
    document = source.document
    key = (id(document), source.metadata.form, admit_notes, default)
    entry = _PASSES.get(key)
    if entry is None or entry[0] is not document:
        result = _compute_note_pass(source, admit_notes=admit_notes, default=default)
        try:
            hash(document)  # once, before caching: an object that hashes holds no list or dict, so it cannot change
        except TypeError:
            return result
        entry = (document, result)
        if len(_PASSES) >= 128:  # the two modes reports use, for 64 documents
            _PASSES.clear()
        _PASSES[key] = entry
    states, legal, debt, markers, prohibited = entry[1]
    return dict(states), set(legal), set(debt), dict(markers), set(prohibited)


def _compute_note_pass(source, *, admit_notes, default):
    """One pass of the note grammar; `default` (v12) also selects valid notes passing the default checks. Also returns
    {marker block id: (number, title) or None} for every marker (#1259), and (v15) the blocks a body-set Item prohibits
    (a 10-Q's body Item 6, a 10-K's Item 15)."""
    from stock_mates.research.report_section_map import section_map
    blocks = source.document.blocks
    smap = section_map(source)  # v13
    texts = [' '.join((block.content or '').split()) for block in blocks]
    header_end = _running_headers(blocks, texts)
    footnotes = not _paren_numbered_titles(blocks, texts)

    def rebases(region, path, end):
        # After a header the note continues at its own depth, under an unchanged heading or one of the header's lines.
        if len(path) < len(region) or path[:len(region) - 1] != region[:-1]:
            return False
        return path[len(region) - 1] == region[-1] or ' '.join(path[len(region) - 1].split()) in {
            texts[k] for k in range(end + 1) if header_end.get(k) == end}

    markers = {}
    titles = {}               # #1259: (number, title) of every resolved marker
    default_markers = set()  # v12: notes selected only by the default checks
    sequence = []            # v12: (block_id, number, valid, v14 title_fault) of every resolved marker in document order
    legal_markers = set()
    debt_markers = set()
    groups = {}
    seeded_regions = set()
    for block, text in zip(blocks, texts):
        if block.kind not in {'heading', 'paragraph'}:
            continue
        match = _NOTE.fullmatch(text)
        parent = tuple(block.heading_path[:-1] if block.kind == 'heading' else block.heading_path)
        if (parent and match and _family(match[2]) and len(text.encode('utf-8')) <= 256
                and not any('table of contents' in h.lower() for h in block.heading_path)):
            seeded_regions.add(parent)
    regions = quarterly_mdna_regions(source)
    mdna_blocks = mdna_text_blocks(source)
    contents_blocks = contents_led_mdna_blocks(source)
    financial_parent = None
    financial_titles = set()
    notes_parent = None
    financial_blocks = set()
    prohibited_blocks = set()
    item = None
    contents_item = False  # v9: the current Item was set by a contents-table boundary before the body began
    body_started = False    # v9: a boundary outside the contents table has been seen
    deferred = set()        # v9: blocks under a contents-set 10-Q Item 6
    item_heading = None
    note_parent = None
    open_note = None  # v7: (selected and valid, next expected subsection letter, v11: next expected capital)
    header = None     # v7: last index of the header run being passed
    order = []        # v7: (group parent, number) of resolved markers in document order
    for index, block in enumerate(blocks):
        path = tuple(block.heading_path)
        text = texts[index]
        boundary = block.kind in {'heading', 'table_data_cell', 'table_header_cell'} and _BOUNDARY.match(text)
        navigation = _in_contents(block) or block.block_id in smap.navigation  # v13
        if boundary:
            if not navigation:
                body_started = True
            if text.lower() == 'signatures':
                item_heading = None
            else:
                item_match = _ITEM.match(text)
                item = item_match[1].lower() if item_match else None
                item_heading = text if item_match else None
                contents_item = navigation and not body_started
        # v13: a block the section map labels takes that Item; unmapped blocks keep the boundary-set Item (and v9 deferral).
        # A body-set (not contents-set) Item 6 keeps prohibiting whatever the map says.
        body_exhibits = item == '6' and not contents_item
        block_item, block_contents = ((smap.labels[block.block_id][1], False)
                                      if block.block_id in smap.labels and not body_exhibits else (item, contents_item))
        boundary = boundary or block.block_id in smap.openers
        if source.metadata.form.removesuffix('/A') == '10-K' and block_item == '15':
            prohibited_blocks.add(block.block_id)
        elif (source.metadata.form.removesuffix('/A') == '10-Q' and block_item == '6'
                and block.block_id not in contents_blocks):
            (deferred if block_contents else prohibited_blocks).add(block.block_id)
        in_header = (index in header_end and note_parent is not None
                     and path[:len(note_parent) - 1] == note_parent[:-1])
        if in_header:
            header = header_end[index]
        elif header is not None and index > header:
            if note_parent is not None and rebases(note_parent, path, header):
                note_parent = path[:len(note_parent)]
            header = None
        if not in_header and note_parent is not None and (path[:len(note_parent)] != note_parent or boundary):
            note_parent = None
            open_note = None
        if financial_parent is not None and (path[:len(financial_parent)] != financial_parent
                or boundary):
            financial_parent = None
        if notes_parent is not None and (path[:len(notes_parent)] != notes_parent or boundary):
            notes_parent = None
        if (block.block_id in regions or block.block_id in mdna_blocks or block.block_id in contents_blocks
                or smap.narrative(block.block_id)):
            # v3: in-body MD&A is ordinary text: never financial, never a note marker (v4: any validated MD&A; v13: any
            # block the section map labels outside statements and exhibits).
            continue
        if block.kind in {'heading', 'paragraph', 'table_data_cell', 'table_header_cell'} and _FINANCIAL.fullmatch(text):
            financial_parent = path
            financial_titles.add(block.block_id)
            if text.lower().startswith('notes to '):
                notes_parent = (path[:-1] or path) if block.kind == 'heading' else path
        # Flattened layouts can emit numbered notes as peers of their container.
        # This context recognizes markers; it does not admit the parent region.
        notes_context = notes_parent is not None and path[:len(notes_parent)] == notes_parent
        seeded_context = any(path[:len(parent)] == parent for parent in seeded_regions)
        # Flattened signatures may retain an auditor ancestor. Ignore only the
        # inherited path above that boundary, preserving later financial titles.
        financial_path = path[1 + max((i for i, h in enumerate(path)
            if h.strip().lower() == 'signatures'), default=-1):]
        financial = (bool(item_heading and _FINANCIAL.fullmatch(item_heading))
                     or financial_parent is not None and path[:len(financial_parent)] == financial_parent
                     or notes_context or any(_FINANCIAL.fullmatch(h) for h in financial_path)
                     # v13: a block the section map labels Part I Item 1 (the statements) is financial, as under an
                     # "Item 1. Financial Statements" heading.
                     or smap.labels.get(block.block_id) == ('i', '1') and block.block_id not in smap.openers)
        if financial:
            financial_blocks.add(block.block_id)
        if block.kind not in {'heading', 'paragraph'} or in_header:
            continue
        if any('table of contents' in h.lower() for h in block.heading_path):
            continue
        if open_note is not None and open_note[0] and note_parent is not None:
            short = len(text.encode('utf-8')) <= 120
            lettered = _LETTERED.match(text) if short else None
            if lettered and lettered[1] == open_note[1]:
                open_note = (True, chr(ord(lettered[1]) + 1), open_note[2])
                continue
            capital = _CAPITAL.match(text) if short else None
            if capital and capital[1] == open_note[2]:
                # v11: each capital subsection restarts its own lowercase run.
                open_note = (True, 'a', chr(ord(capital[1]) + 1))
                continue
            if footnotes and _prose_footnote(text):
                continue
        match = _NOTE.fullmatch(text)
        # Normalize rejection/reference recognition only. Compatibility glyphs,
        # separators and wrappers never acquire positive admission this way.
        boundary_text = unicodedata.normalize('NFKC', text).translate(_DASHES).lstrip('()[]{} ')
        reference = _NOTE.fullmatch(boundary_text)
        predicate = _PREDICATE.search(reference[2]) if reference else None
        # Explicit sentence references outside a note/statement region retain
        # ordinary legacy scope. They cannot establish or extend note admission.
        if (block.kind == 'paragraph' and not financial and note_parent is None
                and (_NOTE_REFERENCE.match(boundary_text) or predicate and
                     _family(reference[2][:predicate.start()].strip()))):
            continue
        explicit = match is not None
        if match is None and (financial or seeded_context or note_parent is not None):
            match = _NUMBERED.fullmatch(text)
        numbered_boundary = _NUMBERED_LIKE.match(boundary_text) or _ROMAN_LIKE.match(boundary_text)
        qualified_note = _QUALIFIED_NOTE.match(boundary_text)
        v1_marker = (_NOTE_LIKE.match(boundary_text) or _SPELLED_NOTE.match(boundary_text) or qualified_note
            or numbered_boundary and (financial or seeded_context or note_parent is not None))
        # v2 reclassifies only blocks v1 skips. Undashed text keeps
        # LINE-OF-CREDIT a word.
        labeled_note = (match is None and not v1_marker
            and (financial or seeded_context or note_parent is not None)
            and _LABELED_QUALIFIED.match(unicodedata.normalize('NFKC', text).lstrip('()[]{} ')))
        if match is None and not (v1_marker or labeled_note):
            continue
        parent = (tuple(block.heading_path[:-1]) if block.kind == 'heading'
                  else tuple(block.heading_path))
        region = path if block.kind == 'heading' else parent
        open_note = None
        if labeled_note:
            # A v2 label closes the whole open note but never opens note
            # context: a shorter region would release v1-excluded siblings, and
            # new context would let later bare numbered titles admit.
            markers[block.block_id] = (parent, region if note_parent is None else note_parent, False)
            continue
        if match is None and (numbered_boundary or qualified_note or boundary_text != text):
            # Unresolved numbering ends admission, but supplies no peer number
            # with which to invalidate a later independently validated note.
            note_parent = region
            markers[block.block_id] = (parent, region, False)
            continue
        title = _ABBREVIATION.sub('', match[2]) if match is not None else ''
        valid = (match is not None and len(text.encode('utf-8')) <= 256
                 and not re.search(r'[.!?;]', title) and bool(parent))
        selected_family = bool(match and _family(match[2]))
        number = int(match[1]) if match is not None else 0
        group = groups.setdefault(parent, {'last': 0, 'invalid': False})
        # v7: an explicit "Note 1" opening its group, faulty only in its title text, is an unselected note.
        # v14 (#1464): an explicit marker next in its group's sequence whose only fault is its title text is an
        # unselected note and does not poison the group (v7 and v8 exempted only an untitled "Note 1" opening it).
        title_fault = not valid and explicit and number == group['last'] + 1 and bool(parent)
        if not title_fault and (not valid or number <= group['last']):
            group['invalid'] = True
        group['last'] = number
        order.append((parent, number))
        sequence.append((block.block_id, number, valid, title_fault))
        note_parent = region
        # v12: explicit markers anywhere, bare ones only under a notes title or in a seeded region.
        candidate = bool(default and valid and (explicit or notes_context or seeded_context)
                         and _default_title(title))
        if candidate and not selected_family:
            default_markers.add(block.block_id)
        markers[block.block_id] = (parent, region, valid and (selected_family or candidate))
        if match is not None:
            titles[block.block_id] = (number, ' '.join(match[2].split()))
        if valid and _legal_family(match[2]):
            legal_markers.add(block.block_id)
        if valid and _debt_family(match[2]):
            debt_markers.add(block.block_id)
        open_note = (valid and (selected_family or candidate), 'a', 'A')
    # Nested marker groups conflict with their containing heading-derived note.
    parents = tuple(groups)
    nested = [(parent, other) for parent in parents for other in parents
              if parent != other and len(parent) < len(other) and other[:len(parent)] == parent]
    relieved = set()
    # One outer group and inner groups at a single deeper depth, numbered exactly 1..N in document order.
    for root in {a for a, _ in nested if not any(b == a for _, b in nested)}:
        component = {root} | {b for a, b in nested if a == root}
        numbers = [number for parent, number in order if parent in component]
        if (len({len(g) for g in component}) == 2 and not any(groups[g]['invalid'] for g in component)
                and numbers == list(range(1, len(numbers) + 1))):
            relieved |= component
    for parent, other in nested:
        if not (parent in relieved and other in relieved):
            groups[parent]['invalid'] = groups[other]['invalid'] = True
    # v12: a default note outside a qualifying run is not selected.
    in_run = _default_runs(sequence)
    for block_id in default_markers - in_run:
        markers[block_id] = (*markers[block_id][:2], False)

    states = {}
    legal = set()
    debt = set()
    active = None
    active_legal = active_debt = False
    header = None
    for index, block in enumerate(blocks):
        path = tuple(block.heading_path)
        # The header run is tracked as in the marker loop, so both loops leave a run at the same block.
        in_header = (active is not None and index in header_end
                     and path[:len(active[1]) - 1] == active[1][:-1])
        if in_header:
            header = header_end[index]
        elif header is not None and index > header:
            if active is not None and rebases(active[1], path, header):
                active = (active[0], path[:len(active[1])], active[2])
            header = None
        if active is not None and not in_header:
            region = active[1]
            if (path[:len(region)] != region or (block.kind in {'heading', 'table_data_cell', 'table_header_cell'}
                    and _BOUNDARY.match(block.content or ''))
                    or block.block_id in financial_titles or block.block_id in smap.openers):
                active = None
        if block.block_id in markers:
            active = markers[block.block_id]
            active_legal = block.block_id in legal_markers
            active_debt = block.block_id in debt_markers
        controlled = block.block_id in financial_blocks
        prohibited = block.block_id in prohibited_blocks or any(re.match(r'^\s*exhibits?\b', h, re.I)
                         or 'table of contents' in h.lower() for h in path)
        # None means ordinary non-note behavior, not permission to admit a span.
        state = None
        if controlled or active is not None:
            state = bool(admit_notes and active and active[2] and not groups[active[0]]['invalid'])
        if prohibited or (block.block_id in deferred and state is not True):
            state = False
        states[block.block_id] = state
        if state is True and active is not None and active_legal:
            legal.add(block.block_id)
        if state is True and active is not None and active_debt:
            debt.add(block.block_id)
    return states, legal, debt, {k: titles.get(k) for k in markers}, prohibited_blocks
