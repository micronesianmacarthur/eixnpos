"""The Sales Manager ledger: the one read model over the sales tables (sales-manager §4-§5).

This module owns every query the read-only surface makes — the row union and its totals, the two
detail documents, the receipt's sale lookup and the customer's purchase history — so the views
have nothing to do but parse parameters and shape a response. It writes nothing: no model here is
created, changed or deleted, and the surface exposes no method that could (`§1`, PRD §"Data and
audit requirements").

Three mechanism corrections this branch makes to §4's sketches, all recorded in the commit body:

* **MySQL, not Postgres.** The totals use ``SUM(CASE WHEN …)`` because MySQL has no aggregate
  ``FILTER``; the union is still one statement, so ``ORDER BY … LIMIT/OFFSET`` applies to the
  merged set (decision D2, S2).
* **The columns are §1's.** §4.1's sample SQL predates the tables: a sale's number is
  ``Sale.number`` (not ``sale_number``), a return's is ``Reversal.number`` on ``Reversal.at``
  (not ``return_number``/``posted_at``), the poster is ``Reversal.actor`` (not ``posted_by_id``),
  and a reversal line points at ``sale_line`` (not ``sale_id``).
* **The rows are projected narrow.** The page SQL returns only kind, id, the number, the time, the
  total, the stored sale state, the session and the two party ids; the derived return state, the
  returned value, names and payment methods are read back through the ORM for the page only. That
  is what lets each branch stay a single-table scan and start from `completed_at`/`at` (§4.4).

A row's ``state`` is a sale's derived badge (`D3`) or, for a return document, the literal
``RETURN`` the badge shows — a vocabulary `sales.models.ReturnState` deliberately does not own,
because a return is not one of the four states a sale can be in.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.db import connection
from django.db.models import Count, Sum
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings.services import shop_day_bounds
from eixnpos.core.money import quantize_money
from eixnpos.core.pagination import DEFAULT_PAGE_SIZE, page_params

from .errors import return_reference, sale_reference, session_reference
from .models import (
    RefundLine,
    ReturnState,
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleLine,
    SaleState,
    TenderLine,
    TenderMethod,
)

#: The row's two kinds, and the two sorts the table offers besides the default.
SALE_KIND = "SALE"
RETURN_KIND = "RETURN"
#: A return document's own badge; a sale's badge is the derived `ReturnState` (`D3`).
RETURN_BADGE = "RETURN"

SORT_OCCURRED = "occurred_at"
SORT_NUMBER = "number"
SORT_TOTAL = "total"
SORT_CUSTOMER = "customer"
SORTS = (SORT_OCCURRED, SORT_NUMBER, SORT_TOTAL, SORT_CUSTOMER)

WALK_IN = "WALK_IN"

#: Zero at the money boundary, so a sum of nothing is still a 2dp `Decimal`.
ZERO = Decimal("0.00")

#: What the state filter accepts; the values are `ReturnState`'s own spellings.
STATE_ALL = "ALL"

#: A term that carries digits is matched on the number; one without cannot match anything.
_DIGITS = re.compile(r"\D")


# ------------------------------------------------------------------------------- the parameters


@dataclass(frozen=True, slots=True)
class Filters:
    """The ledger's filters, parsed once and read by both the page and the totals (§4.2).

    ``number`` is the digits extracted from ``q``; ``start``/``end`` are the half-open UTC bounds
    of the requested shop-local day or range; ``customer`` and ``walk_in`` are the two halves of
    the customer filter, and ``kind`` narrows the union to one side. ``no_match`` is the honest
    answer to a search term with no digits in it: an empty result, never a scan.
    """

    number: int | None = None
    session: int | None = None
    start: datetime | None = None
    end: datetime | None = None
    payment: str | None = None
    state: str | None = None
    customer: int | None = None
    walk_in: bool = False
    cashier: int | None = None
    kind: str | None = None
    no_match: bool = False


def parse(query: Mapping[str, Any]) -> tuple[Filters, str]:
    """Read the query string into `Filters` and the validated sort (§5.1).

    A value that cannot be read is the API's 400 field error, not a quietly ignored filter: a
    screen that sends ``date=06/12`` must be told, because silently listing everything hides the
    bug behind a plausible page.
    """
    term = _text(query, "q")
    digits = _DIGITS.sub("", term)
    day = _date_filter(_text(query, "date"), "date")
    date_from = _date_filter(_text(query, "date_from"), "date_from")
    date_to = _date_filter(_text(query, "date_to"), "date_to")
    if day is not None and (date_from is not None or date_to is not None):
        raise _field_error("date", "Choose a single date or a date range, not both.")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise _field_error("date_to", "The end of the range is before its start.")

    start: datetime | None = None
    end: datetime | None = None
    if day is not None:
        start, end = shop_day_bounds(day)
    else:
        if date_from is not None:
            start = shop_day_bounds(date_from)[0]
        if date_to is not None:
            end = shop_day_bounds(date_to)[1]

    customer_raw = _text(query, "customer")
    walk_in = customer_raw.upper().replace("-", "_") == WALK_IN
    filters = Filters(
        number=int(digits) if digits else None,
        session=_int_filter(_text(query, "session"), "session"),
        start=start,
        end=end,
        payment=_payment_filter(_text(query, "payment")),
        state=_state_filter(_text(query, "state")),
        customer=None if walk_in else _int_filter(customer_raw, "customer"),
        walk_in=walk_in,
        cashier=_int_filter(_text(query, "cashier"), "cashier"),
        kind=_kind_filter(_text(query, "type")),
        no_match=bool(term) and not digits,
    )
    return filters, _sort_filter(_text(query, "sort"))


# ------------------------------------------------------------------------------------ the rows


@dataclass(frozen=True, slots=True)
class SessionRef:
    """A session as a row or a document names it: the public number and the state badge."""

    ref: str
    state: str


@dataclass(frozen=True, slots=True)
class LedgerRow:
    """One line of the list: a sale (with its derived badge) or a return document (§5.1)."""

    kind: str
    number: str
    occurred_at: datetime
    session: SessionRef
    customer: str | None
    cashier: str
    payments: tuple[str, ...]
    total: Decimal
    state: str
    returned_value: Decimal | None
    original_sale: str | None


@dataclass(frozen=True, slots=True)
class LedgerTotals:
    """The footer's four figures over the whole filtered set, never the visible page (§4.3)."""

    sales: int
    gross: Decimal
    returns: int
    return_total: Decimal


@dataclass(frozen=True, slots=True)
class LedgerPage:
    """One page of the list with its footer totals, in the shared §6 pagination shape."""

    count: int
    page: int
    page_size: int
    pages: int
    totals: LedgerTotals
    results: tuple[LedgerRow, ...]


def rows(query: Mapping[str, Any]) -> LedgerPage:
    """One page of the ledger: the union's page, its count and its footer (§5.1)."""
    filters, sort = parse(query)
    page, page_size = page_params(query.get("page"), query.get("page_size"))
    totals = _totals(filters)
    count = totals.sales + totals.returns
    if filters.no_match or count == 0:
        return LedgerPage(
            count=count,
            page=page,
            page_size=page_size,
            pages=_pages(count, page_size),
            totals=totals,
            results=(),
        )
    raw = _page_rows(filters, sort, (page - 1) * page_size, page_size)
    return LedgerPage(
        count=count,
        page=page,
        page_size=page_size,
        pages=_pages(count, page_size),
        totals=totals,
        results=_shape_rows(raw),
    )


# ------------------------------------------------------------------------------ the sale detail


@dataclass(frozen=True, slots=True)
class SaleDetailLine:
    """One line of a past sale, with how much of it has already come back (§5.2)."""

    id: int
    product_id: int
    sku: str
    name: str
    qty: Decimal
    unit_price: Decimal
    discount: Decimal
    line_total: Decimal
    returned_qty: Decimal


@dataclass(frozen=True, slots=True)
class SaleDetailTender:
    """One payment of the sale: how much, how, when, by whom and the change it produced."""

    id: int
    method: str
    amount: Decimal
    at: datetime
    cashier: str
    change_due: Decimal | None


@dataclass(frozen=True, slots=True)
class SaleDetailReversal:
    """One return against the sale: its number, when, how much and who posted it."""

    number: str
    posted_at: datetime
    amount: Decimal
    actor: str


@dataclass(frozen=True, slots=True)
class VoidMarker:
    """The void record a voided sale shows: when, by whom and why (§5.2)."""

    at: datetime
    by: str
    reason: str


@dataclass(frozen=True, slots=True)
class SaleDetail:
    """A sale as the drawer renders it: header, lines, tenders, reversals and void marker."""

    number: str
    state: str
    occurred_at: datetime
    session: SessionRef
    cashier: str
    customer: str | None
    lines: tuple[SaleDetailLine, ...]
    tenders: tuple[SaleDetailTender, ...]
    reversals: tuple[SaleDetailReversal, ...]
    void: VoidMarker | None


def sale_detail(number: Any) -> SaleDetail:
    """One sale by its printed number, or `Sale.DoesNotExist` for the view's 404 (§5.2)."""
    from .services import get_sale, return_state

    sale = get_sale(number)
    returned = _returned_quantities(sale.pk)
    reversals = list(
        Reversal.objects.filter(original_sale=sale, kind=ReversalKind.RETURN)
        .select_related("actor")
        .order_by("at", "pk")
    )
    void = (
        Reversal.objects.filter(original_sale=sale, kind=ReversalKind.VOID)
        .select_related("actor")
        .order_by("pk")
        .first()
    )
    return SaleDetail(
        number=sale_reference(sale.number),
        state=return_state(sale),
        occurred_at=sale.completed_at,
        session=SessionRef(ref=session_reference(sale.session), state=sale.session.state),
        cashier=sale.cashier.display_name,
        customer=None if sale.customer_id is None else sale.customer.name,
        lines=tuple(
            SaleDetailLine(
                id=line.pk,
                product_id=line.product_id,
                sku=line.sku_snapshot,
                name=line.name_snapshot,
                qty=line.qty,
                unit_price=line.unit_price,
                discount=line.discount_amount,
                line_total=line.line_total,
                returned_qty=returned.get(line.pk, ZERO),
            )
            for line in SaleLine.objects.filter(sale=sale).order_by("pk")
        ),
        tenders=tuple(
            SaleDetailTender(
                id=tender.pk,
                method=_method_label(tender.method),
                amount=tender.amount,
                at=tender.at,
                cashier=tender.cashier.display_name,
                change_due=tender.change_due,
            )
            for tender in TenderLine.objects.filter(sale=sale)
            .select_related("cashier")
            .order_by("at", "pk")
        ),
        reversals=tuple(
            SaleDetailReversal(
                number=return_reference(row.number),
                posted_at=row.at,
                amount=row.refund_total,
                actor=row.actor.display_name,
            )
            for row in reversals
        ),
        void=None
        if void is None
        else VoidMarker(at=void.at, by=void.actor.display_name, reason=void.reason),
    )


# ---------------------------------------------------------------------------- the return detail


@dataclass(frozen=True, slots=True)
class ReturnDetailLine:
    """One returned quantity: what came back, at what cost, and whether it is restocked."""

    id: int
    product_id: int
    sku: str
    name: str
    qty: Decimal
    unit_cost: Decimal
    restock: bool


@dataclass(frozen=True, slots=True)
class ReturnRefund:
    """One refund line of the return: how the money went back and why it went that way."""

    id: int
    method: str
    amount: Decimal
    note: str | None


@dataclass(frozen=True, slots=True)
class ReturnDetail:
    """A return document as the drawer renders it (§5.3)."""

    number: str
    posted_at: datetime
    session: SessionRef
    original_sale: str
    lines: tuple[ReturnDetailLine, ...]
    refunds: tuple[ReturnRefund, ...]
    reason: str
    actor: str
    approver: str | None


def return_detail(number: Any) -> ReturnDetail:
    """One return by its `RET-` number, or `Reversal.DoesNotExist` for the view's 404 (§5.3)."""
    reversal = _return_by_number(number)
    return ReturnDetail(
        number=return_reference(reversal.number),
        posted_at=reversal.at,
        session=SessionRef(ref=session_reference(reversal.session), state=reversal.session.state),
        original_sale=sale_reference(reversal.original_sale.number),
        lines=tuple(
            ReturnDetailLine(
                id=line.pk,
                product_id=line.sale_line.product_id,
                sku=line.sale_line.sku_snapshot,
                name=line.sale_line.name_snapshot,
                qty=line.qty,
                unit_cost=line.unit_cost,
                restock=line.restock,
            )
            for line in ReversalLine.objects.filter(reversal=reversal)
            .select_related("sale_line")
            .order_by("pk")
        ),
        refunds=tuple(
            ReturnRefund(
                id=refund.pk,
                method=_method_label(refund.method),
                amount=refund.amount,
                note=refund.note,
            )
            for refund in RefundLine.objects.filter(reversal=reversal).order_by("pk")
        ),
        reason=reversal.reason,
        actor=reversal.actor.display_name,
        approver=None if reversal.approver_id is None else reversal.approver.display_name,
    )


# ------------------------------------------------------------------------ the customer's purchases


@dataclass(frozen=True, slots=True)
class PurchaseRow:
    """One completed sale on a customer's history: the PRD §6.5 columns.

    `cashier` is the operator's display name, `line_count` how many lines the sale posted and
    `payments` its distinct tender methods in the order they were taken — the three readings the
    ledger row already makes, so the history needs no second spelling of them.
    """

    number: str
    occurred_at: datetime
    session: SessionRef
    cashier: str
    line_count: int
    total: Decimal
    payments: tuple[str, ...]
    state: str
    returned_value: Decimal


@dataclass(frozen=True, slots=True)
class PurchasePage:
    """One page of a customer's purchase history, in the shared §6 pagination shape."""

    count: int
    page: int
    page_size: int
    pages: int
    results: tuple[PurchaseRow, ...]


def purchases_for_customer(
    customer_id: int, *, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE
) -> PurchasePage:
    """A customer's sales, newest first — the read the customers spec used to delegate (§4 below).

    Served here rather than from `customers` so the one dependency between the two apps stays the
    declared sales → customers edge: a read that lives in the app that owns the sales tables adds
    no second direction (README §2.1 rule 6).
    """
    filters = Filters(customer=int(customer_id), kind=SALE_KIND)
    count = _count(filters)
    if count == 0:
        return PurchasePage(count=0, page=page, page_size=page_size, pages=0, results=())
    raw = _page_rows(filters, SORT_OCCURRED, (page - 1) * page_size, page_size)
    shaped = _shape_rows(raw)
    counts = _sale_line_counts([int(row["id"]) for row in raw])
    results = tuple(
        PurchaseRow(
            number=row.number,
            occurred_at=row.occurred_at,
            session=row.session,
            cashier=row.cashier,
            line_count=counts.get(int(raw_row["id"]), 0),
            total=row.total,
            payments=row.payments,
            state=row.state,
            returned_value=row.returned_value or ZERO,
        )
        for raw_row, row in zip(raw, shaped, strict=True)
    )
    return PurchasePage(
        count=count,
        page=page,
        page_size=page_size,
        pages=_pages(count, page_size),
        results=results,
    )


# ---------------------------------------------------------------------------------- the SQL


#: The page query's outer projection — the columns the row shaping still needs after the union.
_PAGE_SELECT = (
    "SELECT t.kind, t.id, t.number, t.occurred_at, t.total, t.state,"
    " t.session_id, t.customer_id, t.cashier_id"
)

#: The sale side of the union. The derived returned state is deliberately absent: it is only a
#: filter (`_sale_state_filter`) and a page-sized ORM read, so the default path stays a scan of one
#: table that can start at `completed_at` (§4.4).
_SALE_SELECT = (
    "SELECT 'SALE' AS kind, s.id AS id, s.number AS number,"
    " s.completed_at AS occurred_at, s.total AS total, s.state AS state,"
    " s.session_id AS session_id, s.customer_id AS customer_id,"
    " s.cashier_id AS cashier_id FROM sales_sale s"
)

#: The return side. Its customer is the original sale's, read by primary key so the outer table
#: stays `reversal` and the branch can start at `at` (§4.4).
_RETURN_SELECT = (
    "SELECT 'RETURN' AS kind, r.id AS id, r.number AS number, r.at AS occurred_at,"
    " -r.refund_total AS total, 'RETURN' AS state, r.session_id AS session_id,"
    " (SELECT os.customer_id FROM sales_sale os WHERE os.id = r.original_sale_id)"
    " AS customer_id, r.actor_id AS cashier_id FROM sales_reversal r"
)


def _page_rows(filters: Filters, sort: str, offset: int, page_size: int) -> list[dict[str, Any]]:
    """The ordered page of raw rows: kind, id, number, time, total, state and the party ids."""
    sql, args = _page_sql(filters, sort, offset, page_size)
    return _fetch(sql, args)


def _page_sql(filters: Filters, sort: str, offset: int, page_size: int) -> tuple[str, list[Any]]:
    """The page statement: two ordered, limited branches merged and then ordered once more.

    Each branch reads at most ``offset + page_size`` rows — enough for the merged page to be
    correct, and few enough that the outer sort never sees the whole filtered set (decision S3).
    """
    customer_ids = _customers_by_name(filters) if sort == SORT_CUSTOMER else []
    limit = offset + page_size
    parts: list[str] = []
    args: list[Any] = []
    if _include_sale(filters):
        sql, branch_args = _sale_branch(filters, _sale_order(sort, customer_ids), limit)
        parts.append(f"({sql})")
        args += branch_args
    if _include_return(filters):
        sql, branch_args = _return_branch(filters, _return_order(sort, customer_ids), limit)
        parts.append(f"({sql})")
        args += branch_args
    order_sql, order_args = _outer_order(sort, customer_ids)
    sql = (
        f"{_PAGE_SELECT} FROM ({' UNION ALL '.join(parts)}) t"
        f" ORDER BY {order_sql} LIMIT %s OFFSET %s"
    )
    args += order_args
    args += [page_size, offset]
    return sql, args


def _totals(filters: Filters) -> LedgerTotals:
    """Count, gross, return count and return total over the whole filtered set (§4.3).

    MySQL has no aggregate ``FILTER``, so each figure is one ``SUM(CASE WHEN …)`` over the same
    union the page reads; ``gross`` excludes voided sales because a void was reversed, not earned.
    """
    if filters.no_match:
        return LedgerTotals(sales=0, gross=ZERO, returns=0, return_total=ZERO)
    union, args = _union(filters)
    if union is None:
        return LedgerTotals(sales=0, gross=ZERO, returns=0, return_total=ZERO)
    sql = (
        "SELECT COALESCE(SUM(CASE WHEN t.kind = 'SALE' THEN 1 ELSE 0 END), 0) AS sales_count,"
        " COALESCE(SUM(CASE WHEN t.kind = 'SALE' AND t.state <> 'VOIDED' THEN t.total ELSE 0 END),"
        " 0) AS gross,"
        " COALESCE(SUM(CASE WHEN t.kind = 'RETURN' THEN 1 ELSE 0 END), 0) AS return_count,"
        " COALESCE(SUM(CASE WHEN t.kind = 'RETURN' THEN t.total ELSE 0 END), 0) AS return_total"
        f" FROM ({union}) t"
    )
    row = _fetch(sql, args)[0]
    return LedgerTotals(
        sales=int(row["sales_count"]),
        gross=_money(row["gross"]),
        returns=int(row["return_count"]),
        return_total=_money(row["return_total"]),
    )


def _count(filters: Filters) -> int:
    """The filtered row count alone — the purchase history needs no footer (§4)."""
    union, args = _union(filters)
    if union is None:
        return 0
    return int(_fetch(f"SELECT COUNT(*) AS total FROM ({union}) t", args)[0]["total"])


def _union(filters: Filters) -> tuple[str | None, list[Any]]:
    """Both branches without order or limit — the shape the totals and the name lookup read."""
    parts: list[str] = []
    args: list[Any] = []
    if _include_sale(filters):
        where, where_args = _sale_where(filters)
        parts.append(f"{_SALE_SELECT} WHERE {where}")
        args += where_args
    if _include_return(filters):
        where, where_args = _return_where(filters)
        parts.append(f"{_RETURN_SELECT} WHERE {where}")
        args += where_args
    if not parts:
        return None, []
    return " UNION ALL ".join(parts), args


def _sale_branch(
    filters: Filters, order: tuple[str, list[Any]], limit: int
) -> tuple[str, list[Any]]:
    """One ordered, limited sale branch of the union."""
    where, args = _sale_where(filters)
    order_sql, order_args = order
    sql = f"{_SALE_SELECT} WHERE {where}"
    if order_sql:
        sql += f" ORDER BY {order_sql}"
        args += order_args
    return f"{sql} LIMIT %s", [*args, limit]


def _return_branch(
    filters: Filters, order: tuple[str, list[Any]], limit: int
) -> tuple[str, list[Any]]:
    """One ordered, limited return branch of the union."""
    where, args = _return_where(filters)
    order_sql, order_args = order
    sql = f"{_RETURN_SELECT} WHERE {where}"
    if order_sql:
        sql += f" ORDER BY {order_sql}"
        args += order_args
    return f"{sql} LIMIT %s", [*args, limit]


def _include_sale(filters: Filters) -> bool:
    """Whether the sale side of the union can answer this filter at all."""
    return filters.kind != RETURN_KIND


def _include_return(filters: Filters) -> bool:
    """Whether the return side can: a state filter names a sale's state, so it excludes returns."""
    return filters.kind != SALE_KIND and filters.state is None


def _sale_where(filters: Filters) -> tuple[str, list[Any]]:
    """The sale side's predicates — the one builder the page and the totals share (§4.2)."""
    clauses: list[str] = []
    args: list[Any] = []
    if filters.number is not None:
        clauses.append("s.number = %s")
        args.append(filters.number)
    if filters.session is not None:
        clauses.append("s.session_id = %s")
        args.append(filters.session)
    if filters.start is not None:
        clauses.append("s.completed_at >= %s")
        args.append(filters.start)
    if filters.end is not None:
        clauses.append("s.completed_at < %s")
        args.append(filters.end)
    if filters.payment is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM sales_tenderline tl WHERE tl.sale_id = s.id AND tl.method = %s)"
        )
        args.append(filters.payment)
    state_clause, state_args = _sale_state_filter(filters.state)
    if state_clause is not None:
        clauses.append(state_clause)
        args += state_args
    if filters.walk_in:
        clauses.append("s.customer_id IS NULL")
    elif filters.customer is not None:
        clauses.append("s.customer_id = %s")
        args.append(filters.customer)
    if filters.cashier is not None:
        clauses.append("s.cashier_id = %s")
        args.append(filters.cashier)
    return " AND ".join(clauses) if clauses else "1 = 1", args


def _return_where(filters: Filters) -> tuple[str, list[Any]]:
    """The return side's predicates, the same filters read against the return document (§4.2).

    A return matches the session it was **posted into** (`Reversal.session`), the operator who
    posted it (`actor`), and — through the original sale — the customer and the walk-in case.
    """
    clauses: list[str] = ["r.kind = %s"]
    args: list[Any] = [ReversalKind.RETURN]
    if filters.number is not None:
        clauses.append("r.number = %s")
        args.append(filters.number)
    if filters.session is not None:
        clauses.append("r.session_id = %s")
        args.append(filters.session)
    if filters.start is not None:
        clauses.append("r.at >= %s")
        args.append(filters.start)
    if filters.end is not None:
        clauses.append("r.at < %s")
        args.append(filters.end)
    if filters.payment is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM sales_refundline fl"
            " WHERE fl.reversal_id = r.id AND fl.method = %s)"
        )
        args.append(filters.payment)
    if filters.walk_in:
        clauses.append(
            "EXISTS (SELECT 1 FROM sales_sale os"
            " WHERE os.id = r.original_sale_id AND os.customer_id IS NULL)"
        )
    elif filters.customer is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM sales_sale os"
            " WHERE os.id = r.original_sale_id AND os.customer_id = %s)"
        )
        args.append(filters.customer)
    if filters.cashier is not None:
        clauses.append("r.actor_id = %s")
        args.append(filters.cashier)
    return " AND ".join(clauses) if clauses else "1 = 1", args


def _sale_state_filter(state: str | None) -> tuple[str | None, list[Any]]:
    """The one predicate for a derived state (D3), expressed against the sale's own tables.

    `COMPLETED` and `VOIDED` are cheap: a stored state and the absence of a return document. The
    two returned states compare every line's sold quantity with what the returns have taken back.
    """
    if state is None:
        return None, []
    if state == str(ReturnState.VOIDED):
        return "s.state = %s", [SaleState.VOIDED]
    has_return = (
        "EXISTS (SELECT 1 FROM sales_reversal sr WHERE sr.original_sale_id = s.id AND sr.kind = %s)"
    )
    remaining = (
        "EXISTS (SELECT 1 FROM sales_saleline sl WHERE sl.sale_id = s.id AND sl.qty >"
        " COALESCE((SELECT SUM(rl.qty) FROM sales_reversalline rl"
        " JOIN sales_reversal sr ON sr.id = rl.reversal_id AND sr.kind = %s"
        " WHERE sr.original_sale_id = s.id AND rl.sale_line_id = sl.id), 0))"
    )
    if state == str(ReturnState.COMPLETED):
        return f"s.state <> %s AND NOT {has_return}", [SaleState.VOIDED, ReversalKind.RETURN]
    if state == str(ReturnState.RETURNED):
        return (
            f"s.state <> %s AND {has_return} AND NOT {remaining}",
            [SaleState.VOIDED, ReversalKind.RETURN, ReversalKind.RETURN],
        )
    return (
        f"s.state <> %s AND {has_return} AND {remaining}",
        [SaleState.VOIDED, ReversalKind.RETURN, ReversalKind.RETURN],
    )


def _sale_order(sort: str, customer_ids: list[int]) -> tuple[str, list[Any]]:
    """The sale branch's order: the global sort's primary key, with the merged tie-break."""
    if sort == SORT_NUMBER:
        return "s.number DESC", []
    if sort == SORT_TOTAL:
        return "s.total DESC, s.completed_at DESC, s.number DESC", []
    if sort == SORT_CUSTOMER:
        field, ids = _customer_field("s.customer_id", customer_ids)
        return f"{field}, s.completed_at DESC, s.number DESC", ids
    return "s.completed_at DESC, s.number DESC", []


def _return_order(sort: str, customer_ids: list[int]) -> tuple[str, list[Any]]:
    """The return branch's order, matching `_sale_order` so its top rows are the right ones."""
    if sort == SORT_NUMBER:
        return "r.number DESC", []
    if sort == SORT_TOTAL:
        return "-r.refund_total DESC, r.at DESC, r.number DESC", []
    if sort == SORT_CUSTOMER:
        field, ids = _customer_field("customer_id", customer_ids)
        return f"{field}, r.at DESC, r.number DESC", ids
    return "r.at DESC, r.number DESC", []


def _outer_order(sort: str, customer_ids: list[int]) -> tuple[str, list[Any]]:
    """The merged order of decision S4: a stable total order across pages on ties."""
    if sort == SORT_NUMBER:
        return "t.number DESC, t.occurred_at DESC, t.kind", []
    if sort == SORT_TOTAL:
        return "t.total DESC, t.occurred_at DESC, t.kind, t.number DESC", []
    if sort == SORT_CUSTOMER:
        field, ids = _customer_field("t.customer_id", customer_ids)
        return f"{field}, t.occurred_at DESC, t.kind, t.number DESC", ids
    return "t.occurred_at DESC, t.kind, t.number DESC", []


def _customer_field(column: str, customer_ids: list[int]) -> tuple[str, list[Any]]:
    """Order by the customer's name: walk-ins last, then the name order resolved in Python.

    Names live in `customers`, which this app reads through the service layer, never by joining
    that table by hand (README §2.1 rule 2). So the ids are ordered here by the name the customer
    relation returns and the SQL only ranks them.
    """
    if not customer_ids:
        return f"({column} IS NULL)", []
    holds = ", ".join(["%s"] * len(customer_ids))
    return f"({column} IS NULL), FIELD({column}, {holds})", list(customer_ids)


def _customers_by_name(filters: Filters) -> list[int]:
    """The filtered set's distinct customers, ordered by name then id (the `customer` sort)."""
    union, args = _union(filters)
    if union is None:
        return []
    ids = [
        int(row["customer_id"])
        for row in _fetch(
            f"SELECT DISTINCT t.customer_id FROM ({union}) t WHERE t.customer_id IS NOT NULL",
            args,
        )
    ]
    if not ids:
        return []
    # The name comes through the sale's own relation (`_sale_dto` reads a customer the same way);
    # this is the app's declared read of a customer record, not a hand-written join.
    names = dict(
        Sale.objects.filter(customer_id__in=ids)
        .values_list("customer_id", "customer__name")
        .distinct()
    )
    return sorted(ids, key=lambda pk: (names.get(pk) or "", pk))


# ------------------------------------------------------------------------------- the shaping


def _shape_rows(raw: list[dict[str, Any]]) -> tuple[LedgerRow, ...]:
    """Turn the page's raw rows into `LedgerRow`s, in the order the SQL returned them.

    Names, derived states and payment methods are read for the page only — four batch queries —
    so a row's badge is the same rule the detail uses (decision D3) rather than a second SQL
    spelling of it.
    """
    sale_ids = [int(row["id"]) for row in raw if row["kind"] == SALE_KIND]
    return_ids = [int(row["id"]) for row in raw if row["kind"] == RETURN_KIND]
    sales = Sale.objects.select_related("session", "customer", "cashier").in_bulk(sale_ids)
    returns = Reversal.objects.select_related(
        "session", "actor", "original_sale", "original_sale__customer"
    ).in_bulk(return_ids)
    states = _return_states(sale_ids)
    values = _returned_values(sale_ids)
    tendered = _sale_payment_methods(sale_ids)
    refunded = _refund_methods(return_ids)

    shaped: list[LedgerRow] = []
    for row in raw:
        pk = int(row["id"])
        if row["kind"] == SALE_KIND:
            sale = sales[pk]
            shaped.append(
                LedgerRow(
                    kind=SALE_KIND,
                    number=sale_reference(sale.number),
                    occurred_at=sale.completed_at,
                    session=_session_ref(sale.session),
                    customer=None if sale.customer_id is None else sale.customer.name,
                    cashier=sale.cashier.display_name,
                    payments=tendered.get(pk, ()),
                    total=sale.total,
                    state=states[pk],
                    returned_value=values.get(pk, ZERO),
                    original_sale=None,
                )
            )
            continue
        reversal = returns[pk]
        shaped.append(
            LedgerRow(
                kind=RETURN_KIND,
                number=return_reference(reversal.number),
                occurred_at=reversal.at,
                session=_session_ref(reversal.session),
                customer=None
                if reversal.original_sale.customer_id is None
                else reversal.original_sale.customer.name,
                cashier=reversal.actor.display_name,
                payments=refunded.get(pk, ()),
                total=quantize_money(-reversal.refund_total),
                state=RETURN_BADGE,
                returned_value=None,
                original_sale=sale_reference(reversal.original_sale.number),
            )
        )
    return tuple(shaped)


def _session_ref(session: Any) -> SessionRef:
    """A session as the row and the detail render it."""
    return SessionRef(ref=session_reference(session), state=session.state)


def _return_states(sale_ids: list[int]) -> dict[int, str]:
    """The derived states of a page's sales, batched (`services.return_states`, D3)."""
    if not sale_ids:
        return {}
    from .services import return_states

    return return_states(sale_ids)


def _returned_values(sale_ids: list[int]) -> dict[int, Decimal]:
    """How much of each sale has come back in money: the return documents' refund totals (§5.1)."""
    if not sale_ids:
        return {}
    rows = (
        Reversal.objects.filter(kind=ReversalKind.RETURN, original_sale_id__in=sale_ids)
        .values("original_sale_id")
        .annotate(value=Sum("refund_total"))
    )
    return {row["original_sale_id"]: quantize_money(row["value"]) for row in rows}


def _sale_line_counts(sale_ids: list[int]) -> dict[int, int]:
    """Each sale's line count, batched — the purchase history's `line count` column (PRD §6.5)."""
    if not sale_ids:
        return {}
    rows = (
        SaleLine.objects.filter(sale_id__in=sale_ids).values("sale_id").annotate(count=Count("pk"))
    )
    return {int(row["sale_id"]): int(row["count"]) for row in rows}


def _sale_payment_methods(sale_ids: list[int]) -> dict[int, tuple[str, ...]]:
    """Each sale's tenders as the distinct method list, in the order they were taken (§5.1)."""
    if not sale_ids:
        return {}
    methods: dict[int, list[str]] = {}
    for sale_id, method in (
        TenderLine.objects.filter(sale_id__in=sale_ids)
        .order_by("at", "pk")
        .values_list("sale_id", "method")
    ):
        seen = methods.setdefault(int(sale_id), [])
        if method not in seen:
            seen.append(method)
    return {
        sale_id: tuple(_method_label(method) for method in seen)
        for sale_id, seen in methods.items()
    }


def _refund_methods(return_ids: list[int]) -> dict[int, tuple[str, ...]]:
    """Each return's refund methods, in refund-line order — the payment filter's other side."""
    if not return_ids:
        return {}
    methods: dict[int, list[str]] = {}
    for reversal_id, method in (
        RefundLine.objects.filter(reversal_id__in=return_ids)
        .order_by("pk")
        .values_list("reversal_id", "method")
    ):
        seen = methods.setdefault(int(reversal_id), [])
        if method not in seen:
            seen.append(method)
    return {
        reversal_id: tuple(_method_label(method) for method in seen)
        for reversal_id, seen in methods.items()
    }


def _returned_quantities(sale_id: int) -> dict[int, Decimal]:
    """How much of each line of one sale has come back, from its return documents (§5.2)."""
    rows = (
        ReversalLine.objects.filter(
            reversal__original_sale_id=sale_id,
            reversal__kind=ReversalKind.RETURN,
        )
        .values("sale_line_id")
        .annotate(returned=Sum("qty"))
    )
    return {row["sale_line_id"]: row["returned"] for row in rows}


def _return_by_number(number: Any) -> Reversal:
    """The return document a route names, or `Reversal.DoesNotExist` for the API's 404 (§5.3)."""
    try:
        value = int(str(number).strip())
    except TypeError, ValueError:
        raise Reversal.DoesNotExist(f"no return is numbered {number!r}") from None
    return Reversal.objects.select_related("session", "actor", "approver", "original_sale").get(
        kind=ReversalKind.RETURN, number=value
    )


def _method_label(method: str) -> str:
    """A tender method as the screens print it: `ON_ACCOUNT` reads `ON ACCOUNT` (PRD §1)."""
    return str(TenderMethod(method).label).upper()


# -------------------------------------------------------------------------------- the reading


def _fetch(sql: str, args: list[Any]) -> list[dict[str, Any]]:
    """Run one read and return its rows as dicts, keyed by the statement's own column names."""
    with connection.cursor() as cursor:
        cursor.execute(sql, args)
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def _money(value: Any) -> Decimal:
    """A SQL aggregate's figure at the money boundary, whether it arrived as `Decimal` or not."""
    return quantize_money(value if isinstance(value, Decimal) else Decimal(str(value)))


def _pages(count: int, page_size: int) -> int:
    """The pager's page count; no rows is zero pages, not one."""
    return math.ceil(count / page_size) if count else 0


def _text(query: Mapping[str, Any], name: str) -> str:
    """One query value as trimmed text; absent and empty are the same thing."""
    value = query.get(name)
    return "" if value is None else str(value).strip()


def _int_filter(raw: str, name: str) -> int | None:
    """An integer query value, or the 400 that says which parameter was unreadable."""
    if not raw:
        return None
    try:
        return int(raw)
    except TypeError, ValueError:
        raise _field_error(name, "Enter a whole number.") from None


def _date_filter(raw: str, name: str) -> date | None:
    """A shop-local date parameter, read as `YYYY-MM-DD` (README §4)."""
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise _field_error(name, "Enter a date as YYYY-MM-DD.") from None


def _payment_filter(raw: str) -> str | None:
    """A tender method as the filter spells it, accepting `ON ACCOUNT` and `ON_ACCOUNT` alike."""
    if not raw:
        return None
    normalised = raw.upper().replace(" ", "_")
    if normalised not in TenderMethod.values:
        raise _field_error("payment", f"Choose one of: {', '.join(TenderMethod.values)}.")
    return normalised


def _state_filter(raw: str) -> str | None:
    """One of the four state badges, or `None` for all of them (`PARTIALLY_RETURNED` accepted)."""
    if not raw:
        return None
    normalised = raw.upper().replace("_", " ")
    if normalised == STATE_ALL:
        return None
    if normalised not in {choice.value for choice in ReturnState}:
        raise _field_error(
            "state",
            "Choose one of: " + ", ".join(choice.value for choice in ReturnState) + ".",
        )
    return normalised


def _kind_filter(raw: str) -> str | None:
    """`All`, `Sales` or `Returns` (the singular spellings are accepted too)."""
    if not raw:
        return None
    normalised = raw.upper()
    if normalised == STATE_ALL:
        return None
    if normalised in {"SALES", "SALE"}:
        return SALE_KIND
    if normalised in {"RETURNS", "RETURN"}:
        return RETURN_KIND
    raise _field_error("type", "Choose All, Sales or Returns.")


def _sort_filter(raw: str) -> str:
    """One of §5.1's four sorts; the table's default is `occurred_at`."""
    if not raw:
        return SORT_OCCURRED
    normalised = raw.lower()
    if normalised not in SORTS:
        raise _field_error("sort", f"Choose one of: {', '.join(SORTS)}.")
    return normalised


def _field_error(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields`` (README §6)."""
    return ValidationError({field: [message]})
