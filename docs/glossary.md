# Glossary

Shared vocabulary for the POS web app. One term per meaning; when two features
use a word differently, that is recorded here as a defect to resolve, not as a
local convention. PRDs link to this file instead of redefining terms.

## Identity and access

| Term | Meaning |
| --- | --- |
| **User** | A staff account that can sign in: username, display name, role, credentials, status. Owned by the Users feature. |
| **Role** | Exactly one of `CASHIER`, `MANAGER`, `ADMIN`. The single source of truth for authorisation. See [ADR 0001](adr/0001-role-model.md). |
| **Cashier** | The on-floor operator role. Rings sales, takes payment, executes repack, records pay-on-account payments, views receipts and the dashboard read-only. |
| **Manager** | Operational authority: catalogue, receiving, repack mappings, opening stock, customers, credits, owner settlement, cheque and overrides; plus staff administration up to the manager role. |
| **Admin** | Manager authority, staff administration over every account, and the Django admin backend (`is_staff` + `is_superuser`). May or may not be the person who owns the business. |
| **Operator** | The signed-in user credited with an action at the moment it happens (receipt "cashier", stock movement "operator"). Not the same as the account owner of the business. |
| **Password** | The full-strength credential, required on every account and the only credential accepted for `ADMIN` sign-in. |
| **PIN** | A 4–6 digit hashed secondary credential held by every account. Accepted for sign-in by cashier and manager, and for supervisor approval by any role. Never a substitute for the admin password at sign-in. |
| **Sign-in** | Authenticating a username with a password or PIN, creating a server-side session. |
| **Session** | The authenticated state between sign-in and sign-out or expiry. Ends after 15 minutes idle (configurable 1–120 by a manager) or 12 hours absolute. Distinct from a **trading session**. |
| **Trading session** | The store's financial batch: one `OPEN` session at a time, shared by every workstation and mobile client; all completed sales attach to it; posting at close locks it and its sales permanently. See [ADR 0005](adr/0005-trading-session.md). |
| **Lockout** | Automatic ten-minute rejection of an account after five consecutive credential failures. No manual unlock in v1. |
| **`must_change_password`** | Flag forcing the owner to set a new password before doing anything else, applied when someone else chose it. Enforced everywhere, including `/admin`. |
| **Actor** | The user attempting an action that needs authorisation. |
| **Approver** | A manager or admin who authorises the actor's action in the approval modal; always a different account from the actor. |
| **Supervisor approval** | A manager/admin authorising a cashier's blocked action (price override, discount, credit override) by entering username + PIN. Records actor, approver, reason, old value, new value. |
| **Archived user** | An inactive account that cannot sign in, keeps all history, remains restorable, and whose username is permanently reserved. |

## Configuration

| Term | Meaning |
| --- | --- |
| **Business info** | The shop's identity — name, phone, email, website, logo. Shown on receipts, the close report and the sign-in screen. |
| **Business name** | The name the shop trades under, typed by the owner in App Settings. The **only** name printed on a document; the project name (`eixnpos`) never appears on anything a customer sees. Seeded as the neutral placeholder `MY STORE`. |
| **Localisation** | The shop timezone (IANA name) and currency (ISO 4217 code); the two values every date bucket and every amount depends on. |
| **Frozen setting** | A value that can no longer be changed in the interface because a session has been posted. Localisation is the only frozen setting in v1. |
| **Tax category** | A named rate band (e.g. `STANDARD`, `EXEMPT`) that products reference and every sale line snapshots. |
| **Rate version** | One row of a tax category's history: amount plus the date it took effect. Rates are never edited in place. |
| **Operational default** | A value another screen prefills from: product margin, customer credit limit. |
| **Export directory** | The mounted volume path a backup copy is written to, then re-read and hash-compared before success is reported. |

## Documents

| Term | Meaning |
| --- | --- |
| **Receipt** | The **sale** document shown when a sale completes, titled `RECEIPT` when fully paid and `INVOICE` when any part is on account. Owned by Sales. Never the goods-received record. |
| **Receiving record** | Inventory's immutable record of goods arriving from a supplier, with one or more receiving lines; append-only. (Called a "receipt" before the terminology pass.) |
| **Payment receipt** | The `PAY-` document confirming a pay-on-account payment; not a sale receipt and not part of sale numbering. |
| **Return document** | The `RET-` reversal document posted into the current session against a posted sale. |
| **Posted** | The immutable end state of a document: a trading session after the close register, a stock adjustment after its post, a return or void after it is recorded. Always qualified by the document it names, because three of them can be posted and only one of them is a session. |

## Stock and operations

| Term | Meaning |
| --- | --- |
| **Low stock** | A stocked product with a minimum set whose on-hand quantity is at or below it: `stocked AND min_stock_level > 0 AND on_hand_qty <= min_stock_level` ([`prd/inventory.md`](prd/inventory.md) §2.4). |
| **Cutover** | The move from the previous till to this install: reference data staged days before, the physical count and opening stock taken in a closed window, the verification count, then the first trading session ([ADR 0031](adr/0031-cutover-is-staged.md), [`ops/cutover.md`](ops/cutover.md)). |
| **Restore drill** | A quarterly restore of the newest dump into a scratch database, checked against the live one by three counts and recorded in the log; a failed drill blocks the next upgrade ([ADR 0030](adr/0030-dumps-live-30-days-and-leave-the-machine.md), [`ops/restore.md`](ops/restore.md)). |
| **Opening stock** | The audited flow that puts existing physical stock into the ledger at an owner-supplied unit cost, as FIFO layers with source `OPENING_STOCK`. Not a supplier receiving record, not a one-time event; the entry path for a fresh install ([ADR 0015](adr/0015-fresh-ledger.md)). |
| **Physical inventory count** | Counting what is physically on the shelf — at cutover, or during trading once the ledger has drifted — to establish how much stock is really there. The measurement only; posting its difference is a **stock adjustment**. |
| **Stock adjustment** | The audited document that moves on-hand stock to agree with the shelf: counted quantity against the ledger, a cause code and a note, and a manager's post. Writes a `StockMovement` with source `ADJUSTMENT` and the FIFO layer change the quantity implies. See [`prd/inventory-adjustments.md`](prd/inventory-adjustments.md). |
| **Stock count sheet** | The `OPEN` phase of a stock adjustment: the lines a manager started and any signed-in user may fill. No ledger effect until it is posted. The adjustments documents call it simply the count sheet; everywhere else it is qualified as stock, because the close register has a **cash count sheet** ([ADR 0017](adr/0017-stock-adjustment-is-one-two-phase-document.md)). |
| **Adjustment cause** | One of six fixed codes — `BROKEN`, `MISSING`, `EXPIRED`, `SAMPLE`, `COUNT ERROR`, `OTHER` — required on every line that moves stock, defaulted from the document. Personal use is never one of them ([ADR 0022](adr/0022-adjustment-causes-are-coded.md)). |
| **Adjustment difference** | `counted − expected` on a stock adjustment line, fixed at the moment the line was counted, not recomputed at posting ([ADR 0018](adr/0018-adjustment-posts-measured-difference.md)). The stock analogue of the close register's **over / short**; the two are never interchangeable, because one counts stock and the other counts cash. |
| **Backup run** | One attempt to dump the database: start, finish, status, size, who triggered it and from where. The newest run feeds the dashboard; no run appears on a close record. See [ADR 0009](adr/0009-backup-runs-are-recorded.md). |
| **Shop timezone** | The IANA zone held in App Settings, used for every displayed time and for server-side date bucketing. Timestamps themselves are stored in UTC. |

## Cash and closing

| Term | Meaning |
| --- | --- |
| **Close register** | The three-step flow — cash count, cash removal, reconcile and close — that ends the open trading session. The only path to a session being `POSTED`. |
| **Close report** | The one combined PDF a closed session produces from its close record: page 1, the management page (activity counts, takings by method, costs, cash walk, difference, cash removed and kept float); page 2, the category summary. At most three pages, with no denomination grid and no sign-off lines ([ADR 0037](adr/0037-close-report-combined-document-and-category-summary.md)). |
| **Opening float** | The cash declared in the drawer when a session opens. The baseline for expected cash; not a setting. |
| **Blind count** | Counting with the expected figure hidden, so the count is a measurement rather than a confirmation. Applies to the close register's cash count and to a stock count sheet; the stock figures are revealed only at the posting confirmation ([ADR 0024](adr/0024-count-is-blind-while-open.md)). |
| **Cash removal** | The cash taken out at close, by denomination; what stays behind is the kept float. |
| **Kept float** | `counted − removed`; becomes the next session's opening float. |
| **Expected cash** | Opening float + cash tenders − cash refunded on voids and returns + cash payments received on account. |
| **Over / short** | `counted − expected` in cash. Recorded with a reason, never removed by adjusting the count. Distinct from a stock **adjustment difference**. |
| **Denomination** | One coin or note in the configured set (value, kind, label, order). Seeded reference data, not code. |
| **Revenue** | The session's net takings: gross sales less voids and returns — the sum of the takings-by-method rows' net. Tax-inclusive, because retail prices include tax. |
| **Sales tax included** | The tax extracted from the session's net takings — tax on the sale lines less tax on the reversal lines, at each line's stored rate; a void nets to zero. Frozen on the close record at commit. |
| **Net revenue** | Revenue less sales tax included — the turnover the accountant posts, and the base for gross profit and gross margin. |
| **Discounts extended** | The discounts given on the session's non-voided sales, summed; frozen on the close record as an informational figure (a return is refunded at the discounted price, so a discount is not added back). |
| **Cost of goods sold (COGS)** | The FIFO cost of the units a session sold, net of voids and returns: per sale line, quantity × the unit cost captured at the sale (the weighted average of the layers it consumed), less the same for reversal lines. Frozen on the close record at commit, rounded once per category and summed. |
| **Gross profit** | Net revenue minus cost of goods sold, from the close record. Not profit in the accounting sense — rent, wages and every other cost lie outside the record. |
| **Gross margin** | Gross profit as a percentage of net revenue, one decimal place (`0.0%` on zero net revenue), from the close record. |
| **Category summary** | Page 2 of the close report: one row per product category — units, net sales (excluding tax), share of net sales, cost of goods sold, gross profit and margin — net of voids and returns, uncategorised products under `Uncategorised`, frozen on the close record with the category names in force at close. |
| **Accountant's file** | The JSON document written at every committed close into `reports/accounting/01-raw/` under the export directory (the raw drop of the accountant's pipeline), carrying the report's accounting figures trimmed to what the accountant's agent uses — contract version 3. The PDF stays the human copy, produced on demand. |

## Sales and reversals

| Term | Meaning |
| --- | --- |
| **Sale** | A completed transaction: header, sale lines and tender lines, attached to the trading session that was open at completion. |
| **Sale number** | The sale's single public identifier: a per-store integer assigned at completion, displayed zero-padded, immutable and never reused. The pad is presentation only — numbering continues past `999999`. |
| **Sale status** | `COMPLETED` or `VOIDED`. There is no draft status; a sale row exists only from completion. |
| **Void** | Reversing a sale whose trading session is still open: the sale becomes `VOIDED` and the money and stock are reversed by a linked reversal record in the same session. Final — there is no un-void. |
| **Return** | Reversing all or part of a posted sale: a `RET-` document posted into the current open session, linking the original sale, which is never modified. |
| **Reversal record** | The one document type behind both void and return: reversed tenders, restored stock and any credit reversal, linked to the original sale and the session it was posted into. |

## Purchasing (suppliers)

| Term | Meaning |
| --- | --- |
| **Supplier** | A business the shop buys stock from: name, contact person, phone, email, address, notes, status. Not a customer, and it carries no balance or credit. |
| **Default supplier** | The single optional supplier reference on a product — a prefill hint for receiving, never an allow-list or a permission. See [ADR 0004](adr/0004-supplier-product-link.md). |
| **Supplier quick-create** | A name-only modal that creates a supplier from the receive header or the product screen, selects it in the calling form, and leaves that form's entered state intact. |
| **Normalised supplier name** | The name trimmed, internal whitespace collapsed and uppercased — the value that uniqueness is decided on. |
| **Archived supplier** | An inactive supplier that cannot be selected on a new receipt or assigned to a product, remains resolvable by history, renders "(archived)", and can be restored. |

## Business ownership (not identity)

| Term | Meaning |
| --- | --- |
| **Owner account** | The single Customer record flagged as owner — the business owner's *customer* ledger, used for personal charges and owner-funded purchases. It is **not** a login and **not** the `ADMIN` user. |
| **Owner charge balance** | The credit balance of the owner-marked customer: amounts charged to the owner and not yet settled. |

User accounts and customer records are separate domains: an `ADMIN` account is a
system role, and the owner account is a customer ledger. Neither implies the other.