"""The close register's service layer, proved against spec §7's rows (§2-§4 of close.md).

Every section here is one invariant from the spec's test table, plus the acceptance notes this
card was given: committing twice is a `409`, a failure after the record insert leaves the session
`OPEN` with no record and the attempt intact, a cash payment raises expected cash and a card one
does not, and the counted total is never adjusted towards the expected figure.

The blind count is asserted structurally, not by eyeballing one response: `AttemptView`'s fields
are enumerated and none may name the expected figure, the difference or the direction, so a later
field added "to help the screen" fails here before it can leak. Expected cash is asserted through
a real session holding a completed sale, a void, a return and two on-account payments — the walk
is arithmetic, and arithmetic is the whole reason the two owner functions exist.
"""

import itertools
from dataclasses import fields as dataclass_fields
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings.models import StoreSettings, TaxCategory
from eixnpos.apps.close import errors, services
from eixnpos.apps.close.models import (
    CloseAttempt,
    CloseAuditEntry,
    CloseRecord,
    CloseRecordLine,
    Denomination,
    Direction,
)
from eixnpos.apps.customers.models import Customer, CustomerPayment, PaymentMethod
from eixnpos.apps.inventory.models import Category, Product
from eixnpos.apps.sales import services as sales_services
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
from eixnpos.core.errors import BusinessRule
from eixnpos.core.events import session_posted

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1)


def next_id() -> int:
    return next(_seq)


def make_actor(role: str = "CASHIER") -> User:
    """A valid account; any role may run the register (PRD §Users and permissions)."""
    username = f"closer{next_id()}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_session(opening_float: str = "200.00", **overrides) -> TradingSession:
    values = {
        "number": next_id(),
        "opened_by": make_actor(),
        "opening_float": Decimal(opening_float),
    }
    values.update(overrides)
    return TradingSession.objects.create(**values)


def dto(session: TradingSession):
    """The session as the register receives it — `sales.services.SessionDTO`, never a model."""
    return sales_services.session_dto(session)


def denomination(label: str) -> Denomination:
    return Denomination.objects.get(label=label)


def counting(quantities: dict[str, int]) -> dict[int, int]:
    """`{"$20": 3}` → `{denomination_id: 3}`, the shape the sheet posts."""
    return {denomination(label).pk: qty for label, qty in quantities.items()}


def make_sale(
    session: TradingSession,
    total: str,
    *,
    state: str = SaleState.COMPLETED,
    tax_total: str = "0.00",
    discount_total: str = "0.00",
) -> Sale:
    amount = Decimal(total)
    tax = Decimal(tax_total)
    return Sale.objects.create(
        number=next_id(),
        session=session,
        cashier=make_actor(),
        state=state,
        subtotal=amount - tax,
        discount_total=Decimal(discount_total),
        tax_total=tax,
        total=amount,
    )


def add_tender(sale: Sale, method: str, amount: str, *, change: str | None = None) -> TenderLine:
    return TenderLine.objects.create(
        sale=sale,
        method=method,
        amount=Decimal(amount),
        cashier=sale.cashier,
        change_due=None if change is None else Decimal(change),
    )


def add_reversal(
    session: TradingSession,
    sale: Sale,
    kind: str,
    refund_total: str,
    refunds: dict[str, str],
) -> Reversal:
    reversal = Reversal.objects.create(
        kind=kind,
        number=next_id() if kind == ReversalKind.RETURN else None,
        original_sale=sale,
        session=session,
        reason="Fixture reversal.",
        actor=session.opened_by,
        refund_total=Decimal(refund_total),
    )
    for method, amount in refunds.items():
        RefundLine.objects.create(reversal=reversal, method=method, amount=Decimal(amount))
    return reversal


def add_line(
    sale: Sale,
    qty: str,
    unit_cost: str,
    *,
    price: str = "10.00",
    discount: str = "0.00",
    tax_rate: str = "0.00",
    category: Category | None = None,
) -> SaleLine:
    """One sale line at a chosen captured cost — the input `session_cogs` reads.

    `category` files the line's product in the close record's category summary; `tax_rate` is the
    rate the line snapshotted, which is the other input `session_breakdown` recomputes tax from.
    """
    number = next_id()
    tax_category = TaxCategory.objects.create(name=f"CLOSE LINE {number}")
    product = Product.objects.create(
        sku=f"close-{number}",
        name=f"CLOSE PRODUCT {number}",
        kind=Product.Kind.STOCKED,
        tax_category=tax_category,
        category=category,
        cost_price=Decimal(unit_cost),
        retail_price=Decimal("10.00"),
    )
    quantity = Decimal(qty)
    unit_price = Decimal(price)
    discount_amount = Decimal(discount)
    return SaleLine.objects.create(
        sale=sale,
        product=product,
        sku_snapshot=product.sku,
        name_snapshot=product.name,
        qty=quantity,
        unit_price=unit_price,
        discount_amount=discount_amount,
        line_total=quantity * unit_price - discount_amount,
        tax_category_id=tax_category.pk,
        tax_rate_applied=Decimal(tax_rate),
        unit_cost=Decimal(unit_cost),
    )


def make_customer_payment(method: str, amount: str) -> CustomerPayment:
    customer = Customer.objects.create(name=f"CUSTOMER {next_id()}")
    return CustomerPayment.objects.create(
        number=next_id(),
        customer=customer,
        amount=Decimal(amount),
        method=method,
        operator=make_actor(),
        balance_after=Decimal("0.00"),
    )


def session_with_cash_flow() -> TradingSession:
    """Opening float 200, cash in 170, cash out 40, cash on account 25 — expected cash 355.

    One completed cash sale (100), one voided cash sale (30 in, 30 refunded) and one return
    refunding 10 of a completed 40 sale. The void nets to zero in the drawer; the return does
    not. A card payment of 40 is written beside the cash one to prove the customers read ignores
    it (PRD §4.5, spec §2).
    """
    session = make_session("200.00")
    first = make_sale(session, "100.00")
    add_tender(first, TenderMethod.CASH, "100.00", change="0.00")
    voided = make_sale(session, "30.00", state=SaleState.VOIDED)
    add_tender(voided, TenderMethod.CASH, "30.00", change="0.00")
    add_reversal(session, voided, ReversalKind.VOID, "30.00", {TenderMethod.CASH: "30.00"})
    returned = make_sale(session, "40.00")
    add_tender(returned, TenderMethod.CASH, "40.00", change="0.00")
    add_reversal(session, returned, ReversalKind.RETURN, "10.00", {TenderMethod.CASH: "10.00"})
    make_customer_payment(PaymentMethod.CASH, "25.00")
    make_customer_payment(PaymentMethod.CARD, "40.00")
    return session


def counted_and_kept(session: TradingSession, actor: User, counted: dict[str, int], keep: str):
    """Walk an attempt to step 2 with a removal that satisfies the arithmetic."""
    session_view = dto(session)
    services.start_or_resume(session_view, actor)
    view = services.save_count(session_view, actor, counting(counted))
    target = view.counted_total - Decimal(keep)
    proposal = services.proposal_for(session_view, keep)
    removed = {line.denomination_id: line.qty for line in proposal}
    reached = sum(
        (Denomination.objects.get(pk=pk).value * qty for pk, qty in removed.items()),
        Decimal("0"),
    )
    assert reached == target, f"the fixture's proposal must reach {target}, reached {reached}"
    return services.save_removal(session_view, actor, Decimal(keep), removed)


def forbidden_attempt_fields() -> set[str]:
    """Every `AttemptView` field name — the blind test asserts none hints at expected cash."""
    return {field.name for field in dataclass_fields(services.AttemptView)}


# ---------------------------------------------------------------------------------- the attempt


def test_start_or_resume_creates_one_attempt_and_audits_started():
    actor = make_actor()
    session = dto(make_session())

    view = services.start_or_resume(session, actor)

    assert view.step == 1
    assert view.counted == {}
    assert view.counted_total == Decimal("0.00")
    assert view.opening_float == Decimal("200.00")
    assert view.keep_float == Decimal("200.00")  # prefilled from the opening float (PRD §3)
    assert view.started_by_id == actor.pk
    assert view.started_by_another_user is False
    (attempt,) = CloseAttempt.objects.all()
    assert attempt.session_id == session.id
    (audit,) = CloseAuditEntry.objects.all()
    assert audit.action == "started"
    assert audit.actor_id == actor.pk

    again = services.start_or_resume(session, actor)
    assert CloseAttempt.objects.count() == 1
    assert CloseAuditEntry.objects.filter(action="started").count() == 1
    assert again.started_at == view.started_at == attempt.updated_at


def test_a_second_user_sees_who_started_the_attempt_and_when():
    starter = make_actor("MANAGER")
    second = make_actor()
    session = dto(make_session())
    started = services.start_or_resume(session, starter)

    resumed = services.start_or_resume(session, second)

    assert resumed.started_by_id == starter.pk
    assert resumed.started_by == starter.display_name
    assert resumed.started_at == started.started_at
    assert resumed.started_by_another_user is True


def test_a_stale_attempt_is_discarded_on_the_next_read():
    actor = make_actor()
    session = dto(make_session())
    old = services.start_or_resume(session, actor)
    CloseAttempt.objects.filter(session_id=session.id).update(
        updated_at=timezone.now() - services.STALE_AFTER - timedelta(minutes=1)
    )

    fresh = services.start_or_resume(session, actor)

    assert CloseAttempt.objects.count() == 1
    assert fresh.started_at > old.started_at
    expired = CloseAuditEntry.objects.get(action="discarded")
    assert expired.reason == "Expired after 24 hours of inactivity."


def test_start_or_resume_refuses_a_posted_session():
    actor = make_actor()
    session = make_session()
    session.state = SessionState.POSTED
    session.posted_by = actor
    session.posted_at = timezone.now()
    session.save()

    with pytest.raises(BusinessRule) as caught:
        services.start_or_resume(dto(session), actor)

    assert caught.value.code == errors.SESSION_POSTED
    assert caught.value.status_code == 409


def test_discard_deletes_the_attempt_and_is_audited():
    actor = make_actor()
    session = dto(make_session())
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$20": 1}))

    services.discard(session, actor)

    assert not CloseAttempt.objects.exists()
    assert CloseAuditEntry.objects.filter(action="discarded").count() == 1
    # The session is untouched: it stays OPEN and sellable (PRD §8).
    row = TradingSession.objects.get(pk=session.id)
    assert row.state == SessionState.OPEN


def test_discard_without_an_attempt_is_404():
    session = dto(make_session())

    with pytest.raises(BusinessRule) as caught:
        services.discard(session, make_actor())

    assert caught.value.code == errors.ATTEMPT_NOT_FOUND
    assert caught.value.status_code == 404


# ------------------------------------------------------------------------------------- step 1


def test_step_1_is_blind():
    actor = make_actor()
    session = dto(make_session())

    view = services.save_count(session, actor, counting({"$100": 2, "$20": 1}))

    assert view.counted_total == Decimal("220.00")
    names = forbidden_attempt_fields()
    for forbidden in ("expected", "difference", "direction", "variance", "over_short"):
        assert not any(forbidden in name for name in names), (
            f"AttemptView leaks `{forbidden}` — steps 1 and 2 must stay blind"
        )


def test_step_1_treats_blank_as_zero_and_keeps_only_whole_quantities():
    actor = make_actor()
    session = dto(make_session())
    twenty = denomination("$20")

    view = services.save_count(session, actor, {twenty.pk: ""})
    assert view.counted_total == Decimal("0.00")
    assert view.counted.get(twenty.pk, 0) == 0

    view = services.save_count(session, actor, {twenty.pk: 3})
    assert view.counted == {twenty.pk: 3}
    assert view.counted_total == Decimal("60.00")

    with pytest.raises(ValidationError, match="whole numbers"):
        services.save_count(session, actor, {twenty.pk: 1.5})
    with pytest.raises(ValidationError, match="cannot be negative"):
        services.save_count(session, actor, {twenty.pk: -1})
    with pytest.raises(ValidationError, match="not in the configured set"):
        services.save_count(session, actor, {999_999: 1})
    with pytest.raises(ValidationError, match="quantity for each denomination"):
        services.save_count(session, actor, ["not", "a", "mapping"])


def test_step_1_reads_json_string_ids_and_quantities():
    """A JSON body arrives with string keys; the payload round-trip is the same count."""
    actor = make_actor()
    session = dto(make_session())
    twenty = denomination("$20")

    services.save_count(session, actor, {str(twenty.pk): "2"})
    attempt = CloseAttempt.objects.get(session_id=session.id)

    assert attempt.payload == {str(twenty.pk): 2, "removed": {}}
    resumed = services.start_or_resume(session, actor)
    assert resumed.counted == {twenty.pk: 2}


# ------------------------------------------------------------------------------------- step 2


def test_step_2_proposes_largest_denomination_first():
    actor = make_actor()
    session = dto(make_session("0.00"))
    services.start_or_resume(session, actor)
    quantities = {"$20": 5, "$10": 1, "$5": 1, "$1": 1, "50¢": 1, "25¢": 1}
    services.save_count(session, actor, counting(quantities))

    proposal = services.proposal_for(session, "20.00")

    labels = [line.label for line in proposal]
    assert labels == ["$20", "$10", "$5", "$1", "50¢", "25¢"]
    assert [line.qty for line in proposal] == [4, 1, 1, 1, 1, 1]
    assert sum((line.amount for line in proposal), Decimal("0")) == Decimal("96.75")


def test_step_2_saves_the_removal_and_the_float_to_keep():
    actor = make_actor()
    session = dto(make_session("200.00"))
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$100": 3, "$10": 1, "$5": 1}))

    view = services.save_removal(
        session,
        actor,
        Decimal("100.00"),
        counting({"$100": 2, "$10": 1, "$5": 1}),
    )

    assert view.step == 2
    assert view.counted_total == Decimal("315.00")
    assert view.removed_total == Decimal("215.00")
    assert view.kept_total == Decimal("100.00")
    assert view.removal_target == Decimal("215.00")
    assert view.keep_float == Decimal("100.00")
    attempt = CloseAttempt.objects.get(session_id=session.id)
    assert attempt.step == 2
    assert attempt.keep_float == Decimal("100.00")
    assert attempt.payload["removed"] == {
        str(denomination("$100").pk): 2,
        str(denomination("$10").pk): 1,
        str(denomination("$5").pk): 1,
    }


def test_step_2_refuses_over_removal_with_the_prds_sentence():
    actor = make_actor()
    session = dto(make_session("0.00"))
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$5": 2, "25¢": 2}))

    with pytest.raises(BusinessRule) as caught:
        services.save_removal(session, actor, Decimal("0.00"), counting({"$5": 3}))
    assert caught.value.code == errors.REMOVAL_EXCEEDS_COUNT
    assert caught.value.message == "You cannot remove more $5 bills than were counted."

    with pytest.raises(BusinessRule) as caught:
        services.save_removal(session, actor, Decimal("0.00"), counting({"25¢": 3}))
    assert caught.value.code == errors.REMOVAL_EXCEEDS_COUNT
    assert caught.value.message == "You cannot remove more 25¢ coins than were counted."


def test_step_2_refuses_keeping_more_than_was_counted():
    actor = make_actor()
    session = dto(make_session("0.00"))
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$10": 1}))

    with pytest.raises(BusinessRule) as caught:
        services.save_removal(session, actor, Decimal("20.00"), {})

    assert caught.value.code == errors.KEEP_EXCEEDS_COUNT
    assert caught.value.message == "You cannot keep more cash than was counted."


def test_step_2_refuses_a_removal_that_does_not_total():
    actor = make_actor()
    session = dto(make_session("0.00"))
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$20": 2}))

    with pytest.raises(BusinessRule) as caught:
        services.save_removal(session, actor, Decimal("5.00"), counting({"$20": 1}))

    assert caught.value.code == errors.REMOVAL_MISMATCH
    assert caught.value.message == "Removal must total 35.00 — 15.00 still unaccounted."
    assert caught.value.fields == {"target": "35.00", "remaining": "15.00"}


# ------------------------------------------------------------------------------------- step 3


def test_summary_is_the_first_place_expected_cash_appears():
    actor = make_actor()
    session = session_with_cash_flow()
    view = counted_and_kept(session, actor, {"$100": 3, "$50": 1, "$5": 1}, "100.00")

    summary = services.summary(dto(session))

    assert view.step == 2
    assert summary.opening_float == Decimal("200.00")
    assert summary.cash_tendered == Decimal("170.00")
    assert summary.cash_refunded == Decimal("40.00")
    assert summary.payments_received == Decimal("25.00")
    assert summary.payments_count == 1
    assert summary.expected_cash == Decimal("355.00")
    assert summary.counted_total == Decimal("355.00")
    assert summary.difference == Decimal("0.00")
    assert summary.direction == Direction.BALANCED

    takings = {row.method: row for row in summary.takings}
    assert takings[TenderMethod.CASH].net == Decimal("130.00")
    assert takings[TenderMethod.CASH].informational is False
    assert takings[TenderMethod.CARD].net == Decimal("0.00")
    assert takings[TenderMethod.CARD].informational is True
    assert takings[TenderMethod.ON_ACCOUNT].informational is True

    rows = {line.label: line for line in summary.denominations}
    assert len(summary.denominations) == 13  # the whole active set, zeros included
    assert rows["$100"].counted_qty == 3
    assert rows["$100"].removed_qty == 2
    assert rows["$100"].kept_qty == 1
    assert rows["$100"].kept_amount == Decimal("100.00")


def test_summary_before_the_removal_step_is_refused():
    actor = make_actor()
    session = dto(make_session())
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$20": 1}))

    with pytest.raises(BusinessRule) as caught:
        services.summary(session)

    assert caught.value.code == errors.STEP_NOT_REACHED
    assert caught.value.status_code == 409


def test_expected_cash_follows_the_cash_walk():
    """Voids and returns reduce it, cash payments raise it, non-cash is ignored (spec §7)."""
    session = session_with_cash_flow()

    walk = services.expected_cash(dto(session))

    assert walk.cash_tendered == Decimal("170.00")  # 100 + 30 voided + 40, each net of change
    assert walk.cash_refunded == Decimal("40.00")  # the void's 30 and the return's 10
    assert walk.payments_received == Decimal("25.00")  # the card 40 never entered the drawer
    assert walk.payments_count == 1
    assert walk.expected == Decimal("355.00")  # 200 + 170 - 40 + 25


def test_a_cash_payment_raises_expected_cash_and_a_card_payment_does_not():
    session = make_session("100.00")
    baseline = services.expected_cash(dto(session)).expected

    make_customer_payment(PaymentMethod.CARD, "40.00")
    assert services.expected_cash(dto(session)).expected == baseline

    make_customer_payment(PaymentMethod.CASH, "25.00")
    assert services.expected_cash(dto(session)).expected == baseline + Decimal("25.00")


# ------------------------------------------------------------------------------------ recount


def test_recount_returns_to_step_one_preserving_quantities_and_increments():
    actor = make_actor()
    session = dto(make_session("0.00"))
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$20": 3}))
    saved = services.save_removal(session, actor, Decimal("0.00"), counting({"$20": 3}))
    before = CloseAttempt.objects.get(session_id=session.id)
    payload, keep = before.payload, before.keep_float

    view = services.recount(session, actor)

    after = CloseAttempt.objects.get(session_id=session.id)
    assert view.step == 1
    assert view.recounts == 1
    assert view.counted == saved.counted
    assert after.payload == payload
    assert after.keep_float == keep
    assert after.recounts == 1
    assert after.step == 1
    with pytest.raises(BusinessRule) as caught:
        services.summary(session)
    assert caught.value.code == errors.STEP_NOT_REACHED


def test_saving_a_new_count_at_a_later_step_needs_a_recount():
    actor = make_actor()
    session = dto(make_session("0.00"))
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$20": 1}))
    services.save_removal(session, actor, Decimal("0.00"), counting({"$20": 1}))

    with pytest.raises(BusinessRule) as caught:
        services.save_count(session, actor, counting({"$20": 2}))

    assert caught.value.code == errors.RECOUNT_REQUIRED
    assert caught.value.status_code == 409


# ------------------------------------------------------------------------------------- commit


def test_commit_balanced_writes_the_record_posts_the_session_and_freezes():
    actor = make_actor("MANAGER")
    session = session_with_cash_flow()
    counted = {"$100": 3, "$50": 1, "$5": 1}
    counted_and_kept(session, actor, counted, "100.00")

    record = services.commit(dto(session), actor)

    assert record.session_id == session.id
    assert record.counted_total == Decimal("355.00")
    assert record.expected_cash == Decimal("355.00")
    assert record.difference == Decimal("0.00")
    assert record.direction == Direction.BALANCED
    assert record.reason is None
    assert record.recounts == 0
    assert record.kept_float == Decimal("100.00")
    assert record.opened_at == session.opened_at
    assert record.opened_by_id == session.opened_by_id
    assert record.closed_by_id == actor.pk
    assert record.cash_tendered == Decimal("170.00")
    assert record.cash_refunded == Decimal("40.00")
    assert record.payments_received == Decimal("25.00")

    posted = TradingSession.objects.get(pk=session.id)
    assert posted.state == SessionState.POSTED
    assert posted.posted_by_id == actor.pk
    assert posted.posted_at == record.closed_at
    assert not CloseAttempt.objects.exists()

    store = StoreSettings.objects.get()
    assert store.localisation_frozen_at is not None


def test_commit_snapshots_the_lines_and_the_denomination_set_version():
    actor = make_actor()
    session = make_session("0.00")
    counted_and_kept(session, actor, {"$100": 3, "$20": 2, "$50": 1}, "90.00")

    record = services.commit(dto(session), actor, reason="Fixture count.")

    lines = {line.label: line for line in CloseRecordLine.objects.filter(record=record)}
    assert len(lines) == Denomination.objects.filter(is_active=True).count()
    assert (lines["$100"].counted_qty, lines["$100"].removed_qty, lines["$100"].kept_qty) == (
        3,
        3,
        0,
    )
    assert (lines["$20"].counted_qty, lines["$20"].removed_qty, lines["$20"].kept_qty) == (
        2,
        0,
        2,
    )
    assert record.kept_float == Decimal("90.00")
    assert lines["$20"].value == Decimal("20.00")
    assert record.denomination_set_version == max(
        Denomination.objects.values_list("version", flat=True)
    )


# ------------------------------------------------------------- the costs the record freezes


def test_the_commit_freezes_the_sessions_cost_of_goods_sold():
    """close §7 "COGS frozen": the record carries the sum of `qty x unit_cost`, read at commit."""
    actor = make_actor("MANAGER")
    session = make_session("200.00")
    sale = make_sale(session, "30.00")
    add_tender(sale, TenderMethod.CASH, "30.00", change="0.00")
    add_line(sale, "2.000", "4.00")  # 8.00
    add_line(sale, "1.000", "1.50")  # 1.50
    counted_and_kept(session, actor, {"$100": 2, "$20": 1, "$10": 1}, "200.00")

    record = services.commit(dto(session), actor)

    assert record.direction == Direction.BALANCED
    assert record.cogs == Decimal("9.50")
    # Frozen, not a live read: the row is what the report prints, before and after anything else.
    assert CloseRecord.objects.get(pk=record.pk).cogs == Decimal("9.50")


def test_a_closed_session_that_sold_nothing_carries_zero_not_null():
    """close §1: `0.00` is a closed session that sold nothing; `NULL` is "before the column"."""
    actor = make_actor()
    session = make_session("200.00")
    counted_and_kept(session, actor, {"$100": 2}, "200.00")

    record = services.commit(dto(session), actor)

    assert record.cogs == Decimal("0.00")
    assert record.cogs is not None


def test_the_frozen_cogs_is_net_of_a_return_posted_in_the_session():
    """close §7 "COGS frozen": a return takes back the cost of the goods it took back."""
    actor = make_actor("MANAGER")
    session = make_session("200.00")
    sale = make_sale(session, "20.00")
    add_tender(sale, TenderMethod.CASH, "20.00", change="0.00")
    line = add_line(sale, "2.000", "5.00")  # 10.00 for two units
    reversal = add_reversal(
        session, sale, ReversalKind.RETURN, "10.00", {TenderMethod.CASH: "10.00"}
    )
    ReversalLine.objects.create(
        reversal=reversal,
        sale_line=line,
        qty=Decimal("1.000"),
        unit_cost=Decimal("5.00"),
        restock=True,
    )
    counted_and_kept(session, actor, {"$100": 2, "$10": 1}, "200.00")

    record = services.commit(dto(session), actor)

    assert record.direction == Direction.BALANCED
    assert record.cogs == Decimal("5.00")  # one unit at 5.00 stays with the customer


def test_the_commit_freezes_the_activity_tax_and_category_block():
    """close §7 "Activity and tax figures" + "Category summary": the record's ADR 0037 block."""
    actor = make_actor("MANAGER")
    session = make_session("200.00")
    beverages = Category.objects.create(name="BEVERAGES")
    food = Category.objects.create(name="FOOD")

    kept = make_sale(session, "22.00", tax_total="2.00")
    add_tender(kept, TenderMethod.CASH, "22.00", change="0.00")
    add_line(
        kept, "2.000", "3.00", price="11.00", tax_rate="10.00", category=beverages
    )  # 22.00, 2.00 of it tax, 6.00 of cost
    voided = make_sale(
        session, "9.00", state=SaleState.VOIDED, tax_total="0.82", discount_total="2.00"
    )
    voided_line = add_line(
        voided,
        "1.000",
        "5.00",
        price="11.00",
        discount="2.00",
        tax_rate="10.00",
        category=beverages,
    )  # 9.00, 0.82 of it tax — then voided
    reversal = add_reversal(session, voided, ReversalKind.VOID, "9.00", {TenderMethod.CASH: "9.00"})
    ReversalLine.objects.create(
        reversal=reversal,
        sale_line=voided_line,
        qty=Decimal("1.000"),
        unit_cost=Decimal("5.00"),
        restock=True,
    )
    other = make_sale(session, "9.50", tax_total="0.86", discount_total="1.50")
    add_tender(other, TenderMethod.CASH, "9.50", change="0.00")
    add_line(
        other,
        "1.000",
        "4.00",
        price="11.00",
        discount="1.50",
        tax_rate="10.00",
        category=food,
    )  # 9.50, 0.86 of it tax, 4.00 of cost
    counted_and_kept(session, actor, {"$100": 2}, "100.00")

    record = services.commit(dto(session), actor, reason="Fixture count.")

    assert (record.sales_count, record.void_count, record.return_count) == (3, 1, 0)
    # 2.00 on the kept sale plus 0.86 on the last; the void's 0.82 in and out cancel.
    assert record.tax_included == Decimal("2.86")
    # 1.50 on the surviving sale; the voided sale's 2.00 was given back with it.
    assert record.discount_total == Decimal("1.50")
    assert record.categories == [
        {
            "name": "BEVERAGES",
            "units": "2.000",
            "net_sales": "20.00",
            "cogs": "6.00",
            "gross_profit": "14.00",
        },
        {
            "name": "FOOD",
            "units": "1.000",
            "net_sales": "8.64",
            "cogs": "4.00",
            "gross_profit": "4.64",
        },
    ]
    # The total is the sum of the frozen rows, so page 1 and page 2 agree to the cent (K13).
    assert record.cogs == Decimal("10.00")
    assert sum(Decimal(row["cogs"]) for row in record.categories) == record.cogs


def test_the_commit_freezes_the_return_count_and_the_tax_a_return_took_back():
    """close §7 "Activity and tax figures": a return is counted and its tax leaves the session."""
    actor = make_actor("MANAGER")
    session = make_session("200.00")
    beverages = Category.objects.create(name="BEVERAGES")
    sale = make_sale(session, "22.00", tax_total="2.00")
    line = add_line(sale, "2.000", "3.00", price="11.00", tax_rate="10.00", category=beverages)
    reversal = add_reversal(
        session, sale, ReversalKind.RETURN, "11.00", {TenderMethod.CASH: "11.00"}
    )
    ReversalLine.objects.create(
        reversal=reversal,
        sale_line=line,
        qty=Decimal("1.000"),
        unit_cost=Decimal("3.00"),
        restock=True,
    )
    counted_and_kept(session, actor, {"$100": 2}, "100.00")

    record = services.commit(dto(session), actor, reason="Fixture count.")

    assert (record.sales_count, record.void_count, record.return_count) == (1, 0, 1)
    # Half the line comes back: 11.00 of the 22.00 carries 1.00 of tax at 10%.
    assert record.tax_included == Decimal("1.00")
    assert record.categories == [
        {
            "name": "BEVERAGES",
            "units": "1.000",
            "net_sales": "10.00",
            "cogs": "3.00",
            "gross_profit": "7.00",
        }
    ]
    assert record.cogs == Decimal("3.00")


def test_the_records_cogs_is_the_sum_of_its_frozen_category_figures():
    """close §7 "COGS rounding", K13: each category rounds once and the record adds the rows up."""
    actor = make_actor("MANAGER")
    session = make_session("200.00")
    beverages = Category.objects.create(name="BEVERAGES")
    snacks = Category.objects.create(name="SNACKS")
    sale = make_sale(session, "0.04")
    for _ in range(3):
        # Every line costs exactly 0.005; the category's 0.015 rounds once to 0.02.
        add_line(sale, "0.500", "0.01", price="0.02", category=beverages)
    add_line(sale, "0.500", "0.01", price="0.02", category=snacks)  # 0.005 rounds to 0.01
    counted_and_kept(session, actor, {"$100": 2}, "100.00")

    record = services.commit(dto(session), actor, reason="Fixture count.")

    rows = {row["name"]: row["cogs"] for row in record.categories}
    assert rows == {"BEVERAGES": "0.02", "SNACKS": "0.01"}
    # One whole-session rounding would answer 0.02 and leave the rows a cent short.
    assert record.cogs == Decimal("0.03")
    assert sum(Decimal(value) for value in rows.values()) == record.cogs


@pytest.mark.parametrize(
    ("counted", "keep", "difference", "direction"),
    [
        ({"$100": 3, "$50": 1}, "100.00", Decimal("-5.00"), Direction.SHORT),
        ({"$100": 3, "$50": 1, "$10": 1}, "100.00", Decimal("5.00"), Direction.OVER),
    ],
)
def test_a_discrepancy_with_a_reason_commits_with_the_signed_difference(
    counted: dict[str, int], keep: str, difference: Decimal, direction: str
):
    actor = make_actor()
    session = session_with_cash_flow()
    counted_and_kept(session, actor, counted, keep)

    record = services.commit(dto(session), actor, reason="  Recounted twice.  ")

    assert record.difference == difference
    assert record.direction == direction
    assert record.reason == "Recounted twice."
    assert record.counted_total != record.expected_cash  # never adjusted to match (PRD §10)


def test_a_discrepancy_without_a_reason_is_422_and_writes_nothing():
    actor = make_actor()
    session = session_with_cash_flow()
    counted_and_kept(session, actor, {"$100": 3, "$50": 1}, "100.00")

    for reason in (None, "   ", "x" * (errors.REASON_MAX_LENGTH + 1)):
        with pytest.raises(BusinessRule) as caught:
            services.commit(dto(session), actor, reason=reason)
        assert caught.value.code == errors.REASON_REQUIRED
        assert caught.value.status_code == 422

    assert TradingSession.objects.get(pk=session.id).state == SessionState.OPEN
    assert not CloseRecord.objects.exists()
    assert CloseAttempt.objects.filter(session_id=session.id).exists()


def test_commit_twice_is_409():
    actor = make_actor()
    session = session_with_cash_flow()
    counted_and_kept(session, actor, {"$100": 3, "$50": 1, "$5": 1}, "100.00")
    services.commit(dto(session), actor)

    with pytest.raises(BusinessRule) as caught:
        services.commit(dto(session), actor)

    assert caught.value.code == errors.SESSION_POSTED
    assert caught.value.status_code == 409
    assert CloseRecord.objects.count() == 1


def test_commit_replays_with_the_same_idempotency_key_and_refuses_a_reused_one():
    actor = make_actor()
    session = session_with_cash_flow()
    counted_and_kept(session, actor, {"$100": 3, "$50": 1, "$5": 1}, "100.00")

    first = services.commit(dto(session), actor, idempotency_key="close-1")
    replay = services.commit(dto(session), actor, idempotency_key="close-1")

    assert replay.pk == first.pk
    assert CloseRecord.objects.count() == 1
    with pytest.raises(BusinessRule) as caught:
        services.commit(dto(session), actor, reason="different body", idempotency_key="close-1")
    assert caught.value.code == "idempotency_key_reused"
    assert caught.value.status_code == 409


def test_commit_requires_the_removal_step():
    actor = make_actor()
    session = dto(make_session())
    services.start_or_resume(session, actor)
    services.save_count(session, actor, counting({"$20": 1}))

    with pytest.raises(BusinessRule) as caught:
        services.commit(session, actor)

    assert caught.value.code == errors.STEP_NOT_REACHED


def test_the_event_is_emitted_after_the_session_is_stamped():
    """Spec §4 step 7: `posted_by`/`posted_at` are set before the signal leaves the transaction."""
    actor = make_actor()
    session = session_with_cash_flow()
    counted_and_kept(session, actor, {"$100": 3, "$50": 1, "$5": 1}, "100.00")
    seen: dict[str, object] = {}

    def capture(sender, session, **kwargs):
        seen["state"] = session.state
        seen["posted_by"] = session.posted_by_id
        seen["posted_at"] = session.posted_at

    session_posted.connect(capture, weak=False, dispatch_uid="t-11b1724e-capture")
    try:
        services.commit(dto(session), actor)
    finally:
        session_posted.disconnect(dispatch_uid="t-11b1724e-capture")

    assert seen["state"] == SessionState.POSTED
    assert seen["posted_by"] == actor.pk
    assert seen["posted_at"] is not None


def test_commit_rolls_back_everything_when_a_failure_follows_the_record_insert():
    """A receiver that raises after the record exists must leave no trace of the close."""
    actor = make_actor()
    session = session_with_cash_flow()
    counted_and_kept(session, actor, {"$100": 3, "$50": 1, "$5": 1}, "100.00")

    def explode(sender, session, **kwargs):
        raise RuntimeError("a listener failed after the insert")

    session_posted.connect(explode, weak=False, dispatch_uid="t-11b1724e-explode")
    try:
        with pytest.raises(RuntimeError, match="a listener failed"):
            services.commit(dto(session), actor)
    finally:
        session_posted.disconnect(dispatch_uid="t-11b1724e-explode")

    posted = TradingSession.objects.get(pk=session.id)
    assert posted.state == SessionState.OPEN
    assert posted.posted_at is None
    assert not CloseRecord.objects.exists()
    assert CloseRecordLine.objects.count() == 0
    assert CloseAttempt.objects.filter(session_id=session.id).exists()
    assert StoreSettings.objects.get().localisation_frozen_at is None

    # The attempt survived intact, so the operator can close for real.
    record = services.commit(dto(session), actor)
    assert record.counted_total == Decimal("355.00")


def test_the_commit_is_audited_with_the_figures():
    actor = make_actor()
    session = session_with_cash_flow()
    counted_and_kept(session, actor, {"$100": 3, "$50": 1, "$5": 1}, "100.00")

    services.commit(dto(session), actor)

    actions = set(CloseAuditEntry.objects.values_list("action", flat=True))
    assert actions == {"started", "committed"}
    committed = {
        entry.field: entry.new_value for entry in CloseAuditEntry.objects.filter(action="committed")
    }
    assert committed["counted_total"] == "355.00"
    assert committed["expected_cash"] == "355.00"
    assert committed["difference"] == "0.00"
    assert committed["direction"] == Direction.BALANCED
