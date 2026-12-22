"""Explicit operator for one approved NumPy-to-LanceDB migration."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys

from stock_mates.dense_index_command import (
    artifact_repository_root, available_memory_bytes, candidate_identity,
)
from stock_mates.retrieval.artifact_publication import json_bytes
from stock_mates.retrieval.dense_materialization import load_source, source_state
from stock_mates.retrieval.lancedb_migration import (
    LanceDBMigrationSpecV1, convert, preflight, verify_migration,
)


def _parser():
    class SafeParser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "lancedb_migration_arguments_invalid\n")

    parser = SafeParser(description="Preflight, convert once, or verify a migrated LanceDB index.")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=SafeParser)
    for name in ("preflight", "convert", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--spec", required=True, help="Exact external-root-relative private spec file")
        command.add_argument("--expected-spec-sha256", required=True)
        command.add_argument("--database", required=True, help="Exact external-root-relative immutable V3 database")
        command.add_argument("--source-index", required=True, help="Existing external-root-relative NumPy index")
        command.add_argument("--destination", required=True, help="New directory ending in operation_id")
        if name == "convert":
            command.add_argument("--live", required=True, action="store_true")
            command.add_argument("--expected-preflight-digest", required=True)
        elif name == "verify":
            command.add_argument("--expected-index-digest", required=True)
            command.add_argument("--expected-result-digest", required=True)
    return parser


def _paths(settings, repository, arguments, spec):
    from stock_mates.external_artifacts import resolve_external_artifact

    def resolve(relative, kind):
        return resolve_external_artifact(
            settings.external_artifacts_root, Path(relative),
            repository_root=repository, expected_kind=kind,
        )

    database = resolve(arguments.database, "file")
    source = resolve(arguments.source_index, "directory")
    relative = Path(arguments.destination)
    if (relative.name != spec.operation_id or relative.is_absolute() or relative.drive
        or any(part in {"", ".", ".."} for part in relative.parts)):
        raise ValueError("lancedb_migration_destination_invalid")
    parent = resolve(relative.parent, "directory")
    destination = parent / relative.name
    if destination.is_symlink() or (hasattr(destination, "is_junction") and destination.is_junction()):
        raise ValueError("lancedb_migration_destination_invalid")
    return database, source, destination


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        from stock_mates.config import load_settings
        from stock_mates.external_artifacts import resolve_external_artifact

        settings = load_settings()
        repository = Path(__file__).resolve().parents[2]
        boundary = artifact_repository_root(repository)
        spec_path = resolve_external_artifact(
            settings.external_artifacts_root, Path(args.spec),
            repository_root=boundary, expected_kind="file",
        )
        raw = spec_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != args.expected_spec_sha256:
            raise ValueError("lancedb_migration_spec_identity_mismatch")
        spec = LanceDBMigrationSpecV1.model_validate_json(raw)
        database, source, destination = _paths(settings, boundary, args, spec)
        if args.command != "verify":
            candidate_identity(repository, spec.candidate_head)
        rendered = load_source(database, spec)

        def unchanged():
            if source_state(database) != spec.database_sha256:
                raise ValueError("lancedb_migration_source_changed")

        if args.command == "preflight":
            result = preflight(
                spec, rendered, source, destination,
                available_memory_bytes=available_memory_bytes(),
            )
        elif args.command == "convert":
            result = convert(
                spec, rendered, source, destination,
                expected_preflight_digest=args.expected_preflight_digest,
                available_memory_bytes=available_memory_bytes(), verify_source=unchanged,
            )
        else:
            result = verify_migration(
                spec, rendered, source, destination,
                expected_index_digest=args.expected_index_digest,
                expected_result_digest=args.expected_result_digest,
                verify_source=unchanged,
            )
        print(json_bytes(result).decode("utf-8"))
        return 0
    except (Exception, KeyboardInterrupt):
        print('{"code":"lancedb_migration_failed"}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
