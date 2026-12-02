# eixnPOS

Point-of-sale app for the shop: a browser client in `frontend/` and a Django/DRF
API in `backend/`.

## Dashboard access

The **Dashboard** is the app's landing page (`/`) and is available to **every
signed-in user**, whatever their role: cashier, manager, and admin all load the
same dashboard. Open it from the **Dashboard** item in the sidebar or go to `/`
after you log in. You do not need an open register or shift to view it.

You must be logged in. If you are not signed in, the app sends you to the login
page (`/login`), and the dashboard API rejects requests made without a session
(HTTP 401/403).

Every role sees the same dashboard content: today's sales and revenue, invoice
totals, open shifts, low-stock alerts, top items, and the monthly performance
chart. Managers and admins see open shifts on all registers; cashiers see only
open shifts on registers they are allowed to operate. Loading the dashboard
grants no administrative capability.

### What stays restricted

These actions remain manager/admin-only and are not shown to cashiers:

- **Backups** — the "Last backup" status panel and its "Backup now" button
  (`GET /api/dashboard/backup/`, `POST /api/backups/trigger/`). The status
  payload includes the server's absolute backup path.
- **Business information** — the setup form on the dashboard. Cashiers instead
  see a note asking a manager to complete it.
- **Other admin surfaces** — Sales Manager (`/sales-manager`), Users (`/users`),
  Settings (`/settings`), adding or editing products and receiving stock,
  voiding, refunding, or deleting sales, customer changes and credit limits,
  and the Django admin site (`/admin/`).

Invoicing a **registered** customer on account is no longer manager-gated: a
cashier may invoice a known customer directly, bounded by that customer's
`credit_limit` (which only an admin can set). Walk-in/unregistered customers
cannot be invoiced, and credit over the ceiling still needs an admin account
exception.

### I can't open the dashboard

1. **Not logged in?** Sign in at `/login` with your account; the app returns you
   to the dashboard afterward.
2. **Asked to change your password?** Complete that step first — the app and API
   block every other page until the password change is done.
3. **Signed in but still blocked?** Ask a manager or admin to check your
   account. Only managers and admins can add or change users.

For the API permission rules and payload details, see
[the dashboard metrics & data contract](research/dashboard-metrics-and-data-contract.md),
especially §7.

## Help topics

- [Cashier invoicing of registered customers](docs/cashier-invoice-permission.md)
  — roles, customer eligibility, when approval is still required, audit trail,
  and troubleshooting.
- [Store-staff runbook: invoice a registered customer](docs/runbooks/cashier-invoice-runbook.md)
  — steps and error messages for the sales screen.
- [Inventory repack](docs/inventory-repack.md) — converting a pack into its unit
  product (and back). Pack mapping is optional when you add a product; the guide
  covers when to set it, roles, API, and limitations.
- [Store-staff runbook: repack stock](docs/runbooks/inventory-repack-runbook.md)
  — worked split and merge examples, plus error messages for the inventory
  screen.
- [Pricing settings and derived retail price](docs/pricing-settings.md) — where
  to set the store's default target margin (15 by default), how it is saved, and
  how a receipt's retail price can be typed or derived from the unit cost and
  the product's margin.
- [Pricing a non-stock product](docs/non-stock-pricing.md) — optional Unit Cost
  versus explicit Selling Price, blank versus zero, zero markup with a separate
  service-fee item, and the validation messages you may see.
- [Customer settings and the On Account Limit default](docs/customer-settings.md)
  — where to set the store-wide default, how it pre-fills and can be overridden
  on the **New Customer** form, validation rules, and the settings API contract.
- [Receiving stock and FIFO inventory valuation](docs/inventory-receiving-fifo.md)
  — which fields belong on a product and which belong on a receipt, how to
  record a delivery, FIFO consumption and COGS, worked receive/sale examples,
  API changes and migration notes.
- [New suppliers and the retail price when receiving stock](docs/receive-supplier-and-price.md)
  — the inline **+ New** supplier modal on the Receive dialog, name validation,
  auto-selection, and the editable retail price input with its suggested-price
  helper.
- [Requirements summary: catalog, receiving and FIFO](docs/requirements-summary-catalog-receiving-fifo.md)
  — the T15 requirements and where each is satisfied.
- [Register session lifecycle: manual close only](docs/register-session-lifecycle.md)
  — no automatic close at midnight; an open shift carries over across days until
  someone closes it, who can close, and what to do when a shift does not show.
- [Runbook: register sessions, manual close, and multi-day carryover](docs/runbooks/session-lifecycle-runbook.md)
  — step-by-step start/resume and close, troubleshooting, operations notes, and
  rollback.
- [Requirements summary: manual session lifecycle & multi-day carryover](docs/requirements-summary-session-auto-close-carryover.md)
  — the T14 requirements and where each is satisfied.
- [Runbook: remove a recorded payment before completing a sale](docs/runbooks/remove-recorded-payment-runbook.md)
  — who can remove a payment from **Recorded payments**, when the **×** button is
  available, and how the remaining balance and change update.
- [Changelog](CHANGELOG.md) — release notes, including the cashier invoicing
  permission change and the inventory repack feature.
