# Receiving stock and FIFO inventory valuation

This guide is for a manager recording a delivery in the Inventory screen and
for a developer using the inventory API. It explains where product facts live
now, how to receive a batch, how that batch is consumed when stock leaves, and
what the numbers in COGS and stock valuation mean.

Creating a product defines a **catalog item** only. It creates no stock. Stock
enters through a **receipt**, which records the supplier, unit cost and batch
identity for that delivery; sales and other issues consume those batches
**first-in, first-out (FIFO)**. For the margin formula and Settings, see
[Pricing settings and derived retail price](pricing-settings.md). For the
original design record, see
[Design: Decouple catalog definition from receiving, add FIFO costing](designs/catalog-receiving-fifo-design.md).

## Contents

- [What a product form can and cannot set](#what-a-product-form-can-and-cannot-set)
- [Receive stock](#receive-stock)
- [View a product's lots](#view-a-products-lots)
- [How FIFO consumption works](#how-fifo-consumption-works)
- [Worked example: two receipts, one sale](#worked-example-two-receipts-one-sale)
- [Other movements that use lots](#other-movements-that-use-lots)
- [Troubleshooting](#troubleshooting)
- [Developer reference](#developer-reference)
- [Migration and upgrade notes](#migration-and-upgrade-notes)

## What a product form can and cannot set

**New product** and **Edit product** ask for catalog facts only:

- Name (required) and Category (required)
- Markup margin (%) — pre-filled from **Settings → Pricing** on a new product
- Min stock
- Pack mapping (Unit product and Units per pack; manager/admin only)
- Active and Non-stock

Supplier, Cost, Retail price, the Suggested price hint and Initial stock are
**not on the stock product form**. For a stock product the API returns `cost`
and `price` as read-only derived values; sending them on create or update has
no effect. `Product.supplier` no longer exists — the supplier of a batch is
stored on its receipt. A stock product with no receipts has a `0.00` price
until its first receipt.

**Non-stock products are different:** ticking **Non-stock product** replaces
the margin and stock fields with an optional **Unit Cost** and an explicit
**Selling Price**, entered on the product form because there is no receiving
flow. See [Pricing a non-stock product](non-stock-pricing.md) for the fields,
blank-versus-zero rules, and validation messages.

If you need to put stock on hand, use **Receive stock** below. There is no
create-time shortcut for initial stock.

## Receive stock

1. Open **Inventory** and find the product. Select **Receive** in that row.
   Only managers and admins see the button; non-stock products cannot receive.
2. Fill in the dialog:

   | Field | Required | Rules |
   | --- | --- | --- |
   | **Supplier** | yes | Choose from the active suppliers. |
   | **Quantity to receive** | yes | Whole number, 1–1,000,000. |
   | **Unit cost** | yes | Non-negative amount with at most 2 decimal places. There is no fallback to a stored product cost. |
   | **retail price** | no | Optional selling price, 0 to 9,999,999,999.99 with at most 2 decimal places. A typed price is saved on the receipt line and becomes the product's `price`; leave it blank to derive the price from cost and margin. |
   | **Received date** | no | Date and time; defaults to now. Use it for back-dated deliveries or when one document covers several delivery dates. |
   | **Reference / document no.** | no | PO number or delivery note, up to 128 characters. |
   | **Lot / batch number** | no | Supplier or internal batch identity, up to 64 characters. The older name `source_reference` is accepted by the API for compatibility. |
   | **Note** | no | Free text. |

3. Select **Confirm receive**. On-hand increases by the quantity, one lot is
   created for the batch, and the product's values are updated: `cost` comes
   from this unit cost, while `price` is the typed retail price when one was
   entered or the derived price from the unit cost and margin when it was
   blank. The Inventory table shows the new on-hand and retail price.

Each receipt is one transaction: receipt header, receipt line, stock movement,
cost lot and the resulting product values are all written together or none are.
A receipt never changes past sales or past lots.

For the inline **+ New** supplier flow and the editable **retail price** input
with its read-only suggested-price helper, see
[New suppliers and the retail price when receiving stock](receive-supplier-and-price.md).

## View a product's lots

`GET /api/products/{id}/lots/` lists the product's receiving lots in FIFO
order (oldest received date first, ties broken by lot id). Each row shows how
much was received (`quantity`), how much is still unconsumed (`remaining`),
the unit cost, the received date, the lot identity, the supplier, and
`remaining_value` (`unit_cost × remaining`). A lot's identity is its lot
number when one was recorded, otherwise it is derived from the receipt line
id (`L<line id>`); older layers with no receipt line use `C<layer id>`.

This endpoint is read-only. Use it to reconcile on-hand against batch-level
valuation: sum of `remaining` over all lots is the stock that still has a cost
basis attached to it.

## How FIFO consumption works

When stock is issued, the oldest lot is drained first. A single issue may span
several lots:

1. Sort the product's lots with `remaining > 0` by `(received_at, id)` ascending.
2. Take as many units as needed from each lot in turn, up to its `remaining`.
3. Value the issue at the weighted average of the units taken:
   `sum(take × lot unit cost) / quantity issued`, rounded to cents (half up).
4. Write that weighted cost to the sale line (`SaleLine.unit_cost`) and the
   stock movement (`StockMovement.cost`), decrement each lot's `remaining`,
   and record one `CostConsumption` row per lot with the lot, quantity, unit
   cost and the sale line / movement it funded.

FIFO runs inside the same transaction as the stock movement, with the product
and lots locked. A database constraint keeps `remaining` between zero and the
received quantity, so a lot can never go negative. The existing on-hand check
still guards overselling: a sale larger than stock on hand is rejected and no
movement or lot is changed.

COGS in sales summaries and reports reads the `SaleLine.unit_cost` snapshot.
Because FIFO writes the weighted cost there when the sale is completed, profit
figures follow the batches actually sold without recalculating older sales.

**Legacy stock.** Some stock predates lot tracking, and older lot backfills may
show more `remaining` than current on-hand. Units with no lot to fund them are
valued at the sale line's existing cost snapshot, or the product's last known
`cost` when there is no snapshot. This keeps checkout working after an upgrade;
there is no `CostConsumption` row for uncovered units and no historical COGS
restatement. Non-stock products have no lots and are skipped entirely.

## Worked example: two receipts, one sale

A manager receives the same product twice, then sells five units at 10.00
each. The sale figures match the assertions in
`backend/tests/test_fifo_consumption.py`; the request and response shapes below
were exercised through the API.

**1. First receipt — 4 units at 5.00:**

```http
POST /api/products/1/receive/
Content-Type: application/json
```

```json
{
  "supplier": 1,
  "unit_cost": "5.00",
  "quantity": 4,
  "price": null,
  "received_at": "2026-01-01T09:00:00+11:00",
  "reference": "PO-1042",
  "lot_number": "LOT-A17",
  "note": "First delivery"
}
```

The API returns HTTP 201 with the IDs of the rows it wrote and the resulting
on-hand. The `price: null` asks for the derived price, which is also what an
omitted `price` means: 5.00 at the default 15% margin derives `5.88`. The
product started with no stock, so `quantity` is 4. The ids below come from a
fresh database and will differ in your store; datetimes are returned in UTC even
when the request supplies a local offset:

```json
{
  "receipt_id": 1,
  "receipt_line_id": 1,
  "movement_id": 1,
  "cost_layer_id": 1,
  "lot_identity": "LOT-A17",
  "lot_number": "LOT-A17",
  "supplier_id": 1,
  "reference": "PO-1042",
  "received_at": "2025-12-31 22:00:00+00:00",
  "unit_cost": "5.00",
  "quantity": 4,
  "cost": "5.00",
  "price": "5.88",
  "markup_margin": "15.00"
}
```

**2. Second receipt — 6 units at 9.00** on 2026-01-02 with reference `PO-1045`
and no lot number. Its lot identity is `L2` (receipt line 2), `Product.cost`
becomes `9.00`, the derived price becomes `10.59` at the default 15% margin,
and on-hand is 10. This receipt omits `price`; had it carried a typed `price`,
that value would have been saved on the receipt line and used as
`Product.price` instead:

```json
{"supplier": 1, "unit_cost": "9.00", "quantity": 6, "price": "10.99"}
→ 201 {"cost": "9.00", "price": "10.99", "markup_margin": "15.00", ...}
```

That typed price would not change the lots or FIFO figures below, which depend
on unit costs and the sale's unit price.

**3. Lots before the sale** (`GET /api/products/1/lots/`):

```json
[
  {
    "id": 1, "product": 1,
    "lot_number": "LOT-A17", "lot_identity": "LOT-A17",
    "quantity": 4, "remaining": 4,
    "unit_cost": "5.00", "remaining_value": "20.00",
    "received_at": "2025-12-31 22:00:00+00:00", "reference": "PO-1042",
    "receipt_id": 1, "receipt_line_id": 1,
    "supplier": 1, "supplier_name": "Acme"
  },
  {
    "id": 2, "product": 1,
    "lot_number": "", "lot_identity": "L2",
    "quantity": 6, "remaining": 6,
    "unit_cost": "9.00", "remaining_value": "54.00",
    "received_at": "2026-01-01 22:00:00+00:00", "reference": "PO-1045",
    "receipt_id": 2, "receipt_line_id": 2,
    "supplier": 1, "supplier_name": "Acme"
  }
]
```

**4. Sale of 5 units at 10.00 each.** FIFO takes all 4 units of the first lot
and 1 unit of the second:

```text
cost of goods = (4 × 5.00) + (1 × 9.00) = 29.00
weighted unit cost = 29.00 / 5 = 5.80
revenue = 5 × 10.00 = 50.00    gross profit = 50.00 − 29.00 = 21.00
```

After completion:

- `SaleLine.unit_cost` and the sale `StockMovement.cost` are `5.80`; reports
  show COGS of `29.00` for the line.
- `CostConsumption` rows record `(lot 1, 4, 5.00)` and `(lot 2, 1, 9.00)`.
- Lot 1 has `remaining = 0`; lot 2 has `remaining = 5`.
- Inventory valuation by lots is `5 × 9.00 = 45.00`.

Selling 3 units instead takes only `3 × 5.00`, leaving lot 1 with one unit;
the next sale then moves on to lot 2 at `9.00`. A sale of more than the 10
units on hand is rejected before any lot is consumed.

## Other movements that use lots

| Event | Lot effect | Cost booked |
| --- | --- | --- |
| Receive stock | Opens a new lot | Entered unit cost; sets the receipt's typed retail price as `Product.price`, or derives it when none was typed |
| Sale | Consumes oldest lots FIFO | Weighted cost on the sale line and movement |
| Damage write-off / negative count correction | Consumes oldest lots FIFO | Weighted cost on the movement |
| Positive count correction | Opens a new lot | Product's last known `cost` |
| Refund or void restock | Opens a new lot dated now | Cost of the reversed FIFO sale line (or the product cost fallback) |
| Repack out | Consumes the source's oldest lots FIFO | Weighted cost on the `repack_out` movement |
| Repack in | Opens one lot on the target product | Consumed value ÷ target quantity, rounded to cents |

Refunds and corrections never push units back into the original lots: that
would change the order of older stock. They create fresh lots instead. See
[Inventory repack](inventory-repack.md) for the conversion rules themselves.

## Troubleshooting

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| `unit_cost: This field is required.` on a receipt | The catalog no longer stores a cost to fall back on. | Enter the unit cost for this delivery. |
| `supplier: This field is required.` or `Supplier does not exist.` | No supplier selected or the id is invalid. | Choose an active supplier and retry. |
| `Non-stock products cannot receive stock.` | The product is flagged Non-stock. | Use a stock product, or clear the Non-stock flag on the catalog record if it was set by mistake. |
| `quantity: Ensure this value is greater than or equal to 1.` | Zero, negative or non-integral quantity. | Enter a whole number of units. |
| A product shows price `0.00` | It has no receipt yet, the unit cost was zero with a blank retail price, or a retail price of `0` was typed. | Receive stock again with the intended unit cost and retail price. |
| Price changed after a receipt | The receipt carried a typed retail price, or it was blank and the price was derived from the latest received cost and the product's margin. A later margin change also re-derives the price. | Check the receipt's **retail price** and **Markup margin (%)**; change the margin to adjust a derived price. |
| `A cost lot changed concurrently; please retry.` | Two issues tried to spend the same remaining units. | Repeat the action after the first one commits. |
| `Stock changed concurrently; please retry.` (409) | A concurrent receipt or issue raced the on-hand check. | Reload and retry. |
| COGS differs from `quantity × Product.cost` | COGS uses the FIFO-weighted cost of the batches actually sold, not the current product cost. | Check the lots endpoint and the `CostConsumption` rows for the sale. |

## Developer reference

### API changes

| Endpoint | Change |
| --- | --- |
| `POST /api/products/` and `PATCH /api/products/{id}/` | `cost` and `price` are read-only and ignored if submitted; `supplier` is gone. `markup_margin` stays writable and re-derives `price` from the stored cost. |
| `POST /api/products/{id}/receive/` | Now requires `supplier` (PK) and `unit_cost` (≥ 0, 2dp); accepts `quantity` (1..1,000,000), `received_at?`, `reference?` (legacy `source_reference`?), `lot_number?`, `note?` and `price?` (nullable decimal, 0..9,999,999,999.99, 2dp). A typed `price` is stored on `ReceiptLine.retail_price` and becomes `Product.price`; omitted or `null` keeps the price derived from cost and margin. Writes Receipt + ReceiptLine + StockMovement + CostLayer atomically and returns HTTP 201 with their ids, lot identity, resulting on-hand and the persisted `cost`/`price`. |
| `GET /api/products/{id}/lots/` | Read-only FIFO-ordered lot list. Fields: `id`, `product`, `lot_number`, `lot_identity`, `quantity`, `remaining`, `unit_cost`, `remaining_value`, `received_at`, `reference`, `receipt_id`, `receipt_line_id`, `supplier`, `supplier_name`. `remaining_value` is additive over the previous lot contract. |
| `POST /api/inventory/damage/`, `POST /api/inventory/adjust/` | Decreases consume FIFO and book the weighted cost; increases open a lot at `Product.cost`. |
| Repack and refund/void paths | Repack out consumes FIFO, repack in opens a target lot; refund/void restock opens a new lot at the reversed cost. |

Catalog and receipt endpoints require authentication; the **Receive** button in
the UI is manager/admin-only, while the API endpoint itself is available to any
authenticated user. Pack-mapping changes remain manager/admin-only.

### Data model

- `Receipt(supplier, operator, received_at, reference, note)` is the receiving
  document header; `supplier` is `PROTECT` so supplier history cannot be deleted.
- `ReceiptLine(receipt, product, quantity, unit_cost, retail_price, received_at,
  lot_number)` is one batch; `lot_identity` is the lot number or `L<line id>`.
  `retail_price` is a nullable 2dp decimal: it holds a typed selling price, and
  is null when the price was derived from cost and margin.
- `CostLayer` is the FIFO lot: `quantity` (received), `remaining` (unconsumed),
  `unit_cost`, `received_at`, `source_reference`, `receipt_line`. Ordering is
  `(received_at, id)`; database checks enforce `quantity >= 0`, `remaining >= 0`
  and `remaining <= quantity`.
- `CostConsumption(layer, sale_line?, movement?, quantity, unit_cost)` records
  which lot funded which part of an issue. `layer` is `PROTECT`; the sale line
  and movement links are `SET_NULL` and may be null for non-sale issues.
- `Product.cost` and `Product.price` remain materialized values for sale-line
  defaulting and legacy fallback. `cost` is the last received unit cost;
  `price` is the typed retail price when the receipt supplied one, otherwise
  the value of `price_from_cost(unit_cost, margin)` from
  `products/pricing.py`. Margins outside `0 <= m < 100` fall back to zero
  markup. See [the pricing guide](pricing-settings.md).

### Migration and upgrade notes

| Migration | Effect |
| --- | --- |
| `products.0008` | Drops `Product.supplier`. Historical supplier facts stay on `Receipt.supplier`. |
| `inventory.0009` | Adds `CostLayer.receipt_line`, `remaining`, FIFO ordering and the three checks; adds `ReceiptLine.lot_number` and `received_at`. Backfills `remaining = quantity` for every existing layer and links a layer to its `ReceiptLine` only when the `(product, unit_cost, reference)` match is unambiguous. |
| `inventory.0010` | Creates the `CostConsumption` ledger. No backfill: only go-forward issues produce rows. |
| `inventory.0011` | Adds nullable `ReceiptLine.retail_price` (2dp) to record a selling price typed on a receipt. No backfill: existing lines stay null and keep the derived-price behavior. |

Run migrations normally (`python manage.py migrate`). Two limits are worth
knowing when reconciling an upgraded database:

- The `inventory.0009` backfill assumes every historical layer was still fully
  on hand. Sales before FIFO never decremented layers, so a product whose
  on-hand was later corrected may show more lot `remaining` than stock on hand.
  This is not reconciled by the migration; FIFO is go-forward only.
- Existing `SaleLine.unit_cost` snapshots are left untouched. Pre-FIFO sales
  keep the cost captured at the time, and post-FIFO sales use the weighted lot
  cost. Neither is restated later.

The pure allocation logic lives in `backend/inventory/fifo.py`
(`plan_from_layers`, `allocate_fifo`, `apply_fifo`, `add_lot`,
`inventory_value`); its edge cases are covered by
`backend/tests/test_fifo_consumption.py`.
