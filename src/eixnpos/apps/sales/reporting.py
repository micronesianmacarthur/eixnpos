"""The sales figures other apps read: session totals and the drawer's cash flow (§2.1).

`close` and `dashboard` never query a sales table; they call one of the functions here and
receive a DTO (README §2.1 rule 2, "Aggregates are owned by the data owner"). The grouping lives
in this module because "what is revenue" and "what is a cash refund" are Sales' questions; the
caller owns only what to do with the answer.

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
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db.models import Count, DecimalField, F, Sum, Value
from django.db.models.functions import Coalesce

from eixnpos.core.money import quantize_money

from .errors import session_reference
from .models import (
    RefundLine,
    Reversal,
    ReversalKind,
    Sale,
    SaleState,
    TenderLine,
    TenderMethod,
    TradingSession,
)

#: Zero at the money boundary, so a sum over no rows is still a 2dp `Decimal`.
ZERO = Decimal("0.00")

#: The output field every money `SUM` is coerced to.
MONEY = DecimalField(max_digits=12, decimal_places=2)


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
