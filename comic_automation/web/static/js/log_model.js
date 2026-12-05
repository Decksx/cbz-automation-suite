// Bounded display state. Source offsets stay decimal strings; metadata never
// advances them. Rendering/storage commit happens separately in the view.
export const MAX_TAIL_CHARS = 160000;
export const MAX_TAIL_PARTS = 2000;

export function offset(value) {
  if (typeof value !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(value)
      || BigInt(value) > 9223372036854775807n) throw new Error("Invalid source offset.");
  return BigInt(value);
}

export class LogModel {
  constructor(job, saved = null) {
    this.jobId = job.job_id;
    this.nonce = job.nonce;
    this.cursor = "0";
    this.parts = [];
    this.head = 0;
    this.length = 0;
    this.trimmed = false;
    this.stateVersion = -1n;
    this.generation = -1n;
    if (saved && saved.jobId === this.jobId && saved.nonce === this.nonce
        && typeof saved.text === "string" && saved.text.length <= MAX_TAIL_CHARS
        && typeof saved.trimmed === "boolean") {
      try {
        offset(saved.cursor);
        this.cursor = saved.cursor;
        this.append(saved.text);
        this.trimmed = saved.trimmed;
      } catch { /* A malformed tab cache is not resume authority. */ }
    }
  }

  append(text) {
    if (!text) return;
    this.parts.push(text);
    this.length += text.length;
    while (this.length > MAX_TAIL_CHARS || this.parts.length - this.head > MAX_TAIL_PARTS) {
      this.trimmed = true;
      const first = this.parts[this.head];
      const remove = this.parts.length - this.head > MAX_TAIL_PARTS ? first.length
        : Math.min(first.length, this.length - MAX_TAIL_CHARS);
      this.length -= remove;
      if (remove === first.length) this.head++;
      else {
        this.parts[this.head] = first.slice(remove);
        const code = this.parts[this.head].charCodeAt(0);
        if (code >= 0xDC00 && code <= 0xDFFF) {
          this.parts[this.head] = this.parts[this.head].slice(1);
          this.length--;
        }
      }
    }
    // Avoid retaining an unbounded array of discarded references.
    if (this.head > 256) {
      this.parts = this.parts.slice(this.head);
      this.head = 0;
    }
  }

  get text() { return this.parts.slice(this.head).join(""); }

  record(data) {
    const from = offset(data.from), to = offset(data.to), current = offset(this.cursor);
    if (to <= from) throw new Error("Invalid log range.");
    if (to <= current) return false; // Reconnect replay is already displayed.
    if (from !== current) throw new Error("Log source range is not contiguous.");
    if (data.type === "line" && typeof data.text === "string" && data.text.length <= 65536) {
      this.append(data.text);
    } else if (data.type === "gap" && ["retention", "dropped", "drain_timeout"].includes(data.reason)) {
      this.append(`\n[Log bytes ${data.from}–${data.to} unavailable: ${data.reason}]\n`);
    } else throw new Error("Invalid log record.");
    this.cursor = data.to;
    return true;
  }

  acceptState(data) {
    const value = typeof data.state_version === "number" && Number.isSafeInteger(data.state_version)
      ? String(data.state_version) : data.state_version;
    const version = offset(value);
    if (data.job_id !== this.jobId || data.nonce !== this.nonce) throw new Error("Job identity changed.");
    if (version <= this.stateVersion) return false;
    this.stateVersion = version;
    return true;
  }

  acceptProgress(data) {
    const generation = offset(data.generation);
    if (generation <= this.generation) return false;
    this.generation = generation;
    return true;
  }

  snapshot() {
    return {jobId:this.jobId, nonce:this.nonce, cursor:this.cursor, text:this.text, trimmed:this.trimmed};
  }
}
