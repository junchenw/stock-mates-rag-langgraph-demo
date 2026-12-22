from __future__ import annotations

import re


_TOKEN_PREFIX = "research-report.v1:"
_TOKEN_PATTERN = re.compile(r"^research-report\.v1:[0-9a-f]{64}$")


def build_report_review_token(report_ref: str) -> str:
    """The review identity of a Generate Report receipt is its content-addressed conversation id."""
    return _TOKEN_PREFIX + report_ref


def is_supported_report_review_token(value: str) -> bool:
    return _TOKEN_PATTERN.fullmatch(value) is not None
