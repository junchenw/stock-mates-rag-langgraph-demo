"""Explicit operator that prepares and retains LanceDB dense indexes; never used by product startup."""
from __future__ import annotations

import argparse
import ctypes
import os
from pathlib import Path
import subprocess
import sys

from stock_mates.retrieval.dense_materialization import json_bytes, load_source, source_state


def available_memory_bytes():
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in
                ("total", "available", "page_total", "page_available", "virtual_total", "virtual_available", "extended")]
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise ValueError("dense_memory_unavailable")
        return status.available
    if sys.platform == "darwin":
        return _darwin_available_memory_bytes()
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        raise ValueError("dense_memory_unavailable") from None


def _darwin_available_memory_bytes():
    """macOS has no SC_AVPHYS_PAGES; free, inactive and speculative pages are reclaimable."""
    import re
    try:
        output = subprocess.run(["vm_stat"], check=True, capture_output=True, text=True, timeout=10, encoding="utf-8").stdout
        page = int(re.search(r"page size of (\d+) bytes", output).group(1))
        pages = {m.group(1): int(m.group(2)) for m in re.finditer(
            r"^Pages (free|inactive|speculative):\s+(\d+)\.$", output, re.M)}
    except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
        raise ValueError("dense_memory_unavailable") from None
    if set(pages) != {"free", "inactive", "speculative"}:
        raise ValueError("dense_memory_unavailable")
    return page * sum(pages.values())


def candidate_identity(repository, expected):
    def git(*args):
        return subprocess.run(["git", "-C", str(repository), *args], check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()
    if git("rev-parse", "HEAD") != expected or git("status", "--porcelain"):
        raise ValueError("dense_candidate_not_clean_or_matching")


def artifact_repository_root(repository):
    """Exclude the primary checkout too when this operator runs in a worktree."""
    result = subprocess.run(["git", "-C", str(repository), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            check=True, capture_output=True, text=True, encoding="utf-8")
    common = Path(result.stdout.strip()).resolve(strict=True)
    if common.name != ".git":
        raise ValueError("dense_repository_identity_invalid")
    return common.parent


def _parser():
    class SafeParser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "dense_operator_arguments_invalid\n")
    parser = SafeParser(description="Prepare an external LanceDB dense index, or preview and apply its retention.")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=SafeParser)
    prepare = commands.add_parser("prepare", help="Bind, or create reusing compatible vectors, one LanceDB index")
    prepare.add_argument("--spec", required=True, help="Exact external-root-relative incremental spec file")
    prepare.add_argument("--expected-spec-sha256", required=True)
    prepare.add_argument("--database", required=True, help="Exact external-root-relative immutable V3 database")
    prepare.add_argument("--destination-parent", required=True, help="External-root-relative dense output parent")
    prepare.add_argument("--reuse-from", help="External-root-relative verified LanceDB index directory")
    prepare.add_argument("--expected-reuse-index-digest")
    prepare.add_argument("--live", action="store_true")
    prepare.add_argument("--expected-preflight-digest")
    prepare.add_argument("--no-retention", action="store_true")
    cleanup = commands.add_parser("cleanup", help="Preview, or with --remove apply, dense index retention")
    cleanup.add_argument("--destination-parent", required=True, help="External-root-relative dense output parent")
    cleanup.add_argument("--remove", action="store_true")
    cleanup.add_argument("--expected-plan-digest", help="plan_digest from the approved preview; required with --remove")
    return parser


def _incremental(args, settings, repository, artifact_boundary):
    """prepare and cleanup: the parent and any reuse source stay inside the external root."""
    from stock_mates.external_artifacts import resolve_external_artifact
    from stock_mates.retrieval import dense_incremental, dense_retention

    def resolve(relative, kind):
        return resolve_external_artifact(settings.external_artifacts_root, Path(relative),
                                         repository_root=artifact_boundary, expected_kind=kind)
    parent = resolve(args.destination_parent, "directory")
    if args.command == "cleanup":
        plan = dense_retention.plan_dense_retention(parent, settings=settings, repository_root=artifact_boundary)
        if not args.remove:
            return {"status": "preview", **plan.model_dump(mode="json")}
        if args.expected_plan_digest != plan.plan_digest:
            # Removal applies only the exact set a preview showed.
            raise ValueError("retention_plan_changed")
        return dense_retention.apply_dense_retention(
            parent, plan, settings=settings, repository_root=artifact_boundary).model_dump(mode="json")
    if (args.reuse_from is None) != (args.expected_reuse_index_digest is None) or (
            args.live != (args.expected_preflight_digest is not None)):
        raise ValueError("dense_operator_arguments_invalid")
    raw = resolve(args.spec, "file").read_bytes()
    import hashlib
    if hashlib.sha256(raw).hexdigest() != args.expected_spec_sha256:
        raise ValueError("dense_spec_identity_mismatch")
    spec = dense_incremental.IncrementalDenseSpecV1.model_validate_json(raw)
    candidate_identity(repository, spec.candidate_head)
    database = resolve(args.database, "file")
    reuse = resolve(args.reuse_from, "directory") if args.reuse_from is not None else None
    rendered = load_source(database, spec)
    def unchanged():
        if source_state(database) != spec.database_sha256:
            raise ValueError("dense_source_changed")
    memory = available_memory_bytes()
    if not args.live:
        bound = dense_incremental.bound_index(spec, rendered, parent)
        if bound is not None:
            return {"status": "bound", "index_digest": bound.index_digest}
        prior = None
        if reuse is not None:
            prior = dense_incremental.load_prior_vectors(
                reuse, expected_index_digest=args.expected_reuse_index_digest)
        return dense_incremental.preflight(spec, rendered, parent, prior=prior, available_memory_bytes=memory)
    def adapter():
        # Only reached when chunks are missing; reuse alone needs no adapter. The spec's pricing names the model.
        from stock_mates.llm.embeddings import embedding_adapter
        return embedding_adapter(settings, spec.pricing)
    result = dense_incremental.prepare_incremental(
        spec, rendered, parent, expected_preflight_digest=args.expected_preflight_digest,
        available_memory_bytes=memory, adapter_factory=adapter, verify_source=unchanged,
        reuse_from=reuse, expected_reuse_index_digest=args.expected_reuse_index_digest,
        retention_settings=None if args.no_retention else settings, repository_root=artifact_boundary)
    # Never print the local absolute path.
    return {key: value for key, value in result.items() if key != "directory"}


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        from stock_mates.config import load_settings
        settings = load_settings()
        repository = Path(__file__).resolve().parents[2]
        artifact_boundary = artifact_repository_root(repository)
        print(json_bytes(_incremental(args, settings, repository, artifact_boundary)).decode("utf-8"))
        return 0
    except (Exception, KeyboardInterrupt):
        # Never forward SDK, validation, SQLite, filesystem, or raw input errors.
        print('{"code":"dense_operator_failed"}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
