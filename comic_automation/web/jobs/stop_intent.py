"""Internal durable graceful intent; no public action, signal or terminal proof.

Only future trusted JobActions wiring may expose this after delivery/receipt
integration. Current public stop behavior remains unchanged. Admitted v3 jobs
need the pre-birth receipt branch before this helper can accept their intent.
"""
from ...database import dal
from .actions import _validate, _row, _TERMINAL, NotStoppable
from .store import JobRefused, VerifiedRequest, MAX_COMMAND_BYTES
from .watcher_gate import binding_for


def record_stop_intent(store, job_id, nonce, version, *, actor):
    """Record exactly one fenced claimed/running v3 watcher stop request.

    Read the bounded immutable command outside the write transaction, under
    existing admission exclusion. Recheck the entire row before the short
    intent/event transaction. No native observation, claim acquisition, file
    publication, terminal transition or admission release occurs here.
    """
    _validate(job_id, nonce, version, actor)
    with store._home(job_id=job_id):
        with dal.connection_scope(store.database, readonly=True) as db:
            old = _row(db, job_id, nonce, version)
        if old['state'] in _TERMINAL:
            return old
        if old['state'] == 'uncertain':
            raise NotStoppable('RECHECK_REQUIRED')
        if old['state'] not in ('claimed','running'):
            raise JobRefused('WATCHER_PREBIRTH_STOP_NOT_READY')
        if old['stop_requested_ms'] is not None:
            return old  # fresh fence, already accepted intent; no new command I/O
        path = store.path/'jobs'/job_id/'command.json'
        with path.open('rb') as stream:
            raw = stream.read(MAX_COMMAND_BYTES+1)
        command = store._command_document(old, raw)
        store._check_job(job_id)
        request = VerifiedRequest(command['tool_id'], command['operator'], command['seal'],
            kind=command['kind'], readonly=command['readonly'], dry_run=command['dry_run'],
            effects=tuple(command['effects']))
        binding_for(request, command['seal'])
        if command['seal']['version'] != 3:
            raise JobRefused('WATCHER_GRACEFUL_STOP_REQUIRED')
        with store._write() as db:
            current = _row(db, job_id, nonce, version)
            if current != old:
                raise JobRefused('ACTION_FENCED')
            now = store._time(db)
            changed = db.execute("UPDATE jobs SET stop_requested_ms=?,state_version=state_version+1,updated_ms=? "
                "WHERE job_id=? AND nonce=? AND state_version=? AND state=? AND stop_requested_ms IS NULL",
                (now,now,job_id,nonce,version,current['state']))
            if changed.rowcount != 1:
                raise JobRefused('ACTION_FENCED')
            result = dict(db.execute('SELECT * FROM jobs WHERE job_id=?',(job_id,)).fetchone())
            store._event(db,result,'operator_stop_requested',actor,now,{'phase':'intent_only'})
            return result
