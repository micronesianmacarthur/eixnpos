# Suppliers — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-06
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`inventory.md`](inventory.md), [`customers.md`](customers.md), [`users.md`](users.md), [`../glossary.md`](../glossary.md), [`../spec/suppliers.md`](../spec/suppliers.md) (implementation spec)
- **ADRs:** [`../adr/0004-supplier-product-link.md`](../adr/0004-supplier-product-link.md)
- **Back-office area:** Suppliers

## Purpose

Define the v1 Suppliers capability: the supplier master record, the product's default supplier, the integration points in Inventory's receiving flow (supplier selection, the quick-create action that creates a supplier without leaving the receive form), the supplier screens, and the supplier audit trail.

This PRD is the source for planning and implementation of the Suppliers area. Anything not listed here is out of scope unless added explicitly. Purchasing — orders, invoicing, accounts payable — is explicitly not part of this feature.

## Problem

The app can already receive goods against a supplier, but there is nowhere to manage one. Without a Suppliers capability the shop cannot:

- create the supplier it is about to receive goods from, except by abandoning the receive form;
- find out who supplies a product without reading an old receiving record;
- keep a contact person and phone number for a supplier that has no other home;
- retire a supplier that has stopped trading without deleting the record its receiving records point at;
- tell whether a supplier is still in use before archiving it.

## Goals

- A supplier record that can be created, edited and archived, never deleted.
- One default supplier per product, maintained from receiving or from the product screen.
- A supplier creatable in-place from the receive header and the product form, without losing entered data.
- Supplier names that cannot be accidentally duplicated.
- Contact details readable by whoever is on the floor, including a cashier with the manager off site.
- Provenance preserved: archiving or renaming a supplier never invalidates a posted receiving record.

## Non-goals (v1)

- Purchase orders, supplier invoices, accounts payable, supplier statements, remittances.
- Supplier payment terms, credit limits, lead times, tax/VAT numbers, supplier codes (see [Deferred / Future](#deferred--future)).
- More than one supplier per product, or a supplier↔product join table (see [ADR 0004](../adr/0004-supplier-product-link.md)).
- Supplier-per-line on receiving records.
- Price lists, catalogue feeds, delivery schedules, supplier ratings, multiple currencies.
- Supplier merge/dedupe tooling, CSV import/export, bulk edit.
- Supplier portal, email ordering, document attachments.
- Supplier audit trail visible to cashiers.

## Users and permissions

| Capability | Cashier | Manager | Admin |
| --- | --- | --- | --- |
| View supplier list and detail | Yes | Yes | Yes |
| Create supplier (Suppliers screen) | No | Yes | Yes |
| Quick-create supplier from receive header | No (no receiving access) | Yes | Yes |
| Quick-create supplier from product screen | No (no catalogue access) | Yes | Yes |
| Edit supplier | No | Yes | Yes |
| Archive / restore supplier | No | Yes | Yes |
| View supplier audit trail | No | Yes | Yes |

Notes:

- **Cashier read-only access is deliberate.** The manager is off site during trading hours and the person at the counter has to answer "who supplies this, and who do I ring" — the same reasoning that gives cashiers a read-only dashboard in [`users.md`](users.md).
- Cashier access is view-only: no create, edit, archive, restore, and no quick-create. The quick-create entry points live on screens cashiers cannot open.
- Cashiers do not see the supplier audit trail; audit visibility follows [`users.md`](users.md) §7.

## Definitions

| Term | Meaning |
| --- | --- |
| **Supplier** | A master record for a business the shop buys stock from: name, contact person, phone, email, address, notes, status. Owned by the Suppliers app. |
| **Default supplier** | The single optional supplier reference on a product. A prefill hint for receiving and the product form — never an allow-list or a permission. |
| **Supplier quick-create** | A modal that creates a supplier from its name alone, launched from the receive header or the product form; the new supplier is selected automatically and the calling form keeps its state. |
| **Normalised supplier name** | The name trimmed, with internal whitespace collapsed and uppercased. This is the value uniqueness is decided on. |
| **Active product count** | The number of active products whose default supplier is this supplier. Shown on the list and in the archive confirmation. |
| **Last receiving date** | The post date of the most recent receiving record against this supplier, or "Never". |
| **Archived supplier** | An inactive supplier that cannot be selected on a new receiving record or assigned as a product default, remains resolvable by existing receiving records and product references, renders as "Name (archived)", and can be restored. |

## Functional requirements

### 1. Supplier record

#### 1.1 Fields

| Field | Required | Notes |
| --- | --- | --- |
| Name | Yes | 2–150 characters, non-empty after trimming. Unique on the normalised value. Stored uppercased per the input convention in [`../base.md`](../base.md). Editable; renames are audited. |
| Contact person | No | Free text, 150 characters. The human to ring at the supplier. |
| Phone | No | Free text, 50 characters. |
| Email | No | Validated as an email address when provided. Case preserved per the input convention. |
| Address | No | Single free-text multiline field, up to 500 characters. |
| Notes | No | Free text, up to 1000 characters: delivery days, payment habits, return policy. |
| Status | System | Active / Archived. Default Active. |
| Created at / Updated at | System | Timestamps. |
| Version | System | Optimistic-locking token for edits. |

There is no supplier code, and the internal id is never shown as a business identifier.

#### 1.2 Create

- The system shall provide a **New supplier** form in the Suppliers area, available to Manager and Admin.
- Name is required; every other field may be left empty.
- The name is checked against existing suppliers as the operator types (§1.5) and re-checked server-side on submit.
- On success: the record is created active, an audit entry is written, the Suppliers list refreshes and the detail page opens.
- Creation uses a server-side idempotency key so a double submit creates one supplier.

#### 1.3 Edit

- All fields except status are editable by Manager and Admin.
- A rename is audited with old and new values, and is the only change that can alter what an existing receiving record displays (§2.3).
- Editing a supplier never rewrites receiving records, receiving lines, product records or audit history.
- Edits use optimistic locking (§7); a stale save is rejected rather than overwriting a colleague's change.

#### 1.4 Archive and restore

- Suppliers are **archived, never hard-deleted**. The record and every reference to it remain.
- Archiving requires confirmation and a reason. The confirmation states the **active product count**:

  > "Archive ACME SUPPLIES? 12 active products list this supplier as their default. They keep the reference, marked archived. ACME SUPPLIES will no longer be selectable on receiving records."

- Archiving is **allowed** while active products default to the supplier. The products keep the reference and render it as "ACME SUPPLIES (archived)".
- An archived supplier **cannot** be selected on a new receiving record, assigned to a product, or quick-created again (the name stays reserved by the uniqueness rule).
- Restoring sets the supplier active again with its details unchanged; a reason is required and the action is audited. Restoring does not re-assign it to any product or receiving record.
- Archiving an already-archived supplier, or restoring an active one, is rejected.

#### 1.5 Uniqueness and duplicates

- Supplier names are unique on the **normalised** value: trimmed, internal whitespace collapsed, uppercased.
- A database unique index backs the rule; the service re-checks the same normalised value inside the create/rename transaction so two simultaneous creates cannot both succeed.
- The create form and the quick-create modal check live (debounced ~300 ms) and, on a hit, replace the submit action with:

  > "SUPPLIER ALREADY EXISTS" + **Use this supplier**

- Choosing **Use this supplier** from the Suppliers list opens that supplier's detail; from the quick-create modal it closes the modal and selects the existing supplier in the calling form.
- Matching is exact on the normalised string. No fuzzy or near-name matching in v1.

### 2. Supplier and product relationship

#### 2.1 The default supplier field

- A product carries **at most one default supplier**, a nullable reference (see [ADR 0004](../adr/0004-supplier-product-link.md)).
- The field is optional because non-stock products, child products created for repack mapping, and products created by opening-stock migration have no supplier and no receiving record to derive one from ([`inventory.md`](inventory.md) §1.2, §5).
- The product form shows the supplier as a searchable select; an archived current value is shown as "Name (archived)" and cannot be re-selected once changed.
- The field may be **cleared** at any time; clearing never affects receiving records.

#### 2.2 Written from receiving

- A receive line writes the product's default supplier **only** when **Update master** is ticked on that line, and writes the value from the receiving record **header**.
- An unticked line records the supplier on the receiving record and leaves the product untouched.
- No other path writes the field except the product form and product creation.

#### 2.3 Read from receiving records, not stored as links

- "Which suppliers has this product come from" is a **query over receiving records**, not a stored relationship: receiving records keep the supplier reference permanently, so the history is always exactly what was delivered.
- Receiving records store the supplier **reference only**. A receiving record displays the supplier's current name — marked "(archived)" when archived — because the identity that must not move is which supplier, and renames are audited.
- Renaming a supplier changes what old receiving records display; it never changes which supplier they point at.

### 3. Receiving integration

#### 3.1 Supplier selection

- The receive header requires a supplier for a normal supplier receiving record ([`inventory.md`](inventory.md) §2.3).
- The selector lists **active suppliers only**, searchable by name, contact person and phone, newest-used first.
- An archived supplier is not offered; posting a receiving record against one is rejected server-side.

#### 3.2 Quick-create from the receive header

- A **New supplier** action sits beside the supplier selector. It opens a modal that collects the **name only**.
- The name is checked live (§1.5). On save the supplier is created, selected in the header, and the modal closes.
- **The receive form is untouched**: header fields, every line, quantities, costs, retail prices and the *Update master* states all survive.
- Cancelling the modal changes nothing.
- If the name already exists, the modal offers **Use this supplier**, which selects the existing supplier; the receive form still keeps everything.
- The action is manager/admin only, since receiving is manager/admin only.

#### 3.3 No filtering by supplier

- Selecting a supplier does **not** filter the product search; the whole active catalogue stays searchable.
- Each receive row shows the product's **current default supplier** as a hint next to the product, so a switch is visible:

  > Product: `OIL 5L`  ·  default supplier: `ACME SUPPLIES`

- When the hint differs from the header supplier, the row is marked with a subtle "different supplier" indicator. It never blocks the line.

#### 3.4 Master write on post

- Posting a receiving record with **Update master** ticked and a header supplier sets each ticked line's product default supplier to that header supplier, inside the posting transaction.
- Unticked rows leave the product's default supplier unchanged.

### 4. Screens

#### 4.1 Supplier list

| Column | Notes |
| --- | --- |
| Name | Primary sort key; "(archived)" suffix when inactive. |
| Contact person | "—" when empty. |
| Phone | "—" when empty. |
| Active products | Count of active products defaulting to this supplier; 0 renders as "—". |
| Last receiving | Date or "Never". |
| Status | Active / Archived badge. |
| Actions | View · Edit · Archive / Restore (manager/admin only). |

- Search on name, contact person and phone (partial, case-insensitive, debounced).
- Filter: status (active / archived / all). Default: active.
- Sort: name A–Z. Pagination 25 rows per page.
- Primary action **New supplier** (manager/admin only).
- Empty state: "No suppliers yet — add the first one."; zero results: "No suppliers match your search."

#### 4.2 Supplier detail

Cards, top to bottom:

1. **Identity** — name, contact person, phone, email, address, notes, status badge, created/updated. Actions: Edit, Archive / Restore.
2. **Products** — active product count and a list of those products (name, SKU, on-hand), each linking to the Inventory product screen. This is the current default-supplier view, not "everything ever supplied" (ADR 0004).
3. **Recent receiving records** — the last 10 receiving records: date, supplier reference number, operator, total, linking to the Inventory receiving detail promised by [`inventory.md`](inventory.md) Reporting.
4. **Audit trail** — per §5, manager/admin only; hidden for cashiers.

#### 4.3 Product screen entry point

- The product create/edit form's supplier field is a searchable select of active suppliers with a **New supplier** button beside it.
- The button opens the same name-only modal; on save the new supplier is selected in the product form and all entered product values survive.
- Manager/admin only, since product create/edit is manager/admin only.

### 5. Audit trail

- Every supplier change writes an immutable entry: supplier, actor, timestamp, action, field, old value, new value, reason (where required).
- Actions: create, edit (one entry per changed field, including renames), archive, restore, quick-create (recorded as a create with source `receiving` or `product`).
- A **reason is required** for archive and restore; it is optional for field edits.
- The trail is append-only, never editable, never deleted, and never stores anything beyond the supplier's own fields — no credentials exist in this app.
- Visibility: Manager and Admin. Cashiers do not see the audit trail.

### 6. Validation and errors

- All rules validated server-side; client-side validation is additive and uses identical wording.
- Representative validations and messages:
  - "Name is required."
  - "A supplier with this name already exists." (with **Use this supplier**)
  - "Name must be at least 2 characters." / "Name must be 150 characters or fewer."
  - "Enter a valid email address."
  - "This supplier is archived and cannot be selected on a receiving record."
  - "This supplier is already archived." / "This supplier is not archived."
  - "A reason is required to archive a supplier."
- Inline errors near the offending field; entered form state preserved on failure.
- Archive and restore require an explicit confirmation dialog.

### 7. Concurrency and idempotency

- Uniqueness is enforced by a unique index on the normalised name plus an in-transaction service check.
- Create and quick-create use server-side idempotency keys, so a double submit creates one supplier and one audit entry.
- Edits use optimistic locking via a version token: "This supplier was updated by someone else — reload and retry."
- Archive, restore and rename run in a transaction that locks the supplier row.
- Receiving posting (Inventory) writes the product's default supplier inside its own transaction; a supplier archived mid-post is rejected rather than silently applied.

## UI/UX requirements

- Desktop-first workstation layout; card-based screens consistent with Inventory and Customers.
- The receive header's **New supplier** button sits immediately beside the supplier selector and is reachable by keyboard.
- Modals: dialog semantics, focus trapped while open, Esc cancels, focus returns to the launching control, and no calling-form state is lost.
- The duplicate warning replaces the primary submit action rather than appearing as an error after submission.
- Empty optional fields render as "—" in lists and are omitted from the detail header rather than showing blank labels.
- Archived suppliers are visibly badged and never appear in selection inputs.
- Inline errors near fields; high-contrast light mode default with dark-mode toggle; visible focus indicators; mouse fully sufficient for every action.
- Loading, empty and error states for the list, the detail page and the modal.

## Data and audit requirements

- Owned model: `Supplier` in the Suppliers app, plus its audit model.
- `Product.supplier` is a nullable reference owned by Inventory, pointing at Suppliers; anything read from it beyond the id (name, status) comes through the Suppliers service, never by importing its models ([`../base.md`](../base.md) architecture goal).
- Receiving records store the supplier reference only — no denormalised supplier name, contact details or address on receiving record or receiving line.
- Archived suppliers stay resolvable by receiving records and product references; product records render them as "Name (archived)".
- Supplier master data is mutable, but every edit is audited and no edit rewrites posted receiving records.
- Names are stored normalised-for-comparison only; the display value keeps the operator's entered casing beyond the app-wide uppercase convention.

## Dependencies

| Dependency | Why |
| --- | --- |
| Inventory | Owns the receive header and its supplier selector, the *Update master* rule that writes the default supplier, the product form's supplier field, and the receiving list/detail that supplier history links to. |
| Users / RBAC | Manager/admin write authority, cashier read-only access, and audit-trail visibility rules. See [`users.md`](users.md). |
| Customers | None at runtime. Supplier accounts payable is explicitly out of scope in [`customers.md`](customers.md); suppliers are not customer records and carry no credit or balance. |
| App Settings | None in v1: single currency, no supplier-level tax configuration. |

## Reporting requirements (v1 minimum)

- **Supplier list** with contact details, active product count, last receiving date and status, filterable by status and searchable by name, contact person and phone.
- **Products by supplier** — the active products whose current default supplier is a given supplier.
- **Receiving history by supplier** — provided by Inventory's receiving record list filtered on supplier ([`inventory.md`](inventory.md) Reporting), not re-implemented here.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Commercial terms (code, payment terms, lead time, tax/VAT number) | No purchasing workflow exists to enforce or consume them | Purchasing spec; add as a separate Django app with its own model referencing the supplier, read through the Suppliers service, or as additive nullable columns |
| Supplier merge / dedupe | Not needed at v1 volume; risky without a reference-rewrite audit design | Data hygiene spec |
| Multiple suppliers per product, supplier per receiving line | Receiving records carry one supplier per delivery; changing that is a receiving-model change first (ADR 0004) | Purchasing v2 |
| CSV import / export, bulk edit | Single-shop volume | Data hygiene spec |
| Supplier statements, invoices, balances | Accounts payable is out of scope | Accounts Payable spec |
| Price lists, delivery schedules, ratings | Not part of the described workflow | Purchasing v2 |
| Multiple currencies | Single-currency shop | Multi-currency spec |
| Attachments (delivery notes, contracts) | Needs storage and retention policy | Documents spec |

## Cross-PRD notes

- `inventory.md` §1.2 gains a link from its `Supplier/Vendor` field row to this PRD; §2.3 gains the quick-create action on the header; §2.6 Card A is amended to mention it; the Dependencies row now names this PRD.
- `inventory.md`'s dependency row already promised "supplier selection and quick-create on receive" — this PRD is what that row was waiting for.
- `users.md`'s capability matrix gains "view suppliers" and "create/edit/archive suppliers" rows so the two matrices cannot drift.
- `customers.md`'s non-goal "Supplier accounts payable (out of scope)" now links here, to make clear that only the master record is in scope.

## Acceptance criteria

1. **Create**: a manager can create a supplier with a name alone; every other field is optional and editable later.
2. **Uniqueness**: two suppliers cannot share a normalised name; the create form and quick-create warn live and offer "Use this supplier"; the database rejects a duplicate even under concurrent submits.
3. **Edit**: all fields except status are editable; a rename is audited with old and new values and changes what existing receiving records display without changing what they point at.
4. **Archive**: a manager can archive a supplier even while active products default to it, after a confirmation that states the active product count; the reason is required and audited.
5. **Archived behaviour**: an archived supplier cannot be selected on a receiving record, assigned to a product, or re-created by name; it renders "(archived)" wherever referenced and can be restored.
6. **Quick-create from receiving**: the receive header's **New supplier** action creates a supplier from a name, selects it automatically, and leaves the header, every line and every *Update master* state intact.
7. **Quick-create duplicate**: entering an existing name in the modal offers "Use this supplier", which selects it and preserves the receive form.
8. **Quick-create from product**: the same modal is reachable from the product create/edit supplier field, with the same preservation guarantee.
9. **No supplier filter**: the receive product search stays unfiltered by the header supplier, and rows show the product's current default supplier with a "different supplier" indicator when it differs.
10. **Master write**: posting with *Update master* ticked sets the product's default supplier from the header; unticked rows leave it unchanged.
11. **History**: a product's supplier history is derived from receiving records; two receiving records from different suppliers for the same product both remain visible and correct.
12. **Cashier access**: a cashier can open the supplier list and any supplier detail read-only, with no create, edit, archive, restore, quick-create or audit trail.
13. **Screens**: the list shows active product count, last receiving date and status with search/filter/pagination; the detail shows identity, products, recent receiving records and the audit trail for permitted roles.
14. **Concurrency**: double submits create one supplier; a stale edit is rejected; archiving a supplier mid-receiving-post is rejected rather than applied.

## Open questions

None. All previously identified questions are resolved. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
