"""M6a single-flight display observations, never an admission capability.

All potentially blocking root/native/scan/recheck operations run in one worker.
Timeouts discard late results but retain the worker slot until actual exit.
Only request threads compute cache age; no background polling is started.
"""
from __future__ import annotations

from datetime import datetime, timezone
import threading
import time

from .watcher_collect import collect_scan
from .watcher_mutex import WatchRootRefused, probe_mutex, read_watch_root, recheck_watch_root

BUDGET_SECONDS = 5.0
CACHE_SECONDS = 5.0


def unknown(reason='observation_unavailable') -> dict:
    """The fixed, path-free 12-key DTO when no completed evidence is available."""
    return dict(state='unknown', owner='unverified', pid=None, job_id=None,
                display_command=None, identity_key=None, scan_ok=False,
                observed_at=None, observed_via=[], cached=False, age_ms=None, reason=reason)


def observe(deadline, cancelled, *, source=None, root_reader=read_watch_root,
            mutex_probe=probe_mutex, scanner=collect_scan, recheck=recheck_watch_root) -> dict:
    """Compose fresh evidence inside the bounded worker, rechecking root last.

    No trusted console-ownership snapshot exists in M6a: a process match is
    external, never adopted by PID. Missing/incomplete evidence wins over every
    stopped projection. Native primitives close their own handles finally.
    """
    result = unknown()
    try:
        root = root_reader(source)
        mutex = mutex_probe(root)
        scan = scanner(deadline, cancelled)
        recheck(root)
        result.update(identity_key=root.mutex_name, observed_via=['watch_root', 'mutex', 'cim'],
                      scan_ok=scan.kind != 'unknown')
        if mutex.status == 'unknown' or scan.kind == 'unknown':
            result['reason'] = mutex.reason if mutex.status == 'unknown' else scan.reason
        elif scan.kind == 'definite':
            result.update(state='running', owner='external', pid=scan.pid, reason=None)
        elif mutex.status == 'present' or scan.kind == 'suspicious':
            result.update(state='unverified', reason=scan.reason or 'mutex_unattributed')
        elif mutex.status == 'absent' and scan.kind == 'clear':
            result.update(state='stopped', owner='none', reason=None)
    except WatchRootRefused as exc:
        result['reason'] = str(exc)
    except Exception:
        result['reason'] = 'observation_failed'
    return result


class WatcherObserver:
    """One worker and five-second completed display cache per console.

    Saturated callers return immediately. The first caller waits at most the
    monotonic deadline; a blocked root lookup cannot add more workers, and a
    delayed result cannot refresh the cache. Shutdown retains ownership until
    the actual worker exits rather than claiming a thread was cancelled.
    """

    def __init__(self, *, source=None, operation=observe, clock=time.monotonic,
                 utcnow=lambda: datetime.now(timezone.utc).isoformat(), budget=BUDGET_SECONDS):
        self.source, self.operation, self.clock, self.utcnow = source, operation, clock, utcnow
        if not 0 < budget <= BUDGET_SECONDS:
            raise ValueError('Invalid observation budget')
        self.budget = budget
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._cache = None
        self._at = None

    def _cached(self, now):
        if self._cache is not None and 0 <= now - self._at < CACHE_SECONDS:
            return {**self._cache, 'observed_via': list(self._cache['observed_via']),
                    'cached': True, 'age_ms': int((now - self._at) * 1000)}
        return None

    def get(self) -> dict:
        """Return a new observation, a recent display cache, or honest unknown."""
        with self._lock:
            if self._cancel.is_set():
                return unknown()
            now = self.clock()
            cached = self._cached(now)
            if cached is not None:
                return cached
            if self._thread is not None and self._thread.is_alive():
                return unknown('observation_in_progress')
            deadline = now + self.budget
            completed = threading.Event()
            holder = []
            self._thread = threading.Thread(target=self._run, args=(deadline, completed, holder),
                                            name='watcher-observation', daemon=True)
            try:
                self._thread.start()
            except Exception:
                # Retain a possibly born thread; it is never replaced if alive.
                return unknown('observation_failed')
        completed.wait(max(0, deadline - self.clock()))
        with self._lock:
            if holder and self.clock() < deadline and not self._cancel.is_set():
                return {**holder[0], 'observed_via': list(holder[0]['observed_via'])}
        return unknown('observation_timeout')

    def _run(self, deadline, completed, holder):
        try:
            try:
                result = self.operation(deadline, self._cancel, source=self.source)
            except Exception:
                result = unknown('observation_failed')
            with self._lock:
                timestamp = self.utcnow()
                if self.clock() < deadline and not self._cancel.is_set():
                    result = {**result, 'observed_at': timestamp, 'age_ms': 0, 'cached': False}
                    self._cache, self._at = result, self.clock()
                    holder.append(result)
        except Exception:
            pass
        finally:
            completed.set()

    def close(self, timeout=2.0) -> bool:
        """Stop new observations and request owned-helper cleanup; bounded wait."""
        with self._lock:
            self._cancel.set()
            thread = self._thread
        if thread is not None and thread.ident is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def wait_closed(self):
        """Retain the console guard until actual worker/native cleanup completes."""
        self.close(0)
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join()
