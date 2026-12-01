# Product Receiving price persistence & API payload semantics — t_58cc4019

## Case-by-case results

| # | Case | Result | Evidence (exact) |
|---|------|--------|------------------|
| 1 | Blank price save | **PASS** | Sent payload omits any price field: `{"quantity": 1, "unit_cost": "12.99", "supplier": 5, "reference": "RQ-1-BLANK", "lot_number": "L1"}`. Server responded `price: "15.28"` (derived), no `price` key in the request. |
| 2 | Custom price save | **FAIL** (contract mismatch) | Tried to inject `retail_price: 12.99`; the outgoing payload carries **no** `price` key, only `unit_cost`, `supplier`, `reference`, `lot_number`, `note`. Server responded `price: "15.28"` (derived from 12.99 @ margin 15%), so the client-supplied 12.99 was ignored. |
| 3 | Reload / round-trip | **PASS** | After a receive POST (201, `receipt_id:19`, unit_cost `0.10`), a fresh GET of the product (`/api/products/4/`) returns the same derived `price` = round-trip through the persisted row. |
| 4 | Edge values (0 and large decimal) | **PASS** | `unit_cost=0` → 201, response `price:"0.00"`, `cost:"0.00"`. `unit_cost=123456789.01` → 201, response `price:"145243281.19"`, `cost:"123456789.01"`. No coercion; both valid. |
| 5 | API/DB inspection | **PASS** | Direct SQLite read of `products_product`: `price=145243281.19`, `cost=123456789.01`, `price_null=False`. `inventory_receiptline` stores only `unit_cost` — there is **no** `retail_price` column and no nullable price column. |

## Contract conclusion

- The Product Receiving flow transmits **no price field at all** on every receive
  request (the `ReceiveSerializer` declares no price field).
- The retail price is **derived server-side** on receive:
  `price = unit_cost / (1 - markup_margin / 100)`, quantized to cents, reported in
  the receive response and stored on `products_product.price` (non-null, DecimalField).
- There is **no editable Selling/Retail Price input** on the receiving form, **no**
  null-vs-zero price column, and **no** client-supplied price stored anywhere.
- Case 2 fails only because the case assumed an editable price field; the build
  deliberately implements derived-only pricing (no defect in the price
  persistence/serialization path itself).

## Reproduction steps for the mismatch (case 2)

1. Authenticate as a manager/admin via `POST /api/auth/login/`.
2. `POST /api/products/<id>/receive/` with `{"quantity": 1, "unit_cost": "12.99",
   "supplier": <id>, "reference": "...", "retail_price": 12.99}`.
3. Response `price` is `15.28` (= 12.99 ÷ (1 − 0.15) = 15.2823… → half-up 15.28),
   **not** 12.99: the client-supplied price is never transmitted or stored.

## Evidence files

- Live API payloads captured with `requests` against the dev server
  (`127.0.0.1:8000`): see `qe_receive_price_contract.py` output in this run.
- Stored-state read via `sqlite3` on `backend/db.sqlite3` (products_product,
  inventory_receiptline).
