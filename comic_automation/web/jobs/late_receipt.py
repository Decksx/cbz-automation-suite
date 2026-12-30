"""Owned-runner replacement of a verified stale receipt after a late Stop intent."""
import os
from ...database import dal
from .. import state_dir
from . import receipts
from .store import JobRefused
from .stop_adoption import adopt_stop_intent
from .stop_undelivered import record_undelivered_exit


def republish_after_late_intent(store,claim,previous,process,pump,*,attempted,outcome_mapper):
    """Preserve the exact old receipt, then publish current no-dispatch provenance.

    This requires the same retained live runner, positive native/log finality,
    a valid old receipt against its trusted snapshot, and no publication attempt.
    It is not an orphan repair API. Any partial error keeps admission uncertain;
    no artifact is deleted or silently overwritten to make a retry succeed.
    """
    try:
        return _republish(store,claim,previous,process,pump,attempted,outcome_mapper)
    except OSError:
        raise JobRefused('LATE_RECEIPT_IO_UNCERTAIN') from None


def _republish(store,claim,previous,process,pump,attempted,outcome_mapper):
    if attempted is not False:
        raise JobRefused('STOP_PUBLICATION_OUTCOME_UNKNOWN')
    row=adopt_stop_intent(store,claim,previous)
    root=store.path/'jobs'/claim.job_id
    target,archive=root/'exit.json',root/'exit.before_stop.json'
    with store._home(job_id=claim.job_id):
        with dal.connection_scope(store.database,readonly=True) as db:
            current=dict(store._claimed_row(db,claim,row['state_version'],'running'))
        if current!=row:
            raise JobRefused('LATE_RECEIPT_FENCED')
        _,digest=receipts.read_for_finalization(store,previous,claim,process,pump,outcome_mapper)
        state_dir.check_private(store.path,[target,archive])
        if os.path.lexists(archive):
            raise JobRefused('LATE_RECEIPT_ARCHIVE_EXISTS')
    row=record_undelivered_exit(store,claim,previous,process,pump,attempted=attempted)
    with store._home(job_id=claim.job_id):
        with dal.connection_scope(store.database,readonly=True) as db:
            current=dict(store._claimed_row(db,claim,row['state_version'],'running'))
        if current!=row:
            raise JobRefused('LATE_RECEIPT_FENCED')
        raw=receipts._read(store,target,receipts.MAX_RECEIPT_BYTES)
        if receipts._digest(raw)!=digest:
            raise JobRefused('LATE_RECEIPT_CHANGED')
        state_dir.check_private(store.path,[target,archive])
        if os.path.lexists(archive):
            raise JobRefused('LATE_RECEIPT_ARCHIVE_EXISTS')
        os.rename(target,archive)  # Windows refuses an existing archive destination
        if receipts._read(store,archive,receipts.MAX_RECEIPT_BYTES)!=raw:
            raise JobRefused('LATE_RECEIPT_ARCHIVE_CHANGED')
        with store._write() as db:
            final=dict(store._claimed_row(db,claim,row['state_version'],'running'))
            if final!=row:
                raise JobRefused('LATE_RECEIPT_FENCED')
            now=store._time(db)
            store._event(db,final,'receipt_archived_before_stop',
                f'runner:{claim.runner.pid}:{claim.runner.created_at}',now,
                {'path':'exit.before_stop.json','sha256':digest})
    receipts.publish(store,claim,row['state_version'],process,pump,outcome_mapper=outcome_mapper)
    return row
