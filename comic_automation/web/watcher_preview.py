"""Compose trusted watcher template/root inputs; no discovery or admission.

The registry must freshly hash its template's files and obtain its root from
the shared bounded observer. This pure composition step binds those inputs to
the same source filename. It does not freeze source bytes, establish absence,
or enable a tool: HTTP/factory wiring and independent fresh checks are separate.
"""
from dataclasses import replace
from pathlib import Path

from .jobs.launch_spec import LaunchSpec, WatcherStartBinding
from .jobs.store import JobRefused
from .watcher_observer import PreviewWatchRoot


def watcher_exit_outcome(code: int) -> str:
    """watcher-exit-v1: zero succeeds; M1 refusal (3) and other exits fail."""
    return "succeeded" if code == 0 else "failed"


def compose_watcher_spec(template: LaunchSpec, root: PreviewWatchRoot) -> LaunchSpec:
    """Attach a bounded root input to an unbound registry-owned watcher template.

    Accept no JSON or caller-selected source substitute. Paths are compared as
    trusted configured filenames, without filesystem resolution or new I/O.
    The caller still rebuilds file seals and root evidence at every preview,
    admission and reconstruction; the returned spec grants no absence proof.
    """
    if (type(template) is not LaunchSpec or type(root) is not PreviewWatchRoot
            or type(root.binding) is not WatcherStartBinding
            or template.arguments[:4] != ("-X", "utf8", "-m", "scripts.cbz_watcher")
            or template.watcher_start is not None or template.outcome_id != "exit-code-v1"
            or template.stop_policy != "wait"):
        raise JobRefused("INVALID_WATCHER_PREVIEW_INPUT")
    sources = [f.path for f in template.files if f.role == "source"]
    if (len(sources) != 1 or not isinstance(root.source, Path)
            or not root.source.is_absolute() or sources[0] != root.source):
        raise JobRefused("WATCHER_PREVIEW_SOURCE_CHANGED")
    # -m resolves this module below cwd; sealing a different file cannot
    # justify that invocation. Compare without following aliases or doing I/O.
    if sources[0] != template.cwd / "scripts" / "cbz_watcher.py":
        raise JobRefused("WATCHER_PREVIEW_SOURCE_CHANGED")
    # Validate the immutable fingerprint without reading a root or source file.
    root.binding.document()
    return replace(template, watcher_start=root.binding, outcome_id="watcher-exit-v1",
                   outcome_mapper=watcher_exit_outcome)
