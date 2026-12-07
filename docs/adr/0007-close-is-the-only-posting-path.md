# ADR 0007 — The close register is the only way to post a trading session

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/close.md`](../prd/close.md), [`../prd/sales.md`](../prd/sales.md), [`0005-trading-session.md`](0005-trading-session.md)

## Context

`sales.md` §1.3 gave the Sale screen a one-click **Post** action, explicitly without a cash
count, with Close adding "the count and sign-off against the same record". `base.md` defines
Close as "recorded takings vs. manually entered counts, discrepancies, and sign-off", and
`users.md` still carried an open expectation that sign-off is manager/admin only (to be
confirmed in this PRD).

Two paths to the same irreversible state means two of the most important properties of the
system can disagree: a session can be posted without anyone counting the cash.

## Decision

1. **Posting a trading session happens only as the final step of the close register** —
   count, removal, reconcile, close. There is no other path to `POSTED`.
2. **The Sale screen and the Sales manager have no Post action and no link to Close.** The session
   bar shows the open session and its age; it does not end it. Close Register has its own navigation
   entry, and the Dashboard ([`dashboard.md`](../prd/dashboard.md)) links to the same place — always into
   step 1, never a post action of its own.
3. Closing remains available to **any signed-in user**, as settled in [ADR 0005](0005-trading-session.md)
   §6 — "may post" now means "may complete the close register".
4. Step 3 ("reconcile and close") is the posting confirmation: it states the expected and
   counted amounts, any discrepancy, and locks the session on confirmation.
5. `sales.md` §1.3 is amended to point here; its "posting does not require a cash count"
   sentence is deleted, since that is now impossible by construction.

## Consequences

- A day cannot be ended without a cash count, which is the point: no unreconciled session
  can ever become immutable.
- Closing becomes a three-step task even when the count is obviously right; step 3 must be
  fast to confirm or operators will postpone closing, and a session left open across days
  merges trading days into one batch.
- If nobody is present to complete the count, the session stays `OPEN` and keeps
  accumulating sales — the safe failure, since everything in it remains correctable.
- Any future "quick close" feature must reopen this decision rather than adding a second
  endpoint that flips `status` to `POSTED`.
