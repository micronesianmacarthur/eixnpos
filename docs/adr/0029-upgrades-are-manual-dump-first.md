# ADR 0029 — Upgrades are manual, dump-first, and roll back by restoring

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`0026-mysql-is-its-own-container.md`](0026-mysql-is-its-own-container.md), [`0009-backup-runs-are-recorded.md`](0009-backup-runs-are-recorded.md), [`../base.md`](../base.md) "Deployment profile"

## Context

The install is one shop host, two containers, one database. A release is a new `app` image. Three shapes were live: a manual upgrade at closing time with a documented procedure, an automatic image update, or "whenever the developer is available", which is what the doc set implied by saying nothing.

Automatic updates fail the only constraint that matters here: nobody can schedule an outage around trading hours, and a bad build would arrive mid-morning. An undocumented developer-dependent upgrade is not a procedure.

The other fact is **migrations are forward-only**. After a release has run `migrate`, the schema is ahead of the old code, so "start the previous image" is not a rollback by itself.

## Decision

1. **Upgrades are manual and happen at closing time**, with a written procedure, and never automatically.
2. **The first step is a dump**, taken through the app's own backup (or `mysqldump` in the `db` container) and confirmed to exist. A release without a pre-upgrade dump is not performed.
3. The sequence is: **dump → pull the new tag → `up -d` → `migrate` → smoke test**. The smoke test is a sign-in, a test sale with a void, and the close screen opening.
4. **The compose file pins an image tag**, so the previous build is startable without pulling anything.
5. **Rollback after a migration means restoring the pre-upgrade dump and starting the previous tag.** The failure is stated plainly: without the dump, a code rollback leaves the schema ahead of the code and the shop broken in a way only another migration repairs.
6. **No release is performed during trading hours**, including urgent fixes; a security fix is still a dump, a release and a smoke test at the end of the day.

## Consequences

- Every upgrade has **one irreversible step** — `migrate` — and one guard in front of it. That is the whole point of putting the dump first rather than trusting a down-migration to exist.
- The owner can perform an upgrade alone, from the document, without a developer on the phone.
- Downtime is bounded by the procedure, not by discovery: a few minutes at closing, plus the dump.
- A release cannot be half-applied by a well-meaning auto-updater, because there is none, and the deployment document says so rather than leaving the absence implicit.
- The cost is that security fixes wait for closing time. The shop accepts that in exchange for never meeting a new build at 9 a.m.
