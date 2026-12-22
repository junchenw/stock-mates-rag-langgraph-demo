from __future__ import annotations


CANONICAL_ENGLISH_DISCLAIMER = (
    "This report is informational research only, is not financial advice, "
    "and is not an instruction to trade."
)
_ENGLISH_DISCLAIMER_PHRASES: tuple[str, ...] = (
    "informational",
    "not financial advice",
    "not an instruction to trade",
)
_CHINESE_DISCLAIMER_PHRASES: tuple[str, ...] = ("仅供参考", "不构成投资建议", "不构成交易指示")


def has_adequate_disclaimer_content(content: str) -> bool:
    english = all(phrase in content.lower() for phrase in _ENGLISH_DISCLAIMER_PHRASES)
    chinese = all(phrase in content for phrase in _CHINESE_DISCLAIMER_PHRASES)
    return english or chinese
