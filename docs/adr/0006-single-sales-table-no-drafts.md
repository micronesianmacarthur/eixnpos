# ADR 0006 — One sales table, no draft table, one reversal document

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/sales.md`](../prd/sales.md), [`0005-trading-session.md`](0005-trading-session.md), [`0003-credentials-and-sessions.md`](0003-credentials-and-sessions.md)

## Context

`sales.md` §7 specified `DraftSale` rows auto-saved after every cart mutation, with recall
and hold. That existed because a session-staged model needed somewhere for unfinished work
to live. With completion writing the sale immediately (ADR 0005) the draft table's purpose
goes with it, and the owner has ruled that unfinished carts are not persisted at all.

Separately, "void" and "return" were at risk of becoming two schemas — one a status flip
with reversed tenders, one a new document — which would duplicate every money and stock
reversal rule.

## Decision

1. **Unfinished carts are not persisted** — no draft table, no cart in browser storage, no
   server-side cart row. A sale row exists only from the moment Complete Sale commits.
2. **Sale statuses are `COMPLETED` and `VOIDED`.** There is no `DRAFT` status. `VOIDED` may
   be set only while the sale's trading session is `OPEN`.
3. **One reversal document type serves both void and return.** It carries the refunded
   money, the restored stock and any credit reversal, links the original sale, and is
   written into the trading session that is open when the reversal happens.
4. **Void** = a sale whose session is still `OPEN`: the sale's status becomes `VOIDED` and
   the linked reversal record is written in the same session.
5. **Return** = a reversal against a sale whose session is already `POSTED`: the reversal
   record goes into the current open session, and the posted sale row is never modified.
6. Reversal documents are immutable once their own session is posted, on the same rule as
   sales.

## Consequences

- A refresh, a crash, a browser close or a sign-in timeout now loses the cart. `users.md`
  §3.4 and [ADR 0003](0003-credentials-and-sessions.md) both assumed a persisted draft made
  session expiry lossless; both must be amended, and the sale screen must warn rather than
  promise recovery.
- "Hold" and "recall" disappear from the sale screen; the only durable cart state is a
  completed sale.
- Because the posted sale is never modified, "was this sale returned?" is answered by
  querying reversal records, not by reading a field on the sale.
- Every report that states takings must read sales **and** reversals, and the two are
  attributed to different sessions when a return lands after a post.
- Reusing one reversal table means every new tender method must implement reversal once,
  not once per reversal type.
