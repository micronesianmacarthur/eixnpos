# ADR 0016 — Stock adjustments post under manager authority, not supervisor approval

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`../prd/users.md`](../prd/users.md) §2, §4, [`0002-fixed-role-capabilities.md`](0002-fixed-role-capabilities.md), [`0015-fresh-ledger.md`](0015-fresh-ledger.md)

## Context

[`../base.md`](../base.md) "Next up" requires an adjustment to carry "a reason, an approver and an audit trail". The doc set already has two mechanisms that could supply the approver, and they are not interchangeable:

- **Fixed role capabilities** ([ADR 0002](0002-fixed-role-capabilities.md)) — a capability exists for a role or it does not, enforced in the service layer.
- **Supervisor approval** ([`../prd/users.md`](../prd/users.md) §4) — a manager or admin authorises a cashier's blocked action by entering username + PIN in a modal, always as a different account from the actor, and §4.5 states that with no eligible approver on site the action is unavailable: no queuing, no remote approval.

This shop runs with cashiers on the floor and the owner/manager off site during trading hours. Supervisor approval for stock would therefore either block every count until a manager is physically present — which is exactly how shelf-versus-ledger drift accumulates — or require a second manager, which the business does not have.

The count itself is unskilled labour on the floor: walking the shelf and typing quantities. Posting is the act that changes the ledger.

## Decision

1. A stock adjustment is **posted only by role `MANAGER` or `ADMIN`**, and posting is a role capability, not a supervisor-approval event.
2. A manager or admin **initialises** an adjustment; they may also fill the count sheet themselves.
3. A **cashier may populate an open count sheet** — add or edit counted quantities and reasons — and save it. A cashier may never post, and no PIN path exists to let them.
4. **Supervisor approval ([`../prd/users.md`](../prd/users.md) §4) stays scoped to sales overrides.** It is not extended to inventory.
5. The capability matrix in [`../prd/users.md`](../prd/users.md) carries the rows for these capabilities and remains the single statement of authority.

## Consequences

- **No cashier-initiated adjustment.** A cashier who finds breakage with no manager present cannot post it; the sheet waits. The shop accepts a recording delay in exchange for every posted adjustment bearing a manager's name. The mitigation is workflow — a manager opens a sheet before trading and cashiers fill it during the day — not a permission.
- **A manager posting their own count is not an approval** and needs no second account, so a single-manager shop can keep its ledger true. The audit record names the actor; there is no actor/approver pair to reconcile.
- **The adjustment document can never be used to move stock without a manager account.** If the business later wants cashier-posted adjustments, that is a new ADR replacing this one, not an extension of §4.
- The wording in [`../base.md`](../base.md) "an approver" is now read as "a manager's post": the manager is the authority, not a second signature on a cashier's action.
