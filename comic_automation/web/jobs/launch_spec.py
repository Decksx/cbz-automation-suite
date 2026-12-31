"""Trusted launch seals for native runner reconstruction, not browser parameters.

The trusted registry constructs these values. This module checks the
reconstructed command and hashes the interpreter, source and registry again
before birth. M6b's watcher-only v2 seal also binds physical root identity;
that binding is not fresh absence evidence or permission to launch. The
accepted check-to-import window remains open.
M6c's unselected v3 seal adds a fixed stop-file derivation policy; it does not
itself derive launch argv, deliver intent or enable a public Stop control.
"""
from __future__ import annotations

from dataclasses import dataclass
import copy
import hashlib
from pathlib import Path
import re
from types import MappingProxyType
from typing import Callable, Mapping

from .store import JobRefused, _json


@dataclass(frozen=True)
class FileSeal:
    """One absolute trusted input and its SHA256, identified by registry role."""
    role: str
    path: Path
    sha256: str


@dataclass(frozen=True)
class WatcherStartBinding:
    """Immutable root fingerprint for a watcher-only seal, without I/O.

    The registry must obtain this identity from its trusted root reader. This
    value neither observes the root nor proves mutex/process absence; separate
    fresh admission and pre-birth checks remain necessary.
    """
    root_identity: tuple[int, int]
    identity_key: str

    def __post_init__(self):
        self._validate()

    def _validate(self) -> None:
        if (type(self.root_identity) is not tuple or len(self.root_identity) != 2
                or any(type(part) is not int or not 0 < part < 2**128 for part in self.root_identity)):
            raise JobRefused("INVALID_WATCHER_START_BINDING")
        device, inode = self.root_identity
        if (type(self.identity_key) is not str
                or self.identity_key != f"Global\\CBZWatcher-{device:x}-{inode:x}"):
            raise JobRefused("INVALID_WATCHER_START_BINDING")

    def document(self) -> dict:
        """Return a fresh JSON projection with the contract's exact four keys."""
        self._validate()
        return dict(version=1, root_identity=list(self.root_identity),
                    identity_key=self.identity_key, policy="watcher-start-v1")

    @classmethod
    def from_document(cls, document) -> WatcherStartBinding:
        """Decode only the fixed v2 seal member, copying its mutable JSON list.

        Decoding authenticates neither the command nor this identity. The
        caller still needs ledger/seal verification and trusted reconstruction.
        """
        if (type(document) is not dict
                or set(document) != {"version", "root_identity", "identity_key", "policy"}
                or type(document["version"]) is not int or document["version"] != 1
                or document["policy"] != "watcher-start-v1"
                or type(document["root_identity"]) is not list):
            raise JobRefused("INVALID_WATCHER_START_BINDING")
        return cls(tuple(document["root_identity"]), document["identity_key"])


@dataclass(frozen=True)
class WatcherStopBinding:
    """Fixed job-relative cooperation signal, never a caller-selected path."""
    version: int = 1
    policy: str = "job-stop-file-v1"
    relative_path: str = "stop.request"

    def __post_init__(self):
        self._validate()

    def _validate(self):
        if (type(self.version) is not int or self.version != 1
                or type(self.policy) is not str or self.policy != "job-stop-file-v1"
                or type(self.relative_path) is not str or self.relative_path != "stop.request"):
            raise JobRefused("INVALID_WATCHER_STOP_BINDING")

    def document(self) -> dict:
        """Return the exact versioned policy member without filesystem work."""
        self._validate()
        return dict(version=self.version, policy=self.policy, relative_path=self.relative_path)

    @classmethod
    def from_document(cls, document) -> WatcherStopBinding:
        """Decode only the fixed shape; decoding grants no stop authority."""
        if type(document) is not dict or set(document) != {"version", "policy", "relative_path"}:
            raise JobRefused("INVALID_WATCHER_STOP_BINDING")
        return cls(**document)


@dataclass(frozen=True)
class LaunchSpec:
    """Trusted registry output, never deserialized from an immutable command.

    The command contains only seal_document(), not executable launch authority.
    A v3 watcher may describe graceful policy, but runner delivery and public
    activation remain separate. Existing producers continue to use wait policy.
    outcome_id binds the registry's mapper identity into the immutable seal.
    A typed watcher_start adds the v2 root binding and requires the canonical
    watcher invocation/mapper. A typed watcher_stop adds the v3 graceful-policy
    member. Other specs retain the exact v1 wire shape.
    """
    executable: Path
    arguments: tuple[str, ...]
    cwd: Path
    environment: Mapping[str, str]
    files: tuple[FileSeal, ...]
    outcome_id: str
    outcome_mapper: Callable[[int], str]
    stop_policy: str = "wait"
    watcher_start: WatcherStartBinding | None = None
    watcher_stop: WatcherStopBinding | None = None

    def __post_init__(self):
        # Freeze the explicit environment so a registry-owned mutable dictionary
        # cannot change the native launch after its seal was checked.
        object.__setattr__(self, "environment", MappingProxyType(dict(self.environment)))

    def seal_document(self) -> dict:
        """Describe the reconstructed launch exactly, without callable objects."""
        if (not isinstance(self.executable, Path) or not self.executable.is_absolute()
                or not isinstance(self.cwd, Path) or not self.cwd.is_absolute() or not self.cwd.is_dir()
                or not isinstance(self.arguments, tuple)
                or any(not isinstance(a, str) or "\0" in a for a in self.arguments)
                or not isinstance(self.environment, Mapping) or not self.environment
                or any(not isinstance(k, str) or not k or "=" in k or "\0" in k
                       or not isinstance(v, str) or "\0" in v for k, v in self.environment.items())
                or len({k.upper() for k in self.environment}) != len(self.environment)
                or not isinstance(self.files, tuple) or len(self.files) != 3
                or any(not isinstance(f, FileSeal) or not isinstance(f.path, Path)
                       or not f.path.is_absolute() or not isinstance(f.sha256, str)
                       or not re.fullmatch("[0-9a-f]{64}", f.sha256) for f in self.files)
                or {f.role for f in self.files} != {"interpreter", "source", "registry"}
                or next(f.path for f in self.files if f.role == "interpreter") != self.executable
                or not isinstance(self.outcome_id, str) or not 1 <= len(self.outcome_id) <= 256
                or not callable(self.outcome_mapper)
                or self.stop_policy not in ("wait", "watcher-graceful-v1")):
            raise JobRefused("INVALID_TRUSTED_LAUNCH_SPEC")
        watcher = self.arguments[:4] == ("-X", "utf8", "-m", "scripts.cbz_watcher")
        if self.watcher_start is None:
            if watcher or self.outcome_id == "watcher-exit-v1":
                raise JobRefused("WATCHER_START_BINDING_REQUIRED")
        elif (type(self.watcher_start) is not WatcherStartBinding or not watcher
                or self.outcome_id != "watcher-exit-v1"):
            raise JobRefused("INVALID_TRUSTED_LAUNCH_SPEC")
        if self.watcher_stop is None:
            if self.stop_policy != "wait":
                raise JobRefused("INVALID_TRUSTED_LAUNCH_SPEC")
        else:
            if (type(self.watcher_stop) is not WatcherStopBinding or self.watcher_start is None
                    or self.stop_policy != "watcher-graceful-v1"):
                raise JobRefused("INVALID_TRUSTED_LAUNCH_SPEC")
            self.watcher_stop.document()
            # The runner will derive exactly one pair. Reject even argparse's
            # abbreviated/equals spelling in the sealed setting argv.
            if any(a.startswith("--") and "--stop-file".startswith(a.split("=", 1)[0])
                   for a in self.arguments):
                raise JobRefused("WATCHER_STOP_ARGUMENT_NOT_ALLOWED")
        document = dict(version=1, executable=str(self.executable), arguments=list(self.arguments),
            cwd=str(self.cwd), environment=dict(self.environment), stop_policy=self.stop_policy,
            outcome_id=self.outcome_id, files=[dict(role=f.role, path=str(f.path), sha256=f.sha256)
                                             for f in sorted(self.files, key=lambda f: f.role)])
        if self.watcher_start is not None:
            document.update(version=2, watcher_start=self.watcher_start.document())
        if self.watcher_stop is not None:
            document.update(version=3, watcher_stop=self.watcher_stop.document())
        return document

    def validate(self, command: dict) -> None:
        """Bind reconstruction to the ledger seal and rehash actual input bytes."""
        if self.watcher_start is not None and (
                command.get("tool_id") != "watcher" or command.get("kind") != "service"
                or command.get("readonly") is not False or command.get("dry_run") is not False
                or command.get("effects") != ["service"]):
            raise JobRefused("WATCHER_START_CLASSIFICATION_CHANGED")
        if _json(self.seal_document()) != _json(command["seal"]):
            raise JobRefused("RECONSTRUCTED_LAUNCH_CHANGED")
        for sealed in self.files:
            digest = hashlib.sha256()
            with sealed.path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != sealed.sha256:
                raise JobRefused("LAUNCH_INPUT_CHANGED:" + sealed.role)


def reconstruct(command: dict, registry) -> LaunchSpec:
    """Require an internal registry dependency; JSON cannot name an import path."""
    if not callable(registry):
        raise JobRefused("TRUSTED_LAUNCH_REGISTRY_REQUIRED")
    spec = registry(copy.deepcopy(command))
    if not isinstance(spec, LaunchSpec):
        raise JobRefused("INVALID_TRUSTED_LAUNCH_SPEC")
    spec.validate(command)
    return spec
