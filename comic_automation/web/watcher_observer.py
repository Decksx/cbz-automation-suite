"""Single-flight display, fresh absence proof and bounded preview-root inputs.

All potentially blocking root/native/scan/recheck operations run in one worker.
Timeouts discard late results but retain the worker slot until actual exit.
GET's cache is display-only. The private start integration may request a new
observation and consume its bounded proof once; ledger compatibility and final
pre-birth checking remain separate. No background polling is started.
"""
from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
import threading
import time

from .jobs.launch_spec import WatcherStartBinding
from .jobs.store import JobRefused
from .config import WATCHER_SOURCE
from .watcher_collect import collect_scan
from .watcher_mutex import WatchRoot, WatchRootRefused, probe_mutex, read_watch_root, recheck_watch_root
from .watcher_candidate import CandidateRefused

BUDGET_SECONDS = 5.0
CACHE_SECONDS = 5.0
_FRESH_ISSUER = object()
_OBSERVATION_KEYS = frozenset({'state', 'owner', 'pid', 'job_id', 'display_command',
    'identity_key', 'scan_ok', 'observed_at', 'observed_via', 'cached', 'age_ms', 'reason'})
_FRESH_REASONS = frozenset({'observation_unavailable', 'observation_in_progress',
    'observation_failed', 'observation_timeout', 'watcher_binding_invalid',
    'watcher_root_changed', 'watcher_not_absent', 'watcher_evidence_invalid',
    'watcher_evidence_expired', 'watcher_evidence_used', 'watcher_root_unavailable',
    'watcher_preview_failed'})


@dataclass(frozen=True)
class PreviewWatchRoot:
    """Internal preview input, not native absence evidence or a launch capability.

    Only watch_folder is the approved preview display field. The typed binding
    and source filename remain internal to seal construction. File sealing and
    admission reconstruction are separate; this snapshot cannot authorize start.
    """
    binding: WatcherStartBinding
    watch_folder: str
    source: Path | None = None


class FreshObservationRefused(RuntimeError):
    """Fixed diagnostic for bounded observation/root input, never raw exceptions."""
    def __init__(self, reason):
        if reason not in _FRESH_REASONS:
            raise ValueError('Invalid fresh observation reason')
        super().__init__(reason)


def _binding_fingerprint(binding):
    """Validate/copy the sealed fingerprint without discovering or statting a root."""
    try:
        if type(binding) is not WatcherStartBinding:
            raise ValueError
        document = binding.document()
        return tuple(document['root_identity']), document['identity_key']
    except Exception:
        raise FreshObservationRefused('watcher_binding_invalid') from None


class FreshWatcherAbsence:
    """Opaque one-attempt native evidence, issued only by fresh_absence().

    consume() must run at its use site before committing admission or attempting
    birth. It returns False (native absence) exactly once for the same binding,
    before the observation deadline and before observer shutdown. This is not
    ledger compatibility, console ownership or permission for other tool types.
    It has no JSON decoder; a displayed DTO cannot be converted into this proof.
    """
    def __init__(self, issuer, fingerprint, issued_at, deadline, clock, cancelled):
        if issuer is not _FRESH_ISSUER:
            raise TypeError('Fresh observation issuer required')
        self._fingerprint, self._issued_at, self._deadline = fingerprint, issued_at, deadline
        self._clock, self._cancelled = clock, cancelled
        self._lock, self._used = threading.Lock(), False

    def consume(self, binding: WatcherStartBinding) -> bool:
        """Consume one matching, unexpired proof; an unsuccessful attempt burns it too."""
        with self._lock:
            if self._used:
                raise FreshObservationRefused('watcher_evidence_used')
            self._used = True
            if self._cancelled.is_set():
                raise FreshObservationRefused('observation_unavailable')
            if _binding_fingerprint(binding) != self._fingerprint:
                raise FreshObservationRefused('watcher_root_changed')
            if not self._issued_at <= self._clock() < self._deadline:
                raise FreshObservationRefused('watcher_evidence_expired')
            return False


def unknown(reason='observation_unavailable') -> dict:
    """The fixed, path-free 12-key DTO when no completed evidence is available."""
    return dict(state='unknown', owner='unverified', pid=None, job_id=None,
                display_command=None, identity_key=None, scan_ok=False,
                observed_at=None, observed_via=[], cached=False, age_ms=None, reason=reason)


def observe(deadline, cancelled, *, source=None, root_reader=read_watch_root,
            mutex_probe=probe_mutex, scanner=collect_scan, recheck=recheck_watch_root,
            ownership=None) -> dict:
    """Compose fresh evidence inside the bounded worker, rechecking root last.

    Only the trusted ownership reader can attribute a process to this console.
    Missing/incomplete evidence wins over a stopped projection. Native query
    handles close inside the reader; no control capability enters the DTO.
    """
    result = unknown()
    try:
        root = root_reader(source)
        mutex = mutex_probe(root)
        scan = scanner(deadline, cancelled)
        owned, refusal = None, None
        if ownership is not None and mutex.status != 'unknown' and scan.kind != 'unknown':
            try:
                owned = ownership.read(root, scan, deadline, cancelled)
            except CandidateRefused as exc:
                # Diagnostics from private files/native calls stay internal.
                refusal = str(exc)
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
        if owned is not None:
            result.update(state='running', owner='console', pid=owned.bound.candidate.child.pid,
                          job_id=owned.bound.candidate.job_id, reason=None)
        elif refusal is not None:
            # A definite different PID remains external. An incomplete or
            # stale candidate cannot attribute this process or prove absence.
            if not (refusal == 'ownership_scan_mismatch' and scan.kind == 'definite'):
                result.update(state='unverified', owner='unverified', reason='console_owner_unverified')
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
    root_reader/root_recheck are trusted dependencies for root-only preview
    mode; operation retains its own observation dependencies. No method accepts
    request-selected paths, callbacks or freshness flags through its public
    display/fresh/root methods. _prepare_registry is a private trusted-code
    seam for bounded file/root composition, never a request callback decoder.
    ownership is a trusted reader from build_observer; it runs in this same
    worker and changes display attribution without issuing admission rights.
    """

    def __init__(self, *, source=None, operation=observe, clock=time.monotonic,
                 utcnow=lambda: datetime.now(timezone.utc).isoformat(), budget=BUDGET_SECONDS,
                 root_reader=read_watch_root, root_recheck=recheck_watch_root, ownership=None):
        self.source, self.operation, self.clock, self.utcnow = source, operation, clock, utcnow
        self.root_reader, self.root_recheck = root_reader, root_recheck
        if ownership is not None:
            from .watcher_ownership import OwnershipReader
            if type(ownership) is not OwnershipReader:
                raise TypeError('Trusted ownership reader required')
        self.ownership = ownership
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
            try:
                _, deadline, completed, holder = self._start_locked()
            except FreshObservationRefused as exc:
                return unknown(str(exc))
        return self._wait_snapshot(deadline, completed, holder)

    def _start_locked(self, *, root_only=False, registry_operation=None):
        """Reserve the common worker while _lock is held; never queue or replace live work."""
        if self._cancel.is_set():
            raise FreshObservationRefused('observation_unavailable')
        if self._thread is not None and self._thread.is_alive():
            raise FreshObservationRefused('observation_in_progress')
        started = self.clock()
        deadline = started + self.budget
        completed, holder = threading.Event(), []
        try:
            target = self._run_root if root_only else self._run
            args = (deadline, completed, holder)
            if registry_operation is not None:
                target, args = self._run_prepared, (*args, registry_operation)
            self._thread = threading.Thread(target=target, args=args,
                                            name='watcher-observation', daemon=True)
            self._thread.start()
        except Exception:
            # A start exception may follow native thread birth. Its slot stays
            # reserved until the thread actually exits, for both consumers.
            raise FreshObservationRefused('observation_failed') from None
        return started, deadline, completed, holder

    def _prepare_registry(self, operation):
        """Private trusted registry seam; never pass a request-selected callable.

        All registry I/O belongs to operation(deadline, cancelled), including
        hashing and the final root recheck. This shares display/fresh/root's
        slot, ignores its cache, and never replaces a timed-out live worker.
        """
        if not callable(operation):
            raise TypeError('Trusted registry operation required')
        with self._lock:
            started, deadline, completed, holder = self._start_locked(registry_operation=operation)
        completed.wait(max(0, deadline - self.clock()))
        with self._lock:
            if self._cancel.is_set():
                raise FreshObservationRefused('observation_unavailable')
            if not holder or not started <= self.clock() < deadline:
                raise FreshObservationRefused('observation_timeout')
            value, error = holder[0]
            if error is not None:
                raise error
            return value

    def _run_prepared(self, deadline, completed, holder, operation):
        """Run trusted registry composition without publishing a display DTO."""
        try:
            value, error = None, None
            try:
                value = operation(deadline, self._cancel)
            except (JobRefused, FreshObservationRefused) as exc:
                error = exc
            except Exception:
                error = FreshObservationRefused('watcher_preview_failed')
            with self._lock:
                if self.clock() < deadline and not self._cancel.is_set():
                    holder.append((value, error))
        finally:
            completed.set()

    def bind_root(self) -> PreviewWatchRoot:
        """Read/recheck the trusted root in the shared slot, without cache or scan.

        No caller-supplied path, operation or DTO is accepted. This supplies
        preview/seal inputs only, never mutex absence or admission authority.
        Busy/late work retains the same worker slot as display and fresh modes.
        """
        with self._lock:
            started, deadline, completed, holder = self._start_locked(root_only=True)
        completed.wait(max(0, deadline - self.clock()))
        with self._lock:
            if self._cancel.is_set():
                raise FreshObservationRefused('observation_unavailable')
            if not holder or not started <= self.clock() < deadline:
                raise FreshObservationRefused('observation_timeout')
            value, reason = holder[0]
            if reason is not None:
                raise FreshObservationRefused(reason)
            return value

    def _run_root(self, deadline, completed, holder):
        """Root-only worker: never publish into the display cache or run native scans."""
        try:
            value, reason = None, 'watcher_root_unavailable'
            try:
                root = self.root_reader(self.source)
                if (type(root) is not WatchRoot or root.source != self.source
                        or not isinstance(root.resolved, Path) or not root.resolved.is_absolute()
                        or '\0' in str(root.resolved)):
                    raise ValueError('Invalid trusted root')
                binding = WatcherStartBinding(root.identity, root.mutex_name)
                source = self.source if self.source is not None else WATCHER_SOURCE
                value = PreviewWatchRoot(binding, str(root.resolved), source)
                reason = 'watcher_root_changed'
                self.root_recheck(root)  # the final potentially blocking operation
                reason = None
            except Exception:
                value = None  # fixed reason above, never raw path/exception text
            with self._lock:
                if self.clock() < deadline and not self._cancel.is_set():
                    holder.append((value, reason))
        finally:
            completed.set()

    def _wait_snapshot(self, deadline, completed, holder):
        """Wait for this attempt's own result; an expired worker cannot publish it."""
        completed.wait(max(0, deadline - self.clock()))
        with self._lock:
            if holder and self.clock() < deadline and not self._cancel.is_set():
                return {**holder[0], 'observed_via': list(holder[0]['observed_via'])}
        return unknown('observation_timeout')

    def fresh_absence(self, binding: WatcherStartBinding) -> FreshWatcherAbsence:
        """Observe anew in the shared slot, bypassing cache, then issue one-use evidence.

        A busy slot refuses immediately even when GET has a recent stopped
        cache. No request can supply a DTO, operation, root path or freshness
        flag here. The instance's trusted operation/source supply the evidence.
        Fresh completed results may still populate the display cache.
        """
        fingerprint = _binding_fingerprint(binding)
        with self._lock:
            started, deadline, completed, holder = self._start_locked()
        try:
            result = self._wait_snapshot(deadline, completed, holder)
        except Exception:
            raise FreshObservationRefused('observation_failed') from None
        with self._lock:
            if self._cancel.is_set():
                raise FreshObservationRefused('observation_unavailable')
            now = self.clock()
            if not holder or not started <= now < deadline:
                raise FreshObservationRefused('observation_timeout')
            if type(result) is not dict or set(result) != _OBSERVATION_KEYS:
                raise FreshObservationRefused('watcher_evidence_invalid')
            if (result['state'] != 'stopped' or result['owner'] != 'none'
                    or result['scan_ok'] is not True or result['reason'] is not None):
                raise FreshObservationRefused('watcher_not_absent')
            if result['identity_key'] != fingerprint[1]:
                raise FreshObservationRefused('watcher_root_changed')
            if (any(result[key] is not None for key in ('pid', 'job_id', 'display_command'))
                    or result['observed_via'] != ['watch_root', 'mutex', 'cim']
                    or result['cached'] is not False or type(result['age_ms']) is not int
                    or result['age_ms'] != 0 or not isinstance(result['observed_at'], str)
                    or not result['observed_at']):
                raise FreshObservationRefused('watcher_evidence_invalid')
            return FreshWatcherAbsence(_FRESH_ISSUER, fingerprint, now, deadline,
                                       self.clock, self._cancel)

    def _run(self, deadline, completed, holder):
        try:
            try:
                options = {'source': self.source}
                if self.ownership is not None:
                    options['ownership'] = self.ownership
                result = self.operation(deadline, self._cancel, **options)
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


def build_observer(home, identity, *, source=WATCHER_SOURCE):
    """Bind status ownership to the server's pinned home without doing I/O.

    Candidate, command, claim and native reads occur only in the observer's
    retained worker. Runner-side fresh-absence observers remain separate.
    """
    from .watcher_candidate import CandidateReader
    from .watcher_command import CandidateCommandReader
    from .watcher_claim import RunnerClaimReader
    from .watcher_ownership import OwnershipReader
    candidates = CandidateReader(home, identity)
    ownership = OwnershipReader(CandidateCommandReader(candidates, source), RunnerClaimReader(candidates))
    return WatcherObserver(source=source, ownership=ownership)
