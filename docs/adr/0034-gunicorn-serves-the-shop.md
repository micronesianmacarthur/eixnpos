# ADR 0034 — The shop image serves with gunicorn, three sync workers

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Product owner, Engineering
- **Related:** [`../ops/deployment.md`](../ops/deployment.md) §5, [`0014-single-origin-deployment.md`](0014-single-origin-deployment.md), [`0026-mysql-is-its-own-container.md`](0026-mysql-is-its-own-container.md)

## Context

[`../ops/deployment.md`](../ops/deployment.md) described an `app` image that serves the API, the built SPA and the admin from one origin, but never named the process doing the serving. `runserver` is a development server and says so on every start; `pyproject.toml` carried neither `gunicorn` nor `uvicorn`. The shop is one instance with no async views, and a websocket-free, long-poll-free application behind WhiteNoise.

## Decision

1. **gunicorn serves the app**, added as a runtime dependency pinned by `uv.lock`.
2. **Three sync workers**, one per core of the shop host with one spare — enough for a till plus a manager's browser, and small enough that a stuck worker is visible rather than absorbed.
3. **WhiteNoise keeps serving static files** ([`0014`](0014-single-origin-deployment.md) — no second web server), so gunicorn never handles a file it can serve itself.
4. **No `--preload`.** The import cost is trivial next to a restart that silently reuses a stale module.
5. **The workers are reaped on timeout**: a hung request is killed rather than holding a worker through the trading day.
6. **The start path does not migrate.** It runs `collectstatic` and `exec`s gunicorn; migrations are an explicit step of a first start, a deploy and an upgrade ([`0029`](0029-upgrades-are-manual-dump-first.md) §3, [`../ops/deployment.md`](../ops/deployment.md) §7). A restart must never change the schema, and an upgrade's `up -d` must not apply a migration before the dump that guards it. *Amended 2026-12-17: the first entrypoint ran `migrate` then `collectstatic` then gunicorn, which contradicted §7 and the upgrade order; the migrate step was removed.*

## Consequences

- The image has one more runtime dependency, and `uv.lock` is the pin — the same guarantee as everything else in it.
- The design assumes the shop's concurrency stays at "a few browsers". A second shop would mean a real load balancer and a re-think; the single-origin decision would be the place to start.
- `runserver` remains what the developer runs; this ADR is about the image only.
