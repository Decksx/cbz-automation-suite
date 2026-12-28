"""Bind a ledger hint to bounded command/source/root evidence, never ownership.

The caller must run this composition in the retained observation worker. Native
identity/job membership, runner-claim evidence and scan attribution remain
separate prerequisites before any console-owner status may be published.
Only the trusted source file is rehashed here. Registry/interpreter entries
are checked for role/presence; their bytes are covered at admission and runner
reconstruction. BoundCandidate is not verification of all three input files.
"""
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path

from . import state_dir
from .jobs.launch_spec import WatcherStartBinding, WatcherStopBinding
from .jobs.store import MAX_COMMAND_BYTES, JobRefused, _json
from .watcher_candidate import CandidateReader, CandidateRefused, LedgerCandidate
from .watcher_mutex import WatchRoot, WatchRootRefused, recheck_watch_root

MAX_SOURCE_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class BoundCandidate:
    """Immutable command/root binding; no native liveness or ownership authority."""
    candidate: LedgerCandidate
    binding: WatcherStartBinding
    source_sha256: str


class CandidateCommandReader:
    """Read only a selected command and the trusted watcher source, without locks.

    Source and candidate reader are internal factory dependencies. No command
    path or source path is selected from JSON. I/O can block beyond a deadline;
    the enclosing worker must retain its slot until actual cleanup settles.
    """
    def __init__(self, candidates, source, *, root_recheck=recheck_watch_root):
        self.candidates, self.source, self.root_recheck = candidates, Path(source), root_recheck
        if type(candidates) is not CandidateReader or not self.source.is_absolute():
            raise CandidateRefused('command_dependency_invalid')

    def read(self, root, deadline, cancelled):
        """Bind a v2/wait or v3/graceful generation, then recheck root last.

        Recognition supplies status evidence, not a stop-file path or policy
        capability. Runner derivation and authenticated Stop remain separate.
        """
        def live():
            if (type(deadline) not in (int,float) or not math.isfinite(deadline)
                    or cancelled.is_set() or self.candidates.clock() >= deadline):
                raise CandidateRefused('command_timeout')
        live()
        if type(root) is not WatchRoot:
            raise CandidateRefused('command_root_invalid')
        candidate = self.candidates.read(deadline,cancelled)
        live()
        if candidate is None:
            return None
        try:
            home = self.candidates.home
            path = home/'jobs'/candidate.job_id/'command.json'
            state_dir.check_private(home,[home,path.parent.parent,path.parent,path])
            live()
            with path.open('rb') as stream:
                before = os.fstat(stream.fileno())
                raw = stream.read(MAX_COMMAND_BYTES+1)
                after = os.fstat(stream.fileno())
            live()
            current = path.stat()
            if ((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)
                    != (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)
                    or (current.st_dev,current.st_ino) != (before.st_dev,before.st_ino)):
                raise CandidateRefused('command_changed')
            if len(raw)>MAX_COMMAND_BYTES or hashlib.sha256(raw).hexdigest()!=candidate.command_digest:
                raise CandidateRefused('command_digest_changed')
            command = json.loads(raw)
            if type(command) is not dict or _json(command).encode('utf-8') != raw:
                raise CandidateRefused('command_invalid')
            if set(command) != {'job_id','nonce','state_identity','seal','tool_id','kind',
                                 'readonly','operator','dry_run','effects'}:
                raise CandidateRefused('command_invalid')
            if (command['job_id']!=candidate.job_id or command['nonce']!=candidate.nonce
                    or command['state_identity']!=list(candidate.home_identity)
                    or any(type(x) is not int for x in command['state_identity'])
                    or command['tool_id']!='watcher' or command['kind']!='service'
                    or command['readonly'] is not False or command['dry_run'] is not False
                    or command['effects']!=['service']):
                raise CandidateRefused('command_generation_changed')
            seal = command['seal']
            if type(seal) is not dict or hashlib.sha256(_json(seal).encode()).hexdigest()!=candidate.seal_digest:
                raise CandidateRefused('command_seal_changed')
            if (type(seal.get('version')) is not int or seal['version'] not in (2,3)
                    or seal.get('stop_policy')!={2:'wait',3:'watcher-graceful-v1'}[seal['version']]
                    or seal.get('outcome_id')!='watcher-exit-v1'
                    or type(seal.get('arguments')) is not list
                    or seal['arguments'][:4]!=['-X','utf8','-m','scripts.cbz_watcher']):
                raise CandidateRefused('command_seal_invalid')
            if seal['version']==2:
                if 'watcher_stop' in seal:
                    raise CandidateRefused('command_seal_invalid')
            else:
                # Recognize the fixed policy without deriving/opening its path.
                # This status evidence grants no Stop or launch capability.
                WatcherStopBinding.from_document(seal.get('watcher_stop'))
                arguments = seal['arguments']
                if (any(type(a) is not str or '\0' in a for a in arguments)
                        or any(a.startswith('--') and '--stop-file'.startswith(a.split('=',1)[0])
                               for a in arguments)):
                    raise CandidateRefused('command_seal_invalid')
            binding = WatcherStartBinding.from_document(seal.get('watcher_start'))
            if binding.root_identity!=root.identity or binding.identity_key!=root.mutex_name:
                raise CandidateRefused('command_root_changed')
            files = seal.get('files')
            if type(files) is not list or len(files)!=3 or {f['role'] for f in files}!={'source','registry','interpreter'}:
                raise CandidateRefused('command_seal_invalid')
            source = next(f for f in files if f['role']=='source')
            if source['path']!=str(self.source):
                raise CandidateRefused('command_source_changed')
            digest = hashlib.sha256(); size = 0
            with self.source.open('rb') as stream:
                while True:
                    live()
                    chunk = stream.read(65536)
                    if not chunk:break
                    size += len(chunk)
                    if size>MAX_SOURCE_BYTES:
                        raise CandidateRefused('command_source_oversized')
                    digest.update(chunk)
            if digest.hexdigest()!=source['sha256']:
                raise CandidateRefused('command_source_changed')
            if not self.candidates.unchanged(candidate,deadline,cancelled):
                raise CandidateRefused('command_generation_changed')
            live()
            self.root_recheck(root)
            live()
            return BoundCandidate(candidate,binding,digest.hexdigest())
        except CandidateRefused:
            raise
        except (OSError,ValueError,TypeError,KeyError,StopIteration,JobRefused,state_dir.StateDirRefused,WatchRootRefused):
            raise CandidateRefused('command_unavailable') from None
