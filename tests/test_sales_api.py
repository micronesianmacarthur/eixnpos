"""The till's `/api` surface, end to end: every route of sales spec §6 and every role (PRD §1.2, §3,
§7, §8, §9, §10).

The role matrix of PRD "Users and permissions" is asserted as a matrix: cashier, manager and admin
each drive every route and only the two return routes refuse a cashier. Opening a session is its
own parametrized row because it needs a store with nothing open — every other route needs a
session that exists.

What else this file owns, and why it lives at the wire rather than in the services suites:

* **The one response for a completion.** The sale and its receipt come back together and agree
  with each other, so the screen cannot show a total the sale does not have (card, §6).
* **The receipt's title.** `RECEIPT` for money, `INVOICE` when any tender was on account, both
  documents' figures for a mixed sale, and the void marker once the sale is reversed (PRD §8.1,
  acceptance #9).
* **Idempotency.** A replayed `Idempotency-Key` returns the first document instead of ringing a
  second sale, and a key reused with a different body is the 409 (README §6).
* **The envelope.** Every refusal is `{"error": {"code", "message", "fields"?}}` with the stable
  code the card names — `no_open_session`, `session_posted`, `insufficient_stock`,
  `credit_limit_exceeded`, `already_voided`, `over_return`, `refund_mismatch`, `use_return`.
* **The absent route.** There is no session-post path on this surface: posting is the close
  register's act (PRD §1.3, ADR 0007), so its absence is asserted rather than assumed.
* **Precision at the boundary.** Money is a 2dp string, quantities a 3dp string, timestamps
  ISO-8601 in the shop's offset (README §3, §4).

The screens half of the spec (the `/sale` and `/receipt` screens) belongs to the SPA build —
there is no `web/` tree yet — so this file owns the §8 invariants on the wire only.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from itertools import count
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db.models import F
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos import spa
from eixnpos.apps.app_settings.models import TaxCategory, TaxRate
from eixnpos.apps.customers.models import Customer
from eixnpos.apps.inventory.models import FifoLayer, Product, Source
from eixnpos.apps.sales import services
from eixnpos.apps.sales.models import (
    Reversal,
    ReversalKind,
    Sale,
    SaleState,
    SessionState,
    TradingSession,
    TradingSessionAuditEntry,
)
from eixnpos.apps.users.services import pin_fingerprint

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)
PIN_SEQUENCE = count(8000)

PASSWORD = "correct horse"

ROLES = ("CASHIER", "MANAGER", "ADMIN")

MONEY = re.compile(r"^-?\d+\.\d{2}$")
QUANTITY = re.compile(r"^-?\d+\.\d{3}$")


# ------------------------------------------------------------------------------------ fixtures


def make_user(role: str = "CASHIER") -> User:
    """An account with a real PIN hash; a manager's sale needs no approval (users PRD §4.2)."""
    number = next(_seq)
    pin = str(next(PIN_SEQUENCE))
    user = User.objects.create(
        username=f"tillapi{number}",
        display_name=f"TILL API {number}",
        role=role,
        password=make_password(PASSWORD),
        pin_hash=make_password(pin),
        pin_fingerprint=pin_fingerprint(pin),
        is_staff=role == "ADMIN",
        is_superuser=role == "ADMIN",
    )
    user.pin = pin
    return user


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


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
    name: str | None = None,
    active: bool = True,
) -> Product:
    return Product.objects.create(
        sku=f"api-{next(_seq):04d}",
        name=name or f"RUNG PRODUCT {next(_seq)}",
        kind=kind,
        tax_category=taxed_category(),
        cost_price=Decimal(cost),
        retail_price=Decimal(price),
        is_active=active,
    )


def stock(product: Product, qty: str, cost: str = "4.00") -> FifoLayer:
    """An opening layer plus the on-hand it explains; the ledger's own rules are inventory's."""
    layer = FifoLayer.objects.create(
        product=product,
        qty_received=Decimal(qty),
        qty_remaining=Decimal(qty),
        unit_cost=Decimal(cost),
        received_at=timezone.now(),
        source_type=Source.OPENING_STOCK,
        source_id=None,
    )
    Product.objects.filter(pk=product.pk).update(on_hand_qty=F("on_hand_qty") + Decimal(qty))
    return layer


def open_session(actor: User, opening_float: str = "100.00") -> TradingSession:
    return services.open_session(actor, opening_float)


def post_session(session: TradingSession) -> TradingSession:
    """Post the session the way the close register does (§1.3: one-way, stamped)."""
    session.state = SessionState.POSTED
    session.posted_by = session.opened_by
    session.posted_at = timezone.now()
    session.save()
    return session


def line(product: Product, qty: str = "1.000", **extra) -> dict[str, Any]:
    return {"product_id": product.pk, "qty": qty, **extra}


def cash(amount: Any, change: str | None = None) -> dict[str, Any]:
    tender: dict[str, Any] = {"method": "CASH", "amount": amount}
    if change is not None:
        tender["change_due"] = change
    return tender


def credit_customer(*, limit: str = "1000.00", balance: str = "0.00") -> Customer:
    """A customer with a live credit profile, so an On Account tender has a ceiling to charge."""
    return Customer.objects.create(
        name=f"CREDIT {next(_seq)}",
        credit_enabled=True,
        credit_limit=Decimal(limit),
        credit_balance=Decimal(balance),
    )


def call(
    api: APIClient,
    method: str,
    path: str,
    data: Any = None,
    *,
    key: str | None = None,
) -> Any:
    """One request; `key` rides the `Idempotency-Key` header every state-changing POST takes."""
    extra = {} if key is None else {"HTTP_IDEMPOTENCY_KEY": key}
    if method == "get":
        return api.get(path, **extra)
    if method == "post":
        return api.post(path, data or {}, format="json", **extra)
    raise AssertionError(f"unsupported method {method!r}")


def envelope(response) -> dict[str, Any]:
    """The one refusal envelope (README §6), unwrapped for a readable assertion."""
    return response.json()["error"]


def rung_sale(actor: User, product: Product, tenders: list[dict[str, Any]], **extra) -> Any:
    """A completed sale through the service, as the till would have rung it."""
    return services.complete_sale(actor, [line(product)], tenders, **extra)


def store_with_a_posted_sale_and_an_open_one(actor: User) -> tuple[Product, Any, Any]:
    """The till's two-sale world: a posted sale to return against, a live one to void.

    Returns `(product, posted, live)`: the product both sales share, the DTO of the sale in the
    session that was posted, and the DTO of the sale still in the open session.
    """
    product = make_product()
    stock(product, "20")

    first = open_session(actor)
    posted = rung_sale(actor, product, [cash("10.00")])
    post_session(first)

    open_session(actor)
    live = rung_sale(actor, product, [cash("10.00")])
    return product, posted, live


# ---------------------------------------------------------------------------------- the surface


def test_the_eight_spec_routes_resolve_to_the_till_surface():
    """§6: the eight paths of the table are this app's, at `/api`, with the numbers as ints."""
    expected = {
        "sales-session": "SessionView",
        "sales-session-current": "SessionCurrentView",
        "sales-search": "SaleSearchView",
        "sales-complete": "SaleCompleteView",
        "sales-receipt": "SaleReceiptView",
        "sales-void": "SaleVoidView",
        "sales-return-preview": "SaleReturnPreviewView",
        "sales-return": "SaleReturnView",
    }
    paths = {
        "sales-session": "/api/session",
        "sales-session-current": "/api/session/current",
        "sales-search": "/api/sales/search",
        "sales-complete": "/api/sales/complete",
        "sales-receipt": "/api/sales/123/receipt",
        "sales-void": "/api/sales/123/void",
        "sales-return-preview": "/api/sales/123/return/preview",
        "sales-return": "/api/sales/123/return",
    }
    for name, path in paths.items():
        match = resolve(path)
        assert match.url_name == name
        assert match.func.view_class.__name__ == expected[name]
    assert len(expected) == 8


def test_there_is_no_session_post_route_on_this_surface():
    """PRD §1.3, ADR 0007: posting is Close's act and the only path to it is the close register."""
    for path in ("/api/session/post", "/api/session/1/post"):
        # ADR 0014 §5 gives the URLconf an API-wide 404, so an unrouted `/api/…` path resolves to
        # that view and to nothing else: no feature view answers it.
        assert resolve(path).func is spa.api_not_found

    actor = make_user("CASHIER")
    session = open_session(actor)

    response = call(signed_in(actor), "post", "/api/session/post", {"session": session.pk})

    # No feature view ran: the API's own 404 answers, and the session is untouched.
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert TradingSession.objects.get(pk=session.pk).state == SessionState.OPEN


# ------------------------------------------------------------------------------------ the session


@pytest.mark.parametrize("role", ROLES)
def test_every_role_may_open_the_session_with_its_float(role):
    """PRD §1.2: any signed-in account opens, and opening is audited with the declared float."""
    actor = make_user(role)
    api = signed_in(actor)

    response = call(api, "post", "/api/session", {"opening_float": "200.005"})

    assert response.status_code == 201
    session = response.json()["session"]
    stored = TradingSession.objects.get(pk=session["id"])
    assert stored.state == SessionState.OPEN
    assert stored.opened_by_id == actor.pk
    # README §3: the float is money at the 2dp boundary, rounded half-up rather than truncated.
    assert session["opening_float"] == "200.01"
    assert session["ref"] == f"S-{stored.number:06d}"
    assert session["opened_by"] == actor.display_name
    assert session["opened_by_id"] == actor.pk
    assert session["state"] == "OPEN"
    assert session["age_minutes"] == 0
    assert MONEY.match(session["opening_float"])
    audited = TradingSessionAuditEntry.objects.filter(subject_id=stored.pk, action="opened")
    assert audited.count() == 1


def test_a_second_open_is_409_already_open_naming_the_session_in_the_way():
    """PRD §1.2, acceptance #2: the refusal names the open session and writes nothing."""
    actor = make_user("CASHIER")
    api = signed_in(actor)
    first = call(api, "post", "/api/session", {"opening_float": "100.00"}).json()["session"]

    response = call(api, "post", "/api/session", {"opening_float": "50.00"})

    assert response.status_code == 409
    error = envelope(response)
    assert error["code"] == "already_open"
    assert error["fields"]["session"] == first["ref"]
    assert f"Session {first['ref']} is already open" in error["message"]
    assert TradingSession.objects.count() == 1


def test_the_session_bar_answers_null_when_nothing_is_open():
    """PRD §1.5: no open session is a normal answer, so the till can show its blocking state."""
    api = signed_in(make_user("CASHIER"))

    response = call(api, "get", "/api/session/current")

    assert response.status_code == 200
    assert response.json() == {"session": None}


def test_the_session_bar_shows_the_open_session_its_float_and_how_old_it_is():
    """PRD §1.2, §1.4: the bar's five facts, with the age of a forgotten session visible."""
    actor = make_user("MANAGER")
    session = open_session(actor, "150.00")

    response = call(signed_in(actor), "get", "/api/session/current")

    assert response.status_code == 200
    row = response.json()["session"]
    assert row["ref"] == f"S-{session.number:06d}"
    assert row["opening_float"] == "150.00"
    assert row["opened_by"] == actor.display_name
    assert row["age_minutes"] == 0
    # README §4: the timestamp is the shop's offset, so the browser never converts it.
    assert row["opened_at"].endswith(("+11:00", "+10:00")), row["opened_at"]

    # PRD §1.4: age is evidence, not a stored counter. The service reads the clock it is given,
    # and a session is immutable (OPEN → POSTED only), so the clock is how the age is aged.
    aged = services.current_session(now=timezone.now() + timedelta(minutes=95))
    assert aged is not None
    assert aged.age_minutes >= 95


@pytest.mark.parametrize("role", ROLES)
def test_every_role_may_read_the_session_bar(role):
    actor = make_user(role)
    open_session(actor)

    response = call(signed_in(actor), "get", "/api/session/current")

    assert response.status_code == 200
    assert response.json()["session"]["ref"].startswith("S-")


# ------------------------------------------------------------------------------------- the search


def test_the_search_delegates_to_inventory_and_is_capped_at_fifteen():
    """PRD §3.1, card §6: the till's hit list is inventory's capped one, not a catalogue dump."""
    actor = make_user("CASHIER")
    for index in range(20):
        make_product(name=f"WIDGET {index:02d}")
    make_product(name="WIDGET ARCHIVED", active=False)

    response = call(signed_in(actor), "get", "/api/sales/search?q=widget")

    assert response.status_code == 200
    hits = response.json()
    assert len(hits) == 15
    assert [hit["name"] for hit in hits] == sorted(hit["name"] for hit in hits)
    assert all(hit["name"] != "WIDGET ARCHIVED" for hit in hits)
    assert MONEY.match(hits[0]["retail_price"])
    assert QUANTITY.match(hits[0]["on_hand_qty"])


@pytest.mark.parametrize("term", ["", "   ", "q"])
def test_an_empty_or_short_search_answers_nothing_at_all(term):
    """PRD §3.1: an empty search shows nothing — never the whole catalogue."""
    actor = make_user("CASHIER")
    make_product(name="ANYTHING AT ALL")
    make_product(name="QUIET THING")

    response = call(signed_in(actor), "get", f"/api/sales/search?q={term}")

    assert response.status_code == 200
    assert response.json() == []


# --------------------------------------------------------------------------------- completion


def test_a_cashier_completes_a_sale_and_gets_the_receipt_beside_it():
    """PRD §6, §7, §8.1: one response, the sale and its receipt, agreeing with each other."""
    cashier = make_user("CASHIER")
    open_session(cashier)
    product = make_product(price="10.00")
    stock(product, "5")

    response = call(
        signed_in(cashier),
        "post",
        "/api/sales/complete",
        {"cart": [line(product, "2.000")], "tenders": [cash("20.00")]},
        key="complete-1",
    )

    assert response.status_code == 201
    body = response.json()
    sale, receipt = body["sale"], body["receipt"]

    assert sale["state"] == SaleState.COMPLETED
    assert sale["number"] >= 1
    assert sale["reference"] == f"{sale['number']:06d}"
    assert (sale["subtotal"], sale["tax_total"], sale["total"]) == ("17.86", "2.14", "20.00")
    assert sale["lines"][0]["qty"] == "2.000"
    assert sale["tenders"][0]["method"] == "CASH"

    # The receipt is the same money, read back from the same row: it cannot diverge (§6).
    assert receipt["number"] == sale["reference"]
    assert receipt["total"] == sale["total"] == "20.00"
    assert receipt["subtotal"] == sale["subtotal"]
    assert receipt["tax_included"] == sale["tax_total"] == "2.14"
    assert receipt["discounts"] == "0.00"
    assert receipt["session_ref"] == sale["session_reference"]
    assert receipt["cashier"] == cashier.display_name
    assert receipt["customer"] is None
    assert receipt["change_due"] == "0.00"
    assert all(MONEY.match(value) for value in (receipt["total"], receipt["subtotal"]))


def test_a_replayed_completion_returns_the_first_sale_and_writes_only_one():
    """PRD §7, acceptance #8; README §6: the same key returns the same sale, not a second one."""
    cashier = make_user("CASHIER")
    open_session(cashier)
    product = make_product()
    stock(product, "5")
    api = signed_in(cashier)
    body = {"cart": [line(product)], "tenders": [cash("10.00")]}

    first = call(api, "post", "/api/sales/complete", body, key="replay-1")
    again = call(api, "post", "/api/sales/complete", body, key="replay-1")

    assert first.status_code == again.status_code == 201
    assert again.json()["sale"] == first.json()["sale"]
    assert again.json()["receipt"] == first.json()["receipt"]
    assert Sale.objects.count() == 1

    reused = call(
        api,
        "post",
        "/api/sales/complete",
        {"cart": [line(product, "2.000")], "tenders": [cash("20.00")]},
        key="replay-1",
    )
    assert reused.status_code == 409
    assert envelope(reused)["code"] == "idempotency_key_reused"
    assert Sale.objects.count() == 1


def test_a_cashier_completes_and_voids_and_the_receipt_carries_the_void_marker():
    """PRD §9.2, §9.4, §8.1: any role voids, with a reason, and the receipt says so afterwards."""
    cashier = make_user("CASHIER")
    open_session(cashier)
    product = make_product()
    stock(product, "5")
    api = signed_in(cashier)

    completed = call(
        api,
        "post",
        "/api/sales/complete",
        {
            "cart": [line(product)],
            "tenders": [cash("10.00")],
        },
    )
    assert completed.status_code == 201
    number = completed.json()["sale"]["number"]
    reference = completed.json()["sale"]["reference"]
    assert completed.json()["receipt"]["voided"] is None

    response = call(
        api,
        "post",
        f"/api/sales/{number}/void",
        {"reason": "Rung the wrong item."},
        key="void-1",
    )

    assert response.status_code == 200
    void = response.json()
    assert void["kind"] == ReversalKind.VOID
    assert void["number"] is None and void["reference"] is None
    assert void["original_sale_id"] == completed.json()["sale"]["id"]
    assert void["original_sale_reference"] == reference
    assert void["reason"] == "Rung the wrong item."
    assert void["refund_total"] == "10.00"
    assert void["refunds"][0]["method"] == "CASH"
    assert Sale.objects.get(number=number).state == SaleState.VOIDED

    receipt = call(api, "get", f"/api/sales/{number}/receipt")

    assert receipt.status_code == 200
    body = receipt.json()
    assert body["voided"] == {
        "at": void["at"],
        "by": cashier.display_name,
        "reason": "Rung the wrong item.",
    }
    # PRD §9.4: the sale keeps its number and its tender lines, so the re-display still shows
    # what was taken and now what was given back.
    assert body["number"] == reference
    assert body["total"] == "10.00"
    assert body["tenders"][0]["amount"] == "10.00"


def test_a_padded_sale_number_resolves_the_same_receipt():
    """PRD "Sale number": the pad is presentation, so `000001` and `1` are the same sale."""
    cashier = make_user("CASHIER")
    open_session(cashier)
    product = make_product()
    stock(product, "5")
    api = signed_in(cashier)
    number = call(
        api, "post", "/api/sales/complete", {"cart": [line(product)], "tenders": [cash("10.00")]}
    ).json()["sale"]["number"]

    plain = call(api, "get", f"/api/sales/{number}/receipt")
    padded = call(api, "get", f"/api/sales/{number:06d}/receipt")

    assert plain.status_code == padded.status_code == 200
    assert plain.json() == padded.json()


def test_an_unknown_sale_number_is_the_apis_404():
    """README §6: a missing record is `404 not_found`, not a 500 and not an empty receipt."""
    api = signed_in(make_user("MANAGER"))

    response = call(api, "get", "/api/sales/999999/receipt")

    assert response.status_code == 404
    assert envelope(response)["code"] == "not_found"


# ------------------------------------------------------------------------------------- the receipt


def test_the_receipt_title_flips_to_invoice_when_part_of_the_sale_is_on_account():
    """PRD §8.1, acceptance #9: RECEIPT for money, INVOICE for credit, both for a mixed sale."""
    manager = make_user("MANAGER")
    open_session(manager)
    product = make_product(price="10.00")
    stock(product, "5")
    customer = credit_customer(limit="100.00")
    api = signed_in(manager)

    sale = call(
        api,
        "post",
        "/api/sales/complete",
        {
            "cart": {"customer": customer.pk, "lines": [line(product)]},
            "tenders": [cash("5.00"), {"method": "ON_ACCOUNT", "amount": "5.00"}],
        },
    )

    assert sale.status_code == 201
    receipt = sale.json()["receipt"]
    assert receipt["title"] == services.INVOICE_TITLE == "INVOICE"
    assert receipt["customer"] == customer.name
    assert receipt["total"] == "10.00"
    assert receipt["tenders"] == [
        {"method": "CASH", "label": "Cash", "amount": "5.00", "change_due": None},
        {"method": "ON_ACCOUNT", "label": "On account", "amount": "5.00", "change_due": None},
    ]
    # PRD §8.1: both documents under the one sale number, each totalled by the service.
    assert receipt["documents"] == [
        {"title": "RECEIPT", "total": "5.00"},
        {"title": "INVOICE", "total": "5.00"},
    ]


def test_a_fully_paid_sale_prints_one_receipt_and_a_fully_charged_one_only_an_invoice():
    """PRD §8.1: the title is the money's, so a pure cash sale has no invoice side."""
    manager = make_user("MANAGER")
    open_session(manager)
    product = make_product(price="10.00")
    stock(product, "5")
    customer = credit_customer()
    api = signed_in(manager)

    paid = call(
        api,
        "post",
        "/api/sales/complete",
        {"cart": [line(product)], "tenders": [cash("10.00")]},
    ).json()
    charged = call(
        api,
        "post",
        "/api/sales/complete",
        {
            "cart": {"customer": customer.pk, "lines": [line(product)]},
            "tenders": [{"method": "ON_ACCOUNT", "amount": "10.00"}],
        },
    ).json()

    assert paid["receipt"]["title"] == "RECEIPT"
    assert paid["receipt"]["documents"] == [{"title": "RECEIPT", "total": "10.00"}]
    assert charged["receipt"]["title"] == "INVOICE"
    assert charged["receipt"]["documents"] == [{"title": "INVOICE", "total": "10.00"}]


def test_the_receipt_prints_change_due_and_documents_only_the_money_kept():
    """PRD §6.2, §8.1; decision S11: change is recorded on the receipt and is not shop revenue."""
    cashier = make_user("CASHIER")
    open_session(cashier)
    product = make_product(price="10.00")
    stock(product, "5")
    api = signed_in(cashier)

    receipt = call(
        api,
        "post",
        "/api/sales/complete",
        {"cart": [line(product)], "tenders": [cash("20.00", change="10.00")]},
        key="change-1",
    ).json()["receipt"]

    assert receipt["tenders"] == [
        {"method": "CASH", "label": "Cash", "amount": "20.00", "change_due": "10.00"}
    ]
    assert receipt["change_due"] == "10.00"
    assert receipt["documents"] == [{"title": "RECEIPT", "total": "10.00"}]


# ------------------------------------------------------------------------------- return endpoint


def test_a_manager_previews_a_posted_sale_and_returns_it_into_the_open_session():
    """PRD §10.3, §10.4: one row per line, the suggested split, then a RET- document."""
    manager = make_user("MANAGER")
    product, posted, _live = store_with_a_posted_sale_and_an_open_one(manager)
    api = signed_in(manager)
    line_id = posted.lines[0].id

    preview = call(api, "post", f"/api/sales/{posted.number}/return/preview", {})

    assert preview.status_code == 200
    body = preview.json()
    current = TradingSession.objects.get(state=SessionState.OPEN)
    assert body["sale_id"] == posted.id
    assert body["sale_reference"] == posted.reference
    assert body["session_id"] == current.pk
    assert body["session_reference"] == f"S-{current.number:06d}"
    assert body["lines"] == [
        {
            "line_id": line_id,
            "product_id": product.pk,
            "sku": posted.lines[0].sku,
            "name": posted.lines[0].name,
            "qty_sold": "1.000",
            "qty_returned": "0.000",
            "qty_remaining": "1.000",
            "unit_price": "10.00",
            "unit_cost": "4.00",
            "remaining_value": "10.00",
        }
    ]
    assert body["returnable_value"] == "10.00"
    assert body["suggested_refunds"] == [{"method": "CASH", "amount": "10.00"}]

    posted_return = call(
        api,
        "post",
        f"/api/sales/{posted.number}/return",
        {"lines": [{"line_id": line_id, "qty": "1.000"}], "reason": "Damaged on the way home."},
        key="return-1",
    )

    assert posted_return.status_code == 201
    reversal = posted_return.json()
    assert reversal["kind"] == ReversalKind.RETURN
    assert reversal["reference"] == "RET-000001"
    assert reversal["original_sale_reference"] == posted.reference
    assert reversal["refund_total"] == "10.00"
    assert reversal["approver_id"] == manager.pk
    assert reversal["reason"] == "Damaged on the way home."
    # PRD §10.5: the original sale is untouched; only the document exists.
    assert Sale.objects.get(pk=posted.id).state == SaleState.COMPLETED

    after = call(api, "post", f"/api/sales/{posted.number}/return/preview", {})
    assert after.json()["lines"][0]["qty_remaining"] == "0.000"
    assert after.json()["returnable_value"] == "0.00"


def test_a_replayed_return_returns_the_first_document():
    """README §6: the same key on the return returns the RET- number it already allocated."""
    manager = make_user("MANAGER")
    _product, posted, _live = store_with_a_posted_sale_and_an_open_one(manager)
    api = signed_in(manager)
    body = {"lines": [{"line_id": posted.lines[0].id, "qty": "1.000"}], "reason": "Wrong size."}

    first = call(api, "post", f"/api/sales/{posted.number}/return", body, key="return-replay")
    again = call(api, "post", f"/api/sales/{posted.number}/return", body, key="return-replay")

    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    assert Reversal.objects.filter(kind=ReversalKind.RETURN).count() == 1


def test_a_replayed_void_returns_the_first_reversal():
    """README §6: a double-submitted void replays instead of failing on `already_voided`."""
    cashier = make_user("CASHIER")
    open_session(cashier)
    product = make_product()
    stock(product, "5")
    api = signed_in(cashier)
    number = call(
        api, "post", "/api/sales/complete", {"cart": [line(product)], "tenders": [cash("10.00")]}
    ).json()["sale"]["number"]

    first = call(api, "post", f"/api/sales/{number}/void", {"reason": "Mistake."}, key="void-1")
    again = call(api, "post", f"/api/sales/{number}/void", {"reason": "Mistake."}, key="void-1")

    assert first.status_code == again.status_code == 200
    assert again.json() == first.json()
    assert Reversal.objects.filter(kind=ReversalKind.VOID).count() == 1


def test_the_return_refusals_keep_their_codes_at_the_wire():
    """PRD §10.2, §10.4, §14; decision S4: state conflicts are 409, business rules 422."""
    manager = make_user("MANAGER")
    _product, posted, _live = store_with_a_posted_sale_and_an_open_one(manager)
    api = signed_in(manager)
    line_id = posted.lines[0].id
    path = f"/api/sales/{posted.number}/return"

    over = call(
        api,
        "post",
        path,
        {"lines": [{"line_id": line_id, "qty": "2.000"}], "reason": "Too many."},
    )
    assert over.status_code == 409
    assert envelope(over)["code"] == "over_return"
    assert envelope(over)["fields"]["remaining"] == "1.000"

    mismatch = call(
        api,
        "post",
        path,
        {
            "lines": [{"line_id": line_id, "qty": "1.000"}],
            "refunds": [{"method": "CASH", "amount": "5.00"}],
            "reason": "Wrong refund.",
        },
    )
    assert mismatch.status_code == 422
    assert envelope(mismatch)["code"] == "refund_mismatch"
    assert envelope(mismatch)["fields"]["returned_value"] == "10.00"

    ok = call(
        api,
        "post",
        path,
        {"lines": [{"line_id": line_id, "qty": "0.000"}], "reason": "Nothing back."},
    )
    assert ok.status_code == 400
    assert envelope(ok)["code"] == "validation_error"


def test_a_void_of_a_posted_sale_names_return_and_a_second_void_says_already_voided():
    """PRD §9.2, decision S12: a posted sale is returned, and void is final."""
    cashier = make_user("CASHIER")
    _product, posted, live = store_with_a_posted_sale_and_an_open_one(cashier)
    api = signed_in(cashier)

    posted_void = call(
        api, "post", f"/api/sales/{posted.number}/void", {"reason": "Late."}, key="late-void"
    )
    assert posted_void.status_code == 409
    assert envelope(posted_void)["code"] == "use_return"

    first = call(api, "post", f"/api/sales/{live.number}/void", {"reason": "Mistake."}, key="v1")
    assert first.status_code == 200
    second = call(api, "post", f"/api/sales/{live.number}/void", {"reason": "Again."}, key="v2")
    assert second.status_code == 409
    assert envelope(second)["code"] == "already_voided"


def test_a_return_with_no_open_session_uses_the_prds_return_sentence():
    """PRD §10.2, acceptance #13: no session to post the return into, in the PRD's own words."""
    manager = make_user("MANAGER")
    product = make_product()
    stock(product, "5")
    session = open_session(manager)
    posted = rung_sale(manager, product, [cash("10.00")])
    post_session(session)
    api = signed_in(manager)

    preview = call(api, "post", f"/api/sales/{posted.number}/return/preview", {})
    post = call(
        api,
        "post",
        f"/api/sales/{posted.number}/return",
        {"lines": [{"line_id": posted.lines[0].id, "qty": "1.000"}], "reason": "No session."},
    )

    for response in (preview, post):
        assert response.status_code == 409
        assert envelope(response)["code"] == "no_open_session"
        assert envelope(response)["message"] == "Open a trading session to record a return."


# ---------------------------------------------------------------------------------- role matrix


#: Every route that needs an existing session, and the body the route takes. `{posted}` and
#: `{live}` are filled from the store's two sales; `store_with_a_posted_sale_and_an_open_one`
#: builds them. `POST /api/session` is the ninth row and has its own parametrized test above,
#: because it needs a store with nothing open.
MATRIX = (
    ("get", "/api/session/current", None),
    ("get", "/api/sales/search?q=rung", None),
    ("post", "/api/sales/complete", "complete"),
    ("get", "/api/sales/{live}/receipt", None),
    ("post", "/api/sales/{live}/void", "void"),
    ("post", "/api/sales/{posted}/return/preview", "preview"),
    ("post", "/api/sales/{posted}/return", "return"),
)


def matrix_body(how: str | None, product: Product, posted: Any) -> tuple[Any, str | None]:
    """The body and `Idempotency-Key` one matrix row sends."""
    if how is None:
        return None, None
    if how == "complete":
        return {"cart": [line(product)], "tenders": [cash("10.00")]}, "matrix-complete"
    if how == "void":
        return {"reason": "Rung twice."}, "matrix-void"
    if how == "preview":
        return {}, None
    if how == "return":
        return {"lines": [{"line_id": posted.lines[0].id, "qty": "1.000"}], "reason": "Back."}, (
            "matrix-return"
        )
    raise AssertionError(f"unknown matrix body {how!r}")


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("method,template,how", MATRIX)
def test_the_role_matrix_holds_on_every_route(role, method, template, how):
    """PRD "Users and permissions": every role rings, opens, voids and reads; only the two return
    routes refuse a cashier, and they refuse it as a 403 rather than an empty answer."""
    actor = make_user(role)
    product, posted, live = store_with_a_posted_sale_and_an_open_one(actor)
    path = template.format(posted=posted.number, live=live.number)
    body, key = matrix_body(how, product, posted)

    response = call(signed_in(actor), method, path, body, key=key)

    refund_route = template.endswith(("/return", "/return/preview"))
    if refund_route and role == "CASHIER":
        assert response.status_code == 403, response.content
        assert envelope(response)["code"] == "permission_denied"
    else:
        assert response.status_code in (200, 201), response.content
        assert "error" not in response.json()


@pytest.mark.parametrize("role", ROLES)
def test_a_cashier_reads_the_receipt_of_a_posted_sale(role):
    """PRD "Users and permissions": viewing the completed-sale receipt is every role's."""
    actor = make_user(role)
    _product, posted, _live = store_with_a_posted_sale_and_an_open_one(actor)

    response = call(signed_in(actor), "get", f"/api/sales/{posted.number}/receipt")

    assert response.status_code == 200
    assert response.json()["title"] == "RECEIPT"


def test_an_unauthenticated_call_is_refused_with_the_envelope():
    """README §5: `/api/*` is authenticated; the refusal is the one envelope, never HTML."""
    response = APIClient().get("/api/session/current")

    assert response.status_code in (401, 403)
    assert envelope(response)["code"] in ("not_authenticated", "permission_denied")


# ------------------------------------------------------------------------------ the till's refusals


def test_completion_refusals_keep_their_codes_at_the_wire():
    """Card §6: `no_open_session`, `session_posted`, `insufficient_stock` as the till reads them."""
    cashier = make_user("CASHIER")
    product = make_product(price="10.00")
    stock(product, "1")
    api = signed_in(cashier)
    body = {"cart": [line(product)], "tenders": [cash("10.00")]}

    none_open = call(api, "post", "/api/sales/complete", body)
    assert none_open.status_code == 409
    assert envelope(none_open)["code"] == "no_open_session"

    session = open_session(cashier)
    short = call(
        api,
        "post",
        "/api/sales/complete",
        {"cart": [line(product, "2.000")], "tenders": [cash("20.00")]},
    )
    assert short.status_code == 422
    assert envelope(short)["code"] == "insufficient_stock"

    post_session(session)
    posted = call(api, "post", "/api/sales/complete", body)
    assert posted.status_code == 409
    assert envelope(posted)["code"] == "session_posted"
    assert envelope(posted)["fields"]["session"].startswith("S-")


def test_an_on_account_tender_beyond_the_credit_ceiling_is_credit_limit_exceeded():
    """PRD §5, customers PRD §2.4: the customer's limit is the hard ceiling, refused as a 422."""
    manager = make_user("MANAGER")
    open_session(manager)
    product = make_product(price="10.00")
    stock(product, "5")
    customer = credit_customer(limit="5.00")

    response = call(
        signed_in(manager),
        "post",
        "/api/sales/complete",
        {
            "cart": {"customer": customer.pk, "lines": [line(product)]},
            "tenders": [{"method": "ON_ACCOUNT", "amount": "10.00"}],
        },
    )

    assert response.status_code == 422
    assert envelope(response)["code"] == "credit_limit_exceeded"
