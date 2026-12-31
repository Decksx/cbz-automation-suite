"""Watcher status, Start and graceful Stop behind the common request gates."""
from .watcher_observer import unknown


def dispatch(app, req):
    """Keep parameter-free status distinct from the shared POST Start service."""
    from .app import error_response, json_response
    if req.path == '/api/watcher/start':
        from .tool_routes import start_watcher
        return start_watcher(app, req)
    if req.path == '/api/watcher/stop':
        return stop_watcher(app, req)
    if req.path != '/api/watcher':
        return None
    if req.method != 'GET':
        response = error_response(405, 'METHOD_NOT_ALLOWED', 'Watcher status requires GET.')
        response.headers.append(('Allow', 'GET'))
        return response
    if req.environ.get('QUERY_STRING') or req.environ.get('HTTP_TRANSFER_ENCODING'):
        return error_response(400, 'INVALID_WATCHER_REQUEST', 'Watcher status accepts no parameters.')
    try:
        length = int(req.environ.get('CONTENT_LENGTH') or 0)
    except (TypeError, ValueError):
        length = -1
    if length != 0:
        return error_response(400, 'INVALID_WATCHER_REQUEST', 'Watcher status accepts no body.')
    service = getattr(app, 'watcher', None)
    try:
        return json_response(unknown() if service is None else service.get())
    except Exception:
        return json_response(unknown())


def stop_watcher(app, req):
    """Record graceful intent; native delivery belongs to the existing runner."""
    import sqlite3
    from .app import error_response, json_response
    from .jobs.store import JobRefused
    from .jobs.actions import NotStoppable
    from .state_dir import StateDirRefused
    if req.method != 'POST':
        response=error_response(405,'METHOD_NOT_ALLOWED','Watcher Stop requires POST.')
        response.headers.append(('Allow','POST'))
        return response
    if req.query or type(req.body) is not dict or set(req.body)!={'job_id','nonce','state_version'}:
        return error_response(400,'INVALID_JOB_ACTION','Supply job_id, nonce and state_version.')
    service=getattr(app,'jobs',None)
    handler=getattr(service,'stop_watcher',None)
    if not callable(handler) or req.session is None:
        return error_response(503,'JOB_SERVICE_UNAVAILABLE','Job service is unavailable.')
    try:
        return json_response(handler(req.body['job_id'],req.body['nonce'],req.body['state_version'],
                                     actor=req.session.operator))
    except NotStoppable as exc:
        return error_response(409,'NOT_STOPPABLE',exc.reason,{'reason':exc.reason})
    except JobRefused as exc:
        code=str(exc)
        if code=='ACTION_FENCED':code='STALE'
        status=404 if code=='JOB_NOT_FOUND' else 400 if code in ('INVALID_JOB_ID','INVALID_JOB_ACTION') else 409
        return error_response(status,code,code)
    except (StateDirRefused,OSError,sqlite3.Error):
        # An I/O error may follow a committed intent; the browser must refresh.
        return error_response(503,'JOB_ACTION_UNAVAILABLE','Refresh the job before retrying Stop.')
