# Cutover runbook — go-live day

The sequence that moves the shop from the old till to this one. Read [ADR 0015](../adr/0015-fresh-ledger.md) (clean ledger, cutover is a count), [ADR 0031](../adr/0031-cutover-is-staged.md) (staged, measurements on the day), [`../prd/inventory.md`](../prd/inventory.md) §5 (opening stock) and [`../prd/customers.md`](../prd/customers.md) §2.3 (opening balances).

## 1. Who does what

| Role | Owns |
| --- | --- |
| Engineer | host, compose, `.env`, image, migrations, backup path, the import run |
| Manager | staging data entry, the count, the verification, the first session |
| Owner | unit costs, the outstanding credit list, the business info, approval of a rollback |

## 2. Phase 1 — staging, days before

The old till keeps trading throughout. Nothing here touches stock or balances.

1. Host prepared per [`deployment.md`](deployment.md) §6: containers up, `migrate`, `bootstrap-admin`.
2. **Smoke-test the install before anyone types a real product** — `scripts/smoke-test.py` against the host ([`deployment.md`](deployment.md) §12): health, sign-in, a one-row CSV, a backup, that dump loaded back, a sale and a close. It proves the four things a shop cannot discover are broken at 17:00 on a Friday. On a fresh install its rows are obviously test rows; delete them (or start from a `down -v` and re-install) before the count.
3. Sign in as admin and complete Business Info (name, phone, email, website, logo), localisation (`Pacific/Pohnpei`, USD) and the `STANDARD` tax category at 0%.
4. Check the seeded denominations against the drawer actually in use; add or deactivate so the close register matches the coins and notes on hand.
5. Create the categories. They drive the SKUs, and the opening-stock CSV needs each product's category by name.
6. Type the suppliers, or leave them for quick-create during receiving.
7. Create staff accounts: each cashier and manager, with a PIN, flagged to change the password at first sign-in.
8. **Train on a staging copy, not on the live install.** A test sale, a void, a return, a count sheet and a close all write rows; running them on the install that goes live is how a test sale ends up in the shop's first day. Use the same image against a scratch database on the host or another machine, and repeat it until each cashier has done a sale and each manager a count.
9. Confirm the two things that cannot be created for the owner later: the **cost per product** and the **outstanding credit per customer**.
## 3. Phase 2 — the go-live window

Shop closed for trading. Expect an evening, not a day.

1. **Close the old till.** Take its final close/Z-report and record the last sale number. This is the boundary of the old ledger; nothing in this install will ever reference anything before it.
2. **Physical count.** Count the shelf by product — every stocked product, with its parent/child packing in mind ([`../prd/inventory.md`](../prd/inventory.md) §4). Paper or phone, but one sheet.
3. **Opening stock.** Import the CSV (`name, category, cost, qty, price, min_stock`) — products and their opening layers at the owner's cost in one audited batch. The import is all-or-nothing: a rejected row leaves nothing behind and the count still stands. For a catalogue already typed, use the manual opening-stock form per product instead.
4. **Customers.** Create each customer carrying a balance with its **opening balance** (bounded by its credit limit), flag the owner account, and set the default credit limit in App Settings. A customer cannot hold a credit limit until its **credit profile is enabled** — on-account sales refuse one without it — so tick that first, then set the limit. Customers with no balance can be added later, during trading.
5. **Verification.** Start a stock adjustment over the stocked products and compare what the ledger now says with the count sheet. A sample of ten to twenty products is enough when the CSV was machine-generated; verify every line if the quantities were typed by hand. Differences should be zero — a non-zero difference is an entry error, found now rather than at the end of the first trading day.
6. **First session.** Open a trading session with the opening float — the cash actually in the drawer at that moment.
7. **Point of no return.** Everything above can be repeated. The moment a real sale is completed, the old till stays frozen: corrections from then on are voids, returns and stock adjustments, not a second go-live.

## 4. Phase 3 — immediately after

1. Ring the first real sale. Check the product's movement history shows the consumption, and that the receipt title is right for the tender.
2. Take a backup now, and copy it off the machine the same day.
3. That evening, run the first close register: count the cash, reconcile, close. Compare the expected figure to the drawer.
4. Watch the dashboard for the first week: low stock, the session card, the backup card.
5. Leave the old till installed and readable ([ADR 0015](../adr/0015-fresh-ledger.md)); nothing here reads from it, and the owner decides when it is retired.

## 5. If it goes wrong

| When | Do |
| --- | --- |
| Before step 7 (no real sale yet) | Fix forward. A failed CSV import posts nothing; drop the database, re-import, re-verify. The old till is untouched and can resume trading at any time. |
| After step 7 (a real sale exists) | Do **not** restore the pre-cutover state — it would delete the sales the shop has taken. Correct with a void, a return or a stock adjustment, and fix the defect. |
| The install is unusable after step 7 | Stop, tell the owner, and let them decide: trade on the old till again (which means re-counting and starting over) or wait for a fix. That is their decision, not the engineer's. |

## 6. What the shop walks away with on day one

A ledger that describes only what happened after the count, a shelf that equals the ledger, every account customer's real balance, a first session with a known float, a dump copied off the machine — and a physical count that can be repeated any time, which is what the adjustments feature exists for.

## 7. Rehearsal log

One line per rehearsal, on a **fresh install from the image** — not a developer's machine, because the image is what the shop runs. A rehearsal that fails is a cutover that would have failed at 21:00 with the shop closed.

| Date | What was rehearsed | Result | By |
| --- | --- | --- | --- |
| 2026-12-16 | The whole of §2 and §3 on a fresh `compose up` (empty database, MySQL 8.4.13, port 18091): `bootstrap-admin` typed at the console, Business Info, three categories, an 11-product opening-stock CSV (one new category), two customers with opening balances, the first session with a $40 float, one cash sale, a backup, and the first close | **Passed end to end**, with three notes: (a) `bootstrap-admin` is interactive on purpose and needs a TTY — `docker compose exec app` from a real terminal, not a piped script; (b) a customer refuses a credit limit until its credit profile is enabled (§3 step 4 now says so); (c) the seeded drawer carries both a `$1 coin` and a `$1` note, so check them against the actual drawer (§2 step 3). Verified: the CSV's 11 products matched the ledger exactly, the sale posted `$49.00`, the backup ran **inside the image** (105,254 bytes, on the host's export dir), and the close reconciled to `difference: 0.00` | Hermes |
