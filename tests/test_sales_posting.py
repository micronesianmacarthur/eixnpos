"""The sales owner functions the close register calls: the post transition and its reporting.

`close` may call three things in `sales` (README §2.1): the session lock and post, and the two
reporting functions. The lock and the post are asserted here as state facts — the refusal a
posted session gets, the stamps and the audit row — and the reporting functions against one
fixture holding a void and a return posted into the session, because the arithmetic is the whole
reason they exist.

The two reporting views are deliberately different and both asserted:

- **takings** (`session_totals`) exclude a voided sale entirely, so the methods sum to
  `revenue = gross - void - return`;
- **cash flow** (`cash_flow_in_session`) reads the drawer: every cash tender in, every cash
  refund out, so a void nets to zero instead of looking short by its own value.
"""

import itertools
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status

from eixnpos.apps.sales import errors, reporting, services
from eixnpos.apps.sales.models import (
    RefundLine,
    Reversal,
    ReversalKind,
    Sale,
    SaleState,
    SessionState,
    TenderLine,
    TenderMethod,
    TradingSession,
    TradingSessionAuditEntry,
)
from eixnpos.core.errors import BusinessRule
from eixnpos.core.events import session_posted

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1)


def next_id() -> int:
    return next(_seq)


def make_actor(role: str = "CASHIER") -> User:
    username = f"poster{next_id()}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_session(**overrides) -> TradingSession:
    values = {
        "number": next_id(),
        "opened_by": make_actor(),
        "opening_float": Decimal("200.00"),
    }
    values.update(overrides)
    return TradingSession.objects.create(**values)


def make_sale(session: TradingSession, total: str, *, state: str = SaleState.COMPLETED) -> Sale:
    """A sale header; its money lives on the tenders, which is what the reporting reads."""
    amount = Decimal(total)
    return Sale.objects.create(
        number=next_id(),
        session=session,
        cashier=make_actor(),
        state=state,
        subtotal=amount,
        discount_total=Decimal("0.00"),
        tax_total=Decimal("0.00"),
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
    """A void or return posted into `session`, with one refund line per method."""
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


# ------------------------------------------------------------------------------- the post lock


def test_the_lock_returns_the_open_session():
    """§4 step 1: the owner takes the row lock; the caller never writes the SQL."""
    session = make_session()
    locked = services.lock_session_for_post(session)
    assert locked.pk == session.pk
    assert locked.state == SessionState.OPEN
    assert services.lock_session_for_post(session.pk).pk == session.pk


def test_the_lock_refuses_a_session_that_is_not_open():
    """§4 step 1: not `OPEN` is the same 409 `complete_sale()` answers after the post."""
    session = make_session()
    session.state = SessionState.POSTED
    session.posted_by = session.opened_by
    session.posted_at = timezone.now()
    session.save()

    with pytest.raises(BusinessRule) as refusal:
        services.lock_session_for_post(session)

    assert refusal.value.code == errors.SESSION_POSTED
    assert refusal.value.status_code == status.HTTP_409_CONFLICT


# ------------------------------------------------------------------------------- the post itself


def test_marking_a_session_posted_stamps_it_and_writes_the_audit_row():
    """§4 step 6, spec §3: `OPEN → POSTED` with who and when, on the row and in the trail."""
    session = make_session()
    actor = make_actor("MANAGER")
    at = timezone.now()

    posted = services.mark_session_posted(session, actor, at)

    stored = TradingSession.objects.get(pk=session.pk)
    assert posted.state == stored.state == SessionState.POSTED
    assert stored.posted_by_id == actor.pk
    assert stored.posted_at == at

    entry = TradingSessionAuditEntry.objects.get(subject=stored, action="posted", field="state")
    assert entry.actor_id == actor.pk
    assert (entry.old_value, entry.new_value) == ("OPEN", "POSTED")


def test_marking_a_posted_session_posted_again_is_refused():
    """§4: posting is final; a second close is the `session_posted` conflict, not a rewrite."""
    session = make_session()
    services.mark_session_posted(session, session.opened_by, timezone.now())

    with pytest.raises(BusinessRule) as refusal:
        services.mark_session_posted(session, session.opened_by, timezone.now())

    assert refusal.value.code == errors.SESSION_POSTED


def test_marking_a_session_posted_does_not_emit_the_event_itself():
    """§4 step 7: the register emits `session_posted` after the record is written, not Sales."""
    session = make_session()
    seen: list[object] = []

    def receiver(sender, session, **kwargs):
        seen.append(session)

    dispatch_uid = "tests.test_sales_posting.no_emit"
    session_posted.connect(receiver, weak=False, dispatch_uid=dispatch_uid)
    try:
        services.mark_session_posted(session, session.opened_by, timezone.now())
    finally:
        session_posted.disconnect(dispatch_uid=dispatch_uid)

    assert seen == []


# ------------------------------------------------------------------------------------ reporting


def reported_session() -> tuple[TradingSession, dict[str, Sale]]:
    """One session with a completed cash/card/on-account mix, one void and one return in it.

    Money, all in the session:
    - sale A 100.00 cash, no change            -> cash tender 100.00
    - sale B  60.00 cash, 40.00 change         -> cash tender 100.00, 60.00 stayed
    - sale C  40.00 card
    - sale D  25.00 on account
    - sale E  30.00 cash, voided               -> refund 30.00 out of the drawer
    - return of A: 15.00, 10.00 cash + 5.00 card
    """
    session = make_session()
    sales = {
        "A": make_sale(session, "100.00"),
        "B": make_sale(session, "60.00"),
        "C": make_sale(session, "40.00"),
        "D": make_sale(session, "25.00"),
        "E": make_sale(session, "30.00", state=SaleState.VOIDED),
    }
    add_tender(sales["A"], TenderMethod.CASH, "100.00")
    add_tender(sales["B"], TenderMethod.CASH, "100.00", change="40.00")
    add_tender(sales["C"], TenderMethod.CARD, "40.00")
    add_tender(sales["D"], TenderMethod.ON_ACCOUNT, "25.00")
    add_tender(sales["E"], TenderMethod.CASH, "30.00")
    add_reversal(session, sales["E"], ReversalKind.VOID, "30.00", {TenderMethod.CASH: "30.00"})
    add_reversal(
        session,
        sales["A"],
        ReversalKind.RETURN,
        "15.00",
        {TenderMethod.CASH: "10.00", TenderMethod.CARD: "5.00"},
    )
    return session, sales


def test_session_totals_counts_and_nets_a_void_and_a_return():
    """§2.1 `session_totals`: counts, gross, takings net of voids and returns, void and return."""
    session, _sales = reported_session()

    totals = reporting.session_totals(session)

    assert totals.reference == f"S-{session.number:06d}"
    assert totals.sales_count == 5
    assert totals.void_count == 1
    assert totals.return_count == 1
    assert totals.gross == Decimal("255.00")
    assert totals.void_total == Decimal("30.00")
    assert totals.return_total == Decimal("15.00")
    assert totals.revenue == Decimal("210.00")

    # A voided sale is not a taking at all: A 100 + B 60 cash, minus the 10.00 cash return.
    assert totals.net(TenderMethod.CASH) == Decimal("150.00")
    assert totals.takings[TenderMethod.CASH].tendered == Decimal("160.00")
    assert totals.takings[TenderMethod.CASH].refunded == Decimal("10.00")
    assert totals.net(TenderMethod.CARD) == Decimal("35.00")
    assert totals.net(TenderMethod.CHEQUE) == Decimal("0.00")
    assert totals.net(TenderMethod.ON_ACCOUNT) == Decimal("25.00")
    assert totals.on_account_count == 1


def test_the_methods_sum_to_revenue():
    """README §2.1, dashboard §2: every sale's tenders settle its total, so the rows reconcile."""
    session, _sales = reported_session()
    totals = reporting.session_totals(session)
    assert sum(row.net for row in totals.takings.values()) == totals.revenue


def test_cash_flow_reads_the_drawer_including_the_void_that_nets_to_zero():
    """§2: cash tenders in (a voided sale's tender was in the drawer) minus cash refunds out."""
    session, _sales = reported_session()

    flow = reporting.cash_flow_in_session(session)

    assert flow == {"tendered": Decimal("190.00"), "refunded": Decimal("40.00")}
    # The drawer view: float 200 + 190 in - 40 out = 350 expected.
    assert session.opening_float + flow["tendered"] - flow["refunded"] == Decimal("350.00")


def test_the_reporting_functions_take_a_session_id_too():
    """Dashboard §2 calls with an id; close calls with the row — both are supported."""
    session, _sales = reported_session()
    assert reporting.session_totals(session.pk) == reporting.session_totals(session)
    assert reporting.cash_flow_in_session(session.pk) == reporting.cash_flow_in_session(session)


def test_an_empty_session_reports_zeroes_not_nulls():
    """A session with no sales still answers 2dp zeroes, so the summary never renders `None`."""
    session = make_session()

    totals = reporting.session_totals(session)
    assert (totals.gross, totals.void_total, totals.return_total) == (
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    )
    assert totals.revenue == Decimal("0.00")
    assert set(totals.takings) == set(TenderMethod.values)
    assert all(row.net == Decimal("0.00") for row in totals.takings.values())
    assert reporting.cash_flow_in_session(session) == {
        "tendered": Decimal("0.00"),
        "refunded": Decimal("0.00"),
    }


def test_an_unknown_session_id_is_a_programming_error():
    """A reporting caller with a session id that does not exist has a bug, not bad input."""
    with pytest.raises(ValueError):
        reporting.session_totals(10_000_000)


def test_the_reversal_totals_follow_the_session_not_the_original_sale():
    """§2: a return is counted where it was posted; the sale it names may be another session's."""
    old = make_session()
    original = make_sale(old, "80.00")
    add_tender(original, TenderMethod.CASH, "80.00")
    old.state = SessionState.POSTED
    old.posted_by = old.opened_by
    old.posted_at = timezone.now()
    old.save()

    current = make_session()
    add_reversal(current, original, ReversalKind.RETURN, "20.00", {TenderMethod.CASH: "20.00"})

    flow = reporting.cash_flow_in_session(current)
    assert flow == {"tendered": Decimal("0.00"), "refunded": Decimal("20.00")}
    assert reporting.cash_flow_in_session(old) == {
        "tendered": Decimal("80.00"),
        "refunded": Decimal("0.00"),
    }
