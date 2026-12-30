"""Tool catalogue, preview and run behind ConsoleApp's common M2 gates (M4c contract §2-§3).

Every route here is reached only after ConsoleApp has checked the Host, the
session and (for POST) the CSRF token, and refused argv/cmd/command fields.
Preview admits nothing. A run admits only through the supervisor, whose store
calls the bound registry verifier. That is where the previewed seal
digest and the confirmation are checked, inside the call whose seal is persisted.
"""
from __future__ import annotations

import logging
import sqlite3

from .jobs.store import JobRefused
from .jobs.supervisor import SpawnUnconfirmed
from .launch_registry import SUPPORTED_TOOLS, ParamRefused
from .state_dir import StateDirRefused
from .watcher_observer import FreshObservationRefused

log = logging.getLogger("comic_automation.web")

_MESSAGES = {
    "INCOMPATIBLE": "Another job is running, or the watcher's state can't be confirmed yet.",
    "JOB_UNCERTAIN": "A job's state is uncertain. Recheck it before starting another.",
    "PREVIEW_STALE": "Something changed since the preview. Preview again before running.",
    "CONFIRMATION_REQUIRED": "A normal (writing) run must be confirmed.",
    "WATCHER_RUNNING": "The watcher could be running. Check its status before trying again.",
    "LAUNCH_ENVIRONMENT": ("This console was started from a restricted shell, so it can't launch jobs. "
                           "Close it and start it again from the CBZ Console shortcut."),
}


# Dedicated routes use the watcher verifier and fresh admission proof. Generic
# registry methods still exclude it; this flag only offers the reviewed UI.
DEDICATED_START_TOOLS = frozenset({"watcher"})


def _summary(tool) -> dict:
    return {"id": tool.id, "label": tool.raw.get("label", tool.id), "domain": tool.raw.get("domain"),
            "kind": tool.kind, "effects": tool.effects, "dry_run_supported": bool(tool.dry_run_param),
            "launchable": tool.id in SUPPORTED_TOOLS or tool.id in DEDICATED_START_TOOLS,
            "previewable": tool.id in SUPPORTED_TOOLS or tool.id in DEDICATED_START_TOOLS}


def _refusal(exc: JobRefused):
    """Map an admission or preview refusal to its public HTTP response (contract §3)."""
    from .app import error_response
    code = str(exc)
    if isinstance(exc, ParamRefused):
        return error_response(422, "INVALID_PARAMETERS", "Check the highlighted settings.",
                              {"errors": [{"key": exc.key, "code": code}]})
    if code == "UNKNOWN_TOOL":
        return error_response(404, code, "No such runnable tool.")
    if code == "INVALID_REQUEST":
        return error_response(422, code, "The request is not a valid tool request.")
    if code == "JOB_ACTIVE_OR_WATCHER_UNKNOWN":
        return error_response(409, "INCOMPATIBLE", _MESSAGES["INCOMPATIBLE"])
    if code == "WATCHER_RUNNING" or code.startswith("WATCHER_RUNNING:"):
        # These fixed gate refusals precede admission. Keep internal evidence
        # reasons out of the response; a 5xx would wrongly suggest a birth.
        return error_response(409, "WATCHER_RUNNING", _MESSAGES["WATCHER_RUNNING"])
    if code in ("JOB_UNCERTAIN", "PREVIEW_STALE", "CONFIRMATION_REQUIRED"):
        return error_response(409, code, _MESSAGES[code])
    if code == "DETACHED_RUNNER_PARENT_IN_JOB":
        # Supervisor.submit checks this before admission, so nothing was
        # admitted: a 4xx keeps the page's "not started" reading honest, where
        # the generic 503 told the operator a job might have started.
        return error_response(409, "LAUNCH_ENVIRONMENT", _MESSAGES["LAUNCH_ENVIRONMENT"])
    log.warning("Tool request unavailable: %s", exc)
    return error_response(503, "TOOL_UNAVAILABLE", "Tools are unavailable right now. Try refreshing.")


def start_watcher(app, req):
    """Serve BOTH Start aliases through one supervisor call after common gates.

    The browser supplies intent and a preview digest, never an absence result.
    RegistryBindings rebuilds the seal and JobStore independently obtains a
    fresh proof after command readback. Do not observe or admit in this route.
    Catalogue activation and console ownership projection are separate slices.
    """
    from .app import error_response, json_response
    if req.method != "POST":
        response = error_response(405, "METHOD_NOT_ALLOWED", "Watcher Start requires POST.")
        response.headers.append(("Allow", "POST"))
        return response
    try:
        body = req.body
        if (req.query or type(body) is not dict
                or set(body) != {"params", "seal_digest", "confirm_normal_run"}):
            raise JobRefused("INVALID_REQUEST")
        registry, jobs = getattr(app, "tools", None), getattr(app, "jobs", None)
        if (registry is None or "watcher" not in registry.tools
                or getattr(app, "watcher", None) is None or jobs is None):
            raise JobRefused("JOB_SERVICE_UNAVAILABLE")
        row = jobs.submit({"tool": "watcher", "params": body["params"],
                           "expect_seal_digest": body["seal_digest"],
                           "confirm_normal_run": body["confirm_normal_run"]})
        return json_response({"job_id": row["job_id"]}, 202)
    except SpawnUnconfirmed as exc:
        # Admission already committed; never resubmit after uncertain spawn.
        return json_response({"job_id": exc.job_id, "spawn": "unconfirmed"}, 202)
    except JobRefused as exc:
        return _refusal(exc)
    except (FreshObservationRefused, StateDirRefused, OSError, sqlite3.Error):
        log.exception("Watcher Start unavailable")
        return error_response(503, "TOOL_UNAVAILABLE", "Tools are unavailable right now. Try refreshing.")


def dispatch(app, req):
    """Return a tool response, or None for a different route family."""
    from .app import Response, error_response, json_response

    if req.path != "/api/tools" and not req.path.startswith("/api/tools/"):
        return None
    if req.path == "/api/tools/watcher/runs":
        return start_watcher(app, req)
    registry, jobs = getattr(app, "tools", None), getattr(app, "jobs", None)
    if registry is None:
        return error_response(503, "TOOL_UNAVAILABLE", "Tools are unavailable right now. Try refreshing.")
    parts = req.path.split("/")              # ['', 'api', 'tools', id?, action?]
    if req.path == "/api/tools":
        if req.method not in ("GET", "HEAD"):
            return error_response(405, "METHOD_NOT_ALLOWED", "The tool list is read-only.")
        return json_response({"tools": [_summary(t) for t in sorted(registry.tools.values(), key=lambda t: t.id)]})
    tool = registry.tools.get(parts[3]) if len(parts) >= 4 else None
    if tool is None or len(parts) > 5:
        return error_response(404, "NOT_FOUND", "No such tool.")
    if len(parts) == 4:
        if req.method not in ("GET", "HEAD"):
            return error_response(405, "METHOD_NOT_ALLOWED", "Tool details are read-only.")
        defaults = {p.key: p.raw["default"] for p in tool.params if "default" in p.raw}
        # Fixed parameters come from configuration: the form has nothing to show
        # or send for them (and would refuse a type it can't render). The preview
        # still displays the full command, including their values.
        schema = dict(tool.raw)
        schema["params"] = [p for p in tool.raw["params"] if p.get("type") != "fixed"]
        return json_response({"tool": _summary(tool), "schema": schema, "defaults": defaults})
    action = parts[4]
    if action not in ("preview", "runs"):
        return error_response(404, "NOT_FOUND", "No such endpoint.")
    if req.method != "POST":
        return error_response(405, "METHOD_NOT_ALLOWED", "This tool action requires POST.")
    body = req.body
    try:
        if req.query or type(body) is not dict:
            raise JobRefused("INVALID_REQUEST")
        if action == "preview":
            if set(body) != {"params"}:
                raise JobRefused("INVALID_REQUEST")
            if tool.id == "watcher":
                observer = getattr(app, "watcher", None)
                if observer is None:
                    raise JobRefused("TOOL_UNAVAILABLE")
                # Already encoded within the common worker before its final
                # root recheck. Never re-seal/stat in this request thread.
                preview = registry.preview_watcher(body["params"], observer)
                return Response(200, body=preview.response)
            preview = registry.preview({"tool": tool.id, "params": body["params"]})
            r = preview.request
            return json_response({"seal_digest": preview.seal_digest, "display": preview.display,
                                  "dry_run": r.dry_run, "readonly": r.readonly, "effects": list(r.effects),
                                  "stop": tool.raw.get("stop")})
        if set(body) != {"params", "seal_digest", "confirm_normal_run"}:
            raise JobRefused("INVALID_REQUEST")
        if jobs is None:
            raise JobRefused("JOB_SERVICE_UNAVAILABLE")
        row = jobs.submit({"tool": tool.id, "params": body["params"], "expect_seal_digest": body["seal_digest"],
                           "confirm_normal_run": body["confirm_normal_run"]})
        return json_response({"job_id": row["job_id"]}, 202)
    except SpawnUnconfirmed as exc:
        # Admitted; reconciliation owns the job. The UI opens its page and never retries the birth.
        return json_response({"job_id": exc.job_id, "spawn": "unconfirmed"}, 202)
    except JobRefused as exc:
        return _refusal(exc)
    except (FreshObservationRefused, StateDirRefused, OSError, sqlite3.Error):
        log.exception("Tool request unavailable")
        return error_response(503, "TOOL_UNAVAILABLE", "Tools are unavailable right now. Try refreshing.")
