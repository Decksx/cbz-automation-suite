"""Internal retained-worker Stop publication; no public route or runner wiring.

Call only from an owned I/O operation. Blocking publication must retain the claim
and worker until actual completion. A file without the delivery event is uncertain,
not proof of console delivery; this helper does not repair that partial state.
"""
import os
from ...database import dal
from ..watcher_stop_launch import StopLaunch, _directory
from .stop_adoption import adopt_stop_intent
from .receipts import _read
from .store import JobRefused, _json, _digest


def deliver_stop_intent(store, claim, previous, prepared):
    """Adopt one bound intent and atomically publish its fixed private signal.

    prepared is the runner's retained birth-time StopLaunch, never request JSON.
    A repeat needs both the matching private file and the committed delivery event.
    Storage failure after rename leaves admission/claim held and requires recovery;
    mere file presence is never promoted to a successful delivery on a new call.
    STOP_DELIVERY_UNAVAILABLE means I/O failed at an unknown publication stage;
    it must never be presented as proof that the watcher received no signal.
    """
    try:
        return _deliver_stop_intent(store,claim,previous,prepared)
    except OSError:
        raise JobRefused('STOP_DELIVERY_UNAVAILABLE') from None


def _deliver_stop_intent(store, claim, previous, prepared):
    if type(prepared) is not StopLaunch:
        raise JobRefused('STOP_DELIVERY_BINDING_REQUIRED')
    row = adopt_stop_intent(store,claim,previous)
    if row['state'] != 'running' or type(row['child_pid']) is not int or row['child_pid'] <= 0:
        raise JobRefused('STOP_DELIVERY_RUNNING_CHILD_REQUIRED')
    job = store.path/'jobs'/claim.job_id
    path = job/'stop.request'
    if prepared.stop_file != path:
        raise JobRefused('STOP_DELIVERY_PATH_CHANGED')
    payload = _json(dict(producer='console-stop-v1',job_id=claim.job_id,nonce=claim.nonce,
        command_digest=row['command_digest'],runner_pid=claim.runner.pid,
        runner_created_at=str(claim.runner.created_at))).encode('utf-8')
    details = _json({'signal_sha256':_digest(payload)})
    with store._home(job_id=claim.job_id):
        if _directory(job) != prepared.job_identity:
            raise JobRefused('STOP_DELIVERY_DIRECTORY_CHANGED')
        with dal.connection_scope(store.database,readonly=True) as db:
            current = dict(store._claimed_row(db,claim,row['state_version'],row['state']))
            intents = db.execute("SELECT at_ms,details_json FROM job_events WHERE job_id=? "
                "AND state_version=? AND event='operator_stop_requested' LIMIT 2",
                (claim.job_id,row['state_version'])).fetchall()
            delivered = db.execute("SELECT details_json FROM job_events WHERE job_id=? "
                "AND state_version=? AND event='operator_stop_delivered' LIMIT 2",
                (claim.job_id,row['state_version'])).fetchall()
        if current != row:
            raise JobRefused('STOP_DELIVERY_FENCED')
        if (len(intents) != 1 or intents[0]['at_ms'] != row['stop_requested_ms']
                or intents[0]['details_json'] != _json({'phase':'intent_only'})):
            raise JobRefused('STOP_DELIVERY_INTENT_EVENT_REQUIRED')
        if delivered:
            if len(delivered) != 1 or delivered[0]['details_json'] != details or _read(store,path,4096) != payload:
                raise JobRefused('STOP_DELIVERY_EVIDENCE_CHANGED')
            return row
        if os.path.lexists(path):
            raise JobRefused('STOP_DELIVERY_UNATTRIBUTED_FILE')
        temporary = job/('stop.request.'+claim.nonce+'.tmp')
        # Exclusive creation and rename refuse stale or externally-created paths.
        # Never remove/replace an unexplained entry to make publication succeed.
        with temporary.open('xb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        store._check_job(claim.job_id)
        if _directory(job) != prepared.job_identity:
            raise JobRefused('STOP_DELIVERY_DIRECTORY_CHANGED')
        os.rename(temporary,path)  # Windows atomic rename, refuses an existing destination
        store._check_job(claim.job_id)
        if _read(store,path,4096) != payload or _directory(job) != prepared.job_identity:
            raise JobRefused('STOP_DELIVERY_EVIDENCE_CHANGED')
        with store._write() as db:
            final = dict(store._claimed_row(db,claim,row['state_version'],row['state']))
            if final != row:
                raise JobRefused('STOP_DELIVERY_FENCED')
            now = store._time(db)
            store._event(db,final,'operator_stop_delivered',
                         f'runner:{claim.runner.pid}:{claim.runner.created_at}',now,
                         {'signal_sha256':_digest(payload)})
        return row
