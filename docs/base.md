# Base

## What we are building

A point of sale (POS) web application: a browser-based till for ringing up sales, plus the back-office tooling a shop needs to run day to day — stock, suppliers, customers, staff, and end-of-day reconciliation.

This build **replaces the shop's existing Django till** (`eixn-point-of-sale`). Nothing is imported from it — no code, no schema, no templates, no data ([ADR 0015](adr/0015-fresh-ledger.md)). Two screens carry design precedent from it, inventory receiving and repack; both are written out in [`prd/inventory.md`](prd/inventory.md) §2.6 and §4.7 rather than linked, so this repository stands on its own once the old one is retired. Everything else is specified from scratch here.

## V1 hardware scope

Version 1 targets a **standard workstation**: a computer with keyboard, mouse, and monitor. The app runs in a browser; no dedicated POS hardware is required or supported.

Explicitly **out of scope for v1**:

- Receipt printer.
- Cash register (cash drawer).

Consequences that follow from this:

- Receipts are displayed on screen and recorded against the sale. Printing is a later addition, not a v1 concern.
- Payments are entered manually by the operator. There is no drawer kick, cash-count sensor, or hardware integration.
- Reconciliation still applies: recorded takings are compared against counts entered manually by staff.

## Stack

| Layer | Choice |
| --- | --- |
| Frontend | TypeScript — React 19 with MUI 9, built by Vite, themed by MaterialPro React ([Theme](#theme)) |
| Backend | Python, managed with `uv` |
| Web framework | Django |
| Data access | Django ORM (SQLAlchemy Core reserved for reporting only — see below) |
| API layer | Django REST Framework |
| Database | MySQL |
| Deployment | Docker container; Django serves the built SPA and the API from one origin ([ADR 0014](adr/0014-single-origin-deployment.md)) |

## Architecture goal

The app should be **loosely coupled**. Each feature area should be able to change, be tested, and in principle be replaced without dragging the rest of the system with it. Concretely that means:

- Backend features live in separate Django apps — one per feature — each owning its models, services, migrations, and API surface.
- The frontend talks to the backend through a defined REST API, not through Django templates or shared internal state.
- Cross-feature dependencies flow through explicit interfaces (service functions, DTOs/serializers, signals), never by importing another app's models internally.
- Each app owns its data; other apps read it through that app's public service layer.
- Business logic lives in a service layer that does not depend on request objects, so it stays testable and framework-independent.

## Persistence decision: Django ORM, not SQLAlchemy

We use the **Django ORM as the single persistence layer**, not SQLAlchemy.

Django is built around its ORM. Auth (`django.contrib.auth`), sessions, the admin, migrations, and DRF's `ModelSerializer` all assume Django ORM models. Swapping in SQLAlchemy as the primary data layer would mean reimplementing auth and sessions, losing the free back-office admin for inventory/suppliers/settings, and running two migration tools and two transaction managers against one MySQL schema — more coupling and more failure modes, not less.

Django ORM is sufficient for a POS workload, which is mostly CRUD plus filtered lists. Loose coupling comes from app boundaries and a service layer, not from the ORM choice.

**Escape hatch:** if dashboard or end-of-day reporting aggregations outgrow the ORM, use **SQLAlchemy Core for read-only queries only** on a dedicated reporting path. It must never own the schema, migrations, or writes. If that ever stops being true, the correct move is a full migration to an API-first stack (e.g. FastAPI + SQLAlchemy), not a permanent hybrid.

## Input conventions

All text input is uppercased on keystroke as the operator types. The only exceptions, which keep whatever case is entered, are **username**, **password**, **email**, and **website**.

## Theme

- **Source:** MaterialPro React Admin Free — [`github.com/wrappixel/materialpro-react-lite`](https://github.com/wrappixel/materialpro-react-lite), app under `package/`. React 19 + TypeScript on Vite, MUI 9, ApexCharts 5, icons from `@mui/icons-material` and `@tabler/icons-react`, sidebar from `react-mui-sidebar`, Router 7. The vendor's product page states **MIT** (release v6.1.0); the repository ships no `LICENSE` file and its `package.json` is unbumped at `0.0.0`, so the pinned commit is recorded here and the MIT notice is carried into the app once obtained.
- **Frontend consequence:** adopting this theme pins the frontend to **React 19 + MUI 9 + Vite**, recorded in [ADR 0011](adr/0011-theme-materialpro-react.md), which supersedes [ADR 0010](adr/0010-theme-and-offline.md)'s Angular choice. The stack row above says the same thing in one line.
- **What we take:** the MUI theme — light and dark palette, Poppins type scale, spacing and component overrides — plus card and table styling, the collapsible sidebar shell and its density, and ApexCharts for charts. They live in the app's own theme layer; screens are built to the feature PRDs and styled from it, never by copying template screens.
- **What we do not take:** the template's demo pages, marketing/landing pages, the vendor's promo buttons and multi-framework preview links, i18n scaffolding, or its third-party logos and images.
- **Offline is a hard requirement.** The till must work with the shop's internet connection down:
  - **Nothing may load from another origin at runtime** — no CDN scripts, no remote stylesheets, no Google Fonts, no icon CDN, no analytics.
  - **Poppins is self-hosted**: woff2 files in the app's asset folder, declared with `@font-face` and `font-display: swap`; the `fonts.googleapis.com` `<link>` in `index.html` is removed and `src/theme/Typography.tsx` points at the local family. Ship every weight the design uses, or bold is synthesised and looks wrong beside the reference.
  - **Icons must be bundled, and this template does not do that yet**: the shell uses `@iconify/react`, which fetches the Solar set from `api.simplesvg.com` / `api.unisvg.com` at runtime — a production build makes exactly those two external calls, and blocking them drops the icon count from 28 SVGs to 9. `@iconify/react` is therefore **removed**, and every shell icon is replaced with a bundled `@tabler/icons-react` or `@mui/icons-material` component. `@mui/icons-material` and `@tabler/icons-react` already bundle correctly; it is only the Iconify layer that reaches out.
  - **Images, logos and the favicon are vendored** under `assets/`, replacing the template's remote references.
  - A **CSP of `default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'`** is the guard rail: an added external dependency fails loudly instead of silently 404ing on the shop's network. The app shell gets exactly that policy; Django's own admin, whose change forms ship inline `<script>` blocks, gets it with `script-src 'self' 'unsafe-inline'` appended so the back office keeps working.
  - **Verified twice**: load the production build with networking disabled and confirm every screen renders, and run a build-time check that fails when shipped HTML, CSS or JS contains an `http(s)://` reference.

## Money conventions

- **Amounts are `DECIMAL(12,2)`** and render as 2dp strings at the API boundary (`"1234.50"`); the frontend parses them into a decimal type and never uses binary floating point for money ([ADR 0013](adr/0013-money-storage.md)).
- **Quantities are `DECIMAL(10,3)`**, percentages `DECIMAL(5,2)`.
- **Rounding is half-up at money boundaries**; internal cost calculations may carry more precision and are rounded only when an amount is stored.
- **A leading zero may be omitted when an amount is typed.** `.1`, `.10`, `0.1` and `0.10` are the same amount and every money input accepts all four; the value is normalised to its 2dp form on submit, so the API still receives `0.10`. No screen may require the zero, and no validation message may say otherwise.
- **Aggregates are computed in SQL**, so a total always describes the filtered set rather than the loaded page.
- One currency per install; every amount is understood in the shop's currency ([Deployment profile](#deployment-profile)).

## Identity on documents

- **The project name never appears on anything a customer sees.** Receipts, invoices, the close report, the sign-in screen and every printed document show the **business name** saved in App Settings, and nothing else. `eixnpos` is a repository and Python package name; it is not a brand and must not leak into a template.
- **A fresh install seeds a neutral placeholder** — `MY STORE` — until the first-run card or App Settings replaces it. No seed value may contain the project name.
- **The one exception is the signed-in shell**: the rail is headed by the `eixnPOS` wordmark (see "Navigation"). That is app chrome no customer sees, and it is the only place the name is allowed — the moment a surface is printed, exported, shown before sign-in or read by a customer, the business name is what appears.
- A document carries only what the shop entered about itself: business name, phone, email, website, logo, and the transaction's own numbers. No "powered by", no build hash, no module name.

## Deployment profile (v1)

- **One shop, one store, one currency: USD.** The v1 install is a micro-retailer in the Federated States of Micronesia, Pohnpei (IANA `Pacific/Pohnpei`, UTC+11), and Micronesia levies **no sales tax**, so the seeded `STANDARD` tax rate is 0% until changed.
- English only; no i18n scaffolding in v1.
- **One web container** serving the SPA, the API and the admin from one origin, plus **MySQL as its own container** on the same host ([ADR 0026](adr/0026-mysql-is-its-own-container.md)); a single workstation is the till, phones and tablets are read clients on the same LAN.
- **Any host OS Docker runs on** — Windows, macOS or Linux — because the shop's machine may be any of them. Docker supplies the runtime; no host path, shell command or OS-specific step is baked into the app or the runbooks ([`ops/deployment.md`](ops/deployment.md)).
- **Plain HTTP on the shop's own WPA2 network** in v1 — no TLS, no remote access, never exposed outside the LAN ([ADR 0027](adr/0027-plain-http-on-shop-lan.md)).
- Backups are dumped from the app to an export directory, kept 30 days on the host, copied off the machine weekly by the owner, and proven by a quarterly restore drill ([ADR 0030](adr/0030-dumps-live-30-days-and-leave-the-machine.md)). See [`prd/app-settings.md`](prd/app-settings.md) §6.

## Operations

Three runbooks, each with the decisions behind it:

- [Deployment](ops/deployment.md) — host, compose, `.env`, image build, ports, health, logs, upgrades ([ADR 0026](adr/0026-mysql-is-its-own-container.md), [0028](adr/0028-one-env-file-holds-the-secrets.md), [0029](adr/0029-upgrades-are-manual-dump-first.md)).
- [Restore](ops/restore.md) — the quarterly drill and the in-place restore, with a drill log.
- [Cutover](ops/cutover.md) — what is staged days before and what is measured in the go-live window ([ADR 0031](adr/0031-cutover-is-staged.md), [ADR 0015](adr/0015-fresh-ledger.md)).
- [Board cards](ops/cards.md) — the pointer block every card carries, and the checker (`scripts/check_kanban_cards.py`) that must pass before dispatch.

## Time conventions

- **Every timestamp is stored in UTC.** Columns hold UTC; no record stores a local time or a timezone offset. Django runs with `USE_TZ=True` and the database holds UTC.
- **The shop's timezone lives in App Settings**, as an IANA name (this install: `Pacific/Pohnpei`). It is the only source of "local time" in the system.
- **Display conversion happens in the frontend**: every date, time, "today", and relative time shown to a user is rendered in the shop timezone, never in the browser's own timezone and never as raw UTC.
- **Server-side date arithmetic also uses the shop timezone**, read from App Settings — not a client-supplied value. Anything that buckets or filters by calendar date (dashboard periods, the 30-day series, report headers, date filters, "sales today") must convert before grouping, because summing rows by UTC date files a 22:00 sale under tomorrow. The frontend can correct a rendered timestamp; it cannot correct a sum that was bucketed wrongly.
- Consequence to expect: a local day can be 23 or 25 hours long across a DST change, and date buckets follow that; the trading session remains the reconciliation unit regardless of the calendar date.

## Navigation

- **One flat menu**, one item per feature area, in this order and with exactly these labels:

  `Dashboard` · `Sale Screen` · `Sales Manager` · `Inventory` · `Suppliers` · `Customers` · `Users` · `App Settings` · `Close Register`

- No sub-menus or grouping in v1. Each area owns its internal navigation (tabs, detail pages, back links); the menu only moves between areas.
- **Every signed-in user lands on the Dashboard** after sign-in, whatever their role. This supersedes the role-based landing described in [`prd/users.md`](prd/users.md) §3.1. If `must_change_password` is set, the change screen comes first.
- **Visibility by role:**
  - **Cashier** — Dashboard, Sale Screen, Sales Manager, Inventory, Suppliers, Customers, Close Register.
  - **Manager** — every item; App Settings is section-gated (below).
  - **Admin** — every item.
  - `Users` and `App Settings` are never shown to cashiers.
- **App Settings is section-gated**: a manager reaches only the sections their role covers, an admin reaches all of them. The section list, and which of them a manager may use, belong to the App Settings PRD; this document fixes only that managers see the area partially rather than not at all.
- The menu label is **Close Register**, never "Close" — the short word already means at least three other things across this doc set (close the session, close a dialog, close a record).
- **Navigation never silently discards unsaved work.** The screen that holds the work owns the warning; because carts are not persisted, leaving the Sale Screen with a cart in progress must warn before the area changes.
- **A left sidebar**, vertical, one item per area, **collapsible to an icon-only rail**. Expanded by default on desktop; on mobile clients the rail opens as an overlay drawer. The collapsed state is remembered per device.
- **The rail is headed by the product wordmark `eixnPOS`**, above the menu: two-tone, with `POS` in the theme's brand hue; in the icon-only rail it becomes a monogram tile whose accessible name is still the full wordmark. It links to the Dashboard. This is app chrome, not a document — the business name still heads every customer-facing surface ("Identity on documents").
- In the icon-only rail every icon keeps its label as a tooltip **and** as an accessible name — an icon-only navigation that a screen reader reads as "button, button, button" is not navigation. The current area is marked in both the expanded and collapsed states.
- **The top bar carries the identity.** It shows the signed-in user's display name; opening it reveals their username and role, **My account** (`/account`), **App Settings** for manager/admin only, and **Sign out**. Sign-out lives there and nowhere else.
- Every area is addressable by URL. A deep link into an area the signed-in role cannot see returns the app's 403 page rather than silently redirecting.

## Features

- **Dashboard** — the landing view: this session's takings, top 5 by period, 30-day revenue, low stock, last backup. Read-only apart from Close and Backup. See [`prd/dashboard.md`](prd/dashboard.md).
- **Sale screen** — the till: the trading session, add items, apply pricing, take payment, complete the sale, and run voids and returns (receipt shown on screen; no printed receipt in v1). See [`prd/sales.md`](prd/sales.md).
- **Sales manager** — browse, search and inspect completed sales and returns, re-display receipts, and start a void or return. See [`prd/sales-manager.md`](prd/sales-manager.md).
- **Inventory** — products, stock levels, pricing, and adjustments. Counts and adjustments have their own PRD: [`prd/inventory-adjustments.md`](prd/inventory-adjustments.md).
- **Suppliers** — supplier records and purchasing relationships.
- **Customers** — customer records and purchase history.
- **Users** — staff accounts, roles, and permissions.
- **App Settings** — business info, localisation (timezone, currency), tax categories and rates, operational defaults, interface (theme, shortcuts, idle timeout), backups, denominations. See [`prd/app-settings.md`](prd/app-settings.md).
- **Close Register (reconciliation)** — the three-step end-of-day register close: cash count, cash removal, reconcile and close, with a PDF report and a backup prompt. It is the only way a trading session is posted. See [`prd/close.md`](prd/close.md).

## Product requirements

Feature PRDs live in `prd/`, one per feature area. Implementation specs live in `spec/`, written per PRD when it is about to be built:

- [Dashboard](prd/dashboard.md) — session takings, top 5, 30-day revenue chart, low stock, last backup.
- [Suppliers](prd/suppliers.md) — supplier records, product default supplier, quick-create during receiving.
- [Inventory](prd/inventory.md) — catalogue, receiving, FIFO, repack, opening stock, owner-funded receipts.
- [Inventory Adjustments](prd/inventory-adjustments.md) — stock counts and adjustments: who counts, who posts, how a counted difference reaches the ledger.
- [Sales](prd/sales.md) — the till: trading session, cart, tender, completion, receipts, void and return.
- [Sales manager](prd/sales-manager.md) — sales and returns list, search, filters, detail, receipt re-display, void/return hand-off.
- [Customers](prd/customers.md) — customer records, credit profiles, owner account, pay on account.
- [Close Register](prd/close.md) — three-step cash count, removal, reconcile and close; close record and PDF report.
- [Users](prd/users.md) — staff accounts, roles, authentication, sessions, supervisor approval.
- [App Settings](prd/app-settings.md) — business info, localisation, tax rates, defaults, interface, backups, denominations.

Implementation specs — [`spec/README.md`](spec/README.md) holds the conventions they share (layout, money, time, auth, errors, audit, testing, build order):

- [Core](spec/core.md) · [Frontend](spec/frontend.md) · [Users](spec/users.md) · [App Settings](spec/app-settings.md) · [Suppliers](spec/suppliers.md) · [Inventory](spec/inventory.md) · [Inventory Adjustments](spec/inventory-adjustments.md) · [Customers](spec/customers.md) · [Sales](spec/sales.md) · [Sales Manager](spec/sales-manager.md) · [Close Register](spec/close.md) · [Dashboard](spec/dashboard.md)

Vocabulary shared across PRDs is in [glossary.md](glossary.md); decisions with
lasting architectural weight are recorded in [adr/](adr/).

## Non-goals (for now)

Nothing here is settled beyond the stack, the persistence decision, the v1 hardware scope, the input conventions, the feature list, and the explicit exclusions below. Scope boundaries, data model, API shape, and deployment topology will be documented as they are decided.

- **Onboarding/setup wizard** — no multi-step wizard or product tour in v1. Initial setup happens through the normal feature screens plus a **single, skippable Business Info card** on first manager/admin sign-in ([`prd/app-settings.md`](prd/app-settings.md) §8); the owner customer is created and flagged in Customers, and the global default credit limit is configured in App Settings.

## Next up

- **Physical inventory count / stock adjustment — specified in v1.** [`prd/inventory-adjustments.md`](prd/inventory-adjustments.md) defines the document that brings the ledger back to the shelf: a manager starts it, any signed-in user may fill the count sheet, a manager posts it, and posting writes the stock movement and the costed layer change ([ADR 0016](adr/0016-stock-adjustments-are-manager-posted.md), [ADR 0017](adr/0017-stock-adjustment-is-one-two-phase-document.md)).
  - It is the same ledger, not a second one: adjustments post with source `ADJUSTMENT` ([`prd/inventory.md`](prd/inventory.md) §3.4).
  - Opening stock ([`prd/inventory.md`](prd/inventory.md) §5) remains the cutover-only entry path for stock this ledger has never held. After the first posting, a difference is an adjustment — including the count that verifies the cutover ([ADR 0015](adr/0015-fresh-ledger.md)).
- **No other PRD is queued.** With this one written, every v1 feature has a PRD and an implementation spec, and the next step is code in the agreed build order — Users first, because `AUTH_USER_MODEL` is a now-or-never decision ([ADR 0001](adr/0001-role-model.md)).