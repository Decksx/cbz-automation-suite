"""Read-only ledger candidates, NOT native ownership or admission authority.

Run read()/unchanged() inside the observer's retained bounded worker. Deadline
checks and SQLite interruption are cooperative: a blocked filesystem/ACL call
can outlive the caller, which must retain its slot until cleanup settles.
Command/seal/root validation, native identity/job membership, generation recheck
and final root recheck are still required before projecting console ownership.
"""
from contextlib import closing
from dataclasses import dataclass
import math
from pathlib import Path
import re
import sqlite3
import time

from ..database import dal
from . import state_dir
from .jobs.store import HOLDING, ProcessIdentity, JobRefused, validate_job_id
from .jobs.win32 import job_name


class CandidateRefused(RuntimeError):
    """Fixed diagnostic: unavailable/ambiguous evidence never means no owner."""


@dataclass(frozen=True)
class LedgerCandidate:
    """Immutable generation/identity hints; never a live-ownership proof."""
    home_identity: tuple[int, int]
    database_identity: tuple[int, int]
    job_id: str
    nonce: str
    admission_seq: int
    state_version: int
    state: str
    seal_digest: str
    command_digest: str
    runner: ProcessIdentity
    child: ProcessIdentity
    job_object_name: str


def _identity(path):
    info = path.stat()
    value = (info.st_dev, info.st_ino)
    if not all(value):
        raise CandidateRefused('candidate_home_changed')
    return value


def _text(value):
    # SQLite TEXT substr stops at NUL. Bound BLOB bytes instead and decode
    # strictly, so malformed suffixes cannot disappear from a generation.
    if value is None:
        return None
    if type(value) is not bytes:
        raise CandidateRefused('candidate_invalid')
    result = value.decode('utf-8', errors='strict')
    if '\0' in result:
        raise CandidateRefused('candidate_invalid')
    return result


class CandidateReader:
    """Snapshot at most two holding watcher rows without admission exclusion.

    Dependencies come from the pinned console state, never an HTTP parameter.
    No JobStore construction, lock acquisition, directory listing or mutation.
    Missing native fields or multiple candidates refuse rather than guessing.
    """
    def __init__(self, home, identity, *, clock=time.monotonic):
        self.home, self.identity, self.clock = Path(home), identity, clock
        if (not self.home.is_absolute() or type(identity) is not tuple or len(identity) != 2
                or any(type(x) is not int or x <= 0 for x in identity)):
            raise CandidateRefused('candidate_home_invalid')

    def _home(self):
        if _identity(self.home) != self.identity:
            raise CandidateRefused('candidate_home_changed')
        database = self.home / 'console.sqlite3'
        state_dir.check_private(self.home, [self.home, database,
            self.home/'console.sqlite3-wal', self.home/'console.sqlite3-shm'])
        return _identity(database)

    def read(self, deadline, cancelled):
        """Return one consistent hint or None; errors/ambiguity raise, never clear.

        A short read transaction owns the pin and row snapshot. Native/file
        proof must run after it closes, followed by unchanged() and root recheck.
        """
        def live():
            if cancelled.is_set() or self.clock() >= deadline:
                raise CandidateRefused('candidate_timeout')
        if type(deadline) not in (int,float) or not math.isfinite(deadline):
            raise CandidateRefused('candidate_timeout')
        live()
        if deadline - self.clock() > 5:
            raise CandidateRefused('candidate_timeout')
        try:
            before = self._home(); live()
            policy = dal.ConnectionPolicy('watcher_candidate', True, .05,
                (('query_only','ON'),('busy_timeout','50')))
            with closing(dal.open_connection(self.home/'console.sqlite3', readonly=True, policy=policy)) as db:
                db.set_progress_handler(lambda: int(cancelled.is_set() or self.clock() >= deadline), 100)
                db.execute('BEGIN')
                pin = db.execute("SELECT substr(CAST(value AS BLOB),1,100) FROM console_meta WHERE key='state_dir_identity'").fetchone()
                if pin is None or _text(pin[0]) != f'{self.identity[0]}:{self.identity[1]}':
                    raise CandidateRefused('candidate_home_changed')
                # Bound returned rows AND text, even if a damaged ledger holds
                # overlong fields. Never fetch seal/progress/command JSON here.
                states = ','.join('?' for _ in HOLDING)
                rows = db.execute(f"""SELECT admission_seq,state_version,
                    substr(CAST(state AS BLOB),1,32) AS state,substr(CAST(kind AS BLOB),1,16) AS kind,readonly,dry_run,
                    substr(CAST(job_id AS BLOB),1,27) AS job_id,substr(CAST(nonce AS BLOB),1,33) AS nonce,
                    substr(CAST(effects_json AS BLOB),1,32) AS effects_json,
                    substr(CAST(seal_digest AS BLOB),1,65) AS seal_digest,substr(CAST(command_digest AS BLOB),1,65) AS command_digest,
                    runner_pid,substr(CAST(runner_created_at AS BLOB),1,21) AS runner_created_at,runner_session_id,
                    child_pid,substr(CAST(child_created_at AS BLOB),1,21) AS child_created_at,
                    substr(CAST(job_object_name AS BLOB),1,100) AS job_object_name FROM jobs
                    WHERE tool_id='watcher' AND state IN ({states})
                    ORDER BY admission_seq LIMIT 2""", HOLDING).fetchall()
                live()
                if len(rows) > 1:
                    raise CandidateRefused('candidate_ambiguous')
                candidate = self._candidate(rows[0], before) if rows else None
                db.execute('ROLLBACK')
            if self._home() != before:
                raise CandidateRefused('candidate_home_changed')
            live()
            return candidate
        except CandidateRefused:
            raise
        except (OSError, sqlite3.Error, state_dir.StateDirRefused, JobRefused, ValueError, TypeError):
            raise CandidateRefused('candidate_unavailable') from None

    def _candidate(self, row, database_identity):
        row = dict(row)
        for key in ('state','kind','job_id','nonce','effects_json','seal_digest','command_digest',
                    'runner_created_at','child_created_at','job_object_name'):
            row[key] = _text(row[key])
        # The store writes canonical compact JSON. Lenient parsing would let
        # padding fill the byte slice and hide a changed suffix beyond it.
        if (row['kind'] != 'service' or row['readonly'] != 0 or row['dry_run'] != 0
                or row['effects_json'] != '["service"]'):
            raise CandidateRefused('candidate_invalid')
        validate_job_id(row['job_id'])
        if (not re.fullmatch('[0-9a-f]{32}', row['nonce'])
                or any(not re.fullmatch('[0-9a-f]{64}', row[k]) for k in ('seal_digest','command_digest'))
                or any(type(row[k]) is not int or row[k] <= 0 for k in ('admission_seq','state_version'))):
            raise CandidateRefused('candidate_invalid')
        identities = []
        for prefix in ('runner','child'):
            created = row[prefix+'_created_at']
            if not isinstance(created,str) or not re.fullmatch('[1-9][0-9]{0,19}',created):
                raise CandidateRefused('candidate_identity_unavailable')
            identity = ProcessIdentity(row[prefix+'_pid'],int(created),row['runner_session_id'])
            identity.validate(); identities.append(identity)
        if row['job_object_name'] != job_name(row['job_id']):
            raise CandidateRefused('candidate_invalid')
        return LedgerCandidate(self.identity,database_identity,row['job_id'],row['nonce'],
            row['admission_seq'],row['state_version'],row['state'],row['seal_digest'],
            row['command_digest'],*identities,row['job_object_name'])

    def unchanged(self, candidate, deadline, cancelled):
        """Re-read the complete candidate generation; this is still no authority."""
        if type(candidate) is not LedgerCandidate:
            return False
        return self.read(deadline, cancelled) == candidate
