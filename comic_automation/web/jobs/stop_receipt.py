"""Born-child receipt v2 Stop provenance; no native authority or artifact repair."""
import os
from ...database import dal
from .store import JobRefused, VerifiedRequest, MAX_COMMAND_BYTES, _json, _digest
from .watcher_gate import binding_for


def born_stop_evidence(store,row):
    """Require bound intent, console delivery event and exact private signal bytes.

    Absence of this proof never means the watcher received no stop. Unattributed
    signals and nonce temporary files remain uncertain, including in recovery.
    Caller must separately own admission and prove native/log finality.
    """
    from .receipts import _read
    root=store.path/'jobs'/row['job_id']
    command=store._command_document(row,_read(store,root/'command.json',MAX_COMMAND_BYTES))
    request=VerifiedRequest(command['tool_id'],command['operator'],command['seal'],kind=command['kind'],
        readonly=command['readonly'],dry_run=command['dry_run'],effects=tuple(command['effects']))
    if command['seal'].get('version')!=3 or row['stop_requested_ms'] is None:
        raise JobRefused('RECEIPT_STOP_EVIDENCE_REQUIRED')
    binding_for(request,command['seal'])
    if os.path.lexists(root/('stop.request.'+row['nonce']+'.tmp')):
        raise JobRefused('ORPHAN_STOP_REQUEST_TEMP')
    with dal.connection_scope(store.database,readonly=True) as db:
        intents=db.execute("SELECT * FROM job_events WHERE job_id=? AND event='operator_stop_requested' LIMIT 2",
                           (row['job_id'],)).fetchall()
        if (len(intents)!=1 or intents[0]['at_ms']!=row['stop_requested_ms']
                or intents[0]['state_version']>row['state_version']
                or intents[0]['details_json']!=_json({'phase':'intent_only'})):
            raise JobRefused('RECEIPT_STOP_INTENT_MISMATCH')
        intent=intents[0]
        delivered=db.execute("SELECT * FROM job_events WHERE job_id=? AND state_version=? "
            "AND event='operator_stop_delivered' LIMIT 2",(row['job_id'],intent['state_version'])).fetchall()
    payload=_json(dict(producer='console-stop-v1',job_id=row['job_id'],nonce=row['nonce'],
        command_digest=row['command_digest'],runner_pid=row['runner_pid'],
        runner_created_at=row['runner_created_at'])).encode('utf-8')
    digest=_digest(payload)
    if (len(delivered)!=1 or delivered[0]['details_json']!=_json({'signal_sha256':digest})
            or delivered[0]['actor']!=f"runner:{row['runner_pid']}:{row['runner_created_at']}"
            or delivered[0]['at_ms']<intent['at_ms']):
        raise JobRefused('RECEIPT_STOP_DELIVERY_MISMATCH')
    if _read(store,root/'stop.request',4096)!=payload:
        raise JobRefused('RECEIPT_STOP_SIGNAL_MISMATCH')
    return dict(intent_version=intent['state_version'],requested_ms=intent['at_ms'],
                delivered_ms=delivered[0]['at_ms'],delivery_event_seq=delivered[0]['event_seq'],signal_sha256=digest)
