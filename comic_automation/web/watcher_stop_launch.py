"""Trusted, job-bound v3 argv preparation; no launch or stop-file publication.

Call inside a retained I/O worker after reading a command through the live claim.
The runner must still fence that claim and consume fresh absence before birth.
Returned paths/arguments are not a transferable process-control capability.
"""
from dataclasses import dataclass
from pathlib import Path
import re
import stat

from . import state_dir
from .jobs.launch_spec import LaunchSpec, WatcherStopBinding
from .jobs.store import JobRefused, validate_job_id


@dataclass(frozen=True)
class StopLaunch:
    """Derived argv and private path for one expected command generation."""
    arguments: tuple[str, ...]
    stop_file: Path
    job_identity: tuple[int, int]


def _directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & 0x400
            or not info.st_dev or not info.st_ino):
        raise JobRefused('WATCHER_STOP_DIRECTORY_INVALID')
    return info.st_dev, info.st_ino


def _absent(path):
    try:
        path.lstat()  # any entry, including a dangling link, is not fresh
    except FileNotFoundError:
        return
    raise JobRefused('WATCHER_STOP_REQUEST_EXISTS')


def prepare_stop_launch(spec, command, *, home, identity, job_id, nonce):
    """Validate one v3 command and derive exactly one private --stop-file pair.

    home/identity and job_id/nonce are trusted pinned-state/live-claim inputs,
    separate from the command. Never obtain them from a browser or this helper's
    output. No directory/file is created or removed. Rehash sealed inputs and
    recheck directory identities/absence last; blocked I/O retains caller's slot.
    """
    if (type(spec) is not LaunchSpec or type(spec.watcher_stop) is not WatcherStopBinding
            or not isinstance(home, Path)
            or not home.is_absolute() or '..' in home.parts
            or type(identity) is not tuple or len(identity) != 2
            or any(type(x) is not int or x <= 0 for x in identity)
            or type(nonce) is not str or not re.fullmatch('[0-9a-f]{32}', nonce)):
        raise JobRefused('WATCHER_STOP_LAUNCH_INPUT_INVALID')
    validate_job_id(job_id)
    if (type(command) is not dict or set(command) != {'job_id','nonce','state_identity',
            'seal','tool_id','kind','readonly','operator','dry_run','effects'}
            or command['job_id'] != job_id or command['nonce'] != nonce
            or type(command['state_identity']) is not list
            or len(command['state_identity']) != 2
            or any(type(x) is not int for x in command['state_identity'])
            or command['state_identity'] != list(identity)):
        raise JobRefused('WATCHER_STOP_COMMAND_CHANGED')
    job = home/'jobs'/job_id
    path = job/'stop.request'
    directories = (home, home/'jobs', job)
    try:
        before = tuple(_directory(p) for p in directories)
        if before[0] != identity:
            raise JobRefused('WATCHER_STOP_HOME_CHANGED')
        state_dir.check_private(home, [*directories, path])
        _absent(path)
        spec.validate(command)
        state_dir.check_private(home, [*directories, path])
        if tuple(_directory(p) for p in directories) != before:
            raise JobRefused('WATCHER_STOP_DIRECTORY_CHANGED')
        _absent(path)
        return StopLaunch(spec.arguments+('--stop-file', str(path)), path, before[2])
    except (OSError, state_dir.StateDirRefused):
        raise JobRefused('WATCHER_STOP_LAUNCH_UNAVAILABLE') from None
