# ADR 0028 — One `.env` on the host holds every secret; the image holds none

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`0026-mysql-is-its-own-container.md`](0026-mysql-is-its-own-container.md), [`0027-plain-http-on-shop-lan.md`](0027-plain-http-on-shop-lan.md), [`../prd/users.md`](../prd/users.md) §6.1

## Context

The install needs four values to start: the MySQL password, Django's `SECRET_KEY`, `DEBUG`, and the host name(s) the app answers on. [`../prd/users.md`](../prd/users.md) §6.1 already forbids an admin password from an environment variable or an image layer; the same reasoning applies to the database, whose credentials would leak more quietly.

Three shapes were live: a `.env` beside the compose file, Docker secrets with Swarm, or defaults compiled into the image with environment overrides.

## Decision

1. **One `.env` file beside the compose file** on the shop host, readable by the shop's login account and nothing else — mode `600` on Linux or macOS, that account's own file permissions on Windows — gitignored, never copied into an image, never included in a database dump.
2. It carries **`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS`**. Nothing else needs to be secret.
3. **The image contains no default for any of them.** With `DJANGO_SECRET_KEY` or `DB_PASSWORD` missing the app **refuses to start**; a default that works is a default that ships.
4. **The owner keeps a sealed copy off the host** — a password manager entry or a printed sheet in the shop — because the `.env` is not in the dump and cannot be recovered from the data.
5. **Losing a value has a known price, documented rather than feared**: a new `SECRET_KEY` signs every user out and needs no data change; a new database password is reset inside the `db` container, written into `.env`, and the app restarted.

## Consequences

- **A restore onto new hardware takes two steps, not one**: recreate `.env`, then load the dump. The restore runbook leads with that, because loading a dump into an app with no `SECRET_KEY` looks like a broken backup.
- Rotation is a **documented procedure** rather than an incident: change the value, restart, verify.
- The secrets are one file to leak, which is why the file is readable only by the shop's account, out of git, out of the image and out of the dump; that is a smaller attack surface than a value in four places.
- Swarm secrets remain the right answer if this ever runs on more than one machine. Reaching for them here would add a mode the owner never configures, and half-configured secrets fall back to whatever the image default is — which is none, so the app would not start, and that is the correct failure.
