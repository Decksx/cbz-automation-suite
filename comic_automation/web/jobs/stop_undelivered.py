"""Record a live runner's positive no-dispatch outcome after born-child finality."""
import os
from ...database import dal
from .store import JobRefused, _json
from .stop_adoption import adopt_stop_intent
from .receipts import _native_log_proof


def record_undelivered_exit(store,claim,previous,process,pump,*,attempted):
    """Adopt intent only when this retained runner never attempted publication.

    Called inside the owned I/O slot after native/log settlement. False is live
    runner memory, not inferred from a missing event/file or accepted from JSON.
    Partial/failed attempts never qualify. It records evidence, not a terminal
    state, and never releases admission or creates/removes a signal artifact.
    """
    if attempted is not False:
        raise JobRefused('STOP_PUBLICATION_OUTCOME_UNKNOWN')
    row=adopt_stop_intent(store,claim,previous)
    with store._home(job_id=claim.job_id):
        with dal.connection_scope(store.database,readonly=True) as db:
            current=dict(store._claimed_row(db,claim,row['state_version'],'running'))
            intents=db.execute("SELECT at_ms,details_json FROM job_events WHERE job_id=? AND state_version=? "
                "AND event='operator_stop_requested' LIMIT 2",(claim.job_id,row['state_version'])).fetchall()
            outcomes=db.execute("SELECT event_seq FROM job_events WHERE job_id=? AND state_version=? "
                "AND event IN ('operator_stop_delivered','operator_stop_not_delivered') LIMIT 1",
                (claim.job_id,row['state_version'])).fetchall()
        if current!=row:
            raise JobRefused('STOP_UNDELIVERED_FENCED')
        if (len(intents)!=1 or intents[0]['at_ms']!=row['stop_requested_ms']
                or intents[0]['details_json']!=_json({'phase':'intent_only'})):
            raise JobRefused('STOP_UNDELIVERED_INTENT_REQUIRED')
        if outcomes:
            raise JobRefused('STOP_PUBLICATION_OUTCOME_CONFLICT')
        _native_log_proof(store,row,claim,process,pump)
        store._check_job(claim.job_id)
        root=store.path/'jobs'/claim.job_id
        if any(os.path.lexists(path) for path in
               (root/'stop.request',root/('stop.request.'+claim.nonce+'.tmp'))):
            raise JobRefused('STOP_UNDELIVERED_ARTIFACT_UNCERTAIN')
        with store._write() as db:
            final=dict(store._claimed_row(db,claim,row['state_version'],'running'))
            if final!=row:
                raise JobRefused('STOP_UNDELIVERED_FENCED')
            now=store._time(db)
            store._event(db,final,'operator_stop_not_delivered',
                f'runner:{claim.runner.pid}:{claim.runner.created_at}',now,
                {'outcome':'child_exited_before_dispatch'})
        return row
