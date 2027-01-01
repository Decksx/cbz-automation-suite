"""Library tag search and staged tag changes behind ConsoleApp's common gates.

Routes (every one is reached after the Host and session checks, and a POST
after the CSRF check):

``/api/library/index``
    Whether the tag index exists, how many books it holds, and its last scan.
``/api/library/tags?prefix=&limit=``
    Most common tags starting with ``prefix``, for suggestions.
``/api/library/search?tag=..&tag=..&match=&field=&root=&limit=&offset=``
    Books carrying every given tag, one page at a time.
``GET /api/library/changes``
    Staged tag changes waiting for a push, and the latest pushes.
``POST /api/library/changes``
    Stage one change for the books a search finds. No book changes: the
    "Push Staged Tag Changes" tool applies them (as a console job).
``POST /api/library/changes/<id>/cancel``
    Drop one staged change.

These answer from the tag index (:mod:`comic_automation.library.tag_index`),
a cache of ComicInfo tag fields kept at ``<state dir>\\library\\tag_index.sqlite3``.
They never open an archive and never serve page images or other file
contents from a library root (design §9, "Paths"): only paths, titles and tags.
The index is opened read-only, so a missing index is reported rather than
created. The only thing they write is the staged changes file
(:mod:`comic_automation.library.tag_changes`).

The index can lag the library. Anything that acts on these results (the bulk
move/quarantine plan) re-checks every file itself.
"""
from __future__ import annotations

from pathlib import Path
import sys

from comic_automation.library import tag_changes, tag_index
from comic_automation.library.tag_bulk import Refused
from comic_automation.web.config import REPO_ROOT

INDEX_RELATIVE = Path("library") / "tag_index.sqlite3"
CHANGES_RELATIVE = Path("library") / tag_changes.CHANGES_NAME
MAX_TAGS = 10
MAX_TAG_LENGTH = 200
PAGE_LIMIT = 200


def index_path(app) -> Path:
    """The index lives in the console's state directory, beside console.toml."""
    return Path(app.config.config_path).parent / INDEX_RELATIVE


def run_prefix(app) -> str:
    """PowerShell that runs a module the way the console does, from any folder.

    A bare ``python -m`` found another Python (or none) and missed the package
    outside the repo, so the card's commands failed when pasted into a new window.
    """
    python = app.config.python_executable or str(Path(sys.executable).with_name("python.exe"))
    return f'Set-Location "{REPO_ROOT}"; & "{python}" -m'


def build_command(app) -> str:
    """The command that builds or refreshes the index for the configured libraries."""
    # Only roots that exist: console.toml can still name a library that moved,
    # and the update refuses a missing root rather than indexing nothing.
    roots = " ".join(f'--root "{root}"' for root in app.config.paths.get("library", ())
                     if Path(root).is_dir())
    return (f'{run_prefix(app)} comic_automation.library.tag_index --database "{index_path(app)}" '
            f"update {roots}").strip()


def plan_settings(app) -> dict:
    """What the card needs to write a plan command: never used to run one."""
    return {
        "run_prefix": run_prefix(app),
        "index": str(index_path(app)),
        "plans_dir": str(index_path(app).parent / "plans"),
        "quarantine_roots": list(app.config.paths.get("quarantine", ())),
        "library_roots": list(app.config.paths.get("library", ())),
    }


def _int(req, name: str, default: int, low: int, high: int) -> int:
    raw = req.query.get(name, [str(default)])[-1]
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def changes_path(app) -> Path:
    """Staged tag changes sit beside the index, in their own file."""
    return Path(app.config.config_path).parent / CHANGES_RELATIVE


def _stage(app, body) -> dict:
    """Stage one change from the card's search and edit choices."""
    if not isinstance(body, dict):
        raise ValueError("Send the change as a JSON object")
    search = body.get("search") or {}
    if not isinstance(search, dict):
        raise ValueError("search must be an object")
    tags = [tag for tag in search.get("tags") or [] if isinstance(tag, str) and tag.strip()]
    if len(tags) > MAX_TAGS or any(len(tag) > MAX_TAG_LENGTH for tag in tags):
        raise ValueError(f"Use at most {MAX_TAGS} tags of up to {MAX_TAG_LENGTH} characters")
    root = search.get("root") or None
    if root is not None and root not in app.config.paths.get("library", ()):
        raise ValueError("root must be one of the configured libraries")
    for key in ("tag", "new_tag"):
        if body.get(key) is not None and (not isinstance(body[key], str) or len(body[key]) > MAX_TAG_LENGTH):
            raise ValueError(f"{key} must be text of up to {MAX_TAG_LENGTH} characters")
    return tag_changes.stage(
        changes_path(app), index_path(app),
        operation=body.get("operation"), tag=body.get("tag") or "", new_tag=body.get("new_tag"),
        field=body.get("field") or "tags", search_tags=tags, match=search.get("match") or "exact",
        search_field=search.get("field") or None, root=root,
    )


def _changes_dispatch(app, req):
    from .app import error_response, json_response

    path = changes_path(app)
    if req.path == "/api/library/changes":
        if req.method in ("GET", "HEAD"):
            return json_response({"pending": tag_changes.pending(path), "pushes": tag_changes.history(path, 5)})
        if req.method == "POST":
            # 200, not 201: the WSGI server refuses a status missing from app._STATUS_TEXT.
            return json_response(_stage(app, req.body))
    parts = req.path.split("/")
    if len(parts) == 6 and parts[5] == "cancel" and parts[4].isdigit():
        if req.method != "POST":
            return error_response(405, "METHOD_NOT_ALLOWED", "Cancel a change with POST.")
        try:
            tag_changes.cancel(path, int(parts[4]))
        except Refused as exc:
            return error_response(409, "NOT_CANCELLABLE", str(exc))
        return json_response({"cancelled": int(parts[4])})
    return error_response(404, "NOT_FOUND", "No such endpoint.")


def _missing(app):
    from .app import error_response
    return error_response(404, "INDEX_MISSING", "The tag index hasn't been built yet.",
                          {"command": build_command(app)})


def dispatch(app, req):
    """Return a library response, or None for a different route family."""
    from .app import error_response, json_response

    if not req.path.startswith("/api/library/"):
        return None
    database = index_path(app)
    try:
        if req.path == "/api/library/changes" or req.path.startswith("/api/library/changes/"):
            return _changes_dispatch(app, req)
        if req.method not in ("GET", "HEAD"):
            return error_response(405, "METHOD_NOT_ALLOWED", "Library search is read-only.")
        if req.path == "/api/library/index":
            status = tag_index.index_status(database)
            return json_response({**status, "command": build_command(app), **plan_settings(app)})
        if req.path == "/api/library/tags":
            prefix = req.query.get("prefix", [""])[-1][:MAX_TAG_LENGTH]
            limit = _int(req, "limit", 30, 1, 100)
            return json_response({"tags": tag_index.tag_counts(database, prefix, limit=limit)})
        if req.path == "/api/library/search":
            tags = [tag for tag in req.query.get("tag", []) if tag.strip()]
            if not tags:
                raise ValueError("Enter at least one tag")
            if len(tags) > MAX_TAGS or any(len(tag) > MAX_TAG_LENGTH for tag in tags):
                raise ValueError(f"Use at most {MAX_TAGS} tags of up to {MAX_TAG_LENGTH} characters")
            field = req.query.get("field", [""])[-1] or None
            match = req.query.get("match", ["exact"])[-1]
            root = req.query.get("root", [""])[-1] or None
            if root is not None and root not in app.config.paths.get("library", ()):
                raise ValueError("root must be one of the configured libraries")
            result = tag_index.search(
                database, tags, field=field, root=root, match=match,
                limit=_int(req, "limit", 100, 1, PAGE_LIMIT), offset=_int(req, "offset", 0, 0, 10_000_000),
            )
            return json_response(result)
    except FileNotFoundError:
        return _missing(app)
    except ValueError as exc:
        return error_response(422, "INVALID_QUERY", str(exc))
    return error_response(404, "NOT_FOUND", "No such endpoint.")
