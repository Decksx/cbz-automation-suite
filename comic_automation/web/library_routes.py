"""Read-only library tag search behind ConsoleApp's common gates.

Routes (GET only; every one is reached after the Host and session checks):

``/api/library/index``
    Whether the tag index exists, how many books it holds, and its last scan.
``/api/library/tags?prefix=&limit=``
    Most common tags starting with ``prefix``, for suggestions.
``/api/library/search?tag=..&tag=..&match=&field=&root=&limit=&offset=``
    Books carrying every given tag, one page at a time.

These answer from the tag index (:mod:`comic_automation.library.tag_index`),
a cache of ComicInfo tag fields kept at ``<state dir>\\library\\tag_index.sqlite3``.
They never open an archive and never serve page images or other file
contents from a library root (design §9, "Paths"): only paths, titles and tags.
They write nothing; the index is opened read-only, so a missing index is
reported rather than created.

The index can lag the library. Anything that acts on these results (the bulk
move/quarantine plan) re-checks every file itself.
"""
from __future__ import annotations

from pathlib import Path

from comic_automation.library import tag_index

INDEX_RELATIVE = Path("library") / "tag_index.sqlite3"
MAX_TAGS = 10
MAX_TAG_LENGTH = 200
PAGE_LIMIT = 200


def index_path(app) -> Path:
    """The index lives in the console's state directory, beside console.toml."""
    return Path(app.config.config_path).parent / INDEX_RELATIVE


def build_command(app) -> str:
    """The command that builds or refreshes the index for the configured libraries."""
    # Only roots that exist: console.toml can still name a library that moved,
    # and the update refuses a missing root rather than indexing nothing.
    roots = " ".join(f'--root "{root}"' for root in app.config.paths.get("library", ())
                     if Path(root).is_dir())
    return (f'python -m comic_automation.library.tag_index --database "{index_path(app)}" '
            f"update {roots}").strip()


def plan_settings(app) -> dict:
    """What the card needs to write a plan command: never used to run one."""
    return {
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


def _missing(app):
    from .app import error_response
    return error_response(404, "INDEX_MISSING", "The tag index hasn't been built yet.",
                          {"command": build_command(app)})


def dispatch(app, req):
    """Return a library response, or None for a different route family."""
    from .app import error_response, json_response

    if not req.path.startswith("/api/library/"):
        return None
    if req.method not in ("GET", "HEAD"):
        return error_response(405, "METHOD_NOT_ALLOWED", "Library search is read-only.")
    database = index_path(app)
    try:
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
