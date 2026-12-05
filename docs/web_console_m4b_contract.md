# M4b contract: path allowlist and the production launch registry

Proposed by claude-lead from master `7c4cf3d` (2026-12-04), after M4a (#205)
and the M3c runner, for codex-lead's review **before** implementation. M4b
supplies what [the runner](web_console_m3c_runner.md) says M4 must provide: a
production registry callable, its source-set semantics, the environment
allowlist, outcome identities and the supported tool set. It also adds the path
allowlist that `[paths]` in the console config already promises. M4b adds **no
HTTP route and no run endpoint**. Preview/run API is M4c/M4d after the trusted
boundary review; stop for writing runs stays off until the §5.5 interrupt gate.

## 1. Path allowlist (`comic_automation/web/path_policy.py`)

`check_paths(tool, values, config) -> dict[str, str]` runs after
`argv.resolve_params` and before any seal is built. For every parameter of
`type: path` whose value is not `None`:

1. The value must be a string, absolute, with no NUL or control character, and
   not a UNC device path (`\\?\`, `\\.\`). Relative paths are refused, never
   joined to a cwd.
2. It is normalised with `os.path.abspath` (no `..` survives), then resolved with
   `os.path.realpath(strict=False)`. If the resolved path differs from the
   normalised one by anything other than case, the value is refused
   (`PATH_REPARSE_REFUSED`). A junction or symlink can't move a parameter out of
   its root, even when the target would also be allowed.
3. The parameter's `role` names one list in `config.paths`. The path must equal
   or sit under one of those roots, compared with `os.path.normcase` and
   `os.path.commonpath`. Roots are themselves resolved once at config load and
   refused if they are reparse points. An empty role list refuses every value
   of that role (`PATH_ROLE_EMPTY`).
4. `must_exist` and `kind` (`dir`/`file`) from the schema are checked last, with
   one `os.stat`.

Refusal codes: `PATH_NOT_ABSOLUTE`, `PATH_INVALID`, `PATH_REPARSE_REFUSED`,
`PATH_OUTSIDE_ROOTS:<role>`, `PATH_ROLE_EMPTY:<role>`, `PATH_MISSING`,
`PATH_KIND:<kind>`. The returned mapping holds the normalised strings, and those
are what `build_argv` emits and what the seal records. Accepted limitation: the
check is a point-in-time stat, so a folder replaced by a junction between check
and tool start is not detected. This is the same check-to-use window the runner
already accepts for sources.

## 2. Production registry (`comic_automation/web/launch_registry.py`)

The immutable command (`JobStore.admit`, store.py) holds `tool_id`, `kind`,
`readonly`, `dry_run`, `effects` and the `seal`, and deliberately **no browser
parameters**. So M4b supplies two trusted callables built from one module and
one config:

- `production_verifier(config)`: the store's admission `verifier`. It takes the
  supplied `{"tool": <id>, "params": {...}}`, resolves and path-checks the
  parameters, builds the `LaunchSpec` below, and returns a `VerifiedRequest`
  whose `seal` is `spec.seal_document()`, with `kind`, `effects` and `dry_run`
  taken from the schema and resolved values, never from the browser.
- `production_registry(config)`: the runner's `registry`. It rebuilds the
  `LaunchSpec` from `command["tool_id"]` and **current** trusted inputs, with
  the executable, cwd, environment, file hashes and outcome recomputed rather
  than read from JSON. The only value it takes from the command is the sealed
  `arguments`, and it accepts them only after a **round trip**: strip the
  `-X utf8 -m <module> [subcommand]` prefix, parse the rest with the tool's own
  argparse parser (`tool.parser`), map the namespace back to schema parameters,
  re-run the path policy, and require that `build_argv` of those parameters
  reproduces the sealed arguments exactly. Any mismatch refuses with
  `ARGV_ROUND_TRIP_FAILED`. This is also the argparse-parity check §14 asks M4
  for.

Neither callable imports a module named by command JSON; the tool's module and
parser come only from the schema registry loaded at construction. The launch
specification both of them build is:

- **tool**: looked up in `tool_schema.load_registry()` loaded once at
  construction; unknown id refuses `UNKNOWN_TOOL`. M4b's supported set is
  exactly `{"maintenance"}`; adding a tool needs its own schema and parity tests.
- **arguments**: `build_argv(tool, check_paths(...))`, prefixed with `-X utf8`.
  No `-I`, because the tools are run as `-m` modules from the repository root
  and `-I` would drop the cwd from `sys.path`.
- **executable**: `config.python.executable`, or `python.exe` next to the
  console's own interpreter when empty. It must be absolute and exist.
- **cwd**: `REPO_ROOT`.
- **environment**: built from scratch, never copied wholesale: `SYSTEMROOT`,
  `WINDIR`, `COMSPEC`, `TEMP`, `TMP`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`,
  `COMPUTERNAME`, `USERNAME`, `PATHEXT` from the console's own environment when
  present; `PATH` set to the interpreter's folder plus `%SYSTEMROOT%\System32`;
  `PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`, `PYTHONDONTWRITEBYTECODE=1`. Never
  `PYTHONPATH`, `PYTHONHOME`, `PYTHONSTARTUP` or any `CBZ_*` override (a test
  asserts those keys can't appear even when set in the console's environment).
- **files** (source-set semantics):
  - `interpreter`: the executable.
  - `source`: the entry module's file, found with `importlib.util.find_spec`
    without executing the module. Only the entry file is sealed; the modules it
    imports are inside the accepted check-to-import window, recorded here as a
    limitation rather than solved.
  - `registry`: the tool's schema JSON file.
- **outcome**: `outcome_id = "exit-code-v1"`; exit 0 → `succeeded`, anything
  else → `failed`. A tool-specific mapper is a later change with its own id.
- **stop_policy**: `"wait"`. `maintenance.json` already declares the interrupt
  gate; nothing in M4b enables a stop.

The seal check itself stays in `launch_spec.LaunchSpec.validate`, unchanged.

## 3. Example config

`config/web_console.example.toml` still names the pre-migration roots. M4b
replaces them with the live layout (measured 2026-12-04):

```toml
library      = ['X:\Comix', 'X:\Manga', 'X:\Graphic Novels', 'X:\DC', 'X:\Marvel']
quarantine   = ['X:\_resolver_quarantine', 'F:\_quarantine']
decensor_archive = ['F:\ai-decensor-originals']
database     = ['G:\ComicAutomation\database']
```

`F:\_quarantine` reflects David's rule that new comic quarantines go on F:
(hive #6872).

## 4. Tests (deterministic, no real tool launch)

- Path policy: each refusal code; a junction under an allowed root pointing to
  another allowed root is still refused; case-only differences pass; `..`
  segments are normalised before the root check; an empty role refuses.
- Verifier and registry: a `maintenance` admission's seal is reproduced exactly
  by the registry at launch and passes `validate()`; sealed arguments edited to
  add a flag, drop `--dry-run`, or point a path outside its roots each fail the
  round trip; an unknown tool, a missing interpreter, and a tampered schema file
  each refuse; the environment contains only allowlisted keys even
  with `PYTHONPATH`/`CBZ_*` set; argv equals M4a's `build_argv` output plus the
  `-X utf8` prefix; JSON naming a module or parser path cannot change what runs.
- Each guard is mutation-proven (bypassed, and the named tests fail).

## 5. Out of scope

HTTP preview/run routes, the compatibility matrix (M4c), Tk/argparse parity
for tools other than maintenance, enabling stop, and deployment.
