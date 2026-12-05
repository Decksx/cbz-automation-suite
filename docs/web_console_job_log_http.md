# Job log HTTP transport (D3b)

This composes the shared-reader backend and the existing M2 request gates.
It adds no submission route, stop policy, browser log view or live deployment.
The D4 fetch/parser/rendering and server-restart acceptance gates remain.

## Protected routes

| Route | Input | Response |
| --- | --- | --- |
| GET `/api/jobs/{id}/stream` | Canonical job ULID; optional `Last-Event-ID` source-byte cursor, default `0`; no query fields | SSE `log`, `gap`, `state`, `progress`, `log_status`, errors and heartbeat comments |
| GET/HEAD `/api/jobs/{id}/log` | Unique `cursor` and `limit` query fields; canonical decimal cursor; limit 1–1000, default 1000 | JSON `cursor`, `next_cursor`, ordered `records`, `state`, durable `progress`, `proven_offset`, `eof`, `log_status` |

Both routes pass the existing Host and cookie plus X-Session-Key checks.
Stream authentication and capacity complete before headers. A HEAD stream
validates the job but never opens a subscription or starts a reader. Invalid
IDs/cursors/queries are 400, missing jobs 404, stream capacity 429 and unavailable
evidence 503. Public errors omit private exception paths and command data.

Only log/gap source-byte ends carry SSE IDs; state/progress/heartbeats do not.
Polling reuses the same validated wire projection, capped at 512 KiB after JSON
encoding. It reads the last durable advisory progress snapshot without parsing
or committing new observations. Thus polling progress may lag source bytes;
only the shared producer advances it. Observation generation and lifecycle
version changes during a polling read refuse the page for retry.

Polling may synthesize a zero-cursor state only for rows that prove no runner
ever existed. Claimed jobs without a writer report unavailable until evidence
exists. A polled index that later vanishes stays unavailable even when the
durable observation generation is still zero. SSE retains its richer
generation-fenced no-writer behavior from the shared-reader contract.

## Ownership and resource bounds

The supervisor initializes the one manager before publishing readiness and
retains it through shutdown. HTTP binds a subscription's nonce from the pinned
row **inside** its existing reserved-open slot, preserving the two fixed read
scopes and the refusal-before-I/O capacity rule. Existing exact-nonce callers
retain their original interface. The shared backend's one reader per job,
eight global slots, bounded queues/frames and poll cadence remain unchanged.

WSGI owns the returned closeable response, including before first iteration.
Exhaustion, header errors, iteration errors, disconnect and shutdown close it.
Streaming responses keep the common security headers and no-store, and omit
Content-Length. Ordinary bounded JSON responses retain Content-Length.

There are at most 16 HTTP request workers, leaving eight workers beyond the
eight possible streams for JSON/login. Excess connections receive a best-effort
503 or a closed connection (Windows can reset unread requests). No extra worker
is created for them. Socket reads/writes retain the existing 30-second timeout.
An unproved request-thread start retains its slot until its worker finalizer
or process exit; startup errors cannot prematurely recycle a live reservation.
Idle disconnects are detected on the next write, normally the 15-second
heartbeat. Request writers never hold admission, SQLite or source handles.

If a shared source operation is unsettled, supervisor close returns false and
server close waits for it before the caller can release the state-home guard.
It never kills a tool, cancels source I/O or releases unproved ownership.

## Browser session lifetime

`security.SESSION_TTL_SECONDS` names an eight-hour **absolute** lifetime from
creation, measured with monotonic time. Requests do not renew it. Both new JSON
requests and already-open streams enforce it; buffered stream frames are
discarded at expiry. An already-open stream emits one final ID-free error frame
with code `SESSION_EXPIRED`, then closes. Expired authentication returns 401 `SESSION_EXPIRED` with
the instruction to relaunch the console and use normal bootstrap sign-in.
Expiry changes browser access only: job state, events, stop intent and producers
remain untouched. A fresh server cannot validate an earlier server's session.

This closes the M3d contract's previously unwired session-expiry boundary.
Claude agreed the eight-hour direction in hive #7305; it is an operator-visible
policy proposed with this PR, not a live deployment or an operator restart.

Expired credentials remain in memory for this server run so an old tab receives
the specific expiry response and redaction still covers every issued secret.
They are created only by launcher/bootstrap sign-in and disappear on restart.
