"""Claimed pre-birth receipt v2; positive live no-attempt proof, never child-null inference."""
import json
import os
from ...database import dal
from .. import state_dir
from .store import JobRefused, ProcessIdentity, MAX_COMMAND_BYTES, _json, _digest
from .stop_adoption import adopt_stop_intent
from .receipts import _read, _identity, MAX_RECEIPT_BYTES


def _evidence(store,row):
    """Validate durable no-attempt evidence; this grants no fresh native authority."""
    command=store._command_document(row,_read(store,store.path/'jobs'/row['job_id']/'command.json',MAX_COMMAND_BYTES))
    from .watcher_gate import binding_for
    from .store import VerifiedRequest
    binding_for(VerifiedRequest(command['tool_id'],command['operator'],command['seal'],kind=command['kind'],
        readonly=command['readonly'],dry_run=command['dry_run'],effects=tuple(command['effects'])),command['seal'])
    if command['seal']['version']!=3 or row['stop_requested_ms'] is None:
        raise JobRefused('PREBIRTH_STOP_POLICY_REQUIRED')
    if any(row[key] is not None for key in ('child_pid','child_created_at','job_object_name')):
        raise JobRefused('PREBIRTH_STOP_CHILD_RECORDED')
    with dal.connection_scope(store.database,readonly=True) as db:
        intents=db.execute("SELECT * FROM job_events WHERE job_id=? AND event='operator_stop_requested' LIMIT 2",
                           (row['job_id'],)).fetchall()
        proof=db.execute("SELECT * FROM job_events WHERE job_id=? AND event='stop_before_birth_proven' LIMIT 2",
                         (row['job_id'],)).fetchall()
    if (len(intents)!=1 or intents[0]['at_ms']!=row['stop_requested_ms']
            or intents[0]['details_json']!=_json({'phase':'intent_only'})):
        raise JobRefused('PREBIRTH_STOP_INTENT_REQUIRED')
    version=intents[0]['state_version']
    try:
        details=json.loads(proof[0]['details_json']) if len(proof)==1 else {}
    except (ValueError,TypeError):
        raise JobRefused('PREBIRTH_STOP_PROOF_REQUIRED') from None
    exception_class=details.get('pre_attempt_exception') if type(details) is dict else False
    if (len(proof)!=1 or proof[0]['state_version']!=version or version>row['state_version']
            or proof[0]['actor']!=f"runner:{row['runner_pid']}:{row['runner_created_at']}"
            or proof[0]['at_ms']<intents[0]['at_ms']
            or (exception_class is not None and type(exception_class) is not str)
            or proof[0]['details_json']!=_json({'proof':'never_attempted','intent_version':version,
                                               'pre_attempt_exception':exception_class})):
        raise JobRefused('PREBIRTH_STOP_PROOF_REQUIRED')
    return dict(intent_version=version,requested_ms=intents[0]['at_ms'],
                no_birth_event_seq=proof[0]['event_seq'],no_birth_recorded_ms=proof[0]['at_ms'],
                proof='never_attempted',pre_attempt_exception=exception_class)


def _document(store,row,ended_ms):
    evidence=_evidence(store,row)
    if type(ended_ms) is not int or not evidence['no_birth_recorded_ms']<=ended_ms<2**48:
        raise JobRefused('PREBIRTH_STOP_TIME_INVALID')
    runner=ProcessIdentity(row['runner_pid'],int(row['runner_created_at']),row['runner_session_id'])
    return dict(version=2,kind='prebirth_stop',job_id=row['job_id'],nonce=row['nonce'],
        state_identity=list(store.identity),command_digest=row['command_digest'],seal_digest=row['seal_digest'],
        runner=_identity(runner),child=None,job_object_name=None,exit_code=None,state='refused',
        outcome='OPERATOR_STOP_BEFORE_TOOL',ended_ms=ended_ms,stop={'requested':True,'delivered':False},
        logs=None,descendants=None,stop_evidence=evidence)


def read_claimed_stop_receipt(store,row):
    """Check canonical prebirth bytes; recovery/native/ledger transitions stay separate.

    A durable producer event, not an empty child column, establishes the recorded
    no-attempt assertion. This validator alone never releases admission.
    """
    raw=_read(store,store.path/'jobs'/row['job_id']/'exit.json',MAX_RECEIPT_BYTES)
    try:
        doc=json.loads(raw)
        expected=_document(store,row,doc.get('ended_ms') if type(doc) is dict else None)
    except (ValueError,TypeError):
        raise JobRefused('PREBIRTH_STOP_RECEIPT_INVALID') from None
    if raw!=_json(expected).encode('utf-8'):
        raise JobRefused('PREBIRTH_STOP_RECEIPT_MISMATCH')
    return expected,_digest(raw)


def finish_claimed_stop(store,claim,previous,*,attempted,pre_attempt_exception=None):
    """Publish proof before refusing, inside an owned worker after helper cleanup.

    attempted is retained Runner.start control flow, never JSON or reconstruction
    from a missing child. Failed or ambiguous launch attempts do not qualify.
    Partial persistence leaves admission held and artifacts intact for recovery.
    """
    if attempted is not False:
        raise JobRefused('PREBIRTH_STOP_NO_ATTEMPT_REQUIRED')
    row=adopt_stop_intent(store,claim,previous)
    if row['state']!='claimed': raise JobRefused('PREBIRTH_STOP_CLAIMED_REQUIRED')
    if any(row[key] is not None for key in ('child_pid','child_created_at','job_object_name')):
        raise JobRefused('PREBIRTH_STOP_CHILD_RECORDED')
    with store._home(job_id=claim.job_id):
        root=store.path/'jobs'/claim.job_id
        target,temporary=root/'exit.json',root/'exit.json.tmp'
        state_dir.check_private(store.path,[target,temporary])
        if any(os.path.lexists(p) for p in (target,temporary,root/'stop.request',root/('stop.request.'+claim.nonce+'.tmp'))):
            raise JobRefused('PREBIRTH_STOP_ARTIFACT_UNCERTAIN')
        with store._write() as db:
            current=dict(store._claimed_row(db,claim,row['state_version'],'claimed'))
            if current!=row: raise JobRefused('PREBIRTH_STOP_FENCED')
            intents=db.execute("SELECT at_ms,details_json FROM job_events WHERE job_id=? AND state_version=? "
                "AND event='operator_stop_requested' LIMIT 2",(claim.job_id,row['state_version'])).fetchall()
            if (len(intents)!=1 or intents[0]['at_ms']!=row['stop_requested_ms']
                    or intents[0]['details_json']!=_json({'phase':'intent_only'})):
                raise JobRefused('PREBIRTH_STOP_INTENT_REQUIRED')
            existing=db.execute("SELECT event_seq FROM job_events WHERE job_id=? AND event='stop_before_birth_proven' LIMIT 1",
                                (claim.job_id,)).fetchone()
            if existing is not None: raise JobRefused('PREBIRTH_STOP_PROOF_EXISTS')
            now=store._time(db)
            store._event(db,current,'stop_before_birth_proven',f'runner:{claim.runner.pid}:{claim.runner.created_at}',now,
                         {'proof':'never_attempted','intent_version':row['state_version'],
                          'pre_attempt_exception':pre_attempt_exception})
        payload=_json(_document(store,row,store.clock_ms())).encode('utf-8')
        with temporary.open('xb') as stream:
            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
        state_dir.check_private(store.path,[target,temporary])
        os.rename(temporary,target)  # Windows refuses any unexplained destination
        if _read(store,target,MAX_RECEIPT_BYTES)!=payload: raise JobRefused('PREBIRTH_STOP_READBACK_CHANGED')
        receipt,digest=read_claimed_stop_receipt(store,row)
        with store._write() as db:
            current=dict(store._claimed_row(db,claim,row['state_version'],'claimed'))
            if current!=row: raise JobRefused('PREBIRTH_STOP_FENCED')
            now=store._time(db)
            if now<receipt['ended_ms']: raise JobRefused('RECEIPT_FROM_FUTURE')
            db.execute("UPDATE jobs SET state='refused',state_version=state_version+1,updated_ms=?,outcome=? WHERE job_id=?",
                       (now,'OPERATOR_STOP_BEFORE_TOOL',claim.job_id))
            result=dict(db.execute('SELECT * FROM jobs WHERE job_id=?',(claim.job_id,)).fetchone())
            store._event(db,result,'refused_prebirth_stop',f'runner:{claim.runner.pid}:{claim.runner.created_at}',now,
                         {'receipt_sha256':digest})
        return result
