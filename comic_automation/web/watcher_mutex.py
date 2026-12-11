"""M6a root identity and non-owning mutex evidence, not an admission provider.

Filesystem identification can block: a complete observer must run these
primitives inside its bounded worker and revalidate before publishing. Nothing
here starts a watcher, takes its mutex, reads a ledger or declares it stopped.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat

from .config import watcher_watch_folder

SYNCHRONIZE = 0x00100000
ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5


class WatchRootRefused(RuntimeError):
    """A fixed, path-free reason that root evidence cannot be trusted."""


@dataclass(frozen=True)
class WatchRoot:
    """Internal root binding; paths must not be serialized into the public DTO."""

    source: Path | None
    supplied: Path
    resolved: Path
    identity: tuple[int, int]
    mutex_name: str


@dataclass(frozen=True)
class MutexEvidence:
    """Existence only: present does not establish ownership or liveness."""

    status: str
    reason: str | None = None


def mutex_name(identity: tuple[int, int]) -> str:
    """Use M1's physical Global key, refusing unprovable identities."""
    if (type(identity) is not tuple or len(identity) != 2
            or any(type(value) is not int or not 0 < value < 2**128 for value in identity)):
        raise WatchRootRefused("root_identity_invalid")
    return f"Global\\CBZWatcher-{identity[0]:x}-{identity[1]:x}"


def _directory_identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode):
        raise WatchRootRefused("root_identity_invalid")
    identity = (info.st_dev, info.st_ino)
    mutex_name(identity)
    return identity


def read_watch_root(source: Path | None = None) -> WatchRoot:
    """Read the trusted source literal without importing or creating its root.

    Follow root aliases as M1 does. Supplied/resolved disagreement fails closed;
    callers must later call recheck_watch_root after the other observations.
    """
    try:
        literal = watcher_watch_folder(source)
        if not literal or "\0" in literal or not Path(literal).is_absolute():
            raise WatchRootRefused("watch_source_unknown")
        supplied = Path(os.path.abspath(literal))
        resolved = supplied.resolve(strict=True)
        identity = _directory_identity(supplied)
        if _directory_identity(resolved) != identity:
            raise WatchRootRefused("root_identity_changed")
        return WatchRoot(source, supplied, resolved, identity, mutex_name(identity))
    except WatchRootRefused:
        raise
    except (OSError, RuntimeError, ValueError):
        raise WatchRootRefused("root_identity_unknown") from None


def recheck_watch_root(before: WatchRoot) -> None:
    """Reject source/root drift before a caller publishes its observation."""
    after = read_watch_root(before.source)
    if after != before:
        raise WatchRootRefused("root_identity_changed")


class _MutexAPI:
    """The native adapter deliberately exposes no ownership-taking operation."""

    def __init__(self):
        if os.name != "nt":
            raise OSError("Windows mutex observation unavailable")
        import ctypes
        from ctypes import wintypes
        self.ctypes = ctypes
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel.OpenMutexW.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL

    def open(self, access, inherit, name):
        handle = self.kernel.OpenMutexW(access, inherit, name)
        return handle, 0 if handle else self.ctypes.get_last_error()

    def close(self, handle):
        return bool(self.kernel.CloseHandle(handle))


def probe_mutex(root: WatchRoot, *, api=None) -> MutexEvidence:
    """Open/close the validated M1 name, without ever waiting or acquiring.

    A non-owning handle can preserve an unowned or abandoned object. Even a
    successful open therefore supplies only presence, never a running verdict.
    Only not-found proves absence; unexpected open/close evidence is unknown.
    api is a trusted test/native dependency, never a request-selected backend.
    """
    try:
        if not isinstance(root, WatchRoot) or root.mutex_name != mutex_name(root.identity):
            return MutexEvidence("unknown", "root_identity_invalid")
    except WatchRootRefused:
        return MutexEvidence("unknown", "root_identity_invalid")
    try:
        api = _MutexAPI() if api is None else api
    except Exception:
        return MutexEvidence("unknown", "mutex_api_unavailable")
    handle = None
    result = MutexEvidence("unknown", "mutex_open_failed")
    try:
        handle, error = api.open(SYNCHRONIZE, False, root.mutex_name)
        if type(handle) is int and handle > 0:
            if type(error) is int and error == 0:
                result = MutexEvidence("present")
        elif handle is None or type(handle) is int and handle == 0:
            if type(error) is int and error == ERROR_FILE_NOT_FOUND:
                result = MutexEvidence("absent")
            elif type(error) is int and error == ERROR_ACCESS_DENIED:
                result = MutexEvidence("unknown", "mutex_access_denied")
    except Exception:
        result = MutexEvidence("unknown", "mutex_open_failed")
    finally:
        if type(handle) is int and handle > 0:
            try:
                if api.close(handle) is not True:
                    result = MutexEvidence("unknown", "mutex_close_failed")
            except Exception:
                result = MutexEvidence("unknown", "mutex_close_failed")
    return result
