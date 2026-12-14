# Suppliers — Implementation Spec

- **Implements:** [`../prd/suppliers.md`](../prd/suppliers.md) (ADR 0004: one default supplier per product)
- **Conventions:** [`README.md`](README.md)
- **Django app:** `suppliers` · **Build order:** third (before inventory, which points at it)

## 1. Model

**`Supplier`**

| Column | Type | Notes |
| --- | --- | --- |
| `name` | varchar(150), not null | stored uppercased per the input convention |
| `name_normalised` | varchar(150), **unique** | trimmed, whitespace collapsed, uppercased — the uniqueness key |
| `contact_person` | varchar(150), null | |
| `phone` | varchar(50), null | |
| `email` | varchar, null | validated |
| `address` | varchar(500), null | free text |
| `notes` | varchar(1000), null | |
| `is_active` | bool | archived flag |
| `version` | int | optimistic locking |

No `supplier_code`. The id is never shown as a business identifier.

## 2. Unique names and quick-create

- `name_normalised` is written by `save()` through `normalise(name)`; the unique index is the real guard, the service check is the friendly error.
- `GET /api/suppliers/lookup?name=…` → `{exists, id?, display_name?}` for the live check (debounced 300 ms client-side).
- `POST /api/suppliers/quick` `{name}` → `201 {supplier}` or `409 supplier_exists {existing: {id, name}}`. The client's **Use this supplier** button uses that `existing` id — the server never silently merges.

## 3. Default supplier on products

`inventory.Product.supplier` is a nullable FK to `suppliers`, declared in inventory's migrations with `on_delete=PROTECT` (a supplier cannot be deleted; it is archived). Inventory must never join to it for display: `suppliers.services.display_names(ids)` returns `{id: "NAME"}`, and `suppliers.services.get(id)` returns a DTO, so archiving and renaming stay in one place.

## 4. Archive and restore

`archive(actor, supplier, reason)`:

1. `select_for_update` the row;
2. count active products defaulting to it via `inventory.services.active_product_count_for_supplier(id)`;
3. write audit with the count;
4. set `is_active = False`.

The count is returned to the client **before** confirmation (the PRD's warning text needs it), and again after archiving for the audit. Restore is the inverse and re-checks that no *other* active supplier now holds the normalised name (it cannot: uniqueness is global).

## 5. History

- `GET /api/suppliers/{id}` → identity + `active_product_count` + `products` + `last_receiving_at` + `recent_receivings[10]`.
- All come from inventory: `inventory.services.active_product_count_for_supplier(id)`, `inventory.services.products_for_supplier(id)` (the detail's Products card, PRD §4.2 card 2) and `inventory.services.receiving_history_for_supplier(id, limit)`.
- "Suppliers this product came from" is **not** stored here; it is a query in inventory over receiving records (ADR 0004) and is exposed by `inventory.services.supplier_history_for_product(product_id)`.

Circular import note: `inventory` imports `suppliers` for the FK; `suppliers` imports `inventory.services` **inside functions**, never at module import time. A test asserts that importing `suppliers.services` alone does not touch inventory models.

## 6. API

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/suppliers` | 25/page; search name/contact/phone; filter active/archived/all; sort name |
| `POST` | `/api/suppliers` | name required; `Idempotency-Key` `suppliers.create` |
| `GET/PATCH` | `/api/suppliers/{id}` | optimistic locking |
| `GET` | `/api/suppliers/{id}/audit` | that supplier's audit entries, newest first, paginated; **manager and admin only** — the detail page's audit card (PRD §4.2 card 4, §5) |
| `POST` | `/api/suppliers/{id}/archive` · `/restore` | `{reason}`, returns the affected count |
| `GET` | `/api/suppliers/lookup` | live duplicate check |
| `POST` | `/api/suppliers/quick` | name-only creation for the receive header and product form |
| `GET` | `/api/suppliers/options` | active suppliers for selectors (id, name), cached 30 s |

## 7. Frontend

`/suppliers` list + `/suppliers/:id` detail, both signed in for reads and gated for writes. The detail is a **page**, not a drawer and not a `?supplier=<id>` state on the list: identity, the default-supplier products, the last ten receivings and — manager/admin only — the audit trail, per PRD §4.2. The id lives in the path, so a supplier is a URL a manager can send to another manager, a browser back button that works and a refresh that lands where it was.

The list's **View** is a link to that page; the create, edit and archive/restore dialogs stay as they are, opened from the list's row actions and from the detail's own **Edit**, **Archive** and **Restore**. Nothing in the list's row action writes `?supplier=` into the query string.

The **New supplier** action exists on the list, in the receive header (`sales`-owned screen, `inventory`-owned form) and on the product form, all calling the same `SupplierQuickCreate` modal component that preserves the calling form's state (no navigation, no unmount).

## 8. Tests

| Invariant | Test |
| --- | --- |
| Name uniqueness | `ACME`, `acme ` and `ACME  LTD`-style whitespace variants collide; second create → 409 with the existing id |
| Quick-create | creates from a name only; the calling form's rows survive (component test) |
| Archive with products | allowed, count reported, product still renders `NAME (archived)` |
| Archived selection | not offered in `/options`; posting a receiving record against it is rejected by inventory |
| Rename | audit row; receiving records display the new name without being modified |
| Restore | reactivates; role rules enforced (manager cannot touch an admin-only action — none here) |
| Authority | cashier can `GET` list/detail, cannot `POST/PATCH` |
| Circular import | `import suppliers.services` does not import inventory models |
| Coupling | `import suppliers.services` imports no other app's models; cross-app reads go through the caller's named service functions only |
| Quick-create visibility | a quick-created supplier is in `/api/suppliers/options` on the very next read — the create clears the 30 s cache (decision P4) |
| Detail page | `/suppliers/:id` renders PRD §4.2's cards from one `GET /api/suppliers/{id}`; a cashier sees no audit card and is 403 on `/api/suppliers/{id}/audit`; an unknown id is a not-found state, not a blank page; the list's View links there and a refresh keeps the page |

## 9. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| P1 | `name_normalised` stored, not computed per query | a functional index over `LOWER(TRIM(...))` is the same idea with less portability |
| P2 | `PROTECT` on the product FK | archiving must never cascade; suppliers are archived, not deleted |
| P3 | Cross-app data via DTOs and late imports | keeps the FK (allowed) but not the join (not allowed) |
| P4 | `/options` cached 30 s | the receive selector is used on every line; a stale picker for 30 s is harmless, and **create, rename, archive and restore** invalidate it — a quick-created supplier that the picker did not show for 30 s was the bug this row exists to prevent |
