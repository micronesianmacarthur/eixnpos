# AGENTS.md

How to work in this repository. The document set in `docs/` is the source of truth for behaviour; this file is the working agreement for agents and humans changing the code. If the two disagree, the docs win and this file gets fixed.

## 1. Read before you write

- Start at [`docs/base.md`](docs/base.md) — scope, stack, conventions, feature list.
- The feature you are working on has a PRD in `docs/prd/` and a spec in `docs/spec/`. Read both. Specs state mechanism; PRDs state behaviour; a spec that contradicts its PRD is a PRD change first.
- [`docs/spec/README.md`](docs/spec/README.md) holds the conventions every spec inherits: layout, app-to-table ownership, the coupling budget, money and time types, auth, errors, pagination, idempotency, audit, testing, build order.
- Decisions with lasting weight are in `docs/adr/`; vocabulary is in [`docs/glossary.md`](docs/glossary.md). Use the glossary's words in code, commits and comments.
- The build order in `docs/spec/README.md` §9 is not advisory: `users` first, because `AUTH_USER_MODEL` is a now-or-never decision.
- Operating the install — deploying, restoring, cutover, upgrading — follows [`docs/ops/`](docs/ops/): deployment, restore, cutover. Improvising a restore or an upgrade is how a shop loses a day.

**Docs change with the code, in the same commit.** A behaviour change without a PRD line, a mechanism change without a spec line, or a new cross-app call without a coupling-budget row is an incomplete change.

## 2. Separation of concerns

- **One Django app per feature** under `src/eixnpos/apps/`. An app owns its models, migrations, services and API surface.
- **No app imports another app's models.** Calls go through that app's `services` module; cross-app foreign keys are allowed because a reference is data.
- **No cross-app SQL.** A feature never joins another app's tables, and aggregates belong to whoever owns the data (`sales.services.reporting`, not a `SELECT` from `dashboard`).
- **Business logic lives in services**, not in views, serializers or templates: no request object, no HTTP status inside the service, testable without a browser.
- **The shared kernel** (`src/eixnpos/core/`) holds money rounding, number sequences, events, the audit base and `require_role`. Apps do not grow their own copies.
- **The frontend talks REST only** — no Django templates for app screens, no shared internal state, no business rules re-implemented in React.
- **Cross-app edges are declared.** The coupling table in `docs/spec/README.md` §2.1 is the complete graph; adding an edge updates that table in the same change, and a two-way edge needs a named lock order.
- Money is `Decimal`/`DECIMAL(12,2)`, quantities `DECIMAL(10,3)`, rounding half-up at money boundaries, never a float. Timestamps are stored UTC and bucketed server-side in the shop timezone. Both rules are in the conventions file; do not re-derive them per feature.
- **The SPA follows [`docs/spec/frontend.md`](docs/spec/frontend.md)**: one API client, TanStack Query for server state, big.js for money strings, the error table in its §4, and no business maths in the browser.

## 3. The root stays clean

The repository root holds only these entries, plus whatever a scaffold tool generates once and a human approves:

```
AGENTS.md  README.md  LICENSE  .gitignore  .python-version
pyproject.toml  uv.lock
manage.py            # when the Django project is scaffolded
src/                 # Python package and Django apps
web/                 # React SPA
docs/                # PRDs, specs, ADRs, glossary, daily log
```

Everything else has a home, and none of them is the root:

| What | Where |
| --- | --- |
| Tooling and one-off scripts | `scripts/` (a single file there, not littered in the root) |
| Notes, plans, reviews, findings | `docs/` — a spec or an ADR, not a new file at the top |
| Scratch files, dumps, exports, test output | the OS temp directory or `.tmp/` (gitignored); never committed |
| Migrations | `src/eixnpos/apps/<app>/migrations/` |
| Build output, wheel, `dist/`, `.venv/`, `node_modules/` | nowhere — they are gitignored and stay that way |

Do not add a second README, a `notes.md`, a `fix.sql`, a debug script, a screenshot, a log file or a transcript to the root. If you need it more than once, it belongs in `docs/` or `scripts/`; if you need it once, it belongs in temp.

## 4. Build, test, migrate

Requires Python ≥ 3.14 and `uv`; MySQL is the database. The SPA is React 19 + MUI 9 built by Vite, served by Django from one origin. Until the project is scaffolded there is no `manage.py`; the migration rules below bind from that first scaffold onward.

```sh
uv sync                       # dependencies
uv run ruff check . && uv run ruff format .    # lint and format (the only style gate)
uv run pytest                 # the suite (pytest-django + factory_boy)
uv run python manage.py makemigrations <app>   # one app at a time, never all at once
uv run python manage.py migrate                # apply
```

Local development needs MySQL 8.4; the connection and the Django secret live in a gitignored `.env` in the repo root, which `settings/base.py` loads when present. On the shop host the same variables come from compose ([`docs/ops/deployment.md`](docs/ops/deployment.md) §3).

- **Every migration must run on an empty database** before the next app's work begins (`docs/spec/README.md` §9).
- **Commit the migration with the change that needs it**, on the same branch. A model change without its migration is not a finished task.
- **Migrations on `main` are forward-only.** Never edit, squash or delete one that has been merged; correct it with a new migration, in the same app.
- Seed and test data are code (`seed_dev`), not fixtures pasted by hand, and no seed may contain the project name.
- A spec's test table is the requirement. A criterion with no test is a missing test, not a satisfied one.

## 5. Git, kanban and merging

- Work comes from the kanban board `eixnpos-dev` (default workdir this repository). **One card per app** in the build order, split into sub-cards only when a card will not fit in a day.
- **Every card carries the pointer block from [`docs/ops/cards.md`](docs/ops/cards.md)** — `app:`, `prd:`, `spec:`, `read-first:` naming sections — and the board must pass `python3 scripts/check_kanban_cards.py --board eixnpos-dev` before anything is dispatched. A card is a work order: on this machine a triage card is decomposed and dispatched within a minute, so triage is only for work that has no spec yet, and a card for an app that already has a PRD and spec goes straight to `todo`.
- One card, one branch — `wt/<task-id>` when the board provides a worktree. Do not mix two cards on one branch.
- `main` receives merges only. Do not work on `main`, and do not rewrite it.
- **A completed kanban task merges into `main`** with a merge commit, never a rebase or a squash:

  ```sh
  git switch main && git pull
  git merge --no-ff wt/<task-id>
  uv run python manage.py migrate        # the necessary migrations, before anything else runs
  uv run pytest
  git push origin main
  git branch -d wt/<task-id>             # and remove the worktree
  ```

- A card is complete only when all of these hold: its spec's acceptance criteria are tested and pass, its migrations are committed and applied, the docs it contradicts are amended in the same branch, and `main` runs after the merge.
- **Resolve conflicts on the branch, not on `main`.** If a merge conflicts, switch back, rebase onto `main`, retest, then merge again.
- Do not report a merge as done before `migrate` has run and the suite is green on `main`.

## 6. Never

- Commit credentials, `.env`, database dumps, or a real shop's data.
- Put the project name on anything a customer sees: receipts, invoices, close reports, sign-in screens. The business name from App Settings is the only name on a document.
- Use a partial unique index — MySQL has none. State-scoped uniqueness is a generated column with a unique index over it.
- Add a cross-app edge, a fourth role, or a new capability without the matching document change.
- Leave a commented-out block, a debug print or a `TODO` with no owner where a spec already answers the question.
