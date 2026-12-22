from __future__ import annotations

import re
import unicodedata

from stock_mates.retrieval.document_retrieval import normalize_document_query


QUERY_PLAN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "company",
        "companies",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "their",
        "them",
        "these",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
    }
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")

# Bounded domain hints for common research intents. These never change subject,
# sources, policy, or budgets; they only suggest additional lexical variants.
_INTENT_HINTS: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = (
    (frozenset({"risk", "risks"}), ("risk factors", "risk")),
    (frozenset({"business", "model", "segment", "segments"}), ("business", "operations")),
    (frozenset({"change", "changes", "material"}), ("material change", "results operations")),
    (frozenset({"event", "events", "recent"}), ("current report", "material event")),
    (frozenset({"revenue", "sales", "earnings", "income"}), ("results operations", "revenue")),
)


def normalized_query_tokens(text: str) -> tuple[str, ...]:
    """Return deterministic normalized tokens for retrieval matching."""

    normalized = unicodedata.normalize("NFC", text).casefold()
    return tuple(_TOKEN_RE.findall(normalized))


def substantive_query_terms(question: str, *, symbol: str) -> tuple[str, ...]:
    """Return first-seen substantive terms using the product query rules."""

    symbol_term = symbol.strip().casefold()
    tokens = [
        token
        for token in normalized_query_tokens(question)
        if len(token) >= 3
        and token not in QUERY_PLAN_STOPWORDS
        and token != symbol_term
    ]
    return tuple(dict.fromkeys(tokens))


def ranked_query_terms(question: str, *, symbol: str) -> tuple[str, ...]:
    """Question retrieval's lexical terms (#1501): every substantive term in question order, ranked by BM25 with any
    term matching, so no filler word can crowd out a real one. Cut only at the query contract's limits."""

    kept: tuple[str, ...] = ()
    for term in substantive_query_terms(question, symbol=symbol):
        trial = (*kept, term)
        try:
            normalize_document_query(" ".join(trial))  # refuses more than 16 terms or 256 bytes
        except ValueError:
            break
        kept = trial
    return kept


def build_query_variants(question: str, *, symbol: str) -> tuple[str, ...]:
    """Build bounded lexical query variants from a natural-language question.

    Subject, sources, time, policy, and budgets remain outside this planner.
    """

    normalized = unicodedata.normalize("NFC", question).casefold()
    ordered = list(substantive_query_terms(question, symbol=symbol))

    variants: list[str] = []
    token_set = set(ordered)
    if token_set & {"risk", "risks"}:
        _append_variant(variants, "risk factors")
        _append_variant(variants, "risk")
    if ordered:
        primary = " ".join(ordered[:4])
        _append_variant(variants, primary)
        if len(ordered) >= 2:
            _append_variant(variants, " ".join(ordered[:2]))
        _append_variant(variants, ordered[0])

    for triggers, hints in _INTENT_HINTS:
        if token_set & triggers:
            for hint in hints:
                _append_variant(variants, hint)

    if not variants:
        # Last resort: keep a single safe term from the raw question if any.
        raw_terms = normalize_document_query(
            " ".join(_TOKEN_RE.findall(normalized))[:200] or "risk"
        )[1]
        if raw_terms:
            _append_variant(variants, raw_terms[0])
        else:
            _append_variant(variants, "risk")

    return tuple(variants[:8])


def _append_variant(variants: list[str], text: str) -> None:
    try:
        canonical, _terms = normalize_document_query(text)
    except ValueError:
        return
    if canonical and canonical not in variants:
        variants.append(canonical)
