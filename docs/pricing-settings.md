# Pricing settings and derived retail price

The **default target margin** is one store-wide percentage. A manager or admin
sets it once in **Settings → Pricing**; the new-stock-product form pre-fills
each product's **Markup margin (%)** from it. For a **stock** product, the
retail price is not entered on the product: you can type it when you
**receive stock**, or leave it blank and have it **derived** from the received
unit cost and the product's margin. Supplier and cost likewise belong to the
receiving transaction, not to the stock catalog record.

A **non-stock** product has no receiving flow. Its Unit Cost and Selling Price
are entered directly on the product form and the margin is not used to derive
them; see [Pricing a non-stock product](non-stock-pricing.md).

For the release note, see [CHANGELOG.md](../CHANGELOG.md).

## Contents

- [Where do I set the default margin?](#where-do-i-set-the-default-margin)
- [How is the value saved?](#how-is-the-value-saved)
- [How is the retail price calculated?](#how-is-the-retail-price-calculated)
- [Worked examples](#worked-examples)
- [Troubleshooting](#troubleshooting)
- [Developer reference](#developer-reference)

## Where do I set the default margin?

1. Open **Settings** and select the **Pricing** tab. Settings has five tabs:
   **Store**, **Pricing**, **Customers**, **Backup**, and **Appearance**;
   Pricing is the second one. (Customer defaults live on the **Customers** tab —
   see [Customer settings](customer-settings.md).)
2. Set **Default target margin (%)**. A fresh install starts at **15**.
3. Select **Save**. You should see **"Pricing settings saved."**

The input accepts a number from **0** to **100** inclusive, with at most **two
decimal places**. `15`, `18.5`, `0`, and `100` are valid. `15.500` is accepted
as `15.5` because trailing zeros are not extra precision. A saved `100` is
valid; a product with that margin simply gets no markup — see
[How is the retail price calculated?](#how-is-the-retail-price-calculated).
**Cancel** discards an edit and restores the last saved value. An unsaved
margin edit raises the same leave-page warning as the Store and Backup tabs.

Only managers and admins can open Settings and save the margin. Cashiers do not
see the tab. Cashiers also do not see the margin field on the products page
(manager/admin only for pack mapping), but they see the product's retail price
on the inventory table.

## How is the value saved?

When you open the tab, the page reads `GET /api/settings/pricing/` and fills the
input with the configured number. It shows `15` while that request is in
flight, so a fresh install never shows an empty field. Selecting **Save** sends
a `PATCH` with a JSON number:

```json
{ "default_target_margin_percent": 18.5 }
```

The value shown afterwards comes from the server's response — the value that
will be used on the next load — not from what you typed. Reading the setting is
allowed for every signed-in role because the product form needs the margin;
changing it is manager/admin-only.

The value is stored in the `business` app's `AppSetting` table under the key
`default_target_margin_percent`. A migration seeds it to `15` on a fresh
install. If the row is missing or corrupt (for example, hand-edited in the
database), reads fall back to `15` rather than failing.

If the initial read fails, the tab hides the form and shows the error plus a
**Try again** button instead of an editable input. This is deliberate: an
unknown saved margin must not be silently overwritten by a save. The product
form behaves differently because the margin is only a default — a failed read
there keeps the `15%` fallback and leaves the form usable.

## How is the retail price calculated?

A **stock** catalog record carries **no supplier, cost, or price input**. Those
facts arrive with the stock:

1. Open **Inventory**, choose **Receive stock** for a product, and record the
   **Supplier**, **Unit cost**, **Quantity**, **Received date**, **Reference /
   document no.**, and optional **Lot / batch number**. The **retail price**
   input is optional and starts blank.
2. The receipt stores the batch, its unit cost and the typed retail price (if
   any), then increases on-hand and sets:
   - `Product.cost` = the received unit cost;
   - `Product.price` = the typed retail price when one was entered, otherwise
     `unit_cost / (1 - markup_margin / 100)`.
3. The retail price shown on the Inventory table and used to default sale
   prices is that value. It is read-only through the product API.
   The Receive dialog shows a read-only **Suggested price** helper that updates
   as you type a unit cost; it is advice and never fills the input. See
   [New suppliers and the retail price when receiving stock](receive-supplier-and-price.md).

A typed price is saved verbatim on the receipt line and becomes `Product.price`
even when it is `0` or below cost. Changing a product's **Markup margin (%)**
later re-derives `price` from the last received cost immediately, replacing a
previously typed price.

With a blank retail price, for a unit cost `C` and the product's margin `m` in
percent:

```text
price = C / (1 - m / 100)
```

The margin is a **gross margin on the selling price**, not a markup on cost:
at 15%, a cost of `100.00` yields `117.65`, because 15% of `117.65` is the
`17.65` gross profit. The result is rounded to two decimal places (the currency
minor unit), half away from zero.

A margin of **100 or more** would divide by zero, so the price falls back to the
unit cost itself (zero markup) instead of failing the receipt. Negative margins
are treated the same way.

Receiving `0.00` as a unit cost is allowed and, with a blank retail price,
derives a `0.00` price; a product that has never been received has a `0.00`
price until its first receipt.

## Worked examples

These examples assume the receipt leaves **retail price** blank. A typed price
bypasses the formula and is saved verbatim.

| Unit cost | Margin | Calculation | Derived price |
|---|---|---|---|
| 100.00 | 15% (default) | 100 ÷ 0.85 = 117.647… | `117.65` |
| 100.00 | 10% | 100 ÷ 0.90 = 111.111… | `111.11` |
| 100.00 | 25% | 100 ÷ 0.75 = 133.333… | `133.33` |
| 100.00 | 0% | 100 ÷ 1.00 = 100 | `100.00` |
| 8.00 | 18.5% (configured) | 8 ÷ 0.815 = 9.816… | `9.82` |
| 9.25 | 15% | 9.25 ÷ 0.85 = 10.882… | `10.88` |
| 12.34 | 15% | 12.34 ÷ 0.85 = 14.518… | `14.52` |
| 0.00 | any usable margin | 0 ÷ (1 − m/100) = 0 | `0.00` |
| 12.00 | 100% (no markup) | 100% is unusable → cost | `12.00` |

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| "Enter a number between 0 and 100." | The value is empty, not a plain decimal number, or outside 0–100. Exponents (`1e2`), hex (`0x10`), and `15%` are rejected. | Enter a decimal such as `18.5`. |
| "Enter a percentage with at most 2 decimal places." | More than two fraction digits; trailing zeros do not count. | Enter `15.5`, not `15.555`. |
| "Failed to load pricing settings. The default of 15% is used until they load." plus **Try again** | The initial `GET` failed, so the form is hidden to protect an unknown saved value. | Select **Try again**. If it keeps failing, check the API service. |
| Save shows an error instead of "Pricing settings saved." | Validation blocked the request, you lack manager/admin authority, or the `PATCH` failed. | Correct the value or ask a manager/admin to save it. |
| The margin field on a new product still shows an old default after Settings changed | The form pre-fills the margin once, when it loads; a form that is already open keeps the value it started with. | Reopen **New product**. If it still differs, check `GET /api/settings/pricing/`. |
| The margin field starts at `15` though Settings holds another value | The product form could not read the settings, or the saved value is unusable. | Check `GET /api/settings/pricing/`. |
| A product shows a `0.00` retail price | For a stock product, it has never been received, the receipt had a zero unit cost with a blank retail price, or a retail price of `0` was typed. For a non-stock product, its selling price was left blank or set to `0.00`. | For stock, receive stock with the intended unit cost and retail price. For non-stock, edit its **Selling Price**; see [Pricing a non-stock product](non-stock-pricing.md). |
| The retail price changed after a receipt | The receipt carried a typed retail price, or it was blank and the price was derived from the latest unit cost and margin. A margin change also re-derives the price. | Check the receipt's **retail price** and **Markup margin (%)**; change the margin to adjust a derived price. |
| A receipt was rejected with "unit_cost: This field is required." | The catalog no longer stores a cost to fall back to. | Enter the unit cost at receive time. |

## Developer reference

### Pricing settings API

| Method | Permission | Request body | Response |
|---|---|---|---|
| `GET /api/settings/pricing/` | any authenticated role | — | `{"default_target_margin_percent": <number>}` |
| `PATCH` / `PUT /api/settings/pricing/` | manager/admin | `{"default_target_margin_percent": <number or numeric string>}` | same shape, echoing the stored value |

Accepted values are finite numbers or numeric strings from `0` to `100`
inclusive with at most two fraction digits; trailing zeros are allowed and
booleans are not. The response value is a JSON number (`15`), not a string
(`"15.00"`) or a DRF decimal string. Validation runs before any write, so an
invalid request persists nothing, and unknown keys are rejected to prevent
mass assignment.

| Case | Status | Body |
|---|---|---|
| Missing `default_target_margin_percent` | 400 | `{"default_target_margin_percent": ["This field is required."]}` |
| Non-numeric, out of range, boolean, non-finite, or more than 2dp | 400 | `{"default_target_margin_percent": ["Enter a number between 0 and 100."]}` or `["Enter a percentage with at most 2 decimal places."]` |
| Unknown key or non-object body | 400 | `{"detail": "..."}` |
| Not signed in | 401 | authentication error |
| Non manager/admin write | 403 | `{"detail": "Only managers and admins can access this resource."}` |

On a fresh install the migration `business.0004` seeds the
`AppSetting` row with `15`. `backend/business/services.py` reads and validates
it and falls back to `Decimal('15')` when the row is missing or corrupt;
`backend/business/views.py` exposes the endpoint under `/api/settings/`.

### Receiving and derived pricing

| Method | Permission | Body |
|---|---|---|
| `POST /api/products/{id}/receive/` | any authenticated role | `supplier` (required PK), `unit_cost` (required, ≥ 0), `quantity`, `received_at?`, `reference?`, `lot_number?`, `note?`, `price?` (nullable decimal, 0..9,999,999,999.99, 2dp) |
| `GET /api/products/{id}/lots/` | any authenticated role | — returns received lots in FIFO order with `remaining`, `unit_cost`, `received_at`, `lot_number`, `lot_identity` |

A supplied `price` is stored on the receipt line and becomes `Product.price`
verbatim; omitting it or sending `null` keeps `Product.price` derived from the
received unit cost and the product's margin. For a stock product, the catalog API
(`/api/products/`) returns `cost` and `price` **read-only**: values submitted
for them are ignored. A non-stock product instead takes its optional `cost`
and explicit `price` from the catalog API; see
[Pricing a non-stock product](non-stock-pricing.md). `Product.supplier` no
longer exists.

### Calculation source

- `backend/products/pricing.py` — `price_from_cost(unit_cost, margin)`; the
  gross-margin formula with half-up rounding and the zero-markup fallback for
  margins outside `0 ≤ m < 100`. Used when a receipt has no retail price.
- `backend/products/views.py` — the receive action accepts an optional `price`
  and writes the receipt, line, lot, movement and the resulting `cost`/`price`
  atomically; the serializer makes catalog `cost`/`price` read-only and
  re-derives `price` when the margin changes.
- `frontend/src/retailPrice.ts` — parsing of the receive dialog's retail price
  and the half-up suggested-price helper.
- `frontend/src/pricingSettings.ts` — parsing, validation messages, and the
  `15` fallback for the Settings tab and the product form's margin default.
- `frontend/src/ProductPage.tsx` — loads the margin default; the catalog form
  exposes only name, category, margin, min stock, pack mapping, and status.
