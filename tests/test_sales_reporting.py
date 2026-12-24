"""The dashboard's calendar reads: `top_products` and `daily_revenue` (dashboard §3-§4).

The spec puts both aggregates in `sales.services.reporting` because "what is revenue" and "what
was sold" are Sales' questions, and because the dashboard may not join these tables (README
§2.1 rule 2). The rows here are written straight onto the models so each test can place a sale
or a reversal on an exact instant: the thing under test is the arithmetic and the bounds, not
completion's cart validation, and a `completed_at` cannot be edited after insert anyway.

Four claims the file proves:

- a void and a returned line reduce both the money and the quantity the top-5 reports, with the
  product that nets to nothing dropped from the ranking;
- the ranking is the PRD's — quantity, then revenue, then name — and `limit` truncates it;
- a sale one second after a bucket's end is in the next bucket, never in the previous one, and a
  bucket with neither a sale nor a reversal returns no point at all;
- the session reads this module already owned (`session_totals`, `cash_flow_in_session`) still
  answer exactly what the close register and the dashboard session card depend on.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.app_settings.services import shop_day_bounds
from eixnpos.apps.inventory.models import Category, Product
from eixnpos.apps.sales import reporting
from eixnpos.apps.sales.models import (
    RefundLine,
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleLine,
    SaleState,
    SessionState,
    TenderLine,
    TenderMethod,
    TradingSession,
)

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)

ZERO = Decimal("0.00")


# ------------------------------------------------------------------------------------ fixtures


def make_user(role: str = "CASHIER") -> User:
    """An account the sales can name; the PIN fingerprint must be unique per row."""
    n = next(_seq)
    return User.objects.create(
        username=f"reporter{n}",
        display_name=f"REPORTER {n}",
        role=role,
        pin_hash=f"hash-{n}",
        pin_fingerprint=f"fingerprint-{n}",
    )


def open_session() -> TradingSession:
    """An open batch to hold the test's sales.

    Reporting never asks a session's state; an open one is used so a void can move its sale to
    `VOIDED` through the model's own guard, exactly as `void_sale` does. One per test, because
    the database allows only one row with `open_guard = 1`.
    """
    n = next(_seq)
    return TradingSession.objects.create(
        number=n,
        state=SessionState.OPEN,
        opened_by=make_user(),
        opened_at=datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
        opening_float=Decimal("100.00"),
    )


def make_product(name: str, *, category: Category | None = None) -> Product:
    """A stocked catalogue product; only the line's snapshots matter to the aggregates."""
    n = next(_seq)
    tax_category = TaxCategory.objects.create(name=f"REPORT {n}")
    return Product.objects.create(
        sku=f"rep-{n:04d}",
        name=name,
        kind=Product.Kind.STOCKED,
        tax_category=tax_category,
        category=category,
        cost_price=Decimal("4.00"),
        retail_price=Decimal("10.00"),
    )


def sell(
    product: Product,
    qty: str,
    at: datetime,
    *,
    session: TradingSession,
    price: str = "10.00",
    cashier: User | None = None,
    unit_cost: str = "4.00",
) -> Sale:
    """One completed sale with one line at the instant the reporting window is about.

    `unit_cost` is what the sale froze onto the line — the FIFO cost the sale captured — so a
    test can give a session a known cost of goods sold.
    """
    quantity = Decimal(qty)
    unit_price = Decimal(price)
    line_total = quantity * unit_price
    sale = Sale.objects.create(
        number=next(_seq),
        session=session,
        cashier=cashier or make_user(),
        state=SaleState.COMPLETED,
        subtotal=line_total,
        discount_total=ZERO,
        tax_total=ZERO,
        total=line_total,
        completed_at=at,
    )
    SaleLine.objects.create(
        sale=sale,
        product=product,
        sku_snapshot=product.sku,
        name_snapshot=product.name,
        qty=quantity,
        unit_price=unit_price,
        discount_amount=ZERO,
        line_total=line_total,
        tax_category_id=product.tax_category_id,
        tax_rate_applied=Decimal("0.00"),
        unit_cost=Decimal(unit_cost),
    )
    return sale


def void(sale: Sale, at: datetime) -> Reversal:
    """A void document reversing the whole sale, one reversal line per sale line (§4)."""
    actor = make_user()
    reversal = Reversal.objects.create(
        kind=ReversalKind.VOID,
        number=None,
        original_sale=sale,
        session=sale.session,
        reason="Rung the wrong product.",
        actor=actor,
        refund_total=sale.total,
        at=at,
    )
    for line in sale.lines.all():
        ReversalLine.objects.create(
            reversal=reversal,
            sale_line=line,
            qty=line.qty,
            unit_cost=line.unit_cost,
            restock=True,
        )
    # The void service moves the sale to VOIDED; the reporting read must see the same state.
    sale.state = SaleState.VOIDED
    sale.save()
    return reversal


def returned(sale: Sale, qty: str, at: datetime, *, refund: str) -> Reversal:
    """A return document taking `qty` back off the sale's only line (§5)."""
    actor = make_user("MANAGER")
    reversal = Reversal.objects.create(
        kind=ReversalKind.RETURN,
        number=next(_seq),
        original_sale=sale,
        session=sale.session,
        reason="Customer changed their mind.",
        actor=actor,
        approver=actor,
        refund_total=Decimal(refund),
        at=at,
    )
    line = sale.lines.get()
    ReversalLine.objects.create(
        reversal=reversal,
        sale_line=line,
        qty=Decimal(qty),
        unit_cost=line.unit_cost,
        restock=True,
    )
    return reversal


def cash_tender(sale: Sale, amount: str) -> TenderLine:
    """The cash that settled a sale, so the drawer reads can be exercised unchanged."""
    return TenderLine.objects.create(
        sale=sale,
        method=TenderMethod.CASH,
        amount=Decimal(amount),
        at=sale.completed_at,
        cashier=sale.cashier,
    )


# ------------------------------------------------------------------------------- top products


def test_a_void_and_a_return_reduce_the_top_product_quantity_and_revenue():
    """dashboard §3, §7 Netting: net quantity and money both fall by what came back."""
    session = open_session()
    oil = make_product("RETURNED OIL")
    soap = make_product("VOIDED SOAP")
    rice = make_product("CLEAN RICE")
    start, end = shop_day_bounds(date(2026, 12, 5))

    oil_sale = sell(oil, "5.000", start + timedelta(hours=9), session=session)
    soap_sale = sell(soap, "2.000", start + timedelta(hours=10), session=session)
    sell(rice, "3.000", start + timedelta(hours=11), session=session)
    returned(oil_sale, "1.000", start + timedelta(hours=12), refund="10.00")
    void(soap_sale, start + timedelta(hours=12, minutes=30))

    before_reversals = reporting.top_products(start, start + timedelta(hours=11, minutes=30))
    assert [(row.name, row.qty, row.revenue) for row in before_reversals] == [
        ("RETURNED OIL", Decimal("5.000"), Decimal("50.00")),
        ("CLEAN RICE", Decimal("3.000"), Decimal("30.00")),
        ("VOIDED SOAP", Decimal("2.000"), Decimal("20.00")),
    ]

    net = reporting.top_products(start, end)
    assert [(row.name, row.qty, row.revenue) for row in net] == [
        ("RETURNED OIL", Decimal("4.000"), Decimal("40.00")),
        ("CLEAN RICE", Decimal("3.000"), Decimal("30.00")),
    ]
    assert [row.sku for row in net] == [oil.sku, rice.sku]


def test_a_product_returned_in_full_disappears_from_the_ranking():
    """dashboard §3: rows whose net quantity is zero or less are dropped, not shown at zero."""
    session = open_session()
    product = make_product("FULLY RETURNED")
    other = make_product("STILL SOLD")
    start, end = shop_day_bounds(date(2026, 12, 5))

    sale = sell(product, "2.000", start + timedelta(hours=9), session=session)
    sell(other, "1.000", start + timedelta(hours=10), session=session)
    returned(sale, "2.000", start + timedelta(hours=11), refund="20.00")

    rows = reporting.top_products(start, end)

    assert [row.name for row in rows] == ["STILL SOLD"]


def test_top_products_reads_only_the_callers_window():
    """dashboard §3, §4: a sale before `from_utc` is not in the period's ranking."""
    session = open_session()
    before = make_product("YESTERDAY")
    inside = make_product("TODAY")
    start, end = shop_day_bounds(date(2026, 12, 5))

    sell(before, "4.000", start - timedelta(minutes=1), session=session)
    sell(inside, "1.000", start + timedelta(hours=9), session=session)

    assert [row.name for row in reporting.top_products(start, end)] == ["TODAY"]


def test_top_products_ranks_by_quantity_then_revenue_then_name_and_honours_the_limit():
    """dashboard §3: quantity descending; ties by revenue descending, then by name."""
    session = open_session()
    start, end = shop_day_bounds(date(2026, 12, 5))
    products = {
        "THREE": make_product("THREE"),
        "RICH TIE": make_product("RICH TIE"),
        "POOR TIE": make_product("POOR TIE"),
        "BIG PRICE": make_product("BIG PRICE"),
        "SMALL PRICE": make_product("SMALL PRICE"),
    }
    sell(products["THREE"], "3.000", start + timedelta(hours=9), session=session)
    # The two-unit tie: RICH TIE at 20.00 a unit beats POOR TIE at 10.00.
    sell(products["RICH TIE"], "2.000", start + timedelta(hours=10), session=session, price="20.00")
    sell(products["POOR TIE"], "2.000", start + timedelta(hours=11), session=session)
    # The one-unit tie is broken by name: BIG PRICE sorts before SMALL PRICE.
    sell(
        products["BIG PRICE"], "1.000", start + timedelta(hours=12), session=session, price="50.00"
    )
    sell(products["SMALL PRICE"], "1.000", start + timedelta(hours=13), session=session)

    rows = reporting.top_products(start, end)

    assert [row.name for row in rows] == [
        "THREE",
        "RICH TIE",
        "POOR TIE",
        "BIG PRICE",
        "SMALL PRICE",
    ]
    assert [row.name for row in reporting.top_products(start, end, limit=2)] == [
        "THREE",
        "RICH TIE",
    ]
    assert reporting.top_products(start, end, limit=0) == ()


# ------------------------------------------------------------------------------- daily revenue


def test_a_sale_after_the_bucket_boundary_is_in_the_next_bucket():
    """dashboard §4, §7 Bucketing: a sale just after the end does not leak into the day."""
    session = open_session()
    product = make_product("BOUNDARY")
    first, second = date(2026, 12, 5), date(2026, 12, 6)
    day_one = shop_day_bounds(first)
    day_two = shop_day_bounds(second)
    assert day_one[1] == day_two[0]

    sell(product, "1.000", day_one[1] - timedelta(seconds=1), session=session)
    sell(product, "1.000", day_one[1] + timedelta(seconds=1), session=session)

    assert reporting.daily_revenue(*day_one) == (
        reporting.DailyRevenue(day=first, revenue=Decimal("10.00"), sales=1),
    )
    assert reporting.daily_revenue(*day_two) == (
        reporting.DailyRevenue(day=second, revenue=Decimal("10.00"), sales=1),
    )


def test_daily_revenue_nets_the_reversals_posted_in_the_bucket():
    """dashboard §4, §7 Netting: a void and a return reduce the day's revenue, not its count."""
    session = open_session()
    kept = make_product("KEPT")
    voided = make_product("VOIDED")
    start, end = shop_day_bounds(date(2026, 12, 5))

    kept_sale = sell(kept, "3.000", start + timedelta(hours=9), session=session)
    voided_sale = sell(voided, "1.000", start + timedelta(hours=10), session=session)
    void(voided_sale, start + timedelta(hours=11))
    returned(kept_sale, "1.000", start + timedelta(hours=12), refund="10.00")

    assert reporting.daily_revenue(start, end) == (
        reporting.DailyRevenue(day=date(2026, 12, 5), revenue=Decimal("20.00"), sales=2),
    )


def test_a_return_posted_into_an_empty_day_reports_its_money_and_no_sale():
    """dashboard §4: the reversal is counted where it was posted — that is when the money moved."""
    session = open_session()
    product = make_product("LAST WEEK")
    sold_on, reported_on = date(2026, 12, 5), date(2026, 12, 6)
    sale = sell(product, "1.000", shop_day_bounds(sold_on)[0] + timedelta(hours=9), session=session)
    returned(sale, "1.000", shop_day_bounds(reported_on)[0] + timedelta(hours=9), refund="10.00")

    assert reporting.daily_revenue(*shop_day_bounds(reported_on)) == (
        reporting.DailyRevenue(day=reported_on, revenue=Decimal("-10.00"), sales=0),
    )


def test_a_bucket_with_neither_a_sale_nor_a_reversal_returns_no_point():
    """dashboard §4: zero-fill belongs to the caller; this read never invents a quiet day."""
    assert reporting.daily_revenue(*shop_day_bounds(date(2026, 12, 5))) == ()


# ------------------------------------------------------------------- the session reads, locked


def test_session_totals_and_cash_flow_in_session_keep_their_answers():
    """dashboard §2, close §2: the reads this module already owned are untouched by the new ones."""
    session = open_session()
    product = make_product("SESSION")
    start, _ = shop_day_bounds(date(2026, 12, 5))

    kept = sell(product, "2.000", start + timedelta(hours=9), session=session)
    cash_tender(kept, "20.00")
    voided = sell(product, "1.000", start + timedelta(hours=10), session=session)
    cash_tender(voided, "10.00")
    reversal = void(voided, start + timedelta(hours=11))
    RefundLine.objects.create(
        reversal=reversal,
        method=TenderMethod.CASH,
        amount=Decimal("10.00"),
    )

    totals = reporting.session_totals(session)

    assert totals.session_id == session.pk
    assert totals.sales_count == 2
    assert totals.void_count == 1
    assert totals.return_count == 0
    assert (totals.gross, totals.void_total, totals.return_total) == (
        Decimal("30.00"),
        Decimal("10.00"),
        ZERO,
    )
    assert totals.revenue == Decimal("20.00")
    assert totals.net(TenderMethod.CASH) == Decimal("20.00")
    assert totals.on_account_count == 0
    assert reporting.cash_flow_in_session(session) == {
        "tendered": Decimal("30.00"),
        "refunded": Decimal("10.00"),
    }


# ------------------------------------------------------------ the session's cost of goods sold


def test_session_cogs_is_the_exact_sum_of_qty_times_the_captured_cost():
    """close §7 "COGS frozen": `sum(qty x unit_cost)` over the session's sale lines, 2dp."""
    session = open_session()
    product = make_product("COSTED")
    at = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

    sell(product, "2.000", at, session=session, unit_cost="3.50")  # 7.00
    sell(product, "1.000", at, session=session, unit_cost="2.25")  # 2.25

    assert reporting.session_cogs(session) == Decimal("9.25")
    # The read takes a session row or an id, like every other session read here.
    assert reporting.session_cogs(session.pk) == Decimal("9.25")


def test_a_void_nets_its_sale_to_nothing_and_a_return_gives_back_its_own_cost():
    """close §7 "COGS frozen": the reversal lines subtract, at the cost the sale captured."""
    session = open_session()
    product = make_product("REVERSED")
    at = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

    voided = sell(product, "3.000", at, session=session, unit_cost="4.00")  # 12.00, then -12.00
    void(voided, at)
    kept = sell(product, "2.000", at, session=session, unit_cost="5.00")  # 10.00

    assert reporting.session_cogs(session) == Decimal("10.00")

    returned(kept, "1.000", at, refund="10.00")  # one unit at 5.00 comes back

    assert reporting.session_cogs(session) == Decimal("5.00")


def test_a_session_that_sold_nothing_costs_nothing():
    """close §7 "COGS frozen": no sale line and no reversal line is `0.00`, never `None`."""
    session = open_session()

    assert reporting.session_cogs(session) == Decimal("0.00")


def test_each_category_is_the_rounding_boundary_and_the_rows_sum_to_the_total():
    """close §7 "COGS rounding", K13: two categories of exactly 0.005 round to 0.02 + 0.01 = 0.03.

    One whole-session rounding would quantize the exact 0.020 to 0.02 and leave the printed rows
    a cent short of the printed total; rounding per line would drift within a category. The
    category is the boundary: 0.015 becomes 0.02 there, 0.005 becomes 0.01 there, and the record's
    `cogs` is the sum of those figures.
    """
    session = open_session()
    drinks = Category.objects.create(name="ROUNDING DRINKS")
    snacks = Category.objects.create(name="ROUNDING SNACKS")
    at = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

    for _ in range(3):
        # Each line is exactly 0.005; rounding each to money first would sum to 0.03 in the row.
        sell(
            make_product("HALF CENT", category=drinks),
            "0.500",
            at,
            session=session,
            price="0.01",
            unit_cost="0.01",
        )
    sell(
        make_product("ONE HALF CENT", category=snacks),
        "0.500",
        at,
        session=session,
        price="0.01",
        unit_cost="0.01",
    )

    rows = {row.name: row.cogs for row in reporting.session_breakdown(session).categories}
    assert rows == {
        "ROUNDING DRINKS": Decimal("0.02"),
        "ROUNDING SNACKS": Decimal("0.01"),
    }
    assert reporting.session_cogs(session) == Decimal("0.03")
    assert sum(rows.values(), ZERO) == reporting.session_cogs(session)
