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

1. **Windows-absolute only.** The value must be a string with no NUL or control
   character, and either drive-qualified (`X:\...`) or a UNC path
   (`\\server\share\...`). Refused: relative paths (never joined to a cwd),
   root-relative `\folder`, drive-relative `X:folder`, device and namespace
   paths (`\\?\`, `\\.\`), and any `:` after the drive letter, which would name
   an alternate data stream.
2. It is normalised with `os.path.abspath`, so no `..` survives. Components
   ending in a dot or space are refused, because Windows strips them and the
   spelling would then alias another name.
3. **Component walk, current attributes.** Walking from the drive or share root
   down to the value, every component that exists is checked with `os.lstat`.
   - A component with `FILE_ATTRIBUTE_REPARSE_POINT` (junction, symlink, any
     reparse tag) refuses the value (`PATH_REPARSE_REFUSED`). This holds even
     when its target resolves to the same spelling or to another allowed root.
   - A component that can't be stat'ed for a reason other than "does not
     exist" refuses as `PATH_INDETERMINATE`.
   - Each existing component's spelling must match its directory entry in the
     parent's listing, case-insensitively. That refuses 8.3 short-name aliases
     (`PROGRA~1`) and any other second spelling of the same folder.

   The configured roots are walked the same way when the config loads, and
   again for every check.
4. The parameter's `role` names one list in `config.paths`. The path must equal
   or sit under one of those roots, compared with `os.path.normcase` and
   `os.path.commonpath`. An empty role list refuses every value of that role
   (`PATH_ROLE_EMPTY`).
5. `must_exist` and `kind` (`dir`/`file`) from the schema are checked last.

Refusal codes: `PATH_NOT_ABSOLUTE`, `PATH_INVALID`, `PATH_ALIAS`,
`PATH_REPARSE_REFUSED`, `PATH_INDETERMINATE`, `PATH_OUTSIDE_ROOTS:<role>`,
`PATH_ROLE_EMPTY:<role>`, `PATH_MISSING`, `PATH_KIND:<kind>`. The returned mapping holds the normalised strings, and those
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
  `arguments`, and it accepts them only after a **round trip**: strip only the
  interpreter/module prefix `-X utf8 -m <module>`. Parse the rest, which
  *includes* the subcommand, with the tool's own argparse parser
  (`tool.parser`). That parser is the top-level one, and for `maintenance`
  (`scripts.cbz_workflows:build_parser`) it requires the `workflow` subcommand.
  Require the parsed subcommand to equal `tool.subcommand`
  (`SUBCOMMAND_CHANGED` otherwise), map the namespace back to schema parameters,
  re-run the path policy, and require that `build_argv` of those parameters
  reproduces the sealed arguments exactly. Any mismatch refuses with
  `ARGV_ROUND_TRIP_FAILED`. This is also the argparse-parity check §14 asks M4
  for.

  The round trip proves the arguments are a *canonical* build, not that they
  keep the admitted *intent*: removing `--dry-run` still round-trips, as a
  valid writing run. So the registry then derives `kind`, `readonly`,
  `dry_run` and `effects` from the schema and the round-tripped parameters,
  and requires each to equal the command's admitted field. A command admitted
  as a dry run whose arguments now describe a writing run refuses with
  `INTENT_CHANGED`.

  These checks are separate layers with separate tests:
  - argv shape (round trip);
  - intent binding (admitted fields);
  - integrity: the store's command digest and `LaunchSpec.validate` against
    the seal, both unchanged.

**Import order at launch.** `importlib.util.find_spec("scripts.cbz_workflows")`
does not execute the entry module, but it does import the parent package
(`scripts/__init__.py`). That package import is part of the documented
check-to-import window. The registry:

1. recomputes the entry file's SHA256;
2. refuses `LAUNCH_INPUT_CHANGED:source` if it differs from the sealed `source`
   hash;
3. only then imports the parser.

M4b requires the parser's module to *be* the entry module (`tool.parser` must
start with `tool.module + ":"`), so the sealed source file covers the parser
code. Any other parser location refuses `PARSER_NOT_SEALED`. A test with a
changed-source fixture proves the refusal happens before any code from the
changed file runs, by having that file record its own import.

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
  another allowed root, or back to the same spelling, is still refused; a
  junction as a configured root refuses; an 8.3 short-name spelling and a
  trailing dot or space refuse as aliases; `\folder`, `X:folder` and `file:ads`
  refuse; case-only differences pass; `..` segments are normalised before the
  root check; an empty role refuses; an unreadable component is indeterminate.
- Verifier and registry: a `maintenance` admission's seal is reproduced exactly
  by the registry at launch and passes `validate()`. Each layer gets its own
  witness:
  - **shape:** an argument the parser rejects, or one `build_argv` would order
    differently, fails the round trip;
  - **intent:** dropping `--dry-run` from a command admitted as a dry run passes
    the round trip but refuses `INTENT_CHANGED`, and so does flipping
    `readonly` or `effects`;
  - **paths:** a path edited outside its roots refuses in the re-run path
    policy;
  - **integrity:** an edited command file fails the store digest, and an
    edited seal fails `validate()`.

  Also: an unknown tool, a missing interpreter, a tampered schema file, a
  changed entry source (refused before import) and a parser outside the entry
  module each refuse; the environment contains only allowlisted keys even
  with `PYTHONPATH`/`CBZ_*` set; argv equals M4a's `build_argv` output plus the
  `-X utf8` prefix; JSON naming a module or parser path cannot change what runs.
- Each guard is mutation-proven (bypassed, and the named tests fail).

## 5. Out of scope

HTTP preview/run routes, the compatibility matrix (M4c), Tk/argparse parity
for tools other than maintenance, enabling stop, and deployment.
