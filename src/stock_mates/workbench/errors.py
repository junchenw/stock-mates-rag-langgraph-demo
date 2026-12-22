"""Workbench error types; fastapi-free so a CLI-only install can import them (#1365)."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from stock_mates.research.diagnostics import research_diagnostic_reasons


class ErrorBody(BaseModel):
    """Plain copy for a code (#1401), from ``cli/messages.py``; tokens only for a run, never money."""
    model_config = ConfigDict(extra="forbid")

    code: str
    what_happened: str
    what_to_do: str
    tokens_used: int | None


class ErrorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    error: ErrorBody


def error_payload(code: str) -> dict[str, object]:
    from stock_mates.workbench.cli.messages import browser_error
    return ErrorEnvelope(error=ErrorBody(**browser_error(code))).model_dump()


class WorkbenchError(Exception):
    def __init__(
        self, *, status_code: int, code: str, message: str,
        diagnostic_reasons: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)  # developer text; clients get the code's copy (#1401)
        self.diagnostic_reasons = research_diagnostic_reasons(diagnostic_reasons)
        self.status_code = status_code
        self.code = code
        self.message = message
