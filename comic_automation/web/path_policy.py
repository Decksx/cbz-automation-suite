"""Path allowlist for tool parameters (M4b contract §1, docs/web_console_m4b_contract.md).

Every ``type: path`` parameter must name a Windows-absolute path under one of
the configured roots for its ``role``, reached without any reparse point and
spelled the way the filesystem spells it. The check runs at admission and again
when the launch registry reconstructs a command.

Accepted limitation (documented in the contract): this is a point-in-time check.
A folder replaced by a junction between the check and the tool's own open is
not detected; that is the same check-to-use window the runner accepts for its
sources. What this module does guarantee is that reparse evidence already
present when it checks is refused, never resolved and accepted.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import PureWindowsPath
from typing import Any, Callable, Mapping

from .tool_schema import Tool

FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE = re.compile(r"[A-Za-z]:\\")


class PathRefused(ValueError):
    """A path parameter was refused; ``code`` is the stable refusal code."""

    def __init__(self, code: str, detail: str = "", key: str | None = None):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.key = key  # the schema parameter, set by check_paths so a preview can place the error


def _anchor_and_parts(value: str) -> tuple[str, list[str]]:
    """Split a normalised absolute path into its root anchor and components.

    Only drive-qualified (``X:\\``) and UNC (``\\\\server\\share\\``) anchors are
    Windows-absolute for this policy. Everything else is refused before any
    filesystem access, so a relative spelling can never be joined to a cwd.
    """
    if value.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
        raise PathRefused("PATH_NOT_ABSOLUTE", "device and namespace paths are not accepted")
    pure = PureWindowsPath(value)
    if not pure.is_absolute():
        # Covers relative, root-relative ('\\folder') and drive-relative ('X:folder').
        raise PathRefused("PATH_NOT_ABSOLUTE", value)
    anchor = pure.anchor
    if not (_DRIVE.fullmatch(anchor) or (anchor.startswith("\\\\") and anchor.count("\\") >= 4)):
        raise PathRefused("PATH_NOT_ABSOLUTE", value)
    return anchor, list(pure.parts[1:])


def normalise(value: Any) -> tuple[str, str, list[str]]:
    """Validate the spelling and return (normalised path, anchor, components).

    Refuses control characters, an alternate-data-stream colon anywhere after
    the drive letter, and components ending in a dot or space. Windows strips
    those, so the spelling would alias a different name than the one checked.
    """
    if not isinstance(value, str) or not value or _CONTROL.search(value):
        raise PathRefused("PATH_INVALID", "not a non-empty string without control characters")
    anchor, _ = _anchor_and_parts(value)
    if ":" in value[len(anchor):] or (len(anchor) > 3 and ":" in value):
        raise PathRefused("PATH_INVALID", "':' after the drive letter names an alternate data stream")
    normalised = os.path.normpath(value) if os.name == "nt" else str(PureWindowsPath(value))
    anchor, parts = _anchor_and_parts(normalised)
    if any(p.endswith((".", " ")) for p in parts):
        raise PathRefused("PATH_ALIAS", "a component ends in a dot or space")
    return normalised, anchor, parts


def walk_components(anchor: str, parts: list[str], *,
                    lstat: Callable[[str], os.stat_result] = os.lstat,
                    listdir: Callable[[str], list[str]] = os.listdir) -> bool:
    """Check every existing component from the anchor down; return True if all exist.

    A component carrying FILE_ATTRIBUTE_REPARSE_POINT refuses the whole path,
    even when its target would resolve to the same spelling or another allowed
    root: the policy never follows reparse points. A component that cannot be
    examined for any reason other than not existing is indeterminate, never
    treated as safe. Each existing component's spelling must equal (ignoring
    case) its entry in the parent listing, which refuses 8.3 short names.
    """
    current = anchor
    for part in parts:
        parent, current = current, os.path.join(current, part)
        try:
            info = lstat(current)
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise PathRefused("PATH_INDETERMINATE", f"{current}: {exc.__class__.__name__}") from exc
        if getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(info.st_mode):
            raise PathRefused("PATH_REPARSE_REFUSED", current)
        try:
            names = listdir(parent)
        except OSError as exc:
            raise PathRefused("PATH_INDETERMINATE", f"{parent}: {exc.__class__.__name__}") from exc
        if part.casefold() not in {n.casefold() for n in names}:
            raise PathRefused("PATH_ALIAS", f"{part!r} is not how {parent} lists it")
    return True


def _under(path: str, root: str) -> bool:
    p, r = os.path.normcase(path), os.path.normcase(root)
    try:
        return os.path.commonpath([p, r]) == r
    except ValueError:  # different drives
        return False


def check_path(value: Any, role: str, roots: tuple[str, ...], *, must_exist: bool = False,
               kind: str | None = None, **fs) -> str:
    """Check one path parameter value against its role's roots; return the normalised path."""
    path, anchor, parts = normalise(value)
    if not roots:
        raise PathRefused(f"PATH_ROLE_EMPTY:{role}")
    allowed = [normalise(root)[0] for root in roots]
    if not any(_under(path, root) for root in allowed):
        raise PathRefused(f"PATH_OUTSIDE_ROOTS:{role}", path)
    # No separate walk of the roots: the value is under a root, so this walk
    # passes through every root component too. A root replaced by a junction is
    # refused here, on every check, not only at config load. (A separate root
    # walk was tried and proved unreachable by mutation, so it was removed.)
    exists = walk_components(anchor, parts, **fs)
    if must_exist and not exists:
        raise PathRefused("PATH_MISSING", path)
    if exists and kind in ("dir", "file"):
        info = fs.get("lstat", os.lstat)(path)
        if (kind == "dir") != stat.S_ISDIR(info.st_mode):
            raise PathRefused(f"PATH_KIND:{kind}", path)
    return path


def check_paths(tool: Tool, values: Mapping[str, Any], paths: Mapping[str, tuple[str, ...]], **fs) -> dict[str, Any]:
    """Return ``values`` with every path parameter checked and normalised.

    Runs after ``argv.resolve_params``; the returned mapping is what
    ``build_argv`` emits and what the seal records.
    """
    checked = dict(values)
    for param in tool.params:
        if param.type != "path" or checked.get(param.key) is None:
            continue
        role = param.get("role")
        try:
            checked[param.key] = check_path(checked[param.key], role, tuple(paths.get(role, ())),
                                            must_exist=bool(param.get("must_exist")), kind=param.get("kind"), **fs)
        except PathRefused as exc:
            exc.key = param.key
            raise
    return checked
