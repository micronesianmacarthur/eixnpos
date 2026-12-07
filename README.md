# eixnPOS

A web point-of-sale for a single micro-retail shop: the browser-based till, plus the back office a shop needs to run day to day — stock, suppliers, customers, staff, and end-of-day reconciliation.

It replaces the shop's previous Django till. Nothing is carried over from it: the new install starts with a clean ledger and stock enters through Opening Stock ([ADR 0015](docs/adr/0015-fresh-ledger.md)).

## Status

**Specification stage.** The document set is written — `base.md`, ten feature PRDs, eleven implementation specs (the ten features plus the shared kernel), thirty-one ADRs, a glossary and a daily log — and no application code exists yet. `src/` holds a placeholder module; there is no `manage.py` and no SPA. Nothing here runs.

The distribution, the Python package and the Django project are all `eixnpos`, and the repository name matches.

## Stack

| Layer | Choice |
| --- | --- |
| Frontend | TypeScript, React 19 + MUI 9, Vite |
| Backend | Python ≥ 3.14, `uv`, Django, Django REST Framework |
| Database | MySQL |
| Deployment | One Docker container; Django serves the built SPA and the API from one origin |

One shop, one currency (USD), Pacific/Pohnpei, no sales tax on this install. The till must work with the internet down, so nothing loads from another origin at runtime.

## Planned layout

```
manage.py                 Django entry point
src/eixnpos/              project package: settings/, urls.py, wsgi.py, asgi.py
src/eixnpos/apps/         one Django app per feature
src/eixnpos/core/         shared kernel: money, sequences, events, audit base, auth helper
web/                      React 19 + MUI 9 SPA, built into static/ at image build
docs/                     PRDs, specs, ADRs, glossary
```

## Documentation

- [`docs/base.md`](docs/base.md) — the index: scope, stack, conventions, feature list.
- [`docs/prd/`](docs/prd/) — one product requirements document per feature area.
- [`docs/spec/`](docs/spec/) — implementation specs, one per PRD; conventions in [`docs/spec/README.md`](docs/spec/README.md).
- [`docs/adr/`](docs/adr/) — decisions with lasting architectural weight.
- [`docs/ops/`](docs/ops/) — deployment, restore and cutover runbooks.
- [`docs/glossary.md`](docs/glossary.md) — the shared vocabulary.
- [`docs/daily/`](docs/daily/) — working log.

## Develop

Requires Python ≥ 3.14 and [uv](https://docs.astral.sh/uv/):

```sh
uv sync
cp .env.example .env    # then edit the two values marked change-me
uv run python manage.py migrate
uv run python manage.py runserver
```

Local development needs MySQL 8.4; the connection values and the Django secret live in a gitignored `.env`. The SPA (`web/`) does not exist yet.

Working agreements for agents and humans — separation of concerns, root hygiene, and how a completed task merges into `main` — are in [`AGENTS.md`](AGENTS.md).

## Not in v1

Receipt printer, cash drawer, barcode scanner, purchase orders, supplier accounts payable, and multi-shop or multi-till operation.