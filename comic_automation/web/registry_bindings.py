"""Trusted production selection, binding watcher work to one owned observer.

The server uses its shared observer for verification/admission; each runner
constructs a separate instance for reconstruction and fresh pre-birth proof.
JSON selects only a known tool id, never a callback or observation dependency.
"""
from typing import Mapping

from .jobs.store import JobRefused
from .launch_registry import LaunchRegistry
from .watcher_observer import WatcherObserver


class RegistryBindings:
    """Keep tool dispatch and the observer identity in trusted code."""
    def __init__(self, registry: LaunchRegistry, observer: WatcherObserver):
        if type(registry) is not LaunchRegistry or type(observer) is not WatcherObserver:
            raise JobRefused('TRUSTED_REGISTRY_BINDING_REQUIRED')
        self.registry, self.observer = registry, observer

    def verify(self, supplied):
        """Select watcher verification without changing maintenance authority."""
        if not isinstance(supplied, Mapping):
            raise JobRefused('INVALID_REQUEST')
        if supplied.get('tool') == 'watcher':
            return self.registry.verify_watcher_admission(supplied, self.observer)
        return self.registry.verify_admission(supplied)

    def reconstruct(self, command):
        """Use the same observer the runner owns before reconstruction starts."""
        if not isinstance(command, Mapping):
            raise JobRefused('INVALID_COMMAND')
        if command.get('tool_id') == 'watcher':
            return self.registry.reconstruct_watcher(command, self.observer)
        return self.registry.reconstruct(command)
