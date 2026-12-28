"""V3 ownership-command recognition, never publication or public Stop rights."""
import threading
import pytest
from comic_automation.web.jobs.launch_spec import WatcherStopBinding
from comic_automation.web.watcher_candidate import CandidateRefused
from test_web_watcher_command import bound, ledger, read  # noqa: F401
from test_web_watcher_ownership import owned  # noqa: F401


@pytest.fixture
def graceful_bound(bound):
    *_, command, write = bound
    command['seal'].update(version=3, stop_policy='watcher-graceful-v1',
                           watcher_stop=WatcherStopBinding().document())
    write()
    return bound


def test_real_v3_command_keeps_root_and_candidate_evidence(graceful_bound):
    result = read(graceful_bound)
    assert result.binding.root_identity == graceful_bound[1].identity
    assert result.candidate.child.pid == 12
    assert not (graceful_bound[4].parent/'stop.request').exists()


@pytest.mark.parametrize('key,value', [('version',True), ('version',1), ('version',4),
    ('stop_policy','wait'), ('stop_policy','force'), ('outcome_id','foreign')])
def test_v3_version_policy_and_mapper_must_agree(graceful_bound,key,value):
    *_, command, write = graceful_bound
    command['seal'][key] = value; write()
    with pytest.raises(CandidateRefused): read(graceful_bound)


@pytest.mark.parametrize('key,value', [('version',True), ('version',2), ('policy','foreign'),
    ('relative_path','../stop.request'), ('relative_path','C:/outside'), ('extra',True)])
def test_v3_stop_binding_cannot_be_changed_even_with_new_digests(graceful_bound,key,value):
    *_, command, write = graceful_bound
    command['seal']['watcher_stop'][key] = value; write()
    with pytest.raises(CandidateRefused): read(graceful_bound)


@pytest.mark.parametrize('mode', ['absent','null','list','empty'])
def test_v3_requires_a_complete_typed_wire_binding(graceful_bound,mode):
    *_, command, write = graceful_bound
    if mode == 'absent': command['seal'].pop('watcher_stop')
    else: command['seal']['watcher_stop'] = {'null':None,'list':[],'empty':{}}[mode]
    write()
    with pytest.raises(CandidateRefused): read(graceful_bound)


def test_v2_cannot_carry_a_v3_stop_member(bound):
    *_, command, write = bound
    command['seal']['watcher_stop'] = WatcherStopBinding().document(); write()
    with pytest.raises(CandidateRefused,match='command_seal_invalid'): read(bound)


@pytest.mark.parametrize('arg', ['--stop-file','--stop-file=outside','--stop','--stop=outside',
                                '--s', None, 'bad\0arg'])
def test_v3_setting_argv_cannot_smuggle_a_derived_path(graceful_bound,arg):
    *_, command, write = graceful_bound
    command['seal']['arguments'].append(arg); write()
    with pytest.raises(CandidateRefused,match='command_seal_invalid'): read(graceful_bound)


def test_v3_still_requires_source_hash_and_generation(graceful_bound,monkeypatch):
    reader, _, candidates, _, _, source, *_ = graceful_bound
    original = candidates.unchanged
    monkeypatch.setattr(candidates,'unchanged',lambda *a:False)
    with pytest.raises(CandidateRefused,match='command_generation_changed'): read(graceful_bound)
    monkeypatch.setattr(candidates,'unchanged',original)
    source.write_text(source.read_text()+'# changed\n')
    with pytest.raises(CandidateRefused,match='command_source_changed'): read(graceful_bound)


def test_v3_composes_with_real_ownership_reader(owned,graceful_bound):
    reader, root, scan, *_ = owned
    result = reader.read(root,scan,5,threading.Event())
    assert result.bound.candidate.child.pid == scan.pid == 12
