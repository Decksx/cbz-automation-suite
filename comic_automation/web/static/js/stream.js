// Console SSE dialect: bounded incremental decoding, without DOM or storage.
// Only complete log/gap frames carry source-byte IDs. The caller persists an
// ID after its synchronous render callback succeeds, never on partial input.
export const MAX_FRAME_BYTES = 512 * 1024;
const MAX_FIELDS = 8;
const EVENTS = new Set(["log", "gap", "state", "progress", "log_status", "error"]);
const MAX_CURSOR = 9223372036854775807n;
const encoder = new TextEncoder();

function cursor(value) {
  if (typeof value !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(value) || BigInt(value) > MAX_CURSOR) {
    throw new Error("Invalid log cursor.");
  }
  return BigInt(value);
}

export class SSEDecoder {
  constructor(onFrame) {
    this.onFrame = onFrame;
    this.decoder = new TextDecoder("utf-8", { fatal: true });
    this.buffer = "";
    this.lines = [];
    this.bytes = 0;
  }

  push(bytes) {
    // Network chunks may contain many frames. Decode bounded slices so one
    // large read does not become an unbounded retained text buffer.
    for (let start = 0; start < bytes.length; start += 65536) {
      this.text(this.decoder.decode(bytes.subarray(start, start + 65536), { stream: true }));
    }
  }

  text(part) {
    this.buffer += part;
    let start = 0;
    for (let end = this.buffer.indexOf("\n"); end >= 0; end = this.buffer.indexOf("\n", start)) {
      const raw = this.buffer.slice(start, end);
      start = end + 1;
      this.bytes += encoder.encode(raw).length + 1;
      if (this.bytes > MAX_FRAME_BYTES) throw new Error("Log frame exceeds its byte limit.");
      const line = raw.endsWith("\r") ? raw.slice(0, -1) : raw;
      if (line === "") {
        this.frame();
      } else if (!line.startsWith(":")) {
        this.lines.push(line);
        if (this.lines.length > MAX_FIELDS) throw new Error("Too many log frame fields.");
      }
    }
    this.buffer = this.buffer.slice(start);
    if (this.buffer.length + this.bytes > MAX_FRAME_BYTES) throw new Error("Log frame exceeds its limit.");
  }

  frame() {
    const lines = this.lines;
    this.lines = [];
    this.bytes = 0;
    if (lines.length === 0) return; // Heartbeat comments never become data or cursor IDs.
    let event = null;
    let id = null;
    const data = [];
    for (const line of lines) {
      const split = line.indexOf(":");
      const field = split < 0 ? line : line.slice(0, split);
      let value = split < 0 ? "" : line.slice(split + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "data") data.push(value);
      else if (field === "event" && event === null) event = value;
      else if (field === "id" && id === null) id = value;
      else throw new Error("Unexpected or duplicate log frame field.");
    }
    if (!EVENTS.has(event) || data.length === 0) throw new Error("Incomplete log frame.");
    const value = JSON.parse(data.join("\n"));
    if (value === null || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid log data.");
    if (event === "log" || event === "gap") {
      const end = cursor(id);
      if (value.to !== id || cursor(value.from) >= end || value.type !== (event === "log" ? "line" : "gap")) {
        throw new Error("Log frame identity disagrees with its source range.");
      }
    } else if (id !== null) {
      throw new Error("Metadata cannot advance the log cursor.");
    }
    this.onFrame({ event, id, data: value });
  }

  finish() {
    this.text(this.decoder.decode());
    if (this.buffer || this.lines.length || this.bytes) throw new Error("Truncated log frame.");
  }
}

export async function readEventStream(body, onFrame, { signal, onBatch = () => {} } = {}) {
  const reader = body.getReader();
  const decoder = new SSEDecoder(onFrame);
  const abort = () => { reader.cancel().catch(() => {}); };
  signal?.addEventListener("abort", abort, { once: true });
  try {
    if (signal?.aborted) return;
    while (!signal?.aborted) {
      const { value, done } = await reader.read();
      if (signal?.aborted) return;
      if (done) {
        decoder.finish();
        return;
      }
      decoder.push(value);
      // DOM work and cursor commitment are bounded to a network batch, rather
      // than rebuilding the entire retained tail for every individual line.
      onBatch();
    }
  } finally {
    signal?.removeEventListener("abort", abort);
    try { await reader.cancel(); } catch (_) { /* Preserve the original read/render failure. */ }
    reader.releaseLock();
  }
}
