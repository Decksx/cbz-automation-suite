// Bounded job pages and one owned detail/log selection. New selections abort
// prior fetches and streams; late replies cannot replace the current job.
import { api } from "./api.js";
import { h } from "./h.js";
import { startLogView } from "./log_view.js";

export async function startJobs() {
  const $ = id => document.getElementById(id);
  let next = null, nextEvent = null, selected = null, latest = null;
  let listAbort = null, selectionAbort = null, logView = null;
  let actionBusy = false, eventBusy = false, listBusy = false;
  const note = h("textarea", {class:"job-note", rows:3, maxlength:4096, "aria-label":"Operator note"});
  const cancel = h("button", {type:"button"}, "Cancel before start");
  const recheck = h("button", {type:"button"}, "Recheck uncertain job");
  const acknowledge = h("button", {type:"button"}, "Save note");
  const refreshJob = h("button", {type:"button"}, "Refresh job");
  const policy = h("p", {class:"hint"});
  const actions = h("section", {class:"job-actions", "aria-label":"Job actions"}, h("h3", {}, "Actions"),
    policy, cancel, refreshJob, h("p", {}, "A note is optional for a recheck. Saving a note needs one."), note,
    recheck, acknowledge);
  const logs = h("div", {id:"job-log-panel"});
  const eventHeading = $("job-events").previousElementSibling;
  $("job-detail").insertBefore(actions, eventHeading);
  $("job-detail").insertBefore(logs, eventHeading);

  function notice(error) {
    if (error.name === "AbortError") return;
    $("jobs-notice").textContent = error.status === 401
      ? "Your sign-in expired. Relaunch the console to continue. Running jobs are unaffected."
      : error.code === "STALE" ? "The job changed. Refresh it and review the action before trying again."
      : error.code === "NOT_STOPPABLE" ? "This job is already past admission. It must finish before it can be released."
      : `The job request failed: ${error.message}`;
    $("jobs-notice").hidden = false;
  }

  function orderedVersion(job) {
    const value = job?.state_version;
    if (typeof value === "number") return Number.isSafeInteger(value) && value > 0 ? BigInt(value) : null;
    if (typeof value === "string" && /^[1-9][0-9]{0,18}$/.test(value)
        && BigInt(value) <= 9223372036854775807n) return BigInt(value);
    return null;
  }

  function version(job) {
    const value = orderedVersion(job);
    if (value !== null && value <= BigInt(Number.MAX_SAFE_INTEGER)) return Number(value);
    return null; // JSON cannot safely send a wider integer as an action fence.
  }

  function controls() {
    const fenced = latest && /^[0-9a-f]{32}$/.test(latest.nonce) && version(latest) !== null;
    const hasNote = note.value.trim().length > 0 && note.value.length <= 4096;
    cancel.disabled = actionBusy || !fenced || latest.state !== "admitted";
    recheck.disabled = actionBusy || !fenced || latest.state !== "uncertain" || note.value.length > 4096;
    acknowledge.disabled = actionBusy || !fenced || !hasNote;
    refreshJob.disabled = actionBusy || !selected;
    $("job-events-more").disabled = eventBusy || nextEvent === null;
    policy.textContent = latest?.state === "uncertain" ? "Recheck asks the backend for fresh termination evidence. It does not force release."
      : latest?.state === "admitted" ? "Cancellation can refuse this admission only before the runner claims it."
      : "Running jobs wait for completion. No process-kill control is enabled.";
  }

  const time = value => new Date(value).toLocaleString();
  function facts(job) {
    if (latest && orderedVersion(job) !== null && orderedVersion(latest) !== null
        && orderedVersion(job) < orderedVersion(latest)) return;
    latest = job;
    const entries = [["Job",job.job_id],["Tool",job.tool_id],["Status",job.state],
      ["Mode",job.dry_run ? "Dry run" : job.readonly ? "Read only" : "Normal run"],
      ["Requested",time(job.admitted_ms)],["Updated",time(job.updated_ms)]];
    $("job-facts").replaceChildren(...entries.flatMap(([key,value]) => [h("dt",{},key),h("dd",{},value)]));
    controls();
  }

  function events(data) {
    nextEvent = data.next;
    $("job-events").replaceChildren(...data.events.map(event =>
      h("li",{},`${time(event.at_ms)} — ${event.event.replaceAll("_"," ")}`)));
    $("job-events-empty").hidden = data.events.length !== 0;
    controls();
  }

  async function openJob(id) {
    selectionAbort?.abort();
    logView?.close();
    logView = null;
    selectionAbort = new AbortController();
    const signal = selectionAbort.signal;
    if (selected !== id) note.value = "";
    selected = id; latest = null; nextEvent = null; actionBusy = false; eventBusy = false;
    $("jobs-notice").hidden = true;
    $("job-detail").hidden = false;
    $("job-facts").replaceChildren();
    $("job-events").replaceChildren();
    $("jobs-status").textContent = "Loading job details…";
    controls();
    try {
      const data = await api("GET", `/api/jobs/${encodeURIComponent(id)}`, undefined, {signal});
      if (signal.aborted) return;
      facts(data.job); events(data);
      logView = startLogView(logs, data.job, job => {
        if (!signal.aborted) facts(job);
      });
      $("jobs-status").textContent = `Showing ${data.job.tool_id}.`;
      $("job-detail-heading").focus();
    } catch (error) { if (!signal.aborted) notice(error); }
  }

  async function laterEvents() {
    if (eventBusy || !selected || nextEvent === null) return;
    const signal = selectionAbort.signal, after = nextEvent;
    eventBusy = true; controls();
    try {
      const data = await api("GET", `/api/jobs/${encodeURIComponent(selected)}?after=${encodeURIComponent(after)}`, undefined, {signal});
      if (!signal.aborted) { facts(data.job); events(data); }
    } catch (error) { if (!signal.aborted) notice(error); }
    finally { if (!signal.aborted) { eventBusy = false; controls(); } }
  }

  async function action(name) {
    if (actionBusy || !latest || version(latest) === null) return;
    const job = latest, signal = selectionAbort.signal;
    const body = {nonce:job.nonce, state_version:version(job)};
    if (name !== "stop") body.note = note.value;
    actionBusy = true; controls();
    $("jobs-notice").hidden = true;
    try {
      await api("POST", `/api/jobs/${encodeURIComponent(job.job_id)}/${name}`, body, {signal});
      if (!signal.aborted) { note.value = ""; await openJob(job.job_id); }
    } catch (error) { if (!signal.aborted) notice(error); }
    finally { if (!signal.aborted) { actionBusy = false; controls(); } }
  }

  async function refresh(before = null) {
    if (listBusy) return;
    listBusy = true;
    listAbort?.abort();
    listAbort = new AbortController();
    const signal = listAbort.signal;
    $("jobs-refresh").disabled = true; $("jobs-older").disabled = true;
    $("jobs").setAttribute("aria-busy", "true");
    $("jobs-notice").hidden = true;
    $("jobs-status").textContent = "Loading jobs…";
    try {
      const query = before === null ? "" : `?before=${encodeURIComponent(before)}`;
      const data = await api("GET", `/api/jobs${query}`, undefined, {signal});
      if (signal.aborted) return;
      next = data.next;
      $("job-rows").replaceChildren(...data.jobs.map(job => {
        const button = h("button", {type:"button",class:"job-link"}, job.tool_id);
        button.addEventListener("click", () => openJob(job.job_id));
        return h("tr", {}, h("td", {}, button, h("small", {class:"job-id"}, job.job_id)),
          h("td", {}, job.state.replaceAll("_", " ")),
          h("td", {}, job.dry_run ? "Dry run" : job.readonly ? "Read only" : "Normal run"),
          h("td", {}, time(job.updated_ms)));
      }));
      $("jobs-empty").hidden = data.jobs.length !== 0;
      $("jobs-status").textContent = `Showing ${data.jobs.length} ${data.jobs.length === 1 ? "job" : "jobs"}${before === null ? ", newest first" : " from an older page"}.`;
    } catch (error) { if (!signal.aborted) notice(error); }
    finally {
      if (!signal.aborted) {
        listBusy = false;
        $("jobs-refresh").disabled = false; $("jobs-older").disabled = next === null;
        $("jobs").setAttribute("aria-busy", "false");
      }
    }
  }

  function close() { listAbort?.abort(); selectionAbort?.abort(); logView?.close(); }
  note.addEventListener("input", controls);
  cancel.addEventListener("click", () => action("stop"));
  recheck.addEventListener("click", () => action("recheck"));
  acknowledge.addEventListener("click", () => action("acknowledge"));
  refreshJob.addEventListener("click", () => openJob(selected));
  $("jobs-refresh").addEventListener("click", () => refresh());
  $("jobs-older").addEventListener("click", () => refresh(next));
  $("job-events-more").addEventListener("click", laterEvents);
  window.addEventListener("pagehide", close, {once:true});
  controls();
  await refresh();
  return {openJob, refresh:() => refresh(), close};
}
