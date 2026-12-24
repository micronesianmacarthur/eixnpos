"""`session_breakdown` — the close record's activity, sales tax, discounts and category rows.

Sales §1 defines the read and §8's "Break down" row names what it must prove; close §7 proves the
frozen record on top of it, because the register only stores what this answers (ADR 0037 §2).
Everything here is written straight onto the models: the arithmetic and the ordering are the
subject, not completion's cart validation, and a written sale row is immutable anyway.

The five claims:

- the counts, the sales tax included and the discounts extended are the session's, with a void
  netting its sale's tax to zero and a return reducing the tax by the tax on its returned value;
- a returned quantity is priced by the S9 telescoping rule from the immutable rows **ordered by
  reversal id**, across sessions, so a line's documents add up to its `line_total`;
- the category rows net voids and returns, file an unlabelled product under `Uncategorised`, and
  sort by net sales descending then name;
- the rows tie to the session's revenue and to `session_cogs`, which is the sum of their rounded
  figures (close §8 K13);
- a category renamed after the sale changes the read's label — nothing here freezes a name; the
  close record does that.
"""

from datetime import UTC, datetime
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory.models import Category, Product
from eixnpos.apps.sales import reporting
from eixnpos.apps.sales.models import (
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleLine,
    SaleState,
    SessionState,
    TradingSession,
)
from eixnpos.core.money import round_half_up

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)

ZERO = Decimal("0.00")

AT = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


# ------------------------------------------------------------------------------------ fixtures


def make_user(role: str = "CASHIER") -> User:
    """An account the rows can name; the PIN fingerprint must be unique per row."""
    n = next(_seq)
    return User.objects.create(
        username=f"breaker{n}",
        display_name=f"BREAKER {n}",
        role=role,
        pin_hash=f"hash-{n}",
        pin_fingerprint=f"fingerprint-{n}",
    )


def make_session(state: str = SessionState.OPEN) -> TradingSession:
    """A batch to hold the rows; two `OPEN` sessions cannot coexist (the one-open index)."""
    return TradingSession.objects.create(
        number=next(_seq),
        state=state,
        opened_by=make_user(),
        opened_at=AT,
        opening_float=Decimal("100.00"),
    )


def make_category(name: str) -> Category:
    return Category.objects.create(name=name)


def make_product(name: str, *, category: Category | None = None) -> Product:
    """A catalogue product; its category is the label its lines are filed under."""
    n = next(_seq)
    return Product.objects.create(
        sku=f"brk-{n:04d}",
        name=name,
        kind=Product.Kind.STOCKED,
        tax_category=TaxCategory.objects.get(name="STANDARD"),
        category=category,
        cost_price=Decimal("4.00"),
        retail_price=Decimal("10.00"),
    )


def sell(
    product: Product,
    qty: str,
    *,
    session: TradingSession,
    price: str = "10.00",
    unit_cost: str = "4.00",
    rate: str = "0.00",
    discount: str = "0.00",
    at: datetime = AT,
) -> Sale:
    """One completed sale with one line, at the money the completion rule would have written.

    The header's `tax_total` is the line's tax, `subtotal` is `total - tax_total` and
    `line_total` is the gross less the discount, so every figure the read recomputes from the
    line is also the figure the sale recorded (spec §3).
    """
    quantity = Decimal(qty)
    unit_price = Decimal(price)
    discount_amount = Decimal(discount)
    line_total = round_half_up(quantity * unit_price) - discount_amount
    rate_applied = Decimal(rate)
    tax = round_half_up(line_total * rate_applied / (Decimal(100) + rate_applied)) if rate else ZERO
    sale = Sale.objects.create(
        number=next(_seq),
        session=session,
        cashier=make_user(),
        state=SaleState.COMPLETED,
        subtotal=line_total - tax,
        discount_total=discount_amount,
        tax_total=tax,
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
        discount_amount=discount_amount,
        line_total=line_total,
        tax_category_id=product.tax_category_id,
        tax_rate_applied=rate_applied,
        unit_cost=Decimal(unit_cost),
    )
    return sale


def void(sale: Sale, *, at: datetime = AT) -> Reversal:
    """A void document reversing the whole sale, one reversal line per sale line (§4)."""
    reversal = Reversal.objects.create(
        kind=ReversalKind.VOID,
        number=None,
        original_sale=sale,
        session=sale.session,
        reason="Rung the wrong product.",
        actor=make_user(),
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
    # The void service moves the sale to VOIDED; the read must see the same state.
    sale.state = SaleState.VOIDED
    sale.save()
    return reversal


def returned(
    sale: Sale, qty: str, *, into: TradingSession, refund: str, at: datetime = AT
) -> Reversal:
    """A return document taking `qty` back off the sale's only line, posted into `into` (§5)."""
    actor = make_user("MANAGER")
    reversal = Reversal.objects.create(
        kind=ReversalKind.RETURN,
        number=next(_seq),
        original_sale=sale,
        session=into,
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


# ------------------------------------------------------------ activity, tax and discounts


def test_the_breakdown_answers_the_counts_the_tax_and_the_discounts():
    """sales §8 "Break down": the counts, the tax a void nets to zero, the discounts extended.

    The discount total is the non-voided sales' own `discount_total`; the voided sale's 2.00 was
    given back with the sale and is not extended any more.
    """
    session = make_session()
    drinks = make_category("DRINKS")
    food = make_category("FOOD")
    sell(
        make_product("COLA", category=drinks),
        "2.000",
        session=session,
        price="11.00",
        unit_cost="3.00",
        rate="10.00",
    )  # 22.00, 2.00 of it tax
    voided = sell(
        make_product("CRISPS", category=drinks),
        "1.000",
        session=session,
        price="11.00",
        unit_cost="5.00",
        rate="10.00",
        discount="2.00",
    )  # 9.00, 0.82 of it tax — then voided
    sell(
        make_product("BREAD", category=food),
        "1.000",
        session=session,
        price="11.00",
        unit_cost="4.00",
        rate="10.00",
        discount="1.50",
    )  # 9.50, 0.86 of it tax
    void(voided)

    breakdown = reporting.session_breakdown(session)

    assert (breakdown.sales_count, breakdown.void_count, breakdown.return_count) == (3, 1, 0)
    # 2.00 on the first sale plus 0.86 on the last; the voided sale's 0.82 in and out cancel.
    assert breakdown.tax_included == Decimal("2.86")
    # 1.50 on the surviving sale; the voided sale's 2.00 discount was given back with it.
    assert breakdown.discount_total == Decimal("1.50")


def test_a_void_nets_its_sale_to_zero_in_the_tax_and_in_its_category():
    """sales §8 "Break down": a void nets to zero — its tax and its reversal's tax cancel."""
    session = make_session()
    drinks = make_category("DRINKS")
    sale = sell(
        make_product("COLA", category=drinks),
        "2.000",
        session=session,
        price="11.00",
        unit_cost="3.00",
        rate="10.00",
    )
    void(sale)

    breakdown = reporting.session_breakdown(session)

    assert breakdown.tax_included == ZERO
    assert breakdown.categories == (
        reporting.CategoryTotal(name="DRINKS", units=Decimal("0.000"), net_sales=ZERO, cogs=ZERO),
    )


def test_a_return_reduces_the_tax_by_the_tax_on_its_returned_value():
    """sales §8 "Break down": the tax a return took back leaves the session that posted it."""
    sold_in = make_session(state=SessionState.POSTED)
    returning = make_session(state=SessionState.POSTED)
    drinks = make_category("DRINKS")
    sale = sell(
        make_product("COLA", category=drinks),
        "2.000",
        session=sold_in,
        price="11.00",
        unit_cost="3.00",
        rate="10.00",
    )
    returned(sale, "1.000", into=returning, refund="11.00")

    breakdown = reporting.session_breakdown(returning)

    assert (breakdown.sales_count, breakdown.return_count) == (0, 1)
    # Half the line comes back and 11.00 carries 1.00 of tax at 10%, so the read is negative.
    assert breakdown.tax_included == Decimal("-1.00")
    (row,) = breakdown.categories
    assert row.name == "DRINKS"
    assert (row.units, row.net_sales, row.cogs) == (
        Decimal("-1.000"),
        Decimal("-10.00"),
        Decimal("-3.00"),
    )
    # The session that sold it is untouched: its own tax and net are what they always were.
    original = reporting.session_breakdown(sold_in)
    assert original.tax_included == Decimal("2.00")
    assert original.categories[0].net_sales == Decimal("20.00")


def test_a_lines_documents_telescope_from_every_earlier_reversal():
    """sales §1/S9, §8 "Break down": the returned value, ordered by reversal id, across sessions."""
    sold_in = make_session(state=SessionState.POSTED)
    sale = sell(make_product("CHEESE"), "3.000", session=sold_in, price="10.00", discount="20.00")
    second = make_session(state=SessionState.POSTED)
    third = make_session(state=SessionState.POSTED)
    fourth = make_session(state=SessionState.POSTED)

    returned(sale, "1.000", into=second, refund="3.33")
    returned(sale, "1.000", into=third, refund="3.34")
    returned(sale, "1.000", into=fourth, refund="3.33")

    values = [
        reporting.session_breakdown(session).categories[0].net_sales
        for session in (second, third, fourth)
    ]
    # 10.00 over three units: 3.33, then 6.67 - 3.33, then 10.00 - 6.67. A read that priced every
    # document from zero would answer -3.33 three times and lose the cent the line never lost.
    assert values == [Decimal("-3.33"), Decimal("-3.34"), Decimal("-3.33")]
    assert sum(values, ZERO) == Decimal("-10.00")


# ------------------------------------------------------------------------- category summary


def test_an_unlabelled_product_is_filed_under_uncategorised():
    """sales §8 "Break down", ADR 0037 §4: no category is `Uncategorised`, never a blank row."""
    session = make_session()
    sell(make_product("ODD JOB"), "1.000", session=session, price="5.00")

    (row,) = reporting.session_breakdown(session).categories

    assert reporting.UNCATEGORISED == "Uncategorised"
    assert row.name == reporting.UNCATEGORISED


def test_rows_sort_by_net_sales_descending_then_name():
    """sales §8 "Break down": rows sort by `net_sales` descending, ties by name."""
    session = make_session()
    for name, price in (("BAKERY", "5.00"), ("DAIRY", "5.00"), ("FROZEN", "20.00")):
        sell(
            make_product(name, category=make_category(name)),
            "1.000",
            session=session,
            price=price,
        )

    names = [row.name for row in reporting.session_breakdown(session).categories]

    assert names == ["FROZEN", "BAKERY", "DAIRY"]


def test_the_rows_tie_to_net_revenue_and_to_session_cogs():
    """close §7 "Category summary": the rows' net sales and COGS sum to the session's figures."""
    session = make_session()
    drinks = make_category("DRINKS")
    food = make_category("FOOD")
    sale = sell(
        make_product("COLA", category=drinks),
        "2.000",
        session=session,
        price="11.00",
        unit_cost="3.00",
        rate="10.00",
    )  # 22.00, 2.00 tax, 6.00 cost
    sell(
        make_product("BREAD", category=food),
        "1.000",
        session=session,
        price="11.00",
        unit_cost="4.00",
        rate="10.00",
        discount="1.50",
    )  # 9.50, 0.86 tax, 4.00 cost
    returned(sale, "1.000", into=session, refund="11.00")  # 11.00, 1.00 tax, 3.00 cost

    breakdown = reporting.session_breakdown(session)
    totals = reporting.session_totals(session)

    net_sales = sum((row.net_sales for row in breakdown.categories), ZERO)
    cogs = sum((row.cogs for row in breakdown.categories), ZERO)
    assert net_sales == totals.revenue - breakdown.tax_included
    assert net_sales == Decimal("18.64")
    assert cogs == reporting.session_cogs(session) == Decimal("7.00")
    assert [(row.name, row.net_sales, row.cogs) for row in breakdown.categories] == [
        ("DRINKS", Decimal("10.00"), Decimal("3.00")),
        ("FOOD", Decimal("8.64"), Decimal("4.00")),
    ]


def test_a_category_renamed_after_the_sale_changes_the_read_not_the_arithmetic():
    """sales §8 "Break down": the label is the catalogue's today; the record freezes it."""
    session = make_session()
    drinks = make_category("DRINKS")
    sell(
        make_product("COLA", category=drinks),
        "1.000",
        session=session,
        price="11.00",
        rate="10.00",
    )

    drinks.name = "BEVERAGES"
    drinks.save()

    (row,) = reporting.session_breakdown(session).categories
    assert row.name == "BEVERAGES"
    assert row.net_sales == Decimal("10.00")


def test_a_session_that_sold_nothing_answers_zeroes_and_no_rows():
    """close §1: a closed session with no sales freezes `0.00` counts and `categories` `[]`."""
    session = make_session()

    breakdown = reporting.session_breakdown(session.pk)

    assert breakdown == reporting.SessionBreakdown(0, 0, 0, ZERO, ZERO, ())
