// Tool runner (M5, design §11, M4c contract §2-§3). The operator previews the
// exact command, then runs exactly that preview:
//   - any change to a setting throws the preview away, so Run is only ever
//     offered for the values on screen;
//   - a run sends the previewed params and seal digest, and the server refuses
//     PREVIEW_STALE if anything that decides the launch moved since;
//   - a normal (writing) run needs its own confirmation checkbox;
//   - a run request is sent at most once per preview. Whatever happens, admitted,
//     admitted with an unconfirmed start, refused, a server error or no answer
//     at all, the preview is spent and the page never retries on its own,
//     because a second admission could start the same job twice. Only a 4xx
//     refusal is reported as "not started"; anything else may have admitted;
//   - a tool the server lists as previewable but not launchable (the watcher,
//     until its Start lands) gets Preview only: Run stays disabled and no run
//     request is ever sent for it.
import { api } from "./api.js";
import { h } from "./h.js";
import { buildForm } from "./form.js";

const $ = (id) => document.getElementById(id);

// startTools never throws: a tool failure is shown in this card and leaves the
// rest of the console working. onJobCreated(jobId) is called once per admitted
// job; announce(text) speaks state changes through the page's live region.
export async function startTools({ onJobCreated, announce = () => {} } = {}) {
  let busy = false;
  let form = null;
  let toolId = null;
  let canRun = false;            // the server's `launchable` for the loaded tool
  let launchable = new Map();    // tool id -> launchable, from the tool list
  let preview = null;            // {params, snapshot, response} for the values on screen

  function controls() {
    $("tools").setAttribute("aria-busy", String(busy));
    $("tool-preview").disabled = busy || form === null;
    $("tool-pick").disabled = busy;
    const confirmed = preview !== null && (preview.response.dry_run || $("tool-confirm").checked);
    $("tool-run").disabled = busy || !canRun || !confirmed;
  }

  function notice(text) {
    $("tools-notice").textContent = text;
    $("tools-notice").hidden = !text;
  }

  function status(text) {
    $("tools-status").textContent = text;
  }

  function discardPreview(reason) {
    const had = preview !== null;
    preview = null;
    $("tool-preview-panel").hidden = true;
    $("tool-confirm").checked = false;
    if (had && reason) status(reason);
    controls();
  }

  function failure(err, doing) {
    if (err.status === 401) return "Your sign-in expired. Open the console from its shortcut again.";
    if (err.status === undefined) return `The console didn't answer while ${doing}.`;
    return err.message;
  }

  async function guarded(work) {
    if (busy) return;           // also stops events dispatched at a disabled button
    busy = true;
    notice("");
    controls();
    try {
      await work();
    } finally {
      busy = false;
      controls();
    }
  }

  function showPreview(response) {
    const writes = !response.dry_run;
    const mode = $("tool-mode");
    mode.textContent = writes ? "NORMAL RUN: CHANGES FILES" : "DRY RUN: CHANGES NOTHING";
    mode.className = writes ? "pill warn" : "pill ok";
    $("tool-command").textContent = response.display;
    // The watcher preview names the folder it will watch (M6b contract, #244):
    // shown as text only, and never sent back, since Start rebuilds the root
    // binding itself. Other tools' previews have no such field.
    const folder = typeof response.watch_folder === "string" ? response.watch_folder : "";
    $("tool-watch-folder").textContent = folder;
    $("tool-watch-folder-row").hidden = folder === "";
    // The watcher can be stopped from its card (#314/#315), so its preview shows
    // only the schema's own stop text; other writing tools still can't be.
    const reason = response.stop?.reason ?? "";
    $("tool-stop").textContent = !writes ? "A dry run reports what it would change and changes nothing."
      : toolId === "watcher" ? reason
      : `Once it starts, this run can't be stopped from the console. ${reason}`.trim();
    // Nothing to confirm when Run can't be offered at all.
    $("tool-confirm-row").hidden = !writes || !canRun;   // unchecked by discardPreview: confirmation never carries over
    $("tool-preview-panel").hidden = false;
    $("tool-preview-heading").focus();
  }

  function doPreview() {
    return guarded(async () => {
      const params = form.values();
      form.clearErrors();
      discardPreview();
      status("Building the preview…");
      try {
        const response = await api("POST", `/api/tools/${encodeURIComponent(toolId)}/preview`, { params });
        // Settings stay editable while the server works. An answer for values
        // that are no longer on screen must not come back as a ready preview.
        if (JSON.stringify(form.values()) !== JSON.stringify(params)) {
          status("Settings changed while previewing. Preview again before running.");
          return;
        }
        preview = { params, snapshot: JSON.stringify(params), response };
        showPreview(response);
        status(!canRun ? "Preview ready. Starting this tool from the console isn't available yet." :
          response.dry_run ? "Preview ready. Check the command, then run it." :
          "Preview ready. This run changes files: confirm it before running.");
        announce("Preview ready");
      } catch (err) {
        if (err.code === "INVALID_PARAMETERS") {
          const unplaced = form.showErrors(err.details.errors || []);
          if (unplaced.length) notice(unplaced.join(" "));
          status("Check the highlighted settings.");
        } else {
          notice(failure(err, "building the preview"));
          status("No preview.");
        }
      }
    });
  }

  function doRun() {
    return guarded(async () => {
      // A disabled button can still receive a dispatched click. A preview-only
      // tool has no run route to send it to.
      if (!canRun) return;
      // Edits that fire events already hid the panel. A value set without an
      // event (script, some autofill) did not, and must not run unpreviewed.
      if (preview === null || JSON.stringify(form.values()) !== preview.snapshot) {
        discardPreview("Settings changed. Preview again before running.");
        return;
      }
      const spent = preview;
      const confirm = !spent.response.dry_run && $("tool-confirm").checked;
      discardPreview();
      status("Starting the job…");
      try {
        const reply = await api("POST", `/api/tools/${encodeURIComponent(toolId)}/runs`,
          { params: spent.params, seal_digest: spent.response.seal_digest, confirm_normal_run: confirm });
        if (reply.spawn === "unconfirmed") {
          notice(`Job ${reply.job_id} was accepted, but the console couldn't confirm it started. ` +
            "Watch it in Jobs. Don't run it again: the console will settle its state.");
          status(`Job ${reply.job_id} accepted; start not confirmed.`);
        } else {
          status(`Job ${reply.job_id} started. It's open in Jobs below.`);
        }
        announce(`Job ${reply.job_id} accepted`);
        try {
          await onJobCreated?.(reply.job_id);
        } catch {
          // The job exists whatever the jobs view does; its own card reports its errors.
        }
      } catch (err) {
        // No answer, or a server error: admission may already have committed
        // (#224's missing 202 phrase failed only after admission), so neither
        // can be read as "not started". A 4xx is a refusal before admission.
        if (err.status === undefined || err.status >= 500) {
          const said = err.status === undefined ? "The console didn't answer" : `The console reported an error (${err.message})`;
          notice(`${said}, so the job may or may not have started. Check Jobs before running again.`);
          status(err.status === undefined ? "No answer from the console." : "Job state unknown.");
        } else {
          notice(failure(err, "starting the job"));
          status(err.code === "PREVIEW_STALE" ? "Preview again before running." : "The job was not started.");
        }
      }
    });
  }

  async function load(id) {
    toolId = id;
    canRun = launchable.get(id) === true;
    form = null;
    discardPreview();
    $("tool-form").hidden = true;
    status("Loading the tool…");
    const detail = await api("GET", `/api/tools/${encodeURIComponent(id)}`);
    form = buildForm(detail.schema, detail.defaults);
    $("tool-title").textContent = detail.tool.label;
    $("tool-description").textContent = detail.schema.description || "";
    $("tool-fields").replaceChildren(form.element);
    $("tool-form").hidden = false;
    status("Choose the settings, then preview the command.");
  }

  $("tool-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (form !== null) doPreview();
  });
  // Any edit, including a click on a checkbox, spends the preview.
  for (const type of ["input", "change"]) {
    $("tool-fields").addEventListener(type, () => discardPreview("Settings changed. Preview again before running."));
  }
  $("tool-confirm").addEventListener("change", controls);
  $("tool-run").addEventListener("click", doRun);
  $("tool-pick").addEventListener("change", () => guarded(async () => {
    try {
      await load($("tool-pick").value);
    } catch (err) {
      notice(`This tool can't be shown: ${failure(err, "loading the tool")}`);
      status("No tool loaded.");
    }
  }));

  await guarded(async () => {
    try {
      const tools = (await api("GET", "/api/tools")).tools
        .filter((tool) => tool.launchable === true || tool.previewable === true);
      launchable = new Map(tools.map((tool) => [tool.id, tool.launchable === true]));
      if (tools.length === 0) {
        status("No tools can be run from the console yet.");
        return;
      }
      $("tool-pick").replaceChildren(...tools.map((tool) => h("option", { value: tool.id }, tool.label)));
      $("tool-pick-row").hidden = tools.length < 2;
      await load(tools[0].id);
    } catch (err) {
      notice(`Tools can't be shown: ${failure(err, "loading the tools")}`);
      status("No tools loaded.");
    }
  });
}
