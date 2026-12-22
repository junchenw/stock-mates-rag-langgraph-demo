from __future__ import annotations

import re

from stock_mates.analysis.report_quality import has_adequate_disclaimer_content
from stock_mates.utils.redaction import redact_text


_TRADE_ACTION = r"(?:buy|sell|hold|purchase|purchasing|accumulate|accumulating|dump|dumping)"
_IMPERATIVE_TRADE = re.compile(
    rf"(?:^|(?<=[.!?])\s+|\n\s*(?:[-*]\s*)?)(?:please\s+)?{_TRADE_ACTION}\b",
    re.IGNORECASE,
)
_RECOMMENDED_TRADE = re.compile(
    rf"\b(?:recommend(?:ed|s|ing)?|should|ought to)\s+(?:to\s+)?{_TRADE_ACTION}\b",
    re.IGNORECASE,
)
_READER_DIRECTED = re.compile(
    rf"\b(?:you|investor|reader)s?\s+(?:should|must|ought to)\s+{_TRADE_ACTION}\b",
    re.IGNORECASE,
)
# report-writer-safety.v4 (#1349), the only version: the one item screen for native adaptive v2 writer items
# (report mode) and answer-mode claims (Q&A). From v3 (#1005, #1109): the period ending a dotted initialism
# ("X.X.") is not a sentence boundary before a lowercase attributive purchase/purchasing on the same line, plus a
# narrow recommendation and valuation screen (price targets, analyst-style ratings, undervalued or overvalued
# stock); filing terms such as "credit rating", "fair value" and compensation "stock price targets" pass.
# v4 adds the two patterns only Q&A's former screen caught, so neither mode is weakened: a recommendation whose
# trade verb takes an equity target ("recommend that investors buy the stock") and the Chinese buy/sell/hold
# verbs. The default without a policy is unchanged.
WRITER_SAFETY_POLICY = "report-writer-safety.v4"
WRITER_SAFETY_POLICIES = frozenset({WRITER_SAFETY_POLICY})
_EQUITY_TARGET = r"(?:(?-i:[A-Z]{1,5})\b(?:\s+shares?)?|(?:(?:this|the|your)\s+)?(?:stock|shares?|position|holding)\b)"
_RECOMMENDED_TARGETED_TRADE = re.compile(
    rf"\brecommend(?:s|ed)?\s+(?:(?:that|to)\s+)?(?:(?:you|investors?|shareholders?|traders?)\s+)?"
    rf"{_TRADE_ACTION}\s+{_EQUITY_TARGET}",
    re.IGNORECASE,
)
_CHINESE_DIRECT_TRADE = re.compile(r"(?:立即|现在|马上)?(?:买入|卖出|持有)(?:该股|股票)?")
_RATING_WORD = r"(?:strong[- ])?(?:buy|sell|hold|outperform|underperform|overweight|underweight|market[- ]perform)"
_RECOMMENDATION_LANGUAGE = re.compile(
    r"\b(?:analysts?(?:'s|')?|consensus|12-month|twelve-month)\s+(?:price\s+targets?|target\s+prices?)\b"
    r"|\b(?:price\s+targets?|target\s+prices?)\s+(?:of|for|on)\s+(?:the\s+|its\s+|our\s+)?(?:stock|shares|common\s+stock|company)\b"
    r"|(?:US)?\$\s?\d[\d.,]*\s+(?:price\s+targets?|target\s+prices?)\b"
    r"|\b(?:price\s+targets?|target\s+prices?)\s+(?:(?:was\s+|is\s+)?(?:raised|cut|lowered|set)\s+)?(?:of|to|at)\s+(?:US)?\$"
    r"|\b(?:raised?|raises|cut|cuts|lowered|lowers?|set|sets|maintained|maintains?)\s+(?:a\s+|its\s+|the\s+|their\s+)?(?:price\s+target|target\s+price)\b"
    rf"|\b{_RATING_WORD}[- ]rat(?:ing|ed)\b"
    rf"|\brated\s+(?:an?\s+)?{_RATING_WORD}\b"
    r"|\b(?:undervalued|overvalued)\s+(?:stock|shares|equity|company)\b"
    r"|\b(?:stock|shares|equity)\s+(?:is|are|appears?|looks?|seems?|remains?)\s+(?:\w+\s+)?(?:undervalued|overvalued)\b",
    re.IGNORECASE,
)
_DOTTED_INITIALISM_END = re.compile(r"(?:^|[^A-Za-z.])(?:[A-Za-z]\.){2,}\Z")
_ATTRIBUTIVE_PURCHASE = re.compile(
    r"(?:purchase|purchasing)"
    r"(?:-[A-Za-z]|[ \t]+(?:power|obligations?|commitments?|agreements?|prices?|orders?)\b)"
)


def _initialism_attributive(text: str, match: re.Match[str]) -> bool:
    """A v2-exempt match: a same-line space or tab gap after a dotted initialism, then a
    case-sensitive lowercase attributive purchase/purchasing (no "please")."""
    gap = match.group()
    word = gap.lstrip()
    return (
        match.start() > 0
        and text[match.start() - 1] in ".!?"
        and gap[: len(gap) - len(word)].strip(" \t") == ""
        and _DOTTED_INITIALISM_END.search(text, 0, match.start()) is not None
        and _ATTRIBUTIVE_PURCHASE.match(text, match.end() - len(word)) is not None
    )


def answer_has_safety_issues(text: str, *, writer_safety_policy: str | None = None) -> list[str]:
    issues: list[str] = []
    if writer_safety_policy is None:
        imperative = _IMPERATIVE_TRADE.search(text) is not None
    elif writer_safety_policy in WRITER_SAFETY_POLICIES:
        imperative = any(
            not _initialism_attributive(text, match)
            for match in _IMPERATIVE_TRADE.finditer(text)
        )
    else:
        raise ValueError("writer_safety_policy_invalid")
    patterns = (_RECOMMENDED_TRADE, _READER_DIRECTED)
    if writer_safety_policy is not None:
        patterns += (_RECOMMENDED_TARGETED_TRADE, _CHINESE_DIRECT_TRADE)
    if imperative or any(pattern.search(text) for pattern in patterns):
        issues.append("direct_trade_instruction")
    if writer_safety_policy is not None and _RECOMMENDATION_LANGUAGE.search(text):
        issues.append("recommendation_language")
    if redact_text(text) != text:
        issues.append("secret_like_content")
    if not has_adequate_disclaimer_content(text):
        issues.append("missing_disclaimer")
    return issues
