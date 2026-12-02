# Customer settings and the On Account Limit default

The **On Account Limit** is one store-wide money amount. A manager or admin sets
it once in **Settings → Customers**. Every time you open **New customer**, the
form starts the customer's own limit field from that amount — labelled
**Credit limit** in this release — so a new customer starts from the store
policy instead of an ad-hoc number. You can replace the amount for that one
customer before creating them.

## Contents

- [Where do I set the On Account Limit?](#where-do-i-set-the-on-account-limit)
- [How is the value saved?](#how-is-the-value-saved)
- [What the value is used for](#what-the-value-is-used-for)
- [Troubleshooting](#troubleshooting)
- [Developer reference](#developer-reference)

## Where do I set the On Account Limit?

1. Open **Settings** and select the **Customers** tab. Settings has five tabs:
   **Store**, **Pricing**, **Customers**, **Backup**, and **Appearance**;
   Customers is the third one.
2. Set **On Account Limit**. A fresh install starts at **0**, which means new
   customers get no credit until someone raises their limit.
3. Select **Save**. You should see **"Customer settings saved."**

![Settings → Customers with an On Account Limit of 1250.5 saved](images/settings-customers-tab.png)

The input accepts a money amount from **0** to **9999999999.99** inclusive
(10,000,000,000 minus one cent — the ceiling of the customer field, which is
`DecimalField(max_digits=12, decimal_places=2)`), with at most **two decimal
places**. `0`, `500`, `1250.5`, and `500.00` are valid; `500.00` is saved as
`500`. Negative values, exponents (`1e3`), currency symbols, blank input, and
more than two fraction digits are rejected before anything is sent.
**Cancel** discards an edit and restores the last saved value. An unsaved limit
edit raises the same leave-page warning as the Store, Pricing, and Backup tabs.

Only managers and admins can open Settings and save the limit. Cashiers never
see the tab.

## How is the value saved?

When the page loads, it reads `GET /api/settings/customers/` and fills the input
with the configured number. It shows `0` while that request is in flight, so the
tab never shows an empty field. Selecting **Save** sends a `PATCH` with a JSON
number:

```json
{ "default_on_account_limit": 1250.5 }
```

The value shown afterwards comes from the server's response — the value that
will be used on the next load — not from what you typed. Reading the setting is
allowed for every signed-in role, because the New Customer form needs the
default; changing it is manager/admin-only.

The value is stored in the `business` app's `AppSetting` table under the key
`default_on_account_limit`. A migration seeds it to `0` on a fresh install. If
the row is missing or corrupt (for example, hand-edited in the database), reads
fall back to `0` rather than failing.

If the initial read fails, the tab hides the form and shows the error plus a
**Try again** button instead of an editable input. This is deliberate: an
unknown saved limit must not be silently overwritten by a save.

## What the value is used for

It is a **default, not a constraint**. The **New customer** form reads
`GET /api/settings/customers/` every time it opens, so it picks up the latest
saved store value:

1. While the request is in flight the limit field is disabled and a hint reads
   **"Loading the store default…"**; wait for it to finish.
2. The field then shows the store amount. In the example below, the store
   default is 1250.5.
3. Type a different amount if this customer needs one. The amount you leave in
   the field when you select **Create customer** is the one saved on that
   customer.

![New customer form with the store default pre-filled in the limit field](images/new-customer-prefilled-limit.png)

![The same form after the limit is overridden to 900 for this customer](images/new-customer-limit-override.png)

The default is copied into the customer at create time and is never re-read:

- changing the Settings value does not touch existing customers;
- **Edit** opens a customer with their own saved limit, not the store default;
- credit enforcement at invoicing still reads each customer's own limit,
  unchanged by this setting.

**Unset, zero, and load failures.** A fresh install starts at **0**, and a
missing or corrupt setting row is also read as 0 — `0` is a valid value meaning
"no credit allowed", not an error. If the form's `GET` fails, the field starts
from 0 with the hint **"Could not load the store default; starting from 0."**
and the form still saves; type a limit if you want one. If the Settings tab's
`GET` fails, the tab hides its form and offers **Try again** so an unknown saved
value cannot be overwritten.

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| "Enter an amount between 0 and 9999999999.99." | The value is empty, not a plain decimal number, negative, or above the customer field's maximum. Exponents (`1e3`), `$500`, and `-1` are rejected. | Enter a decimal such as `1250.5`. |
| "Enter an amount with at most 2 decimal places." | More than two fraction digits; trailing zeros do not count. | Enter `1250.50` or `1250.5`, not `1250.555`. |
| "Failed to load customer settings. The default of 0 is used until they load." plus **Try again** | The initial `GET` failed — commonly because the backend route is not deployed yet (`/api/settings/customers/` is behind the same session auth as the rest of the API). The form is hidden so an unknown saved value cannot be overwritten. | Select **Try again**. If it keeps failing, check that the API service serves `GET /api/settings/customers/`. |
| Save shows an error instead of "Customer settings saved." | Validation blocked the request, you lack manager/admin authority, or the `PATCH` failed. | Correct the value or ask a manager/admin to save it. |
| New customer limit field is disabled with "Loading the store default…" | The form is still reading the store setting on open. | Wait a moment; the field enables when the read finishes. You can type a value as soon as it is enabled. |
| New customer limit is 0 with "Could not load the store default; starting from 0." | The form could not read `GET /api/settings/customers/`. The default is advisory, so the form stays usable. | Type the customer's limit if it should not be 0, then create the customer. If this keeps happening, check that the API serves `GET /api/settings/customers/`. |
| A customer's Edit form shows a different limit from Settings | Edit mode opens the customer's saved limit; the store default is only for new customers. | Nothing to fix. Change the customer's own limit here if needed. |
| New customers still start from the old limit | The form reads the default when it opens, not when the Settings page saves. | Reopen **New customer**; check `GET /api/settings/customers/`. |

## Developer reference

### Customer settings API (contract)

| Method | Permission | Request body | Response |
|---|---|---|---|
| `GET /api/settings/customers/` | any authenticated role | — | `{"default_on_account_limit": <number>}` |
| `PATCH` / `PUT /api/settings/customers/` | manager/admin | `{"default_on_account_limit": <number or numeric string>}` | same shape, echoing the stored value |

Accepted values are finite numbers or numeric strings from `0` to
`9999999999.99` inclusive with at most two fraction digits; trailing zeros are
allowed and booleans are not. The response value is a JSON number (`1250.5`),
not a DRF decimal string (`"1250.50"`). Validation runs before any write, so an
invalid request persists nothing, and unknown keys are rejected to prevent mass
assignment.

| Case | Status | Body |
|---|---|---|
| Missing `default_on_account_limit` | 400 | `{"default_on_account_limit": ["This field is required."]}` |
| Non-numeric, negative, over the maximum, boolean, non-finite, or more than 2dp | 400 | `{"default_on_account_limit": ["Enter an amount between 0 and 9999999999.99."]}` or `["Enter an amount with at most 2 decimal places."]` |
| Unknown key or non-object body | 400 | `{"detail": "..."}` |
| Not signed in | 401 | authentication error |
| Non manager/admin write | 403 | `{"detail": "Only managers and admins can access this resource."}` |

### Source map

- `frontend/src/customerSettings.ts` — parsing, validation messages, canonical
  formatting, and the `0` fallback used by the Settings tab and the New Customer
  default.
- `frontend/src/CustomersPage.tsx` — the New Customer form reads
  `GET /api/settings/customers/` each time it opens, pre-fills the limit field
  with the store default, leaves it disabled while that load is in flight, and
  starts from `0` (with a hint) when the load fails. Edit mode keeps the
  customer's own limit.
- `frontend/src/SettingsPage.tsx` — the Customers tab: load with
  loading/load-failed/retry, Save/Cancel, error and success notices, and the
  dirty flag that feeds the existing unsaved-changes guard.
- `frontend/tests/unit/customerSettings.test.ts` — parsing/formatting/fallback
  rules.
- `frontend/tests/customers.spec.ts` — New Customer pre-fill end-to-end against
  a mocked endpoint (configured default, user override, absent setting, load
  failure, loading state).
- `frontend/tests/settings-customers.spec.ts` — the tab end-to-end against a
  mocked endpoint (load, save, validation, cancel, load failure, save failure,
  unsaved-changes guard).
- Backend: `backend/business/services.py` (key `default_on_account_limit`,
  `Decimal('0')` fallback, bounds, `get_`/`set_default_on_account_limit`),
  `backend/business/views.py` (`customer_settings_view`),
  `backend/business/settings_urls.py`, and migration `business.0005` seeding the
  row — mirroring `default_target_margin_percent`. The customer's own limit is
  the `credit_limit` field on the `Customer` model.
