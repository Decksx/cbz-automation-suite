"""Internal exact-claim validation of one accepted Stop-intent generation.

Not wired into Runner yet: delivery and receipt integration must accompany any
change to its wait-only supervision. This read grants no no-child or exit proof.
"""
from ...database import dal
from .store import JobRefused, RunnerClaim, MAX_COMMAND_BYTES
from .watcher_gate import binding_for
from .store import VerifiedRequest


def adopt_stop_intent(store, claim, previous):
    """Return only the same live claim's single, otherwise unchanged v3 intent row.

    previous is the trusted runner's complete pre-intent row, never browser JSON.
    Admission exclusion covers the read and bounded command validation. Reuse the
    physical claim fence before and after file I/O. Nothing is written or released;
    the caller must retain this row as its new snapshot for subsequent operations.
    """
    if not isinstance(claim, RunnerClaim):
        raise JobRefused('LIVE_MATCHING_CLAIM_REQUIRED')
    if (type(previous) is not dict or previous.get('state') not in ('claimed','running')
            or type(previous.get('state_version')) is not int
            or not 0 < previous['state_version'] < 2**63-1
            or previous.get('stop_requested_ms') is not None
            or type(previous.get('updated_ms')) is not int):
        raise JobRefused('STOP_ADOPTION_FENCED')
    version, state = previous['state_version']+1, previous['state']
    with store._home(job_id=claim.job_id):
        with dal.connection_scope(store.database, readonly=True) as db:
            current = dict(store._claimed_row(db,claim,version,state))
        requested = current['stop_requested_ms']
        expected = dict(previous, state_version=version,
                        stop_requested_ms=requested, updated_ms=requested)
        if (type(requested) is not int or not previous['updated_ms'] <= requested < 2**48
                or current != expected):
            raise JobRefused('STOP_ADOPTION_FENCED')
        with (store.path/'jobs'/claim.job_id/'command.json').open('rb') as stream:
            raw = stream.read(MAX_COMMAND_BYTES+1)
        command = store._command_document(current,raw)
        request = VerifiedRequest(command['tool_id'],command['operator'],command['seal'],
            kind=command['kind'],readonly=command['readonly'],dry_run=command['dry_run'],
            effects=tuple(command['effects']))
        binding_for(request,command['seal'])
        if command['seal']['version'] != 3:
            raise JobRefused('WATCHER_GRACEFUL_STOP_REQUIRED')
        store._check_job(claim.job_id)
        with dal.connection_scope(store.database, readonly=True) as db:
            final = dict(store._claimed_row(db,claim,version,state))
        if final != current:
            raise JobRefused('STOP_ADOPTION_FENCED')
        return final
