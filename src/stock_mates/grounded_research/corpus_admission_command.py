from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys
from typing import Sequence

from stock_mates.config import load_settings
from stock_mates.grounded_research.corpus_admission import (
    CorpusAdmissionError,
    admit_corpus,
    build_admission_plan,
    build_admission_plan_v2,
    canonical_digest,
    freeze_admission_plan,
    verify_admission,
)
from stock_mates.sec_corpus import SecCorpusRootError, resolve_sec_corpus_root


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m stock_mates.grounded_research.corpus_admission_command",
        description="Zero-network GR-01A SEC corpus admission commands.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="Print a frozen admission plan without writing.")
    _add_scope(plan)
    freeze = commands.add_parser("freeze-plan", help="Create a digest-bound admission plan.")
    _add_scope(freeze)
    freeze.add_argument("--expected-plan-digest", required=True)
    for name in ("admit", "verify"):
        command = commands.add_parser(
            name,
            help=("Create admission artifacts." if name == "admit" else "Verify admission artifacts offline."),
        )
        command.add_argument("--plan", required=True, help="Corpus-root-relative frozen plan path.")
        command.add_argument("--expected-plan-digest", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        root = _corpus_root()
        if args.command in {"plan", "freeze-plan"}:
            if bool(args.receipt) == bool(args.operation_receipt) or (
                    args.operation_receipt and (args.date_from or args.date_to)):
                raise CorpusAdmissionError("invalid_receipt_selection", "Acquisition receipt selection is invalid.")
            plan = build_admission_plan_v2(
                corpus_root=root,
                operation_receipt_paths=tuple(args.operation_receipt),
                issuer_ciks=tuple(args.issuer_cik),
            ) if args.operation_receipt else build_admission_plan(
                corpus_root=root,
                receipt_paths=tuple(args.receipt),
                issuer_ciks=tuple(args.issuer_cik),
                date_from=args.date_from,
                date_to=args.date_to,
            )
            digest = canonical_digest(plan)
            if args.command == "plan":
                _print({"network_required": False, "plan_digest": digest, "plan": plan.model_dump(mode="json")})
            else:
                path = freeze_admission_plan(root, plan, expected_plan_digest=args.expected_plan_digest)
                _print({"plan_digest": digest, "plan": path.relative_to(root).as_posix()})
            return 0
        if args.command == "admit":
            result = admit_corpus(root, plan_relative_path=args.plan, expected_plan_digest=args.expected_plan_digest)
            _print({
                "plan_digest": result.plan_digest,
                "manifest_digest": result.manifest_digest,
                "admitted": result.admitted,
                "rejected": result.rejected,
                "manifest": result.manifest_path.relative_to(root).as_posix(),
                "receipt": result.receipt_path.relative_to(root).as_posix(),
            })
            return 0
        verified = verify_admission(root, plan_relative_path=args.plan, expected_plan_digest=args.expected_plan_digest)
        _print({
            "plan_digest": verified.plan_digest,
            "manifest_digest": verified.manifest_digest,
            "admitted": verified.admitted,
            "rejected": verified.rejected,
            "verified": True,
            "network_required": False,
        })
        return 0
    except (CorpusAdmissionError, SecCorpusRootError) as error:
        print(f"Corpus admission command failed: {error.code}.", file=sys.stderr)
        return 2


def _add_scope(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--receipt", action="append", default=[], help="Exact corpus-root-relative acquisition receipt path; repeat in frozen order.")
    parser.add_argument("--operation-receipt", action="append", default=[], help="Exact-acquisition operation receipt path (V2 plan); repeat in frozen order. Exclusive with --receipt and dates.")
    parser.add_argument("--issuer-cik", action="append", required=True, help="Exact zero-padded issuer CIK; repeat as needed.")
    parser.add_argument("--date-from", type=date.fromisoformat)
    parser.add_argument("--date-to", type=date.fromisoformat)


def _corpus_root() -> Path:
    settings = load_settings()
    root = resolve_sec_corpus_root(
        settings.effective_sec_corpus_root,
        repository_root=Path(__file__).resolve().parents[3],
        external_artifacts_root=settings.external_artifacts_root,
    )
    if root is None:
        raise CorpusAdmissionError("corpus_root_required", "The SEC corpus root is not configured.")
    return root


def _print(value: dict[str, object]) -> None:
    print(json.dumps(value, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    raise SystemExit(main())
