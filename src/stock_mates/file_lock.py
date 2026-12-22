"""Advisory locks on dedicated lock files and no-follow opens, on POSIX and Windows (#1359).

POSIX uses ``fcntl.flock`` and ``O_NOFOLLOW`` exactly as before. Windows locks byte 0 with
``LockFileEx``: shared or exclusive, held per open handle, released on unlock, close or process
exit. Either way a held lock refuses a non-blocking request with ``BlockingIOError``.
"""
from __future__ import annotations

import errno
import os
from pathlib import Path
import stat

if os.name == 'nt':
    import ctypes
    from ctypes import wintypes
    import msvcrt

    class _Overlapped(ctypes.Structure):
        _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                    ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD), ('hEvent', wintypes.HANDLE)]

    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _LockFileEx = _kernel32.LockFileEx
    _LockFileEx.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                            wintypes.DWORD, ctypes.POINTER(_Overlapped))
    _LockFileEx.restype = wintypes.BOOL
    _UnlockFileEx = _kernel32.UnlockFileEx
    _UnlockFileEx.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(_Overlapped))
    _UnlockFileEx.restype = wintypes.BOOL
    _FAIL_IMMEDIATELY, _EXCLUSIVE = 0x1, 0x2
    _ERROR_LOCK_VIOLATION = 33

    def _handle(file) -> int:
        return msvcrt.get_osfhandle(file if isinstance(file, int) else file.fileno())

    def lock(file, *, shared: bool = False, blocking: bool = True) -> None:
        flags = (0 if shared else _EXCLUSIVE) | (0 if blocking else _FAIL_IMMEDIATELY)
        if not _LockFileEx(_handle(file), flags, 0, 1, 0, ctypes.byref(_Overlapped())):
            code = ctypes.get_last_error()
            if code == _ERROR_LOCK_VIOLATION:
                raise BlockingIOError(errno.EAGAIN, os.strerror(errno.EAGAIN))
            raise ctypes.WinError(code)

    def unlock(file) -> None:
        if not _UnlockFileEx(_handle(file), 0, 1, 0, ctypes.byref(_Overlapped())):
            raise ctypes.WinError(ctypes.get_last_error())

    def _is_link(status: os.stat_result) -> bool:
        return stat.S_ISLNK(status.st_mode) or bool(
            getattr(status, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)

    def _refuse_link(path) -> None:
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(path))

    def open_nofollow(path: str | Path, flags: int, mode: int = 0o777) -> int:
        """``os.open`` in binary mode that refuses a symlink or other reparse point at ``path``."""
        try:
            if _is_link(os.lstat(path)):
                _refuse_link(path)
        except FileNotFoundError:
            pass
        fd = os.open(path, flags | os.O_BINARY, mode)
        try:
            named, opened = os.lstat(path), os.fstat(fd)
            if _is_link(named) or (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
                _refuse_link(path)  # swapped for a link between the check and the open
        except BaseException:
            os.close(fd)
            raise
        return fd
else:
    import fcntl

    def lock(file, *, shared: bool = False, blocking: bool = True) -> None:
        fcntl.flock(file, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | (0 if blocking else fcntl.LOCK_NB))

    def unlock(file) -> None:
        fcntl.flock(file, fcntl.LOCK_UN)

    def open_nofollow(path: str | Path, flags: int, mode: int = 0o777) -> int:
        """``os.open`` that refuses a symlink at ``path`` (``ELOOP``)."""
        return os.open(path, flags | os.O_NOFOLLOW, mode)
