// Dashboard shell: who is signed in, the read-only watcher card (M6a), the tool
// runner (M5), job history, library tag search, server facts and the effective
// configuration.
import { api, loadSession } from "./api.js";
import { h } from "./h.js";
import { startJobs } from "./jobs.js";
import { startLibrary } from "./library.js";
import { startTools } from "./tools.js";
import { startWatcher } from "./watcher.js";

const $ = (id) => document.getElementById(id);

function announce(text) {
  $("live").textContent = text;
}

function showNotice(text) {
  const notice = $("notice");
  notice.textContent = text;
  notice.hidden = false;
}

function renderServer(session) {
  const facts = [
    ["Operator", session.operator],
    ["Server version", session.server_version],
    ["Git commit", session.git_sha || "unknown"],
    ["Started (UTC)", session.started_at],
  ];
  $("server").replaceChildren(...facts.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
}

function renderConfig(values) {
  const rows = Object.entries(values).map(([key, s]) =>
    h("tr", {}, h("td", {}, key), h("td", {}, JSON.stringify(s.value)), h("td", {}, s.source)));
  $("config").replaceChildren(...rows);
}

async function start() {
  try {
    const session = await loadSession();
    const who = $("who");
    who.textContent = `Signed in: ${session.operator}`;
    who.classList.add("ok");
    renderServer(session);
    renderConfig((await api("GET", "/api/config")).values);
    // Not awaited: a slow or failed watcher check shows on its own card and
    // must not hold up the tool runner or job history.
    let jobs = null;
    startWatcher({ announce, openJob: (id) => jobs?.openJob?.(id) });
    // Not awaited either: a missing or slow tag index stays on its own card.
    startLibrary({ announce, openJob: (id) => jobs?.openJob?.(id) });
    jobs = await startJobs();
    // An admitted job opens in the Jobs card. openJob arrives with the D4 job
    // view (#225); until then the tool card names the job and nothing opens.
    await startTools({ onJobCreated: (id) => jobs?.openJob?.(id), announce });
    announce("Console ready");
  } catch (err) {
    $("who").textContent = "Not signed in";
    showNotice(err.status === 401
      ? "This page needs a fresh sign-in. Open the console from the CBZ Console shortcut."
      : `The console could not load: ${err.message}`);
  }
}

start();
