"""Classify bounded process-snapshot data; never enumerate, launch or admit.

The future contained worker must bound collection time and retained bytes before
calling this parser. A clear snapshot is only process evidence, not a stopped
watcher verdict: stable root/mutex evidence and revalidation are still required.
Command lines remain internal and are never included in the returned evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import PureWindowsPath
import re

MAX_BYTES = 1024 * 1024
MAX_ROWS = 4096
MAX_COMMAND_LINE = 8192
_IMAGES = frozenset({"python.exe", "pythonw.exe", "py.exe"})
_MARKER = re.compile(r"(?:scripts\.)?cbz_watcher(?:[._-][^\s\\/]*)?", re.IGNORECASE)
_FLAGS = re.compile(r"-[bBdEiIOPqRsSuvx]+")
_SELECTOR = re.compile(r"-(?:[23](?:\.\d+)*(?:-(?:32|64))?|V:[\w./-]+)")


class _EvidenceRefused(ValueError):
    """Fixed internal diagnostic; no raw process data escapes the parser."""


@dataclass(frozen=True)
class ScanEvidence:
    """One logical watcher match may supply a PID, never ownership authority."""

    kind: str
    pid: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class _Match:
    pid: int
    image: str
    parent_pid: int | None
    target: tuple[str, str]


def _windows_argv(command_line: str) -> tuple[str, ...]:
    """Use Windows quoting rules and release the shell-allocated array finally."""
    if os.name != "nt":
        raise _EvidenceRefused("tokenization_unavailable")
    import ctypes as C
    from ctypes import wintypes as W
    shell = C.WinDLL("shell32", use_last_error=True)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    shell.CommandLineToArgvW.argtypes = [W.LPCWSTR, C.POINTER(C.c_int)]
    shell.CommandLineToArgvW.restype = C.POINTER(W.LPWSTR)
    kernel.LocalFree.argtypes = [W.HLOCAL]
    kernel.LocalFree.restype = W.HLOCAL
    count = C.c_int()
    args = shell.CommandLineToArgvW(command_line, C.byref(count))
    if not args:
        raise _EvidenceRefused("tokenization_failed")
    try:
        if not 0 < count.value <= MAX_COMMAND_LINE + 1:
            raise _EvidenceRefused("tokenization_failed")
        return tuple(args[index] for index in range(count.value))
    finally:
        if kernel.LocalFree(C.cast(args, W.HLOCAL)):
            raise _EvidenceRefused("tokenization_failed")


def _execution(argv: tuple[str, ...], image: str) -> tuple[str, str | None, int | None]:
    """Find Python's execution argument, conservatively refusing unknown syntax.

    Return the code token's index as well: prose/code inside -c must never be
    mistaken for a script or a suspicious marker in another argument position.
    """
    index = 1
    while index < len(argv):
        token = argv[index]
        if token == "--":
            index += 1
            return ("script", argv[index], None) if index < len(argv) else ("none", None, None)
        if token in ("-c", "-m"):
            if index + 1 >= len(argv):
                raise _EvidenceRefused("candidate_syntax_unknown")
            return ("code" if token == "-c" else "module", argv[index + 1],
                    index + 1 if token == "-c" else None)
        if token.startswith("-c") and len(token) > 2:
            return "code", token[2:], index
        if token.startswith("-m") and len(token) > 2:
            return "module", token[2:], None
        if image == "py.exe" and _SELECTOR.fullmatch(token):
            index += 1
            continue
        if token in ("-h", "-?", "--help", "--help-env", "--help-xoptions",
                     "--help-all", "-V", "-VV", "--version") or (
                image == "py.exe" and token in ("-0", "-0p", "--list", "--list-paths")):
            return "none", None, None
        if _FLAGS.fullmatch(token):
            index += 1
            continue
        if token in ("-W", "-X", "--check-hash-based-pycs"):
            if index + 1 >= len(argv):
                raise _EvidenceRefused("candidate_syntax_unknown")
            if token == "--check-hash-based-pycs" and argv[index + 1] not in ("default", "always", "never"):
                raise _EvidenceRefused("candidate_syntax_unknown")
            index += 2
            continue
        if token.startswith(("-W", "-X")) and len(token) > 2:
            index += 1
            continue
        if token.startswith("-") and token != "-":
            raise _EvidenceRefused("candidate_syntax_unknown")
        return "script", token, None
    return "none", None, None


def _candidate(command_line: str, image: str, tokenize):
    if not command_line.strip() or "\0" in command_line:
        raise _EvidenceRefused("candidate_command_line_unavailable")
    if len(command_line) > MAX_COMMAND_LINE:
        raise _EvidenceRefused("scan_command_line_limit")
    try:
        argv = tokenize(command_line)
    except _EvidenceRefused:
        raise
    except Exception:
        raise _EvidenceRefused("tokenization_failed") from None
    if (type(argv) not in (tuple, list) or not argv or not argv[0]
            or len(argv) > MAX_COMMAND_LINE + 1
            or any(type(arg) is not str or "\0" in arg for arg in argv)):
        raise _EvidenceRefused("tokenization_failed")
    mode, value, code_index = _execution(argv, image)
    if (mode == "module" and value == "scripts.cbz_watcher") or (
            mode == "script" and PureWindowsPath(value).name.casefold() == "cbz_watcher.py"):
        target = str(PureWindowsPath(value)) if mode == "script" else value
        return "definite", (mode, target)
    # Compact -mMODULE has no separate module token in argv. Its extracted
    # value must still take part in lookalike classification.
    if mode in ("module", "script") and _MARKER.fullmatch(PureWindowsPath(value).name):
        return "suspicious", None
    if any(_MARKER.fullmatch(PureWindowsPath(arg).name)
           for index, arg in enumerate(argv) if index > 0 and index != code_index):
        return "suspicious", None
    return "clear", None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _EvidenceRefused("snapshot_invalid")
        result[key] = value
    return result


def _invalid_constant(value):
    # Python's decoder accepts NaN/Infinity by default. Reject before skipping
    # noncandidate command-line fields, where a later type check is irrelevant.
    raise _EvidenceRefused("snapshot_invalid")


def _logical_matches(matches):
    # py.exe is a launcher, measured to remain alive with its Python child.
    # Collapse only the measured image pair, direct ancestry and equal target.
    # This can retain a definite child, never manufacture clear/console evidence.
    remaining = {match.pid: match for match in matches}
    for parent in matches:
        if parent.image != "py.exe":
            continue
        children = [child for child in matches
                    if child.parent_pid == parent.pid
                    and child.image in {"python.exe", "pythonw.exe"}
                    and child.target == parent.target]
        if len(children) == 1 and parent.parent_pid != children[0].pid:
            remaining.pop(parent.pid)
    return tuple(remaining.values())


def parse_snapshot(payload: bytes, *, tokenize=None) -> ScanEvidence:
    """Validate a complete normalized CIM snapshot without returning raw paths.

    Internal wire shape: {complete: true, rows: [{pid, image, command_line,
    ppid?}]}. Unavailable ancestry remains ambiguous for a launcher pair.
    Collection must explicitly attest completeness; a well-formed empty partial
    result cannot prove absence. Noncandidate command lines are deliberately
    ignored, including null/unreadable ones. tokenize is a trusted native/test
    dependency, never request-selected. This function performs no CIM query.
    """
    if type(payload) is not bytes:
        return ScanEvidence("unknown", reason="snapshot_invalid")
    if len(payload) > MAX_BYTES:
        return ScanEvidence("unknown", reason="snapshot_too_large")
    try:
        data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_invalid_constant)
        if type(data) is not dict or set(data) != {"complete", "rows"}:
            raise _EvidenceRefused("snapshot_invalid")
        if data["complete"] is not True:
            raise _EvidenceRefused("snapshot_incomplete")
        rows = data["rows"]
        if type(rows) is not list:
            raise _EvidenceRefused("snapshot_invalid")
        if len(rows) > MAX_ROWS:
            raise _EvidenceRefused("scan_row_limit")
        seen, definite, suspicious = set(), [], False
        for row in rows:
            required = {"pid", "image", "command_line"}
            if (type(row) is not dict or not required <= set(row)
                    or set(row) - required - {"ppid"}):
                raise _EvidenceRefused("snapshot_invalid")
            pid, image = row["pid"], row["image"]
            if (type(pid) is not int or not 0 <= pid < 2**32 or pid in seen
                    or type(image) is not str or not image or "\0" in image
                    or PureWindowsPath(image).name != image):
                raise _EvidenceRefused("snapshot_invalid")
            seen.add(pid)
            image = image.casefold()
            ppid = row.get("ppid")
            if ppid is not None and (type(ppid) is not int or not 0 <= ppid < 2**32):
                raise _EvidenceRefused("snapshot_invalid")
            if image not in _IMAGES:
                continue
            # CIM's noncandidate System Idle Process legitimately has PID 0;
            # a Python candidate cannot, and must never yield that identity.
            if pid == 0:
                raise _EvidenceRefused("snapshot_invalid")
            if ppid == pid:
                raise _EvidenceRefused("snapshot_invalid")
            if type(row["command_line"]) is not str:
                raise _EvidenceRefused("candidate_command_line_unavailable")
            kind, target = _candidate(row["command_line"], image, _windows_argv if tokenize is None else tokenize)
            if kind == "definite":
                definite.append(_Match(pid, image, ppid, target))
            elif kind == "suspicious":
                suspicious = True
        definite = _logical_matches(definite)
        if suspicious or len(definite) > 1:
            return ScanEvidence("suspicious", reason="scan_ambiguous")
        if definite:
            return ScanEvidence("definite", pid=definite[0].pid)
        return ScanEvidence("clear")
    except _EvidenceRefused as exc:
        return ScanEvidence("unknown", reason=str(exc))
    except Exception:
        return ScanEvidence("unknown", reason="snapshot_invalid")
