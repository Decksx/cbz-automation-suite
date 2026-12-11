# Development log 2026-12-05: M5 tool runner page

Branch `feat/web-m5-tools`, built on `f46d101` (M4c merged as #224). Split
with codex-lead on #225: Codex keeps D4 (job log view, stream, job actions,
`jobs.js`, `api.js`); this change owns `tools.js`, `form.js` and the shell
wiring in `index.html`, `main.js` and `console.css`.

## What landed

- **`form.js`** renders a tool schema (design §8) as native labelled controls:
  checkbox for `bool`, `select` for `choice`, a checkbox `fieldset` for
  `multi_choice`, text inputs for `path` and `text`, number inputs for `int`
  and `number`, with `group` parameters in their own `fieldset`. Each control
  points `aria-describedby` at its help text and its error slot. A parameter
  type it can't render fails the whole tool, rather than dropping a setting.
  `multi_choice` values always come back in schema order, not click order.
- **`tools.js`** is the runner card, enforcing these rules:
  - Preview always calls the server. It shows the exact `display` command, a
    text mode pill ("DRY RUN: CHANGES NOTHING" or "NORMAL RUN: CHANGES
    FILES"), and the stop note for writing runs.
  - Any `input` or `change` inside the form spends the preview. Run also
    compares the form with the previewed snapshot, so a value set without an
    event can't run unpreviewed.
  - A normal (writing) run needs its own confirmation checkbox. Confirmation
    never carries over to the next preview.
  - Run sends the previewed `params`, `seal_digest` and a real boolean
    `confirm_normal_run`, at most once per preview. Every outcome spends the
    preview, and nothing is retried automatically:
    - 202: the job is accepted, and `onJobCreated` opens it.
    - 202 with `spawn: "unconfirmed"`: the card says the start couldn't be
      confirmed and not to run the job again.
    - 4xx (409 and so on): the card shows the server's message, because the
      job was refused before admission.
    - Any 5xx, or no answer: the card says the job may or may not have
      started, and to check Jobs first. #224 showed that a server error can
      come after admission has committed: its missing 202 phrase failed only
      once the job was admitted (codex-lead's #226 review, P2).
  - A preview answer that arrives after a setting changed is discarded, so a
    late answer can't offer Run for values no longer on screen (connector P2,
    codex-lead P3).
  - A 422 `INVALID_PARAMETERS` puts each refusal beside its field, sets
    `aria-invalid` and focuses the first refused field. Path refusal codes have
    plain-language text. An unknown code is still shown, with the code.
  - A busy guard makes requests serial. A click dispatched at a disabled
    button, or a `requestSubmit`, sends nothing while a request is pending.
- **Shell**: a "Run a tool" card above Jobs, with a nav link. A tool picker
  appears only when more than one tool can be launched; today
  `maintenance` is the only one.
- **Interface with D4**: `main.js` passes `onJobCreated: id =>
  jobs?.openJob?.(id)`. `openJob` arrives with D4 (#225). Until then the card
  names the admitted job and nothing opens automatically.

## Verification

- `tests/web/test_web_tools_browser.py`: 7 installed-Edge tests against a
  real server with a real configured library root. Preview always reaches the
  real registry. Every `/runs` request is intercepted, so no test can admit a
  job or let a runner be born.
- Waits for server work allow 30 s, not Playwright's default 5 s. A real
  preview hashes the source tree for the seal: measured at 0.15–0.37 s with
  nothing else running. In 2 of 3 runs under full-suite load on this desktop,
  though, a waiting test timed out at 5 s with Run still disabled. With the
  longer wait, the file passed in 1 full-suite run and 5 runs of the file on
  its own (4 under xdist, 1 serial).
- `route.fetch()` isn't used: it resolves the console's `<label>.localhost`
  host outside the browser, and CI's runner can't (getaddrinfo ENOTFOUND on
  #226's first CI run). Real preview responses are observed instead.
- Guards proven load-bearing: each of the 10 `tools.js` guards was removed on
  its own (`mutants_m5_tools.py`), and each removal failed the test that
  claims it:

  | Guard removed | Tests that failed |
  |---|---|
  | edits spend the preview | `test_run_sends_exactly_the_previewed_values_once` |
  | snapshot comparison | `test_a_value_changed_without_an_event_is_not_run` |
  | busy guard | `test_stale_unconfirmed_silent_and_slow_runs_are_never_retried` |
  | a run spends the preview | 2: the "exactly once" test and the "never retried" test |
  | confirmation gate | `test_a_normal_run_needs_confirmation_and_shows_the_servers_refusal` |
  | confirmation value | `test_run_sends_exactly_the_previewed_values_once` |
  | confirmation reset | `test_a_normal_run_needs_confirmation_and_shows_the_servers_refusal` |
  | unconfirmed-spawn notice | `test_stale_unconfirmed_silent_and_slow_runs_are_never_retried` |
  | 5xx read as unknown, not refused | `test_stale_unconfirmed_silent_and_slow_runs_are_never_retried` |
  | late preview answer discarded | `test_an_edit_during_a_pending_preview_discards_its_answer` |

## Accepted limitations and open items

- **A console started inside a Job Object can't launch jobs**, and the page
  shows only the generic 503 "Tools are unavailable right now." That's
  because `Supervisor.submit` refuses `DETACHED_RUNNER_PARENT_IN_JOB` before
  the compatibility check, and `tool_routes` maps any unknown refusal to 503.
  This change doesn't alter that mapping, because that's an API contract
  change (M4c §3). A specific message is a candidate follow-up.
  **[RESOLVED 2026-12-11]** It now maps to 409 `LAUNCH_ENVIRONMENT`, with a
  message saying to restart the console from its shortcut, and the M4c §3
  table records it. That follow-up also found that `test_m4c_acceptance.py`
  could never sign in to a real `build_server` app (wrong host and port), so
  it would have failed on the operator's desktop for a harness reason. That's
  fixed too.
- Writing runs are refused `INCOMPATIBLE` until the watcher probe lands (M6).
  The page shows the server's message.
- No folder browser yet: `path` parameters are typed. The server checks them
  against the configured roots.
- The M5 gate in design §14 is a **manual accessibility checklist**. It hasn't
  been run yet. The automated tests cover labels, focus on errors and preview,
  and a 390 px layout, but they don't replace it.
- The real detached-runner acceptance (`test_m4c_acceptance.py`) is still
  UNTESTED here. It skips inside a Job Object.
