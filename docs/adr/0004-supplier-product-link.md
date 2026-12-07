# ADR 0004 — Supplier–product is one default supplier on the product, not a join table

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/suppliers.md`](../prd/suppliers.md), [`../prd/inventory.md`](../prd/inventory.md)

## Context

`inventory.md` §2.3 puts a **single supplier on the receiving header**, and §1.2
already gives every product an optional `Supplier/Vendor` field described as the
"default/last-known supplier", which §2.7 overwrites when the operator ticks
*Update master* on a receive line.

The live alternative was a supplier↔product join table: several suppliers per
product, chosen per product and populated automatically from receiving records. It was
live because a shop genuinely buys the same product from different suppliers, and
a single field looks like it loses that information.

## Decision

1. A product has **at most one default supplier**, a nullable reference on the
   product. It is a prefill hint, never a permission or an allow-list.
2. Receiving writes it **only** when *Update master* is ticked on that line; an
   unticked line records the supplier on the receiving record and leaves the product
   untouched. There is no other writer except the product edit screen.
3. **Supplier history per product is derived from receiving lines**, not stored as
   links: "suppliers this product came from" is a query over receiving records, always
   consistent with what was actually delivered.
4. There is **no supplier↔product join table** in v1, and the receive screen does
   **not** filter products by the header supplier.
5. A product may have no supplier at all — non-stock, child and migrated products
   are valid without one.

## Consequences

- Multi-sourcing works, but it is expressed on receiving records, not on the product: the
  same product can arrive from supplier A today and supplier B tomorrow with no
  change to any supplier–product structure.
- Archiving a supplier must leave the product reference intact (rendered as
  "Name (archived)"), or historical product records lose their provenance.
- The "products for this supplier" view is the set whose current default supplier
  matches; it is deliberately not "everything this supplier ever supplied". The
  latter is a receiving record query and belongs in reporting, and conflating the two
  would make the product filter lie.
- If the shop ever needs several suppliers recorded *on one delivery*, the change
  starts at the receiving record (supplier per line), after which a join table may be worth
  revisiting. Product-side structure alone can never express it.
