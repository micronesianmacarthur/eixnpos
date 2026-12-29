# eixnPOS

Installing the shop's till: [INSTALL.md](INSTALL.md).

A web point-of-sale for a single micro-retail shop: the browser-based till, plus the back office a shop needs to run day to day — stock, suppliers, customers, staff, and end-of-day reconciliation.

It replaces the shop's previous Django till. Nothing is carried over from it: the new install starts with a clean ledger and stock enters through Opening Stock ([ADR 0015](docs/adr/0015-fresh-ledger.md)).

## Status

**Foundation stage.** The document set is written — `base.md`, ten feature PRDs, twelve implementation specs (ten features, the shared kernel and the SPA shell), thirty-one ADRs, a glossary and a daily log. The Django project is scaffolded (`manage.py`, split settings, `/healthz`, the error envelope) and runs against MySQL 8.4; no feature app exists yet and the SPA (`web/`) is not started.

The distribution, the Python package and the Django project are all `eixnpos`, and the repository name matches.

## Stack

| Layer | Choice |
| --- | --- |
| Frontend | TypeScript, React 19 + MUI 9, Vite |
| Backend | Python ≥ 3.14, `uv`, Django, Django REST Framework |
| Database | MySQL |
| Deployment | One web container plus a MySQL container on the shop host; Django serves the built SPA and the API from one origin ([ADR 0026](docs/adr/0026-mysql-is-its-own-container.md)) |

One shop, one currency (USD), Pacific/Pohnpei, no sales tax on this install. The till must work with the internet down, so nothing loads from another origin at runtime.

## Layout

```
manage.py                 Django entry point (present)
src/eixnpos/              settings/, urls.py, wsgi.py, asgi.py (present)
src/eixnpos/apps/         one Django app per feature — empty, the first app is users
src/eixnpos/core/         shared kernel: money, sequences, events, audit, auth (package exists, helpers pending)
web/                      React 19 + MUI 9 SPA (Vite), built into staticfiles at image build
docs/                     PRDs, specs, ADRs, glossary
```

## Documentation

- [`docs/base.md`](docs/base.md) — the index: scope, stack, conventions, feature list.
- [`docs/prd/`](docs/prd/) — one product requirements document per feature area.
- [`docs/spec/`](docs/spec/) — implementation specs, one per feature PRD plus the shared kernel and the SPA shell; conventions in [`docs/spec/README.md`](docs/spec/README.md).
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

Local development needs MySQL 8.4; the connection values and the Django secret live in a gitignored `.env`.

### Backups on a dev machine

A host that runs the app straight from the repository has no MySQL client on `PATH` and no `/export` directory, so a backup there fails — and the `FAILED` run says which setting was wrong. `scripts/dev.sh` wires it: the wrappers in `scripts/` run the pinned image's own client ([ADR 0026](docs/adr/0026-mysql-is-its-own-container.md) §4), the same binary the deployed image carries, and backups use an existing `BACKUP_EXPORT_DIR` (from your shell or `.env`) or default to the gitignored `./export`. Starting Django without `dev.sh` means setting the three yourself, in `.env` or the environment:

```sh
export MYSQLDUMP_BIN="$PWD/scripts/mysqldump-dev.sh"
export MYSQL_RESTORE_BIN="$PWD/scripts/mysql-dev.sh"
export BACKUP_EXPORT_DIR="$PWD/export"
mkdir -p "$BACKUP_EXPORT_DIR"
```

`uv run python manage.py backup_database` then writes a dump there and the run ends `SUCCEEDED`. [`.env.example`](.env.example) carries the same block, commented out.

### The SPA

Requires Node ≥ 22. Django serves the built SPA on the same origin (ADR 0014), so a client route is
reachable the way the shop reaches it:

```sh
cd web
npm ci
npm run build            # tsc, vite build, then the external-URL guard on dist/
cd ..
uv run python manage.py collectstatic --noinput
uv run python manage.py runserver
```

For screen work, run Vite's dev server instead — it proxies `/api`, `/admin`, `/static`, `/media` and
`/healthz` to Django on port 8000, so cookies, CSRF and the API behave as they do in the image:

```sh
cd web && npm run dev     # http://127.0.0.1:5173
```

`npm test` runs the Vitest suite (jsdom), and `npm run check:external` re-runs the build guard on an
existing `dist/`.

Working agreements for agents and humans — separation of concerns, root hygiene, and how a completed task merges into `main` — are in [`AGENTS.md`](AGENTS.md).

## Not in v1

Receipt printer, cash drawer, barcode scanner, purchase orders, supplier accounts payable, and multi-shop or multi-till operation.