"""Read-only runner byte-lock evidence, never lock-owner or console authority.

Use in the retained observation worker. A locked byte does not identify its
holder; exact runner/child native identity, job membership, command/root and
definite scan binding remain separate requirements. No lock is acquired here.
"""
from dataclasses import dataclass
import math
import os

from . import state_dir
from .watcher_candidate import CandidateReader, CandidateRefused, LedgerCandidate


def _locked_byte(stream):
    """Read byte zero via Win32 so only ERROR_LOCK_VIOLATION proves a lock.

    Python's file read maps both access denial and byte-lock denial to errno 13
    without winerror, so it cannot safely distinguish these outcomes.
    """
    if os.name != 'nt':
        raise OSError('Windows byte-lock observation unavailable')
    import ctypes as C
    from ctypes import wintypes as W
    import msvcrt
    kernel = C.WinDLL('kernel32', use_last_error=True)
    read = kernel.ReadFile
    read.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]
    read.restype = W.BOOL
    data, count = C.c_ubyte(), W.DWORD()
    if read(msvcrt.get_osfhandle(stream.fileno()), C.byref(data), 1, C.byref(count), None):
        return False
    error = C.get_last_error()
    if error == 33:  # ERROR_LOCK_VIOLATION, including locks beyond EOF
        return True
    raise OSError(error, 'Runner claim read failed')


@dataclass(frozen=True)
class ClaimEvidence:
    """One generation's lock-file identity and point-in-time byte-lock result."""
    identity: tuple[int, int]
    held: bool


class RunnerClaimReader:
    """Observe the selected private runner lock without creating or locking it."""
    def __init__(self, candidates):
        if type(candidates) is not CandidateReader:
            raise CandidateRefused('claim_dependency_invalid')
        self.candidates = candidates

    def read(self, candidate, deadline, cancelled):
        """Fence the ledger around a stable existing lock read; errors refuse.

        No JobStore, admission exclusion, directory enumeration or filesystem
        mutation. Blocked I/O may outlive the cooperative deadline, so the
        caller must retain its worker slot until cleanup actually settles.
        """
        def live():
            if (type(deadline) not in (int, float) or not math.isfinite(deadline)
                    or cancelled.is_set() or self.candidates.clock() >= deadline):
                raise CandidateRefused('claim_timeout')
        live()
        if type(candidate) is not LedgerCandidate:
            raise CandidateRefused('claim_candidate_invalid')
        if not self.candidates.unchanged(candidate, deadline, cancelled):
            raise CandidateRefused('claim_generation_changed')
        home = self.candidates.home
        path = home/'locks'/'jobs'/f'{candidate.job_id}.runner.lock'
        try:
            state_dir.check_private(home, [home, home/'locks', path.parent, path])
            live()
            # Unbuffered, read-only, existing-file open. A fresh handle starts at 0.
            with path.open('rb', buffering=0) as stream:
                before = os.fstat(stream.fileno())
                held = _locked_byte(stream)
                after = os.fstat(stream.fileno())
                current = path.stat()
                identity = (before.st_dev, before.st_ino)
                if (not all(identity) or identity != (after.st_dev, after.st_ino)
                        or identity != (current.st_dev, current.st_ino)
                        or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns):
                    raise CandidateRefused('claim_file_changed')
            live()
            if not self.candidates.unchanged(candidate, deadline, cancelled):
                raise CandidateRefused('claim_generation_changed')
            live()
            return ClaimEvidence(identity, held)
        except CandidateRefused:
            raise
        except (OSError, state_dir.StateDirRefused):
            raise CandidateRefused('claim_unavailable') from None
