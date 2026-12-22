"""Root-relative resolution for explicitly selected external artifacts."""

from __future__ import annotations

from pathlib import Path
from typing import Literal


def resolve_external_artifact(
    external_root: Path | None,
    relative_path: Path,
    *,
    repository_root: Path,
    expected_kind: Literal["file", "directory"],
) -> Path:
    if external_root is None:
        raise ValueError("external artifact root is not configured")
    root = Path(external_root)
    if not root.is_absolute():
        raise ValueError("external artifact root must be absolute")
    if root.is_symlink():
        raise ValueError("external artifact root must not be a symlink")
    try:
        resolved_root = root.resolve(strict=True)
        resolved_repository = Path(repository_root).resolve(strict=True)
    except OSError as error:
        raise ValueError("external artifact root is unavailable") from error
    if not resolved_root.is_dir():
        raise ValueError("external artifact root is not a directory")
    if resolved_root == resolved_repository or resolved_root.is_relative_to(
        resolved_repository
    ):
        raise ValueError("external artifact root must remain outside the repository")

    relative = Path(relative_path)
    if (
        relative.is_absolute()
        or bool(relative.drive)
        or str(relative) in {"", "."}
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise ValueError("external artifact path must be a canonical relative path")

    candidate = root
    for part in relative.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError("external artifact path contains a symlink")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        raise ValueError("external artifact is unavailable") from error
    if resolved != resolved_root and not resolved.is_relative_to(resolved_root):
        raise ValueError("external artifact path escapes the configured root")
    if expected_kind not in {"file", "directory"}:
        raise ValueError("external artifact kind is invalid")
    if expected_kind == "file" and not resolved.is_file():
        raise ValueError("external artifact is not a file")
    if expected_kind == "directory" and not resolved.is_dir():
        raise ValueError("external artifact is not a directory")
    return resolved


__all__ = ["resolve_external_artifact"]
