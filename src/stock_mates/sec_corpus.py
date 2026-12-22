from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from stock_mates import file_lock

BLOB_STORE_LOCK = Path("operations/locks/blob-store.lock")


class SecCorpusRootError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def resolve_sec_corpus_root(
    configured_root: Path | None,
    *,
    repository_root: Path,
    external_artifacts_root: Path | None = None,
) -> Path | None:
    """Resolve and validate an optional immutable SEC corpus directory."""
    if configured_root is None:
        return None
    if not configured_root.is_absolute():
        raise SecCorpusRootError(
            "relative_path", "The SEC corpus root must be an absolute path."
        )

    try:
        resolved_root = configured_root.resolve(strict=True)
    except FileNotFoundError as error:
        raise SecCorpusRootError(
            "not_found", "The configured SEC corpus root does not exist."
        ) from error

    if not resolved_root.is_dir():
        raise SecCorpusRootError(
            "not_directory", "The configured SEC corpus root is not a directory."
        )

    resolved_repository = repository_root.resolve(strict=True)
    if resolved_root == resolved_repository or resolved_root.is_relative_to(
        resolved_repository
    ):
        raise SecCorpusRootError(
            "inside_repository", "The SEC corpus root must be outside the repository."
        )

    if external_artifacts_root is not None:
        if not external_artifacts_root.is_absolute():
            raise SecCorpusRootError(
                "relative_external_root",
                "The external artifacts root must be an absolute path.",
            )
        try:
            resolved_external_root = external_artifacts_root.resolve(strict=True)
        except FileNotFoundError as error:
            raise SecCorpusRootError(
                "external_root_not_found",
                "The configured external artifacts root does not exist.",
            ) from error
        if resolved_root != resolved_external_root and not resolved_root.is_relative_to(
            resolved_external_root
        ):
            raise SecCorpusRootError(
                "outside_external_root",
                "The SEC corpus root must be beneath the external artifacts root.",
            )

    return resolved_root


@contextmanager
def blob_store_lock(corpus_root: Path, *, exclusive: bool = False) -> Iterator[None]:
    """Blob writers hold this shared; storage cleanup holds it exclusively.

    While cleanup holds it, any ``.part-*`` staging file belongs to a crashed write.
    """
    path = corpus_root / BLOB_STORE_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        file_lock.lock(handle.fileno(), shared=not exclusive)
        try:
            yield
        finally:
            file_lock.unlock(handle.fileno())
