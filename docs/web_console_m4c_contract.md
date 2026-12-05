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
  `Supervisor(state, verifier=registry.verify, watcher_observation=watcher_unknown)`.
  - `watcher_unknown` returns `None`. Under the existing matrix, **only
    read-only tasks** (dry runs) can be admitted until M6 supplies a real
    watcher probe. A writing run refuses as watcher-unknown. That is the
    conservative default the design asks for, stated as a limitation rather
    than hidden.
- **Runner** (`runner.main`): load the console config from the inspected state
  home (`console.toml`, the same file the server read), build the same
  `LaunchRegistry`, and pass `registry=registry.reconstruct` to `Runner.start`.
  - If the config changed between admission and launch, reconstruction no
    longer matches the seal and the claim refuses. Nothing is relaunched.
  - The registry is still built in code; argv and import paths can't select it.

## 2. API (new `tool_routes.py`, dispatched like `job_routes`)

All routes sit behind the existing M2 gates: Host, session (with the D3 expiry
once merged), CSRF on POST, and the `argv`/`cmd`/`command` refusal.

| Route | Behaviour |
|---|---|
| `GET /api/tools` | `[{id, label, domain, kind, effects, dry_run_supported, launchable}]` from the schema registry; `launchable` is `id in SUPPORTED_TOOLS` |
| `GET /api/tools/{id}` | `{schema, defaults}`: the validated schema and its resolved default values. Saved params and last job arrive with M7 |
| `POST /api/tools/{id}/preview` `{params}` | Runs `verify` **without admission**. Returns `{seal_digest, display, dry_run, readonly, effects, stop}` where `seal_digest` is the store's own digest of the seal and `display` is the interpreter plus `subprocess.list2cmdline(arguments)`, the exact launch. A refusal returns 422 `{errors: [{key, code, message}]}` |
| `POST /api/tools/{id}/runs` `{params, seal_digest, confirm_normal_run?}` | Admits through `Supervisor.submit` and returns 202 `{job_id}` |

**Run-time checks happen inside admission, not before it.** `verify` takes the
optional `expect_seal_digest` and `confirm_normal_run` from the route.
`Supervisor.submit` passes them to the store's verifier, so both are checked
in the same call that builds the seal the store persists:

- If the rebuilt seal's digest differs from the previewed one, `verify` refuses
  `PREVIEW_STALE` before anything is persisted. A check done in the route, and
  then a second `verify` inside admission, could admit a different seal than the
  one the operator saw.
- A writing run needs `confirm_normal_run: true`, otherwise `verify` refuses
  `CONFIRMATION_REQUIRED`.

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
- A writing run without confirmation refuses, and with confirmation it still
  refuses as `INCOMPATIBLE` while the watcher is unknown.
- `runner.main` with the production registry accepts an admitted dry-run
  command and refuses one whose config changed (fixture launch, no real tool).
- One gated **acceptance**: a real `maintenance --dry-run` admitted through
  `/runs` against a temporary library runs to `succeeded`, and its log is
  readable. It runs where detached births are allowed (CI), skips in a
  job-object shell, and is recorded as such.
- Every new guard is mutation-proven.

## 5. Out of scope

Pages (M5), saved defaults (M7), the watcher probe and `WATCHER_RUNNING` (M6),
writing-run stop (§5.5 gate), other tools (M10), and deployment.
