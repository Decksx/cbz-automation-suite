"""Owned parent transport for fresh parsed watcher argv; no launch authority.

Call inside the observer's bounded registry slot with trusted sealed inputs.
The byte collector retains job/reader/handle ownership until cleanup settles.
The returned namespace still needs schema/omission/path policy and exact argv
re-emission; duplicate models are intentionally left to canonicalisation.
"""
import json
from pathlib import Path
import re
import secrets
import time

from .jobs import win32
from .launch_registry import PREFIX
from .watcher_collect import _CaptureFailed, _collect_output
from .watcher_defaults import MAX_BYTES, checked_arguments, checked_parsed
from .watcher_defaults_collect import _unique


class ParsedRefused(RuntimeError):
    """Fixed diagnostic only; helper stderr and private exception text never escape."""


def _launch(interpreter, environment, cwd, expected, arguments):
    job_id = '0' + ''.join(secrets.choice('0123456789ABCDEFGHJKMNPQRSTVWXYZ') for _ in range(25))
    return win32.launch(job_id, interpreter,
        [*PREFIX, '-m', 'comic_automation.web.watcher_defaults',
         '--source-sha256', expected, '--arguments-json', json.dumps(arguments, ensure_ascii=True)],
        cwd=cwd, environment=dict(environment))


def collect_parsed(interpreter: Path, environment, cwd: Path, expected: str, arguments,
                   deadline, cancelled, *, launch=None, clock=time.monotonic) -> dict:
    """Require settled exit0 and one exact typed object in the shared deadline.

    Snapshot argv before birth. Input selection is trusted registry code, never
    a request callback. Even valid output refuses after nonzero exit, timeout,
    overflow, cancellation or invalid/duplicate keys. No filesystem path checks
    or schema canonicalisation are implied by successful transport.
    """
    if (not isinstance(interpreter, Path) or not interpreter.is_absolute()
            or not isinstance(cwd, Path) or not cwd.is_absolute()
            or not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected)):
        raise ParsedRefused('parsed_input_invalid')
    try:
        arguments = list(checked_arguments(arguments))
    except ValueError:
        raise ParsedRefused('parsed_input_invalid') from None
    try:
        wire = _collect_output(deadline, cancelled, limit=MAX_BYTES, clock=clock,
            launch=launch or (lambda: _launch(interpreter, environment, cwd, expected, arguments)))
    except _CaptureFailed as exc:
        reason = ('parsed_timeout' if exc.reason == 'observation_timeout' else
                  'parsed_output_limit' if exc.reason == 'snapshot_too_large' else 'parsed_failed')
        raise ParsedRefused(reason) from None
    except Exception:
        raise ParsedRefused('parsed_failed') from None
    try:
        value = checked_parsed(json.loads(wire.decode('utf-8'), object_pairs_hook=_unique))
    except (ValueError, UnicodeError, RecursionError):
        raise ParsedRefused('parsed_invalid') from None
    if cancelled.is_set() or clock() >= deadline:
        raise ParsedRefused('parsed_timeout')
    return value
