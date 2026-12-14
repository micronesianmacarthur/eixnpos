# Dashboard — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-06
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`sales.md`](sales.md), [`close.md`](close.md), [`inventory.md`](inventory.md), [`users.md`](users.md), [`../glossary.md`](../glossary.md), [`../spec/dashboard.md`](../spec/dashboard.md) (implementation spec)
- **ADRs:** [`../adr/0005-trading-session.md`](../adr/0005-trading-session.md), [`../adr/0007-close-is-the-only-posting-path.md`](../adr/0007-close-is-the-only-posting-path.md), [`../adr/0009-backup-runs-are-recorded.md`](../adr/0009-backup-runs-are-recorded.md)
- **Back-office area:** Dashboard

## Purpose

Define the v1 Dashboard: the landing screen that answers, at a glance — what this trading session has taken, what has sold over the last day, week, month and thirty days, how many products need restocking, and whether the data is backed up.

The dashboard is **read-only** apart from two hand-offs: closing the register and running a backup. It owns no business rules; every figure comes from Sales, Inventory or Close.

## Problem

Without a dashboard the owner or manager has to open three areas to answer basic questions, and cannot answer two of them at all:

- how much this session has taken, and by which method;
- what customers have charged to accounts this session;
- what sells, over three different periods;
- whether trade is up or down over the last month;
- how many products are at or below their minimum;
- when the data was last backed up, and whether it worked.

## Goals

- One screen that answers the shop's daily questions without navigation.
- Session figures that match the till and the close, and calendar figures that match the chart.
- Two deliberate actions — close the register, run a backup — and nothing else that writes.
- Honest states: no session, no sales, no backup, a backup that never finished.
- Figures that are computed from the same services the rest of the app uses, so the dashboard can never be the screen that disagrees.

## Non-goals (v1)

- Editing anything, or any action other than Close and Back up now.
- An activity feed, audit stream, live ticker or notifications.
- Per-cashier or per-device breakdowns; margin, cost or profit figures.
- Comparing periods ("up 12% on last week"), targets, budgets or forecasts.
- Configurable widgets, drag-and-drop layout, saved views or user preferences.
- Custom date ranges on the chart; the chart is fixed at 30 calendar days.
- Exports of sales data, sharing, printing or scheduled email digests (the backup copy in §6 is the one export this screen does have).
- Opening a trading session from here (it belongs to the sale screen).
- Multi-store or multi-till views.

## Users and permissions

| Capability | Cashier | Manager | Admin |
| --- | --- | --- | --- |
| View all dashboard tiles | Yes | Yes | Yes |
| Close the register (link into the close flow) | Yes | Yes | Yes |
| Run a backup | Yes | Yes | Yes |

Notes:

- **Cashiers see the full dashboard, read-only** — the same figures the manager sees, because the shop trades with the manager off site and the cashier is the one who reports the day. Nothing is hidden per role.
- The two actions are the only writes: Close is a **link into the three-step close register** ([`close.md`](close.md)), never a one-click post ([ADR 0007](../adr/0007-close-is-the-only-posting-path.md)); Back up now runs the same dump the close prompt runs, and is recorded as a `BackupRun` ([ADR 0009](../adr/0009-backup-runs-are-recorded.md)).
- Opening a session is not offered here; the sale screen owns it.

## Definitions

| Term | Meaning |
| --- | --- |
| **Session figures** | Revenue, cash, card and On Account for the **current open trading session**, from the moment it opened — not from midnight. |
| **Calendar figures** | Anything bucketed by date: top-5 periods, the 30-day series. Days are local days in the shop timezone ([`../base.md`](../base.md) "Time conventions"). |
| **Session revenue** | Sum of completed sales in the session, net of voids and returns posted in it. |
| **Cash / card total** | Tender totals by method for the session, net of voids and returns. Card is the stub adapter — recorded amounts, no processor. |
| **On Account count / total** | Number of session sales that used any On Account tender, and the total charged to accounts, net of reversals. |
| **Top 5** | The five products with the highest quantity sold, net of returns and voids, over today, this week (Mon–Sun) or this month. |
| **Low stock** | `stocked product AND min_stock_level > 0 AND on_hand_qty <= min_stock_level`, exactly as defined in [`inventory.md`](inventory.md) §2.4. |
| **Out of stock** | A stocked, active product at `on_hand_qty <= 0`, whether or not a minimum is set. Zero is zero: a product with no minimum never goes "low", but it is still out. |
| **Backup run** | One attempt to dump the database, with start, finish, status and outcome; the newest one feeds the backup card. |

## Functional requirements

### 1. Layout and entry

- The dashboard is the landing page for **every signed-in user**, whatever their role ([`../base.md`](../base.md) "Navigation").
- **Card layout**, responsive: a session band across the top, then a two-column grid on desktop (top-5 beside the chart, low stock beside backup), collapsing to one column on smaller widths.
- Every card shows a title, its figures, and — where relevant — a link into the area that owns the detail.

### 2. Session card

- Header: session reference (`S-000012`), opened at and by, and its age (`open 3h 20m`, `open 26h` in the warning style once past 24 h — `ADR 0005` §Consequences requires session age to be visible).
- Figures, all session-scoped and net of voids and returns:
  - **Revenue** — largest figure on the screen;
  - **Cash**;
  - **Card**;
  - **On Account** — count of sales and total charged, e.g. `6 sales · $412.00`.
- Action: **Close** — links into the close register (§7).
- **With no session open**: the card reads "No session open", offers the same link to the sale screen where opening lives, and shows the **last closed session** read-only — reference, closed at and by, revenue — so the band is never four dashes.

### 3. Top 5

- A single card with period tabs: **Today** (default), **Week**, **Month**.
- Ranking: quantity sold, net of returns and voids, descending; ties broken by revenue then product name.
- Columns: rank, product name, quantity, revenue.
- Periods are anchored, not rolling: today is the local calendar date; week is Monday to Sunday containing today; month is the calendar month containing today.
- Products include non-stock items; anonymous/removed products are not possible (sale lines snapshot the name).
- Empty state: "Nothing sold {period yet}."; fewer than five rows renders what exists without padding.

### 4. 30-day performance

- An **area chart** of revenue per local calendar day for the last 30 days ending today, newest day at the right.
- Values are net of voids and returns; days without sales render as zero rather than gaps, so the line never implies missing data.
- **Today's bucket is partial** and is marked as such in the tooltip and the axis label ("today, so far").
- Tooltip: date, revenue, and sale count. Y axis is formatted in the shop currency.
- An accessible alternative — a collapsed table of the same 30 values — is available behind a disclosure control; a chart with no tabular twin cannot be checked by anyone.
- Empty state: a flat line at zero with "No sales in the last 30 days."

### 5. Stock alerts

- One card, two figures, because they are one question ("what can't I sell?"): **Out of stock** above **Low stock** — out is the one that stops a sale, so it leads.
- Both counts use the Inventory definitions unchanged (§Definitions); the dashboard computes the counts, it does not own the lists.
- **Out of stock** is rendered in the error colour, **Low stock** in the warning colour; they are the only places on the dashboard that use those colours.
- Each count links to Inventory's authoritative list filtered to that state, so the operator lands on the rows behind the number, not on the whole catalogue.
- Both zero renders a single calm line ("Everything is above its minimum") in the success colour; a zero in one of the two leaves the other's figure as the only number.

### 6. Backup

- Shows the latest run's timestamp and status — `Backup 06 Dec 22:14 · SUCCEEDED`, or `No backup yet` — beside **Back up now** and **Export a copy**.
- States: `No backup yet` · `Backup running` (with a spinner and the start time) · `Backup <timestamp> · SUCCEEDED` · `Backup <timestamp> · FAILED` with a **Retry** action · a `RUNNING` run older than ten minutes renders "Backup did not finish" with Retry.
- Size, filename, who triggered it and from which surface are **not** shown here; they belong to the App Settings backup panel ([`app-settings.md`](app-settings.md) §6, [ADR 0009](../adr/0009-backup-runs-are-recorded.md)).
- **Export a copy** sits beside Back up now: triggering a backup is open to every role, but a **cashier's export or download requires manager/admin approval with username + PIN** (a different account) while managers and admins export directly. The file either lands in the configured export directory (hash-verified) or is downloaded by the browser ([`app-settings.md`](app-settings.md) §6.3–§6.4). With no approver present the cashier's copy is unavailable.
- `No backup yet` includes a first-time hint that backups run from here and from the close prompt.

### 7. Actions

- **Close** appears only when a session is open, and always navigates to the close register at step 1 — the same destination as the Close Register navigation entry. It never posts anything itself.
- **Back up now** triggers the same server-side dump as the close prompt, shows running → succeeded/failed inline, and may be triggered by any role. One run at a time: the action is disabled while a run is `RUNNING`.
- Both actions write `BackupRun` (backup) or hand off (close); neither writes sales data.

### 8. Freshness and states

- The page states when its figures were computed: "as of 14:32", refreshed on every load.
- While the tab is visible, figures refresh automatically every 60 seconds; a manual **Refresh** control is always available; the timestamp updates with each refresh.
- A failed refresh keeps the last good figures visible and marks them stale, rather than blanking the screen.
- Loading skeletons per card; a card that fails to load shows its own error and does not take the page down.
- Figures are computed server-side per request in SQL; nothing is materialised in v1.

### 9. Time and currency

- Session figures are explicitly labelled "This session"; calendar figures are labelled "Today", "This week", "This month", "Last 30 days".
- All buckets and "today" are the shop timezone from App Settings, resolved server-side ([`../base.md`](../base.md) "Time conventions"); timestamps are stored in UTC and displayed converted.
- Money renders in the shop currency from App Settings, 2dp, half-up at money boundaries.

## UI/UX requirements

- Desktop-first; the session band and its revenue are the visual anchor, the chart is the largest secondary element.
- Responsive to a single column on mobile clients, with the session band first.
- Numbers are right-aligned, tabular, and never abbreviated below a threshold the owner can read exactly ($1,240.50, not $1.2k).
- Colour is never the only signal: states carry text (`OVER`, `FAILED`, `No session open`).
- Keyboard: every card and action reachable by tab; the period tabs behave as a tablist; the chart's table alternative is keyboard reachable.
- Screen-reader labels on every figure ("Session revenue, 1,240 dollars and 50 cents"); the chart has `aria-describedby` pointing at its summary.
- No animation beyond subtle transitions on refresh; no auto-playing effects.
- Empty, loading, error and stale states are designed for every card.

## Data and audit requirements

- **No owned business models.** The dashboard reads through the Sales, Inventory and Close service layers; the only row it writes is a `BackupRun` (via the backup service).
- All aggregates are computed server-side: revenue and tenders net of voids and returns; top-5 grouped by product with quantity net of returns; the 30-day series grouped by local date.
- No dashboard query may mutate state, take locks, or depend on the session being open (the calendar tiles work with no session).
- Reads are not audited; backup triggers are recorded as `BackupRun` rows with actor and surface.
- Money is 2dp `Decimal`, quantities 3dp; the dashboard formats, it does not round.

## Dependencies

| Dependency | Why |
| --- | --- |
| Sales | Session identity and age; completed sales, tenders, voids and returns for every money figure and the top-5. See [`sales.md`](sales.md). |
| Inventory | The authoritative low-stock list and definition, and product names for top-5. See [`inventory.md`](inventory.md) §2.4. |
| Close | The close register the Close action opens, and the backup runs the backup card reports. See [`close.md`](close.md). |
| Users / RBAC | Roles, landing page, and the rule that cashiers see the dashboard read-only. |
| App Settings | Shop timezone, currency, business name, the export directory and the backup run detail. See [`app-settings.md`](app-settings.md). |

## Reporting requirements (v1 minimum)

- The dashboard **is** the report for v1: session figures, top-5 by period, 30-day revenue, low-stock count, backup state.
- No export, no scheduled delivery, no drill-through beyond the links to the owning areas.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Activity feed / audit stream | No user need established; audit lives in each area | Activity spec |
| Per-cashier and per-device breakdowns | One till, small team | Analytics spec |
| Margin, cost and profit tiles | Needs settled cost reporting | Analytics spec |
| Period comparison, targets, forecasts | Requires an agreed baseline and a stable history | Analytics spec |
| Configurable widgets and saved layouts | Fixed card layout is sufficient | Dashboard v2 |
| Custom date ranges, exports, scheduled digests | Fixed 30-day window answers the question | Reporting v2 |
| Open session from the dashboard | Opening belongs to the sale screen (and prompts for the float) | Not planned |
| Notifications for low stock or failed backup | No messaging infrastructure | Notifications spec |

## Cross-PRD notes

- [`users.md`](users.md) "Cashiers may view the dashboard read-only" is refined: read-only **apart from** closing the register and running a backup, both of which every role may do; the matrix gains a backup row.
- [`close.md`](close.md)'s "the Dashboard may link into Close" is now concrete: the Close action here is that link, and the backup card reads `BackupRun` rows.
- [`close.md`](close.md) §7's "logged for diagnosis only" is superseded by [ADR 0009](../adr/0009-backup-runs-are-recorded.md): backups are recorded as runs, still never on the close record.
- [`base.md`](../base.md) gains a "Time conventions" section: UTC storage, frontend display conversion, and server-side date bucketing in the shop timezone.
- [`base.md`](../base.md)'s Dashboard bullet and the PRD index gain the link to this document.

## Acceptance criteria

1. **Landing**: every signed-in role lands here after sign-in, and cashiers see every tile.
2. **Session figures**: revenue, cash, card and On Account come from the current session, are net of voids and returns, and are labelled "This session".
3. **Session header**: reference, opened at, opened by and age are shown; a session older than 24 hours is visibly aged.
4. **No session**: the card says "No session open", links to the sale screen, and shows the last closed session read-only.
5. **Top 5**: ranked by quantity net of returns, with revenue shown; tabs for today, this week (Mon–Sun) and this month; fewer than five rows renders what exists; empty state names the period.
6. **Chart**: 30 local calendar days ending today, revenue net of voids and returns, zero-filled, today marked partial, tooltip with revenue and sale count, currency-formatted axis.
7. **Chart accessibility**: a table of the same 30 values is available and keyboard reachable.
8. **Stock alerts**: the card shows out-of-stock and low-stock counts in the error and warning colours, using the Inventory definitions exactly, each linking to the catalogue filtered to that state; both zero renders the calm success line.
9. **Backup card**: shows only timestamp and status — `No backup yet`, `Backup running`, `SUCCEEDED`, `FAILED` with Retry, or "did not finish" for a stale `RUNNING` — and never shows size, filename, actor or surface.
10. **Actions**: Close appears only with an open session and lands at close step 1 without posting anything; Back up now runs one backup at a time and updates the card; Export a copy requires manager/admin approval for a cashier, is hash-verified when written to the export directory, and is unavailable with no approver.
11. **Permissions**: every role can view all tiles, close and back up; opening a session is not offered here.
12. **Freshness**: an "as of" stamp is shown, auto-refresh runs while the tab is visible, a manual refresh exists, and a failed refresh leaves stale figures visible and marked.
13. **Time**: session figures are session-scoped, calendar figures are shop-timezone calendar days, and a late-evening sale lands in the correct local day.
14. **Read-only**: no dashboard interaction changes a sale, a stock figure, a session or a close record.

## Open questions

None. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
