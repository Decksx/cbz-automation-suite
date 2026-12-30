"""The desktop launcher starts the server outside its own job object.

Windows can put a program started from the desktop into a job object. The
server inherited it and its parent-in-job gate then refused every job launch
("started from a restricted shell"), even from the CBZ Console shortcut
(2026-12-30). Each case runs in a fresh process that puts itself in a real
job object, then starts a child through the launcher and asks the child
whether it is in a job.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="job objects are Windows-only")


def _this_process_in_job() -> bool:
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    r = wintypes.BOOL()
    assert k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(r))
    return bool(r.value)


# Leaving a job needs every job above it to allow breakaway too. GitHub's
# Windows runners already run the suite inside a job, so a child can never
# end up outside every job there; the "outside" cases only mean something
# when the test process itself starts outside one (2026-12-30, CI on #317).
needs_no_outer_job = pytest.mark.skipif(os.name == "nt" and _this_process_in_job(),
                                        reason="the test process is already inside a job object")

APPS = Path(__file__).resolve().parents[2] / "apps"

_CHILD = r"""
import ctypes
from ctypes import wintypes
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.GetCurrentProcess.restype = wintypes.HANDLE
k.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
r = wintypes.BOOL()
assert k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(r))
print("IN_JOB" if r.value else "NOT_IN_JOB")
"""

_PARENT = r"""
import ctypes, json, subprocess, sys
from ctypes import wintypes
args = json.loads(sys.argv[1])
sys.path.insert(0, args["apps"])
import web_console

k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateJobObjectW.restype = wintypes.HANDLE
k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
k.GetCurrentProcess.restype = wintypes.HANDLE
k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]

class BASIC(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]

class IO(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

class EXTENDED(ctypes.Structure):
    _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]

if args["job"]:
    job = k.CreateJobObjectW(None, None)
    info = EXTENDED()
    # 0x2000 KILL_ON_JOB_CLOSE, as a shell's job may be; 0x800 BREAKAWAY_OK.
    info.Basic.LimitFlags = 0x2000 | (0x800 if args["breakaway_ok"] else 0)
    assert k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)), ctypes.get_last_error()
    assert k.AssignProcessToJobObject(job, k.GetCurrentProcess()), ctypes.get_last_error()

proc = web_console._popen_outside_job([sys.executable, "-c", args["child"]], creationflags=0,
                                      stdout=subprocess.PIPE, text=True)
out, _ = proc.communicate(timeout=60)
print(out.strip())
"""


def _child_job_state(job: bool, breakaway_ok: bool = False) -> str:
    args = {"apps": str(APPS), "child": _CHILD, "job": job, "breakaway_ok": breakaway_ok}
    done = subprocess.run([sys.executable, "-c", _PARENT, json.dumps(args)],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip().splitlines()[-1]


@needs_no_outer_job
def test_the_server_leaves_a_job_that_allows_breakaway():
    assert _child_job_state(job=True, breakaway_ok=True) == "NOT_IN_JOB"


def test_a_job_that_forbids_breakaway_still_starts_the_server():
    # Unchanged behaviour: the server starts, inside the job, and its own
    # parent-in-job gate keeps refusing launches.
    assert _child_job_state(job=True, breakaway_ok=False) == "IN_JOB"


@needs_no_outer_job
def test_outside_any_job_nothing_changes():
    assert _child_job_state(job=False) == "NOT_IN_JOB"
