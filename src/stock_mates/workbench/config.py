from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WorkbenchConfig:
    static_dir: Path
    development: bool = False
    development_origins: tuple[str, ...] = (
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )

    @classmethod
    def default(cls) -> "WorkbenchConfig":
        return cls(static_dir=Path(__file__).with_name("static"))
