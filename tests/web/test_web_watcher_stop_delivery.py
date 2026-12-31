"""Real private signal publication with temporary ledgers, no watcher birth."""
from dataclasses import replace
import os
import threading
import pytest
from comic_automation.database import dal
from comic_automation.web.jobs.stop_delivery import deliver_stop_intent
from comic_automation.web.watcher_stop_launch import StopLaunch
from comic_automation.web.jobs.store import JobRefused
from test_web_watcher_stop_intent import intent, runner_fixture, request  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != 'nt',reason='Windows private claim and non-replacing rename')


@pytest.fixture
def delivery(intent):
    home,db,previous,claim = intent
    previous = db.mark_running(claim,previous['state_version'],replace(claim.runner,pid=claim.runner.pid+1))
    request(intent,previous)
    job = home.path/'jobs'/previous['job_id']; info = job.stat()
    prepared = StopLaunch((),job/'stop.request',(info.st_dev,info.st_ino))
    return db,claim,previous,prepared


def call(delivery):
    return deliver_stop_intent(*delivery)


def test_publication_is_durable_attributed_and_repeat_is_unchanged(delivery):
    db,claim,previous,prepared = delivery
    before = db.get(claim.job_id)
    assert call(delivery) == before
    raw = prepared.stop_file.read_bytes()
    assert claim.nonce.encode() in raw and b'console-stop-v1' in raw
    events = db.events(claim.job_id)
    assert events[-1]['event'] == 'operator_stop_delivered'
    assert events[-1]['actor'] == f'runner:{claim.runner.pid}:{claim.runner.created_at}'
    assert call(delivery) == before and db.events(claim.job_id) == events
    assert db.get(claim.job_id) == before and not claim._closed


def test_fsync_precedes_final_signal_publication(delivery,monkeypatch):
    from comic_automation.web.jobs import stop_delivery as module
    calls=[]; original=module.os.fsync; path=delivery[3].stop_file
    def record(fd):
        calls.append(path.exists())
        return original(fd)
    monkeypatch.setattr(module.os,'fsync',record)
    call(delivery)
    assert calls == [False]


def test_claimed_intent_is_not_a_running_child_delivery(intent):
    home,db,previous,claim = intent
    request(intent); job=home.path/'jobs'/claim.job_id; info=job.stat()
    prepared=StopLaunch((),job/'stop.request',(info.st_dev,info.st_ino))
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_RUNNING_CHILD_REQUIRED$'):
        deliver_stop_intent(db,claim,previous,prepared)
    assert not prepared.stop_file.exists()


@pytest.mark.parametrize('pid',[None,0])
def test_running_row_without_a_positive_child_cannot_publish(delivery,pid):
    db,claim,previous,prepared=delivery
    with dal.connection_scope(db.database) as connection:
        connection.execute('UPDATE jobs SET child_pid=? WHERE job_id=?',(pid,claim.job_id))
    previous=dict(previous,child_pid=pid)
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_RUNNING_CHILD_REQUIRED$'):
        deliver_stop_intent(db,claim,previous,prepared)
    assert not prepared.stop_file.exists()


def test_row_changed_after_rename_cannot_record_delivery(delivery,monkeypatch):
    from comic_automation.web.jobs import stop_delivery as module
    db,claim,_,prepared=delivery; original=module.os.rename
    def moved(*args):
        original(*args)
        with dal.connection_scope(db.database) as connection:
            connection.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(claim.job_id,))
    monkeypatch.setattr(module.os,'rename',moved)
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_FENCED$'): call(delivery)
    assert prepared.stop_file.exists()
    assert all(e['event'] != 'operator_stop_delivered' for e in db.events(claim.job_id))


@pytest.mark.parametrize('change',['path','identity','type'])
def test_birth_binding_cannot_be_substituted(delivery,change):
    db,claim,previous,prepared = delivery
    changed = ({} if change == 'type' else replace(prepared,
        **({'stop_file':prepared.stop_file.with_name('other')} if change == 'path' else {'job_identity':(1,1)})))
    with pytest.raises(JobRefused): deliver_stop_intent(db,claim,previous,changed)
    assert not prepared.stop_file.exists()
    assert not (prepared.stop_file.parent/('stop.request.'+claim.nonce+'.tmp')).exists()


def test_unattributed_existing_file_is_never_replaced_or_claimed(delivery):
    db,claim,_,prepared = delivery
    prepared.stop_file.write_bytes(b'external')
    events = db.events(claim.job_id)
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_UNATTRIBUTED_FILE$'): call(delivery)
    assert prepared.stop_file.read_bytes() == b'external' and db.events(claim.job_id) == events


def test_intent_row_without_its_event_is_insufficient(delivery):
    db,claim,_,prepared = delivery
    # Keep append-only history intact: move only the row timestamp so no event matches.
    with dal.connection_scope(db.database) as connection:
        connection.execute('UPDATE jobs SET stop_requested_ms=1001,updated_ms=1001 WHERE job_id=?',(claim.job_id,))
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_INTENT_EVENT_REQUIRED$'): call(delivery)
    assert not prepared.stop_file.exists()


def test_failed_event_after_rename_leaves_uncertainty_not_false_delivery(delivery,monkeypatch):
    db,claim,_,prepared = delivery
    def failed(*args): raise OSError('delivery record failed')
    with monkeypatch.context() as patch:
        patch.setattr(db,'_event',failed)
        with pytest.raises(JobRefused,match='^STOP_DELIVERY_UNAVAILABLE$'): call(delivery)
    assert prepared.stop_file.exists() and not claim._closed
    assert all(e['event'] != 'operator_stop_delivered' for e in db.events(claim.job_id))
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_UNATTRIBUTED_FILE$'): call(delivery)


def test_blocked_owned_operation_retains_claim_and_does_not_report_delivery(delivery,monkeypatch):
    """Use the runner's actual single owned I/O slot, not an abandoned timeout thread."""
    from comic_automation.web.jobs.runner import _IO
    from comic_automation.web.jobs import stop_delivery as module
    db,claim,_,prepared = delivery
    entered,release = threading.Event(),threading.Event(); original = module.os.fsync
    def held(fd):
        entered.set(); assert release.wait(30)
        return original(fd)
    with monkeypatch.context() as patch:
        patch.setattr(module.os,'fsync',held)
        operation = _IO('stop_delivery',lambda:call(delivery),0)
        try:
            assert entered.wait(30) and not operation.done.is_set() and not claim._closed
            assert not prepared.stop_file.exists()
        finally:
            release.set(); operation.thread.join(30)
        assert not operation.thread.is_alive() and operation.error is None
        assert operation.value == db.get(claim.job_id)


def test_repeat_requires_unchanged_delivery_evidence(delivery):
    _,_,_,prepared = delivery
    call(delivery); prepared.stop_file.write_bytes(b'changed')
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_EVIDENCE_CHANGED$'): call(delivery)


def test_row_change_between_adoption_and_delivery_refuses_before_signal_io(delivery,monkeypatch):
    from comic_automation.web.jobs import stop_delivery as module
    db,claim,_,prepared=delivery; original=module.adopt_stop_intent
    def moved(*args):
        row=original(*args)  # the adoption home lock has now been released
        with dal.connection_scope(db.database) as connection:
            connection.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(claim.job_id,))
        return row
    monkeypatch.setattr(module,'adopt_stop_intent',moved)
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_FENCED$'): call(delivery)
    assert not prepared.stop_file.exists()
    assert not (prepared.stop_file.parent/('stop.request.'+claim.nonce+'.tmp')).exists()
    assert all(e['event']!='operator_stop_delivered' for e in db.events(claim.job_id))


def test_directory_change_after_fsync_refuses_before_rename(delivery,monkeypatch):
    from comic_automation.web.jobs import stop_delivery as module
    db,claim,_,prepared=delivery; fsync=module.os.fsync; directory=module._directory; changed=[]
    def flushed(fd):
        fsync(fd); changed.append(True)
    def identity(path): return (1,1) if changed else directory(path)
    monkeypatch.setattr(module.os,'fsync',flushed)
    monkeypatch.setattr(module,'_directory',identity)
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_DIRECTORY_CHANGED$'): call(delivery)
    assert not prepared.stop_file.exists()  # a later readback refusal is too late
    assert all(e['event']!='operator_stop_delivered' for e in db.events(claim.job_id))


def test_changed_bytes_after_rename_cannot_record_delivery(delivery,monkeypatch):
    from comic_automation.web.jobs import stop_delivery as module
    db,claim,_,prepared=delivery; rename=module.os.rename
    def replaced(*args):
        rename(*args); prepared.stop_file.write_bytes(b'changed after rename')
    monkeypatch.setattr(module.os,'rename',replaced)
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_EVIDENCE_CHANGED$'): call(delivery)
    assert all(e['event']!='operator_stop_delivered' for e in db.events(claim.job_id))


def test_repeat_requires_matching_delivery_event_hash(delivery,monkeypatch):
    db,_,_,_=delivery; event=db._event
    def wrong_hash(connection,row,name,actor,now,details):
        event(connection,row,name,actor,now,{'signal_sha256':'0'*64})
    with monkeypatch.context() as patch:
        patch.setattr(db,'_event',wrong_hash)
        call(delivery)  # create the wrong event once; never rewrite append-only history
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_EVIDENCE_CHANGED$'): call(delivery)


def test_claimed_row_with_a_positive_child_is_still_not_running(intent):
    home,db,previous,claim=intent
    with dal.connection_scope(db.database) as connection:
        connection.execute('UPDATE jobs SET child_pid=111 WHERE job_id=?',(claim.job_id,))
    previous=db.get(claim.job_id); request(intent,previous)
    job=home.path/'jobs'/claim.job_id; info=job.stat()
    prepared=StopLaunch((),job/'stop.request',(info.st_dev,info.st_ino))
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_RUNNING_CHILD_REQUIRED$'):
        deliver_stop_intent(db,claim,previous,prepared)
    assert not prepared.stop_file.exists()


def test_leftover_temporary_file_is_preserved_with_a_fixed_io_refusal(delivery):
    _,claim,_,prepared=delivery
    temporary=prepared.stop_file.parent/('stop.request.'+claim.nonce+'.tmp')
    temporary.write_bytes(b'leftover')
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_UNAVAILABLE$'): call(delivery)
    assert temporary.read_bytes()==b'leftover' and not prepared.stop_file.exists()
    assert not claim._closed


def test_fsync_error_is_unavailable_without_false_delivery(delivery,monkeypatch):
    from comic_automation.web.jobs import stop_delivery as module
    db,claim,_,prepared=delivery
    def failed(*args): raise OSError('fsync failed')
    monkeypatch.setattr(module.os,'fsync',failed)
    with pytest.raises(JobRefused,match='^STOP_DELIVERY_UNAVAILABLE$'): call(delivery)
    assert not prepared.stop_file.exists() and not claim._closed
    assert all(e['event']!='operator_stop_delivered' for e in db.events(claim.job_id))
