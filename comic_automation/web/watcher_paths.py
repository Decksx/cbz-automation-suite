"""Effective watcher paths without turning omitted options into emitted argv.

M6b preserves Tk's omission of blank optional paths. The parser still chooses
real destinations, so its active path defaults need the same policy as explicit
values. This trusted registry building block does not discover roots, import a
parser, seal files or enable launch. Call it only with resolved schema values
and a freshly constructed, source-checked parser, INSIDE the bounded registry
worker: path checks may block and must not run in the HTTP/admission thread.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping

from .argv import _active
from .path_policy import PathRefused, check_path
from .tool_schema import Tool


def check_watcher_paths(tool: Tool, values: Mapping[str, Any],
                        parser: argparse.ArgumentParser,
                        paths: Mapping[str, tuple[str, ...]], **fs) -> dict[str, Any]:
    """Validate active schema paths, including omitted trusted parser defaults.

    Return a fresh mapping with only explicit paths normalised. An omitted
    value stays None so emit_argv cannot add its flag. Inactive destinations
    are never inspected, matching the watcher's feature switches. Only paths
    exposed by this schema are considered; CLI-only defaults are not added to
    M6b's path roles. Missing or malformed active defaults fail closed.

    The parser and values are internal dependencies, never browser input.
    This is a point-in-time allowlist check, not source/root consistency,
    native absence evidence or protection against later path replacement.
    """
    if tool.id != "watcher" or tool.module != "scripts.cbz_watcher":
        raise ValueError("Watcher schema required")
    checked = dict(values)
    for param in tool.params:
        if param.type != "path" or not _active(param, values):
            continue
        explicit = values[param.key] is not None
        value = values[param.key] if explicit else parser.get_default(param.key)
        # The watcher's parser uses Path for these arguments. Accept Path or
        # string without resolving aliases; check_path must see their spelling.
        if isinstance(value, Path):
            value = str(value)
        role = param.get("role")
        try:
            normalised = check_path(value, role, tuple(paths.get(role, ())),
                                    must_exist=bool(param.get("must_exist")),
                                    kind=param.get("kind"), **fs)
        except PathRefused as exc:
            exc.key = param.key
            raise
        if explicit:
            checked[param.key] = normalised
    return checked
