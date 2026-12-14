# Dashboard — Implementation Spec

- **Implements:** [`../prd/dashboard.md`](../prd/dashboard.md)
- **Conventions:** [`README.md`](README.md) · **Depends on:** `sales`, `inventory`, `close`, `app_settings` · **Owns no tables**

## 1. Shape

One read endpoint assembles every card, because the screen is "at a glance" and five round-trips on a shop LAN is five chances to render a half-empty dashboard. Reads only; the two actions (close, backup/export) are links and calls owned by `close`.

```
GET /api/dashboard
{
  "as_of": "2026-12-06T14:32:05+11:00",
  "session": {"ref":"S-000012","opened_at":"…","opened_by":"A. JAMES","age_seconds":12140,
              "state":"OPEN","revenue":"4310.25","cash":"2810.00","card":"900.25",
              "on_account":{"count":6,"total":"600.00"}} | null,
  "last_session": {…} | null,
  "top5": {"today":[…],"week":[…],"month":[…]},
  "chart": {"from":"2026-11-07","to":"2026-12-06","points":[{"day":"2026-11-07","revenue":"0.00","sales":0}, …]},
  "stock": {"out": 1, "low": 4},
  "backup": {"at":"…","status":"SUCCEEDED"} | null
}
```

`session: null` ⇒ the client renders "No session open" plus `last_session` (the most recent posted session: ref, closed_at, closed_by, revenue).

## 2. Session figures

All net of voids and returns, scoped to the open session — **composed from the sales reporting service, never queried from this app**:

```python
sales.services.reporting.session_totals(session_id) -> {
    "revenue": Decimal, "cash": Decimal, "card": Decimal,
    "on_account": {"count": int, "total": Decimal},
}
```

The aggregation lives in `sales`, which owns the tables (`spec/README.md` coupling budget, rule 2). This endpoint calls it and reshapes it; it contains no SQL of its own.

`revenue` is a sale total; the three method figures are tender-net. They reconcile only because every sale's tenders sum to its total — a test asserts `cash + card + cheque + on_account == revenue` for a fixture set, and that assertion is written against the DTO, not against a table.

## 3. Top 5

`sales.services.reporting.top_products(from_utc, to_utc, limit=5)` — one grouped query per period **inside the sales app**, already net of returns (it subtracts reversed quantities and drops rows whose net qty ≤ 0).

Periods: today = local day; week = Monday 00:00 local to the next Monday; month = calendar month. All three are returned in one payload — three cheap aggregates beat three tab-switch requests, and short-circuiting the week/month tabs would put period arithmetic in the client.

## 4. 30-day series

`sales.services.reporting.daily_revenue(from_utc, to_utc)` returns `[{day, revenue, sales}]` bucketed on **UTC ranges supplied by the caller**:

1. this app builds the 30 local dates ending today (`shop_tz`) and the `[from_utc, to_utc)` bounds per bucket;
2. passes them down; the sales service groups by those bounds — never `DATE(completed_at)`, which buckets in UTC and files a 23:40 sale under tomorrow (base.md "Time conventions");
3. this app merges the result into 30 slots, zero-filling missing days, and marks the final point `partial: true`.

Bucket arithmetic stays with the caller because "what is a day" is a shop-timezone question; the grouping stays with the owner because "what is revenue" is a sales question.

## 5. Stock alerts and backup

- `stock.out` = `inventory.services.out_of_stock_count()`, `stock.low` = `inventory.services.low_stock_count()` — the inventory definitions, not a second copy: out is `on_hand_qty <= 0` for an active stocked product whatever its minimum, low is the minimum rule and excludes what is out.
- `backup` = newest `BackupRun` reduced to `{at, status}`; a `RUNNING` row older than ten minutes is returned as `status: "STALE"` so the card can say "did not finish" without the client owning that rule.

## 6. Actions

- **Close** → a link to `/close`; the dashboard posts nothing.
- **Back up now** → `POST /api/backups` (close spec §6), then refresh the card.
- **Export a copy** → close spec §6; a cashier's request carries the approval modal payload (`approver_username`, `approver_pin`) and is rejected with `403 approval_required` when absent.

## 7. Tests

| Invariant | Test |
| --- | --- |
| Bucketing | a sale at 23:40 local appears in that local day, not the next |
| Zero fill | 30 points returned even with 3 days of no sales |
| Session scope | closing the session makes `session: null` and populates `last_session` |
| Netting | a void and a return reduce revenue, cash and the top-5 quantity |
| Reconciliation | `cash + card + cheque + on_account == revenue` on a fixture |
| Periods | week starts Monday, month is calendar, today is the local day |
| Stock alerts | `stock.out` and `stock.low` equal `len(inventory.services.out_of_stock())` and `len(inventory.services.low_stock())`; a product at zero with no minimum counts as out, never low |
| Backup | stale `RUNNING` renders `STALE`; no run renders `null` |
| Read-only | `GET` mutates nothing; no other verbs exist on `/api/dashboard` |
| Coupling | `import dashboard.services` pulls no other app's models; every figure comes from a service DTO |
| Permissions | every role may read; no role-dependent fields |

## 8. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| D1 | One endpoint for all cards | five requests on a LAN is five chances of a ragged screen |
| D2 | Buckets computed as UTC ranges, not `DATE()` | the timezone rule is the whole reason the dashboard can be trusted |
| D3 | Top-5 netted in a second query, not a correlated subquery | readable plan, and the pending-days case stays fast |
| D4 | `STALE` computed server-side | the ten-minute rule must not exist in two clients |
| D5 | No caching | the open session changes constantly; a 60 s stale revenue figure is a bug report |
