"""Private temporary lock files only; no runner, watcher or production state."""
from dataclasses import FrozenInstanceError
import os
from pathlib import Path
from types import SimpleNamespace
import threading
import pytest
from comic_automation.web import watcher_claim as m
from comic_automation.web.watcher_candidate import CandidateRefused
from test_web_watcher_candidate import ledger  # noqa: F401


@pytest.fixture
def claim(ledger):
    candidates, change, _ = ledger
    candidate = candidates.read(5, threading.Event())
    path = candidates.home/'locks'/'jobs'/f'{candidate.job_id}.runner.lock'
    path.parent.mkdir(parents=True)
    path.touch()
    return m.RunnerClaimReader(candidates), candidate, path, change


def read(claim):
    return claim[0].read(claim[1], 5, threading.Event())


@pytest.mark.skipif(os.name != 'nt', reason='Windows byte-range locks')
def test_real_empty_file_lock_is_observed_without_taking_it(claim, monkeypatch):
    import msvcrt
    reader, candidate, path, _ = claim
    before = path.stat()
    monkeypatch.setattr(m.state_dir, '_try_lock', lambda *a: pytest.fail('observer acquired a lock'))
    assert read(claim).held is False
    with path.open('a+b') as holder:
        msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            result = read(claim)
            assert result.held is True and result.identity == (before.st_dev, before.st_ino)
            with pytest.raises(FrozenInstanceError):
                result.held = False
            # Our observation must leave the original byte lock held.
            with path.open('rb', buffering=0) as other:
                assert m._locked_byte(other) is True
        finally:
            msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1)
    assert read(claim).held is False
    assert path.stat().st_size == 0 and path.stat().st_mtime_ns == before.st_mtime_ns


@pytest.mark.parametrize('error', [5, 32, 87])
@pytest.mark.skipif(os.name != 'nt', reason='Windows ReadFile')
def test_only_lock_violation_is_positive(claim, monkeypatch, error):
    import ctypes as C
    def failed(*args):
        C.set_last_error(error)
        return False
    monkeypatch.setattr(C, 'WinDLL', lambda *a, **kw: SimpleNamespace(ReadFile=failed))
    with pytest.raises(CandidateRefused, match='claim_unavailable'):
        read(claim)


def test_missing_file_is_not_created_and_privacy_failure_refuses(claim, monkeypatch):
    _, _, path, _ = claim
    path.unlink()
    with pytest.raises(CandidateRefused, match='claim_unavailable'): read(claim)
    assert not path.exists()
    path.touch()
    attempts = []
    def denied(home, paths):
        if path in paths:
            attempts.append(path)
            raise m.state_dir.StateDirRefused('denied')
    monkeypatch.setattr(m.state_dir, 'check_private', denied)
    monkeypatch.setattr(m, '_locked_byte', lambda stream: pytest.fail('private path was opened'))
    with pytest.raises(CandidateRefused, match='claim_unavailable'): read(claim)
    assert attempts == [path]


@pytest.mark.parametrize('phase', ['before', 'after'])
def test_changed_generation_refuses(claim, monkeypatch, phase):
    reader, _, _, change = claim
    def probe(stream):
        change('UPDATE jobs SET nonce=?', ('d'*32,))
        return True
    monkeypatch.setattr(m, '_locked_byte', probe)
    if phase == 'before':
        change('UPDATE jobs SET state_version=state_version+1')
        monkeypatch.setattr(m, '_locked_byte', lambda stream: pytest.fail('stale candidate reached lock I/O'))
    with pytest.raises(CandidateRefused, match='claim_generation_changed'): read(claim)


@pytest.mark.parametrize('field', ['st_dev', 'st_ino', 'st_size', 'st_mtime_ns'])
def test_changed_stream_refuses(claim, monkeypatch, field):
    _, _, path, _ = claim
    original = os.fstat
    target = path.stat()
    calls = []
    def stat(fd):
        info = original(fd)
        if (info.st_dev, info.st_ino) == (target.st_dev, target.st_ino):
            calls.append(1)
            if len(calls) == 2:
                values = {k: getattr(info, k) for k in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns')}
                values[field] += 1
                return SimpleNamespace(**values)
        return info
    monkeypatch.setattr(m, '_locked_byte', lambda stream: True)
    monkeypatch.setattr(os, 'fstat', stat)
    with pytest.raises(CandidateRefused, match='claim_file_changed'): read(claim)


def test_replaced_path_refuses(claim, monkeypatch):
    _, _, path, _ = claim
    original = Path.stat
    def stat(self, *a, **kw):
        info = original(self, *a, **kw)
        return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino+1) if self == path else info
    monkeypatch.setattr(m, '_locked_byte', lambda stream: True)
    monkeypatch.setattr(Path, 'stat', stat)
    with pytest.raises(CandidateRefused, match='claim_file_changed'): read(claim)


def test_deadline_and_cancellation_refuse(claim, monkeypatch):
    reader, candidate, _, _ = claim
    def late(stream):
        reader.candidates.clock.advance(6)
        return True
    monkeypatch.setattr(m, '_locked_byte', late)
    with pytest.raises(CandidateRefused, match='claim_timeout'): read(claim)
    cancel = threading.Event(); cancel.set()
    with pytest.raises(CandidateRefused, match='claim_timeout'):
        reader.read(candidate, 7, cancel)


def test_invalid_candidate_or_over_budget_deadline_refuses_before_lock_io(claim, monkeypatch):
    reader, candidate, _, _ = claim
    monkeypatch.setattr(m, '_locked_byte', lambda stream: pytest.fail('invalid request reached lock I/O'))
    with pytest.raises(CandidateRefused, match='claim_candidate_invalid'):
        reader.read({}, 5, threading.Event())
    with pytest.raises(CandidateRefused, match='candidate_timeout'):
        reader.read(candidate, 5.001, threading.Event())


def test_final_deadline_after_generation_reread_discards_result(claim, monkeypatch):
    reader = claim[0]; original = reader.candidates.unchanged; calls = []
    monkeypatch.setattr(m, '_locked_byte', lambda stream: True)
    def late(*args):
        result = original(*args); calls.append(1)
        if len(calls) == 2: reader.candidates.clock.advance(6)
        return result
    monkeypatch.setattr(reader.candidates, 'unchanged', late)
    with pytest.raises(CandidateRefused, match='claim_timeout'): read(claim)
