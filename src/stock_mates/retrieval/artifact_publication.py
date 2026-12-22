"""Atomic create-only publication helpers for immutable local artifacts."""
from __future__ import annotations

import json
import os
from pathlib import Path

# Windows file-sharing rules (#1361). Python opens files without FILE_SHARE_DELETE, so
# replacing or renaming over a file another handle holds open fails with access denied
# (5) or a sharing violation (32, 33); an ACL denial reports 5 as well. Hard links need
# NTFS: other volumes answer invalid function (1) or not supported (50).
_WINDOWS = os.name == "nt"
_IN_USE = frozenset({5, 32, 33})
_LINK_UNSUPPORTED = frozenset({1, 50})
_MOUNT_POINT = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT: a junction (symlinks are caught as symlinks)


class PublishRefused(OSError):
    """A Windows publish the file system refused; ``code`` names why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def is_link(path) -> bool:
    """A symlink, or on Windows a junction: Python 3.11 has no Path.is_junction.

    Other reparse points (cloud placeholders, dedup) are ordinary files and folders here.
    """
    path = Path(path)
    if path.is_symlink():
        return True
    if not _WINDOWS:
        return False
    try:
        return os.lstat(path).st_reparse_tag == _MOUNT_POINT
    except (OSError, ValueError):
        return False


def fsync_directory(path) -> None:
    """Make a published directory entry durable.

    Windows cannot open a directory with os.open, so there is nothing to fsync there.
    Decision (#1361): skip it on Windows. Every caller fsyncs the file bytes before the
    link or rename that publishes them, so a crash never exposes a partial file. NTFS
    journals the entry but may not have flushed it, so on Windows a publish is not
    crash-durable when this returns: a crash can lose the newest create-only record or
    leave a replaced file with its previous content.
    """
    if _WINDOWS:
        return
    directory = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _publish(operation, source, target) -> None:
    if not _WINDOWS:
        operation(source, target)
        return
    try:
        operation(source, target)
    except OSError as error:
        winerror = getattr(error, "winerror", None)
        if winerror in _IN_USE:
            raise PublishRefused("publish_target_in_use") from error
        if winerror in _LINK_UNSUPPORTED:
            raise PublishRefused("publish_link_unsupported") from error
        raise


def replace_file(source, target) -> None:
    """os.replace; on Windows a held target refuses with ``publish_target_in_use``.

    Windows reports a held target and an ACL or read-only denial alike (winerror 5).
    """
    _publish(os.replace, source, target)


def link_file(source, target) -> None:
    """Create-only os.link; on Windows a volume without hard links refuses with a code."""
    _publish(os.link, source, target)


def rename_directory(source, target) -> None:
    """os.rename of a directory; on Windows a held file inside refuses with a code."""
    _publish(os.rename, source, target)


def json_bytes(payload) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")


def publish_file(temporary, target) -> None:
    """Atomically link an existing same-filesystem file to an absent target."""
    link_file(temporary, target)
    try:
        Path(temporary).unlink()
    except OSError:
        # The link is the commit point. A stale private temporary file cannot
        # make the now-published target incomplete.
        pass


def write_bytes(path, raw: bytes, *, publisher=None) -> None:
    """Flush bytes before atomically publishing them at an absent target."""
    path = Path(path)
    temporary = path.with_name(path.name + ".partial")
    with temporary.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    (publisher or publish_file)(temporary, path)


def write_record(path, payload) -> None:
    write_bytes(path, json_bytes(payload))


def read_record(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("artifact_record_invalid")
            result[key] = value
        return result

    raw = Path(path).read_bytes()
    payload = json.loads(raw, object_pairs_hook=unique)
    if json_bytes(payload) != raw:
        raise ValueError("artifact_record_invalid")
    return payload
