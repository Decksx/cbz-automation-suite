# Parsed-mode parent transport — 2026-12-17 UTC

collect_parsed invokes the fixed fresh watcher helper in a private native job
with the sealed interpreter/environment/cwd/source hash and snapshotted bounded
argv. The common capped byte collector owns the helper, descendant job, pipe
reader and handles through exit/EOF/cleanup. Valid bytes cannot override a
nonzero exit, cancellation, timeout or unsettled cleanup.

Only one UTF-8 exact-key typed object is accepted; duplicate keys, trailing
documents, empty output, malformed/deeply nested JSON, invalid values and
overflow refuse with fixed diagnostics. Deadline/cancellation is rechecked
after decoding. The old defaults client and helper payload remain unchanged.

Tests cover fake/native success and failure, exact wire/input/command guards,
source dependencies and argv snapshot, output cap, final deadline, cleanup stall
retaining the shared observer slot, exit0-empty and timeout with a descendant.
Native cases use temporary watcher/roots and prove root process gone/job absent.
Pure protocol cases are platform-independent; native cases have explicit skips.
Focused counts and process-local controls are in the PR handoff. No production
files, watcher main, detached launch, deployment or full local suite.

This is transport only. Duplicate models such as mosaic,mosaic intentionally
survive typed namespace validation, matching argparse; schema canonicalisation
must reject them when reconstructing the sealed command. Next: worker-integrated
schema/omission/effective-path checks and exact argv re-emission, then HTTP/
factories/ownership. No route/SUPPORTED_TOOLS/Start activation or absence proof.
The original five-second shared-slot budget and retained cleanup ownership stay.
