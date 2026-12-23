"""Candidate/command/root composition over private temporary fixtures only."""
from dataclasses import FrozenInstanceError, replace
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
import sys,threading,time
import pytest
from comic_automation.web.jobs.launch_spec import FileSeal,LaunchSpec,WatcherStartBinding
from comic_automation.web.jobs.store import _json
from comic_automation.web.watcher_candidate import CandidateRefused
from comic_automation.web.watcher_command import CandidateCommandReader,MAX_SOURCE_BYTES
from comic_automation.web.watcher_mutex import read_watch_root
from test_web_watcher_candidate import ledger  # noqa: F401


@pytest.fixture
def bound(ledger):
    candidates,change,_=ledger;home=candidates.home
    repo=home/'repo';(repo/'scripts').mkdir(parents=True)
    intake=home/'intake';intake.mkdir()
    source=repo/'scripts/cbz_watcher.py';source.write_text(f'WATCH_FOLDER = {str(intake)!r}\n')
    root=read_watch_root(source);registry=repo/'watcher.json';registry.write_text('{}')
    interpreter=Path(sys.executable)
    files=tuple(FileSeal(role,path,hashlib.sha256(path.read_bytes()).hexdigest()) for role,path in
        [('source',source),('registry',registry),('interpreter',interpreter)])
    spec=LaunchSpec(interpreter,('-X','utf8','-m','scripts.cbz_watcher'),repo,{'SYSTEMROOT':'fixture'},
        files,'watcher-exit-v1',lambda code:'failed',watcher_start=WatcherStartBinding(root.identity,root.mutex_name))
    candidate=candidates.read(time.monotonic()+5,threading.Event())
    command=dict(job_id=candidate.job_id,nonce=candidate.nonce,state_identity=list(candidate.home_identity),
        seal=spec.seal_document(),tool_id='watcher',kind='service',readonly=False,dry_run=False,
        operator='fixture',effects=['service'])
    path=home/'jobs'/candidate.job_id/'command.json';path.parent.mkdir(parents=True)
    def write(document=command,*,raw=None):
        data=_json(document).encode() if raw is None else raw
        path.write_bytes(data)
        change('UPDATE jobs SET command_digest=?,seal_digest=?,seal_json=?',
               (hashlib.sha256(data).hexdigest(),hashlib.sha256(_json(document['seal']).encode()).hexdigest(),_json(document['seal'])))
    write()
    return CandidateCommandReader(candidates,source),root,candidates,change,path,source,command,write


def read(bound):return bound[0].read(bound[1],time.monotonic()+5,threading.Event())


def test_real_candidate_command_source_and_root_bind(bound,monkeypatch):
    reader,root,candidates,*_=bound;order=[];generation=candidates.unchanged;recheck=reader.root_recheck
    def same(*args):order.append('generation');return generation(*args)
    def final(value):order.append('root');return recheck(value)
    monkeypatch.setattr(candidates,'unchanged',same);reader.root_recheck=final
    result=read(bound)
    assert result.binding.root_identity==root.identity and result.candidate.child.pid==12
    assert order==['generation','root']
    with pytest.raises(FrozenInstanceError):result.source_sha256='changed'


@pytest.mark.parametrize('key,value',[('nonce','d'*32),('job_id','01MAFJ8NP2540YWYZA123R5ETE'),
    ('state_identity',[1,2]),('tool_id','maintenance'),('kind','task'),('readonly',True),
    ('dry_run',True),('effects',[]),('extra',True)])
def test_even_rehashed_command_must_match_candidate(bound,key,value):
    *_,command,write=bound;command[key]=value;write()
    with pytest.raises(CandidateRefused):read(bound)


@pytest.mark.parametrize('key,value',[('version',1),('version',True),('stop_policy','force'),
    ('outcome_id','foreign'),('arguments',['-m','scripts.cbz_watcher']),('files',[])])
def test_rehashed_seal_retains_watcher_contract(bound,key,value):
    *_,command,write=bound;command['seal'][key]=value;write()
    with pytest.raises(CandidateRefused):read(bound)


def test_raw_digest_canonical_json_and_seal_digest_are_all_checked(bound):
    reader,_,_,change,path,_,command,write=bound
    path.write_bytes(path.read_bytes()+b' ')
    with pytest.raises(CandidateRefused,match='command_digest_changed'):read(bound)
    write(raw=_json(command).encode()+b' ')
    with pytest.raises(CandidateRefused,match='command_invalid'):read(bound)
    write();change("UPDATE jobs SET seal_digest=?",('0'*64,))
    with pytest.raises(CandidateRefused,match='command_seal_changed'):read(bound)


def test_changed_canonical_command_cannot_reuse_the_ledger_digest(bound):
    _,_,_,_,path,_,command,_=bound
    command['operator']='other'
    path.write_bytes(_json(command).encode())
    with pytest.raises(CandidateRefused,match='command_digest_changed'):read(bound)


def test_wrong_root_and_changed_source_refuse(bound):
    reader,root,_,_,_,source,command,write=bound
    command['seal']['watcher_start']=WatcherStartBinding((1,2),'Global\\CBZWatcher-1-2').document();write()
    with pytest.raises(CandidateRefused,match='command_root_changed'):read(bound)
    command['seal']['watcher_start']=WatcherStartBinding(root.identity,root.mutex_name).document();write()
    source.write_text(source.read_text()+'# changed\n')
    with pytest.raises(CandidateRefused,match='command_source_changed'):read(bound)


def test_generation_change_and_final_root_deadline_refuse(bound,monkeypatch):
    reader,_,candidates,*_=bound
    original=candidates.unchanged
    monkeypatch.setattr(candidates,'unchanged',lambda *a:False)
    with pytest.raises(CandidateRefused,match='command_generation_changed'):read(bound)
    monkeypatch.setattr(candidates,'unchanged',original);clock=[0.];candidates.clock=lambda:clock[0]
    reader.root_recheck=lambda root:clock.__setitem__(0,6.)
    with pytest.raises(CandidateRefused,match='command_timeout'):
        reader.read(bound[1],5,threading.Event())


def test_source_cap_missing_command_and_no_candidate(bound):
    reader,_,_,change,path,source,*_=bound
    source.write_bytes(b'x'*(MAX_SOURCE_BYTES+1))
    with pytest.raises(CandidateRefused,match='command_source_oversized'):read(bound)
    path.unlink()
    with pytest.raises(CandidateRefused,match='command_unavailable'):read(bound)
    change("UPDATE jobs SET state='succeeded'")
    assert read(bound) is None


def test_sealed_source_path_must_match_even_with_identical_bytes(bound):
    reader,_,_,_,_,source,command,write=bound
    decoy=source.with_name('decoy.py');decoy.write_bytes(source.read_bytes())
    next(item for item in command['seal']['files'] if item['role']=='source')['path']=str(decoy)
    write()
    with pytest.raises(CandidateRefused,match='command_source_changed'):read(bound)


def test_matching_root_identity_with_foreign_mutex_refuses_before_recheck(bound):
    reader,root,*_=bound
    altered=replace(root,mutex_name='Global\\CBZWatcher-foreign')
    reader.root_recheck=lambda value:pytest.fail('foreign mutex reached the root recheck')
    with pytest.raises(CandidateRefused,match='command_root_changed'):
        reader.read(altered,time.monotonic()+5,threading.Event())


def test_command_privacy_denial_is_a_fixed_refusal(bound,monkeypatch):
    from comic_automation.web import state_dir
    reader,_,_,_,path,*_=bound;attempts=[]
    def denied(home,paths):
        if path in paths:
            attempts.append(path)
            raise state_dir.StateDirRefused('fixture ACL denial')
    monkeypatch.setattr(state_dir,'check_private',denied)
    with pytest.raises(CandidateRefused,match='command_unavailable'):read(bound)
    assert attempts==[path]


@pytest.mark.parametrize('where,field',[
    ('stream','st_dev'),('stream','st_ino'),('stream','st_size'),('stream','st_mtime_ns'),
    ('path','st_dev'),('path','st_ino')])
def test_command_modified_or_replaced_during_read_refuses(bound,monkeypatch,where,field):
    _,_,_,_,path,*_=bound;target=path.stat();seen=[]
    def changed(info):
        values={key:getattr(info,key) for key in ('st_dev','st_ino','st_size','st_mtime_ns')}
        values[field]+=1
        return SimpleNamespace(**values)
    if where=='stream':
        original=os.fstat
        def observed(fd):
            info=original(fd)
            if (info.st_dev,info.st_ino)==(target.st_dev,target.st_ino):
                seen.append(1)
                if len(seen)==2:return changed(info)
            return info
        monkeypatch.setattr(os,'fstat',observed)
    else:
        original=Path.stat
        def observed(self,*args,**kwargs):
            info=original(self,*args,**kwargs)
            if self==path:
                seen.append(1);return changed(info)
            return info
        monkeypatch.setattr(Path,'stat',observed)
    with pytest.raises(CandidateRefused,match='command_changed'):read(bound)
    assert len(seen)==(2 if where=='stream' else 1)


@pytest.mark.parametrize('shape',['extra','missing-role'])
def test_files_shape_refuses_even_with_a_usable_source(bound,shape):
    *_,command,write=bound;files=command['seal']['files']
    source=next(item for item in files if item['role']=='source')
    if shape=='extra':files.append(dict(source))
    else:
        files[:]=[dict(source),dict(source),next(item for item in files if item['role']=='registry')]
    write()
    with pytest.raises(CandidateRefused,match='command_seal_invalid'):read(bound)


def test_foreign_root_type_refuses_before_candidate_io(bound,monkeypatch):
    reader,root,candidates,*_=bound
    foreign=SimpleNamespace(**root.__dict__)
    monkeypatch.setattr(candidates,'read',lambda *a:pytest.fail('foreign root reached ledger I/O'))
    with pytest.raises(CandidateRefused,match='command_root_invalid'):
        reader.read(foreign,time.monotonic()+5,threading.Event())
