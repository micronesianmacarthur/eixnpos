"""The Sales Manager surface, end to end: rows, totals, details, receipt, hand-off and purchases.

The file follows `docs/spec/sales-manager.md` §9 row by row — every acceptance criterion of the
PRD is one test here — plus the two regressions §9 adds (a union paginated with tied timestamps,
and a sale at 23:40 shop-local that must belong to its own day) and the `EXPLAIN` check §4.4 asks
for: each branch of the row union must start from the `completed_at` / `at` index.

What this file owns, and why it lives at the wire rather than in the services suites:

* **Read-only.** No route on the surface accepts a write. The absence is asserted as a matrix
  (`POST`/`PATCH`/`DELETE` are 405 everywhere, and no view defines those handlers), and the row
  and reversal counts are unchanged after a whole sweep of reads (§9 row 13).
* **One predicate builder.** The page and the footer are read from the same request, so a filter
  that narrows the rows must narrow the totals by exactly the same amount (§9 row 5, §4.2).
* **The shared receipt.** `/sales/{n}/receipt` answers the till's own payload byte for byte, so a
  re-displayed `RECEIPT`/`INVOICE` title cannot drift (§9 row 9, decision on §5.4).
* **The hand-off race.** A sale shown as voidable and posted before the click answers the till's
  own ``409 use_return`` sentence, and a cashier is refused Return twice over — by the route (403)
  and by the payload that omits the action (§6, §9 rows 10-12).

The screens half of the spec (the `/sales-manager` screen) belongs to the SPA build — there is no
`web/` tree yet — so this file owns the §9 invariants on the wire only.

Fixtures are built from the models rather than through completion: the ledger reads written rows,
and a test that must place a sale at 23:40 or tie three timestamps cannot wait for a clock.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import count
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos import spa
from eixnpos.apps.app_settings.models import StoreSettings, TaxCategory
from eixnpos.apps.app_settings.services import shop_tz
from eixnpos.apps.customers.models import Customer
from eixnpos.apps.inventory.models import Product
from eixnpos.apps.sales import ledger, services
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
    TradingSession,
)

pytestmark = pytest.mark.django_db

User = get_user_model()

MONEY = re.compile(r"^-?\d+\.\d{2}$")
QUANTITY = re.compile(r"^-?\d+\.\d{3}$")

SEQUENCE = count(1)
PIN_SEQUENCE = count(9000)
PASSWORD = "correct horse"

ROLES = ("CASHIER", "MANAGER", "ADMIN")


# ------------------------------------------------------------------------------------ fixtures


def make_user(role: str = "CASHIER") -> User:
    """An active account in one role; the hand-off's two refusals are about this value."""
    number = next(SEQUENCE)
    pin = str(next(PIN_SEQUENCE))
    return User.objects.create(
        username=f"ledger{number}",
        display_name=f"LEDGER {number}",
        role=role,
        password=make_password(PASSWORD),
        pin_hash=make_password(pin),
        is_staff=role == "ADMIN",
        is_superuser=role == "ADMIN",
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def make_product() -> Product:
    """A catalogue row a sale line can point at; the ledger reads only the line's snapshots."""
    number = next(SEQUENCE)
    category = TaxCategory.objects.create(name=f"GST {number}")
    return Product.objects.create(
        sku=f"LEDGER{number:04d}",
        name=f"LEDGER PRODUCT {number}",
        kind=Product.Kind.STOCKED,
        tax_category=category,
        cost_price=Decimal("4.00"),
        retail_price=Decimal("10.00"),
    )


def make_customer(name: str | None = None) -> Customer:
    return Customer.objects.create(name=name or f"CUSTOMER {next(SEQUENCE)}")


def import_store_timezone(zone: str) -> None:
    """Point the shop at `zone`; `shop_tz()` reads this seeded singleton row."""
    StoreSettings.objects.filter(pk=1).update(timezone=zone)


def make_session(cashier: User, *, posted: bool = False) -> TradingSession:
    """A session; at most one may be `OPEN`, so a fixture that needs two posts the first."""
    session = TradingSession.objects.create(
        number=next(SEQUENCE), opened_by=cashier, opening_float=Decimal("100.00")
    )
    if posted:
        session.state = SessionState.POSTED
        session.posted_by = cashier
        session.posted_at = timezone.now()
        session.save()
    return session


def make_sale(
    session: TradingSession,
    cashier: User,
    *,
    number: int | None = None,
    total: str = "10.00",
    completed_at: datetime | None = None,
    customer: Customer | None = None,
    state: str = SaleState.COMPLETED,
    lines: tuple[tuple[str, str, str], ...] = (("1.000", "10.00", "10.00"),),
) -> Sale:
    """One written sale with its lines: the ledger's input, built without a till or a clock.

    ``lines`` is ``(qty, unit_price, line_total)`` per line. The discount is always zero here; a
    discount is the till's arithmetic and the ledger only re-reads it.
    """
    product = make_product()
    sale = Sale.objects.create(
        number=number if number is not None else next(SEQUENCE),
        session=session,
        customer=customer,
        cashier=cashier,
        state=state,
        subtotal=Decimal(total),
        discount_total=Decimal("0.00"),
        tax_total=Decimal("0.00"),
        total=Decimal(total),
        completed_at=completed_at or timezone.now(),
    )
    for qty, unit_price, line_total in lines:
        SaleLine.objects.create(
            sale=sale,
            product=product,
            sku_snapshot=product.sku,
            name_snapshot=product.name,
            qty=Decimal(qty),
            unit_price=Decimal(unit_price),
            discount_pct=None,
            discount_amount=Decimal("0.00"),
            line_total=Decimal(line_total),
            tax_category_id=product.tax_category_id,
            tax_rate_applied=Decimal("0.00"),
            unit_cost=Decimal("4.00"),
        )
    return sale


def tender(
    sale: Sale,
    cashier: User,
    *,
    method: str = "CASH",
    amount: str = "10.00",
    change_due: str | None = None,
    at: datetime | None = None,
) -> TenderLine:
    return TenderLine.objects.create(
        sale=sale,
        method=method,
        amount=Decimal(amount),
        at=at or sale.completed_at,
        cashier=cashier,
        change_due=None if change_due is None else Decimal(change_due),
    )


def make_return(
    sale: Sale,
    session: TradingSession,
    actor: User,
    *,
    number: int | None = None,
    at: datetime | None = None,
    refund_total: str = "5.00",
    approver: User | None = None,
    reason: str = "Customer changed their mind.",
    lines: tuple[tuple[int, str, bool, str], ...] = (),
    refunds: tuple[tuple[str, str], ...] = (),
) -> Reversal:
    """One `RET-` document with its reversed lines and refunds (§1, §5).

    ``lines`` is ``(sale_line_pk, qty, restock, unit_cost)``. A caller checks the sale's derived
    state by making the quantities add up to what was sold.
    """
    reversal = Reversal.objects.create(
        kind=ReversalKind.RETURN,
        number=number if number is not None else next(SEQUENCE),
        original_sale=sale,
        session=session,
        reason=reason,
        actor=actor,
        approver=approver,
        refund_total=Decimal(refund_total),
        at=at or timezone.now(),
    )
    for sale_line_id, qty, restock, unit_cost in lines:
        ReversalLine.objects.create(
            reversal=reversal,
            sale_line_id=sale_line_id,
            qty=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            restock=restock,
        )
    for method, amount in refunds:
        RefundLine.objects.create(reversal=reversal, method=method, amount=Decimal(amount))
    return reversal


def make_void(
    sale: Sale, session: TradingSession, actor: User, *, reason: str = "Rung twice."
) -> Reversal:
    """The void document behind a `VOIDED` sale; the sale itself is created already voided."""
    return Reversal.objects.create(
        kind=ReversalKind.VOID,
        number=None,
        original_sale=sale,
        session=session,
        reason=reason,
        actor=actor,
        approver=None,
        refund_total=Decimal("0.00"),
        at=timezone.now(),
    )


def call(api: APIClient, path: str) -> Any:
    return api.get(path)


def rows(api: APIClient, query: str = "") -> dict[str, Any]:
    response = api.get(f"/api/sales-manager/rows{query}")
    assert response.status_code == 200, response.content
    return response.json()


def numbers(payload: dict[str, Any]) -> list[str]:
    return [row["number"] for row in payload["results"]]


def local_instant(day: date, hour: int, minute: int = 0) -> datetime:
    """A wall-clock time in the shop's zone, as the UTC instant the database stores."""
    return datetime.combine(day, time(hour, minute), tzinfo=shop_tz()).astimezone(UTC)


# ------------------------------------------------------------------------------- the surface


def test_the_six_spec_routes_resolve_to_the_read_only_surface():
    """§5: the six paths of the table are this app's, at `/api/sales-manager`."""
    expected = {
        "sales-manager-rows": ("/api/sales-manager/rows", "SalesManagerRowsView"),
        "sales-manager-sale": ("/api/sales-manager/sales/123", "SalesManagerSaleView"),
        "sales-manager-receipt": (
            "/api/sales-manager/sales/123/receipt",
            "SalesManagerReceiptView",
        ),
        "sales-manager-handoff": (
            "/api/sales-manager/sales/123/handoff",
            "SalesManagerHandoffView",
        ),
        "sales-manager-return": ("/api/sales-manager/returns/45", "SalesManagerReturnView"),
        "sales-manager-purchases": (
            "/api/sales-manager/customers/7/purchases",
            "SalesManagerPurchasesView",
        ),
    }
    for name, (path, view) in expected.items():
        match = resolve(path)
        assert match.url_name == name
        assert match.func.view_class.__name__ == view
    assert len(expected) == 6


def test_no_write_route_exists_on_the_surface():
    """§9 row 13: this screen is read-only — every write method is a 405, on every route."""
    actor = make_user("ADMIN")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor)
    paths = [
        "/api/sales-manager/rows",
        f"/api/sales-manager/sales/{sale.number}",
        f"/api/sales-manager/sales/{sale.number}/receipt",
        f"/api/sales-manager/sales/{sale.number}/handoff",
        "/api/sales-manager/returns/1",
        "/api/sales-manager/customers/1/purchases",
    ]
    for path in paths:
        for method in ("post", "patch", "put", "delete"):
            response = getattr(api, method)(path, {}, format="json")
            assert response.status_code == 405, (method, path, response.status_code)

    # And no view defines a write handler a future line could route to by accident.
    from eixnpos.apps.sales import views

    for view in (
        views.SalesManagerRowsView,
        views.SalesManagerSaleView,
        views.SalesManagerReceiptView,
        views.SalesManagerHandoffView,
        views.SalesManagerReturnView,
        views.SalesManagerPurchasesView,
    ):
        for method in ("post", "patch", "put", "delete"):
            assert method not in view.__dict__, (view.__name__, method)


def test_every_route_answers_cache_control_no_store():
    """§8: a stale list is worse than a slow one, so no answer may be cached."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor)
    customer = make_customer()
    paths = [
        "/api/sales-manager/rows",
        f"/api/sales-manager/sales/{sale.number}",
        f"/api/sales-manager/sales/{sale.number}/receipt",
        f"/api/sales-manager/sales/{sale.number}/handoff",
        f"/api/sales-manager/customers/{customer.pk}/purchases",
    ]
    for path in paths:
        response = call(api, path)
        assert response.status_code == 200, (path, response.content)
        assert response["Cache-Control"] == "no-store", path


# ----------------------------------------------------------------------------------- the rows


def test_the_list_opens_populated_newest_first():
    """§9 row 1: sales and returns, one list, newest first, with no filter applied."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    customer = make_customer("ACME LTD")
    morning = timezone.now() - timedelta(hours=3)
    earlier = morning - timedelta(minutes=10)
    sale = make_sale(
        session,
        actor,
        number=101,
        total="84.50",
        completed_at=earlier,
        customer=customer,
        lines=(("1.000", "84.50", "84.50"),),
    )
    tender(sale, actor, method="CASH", amount="50.00")
    tender(sale, actor, method="ON_ACCOUNT", amount="34.50")
    later = morning + timedelta(minutes=30)
    make_return(
        sale,
        session,
        actor,
        number=45,
        at=later,
        refund_total="12.00",
        lines=((sale.lines.first().pk, "1.000", True, "4.00"),),
        refunds=(("CASH", "12.00"),),
    )

    payload = rows(api)

    assert payload["count"] == 2
    assert payload["page"] == 1
    assert payload["page_size"] == 25
    assert payload["pages"] == 1
    return_row, sale_row = payload["results"]

    assert sale_row["kind"] == "SALE"
    assert sale_row["number"] == "000101"
    assert sale_row["occurred_at"] == earlier.astimezone(shop_tz()).isoformat()
    assert sale_row["session"] == {"ref": f"S-{session.number:06d}", "state": "OPEN"}
    assert sale_row["customer"] == "ACME LTD"
    assert sale_row["cashier"] == actor.display_name
    assert sale_row["payments"] == ["CASH", "ON ACCOUNT"]
    assert sale_row["total"] == "84.50"
    assert MONEY.match(sale_row["total"])
    assert sale_row["state"] == "RETURNED"
    assert sale_row["returned_value"] == "12.00"
    assert sale_row["original_sale"] is None

    assert return_row["kind"] == "RETURN"
    assert return_row["number"] == "RET-000045"
    assert return_row["state"] == "RETURN"
    assert return_row["total"] == "-12.00"
    assert return_row["returned_value"] is None
    assert return_row["original_sale"] == "000101"
    assert return_row["payments"] == ["CASH"]
    assert return_row["original_sale"] is not None


def test_a_walk_in_sale_renders_no_customer():
    """PRD §1: the customer column is the name or nothing — walk-in is the absence of a customer."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    make_sale(session, actor, number=7)

    payload = rows(api)

    assert payload["results"][0]["customer"] is None


def test_sale_numbers_and_return_numbers_are_matchable_by_digits():
    """§9 row 2, S6: `123`, `RET-45` and `000045` all find their document; `zzz` finds nothing."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    wanted = make_sale(session, actor, number=123)
    other = make_sale(session, actor, number=500)
    make_return(wanted, session, actor, number=45)
    make_return(other, session, actor, number=46)

    assert numbers(rows(api, "?q=123")) == ["000123"]
    assert numbers(rows(api, "?q=000123")) == ["000123"]
    # `RET-45` normalises to the digits, so the return is found (and sale 45 would be too).
    assert numbers(rows(api, "?q=RET-45")) == ["RET-000045"]
    assert numbers(rows(api, "?q=000045")) == ["RET-000045"]
    assert numbers(rows(api, "?q=45")) == ["RET-000045"]
    assert numbers(rows(api, "?q=zzz")) == []
    assert rows(api, "?q=zzz")["count"] == 0
    assert rows(api, "?q=zzz")["totals"] == {
        "sales": 0,
        "gross": "0.00",
        "returns": 0,
        "return_total": "0.00",
    }


def test_a_return_is_a_row_that_links_its_original_sale():
    """§9 row 3: the return is its own row, badged RETURN, with the sale it reverses named."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor, number=118)
    make_return(sale, session, actor, number=45, refund_total="12.00")

    row = rows(api, "?type=Returns")["results"][0]

    assert row["kind"] == "RETURN"
    assert row["original_sale"] == "000118"
    assert row["total"] == "-12.00"


def test_the_session_filter_reads_the_session_a_return_was_posted_into():
    """§4.2: a return matches the session it was **posted into**, not the sale's own session."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    first = make_session(actor)
    sale = make_sale(first, actor, number=1)
    first.state = SessionState.POSTED
    first.posted_by = actor
    first.posted_at = timezone.now()
    first.save()
    second = make_session(actor)
    make_return(sale, second, actor, number=1)

    sale_rows = rows(api, f"?session={second.pk}&type=Sales")
    return_rows = rows(api, f"?session={second.pk}&type=Returns")

    assert sale_rows["count"] == 0
    assert numbers(return_rows) == ["RET-000001"]
    assert return_rows["results"][0]["session"] == {
        "ref": f"S-{second.number:06d}",
        "state": "OPEN",
    }


def test_the_cashier_filter_reads_the_operator_or_the_poster():
    """§4.2: the sale's cashier, the return's poster — two different columns, one filter."""
    manager = make_user("MANAGER")
    cashier = make_user("CASHIER")
    api = signed_in(manager)
    session = make_session(manager)
    mine = make_sale(session, manager, number=1)
    theirs = make_sale(session, cashier, number=2)
    make_return(theirs, session, manager, number=1)

    assert numbers(rows(api, f"?cashier={cashier.pk}")) == ["000002"]
    assert numbers(rows(api, f"?cashier={manager.pk}")) == ["RET-000001", "000001"]
    assert mine.number == 1


def test_the_customer_filter_and_the_walk_in_case():
    """§4.2: `customer=<id>` narrows to one customer; `WALK_IN` is the absence of one."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    acme = make_customer("ACME LTD")
    attached = make_sale(session, actor, number=1, customer=acme)
    walk_in = make_sale(session, actor, number=2)
    make_return(attached, session, actor, number=1)

    assert numbers(rows(api, f"?customer={acme.pk}")) == ["RET-000001", "000001"]
    assert numbers(rows(api, "?customer=WALK_IN")) == ["000002"]
    assert walk_in.number == 2


def test_the_customer_filter_matches_a_returns_original_sale_only():
    """A return carries no customer of its own; the filter reads the sale it reverses."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    acme = make_customer("ACME LTD")
    other = make_customer("OTHER LTD")
    acme_sale = make_sale(session, actor, number=1, customer=acme)
    other_sale = make_sale(session, actor, number=2, customer=other)
    make_return(acme_sale, session, actor, number=1)
    make_return(other_sale, session, actor, number=2)

    payload = rows(api, f"?customer={acme.pk}&type=Returns")

    assert numbers(payload) == ["RET-000001"]


def test_the_payment_filter_matches_any_tender_line():
    """§4.2, §9 row 4: a sale appears under each method any of its tenders used."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    mixed = make_sale(session, actor, number=1, total="30.00")
    tender(mixed, actor, method="CASH", amount="20.00", change_due="0.00")
    tender(mixed, actor, method="CARD", amount="10.00")
    cash_only = make_sale(session, actor, number=2)
    tender(cash_only, actor, method="CASH", amount="10.00")

    assert numbers(rows(api, "?payment=CARD")) == ["000001"]
    assert numbers(rows(api, "?payment=cash")) == ["000002", "000001"]
    assert numbers(rows(api, "?payment=ON_ACCOUNT")) == []


def test_the_payment_filter_matches_a_returns_refund_line():
    """§4.2: on a return, the payment filter reads the refund lines."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor, number=1)
    tender(sale, actor, method="CARD", amount="10.00")
    make_return(sale, session, actor, number=1, refunds=(("CARD", "5.00"),))

    assert numbers(rows(api, "?payment=CARD&type=Returns")) == ["RET-000001"]
    assert numbers(rows(api, "?payment=CASH&type=Returns")) == []


def test_the_an_account_tender_is_offered_as_the_label_the_screen_prints():
    """PRD §1: the chips read `ON ACCOUNT`; the filter accepts the stored spelling too."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    customer = make_customer()
    sale = make_sale(session, actor, number=1, customer=customer)
    tender(sale, actor, method="ON_ACCOUNT", amount="10.00")

    row = rows(api)["results"][0]

    assert row["payments"] == ["ON ACCOUNT"]
    assert numbers(rows(api, "?payment=ON ACCOUNT")) == ["000001"]
    assert numbers(rows(api, "?payment=on_account")) == ["000001"]


def test_the_state_filter_reads_the_derived_state():
    """§4.2, D3: COMPLETED, VOIDED, PARTIALLY RETURNED and RETURNED are what the rows show."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)

    open_session_sale = make_sale(session, actor, number=1)
    partly = make_sale(session, actor, number=2, lines=(("2.000", "5.00", "10.00"),))
    make_return(
        partly,
        session,
        actor,
        number=1,
        lines=((partly.lines.first().pk, "1.000", True, "4.00"),),
        refund_total="5.00",
        refunds=(("CASH", "5.00"),),
    )
    fully = make_sale(session, actor, number=3)
    make_return(
        fully,
        session,
        actor,
        number=2,
        lines=((fully.lines.first().pk, "1.000", True, "4.00"),),
        refunds=(("CASH", "10.00"),),
        refund_total="10.00",
    )
    voided = make_sale(session, actor, number=4, state=SaleState.VOIDED)
    make_void(voided, session, actor)

    assert numbers(rows(api, "?state=COMPLETED")) == ["000001"]
    assert numbers(rows(api, "?state=VOIDED")) == ["000004"]
    assert numbers(rows(api, "?state=PARTIALLY RETURNED")) == ["000002"]
    assert numbers(rows(api, "?state=PARTIALLY_RETURNED")) == ["000002"]
    assert numbers(rows(api, "?state=RETURNED")) == ["000003"]
    assert open_session_sale.number == 1
    # A state filter names a sale's badge, so it excludes the return documents themselves.
    assert numbers(rows(api, "?state=RETURNED&type=Returns")) == []


def test_the_type_filter_narrows_the_union_to_one_side():
    """§4.2: `All`, `Sales` and `Returns` are the three values the segmented control sends."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor, number=1)
    make_return(sale, session, actor, number=1)

    assert len(rows(api)["results"]) == 2
    assert numbers(rows(api, "?type=Sales")) == ["000001"]
    assert numbers(rows(api, "?type=Returns")) == ["RET-000001"]
    assert len(rows(api, "?type=All")["results"]) == 2


def test_a_single_date_and_a_range_are_mutually_exclusive():
    """§4.2, §9 row 4: setting a day and a range together is the 400, not a silent winner."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    make_session(actor)

    both = call(api, "/api/sales-manager/rows?date=2026-12-06&date_from=2026-12-01")

    assert both.status_code == 400
    assert both.json()["error"]["code"] == "validation_error"
    assert "date" in both.json()["error"]["fields"]

    backwards = call(api, "/api/sales-manager/rows?date_from=2026-12-06&date_to=2026-12-01")
    assert backwards.status_code == 400
    assert "date_to" in backwards.json()["error"]["fields"]


def test_a_bad_filter_value_is_a_field_error_not_a_silent_default():
    """README §6: a parameter the server cannot read is a 400 naming the field."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    make_session(actor)

    for query, field in (
        ("?session=abc", "session"),
        ("?customer=somebody", "customer"),
        ("?cashier=x", "cashier"),
        ("?payment=BITCOIN", "payment"),
        ("?state=DRAFT", "state"),
        ("?type=Both", "type"),
        ("?sort=random", "sort"),
        ("?date=06/12/2026", "date"),
        ("?page=0", "page"),
        ("?page_size=many", "page_size"),
    ):
        response = call(api, f"/api/sales-manager/rows{query}")
        assert response.status_code == 400, query
        assert field in response.json()["error"]["fields"], query


def test_the_footer_totals_cover_the_whole_filtered_set_not_the_page():
    """§9 row 5: totals equal an independent sum over the filter, with `page=2` asked for."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    day = date(2026, 12, 6)
    at = local_instant(day, 9)
    expected_gross = Decimal("0.00")
    for index in range(1, 31):
        sale = make_sale(session, actor, number=index, total="10.00", completed_at=at)
        tender(sale, actor, amount="10.00")
        expected_gross += Decimal("10.00")
    voided = make_sale(
        session, actor, number=31, total="99.00", state=SaleState.VOIDED, completed_at=at
    )
    make_void(voided, session, actor)
    returned = make_sale(session, actor, number=32, total="20.00", completed_at=at)
    make_return(returned, session, actor, number=1, refund_total="20.00")
    expected_gross += Decimal("20.00")

    second = rows(api, "?page=2")

    assert second["count"] == 33
    assert second["pages"] == 2
    assert len(second["results"]) == 8
    assert second["totals"]["sales"] == 32
    assert second["totals"]["gross"] == str(expected_gross)  # the voided sale is not earned
    assert second["totals"]["returns"] == 1
    assert second["totals"]["return_total"] == "-20.00"
    assert MONEY.match(second["totals"]["gross"])


def test_pagination_is_twenty_five_a_page_and_the_cap_clamps():
    """§9 row 6, §8: 26 rows are two pages; a page size over 100 is clamped, not refused."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    start = timezone.now() - timedelta(hours=26)
    for index in range(1, 27):
        make_sale(session, actor, number=index, completed_at=start + timedelta(minutes=index))

    first = rows(api)
    second = rows(api, "?page=2")
    clamp = rows(api, "?page_size=500")

    assert first["count"] == 26
    assert first["pages"] == 2
    assert len(first["results"]) == 25
    assert len(second["results"]) == 1
    assert clamp["page_size"] == 100
    assert len(clamp["results"]) == 26
    # A page past the end is empty but still carries the true count, so the pager can recover.
    beyond = rows(api, "?page=9")
    assert beyond["results"] == []
    assert beyond["count"] == 26


def test_the_union_paginates_without_duplicates_or_gaps_on_tied_timestamps():
    """§9's regression: one stable total order over the union, so no row is seen twice or lost."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    tied = local_instant(date(2026, 12, 6), 12)
    sales = [make_sale(session, actor, number=index, completed_at=tied) for index in range(1, 21)]
    for index, sale in enumerate(sales[:10], start=1):
        make_return(sale, session, actor, number=index, at=tied, refund_total="1.00")

    expected = {f"000{sale.number:03d}" for sale in sales} | {
        f"RET-{number:06d}" for number in range(1, 11)
    }
    seen: list[str] = []
    assert len(rows(api, "?page=1")["results"]) == 25
    assert len(rows(api, "?page=2")["results"]) == 5
    for page in (1, 2):
        seen += numbers(rows(api, f"?page={page}"))

    assert len(seen) == 30
    assert len(set(seen)) == 30, "a row appeared on both pages"
    assert set(seen) == expected, "a row fell between the pages"

    # §4.1's tie-break: a shared timestamp orders kind ascending (RETURN before SALE), then the
    # number descending — the order both pages must agree on.
    assert seen == [f"RET-{number:06d}" for number in range(10, 0, -1)] + [
        f"{number:06d}" for number in range(20, 0, -1)
    ]


def test_a_sale_at_2340_shop_local_belongs_to_that_shop_day():
    """§9's timezone row: the day is the shop's, not UTC's.

    The shop is put west of UTC for this test, which is the only way the row can distinguish the
    two answers: at 23:40 on 2026-12-06 in New York the instant is 04:40 **UTC on the 7th**, so a
    UTC-day implementation would file the sale under the next day and this test would see it there.
    """
    import_store_timezone("America/New_York")
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    day = date(2026, 12, 6)
    sale = make_sale(session, actor, number=1, completed_at=local_instant(day, 23, 40))

    same_day = rows(api, f"?date={day.isoformat()}")
    next_day = rows(api, f"?date={(day + timedelta(days=1)).isoformat()}")
    before = rows(api, f"?date={(day - timedelta(days=1)).isoformat()}")

    assert numbers(same_day) == [f"{sale.number:06d}"]
    assert next_day["count"] == 0
    assert before["count"] == 0


def test_a_range_is_inclusive_at_both_ends():
    """§4.2: `date_from`/`date_to` are inclusive shop-local days, read as half-open UTC."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    first_day = date(2026, 12, 6)
    make_sale(session, actor, number=1, completed_at=local_instant(first_day, 0, 0))
    make_sale(session, actor, number=2, completed_at=local_instant(first_day, 23, 59))
    make_sale(
        session, actor, number=3, completed_at=local_instant(first_day + timedelta(days=2), 0, 0)
    )

    payload = rows(
        api,
        f"?date_from={first_day.isoformat()}&date_to={(first_day + timedelta(days=1)).isoformat()}",
    )

    assert numbers(payload) == ["000002", "000001"]


def test_the_rows_query_starts_from_the_ledger_indexes():
    """§4.4: EXPLAIN the statement the page actually ran; both branches must start at their index.

    The acceptance allows recording the plan instead of asserting it; asserting it is the stronger
    reading, so the plan is checked and printed whole when it changes.
    """
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    start = timezone.now() - timedelta(days=20)
    Sale.objects.bulk_create(
        [
            Sale(
                number=index,
                session=session,
                cashier=actor,
                state="COMPLETED",
                subtotal=Decimal("10.00"),
                discount_total=Decimal("0.00"),
                tax_total=Decimal("0.00"),
                total=Decimal("10.00"),
                completed_at=start + timedelta(hours=index),
            )
            for index in range(1, 301)
        ]
    )
    day = (start + timedelta(hours=100)).date()
    with CaptureQueriesContext(connection) as captured:
        payload = rows(api, f"?date={day.isoformat()}")
    assert payload["count"] > 0

    statement = next(
        query["sql"] for query in captured.captured_queries if "UNION ALL" in query["sql"]
    )
    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN " + statement)
        columns = [column[0] for column in cursor.description]
        plan = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    keys = {row["key"] for row in plan if row["key"]}

    assert "sales_sale_completed_at_id" in keys, plan
    assert "sales_reversal_at_idx" in keys, plan


# --------------------------------------------------------------------------------- the detail


def test_the_sale_detail_shows_returned_quantities_tenders_and_reversals():
    """§9 row 7: header, lines with what came back, tenders and the linked reversals."""
    manager = make_user("MANAGER")
    api = signed_in(manager)
    session = make_session(manager)
    customer = make_customer("ACME LTD")
    sale = make_sale(
        session,
        manager,
        number=123,
        total="30.00",
        customer=customer,
        lines=(("2.000", "10.00", "20.00"), ("1.000", "10.00", "10.00")),
    )
    first_line = sale.lines.first()
    tender(sale, manager, method="CASH", amount="20.00", change_due="5.00")
    tender(sale, manager, method="CARD", amount="15.00")
    make_return(
        sale,
        session,
        manager,
        number=45,
        refund_total="10.00",
        lines=((first_line.pk, "1.000", True, "4.00"),),
        refunds=(("CASH", "10.00"),),
    )

    response = call(api, f"/api/sales-manager/sales/{sale.number}")

    assert response.status_code == 200
    body = response.json()
    assert body["number"] == "000123"
    assert body["state"] == "PARTIALLY RETURNED"
    assert body["session"] == {"ref": f"S-{session.number:06d}", "state": "OPEN"}
    assert body["cashier"] == manager.display_name
    assert body["customer"] == "ACME LTD"
    assert body["void"] is None
    assert [line["sku"] for line in body["lines"]] == [
        first_line.sku_snapshot,
        sale.lines.last().sku_snapshot,
    ]
    assert body["lines"][0]["returned_qty"] == "1.000"
    assert body["lines"][1]["returned_qty"] == "0.000"
    assert QUANTITY.match(body["lines"][0]["qty"])
    assert body["lines"][0]["discount"] == "0.00"
    assert [(row["method"], row["amount"]) for row in body["tenders"]] == [
        ("CASH", "20.00"),
        ("CARD", "15.00"),
    ]
    assert body["tenders"][0]["change_due"] == "5.00"
    assert body["tenders"][0]["cashier"] == manager.display_name
    assert body["reversals"] == [
        {
            "number": "RET-000045",
            "posted_at": body["reversals"][0]["posted_at"],
            "amount": "10.00",
            "actor": manager.display_name,
        }
    ]


def test_a_voided_sale_detail_carries_the_void_record():
    """PRD §2: a voided sale's detail shows the void record with its reason."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor, number=9, state=SaleState.VOIDED)
    make_void(sale, session, actor, reason="Rung twice.")

    body = call(api, f"/api/sales-manager/sales/{sale.number}").json()

    assert body["state"] == "VOIDED"
    assert body["void"]["by"] == actor.display_name
    assert body["void"]["reason"] == "Rung twice."
    assert body["void"]["at"]


def test_the_return_detail_shows_restock_refunds_reason_actor_and_approver():
    """§9 row 8: everything the return drawer has to render, including who approved it."""
    manager = make_user("MANAGER")
    api = signed_in(manager)
    session = make_session(manager)
    sale = make_sale(session, manager, number=118)
    line = sale.lines.first()
    reversal = make_return(
        sale,
        session,
        manager,
        number=45,
        refund_total="10.00",
        approver=manager,
        reason="Damaged goods.",
        lines=(
            (line.pk, "1.000", True, "4.00"),
            (line.pk, "0.000", False, "4.00"),
        ),
        refunds=(("CASH", "6.00"), ("CARD", "4.00")),
    )

    response = call(api, f"/api/sales-manager/returns/{reversal.number}")

    assert response.status_code == 200
    body = response.json()
    assert body["number"] == "RET-000045"
    assert body["session"] == {"ref": f"S-{session.number:06d}", "state": "OPEN"}
    assert body["original_sale"] == "000118"
    assert body["reason"] == "Damaged goods."
    assert body["actor"] == manager.display_name
    assert body["approver"] == manager.display_name
    assert [row["restock"] for row in body["lines"]] == [True, False]
    assert body["lines"][0]["unit_cost"] == "4.00"
    assert body["lines"][0]["sku"] == line.sku_snapshot
    assert body["lines"][0]["qty"] == "1.000"
    assert [(row["method"], row["amount"]) for row in body["refunds"]] == [
        ("CASH", "6.00"),
        ("CARD", "4.00"),
    ]


def test_the_detail_routes_answer_404_for_an_unknown_or_malformed_number():
    """README §6: a number that names no document is the API's 404, not a 500."""
    actor = make_user("CASHIER")
    api = signed_in(actor)

    for path in (
        "/api/sales-manager/sales/999999",
        "/api/sales-manager/sales/not-a-number",
        "/api/sales-manager/returns/999999",
        "/api/sales-manager/returns/not-a-number",
        "/api/sales-manager/sales/999999/receipt",
    ):
        assert call(api, path).status_code == 404, path


# -------------------------------------------------------------------------------- the receipt


def test_the_receipt_route_reuses_the_tills_own_payload():
    """§9 row 9, §5.4: the same payload, both titles on a mixed sale — one render model."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    customer = make_customer("ACME LTD")
    sale = make_sale(session, actor, number=123, total="30.00", customer=customer)
    tender(sale, actor, method="CASH", amount="20.00")
    tender(sale, actor, method="ON_ACCOUNT", amount="10.00")

    manager_payload = call(api, f"/api/sales-manager/sales/{sale.number}/receipt")
    till_payload = call(api, f"/api/sales/{sale.number}/receipt")

    assert manager_payload.status_code == 200
    assert manager_payload.json() == till_payload.json()
    body = manager_payload.json()
    assert body["title"] == "INVOICE"
    assert body["documents"] == [
        {"title": "RECEIPT", "total": "20.00"},
        {"title": "INVOICE", "total": "10.00"},
    ]
    assert body["voided"] is None


def test_a_voided_sale_receipt_carries_the_voided_marker():
    """PRD §3: a re-displayed receipt of a voided sale says so, with when, who and why."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor, number=5, state=SaleState.VOIDED)
    tender(sale, actor, method="CASH", amount="10.00")
    make_void(sale, session, actor, reason="Rung twice.")

    body = call(api, f"/api/sales-manager/sales/{sale.number}/receipt").json()

    assert body["voided"]["by"] == actor.display_name
    assert body["voided"]["reason"] == "Rung twice."


# -------------------------------------------------------------------------------- the hand-off


@pytest.mark.parametrize("role", ROLES)
def test_an_open_session_sale_offers_void_to_every_role(role):
    """§9 row 10, PRD §7: Void is for every role, and the hand-off writes nothing."""
    actor = make_user(role)
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor, number=123)

    body = call(api, f"/api/sales-manager/sales/{sale.number}/handoff").json()

    assert body["action"] == "VOID"
    assert body["url"] == "/sale?mode=void&sale=000123"
    assert body["reason"] is None
    explicit = call(api, f"/api/sales-manager/sales/{sale.number}/handoff?action=VOID").json()
    assert explicit["action"] == "VOID"


def test_a_posted_sale_offers_return_to_a_manager_and_403s_a_cashier():
    """§9 row 11, §6: Return is manager/admin only; a cashier's payload omits the action."""
    manager = make_user("MANAGER")
    cashier = make_user("CASHIER")
    session = make_session(manager)
    sale = make_sale(session, manager, number=118)
    session.state = SessionState.POSTED
    session.posted_by = manager
    session.posted_at = timezone.now()
    session.save()
    make_session(manager)  # a return posts into the current open session

    offered = call(signed_in(manager), f"/api/sales-manager/sales/{sale.number}/handoff")
    assert offered.json()["action"] == "RETURN"
    assert offered.json()["url"] == "/sale?mode=return&sale=000118"

    cashier_view = call(signed_in(cashier), f"/api/sales-manager/sales/{sale.number}/handoff")
    assert cashier_view.status_code == 200
    assert cashier_view.json()["action"] is None
    assert cashier_view.json()["reason"] == "Returns are recorded by a manager or an admin."

    refused = call(
        signed_in(cashier), f"/api/sales-manager/sales/{sale.number}/handoff?action=RETURN"
    )
    assert refused.status_code == 403


def test_return_is_not_offered_without_an_open_session():
    """PRD §7: with no session open the action is disabled with the sentence that says so."""
    manager = make_user("MANAGER")
    api = signed_in(manager)
    session = make_session(manager, posted=True)
    sale = make_sale(session, manager, number=118)

    body = call(api, f"/api/sales-manager/sales/{sale.number}/handoff").json()

    assert body["action"] is None
    assert body["reason"] == "Open a trading session to record a return."


def test_the_race_answers_the_tills_use_return_sentence():
    """§9 row 12, PRD §7: shown as voidable, posted before the click — a 409 that names Return."""
    manager = make_user("MANAGER")
    api = signed_in(manager)
    session = make_session(manager)
    sale = make_sale(session, manager, number=123)
    assert call(api, f"/api/sales-manager/sales/{sale.number}/handoff").json()["action"] == "VOID"

    session.state = SessionState.POSTED
    session.posted_by = manager
    session.posted_at = timezone.now()
    session.save()
    make_session(manager)

    response = call(api, f"/api/sales-manager/sales/{sale.number}/handoff?action=VOID")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "use_return"
    assert error["message"] == "This sale's session was posted — use Return instead."
    assert error["fields"]["sale"] == "000123"


def test_a_voided_sale_offers_neither_action():
    """A void is final: the hand-off names no action and says the sale is already voided."""
    manager = make_user("MANAGER")
    api = signed_in(manager)
    session = make_session(manager)
    sale = make_sale(session, manager, number=9, state=SaleState.VOIDED)
    make_void(sale, session, manager)

    probe = call(api, f"/api/sales-manager/sales/{sale.number}/handoff").json()
    assert probe["action"] is None
    assert probe["reason"] == "Sale 000009 is already voided."

    response = call(api, f"/api/sales-manager/sales/{sale.number}/handoff?action=VOID")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "already_voided"


def test_an_unknown_action_is_a_field_error():
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    sale = make_sale(session, actor, number=1)

    response = call(api, f"/api/sales-manager/sales/{sale.number}/handoff?action=REFUND")

    assert response.status_code == 400
    assert "action" in response.json()["error"]["fields"]


# ------------------------------------------------------------------------------- the purchases


def test_the_customers_purchases_are_paginated_newest_first_and_only_theirs():
    """customers spec §4: the history read, served from this surface."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    customer = make_customer("ACME LTD")
    other = make_customer("OTHER LTD")
    start = timezone.now() - timedelta(days=30)
    mine = [
        make_sale(
            session,
            actor,
            number=index,
            customer=customer,
            completed_at=start + timedelta(days=index),
        )
        for index in range(1, 31)
    ]
    make_sale(session, actor, number=99, customer=other, completed_at=start + timedelta(days=31))

    first = call(api, f"/api/sales-manager/customers/{customer.pk}/purchases")
    second = call(api, f"/api/sales-manager/customers/{customer.pk}/purchases?page=2")

    assert first.status_code == 200
    body = first.json()
    assert body["count"] == 30
    assert body["pages"] == 2
    assert body["page_size"] == 25
    assert next(row["number"] for row in body["results"]) == f"{mine[-1].number:06d}"
    assert all(row["number"] != "000099" for row in body["results"])
    assert len(second.json()["results"]) == 5
    assert body["results"][0]["session"] == {
        "ref": f"S-{session.number:06d}",
        "state": "OPEN",
    }
    assert MONEY.match(body["results"][0]["total"])
    assert body["results"][0]["state"] in {"COMPLETED", "VOIDED", "RETURNED", "PARTIALLY RETURNED"}


def test_a_purchase_row_carries_the_operator_the_lines_and_the_tenders():
    """customers PRD §6.5: operator, line count and tender methods, from this surface's row."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    session = make_session(actor)
    customer = make_customer()
    sale = make_sale(
        session,
        actor,
        number=1,
        customer=customer,
        lines=(("1.000", "6.00", "6.00"), ("2.000", "2.00", "4.00")),
    )
    tender(sale, actor, method="CASH", amount="5.00")
    tender(sale, actor, method="CARD", amount="5.00")

    (row,) = call(api, f"/api/sales-manager/customers/{customer.pk}/purchases").json()["results"]

    assert row["cashier"] == actor.display_name
    assert row["line_count"] == 2
    assert row["payments"] == ["CASH", "CARD"]
    assert row["total"] == "10.00"


def test_a_customers_purchases_404_for_an_unknown_customer():
    actor = make_user("CASHIER")
    api = signed_in(actor)

    assert call(api, "/api/sales-manager/customers/999999/purchases").status_code == 404


def test_the_purchases_route_is_not_served_from_the_customers_app():
    """Customers §4's row used to point here; the route moved so no second edge appears."""
    for path in ("/api/customers/1/purchases",):
        # The URLconf's API-wide 404 (ADR 0014 §5) is what resolves here — no customers view does.
        assert resolve(path).func is spa.api_not_found


def test_the_purchases_read_is_the_one_the_service_exposes():
    """`sales.services.purchases_for_customer` is the public read the customers row names."""
    actor = make_user("MANAGER")
    session = make_session(actor)
    customer = make_customer()
    make_sale(session, actor, number=1, customer=customer)
    make_sale(session, actor, number=2, customer=customer)

    page = services.purchases_for_customer(customer.pk)

    assert page.count == 2
    assert len(page.results) == 2


# --------------------------------------------------------------------------------- the badges


def test_every_state_badge_carries_text():
    """§9 row 14: colour is never the only signal, so every state is a word the server sends."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    make_sale(session, actor, number=1)
    partly = make_sale(session, actor, number=2, lines=(("2.000", "5.00", "10.00"),))
    make_return(
        partly,
        session,
        actor,
        number=1,
        lines=((partly.lines.first().pk, "1.000", True, "4.00"),),
    )
    fully = make_sale(session, actor, number=3)
    make_return(
        fully,
        session,
        actor,
        number=2,
        lines=((fully.lines.first().pk, "1.000", True, "4.00"),),
    )
    voided = make_sale(session, actor, number=4, state=SaleState.VOIDED)
    make_void(voided, session, actor)
    make_return(make_sale(session, actor, number=5), session, actor, number=3)

    states = {row["state"] for row in rows(api)["results"]}

    assert states == {
        "COMPLETED",
        "VOIDED",
        "PARTIALLY RETURNED",
        "RETURNED",
        "RETURN",
    }
    assert all(state.strip() for state in states)


# -------------------------------------------------------------------------------- read-only data


def test_reading_the_whole_surface_writes_nothing():
    """§9 row 13: no read may change a sale, its lines, its tenders or its reversals."""
    actor = make_user("MANAGER")
    api = signed_in(actor)
    session = make_session(actor)
    customer = make_customer()
    sale = make_sale(session, actor, number=1, customer=customer, state=SaleState.VOIDED)
    tender(sale, actor)
    make_void(sale, session, actor)
    returned = make_sale(session, actor, number=2)
    make_return(returned, session, actor, number=1)

    before = {
        "sales": Sale.objects.count(),
        "lines": SaleLine.objects.count(),
        "tenders": TenderLine.objects.count(),
        "reversals": Reversal.objects.count(),
        "refunds": RefundLine.objects.count(),
    }
    for path in (
        "/api/sales-manager/rows",
        "/api/sales-manager/rows?state=RETURNED",
        f"/api/sales-manager/sales/{sale.number}",
        f"/api/sales-manager/sales/{returned.number}",
        f"/api/sales-manager/sales/{returned.number}/receipt",
        f"/api/sales-manager/sales/{returned.number}/handoff",
        "/api/sales-manager/returns/1",
        f"/api/sales-manager/customers/{customer.pk}/purchases",
    ):
        assert call(api, path).status_code in {200, 409}, path

    after = {
        "sales": Sale.objects.count(),
        "lines": SaleLine.objects.count(),
        "tenders": TenderLine.objects.count(),
        "reversals": Reversal.objects.count(),
        "refunds": RefundLine.objects.count(),
    }
    assert after == before


def test_the_ledger_module_is_where_the_queries_live():
    """Task/card §5: `sales.services.ledger` owns every query the views only parse for."""
    assert services.ledger is ledger
    for name in (
        "rows",
        "sale_detail",
        "return_detail",
        "purchases_for_customer",
    ):
        assert callable(getattr(ledger, name))
