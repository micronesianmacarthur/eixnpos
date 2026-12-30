# ADR 0026 — MySQL runs as its own container on the shop host

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md) "Deployment profile", [`0014-single-origin-deployment.md`](0014-single-origin-deployment.md), [`0009-backup-runs-are-recorded.md`](0009-backup-runs-are-recorded.md)

## Context

[`../base.md`](../base.md) said, when this was decided, that the v1 install is "one Docker container serving the SPA, the API and the admin from one origin", and that "the database is MySQL inside the same host". [`0014`](0014-single-origin-deployment.md) fixed the origin question — one web server, Django serving everything — and deliberately rejected a sidecar nginx.

The database was never placed. Three shapes were live: a second container on the same host, both processes inside the one app container, or MySQL installed on the host with apt.

## Decision

1. **Two containers on the shop host, started as one unit** by a single compose file: `app` (Django, the built SPA, the admin) and `db` (MySQL).
2. **The database's data lives in a named volume mapped to a host path outside the app image.** The app image holds no data and can be replaced without touching it. **Uploaded media lives in its own host bind mount too** — `./data/media` → `/app/media` — carrying the business logo now and any product photos later, so a rebuilt or replaced container never loses media.
3. **The app reaches MySQL over the compose network by service name**, and MySQL publishes **no host port**: it is not reachable from the LAN, only from `app`.
4. **Backups run `mysqldump` from a container that has the client** — inside `app` — into the export directory, as [`0009`](0009-backup-runs-are-recorded.md) and the close spec already require.
5. **No second web server.** nginx and friends stay rejected ([`0014`](0014-single-origin-deployment.md)); compose is a process supervisor, not an architecture layer.

## Consequences

- **Upgrading the app never threatens the data.** A new `app` image, `migrate`, restart; the volume is untouched, and a bad release is rolled back by starting the previous image.
- **A restore has one obvious shape** — the dump is loaded into `db`, not through the app — and the restore runbook can state it as a command rather than a paragraph.
- "One container" in [`../base.md`](../base.md) and [`0014`](0014-single-origin-deployment.md) is now read as **one web container**; the database is a second service on the same host, not a second web tier.
- Two services to start, stop and monitor instead of one; a host reboot must bring both back, which is the compose restart policy's job, not an operator's memory.
- The host paths behind the volumes are the things the owner copies off the machine. They are also the only state worth protecting: losing the database loses every sale, and losing the media volume loses the business logo and any product photos.
