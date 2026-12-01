# Payment.voided_by — where the removing operator is visible

**Decision.** Removing a recorded payment now records the operator on the
`Payment` row itself (`voided_by`), not only on the reversing ledger entry that
invoice tenders create. The field is nullable, so payments voided before this
column shipped keep `voided_by = NULL` and serialise unchanged.

**Task:** t_d834a2ac — Add voided_by audit field to Payment (follow-up 4 from
review #309).
**Scope:** migration `sales.0016_payment_voided_by`, `TransactionService.void_payment`,
`PaymentSerializer`, the sales-manager sale drawer, and the Django admin.

## Write path

`TransactionService.void_payment(payment_id, by=...)` writes `voided`,
`voided_at` and `voided_by` in one `save(update_fields=...)` inside the same
atomic block that neutralises the payment and appends any ledger reversal.
`by` is the authenticated user supplied by
`DELETE /api/sales/<sale_id>/payments/<payment_id>/`; when no operator is
passed (shell/service callers) it defaults to the sale's cashier — the same
default the ledger reversal already used.

## Read path

`PaymentSerializer` (and therefore every `SaleSerializer.payments` entry
returned by the sales API) adds:

| field | type | meaning |
|---|---|---|
| `voided_by` | `int \| null` | user id of the operator who removed the tender |
| `voided_by_username` | `string \| null` | that operator's username, or `null` |

Both are read-only in the serializer; audit columns are never client-writable.

## Where it is displayed

- **Sales-manager sale drawer → Payments tab.** A removed tender renders a
  `Removed` badge plus `by @<username> · <when>`. If the username is missing the
  row falls back to `by operator #<id>`, and rows voided before this column
  shipped show `operator not recorded`.
- **Django admin → Payments.** `voided_by` is a column in the payment list, so
  an auditor can filter/scan by operator.

## Where it is deliberately not displayed

- **Receipts.** `ReceiptGenerator` filters `payments.filter(voided=False)`:
  a removed tender was never captured money, so it is not printed at all. The
  operator therefore has no receipt surface.
- **Cash-up / session summary.** `sales.cash` and `sales.summary` likewise
  count only non-voided tenders; the drawer figures never include a removed
  tender, so the operator has no cash-up surface either.
- **POS cart panel.** Once a tender is removed the row disappears from the
  live payment list; the cart does not render voided rows.

If an operator-facing removal history is wanted on a receipt or cash-up later,
it should be a separate "removed tenders" section fed by the same fields, not a
change to the money totals.
