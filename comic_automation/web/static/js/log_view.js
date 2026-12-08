// One selected job owns one transport. Close aborts fetch, body reads and
// polling waits. A completed render commits the resume cursor; partial frames
// and failed renders cannot cause unseen source bytes to be skipped.
import { api, ApiError, openLogStream } from "./api.js";
import { h } from "./h.js";
import { readEventStream } from "./stream.js";
import { LogModel, offset } from "./log_model.js";

const CACHE = "cbz-console-log-tail"; // One bounded slot, not one per historical job.
const TERMINAL = new Set(["admission_expired", "refused", "succeeded", "failed", "stopped", "lost"]);

function loadCache() {
  try { return JSON.parse(sessionStorage.getItem(CACHE)); } catch { return null; }
}

function delay(signal, ms) {
  return new Promise(resolve => {
    if (signal.aborted) return resolve();
    const done = () => { clearTimeout(timer); signal.removeEventListener("abort", done); resolve(); };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done, {once:true});
  });
}

export function startLogView(container, job, onState) {
  if (!document.getElementById("job-log-style")) {
    document.head.append(h("link", {id:"job-log-style", rel:"stylesheet", href:"/static/css/job_log.css"}));
  }
  const aborter = new AbortController();
  const signal = aborter.signal;
  let model = new LogModel(job, loadCache());
  let committed = model.snapshot();
  let complete = false;
  let unobserved = false;
  let jobState = job.state;
  const settled = () => TERMINAL.has(jobState) && (complete || unobserved);
  let dirty = true;
  let renderedState = -1n, renderedProgress = -1n;
  let streaming = true;
  let pollingMessage = "Live stream unavailable; checking log pages…";
  const status = h("p", {class:"hint", role:"status"}, "Connecting to log…");
  const progress = h("p", {class:"hint", role:"status"});
  const trimmed = h("p", {class:"hint", hidden:!model.trimmed}, "Showing the bounded tail; earlier text is omitted here.");
  const output = h("pre", {class:"log-tail", tabindex:"0", "aria-label":"Job log"});
  const follow = h("input", {type:"checkbox", checked:true});
  const panel = h("section", {"aria-label":"Live job log"}, h("h3", {}, "Log"),
    h("label", {}, follow, " Follow output"), status, progress, trimmed, output);
  container.append(panel);

  function flush() {
    if (signal.aborted || !dirty) return;
    // Keep assignment before cursor commitment: it is the display boundary.
    output.textContent = model.text;
    trimmed.hidden = !model.trimmed;
    if (follow.checked) output.scrollTop = output.scrollHeight;
    committed = model.snapshot();
    dirty = false;
    try { sessionStorage.setItem(CACHE, JSON.stringify(committed)); } catch { /* Memory still resumes this selection. */ }
  }

  function frame({event, data}) {
    if (signal.aborted) return;
    if (event === "log" || event === "gap") dirty = model.record(data) || dirty;
    else if (event === "state" && model.acceptState(data)) {
      onState(data);
      jobState = data.state;
      renderedState = model.stateVersion;
    }
    else if (event === "progress" && model.acceptProgress(data)) {
      const p = data.progress;
      progress.textContent = p ? `${p.label}: ${p.done} / ${p.total} (${p.percent}%)` : "Progress is not available yet.";
      renderedProgress = model.generation;
    } else if (event === "log_status") {
      complete = data.eof === true && data.log_status === "complete";
      unobserved = data.log_status === "unobserved";
      status.textContent = complete ? (TERMINAL.has(jobState) ? "Log complete." : "Log complete; waiting for job status.")
        : unobserved && TERMINAL.has(jobState) ? "No log was written." : ({live:"Following output…", unobserved:"No log has been written yet.",
        complete:"Loading saved log pages…",
        unknown_tail:"The log tail is uncertain; this job may need rechecking.", unavailable:"Log evidence is unavailable."}[data.log_status]
        || "Waiting for log evidence…");
      if (streaming && settled()) {
        // Shared readers deliberately keep SSE open. Cancel the browser's
        // reader only after the final display batch and lifecycle both settle.
        flush();
        throw new ApiError(0, "LOG_FINISHED", "Job and log observation complete.");
      }
      if (streaming && !complete && data.log_status === "complete"
          && offset(model.cursor) < offset(data.proven_offset)) {
        // The producer has finished. Bulk catch-up should not wait through the
        // shared reader's live-observation cadence for every remaining page.
        flush();
        pollingMessage = "Loading saved log pages…";
        throw new ApiError(0, "LOG_BACKLOG", pollingMessage);
      }
    } else if (event === "error") {
      throw new ApiError(data.code === "SESSION_EXPIRED" ? 401 : 503, data.code, "Log stream ended.");
    }
  }

  function restoreDisplayed() {
    model = new LogModel(job, committed);
    // Polling's durable advisory metadata may lag SSE. Keep the watermarks
    // of metadata that actually rendered, even when the transport changes.
    model.stateVersion = renderedState;
    model.generation = renderedProgress;
  }

  async function run() {
    flush();
    try {
      const body = await openLogStream(job.job_id, {cursor:committed.cursor, signal});
      await readEventStream(body, frame, {signal, onBatch:flush});
      if (settled() || signal.aborted) return;
    } catch (error) {
      if (signal.aborted) return;
      if (error.code === "LOG_FINISHED") return;
      if (error.status === 401) {
        status.textContent = "Your sign-in expired. Relaunch the console to continue. Running jobs are unaffected.";
        return;
      }
      if (error.status === 404 || error.status === 400) { status.textContent = error.message; return; }
    }
    // Restore the last displayed checkpoint before a replay through polling.
    streaming = false;
    restoreDisplayed();
    while (!signal.aborted) {
      try {
        status.textContent = pollingMessage;
        const before = committed.cursor;
        const page = await api("GET", `/api/jobs/${encodeURIComponent(job.job_id)}/log?cursor=${committed.cursor}`, undefined, {signal});
        if (signal.aborted) return;
        for (const record of page.records) frame({event:record.type === "gap" ? "gap" : "log", data:record});
        frame({event:"state", data:page.state});
        frame({event:"progress", data:page.progress});
        frame({event:"log_status", data:page});
        flush();
        // EOF can precede receipt/finalization. Keep observing lifecycle at
        // the idle cadence until the job also reaches a terminal state.
        if (settled()) return;
        // Drain an existing backlog without inserting the idle polling delay
        // between pages. A live partial line may prove bytes without yielding
        // a record, so require actual cursor progress to avoid a busy loop.
        if (committed.cursor !== before && offset(committed.cursor) < offset(page.proven_offset)) continue;
      } catch (error) {
        if (signal.aborted) return;
        restoreDisplayed();
        if (error.status === 401) { status.textContent = "Your sign-in expired. Relaunch the console to continue."; return; }
        if (error.status === 404 || error.status === 400) { status.textContent = error.message; return; }
        status.textContent = "Log evidence is unavailable. Retrying shortly…";
      }
      await delay(signal, 1500);
    }
  }
  const finished = run().catch(() => {
    if (!signal.aborted) status.textContent = "The log could not be displayed. Refresh the job to retry.";
  });
  return {close() { aborter.abort(); panel.remove(); }, finished};
}
