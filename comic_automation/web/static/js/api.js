// Fetch wrapper for the console API (design §10, §11). It sends the session's
// browser key on every request and the CSRF token on every state-changing one,
// and turns error bodies of the form {error, message, details} into thrown
// ApiError objects.
let csrfToken = null;

// The browser key arrives once, in the sign-in redirect's fragment (#k=...).
// Fragments never reach a server or its log. Move it to this tab's
// sessionStorage and take it out of the address bar and history entry.
const KEY_SLOT = "cbz-console-key";
const fromFragment = new URLSearchParams(location.hash.slice(1)).get("k");
if (fromFragment) {
  sessionStorage.setItem(KEY_SLOT, fromFragment);
  history.replaceState(null, "", location.pathname + location.search);
}
const browserKey = sessionStorage.getItem(KEY_SLOT);

export class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message || code || `HTTP ${status}`);
    this.status = status;
    this.code = code;
    this.details = details || {};
  }
}

export async function api(method, path, body, { signal } = {}) {
  const headers = { Accept: "application/json" };
  if (browserKey) headers["X-Session-Key"] = browserKey;
  const init = { method, headers, credentials: "same-origin", signal };
  if (method !== "GET" && method !== "HEAD") {
    headers["Content-Type"] = "application/json";
    if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
    init.body = JSON.stringify(body ?? {});
  }
  const response = await fetch(path, init);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, data.error, data.message, data.details);
  return data;
}

// Fetch SSE with the same two-part session as JSON. EventSource cannot supply
// X-Session-Key or inspect the JSON expiry/refusal response, so it is unsuitable
// here. The caller owns cancellation and passes the body to readEventStream.
export async function openLogStream(jobId, { cursor = "0", signal } = {}) {
  if (typeof cursor !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(cursor)
      || BigInt(cursor) > 9223372036854775807n) throw new Error("Invalid log cursor.");
  const headers = { Accept: "text/event-stream", "Last-Event-ID": cursor };
  if (browserKey) headers["X-Session-Key"] = browserKey;
  const response = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/stream`, {
    method: "GET", headers, credentials: "same-origin", signal,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new ApiError(response.status, data.error, data.message, data.details);
  }
  if (response.headers.get("Content-Type")?.split(";", 1)[0].trim().toLowerCase() !== "text/event-stream"
      || !response.body) {
    await response.body?.cancel().catch(() => {});
    throw new ApiError(502, "INVALID_LOG_STREAM", "The server did not return a log stream.");
  }
  return response.body;
}

// Loads the session (operator, CSRF token, server version). Call once at start.
export async function loadSession() {
  const session = await api("GET", "/api/session");
  csrfToken = session.csrf_token;
  return session;
}
