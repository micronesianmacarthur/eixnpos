"""Completing a sale: `sales.services.complete_sale` (spec §3, §8 "Completion" rows; PRD §7).

The §8 rows this file owns are **Open session**, **Immediate persistence**, **Atomicity**,
**Numbering**, **Tax snapshot**, **Immutability**, **Idempotency** and **On account**. Each test
drives the service and then reads the rows back — the sale, its lines, its tenders, the FIFO
layers, the movements, the approvals and the audit — because "the sale committed" is a statement
about the database and not about a return value.

Three things the tests insist on, because they are the ones a till gets wrong:

- a refusal writes **nothing**: no sale, no line, no tender, no movement and no burnt number
  (§8 "Atomicity": an oversell on line 3 rolls back lines 1-2, the number and the tenders);
- tax is extracted from the tax-inclusive line total, once, per line (§3 as written in this
  branch), and the rate that produced it is snapshotted on the line (§8 "Tax snapshot");
- an override is either performed by a role that may perform it, or authorised by a different
  account's username and PIN — and the `Approval` row says who (users PRD §4).

The screens half of the spec (the `/sale` and `/receipt` screens) belongs to the SPA build —
there is no `web/` tree yet — so this file owns the §8 invariants on the API and services only.
"""

import threading
from datetime import date, timedelta
from decimal import Decimal
from itertools import count
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from eixnpos.apps.app_settings.models import TaxCategory, TaxRate
from eixnpos.apps.customers.models import ActivityKind, Customer, CustomerAccountActivity
from eixnpos.apps.inventory.models import FifoLayer, Product, Source, StockMovement
from eixnpos.apps.sales import services
from eixnpos.apps.sales.models import (
    Approval,
    ApprovalAction,
    Sale,
    SaleAuditEntry,
    SaleLine,
    SaleState,
    SessionState,
    TenderLine,
    TenderMethod,
    TradingSession,
)
from eixnpos.apps.users.services import pin_fingerprint
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)
PIN_SEQUENCE = count(4000)

PASSWORD = "correct horse"

#: The exact sentence PRD §7 gives the till when the register closed under an open cart.
JUST_POSTED = "The session was just posted — this sale was not completed."


# ----------------------------------------------------------------------------------- fixtures


def make_user(username: str, role: str = "CASHIER") -> User:
    """An account with a real PIN hash, so `verify_approver` can actually check it (§4.3)."""
    pin = str(next(PIN_SEQUENCE))
    user = User.objects.create(
        username=username,
        display_name=username.upper(),
        role=role,
        password=make_password(PASSWORD),
        pin_hash=make_password(pin),
        pin_fingerprint=pin_fingerprint(pin),
        is_staff=role == "ADMIN",
        is_superuser=role == "ADMIN",
    )
    user.pin = pin  # the test's copy of the secret; nothing stores it in clear text
    return user


def taxed_category(rate: str = "12.00") -> TaxCategory:
    """A tax band with one rate in force since long ago, so "today" resolves to it (§3)."""
    category = TaxCategory.objects.create(name=f"GST{next(_seq)}")
    TaxRate.objects.create(
        category=category,
        rate=Decimal(rate),
        effective_from=date(2020, 1, 1),
        reason="A rate for the test to extract.",
    )
    return category


def make_product(
    *,
    price: str = "10.00",
    cost: str = "4.00",
    kind: str = Product.Kind.STOCKED,
    category: TaxCategory | None = None,
    active: bool = True,
) -> Product:
    return Product.objects.create(
        sku=f"sls-{next(_seq):04d}",
        name=f"RUNG PRODUCT {next(_seq)}",
        kind=kind,
        tax_category=category or taxed_category(),
        cost_price=Decimal(cost),
        retail_price=Decimal(price),
        is_active=active,
    )


def stock(product: Product, qty: str, cost: str = "4.00", *, hours_ago: int = 0) -> FifoLayer:
    """An opening layer plus the on-hand it explains; the ledger's own rules are inventory's."""
    layer = FifoLayer.objects.create(
        product=product,
        qty_received=Decimal(qty),
        qty_remaining=Decimal(qty),
        unit_cost=Decimal(cost),
        received_at=timezone.now() - timedelta(hours=hours_ago),
        source_type=Source.OPENING_STOCK,
        source_id=None,
    )
    Product.objects.filter(pk=product.pk).update(on_hand_qty=F("on_hand_qty") + Decimal(qty))
    return layer


def open_session() -> tuple[User, TradingSession]:
    """An open session and the account that opened it (PRD §1.2)."""
    return open_session_as("CASHIER")


def open_session_as(role: str) -> tuple[User, TradingSession]:
    """An open session rung by an account in `role` — manager tests need the manager's authority."""
    actor = make_user(f"till{next(_seq)}", role)
    return actor, services.open_session(actor, "100.00")


def post(session: TradingSession) -> TradingSession:
    """Post the session the way the close register does (§1.3: one-way, stamped)."""
    session.state = SessionState.POSTED
    session.posted_by = session.opened_by
    session.posted_at = timezone.now()
    session.save()
    return session


def line(product: Product, qty: str = "1.000", **extra) -> dict:
    return {"product_id": product.pk, "qty": qty, **extra}


def cash(amount: Any, change: str | None = None) -> dict:
    tender = {"method": "CASH", "amount": amount}
    if change is not None:
        tender["change_due"] = change
    return tender


def approval(action: str, approver: User, reason: str = "Approved at the counter.") -> dict:
    return {
        "action": action,
        "approver": approver.username,
        "pin": approver.pin,
        "reason": reason,
    }


def sale_sequence() -> int:
    """The `sale` counter's stored value — what a refused completion must leave untouched."""
    return NumberSequence.objects.get(name="sale").next_value


def broken(call, *args, **kwargs) -> BusinessRule:
    """Run a call expected to be refused as a business rule and return the refusal."""
    with pytest.raises(BusinessRule) as caught:
        call(*args, **kwargs)
    return caught.value


# ------------------------------------------------------------------------------- open session


def test_a_completion_with_no_session_at_all_is_no_open_session():
    """§8 Open session: a store that never opened a session has nothing to sell into (PRD §1.5)."""
    cashier = make_user("nosession")
    product = make_product()
    stock(product, "5")

    refusal = broken(
        services.complete_sale,
        cashier,
        [line(product)],
        [cash(product.retail_price)],
    )

    assert refusal.code == "no_open_session"
    assert refusal.status_code == 409
    assert refusal.message == "No trading session is open. Open one to start selling."
    assert Sale.objects.count() == 0


def test_a_session_posted_under_the_cart_is_refused_with_the_prds_sentence():
    """§8 Open session, PRD §7: the register closed mid-tender, in the PRD's own words."""
    actor, session = open_session()
    product = make_product()
    stock(product, "5")
    services.complete_sale(actor, [line(product)], [cash(product.retail_price)])
    post(session)

    refusal = broken(services.complete_sale, actor, [line(product)], [cash(product.retail_price)])

    assert refusal.code == "session_posted"
    assert refusal.status_code == 409
    assert refusal.message == JUST_POSTED
    assert refusal.fields["session"] == f"S-{session.number:06d}"
    assert Sale.objects.count() == 1


def test_the_sale_records_the_session_that_was_open_when_it_was_rung():
    """PRD §1.1, §7: the sale carries the session open at completion, whichever device rang it."""
    actor, session = open_session()
    product = make_product()
    stock(product, "5")

    dto = services.complete_sale(actor, [line(product)], [cash(product.retail_price)])

    assert dto.session_id == session.pk
    assert dto.session_reference == f"S-{session.number:06d}"
    assert Sale.objects.get(pk=dto.id).session_id == session.pk


# ------------------------------------------------------------------------ immediate persistence


def test_completion_writes_the_sale_its_lines_its_tenders_and_the_movements():
    """§8 Immediate persistence, PRD §7: everything a sale is, in the database after the call."""
    actor, _ = open_session()
    product = make_product(price="10.00", cost="4.00")
    layer = stock(product, "5", "4.00")

    dto = services.complete_sale(actor, [line(product, "2.000")], [cash("20.00")])

    sale = Sale.objects.get(pk=dto.id)
    assert sale.number == dto.number
    assert sale.state == SaleState.COMPLETED
    assert sale.cashier_id == actor.pk
    assert (sale.subtotal, sale.discount_total, sale.tax_total, sale.total) == (
        Decimal("17.86"),
        Decimal("0.00"),
        Decimal("2.14"),
        Decimal("20.00"),
    )

    row = SaleLine.objects.get(sale=sale)
    assert (row.product_id, row.qty, row.unit_price, row.line_total) == (
        product.pk,
        Decimal("2.000"),
        Decimal("10.00"),
        Decimal("20.00"),
    )
    assert (row.sku_snapshot, row.name_snapshot) == (product.sku, product.name)
    assert row.unit_cost == Decimal("4.00")

    tender = TenderLine.objects.get(sale=sale)
    assert (tender.method, tender.amount, tender.change_due, tender.cashier_id) == (
        TenderMethod.CASH,
        Decimal("20.00"),
        None,
        actor.pk,
    )

    layer.refresh_from_db()
    assert layer.qty_remaining == Decimal("3.000")
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("3.000")

    movement = StockMovement.objects.get(product=product)
    assert (movement.qty_delta, movement.source_type, movement.source_id) == (
        Decimal("-2.000"),
        Source.SALE,
        sale.pk,
    )
    assert movement.operator_id == actor.pk
    assert movement.on_hand_after == Decimal("3.000")


def test_completion_writes_one_audit_row_for_the_sale():
    """README §7, PRD "Data and audit": the completion is a fact with an actor and no field."""
    actor, _ = open_session()
    product = make_product()
    stock(product, "5")

    dto = services.complete_sale(actor, [line(product)], [cash(product.retail_price)])

    entries = SaleAuditEntry.objects.filter(subject_id=dto.id)
    assert [(entry.action, entry.actor_id, entry.field) for entry in entries] == [
        ("completed", actor.pk, None)
    ]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_crash_right_after_the_commit_loses_nothing():
    """§8 Immediate persistence: the commit happens before the call returns.

    A process that dies in the instant after the call leaves only what the commit put on disk,
    so every row is read back through a brand-new connection — the sale, its line, its tender,
    the movement and the on-hand it explained all survive.
    """
    actor, _ = open_session()
    product = make_product(price="10.00", cost="4.00")
    stock(product, "5", "4.00")

    dto = services.complete_sale(actor, [line(product, "2.000")], [cash("20.00")])

    from contextlib import closing

    import MySQLdb
    from django.db import connections

    settings = connections["default"].settings_dict
    with (
        closing(
            MySQLdb.connect(
                host=settings["HOST"],
                port=int(settings["PORT"] or 3306),
                user=settings["USER"],
                passwd=settings["PASSWORD"] or "",
                db=settings["NAME"],
            )
        ) as crash,
        crash.cursor() as cursor,
    ):
        cursor.execute("SELECT state FROM sales_sale WHERE id = %s", (dto.id,))
        assert cursor.fetchone()[0] == SaleState.COMPLETED
        cursor.execute("SELECT COUNT(*) FROM sales_saleline WHERE sale_id = %s", (dto.id,))
        assert cursor.fetchone()[0] == 1
        cursor.execute("SELECT COUNT(*) FROM sales_tenderline WHERE sale_id = %s", (dto.id,))
        assert cursor.fetchone()[0] == 1
        cursor.execute(
            "SELECT COUNT(*) FROM inventory_stockmovement"
            " WHERE source_type = %s AND source_id = %s",
            (Source.SALE.value if hasattr(Source.SALE, "value") else str(Source.SALE), dto.id),
        )
        assert cursor.fetchone()[0] == 1
        cursor.execute("SELECT on_hand_qty FROM inventory_product WHERE id = %s", (product.pk,))
        assert cursor.fetchone()[0] == Decimal("3.000")


# ---------------------------------------------------------------------------------- the money


def test_tax_is_extracted_from_a_tax_inclusive_price_at_twelve_percent():
    """§3, §8 Tax snapshot: a 12% band on a 100.00 gross line includes 10.71 of tax.

    100.00 x 12 / 112 = 10.7142..., which rounds half-up to 10.71; the net is the difference,
    89.29, and the sale's `subtotal` is that net — never the gross that already includes tax.
    """
    actor, _ = open_session()
    product = make_product(price="100.00", category=taxed_category("12.00"))
    stock(product, "1")

    dto = services.complete_sale(actor, [line(product)], [cash("100.00")])

    assert dto.total == Decimal("100.00")
    assert dto.tax_total == Decimal("10.71")
    assert dto.subtotal == Decimal("89.29")
    assert dto.subtotal + dto.tax_total == dto.total
    assert dto.lines[0].tax_rate_applied == Decimal("12.00")


def test_a_discount_is_taken_before_the_tax_is_extracted_from_the_line():
    """§3: the discount settles the line first; the tax comes out of what is actually charged.

    10.00% off a 100.00 line leaves 90.00, and 12% of 112 is extracted from that: 9.64.
    """
    actor, _ = open_session_as("MANAGER")
    product = make_product(price="100.00", category=taxed_category("12.00"))
    stock(product, "1")

    dto = services.complete_sale(actor, [line(product, discount_pct="10")], [cash("90.00")])

    assert dto.total == Decimal("90.00")
    assert dto.discount_total == Decimal("10.00")
    assert dto.tax_total == Decimal("9.64")
    assert dto.subtotal == Decimal("80.36")
    assert dto.lines[0].discount_pct == Decimal("10.00")


def test_the_tax_rate_is_snapshotted_so_a_later_change_leaves_the_sale_alone():
    """§8 Tax snapshot, PRD §4.1: the rate in force that day is what the sale keeps."""
    actor, _ = open_session()
    category = taxed_category("12.00")
    product = make_product(price="100.00", category=category)
    stock(product, "1")

    dto = services.complete_sale(actor, [line(product)], [cash("100.00")])
    TaxRate.objects.create(
        category=category,
        rate=Decimal("15.00"),
        effective_from=timezone.localdate(),
        reason="The rate went up the same day.",
    )

    stored = SaleLine.objects.get(sale_id=dto.id)
    assert stored.tax_rate_applied == Decimal("12.00")
    assert Sale.objects.get(pk=dto.id).tax_total == Decimal("10.71")


def test_cash_may_over_tender_and_the_change_due_settles_the_sale():
    """PRD §6.2: over-tender on cash produces change, and the sale is paid at zero due."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")

    dto = services.complete_sale(actor, [line(product)], [cash("20.00", change="10.00")])

    assert dto.total == Decimal("10.00")
    assert dto.tenders[0].amount == Decimal("20.00")
    assert dto.tenders[0].change_due == Decimal("10.00")
    assert TenderLine.objects.get(sale_id=dto.id).change_due == Decimal("10.00")


def test_a_split_tender_records_one_line_per_method():
    """PRD §6.2: a sale may carry cash and card; the amount due reaches zero."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")

    dto = services.complete_sale(
        actor,
        [line(product)],
        [{"method": "CARD", "amount": "6.00"}, cash("4.00")],
    )

    assert sorted((tender.method, tender.amount) for tender in dto.tenders) == [
        (TenderMethod.CARD, Decimal("6.00")),
        (TenderMethod.CASH, Decimal("4.00")),
    ]


def test_the_totals_are_the_sum_of_the_lines():
    """§3: `total` is the lines, `discount_total` their discounts, `tax_total` their tax."""
    actor, _ = open_session_as("MANAGER")
    first = make_product(price="10.00", category=taxed_category("12.00"))
    second = make_product(price="5.00", category=taxed_category("0.00"))
    stock(first, "5")
    stock(second, "5")

    dto = services.complete_sale(
        actor,
        [line(first, "2.000"), line(second, "1.000", discount_amount="1.00")],
        [cash("24.00")],
    )

    assert dto.total == Decimal("24.00")
    assert dto.discount_total == Decimal("1.00")
    assert dto.tax_total == Decimal("2.14")
    assert dto.subtotal == Decimal("21.86")


# --------------------------------------------------------------- refusals before any write


def test_an_empty_cart_is_refused():
    actor, _ = open_session()

    with pytest.raises(ValidationError):
        services.complete_sale(actor, [], [cash("1.00")])

    assert Sale.objects.count() == 0


def test_a_quantity_of_zero_is_refused():
    actor, _ = open_session()
    product = make_product()
    stock(product, "5")

    with pytest.raises(ValidationError):
        services.complete_sale(actor, [line(product, "0.000")], [cash("10.00")])

    assert Sale.objects.count() == 0


def test_a_zero_total_sale_is_refused():
    """PRD §7, §"Non-goals": a sale of nothing is not a sale."""
    actor, _ = open_session()
    product = make_product(price="0.00", category=taxed_category("0.00"))
    stock(product, "5")

    refusal = broken(services.complete_sale, actor, [line(product)], [cash("1.00")])

    assert refusal.code == "zero_total"
    assert Sale.objects.count() == 0


def test_an_archived_product_cannot_be_sold():
    actor, _ = open_session()
    product = make_product(active=False)
    stock(product, "5")

    refusal = broken(services.complete_sale, actor, [line(product)], [cash(product.retail_price)])

    assert refusal.code == "product_archived"
    assert product.sku in refusal.message


def test_tenders_that_do_not_settle_the_sale_are_refused():
    """PRD §6.2, §12 over/under tender: the amount due must reach zero."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")

    refusal = broken(services.complete_sale, actor, [line(product)], [cash("9.00")])

    assert refusal.code == "tender_mismatch"
    assert refusal.fields == {"tendered": "9.00", "total": "10.00"}
    assert Sale.objects.count() == 0


def test_change_on_a_card_tender_is_refused():
    """PRD §6.1, §6.2: only cash produces change; a card tenders the exact amount."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")

    with pytest.raises(ValidationError):
        services.complete_sale(
            actor,
            [line(product)],
            [{"method": "CARD", "amount": "20.00", "change_due": "10.00"}],
        )

    assert Sale.objects.count() == 0


def test_two_tenders_of_one_method_are_refused():
    """§3 step 2: one tender line per method — the table is not a ledger of retries."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")

    with pytest.raises(ValidationError):
        services.complete_sale(actor, [line(product)], [cash("5.00"), cash("5.00")])

    assert Sale.objects.count() == 0


def test_a_cheque_tender_is_a_managers_to_take():
    """PRD §6.1: cheque is manager/admin only, whatever the cart holds."""
    cashier, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")

    with pytest.raises(PermissionDenied):
        services.complete_sale(cashier, [line(product)], [{"method": "CHEQUE", "amount": "10.00"}])
    assert Sale.objects.count() == 0

    manager = make_user(f"manager{next(_seq)}", "MANAGER")
    dto = services.complete_sale(
        manager, [line(product)], [{"method": "CHEQUE", "amount": "10.00"}]
    )
    assert dto.tenders[0].method == TenderMethod.CHEQUE


# ---------------------------------------------------------------------------------- atomicity


def test_an_oversell_on_the_third_line_leaves_no_sale_number_or_tender():
    """§8 Atomicity: lines 1-2 are not written, the number is not burnt, no tender survives."""
    actor, _ = open_session()
    first = make_product(price="1.00")
    second = make_product(price="2.00")
    third = make_product(price="3.00")
    stock(first, "5")
    stock(second, "5")
    stock(third, "1")
    before = sale_sequence()

    refusal = broken(
        services.complete_sale,
        actor,
        [line(first), line(second), line(third, "2.000")],
        [cash("9.00")],
    )

    assert refusal.code == "insufficient_stock"
    assert refusal.fields["product_id"] == third.pk
    assert refusal.fields["shortfall"] == "1.000"
    assert third.name in refusal.message

    assert Sale.objects.count() == 0
    assert SaleLine.objects.count() == 0
    assert TenderLine.objects.count() == 0
    assert StockMovement.objects.count() == 0
    assert sale_sequence() == before
    for product in (first, second, third):
        product.refresh_from_db()
    assert [product.on_hand_qty for product in (first, second, third)] == [
        Decimal("5.000"),
        Decimal("5.000"),
        Decimal("1.000"),
    ]


def test_two_lines_of_one_product_are_one_claim_on_the_layers():
    """§3 step 5: the availability check aggregates, so two lines cannot pass it separately."""
    actor, _ = open_session()
    product = make_product(price="1.00")
    stock(product, "3")

    refusal = broken(
        services.complete_sale,
        actor,
        [line(product, "2.000"), line(product, "2.000")],
        [cash("4.00")],
    )

    assert refusal.code == "insufficient_stock"
    assert refusal.fields["qty"] == "4.000"
    assert Sale.objects.count() == 0


def test_the_unit_cost_is_the_weighted_average_of_the_layers_consumed():
    """§3, §9 (this branch): a line spanning two layers captures their weighted cost, 2dp.

    2.000 at 1.00 and 1.000 at 4.00 is 6.00 for 3.000 — 2.00 a unit, not either layer's cost.
    """
    actor, _ = open_session()
    product = make_product(price="10.00", category=taxed_category("0.00"))
    stock(product, "2", "1.00", hours_ago=2)
    stock(product, "1", "4.00", hours_ago=1)

    dto = services.complete_sale(actor, [line(product, "3.000")], [cash("30.00")])

    assert dto.lines[0].unit_cost == Decimal("2.00")
    assert SaleLine.objects.get(sale_id=dto.id).unit_cost == Decimal("2.00")
    assert [
        (m.qty_delta, m.unit_cost)
        for m in StockMovement.objects.filter(product=product).order_by("pk")
    ] == [(Decimal("-2.000"), Decimal("1.00")), (Decimal("-1.000"), Decimal("4.00"))]


def test_a_non_stock_line_moves_money_and_no_stock():
    """PRD §1, §10.5: a non-stock product has no layers; the line still sells and captures cost."""
    actor, _ = open_session()
    product = make_product(
        price="25.00", cost="9.50", kind=Product.Kind.NON_STOCK, category=taxed_category("0.00")
    )

    dto = services.complete_sale(actor, [line(product)], [cash("25.00")])

    assert dto.lines[0].unit_cost == Decimal("9.50")
    assert StockMovement.objects.filter(product=product).count() == 0
    assert FifoLayer.objects.filter(product=product).count() == 0


# ------------------------------------------------------------------------------- on account


def make_customer(*, limit: str = "100.00", balance: str = "0.00", credit: bool = True) -> Customer:
    return Customer.objects.create(
        name=f"ACCOUNT {next(_seq)}",
        credit_enabled=credit,
        credit_limit=Decimal(limit),
        credit_balance=Decimal(balance),
    )


def test_an_on_account_tender_charges_the_customer_inside_the_sale():
    """PRD §5, §6.1; customers PRD §7: the balance rises and the ledger names the sale."""
    open_session()
    manager = make_user(f"manager{next(_seq)}", "MANAGER")
    product = make_product(price="40.00", category=taxed_category("0.00"))
    stock(product, "1")
    customer = make_customer(limit="100.00")

    dto = services.complete_sale(
        manager,
        {"customer": customer.pk, "lines": [line(product)]},
        [{"method": "ON_ACCOUNT", "amount": "40.00"}],
    )

    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("40.00")
    assert dto.customer_id == customer.pk
    activity = CustomerAccountActivity.objects.get(customer=customer)
    assert (activity.kind, activity.amount, activity.sale_id) == (
        ActivityKind.CHARGE,
        Decimal("40.00"),
        dto.id,
    )


def test_on_account_without_a_customer_is_refused():
    open_session()
    product = make_product(price="10.00", category=taxed_category("0.00"))
    stock(product, "1")

    refusal = broken(
        services.complete_sale,
        make_user(f"manager{next(_seq)}", "MANAGER"),
        [line(product)],
        [{"method": "ON_ACCOUNT", "amount": "10.00"}],
    )

    assert refusal.code == "on_account_needs_customer"
    assert Sale.objects.count() == 0


def test_on_account_on_a_customer_without_a_credit_profile_is_refused():
    open_session()
    product = make_product(price="10.00", category=taxed_category("0.00"))
    stock(product, "1")
    customer = make_customer(credit=False, limit="0.00")

    refusal = broken(
        services.complete_sale,
        make_user(f"manager{next(_seq)}", "MANAGER"),
        {"customer": customer.pk, "lines": [line(product)]},
        [{"method": "ON_ACCOUNT", "amount": "10.00"}],
    )

    assert refusal.code == "credit_not_enabled"
    assert Sale.objects.count() == 0


def test_on_account_beyond_the_available_credit_is_refused_and_writes_nothing():
    """customers PRD §2.4: the balance never passes the limit, and the refusal names both."""
    open_session()
    product = make_product(price="80.00", category=taxed_category("0.00"))
    stock(product, "1")
    customer = make_customer(limit="50.00")

    refusal = broken(
        services.complete_sale,
        make_user(f"manager{next(_seq)}", "MANAGER"),
        {"customer": customer.pk, "lines": [line(product)]},
        [{"method": "ON_ACCOUNT", "amount": "80.00"}],
    )

    assert refusal.code == "credit_limit_exceeded"
    assert Sale.objects.count() == 0
    assert TenderLine.objects.count() == 0
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("0.00")


def test_an_archived_customer_cannot_be_attached_to_a_sale():
    """customers PRD §8: the till is told to pick an active customer or use Walk-in."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")
    customer = make_customer()
    customer.is_active = False
    customer.save(update_fields=["is_active"])

    refusal = broken(
        services.complete_sale,
        actor,
        {"customer": customer.pk, "lines": [line(product)]},
        [cash("10.00")],
    )

    assert refusal.code == "customer_archived"
    assert Sale.objects.count() == 0


# ---------------------------------------------------------------------------------- overrides


def test_a_cashiers_price_override_without_an_approval_is_refused():
    """users PRD §4.1, §4.5: without a supervisor the control is simply unavailable."""
    cashier, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "1")

    refusal = broken(
        services.complete_sale,
        cashier,
        [line(product, unit_price="8.00")],
        [cash("8.00")],
    )

    assert refusal.code == "approval_required"
    assert refusal.status_code == 403
    assert refusal.fields == {"action": ApprovalAction.PRICE_OVERRIDE}
    assert Sale.objects.count() == 0
    assert Approval.objects.count() == 0


def test_a_cashiers_price_override_with_a_valid_approval_records_the_approver():
    """users PRD §4.4, PRD §20: the sale completes at the overridden price, with its approval."""
    cashier, _ = open_session()
    manager = make_user(f"manager{next(_seq)}", "MANAGER")
    product = make_product(price="10.00", category=taxed_category("0.00"))
    stock(product, "1")

    dto = services.complete_sale(
        cashier,
        [line(product, unit_price="8.00")],
        [cash("8.00")],
        approvals=[approval(ApprovalAction.PRICE_OVERRIDE, manager, "Damaged box.")],
    )

    row = Approval.objects.get(sale_id=dto.id)
    assert (row.action, row.actor_id, row.approver_id, row.reason) == (
        ApprovalAction.PRICE_OVERRIDE,
        cashier.pk,
        manager.pk,
        "Damaged box.",
    )
    assert product.sku in row.old_value and "10.00" in row.old_value
    assert "8.00" in row.new_value
    assert dto.lines[0].unit_price == Decimal("8.00")

    override = SaleAuditEntry.objects.get(subject_id=dto.id, action="override")
    assert override.reason == "Damaged box."
    assert override.field == ApprovalAction.PRICE_OVERRIDE


def test_a_wrong_approver_pin_refuses_the_sale_and_writes_nothing():
    """users PRD §4.3, §4.6: a refused re-authentication does not leave a sale behind."""
    cashier, _ = open_session()
    manager = make_user(f"manager{next(_seq)}", "MANAGER")
    product = make_product(price="10.00")
    stock(product, "1")
    entry = approval(ApprovalAction.PRICE_OVERRIDE, manager)
    entry["pin"] = "0000"

    refusal = broken(
        services.complete_sale,
        cashier,
        [line(product, unit_price="8.00")],
        [cash("8.00")],
        approvals=[entry],
    )

    assert refusal.code == "approver_ineligible"
    assert refusal.status_code == 403
    assert Sale.objects.count() == 0
    assert Approval.objects.count() == 0


def test_an_actor_cannot_approve_their_own_override():
    """users PRD §4.2: the approver is always a different account from the actor."""
    cashier, _ = open_session()
    other_cashier = make_user(f"other{next(_seq)}", "CASHIER")
    product = make_product(price="10.00")
    stock(product, "1")

    refusal = broken(
        services.complete_sale,
        cashier,
        [line(product, unit_price="8.00")],
        [cash("8.00")],
        approvals=[approval(ApprovalAction.PRICE_OVERRIDE, other_cashier)],
    )

    assert refusal.code == "approver_ineligible"
    assert Sale.objects.count() == 0


def test_a_manager_overrides_without_a_second_signature():
    """users PRD §4.2: the modal is not used where the role already permits the action."""
    manager, _ = open_session_as("MANAGER")
    product = make_product(price="10.00")
    stock(product, "1")

    dto = services.complete_sale(manager, [line(product, unit_price="9.00")], [cash("9.00")])

    assert dto.lines[0].unit_price == Decimal("9.00")
    assert Approval.objects.filter(sale_id=dto.id).count() == 0


def test_a_cashiers_line_discount_needs_an_approval():
    """users PRD §4.1: a cashier's discount is one of the three gated actions."""
    cashier, _ = open_session()
    manager = make_user(f"manager{next(_seq)}", "MANAGER")
    product = make_product(price="10.00", category=taxed_category("0.00"))
    stock(product, "1")

    refusal = broken(
        services.complete_sale,
        cashier,
        [line(product, discount_pct="10")],
        [cash("9.00")],
    )
    assert refusal.code == "approval_required"
    assert refusal.fields == {"action": ApprovalAction.LINE_DISCOUNT}

    dto = services.complete_sale(
        cashier,
        [line(product, discount_pct="10")],
        [cash("9.00")],
        approvals=[approval(ApprovalAction.LINE_DISCOUNT, manager)],
    )
    assert dto.discount_total == Decimal("1.00")
    assert Approval.objects.get(sale_id=dto.id).approver_id == manager.pk


def test_a_cashiers_on_account_sale_completes_with_no_approval():
    """Spec §8 "On account", decision S6: paying on account is a cashier's capability."""
    cashier, _ = open_session()
    product = make_product(price="10.00", category=taxed_category("0.00"))
    stock(product, "1")
    customer = make_customer(limit="100.00")

    dto = services.complete_sale(
        cashier,
        {"customer": customer.pk, "lines": [line(product)]},
        [{"method": "ON_ACCOUNT", "amount": "10.00"}],
    )

    assert Approval.objects.filter(sale_id=dto.id).count() == 0
    assert not SaleAuditEntry.objects.filter(subject_id=dto.id, action="override").exists()
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("10.00")


def test_a_cashiers_on_account_sale_above_the_credit_ceiling_is_refused():
    """customers PRD §2.4: the ceiling is the customer's, so every role is refused past it."""
    cashier, _ = open_session()
    product = make_product(price="80.00", category=taxed_category("0.00"))
    stock(product, "1")
    customer = make_customer(limit="50.00")

    refusal = broken(
        services.complete_sale,
        cashier,
        {"customer": customer.pk, "lines": [line(product)]},
        [{"method": "ON_ACCOUNT", "amount": "80.00"}],
    )

    assert refusal.code == "credit_limit_exceeded"
    assert Sale.objects.count() == 0
    assert Approval.objects.count() == 0


def test_a_credit_override_approval_on_an_on_account_sale_is_a_malformed_request():
    """Decision S6: nothing at the till performs that action, so the row would be a lie (S2)."""
    cashier, _ = open_session()
    manager = make_user(f"manager{next(_seq)}", "MANAGER")
    product = make_product(price="10.00", category=taxed_category("0.00"))
    stock(product, "1")
    customer = make_customer(limit="100.00")

    with pytest.raises(ValidationError) as caught:
        services.complete_sale(
            cashier,
            {"customer": customer.pk, "lines": [line(product)]},
            [{"method": "ON_ACCOUNT", "amount": "10.00"}],
            approvals=[approval(ApprovalAction.CREDIT_OVERRIDE, manager)],
        )

    assert caught.value.detail["approvals"][0] == (
        "This sale performs no action that CREDIT_OVERRIDE would authorise."
    )
    assert Sale.objects.count() == 0
    assert Approval.objects.count() == 0


def test_an_approval_for_an_action_the_sale_does_not_perform_is_refused():
    """decision S2: the row authorises an action on the sale; one nobody performed is a lie."""
    manager, _ = open_session_as("MANAGER")
    other = make_user(f"manager{next(_seq)}", "MANAGER")
    product = make_product(price="10.00")
    stock(product, "1")

    with pytest.raises(ValidationError):
        services.complete_sale(
            manager,
            [line(product)],
            [cash("10.00")],
            approvals=[approval(ApprovalAction.LINE_DISCOUNT, other)],
        )

    assert Sale.objects.count() == 0


# ---------------------------------------------------------------------------------- numbering


def test_the_sale_number_comes_from_the_sale_sequence_and_is_zero_padded():
    """§2, §8 Numbering, PRD §Definitions: the number is drawn inside the completion."""
    actor, _ = open_session()
    product = make_product(price="1.00")
    stock(product, "5")
    NumberSequence.objects.update_or_create(name="sale", defaults={"next_value": 41})

    dto = services.complete_sale(actor, [line(product)], [cash("1.00")])

    assert dto.number == 42
    assert dto.reference == "000042"
    assert Sale.objects.get(pk=dto.id).number == 42
    assert sale_sequence() == 42


def test_a_number_once_issued_is_never_issued_again():
    """§8 Numbering: gaps never reuse — a committed sale's number stays burnt.

    A refused completion in between burns nothing (the counter stands still), so the next sale
    continues straight past the issued number; it can never come back round to it.
    """
    actor, _ = open_session()
    product = make_product(price="1.00")
    short = make_product(price="2.00")
    stock(product, "5")
    stock(short, "1")

    first = services.complete_sale(actor, [line(product)], [cash("1.00")])
    before = sale_sequence()

    refused = broken(
        services.complete_sale,
        actor,
        [line(product), line(short, "2.000")],
        [cash("5.00")],
    )
    assert refused.code == "insufficient_stock"
    assert sale_sequence() == before

    second = services.complete_sale(actor, [line(product)], [cash("1.00")])
    assert second.number == first.number + 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_two_concurrent_completions_take_distinct_numbers():
    """§8 Numbering: two tills completing at the same instant never draw the same number."""
    actor, _ = open_session()
    product = make_product(price="1.00")
    stock(product, "10")
    before = sale_sequence()

    def ring() -> int:
        return services.complete_sale(actor, [line(product)], [cash("1.00")]).number

    results: list = [None] * 2
    failures: list = [None] * 2
    barrier = threading.Barrier(2)

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = ring()
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=runner, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert [failure for failure in failures if failure is not None] == []
    assert sorted(results) == [before + 1, before + 2]
    assert Sale.objects.count() == 2


# -------------------------------------------------------------------------------- idempotency


def test_a_replay_returns_the_first_sale_and_writes_one_row():
    """§8 Idempotency, PRD §7: a double submit returns the same sale rather than a second."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "5")
    cart = [line(product)]
    tenders = [cash("10.00")]

    first = services.complete_sale(actor, cart, tenders, idempotency_key="ring-1")
    again = services.complete_sale(actor, cart, tenders, idempotency_key="ring-1")

    assert again.id == first.id
    assert again.number == first.number
    assert Sale.objects.count() == 1
    assert SaleLine.objects.count() == 1
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("4.000")


def test_the_same_key_with_a_different_body_is_a_409():
    """README §6: a key reused for a different submission is refused, never replayed."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "5")
    services.complete_sale(actor, [line(product)], [cash("10.00")], idempotency_key="ring-2")

    refusal = broken(
        services.complete_sale,
        actor,
        [line(product, "2.000")],
        [cash("20.00")],
        idempotency_key="ring-2",
    )

    assert refusal.code == "idempotency_key_reused"
    assert refusal.status_code == 409
    assert Sale.objects.count() == 1


def test_two_completions_without_a_key_are_two_sales():
    """No key, no claim: the operator really did ring two sales (README §6)."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    stock(product, "5")

    first = services.complete_sale(actor, [line(product)], [cash("10.00")])
    second = services.complete_sale(actor, [line(product)], [cash("10.00")])

    assert first.id != second.id
    assert Sale.objects.count() == 2


# ------------------------------------------------------------------------------- immutability


def test_a_sale_in_a_posted_session_refuses_every_write():
    """§8 Immutability, PRD §1.3: posting freezes the sale, its lines and its tenders."""
    from eixnpos.apps.sales.models import SalesRecordImmutable

    actor, session = open_session()
    product = make_product(price="10.00")
    stock(product, "1")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])
    post(session)

    sale = Sale.objects.get(pk=dto.id)
    with pytest.raises(SalesRecordImmutable):
        sale.state = SaleState.VOIDED
        sale.save()
    with pytest.raises(SalesRecordImmutable):
        sale.delete()
    with pytest.raises(SalesRecordImmutable):
        SaleLine.objects.filter(sale=sale).update(line_total=Decimal("0.00"))
    with pytest.raises(SalesRecordImmutable):
        TenderLine.objects.filter(sale=sale).delete()
