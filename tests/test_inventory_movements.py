"""The product ledger read per **source document** (PRD §3.4; spec §7, §9 "Movement grouping").

The ledger is written per FIFO layer and read per document. These tests own that read shape at
the wire: a sale that drew on four layers is one line at `-4` with the four layer movements
nested beneath it, a void beside it is its own `+4` line, a movement with no `source_id` is never
merged with another, the document's `on_hand_after` is what its last layer left, a document whose
layers cost different prices answers `unit_cost: null` (the screen's "mixed"), and the page
envelope counts documents rather than layers.

Rows are seeded through the services that write them — `inventory` for opening stock, `sales` for
a sale and its void — because the grouping can only be right if it reads the rows those writers
actually produce. No expected number here is recomputed from a service result the screen would
not also see.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from itertools import count
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.db.models import F
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import TaxCategory, TaxRate
from eixnpos.apps.inventory import services
from eixnpos.apps.inventory.models import FifoLayer, Product, Source, StockMovement
from eixnpos.apps.sales import services as sales
from eixnpos.apps.sales.models import Sale
from eixnpos.apps.users.services import pin_fingerprint
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)
PIN_SEQUENCE = count(7000)

PASSWORD = "correct horse"


# ------------------------------------------------------------------------------- fixtures/helpers


def make_user(username: str | None = None, role: str = "CASHIER") -> User:
    """An account with a real PIN hash, so sales' approval check has something to verify."""
    pin = str(next(PIN_SEQUENCE))
    user = User.objects.create(
        username=username or f"ledger{next(_seq)}",
        display_name=f"LEDGER {next(_seq)}",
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


def taxed_category(rate: str = "0.00") -> TaxCategory:
    """A tax band with one rate in force since long ago, so "today" resolves to it."""
    category = TaxCategory.objects.create(name=f"GST{next(_seq)}")
    TaxRate.objects.create(
        category=category,
        rate=Decimal(rate),
        effective_from=date(2020, 1, 1),
        reason="A rate for the test to extract.",
    )
    return category


def make_product(price: str = "10.00", cost: str = "4.00") -> Product:
    return Product.objects.create(
        sku=f"mvt-{next(_seq):04d}",
        name=f"LEDGER PRODUCT {next(_seq)}",
        kind=Product.Kind.STOCKED,
        tax_category=taxed_category(),
        cost_price=Decimal(cost),
        retail_price=Decimal(price),
    )


def stock(product: Product, qty: str, cost: str, *, hours_ago: int = 0) -> FifoLayer:
    """A layer plus the on-hand it explains; the ledger's own rules are inventory's to enforce."""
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


def open_session(role: str = "CASHIER") -> tuple[User, Any]:
    actor = make_user(role=role)
    NumberSequence.objects.update_or_create(name="sale", defaults={"next_value": 0})
    return actor, sales.open_session(actor, "100.00")


def sale_line(product: Product, qty: str = "1.000") -> dict[str, Any]:
    return {"product_id": product.pk, "qty": qty}


def cash(amount: str) -> dict[str, str]:
    return {"method": "CASH", "amount": amount}


def sale_of(dto: Any) -> Sale:
    return Sale.objects.get(pk=dto.id)


# ------------------------------------------------------------------------------- grouping reads


def test_a_sale_reading_four_layers_is_one_line_with_four_nested_movements():
    """spec §9 Movement grouping, PRD §3.4: the document is the line, the layers are the detail."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    for index, cost in enumerate(("1.00", "1.10", "1.20", "1.30")):
        stock(product, "1", cost, hours_ago=4 - index)

    dto = sales.complete_sale(actor, [sale_line(product, "4.000")], [cash("40.00")])
    voided = sales.void_sale(actor, sale_of(dto), "Rung the wrong quantity.")

    body = signed_in(actor).get(f"/api/products/{product.pk}/movements").json()

    # Five layer movements behind two documents: the page counts documents.
    assert StockMovement.objects.filter(product=product).count() == 5
    assert body["count"] == 2
    assert body["pages"] == 1

    void_row, sale_row = body["results"]
    assert void_row["source_type"] == Source.SALE_VOID
    assert void_row["source_id"] == voided.id
    assert void_row["qty_delta"] == "4.000"
    assert void_row["on_hand_after"] == "4.000"
    assert len(void_row["movements"]) == 1

    assert sale_row["source_type"] == Source.SALE
    assert sale_row["source_id"] == dto.id
    assert sale_row["qty_delta"] == "-4.000"
    # Four different costs: one document cost would be an invention, so it is null ("mixed").
    assert sale_row["unit_cost"] is None
    # The resulting on-hand is the last layer's, not the first's.
    assert sale_row["on_hand_after"] == "0.000"
    assert sale_row["operator_name"] == actor.display_name
    assert [layer["qty_delta"] for layer in sale_row["movements"]] == ["-1.000"] * 4
    assert [layer["unit_cost"] for layer in sale_row["movements"]] == [
        "1.00",
        "1.10",
        "1.20",
        "1.30",
    ]
    assert [layer["on_hand_after"] for layer in sale_row["movements"]] == [
        "3.000",
        "2.000",
        "1.000",
        "0.000",
    ]
    # Oldest first: the layers expand in the order the sale consumed them.
    assert [layer["id"] for layer in sale_row["movements"]] == sorted(
        layer["id"] for layer in sale_row["movements"]
    )


def test_the_void_is_its_own_line_and_carries_the_single_cost_it_restored_at():
    """PRD §3.4: a void reverses the sale directly above it and is still a document of its own."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    for index, cost in enumerate(("1.00", "1.10", "1.20", "1.30")):
        stock(product, "1", cost, hours_ago=4 - index)
    dto = sales.complete_sale(actor, [sale_line(product, "4.000")], [cash("40.00")])
    sales.void_sale(actor, sale_of(dto), "Rung the wrong quantity.")

    body = signed_in(actor).get(f"/api/products/{product.pk}/movements").json()

    void_row = body["results"][0]
    assert (void_row["source_type"], void_row["qty_delta"]) == (Source.SALE_VOID, "4.000")
    assert void_row["unit_cost"] == "1.15"  # the four layers' weighted cost, not today's price
    assert void_row["movements"][0]["unit_cost"] == "1.15"


def test_a_null_source_id_movement_is_never_merged_with_another():
    """PRD §3.4, spec §9: the opening-stock import's rows are each their own line."""
    actor = make_user()
    product = make_product()
    for index in range(2):
        services.add_opening_stock(actor, product, "3", "2.00", f"opening batch {index}")

    body = signed_in(actor).get(f"/api/products/{product.pk}/movements").json()

    assert body["count"] == 2  # two lines, though both are OPENING_STOCK with a null source_id
    assert [row["source_id"] for row in body["results"]] == [None, None]
    assert [row["note"] for row in body["results"]] == ["opening batch 1", "opening batch 0"]
    assert [len(row["movements"]) for row in body["results"]] == [1, 1]


def test_pagination_counts_documents_not_layers():
    """spec §9: a page of one document holds a sale's four layers without a second line."""
    actor, _ = open_session()
    product = make_product(price="10.00")
    for index, cost in enumerate(("1.00", "1.10", "1.20", "1.30")):
        stock(product, "1", cost, hours_ago=4 - index)
    sales.complete_sale(actor, [sale_line(product, "4.000")], [cash("40.00")])

    body = signed_in(actor).get(f"/api/products/{product.pk}/movements?page_size=1").json()

    assert body["count"] == 1
    assert body["pages"] == 1
    assert body["page_size"] == 1
    assert len(body["results"]) == 1
    assert len(body["results"][0]["movements"]) == 4


def test_the_page_costs_three_queries_and_never_one_per_document():
    """The grouped page, its count and one fetch of the layers behind it — no N+1 (spec §7)."""
    actor = make_user()
    product = make_product(price="10.00")
    for document in range(10):
        for layer in range(2):
            StockMovement.objects.create(
                product=product,
                qty_delta=Decimal("-1.000"),
                source_type=Source.SALE,
                source_id=document + 1,
                unit_cost=Decimal("1.00"),
                on_hand_after=Decimal(10 - document * 2 - layer),
                operator=actor,
            )

    with CaptureQueriesContext(connection) as captured:
        page = services.product_movements(product.pk, page=1, page_size=5)

    assert page["count"] == 10
    assert len(page["results"]) == 5
    assert all(len(row.movements) == 2 for row in page["results"])
    assert len(captured.captured_queries) == 3, captured.captured_queries


def test_a_documents_note_is_its_own_only_when_every_layer_agrees():
    """PRD §3.4: the line quotes one note or none — it never lifts one layer's text for all."""
    actor = make_user()
    product = make_product()
    for document, notes in ((1, ("same", "same")), (2, ("first", "second"))):
        for layer, note in enumerate(notes):
            StockMovement.objects.create(
                product=product,
                qty_delta=Decimal("-1.000"),
                source_type=Source.SALE,
                source_id=document,
                unit_cost=Decimal("1.00"),
                on_hand_after=Decimal(4 - document - layer),
                operator=actor,
                note=note,
                at=timezone.now() + timedelta(minutes=document),
            )

    page = services.product_movements(product.pk)

    disagreeing, agreeing = page["results"]
    assert agreeing.note == "same"
    assert agreeing.unit_cost == Decimal("1.00")
    assert disagreeing.note is None
    # The newest document is the one whose notes differ.
    assert disagreeing.source_id == 2
