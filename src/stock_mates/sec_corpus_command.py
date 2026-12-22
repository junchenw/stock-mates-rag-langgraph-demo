from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys
from typing import Sequence

from stock_mates.config import load_settings
from stock_mates.data.exceptions import FilingInventoryError, ProviderError
from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider
from stock_mates.research.sec_freshness_preflight import (
    DEFAULT_FORMS,
    OfficialMetadataV1,
    PreflightRequestV1,
    resolve_sec_freshness,
    window_official_metadata,
)
from stock_mates.sec_corpus import SecCorpusRootError, resolve_sec_corpus_root
from stock_mates.sec_corpus_acquisition import (
    DEFAULT_TARGET_SYMBOLS,
    SecCorpusAcquisitionError,
    SecCorpusDownloader,
    build_acquisition_plan,
    verify_corpus_inventory,
)
from stock_mates.sec_exact_acquisition import (
    AcquisitionLimitsV1,
    acquire_exact_sec_sources,
    collect_raw_readiness,
)
from stock_mates.sec_financial_readiness import (
    SecFinancialReadinessError,
    prepare_sec_financial_observations,
)
from stock_mates.storage.db import create_engine_for_path, create_session_factory, init_database

_MIB = 1024 * 1024


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m stock_mates.sec_corpus_command",
        description="Offline-first external SEC corpus development commands.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan", help="Print a zero-network acquisition bound.")
    _add_scope_arguments(plan)

    download = subparsers.add_parser(
        "download", help="Perform explicitly gated official SEC acquisition."
    )
    _add_scope_arguments(download)
    download.add_argument(
        "--live",
        action="store_true",
        help="Required acknowledgement that this command performs live SEC requests.",
    )

    exact = subparsers.add_parser(
        "acquire-exact",
        help="Acquire exactly the freshness preflight's missing filings under finite limits.",
    )
    exact.add_argument("--cik", required=True, help="Exact zero-padded issuer CIK.")
    exact.add_argument("--cutoff", required=True, help="Canonical UTC request cutoff.")
    exact.add_argument(
        "--forms",
        default=",".join(DEFAULT_FORMS),
        help="Comma-separated preflight forms (8-K and 8-K/A are selectable).",
    )
    for name in (
        "max-requests", "max-metadata-pages", "max-documents", "max-artifact-mib",
        "max-total-mib", "max-retries", "max-elapsed-seconds",
    ):
        exact.add_argument(f"--{name}", type=int, required=True)
    exact.add_argument(
        "--live",
        action="store_true",
        help="Required acknowledgement that this command performs live SEC requests.",
    )

    financials = subparsers.add_parser(
        "prepare-financials",
        help="Store verified financial observations from one acquisition operation (offline).",
    )
    financials.add_argument("--operation-id", required=True, help="Exact acquisition operation id.")
    financials.add_argument("--symbol", required=True, help="Symbol with a verified company identity.")
    financials.add_argument("--cik", required=True, help="Exact zero-padded issuer CIK.")
    financials.add_argument("--cutoff", required=True, help="Canonical UTC request cutoff.")

    subparsers.add_parser("verify", help="Verify retained artifacts without network access.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            plan = build_acquisition_plan(
                symbols=_parse_symbols(args.symbols),
                max_filings_per_company=(None if args.all_matching else args.max_filings),
                date_from=args.date_from,
                date_to=args.date_to,
                include_all_forms=args.all_forms,
            )
            payload: dict[str, object] = {
                    "symbols": list(plan.symbols),
                    "max_filings_per_company": plan.max_filings_per_company,
                    "maximum_primary_filings": plan.maximum_primary_filings,
                    "network_required": plan.network_required,
                }
            if plan.date_from is not None and plan.date_to is not None:
                payload.update(
                    {
                        "date_from": plan.date_from.isoformat(),
                        "date_to": plan.date_to.isoformat(),
                        "include_all_forms": plan.include_all_forms,
                    }
                )
            _print_json(payload)
            return 0

        if args.command == "download" and not args.live:
            print("SEC corpus download requires --live.", file=sys.stderr)
            return 2
        if args.command == "acquire-exact" and not args.live:
            print("SEC exact acquisition requires --live.", file=sys.stderr)
            return 2

        settings = load_settings()
        corpus_root = resolve_sec_corpus_root(
            # Live acquisition creates the derived <root>/sec-corpus on first use (#1070).
            settings.ensure_sec_corpus_root(repository_root=Path(__file__).resolve().parents[2])
            if args.command in ("download", "acquire-exact")
            else settings.effective_sec_corpus_root,
            repository_root=Path(__file__).resolve().parents[2],
            external_artifacts_root=settings.external_artifacts_root,
        )
        if corpus_root is None:
            raise SecCorpusAcquisitionError(
                "corpus_root_required", "The SEC corpus root is not configured."
            )

        if args.command == "verify":
            result = verify_corpus_inventory(corpus_root)
            _print_json({"verified": result.verified, "failed": result.failed})
            return 0 if result.failed == 0 else 1
        if args.command == "prepare-financials":
            return _prepare_financials(args, settings, corpus_root)

        if settings.sec_user_agent is None:
            raise SecCorpusAcquisitionError(
                "user_agent_required", "The SEC user agent is not configured."
            )
        if args.command == "acquire-exact":
            return _acquire_exact(args, settings, corpus_root)
        with SecCorpusDownloader(
            corpus_root=corpus_root,
            user_agent=settings.sec_user_agent,
            max_retries=settings.provider_max_retries,
        ) as downloader:
            result = downloader.download(
                symbols=_parse_symbols(args.symbols),
                max_filings_per_company=(None if args.all_matching else args.max_filings),
                date_from=args.date_from,
                date_to=args.date_to,
                include_all_forms=args.all_forms,
                live=True,
            )
        _print_json(
            {
                "downloaded": result.downloaded,
                "reused": result.reused,
                "failed": result.failed,
                "receipt": result.receipt_path.relative_to(corpus_root).as_posix(),
            }
        )
        return 0 if result.failed == 0 else 1
    except (SecCorpusAcquisitionError, SecCorpusRootError, SecFinancialReadinessError) as error:
        print(f"SEC corpus command failed: {error.code}.", file=sys.stderr)
        return 2


def _acquire_exact(args: argparse.Namespace, settings, corpus_root: Path) -> int:
    try:
        limits = AcquisitionLimitsV1(
            max_requests=args.max_requests,
            max_metadata_pages=args.max_metadata_pages,
            max_documents=args.max_documents,
            max_artifact_bytes=args.max_artifact_mib * _MIB,
            max_total_bytes=args.max_total_mib * _MIB,
            max_retries=args.max_retries,
            max_elapsed_seconds=args.max_elapsed_seconds,
        )
        request = PreflightRequestV1(
            cik=args.cik,
            cutoff=args.cutoff,
            forms=tuple(part.strip() for part in args.forms.split(",") if part.strip()),
            source_policy_id="sec-edgar.public-data",
        )
    except ValueError:
        raise SecCorpusAcquisitionError("invalid_request", "The exact acquisition request is invalid.") from None
    provider = _provider(settings)
    try:
        metadata = OfficialMetadataV1.model_validate(
            window_official_metadata(
                provider.fetch_recent_filing_metadata(request.cik),
                request.cutoff,
                lambda: {f.accession for f in collect_raw_readiness(corpus_root, request.cik).filings},
            )
        )
    except (FilingInventoryError, ProviderError, ValueError):
        raise SecCorpusAcquisitionError(
            "metadata_unavailable", "Official SEC filing metadata is unavailable."
        ) from None
    finally:
        provider.close()
    preflight = resolve_sec_freshness(
        request, metadata, collect_raw_readiness(corpus_root, request.cik)
    )
    with _downloader(corpus_root, settings) as downloader:
        result = acquire_exact_sec_sources(
            downloader=downloader, preflight=preflight, limits=limits, live=True
        )
    _print_json(
        {
            "operation_id": result.operation_id,
            "status": result.status,
            "error_code": result.error_code,
            "freshness": preflight.freshness,
            "downloaded": result.downloaded,
            "reused": result.reused,
            "failed": result.failed,
            "gaps": result.gaps,
            "bytes": result.bytes,
            "receipt": result.receipt_path.relative_to(corpus_root).as_posix(),
        }
    )
    return 0 if result.status == "complete" else 1


def _prepare_financials(args: argparse.Namespace, settings, corpus_root: Path) -> int:
    engine = create_engine_for_path(settings.database_path)
    try:
        init_database(engine)
        result = prepare_sec_financial_observations(
            corpus_root, args.operation_id, symbol=args.symbol, cik=args.cik, cutoff=args.cutoff,
            session_factory=create_session_factory(engine), settings=settings)
    finally:
        engine.dispose()
    _print_json(
        {
            "status": result.status,
            "operation_id": result.operation_id,
            "inserted": result.inserted,
            "existing": result.existing,
            "excluded_after_cutoff": result.excluded_after_cutoff,
            "excluded_unverified": result.excluded_unverified,
            "bytes": result.bytes,
        }
    )
    return 0


def _provider(settings) -> SecEdgarProvider:
    return SecEdgarProvider(settings)


def _downloader(corpus_root: Path, settings) -> SecCorpusDownloader:
    return SecCorpusDownloader(corpus_root=corpus_root, user_agent=settings.sec_user_agent)


def _add_scope_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_TARGET_SYMBOLS),
        help="Comma-separated target symbols.",
    )
    parser.add_argument(
        "--max-filings",
        type=int,
        default=5,
        help="Maximum selected primary filings per company (0-50).",
    )
    parser.add_argument(
        "--all-matching",
        action="store_true",
        help="Download every matching filing; requires a date window.",
    )
    parser.add_argument("--date-from", type=date.fromisoformat)
    parser.add_argument("--date-to", type=date.fromisoformat)
    parser.add_argument(
        "--all-forms",
        action="store_true",
        help="Include every valid SEC form instead of the investment allowlist.",
    )


def _parse_symbols(value: str) -> tuple[str, ...]:
    return tuple(part for part in value.split(",") if part.strip())


def _print_json(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit(main())
