"""Trusted derivation over disposable state/files; no watcher or runner launch."""
from dataclasses import FrozenInstanceError, replace
import os
from types import SimpleNamespace
import pytest
from comic_automation.web import watcher_stop_launch as m
from comic_automation.web.jobs.store import JobRefused
from test_web_watcher_stop_seal import graceful
from test_web_watcher_seal import spec, command  # noqa: F401

JOB = '01MAFJ8NP2540YWYZA123R5ETD'


@pytest.fixture
def inputs(spec, tmp_path, monkeypatch):
    home = tmp_path/'state'; job = home/'jobs'/JOB; job.mkdir(parents=True)
    info = home.stat(); identity = (info.st_dev, info.st_ino)
    bound = graceful(spec)
    doc = dict(command(bound), job_id=JOB, nonce='a'*32, state_identity=list(identity), operator='fixture')
    monkeypatch.setattr(m.state_dir, 'check_private', lambda *a: None)
    return bound, doc, dict(home=home, identity=identity, job_id=JOB, nonce='a'*32)


def prepare(inputs):
    spec, doc, pinned = inputs
    return m.prepare_stop_launch(spec, doc, **pinned)


def test_exact_pair_is_derived_without_changing_seal_or_creating_request(inputs):
    spec, doc, pinned = inputs; original = spec.seal_document()
    result = prepare(inputs)
    expected = pinned['home']/'jobs'/JOB/'stop.request'
    assert result.arguments == spec.arguments+('--stop-file', str(expected))
    assert result.stop_file == expected and all(result.job_identity)
    assert not expected.exists() and spec.seal_document() == original == doc['seal']
    with pytest.raises(FrozenInstanceError): result.stop_file = expected.with_name('other')


@pytest.mark.parametrize('field,value', [('job_id','01MAFJ8NP2540YWYZA123R5ETE'),
    ('nonce','b'*32), ('state_identity',[1,2]), ('state_identity',[True,True]),
    ('stop_file','outside'), ('argv',['--stop-file','outside'])])
def test_command_cannot_override_claim_or_home_before_io(inputs, monkeypatch, field, value):
    inputs[1][field] = value
    if field == 'state_identity' and value == [True,True]:
        inputs[2]['identity'] = (1,1)  # equality alone would accept bools here
    monkeypatch.setattr(m, '_directory', lambda *a: pytest.fail('changed command reached I/O'))
    with pytest.raises(JobRefused, match='WATCHER_STOP_COMMAND_CHANGED'): prepare(inputs)


def test_wrong_pinned_home_refuses(inputs):
    inputs[2]['identity'] = (1,2); inputs[1]['state_identity'] = [1,2]
    with pytest.raises(JobRefused, match='WATCHER_STOP_HOME_CHANGED'): prepare(inputs)


@pytest.mark.parametrize('key,value', [('home','relative'), ('identity',(True,1)),
    ('identity',(0,1)), ('nonce','bad')])
def test_invalid_trusted_inputs_refuse_before_io(inputs, monkeypatch, key, value):
    from pathlib import Path
    inputs[2][key] = Path(value) if key == 'home' else value
    monkeypatch.setattr(m, '_directory', lambda *a: pytest.fail('invalid input reached filesystem'))
    with pytest.raises(JobRefused, match='WATCHER_STOP_LAUNCH_INPUT_INVALID'): prepare(inputs)


@pytest.mark.parametrize('entry', ['file','directory'])
def test_existing_request_is_not_reused_or_deleted(inputs, entry):
    path = inputs[2]['home']/'jobs'/JOB/'stop.request'
    path.write_bytes(b'keep') if entry == 'file' else path.mkdir()
    with pytest.raises(JobRefused, match='WATCHER_STOP_REQUEST_EXISTS'): prepare(inputs)
    assert path.exists()
    if entry == 'file': assert path.read_bytes() == b'keep'


def test_missing_parent_is_never_created(inputs):
    job = inputs[2]['home']/'jobs'/JOB; job.rmdir()
    with pytest.raises(JobRefused, match='WATCHER_STOP_LAUNCH_UNAVAILABLE'): prepare(inputs)
    assert not job.exists()


def test_selected_path_privacy_denial_refuses(inputs, monkeypatch):
    def denied(*a): raise m.state_dir.StateDirRefused('private path')
    monkeypatch.setattr(m.state_dir, 'check_private', denied)
    with pytest.raises(JobRefused, match='WATCHER_STOP_LAUNCH_UNAVAILABLE'): prepare(inputs)


def test_privacy_is_rechecked_after_seal_validation(inputs, monkeypatch):
    events = []; validate = m.LaunchSpec.validate
    def checked(*args):
        events.append('privacy')
        if events == ['privacy', 'validated', 'privacy']:
            raise m.state_dir.StateDirRefused('privacy changed during hashing')
    def validated(spec, doc):
        validate(spec, doc); events.append('validated')
    monkeypatch.setattr(m.state_dir, 'check_private', checked)
    monkeypatch.setattr(m.LaunchSpec, 'validate', validated)
    with pytest.raises(JobRefused, match='WATCHER_STOP_LAUNCH_UNAVAILABLE'): prepare(inputs)
    assert events == ['privacy', 'validated', 'privacy']


@pytest.mark.skipif(os.name != 'nt', reason='Windows private directory ACLs')
def test_real_privacy_accepts_private_job_and_absent_request(spec, tmp_path):
    from web_support import private_dir
    # Deliberately do not use inputs: it stubs the real privacy checker.
    home = private_dir(tmp_path/'private')
    job = home/'jobs'/JOB; job.mkdir(parents=True)
    info = home.stat(); identity = (info.st_dev, info.st_ino)
    bound = graceful(spec)
    doc = dict(command(bound), job_id=JOB, nonce='a'*32, state_identity=list(identity), operator='fixture')
    result = m.prepare_stop_launch(bound, doc, home=home, identity=identity, job_id=JOB, nonce='a'*32)
    assert result.stop_file == job/'stop.request'
    assert result.arguments == bound.arguments+('--stop-file', str(job/'stop.request'))
    assert not result.stop_file.exists()


@pytest.mark.parametrize('change', ['request','directory'])
def test_final_recheck_rejects_change_during_hashing(inputs, monkeypatch, change):
    original = m.LaunchSpec.validate
    def changed(spec, doc):
        original(spec, doc)
        job = inputs[2]['home']/'jobs'/JOB
        if change == 'request': (job/'stop.request').touch()
        else:
            job.rename(job.with_name('old-job')); job.mkdir()
    monkeypatch.setattr(m.LaunchSpec, 'validate', changed)
    with pytest.raises(JobRefused, match='WATCHER_STOP_REQUEST_EXISTS' if change == 'request'
                       else 'WATCHER_STOP_DIRECTORY_CHANGED'): prepare(inputs)


@pytest.mark.parametrize('kind', ['link','reparse','file'])
def test_directory_metadata_cannot_hide_aliases_or_non_directory(inputs, monkeypatch, kind):
    from pathlib import Path
    original = Path.lstat; home = inputs[2]['home']
    def info(path, *a, **kw):
        value = original(path, *a, **kw)
        if path != home: return value
        return SimpleNamespace(st_dev=value.st_dev, st_ino=value.st_ino,
            st_mode=0o120777 if kind == 'link' else 0o100644 if kind == 'file' else value.st_mode,
            st_file_attributes=0x400 if kind == 'reparse' else 0)
    monkeypatch.setattr(Path, 'lstat', info)
    with pytest.raises(JobRefused, match='WATCHER_STOP_DIRECTORY_INVALID'): prepare(inputs)


def test_old_wait_spec_and_tampered_seal_cannot_gain_derived_argv(inputs):
    bound, doc, pinned = inputs
    with pytest.raises(JobRefused, match='WATCHER_STOP_LAUNCH_INPUT_INVALID'):
        m.prepare_stop_launch(replace(bound, watcher_stop=None, stop_policy='wait'), doc, **pinned)
    doc['seal']['watcher_stop']['relative_path'] = 'outside'
    with pytest.raises(JobRefused, match='RECONSTRUCTED_LAUNCH_CHANGED'): prepare(inputs)
