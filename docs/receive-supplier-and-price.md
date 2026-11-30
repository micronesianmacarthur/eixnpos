# New suppliers and the derived retail price when receiving stock

This guide is for a manager or admin recording a delivery in **Inventory**. It
covers the two controls added to the **Receive stock** dialog: the **+ New**
button that creates a supplier without leaving the dialog, and the read-only
**Retail price (derived)** value. For the full receipt, lots and FIFO costing,
see [Receiving stock and FIFO inventory valuation](inventory-receiving-fifo.md).
For the margin formula and the store-wide default, see
[Pricing settings and derived retail price](pricing-settings.md).

The screenshots below are cropped from a UI test run with an admin account.

## Contents

- [Before you start](#before-you-start)
- [Create a supplier from the Receive dialog](#create-a-supplier-from-the-receive-dialog)
- [What happens after you create a supplier](#what-happens-after-you-create-a-supplier)
- [Name rules and error messages](#name-rules-and-error-messages)
- [The derived retail price on the Receive dialog](#the-derived-retail-price-on-the-receive-dialog)
- [Unit cost and quantity checks](#unit-cost-and-quantity-checks)
- [Troubleshooting](#troubleshooting)
- [Developer reference](#developer-reference)

## Before you start

- You must be signed in as a **manager** or **admin**. Cashiers do not see the
  **Receive** button in Inventory, so they cannot open the dialog, the **+ New**
  button or the inline supplier modal. They can still see the derived retail
  price in the Inventory table.
- The **Supplier** dropdown lists active suppliers only. An inactive supplier
  cannot be selected for a receipt.
- The supplier list loads each time you open the dialog. Wait for
  **Loading suppliers...** to finish: **+ New** and **Confirm receive** are
  disabled while it loads or if the load failed.

## Create a supplier from the Receive dialog

1. In **Inventory**, select **Receive** in the product's row.
2. In the dialog, next to the **Supplier** dropdown, select **+ New**. The
   **New supplier** modal opens on top of the receive dialog.

   ![The inline New supplier modal on the Receive stock dialog](images/receive-new-supplier.png)

3. Enter the **Supplier name** and select **Create supplier**. While the request
   runs, the button reads **Creating...** and both dialogs stay open; **Cancel**
   and the close controls are disabled until the response arrives.
4. On success, the modal closes. Continue filling in the receipt and select
   **Confirm receive** when it is ready.

The modal is create-only and asks for the name alone. It has a 200-character
limit; contact details can be added later on the **Suppliers** page. Selecting
**Cancel**, the **×**, `ESC`, or the backdrop closes the modal without creating
a supplier. `ESC` closes the supplier modal first; press it again to close the
receive dialog.

## What happens after you create a supplier

- The new supplier is added to the **Supplier** dropdown and **automatically
  selected** in it. It is active, so it is available for this and later
  receipts.
- Focus returns to the **Supplier** dropdown with the new option revealed.
- The rest of the receive form is untouched: quantity, unit cost, received
  date, reference, lot number and note keep the values you already entered.
- The receipt uses the new supplier when you confirm; you do not need to reopen
  the dialog. If a supplier was created elsewhere while the dialog was open,
  reopening the dialog reloads the list.

![Receive stock dialog with the new supplier selected and the derived retail price](images/receive-derived-price.png)

## Name rules and error messages

The modal checks the name before sending it; the API checks it again. A red
alert in the modal shows the first error.

| Case | What you see | What happens |
| --- | --- | --- |
| Empty or spaces only | `Supplier name is required.` | No request is sent; nothing is saved. |
| Name matches an existing supplier, ignoring case and surrounding spaces | `A supplier with this name already exists.` | No request is sent from the loaded list. If two people create the same name at once, the server returns the same error. |
| More than 200 characters | `Supplier name must be 200 characters or fewer.` | The input stops at 200 characters; the API rejects a longer value. |
| Server rejects the request | The API error, for example `Failed to create supplier` | The modal stays open with your name still in the field so you can correct it. |

Leading and trailing spaces are removed: entering `  Acme Supplies  ` saves
`Acme Supplies`. Uniqueness is case-insensitive, so `Acme`, `acme` and
` ACME ` are the same supplier. If the supplier list has not loaded yet, the
client-side duplicate check cannot run; the server still rejects a duplicate.

## The derived retail price on the Receive dialog

**Retail price (derived)** is a read-only value, not an input. The receive form
never sends a price. The server derives and saves the price from the received
unit cost and the product's **Markup margin (%)** when the receipt is confirmed.

- With an empty **Unit cost**, the dialog shows the product's current price
  (`$0.00` for a product with no receipts).
- As you type a valid unit cost, the preview updates to the price that will be
  saved. The hint below it reads `Unit cost + <margin>% markup. Saved with the
  receipt.` (for example, `15%`).
- With an invalid unit cost, the preview shows `—` until you correct it.
- Values are formatted as USD with two decimals and the `en-US` thousands
  separator, for example `$117.65`. The Inventory table uses the same format.

The calculation is `price = unit_cost / (1 - margin / 100)`, rounded to cents
half away from zero. The margin is a **gross margin on the selling price**, not
a markup added to cost: at 15%, a unit cost of `100.00` gives `117.65`. A saved
margin of 100 or a negative margin falls back to `price = unit_cost`; a unit
cost of `0.00` derives `0.00`. A product that has never been received stays at
`0.00` until its first receipt. Worked examples and the margin setting live in
[Pricing settings and derived retail price](pricing-settings.md).

**Why is there no editable price field?** The receiving contract derives the
price; no endpoint accepts a manual retail price. To change a product's price,
change its **Markup margin (%)** (which re-derives the price from the last
received cost) or receive stock again at a different unit cost. The dialog's
preview is a local calculation and is not itself saved.

**Who can change it?** Only managers and admins can open the receive dialog.
Reading the price is allowed for every signed-in role in the Inventory table;
writing it is possible only through a receipt or a margin change, never by
typing into a price field.

## Unit cost and quantity checks

The dialog validates these before sending a request; the API applies the same
limits.

| Field | Rule | Message when it fails |
| --- | --- | --- |
| **Supplier** | Required, chosen from the loaded active suppliers | `Select the supplier who delivered this stock.` |
| **Quantity to receive** | Whole number from 1 to 1,000,000 | `Enter a whole number of units between 1 and 1,000,000.` |
| **Unit cost** | Required plain decimal, 0 to 9,999,999,999.99, at most 2 fraction digits | `Enter the unit cost of the received stock.`, `Enter a unit cost (0 or greater).`, `Enter a unit cost with at most 2 decimal places.`, or `Enter a unit cost of 9,999,999,999.99 or less.` |

Exponents (`1e3`), hex (`0x10`), `15%`, signs and negative values are not valid
unit costs. Trailing zeros do not add precision: `1.230` is accepted as `1.23`.
`0.00` is valid and derives a `0.00` price. The other receipt fields
(**Received date**, **Reference / document no.**, **Lot / batch number** and
**Note**) are optional; see the [receiving guide](inventory-receiving-fifo.md#receive-stock).

On **Confirm receive**, the receipt, its lot and the derived `cost`/`price` are
saved together. If anything fails, no stock is added and the dialog shows the
error. Concurrent receipts on the same product return `409` with
`Stock changed concurrently; please retry.`; retry after the other receipt
finishes.

## Troubleshooting

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| `Supplier name is required.` | The name was empty or whitespace only. | Enter a name and select **Create supplier** again. |
| `A supplier with this name already exists.` | The name matches a loaded supplier ignoring case and spaces, or another create won the race. | Choose the existing supplier from the dropdown, or use a different name. |
| `Loading suppliers...` never ends, or the dialog shows a supplier error with **Try again** | The supplier list request failed. | Select **Try again**. Receiving stays blocked until the list loads. |
| `The supplier list is still loading. Try again in a moment.` | **Confirm receive** was submitted before the list arrived. | Wait for loading to finish, then confirm again. |
| `The supplier list could not be loaded. Use Try again before receiving stock.` | The list request failed and a receipt was attempted. | Select **Try again**, choose a supplier, then confirm. |
| `Failed to create supplier` or another API message | Session expired, server error, or a rule the client did not catch. The modal stays open so nothing is lost. | Check your sign-in, correct the name if needed and retry; ask an admin if access changed. |
| The new supplier is not in the dropdown | The dialog was opened before the supplier was created elsewhere. | Close and reopen **Receive stock** to reload the list. |
| `Supplier does not exist.` | The selected supplier id is no longer available. | Reopen the dialog and select an active supplier. |
| **Retail price (derived)** shows `—` | The unit cost is blank-invalid (letters, a sign, too many decimals) while being typed. | Enter a plain decimal such as `4.50`. |
| The saved price differs from the preview | The product's margin changed, or the receipt used a different unit cost. | Check **Markup margin (%)** on the product and the unit cost on the receipt; see [the pricing guide](pricing-settings.md). |
| A manager wants to type a price during receiving | Retail price is derived by contract; there is no manual price input or endpoint. | Change the product's margin or receive at a different unit cost. |

## Developer reference

### Supplier endpoints

| Method | Path | Permission | Body / result |
| --- | --- | --- | --- |
| `GET` | `/api/suppliers/` | any authenticated role | Plain JSON array (no pagination); the receive dialog filters to `active !== false` client-side. |
| `POST` | `/api/suppliers/` | any authenticated role | `{"name": "...", "active": true}` → `201` full object; `400` field errors. |
| `POST` | `/api/products/{id}/receive/` | any authenticated role | `supplier` (PK), `unit_cost`, `quantity`, optional `received_at`, `reference`, `lot_number`, `note`. No price field is accepted. |

Manager/admin is a **UI gate** on the Receive dialog, not an API permission on
these endpoints. A request without a session is rejected (HTTP `403` with DRF
session authentication in this app).

The inline modal sends only `name` and `active`; name is trimmed and must be
unique case-insensitively. Errors are field-shaped. Examples from the backend
test suite:

```json
POST /api/suppliers/  {"name": "  Acme Supplies  "}
→ 201 {"id": 7, "name": "Acme Supplies", "contact_name": "", "email": "",
      "phone": "", "address": "", "notes": "", "active": true,
      "created_at": "..."}
```

```json
POST /api/suppliers/  {}
→ 400 {"name": ["Supplier name is required."]}

POST /api/suppliers/  {"name": "ACME SUPPLIES"}
→ 400 {"name": ["A supplier with this name already exists."]}

POST /api/suppliers/  {"name": "Acme Supplies", "email": "not-an-email"}
→ 400 {"email": ["Enter a valid email address."]}
```

The `id` and `created_at` values above come from a test database and will
differ in your store. Comparison is ASCII case-insensitive (`Lower(name)`):
names differing only in ASCII case or surrounding spaces collide; non-ASCII
case pairs are not treated as duplicates. Migration `suppliers.0002` trims
existing names, suffixes case-insensitive duplicates, and adds a functional
unique index on `Lower(name)`; an `IntegrityError` from a concurrent create is
returned as the same `400` name error.

### Receive response and price persistence

The dialog submits no `price` / `retail_price`. With a 15% margin, a receipt of
3 units at `100.00` returns the value the server just persisted:

```json
POST /api/products/1/receive/
{"supplier": 1, "quantity": 3, "unit_cost": "100.00"}
→ 201 {"cost": "100.00", "price": "117.65", "markup_margin": "15.00", ...}
```

A client-supplied `price` or `retail_price` is ignored: in the tested example a
submitted `999.99` at a 10% margin still produced `price: "11.11"`.
`Product.cost` and `Product.price` are read-only on the catalog API; the only
writers are a successful receive and a margin update, which re-derives the
price from the last received cost.

### Source files

- `frontend/src/InventoryPage.tsx` — receive dialog, inline supplier modal,
  list loading, duplicate check, auto-select and focus return.
- `frontend/src/retailPrice.ts` — unit-cost parsing and the half-up derived
  price preview; `frontend/tests/inventory.spec.ts` covers the UI rules.
- `backend/suppliers/views.py` and `backend/suppliers/models.py` — supplier
  validation and case-insensitive uniqueness.
- `backend/products/views.py` and `backend/products/pricing.py` — receive
  payload, persisted price and the gross-margin formula.
