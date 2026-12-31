// Tool runner (M5, design §11, M4c contract §2-§3). Run builds the command
// for the settings on screen and starts it in one click. The console has one
// operator, who knows what each tool does (CLAUDE.md, "The web console has one
// user"), so there's no required preview and no confirmation checkbox:
//   - Run asks the server to build the command (/preview), shows it, then sends
//     those params and the seal digest to /runs. The server still refuses a run
//     whose command changed in between (PREVIEW_STALE).
//   - Preview is optional. It only shows the command.
//   - Each click sends at most one run request, and the page never resends one
//     on its own: after no answer or a 5xx the job may already exist.
//   - A tool the server lists as previewable but not launchable gets Preview
//     only: Run stays disabled and no run request is ever sent for it.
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
  let shown = false;             // the command panel is up

  function controls() {
    $("tools").setAttribute("aria-busy", String(busy));
    $("tool-preview").disabled = busy || form === null;
    $("tool-pick").disabled = busy;
    $("tool-run").disabled = busy || form === null || !canRun;
  }

  function notice(text) {
    $("tools-notice").textContent = text;
    $("tools-notice").hidden = !text;
  }

  function status(text) {
    $("tools-status").textContent = text;
  }

  function discardPreview(reason) {
    const had = shown;
    shown = false;
    $("tool-preview-panel").hidden = true;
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

  function buildFailed(err) {
    if (err.code === "INVALID_PARAMETERS") {
      const unplaced = form.showErrors(err.details.errors || []);
      if (unplaced.length) notice(unplaced.join(" "));
      status("Check the highlighted settings.");
    } else {
      notice(failure(err, "building the command"));
      status("No command was built.");
    }
  }

  function showPreview(response, { focus = true } = {}) {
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
    $("tool-preview-panel").hidden = false;
    shown = true;
    if (focus) $("tool-preview-heading").focus();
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
          status("Settings changed while previewing.");
          return;
        }
        showPreview(response);
        status(canRun ? "Preview ready." : "Preview ready. Starting this tool from the console isn't available yet.");
        announce("Preview ready");
      } catch (err) {
        buildFailed(err);
      }
    });
  }

  function doRun() {
    return guarded(async () => {
      // A disabled button can still receive a dispatched click. A preview-only
      // tool has no run route to send it to.
      if (!canRun || form === null) return;
      const params = form.values();
      form.clearErrors();
      discardPreview();
      status("Starting the job…");
      let built;
      try {
        built = await api("POST", `/api/tools/${encodeURIComponent(toolId)}/preview`, { params });
      } catch (err) {
        buildFailed(err);
        return;
      }
      showPreview(built, { focus: false });   // the command being started
      try {
        // The click on Run is the confirmation a normal run asks for.
        const reply = await api("POST", `/api/tools/${encodeURIComponent(toolId)}/runs`,
          { params, seal_digest: built.seal_digest, confirm_normal_run: !built.dry_run });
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
          status("The job was not started.");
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
    status("Choose the settings, then run.");
  }

  $("tool-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (form !== null) doPreview();
  });
  // Any edit hides the command shown for the old settings.
  for (const type of ["input", "change"]) {
    $("tool-fields").addEventListener(type, () => discardPreview("Settings changed."));
  }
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
