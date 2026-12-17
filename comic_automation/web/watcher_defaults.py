"""Fixed fresh-process watcher defaults/parsed-argv protocol; no watcher main.

Run only in the trusted interpreter/environment/cwd selected by the registry,
using -X utf8 parity. The contained parent/byte cap/deadline transport is separate.
The source is rehashed before import and after parser construction. Transitive
imports and the final check-to-import window are not frozen by this hash.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import importlib.util
import json
import logging
import logging.handlers
import os
from pathlib import Path
import re
import sys

PATH_KEYS = ("resolver_comix_root", "resolver_manga_root",
             "resolver_quarantine_root", "ai_decensor_archive_dir")
BOOL_KEYS = ("series_resolver", "resolver_refresh", "resolver_normalize_apostrophes",
             "ai_decensor", "ai_decensor_reprocess")
PARSED_KEYS = (*PATH_KEYS, *BOOL_KEYS, "resolver_threshold", "ai_decensor_models")
MAX_BYTES = 65536
MAX_PATH_CHARS = 8192
MAX_SOURCE_BYTES = 4 * 1024 * 1024


def checked_arguments(value):
    """Bound saved argv before parser execution; no shell or implicit coercion."""
    if (type(value) is not list or len(value) > 128
            or any(type(v) is not str or '\0' in v or len(v) > MAX_PATH_CHARS for v in value)
            or len(json.dumps(value, ensure_ascii=True)) > 16000):
        raise ValueError('arguments')
    return value


def checked_parsed(value):
    """Require exactly the fixed exposed namespace; CLI-only settings never escape.

    Schema/argv canonicalisation, effective path policy and admission remain
    parent responsibilities. This validates transport types, not launch intent.
    """
    if type(value) is not dict or set(value) != set(PARSED_KEYS):
        raise ValueError('parsed shape')
    for key in PATH_KEYS:
        path = value[key]
        if path is not None and (type(path) is not str or '\0' in path or len(path) > MAX_PATH_CHARS):
            raise ValueError('path')
    if any(type(value[k]) is not bool for k in BOOL_KEYS):
        raise ValueError('boolean')
    threshold = value['resolver_threshold']
    if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
        raise ValueError('threshold')
    models = value['ai_decensor_models']
    if models is not None and (type(models) is not list or not 1 <= len(models) <= 4
            or any(type(v) is not str or v not in ('black_bars', 'transparent_black', 'white_bars', 'mosaic') for v in models)):
        raise ValueError('models')
    return value


def _source_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError("source size")
    return data


def _defaults(expected: str, active: list[str], *, arguments=None) -> dict:
    """Read selected defaults or exposed parsed values, without watcher main.

    The helper is a fresh process. Reusing this function after a prior watcher
    import is refused rather than trusting cached module globals. The watcher
    may mkdir its log parent; that accepted directory-only side effect remains.
    Its eager rotating file handler is replaced BEFORE the import binds it.
    """
    source = Path.cwd() / "scripts" / "cbz_watcher.py"
    data = _source_bytes(source)
    if "scripts.cbz_watcher" in sys.modules or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("source")
    original = logging.handlers.RotatingFileHandler
    logging.handlers.RotatingFileHandler = lambda *a, **k: logging.NullHandler()
    try:
        # Import-time prints/logs cannot corrupt the protocol or leak details.
        # The parent must still cap the process pipe and reject nonzero exit.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                # find_spec can import the parent package, so install logging
                # suppression first and refuse if that populated the target.
                spec = importlib.util.find_spec("scripts.cbz_watcher")
                if (spec is None or not spec.origin or Path(spec.origin) != source
                        or "scripts.cbz_watcher" in sys.modules):
                    raise ValueError("origin")
                # Execute the checked entry bytes, never a metadata-valid stale
                # pyc after a same-size, same-mtime edit. Canonical module name
                # preserves relative imports/dataclasses and never runs main.
                module = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = module
                exec(compile(data, str(source), "exec"), module.__dict__)
                parser = module.build_argument_parser()
                namespace = None if arguments is None else parser.parse_args(checked_arguments(arguments))
                result = {}
                for key in active if namespace is None else PARSED_KEYS:
                    value = parser.get_default(key) if namespace is None else getattr(namespace, key)
                    if isinstance(value, Path):
                        value = str(value)
                    if namespace is None and value is not None and (not isinstance(value, str) or "\0" in value
                                               or len(value) > MAX_PATH_CHARS):
                        raise ValueError("default")
                    result[key] = value
                if namespace is not None:
                    checked_parsed(result)
    finally:
        logging.handlers.RotatingFileHandler = original
    if hashlib.sha256(_source_bytes(source)).hexdigest() != expected:
        raise ValueError("source")
    return result


def main(argv=None) -> int:
    """Emit one bounded UTF-8 object or fixed nonzero exit, never raw exceptions."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--active", nargs="*", choices=PATH_KEYS, default=[])
    parser.add_argument("--arguments-json")
    args = parser.parse_args(argv)
    if not re.fullmatch("[0-9a-f]{64}", args.source_sha256) or len(set(args.active)) != len(args.active):
        return 41
    try:
        arguments = None
        if args.arguments_json is not None:
            if args.active or len(args.arguments_json) > 16000:
                return 41
            arguments = checked_arguments(json.loads(args.arguments_json))
        result = _defaults(args.source_sha256, args.active, arguments=arguments)
        wire = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(wire) > MAX_BYTES:
            return 43
        sys.stdout.buffer.write(wire)
        sys.stdout.buffer.flush()
        return 0
    except Exception:
        return 42


if __name__ == "__main__":
    raise SystemExit(main())
