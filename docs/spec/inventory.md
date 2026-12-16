# Inventory — Implementation Spec

- **Implements:** [`../prd/inventory.md`](../prd/inventory.md)
- **Conventions:** [`README.md`](README.md) · **Depends on:** `suppliers`, `app_settings` · **Used by:** `sales`, `customers`, `dashboard`

## 1. Models

| Model | Key columns |
| --- | --- |
| `Category` | `name` unique, `is_archived` |
| `Product` | `sku` unique (see §2), `name`, `kind` (`STOCKED`/`NON_STOCK`), `is_pass_through`, `category` FK, `supplier` FK (nullable, `PROTECT`), `tax_category` FK, `cost_price` DECIMAL(12,2) null, `retail_price` DECIMAL(12,2) null, `min_stock_level` DECIMAL(10,3) null, `on_hand_qty` DECIMAL(10,3) (denormalised), `is_active`, `version` |
| `FifoLayer` | `product`, `qty_received`, `qty_remaining`, `unit_cost` DECIMAL(12,2), `received_at`, `source_type`, `source_id` |
| `StockMovement` | `product`, `qty_delta` DECIMAL(10,3), `source_type`, `source_id`, `unit_cost`, `on_hand_after`, `operator`, `at`, `note` |
| `ReceivingRecord` | `supplier`, `supplier_ref` varchar, `operator`, `at`, `owner_contribution_amount` (null) |
| `ReceivingLine` | `record`, `product`, `qty`, `unit_cost`, `retail_price`, `update_master` |
| `RepackMapping` | `parent`, `child`, `ratio` DECIMAL(10,3), unique `(parent, child)` |
| `OwnerContribution` | `record`, `amount`, `remaining`, `at` |
| `SettlementApplication` | `contribution`, `amount`, `operator`, `at`, unique per (contribution, at) |
| `InventoryAuditEntry` | extends `AuditBase`: `actor`, `at`, `action`, `field`, `old_value`, `new_value`, `reason`, subject FK; append-only, read-only in the admin |

Mutable: `Product` (audited), `Category`, `RepackMapping` (archive only). Immutable: everything else.

## 2. SKU generation (PRD leaves the padding rule to this spec)

```
sku(product_id, category_name):
  first      = category_name[0]                          # 'B'
  consonants = [c for c in category_name[1:] if c not in 'AEIOU']   # 'VR'
  two        = ''.join(consonants[:2]).ljust(2, 'X')     # 'VR' | 'LX' | 'XX'
  return f"{first}{two}-{product_id:04d}".lower()        # 'bvr-0042'
```

Deterministic, no uniqueness retry: the 4-digit id is unique, so collisions are impossible while ids stay < 10 000. Past 9 999 the field widens rather than truncating (`f"{id:04d}"` produces 5 digits naturally) — a test pins that behaviour.

## 3. FIFO consumption and restore

`consume_fifo(product_id, qty, source) -> list[(layer_id, qty, unit_cost)]`

1. `SELECT … FROM fifo_layer WHERE product_id=? AND qty_remaining>0 ORDER BY received_at, id FOR UPDATE`;
2. take from the oldest until `qty` is met;
3. if the sum is short → raise `insufficient_stock` naming the product and the shortfall, before any write;
4. decrement `qty_remaining`, write one `StockMovement` per layer consumed, decrement `on_hand_qty`.

`restore_stock(product_id, qty, unit_cost, source)` creates **a new layer** at the supplied cost (ADR 0004/§3.2 of the PRD), writes a movement, increments `on_hand_qty`. It never re-increments an old layer — that layer may already have been consumed downstream.

Negative stock is prevented by (3) plus a `CHECK (on_hand_qty >= 0)` on `Product` as a belt-and-braces guard.

## 4. Receiving

`post_receiving(actor, header, lines)` — one transaction:

1. supplier must be active (`suppliers.services.assert_active`);
2. per line: resolve product by id or create it (new-product line), validate qty > 0, cost ≥ 0, retail ≥ 0;
3. insert record + lines; create a FIFO layer per line; movement `RECEIVE`; increment `on_hand_qty`;
4. if `update_master` → write `cost_price`, `retail_price`, `supplier`, `min_stock_level` on the product **inside the same transaction**;
5. owner-funded header → create `OwnerContribution` with `remaining = amount`;
6. `Idempotency-Key` `inventory.receive`.

Retail prefill: `retail = cost × (1 + default_margin/100)` rounded half-up, only as a **prefill** in the UI payload; the stored value is whatever the operator saved.

## 5. Repack

`execute_repack(actor, mapping_id, qty_parent)` — one transaction: consume parent FIFO (`REPACK_CONSUME`), compute `child_qty = qty_parent × ratio`, total cost = Σ consumed cost, `child_unit_cost = round_half_up(total / child_qty)`, create a child layer at that cost and a `REPACK_CREATE` movement. The rounding remainder is written into the movement's `note` (`remainder 0.0013`) rather than dropped (PRD §3.3). Reverse repack is the mirror image. Cycle prevention: a child may have exactly one parent, checked at mapping creation under a lock on the child row.

## 6. Opening stock

`manage.py import_opening_stock --csv path` — create-only: `name,category,cost,qty,price,min_stock`; product rows are created with `opening_stock` source layers and movements; the whole file is one transaction (all-or-nothing).

**An unknown category is created, not refused** (PRD §5). `validate_opening_stock_rows` keeps its `categories` cache but now records a *plan* for an unknown name instead of an error: the verdict carries `new_category: "BEVERAGES"` and, when the name has a near neighbour, `similar_to: "BEVERAGE"` — the warning the preview shows. The commit creates each distinct name once, inside the same transaction, before the products that reference it, and audits it as a category creation attributed to the operator with the import's batch; a rollback takes the categories with it. An **archived** name is still a row error, because categories are globally unique: there is nothing to create and nothing to select.

Similarity is one helper, `_similar_category(name, existing)`: the names share their first four characters and their edit distance is at most two — `BEVERAGE`/`BEVERAGES` and `SPICE`/`SPICES` warn; `BREAD`/`BED` does not. It is computed in the validator, so the screen, the dry run and `manage.py` warn identically, and it never blocks a commit.

Manual opening stock is PRD §5's second entry path: `add_opening_stock(actor, product_id, qty, unit_cost, note)` adds a batch to an **existing active stocked** product — the one-off item that was missed during migration. It writes one `OPENING_STOCK` layer at the entered cost and one movement carrying the operator and the note, incrementing on-hand under the product's row lock. It creates no catalogue row and refuses an archived or non-stock product. §1 has no opening-stock header table, so the layer's `source_id` is null: the batch's audit is the layer's `at` plus its movement's operator, and it is reported separately from supplier receiving history. Like the import it is one transaction and accepts an `Idempotency-Key` under `inventory.opening_stock`.

## 7. API

| Method | Path | Notes |
| --- | --- | --- |
| `GET/POST` | `/api/products` · `/api/products/{id}` | list with search/filters (category, supplier, kind, status, `stock=out\|low\|ok`); each row carries `stock_status` (`OUT`/`LOW`/`OK`/`NA`, `NA` for archived and non-stock); `low_stock=true` remains an alias for `stock=low\|out`; create/edit with optimistic locking |
| `GET` | `/api/products/search` | the receive screen's server search: two characters minimum, at most 15 active hits, name order (PRD §2.6) |
| `GET` | `/api/products/retail-prefill` | `cost` → the suggested retail from the default margin; a prefill only, never stored (PRD §2.6, spec §4) |
| `POST` | `/api/products/{id}/archive` · `/restore` | reason required |
| `POST` | `/api/products/{id}/opening-stock` | manual opening stock for an existing active stocked product; one `OPENING_STOCK` layer, movement and on-hand increment under the product lock (PRD §5, spec §6) |
| `POST` | `/api/opening-stock/import` | the CSV screen's one route, two modes: `?dry_run=1` answers the per-row verdicts without writing — plus `new_categories` (the distinct names the file would add) and each created name's `similar_to` when one exists — a plain POST commits the same file all-or-nothing (PRD §5) |
| `GET` | `/api/opening-stock/template` | the template download: `text/csv`, `opening-stock-template.csv`, header row built from the importer's own column list so it cannot drift from what the parser accepts |
| `GET/POST` | `/api/categories` | list + inline create; a duplicate name is `409 category_exists` carrying `{existing: {id, name}}`, so the calling dialog can offer it (PRD §1.6) |
| `GET` | `/api/categories/lookup` | `?name=`; the live duplicate check behind **+ Category**: `{exists, id?, name?}`, name trimmed and uppercased before the comparison |
| `GET/POST` | `/api/receivings` | list + post (the receive screen) |
| `GET` | `/api/receivings/{id}` | detail (supplier, lines, operator, at) |
| `GET/POST` | `/api/repacks/mappings` | define mapping (validator: single parent, no cycle) |
| `POST` | `/api/repacks/preview` | the server-computed preview the operator approves: layers consumed/created, resulting cost and every blocker; read-only and computed by the same code that executes (PRD §4.7) |
| `POST` | `/api/repacks/execute` | `{mapping_id, qty, direction}`; answers the execution's `REPACK_CREATE` movement as its immutable audit record |
| `GET` | `/api/repacks` | repack execution history: direction, mapping, quantities, operator, timestamp and cost summary (PRD §13, §4.5) |
| `GET` | `/api/products/low-stock` | the authoritative list the dashboard counts |
| `GET` | `/api/products/{id}/movements` | the ledger read **per source document**: one row per `(source_type, source_id)` with `qty_delta` summed in SQL and its layer movements nested, newest first; a null `source_id` is never merged; pagination counts documents (PRD §3.4) |
| `GET` | `/api/inventory/valuation` | current remaining FIFO value per product and in total; non-stock products excluded (PRD §13) |
| `POST` | `/api/contributions/{id}/settle` | manager/admin only; `{amount}` ≤ the contribution's remainder and the owner's charge balance; reduces the owner's credit through `customers.services.apply_settlement_credit(amount, reference, operator)`, taking the inventory row lock first (README rule 6); `Idempotency-Key` scope `inventory.settlement`; no cash-out |

## 8. Frontend

**Receive** (`/inventory/receive`, three stacked cards, per PRD §2.6): `ReceiveHeader` (supplier combobox + quick-create, reference number, owner contribution toggle), `ProductSearch` (debounced server search, ≤ 15 hits, click or Enter appends), `LineTable` (per-line product combobox or new-product mode, qty/cost/retail/min, Update master, remove), footer total and submit. Rows live in local state keyed by a client id; the server treats those ids as untrusted and never renders Django form widgets for line fields. A failed post returns the submitted rows with field errors so the form rehydrates rather than resets.

The new-product row's category is the `GET /api/categories` select plus a **+ Category** button (PRD §1.6, the **New supplier** pattern of suppliers spec §2): `CategoryQuickCreate` is a name-only dialog that posts `POST /api/categories`, selects the created row on that line and closes. A `409 category_exists` offers **Use this category** with the id the refusal names; nothing is merged. The dialog never navigates, so the header, the search and every other line keep their state, and a failed post leaves the dialog open with the field error beside the name.

**Repack** (`/inventory/repack`, two columns, per PRD §4.7): `DirectionSwitch`, `MappingPicker` — an edge list of every mapping that names the item on either side, selectable, with the inline create when the item is not yet the parent of any mapping and **Add another mapping** always available, manager/admin only for writes — `QuantityInput`, `RepackPreview` (layers consumed and created, resulting unit cost — no editable cost), `Confirm`. The preview is a server response, not a client calculation: the same code path that will execute produces the numbers the operator approves.

The picker keeps a selected mapping id, never "the item's mapping": `GET /api/repacks/mappings?product=<id>` answers every edge (spec §7), and the preview and the execution carry that id plus a direction. The item's role in the selected edge decides the labels — parent ⇒ forward "open", child ⇒ reverse "assemble" — so a product in the middle of a chain can be opened from above and assembled from below without the screen confusing the two. A chain is extended by mapping the middle product as the parent of a new edge (`POST /api/repacks/mappings`); the service already allows it, and nothing about the first edge is edited.

**Executing is open to every signed-in role** (PRD §4.5, users matrix "Execute repack: Yes"): the `/repack` route is `auth`, not `staff`, and the Inventory screen offers its way in to a cashier. What a cashier does not get is the **mapping create/edit controls** — **Add another mapping** and the inline form are rendered for manager/admin only, because a definition is their authority (PRD §4.2); the preview, the directions and **Confirm** stay. The server refuses the write anyway; hiding it is what stops a refusal the operator cannot act on.

Product list + detail, low-stock list, and the supplier field's **New supplier** quick-create (suppliers spec §7). The product form's supplier field is a selector, not free text.

Both the new-product dialog and the product edit form render `ProductFields`, so the **Suggested: $x** hint lives there rather than in either caller: `RetailHint` (moved out of `ReceiveScreen` into its own module so there is one implementation) calls `GET /api/products/retail-prefill?cost=` debounced 300 ms, renders nothing while the cost is not a money string, and renders nothing for a pass-through token, whose price mirrors its cost. It is a label, never a write — the retail input keeps exactly what the operator typed, and the hint takes the `helperText` slot only when that slot carries no error, so a refusal is never displaced by a suggestion.

**Opening stock** (`/opening-stock`, manager/admin): the manual form plus **Import from CSV** — a file input, the server's dry-run preview as a table (row, name, category, quantity, cost and the row's verdict), a **Download CSV template** link, then **Commit**. Above the table the preview states **New categories** — the distinct names the file will add, each with "similar to BEVERAGE" beside it when it has a near neighbour — because the one thing the operator cannot otherwise see is the catalogue the file is about to create. A row that adds a category says so in its verdict; a warning never disables **Commit**. The screen never parses the file itself; a failed commit leaves the preview and its errors in place (PRD §5). The template link is a plain `<a href="/api/opening-stock/template" download>` — a browser download, no client-generated file — and the header it carries is the parser's `COLUMNS` list rendered as CSV, so the template and the importer cannot disagree.

The product list's **status column carries the stock level**, not the lifecycle: `OUT` (error), `LOW` (warning) and `OK` (success) as text chips from the row's `stock_status`, and "—" for `NA`. The on-hand figure stays in the Stock column with its own badge removed — the level is stated once, in one column. An archived row (only visible under the archived filter) renders all of its text muted and carries an **Archived** chip beside the product name, so lifecycle and stock level never compete for the same cell.

The list's links (SKU and name) are text-coloured like the rest of the row and turn the theme's primary colour with an underline on hover and on keyboard focus; no visited colour (frontend §7).

The table renders **no Cost column** (PRD §1.7). The row still carries `cost_price` in the payload for the screens that need it; the catalogue simply does not display it, and the header has no such cell.

The product detail's stock-movement card renders one line per **document** (PRD §3.4): the time, the summed `qty_delta`, the source, the operator and the resulting on-hand, with the per-layer movements behind an expand control (their own cost column). The client sums nothing — the API already returns the document row and its layers — and a single-layer document opens no expansion. A document whose layers carry different costs shows its unit cost as "mixed" rather than an average.

Responsive: cards stack below 1024 px without clipping controls; the till target is 1366 × 768 and nothing in either screen may need horizontal scrolling at 1024 px.

## 9. Tests

| Invariant | Test |
| --- | --- |
| SKU | `BEVERAGES #42 → bvr-0042`, `OIL → olx-…`, one-letter category → `bxx-…`, id 10 000 widens |
| FIFO order | two layers at different costs are consumed oldest-first, split across a line |
| Insufficient stock | sale larger than on-hand is rejected before any row is written |
| Negative stock | direct `on_hand_qty` decrement below zero fails the check constraint |
| Restore | void creates a new layer at the captured cost; old layers are untouched |
| Receiving atomicity | a failing line leaves no record, no layer, no movement |
| Update master | ticked line rewrites the product; unticked leaves it; both audited |
| Repack | cost remainder recorded, child cost rounds half-up, mapping cycle rejected |
| Concurrency | two concurrent receivings of the same product both commit with correct on-hand |
| Archived product | still resolves on old records; excluded from pickers |
| Coupling | `import inventory.services` imports no other app's models; cross-app reads go through the caller's named service functions only |
| Receive layout | three cards; per-line product search capped at 15; rows and field errors preserved on a failed post |
| Category quick-create | a name-only create selects the new category on that line and leaves every other row, the header and the product search untouched |
| Category duplicate | `BEVERAGES` then `beverages ` → `409 category_exists` naming the existing id; **Use this category** selects it and creates nothing |
| Category lookup | `GET /api/categories/lookup?name=` trims and uppercases before comparing; a miss answers `{exists: false}` with no id |
| Repack preview | server-computed; cost read-only; switching direction swaps which side is consumed |
| Repack chain | an item in the middle of a chain (`CARTON → PACK`, `PACK → PIECE`) lists both edges; a third edge is created with the middle product as parent, and neither the first edge nor its stock changes |
| Repack access | a cashier opens `/repack`, previews and confirms an execution, and sees no mapping create control; a manager sees it; the server refuses a cashier's `POST /api/repacks/mappings` |
| Repack edges | the picker never treats a product's first edge as "the" mapping: selecting an edge changes both direction labels, and preview/execute carry that edge's id |
| Money input forms | `.1`, `.10`, `0.1` and `0.10` are accepted wherever cost, retail or tender is typed, and submit as `0.10`; no screen rejects an omitted leading zero (base.md "Money conventions") |
| Stock level | an active stocked product at 0 with no minimum reads `OUT`; one at its minimum reads `LOW`; one above it reads `OK`; an archived or non-stock row reads `NA`; `stock=` filters each state and `low_stock=true` returns low plus out |
| Archived rows | under `status=archived` the row's text is muted and an **Archived** chip sits beside the name; the status column still reads `NA`, never a lifecycle chip |
| CSV screen | the dry run reports each row's verdict; committing the same file creates every row in one batch; a file with one bad row commits nothing and the preview names the row and the field |
| CSV template | `GET /api/opening-stock/template` answers `text/csv` as `opening-stock-template.csv` whose header equals the importer's own column list; a file made from that header plus rows previews clean and commits unchanged |
| CSV categories | a file naming an unknown category previews **clean** with `new_category` on the row and the name in `new_categories`, and the commit creates it once and audits it; the same file replayed creates no second one |
| CSV similarity | `BEVERAGES` beside `BEVERAGE` previews with `similar_to: "BEVERAGE"` and still commits; `BREAD` beside `BED` warns about nothing; a row naming an **archived** category is still refused with its own message |
| CSV rollback | a file with one bad row creates no category and no product; a commit that fails after creating a category leaves neither behind |
| Retail hint | the new-product dialog and the edit form both show the server's suggestion beside retail for a valid cost and leave the field untouched; a pass-through token shows none; an error in the retail field displaces the hint, never the other way round; the receive row keeps its own hint |
| Movement grouping | a sale that consumed four FIFO layers reads as one ledger line at `−4` with four nested movements; a void above it stays its own `+4` line; a null-`source_id` movement is never merged, and pagination counts lines, not layers |

## 10. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| I1 | SKU padding rule = pad with `X` | the PRD asks for determinism; `X` cannot collide with a real consonant |
| I2 | `on_hand_qty` denormalised + check constraint | read speed at the till; correctness enforced at the DB, not in a comment |
| I3 | Restore creates a layer, never re-increments one | the original layer may be consumed downstream |
| I4 | Opening-stock import is all-or-nothing | a half-imported catalogue is worse than a failed one |
| I5 | `supplier` FK is `PROTECT` | suppliers are archived, never deleted |
