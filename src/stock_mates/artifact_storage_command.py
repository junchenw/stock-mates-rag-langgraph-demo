"""Storage status and combined preview-first cleanup for the external artifact root (#1059).

    python -m stock_mates.artifact_storage_command status [--v3-parent <rel>] [--dense-parent <rel>]
    python -m stock_mates.artifact_storage_command cleanup [--v3-parent <rel>] [--dense-parent <rel>]
    python -m stock_mates.artifact_storage_command cleanup ... --remove --expected-plan-digest <digest>

Parents are relative to STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT. Output names no
absolute paths.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from stock_mates.config import load_settings
from stock_mates.sec_lexical_v3_retention import RetentionError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m stock_mates.artifact_storage_command")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("status", "Report bytes per artifact type against the budget"),
                       ("cleanup", "Preview (default) or remove the exact previewed set")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--v3-parent", help="External-root-relative V3 build parent")
        command.add_argument("--dense-parent", help="External-root-relative dense index parent")
        if name == "cleanup":
            command.add_argument("--remove", action="store_true")
            command.add_argument("--expected-plan-digest", help="plan_digest from the approved preview")
    return parser


def main(argv: list[str] | None = None) -> int:
    from stock_mates import artifact_storage
    from stock_mates.dense_index_command import artifact_repository_root

    args = build_parser().parse_args(argv)
    settings = load_settings()
    try:
        # The primary checkout is excluded too when this runs in a worktree.
        boundary = artifact_repository_root(Path(__file__).resolve().parents[2])
    except (OSError, ValueError, subprocess.CalledProcessError):
        _print({"status": "error", "code": "storage_location_invalid",
                "message": "The repository boundary is unavailable."})
        return 1
    locations = {"repository_root": boundary, "v3_parent": args.v3_parent,
                 "dense_parent": args.dense_parent}
    try:
        if args.command == "status":
            result = artifact_storage.storage_status(
                settings, now=datetime.now(timezone.utc), **locations)
        elif not args.remove:
            result = artifact_storage.preview_storage_cleanup(settings, **locations)
        elif args.expected_plan_digest is None:
            raise RetentionError(
                "retention_plan_digest_required", "Removal needs the plan digest of an approved preview.")
        else:
            result = artifact_storage.apply_storage_cleanup(
                settings, expected_plan_digest=args.expected_plan_digest, **locations)
    except RetentionError as error:
        _print({"status": "error", "code": error.code, "message": str(error)})
        return 1
    except OSError:
        # Never forward filesystem errors, which can name local paths.
        _print({"status": "error", "code": "storage_operation_failed",
                "message": "A storage operation failed; nothing further was removed."})
        return 1
    _print(result)
    return 0


def _print(value: dict[str, object]) -> None:
    print(json.dumps(value, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    raise SystemExit(main())
