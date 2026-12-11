"""Bounded, contained read-only CIM collection; no watcher control or ledger.

Only the observer's single worker calls this module. Native birth uses JOB_LIST,
never detach/breakaway; cleanup retains that worker until the helper and its
pipe reader actually settle. HTTP deadlines do not pretend to cancel a thread.
"""
from __future__ import annotations

import os
from pathlib import Path
import secrets
import threading
import time

from .config import REPO_ROOT
from .jobs import win32
from .watcher_process import MAX_BYTES, ScanEvidence, parse_snapshot

# Stream rather than retain CIM rows in PowerShell. Any exception leaves an
# invalid/incomplete JSON document, which cannot establish an absent watcher.
CIM_SCRIPT = r'''
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$count=0; $bytes=32
[Console]::Out.Write('{"complete":true,"rows":[')
Get-CimInstance Win32_Process -ErrorAction Stop | ForEach-Object {
    $count++; if($count -gt 4096){throw 'row limit'}
    $image=$_.Name; $command=$null
    if($image -in @('python.exe','pythonw.exe','py.exe')){
        $command=$_.CommandLine
        if($null -eq $command -or $command.Length -gt 8192){throw 'candidate unavailable'}
    }
    $row=@{pid=$_.ProcessId;ppid=$_.ParentProcessId;image=$image;command_line=$command}
    $wire=ConvertTo-Json -InputObject $row -Depth 3 -Compress
    $bytes += [Text.Encoding]::UTF8.GetByteCount($wire)+1
    if($bytes -gt 1048576){throw 'byte limit'}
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
    # A private native containment name, not an admitted/registered console job.
    name = '0' + ''.join(secrets.choice('0123456789ABCDEFGHJKMNPQRSTVWXYZ') for _ in range(25))
    return win32.launch(name, executable,
                        ['-NoProfile', '-NonInteractive', '-Command', CIM_SCRIPT],
                        cwd=REPO_ROOT, environment=environment)


class _Capture:
    """Retain at most MAX_BYTES; overflow/error wakes the supervisor to kill."""

    def __init__(self, stream):
        self.stream = stream
        self.data = bytearray()
        self.bad = threading.Event()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._read, name='watcher-cim-output', daemon=True)

    def _read(self):
        try:
            while chunk := self.stream.read(4096):
                room = MAX_BYTES - len(self.data)
                self.data.extend(chunk[:room])
                if len(chunk) > room:
                    self.bad.set()
        except Exception:
            self.bad.set()
        finally:
            self.done.set()


def collect_scan(deadline: float, cancelled: threading.Event, *, launch=None,
                 clock=time.monotonic) -> ScanEvidence:
    """Collect under the observation deadline; reap before freeing single flight.

    Launch/native cleanup can itself stall. The outer observer keeps the one
    worker reserved and returns unknown to callers; it never spawns replacements
    while this helper or its output reader is unsettled. Only owned helpers are
    terminated. No raw output or exception text reaches the DTO.
    """
    if clock() >= deadline or cancelled.is_set():
        return ScanEvidence('unknown', reason='observation_timeout')
    process = (launch or _launch)()
    capture = _Capture(process.stdout)
    failed, started, zero = False, False, False
    try:
        capture.thread.start()
        started = True
        while True:
            expired = clock() >= deadline or cancelled.is_set()
            if expired or capture.bad.is_set():
                failed = True
            try:
                zero = process.active_processes() == 0
                exit_code = process.wait_root(0)
                if failed and not zero:
                    process.terminate()
                if zero and exit_code is not None and capture.done.is_set():
                    capture.thread.join()
                    if failed or exit_code != 0:
                        return ScanEvidence('unknown', reason='scan_failed')
                    return parse_snapshot(bytes(capture.data))
            except Exception:
                # Unproven cleanup retains the worker/handles for another tick.
                failed = True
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
