"""Trusted fresh watcher-absence gates; no browser value or display DTO is authority.

They serve the watcher's own start and a normal run of a library writer in
ABSENCE_WRITERS (the tag push and library maintenance), which must not run
beside the watcher.

Admission uses the server's shared observer. A runner owns a separate observer
and retains its claim until that observer's actual cleanup settles. These gates
do not register the watcher tool, reconstruct seals or grant ledger compatibility.
"""
from __future__ import annotations

from .launch_spec import WatcherStartBinding, WatcherStopBinding
from .store import JobRefused
from ..watcher_observer import FreshObservationRefused, FreshWatcherAbsence, WatcherObserver


def binding_for(request, seal) -> WatcherStartBinding:
    """Require registry-owned service classification and exact v2/v3 policy."""
    if (request.tool_id != 'watcher' or request.kind != 'service'
            or request.readonly is not False or request.dry_run is not False
            or list(request.effects) != ['service'] or seal.get('version') not in (2,3)
            or type(seal.get('version')) is not int
            or type(seal.get('arguments')) is not list
            or seal.get('arguments', [])[:4] != ['-X', 'utf8', '-m', 'scripts.cbz_watcher']
            or seal.get('outcome_id') != 'watcher-exit-v1'):
        raise JobRefused('INVALID_WATCHER_START_REQUEST')
    if seal['version'] == 3:
        WatcherStopBinding.from_document(seal.get('watcher_stop'))
        if seal.get('stop_policy') != 'watcher-graceful-v1':
            raise JobRefused('INVALID_WATCHER_START_REQUEST')
    elif 'watcher_stop' in seal or seal.get('stop_policy') != 'wait':
        raise JobRefused('INVALID_WATCHER_START_REQUEST')
    return WatcherStartBinding.from_document(seal.get('watcher_start'))


# Library writers that must not run beside the watcher. A normal (not dry)
# run takes the same fresh absence proof as the watcher's own start, bound to
# the watch root read at admission. A dry run never observes.
ABSENCE_WRITERS = frozenset({'tag_push', 'maintenance'})


def writer_binding(observer) -> WatcherStartBinding:
    """Bind a library writer's admission to the watch root as it is now."""
    observer = require_observer(observer)
    try:
        return observer.bind_root().binding
    except FreshObservationRefused as exc:
        raise JobRefused('WATCHER_RUNNING:' + str(exc)) from None
    except Exception:
        raise JobRefused('WATCHER_RUNNING:observation_failed') from None


def require_observer(observer) -> WatcherObserver:
    """Accept only the internal bounded observer, never a bool, DTO or callback name."""
    if type(observer) is not WatcherObserver:
        raise JobRefused('WATCHER_RUNNING:observation_unavailable')
    return observer


def fresh_proof(observer, binding) -> FreshWatcherAbsence:
    """Run a new bounded attempt; hide exception text behind fixed diagnostics."""
    observer = require_observer(observer)
    try:
        proof = observer.fresh_absence(binding)
    except FreshObservationRefused as exc:
        raise JobRefused('WATCHER_RUNNING:' + str(exc)) from None
    except Exception:
        raise JobRefused('WATCHER_RUNNING:observation_failed') from None
    if type(proof) is not FreshWatcherAbsence:
        raise JobRefused('WATCHER_RUNNING:watcher_evidence_invalid')
    return proof


def consume(proof, binding) -> None:
    """Burn the one-use proof at the final use site, including its deadline check."""
    if type(proof) is not FreshWatcherAbsence:
        raise JobRefused('WATCHER_RUNNING:watcher_evidence_invalid')
    try:
        proof.consume(binding)
    except FreshObservationRefused as exc:
        raise JobRefused('WATCHER_RUNNING:' + str(exc)) from None
    except Exception:
        raise JobRefused('WATCHER_RUNNING:observation_failed') from None
