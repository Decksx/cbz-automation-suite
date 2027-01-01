"""Production admission verifier and launch registry (M4b contract §2).

The job store's immutable command keeps ``tool_id``, the admitted
classification and the ``seal``, but no browser parameters. So one
``LaunchRegistry`` provides both trusted callables:

* ``preview(supplied)`` builds, seals and classifies ``{tool, params}`` and
  admits nothing. ``verify_admission(supplied)`` is the store's production
  ``verifier`` (M4c). It also needs the previewed seal digest and a strict
  boolean confirmation, and rebuilds the seal in the same call the store
  persists. Both resolve the browser's parameters, apply the path policy and
  classify from the schema and the resolved values, never from the browser.
* ``reconstruct(command)`` is the runner's ``registry``. It rebuilds the spec
  from current trusted inputs. Before any of the schema's metadata is used, it
  checks the schema file and then the entry source against their seals. The
  tool is rebuilt from the exact schema bytes that were hashed, so a changed
  parser factory or module is refused before it is imported or called. The
  only value it takes from the command is the sealed argument list, which it
  accepts after three separate checks:

  - **shape:** the arguments round-trip through the tool's own argparse parser
    back to schema parameters (omitted optional and inactive ones excluded),
    and ``emit_argv`` reproduces them exactly;
  - **paths:** the path policy is re-run on the round-tripped values;
  - **intent:** the classification derived from those values equals the
    admitted one, so dropping ``--dry-run`` refuses as ``INTENT_CHANGED``.

  Integrity (the command digest and the seal) stays with the store and
  ``LaunchSpec.validate``.

Nothing here imports a module named by command JSON. The tool's module and
parser come only from the schema registry loaded at construction.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import getpass
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, NamedTuple

from .argv import ArgvError, emit_argv, resolve_params, supplied_from_parsed
from .config import REPO_ROOT
from .jobs.launch_spec import FileSeal, LaunchSpec
from .jobs.store import JobRefused, VerifiedRequest, _digest, _json
from .path_policy import PathRefused, check_paths
from .tool_schema import SCHEMA_DIR, SchemaError, Tool, _reject_duplicate_keys, load_registry, validate_tool

# Tools with a reviewed launch path. Adding one needs its own schema and parity tests.
SUPPORTED_TOOLS = frozenset({"maintenance", "tag_push"})
OUTCOME_ID = "exit-code-v1"
PREFIX = ("-X", "utf8")
# Copied from the console's own environment when present; nothing else is.
ENV_COPY = ("SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "APPDATA",
            "LOCALAPPDATA", "COMPUTERNAME", "USERNAME", "PATHEXT")
ENV_FIXED = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


ADMISSION_KEYS = frozenset({"tool", "params", "expect_seal_digest", "confirm_normal_run"})
_DIGEST = re.compile(r"[0-9a-f]{64}")


class ParamRefused(JobRefused):
    """A refusal that belongs to one parameter; ``key`` lets a preview place it beside its field."""

    def __init__(self, code: str, key: str | None = None):
        super().__init__(code)
        self.key = key


class Preview(NamedTuple):
    """What the operator saw: the request that would be admitted, its seal digest and the exact command."""
    request: VerifiedRequest
    seal_digest: str
    display: str


class WatcherPreview(NamedTuple):
    """Internal trusted preview plus already-encoded response; no admission proof."""
    preview: Preview
    response: bytes


def seal_digest(seal: Mapping[str, Any]) -> str:
    """The digest the job store records for a seal (store._digest over store._json)."""
    return _digest(_json(dict(seal)).encode())


def tool_from_bytes(data: bytes, *, origin: str) -> Tool:
    """Parse a schema from bytes already checked against its seal (no second read of the file)."""
    try:
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
        return validate_tool(raw, origin=origin)
    except (UnicodeDecodeError, json.JSONDecodeError, SchemaError) as exc:
        raise JobRefused("LAUNCH_INPUT_CHANGED:registry") from exc


def watcher_unknown() -> None:
    """M4c's watcher observation: always unknown, until M6 supplies a mutex/process probe.

    None (not False) is what the store's §5.4 matrix treats as "can't confirm the
    watcher is absent", so writing tasks refuse and read-only tasks may run.
    """
    return None


def exit_code_outcome(code: int) -> str:
    """``exit-code-v1``: 0 succeeded, anything else failed. A tool-specific mapper needs its own id."""
    return "succeeded" if code == 0 else "failed"


# config.py's fallback when neither console.toml nor the environment names one.
DEFAULT_NUMBER_STYLE_REGISTRY = str(Path(__file__).resolve().parents[2] / "config" / "number-styles.json")


class LaunchRegistry:
    """Build and rebuild launch specifications for the supported tools."""

    def __init__(self, paths: Mapping[str, tuple[str, ...]], python_executable: str = "", *,
                 schema_dir: Path = SCHEMA_DIR, environ: Mapping[str, str] | None = None,
                 operator: str | None = None, fs: Mapping[str, Any] | None = None,
                 fixed: Mapping[str, str] | None = None):
        self.paths = {role: tuple(roots) for role, roots in paths.items()}
        # Configuration values for ``fixed`` parameters (ConsoleConfig.fixed_values).
        # The browser can never supply one; resolve_params refuses it. Without a
        # configuration (tests, tools) the registry is the repo default, the same
        # fallback load_console_config uses; the server and runner always pass theirs.
        self.fixed = {"naming.number_style_registry": DEFAULT_NUMBER_STYLE_REGISTRY, **(fixed or {})}
        self.schema_dir = Path(schema_dir)
        self.tools = load_registry(self.schema_dir)
        self.python_executable = python_executable
        self.environ = dict(os.environ if environ is None else environ)
        self.operator = operator or getpass.getuser()
        self.fs = dict(fs or {})

    # --- trusted inputs, recomputed on every call -----------------------------------------

    def tool(self, tool_id: Any) -> Tool:
        if not isinstance(tool_id, str) or tool_id not in SUPPORTED_TOOLS or tool_id not in self.tools:
            raise JobRefused("UNKNOWN_TOOL")
        return self.tools[tool_id]

    def interpreter(self) -> Path:
        exe = Path(self.python_executable) if self.python_executable else Path(sys.executable).with_name("python.exe")
        if not exe.is_absolute() or not exe.is_file():
            raise JobRefused("INTERPRETER_MISSING")
        return exe

    def environment(self, interpreter: Path) -> dict[str, str]:
        """Built from scratch: never PYTHONPATH, PYTHONHOME, PYTHONSTARTUP or CBZ_* overrides."""
        env = {k: self.environ[k] for k in ENV_COPY if self.environ.get(k)}
        system32 = os.path.join(env.get("SYSTEMROOT", r"C:\Windows"), "System32")
        env["PATH"] = os.pathsep.join([str(interpreter.parent), system32])
        env.update(ENV_FIXED)
        return env

    @staticmethod
    def entry_source(tool: Tool) -> Path:
        """The entry module's file. find_spec imports parent packages but not the module itself."""
        spec = importlib.util.find_spec(tool.module)
        if spec is None or not spec.origin or not spec.has_location:
            raise JobRefused("TOOL_SOURCE_MISSING")
        return Path(spec.origin)

    def schema_file(self, tool: Tool) -> Path:
        return self.schema_dir / f"{tool.id}.json"

    # --- classification and spec ---------------------------------------------------------

    @staticmethod
    def classify(tool: Tool, values: Mapping[str, Any]) -> dict[str, Any]:
        """Registry-owned classification: from the schema and resolved values only."""
        dry_run = bool(values.get(tool.dry_run_param)) if tool.dry_run_param else False
        readonly = tool.effects == "read_only" or dry_run
        return {"kind": tool.kind, "readonly": readonly, "dry_run": dry_run,
                "effects": [] if readonly else [tool.effects]}

    def _resolved(self, tool: Tool, supplied: Mapping[str, Any]) -> dict[str, Any]:
        """Resolve/validate parameters without filesystem I/O or parser imports."""
        try:
            return resolve_params(tool, supplied, self.fixed)
        except ArgvError as exc:
            # ArgvError messages start with '<tool>.<key>:' for a parameter fault.
            where = str(exc).split(":", 1)[0]
            key = where.split(".", 1)[1] if where.startswith(tool.id + ".") else None
            raise ParamRefused("INVALID_PARAMETERS", key) from exc

    def _values(self, tool: Tool, supplied: Mapping[str, Any]) -> dict[str, Any]:
        values = self._resolved(tool, supplied)
        try:
            return check_paths(tool, values, self.paths, **self.fs)
        except PathRefused as exc:
            raise ParamRefused(exc.code, exc.key) from exc

    def prepare_watcher(self, params: Mapping[str, Any], observer):
        """Build an internal watcher spec in the shared slot, without admission."""
        return self._prepare_watcher_spec(params, observer, preview=False)

    def preview_watcher(self, params: Mapping[str, Any], observer) -> WatcherPreview:
        """Build/seal/encode a watcher preview wholly inside the bounded worker.

        Response bytes contain only contract display fields. A future route
        can send them without filesystem I/O. This method admits nothing and
        does not enable the watcher in public tool routes or SUPPORTED_TOOLS.
        """
        return self._prepare_watcher_spec(params, observer, preview=True)

    def reconstruct_watcher(self, command: Mapping[str, Any], observer) -> LaunchSpec:
        """Rebuild only saved argv through a fresh contained parser in the worker.

        No browser parameters or cached namespace are authority. The result is
        checked against the complete v2/v3 seal before the final root recheck.
        This trusted seam neither admits nor registers watcher launch routes.
        """
        if not isinstance(command, Mapping):
            raise JobRefused("INVALID_COMMAND")
        saved = copy.deepcopy(dict(command))
        seal = saved.get("seal")
        if (saved.get("tool_id") != "watcher" or not isinstance(seal, Mapping)
                or type(seal.get("version")) is not int or seal["version"] not in (2,3)):
            raise JobRefused("INVALID_COMMAND")
        if seal['version'] == 3:
            from .jobs.launch_spec import WatcherStopBinding
            WatcherStopBinding.from_document(seal.get('watcher_stop'))
            if seal.get('stop_policy') != 'watcher-graceful-v1':
                raise JobRefused('INVALID_COMMAND')
        elif 'watcher_stop' in seal or seal.get('stop_policy') != 'wait':
            raise JobRefused('INVALID_COMMAND')
        if (saved.get("kind") != "service" or saved.get("readonly") is not False
                or saved.get("dry_run") is not False or saved.get("effects") != ["service"]):
            raise JobRefused("WATCHER_START_CLASSIFICATION_CHANGED")
        return self._prepare_watcher_spec({}, observer, preview=False, command=saved).spec

    def verify_watcher_admission(self, supplied: Mapping[str, Any], observer) -> VerifiedRequest:
        """Rebuild the previewed watcher seal before returning a writing request.

        This trusted seam performs no admission, absence observation or birth.
        JobStore must still take its independent fresh proof after command
        readback under exclusion. No display cache or browser seal is authority.
        A future factory supplies the server's observer; routes remain disabled.
        """
        if not isinstance(supplied, Mapping) or set(supplied) != ADMISSION_KEYS:
            raise JobRefused("INVALID_REQUEST")
        saved = copy.deepcopy(dict(supplied))
        if saved["tool"] != "watcher":
            raise JobRefused("UNKNOWN_TOOL")
        expected, confirmed = saved["expect_seal_digest"], saved["confirm_normal_run"]
        if not isinstance(expected, str) or not _DIGEST.fullmatch(expected) or type(confirmed) is not bool:
            raise JobRefused("INVALID_REQUEST")
        preview = self.preview_watcher(saved["params"], observer).preview
        if preview.seal_digest != expected:
            raise JobRefused("PREVIEW_STALE")
        if not confirmed:
            raise JobRefused("CONFIRMATION_REQUIRED")
        return preview.request

    def _prepare_watcher_spec(self, params, observer, *, preview, command=None):
        """Build trusted watcher inputs in the common bounded worker, not admit.

        Fresh schema bytes, parameter resolution, native parser defaults under
        the sealed environment, effective path policy and all file hashes are
        constructed inside the same root-binding attempt. The helper receives
        that attempt's BEFORE-root source hash. Nothing imports watcher code in
        this process. The result is private PreparedWatcherSpec, not an HTTP
        response, absence proof or supported-tool registration. Preview mode
        projects and encodes the result before the final root check; public
        reconstruction and route/factory enablement remain separate.
        """
        from .argv import _active
        from .watcher_defaults_collect import collect_defaults, DefaultsRefused
        from .watcher_observer import WatcherObserver
        from .watcher_paths import check_watcher_paths
        from .watcher_registry import _prepare_watcher
        from .watcher_parsed_collect import collect_parsed, ParsedRefused
        if not isinstance(params, Mapping):
            raise JobRefused("INVALID_REQUEST")
        if type(observer) is not WatcherObserver:
            raise JobRefused("TOOL_UNAVAILABLE")
        supplied = copy.deepcopy(dict(params))
        metadata = []

        def template(source_seal, deadline, cancelled):
            schema = self.schema_dir / "watcher.json"
            data = schema.read_bytes()
            if command is not None:
                if hashlib.sha256(data).hexdigest() != self._sealed(command["seal"], "registry"):
                    raise JobRefused("LAUNCH_INPUT_CHANGED:registry")
                if source_seal.sha256 != self._sealed(command["seal"], "source"):
                    raise JobRefused("LAUNCH_INPUT_CHANGED:source")
            tool = tool_from_bytes(data, origin="watcher.json")
            if (tool.id != "watcher" or tool.module != "scripts.cbz_watcher"
                    or tool.parser != "scripts.cbz_watcher:build_argument_parser"
                    or tool.subcommand is not None or tool.kind != "service"
                    or tool.effects != "service" or tool.dry_run_param is not None
                    or tool.raw["stop"].get("mode") != "wait"):
                raise JobRefused("INVALID_WATCHER_SCHEMA")
            source = source_seal.path
            if source.name != "cbz_watcher.py" or source.parent.name != "scripts":
                raise JobRefused("WATCHER_PREVIEW_SOURCE_CHANGED")
            cwd = source.parent.parent
            metadata.append(tool)
            interpreter = self.interpreter()
            environment = self.environment(interpreter)
            interpreter_seal = FileSeal("interpreter", interpreter, _sha256(interpreter))
            if command is not None:
                seal = command["seal"]
                if interpreter_seal.sha256 != self._sealed(seal, "interpreter"):
                    raise JobRefused("LAUNCH_INPUT_CHANGED:interpreter")
                if (seal.get("executable") != str(interpreter) or seal.get("cwd") != str(cwd)
                        or seal.get("environment") != environment):
                    raise JobRefused("RECONSTRUCTED_LAUNCH_CHANGED")
                arguments = seal.get("arguments")
                head = list(PREFIX) + ["-m", tool.module]
                if not isinstance(arguments, list) or arguments[:len(head)] != head:
                    raise JobRefused("ARGV_ROUND_TRIP_FAILED")
                rest = arguments[len(head):]
                try:
                    defaults = collect_parsed(interpreter, environment, cwd, source_seal.sha256,
                                             rest, deadline, cancelled)
                    values = self._resolved(tool, supplied_from_parsed(tool, defaults, rest))
                except (ParsedRefused, ParamRefused):
                    raise JobRefused("ARGV_ROUND_TRIP_FAILED") from None
            else:
                values = self._resolved(tool, supplied)
                active = tuple(p.key for p in tool.params if p.type == "path"
                               and values[p.key] is None and _active(p, values))
                try:
                    defaults = collect_defaults(interpreter, environment, cwd, source_seal.sha256,
                                                active, deadline, cancelled)
                except DefaultsRefused:
                    raise JobRefused("TOOL_UNAVAILABLE") from None
            # An adapter for get_default only: the actual parser was freshly
            # constructed in the helper; no parser/source import occurs here.
            parser = argparse.ArgumentParser(add_help=False)
            parser.set_defaults(**defaults)
            try:
                checked = check_watcher_paths(tool, values, parser, self.paths, **self.fs)
            except PathRefused as exc:
                raise ParamRefused(exc.code, exc.key) from None
            if command is not None and list(PREFIX) + emit_argv(tool, checked) != arguments:
                raise JobRefused("ARGV_ROUND_TRIP_FAILED")
            return LaunchSpec(interpreter, PREFIX + tuple(emit_argv(tool, checked)), cwd,
                environment, (interpreter_seal, source_seal,
                    FileSeal("registry", schema, hashlib.sha256(data).hexdigest())),
                OUTCOME_ID, exit_code_outcome)

        def project(prepared):
            spec = prepared.spec
            if command is not None:
                spec.validate(command)
                return prepared
            request = VerifiedRequest(tool_id="watcher", operator=self.operator,
                seal=spec.seal_document(), kind="service", readonly=False,
                dry_run=False, effects=("service",))
            result = Preview(request, seal_digest(request.seal),
                subprocess.list2cmdline([str(spec.executable), *spec.arguments]))
            response = dict(seal_digest=result.seal_digest, display=result.display,
                dry_run=False, readonly=False, effects=["service"],
                stop=metadata[0].raw["stop"], watch_folder=prepared.watch_folder)
            return WatcherPreview(result, _json(response).encode("utf-8"))

        from .jobs.launch_spec import WatcherStopBinding
        # New jobs opt into graceful Stop. Reconstruction keeps the saved
        # generation so existing wait-only watchers are never upgraded in place.
        stop_binding = WatcherStopBinding() if command is None else None
        if command is not None and command['seal']['version'] == 3:
            stop_binding = WatcherStopBinding.from_document(command['seal']['watcher_stop'])
        return _prepare_watcher(observer, template, project=project if preview or command is not None else None,
                                stop_binding=stop_binding)

    def spec(self, tool: Tool, values: Mapping[str, Any]) -> LaunchSpec:
        interpreter = self.interpreter()
        source, schema = self.entry_source(tool), self.schema_file(tool)
        return LaunchSpec(
            executable=interpreter,
            arguments=PREFIX + tuple(emit_argv(tool, values)),
            cwd=REPO_ROOT,
            environment=self.environment(interpreter),
            files=(FileSeal("interpreter", interpreter, _sha256(interpreter)),
                   FileSeal("source", source, _sha256(source)),
                   FileSeal("registry", schema, _sha256(schema))),
            outcome_id=OUTCOME_ID,
            outcome_mapper=exit_code_outcome,
            stop_policy="wait",
        )

    # --- the two trusted callables -------------------------------------------------------

    def _build(self, tool_id: Any, params: Any) -> tuple[LaunchSpec, VerifiedRequest]:
        if not isinstance(params, Mapping):
            raise JobRefused("INVALID_REQUEST")
        tool = self.tool(tool_id)
        values = self._values(tool, params)
        spec = self.spec(tool, values)
        c = self.classify(tool, values)
        request = VerifiedRequest(tool_id=tool.id, operator=self.operator, seal=spec.seal_document(),
                                  kind=c["kind"], readonly=c["readonly"], dry_run=c["dry_run"],
                                  effects=tuple(c["effects"]))
        return spec, request

    def preview(self, supplied: Mapping[str, Any]) -> Preview:
        """Non-admitting seam: build, seal and classify ``{tool, params}``; persist nothing.

        An operator previews a writing command here before deciding to confirm it.
        """
        if not isinstance(supplied, Mapping) or set(supplied) != {"tool", "params"}:
            raise JobRefused("INVALID_REQUEST")
        spec, request = self._build(supplied["tool"], supplied["params"])
        return Preview(request, seal_digest(request.seal),
                       subprocess.list2cmdline([str(spec.executable), *spec.arguments]))

    def verify_admission(self, supplied: Mapping[str, Any]) -> VerifiedRequest:
        """The ONLY production admission verifier (M4c contract §2).

        Requires exactly ``{tool, params, expect_seal_digest, confirm_normal_run}``,
        so a direct ``Supervisor.submit`` cannot bypass preview binding. The seal is
        rebuilt here, in the same call whose result the store persists, so the
        persisted seal is the previewed one or nothing is admitted.
        """
        if not isinstance(supplied, Mapping) or set(supplied) != ADMISSION_KEYS:
            raise JobRefused("INVALID_REQUEST")
        expected, confirmed = supplied["expect_seal_digest"], supplied["confirm_normal_run"]
        if not isinstance(expected, str) or not _DIGEST.fullmatch(expected) or type(confirmed) is not bool:
            raise JobRefused("INVALID_REQUEST")
        _, request = self._build(supplied["tool"], supplied["params"])
        if seal_digest(request.seal) != expected:
            raise JobRefused("PREVIEW_STALE")
        if not request.readonly and not confirmed:
            raise JobRefused("CONFIRMATION_REQUIRED")
        return request

    def _sealed(self, seal: Mapping[str, Any], role: str) -> str:
        found = [f for f in seal.get("files", ()) if isinstance(f, Mapping) and f.get("role") == role]
        if len(found) != 1 or not isinstance(found[0].get("sha256"), str):
            raise JobRefused("INVALID_COMMAND")
        return found[0]["sha256"]

    def reconstruct(self, command: Mapping[str, Any]) -> LaunchSpec:
        """Launch: rebuild from current trusted inputs; accept only the sealed arguments, checked."""
        self.tool(command.get("tool_id"))                  # supported and known
        seal = command.get("seal")
        if not isinstance(seal, Mapping):
            raise JobRefused("INVALID_COMMAND")

        # The schema names the module and parser factory, so it is checked against
        # its seal BEFORE any of that metadata is used, and the tool is rebuilt from
        # the exact bytes that were hashed. Otherwise a schema-only change to the
        # parser factory would run the new factory before the final seal check refused.
        schema_bytes = self.schema_file(self.tools[command["tool_id"]]).read_bytes()
        if hashlib.sha256(schema_bytes).hexdigest() != self._sealed(seal, "registry"):
            raise JobRefused("LAUNCH_INPUT_CHANGED:registry")
        tool = tool_from_bytes(schema_bytes, origin=f"{command['tool_id']}.json")
        if tool.id != command["tool_id"]:
            raise JobRefused("LAUNCH_INPUT_CHANGED:registry")

        # The entry file is re-hashed BEFORE the parser is imported, so code from a
        # changed source never runs here. The parser must live in that same file.
        module, _, factory = tool.parser.partition(":")
        if module != tool.module or not factory:
            raise JobRefused("PARSER_NOT_SEALED")
        if _sha256(self.entry_source(tool)) != self._sealed(seal, "source"):
            raise JobRefused("LAUNCH_INPUT_CHANGED:source")
        parser = getattr(importlib.import_module(module), factory)()

        # Shape: strip only '-X utf8 -m <module>'; the subcommand goes to the top-level parser.
        arguments = seal.get("arguments")
        head = list(PREFIX) + ["-m", tool.module]
        if not isinstance(arguments, list) or arguments[:len(head)] != head:
            raise JobRefused("ARGV_ROUND_TRIP_FAILED")
        rest = arguments[len(head):]
        if tool.subcommand and (not rest or rest[0] != tool.subcommand):
            raise JobRefused("SUBCOMMAND_CHANGED")
        try:
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                namespace = parser.parse_args(rest)
        except SystemExit as exc:
            raise JobRefused("ARGV_ROUND_TRIP_FAILED") from exc
        parsed = {}
        for param in tool.params:
            if param.type == "fixed" or not hasattr(namespace, param.key):
                continue
            value = getattr(namespace, param.key)
            if isinstance(value, Path):
                value = str(value)
            elif isinstance(value, int) and not isinstance(value, bool) and param.type == "choice":
                value = str(value)
            parsed[param.key] = value
        # Omitted optional and inactive parameters are argparse defaults, not
        # supplied values; see supplied_from_parsed.
        supplied = supplied_from_parsed(tool, parsed, rest)
        values = self._values(tool, supplied)          # paths re-checked here
        if list(PREFIX) + emit_argv(tool, values) != arguments:
            raise JobRefused("ARGV_ROUND_TRIP_FAILED")

        # Intent: the round trip proves a canonical build, not the admitted intent.
        derived = self.classify(tool, values)
        if any(command.get(k) != v for k, v in derived.items()):
            raise JobRefused("INTENT_CHANGED")
        return self.spec(tool, values)
