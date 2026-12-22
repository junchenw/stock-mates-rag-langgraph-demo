from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from stock_mates.llm import LLMClient


SessionFactory = Callable[[], Session]
Clock = Callable[[], datetime]


@dataclass(frozen=True)
class WorkbenchDependencies:
    session_factory: SessionFactory
    engine: Engine | None
    clock: Clock = datetime.utcnow
    answer_llm_client: LLMClient | None = None
    # Internal diagnostic composition only; request bodies cannot supply hooks.
    planner_led_runner: object | None = None
    planner_receipt_reader: object | None = None
    replay_saved_receipts: bool = False
    # Where #1013 publishes per-company preparation selections; None leaves the state unreported.
    external_artifacts_root: Path | None = None
    # The receipt directory whose operational-state guard this backend holds (#1027).
    operational_guard: Path | None = None
    # Read-only SEC ticker check for the company page (#1350); None in replay, reader-only and diagnostic profiles.
    ticker_check: object | None = None

    def shutdown(self) -> None:
        if self.engine is not None:
            self.engine.dispose()
        if self.operational_guard is not None:
            from stock_mates.research.report_admission import release_operational_guard
            release_operational_guard(self.operational_guard)
