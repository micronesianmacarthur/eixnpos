# Pricing a non-stock product

This guide is for a manager or admin adding or editing a product that is not
held in stock — for example a utility token that is fulfilled on demand or a
service charge. It explains where to enter such a product's cost and price,
what a blank field means, and how to show zero markup without mixing the fee
into the item's price.

A **non-stock** product has no receiving flow: receiving stock is rejected with
`Non-stock products cannot receive stock.` Its cost and price are entered
directly on the product form instead of being derived from a delivery. Stock
products are unchanged: their cost and price still come from receiving and the
markup margin, and they are still read-only in the catalog API. See
[Receiving stock and FIFO inventory valuation](inventory-receiving-fifo.md) for
stock products.

## Contents

- [When do these fields apply?](#when-do-these-fields-apply)
- [How do I price a non-stock product?](#how-do-i-price-a-non-stock-product)
- [Blank cost or zero cost?](#blank-cost-or-zero-cost)
- [Example: utility token plus a separate service fee](#example-utility-token-plus-a-separate-service-fee)
- [What messages can I see?](#what-messages-can-i-see)
- [What happens after I sell the item?](#what-happens-after-i-sell-the-item)
- [Developer reference](#developer-reference)
- [Related documentation](#related-documentation)

## When do these fields apply?

Open **Inventory**, then choose **New product** or **Edit product**. Only
managers and admins can edit products. Tick **Non-stock product** in the product
form: the **Margin & stock** section and the receiving note are replaced by a
**Pricing** section with two fields:

| Field | Required | Meaning |
| --- | --- | --- |
| **Unit Cost** | no | What you pay for one unit. Leave it blank when there is no cost to record. |
| **Selling Price** | no | The amount charged to the customer. It starts at `0.00`; a blank field saves as `0.00`. |

Both fields show a `$` prefix and accept up to two decimal places. A whole
number is displayed as `5.00` when you move out of the field. The form no longer
shows **Markup margin (%)** or **Min stock** for a non-stock product: the
selling price is set directly, not derived from cost and margin. Clearing the
**Non-stock product** checkbox brings back the stock form and hides these two
fields.

## How do I price a non-stock product?

1. Open **Inventory** and choose **New product** (or edit an existing product).
2. Tick **Non-stock product**. A **Pricing** section appears.
3. In **Unit Cost**, enter the cost per unit, or leave it blank if there is no
   cost to record. Enter `0` only when you want to record a genuine zero cost.
4. In **Selling Price**, enter the price the customer pays. Leave `0.00` for a
   free item.
5. Save the product. Invalid amounts show an inline error and stop the save;
   a valid save returns to Inventory as usual.

There is no check that the selling price is above the unit cost. A price below
cost is saved as entered and gives negative gross profit.

## Blank cost or zero cost?

Both are accepted, but they mean different things:

| What you enter | Stored as | Use it when | Effect on reports |
| --- | --- | --- | --- |
| Blank **Unit Cost** | no cost recorded (`null`) | You do not track a cost for this item, such as a pure service charge. | The sale line has no cost snapshot; cost of goods counts `0.00` and the line is listed as missing a cost. |
| `0.00` **Unit Cost** | an explicit `0.00` | The item is free to source and you want to record that fact. | The sale line snapshots `0.00`; cost of goods is `0.00` and the line is not missing a cost. |
| Blank or `0.00` **Selling Price** | `0.00` | The item is free to the customer. | The sale line price is `0.00`. |

The same distinction applies when editing: saving a **Unit Cost** as blank
clears a previously recorded cost; saving `0.00` replaces it with a real zero.
Changing a product's cost or price later does not rewrite sale lines that were
already created.

## Example: utility token plus a separate service fee

The T23 scenario is two non-stock products, not one product with a fee added to
its price:

1. Create **Utility Token**: tick **Non-stock product**, set **Unit Cost** to
   `5.00` and **Selling Price** to `5.00`. The two amounts are equal, so markup
   on this item is zero.
2. Create **Service Fee** as a separate non-stock product: leave **Unit Cost**
   blank (or enter `0.00` if you want an explicit zero cost) and set **Selling
   Price** to `1.00`.
3. At the till, add both products to the sale. The customer is charged `6.00`
   in total. The token contributes `5.00` cost and `5.00` price, the fee
   contributes `1.00` price and no cost, so gross profit on the two lines is
   `1.00`.

The form's hint states this rule in one short note: price is set directly, not
derived from cost; for zero markup enter the same amount as unit cost, and add
a separate product for a service fee. There is no service-fee field on the
token product and no automatic fee calculation.

## What messages can I see?

Messages appear under the field that is wrong and in the form's error banner.
The save does not happen while a pricing field is invalid.

| Message | Cause | What to do |
| --- | --- | --- |
| `Enter a unit cost (0 or greater), or leave it blank.` | The **Unit Cost** text is not a plain non-negative decimal number. | Enter a plain amount such as `5.00`, or clear the field. |
| `Enter a selling price (0 or greater), or leave it blank.` | The **Selling Price** text is not a plain non-negative decimal number. | Enter a plain amount such as `5.00`, or clear the field for a free item. |
| `Enter a unit cost with at most 2 decimal places, or leave it blank.` / `Enter a selling price with at most 2 decimal places, or leave it blank.` | More than two digits after the decimal point. Trailing zeros count here. | Enter `1.23`, not `1.230`. |
| `Enter a unit cost of 9,999,999,999.99 or less.` / `Enter a selling price of 9,999,999,999.99 or less.` | The amount exceeds the currency limit. | Enter an amount within the limit. |
| `Fix the highlighted pricing fields before saving.` | You tried to save while a pricing field showed one of the errors above. | Correct the highlighted field, then save again. |
| `Name is required.` | The product's **Name** is empty. | Enter a name. |
| `Failed to save product` (or an API error message) | The product request failed, for example the session expired or the API rejected the payload. | Read the message, correct the input or sign in again, then retry. |
| `Non-stock products cannot receive stock.` | You tried to use **Receive** on a non-stock product. | Price the product on the product form instead. |

The amount inputs are number fields: a browser may refuse non-numeric text or
show its own hint before the form's message appears. Negative amounts, excess
precision and oversized amounts are checked by the form and block the save.

## What happens after I sell the item?

Non-stock lines are not put through stock checks, FIFO consumption, receiving
lots or stock movements. When a line is added, it snapshots the product's
values: the unit price comes from **Selling Price**, and the unit cost comes
from **Unit Cost** (`null` when it was left blank). Changing the catalog price
later does not restate old sales. Reports use the sale-time snapshot for cost
of goods and gross profit.

## Developer reference

The existing `Product.cost` and `Product.price` columns carry these values;
no new sale-line fields are needed. `Product.cost` is nullable
(migration `products.0009_non_stock_unit_cost`): `null` means "no cost
recorded", distinct from `0.00`.

| Request | Non-stock product | Stock product |
| --- | --- | --- |
| `POST /api/products/` with `non_stock: true` | `cost` accepted (optional decimal or `null`); `price` accepted (optional decimal or `null`) | Not applicable |
| `PATCH /api/products/{id}/` | `cost`/`price` stored verbatim; `cost: null` clears a recorded cost | `cost`/`price` ignored, even if the submitted value is invalid |
| `GET /api/products/{id}/` | Returns `cost` (`null` when blank) and `price` | Returns derived values |
| `POST /api/products/{id}/receive/` | 400 `Non-stock products cannot receive stock.` | Unchanged |

Blank inputs are resolved before validation: `cost` as `""`, `null` or omitted
becomes `null` on create; `price` as `""`, `null` or omitted becomes `0.00`.
Omitted `cost` on an update leaves the stored value alone. A negative value,
more than two decimal places, a value above `9,999,999,999.99`, or a
non-numeric value returns a field-level 400 naming `cost` or `price`, and no
product is written. There is no cross-field check between cost and price.
`markup_margin` may still be sent for a non-stock product, but it is never used
to derive or overwrite its explicit price.

Sources: `backend/products/views.py` (`ProductSerializer`),
`backend/products/models.py`, `frontend/src/ProductPage.tsx` and
`frontend/src/retailPrice.ts` (inline messages), `backend/sales/services.py`
and `backend/sales/models.py` (sale-line snapshot), and
`backend/sales/summary.py` (`missing_cost_lines`).

## Related documentation

- [Pricing settings and derived retail price](pricing-settings.md) — the
  store-wide margin and how stock products are priced on receipt.
- [Receiving stock and FIFO inventory valuation](inventory-receiving-fifo.md) —
  where the stock product form's limits come from.
