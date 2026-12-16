# Inventory — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-04
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`suppliers.md`](suppliers.md), [`users.md`](users.md), [`inventory-adjustments.md`](inventory-adjustments.md), [`../spec/inventory.md`](../spec/inventory.md) (implementation spec)

## Purpose

Define the v1 Inventory capability for the POS web app: product catalog, receiving, FIFO cost tracking, repack/break-bulk, opening stock migration, and owner-funded receiving settlement. This PRD is the source for planning and implementation; anything not listed here is out of scope unless added explicitly.

## Problem

The business currently runs on paper. Stock is purchased, received, sometimes broken from bulk packages into sellable units, and occasionally funded personally by the owner from outside-salary money. The owner also takes items for personal use and charges them to an owner account, then later deducts personally funded purchases against that balance.

Without a clear inventory system, the app cannot:

- know what is on hand and what it cost;
- receive goods from suppliers with an auditable record;
- convert bulk stock into sellable units without corrupting quantity or cost;
- support the paper-to-app migration with existing stock and existing child products;
- record the owner-funding workflow the business actually uses.

## Goals

- Provide a trustworthy product catalog for stocked and non-stock items.
- Record supplier receiving as an auditable, immutable receiving record that creates FIFO cost layers.
- Support fast multi-line receiving, including new-product creation during receive.
- Support repack/break-bulk in both directions using a defined mapping, preserving FIFO cost integrity.
- Support opening-stock migration so existing paper stock can enter the system with cost.
- Support owner-funded receiving records and explicit settlement against a single owner charge account.
- Keep the feature usable on a standard workstation browser (keyboard/mouse/monitor), with no receipt printer or cash register in v1.

## Non-goals (v1)

- Receipt printing, cash drawer, barcode scanner, touchscreen/POS hardware integration.
- Purchase orders, supplier invoicing/accounts payable, or general purchasing workflow beyond receiving.
- Stock counts and adjustments: specified in [`inventory-adjustments.md`](inventory-adjustments.md). This PRD covers the catalogue, receiving, FIFO layers, repack, opening stock and owner settlement.
- Automatic repack during checkout/sale (deferred; explicit repack only).
- One parent repacking into multiple child products in a single mapping (deferred; v1 is 1 parent ↔ 1 child per mapping).
- Formal token purchase/expense records; v1 captures token cost on the sale line only (deferred).
- Receiving correction/void/delete after posting (deferred; receiving records are append-only in v1).
- Multi-owner equity or cash-out/refund of owner equity. General customer credit/receivables **are** in scope for v1 via Customer credit profiles and the Sales On Account tender (see §6.2); supplier accounts payable remain out of scope.
- Full Sales, Customers, Dashboard, or Reconciliation specs — only the Inventory-facing dependencies are noted here.

## Users and permissions

| Role | Catalog create/edit/archive | Receive stock | Define repack mapping | Execute repack | Opening stock | Record owner contribution | Settle owner contribution |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Manager/Admin | Yes | Yes | Yes | Yes | Yes | Yes | Yes |
| Cashier | No (view as needed by role design) | No | No | Yes | No | No | No |

Notes:

- Repack execution is available to all logged-in users so staff can serve customers when no manager is present.
- All inventory operations commit immediately to the database, and none needs a session gate. The one exception is an open adjustment count sheet: a persisted sheet that changes no stock until a manager posts it ([`inventory-adjustments.md`](inventory-adjustments.md)). The global sales session concept applies to sales only; mobile devices are clients to the single workstation/server.
- Stock adjustments are manager-posted and cashier-fillable. Their capability rows live in [`users.md`](users.md) §Users and permissions and in [`inventory-adjustments.md`](inventory-adjustments.md).

## Definitions

| Term | Meaning |
| --- | --- |
| **Stocked product** | A product whose on-hand quantity and FIFO cost layers are tracked. |
| **Non-stock product** | A product whose inventory is not tracked (no on-hand quantity, no FIFO layers). Used for services and pass-through digital tokens. |
| **FIFO cost layer** | A cost record created by receiving, opening stock, or repack. Sales/repack consume oldest available layers first. |
| **Receiving record** | An immutable posted record of goods received from a supplier (or opening-stock source) with one or more lines. |
| **Receiving line** | An immutable snapshot of one received product: product, qty, unit cost, retail price at receiving, and line cost. |
| **Repack mapping** | A defined conversion rule between one parent product and one child product, with a fixed ratio. |
| **Forward repack** | Consume parent stock/layers; create child stock/layers. |
| **Reverse repack** | Consume child stock/layers; create parent stock/layers. |
| **Opening stock** | A migration flow that creates initial FIFO layers for existing physical stock without fabricating a normal supplier purchase receiving record. |
| **Customer credit profile** | A customer-level credit limit and running credit balance used by On Account sales. Any customer may have one. |
| **On Account** | A tender that charges the sale amount to the selected customer's credit balance instead of taking immediate payment. |
| **Owner contribution** | A record that the owner personally funded part or all of a receiving record cost. |
| **Owner account** | The single Customer record flagged as owner. It is a customer with a credit profile like any other; its credit balance is the owner charge balance. |
| **Owner charge balance** | The credit balance of the owner-marked customer: amounts charged to the owner account and not yet settled. |
| **Settlement/Application** | An explicit confirmed action that applies an owner contribution (fully or partially) against the owner charge balance. |

## Functional requirements

### 1. Product catalog

#### 1.1 Product types

The system shall support:

- **Stocked products** — track on-hand quantity and FIFO cost layers.
- **Non-stock products** — no on-hand quantity, no FIFO cost layers. Includes services and digital-token/pass-through products.
- **Pass-through token products** — a non-stock product with a pass-through/token flag, cost, and price. Sold on demand; the sale line uses the catalog cost/price (zero margin: price = cost).

#### 1.2 Product fields

A product shall have, at minimum:

| Field | Required | Notes |
| --- | --- | --- |
| Name | Yes | Human-readable product name. |
| SKU | System | Auto-generated, immutable after creation. Format: first letter of category name + next two consonants + `-` + 4-digit zero-padded product id (e.g. `bvr-0042`). If category/name has insufficient consonants, pad deterministically (exact padding rule to be finalized in implementation spec). |
| Category | Recommended | Used for organization and SKU generation. Categories are managed in Inventory (create/rename/archive as needed); category identity used by existing SKUs must remain stable. |
| Supplier/Vendor | No | Default/last-known supplier reference, managed in [`suppliers.md`](suppliers.md); not required for non-stock/child/migrated products. |
| Product kind | Yes | Stocked / Non-stock. |
| Pass-through token flag | No | Only meaningful for non-stock products. |
| Cost price | Conditional | Required for stocked products where cost is known; optional for non-stock products and child products being created for mapping. For pass-through tokens, stores the token cost (price must equal cost, zero margin). |
| Retail/selling price | Conditional | Required for sellable products; optional only where business explicitly allows draft/incomplete catalog records (implementation must define). |
| Tax category | Yes (backend) | Product-level `tax_category` reference consumed by Sales. Categories and rates are owned by App Settings (admin writes, manager reads); Product stores only the category reference. **V1 implementation:** include in backend model/API/schema and default assignment; **exclude from product UI/frontend forms for v1** (no user-facing tax-category controls yet). |
| On-hand qty | Conditional | Tracked for stocked products; not tracked/displayed as inventory for non-stock products. |
| Min stock level | No | Used for low-stock alerts. Not applicable/ignored for non-stock. |
| Active/Archived | Yes | Default active. Archived products are hidden from normal picking/receiving selection but remain resolvable by history. |
| Repack mapping | No | At most one active parent mapping in v1 (see Repack). |

#### 1.3 Product create/edit

- The system shall provide a **Product create/edit screen** in Inventory.
- The **retail price** field carries the default margin's **Suggested: $x** hint beside it — the same hint the receiving row shows (§2.6) — so a price typed by hand is informed rather than guessed. It comes from the server, it never fills the field, and it is absent for a pass-through token, whose price is its cost by rule (§2.4).
- Receiving shall also support **inline new-product creation** for stocked products being received.
- A product shall be creatable with cost and/or qty omitted when it is **non-stock** or when it is being created as a **child product for later mapping/migration**, provided required identity fields are present.
- Editing a product shall not rewrite historical receiving line snapshots or FIFO layer history.
- Product master edits shall write an audit trail (who, when, field, old value, new value, or equivalent change record) for meaningful fields: name, category, supplier, kind/flags, cost, retail, tax category, min stock, archive state, and mapping-related fields.

#### 1.4 Archive

- Products shall be **archived, never hard-deleted**.
- Archived products shall not appear in normal receive/search/pick flows.
- Historical receiving records, FIFO layers, sales, and repack records shall continue to resolve archived products.

#### 1.5 SKU

- SKU is auto-generated on creation. Barcode/scanning is out of scope for v1.
- SKU format: `CXX-NNNN` where `C` is first letter of category name, `XX` are next two consonants from the category/name source, and `NNNN` is the 4-digit zero-padded product id.
- Fallback rule (deterministic, v1): use lowercase category name as source; if no category, use product name; take first alphabetic character as `C` (else `x`); take next two consonants after the first character (else pad with `x`); if no alphabetic source exists, use `gen`. Example fallbacks: `Oil` → `olx`, `Tea` → `tex`, missing category/name edge case → `gen`. Implementation spec must codify this as a single shared function.

#### 1.6 Category management

- The system shall provide basic category management (create, rename, list; archive/disable optional but preferred) in Inventory.
- Receiving and product create/edit shall allow selecting an existing category; inline category quick-create is allowed as a convenience.
- **Receiving carries a `+ Category` quick action** beside the category selector of every line that creates a product. It opens a name-only dialog, creates the category and selects it on that line — no navigation, no page reload, and the rows, the header and the product search already on screen survive untouched. Cancelling changes nothing.
- **A name that already exists is never merged silently.** The dialog names the existing category and offers to select it instead, exactly as **New supplier** does for a supplier. The unique category name (trimmed and uppercased) is the server's rule; the dialog only presents the choice.
- A category created this way is an ordinary category: the same naming rule, the same rename/archive behaviour, and the next product minted from it takes its letters for the SKU.
- Category changes shall not retroactively rewrite existing product SKUs.

#### 1.7 Product list and stock visibility

- The Inventory product list shall support search by name/SKU and filters for category, supplier, stocked/non-stock, active/archived, and **stock level**.
- **Stock level** has three states, and they do not overlap: **Out** — an active stocked product at `on_hand_qty <= 0`; **Low** — `on_hand_qty > 0` and `min_stock_level > 0` and `on_hand_qty <= min_stock_level`; **OK** — every other active stocked product, including one with no minimum. A product with no minimum never reads Low, but at zero it reads Out.
- Archived and non-stock products have no stock level; the column shows "—" for them.
- The list's **status column shows the stock level as text, never colour alone**: `OUT` in the error colour, `LOW` in the warning colour, `OK` in the success colour. The on-hand figure stays in the Stock column and no longer carries its own badge.
- Archived rows keep their identity when a filter shows them: the row's text is muted and an **Archived** chip sits beside the product name, so the state is never signalled by colour alone.
- The Dashboard surfaces the out-of-stock and low-stock counts ([`dashboard.md`](dashboard.md)); Inventory remains the authoritative list behind them.
- **The list shows no unit cost.** Cost is a management figure: it belongs where a stock decision is made (receiving, opening stock, the adjustment sheet, the repack preview, the product detail), not in a table that is glanceable from the customer's side of the counter. Retail stays.

### 2. Receiving

#### 2.1 Purpose

The receiving flow records goods arriving from a supplier. A receive action creates an immutable receiving record, creates/updates FIFO cost layers, and may create new products.

#### 2.2 Access and commit behavior

- Receiving is manager/admin only.
- Receiving commits immediately on successful post. No sales session gate.
- Receiving records are **append-only** once posted: no edit, void, or delete in v1. The UI shall require an explicit confirmation before posting.

#### 2.3 Receive header

The receive screen header shall capture:

| Field | Required | Notes |
| --- | --- | --- |
| Supplier | Yes, for normal supplier receiving records | Select an active supplier, or create one without leaving the form with the **New supplier** action ([`suppliers.md`](suppliers.md) §3.2). |
| Supplier reference number | No | Free text, supplier document number. |
| Received by / operator | System | Current logged-in user. |
| Received at | System | Timestamp of post. |
| Owner funded? | No | Enables owner contribution capture (see §6). |
| Owner contribution amount | Conditional | Required when owner-funded is selected; currency, 2dp; > 0 and <= receiving total cost. |

Out of scope for v1 header: purchase order, owner-contribution auto-deduction, cash-register/drawer fields.

#### 2.4 Receive lines

A single receiving record shall support multiple lines. Lines may be:

- **Existing stocked product** — restock.
- **New stocked product** — create catalog product and receive initial stock in the same receiving record.

**Non-stock products are not receivable in v1.** Receiving is for stocked goods only. Non-stock/service/pass-through token products are created and maintained in the Product screen and handled through Sales flows; they must not appear on supplier receiving records, create FIFO layers, create stock movements, or affect on-hand quantity.

Each stocked receiving line shall capture:

| Field | Required | Notes |
| --- | --- | --- |
| Product (existing) or new product fields | Yes | Existing via search/combobox; new via inline create. |
| Quantity received | Yes | Decimal, 3dp, > 0 for stocked lines. |
| Unit cost at receiving | Yes | Money, 2dp. |
| Retail/selling price at receiving | Yes | Money, 2dp. Snapshot only; does not silently rewrite master unless an explicit master-update action is chosen. |
| Line cost | System | `qty * unit_cost`, 2dp. |

Receiving line snapshots are **immutable**: supplier (through receiving record), qty, unit cost, retail price at receiving, and line cost must remain historically accurate even if the product master later changes.

#### 2.5 Multi-line / multi-product receive

- A receiving record may contain multiple products in one submission.
- All lines share the same receiving header/supplier.
- A receiving record may mix new-product and existing-product lines.
- The UI shall support adding/removing rows before post; at least one valid line is required.

#### 2.6 Screen layout

One page, three stacked cards, no wizard and no separate review step. The operator works top to bottom once, then confirms.

**Card A — receiving record header**

| Field | Control | Required | Behaviour |
| --- | --- | --- | --- |
| Supplier | searchable select + **New supplier** button | yes for stocked lines | lists active suppliers only; the button opens a name-only dialog that creates the supplier and selects it without leaving the page |
| Supplier reference number | text, ≤ 100 characters | no | the supplier's own invoice or delivery number, stored and printed exactly as entered; never generated by the system |
| Owner contributed to this purchase | checkbox | no | ticking reveals **Amount ($)**, money and > 0; unticking clears it. Records an owner-funded contribution against this receiving record |

There is no purchase-order field in v1.

**Card B — product search**

- One input, placeholder "Search products by name or SKU", server-side search debounced 300 ms, minimum two characters, at most 15 results ordered by name, archived products excluded.
- Each result shows name, `SKU · stock · minimum`, and cost and retail on the right.
- Clicking a result (or pressing Enter on it) adds a line to Card C and returns focus to the search box, so several items can be entered without touching the mouse.
- "No products found." on a miss; the list is empty until the first search.

**Card C — lines**

- Heading row: "Items" and a live counter ("3 items").
- One row per line, each with: **Product** (per-line search/combobox, never the full catalogue), or **New product** mode (name, category with a **+ Category** button, and the non-stock and variable-weight toggles); **Quantity** (3dp); **Cost price**; **Retail price** with a "Suggested: $x" hint derived from the default margin and never auto-filled; **Minimum stock level**; **Update master** (§2.7); and a remove control, disabled when only one line remains.
- Footer: **Add line**, a display-only "Total cost: $x.xx" (the sum of quantity × cost across lines; the server recomputes it), and **Receive**.
- One valid line is required; fully blank lines are ignored at post.
- Filling from search leaves quantity empty on purpose — the quantity is the one number a machine cannot know.

**Required behaviour, stated as requirements rather than taken on trust**

- A failed post re-renders with every entered row intact and the error next to the field that caused it (§2.8).
- Double submission is blocked on the client and rejected on the server by idempotency key (§2.8).
- No register or session gate: receiving is not trading.
- Master prices change only through the explicit **Update master** checkbox (§2.7).

**Explicitly not carried over from the earlier internal build**: controls that overlap or clip between 1024 px and 1366 px, row selects that duplicate the whole catalogue in every line, borders below 3 : 1 contrast, dialogs without a role, focus trap or Escape handling, and a validation failure that discards the entered rows.

#### 2.7 Master data update rule

- Receiving lines always store immutable snapshots.
- Posting a receiving record must **not** silently overwrite the product master. For **existing stocked-product lines**, each receive row shall include an **Update master** checkbox, **default checked**.
- When **Update master** is checked at post time, the system updates that product master’s cost price, retail/selling price, min stock level, and default supplier from the row values. When unchecked, those master fields remain unchanged.
- **New-product lines** created during receiving establish the product master from the entered values.
- The checkbox and its state must be visible before posting; master updates are an explicit operator-controlled action, not a hidden side effect.

#### 2.8 Validation and safety

- Required fields validated server-side; client-side validation is additive.
- A failed post shall re-render with all row data preserved and inline errors near offending fields.
- The server shall reject duplicate submission of the same idempotent receive payload.
- Stocked receive lines require qty > 0. Non-stock products do not create stock.
- Archived products cannot be received as existing-product targets.
- Receive posting shall run in a database transaction with row locks on affected stock/FIFO records to prevent race conditions across concurrent clients.

### 3. FIFO cost layers and stock movements

#### 3.1 Model

- FIFO is **cost-layer FIFO only** in v1. No physical lot picking during sale/repack.
- Each stocked receiving line creates one or more FIFO cost-layer records (implementation detail) representing quantity received at unit cost.
- Opening stock creates FIFO layers at entered cost.
- Forward repack consumes parent layers and creates child layers. Reverse repack consumes child layers and creates parent layers.

#### 3.2 Consumption

- Sales consume oldest available FIFO layers first **at sale completion**, the same moment the sale is written. Voiding a sale while its trading session is still open restores the exact quantities at each line's captured unit cost; a return against a posted sale creates new layers at that same cost. There is no ring-time consumption and no delay until session post (see [`sales.md`](sales.md) §7, §9, §10).
- Repack consumes oldest available layers of the source product first.
- Non-stock products do not participate in FIFO layers or on-hand stock.

#### 3.3 Precision and rounding

- Quantity: Decimal, 3 decimal places, everywhere stock/receiving record/repack quantities are represented.
- Money: stored as `DECIMAL(12,2)` and rendered as a 2dp string at the API boundary; the app uses money as a 2dp `Decimal` object ([`../adr/0013-money-storage.md`](../adr/0013-money-storage.md)). All money arithmetic rounds half-up to 2dp at money boundaries.
- For FIFO/repack, keep internal cost calculations in higher precision `Decimal`, but store resulting unit cost as 2dp money. Any rounding remainder from repack propagation shall be recorded in repack audit/movement metadata (not silently dropped).
- No per-product unit-of-measure field in v1.

#### 3.4 Stock movement ledger

- Every stock-affecting operation shall write an immutable **stock movement** record.
- Minimum movement sources in v1: receive, opening stock, forward repack consume/create, reverse repack consume/create, sale FIFO consume, sale-void restore, return restore, stock adjustment. Counts and adjustments post through this same ledger, with source `ADJUSTMENT` — never a parallel record ([`inventory-adjustments.md`](inventory-adjustments.md)).
- Each movement shall capture at least: timestamp, product, qty delta (+/-), before/after qty or enough data to derive it, unit cost/cost impact where applicable, source type, source id, operator/user, and optional note/reference.
- FIFO layer consumption/creation records must be linkable to the movement/source that caused them.
- **The ledger is written per layer and read per document.** A sale that drew on four FIFO layers writes four movements — each layer's cost is part of the audit — but the product screen shows one line for the sale, with the summed change (`−4`) and the four layer movements behind it on expansion. Every source behaves the same way: a receiving record, a repack execution, an opening-stock batch and an adjustment are each one line.
- A void or a return is its own document and therefore its own line (`+4`), even when it reverses the sale directly above it.
- A movement with no document id — the opening-stock import writes those — is never merged with another; each stays its own line.
- The movement ledger is the authoritative audit trail for “why is stock this value?”; on-hand qty on the product is a denormalized current state that must agree with committed movements.

#### 3.5 Negative-stock policy

- Stocked products shall not go below zero on-hand quantity in v1.
- Operations that would cause negative stock (sale, reverse repack, forward repack, stock adjustment) must be rejected with a clear error.
- Non-stock products are exempt because their quantity is not tracked.
- No privileged negative-stock override exists in v1; if needed later, it requires an explicit audited design.

### 4. Repack / break-bulk

#### 4.1 Purpose

Repack converts stock between a bulk/parent product and a sellable/child product without creating phantom inventory or losing cost.

#### 4.2 Mapping

- V1 supports **one parent mapped to one child** per mapping.
- A mapping shall define: parent product, child product, conversion ratio (parent qty ↔ child qty), and default child pricing/cost behavior used by the UI.
- Mapping creation/editing is manager/admin only.
- Mappings may be created by:
  - **Create new child** — creates a child product and mapping.
  - **Link existing child** — links an active existing child product. Linking is non-destructive: it shall not change the child's existing stock, cost, or history.
- A child linked to an existing product shall be active and, in v1, shall not already be mapped to another parent.
- Chains are allowed (a child may be a parent in another mapping), but the system shall enforce: **each product has at most one parent mapping** and **no cycles**.
- **A product in the middle of a chain is a normal state, not a conflict.** `1 DORAL CARTON = 10 DORAL PACK` and `1 DORAL PACK = 20 DORAL PIECE` are two mappings of one chain; defining the second shall not require deleting, replacing or re-creating the first, and the screen shall keep both.
- A product may be the parent of more than one mapping (the same carton sold in two pack sizes). The rule bounds how many parents a product has, not how many children.
- A mapping is one edge: parent, child and ratio. Nothing about an edge is inferred from another edge, so an operator may work with any one of them.
- A parent product may not be repacked unless it is mapped to a child product.

#### 4.3 Forward repack

- Input: mapping, parent quantity to repack.
- Effect: decrease parent stock by parent qty; increase child stock by `parent_qty * ratio`.
- FIFO: consume oldest parent FIFO layers first. Create child FIFO layer(s) at propagated unit cost from consumed parent cost. Child unit cost is read-only in execution to preserve cost-layer integrity.
- Child retail price is prefilled from mapping/product defaults; repack execution does not require manual cost entry.

#### 4.4 Reverse repack (included in v1)

- Same mapping, opposite direction.
- Input: mapping, parent units to assemble (or equivalent unambiguous quantity input).
- Effect: consume `parent_qty * ratio` child units; increase parent stock by parent qty.
- FIFO: consume oldest child FIFO layers first. Create a parent FIFO layer whose unit cost is `total_consumed_child_cost / parent_qty_produced`.
- Cost is read-only in execution.

**Rationale:** explicit reverse repack is required because the business may have zero parent packs and positive child pieces on hand; selling pieces with a discount records the wrong product and distorts sales/inventory. Manual adjustment is deferred; fabricating receiving records creates phantom or miscosted stock. Auto-consume at checkout is a future UX enhancement, not a v1 substitute.

#### 4.5 Repack execution permissions and audit

- All logged-in users may execute repack (forward or reverse).
- Mapping definition is manager/admin only.
- Every repack execution shall create an immutable audit record: operator, timestamp, direction, mapping/parent/child, quantities, FIFO layers consumed/created summary, and resulting costs.
- Repack execution shall be transactional, lock affected product/FIFO rows, reject negative stock, and be protected against double-submit/idempotent replay.

#### 4.6 Repack ratio clarity

- The mapping ratio shall be stored canonically and displayed unambiguously as both directions, e.g. `1 pack = 20 pieces` and `20 pieces = 1 pack`.
- Because v1 has no general UOM field, UI labels must use product names/units as entered by the operator and avoid ambiguous free-form ratios.

#### 4.7 Screen layout

One page, two columns above 1024 px and stacked below it. The left column is what is about to happen; the right column is what it costs. Nothing is editable on the right.

**Left — the action**

1. **Item** — a searchable select of active stocked products. Directly above it, a two-option control that names the direction and the ratio in words: **Open a pack — 1 PACK = 20 PIECES**, **Assemble packs — 20 PIECES = 1 PACK**.
2. **Mapping** — every mapping the chosen item belongs to is listed as its own edge, in both directions (`1 carton = 10 packs` / `10 packs = 1 carton`), whether the item is the parent or the child of it. The operator selects the edge to work with, and that edge's role for the item names the direction in words. An item that is only a child — the middle of a chain, or the end of it — still gets an inline form to define **what it becomes**: child product (searchable), the ratio's numerator and denominator, and both directions rendered as they are typed, so an ambiguous ratio cannot be saved. **Add another mapping** stays available for an item that already has one, so a chain can be extended and a carton can be broken into two pack sizes. Defining or editing a mapping is manager/admin only (§4.5); executing is not.
3. **Quantity** — a single 3dp input labelled by direction ("Packs to open" / "Packs to assemble"), with the resulting amount beside it ("= 12 packs · 240 pieces").
4. **Note** — optional, ≤ 200 characters, carried into the audit record.

**Right — the preview** (read-only, recomputed as the quantity changes)

- The direction and mapping restated in words.
- On hand before, for parent and child.
- The movement: child −240 / parent +12, or the reverse.
- The FIFO layers that will be consumed, oldest first, with quantity and unit cost; and the layer that will be created, with quantity and unit cost.
- Resulting on hand and resulting unit cost. Cost is a consequence of the mapping and the layers — it is never an input (§4.4).
- **Confirm**, disabled while the preview shows an error: insufficient child stock, zero quantity, or no mapping.

**Required in v1, beyond the earlier internal build**

- Linking a child product that already exists, not only creating one.
- The direction stated above the quantity, in words rather than a toggle with two unexplained states.
- The cost preview with no editable cost field.
- An explicit confirmation that shows the audit id on success; a failed confirm keeps every entered value and states the reason.
- Accessible dialogs (role, focus trap, Escape) and no control overlap between 1024 px and 1366 px.

### 5. Opening stock / migration

- V1 shall provide an explicit **Opening Stock** flow for paper-to-app migration.
- Opening stock creates stocked FIFO layers at an operator-entered unit cost.
- Opening stock is represented by a **dedicated `OpeningStockEntry` record type** (header + lines), not by a supplier receiving record. It creates FIFO layers and stock movements with source `OPENING_STOCK`.
- Opening stock shall be clearly labeled/audited as opening balance/migration and reported separately from supplier receiving history. It is not “one-time only”; multiple audited opening-stock batches are allowed.
- Opening stock may be used for existing parent and child products so repack has meaningful cost.
- V1 shall support both entry paths:
  - **Manual Opening Stock form** — adds opening stock for an **existing active stocked** product (for missed/one-off items).
  - **Bulk CSV import** — migration path where each row creates a **new stocked product** and its opening-stock line in the same audited batch.
- **The bulk import is a screen, not a command.** The Opening Stock screen offers **Import from CSV** beside the manual form: choose a file, see a **validated preview** — one row per line with its verdict and the field that failed — then **Commit** or cancel. The operator never needs a terminal.
- The screen states the required columns and carries a **Download CSV template** link: a one-click download of a file that already has the exact header the importer expects, so nobody types column names from memory. The template is generated from the importer's own column list, never maintained as a second copy beside it.
- The preview and the commit run the **same server validation**; nothing is re-implemented in the browser, and a file that previewed clean cannot fail at commit for a reason the preview could have shown.
- Committing is all-or-nothing and reports the batch it created (products, lines, total cost); a failed import commits nothing and leaves the screen on the preview with the errors intact.
- **CSV import (v1 required columns):** `name`, `category`, `cost`, `qty`, `price`, `min_stock`. `category` is required so SKU can be auto-generated deterministically. `cost` is the opening unit cost, `qty` is opening quantity, `price` is retail/selling price, `min_stock` is min stock level.
- **An unknown category is created by the import, not refused.** The file is a migration of a shop's whole catalogue, and asking the operator to create forty categories before the first import is the step this screen exists to remove. The preview states which categories the file will add — as its own list above the rows, and on each row — so Commit is never a surprise; the commit creates them in the same transaction as the products, once per name.
- **A name that resembles an existing category is flagged, never blocked.** `BEVERAGES` beside `BEVERAGE`, `SPICES` beside `SPICE`: the row carries a warning naming the category it looks like, and the operator may commit anyway — the file is the truth, and the warning is there because nothing merges two categories afterwards. An edit distance of two or less on names that share their first four letters is "similar"; anything further apart is a new name, not a typo.
- **An archived category stays a refusal.** Its name is taken (categories are unique) and restoring it is an Inventory decision, so the row says "restore it in Inventory first" rather than silently resurrecting a category the shop retired.
- **Each category the import creates is audited** like one created by hand: the operator, the new name, and the fact that it came from an opening-stock import with the batch — a growing catalogue must have a trace of who named what.
- CSV import is **create-only** for catalog rows: it creates new products; it shall fail validation for likely duplicates (same normalized name + category within the CSV and against existing active/archived products) and for invalid/missing required fields. No silent merge/update.
- Opening stock is manager/admin only and commits immediately.
- Opening stock posting/import shall be transactional, idempotent/double-submit protected, and shall write stock movement and FIFO layer records. A failed import commits nothing.

### 6. Owner-funded receiving records and settlement (Option C)

#### 6.1 Business rule

The owner may purchase inventory with personal outside-salary funds. Those purchases may be applied against the owner's charge balance (items the owner took/charged to their owner account). Recording the contribution and settling it against the balance are separate explicit actions.

#### 6.2 Owner account

- V1 supports exactly **one owner account**.
- The owner account is a Customer record marked as owner in the **Customers** area. The system shall enforce at most one active owner-marked customer.
- The owner account has a running charge balance representing amounts charged to owner and not yet settled. This is the owner's credit balance.
- Any customer with a credit profile (credit limit + balance) can use **On Account** tender. Charging sales to any customer's credit balance is a Sales/Customers dependency; Inventory must integrate with the owner charge balance for settlement.
- **Minimum cross-feature contract (v1):** Sales offers an **On Account** tender/payment option. The operator selects a customer on the sale screen; Sales logic checks the customer's credit profile and available credit. When used for the single owner-marked customer, the charged amount increases the owner charge balance. Owner balance and history are visible in Customers. Detailed sale-screen UX is defined in the Sales PRD.

#### 6.3 Record contribution at receiving

- On the receive screen, manager/admin may mark a receiving record as owner-funded and enter an owner contribution amount.
- Contribution amount is currency, 2dp, > 0, and **<= receiving total cost**.
- Posting the receiving record creates an **Owner Contribution** record linked to that receiving record, with amount, owner account, receiving record, operator, timestamp, remaining unapplied amount, and status.
- The receiving record's inventory/FIFO effect is unchanged: full receiving record cost is recorded as inventory cost/layers as normal.
- Recording a contribution does **not** automatically reduce owner charge balance.

#### 6.4 Settlement / application

- Settlement is an explicit confirmed manager/admin action.
- A contribution may be settled:
  - immediately after receiving (prompt/flow), or
  - later from an owner account/contributions screen.
- Both paths create the same immutable Settlement/Application record.
- A contribution may be settled in multiple partial applications over time.
- Each application amount must be <= contribution remaining unapplied amount and <= owner account current outstanding charge balance.
- Applying a settlement reduces owner charge balance by the applied amount and reduces contribution remaining unapplied amount.
- Settlement application shall be transactional, lock relevant contribution/owner-balance records, and be protected against double-submit/idempotent replay.

#### 6.5 Unapplied remainder

- If contribution exceeds current owner charge balance, or balance is zero, remainder stays unapplied.
- Unapplied remainder may only be applied to future owner charge-balance debits in v1.
- No cash refund/cash-out flow in v1.

#### 6.6 Audit and immutability

- Contribution and settlement records are immutable/auditable in v1.
- Receiving records remain append-only. Since contributions/settlements may link to receiving records, receiving correction is deferred.

### 7. Digital token / service-fee dependency notes

Inventory must support catalog records needed by the token flow, while Sales owns the ring-time behavior:

- Non-stock pass-through token product: no stock/FIFO; has pass-through flag, cost, and price. The catalog stores the token cost and price (zero margin: price = cost).
- At sale time, the product is added to the cart like any other non-stock product; the sale line uses the catalog cost/price. No separate cost-entry step at sale time.
- Service fee is a separate non-stock catalog product sale line, selected/edited as its own line item.
- V1 does not create formal token purchase/expense records from these sales.

## UI/UX requirements

- Desktop-first workstation layout; responsive behavior should not break at smaller widths, but v1 is optimized for keyboard/mouse/monitor.
- Receive and repack follow the layouts written out in §2.6 and §4.7 — three cards and two columns respectively — with this PRD's behavioural rules.
- Product search is debounced and row-local; never render full catalog in a row select.
- Opening-stock CSV import shall provide a downloadable template/field spec and clear row-level validation errors; dry-run/preview is preferred if low-cost, but not required.
- Inventory list screens shall provide search and filters appropriate to the object: products by name/SKU/category/supplier/kind/active/archived/low-stock; receiving records/movements/repack history by date range, product, supplier, operator, and source type.
- Inline errors near fields; preserve form state on validation failure.
- Dangerous/irreversible actions (post receiving record, execute repack, apply settlement) require explicit confirmation.
- Show clear labels for direction (forward/reverse repack), read-only cost fields, and immutable posted records.
- Accessibility: labels/ids, focus management, dialog semantics for modals, keyboard-operable controls.

## Data and audit requirements

- Receiving lines, FIFO layer movements, stock movements, repack executions, contributions, settlements, and product-master edits must be auditable.
- Posted inventory records (receiving records, receiving lines, stock movements, FIFO layer consumption records, repack executions, contributions, settlements) are immutable in v1.
- Product master data is editable through authorized screens, but edits must produce an audit trail; edits must not rewrite historical snapshots.
- Historical records must resolve archived products.
- Quantity precision 3dp; money stored as `DECIMAL(12,2)` and rendered as a 2dp string at the API boundary, handled as 2dp `Decimal` with half-up rounding at money boundaries ([ADR 0013](../adr/0013-money-storage.md)); repack rounding remainders recorded in audit/movement metadata, not silently dropped.
- Receive, opening stock, repack execution, and settlement application shall use database transactions, row locking where needed, and idempotency/double-submit protection.
- Stocked-product on-hand quantity must never become negative in v1.

## Dependencies

| Dependency | Why |
| --- | --- |
| Suppliers | Supplier records, the product's default supplier, and the quick-create action on the receive header. See [`suppliers.md`](suppliers.md). |
| Customers / owner account | One owner-marked Customer account with charge balance; owner flag configured in Customers, system-enforced single owner. |
| Sales | FIFO consumption at completion; restore at the captured line cost on void and return; reversal timing and the trading session that groups sales. See [`sales.md`](sales.md). |
| App Settings | Global default margin used in product creation/receiving prefill, not in repack execution; tax categories and rates consumed by Sales/backend. See [`app-settings.md`](app-settings.md). |
| Users / RBAC | Manager/admin vs cashier permissions, and operator attribution on every receiving record, movement, repack, contribution and settlement. See [`users.md`](users.md). |

## Reporting requirements (v1 minimum)

Inventory v1 shall provide, at minimum:

- **Current on-hand**: searchable/filterable by product, category, supplier, stocked/non-stock, active/archived, low-stock.
- **FIFO stock valuation**: current remaining FIFO layer value by product and total; non-stock excluded.
- **Receiving history**: receiving list/detail with supplier, date, operator, reference, totals, and immutable line snapshots.
- **Repack history**: execution list/detail with direction, mapping, quantities, operator, timestamp, and cost summary.
- **Stock movement history**: filterable movement ledger by product/date/source/operator, showing why stock changed.
- **Low-stock list**: stocked products at or below min stock.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Auto-repack at checkout (Option B) | UX improvement but adds hidden checkout inventory mutation; explicit repack is safer v1 | Sales/Inventory UX follow-up |
| 1 parent → many children repack mappings | More complex mapping/execution UI and costing | Repack v2 spec |
| Formal token purchase/expense records | V1 uses catalog cost/price on the sale line only | Purchasing/Expenses spec |
| Receiving correction / reversal | Risky with FIFO layers and settled contributions; receiving records append-only in v1 | Receiving Correction spec |
| Cash-out/refund of unapplied owner equity | Not needed for described workflow | Owner Capital spec |
| Purchase orders / AP | Larger purchasing workflow | Purchasing spec |
| Barcode/scanning, receipt printer, cash drawer | Hardware out of scope for v1 workstation | Hardware integration spec |

## Acceptance criteria

1. **Catalog**: A manager can create stocked, non-stock, and pass-through token products; SKU is auto-generated by the deterministic rule; categories can be managed; products can be archived and not deleted; archived products remain in history.
2. **Product controls**: Product list supports search/filter including low-stock; product master edits write an audit trail; product has backend tax-category reference with default assignment, while tax-category UI controls are deferred from v1 frontend.
3. **Receiving**: A manager can post a multi-line receiving record containing existing and new stocked products for one supplier, with immutable snapshots of qty, unit cost, and retail price.
4. **FIFO**: Receiving/opening stock/repack create FIFO cost layers; sales/repack consume oldest layers first; void and return restore quantities at the unit cost captured on the original sale line.
5. **Movement ledger**: Every stock-affecting operation writes an immutable movement record; product on-hand agrees with committed movements; stocked product quantity never goes negative.
6. **No silent master rewrite**: Existing-product receive rows show a visible Update-master checkbox defaulted on; posting updates master only for checked rows and never rewrites receiving snapshots.
7. **Repack mapping**: A manager can map one parent to one existing or newly created child, with ratio and prefilled cost/retail; system prevents cycles and multiple parents; ratio is displayed unambiguously.
8. **Repack execution**: Any logged-in user can execute forward or reverse repack; system consumes source FIFO layers, creates destination FIFO layers at correct propagated cost, records audit/movement entries, and blocks negative stock.
9. **Opening stock**: A manager can add opening stock manually for existing products or via create-only CSV import (`name,category,cost,qty,price,min_stock`) that creates new products + opening-stock lines; both produce audited OpeningStockEntry batches, FIFO layers, and movements.
10. **Owner contribution**: A manager can record a partial/full owner contribution on a receiving record, capped at receiving total; contribution does not auto-settle.
11. **Settlement**: A manager can apply a contribution immediately after receive or later, partially or fully, with applications capped by remaining contribution and owner charge balance; no cash-out.
12. **Safety/concurrency**: Failed receive posts preserve entered rows and show inline errors; duplicate submits do not create duplicate receiving records; receive/opening-stock/repack/settlement are transactional and idempotent; receiving records are immutable after posting.
13. **Reports**: Inventory provides current on-hand, FIFO valuation, receiving history, repack history, stock movement history, and low-stock list.

## Open questions

None. All previously identified PRD questions are resolved; any implementation-detail ambiguity should be captured in follow-up implementation/spec documents, not as PRD open questions.
