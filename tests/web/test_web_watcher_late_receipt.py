"""Late-receipt boundary guards; native proof isolation is explicit here."""
import os
import pytest
from comic_automation.database import dal
from comic_automation.web.jobs import late_receipt as m
from comic_automation.web.jobs.store import JobRefused, _digest
from test_web_watcher_stop_delivery import delivery, intent, runner_fixture  # noqa: F401

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows private non-replacing archive')


@pytest.fixture
def isolated(delivery,monkeypatch):
    store,claim,_,prepared=delivery; raw=b'isolated old receipt'
    (prepared.stop_file.parent/'exit.json').write_bytes(raw)
    # Guard-order tests isolate native/canonical proof; real contained cases do not.
    monkeypatch.setattr(m.receipts,'read_for_finalization',lambda *args:(None,_digest(raw)))
    monkeypatch.setattr(m,'record_undelivered_exit',lambda *args,**kwargs:store.get(claim.job_id))
    monkeypatch.setattr(m.receipts,'publish',lambda *args,**kwargs:None)
    return delivery


def call(data,attempted=False):
    store,claim,previous,_=data
    return m.republish_after_late_intent(store,claim,previous,object(),object(),
                                       attempted=attempted,outcome_mapper=lambda code:'succeeded')


@pytest.mark.parametrize('attempted',[True,None,0])
def test_attempted_or_unknown_publication_cannot_replace_a_receipt(isolated,attempted):
    with pytest.raises(JobRefused,match='^STOP_PUBLICATION_OUTCOME_UNKNOWN$'): call(isolated,attempted)
    assert not (isolated[3].stop_file.parent/'exit.before_stop.json').exists()


@pytest.mark.parametrize('stage',['entry','before_archive','before_audit'])
def test_row_fences_prevent_late_proof_actions(isolated,monkeypatch,stage):
    store,claim,_,prepared=isolated; root=prepared.stop_file.parent
    def move():
        with dal.connection_scope(store.database) as db:
            db.execute("UPDATE jobs SET outcome='changed' WHERE job_id=?",(claim.job_id,))
    if stage=='entry':
        adopt=m.adopt_stop_intent
        def adopted(*args): result=adopt(*args); move(); return result
        monkeypatch.setattr(m,'adopt_stop_intent',adopted)
    elif stage=='before_archive':
        def recorded(*args,**kwargs): result=store.get(claim.job_id); move(); return result
        monkeypatch.setattr(m,'record_undelivered_exit',recorded)
    else:
        rename=m.os.rename
        def renamed(*args): rename(*args); move()
        monkeypatch.setattr(m.os,'rename',renamed)
    with pytest.raises(JobRefused,match='^LATE_RECEIPT_FENCED$'): call(isolated)
    if stage!='before_audit': assert not (root/'exit.before_stop.json').exists()
    assert all(e['event']!='receipt_archived_before_stop' for e in store.events(claim.job_id))


def test_archive_collision_after_verification_preserves_both_files(isolated,monkeypatch):
    store,claim,_,prepared=isolated; root=prepared.stop_file.parent
    def recorded(*args,**kwargs):
        (root/'exit.before_stop.json').write_bytes(b'occupied')
        return store.get(claim.job_id)
    monkeypatch.setattr(m,'record_undelivered_exit',recorded)
    with pytest.raises(JobRefused,match='^LATE_RECEIPT_ARCHIVE_EXISTS$'): call(isolated)
    assert (root/'exit.before_stop.json').read_bytes()==b'occupied'
    assert (root/'exit.json').read_bytes()==b'isolated old receipt'
