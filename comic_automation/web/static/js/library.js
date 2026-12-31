// Library tag search: read-only. Searches the tag index for books carrying
// every given tag and pages through the results. Nothing here changes a file;
// moving or quarantining the matches is a separate, planned step.
import { api } from "./api.js";
import { h } from "./h.js";

const PAGE = 100;

export async function startLibrary({ announce } = {}) {
  const $ = (id) => document.getElementById(id);
  let offset = 0, total = 0, query = null, searchAbort = null, suggestAbort = null;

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
}
