"""Authenticated log streaming behind ConsoleApp's common M2 request gates."""
import logging
import sqlite3

from .app import Response, error_response
from .jobs.logs import decode_cursor, validate_job_id
from .jobs.store import JobRefused
from .state_dir import StateDirRefused

log = logging.getLogger("comic_automation.web")


def stream_response(app, req, job_id):
    """Reserve before headers, transfer close ownership, and never open on HEAD."""
    if req.method not in ("GET", "HEAD"):
        return error_response(405, "METHOD_NOT_ALLOWED", "Log streams require GET.")
    try:
        if req.query:
            raise JobRefused("INVALID_JOB_QUERY")
        validate_job_id(job_id)
        cursor = req.environ.get("HTTP_LAST_EVENT_ID", "0")
        decode_cursor(cursor)
        service = getattr(app, "jobs", None)
        if service is None:
            raise JobRefused("JOB_SERVICE_UNAVAILABLE")
        if req.method == "HEAD":
            service.read_job(job_id, limit=1)
            return Response(200, content_type="text/event-stream", headers=[("Cache-Control", "no-store")])
        session = req.session
        if session is None or not app.secrets.session_valid(session):
            return error_response(401, "SESSION_EXPIRED", "Session expired. Relaunch the console to sign in.")
        subscription = service.subscribe_logs(job_id, cursor=cursor,
            session_valid=lambda: app.secrets.session_valid(session))
        return Response(200, content_type="text/event-stream", stream=subscription)
    except JobRefused as exc:
        code = str(exc)
        if code == "JOB_NOT_FOUND":
            return error_response(404, code, "No such job.")
        if code in {"INVALID_JOB_ID", "INVALID_LOG_CURSOR", "INVALID_JOB_QUERY"}:
            return error_response(400, code, "Invalid stream identity or cursor.")
        if code == "STREAM_LIMIT":
            return error_response(429, code, "Eight log streams are already open.")
        if code == "SESSION_INVALID":
            return error_response(401, "SESSION_EXPIRED", "Session expired. Relaunch the console to sign in.")
        log.warning("Log stream refused: %s", exc)
    except (StateDirRefused, OSError, sqlite3.Error):
        log.exception("Log stream unavailable")
    return error_response(503, "LOG_UNAVAILABLE", "Log streaming is unavailable. Try refreshing.")
