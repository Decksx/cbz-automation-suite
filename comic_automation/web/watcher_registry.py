"""Bound file/root composition in the display/fresh observer's shared slot.

The template builder is trusted registry code, never a browser callback. It
must construct a fresh template (schema/parameters/path policy/files) inside
this operation. This unit supplies bounded composition and consistency only:
it neither registers watcher launch nor reconstructs, admits or starts a service.
"""
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from .config import WATCHER_SOURCE
from .jobs.launch_spec import FileSeal, LaunchSpec, WatcherStartBinding, WatcherStopBinding
from .jobs.store import JobRefused
from .launch_registry import _sha256
from .watcher_mutex import WatchRoot
from .watcher_observer import FreshObservationRefused, PreviewWatchRoot, WatcherObserver
from .watcher_preview import compose_watcher_spec


@dataclass(frozen=True)
class PreparedWatcherSpec:
    """Fresh sealed spec and its same-root display path; no absence authority."""
    spec: LaunchSpec
    watch_folder: str


def prepare_watcher_spec(observer: WatcherObserver,
                         template_builder: Callable[[], LaunchSpec]) -> PreparedWatcherSpec:
    """Compose fresh registry files/root in one bounded, uncached worker attempt.

    Hash the source before reading its root, build and validate all file seals,
    and recheck the physical root LAST. A metadata-preserving source edit still
    refuses. File sealing is a point-in-time check: the accepted check-to-import
    and external-start windows remain. Independent admission/birth proofs are
    still required. There is no caller-selected path or JSON callback decoder.

    The trusted builder must not call back into observer methods or acquire
    admission exclusion: it executes while that observer's sole slot is held.
    Its path/parser/file operations must be included here, not prepared in the
    HTTP thread before this call. Registry construction uses the source-aware
    seam below; route/admission integration remains separate.
    """
    if type(observer) is not WatcherObserver or not callable(template_builder):
        raise TypeError("Trusted observer and template builder required")
    return _prepare_watcher(observer, lambda source, deadline, cancelled: template_builder())


def _prepare_watcher(observer, template_builder, *, project=None, stop_binding=None):
    """Private source-aware builder seam; pass the pre-root hash and budget.

    Production registry construction uses this so the helper checks the exact
    source bytes observed BEFORE root discovery, not a later independent hash.
    Only trusted code constructs this callable; request JSON cannot select it.
    """

    if stop_binding is not None:
        if type(stop_binding) is not WatcherStopBinding:
            raise JobRefused('INVALID_WATCHER_STOP_BINDING')
        stop_binding.document()

    def operation(deadline, cancelled):
        def live():
            if cancelled.is_set():
                raise FreshObservationRefused("observation_unavailable")
            if observer.clock() >= deadline:
                raise FreshObservationRefused("observation_timeout")
        live()
        source = observer.source if observer.source is not None else WATCHER_SOURCE
        if not isinstance(source, Path) or not source.is_absolute():
            raise JobRefused("WATCHER_PREVIEW_SOURCE_CHANGED")
        before = _sha256(source)
        live()
        root = observer.root_reader(observer.source)
        if (type(root) is not WatchRoot or root.source != observer.source
                or not isinstance(root.resolved, Path) or not root.resolved.is_absolute()
                or "\0" in str(root.resolved)):
            raise JobRefused("INVALID_WATCHER_PREVIEW_INPUT")
        live()
        template = template_builder(FileSeal("source", source, before), deadline, cancelled)
        live()
        bound = PreviewWatchRoot(WatcherStartBinding(root.identity, root.mutex_name),
                                 str(root.resolved), source)
        spec = compose_watcher_spec(template, bound)
        if stop_binding is not None:
            spec = replace(spec, watcher_stop=stop_binding, stop_policy='watcher-graceful-v1')
        if next(f.sha256 for f in spec.files if f.role == "source") != before:
            raise JobRefused("LAUNCH_INPUT_CHANGED:source")
        # Re-read all three file hashes, not their metadata. Root identity is
        # rechecked only after these potentially blocking operations finish.
        spec.validate(dict(tool_id="watcher", kind="service", readonly=False,
                           dry_run=False, effects=["service"], seal=spec.seal_document()))
        live()
        prepared = PreparedWatcherSpec(spec, bound.watch_folder)
        # Serialization can stat cwd; keep it in this slot and before the LAST
        # root check. Only a trusted registry supplies this projection.
        value = prepared if project is None else project(prepared)
        live()
        observer.root_recheck(root)
        live()
        return value

    return observer._prepare_registry(operation)
