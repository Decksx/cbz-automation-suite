"""Read-only watcher status after the existing Host/session/browser-key gates."""
from .watcher_observer import unknown


def dispatch(app, req):
    """Accept only a parameter-free GET; no HEAD/OPTIONS observation shortcut."""
    from .app import error_response, json_response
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
