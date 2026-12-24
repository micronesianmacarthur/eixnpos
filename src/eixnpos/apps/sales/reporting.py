"""The sales figures other apps read: session totals, the close record's breakdown, cost of goods
sold, the drawer's cash flow, and calendar (§2.1).

`close` and `dashboard` never query a sales table; they call one of the functions here and
receive a DTO (README §2.1 rule 2, "Aggregates are owned by the data owner"). The grouping lives
in this module because "what is revenue" and "what is a cash refund" are Sales' questions; the
caller owns only what to do with the answer.

The dashboard adds two calendar reads beside the session ones: `top_products` (§3) and
`daily_revenue` (§4). Both are net of voids and returns, and both filter on the UTC bounds the
caller computed in the shop timezone — never on `DATE()` of a UTC column, which buckets in UTC
and files a 23:40 local sale under tomorrow (README §4). Neither read decides where a day starts;
the caller does that with `app_settings.services.shop_tz`.

Two different questions, deliberately answered differently:

- **Takings** (`session_totals`) are the revenue view: a voided sale contributes nothing at all —
  not its total, not its tenders, not its refund — and a return reduces the method it refunded
  through. So the methods sum to `revenue`, which is `gross - void total - return total`, and the
  report's "takings by method" can be checked against the sale totals by eye.
- **Cash flow** (`cash_flow_in_session`) is the drawer view: the cash physically taken in (every
  cash tender in the session, read net of its change) and the cash physically paid out (every
  cash refund from a void or a return posted into the session). Expected cash is built from this
  one (close spec §2, PRD §4.1's cash walk: "+ Cash tenders - sales in the session", "- Cash
  refunded - voids and returns in the session").

The distinction is what makes a void net to zero in the drawer: the tender went in and the refund
came out. Counting the refund without its tender — or the tender without its refund — would make
the drawer look short by the value of every void in the batch.

**Costs** are a third question, answered by the same rule: `session_cogs` is the exact
`qty x unit_cost` of the session's sale lines less the same over its reversal lines, rounded once
per **category** at the money boundary — the category is the rounding boundary since ADR 0037
(decision K13), and `session_cogs` is the sum of those rounded figures so the printed category
rows add up to the printed total. `unit_cost` is what the sale captured, so the cost a void or a
return gives back is the cost the sale took — never a re-read of inventory's layers (decision
K6).

**The close record's block** is `session_breakdown`: the session's activity counts, the sales
tax included in its tax-inclusive takings, the discounts it extended and its per-category totals,
net of voids and returns (ADR 0037, close spec §4 step 5). It answers one `SessionBreakdown`
DTO so the register freezes the figures and never reads a sale again (decision K3); the category
labels come through `inventory.services.category_names`, a declared edge (README §2.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Max, Sum, Value
from django.db.models.functions import Coalesce

from eixnpos.apps.app_settings.services import shop_tz
from eixnpos.apps.inventory.services import category_names
from eixnpos.core.money import quantize_money, quantize_quantity, round_half_up

from .errors import session_reference
from .models import (
    RefundLine,
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleLine,
    SaleState,
    TenderLine,
    TenderMethod,
    TradingSession,
)

#: Zero at the money boundary, so a sum over no rows is still a 2dp `Decimal`.
ZERO = Decimal("0.00")

#: Zero at the quantity boundary, so a sum over no rows is still a 3dp `Decimal`.
NO_QUANTITY = Decimal("0.000")

#: The output field every money `SUM` is coerced to.
MONEY = DecimalField(max_digits=12, decimal_places=2)

#: The output field every quantity `SUM` is coerced to (README §3).
QUANTITY = DecimalField(max_digits=10, decimal_places=3)


@dataclass(frozen=True, slots=True)
class MethodTakings:
    """One method's row in "takings by method": what came in, what went back, how many tenders.

    `tendered` is the non-voided sales' tenders of the method (cash read net of its change),
    `refunded` the returns posted into the session that paid the method back, and `net` is what
    a sale of that method left in the session.
    """

    method: str
    tendered: Decimal
    refunded: Decimal
    count: int

    @property
    def net(self) -> Decimal:
        return quantize_money(self.tendered - self.refunded)


@dataclass(frozen=True, slots=True)
class SessionTotals:
    """A session's counts and money, as one row — the close summary and the dashboard card.

    `gross` counts every sale written in the session (a later void does not erase the fact that
    it was rung up); `void_total` and `return_total` are the reversal documents posted into it.
    `revenue` is therefore `gross - void_total - return_total`, and the `takings` methods sum to
    exactly that figure.
    """

    session_id: int
    reference: str
    sales_count: int
    void_count: int
    return_count: int
    gross: Decimal
    void_total: Decimal
    return_total: Decimal
    takings: dict[str, MethodTakings]

    @property
    def revenue(self) -> Decimal:
        return quantize_money(self.gross - self.void_total - self.return_total)

    @property
    def on_account_count(self) -> int:
        """How many on-account tenders the session wrote; the dashboard card shows it."""
        return self.takings[TenderMethod.ON_ACCOUNT].count

    def net(self, method: str) -> Decimal:
        """One method's net takings; a method the session never used is zero, not a KeyError."""
        row = self.takings.get(method)
        return row.net if row is not None else ZERO


#: The label an unlabelled line is filed under: the product carries no category (ADR 0037 §4).
UNCATEGORISED = "Uncategorised"


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    """One row of the close report's category summary (ADR 0037 §4, close spec §5.1).

    `units` is what the category left the shop with, 3dp; `net_sales` is tax-exclusive money after
    discount, exact at 2dp; `cogs` is the category's exact `qty x unit_cost` sum quantized **once**
    at 2dp — the category is the rounding boundary (decision K13), so page 2's rows add up to
    page 1's total. `gross_profit` is derived, never stored here.
    """

    name: str
    units: Decimal
    net_sales: Decimal
    cogs: Decimal

    @property
    def gross_profit(self) -> Decimal:
        """`net_sales - cogs`, 2dp — what the category earned after tax and cost (K16)."""
        return quantize_money(self.net_sales - self.cogs)


@dataclass(frozen=True, slots=True)
class SessionBreakdown:
    """A session's activity, sales tax, discounts and category totals (ADR 0037, close §4 step 5).

    One DTO per session, so the close register freezes every figure onto its immutable record and
    the report never reads a sale again (decision K3):

    - `sales_count`/`void_count`/`return_count` are the session's activity counts, the same three
      `session_totals` reports — a sale voided later was still rung up;
    - `tax_included` is the tax the tax-inclusive takings carry, 2dp: the tax on the session's
      sale lines less the tax on its reversal lines' returned values, so a void nets to zero;
    - `discount_total` is the discounts extended, summed over the **non-voided** sales only (a
      voided sale's discount was given back with the sale);
    - `categories` are the per-category rows, net of voids and returns, sorted by `net_sales`
      descending then name.
    """

    sales_count: int
    void_count: int
    return_count: int
    tax_included: Decimal
    discount_total: Decimal
    categories: tuple[CategoryTotal, ...]


@dataclass(frozen=True, slots=True)
class TopProduct:
    """One row of the dashboard's top-5: the till's own label, net quantity and net revenue.

    `sku` and `name` are the sale line's snapshots (§1), not a join to the catalogue: the
    receipt must not be renamed by a later edit, and this module may not read another app's
    models. `qty` is 3dp and net of every reversal inside the period; `revenue` is the line money
    those net units left behind, 2dp.
    """

    sku: str
    name: str
    qty: Decimal
    revenue: Decimal


@dataclass(frozen=True, slots=True)
class DailyRevenue:
    """One bucket of the dashboard's series: its shop-local day, revenue and sale count (§4)."""

    day: date
    revenue: Decimal
    sales: int


@dataclass(frozen=True, slots=True)
class LedgerFigures:
    """The ledger's size and its last sale number — the two figures a restore verifies (§5).

    `last_sale_number` is `None` while the ledger holds no sale, so a caller cannot read a zero as
    "sale number 0"; the comparison's own rule is the caller's.
    """

    sale_count: int
    last_sale_number: int | None


def session_totals(session: Any) -> SessionTotals:
    """Everything the close summary and the dashboard need about one session, net of reversals.

    Reads only this app's tables — `Sale`, `TenderLine`, `RefundLine`, `Reversal` — and returns a
    DTO, so a caller never joins them (README §2.1 rule 2). `session` is a `TradingSession` or an
    id; an id is fetched once, so a caller that only has the number is not forced to import this
    app's model.
    """
    entity = _session_row(session)
    pk = entity.pk

    sales = Sale.objects.filter(session_id=pk)
    reversals = Reversal.objects.filter(session_id=pk)

    gross = _money(_total(sales, "total"))
    void_total = _money(_total(reversals.filter(kind=ReversalKind.VOID), "refund_total"))
    return_total = _money(_total(reversals.filter(kind=ReversalKind.RETURN), "refund_total"))

    # Taking tenders: a voided sale is not a taking, so it is excluded here and its refund line
    # is excluded below — the two cancel and the method row reads what actually stayed.
    taken = _tender_totals(pk, completed_only=True)
    returned = _refund_totals(pk, kind=ReversalKind.RETURN)

    takings = {
        method: MethodTakings(
            method=method,
            tendered=taken.get(method, (ZERO, 0))[0],
            refunded=returned.get(method, ZERO),
            count=taken.get(method, (ZERO, 0))[1],
        )
        for method in TenderMethod.values
    }

    return SessionTotals(
        session_id=pk,
        reference=session_reference(entity),
        sales_count=sales.count(),
        void_count=sales.filter(state=SaleState.VOIDED).count(),
        return_count=reversals.filter(kind=ReversalKind.RETURN).count(),
        gross=gross,
        void_total=void_total,
        return_total=return_total,
        takings=takings,
    )


def cash_flow_in_session(session: Any) -> dict[str, Decimal]:
    """The drawer's cash movement in one session: `{"tendered": D, "refunded": D}` (spec §2).

    `tendered` is every cash tender written in the session, net of the change handed back — the
    money that stayed in the drawer, including a sale later voided, because it was in the drawer
    until the void paid it out. `refunded` is every cash refund from a void or a return posted
    into the session, which is the other half of that same movement. A void therefore nets to
    zero, and expected cash is `float + tendered - refunded + payments received` (PRD §4.1).
    """
    entity = _session_row(session)
    pk = entity.pk
    tendered = _tender_totals(pk, completed_only=False).get(TenderMethod.CASH, (ZERO, 0))[0]
    refunded = _refund_totals(pk, kind=None).get(TenderMethod.CASH, ZERO)
    return {"tendered": tendered, "refunded": refunded}


def session_breakdown(session: Any) -> SessionBreakdown:
    """A session's activity, sales tax, discounts and category totals (close spec §4 step 5).

    The whole arithmetic is over the immutable rows, so the answer is exact and regenerable:

    - each sale line's tax is `round_half_up(line_total x rate / (100 + rate))` at the rate the
      line stored, and `tax_included` subtracts the same figure over each reversal line's
      **returned value** — a void repeats its line's whole quantity and the two cancel;
    - a reversal line carries no money (decision S13): its returned value is the difference of its
      sale line's pro-rata values at the cumulative quantity before and after it (decision S9),
      read from the sale line's reversal lines **ordered by reversal id** — including reversals
      posted into earlier sessions, so an instalment telescopes against the whole history;
    - a line's category is the category its product carries today, through
      `inventory.services.category_names` (README §2.1); a product with none is `Uncategorised`;
    - per category, `units` and `net_sales` are exact at their boundaries and `cogs` is the exact
      `qty x unit_cost` sum quantized half-up **once** (decision K13), so the rows add up to
      `session_cogs` and their `net_sales` to `revenue - tax_included`.

    Every category any sale or reversal line touched gets a row, even when a void nets it to
    zero: the lines were filed there and the row says so. A session with no lines at all answers
    no rows, and `close` freezes `[]`.
    """
    entity = _session_row(session)
    pk = entity.pk
    sales = Sale.objects.filter(session_id=pk)
    reversals = Reversal.objects.filter(session_id=pk)

    sold_lines = list(
        SaleLine.objects.filter(sale__session_id=pk).values(
            "id", "product_id", "qty", "line_total", "tax_rate_applied", "unit_cost"
        )
    )
    taken_lines = list(
        ReversalLine.objects.filter(reversal__session_id=pk).values(
            "id", "sale_line_id", "qty", "unit_cost"
        )
    )

    # A return takes back a line an earlier session sold, so the sale lines behind this session's
    # reversal lines are looked up too — the session's own lines are already in hand.
    lines_by_id = {row["id"]: row for row in sold_lines}
    missing = {row["sale_line_id"] for row in taken_lines} - lines_by_id.keys()
    if missing:
        for row in SaleLine.objects.filter(pk__in=missing).values(
            "id", "product_id", "qty", "line_total", "tax_rate_applied"
        ):
            lines_by_id[row["id"]] = row

    returned_values = _returned_values(lines_by_id, taken_lines)

    labels = category_names({row["product_id"] for row in lines_by_id.values()})
    units: dict[str, Decimal] = {}
    net_sales: dict[str, Decimal] = {}
    costs: dict[str, Decimal] = {}
    tax_included = ZERO

    for line in sold_lines:
        tax = _tax_in_line(line["line_total"], line["tax_rate_applied"])
        tax_included += tax
        name = labels.get(line["product_id"], UNCATEGORISED)
        units[name] = units.get(name, NO_QUANTITY) + line["qty"]
        net_sales[name] = net_sales.get(name, ZERO) + line["line_total"] - tax
        costs[name] = costs.get(name, ZERO) + line["qty"] * line["unit_cost"]

    for row in taken_lines:
        value = returned_values[row["id"]]
        line = lines_by_id[row["sale_line_id"]]
        tax = _tax_in_line(value, line["tax_rate_applied"])
        tax_included -= tax
        name = labels.get(line["product_id"], UNCATEGORISED)
        units[name] = units.get(name, NO_QUANTITY) - row["qty"]
        net_sales[name] = net_sales.get(name, ZERO) - value + tax
        costs[name] = costs.get(name, ZERO) - row["qty"] * row["unit_cost"]

    categories = tuple(
        sorted(
            (
                CategoryTotal(
                    name=name,
                    units=quantize_quantity(units[name]),
                    net_sales=quantize_money(net_sales[name]),
                    cogs=quantize_money(costs[name]),
                )
                for name in units
            ),
            key=lambda row: (-row.net_sales, row.name),
        )
    )

    return SessionBreakdown(
        sales_count=sales.count(),
        void_count=sales.filter(state=SaleState.VOIDED).count(),
        return_count=reversals.filter(kind=ReversalKind.RETURN).count(),
        tax_included=quantize_money(tax_included),
        discount_total=_money(_total(sales.exclude(state=SaleState.VOIDED), "discount_total")),
        categories=categories,
    )


def session_cogs(session: Any) -> Decimal:
    """The session's cost of goods sold — what the goods it sold had cost (close spec §4 step 5).

    The sum of the **rounded** per-category `cogs` figures `session_breakdown` answers, so the
    record's total equals the printed category rows to the cent (decision K13). Each category's
    figure is its exact `qty x unit_cost` over the sale lines less the same over its reversal
    lines — a void gives its sale back at exactly its cost, a return takes back its own quantity —
    quantized once, half-up, at 2dp; rounding per line would drift by up to half a cent a line.

    `unit_cost` is the cost the sale froze onto the line, never a re-read of inventory's layers:
    what a reversal restores is what the sale consumed, and the layer ledger stays inventory's to
    explain (decision K6). Reads only this app's tables (and the category labels through the
    declared edge) and answers money, so `close` can freeze the figure into its immutable record
    (README §2.1).
    """
    breakdown = session_breakdown(session)
    return quantize_money(sum((row.cogs for row in breakdown.categories), ZERO))


def ledger_figures() -> LedgerFigures:
    """The whole ledger in two numbers: how many sales it holds and its last sale number (§5).

    The restore verifies a loaded dump with exactly these two figures (close spec §6, ADR 0033
    clause 6). They are read here for two reasons: they are this app's data (README §2.1 rule 2 —
    close never queries a sales table), and the read is the app's *own*, on a connection it has
    just reopened, so agreement with what the load reported is what proves the reconnect.

    `last_sale_number` is `None` on an empty ledger — there is no sale to name — which the caller
    states as `0` when it compares with the client's `COALESCE(MAX(number), 0)`.
    """
    totals = Sale.objects.aggregate(count=Count("pk"), last=Max("number"))
    return LedgerFigures(sale_count=totals["count"] or 0, last_sale_number=totals["last"])


def top_products(from_utc: datetime, to_utc: datetime, limit: int = 5) -> tuple[TopProduct, ...]:
    """The dashboard's top products over `[from_utc, to_utc)`, net of voids and returns (§3).

    Two grouped reads — the sale lines sold, then the reversal lines that came back — merged
    here rather than a correlated subquery (dashboard D3). Both read only this app's tables and
    both filter on the caller's bounds (`Sale.completed_at`, `Reversal.at`); neither buckets by
    date, so a local day built by the caller is respected at 23:40 as well as at noon.

    A reversal is subtracted in the period it was **posted** in, the same column the ledger
    filters a return by: that is when the money moved. A void therefore cancels its sale's line
    within the period it was rung in, and a return of an older sale reduces the period it came
    back in. A product with no net quantity — or a negative one, when a return outnumbers the
    period's sales — sold nothing net and is dropped (PRD §3).

    Ranking is the PRD's: quantity descending, ties by revenue descending, then name.
    """
    if limit < 1:
        return ()

    sold = _sold_by_product(from_utc, to_utc)
    returned = _returned_by_product(from_utc, to_utc)

    merged: dict[int, list[Any]] = {
        product_id: [row["sku"], row["name"], row["qty"], row["revenue"]]
        for product_id, row in sold.items()
    }
    for product_id, row in returned.items():
        entry = merged.get(product_id)
        if entry is not None:
            # A product only ever returned in the period has no sale line here to describe it,
            # and its net quantity cannot be positive, so it is already dropped.
            entry[2] -= row["qty"]
            entry[3] -= row["revenue"]

    ranked = [
        TopProduct(sku=sku, name=name, qty=qty, revenue=quantize_money(revenue))
        for sku, name, qty, revenue in merged.values()
        if qty > 0
    ]
    ranked.sort(key=lambda row: (-row.qty, -row.revenue, row.name))
    return tuple(ranked[:limit])


def daily_revenue(from_utc: datetime, to_utc: datetime) -> tuple[DailyRevenue, ...]:
    """The dashboard's series for one bucket, `[from_utc, to_utc)` (§4).

    The caller owns what a day is: it builds each local day with `shop_tz` and `shop_day_bounds`
    and passes that bucket's half-open UTC bounds in. This read only filters by them, so a 23:40
    local sale lands in the bucket that contains its instant — never in the bucket the UTC date
    would name. No date arithmetic happens here.

    `revenue` applies the session definition's arithmetic to the window: every sale rung up in
    it, less every reversal posted in it, void or return — the same `gross - void - return` the
    close summary uses, so a void does not both vanish and refund. `sales` counts the sale rows
    in the bucket, as `SessionTotals.sales_count` does: a later void does not erase the fact that
    the sale was rung up.

    A day with neither a sale nor a reversal returns nothing at all — the caller's zero-fill is
    the one place a quiet day gets its zero, so this read never invents a point.
    """
    sales = Sale.objects.filter(completed_at__gte=from_utc, completed_at__lt=to_utc).aggregate(
        count=Count("id"),
        total=Coalesce(Sum("total"), Value(ZERO), output_field=MONEY),
    )
    refunded = _money(
        Reversal.objects.filter(at__gte=from_utc, at__lt=to_utc).aggregate(
            total=Coalesce(Sum("refund_total"), Value(ZERO), output_field=MONEY)
        )["total"]
    )
    revenue = quantize_money(_money(sales["total"]) - refunded)
    if sales["count"] == 0 and revenue == ZERO:
        return ()
    return (
        DailyRevenue(
            day=_bucket_day(from_utc),
            revenue=revenue,
            sales=sales["count"],
        ),
    )


def _sold_by_product(from_utc: datetime, to_utc: datetime) -> dict[int, dict[str, Any]]:
    """Sale-line quantity and money per product for sales completed in the bucket.

    The label is the line's own snapshot (§1). `Max` is the deterministic one-per-product choice:
    a product renamed inside the period must still be one row in the ranking, and the report's
    label is display-only — the catalogue remains the source of a current name.
    """
    rows = (
        SaleLine.objects.filter(sale__completed_at__gte=from_utc, sale__completed_at__lt=to_utc)
        .values("product_id")
        .annotate(
            sku=Max("sku_snapshot"),
            name=Max("name_snapshot"),
            qty=Coalesce(Sum("qty"), Value(NO_QUANTITY), output_field=QUANTITY),
            revenue=Coalesce(Sum("line_total"), Value(ZERO), output_field=MONEY),
        )
        .order_by()
    )
    return {
        int(row["product_id"]): {
            "sku": row["sku"],
            "name": row["name"],
            "qty": row["qty"],
            "revenue": _money(row["revenue"]),
        }
        for row in rows
    }


def _returned_by_product(from_utc: datetime, to_utc: datetime) -> dict[int, dict[str, Any]]:
    """Reversed quantity and money per product for reversals posted in the bucket.

    A reversal line carries no money of its own (§1): it carries the quantity and the sale line
    it takes back, so its value is that quantity's share of the line's `line_total`. A void
    repeats the full quantity and therefore resolves to exactly the line's money; a partial
    return resolves pro rata, which is what a returned unit is worth before the document's own
    telescoping rounding (sales §5).
    """
    value = ExpressionWrapper(
        F("qty") * F("sale_line__line_total") / F("sale_line__qty"),
        output_field=DecimalField(max_digits=24, decimal_places=9),
    )
    rows = (
        ReversalLine.objects.filter(reversal__at__gte=from_utc, reversal__at__lt=to_utc)
        .values("sale_line__product_id")
        .annotate(
            net_qty=Coalesce(Sum("qty"), Value(NO_QUANTITY), output_field=QUANTITY),
            revenue=Coalesce(Sum(value), Value(ZERO), output_field=MONEY),
        )
        .order_by()
    )
    return {
        int(row["sale_line__product_id"]): {
            "qty": row["net_qty"],
            "revenue": _money(row["revenue"]),
        }
        for row in rows
    }


def _bucket_day(bucket_start: datetime) -> date:
    """The shop-local date a caller's bucket starts on: a label, not a boundary (§4).

    The caller built the bucket from `shop_day_bounds`, so its start is local midnight; reading
    that instant back through the same configured timezone names the day without this module
    deciding where any day begins or ends.
    """
    return bucket_start.astimezone(shop_tz()).date()


def _returned_values(
    lines_by_id: dict[int, dict[str, Any]], taken_lines: list[dict[str, Any]]
) -> dict[int, Decimal]:
    """`{reversal_line_id: returned value}`, the S9 telescoping rule over the whole history.

    Each reversal line carries no money (decision S13), so its value is recomputed from the sale
    line it takes back: the difference of `round_half_up(line_total x q / sold)` at the cumulative
    quantity **before** and **after** it, half-up at 2dp (decision S9). The cumulative quantity is
    read from the sale line's reversal lines ordered by reversal id — every document, whichever
    session posted it — so the third instalment of a 10.00 line refunds what the first two left,
    and a fully returned line totals exactly its `line_total` across the documents.

    Only this session's reversal lines are answered, but the walk runs over the history of the
    sale lines they touch, because a return posted today prices against what came back before.
    """
    sale_line_ids = {row["sale_line_id"] for row in taken_lines}
    if not sale_line_ids:
        return {}

    wanted = {row["id"] for row in taken_lines}
    cumulative: dict[int, Decimal] = {}
    values: dict[int, Decimal] = {}
    for row in (
        ReversalLine.objects.filter(sale_line_id__in=sale_line_ids)
        .order_by("reversal_id", "id")
        .values("id", "sale_line_id", "qty")
    ):
        line = lines_by_id[row["sale_line_id"]]
        before = cumulative.get(row["sale_line_id"], NO_QUANTITY)
        after = before + row["qty"]
        cumulative[row["sale_line_id"]] = after
        if row["id"] in wanted:
            values[row["id"]] = _pro_rata_part(line, after) - _pro_rata_part(line, before)
    return values


def _pro_rata_part(line: dict[str, Any], qty: Decimal) -> Decimal:
    """The line's value up to `qty` of its quantity, 2dp half-up — the S9 valuation (§5)."""
    return round_half_up(line["line_total"] * qty / line["qty"])


def _tax_in_line(amount: Decimal, rate: Decimal) -> Decimal:
    """The tax a tax-inclusive amount carries at `rate`, 2dp half-up (spec §3, §1).

    `round_half_up(amount x rate / (100 + rate))` is the sale's own per-line extraction, so
    recomputing it on a reversal line's returned value gives back exactly the tax the sale took.
    A zero rate carries no tax, which is also what keeps the division away from a zero-rate line.
    """
    if not rate:
        return ZERO
    return round_half_up(amount * rate / (Decimal(100) + rate))


def _session_row(session: Any) -> TradingSession:
    """The session a caller named by row or by id; a missing id is a programming error."""
    if isinstance(session, TradingSession):
        return session
    row = TradingSession.objects.filter(pk=session).first()
    if row is None:
        raise ValueError(f"no trading session {session!r}")
    return row


def _net_amount() -> Any:
    """A tender's money net of the change handed back; non-cash rows have no change (null)."""
    return F("amount") - Coalesce(F("change_due"), Value(ZERO), output_field=MONEY)


def _tender_totals(session_pk: int, *, completed_only: bool) -> dict[str, tuple[Decimal, int]]:
    """`{method: (money, tender count)}` for the session, optionally excluding voided sales."""
    queryset = TenderLine.objects.filter(sale__session_id=session_pk)
    if completed_only:
        queryset = queryset.filter(sale__state=SaleState.COMPLETED)
    rows = (
        queryset.values("method")
        .annotate(total=Coalesce(Sum(_net_amount()), Value(ZERO), output_field=MONEY))
        .annotate(count=Count("id"))
        .order_by()
    )
    return {row["method"]: (_money(row["total"]), row["count"]) for row in rows}


def _refund_totals(session_pk: int, *, kind: str | None) -> dict[str, Decimal]:
    """`{method: money}` refunded by the reversals posted into the session, optionally one kind."""
    queryset = RefundLine.objects.filter(reversal__session_id=session_pk)
    if kind is not None:
        queryset = queryset.filter(reversal__kind=kind)
    rows = (
        queryset.values("method")
        .annotate(total=Coalesce(Sum("amount"), Value(ZERO), output_field=MONEY))
        .order_by()
    )
    return {row["method"]: _money(row["total"]) for row in rows}


def _total(queryset: Any, column: str) -> Any:
    """The 2dp `SUM` of one money column over a queryset; no rows is zero, never `None`."""
    return queryset.aggregate(total=Coalesce(Sum(column), Value(ZERO), output_field=MONEY))["total"]


def _money(value: Any) -> Decimal:
    """A `SUM` result at the 2dp money boundary; `None` (no rows) is zero."""
    return quantize_money(value or ZERO)
