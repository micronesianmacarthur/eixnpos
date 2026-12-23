# Frontend — Implementation Spec

- **Implements:** the SPA every feature PRD assumes. No single PRD owns it; this document owns the shell, the client and the shared conventions, and each feature spec owns its screens.
- **Conventions:** [`README.md`](README.md) · **ADRs:** [0010](../adr/0010-theme-and-offline.md), [0011](../adr/0011-theme-materialpro-react.md), [0014](../adr/0014-single-origin-deployment.md), [0027](../adr/0027-plain-http-on-shop-lan.md)

## 1. Stack and build

React 19 + TypeScript, MUI 9, Vite, Router 7, ApexCharts 5, `react-mui-sidebar` ([ADR 0011](../adr/0011-theme-materialpro-react.md)). `web/` builds to `dist/`, which the image build collects into `staticfiles` — the SPA is never built at runtime ([`../ops/deployment.md`](../ops/deployment.md) §5).

Hard constraints inherited from [`../base.md`](../base.md) "Theme": Poppins self-hosted with `@font-face`, icons only from bundled `@tabler/icons-react` / `@mui/icons-material`, `@iconify/react` absent, no CDN, no analytics, no Google Fonts. `npm` with a committed `package-lock.json`; the build fails if the output references an external URL.

## 2. Routes

| Path | Screen | Guard | Owner |
| --- | --- | --- | --- |
| `/` | redirect to `/dashboard` | none | this spec |
| `/login` | sign-in | none | [`../prd/users.md`](../prd/users.md) §3.1 |
| `/change-password` | forced or self-service change | signed in | users §3.6 |
| `/dashboard` | landing view | signed in | [`../prd/dashboard.md`](../prd/dashboard.md) |
| `/sale` | the till | signed in + session | [`../prd/sales.md`](../prd/sales.md) |
| `/sales-manager` | sales and returns list, detail as a drawer | signed in | [`../prd/sales-manager.md`](../prd/sales-manager.md) |
| `/inventory`, `/inventory/products/:id` | catalogue | signed in | [`../prd/inventory.md`](../prd/inventory.md) |
| `/inventory/receive`, `/opening-stock` | stock flows | manager/admin | inventory |
| `/repack` | repack execution; mapping writes are manager/admin | signed in (execute open to every role, PRD §4.5) | inventory |
| `/inventory/adjustments`, `/:id`, `/report` | counts, documents, variance | see [`inventory-adjustments.md`](../prd/inventory-adjustments.md) | that PRD |
| `/suppliers`, `/suppliers/:id`, `/customers`, `/customers/:id` | records | signed in (writes gated) | suppliers, customers |
| `/users` | staff | manager/admin | users §5 |
| `/account` | my account | signed in | users §5.3 |
| `/settings` | App Settings tabs | manager/admin | [`../prd/app-settings.md`](../prd/app-settings.md) |
| `/close` | three-step close | signed in | [`../prd/close.md`](../prd/close.md) |
| `/receipt/:number` | on-screen receipt | signed in | sales §7 |
| `/403`, `*` | forbidden, not found | — | [`../base.md`](../base.md) "Navigation" |

Every area is addressable by URL; a deep link into an area the role cannot see renders `/403`, never a silent redirect. The menu is the flat list in [`../base.md`](../base.md) "Navigation" — no sub-menus, no new top-level items.

## 3. Guards

- **Auth**: no session → `/login?returnTo=<path>`; after sign-in the user lands on `/dashboard` whatever their role, unless `must_change_password` is set.
- **Password**: `must_change_password` forces `/change-password` for every other route.
- **Role**: the capability matrix in [`../prd/users.md`](../prd/users.md) is the authority. The gate hides the menu item *and* renders `/403` on a direct URL; it is an affordance, the server is the control.
- **Session expiry**: any `401` from the API returns to `/login` with `returnTo`; unsaved state is not preserved, and the login screen says the session ended.
- **Sign-out**: a successful `POST /api/auth/logout` drops the cached identity and returns to `/login` with no `returnTo` — a deliberate sign-out is not an interrupted one, so the sign-in card shows no "session ended" notice. The bare address (`/`) always means `/dashboard`, whether or not a session exists; a signed-out visitor is then sent on to `/login` — the server's session middleware answers a full page load before the SPA boots, and the client guard covers an in-app navigation.
- **Cart**: leaving `/sale` with a non-empty cart asks before navigating away ([`../base.md`](../base.md) "Navigation"); carts are not persisted (ADR 0006).

## 4. API client

One module, `web/src/api/client.ts`, used by every screen:

- Base path `/api`, same origin, cookies included; the CSRF token is read from the `csrftoken` cookie and sent as `X-CSRFToken` on every unsafe method ([ADR 0014](../adr/0014-single-origin-deployment.md)).
- `apiFetch<T>(path, { method, body, idempotencyKey })` returns parsed JSON or throws a typed `ApiError` carrying `code`, `message`, `fields` from the envelope in [`README.md`](README.md) §6.
- **Idempotency keys** are generated with `crypto.randomUUID()` when the user's intent starts, kept while the request is retried, and never regenerated on retry. Scopes are the spec's strings (`sales.complete`, `inventory.adjustment`, `customers.payment`).
- **Error mapping** is one table, not per-screen guesswork:

| Status / code | UI |
| --- | --- |
| `401` | return to `/login?returnTo=` |
| `403` | inline "You are not allowed to do that"; never a silent no-op |
| `404` | the screen's empty state; `/403` only for a route the role cannot open |
| `409` | inline conflict naming the state that changed, plus a refresh action |
| `422` | field errors bound to their inputs; the rest of the form keeps its state |
| network / `5xx` | offline banner with Retry; the form keeps its values |

- **A body that is not JSON names the status.** When the response is not the API's JSON envelope — an HTML page from gunicorn, Django's own error handler or a proxy — the `ApiError` says what came back and with which status: `"The server answered 500 with a page instead of JSON — check the server's log."` The status is in the sentence and stays on the error; a 2xx that is not JSON is still a defect, and a 5xx still maps to the table's offline banner with Retry. This exists because a fresh install that was never migrated answered the sign-in POST with Django's HTML 500, and the old sentence — "something that is not JSON" — sent the operator looking at the wrong thing; the status names the log to read.
- Nothing but the client talks to `fetch`. A component that calls `fetch` directly is a defect.

## 5. Money, quantity, time

- Money crosses the API as a **string** (`"1234.50"`) and is parsed with **big.js**; it is never put into a JS `number` ([ADR 0013](../adr/0013-money-storage.md)).
- **Input accepts the leading-dot forms.** `.1`, `.10`, `0.1` and `0.10` are all valid entries in every money field; the parser's pattern allows an omitted integer part and the submit path normalises with `toFixed(2)`, so the payload is still the canonical 2dp string ([`../base.md`](../base.md) "Money conventions").
- **The client never computes a total that matters.** Sale total, pagination totals, expected cash, variance value and stock value all come from the server. A client-side subtotal may exist only as a display hint and is never submitted.
- Formatting is one helper: currency code from App Settings, 2dp, `Intl.NumberFormat` on a fixed string.
- The shell's settings read is GET /api/shop (public: business_name, logo_url, currency, timezone), not /api/settings/localisation, which a cashier is refused; the management tabs keep their roles.
- Quantities are 3dp; trailing zeros are trimmed for display, never for submission.
- Timestamps arrive as ISO-8601 with the **shop offset**; the client renders them as-is. It never calls `toLocaleString` with the browser's zone, and never re-derives "today" from the device clock ([`../base.md`](../base.md) "Time conventions").

## 6. State

- **TanStack Query v5** for server state: one query key per resource, `staleTime: 0` for anything the session or stock changes, refetch on window focus for the dashboard, mutations invalidate the keys they touch.
- **No global store** in v1. The cart lives in the Sale screen's context; form state is local; settings are fetched per page load and cached by Query.
- No drafts and no local persistence of business data (ADR 0006); the only thing stored on the device is the theme preference and the collapsed-menu state ([`../base.md`](../base.md) "Navigation").

## 7. Conventions every screen follows

- All text input is uppercased as typed, except username, password, email and website ([`../base.md`](../base.md) "Input conventions"); the note fields on adjustments and receiving follow the uppercase rule.
- Money inputs are `type="text"` with `inputMode="decimal"`, validated as strings.
- Dialogs are MUI `Dialog`s with a focus trap, `Esc` to close, and no dismiss while a destructive request is in flight.
- Keyboard and mouse have parity: every action reachable by keyboard, shortcuts from `ShortcutBinding` where a PRD names one.
- Colour is never the only signal; badges carry text.
- **Links look like text.** A navigational link takes its row's text colour, not a link blue and never the browser's visited purple; on hover and on keyboard focus it turns the theme's `primary` with an underline, and focus keeps the app's focus-visible outline. This is one theme rule, not a per-table style. **The navigation rail is the exception on hover**: its items own the hover (a primary-tinted background), so no underline and no text-colour shift there; keyboard focus still underlines, because a rail item is reachable by Tab.
- Loading, empty and error states are designed per screen, not defaulted to a spinner.
- **The shell holds still.** The rail and the header are outside the scroll: the shell is exactly one viewport tall (`100dvh`, not `100vh`, so a mobile browser's toolbar cannot push the header out of reach) and clips its own overflow, and the **content column** is the only thing that scrolls (`overflow-y: auto` on the routed area, so the scrollbar sits beside the screen, not the window). A screen that wants a full-height layout measures itself against that column (`minHeight: 100%`), never the window. On a narrow client the rail is an overlay drawer and the header stays put the same way. This is the shell's rule, not a per-screen one: a screen that scrolls the window breaks the rail, the header and every fixed row in the tables beneath them.
- **A crash is contained.** A screen that throws while rendering shows an in-shell error panel — the rail, the header and a "Back to the dashboard" action stay — instead of unmounting the app into a white page. One route-level boundary does it; a `try`/`catch` per component is how the next crash slips through. The console keeps the stack, and the panel says the screen failed rather than pretending the page is blank by design. This exists because a single numeric `total_cost` once blanked the supplier page and took the signed-in shell with it.
- **A failed side-effect says so; a success says nothing.** When a server action writes a file beside the action it completed — the accountant's file written when a close commits — a failure is shown where the success was reported: the closed state and the closed-session row, as text carrying the reason, never colour alone. When the write succeeded the screen says nothing about it; a notice that appears every time is a notice nobody reads. The server answers the fact as `report_file_error` on the record row — the error when the write failed, `null` otherwise. Where the write can be tried again, the retry is an action beside the notice — **Write again**, on the closed state and beside the record in the closed-session list — disabled while it runs and gone with the notice once the write succeeds; there is no dismiss, because hiding a notice does not write the file.
- **A protected download is fetched and saved by the app, not navigated.** A file the session guards — the close report PDF, a backup dump — is requested by the app's own client (so the session cookie travels with it), turned into a `blob:` URL and saved through an `<a download="…">` carrying the name the server gave the file. A plain download link of a protected URL is handed to whatever download manager the browser runs, and a manager that re-requests the URL on its own carries no cookie and reads the `401`: "Ghost Downloader for Browser" did exactly this to the close report on a live install (`close-S-000012.pdf FAILED — HTTP 401`, captured request headers `{}`, while the same URL with the session answered `200 application/pdf`). A `blob:` URL is not an `http(s)` URL, so the manager declines it and the browser writes the file itself. Links that *open* a document in a new tab — the close report in its viewer — stay plain anchors; the **saving** action is the app's. The download request asks for `*/*`, never the file's media type: the route answers with the type in its `Content-Type`, and a DRF view whose renderers are JSON answers `Accept: application/pdf` with `406 not_acceptable` — "Could not satisfy the request Accept header."

## 8. Offline

- The app is served from the shop host, so "offline" means the internet is down, not the server ([ADR 0027](../adr/0027-plain-http-on-shop-lan.md)). **No service worker in v1**: there is nothing remote to cache.
- A failed request raises the offline banner and retries; a request that never reached the server is safe to retry with the same idempotency key.
- The build-time check that `dist/` contains no `http(s)://` reference, and the CSP served by Django, are the guards that keep this true ([`../ops/deployment.md`](../ops/deployment.md) §5, §10).

## 9. Tests

- **Vitest + Testing Library** for components and hooks; **MSW** mocks the API at the network boundary, so the client, the error mapping and the query layer are exercised together.
- Assert the things that break: money formatting from strings, the error table in §4, the guard redirects, the cart-leave warning, uppercase input.
- **Playwright** joins when the sale screen exists: one end-to-end path (sign in, ring a sale, void it) as the smoke test CI can run.
- A screen's PRD acceptance criteria are the test list; this document adds the shell-level ones above.

## 10. Decisions where no PRD speaks

| # | Decision | Why |
| --- | --- | --- |
| F1 | big.js for money in the browser | exact decimal parsing without a 30 kB bignum library; all authoritative maths stays server-side |
| F2 | TanStack Query for server state | the dashboard, lists and session bar all need refetch-on-focus and invalidation; hand-rolled caching is where stale figures come from |
| F3 | No global store | the only shared client state is the cart; a store would invite business rules into the browser |
| F4 | Idempotency keys are UUIDs generated per intent | stable across retries, unique across devices, no coordination |
| F5 | No service worker | offline means no internet, not a cold server; a worker would cache stale stock figures |
| F6 | MSW for tests | the client's error handling is the thing under test, so the network must be a seam |
| F7 | A 401 discards unsaved state | preserving it would put a half-typed sale into the next session silently |
| F8 | No numbers for money, anywhere | one rule removes the class of bug where 0.1 + 0.2 ≠ 0.3 |
