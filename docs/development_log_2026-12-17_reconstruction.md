# Worker-integrated watcher reconstruction — 2026-12-17 UTC

LaunchRegistry.reconstruct_watcher snapshots the immutable command and requires
watcher/service/writing classification plus a v2 seal. In the common bounded
worker it checks fresh schema/source/interpreter hashes against that seal before
executing parser code; executable/cwd/environment must also match. Only the
sealed argv is parsed, in one fresh contained helper under trusted dependencies.

The namespace passes supplied_from_parsed so inactive/default optional paths
stay omitted. Schema validation rejects duplicate models. Effective active paths
are checked under their own roles using the same fresh namespace for omitted
defaults, avoiding a second helper import. Canonical emission must exactly equal
saved argv, so alternate numeric spellings, repeated flags and CLI-only options
refuse. Finally the composed v2 spec is compared to the complete saved seal and
all files are rehashed, BEFORE the last physical root recheck.

This trusted method returns a spec, never absence authority. Generic reconstruct,
SUPPORTED_TOOLS, public routes, runner factories/admission/ownership and Start
remain unchanged. HTTP and ownership integration follow. JSON never selects a
callback/source/executable. Point-in-time source/root/transitive-import limits
remain; no admission exclusion is acquired inside the observation worker.

Validation: 78 passed/19.66s across reconstruction, construction, serialization,
bounded composition and maintenance launch registry. Twenty new Windows-marked
cases run actual contained parsers over temporary sources/roots; parent watcher
imports and extra defaults helpers are tripwired. Covers duplicate models,
omission, canonical argv, source/schema/interpreter drift, launch dependencies,
cross-role path, full root binding, classification and command snapshot.
Process-local guard controls and counts are recorded in the PR handoff. No
repository runtime bytes are edited for controls. No protected data, real
watcher main, detached launch, deployment or full local suite.
