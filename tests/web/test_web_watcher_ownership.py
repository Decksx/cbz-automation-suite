"""Real temporary ledger/command/root composition with fixed native evidence."""
from dataclasses import replace, FrozenInstanceError
from types import SimpleNamespace
import threading
import pytest
from comic_automation.web import watcher_claim
from comic_automation.web.jobs import win32
from comic_automation.web.watcher_candidate import CandidateRefused
from comic_automation.web.watcher_claim import RunnerClaimReader, ClaimEvidence
from comic_automation.web.watcher_ownership import OwnershipReader
from comic_automation.web.watcher_process import ScanEvidence
from test_web_watcher_command import bound, ledger  # noqa: F401


@pytest.fixture
def owned(bound, monkeypatch):
    commands, root, candidates, change, *_ = bound
    candidate = candidates.read(5, threading.Event())
    path = candidates.home/'locks'/'jobs'/f'{candidate.job_id}.runner.lock'
    path.parent.mkdir(parents=True); path.touch()
    monkeypatch.setattr(watcher_claim, '_locked_byte', lambda stream: True)
    claims = RunnerClaimReader(candidates)
    calls = []
    def process(expected):
        calls.append('runner')
        assert expected == candidate.runner
        return win32.ProcessObservation('alive', expected)
    def membership(job, expected):
        calls.append('child')
        assert job == candidate.job_id and expected == candidate.child
        return win32.MembershipObservation('member', expected)
    reader = OwnershipReader(commands, claims, process=process, membership=membership)
    return reader, root, ScanEvidence('definite', candidate.child.pid), calls, change


def read(owned):
    return owned[0].read(owned[1], owned[2], 5, threading.Event())


def test_real_command_claim_root_bind_to_exact_native_and_scan(owned):
    result = read(owned)
    assert result.bound.candidate.child.pid == owned[2].pid
    assert owned[3] == ['runner', 'child']
    assert all(result.claim_identity)
    with pytest.raises(FrozenInstanceError): result.claim_identity = (1, 2)


@pytest.mark.parametrize('scan', [ScanEvidence('clear'), ScanEvidence('unknown'),
    ScanEvidence('suspicious'), ScanEvidence('definite', 999), ScanEvidence('definite', True),
    # Match the fixture child PID so only the definite-kind requirement refuses.
    pytest.param(ScanEvidence('suspicious', 12), id='suspicious-matching-child'),
    pytest.param(ScanEvidence('unknown', 12), id='unknown-matching-child'),
    pytest.param(ScanEvidence('clear', 12), id='clear-matching-child'),
    SimpleNamespace(kind='definite', pid=12)])
def test_scan_must_definitely_match_exact_child_before_native(owned, scan):
    with pytest.raises(CandidateRefused, match='ownership_scan_mismatch'):
        owned[0].read(owned[1], scan, 5, threading.Event())
    assert owned[3] == []


@pytest.mark.parametrize('part,state', [('runner', 'gone'), ('runner', 'unknown'),
    ('child', 'gone'), ('child', 'unknown'), ('child', 'not_member')])
def test_native_refusals_never_yield_ownership(owned, part, state):
    reader = owned[0]
    if part == 'runner':
        reader.process = lambda expected: win32.ProcessObservation(state, expected)
    else:
        reader.membership = lambda job, expected: win32.MembershipObservation(state, expected)
    with pytest.raises(CandidateRefused, match=f'ownership_{part}_unverified'): read(owned)


@pytest.mark.parametrize('part,field', [('runner', 'pid'), ('runner', 'created_at'),
    ('runner', 'session_id'), ('child', 'pid'), ('child', 'created_at'), ('child', 'session_id')])
def test_native_success_with_foreign_identity_refuses(owned, part, field):
    reader = owned[0]
    def process(expected):
        return win32.ProcessObservation('alive', replace(expected, **{field: getattr(expected, field)+1}))
    def membership(job, expected):
        return win32.MembershipObservation('member', replace(expected, **{field: getattr(expected, field)+1}))
    if part == 'runner': reader.process = process
    else: reader.membership = membership
    with pytest.raises(CandidateRefused, match=f'ownership_{part}_unverified'): read(owned)


@pytest.mark.parametrize('phase', ['first', 'released', 'replaced'])
def test_claim_must_stay_held_on_same_file(owned, monkeypatch, phase):
    reader = owned[0]; original = reader.claims.read; calls = []
    def claim(*args):
        value = original(*args); calls.append(1)
        if phase == 'first' or len(calls) == 2:
            return ClaimEvidence(value.identity, False) if phase != 'replaced' else ClaimEvidence((1, 2), True)
        return value
    monkeypatch.setattr(reader.claims, 'read', claim)
    with pytest.raises(CandidateRefused, match='ownership_claim_'): read(owned)
    if phase == 'first': assert owned[3] == []


def test_generation_change_during_native_proof_refuses(owned):
    reader, _, _, _, change = owned
    original = reader.membership
    def changed(*args):
        value = original(*args); change('UPDATE jobs SET state_version=state_version+1'); return value
    reader.membership = changed
    with pytest.raises(CandidateRefused, match='claim_generation_changed'): read(owned)


def test_final_generation_fence_precedes_final_root_check(owned, monkeypatch):
    reader = owned[0]; original = reader.claims.read
    calls = []
    def claim(*args):
        value = original(*args); calls.append(1)
        if len(calls) == 2:
            monkeypatch.setattr(reader.commands.candidates, 'unchanged', lambda *a: False)
        return value
    monkeypatch.setattr(reader.claims, 'read', claim)
    reader.root_recheck = lambda root: pytest.fail('stale generation reached root check')
    with pytest.raises(CandidateRefused, match='ownership_generation_changed'): read(owned)


@pytest.mark.parametrize('where', ['runner', 'child', 'root'])
def test_late_native_or_root_result_is_discarded(owned, where):
    reader = owned[0]
    attr = {'runner': 'process', 'child': 'membership', 'root': 'root_recheck'}[where]
    original = getattr(reader, attr)
    def late(*args):
        result = original(*args); reader.commands.candidates.clock.advance(6); return result
    setattr(reader, attr, late)
    with pytest.raises(CandidateRefused, match='ownership_timeout'): read(owned)


def test_native_error_refuses(owned):
    reader = owned[0]
    def failed(*args): raise OSError('denied')
    reader.process = failed
    with pytest.raises(CandidateRefused, match='ownership_unavailable'): read(owned)


def test_root_replacement_during_native_proof_refuses(owned):
    reader, root, *_ = owned
    original = reader.membership
    def changed(*args):
        value = original(*args)
        root.supplied.rename(root.supplied.with_name('old-intake'))
        root.supplied.mkdir()
        return value
    reader.membership = changed
    with pytest.raises(CandidateRefused, match='ownership_unavailable'): read(owned)


@pytest.mark.parametrize('part', ['runner', 'child'])
def test_shaped_native_result_is_not_typed_evidence(owned, part):
    reader = owned[0]
    if part == 'runner':
        reader.process = lambda expected: SimpleNamespace(state='alive', identity=expected)
    else:
        reader.membership = lambda job, expected: SimpleNamespace(state='member', identity=expected)
    with pytest.raises(CandidateRefused, match=f'ownership_{part}_unverified'): read(owned)


def test_no_candidate_remains_empty_without_native_calls(owned):
    owned[4]("UPDATE jobs SET state='succeeded'")
    assert read(owned) is None and owned[3] == []


@pytest.mark.parametrize('which', ['commands', 'claims', 'split-reader'])
def test_dependencies_must_share_the_same_pinned_candidate_reader(owned, which):
    reader = owned[0]; commands, claims = reader.commands, reader.claims
    if which == 'commands': commands = SimpleNamespace(candidates=commands.candidates)
    elif which == 'claims': claims = SimpleNamespace(candidates=commands.candidates)
    else:
        c = commands.candidates
        claims = RunnerClaimReader(type(c)(c.home, c.identity, clock=c.clock))
    with pytest.raises(CandidateRefused, match='ownership_dependency_invalid'):
        OwnershipReader(commands, claims)


def test_cancellation_during_native_call_discards_result(owned):
    reader, root, scan, *_ = owned
    cancelled = threading.Event(); original = reader.process
    def cancelled_result(*args):
        result = original(*args); cancelled.set(); return result
    reader.process = cancelled_result
    with pytest.raises(CandidateRefused, match='ownership_timeout'):
        reader.read(root, scan, 5, cancelled)
