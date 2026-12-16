"""Bounded, contained read-only CIM collection; no watcher control or ledger.

Only the observer's single worker calls this module. Native birth uses JOB_LIST,
never detach/breakaway; cleanup retains that worker until the helper and its
pipe reader actually settle. HTTP deadlines do not pretend to cancel a thread.
"""
from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath
import secrets
import threading
import time

from .config import REPO_ROOT
from .jobs import win32
from .watcher_process import MAX_BYTES, ScanEvidence, parse_snapshot

HELPER_FAILURES = {41: 'scan_row_limit', 42: 'scan_command_line_limit',
                   43: 'snapshot_too_large'}

# Stream rather than retain CIM rows in PowerShell. Any exception leaves an
# invalid/incomplete JSON document, which cannot establish an absent watcher.
CIM_SCRIPT = r'''
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$count=0; $bytes=32
[Console]::Out.Write('{"complete":true,"rows":[')
Get-CimInstance Win32_Process -ErrorAction Stop | ForEach-Object {
    $count++; if($count -gt 4096){exit 41}
    $image=$_.Name; $command=$null
    if($image -in @('python.exe','pythonw.exe','py.exe')){
        $command=$_.CommandLine
        if($null -ne $command -and $command.Length -gt 8192){exit 42}
    }
    $row=@{pid=$_.ProcessId;ppid=$_.ParentProcessId;image=$image;command_line=$command}
    $wire=ConvertTo-Json -InputObject $row -Depth 3 -Compress
    $bytes += [Text.Encoding]::UTF8.GetByteCount($wire)+1
    if($bytes -gt 1048576){exit 43}
    if($count -gt 1){[Console]::Out.Write(',')}
    [Console]::Out.Write($wire)
}
[Console]::Out.Write(']}'); [Console]::Out.Flush()
'''


def _launch():
    """Fixed server-selected command, private job, explicit narrow environment.

    Existing console spawns use close_fds=True; the helper uses HANDLE_LIST.
    There is no broad-inheritance spawn or caller-supplied executable here.
    """
    system = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    executable = system / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    environment = {key.upper(): value for key, value in os.environ.items()
                   if key.upper() in {'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'PATH'}}
    environment['SYSTEMROOT'] = str(system)
    # Measured on OfficePC: omitting SYSTEMDRIVE makes a full CIM snapshot
    # take >6s; adding just this Windows setting restores ~1.5s. Preserve
    # that dependency explicitly rather than inheriting unrelated secrets.
    environment['SYSTEMDRIVE'] = os.environ.get('SystemDrive') or PureWindowsPath(system).drive
    # A private native containment name, not an admitted/registered console job.
    name = '0' + ''.join(secrets.choice('0123456789ABCDEFGHJKMNPQRSTVWXYZ') for _ in range(25))
    return win32.launch(name, executable,
                        ['-NoProfile', '-NonInteractive', '-Command', CIM_SCRIPT],
                        cwd=REPO_ROOT, environment=environment)


class _Capture:
    """Retain at most MAX_BYTES; overflow/error wakes the supervisor to kill."""

    def __init__(self, stream, *, limit=MAX_BYTES):
        self.stream = stream
        self.limit = limit
        self.data = bytearray()
        self.bad = threading.Event()
        self.reason = None
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._read, name='watcher-cim-output', daemon=True)

    def _read(self):
        try:
            while chunk := self.stream.read(4096):
                room = self.limit - len(self.data)
                self.data.extend(chunk[:room])
                if len(chunk) > room:
                    self.reason = self.reason or 'snapshot_too_large'
                    self.bad.set()
        except Exception:
            self.reason = self.reason or 'scan_failed'
            self.bad.set()
        finally:
            self.done.set()


class _CaptureFailed(RuntimeError):
    """Internal fixed transport evidence; never includes helper stderr text."""
    def __init__(self, reason=None, exit_code=None):
        self.reason, self.exit_code = reason, exit_code
        super().__init__(reason or 'helper_failed')


def _collect_output(deadline, cancelled, *, launch=None, limit=MAX_BYTES, clock=time.monotonic):
    """Shared owned-byte transport; reap before freeing the observer's slot.

    Launch/native cleanup can itself stall. The outer observer keeps the one
    worker reserved and returns unknown to callers; it never spawns replacements
    while this helper or its output reader is unsettled. Only owned helpers are
    terminated. No raw output or exception text reaches the DTO.
    """
    if type(limit) is not int or not 0 < limit <= MAX_BYTES:
        raise ValueError('Invalid capture limit')
    if clock() >= deadline or cancelled.is_set():
        raise _CaptureFailed('observation_timeout')
    process = (launch or _launch)()
    capture = _Capture(process.stdout) if limit == MAX_BYTES else _Capture(process.stdout, limit=limit)
    failed, started, zero, reason = False, False, False, None
    try:
        capture.thread.start()
        started = True
        while True:
            expired = clock() >= deadline or cancelled.is_set()
            if expired or capture.bad.is_set():
                failed = True
                reason = 'observation_timeout' if expired else capture.reason
            try:
                zero = process.active_processes() == 0
                exit_code = process.wait_root(0)
                if failed and not zero:
                    process.terminate()
                if zero and exit_code is not None and capture.done.is_set():
                    capture.thread.join()
                    if failed or exit_code != 0:
                        raise _CaptureFailed(reason, exit_code)
                    return bytes(capture.data)
            except _CaptureFailed:
                raise
            except Exception:
                # Unproven cleanup retains the worker/handles for another tick.
                failed = True
                reason = reason or 'scan_failed'
                try:
                    process.terminate()
                except Exception:
                    pass
            time.sleep(.01)
    finally:
        if not started:
            # Thread.start may have had birth before reporting an error. Kill
            # the helper, and retain the worker until the reader is known gone.
            while True:
                try:
                    process.terminate()
                    if (process.active_processes() == 0 and process.wait_root(0) is not None
                            and not capture.thread.is_alive()):
                        break
                except Exception:
                    pass
                time.sleep(.01)
        # Normal returns require both job-zero and reader EOF. No pipe is
        # closed while a successful reader may still own it.
        while True:
            try:
                process.close()
                break
            except Exception:
                # A failed CloseHandle is not a released owner. Keep this one
                # worker occupied and retry cleanup; HTTP has its own deadline.
                time.sleep(.01)


def collect_scan(deadline: float, cancelled: threading.Event, *, launch=None,
                 clock=time.monotonic) -> ScanEvidence:
    """Collect a bounded CIM snapshot with the established cleanup and reasons."""
    try:
        wire = _collect_output(deadline, cancelled, launch=launch, clock=clock)
    except _CaptureFailed as exc:
        return ScanEvidence('unknown', reason=exc.reason or HELPER_FAILURES.get(exc.exit_code, 'scan_failed'))
    return parse_snapshot(wire)
