"""Zero-network create-only / verify operator for application V3 databases."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from stock_mates.config import load_settings
from stock_mates.sec_lexical_v3_materialization import (
    ApplicationV3MaterializationError,
    materialize_application_v3,
    verify_application_v3,
)
from stock_mates.sec_lexical_v3_retention import (
    RetentionError,
    apply_retention,
    plan_retention,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Create-only application V3 materialization from a verified GR-01A "
            "admission, or verify an existing create-only destination."
        )
    )
    commands = parser.add_subparsers(dest="command", required=True)
    materialize = commands.add_parser("materialize")
    materialize.add_argument("--corpus-root", type=Path, required=True)
    materialize.add_argument("--plan", required=True, help="Corpus-root-relative plan path")
    materialize.add_argument("--expected-plan-digest", required=True)
    materialize.add_argument("--expected-admission-manifest-digest", required=True)
    materialize.add_argument(
        "--destination-parent",
        type=Path,
        required=True,
        help="Existing directory outside the repository; a new digest-named child is created",
    )
    materialize.add_argument(
        "--forms",
        default="10-K,10-Q,8-K,8-K/A",
        help="Comma-separated admitted form subset",
    )
    materialize.add_argument("--reuse-from", type=Path, help="Verified prior build directory")
    materialize.add_argument("--expected-reuse-receipt-digest")
    materialize.add_argument(
        "--no-retention",
        action="store_true",
        help="Skip removing superseded builds after a new build",
    )
    verify = commands.add_parser("verify")
    verify.add_argument("--directory", type=Path, required=True)
    verify.add_argument("--expected-receipt-digest", required=True)
    cleanup = commands.add_parser(
        "cleanup",
        help="Preview (default) or remove superseded builds",
    )
    cleanup.add_argument("--destination-parent", type=Path, required=True)
    cleanup.add_argument("--remove", action="store_true", help="Remove the previewed builds")
    cleanup.add_argument(
        "--expected-plan-digest",
        help="plan_digest from the approved preview; required with --remove",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "cleanup":
            return _cleanup(args)
        if args.command == "materialize":
            forms = frozenset(item.strip() for item in args.forms.split(",") if item.strip())
            result = materialize_application_v3(
                corpus_root=args.corpus_root,
                plan_relative_path=args.plan,
                expected_plan_digest=args.expected_plan_digest,
                expected_admission_manifest_digest=args.expected_admission_manifest_digest,
                output_parent=args.destination_parent,
                forms=forms,
                reuse_from=args.reuse_from,
                expected_reuse_receipt_digest=args.expected_reuse_receipt_digest,
                retention_settings=None if args.no_retention else load_settings(),
            )
            _print(
                {
                    "status": "reused" if result.reused else "materialized",
                    "directory": str(result.directory),
                    "receipt_digest": result.receipt_digest,
                    "build_id": result.receipt.build_id,
                    "build_digest": result.receipt.build_digest,
                    "database_sha256": result.receipt.database_sha256,
                    "document_count": result.receipt.document_count,
                    "forms": list(result.receipt.forms),
                    "processed_snapshot_count": len(result.processed_snapshot_ids),
                    "reused_snapshot_count": len(result.reused_snapshot_ids),
                    "storage": result.storage,
                    "retention": result.retention,
                    "network_required": False,
                }
            )
            return 0
        receipt = verify_application_v3(
            directory=args.directory,
            expected_receipt_digest=args.expected_receipt_digest,
        )
        _print(
            {
                "status": "verified",
                "receipt_digest": args.expected_receipt_digest,
                "build_id": receipt.build_id,
                "build_digest": receipt.build_digest,
                "database_sha256": receipt.database_sha256,
                "document_count": receipt.document_count,
                "network_required": False,
            }
        )
        return 0
    except ApplicationV3MaterializationError as error:
        _print({"status": "error", "code": error.code, "message": str(error)})
        return 1
    except Exception:
        # Expected admission/input failures are mapped above; keep unexpected
        # failures sanitized at the CLI boundary instead of raw tracebacks.
        _print(
            {
                "status": "error",
                "code": "operator_failed",
                "message": "Application V3 materialization failed.",
            }
        )
        return 1


def _cleanup(args: argparse.Namespace) -> int:
    settings = load_settings()
    try:
        plan = plan_retention(args.destination_parent, settings=settings)
        if not args.remove:
            _print({
                "status": "preview",
                "plan_digest": plan.plan_digest,
                "builds": [item.model_dump(mode="json") for item in plan.builds],
                "unbound_directory_count": len(plan.unbound_directories),
                "bytes_before": plan.bytes_before,
                "removable_bytes": plan.removable_bytes,
            })
            return 0
        if args.expected_plan_digest is None:
            raise RetentionError(
                "retention_plan_digest_required",
                "Removal needs the plan digest of an approved preview.")
        if args.expected_plan_digest != plan.plan_digest:
            raise RetentionError(
                "retention_plan_changed", "The retention plan changed; nothing was removed.")
        result = apply_retention(args.destination_parent, plan, settings=settings)
    except RetentionError as error:
        _print({"status": "error", "code": error.code, "message": str(error)})
        return 1
    _print({
        "status": "removed",
        "removed": [item.model_dump(mode="json") for item in result.removed],
        "bytes_before": result.bytes_before,
        "bytes_after": result.bytes_after,
    })
    return 0


def _print(value: dict[str, object]) -> None:
    print(json.dumps(value, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    raise SystemExit(main())
