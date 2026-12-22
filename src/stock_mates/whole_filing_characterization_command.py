from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Sequence

from stock_mates.research.whole_filing_characterization import (
    characterize_whole_filing_workloads,
    load_whole_filing_workloads_from_database,
)


_SAFE_ERROR_RE = re.compile(r"whole_filing_[a-z0-9_]+")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Characterize complete 10-K/10-Q filing workloads read-only."
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    characterize = subcommands.add_parser("characterize")
    characterize.add_argument("--database", type=Path, required=True)
    characterize.add_argument("--expected-database-sha256", required=True)
    characterize.add_argument("--expected-build-id", required=True)
    characterize.add_argument("--expected-build-digest", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        database = _external_database_path(arguments.database)
        workloads = load_whole_filing_workloads_from_database(
            database_path=database,
            expected_database_sha256=arguments.expected_database_sha256,
            expected_build_id=arguments.expected_build_id,
            expected_build_digest=arguments.expected_build_digest,
        )
        result = characterize_whole_filing_workloads(
            database_sha256=arguments.expected_database_sha256,
            build_id=arguments.expected_build_id,
            build_digest=arguments.expected_build_digest,
            workloads=workloads,
        )
    except (ValueError, OSError) as error:
        code = str(error)
        if not _SAFE_ERROR_RE.fullmatch(code):
            code = "whole_filing_characterization_failed"
        print(
            json.dumps({"code": code}, separators=(",", ":")),
            file=sys.stderr,
        )
        return 2
    print(
        json.dumps(
            result.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    )
    return 0


def _external_database_path(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("whole_filing_database_path_invalid")
    resolved = path.resolve(strict=False)
    repository = Path(__file__).resolve().parents[2]
    if resolved == repository or resolved.is_relative_to(repository):
        raise ValueError("whole_filing_database_path_invalid")
    return resolved


if __name__ == "__main__":
    raise SystemExit(main())
