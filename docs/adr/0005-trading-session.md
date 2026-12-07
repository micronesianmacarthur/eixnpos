# ADR 0005 — The trading session is the reconciliation batch; sales persist at completion

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/sales.md`](../prd/sales.md), [`../prd/inventory.md`](../prd/inventory.md), [`0003-credentials-and-sessions.md`](0003-credentials-and-sessions.md)

## Context

`sales.md` had no session concept and consumed stock at sale completion; `inventory.md`
§3.2 claimed consumption "at ring time" with a void "before session post" restoring it,
and referenced "the global sales session concept" that no PRD defined. `base.md` gives
Close (end-of-day cash-up) its own feature but nothing to attach the day to.

Two models were live: a staged batch that only commits at close (durable only after
reconciliation, drafts held in a separate table), and immediate persistence with the
session used purely as the financial grouping.

## Decision

1. **One trading session exists per store at a time**, shared by the main workstation and
   every mobile client. Its status is `OPEN` or `POSTED`, and the `OPEN → POSTED`
   transition is one-way.
2. **Every completed sale carries the `session_id` that was open when it was rung**, on
   every device, regardless of which user rang it.
3. **Complete Sale writes and deducts immediately**: the sale header, its lines, its
   tender lines, the FIFO consumption and the stock movements all commit in one
   transaction at the moment the operator completes. Nothing is staged until close, and
   a crash after that commit loses nothing.
4. **Stock is deducted at completion**, not at ring time and not at session post. The
   session does not gate or delay inventory — `inventory.md` §3.2's wording is corrected
   to match.
5. **Posting means locking the batch**: closing and reconciling a session moves it to
   `POSTED`, after which the session and every sale in it are immutable — never reopened,
   never edited.
6. **A session is opened and posted by a person, never by a timer.** Any signed-in user —
   cashier, manager or admin — may open a session, and may post it by completing the close
   register ([ADR 0007](0007-close-is-the-only-posting-path.md)). There is no auto-open at
   the first sale, no midnight auto-post, and no inactivity timeout that closes a session:
   a session stays `OPEN` until someone posts it.

## Consequences

- The day boundary is the session boundary, not calendar midnight. A session left open
  across trading days merges them into one batch; Close must surface session age so this
  is visible rather than silent.
- A sale cannot exist without an open session, so the sale screen must refuse to complete
  — and, because carts are not persisted (ADR 0006), must warn before a cart is built —
  when no session is open.
- Reconciliation, takings and cash-up all key on `session_id`, which makes Close a
  matter of counting against one batch instead of reconstructing a date range.
- Reports must distinguish sales of the open session from posted sessions, because only
  the former can still change.
- Any future multi-store or multi-till-per-store split reopens this decision: one
  open session per store is what makes "the day" unambiguous.
