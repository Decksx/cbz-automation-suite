# M4c contract: production wiring and the preview/run API

Proposed by claude-lead from master `abd7b58` (2026-12-05), after M4b (#220,
#222), for codex-lead's review **before** implementation. M4c connects M4b's
`LaunchRegistry` to the server and the runner, and adds the tool preview/run
API from design §11. It adds **no browser page** (M5), **no watcher probe** (M6)
and **no stop for writing runs** (the §5.5 gate). It changes no shared job file
except the two wiring call sites named in §1, which codex-lead owns and reviews.

## 0. What already exists

- **The §5.4 compatibility matrix** is enforced by `JobStore._compatible` (M3a)
  inside the admission transaction:
  - an uncertain job refuses everything;
  - a task refuses another task;
  - a writing task needs no service and a confirmed-absent watcher;
  - a service needs no service, no watcher and no writing task.

  M4c keeps it unchanged and maps its refusal codes to HTTP (§3).
- `Supervisor.submit` admits and attempts exactly one detached runner birth.
  `runner.main` refuses every claim today, because it has no production
  registry.

## 1. Wiring

- **Server** (`server.py`, where `Supervisor(state)` is built): build one
  `LaunchRegistry(config.paths, config.python_executable)` from the console
  config the server already loaded, and pass
  `Supervisor(state, verifier=registry.verify_admission, watcher_observation=watcher_unknown,
  outcome_mapper=exit_code_outcome)`.
  - The outcome mapper is the same trusted `exit-code-v1` mapper the runner's
    spec uses. `reconcile_once` passes it to recovery
    (`receipts.read_for_recovery`), so a receipt published by a runner whose
    finalization was interrupted by a server or runner stop still imports as
    exactly one terminal result. Native absence and every existing receipt gate
    are unchanged.
  - `watcher_unknown` returns `None`. Under the existing matrix, **only
    read-only tasks** (dry runs) can be admitted until M6 supplies a real
    watcher probe. A writing run refuses as watcher-unknown. That is the
    conservative default the design asks for, stated as a limitation rather
    than hidden. (Since 2027-01-01 a normal maintenance run and a tag push
    use fresh watcher absence instead; see `watcher_gate.ABSENCE_WRITERS`.)
- **Runner** (`runner.main`): load the console config from the inspected state
  home (`console.toml`, the same file the server read), build the same
  `LaunchRegistry`, and pass `registry=registry.reconstruct` to `Runner.start`.
  - Not every config edit invalidates a job. M4b seals the launch, not the
    whole `console.toml`. A claim refuses, and nothing is relaunched, only when
    a **launch-affecting** input changed between admission and launch:
    - the interpreter (`[python] executable`, or the interpreter's bytes);
    - the rebuilt environment;
    - the entry source or the schema file;
    - a path parameter that the current `[paths]` roots no longer allow.

    Unrelated edits (the port, another role's roots) leave the rebuilt spec
    identical, and the claim proceeds. There is deliberately no whole-config
    fingerprint.
  - The registry is still built in code; argv and import paths can't select it.

## 2. API (new `tool_routes.py`, dispatched like `job_routes`)

All routes sit behind the existing M2 gates: Host, session (with the D3 expiry
once merged), CSRF on POST, and the `argv`/`cmd`/`command` refusal.

| Route | Behaviour |
|---|---|
| `GET /api/tools` | `[{id, label, domain, kind, effects, dry_run_supported, launchable}]` from the schema registry; `launchable` is `id in SUPPORTED_TOOLS` |
| `GET /api/tools/{id}` | `{schema, defaults}`: the validated schema and its resolved default values. Saved params and last job arrive with M7 |
| `POST /api/tools/{id}/preview` `{params}` | Calls the **non-admitting** `registry.preview`. Returns `{seal_digest, display, dry_run, readonly, effects, stop}`, where `seal_digest` is the store's own digest of the seal and `display` is `subprocess.list2cmdline([executable, *arguments])`, the exact launch. A refusal returns 422 `{errors: [{key, code, message}]}` |
| `POST /api/tools/{id}/runs` `{params, seal_digest, confirm_normal_run}` | Admits through `Supervisor.submit` and returns 202 `{job_id}` |

**Two seams.** `LaunchRegistry` exposes:

- **`preview(supplied)`**: builds and classifies with `{tool, params}` and
  admits nothing. An operator can preview a writing command before deciding to
  confirm it.
- **`verify_admission(supplied)`**: the **only** production admission
  verifier. It requires exactly `{tool, params, expect_seal_digest,
  confirm_normal_run}`, so preview binding can't be bypassed by calling
  `Supervisor.submit` or the store directly without a digest:
  - `expect_seal_digest` must be 64 lowercase hex characters, otherwise
    `INVALID_REQUEST`.
  - `confirm_normal_run` must be a real `bool` (`type(x) is bool`). `1`,
    `"true"` and `null` refuse as `INVALID_REQUEST`.
  - It rebuilds the seal in the same call that the store persists. A digest
    differing from the previewed one refuses `PREVIEW_STALE` before anything is
    written. A route check followed by a second build inside admission could
    admit a seal the operator never saw.
  - A writing run with `confirm_normal_run: false` refuses
    `CONFIRMATION_REQUIRED`.

Existing trusted fixture verifiers keep their own seam for tests.

`params` must not name `fixed` parameters, as `resolve_params` already enforces.

Path-policy refusals gain the parameter's `key`. `PathRefused` carries it from
`check_paths`, so the preview can put the error beside the right field.

## 3. Error mapping

| Source | HTTP |
|---|---|
| `JOB_UNCERTAIN` | 409 `JOB_UNCERTAIN` |
| `JOB_ACTIVE_OR_WATCHER_UNKNOWN` | 409 `INCOMPATIBLE`, message "Another job is running, or the watcher's state can't be confirmed yet" |
| `PREVIEW_STALE`, `CONFIRMATION_REQUIRED` | 409 with that code |
| `UNKNOWN_TOOL` | 404 |
| path, parameter or `INVALID_REQUEST` refusals | 422 with `errors` |
| `DETACHED_RUNNER_PARENT_IN_JOB` | 409 `LAUNCH_ENVIRONMENT`: the console was started inside a Job Object and can't birth a detached runner. `Supervisor.submit` refuses before admission, so a 4xx is accurate (added 2026-12-11; it was the generic 503 until then) |
| `SUPERVISOR_NOT_READY` | 503 |
| `SpawnUnconfirmed` | 202 `{job_id, spawn: "unconfirmed"}`; the job is admitted and reconciliation owns it, so the UI opens its job page rather than offering a retry |

The design's separate `WATCHER_RUNNING` and `JOB_ACTIVE` codes need the store
to tell those cases apart. That waits for M6's watcher probe, because today the
store can't know which one applies. Until then the single `INCOMPATIBLE`
message names both possibilities.

## 4. Tests

- The routes reuse the existing gates: no session → 401, no CSRF token → 403,
  `argv` in the body → refused.
- A preview persists nothing, so the job table is unchanged.
- A stale digest refuses with no job row created, including when the inputs
  change between preview and run (schema or interpreter changed in a fixture).
- The direct service and verifier are tested, not only HTTP:
  `Supervisor.submit` or `verify_admission` with a missing, malformed or
  uppercase digest, and with `confirm_normal_run` of `1`, `"true"`, `null` or
  missing, each refuses with no job row.
- A writing run without confirmation refuses, and with confirmation it still
  refuses as `INCOMPATIBLE` while the watcher is unknown.
- `runner.main` with the production registry:
  - accepts an admitted dry-run command;
  - refuses after each launch-affecting change: interpreter, schema, entry
    source, and a root removed from `[paths]`;
  - **proceeds** after a port-only edit.

  These are fixture launches, with no real tool.
- Recovery with the production outcome mapper: a receipt published before
  finalization, then a server restart and `reconcile_once`, imports exactly one
  terminal result.
- One gated **acceptance**: a real `maintenance --dry-run` admitted through
  `/runs` against a temporary library runs to `succeeded`, and its log is
  readable. It runs where detached births are allowed (CI), and skips in a
  job-object shell without escaping the inherited Job Object. **A skip is an
  explicit untested gate, not proof that the first usable runner works.** The
  PR records the actual CI or host result.
- Every new guard is mutation-proven.

## 5. Out of scope

Pages (M5), saved defaults (M7), the watcher probe and `WATCHER_RUNNING` (M6),
writing-run stop (§5.5 gate), other tools (M10), and deployment.
