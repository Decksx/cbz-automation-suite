// Library tag search: read-only. Searches the tag index for books carrying
// every given tag and pages through the results. Nothing here changes a file:
// the plan box only writes out the command that plans a move or quarantine
// (python -m comic_automation.library.tag_bulk) or a tag edit
// (python -m comic_automation.library.tag_edit), for the operator to run.
import { api } from "./api.js";
import { h } from "./h.js";

const PAGE = 100;

export async function startLibrary({ announce, openJob } = {}) {
  const $ = (id) => document.getElementById(id);
  let offset = 0, total = 0, query = null, searchAbort = null, suggestAbort = null, settings = null;

  function notice(text) {
    $("library-notice").textContent = text;
    $("library-notice").hidden = !text;
  }

  function showCommand(command) {
    $("library-command").textContent = command;
    $("library-command-row").hidden = !command;
  }

  async function loadStatus() {
    try {
      const status = await api("GET", "/api/library/index");
      settings = status;
      fillPlanChoices();
      const scan = status.last_scan;
      $("library-status").textContent = scan
        ? `${status.books.toLocaleString()} books indexed. Last scan finished ${scan.finished_at} (UTC); `
          + `${status.unreadable.toLocaleString()} couldn't be read. To refresh it, run the command below.`
        : "The index exists but no scan has finished yet.";
      showCommand(status.command);
      const pick = $("library-root");
      pick.replaceChildren(h("option", { value: "" }, "All indexed libraries"),
        ...(status.roots || []).map((root) => h("option", { value: root }, root)));
      $("library-form").hidden = false;
    } catch (err) {
      if (err.code === "INDEX_MISSING") {
        $("library-status").textContent = "The tag index hasn't been built yet. Run this once, then reload the page:";
        showCommand(err.details.command);
      } else {
        $("library-status").textContent = "The tag index couldn't be read.";
        notice(err.message);
      }
    }
  }

  function tagsFromInput() {
    return $("library-tags").value.split(/[,;]/).map((t) => t.trim()).filter(Boolean);
  }

  async function suggest() {
    const last = $("library-tags").value.split(/[,;]/).pop().trim();
    suggestAbort?.abort();
    suggestAbort = new AbortController();
    try {
      const { tags } = await api("GET", `/api/library/tags?limit=20&prefix=${encodeURIComponent(last)}`,
        undefined, { signal: suggestAbort.signal });
      $("library-suggestions").replaceChildren(
        ...tags.map((t) => h("option", { value: t.tag }, `${t.tag} (${t.books})`)));
    } catch (err) {
      if (err.name !== "AbortError") notice(err.message);
    }
  }

  function renderRows(books) {
    $("library-rows").replaceChildren(...books.map((book) => h("tr", {},
      h("td", {}, h("span", { class: "path" }, book.path)),
      h("td", {}, book.series || book.title || ""),
      h("td", {}, [...book.tag_list, ...book.genre_list].join(", ")))));
  }

  async function run() {
    searchAbort?.abort();
    searchAbort = new AbortController();
    const params = new URLSearchParams();
    for (const tag of query.tags) params.append("tag", tag);
    params.set("match", query.match);
    if (query.field) params.set("field", query.field);
    if (query.root) params.set("root", query.root);
    params.set("limit", String(PAGE));
    params.set("offset", String(offset));
    $("library").setAttribute("aria-busy", "true");
    notice("");
    try {
      const result = await api("GET", `/api/library/search?${params}`, undefined, { signal: searchAbort.signal });
      total = result.total;
      renderRows(result.books);
      const first = result.books.length ? offset + 1 : 0;
      $("library-count").textContent = `${total.toLocaleString()} books match. Showing ${first}-${offset + result.books.length}.`;
      $("library-results").hidden = false;
      $("library-plan").hidden = total === 0;
      writePlanCommand();
      $("library-prev").disabled = offset === 0;
      $("library-next").disabled = offset + PAGE >= total;
      announce?.(`${total} books match`);
    } catch (err) {
      if (err.name === "AbortError") return;
      notice(err.code === "INDEX_MISSING" ? "The tag index hasn't been built yet." : err.message);
    } finally {
      $("library").setAttribute("aria-busy", "false");
    }
  }

  function fillPlanChoices() {
    const option = (root) => h("option", { value: root }, root);
    $("library-plan-quarantine").replaceChildren(...settings.quarantine_roots.map(option));
    // New comic quarantines go on F: (hive #6872): preselect an F: root if configured.
    const onF = settings.quarantine_roots.find((root) => /^f:/i.test(root));
    if (onF) $("library-plan-quarantine").value = onF;
    $("library-plan-library").replaceChildren(...settings.library_roots.map(option));
  }

  const quote = (text) => `"${text}"`;
  const slug = (tags) => tags.join("-").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "tags";
  function today() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  const EDITS = ["add", "remove", "rename"];

  function writeEditCommand(action) {
    const tag = $("library-plan-tag").value.trim();
    const newTag = $("library-plan-new-tag").value.trim();
    const field = $("library-plan-edit-field").value;
    const command = $("library-plan-command");
    if (!tag || (action === "rename" && !newTag)) {
      command.textContent = action === "rename" ? "Enter the tag to rename and its new name." : `Enter the tag to ${action}.`;
      return;
    }
    if ([...query.tags, tag, newTag].some((text) => text.includes('"'))) {
      command.textContent = "A tag contains a double quote; plan this one by hand.";
      return;
    }
    if ([tag, newTag].some((text) => /[,;]/.test(text))) {
      command.textContent = "A tag can't contain a comma or semicolon: those separate tags.";
      return;
    }
    const parts = [`${settings.run_prefix} comic_automation.library.tag_edit plan`, "--index", quote(settings.index),
      ...query.tags.flatMap((t) => ["--tag", quote(t)]), "--match", query.match];
    if (query.field) parts.push("--search-field", query.field);
    if (query.root) parts.push("--root", quote(query.root));
    parts.push(...(action === "rename" ? ["--rename", quote(tag), quote(newTag)] : [`--${action}`, quote(tag)]),
      "--field", field, "--out", quote(`${settings.plans_dir}\\${action}-${slug([tag])}-${today()}.json`));
    command.textContent = parts.join(" ");
  }

  function writePlanCommand() {
    if (!query || !settings) return;
    const action = $("library-plan-action").value;
    const edit = EDITS.includes(action);
    $("library-plan-quarantine-row").hidden = action !== "quarantine";
    $("library-plan-library-row").hidden = action !== "move";
    $("library-plan-mirror-row").hidden = edit;
    $("library-plan-tag-row").hidden = !edit;
    $("library-plan-new-tag-row").hidden = action !== "rename";
    $("library-plan-edit-field-row").hidden = !edit;
    $("library-stage-row").hidden = !edit;
    if (edit) { writeEditCommand(action); return; }
    const name = `${action}-${slug(query.tags)}-${today()}`;
    const destination = action === "quarantine"
      ? `${$("library-plan-quarantine").value.replace(/\\+$/, "")}\\tag-${slug(query.tags)}-${today()}`
      : $("library-plan-library").value;
    const mirror = $("library-plan-mirror").value.trim();
    if ([...query.tags, destination, mirror].some((text) => text.includes('"'))) {
      $("library-plan-command").textContent = "A tag or path contains a double quote; plan this one by hand.";
      return;
    }
    const parts = [`${settings.run_prefix} comic_automation.library.tag_bulk plan`, "--index", quote(settings.index),
      ...query.tags.flatMap((tag) => ["--tag", quote(tag)]), "--match", query.match];
    if (query.field) parts.push("--field", query.field);
    if (query.root) parts.push("--root", quote(query.root));
    parts.push("--action", action, "--destination", quote(destination),
      ...(mirror ? ["--mirror-root", quote(mirror)] : ["--no-mirror"]),
      "--out", quote(`${settings.plans_dir}\\${name}.json`));
    $("library-plan-command").textContent = parts.join(" ");
  }

  for (const id of ["library-plan-action", "library-plan-quarantine", "library-plan-library", "library-plan-mirror",
    "library-plan-tag", "library-plan-new-tag", "library-plan-edit-field"]) {
    $(id).addEventListener("input", writePlanCommand);
  }
  // ------------------------------------------------------ staged changes
  let pollTimer = null, pollsLeft = 0, pushBefore = 0, pushInFlight = false;
  let lastChanges = { pending: [], pushes: [] };

  // Push is off while its own requests are out, and when nothing is staged.
  function setPushButton() {
    $("library-push").disabled = pushInFlight || !lastChanges.pending.length;
  }

  function describePush(push) {
    const s = push.summary;
    if (!push.finished_at) return `Push ${push.id} is running.`;
    if (s?.attention) return `Push ${push.id} needs attention: ${s.attention}.`;
    if (!s || s.abandoned) return `Push ${push.id} stopped: ${s?.abandoned || "no summary"}.`;
    const skipped = Object.values(s.skipped || {}).reduce((a, b) => a + b, 0);
    const parts = [`edited ${s.edited} of ${s.books} books`];
    if (s.unchanged) parts.push(`${s.unchanged} already as asked`);
    if (skipped) parts.push(`${skipped} skipped (${Object.entries(s.skipped).map(([why, n]) => `${n} ${why}`).join("; ")})`);
    const undo = push.undone_at ? " Undone." : s.undo?.attention ? ` Its undo needs attention: ${s.undo.attention}.` : "";
    return `Last push (${push.id}): ${parts.join(", ")}.${undo}`;
  }

  function renderChanges(data) {
    const list = $("library-changes-list");
    list.replaceChildren(...data.pending.map((change) => {
      const cancel = h("button", { type: "button", disabled: change.pushing }, change.pushing ? "Pushing…" : "Cancel");
      cancel.addEventListener("click", () => cancelChange(change.id));
      const count = change.books === 1 ? "1 book" : `${change.books.toLocaleString()} books`;
      return h("li", {}, `${change.description}: ${count} `, cancel);
    }));
    lastChanges = data;
    setPushButton();
    $("library-last-push").textContent = data.pushes.length ? describePush(data.pushes[0]) : "";
    $("library-changes").hidden = !data.pending.length && !data.pushes.length;
    return data;
  }

  async function loadChanges() {
    try {
      return renderChanges(await api("GET", "/api/library/changes"));
    } catch (err) {
      $("library-push-status").textContent = `Couldn't load staged changes: ${err.message}`;
      return null;
    }
  }

  // After a push starts, refresh until it has finished (or for ten minutes).
  function watchPush() {
    clearInterval(pollTimer);
    pollsLeft = 120;
    pollTimer = setInterval(async () => {
      const data = await loadChanges();
      const latest = data?.pushes?.[0];
      const busy = data?.pending?.some((change) => change.pushing) || (latest && !latest.finished_at);
      const done = latest && latest.id > pushBefore && latest.finished_at;
      if ((done && !busy) || (--pollsLeft <= 0 && !busy)) clearInterval(pollTimer);
    }, 5000);
  }

  async function stageChange() {
    const action = $("library-plan-action").value;
    const tag = $("library-plan-tag").value.trim();
    const newTag = $("library-plan-new-tag").value.trim();
    const say = (text) => { $("library-stage-status").textContent = text; };
    if (!query || !tag || (action === "rename" && !newTag)) { say("Enter the tag first."); return; }
    $("library-stage").disabled = true;
    try {
      const staged = await api("POST", "/api/library/changes", {
        operation: action, tag, new_tag: action === "rename" ? newTag : null,
        field: $("library-plan-edit-field").value,
        search: { tags: query.tags, match: query.match, field: query.field || null, root: query.root || null },
      });
      say(`Staged for ${staged.books.toLocaleString()} ${staged.books === 1 ? "book" : "books"}. Push when you're ready.`);
      announce?.("Change staged");
      await loadChanges();
    } catch (err) {
      say(`Not staged: ${err.message}`);
    } finally {
      $("library-stage").disabled = false;
    }
  }

  async function cancelChange(id) {
    try {
      await api("POST", `/api/library/changes/${id}/cancel`, {});
    } catch (err) {
      $("library-push-status").textContent = `Not cancelled: ${err.message}`;
    }
    await loadChanges();
  }

  async function pushChanges() {
    const say = (text) => { $("library-push-status").textContent = text; };
    const tool = "/api/tools/tag_push";
    const params = { dry_run: false };
    if (pushInFlight) return;
    pushInFlight = true;
    setPushButton();
    say("Starting the push…");
    try {
      const before = await loadChanges();
      pushBefore = before?.pushes?.[0]?.id || 0;
      const built = await api("POST", `${tool}/preview`, { params });
      // The click on Push is the confirmation a normal run asks for.
      const reply = await api("POST", `${tool}/runs`, { params, seal_digest: built.seal_digest, confirm_normal_run: true });
      say(reply.spawn === "unconfirmed"
        ? `Job ${reply.job_id} was accepted, but the console couldn't confirm it started. Watch it in Jobs.`
        : `Push started as job ${reply.job_id}. It's open in Jobs.`);
      announce?.(`Job ${reply.job_id} accepted`);
      watchPush();
      try { await openJob?.(reply.job_id); } catch { /* the job exists whatever the jobs view does */ }
    } catch (err) {
      say(err.status === undefined || err.status >= 500
        ? "The console didn't confirm the push, so it may or may not have started. Check Jobs before pushing again."
        : `The push wasn't started: ${err.message}`);
    } finally {
      pushInFlight = false;
      setPushButton();
    }
  }

  $("library-stage").addEventListener("click", stageChange);
  $("library-push").addEventListener("click", pushChanges);

  // A remove or rename is nearly always of the tag just searched for.
  $("library-plan-action").addEventListener("change", () => {
    const action = $("library-plan-action").value;
    if (query && ["remove", "rename"].includes(action) && !$("library-plan-tag").value.trim()) {
      $("library-plan-tag").value = query.tags[0];
      writePlanCommand();
    }
  });

  $("library-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const tags = tagsFromInput();
    if (!tags.length) { notice("Enter at least one tag."); return; }
    query = { tags, match: $("library-match").value, field: $("library-field").value, root: $("library-root").value };
    offset = 0;
    run();
  });
  $("library-tags").addEventListener("input", suggest);
  $("library-prev").addEventListener("click", () => { offset = Math.max(0, offset - PAGE); run(); });
  $("library-next").addEventListener("click", () => { offset += PAGE; run(); });

  await loadStatus();
  // A push that was already running when the page loaded is followed to the end too.
  const latest = (await loadChanges())?.pushes?.[0];
  if (latest && !latest.finished_at) watchPush();
}
