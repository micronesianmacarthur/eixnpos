"""Voiding and returning: `sales.services.void_sale`, `return_preview`, `return_sale` (spec §4-§5).

The §8 rows this file owns are **Void**, **Void scope**, **Return**, **Return cost** and the
reversal half of **Idempotency**, plus the acceptance the card adds to them: two concurrent
returns of the same units (the lock refuses the second over-return), a restocked line creating a
layer at the original cost and an unticked one creating no movement, and a void releasing only
the outstanding balance with the rest paid in cash.

Every test drives the service and then reads the rows back — the reversal, its lines, its
refunds, the FIFO layers, the movements, the customer's ledger, the audit and the sale itself —
because "the money and the stock were reversed" is a statement about the database. Three things
they insist on:

- the original sale is **never written** by a return: its state, totals and tenders are the ones
  completion wrote, and "returned" is read off the reversal documents (PRD §10.5, §17);
- a restock is a new layer at the cost the sale captured, and an unticked line moves no stock at
  all while still being refunded (PRD §10.5);
- an on-account reversal never takes the customer's balance below zero: the excess is paid in
  cash and says so (customers PRD §2.4, sales PRD §10.4).

The screens half of the spec belongs to the SPA build — there is no `web/` tree yet — so this
file owns the §8 invariants on the services and API only.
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
from eixnpos.apps.customers.services import record_payment
from eixnpos.apps.inventory.models import FifoLayer, Product, Source, StockMovement
from eixnpos.apps.sales import services
from eixnpos.apps.sales.models import (
    RefundLine,
    ReturnState,
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleAuditEntry,
    SaleLine,
    SaleState,
    SessionState,
    TenderLine,
    TradingSession,
)
from eixnpos.apps.users.services import pin_fingerprint
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)
PIN_SEQUENCE = count(5000)

PASSWORD = "correct horse"

#: The exact sentence the till shows when a return cannot find a session to post into (PRD §10.2).
NO_SESSION_FOR_RETURN = "Open a trading session to record a return."

#: The exact sentence `already_voided` carries, and the one the void/return split uses.
USE_RETURN = "This sale's session was posted — use Return instead."
USE_VOID = "This sale's session is still open — void it instead."

#: The explanation a forced-cash refund carries (PRD §10.4), written once in the service.
NO_BALANCE = "Customer has no outstanding balance — this portion is refunded in cash."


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


def taxed_category(rate: str = "0.00") -> TaxCategory:
    """A tax band with one rate in force since long ago (0% unless a test wants tax)."""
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
        sku=f"rev-{next(_seq):04d}",
        name=f"RETURNED PRODUCT {next(_seq)}",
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


def manager_actor() -> User:
    """A manager account without opening a session: some tests already have one open."""
    return make_user(f"manager{next(_seq)}", "MANAGER")


def open_session_as(role: str = "CASHIER") -> tuple[User, TradingSession]:
    """An open session and the account that opened it (PRD §1.2)."""
    actor = make_user(f"till{next(_seq)}", role)
    return actor, services.open_session(actor, "100.00")


def post(session: TradingSession) -> TradingSession:
    """Post the session the way the close register does (§1.3: one-way, stamped)."""
    session.state = SessionState.POSTED
    session.posted_by = session.opened_by
    session.posted_at = timezone.now()
    session.save()
    return session


def next_session_as(role: str = "CASHIER") -> tuple[User, TradingSession]:
    """Post whatever is open and open the next batch — the situation a return needs (§10.2)."""
    for session in TradingSession.objects.filter(state=SessionState.OPEN):
        post(session)
    return open_session_as(role)


def line(product: Product, qty: str = "1.000", **extra) -> dict:
    return {"product_id": product.pk, "qty": qty, **extra}


def cash(amount: Any, change: str | None = None) -> dict:
    tender = {"method": "CASH", "amount": amount}
    if change is not None:
        tender["change_due"] = change
    return tender


def make_customer(*, limit: str = "100.00", balance: str = "0.00") -> Customer:
    return Customer.objects.create(
        name=f"ACCOUNT {next(_seq)}",
        credit_enabled=True,
        credit_limit=Decimal(limit),
        credit_balance=Decimal(balance),
    )


def ring(actor: User, product: Product, qty: str, tenders: list[dict], customer: int | None = None):
    """Complete one sale and return its DTO; the cart shape is completion's contract (§3)."""
    cart: Any = (
        [line(product, qty)]
        if customer is None
        else {
            "customer": customer,
            "lines": [line(product, qty)],
        }
    )
    return services.complete_sale(actor, cart, tenders)


def broken(call, *args, **kwargs) -> BusinessRule:
    """Run a call expected to be refused as a business rule and return the refusal."""
    with pytest.raises(BusinessRule) as caught:
        call(*args, **kwargs)
    return caught.value


def rejected(call, *args, **kwargs) -> ValidationError:
    """Run a call expected to be refused as a field error and return the refusal."""
    with pytest.raises(ValidationError) as caught:
        call(*args, **kwargs)
    return caught.value


def return_sequence() -> int:
    """The `return` counter's stored value — what a refused return must leave untouched."""
    return NumberSequence.objects.get(name="return").next_value


def sale_of(dto) -> Sale:
    return Sale.objects.get(pk=dto.id)


def sale_line_of(dto, index: int = 0) -> SaleLine:
    return list(SaleLine.objects.filter(sale_id=dto.id).order_by("pk"))[index]


def posted_sale(
    *,
    price: str = "10.00",
    cost: str = "4.00",
    qty: str = "1.000",
    tenders: list[dict] | None = None,
    customer: Customer | None = None,
    kind: str = Product.Kind.STOCKED,
):
    """A completed sale, its session posted and a fresh session open: the return's situation."""
    cashier, _ = open_session_as()
    product = make_product(price=price, cost=cost, kind=kind)
    if kind == Product.Kind.STOCKED:
        stock(product, str(max(Decimal(qty), Decimal("20"))), cost)
    total = str(Decimal(price) * Decimal(qty))
    tenders = tenders or [cash(total)]
    cart: Any = (
        [line(product, qty)]
        if customer is None
        else {
            "customer": customer.pk,
            "lines": [line(product, qty)],
        }
    )
    dto = services.complete_sale(cashier, cart, tenders)
    _, current = next_session_as()
    return dto, current, product


def _run_two(work) -> tuple[list, list]:
    """Run two callables behind a barrier, each on its own connection; collect results."""
    results: list = [None] * 2
    failures: list = [None] * 2

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = work[index]()
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    barrier = threading.Barrier(2)
    threads = [threading.Thread(target=runner, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results, failures


# ------------------------------------------------------------------------------------ void (§4)


def test_a_void_restores_the_stock_at_the_cost_the_sale_captured():
    """§8 Void, PRD §9.4: the quantity comes back as a new layer at the line's captured cost."""
    actor, _ = open_session_as()
    product = make_product(price="10.00", cost="4.00")
    stock(product, "5", "4.00")
    dto = services.complete_sale(actor, [line(product, "2.000")], [cash("20.00")])
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("3.000")

    voided = services.void_sale(actor, sale_of(dto), "Rung the wrong product.")

    assert voided.kind == ReversalKind.VOID
    assert voided.number is None and voided.reference is None
    assert voided.refund_total == Decimal("20.00")
    assert Sale.objects.get(pk=dto.id).state == SaleState.VOIDED
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("5.000")

    restored = FifoLayer.objects.get(product=product, source_type=Source.SALE_VOID)
    assert (restored.qty_received, restored.qty_remaining, restored.unit_cost) == (
        Decimal("2.000"),
        Decimal("2.000"),
        Decimal("4.00"),
    )
    assert restored.source_id == voided.id

    movement = StockMovement.objects.get(product=product, source_type=Source.SALE_VOID)
    assert (movement.qty_delta, movement.source_id, movement.unit_cost) == (
        Decimal("2.000"),
        voided.id,
        Decimal("4.00"),
    )
    assert movement.on_hand_after == Decimal("5.000")

    reversed_line = ReversalLine.objects.get(reversal_id=voided.id)
    assert (reversed_line.qty, reversed_line.unit_cost, reversed_line.restock) == (
        Decimal("2.000"),
        Decimal("4.00"),
        True,
    )


def test_a_void_restores_a_line_spanning_layers_at_its_weighted_cost_not_todays():
    """§8 Void, spec §3/§9 S5: a line's cost is the average of the layers it took, and the void
    restores at that figure even after stock has been bought in at a different price."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "2", "1.00", hours_ago=2)
    stock(product, "1", "4.00", hours_ago=1)

    dto = services.complete_sale(actor, [line(product, "3.000")], [cash("30.00")])
    assert sale_line_of(dto).unit_cost == Decimal("2.00")  # (2 x 1.00 + 1 x 4.00) / 3

    stock(product, "10", "9.00")  # stock bought in after the sale, at another price
    services.void_sale(actor, sale_of(dto), "Wrong customer.")

    restored = FifoLayer.objects.get(product=product, source_type=Source.SALE_VOID)
    assert restored.unit_cost == Decimal("2.00")
    assert FifoLayer.objects.filter(product=product, unit_cost=Decimal("9.00")).count() == 1


def test_a_void_reverses_each_tender_by_the_money_it_left_in_the_till():
    """§8 Void: cash is refunded net of the change it produced; card and cash each get a line."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(
        actor,
        [line(product)],
        [{"method": "CARD", "amount": "6.00"}, cash("4.00")],
    )

    voided = services.void_sale(actor, sale_of(dto), "Customer changed their mind.")

    assert sorted((refund.method, refund.amount) for refund in voided.refunds) == [
        ("CARD", Decimal("6.00")),
        ("CASH", Decimal("4.00")),
    ]
    assert voided.refund_total == Decimal("10.00")
    assert RefundLine.objects.filter(reversal_id=voided.id).count() == 2
    # The sale keeps its tender lines: the reversal is a separate document (PRD §9.4).
    assert TenderLine.objects.filter(sale_id=dto.id).count() == 2


def test_a_cash_tender_is_refunded_net_of_the_change_it_gave_back():
    """PRD §9.4: the change was already handed over; refunding it again pays the customer twice."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("20.00", change="10.00")])

    voided = services.void_sale(actor, sale_of(dto), "Rang the wrong price.")

    refund = RefundLine.objects.get(reversal_id=voided.id)
    assert (refund.method, refund.amount) == ("CASH", Decimal("10.00"))
    assert voided.refund_total == Decimal("10.00")


def test_a_void_releases_credit_only_up_to_the_balance_and_pays_the_rest_in_cash():
    """§8 Void, PRD §9.4, customers PRD §2.4: 50 charged, 30 paid off ⇒ 20 credit, 30 cash."""
    manager, _ = open_session_as("MANAGER")
    customer = make_customer(limit="100.00")
    product = make_product(price="50.00")
    stock(product, "5")
    dto = services.complete_sale(
        manager,
        {"customer": customer.pk, "lines": [line(product)]},
        [{"method": "ON_ACCOUNT", "amount": "50.00"}],
    )
    record_payment(manager, customer.pk, "30.00", "CASH")
    assert Customer.objects.get(pk=customer.pk).credit_balance == Decimal("20.00")

    # Any role may void, so a cashier does it (PRD §9.2).
    till = make_user(f"void{next(_seq)}")
    voided = services.void_sale(till, sale_of(dto), "Goods returned at the counter.")

    assert Customer.objects.get(pk=customer.pk).credit_balance == Decimal("0.00")
    assert sorted((refund.method, refund.amount) for refund in voided.refunds) == [
        ("CASH", Decimal("30.00")),
        ("ON_ACCOUNT", Decimal("20.00")),
    ]
    forced = RefundLine.objects.get(reversal_id=voided.id, method="CASH")
    assert forced.note == NO_BALANCE
    assert voided.refund_total == Decimal("50.00")

    activity = CustomerAccountActivity.objects.get(
        customer_id=customer.pk, kind=ActivityKind.REVERSAL
    )
    assert (activity.amount, activity.balance_after) == (Decimal("20.00"), Decimal("0.00"))


def test_a_second_void_is_refused_and_writes_nothing():
    """§8 Void, PRD §9.2: void is final; there is no un-void and no second document."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])
    services.void_sale(actor, sale_of(dto), "Rung twice.")

    refusal = broken(services.void_sale, actor, sale_of(dto), "Again.")

    assert refusal.code == "already_voided"
    assert refusal.status_code == 409
    assert refusal.fields["sale"] == f"{dto.number:06d}"
    assert Reversal.objects.filter(original_sale_id=dto.id).count() == 1
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("5.000")


def test_a_void_on_a_posted_session_is_refused_and_names_return():
    """§8 Void scope, PRD §9.2: a posted sale offers Return, and the refusal says so."""
    actor, session = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])
    post(session)

    refusal = broken(services.void_sale, actor, sale_of(dto), "Too late to void.")

    assert refusal.code == "use_return"
    assert refusal.status_code == 409
    assert refusal.message == USE_RETURN
    assert refusal.fields["sale"] == f"{dto.number:06d}"
    assert Sale.objects.get(pk=dto.id).state == SaleState.COMPLETED
    assert Reversal.objects.count() == 0
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("4.000")


def test_a_void_is_audited_with_its_actor_reason_and_the_state_it_changed():
    """PRD "Data and audit": a void is a fact with an actor, a reason and the values involved."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])

    services.void_sale(actor, sale_of(dto), "Wrong product rung.")

    entry = SaleAuditEntry.objects.get(subject_id=dto.id, action="voided")
    assert (entry.field, entry.old_value, entry.new_value) == ("state", "COMPLETED", "VOIDED")
    assert entry.reason == "Wrong product rung."
    assert entry.actor_id == actor.pk


def test_a_void_needs_a_reason():
    """PRD §9.2: a reason is required; an empty one is a field error, not a business rule."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])

    refusal = rejected(services.void_sale, actor, sale_of(dto), "   ")

    assert "reason" in refusal.detail
    assert Sale.objects.get(pk=dto.id).state == SaleState.COMPLETED
    assert Reversal.objects.count() == 0


def test_a_void_writes_no_movement_for_a_non_stock_line():
    """PRD §10.5/§9.4: a non-stock line has no layers; the money is still reversed."""
    actor, _ = open_session_as()
    product = make_product(price="25.00", cost="9.50", kind=Product.Kind.NON_STOCK)
    dto = services.complete_sale(actor, [line(product)], [cash("25.00")])

    voided = services.void_sale(actor, sale_of(dto), "Service cancelled.")

    assert StockMovement.objects.filter(product=product).count() == 0
    assert FifoLayer.objects.filter(product=product).count() == 0
    reversed_line = ReversalLine.objects.get(reversal_id=voided.id)
    assert reversed_line.restock is True and reversed_line.qty == Decimal("1.000")
    assert voided.refund_total == Decimal("25.00")


def test_a_replayed_void_returns_the_first_reversal_and_reverses_once():
    """§8 Idempotency: a double submit returns the first document, not a second reversal."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])

    first = services.void_sale(actor, sale_of(dto), "Rung twice.", idempotency_key="void-1")
    again = services.void_sale(actor, sale_of(dto), "Rung twice.", idempotency_key="void-1")

    assert again.id == first.id
    assert Reversal.objects.filter(original_sale_id=dto.id).count() == 1
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("5.000")


# ---------------------------------------------------------------------------------- return (§5)


def test_a_return_posts_a_numbered_document_into_the_current_session():
    """§8 Return, PRD §10.5: a `RET-` document in the current session, referencing the sale."""
    manager, _ = open_session_as("MANAGER")
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(manager, [line(product, "2.000")], [cash("20.00")])
    _, current = next_session_as()

    returned = services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="One item came back.",
    )

    assert returned.kind == ReversalKind.RETURN
    assert returned.number == 1
    assert returned.reference == "RET-000001"
    assert returned.session_id == current.pk
    assert returned.session_reference == f"S-{current.number:06d}"
    assert returned.original_sale_id == dto.id
    assert returned.original_sale_reference == f"{dto.number:06d}"
    assert returned.approver_id == manager.pk
    assert returned.reason == "One item came back."
    assert Sale.objects.get(pk=dto.id).session_id != current.pk


def test_a_partial_return_is_cumulative_across_documents_and_ends_fully_returned():
    """§8 Return, PRD §10.2/§14: 4 sold, 2 returned in two documents, then over-return refused."""
    manager, _ = open_session_as("MANAGER")
    product = make_product(price="5.00")
    stock(product, "10", "2.00")
    dto = services.complete_sale(manager, [line(product, "4.000")], [cash("20.00")])
    _, current = next_session_as()
    sale_line_id = sale_line_of(dto).pk

    first = services.return_sale(
        manager, sale_of(dto), [{"line_id": sale_line_id, "qty": "2.000"}], reason="Two back."
    )
    assert first.refund_total == Decimal("10.00")
    assert services.return_state(sale_of(dto)) == ReturnState.PARTIALLY_RETURNED

    second = services.return_sale(
        manager, sale_of(dto), [{"line_id": sale_line_id, "qty": "2.000"}], reason="The rest."
    )
    assert second.refund_total == Decimal("10.00")
    assert services.return_state(sale_of(dto)) == ReturnState.RETURNED

    refusal = broken(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_id, "qty": "1.000"}],
        reason="One more.",
    )
    assert refusal.code == "over_return"
    assert refusal.status_code == 409
    assert refusal.fields["remaining"] == "0.000"
    assert Reversal.objects.filter(original_sale_id=dto.id).count() == 2
    assert Reversal.objects.filter(original_sale_id=dto.id, session=current).count() == 2


def test_returned_instalments_refund_the_line_to_the_cent():
    """§5 step 3: a 10.00 line sold as 3 pieces refunds 3.33 / 3.34 / 3.33 — to the cent."""
    manager, _ = open_session_as("MANAGER")
    product = make_product(price="4.00")
    stock(product, "10", "1.00")
    dto = services.complete_sale(
        manager,
        [line(product, "3.000", discount_amount="2.00")],
        [cash("10.00")],
    )
    assert sale_line_of(dto).line_total == Decimal("10.00")
    next_session_as()
    sale_line_id = sale_line_of(dto).pk

    refunds = [
        services.return_sale(
            manager, sale_of(dto), [{"line_id": sale_line_id, "qty": "1.000"}], reason="One back."
        ).refund_total
        for _ in range(3)
    ]

    # 10.00 x 1/3 = 3.33, x 2/3 = 6.67 (so the second is 3.34), x 3/3 = 10.00 (the third 3.33).
    assert refunds == [Decimal("3.33"), Decimal("3.34"), Decimal("3.33")]
    assert sum(refunds, Decimal("0.00")) == Decimal("10.00")


def test_over_return_is_refused_against_the_locked_remaining_quantity():
    """§8 Return, PRD §14: more than what is left is refused, naming what is left."""
    dto, _, _ = posted_sale(price="10.00", qty="2.000")
    manager = manager_actor()
    sale_line_id = sale_line_of(dto).pk

    refusal = broken(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_id, "qty": "3.000"}],
        reason="Three of two.",
    )

    assert refusal.code == "over_return"
    assert refusal.fields["line_id"] == sale_line_id
    assert refusal.fields["remaining"] == "2.000"
    assert refusal.fields["requested"] == "3.000"
    assert Reversal.objects.count() == 0


def test_the_suggested_split_rounds_half_up_and_gives_the_residual_to_the_largest_line():
    """§5 step 5: 3.00 of tenders 2.00/3.00/3.00 and a 3.00 return ⇒ 0.75, 1.12, 1.13."""
    manager, _ = open_session_as("MANAGER")
    product = make_product(price="4.00")
    stock(product, "10", "1.00")
    dto = services.complete_sale(
        manager,
        [line(product, "2.000")],
        [
            {"method": "CASH", "amount": "2.00"},
            {"method": "CARD", "amount": "3.00"},
            {"method": "CHEQUE", "amount": "3.00"},
        ],
    )
    next_session_as()
    sale_line_id = sale_line_of(dto).pk

    preview = services.return_preview(manager, sale_of(dto))
    assert preview.returnable_value == Decimal("8.00")
    assert [(refund.method, refund.amount) for refund in preview.suggested_refunds] == [
        ("CASH", Decimal("2.00")),
        ("CARD", Decimal("3.00")),
        ("CHEQUE", Decimal("3.00")),
    ]

    returned = services.return_sale(
        manager, sale_of(dto), [{"line_id": sale_line_id, "qty": "0.750"}], reason="Three back."
    )

    # 3.00 x 2/8 = 0.75; 3.00 x 3/8 = 1.125 -> 1.13 twice, one cent too many, so the residual
    # comes off the largest line — the first of the tied 3.00 tenders, not the first tender.
    assert returned.refund_total == Decimal("3.00")
    assert sorted((refund.method, refund.amount) for refund in returned.refunds) == [
        ("CARD", Decimal("1.12")),
        ("CASH", Decimal("0.75")),
        ("CHEQUE", Decimal("1.13")),
    ]
    assert sum((refund.amount for refund in returned.refunds), Decimal("0.00")) == Decimal("3.00")


def test_the_operator_may_re_allocate_the_refund_split():
    """§8 Return, PRD §10.4: the suggested split is a default; an explicit one is honoured."""
    dto, _, _ = posted_sale(
        price="10.00",
        qty="2.000",
        tenders=[
            {"method": "CARD", "amount": "10.00"},
            cash("10.00"),
        ],
    )
    manager = manager_actor()

    returned = services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        [{"method": "CASH", "amount": "10.00"}],
        reason="Refunded in cash at the customer's request.",
    )

    assert [(refund.method, refund.amount) for refund in returned.refunds] == [
        ("CASH", Decimal("10.00"))
    ]
    assert returned.refund_total == Decimal("10.00")


def test_refunds_must_equal_the_returned_value_and_a_mismatch_writes_nothing():
    """§8 Return, PRD §10.4: no change due and no over-refund; 422 and no document."""
    dto, _, _ = posted_sale(price="10.00", qty="2.000")
    manager = manager_actor()
    before = return_sequence()
    on_hand = Product.objects.get(pk=sale_line_of(dto).product_id).on_hand_qty

    refusal = broken(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        [{"method": "CASH", "amount": "9.99"}],
        reason="Short by a cent.",
    )

    assert refusal.code == "refund_mismatch"
    assert refusal.status_code == 422
    assert refusal.fields == {"refunds": "9.99", "returned_value": "10.00"}
    assert Reversal.objects.count() == 0
    assert return_sequence() == before
    assert Product.objects.get(pk=sale_line_of(dto).product_id).on_hand_qty == on_hand


def test_an_on_account_refund_is_capped_at_the_balance_and_the_rest_is_paid_in_cash():
    """§8 Return, PRD §10.4, customers PRD §2.4: no negative balance, the excess is cash."""
    manager, _ = open_session_as("MANAGER")
    customer = make_customer(limit="100.00")
    product = make_product(price="50.00")
    stock(product, "5")
    dto = services.complete_sale(
        manager,
        {"customer": customer.pk, "lines": [line(product)]},
        [{"method": "ON_ACCOUNT", "amount": "50.00"}],
    )
    _, current = next_session_as("MANAGER")
    record_payment(manager, customer.pk, "30.00", "CASH")

    returned = services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="Customer brought it back.",
    )

    assert Customer.objects.get(pk=customer.pk).credit_balance == Decimal("0.00")
    assert sorted((refund.method, refund.amount) for refund in returned.refunds) == [
        ("CASH", Decimal("30.00")),
        ("ON_ACCOUNT", Decimal("20.00")),
    ]
    forced = RefundLine.objects.get(reversal_id=returned.id, method="CASH")
    assert forced.note == NO_BALANCE
    assert returned.refund_total == Decimal("50.00")
    assert returned.session_id == current.pk


def test_a_restocked_line_creates_a_layer_at_the_original_cost():
    """§8 Return cost, PRD §10.5: the returned goods go back as a layer at the sale's cost."""
    dto, _, product = posted_sale(price="10.00", cost="4.00", qty="3.000")
    manager = manager_actor()
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("17.000")

    returned = services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "2.000", "restock": True}],
        reason="Two items back on the shelf.",
    )

    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("19.000")
    layer = FifoLayer.objects.get(product=product, source_type=Source.RETURN)
    assert (layer.qty_received, layer.unit_cost, layer.source_id) == (
        Decimal("2.000"),
        Decimal("4.00"),
        returned.id,
    )
    movement = StockMovement.objects.get(product=product, source_type=Source.RETURN)
    assert (movement.qty_delta, movement.unit_cost) == (Decimal("2.000"), Decimal("4.00"))


def test_an_unticked_line_is_refunded_and_moves_no_stock():
    """§8 Return cost, PRD §10.5: a damaged item comes back to the books, not to the shelf."""
    dto, _, product = posted_sale(price="10.00", cost="4.00", qty="3.000")
    manager = manager_actor()
    on_hand = Product.objects.get(pk=product.pk).on_hand_qty

    returned = services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000", "restock": False}],
        reason="Damaged — written off.",
    )

    assert Product.objects.get(pk=product.pk).on_hand_qty == on_hand
    assert StockMovement.objects.filter(product=product, source_type=Source.RETURN).count() == 0
    assert FifoLayer.objects.filter(product=product, source_type=Source.RETURN).count() == 0
    reversed_line = ReversalLine.objects.get(reversal_id=returned.id)
    assert (reversed_line.qty, reversed_line.restock) == (Decimal("1.000"), False)
    assert returned.refund_total == Decimal("10.00")


def test_a_return_of_a_non_stock_line_moves_no_stock():
    """PRD §10.5: non-stock lines reverse money only."""
    dto, _, product = posted_sale(
        price="25.00", cost="9.50", qty="1.000", kind=Product.Kind.NON_STOCK
    )
    manager = manager_actor()

    returned = services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="Service not performed.",
    )

    assert StockMovement.objects.filter(product=product).count() == 0
    assert FifoLayer.objects.filter(product=product).count() == 0
    assert returned.refund_total == Decimal("25.00")


def test_a_return_never_writes_to_the_original_sale():
    """§8 Return, PRD §10.5/§17: the posted sale is untouched; its state is derived."""
    dto, _, _product = posted_sale(price="10.00", qty="2.000")
    sale = sale_of(dto)
    before = {
        "state": sale.state,
        "total": sale.total,
        "subtotal": sale.subtotal,
        "tax_total": sale.tax_total,
        "tenders": sorted(TenderLine.objects.filter(sale=sale).values_list("method", "amount")),
        "lines": sorted(SaleLine.objects.filter(sale=sale).values_list("qty", "line_total")),
    }
    manager = manager_actor()

    services.return_sale(
        manager,
        sale,
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="One back.",
    )

    sale = sale_of(dto)
    assert {
        "state": sale.state,
        "total": sale.total,
        "subtotal": sale.subtotal,
        "tax_total": sale.tax_total,
        "tenders": sorted(TenderLine.objects.filter(sale=sale).values_list("method", "amount")),
        "lines": sorted(SaleLine.objects.filter(sale=sale).values_list("qty", "line_total")),
    } == before
    assert sale.state == SaleState.COMPLETED
    assert services.return_state(sale) == ReturnState.PARTIALLY_RETURNED


def test_a_return_is_audited_with_the_state_it_derived_and_the_value_refunded():
    """PRD "Data and audit": a return is posted with its actor, reason and amounts."""
    dto, _, _ = posted_sale(price="10.00", qty="2.000")
    manager = manager_actor()

    services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "2.000"}],
        reason="Both came back.",
    )

    rows = SaleAuditEntry.objects.filter(subject_id=dto.id, action="returned")
    assert {row.field: (row.old_value, row.new_value) for row in rows} == {
        "return_state": ("COMPLETED", "RETURNED"),
        "refund_total": (None, "20.00"),
    }
    assert {row.reason for row in rows} == {"Both came back."}
    assert {row.actor_id for row in rows} == {manager.pk}


def test_a_return_on_a_sale_in_the_open_session_is_refused_and_names_void():
    """§8 Return, PRD §10.2: a sale in the open session is voided, not returned."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])
    manager = make_user(f"manager{next(_seq)}", "MANAGER")

    refusal = broken(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="Wrong sale.",
    )

    assert refusal.code == "use_void"
    assert refusal.status_code == 409
    assert refusal.message == USE_VOID
    assert Reversal.objects.count() == 0


def test_a_return_with_no_open_session_is_refused_in_the_prds_return_wording():
    """§8 Return, PRD §10.2/§13: no session to post into, and the sentence names Return."""
    dto, current, _ = posted_sale(price="10.00")
    post(current)
    manager = make_user(f"manager{next(_seq)}", "MANAGER")

    refusal = broken(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="Nothing to post into.",
    )

    assert refusal.code == "no_open_session"
    assert refusal.status_code == 409
    assert refusal.message == NO_SESSION_FOR_RETURN
    assert Reversal.objects.count() == 0


def test_a_return_of_a_voided_sale_is_refused():
    """PRD §9.2/§10.2: the money is already back; a voided sale has nothing to return."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])
    services.void_sale(actor, sale_of(dto), "Rung twice.")
    manager = make_user(f"manager{next(_seq)}", "MANAGER")

    refusal = broken(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="Already voided.",
    )

    assert refusal.code == "already_voided"
    assert Reversal.objects.filter(original_sale_id=dto.id).count() == 1


def test_a_cashier_may_neither_preview_nor_return():
    """PRD "Users and permissions": returns are manager/admin only, because of the money."""
    dto, _, _ = posted_sale(price="10.00")
    cashier = make_user(f"cashier{next(_seq)}")

    with pytest.raises(PermissionDenied):
        services.return_preview(cashier, sale_of(dto))
    with pytest.raises(PermissionDenied):
        services.return_sale(
            cashier,
            sale_of(dto),
            [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
            reason="Not my call.",
        )
    assert Reversal.objects.count() == 0


def test_a_replayed_return_returns_the_first_document():
    """§8 Idempotency: a double submit returns the first return, not a second refund."""
    dto, _, product = posted_sale(price="10.00", qty="2.000")
    manager = manager_actor()
    on_hand = Product.objects.get(pk=product.pk).on_hand_qty
    selection = [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}]

    first = services.return_sale(
        manager, sale_of(dto), selection, reason="One back.", idempotency_key="ret-1"
    )
    again = services.return_sale(
        manager, sale_of(dto), selection, reason="One back.", idempotency_key="ret-1"
    )

    assert again.id == first.id
    assert again.reference == first.reference
    assert Reversal.objects.filter(original_sale_id=dto.id).count() == 1
    assert Product.objects.get(pk=product.pk).on_hand_qty == on_hand + Decimal("1.000")


def test_a_return_needs_a_reason_and_at_least_one_line():
    """PRD §10.2, §12: the reason is required and an empty selection is a field error."""
    dto, _, _ = posted_sale(price="10.00", qty="2.000")
    manager = manager_actor()
    sale_line_id = sale_line_of(dto).pk

    missing_reason = rejected(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_id, "qty": "1.000"}],
        reason="",
    )
    assert "reason" in missing_reason.detail

    nothing_selected = rejected(
        services.return_sale,
        manager,
        sale_of(dto),
        [{"line_id": sale_line_id, "qty": "0.000"}],
        reason="Nothing actually back.",
    )
    assert "lines" in nothing_selected.detail
    assert Reversal.objects.count() == 0


def test_a_caller_cannot_name_a_line_from_another_sale():
    """§5 step 2: the selection is checked against this sale's own lines."""
    first, _, _ = posted_sale(price="10.00")
    # The second sale is rung into the session the first one's return would post into, then that
    # session is posted and the next one opened — a second returnable sale, one batch later.
    other_product = make_product(price="10.00")
    stock(other_product, "5")
    second = services.complete_sale(
        make_user(f"till{next(_seq)}"), [line(other_product)], [cash("10.00")]
    )
    next_session_as()
    manager = manager_actor()

    refusal = rejected(
        services.return_sale,
        manager,
        sale_of(first),
        [{"line_id": sale_line_of(second).pk, "qty": "1.000"}],
        reason="Wrong line.",
    )

    assert "lines" in refusal.detail
    assert Reversal.objects.count() == 0


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_two_concurrent_returns_of_the_same_units_reverse_them_once():
    """§8 Return, PRD §10.5/§14: the lock refuses the second over-return; one unit comes back."""
    manager, _ = open_session_as("MANAGER")
    product = make_product(price="10.00", cost="4.00")
    stock(product, "5", "4.00")
    dto = services.complete_sale(manager, [line(product)], [cash("10.00")])
    next_session_as("MANAGER")
    sale_line_id = sale_line_of(dto).pk
    on_hand = Product.objects.get(pk=product.pk).on_hand_qty

    def take_one():
        return services.return_sale(
            manager,
            sale_of(dto),
            [{"line_id": sale_line_id, "qty": "1.000"}],
            reason="Returned at the counter.",
        )

    results, failures = _run_two([take_one, take_one])

    winners = [result for result in results if result is not None]
    refusals = [failure for failure in failures if failure is not None]
    assert len(winners) == 1, f"exactly one return must win the race: {refusals!r}"
    assert len(refusals) == 1
    assert isinstance(refusals[0], BusinessRule)
    assert refusals[0].code == "over_return"
    assert Reversal.objects.filter(original_sale_id=dto.id).count() == 1
    assert Product.objects.get(pk=product.pk).on_hand_qty == on_hand + Decimal("1.000")


# ------------------------------------------------------------------ preview and derived state


def test_the_preview_reports_sold_returned_and_remaining_per_line():
    """§8 Return, PRD §10.3: one row per line with the three quantities and the suggested split."""
    manager, _ = open_session_as("MANAGER")
    product = make_product(price="10.00")
    stock(product, "10", "4.00")
    dto = services.complete_sale(manager, [line(product, "3.000")], [cash("30.00")])
    _, current = next_session_as("MANAGER")

    preview = services.return_preview(manager, sale_of(dto))

    assert preview.sale_reference == f"{dto.number:06d}"
    assert preview.session_id == current.pk
    assert preview.session_reference == f"S-{current.number:06d}"
    (row,) = preview.lines
    assert (row.qty_sold, row.qty_returned, row.qty_remaining) == (
        Decimal("3.000"),
        Decimal("0.000"),
        Decimal("3.000"),
    )
    assert row.remaining_value == Decimal("30.00")
    assert row.unit_cost == Decimal("4.00")
    assert preview.returnable_value == Decimal("30.00")
    assert [(refund.method, refund.amount) for refund in preview.suggested_refunds] == [
        ("CASH", Decimal("30.00"))
    ]


def test_the_preview_narrows_after_a_partial_return_and_excludes_a_fully_returned_line():
    """PRD §10.3: "a line with nothing left to return is not selectable" — it reports zero."""
    manager, _ = open_session_as("MANAGER")
    first = make_product(price="10.00")
    stock(first, "10", "4.00")
    dto = services.complete_sale(manager, [line(first, "2.000")], [cash("20.00")])
    next_session_as("MANAGER")
    sale_line_id = sale_line_of(dto).pk
    services.return_sale(
        manager, sale_of(dto), [{"line_id": sale_line_id, "qty": "2.000"}], reason="Both back."
    )

    preview = services.return_preview(manager, sale_of(dto))

    (row,) = preview.lines
    assert (row.qty_sold, row.qty_returned, row.qty_remaining) == (
        Decimal("2.000"),
        Decimal("2.000"),
        Decimal("0.000"),
    )
    assert row.remaining_value == Decimal("0.00")
    assert preview.returnable_value == Decimal("0.00")
    assert preview.suggested_refunds == ()


def test_the_preview_refuses_a_sale_that_may_not_be_returned():
    """PRD §10.2: the preview answers the same eligibility the post does."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "5")
    dto = services.complete_sale(actor, [line(product)], [cash("10.00")])
    manager = make_user(f"manager{next(_seq)}", "MANAGER")

    refusal = broken(services.return_preview, manager, sale_of(dto))

    assert refusal.code == "use_void"


def test_return_state_reads_the_reversals():
    """§8 Return, D3: `VOIDED` overrides, then the three computed states, as the API spells them."""
    actor, _ = open_session_as()
    product = make_product(price="10.00")
    stock(product, "10", "4.00")
    dto = services.complete_sale(actor, [line(product, "2.000")], [cash("20.00")])
    sale = sale_of(dto)
    assert services.return_state(sale) == "COMPLETED"

    manager = make_user(f"manager{next(_seq)}", "MANAGER")
    next_session_as("MANAGER")
    services.return_sale(
        manager,
        sale,
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="One back.",
    )
    assert services.return_state(sale_of(dto)) == "PARTIALLY RETURNED"

    services.return_sale(
        manager,
        sale_of(dto),
        [{"line_id": sale_line_of(dto).pk, "qty": "1.000"}],
        reason="The other one.",
    )
    assert services.return_state(sale_of(dto)) == "RETURNED"

    other = make_user(f"till{next(_seq)}")
    remaining = make_product(price="10.00")
    stock(remaining, "5")
    voided_dto = services.complete_sale(other, [line(remaining)], [cash("10.00")])
    services.void_sale(other, sale_of(voided_dto), "Rung twice.")

    assert services.return_state(sale_of(voided_dto)) == "VOIDED"
