"""Compose exact watcher ownership evidence inside the retained observer worker.

This internal reader does not project status, admit work or retain control
handles. Its result is a point observation, never a transferable capability.
The caller supplies the root and scan from the same bounded observation.
"""
from dataclasses import dataclass
import math

from .jobs import win32
from .watcher_candidate import CandidateRefused
from .watcher_claim import RunnerClaimReader
from .watcher_command import CandidateCommandReader, BoundCandidate
from .watcher_mutex import recheck_watch_root, WatchRootRefused
from .watcher_process import ScanEvidence


@dataclass(frozen=True)
class OwnedWatcher:
    """Immutable bound candidate and stable claim identity after native proof."""
    bound: BoundCandidate
    claim_identity: tuple[int, int]


class OwnershipReader:
    """Require command, claim, scan and exact native identities to agree.

    All dependencies are trusted factory inputs. No request selects a callback,
    path or PID. A refusal is unprovable ownership, never proof of absence.
    The caller retains its single worker slot through blocked I/O and cleanup.
    """
    def __init__(self, commands, claims, *, process=win32.observe_process,
                 membership=win32.observe_membership, root_recheck=recheck_watch_root):
        if (type(commands) is not CandidateCommandReader or type(claims) is not RunnerClaimReader
                or commands.candidates is not claims.candidates):
            raise CandidateRefused('ownership_dependency_invalid')
        self.commands, self.claims = commands, claims
        self.process, self.membership, self.root_recheck = process, membership, root_recheck

    def read(self, root, scan, deadline, cancelled):
        """Return bound evidence or no candidate; ambiguous/stale evidence refuses.

        Claim presence alone cannot identify its holder. Exact runner identity
        and live child membership in this candidate's named job are required.
        Refresh the claim after native calls, fence the generation again and
        recheck the physical root last, then discard any late result.
        """
        candidates = self.commands.candidates
        def live():
            if (type(deadline) not in (int, float) or not math.isfinite(deadline)
                    or cancelled.is_set() or candidates.clock() >= deadline):
                raise CandidateRefused('ownership_timeout')
        live()
        bound = self.commands.read(root, deadline, cancelled)
        live()
        if bound is None:
            return None
        candidate = bound.candidate
        if (type(scan) is not ScanEvidence or scan.kind != 'definite'
                or type(scan.pid) is not int or scan.pid != candidate.child.pid):
            raise CandidateRefused('ownership_scan_mismatch')
        try:
            claim = self.claims.read(candidate, deadline, cancelled)
            if claim.held is not True:
                raise CandidateRefused('ownership_claim_released')
            live()
            runner = self.process(candidate.runner)
            live()
            if (type(runner) is not win32.ProcessObservation or runner.state != 'alive'
                    or runner.identity != candidate.runner):
                raise CandidateRefused('ownership_runner_unverified')
            child = self.membership(candidate.job_id, candidate.child)
            live()
            if (type(child) is not win32.MembershipObservation or child.state != 'member'
                    or child.identity != candidate.child):
                raise CandidateRefused('ownership_child_unverified')
            final_claim = self.claims.read(candidate, deadline, cancelled)
            live()
            if final_claim != claim or final_claim.held is not True:
                raise CandidateRefused('ownership_claim_changed')
            if not candidates.unchanged(candidate, deadline, cancelled):
                raise CandidateRefused('ownership_generation_changed')
            live()
            self.root_recheck(root)
            live()
            return OwnedWatcher(bound, claim.identity)
        except CandidateRefused:
            raise
        except (OSError, ValueError, TypeError, WatchRootRefused):
            raise CandidateRefused('ownership_unavailable') from None
