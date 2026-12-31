"""Claimed single-tool runner with responsive native supervision.

One dedicated host, one native birth, no unrelated process launches. All
post-birth ledger/receipt I/O runs in at most one worker, outside the polling
loop. An unsettled worker or log thread retains this object, claim and native
handles. There is deliberately no destructor/context-manager kill shortcut.
M3d owns detached spawning; main() uses M4c's production LaunchRegistry.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import math
import os
import re
import threading
import time

from .. import state_dir
from . import receipts, win32
from .launch_spec import reconstruct
from .log_service import JobLogs
from .logs import LogPump
from .store import JobRefused, JobStore, LockBusy


@dataclass(frozen=True)
class Limits:
    """Internal supervision budgets; persistence is a slow-I/O notice threshold.

    Fixtures may shorten deadlines, never extend them. A persistence delay alone
    does not invalidate proof or cancel work; actual failures remain uncertain.
    """
    poll: float = .25
    descendants: float = 10
    termination: float = 30
    drain: float = 5
    cleanup: float = 5
    persistence: float = 5
    refresh: float = 1
    # How long refresh reads may keep missing the admission lock before the
    # runner stops vouching for the job.
    refresh_lock: float = 60

    def __post_init__(self):
        for name, maximum in (("poll", .25), ("descendants", 10), ("termination", 30),
                              ("drain", 5), ("cleanup", 5), ("persistence", 5), ("refresh", 2),
                              ("refresh_lock", 60)):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= maximum:
                raise ValueError("Invalid runner budget: " + name)


class _IO:
    def __init__(self, kind, operation, now):
        self.kind, self.started = kind, now
        self.done = threading.Event()
        self.value = self.error = None
        def invoke():
            try:
                self.value = operation()
            except BaseException as exc:
                self.error = exc
            finally:
                self.done.set()
        self.thread = threading.Thread(target=invoke, name="cbz-runner-io", daemon=True)
        self.thread.start()


@dataclass(frozen=True)
class _WatcherRefresh:
    """Owned worker result; delivery is established only after its commit returns."""
    row: dict
    delivered: bool


# A refresh whose reads couldn't get the admission lock in time. They write
# nothing, so this is latency, not a failed save.
_REFRESH_DEFERRED = object()


@dataclass(frozen=True)
class _WatcherPublished:
    """Receipt publication completed after safely adopting a late intent."""
    row: dict


class Runner:
    """Live claimed ownership; call tick repeatedly or run in a dedicated host.

    registry is a trusted fixture/internal adapter, never a CLI/request option.
    A local uncertainty is sticky even if storage/logging later recovers.
    done means owned native/log/I/O activity settled and claim cleanup finished;
    it does not mean succeeded. row/phase/reason retain the actual outcome.
    """
    def __init__(self, store, claim, *, limits=Limits(), clock=time.monotonic):
        self.store, self.claim, self.limits, self.clock = store, claim, limits, clock
        self.process = self.pump = self.spec = self.io = None
        # Capture at the claim commit, before concurrent intent can advance it.
        snapshot=getattr(claim,'_claimed_snapshot',None)
        self.row = dict(snapshot) if type(snapshot) is dict else None
        self.version, self.phase, self.reason, self.done = 2, "claimed", None, False
        self.root_exit = self.zero_at = self.cleanup_at = self.terminate_at = None
        self.running_saved = self.uncertain_saved = self.published = self.terminal = False
        self.cancelled = False
        self.watcher_start_observer = None
        self.stop_launch = None
        self.stop_delivered = False
        # Live history belongs to this retained runner, never reconstructed from
        # absent artifacts after restart or reset after a failed operation.
        self.stop_attempted = False
        self.next_refresh = 0
        self.hold_after = 0
        self.refresh_deferred_since = None

    @classmethod
    def start(cls, store, job_id, nonce, *, registry=None, watcher_start_observer=None,
              limits=Limits(), clock=time.monotonic):
        """Claim once, prepare logs and revalidate before one native birth.

        A v2/v3 watcher also requires its own trusted watcher_start_observer. This
        runner owns its cleanup until actual exit; never pass a shared server
        observer. Missing fresh authority refuses, with no zero-argument fallback.
        The trusted registry must use this same observer for reconstruction;
        ownership attaches before the first reconstruction attempt.
        """
        claim = store.claim(job_id, nonce, win32.current_identity())
        owner = cls(store, claim, limits=limits, clock=clock)
        attempted = False
        try:
            command = store.read_command(claim, owner.version)
            if command.get("tool_id") == "watcher":
                # Reconstruction shares this observer's bounded worker and may
                # time out with cleanup still live. Attach ownership before its
                # first use so pre-birth refusal cannot release the claim early.
                from . import watcher_gate
                owner.watcher_start_observer = watcher_gate.require_observer(watcher_start_observer)
            owner.spec = reconstruct(command, registry)
            disk = JobLogs(store, job_id).create_writer(claim)
            # Repeat both ledger binding and registry/file checks after log setup.
            command = store.read_command(claim, owner.version)
            if store.get(job_id)["stop_requested_ms"] is not None:
                raise JobRefused("STOP_REQUESTED_BEFORE_BIRTH")
            owner.spec = reconstruct(command, registry)
            # This is separate from the server's admission observation. The
            # runner owns this observer/cleanup for its one claim; command JSON
            # cannot select it. Missing adapters refuse even if admission passed.
            arguments = owner.spec.arguments
            prepared = None
            if owner.spec.watcher_start is not None:
                from . import watcher_gate
                owner.watcher_start_observer = watcher_gate.require_observer(watcher_start_observer)
                if owner.spec.watcher_stop is not None:
                    from ..watcher_stop_launch import prepare_stop_launch
                    # Finish expensive derivation before the final native/root
                    # observation. Fence its job-directory identity at birth.
                    prepared = owner.watcher_start_observer._prepare_registry(
                        lambda deadline, cancelled: prepare_stop_launch(owner.spec, command,
                            home=store.path, identity=store.identity,
                            job_id=claim.job_id, nonce=claim.nonce))
                    arguments = prepared.arguments
                    owner.stop_launch = prepared
                proof = watcher_gate.fresh_proof(owner.watcher_start_observer, owner.spec.watcher_start)
                if prepared is None:
                    store.check_before_create(claim, owner.version)
                else:
                    store.check_before_create(claim, owner.version, job_identity=prepared.job_identity)
                watcher_gate.consume(proof, owner.spec.watcher_start)
            attempted = True
            spec = owner.spec
            owner.process = win32.launch(job_id, spec.executable, arguments,
                cwd=spec.cwd, environment=dict(spec.environment))
            owner.pump = LogPump(owner.process.stdout, disk, sticky_failure=True)
            owner.pump.start()
            owner.phase = "running"
            owner._dispatch("running", lambda: store.mark_running(claim, 2, owner.process.identity))
        except Exception as exc:
            # Only a native adapter's explicit no-birth result proves refusal
            # once native launch was attempted. Collisions remain uncertain.
            no_birth = not attempted or (isinstance(exc, win32.NativeLaunchError)
                and not exc.child_created and not isinstance(exc, win32.JobCollision))
            if owner.process is None and no_birth:
                if not attempted and owner.row is not None:
                    try:
                        current=store.get(job_id)
                        if (current['stop_requested_ms'] is not None
                                and current['state_version']==owner.version+1):
                            exception_class=type(exc).__name__
                            def finish_stop():
                                observer=owner.watcher_start_observer
                                if observer is not None and not observer.close(): observer.wait_closed()
                                from .prebirth_stop import finish_claimed_stop
                                return finish_claimed_stop(store,claim,owner.row,attempted=attempted,
                                                           pre_attempt_exception=exception_class)
                            owner.phase='stopping_before_birth'
                            owner._dispatch('prebirth_stop',finish_stop)
                            return owner
                    except Exception:
                        owner._uncertain('PREBIRTH_STOP_SETUP_FAILED')
                        return owner
                try:
                    owner.row = store.refuse_before_create(claim, 2, reason=type(exc).__name__ + ":" + str(exc))
                    owner.terminal = True
                    owner.phase = owner.row["state"]
                except Exception:
                    owner._uncertain("PREBIRTH_PERSIST_FAILED")
            else:
                if owner.process is not None and (owner.pump is None or
                        owner.pump.reader.ident is None or owner.pump.writer.ident is None):
                    owner._uncertain("LOG_PUMP_START_FAILED_AFTER_BIRTH:" + type(exc).__name__)
                    # Birth still happened: retain the exact child identity for
                    # later recovery even though no successful log start exists.
                    owner._dispatch("running", lambda: store.mark_running(claim, 2, owner.process.identity))
                else:
                    owner._uncertain("LAUNCH_OR_START_FAILED:" + type(exc).__name__)
        return owner

    def _dispatch(self, kind, operation):
        assert self.io is None
        self.io = _IO(kind, operation, self.clock())

    def _uncertain(self, reason):
        if self.reason is None:
            self.reason = reason
        self.phase = "uncertain"

    def _hold(self):
        # A failed DB operation might have committed before reporting failure.
        # Read the current version rather than guessing which generation won.
        row = self.store.get(self.claim.job_id)
        if (row["nonce"] != self.claim.nonce or row["runner_pid"] != self.claim.runner.pid
                or row["runner_created_at"] != str(self.claim.runner.created_at)
                or row["runner_session_id"] != self.claim.runner.session_id):
            raise JobRefused("RUNNER_OWNER_CHANGED")
        if row["state"] == "uncertain":
            return row
        return self.store.hold_uncertain(self.claim.job_id, self.claim.nonce, row["state_version"],
            actor=f"runner:{self.claim.runner.pid}:{self.claim.runner.created_at}", reason=self.reason)

    def _refresh(self):
        """Read/adopt/deliver in the single retained worker, never the native tick.

        V3 refresh accepts only an unchanged authenticated snapshot or the exact
        intent transition. Every other generation/state change still fences us.
        Pre-birth intent and mark_running races retain their existing uncertainty
        behavior until their separate receipt branches can prove those outcomes.
        """
        try:
            current = self.store.get(self.claim.job_id)
        except LockBusy:
            return _REFRESH_DEFERRED
        if self.spec is None or self.spec.watcher_stop is None:
            return current
        if current != self.row:
            from .stop_delivery import deliver_stop_intent
            self.stop_attempted = True
            return _WatcherRefresh(deliver_stop_intent(self.store,self.claim,self.row,self.stop_launch),True)
        from ...database import dal
        try:
            with self.store._home(job_id=self.claim.job_id), dal.connection_scope(self.store.database,readonly=True) as db:
                final = dict(self.store._claimed_row(db,self.claim,self.version,'running'))
        except LockBusy:
            return _REFRESH_DEFERRED
        if final != current:
            raise JobRefused('STOP_REFRESH_FENCED')
        return _WatcherRefresh(final,self.stop_delivered)

    def _publish(self):
        """Handle a known undispatched late intent using native/log proof in the worker."""
        row=self.row
        adopted=False
        if self.spec.watcher_stop is not None and self.store.get(self.claim.job_id)!=row:
            from .stop_undelivered import record_undelivered_exit
            row=record_undelivered_exit(self.store,self.claim,row,self.process,self.pump,
                                       attempted=self.stop_attempted)
            adopted=True
        result=receipts.publish(self.store,self.claim,row['state_version'],
                               self.process,self.pump,outcome_mapper=self.spec.outcome_mapper)
        return _WatcherPublished(row) if adopted else result

    def _finalize(self):
        """Reconcile one exact late intent without importing or overwriting old proof."""
        row=self.row
        if self.spec.watcher_stop is not None and self.store.get(self.claim.job_id)!=row:
            from .late_receipt import republish_after_late_intent
            row=republish_after_late_intent(self.store,self.claim,row,self.process,self.pump,
                attempted=self.stop_attempted,outcome_mapper=self.spec.outcome_mapper)
        return self.store.finalize(self.claim,row['state_version'],self.process,self.pump,
                                   outcome_mapper=self.spec.outcome_mapper)

    def _collect(self, now):
        op = self.io
        if op is None:
            return
        if not op.done.is_set() or op.thread.is_alive():
            # An in-flight terminal commit has already passed final native/log
            # proof. Retain ownership until its result is known; never race it
            # with a second mutation or declare that it has been cancelled.
            if (now - op.started >= self.limits.persistence and self.reason is None
                    and op.kind not in ("finalize", "release")):
                # Latency is not failed persistence. Keep supervising and holding
                # admission until the actual result arrives, then require fresh
                # final proof. A recovered worker never clears real uncertainty.
                self.phase = "waiting_for_" + op.kind
            return
        self.io = None
        if op.error is not None:
            self._uncertain("PERSISTENCE_FAILED:" + op.kind + ":" + type(op.error).__name__)
            self.next_refresh = now + self.limits.poll
            self.hold_after = now + self.limits.poll
            return
        if op.kind == "refresh" and op.value is _REFRESH_DEFERRED:
            # Stop delivery writes, so its LockBusy stays a failure above. A
            # refresh read that misses the lock retries next tick: on
            # 2026-12-30 one 5-second miss left a healthy watcher uncertain,
            # and the console could neither stop nor re-check it.
            if self.refresh_deferred_since is None:
                self.refresh_deferred_since = op.started
            if now - self.refresh_deferred_since >= self.limits.refresh_lock:
                self._uncertain("REFRESH_LOCK_UNAVAILABLE")
                self.hold_after = now + self.limits.poll
            self.next_refresh = now + self.limits.refresh
            return
        if op.kind == "publish":
            if isinstance(op.value,_WatcherPublished):
                self.row=op.value.row
                self.version=self.row['state_version']
            self.published = True
        elif op.kind == "release":
            self.done = True
        else:
            if op.kind == 'refresh' and isinstance(op.value,_WatcherRefresh):
                self.stop_delivered = op.value.delivered
                self.row = op.value.row
            else:
                self.row = op.value
            self.version = self.row["state_version"]
            if op.kind == "running":
                self.running_saved = True
            elif op.kind == "hold":
                self.uncertain_saved = True
            elif op.kind == "finalize":
                self.terminal = True
                self.phase = self.row["state"]
            elif op.kind == 'prebirth_stop':
                self.terminal = True
                self.phase = self.row['state']
            elif op.kind == "refresh":
                self.refresh_deferred_since = None
                if (self.row["state"] != "running" or
                        self.row["stop_requested_ms"] is not None and not self.stop_delivered):
                    # A request is not an accepted interruption gate. Wait policy
                    # never terminates a live writing root, including on log loss.
                    self._uncertain("STOP_OR_STATE_RECHECK_REQUIRED")
            if op.kind in ("running", "refresh") and self.reason is None:
                self.phase = "running"
            self.next_refresh = now + self.limits.refresh

    def _observe(self, now):
        if self.process is None:
            return True
        try:
            code = self.process.wait_root(0)
            if code is not None and self.root_exit is None:
                self.root_exit = now
            active = self.process.active_processes()
        except Exception as exc:
            self._uncertain("NATIVE_OBSERVATION_FAILED:" + type(exc).__name__)
            active = None
        if self.root_exit is None:
            return False
        if active != 0:
            if now - self.root_exit >= self.limits.descendants and self.terminate_at is None:
                if self.spec is not None and self.spec.watcher_stop is not None:
                    # Graceful policy never escalates to killing descendants.
                    # Continue native supervision and retain ownership to zero.
                    self._uncertain('WATCHER_DESCENDANTS_REQUIRE_RECHECK')
                    return False
                self.terminate_at = now
                try:
                    self.process.terminate()
                except Exception as exc:
                    self._uncertain("TERMINATION_FAILED:" + type(exc).__name__)
            if self.terminate_at is not None and now - self.terminate_at >= self.limits.termination:
                self._uncertain("DESCENDANTS_NOT_PROVEN_ZERO")
            return False
        if self.zero_at is None:
            self.zero_at = now
        pump = self.pump
        if pump is None:
            self._uncertain("LOG_PUMP_NOT_STARTED")
            return True
        reader = pump.reader.is_alive()
        writer = pump.writer.is_alive()
        if reader and now - self.zero_at < self.limits.drain:
            return False
        if self.cleanup_at is None:
            self.cleanup_at = now
        if reader and not self.cancelled or (writer and now - self.cleanup_at >= self.limits.cleanup and not self.cancelled):
            self._uncertain("LOG_DRAIN_OR_CLEANUP_TIMEOUT")
            self.cancelled = True
            pump.join(0)  # advisory cancellation only, after verified job zero
        if reader or writer:
            return False
        if (pump.error is not None or not pump.queue.complete or not pump.disk.snapshot["complete"]):
            self._uncertain("LOG_UNKNOWN_TAIL")
        return True

    def tick(self):
        """Perform one nonblocking native tick; retain all unsettled ownership.

        No storage call, blocking thread join or pipe read runs inline. Repeated
        calls continue native supervision even if a worker stalls indefinitely.
        """
        if self.done:
            return
        now = self.clock()
        self._collect(now)
        if self.done:
            return
        if self.io is not None and self.io.kind in ("finalize", "release"):
            # These operations start only after native/log settlement. Finalize
            # repeats fresh proof itself; racing it with another observation/
            # mutation cannot safely cancel an already in-flight DB commit.
            return
        settled = self.terminal or self._observe(now)
        if self.watcher_start_observer is not None:
            # A timeout is not cancellation proof. Retain the live runner claim
            # and host until native observation/helper cleanup actually exits.
            settled = self.watcher_start_observer.close(0) and settled
        if not self.terminal and self.pump is not None and self.pump.error is not None:
            self._uncertain("LOG_UNKNOWN_TAIL:" + self.pump.error)
        if self.io is not None:
            return
        if self.reason is not None and not self.uncertain_saved and now >= self.hold_after:
            self._dispatch("hold", self._hold)
        elif settled and (self.terminal or self.uncertain_saved):
            def release():
                if self.process is not None:
                    self.process.close()
                self.claim.close()
            self._dispatch("release", release)
        elif settled and self.running_saved and self.reason is None:
            if not self.published:
                self.phase = "publishing"
                self._dispatch("publish", self._publish)
            else:
                self.phase = "finalizing"
                self._dispatch("finalize", self._finalize)
        elif self.running_saved and self.reason is None and now >= self.next_refresh:
            self._dispatch("refresh", self._refresh)

    def run(self):
        """Keep the dedicated runner alive until every owned resource settles."""
        while not self.done:
            try:
                self.tick()
                time.sleep(self.limits.poll)
            except KeyboardInterrupt:
                self._uncertain("INTERRUPTION_REQUIRES_POLICY")
        return self.row


def admission_identity(environ=None) -> tuple[int, int]:
    """Require the parent admission context's home identity, never a fresh stat.

    M3d's trusted detached spawn supplies CBZ_CONSOLE_STATE_IDENTITY as canonical
    decimal device:file ID. A missing context refuses before inspecting/opening
    any ledger. This is transport for an already-pinned identity, not a new pin.
    """
    value = (os.environ if environ is None else environ).get("CBZ_CONSOLE_STATE_IDENTITY", "")
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,38}:[1-9][0-9]{0,38}", value):
        raise JobRefused("ADMISSION_STATE_IDENTITY_REQUIRED")
    identity = tuple(map(int, value.split(":")))
    if any(part >= 2**128 for part in identity):
        raise JobRefused("ADMISSION_STATE_IDENTITY_INVALID")
    return identity


def main(argv=None):
    """Accept only job ID/nonce; inspect the existing pinned home, never init it.

    The production registry is M4c's LaunchRegistry, built here in code from the
    inspected home's console.toml, never selected via argv or an import path.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job_id")
    parser.add_argument("nonce")
    args = parser.parse_args(argv)
    path = state_dir.state_dir_from_env()
    state = state_dir.inspect_state_dir(path, expected_identity=admission_identity())
    # M4c: the production registry is built in code from the same console.toml the
    # server read. A launch-affecting change since admission (interpreter,
    # environment, entry source, schema, a now-disallowed path) makes
    # reconstruction differ from the seal, so the claim refuses; nothing relaunches.
    from ..launch_registry import LaunchRegistry
    from ..registry_bindings import RegistryBindings
    from ..watcher_observer import WatcherObserver
    observer = WatcherObserver()  # private to this host; never the server's
    try:
        registry = LaunchRegistry(state.config.paths, state.config.python_executable,
                                  fixed=state.config.fixed_values)
        bindings = RegistryBindings(registry, observer)
        runner = Runner.start(JobStore(state), args.job_id, args.nonce,
                              registry=bindings.reconstruct, watcher_start_observer=observer)
        row = runner.run()
        return 0 if row and row["state"] == "succeeded" else 2
    finally:
        # Also retain failed startup/reconstruction work before process exit.
        if not observer.close():
            observer.wait_closed()


if __name__ == "__main__":
    raise SystemExit(main())
