"""Contained fresh-defaults client for the trusted watcher registry worker.

No browser input selects interpreter/environment/cwd/keys/launch. The registry
must supply these trusted dependencies and call inside its shared bounded slot.
The common CIM byte transport owns helper/pipe/job cleanup through actual exit.
"""
import json
from pathlib import Path
import re
import secrets
import time

from .jobs import win32
from .launch_registry import PREFIX
from .watcher_collect import _CaptureFailed, _collect_output
from .watcher_defaults import MAX_BYTES, MAX_PATH_CHARS, PATH_KEYS


class DefaultsRefused(RuntimeError):
    """Fixed path-free helper failure; stderr and raw exceptions are never returned."""


def _launch(interpreter, environment, cwd, expected, active):
    job_id = '0' + ''.join(secrets.choice('0123456789ABCDEFGHJKMNPQRSTVWXYZ') for _ in range(25))
    return win32.launch(job_id, interpreter,
                        [*PREFIX, '-m', 'comic_automation.web.watcher_defaults',
                         '--source-sha256', expected, '--active', *active],
                        cwd=cwd, environment=dict(environment))


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate')
        result[key] = value
    return result


def collect_defaults(interpreter: Path, environment, cwd: Path, expected: str, active,
                     deadline, cancelled, *, launch=None, clock=time.monotonic) -> dict:
    """Require settled exit0 AND one exact defaults object within the deadline.

    Empty output (including SystemExit(0)), extra/missing/duplicate keys,
    malformed or multiple JSON documents and nonzero exits all refuse.
    Caller-selected schemas/paths/callbacks are not accepted by any HTTP route.
    A timeout cannot free the slot until native job/reader/handle cleanup settles.
    """
    active = tuple(active)
    if (not isinstance(interpreter, Path) or not interpreter.is_absolute()
            or not isinstance(cwd, Path) or not cwd.is_absolute()
            or not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected)
            or any(type(k) is not str for k in active)
            or len(active) != len(set(active)) or any(k not in PATH_KEYS for k in active)):
        raise DefaultsRefused('defaults_input_invalid')
    try:
        wire = _collect_output(deadline, cancelled, limit=MAX_BYTES, clock=clock,
            launch=launch or (lambda: _launch(interpreter, environment, cwd, expected, active)))
    except _CaptureFailed as exc:
        reason = ('defaults_timeout' if exc.reason == 'observation_timeout' else
                  'defaults_output_limit' if exc.reason == 'snapshot_too_large' else 'defaults_failed')
        raise DefaultsRefused(reason) from None
    except Exception:
        raise DefaultsRefused('defaults_failed') from None
    try:
        value = json.loads(wire.decode('utf-8'), object_pairs_hook=_unique)
        if type(value) is not dict or set(value) != set(active):
            raise ValueError('shape')
        for path in value.values():
            if path is not None and (not isinstance(path, str) or '\0' in path or len(path) > MAX_PATH_CHARS):
                raise ValueError('value')
    except (ValueError, UnicodeError):
        raise DefaultsRefused('defaults_invalid') from None
    if cancelled.is_set() or clock() >= deadline:
        raise DefaultsRefused('defaults_timeout')
    return value
