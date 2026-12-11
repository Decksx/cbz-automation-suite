// Read-only watcher card (M6a display). It shows GET /api/watcher verbatim and
// offers a manual "Check now". It has no Start/Stop and never infers liveness,
// control authority or admission from owner, scan_ok or identity_key: the
// backend's state is the only verdict shown (DTO: comic #228, comment 7637006938).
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
  const [label, tone] = STATES[state];
  const pill = $("watcher-state");
  pill.textContent = label;
  pill.className = tone ? `pill ${tone}` : "pill";
}

export function startWatcher({ announce } = {}) {
  const card = $("watcher");
  const button = $("watcher-refresh");
  const status = $("watcher-status");
  const notice = $("watcher-notice");
  let lastGood = null;   // the last valid answer, shown only as labelled history
  let sequence = 0;      // fences a late answer from an earlier click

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
      status.textContent = "Status unknown.";
      announce?.("Watcher status unknown");
    }
    card.setAttribute("aria-busy", "false");
    button.disabled = false;
  }

  button.addEventListener("click", refresh);
  return refresh();
}
