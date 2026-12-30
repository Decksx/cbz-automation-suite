// Watcher card. It shows GET /api/watcher verbatim and offers a manual "Check
// now". It never infers liveness from owner, scan_ok or identity_key: the
// backend's state is the only verdict shown (DTO: comic #228, comment 7637006938).
//
// Stop (M6c, comic #297; David's go-ahead in hive #9047) is offered only for a
// watcher this console started. It asks the watcher to stop gracefully through
// POST /api/watcher/stop: the watcher finishes its current file and exits, and
// the card shows Stopping until a later check reads Stopped. Stopping comes
// from the job row's stop_requested_ms, so it survives a page reload. A job the
// console couldn't confirm ("uncertain") is cleared from the job's own Re-check
// button, which verifies the old watcher has really exited first.
//
// After a minute of Stopping the card also offers Force stop, behind a warning
// that it can interrupt a file move. Nothing is ever force stopped without
// that explicit confirm. A forced job ends failed with outcome force_stopped,
// shown as "Force stopped" with a pointer to the job's log.
import { api } from "./api.js";
import { h } from "./h.js";

const $ = (id) => document.getElementById(id);

const STATES = {
  running: ["Running", "ok"],
  stopped: ["Stopped", null],
  unverified: ["Can't confirm", "warn"],
  unknown: ["Unknown", "warn"],
};
const OWNERS = {
  console: "This console",
  external: "Started outside the console",
  unverified: "Not confirmed",
  none: "Nobody",
};
const SOURCES = { watch_root: "watch folder", mutex: "instance lock", cim: "process list" };
const KEYS = ["state", "owner", "pid", "job_id", "display_command", "identity_key", "scan_ok",
  "observed_at", "observed_via", "cached", "age_ms", "reason"];

// Shown on the pill for the console's own job; not part of the DTO above.
const STOPPING = ["Stopping", "warn"];
const FORCED = ["Force stopped", "warn"];
const STOP_POLL_MS = 3000;     // re-check cadence while a stop is pending
const SLOW_STOP_MS = 60_000;   // after this, say plainly that it's taking a while

const isNullOr = (value, test) => value === null || test(value);
const isString = (value) => typeof value === "string";

// Anything that is not exactly the agreed shape is treated as no answer at all,
// so a half-understood reply can never be displayed as a current state.
export function validWatcher(data) {
  if (data === null || typeof data !== "object" || Array.isArray(data)) return false;
  const keys = Object.keys(data);
  if (keys.length !== KEYS.length || !KEYS.every((k) => keys.includes(k))) return false;
  return Object.hasOwn(STATES, data.state)
    && Object.hasOwn(OWNERS, data.owner)
    && isNullOr(data.pid, (v) => Number.isInteger(v) && v > 0)
    && isNullOr(data.job_id, isString)
    && data.display_command === null
    && isNullOr(data.identity_key, isString)
    && typeof data.scan_ok === "boolean"
    && isNullOr(data.observed_at, (v) => isString(v) && !Number.isNaN(Date.parse(v)))
    && Array.isArray(data.observed_via) && data.observed_via.every((v) => Object.hasOwn(SOURCES, v))
    && typeof data.cached === "boolean"
    && isNullOr(data.age_ms, (v) => Number.isInteger(v) && v >= 0)
    && (data.observed_at === null) === (data.age_ms === null)
    && isNullOr(data.reason, isString);
}

function when(observedAt) {
  return observedAt === null ? "never" : new Date(observedAt).toLocaleString();
}

function facts(data) {
  const checked = data.observed_at === null ? "No completed check"
    : `${when(data.observed_at)} (${Math.round(data.age_ms / 1000)} s old${data.cached ? ", reused" : ""})`;
  const rows = [
    ["Started by", OWNERS[data.owner]],
    ["Process ID", data.pid ?? "None reported"],
    ["Checked", checked],
    ["Based on", data.observed_via.length ? data.observed_via.map((s) => SOURCES[s]).join(", ") : "No evidence"],
  ];
  if (data.reason !== null) rows.push(["Reason", data.reason]);
  return rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]);
}

function showState(state) {
  const [label, tone] = state === "stopping" ? STOPPING : state === "forced" ? FORCED : STATES[state];
  const pill = $("watcher-state");
  pill.textContent = label;
  pill.className = tone ? `pill ${tone}` : "pill";
}

// The job to show Stop state for: the console-owned watcher's job, or else the
// job of a stop already pending (pendingId), which is re-read by its own id
// whatever the watcher answer names, so a job that turns uncertain mid-stop
// still reaches Re-check (connector P2 on 5e76e61). null when there's no job,
// undefined when the read failed; mid-stop a failed read must not look like
// the stop was forgotten, so the caller decides.
async function consoleJob(data, pendingId) {
  const id = data.owner === "console" && data.job_id !== null ? data.job_id : pendingId;
  if (id === null) return null;
  try {
    return (await api("GET", `/api/jobs/${encodeURIComponent(id)}`)).job ?? null;
  } catch {
    return undefined;
  }
}

// The stop route returns bare codes as its message (comic #313), so the ones
// David can actually hit get a plain sentence; anything else shows its code.
const STOP_REFUSALS = {
  WATCHER_GRACEFUL_STOP_REQUIRED: "it was started before graceful Stop was switched on. Watchers started after that can be stopped here.",
  NOT_STOPPABLE: "it isn't in a state that can be stopped right now.",
};

function stopMessage(err, verb = "stopped") {
  if (err.code === "STALE") return "The watcher's status changed while you clicked. Check again, then retry.";
  if (err.status === 409) {
    return `This watcher can't be ${verb} from the console: ${STOP_REFUSALS[err.code] ?? err.message}`;
  }
  return `Couldn't ask the watcher to ${verb === "stopped" ? "stop" : "force stop"}: ${err.message || "the request failed."}`;
}

export function startWatcher({ announce, openJob } = {}) {
  const card = $("watcher");
  const button = $("watcher-refresh");
  const status = $("watcher-status");
  const notice = $("watcher-notice");
  const stopButton = $("watcher-stop");
  const stopNote = $("watcher-stop-note");
  const stopError = $("watcher-stop-error");
  let lastGood = null;   // the last valid answer, shown only as labelled history
  let sequence = 0;      // fences a late answer from an earlier click
  let job = null;        // the console's own watcher job, when there is one
  let stopBusy = false;
  let poll = null;
  let stopping = false;  // a stop is pending, so the card keeps re-checking
  // Force stop (Codex's POST /api/watcher/force-stop, hive #9154) is offered
  // only after SLOW_STOP_MS of Stopping, and only after an explicit confirm,
  // because ending the watcher mid-move can leave a half-written file.
  const forceButton = $("watcher-force");
  const forceConfirm = $("watcher-force-confirm");
  let forceBusy = false;
  let confirming = false;  // the warning is open, waiting for Yes or Keep waiting
  let forcedJob = null;    // job id whose force stop the server accepted this session

  // Decide what the Stop area shows from one consistent pair of answers.
  function showStop(data) {
    clearTimeout(poll); poll = null;
    stopButton.hidden = true;
    forceButton.hidden = true;
    forceConfirm.hidden = true;
    stopNote.hidden = true;
    stopNote.replaceChildren();
    // Any job state but uncertain counts: the job can already have ended while
    // /api/watcher still serves a cached "running" (up to 5 s old), and only
    // the watcher's own Stopped ends the wait (connector P2 on #314).
    stopping = data !== null && job !== null && job.state !== "uncertain"
      && job.stop_requested_ms != null && data.state !== "stopped";
    if (data === null || job === null) return;
    if (stopping) {
      showState("stopping");
      stopNote.append(`Asked the watcher to stop at ${new Date(job.stop_requested_ms).toLocaleTimeString()}. `
        + "It finishes the file it's working on, then exits.");
      const slow = Date.now() - job.stop_requested_ms >= SLOW_STOP_MS;
      if (forcedJob === job.job_id) {
        stopNote.append(" Force stop requested. Waiting for the watcher to end.");
      } else if (slow) {
        stopNote.append(" This is taking longer than usual. A big file can take a while, and it's safe to keep waiting.");
        if (job.state === "running") {
          forceButton.hidden = confirming;
          forceButton.disabled = forceBusy;
          forceConfirm.hidden = !confirming;
        }
      }
      stopNote.hidden = false;
      poll = setTimeout(refresh, STOP_POLL_MS);
    } else if (job.outcome === "force_stopped") {
      showState("forced");
      const open = h("button", { type: "button" }, "Open job");
      open.addEventListener("click", () => openJob?.(job.job_id));
      stopNote.append("The watcher was force stopped, so the file it was working on may be half-finished. "
        + "Open the job to see its last log lines. ", open);
      stopNote.hidden = false;
    } else if (job.state === "uncertain") {
      showState("unverified");
      const open = h("button", { type: "button" }, "Open job");
      open.addEventListener("click", () => openJob?.(job.job_id));
      stopNote.append("The console couldn't confirm how the watcher ended. Open the job and use Re-check to clear it. ", open);
      stopNote.hidden = false;
    } else if (data.state === "running" && job.state === "running") {
      stopButton.hidden = false;
      stopButton.disabled = stopBusy;
    }
  }

  async function stop() {
    if (stopBusy || job === null) return;
    stopBusy = true;
    stopButton.disabled = true;
    stopError.hidden = true;
    try {
      const reply = await api("POST", "/api/watcher/stop",
        { job_id: job.job_id, nonce: job.nonce, state_version: job.state_version });
      job = reply.job ?? job;
      announce?.("Asked the watcher to stop");
    } catch (err) {
      stopError.textContent = stopMessage(err);
      stopError.hidden = false;
    } finally {
      stopBusy = false;
      await refresh();
    }
  }

  async function forceStop() {
    if (forceBusy || job === null) return;
    forceBusy = true;
    $("watcher-force-yes").disabled = true;
    stopError.hidden = true;
    try {
      const reply = await api("POST", "/api/watcher/force-stop",
        { job_id: job.job_id, nonce: job.nonce, state_version: job.state_version });
      job = reply.job ?? job;
      forcedJob = job.job_id;
      announce?.("Asked the console to force stop the watcher");
    } catch (err) {
      stopError.textContent = stopMessage(err, "force stopped");
      stopError.hidden = false;
    } finally {
      forceBusy = false;
      confirming = false;
      $("watcher-force-yes").disabled = false;
      await refresh();
    }
  }

  async function refresh() {
    const mine = ++sequence;
    button.disabled = true;
    card.setAttribute("aria-busy", "true");
    status.textContent = lastGood
      ? `Checking… the details below are from the last check (${when(lastGood.observed_at)}).`
      : "Checking…";
    let data = null;
    let failure = null;
    try {
      data = await api("GET", "/api/watcher");
      if (!validWatcher(data)) failure = "The server's answer wasn't understood.";
      else {
        // A pending stop's job is always re-read, even when the answer names
        // no console job (a busy observer reads unknown/unverified with no id,
        // connector P2 on bf8dc8b). A failed read keeps it, so the card stays
        // on Stopping and the next poll retries (Codex, comment 8227428691).
        // Without a pending stop a failed read just hides Stop.
        const pendingId = job?.stop_requested_ms != null ? job.job_id : null;
        const read = await consoleJob(data, pendingId);
        // A check overtaken by a newer one (say, Check now then Stop) must not
        // touch the shared job: its read predates the stop (connector P2 on
        // d2835fb). The render below is fenced the same way.
        if (mine !== sequence) return;
        if (read !== undefined) job = read;
        else if (pendingId === null) job = null;
      }
    } catch (err) {
      failure = err.message || "The request failed.";
    }
    if (mine !== sequence) return;
    if (failure === null) {
      lastGood = data;
      notice.hidden = true;
      showState(data.state);
      $("watcher-facts").replaceChildren(...facts(data));
      $("watcher-history").hidden = true;
      status.textContent = data.cached ? "Showing a recent check (reused, under 5 s old)." : "Checked just now.";
      showStop(data);
      announce?.(`Watcher: ${STATES[data.state][0]}`);
    } else {
      // A failed check never leaves an earlier verdict looking current.
      showState("unknown");
      $("watcher-facts").replaceChildren();
      notice.textContent = `Couldn't check the watcher: ${failure}`;
      notice.hidden = false;
      const history = $("watcher-history");
      history.hidden = lastGood === null;
      if (lastGood) {
        history.textContent = `Earlier check (${when(lastGood.observed_at)}), may be out of date: `
          + `${STATES[lastGood.state][0]}.`;
      }
      // One failed check mid-stop shouldn't leave the card stuck; keep the
      // pending job and keep checking. That includes the very first check
      // after a successful Stop, before showStop has ever seen the stop
      // (connector P2 on ae5b03e), so this reads the job, not the flag.
      const pendingJob = job?.stop_requested_ms != null ? job : null;
      job = null;
      showStop(null);
      if (pendingJob) { job = pendingJob; stopping = true; poll = setTimeout(refresh, STOP_POLL_MS); }
      status.textContent = "Status unknown.";
      announce?.("Watcher status unknown");
    }
    card.setAttribute("aria-busy", "false");
    button.disabled = false;
  }

  button.addEventListener("click", refresh);
  stopButton.addEventListener("click", stop);
  // Opening and closing the warning only flips visibility; the next poll's
  // showStop keeps it as chosen through `confirming`.
  forceButton.addEventListener("click", () => {
    confirming = true; forceButton.hidden = true; forceConfirm.hidden = false;
    $("watcher-force-yes").focus();
  });
  $("watcher-force-no").addEventListener("click", () => {
    confirming = false; forceConfirm.hidden = true; forceButton.hidden = false;
  });
  $("watcher-force-yes").addEventListener("click", forceStop);
  return refresh();
}
