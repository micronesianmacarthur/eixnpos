"""The adjustment API at the wire: §2's shaped payload and §7's role matrix (spec §6, §9).

Every route in §6's table is exercised through the real URL stack, the session middleware and
`core.auth.require_role`, not through the service directly — the service is covered by
`test_inventory_adjustments_services.py`, and these tests exist to prove what a browser (or a
cURL with a session cookie) actually receives:

* the sheet payload is **state-shaped, not role-shaped**: an `OPEN` sheet carries no
  `expected_qty`, no `difference_qty` and no `unit_cost` for a cashier, a manager or an admin,
  and carries coverage counts instead (ADR 0024);
* the role matrix is enforced before the body is read: a cashier's start, preview, post and
  cancel are `403`, while counting and resetting are `200` (spec §7);
* a second start is the `409 open_adjustment_exists` naming the open sheet;
* a blocked post is `422 adjustment_blocked` with `error.fields.lines[]` rendered against the
  offending row, and the sheet is still `OPEN` with no movement and no number consumed;
* a replayed `Idempotency-Key` answers the first document and writes no second movement;
* the report's summary and page have the shape the screen's strip and table expect.

Rows are seeded through the ORM where they are scenery (a stocked product, its layer) and
through the API where the call is the subject. No expected number here is recomputed by hand
from a service result the screen would not also see.
"""

from __future__ import annotations

from datetime import timedelta
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.app_settings.services import shop_tz
from eixnpos.apps.inventory import services
from eixnpos.apps.inventory.models import (
    AdjustmentState,
    Category,
    FifoLayer,
    Product,
    Source,
    StockAdjustment,
    StockMovement,
)
from eixnpos.apps.users.models import Role, User
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
PRODUCT_SEQUENCE = count(1)
ROLES = (Role.CASHIER.value, Role.MANAGER.value, Role.ADMIN.value)
#: The three figures the blind rule removes from an open sheet's payload (spec §2, ADR 0024).
BLIND_FIELDS = ("expected_qty", "difference_qty", "unit_cost")


# ------------------------------------------------------------------------------- fixtures/helpers


@pytest.fixture(autouse=True)
def adjustment_sequence():
    """The `adjustment` counter at zero, so `ADJ-000001` is the first post of every test."""
    NumberSequence.objects.update_or_create(name="adjustment", defaults={"next_value": 0})


def make_user(role: str) -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"adjapi{number}",
        display_name=f"ADJUSTER {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=role == Role.ADMIN.value,
        is_superuser=role == Role.ADMIN.value,
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def call(api: APIClient, method: str, path: str, data=None, *, key: str = ""):
    """One request, with the submission key a state-changing verb carries (README §6)."""
    kwargs = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    handler = getattr(api, method.lower())
    if data is None:
        return handler(path, **kwargs)
    return handler(path, data, format="json", **kwargs)


def make_category(name: str | None = None) -> Category:
    return Category.objects.create(name=name or f"CATEGORY {next(PRODUCT_SEQUENCE)}")


def make_product(name: str = "TEST PRODUCT", **overrides) -> Product:
    values = {
        "sku": f"api-{next(PRODUCT_SEQUENCE):04d}",
        "name": name,
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
        "cost_price": "1.00",
        "retail_price": "2.00",
    }
    values.update(overrides)
    return Product.objects.create(**values)


def stocked(name: str, qty: str = "12", cost: str = "1.00", **overrides) -> Product:
    """A stocked product whose on-hand is backed by one layer, so it can post an adjustment."""
    product = make_product(name, on_hand_qty=qty, **overrides)
    add_layer(product, qty, cost)
    return product


def add_layer(product: Product, qty: str, unit_cost: str, *, received_at=None) -> FifoLayer:
    values = {
        "product": product,
        "qty_received": qty,
        "qty_remaining": qty,
        "unit_cost": unit_cost,
        "source_type": Source.RECEIVE,
    }
    if received_at is not None:
        values["received_at"] = received_at
    return FifoLayer.objects.create(**values)


def start_sheet(api: APIClient, *, scope="NONE", cause="COUNT ERROR", note=None, key=""):
    """Start a sheet through the API and return the response (its body is the sheet)."""
    payload = {"scope": scope, "default_cause": cause}
    if note is not None:
        payload["note"] = note
    return call(api, "POST", "/api/adjustments", payload, key=key)


def count_line(api: APIClient, adjustment_id: int, product: Product, qty: str, **extra):
    payload = {"product_id": product.pk, "counted_qty": qty}
    payload.update(extra)
    return call(api, "POST", f"/api/adjustments/{adjustment_id}/lines", payload)


def line_for(response, product: Product) -> dict:
    """The row of one product in a sheet payload."""
    return next(line for line in response.json()["lines"] if line["product_id"] == product.pk)


def error_of(response) -> dict:
    return response.json()["error"]


def movements(adjustment_id: int) -> list[StockMovement]:
    return list(
        StockMovement.objects.filter(
            source_type=Source.ADJUSTMENT, source_id=adjustment_id
        ).order_by("pk")
    )


def today() -> str:
    """The shop-local day the posts in these tests land in (README §4)."""
    return timezone.now().astimezone(shop_tz()).date().isoformat()


def _days_ago(days: int) -> str:
    """A shop-local day `days` before today, as the list and report filters take it."""
    return (timezone.now().astimezone(shop_tz()).date() - timedelta(days=days)).isoformat()


# --------------------------------------------------------------------------------- start §6, §7


def test_start_seeds_the_scope_it_was_given_and_a_second_start_is_409_naming_it():
    """§6 start: the scope seeds the sheet; a second start names the open one (ADR 0025)."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    beverages = make_category("BEVERAGES")
    snacks = make_category("SNACKS")
    cola = stocked("COLA", qty="5", category=beverages)
    crisps = stocked("CRISPS", qty="2", category=snacks)
    make_product("GIFT CARD", kind=Product.Kind.NON_STOCK, category=beverages)
    make_product("OLD STOCK", category=beverages, is_active=False)

    all_scope = start_sheet(api, scope={"kind": "ALL"}, cause="COUNT ERROR", note="monthly")
    assert all_scope.status_code == 201, all_scope.content
    body = all_scope.json()
    header = body["adjustment"]
    assert header["state"] == "OPEN"
    assert header["scope_kind"] == "ALL"
    assert header["reference"] is None
    assert header["note"] == "MONTHLY"
    assert header["default_cause"] == "COUNT ERROR"
    assert header["started_by_id"] == manager.pk
    assert header["posted_by_id"] is None
    assert (header["lines"], header["counted"], header["not_counted"]) == (2, 0, 2)
    assert {line["product_id"] for line in body["lines"]} == {cola.pk, crisps.pk}
    for line in body["lines"]:
        assert line["state"] == "NOT_COUNTED"
        for field in BLIND_FIELDS:
            assert field not in line, f"an open sheet leaked {field}"

    second = start_sheet(api, scope={"kind": "NONE"})
    assert second.status_code == 409, second.content
    error = error_of(second)
    assert error["code"] == "open_adjustment_exists"
    assert error["fields"]["adjustment_id"] == header["id"]
    assert manager.display_name in error["message"]
    assert "already exists" in error["message"]

    # A cancelled sheet is not open any more, and a category start seeds only its own category.
    cancelled = call(api, "POST", f"/api/adjustments/{header['id']}/cancel", {})
    assert cancelled.status_code == 200, cancelled.content
    category_scope = start_sheet(api, scope={"kind": "CATEGORY", "category_id": snacks.pk})
    assert category_scope.status_code == 201, category_scope.content
    assert [line["product_id"] for line in category_scope.json()["lines"]] == [crisps.pk]

    cancelled = call(
        api, "POST", f"/api/adjustments/{category_scope.json()['adjustment']['id']}/cancel", {}
    )
    assert cancelled.status_code == 200
    empty_scope = start_sheet(api, scope={"kind": "NONE"})
    assert empty_scope.status_code == 201, empty_scope.content
    assert empty_scope.json()["lines"] == []
    assert empty_scope.json()["adjustment"]["lines"] == 0


# --------------------------------------------------------------------- blind payload §2, ADR 0024


def test_an_open_sheet_is_blind_for_every_role_and_shows_coverage_counts_only():
    """§2/§9 Blind payload: no expected, difference or cost on an `OPEN` sheet, for any role."""
    manager = make_user(Role.MANAGER.value)
    manager_api = signed_in(manager)
    product = stocked("COLA", qty="12", category=make_category("BEVERAGES"))
    sheet = start_sheet(manager_api, scope={"kind": "NONE"})
    adjustment_id = sheet.json()["adjustment"]["id"]

    cashier = make_user(Role.CASHIER.value)
    counted = count_line(signed_in(cashier), adjustment_id, product, "7")
    assert counted.status_code == 200, counted.content

    for role in ROLES:
        api = signed_in(make_user(role))
        detail = api.get(f"/api/adjustments/{adjustment_id}")
        assert detail.status_code == 200, detail.content
        body = detail.json()
        row = line_for(detail, product)
        assert row["state"] == "COUNTED"
        assert row["counted_qty"] == "7.000"
        assert row["sku"] == product.sku
        assert row["category_name"] is not None
        for field in BLIND_FIELDS:
            assert field not in row, f"{role} saw {field} on an open sheet"
        assert (body["adjustment"]["lines"], body["adjustment"]["counted"]) == (1, 1)
        assert body["adjustment"]["not_counted"] == 0

        listing = api.get("/api/adjustments")
        assert listing.status_code == 200, listing.content
        row_from_list = listing.json()["results"][0]
        assert row_from_list["state"] == "OPEN"
        assert row_from_list["counted"] == 1
        assert not set(BLIND_FIELDS) & set(row_from_list), "the list row carries a ledger figure"

    # The posting confirmation is the one place the figures are revealed, and only to a manager.
    preview = call(manager_api, "POST", f"/api/adjustments/{adjustment_id}/preview")
    assert preview.status_code == 200, preview.content
    revealed = preview.json()["lines"][0]
    assert revealed["expected_qty"] == "12.000"
    assert revealed["counted_qty"] == "7.000"
    assert revealed["difference_qty"] == "-5.000"
    assert revealed["unit_cost_hint"] == "1.00"


# --------------------------------------------------------------------------- authority §7, §9


def test_a_cashier_cannot_start_preview_post_or_cancel_but_counts_and_resets():
    """§7/§9 Authority: the four manager actions are 403; count and reset are 200 (ADR 0016)."""
    manager = make_user(Role.MANAGER.value)
    product = stocked("COLA", qty="12")
    sheet = start_sheet(signed_in(manager), scope={"kind": "NONE"})
    adjustment_id = sheet.json()["adjustment"]["id"]

    cashier = signed_in(make_user(Role.CASHIER.value))
    refusals = [
        ("POST", "/api/adjustments", {"scope": {"kind": "NONE"}, "default_cause": "OTHER"}),
        ("POST", f"/api/adjustments/{adjustment_id}/preview", {}),
        ("POST", f"/api/adjustments/{adjustment_id}/post", {}),
        ("POST", f"/api/adjustments/{adjustment_id}/cancel", {"reason": "no"}),
    ]
    for method, path, data in refusals:
        response = call(cashier, method, path, data)
        assert response.status_code == 403, f"{method} {path} answered {response.status_code}"
        assert error_of(response)["code"] == "permission_denied"

    # The view refuses before the body is parsed: a cashier's *malformed* start is a 403, never
    # the 400 an empty body would earn from a route that checked only the service.
    unchecked = call(cashier, "POST", "/api/adjustments", {})
    assert unchecked.status_code == 403, unchecked.content

    counts = count_line(cashier, adjustment_id, product, "9", cause_code="BROKEN")
    assert counts.status_code == 200, counts.content
    row = line_for(counts, product)
    assert row["state"] == "COUNTED"

    resets = call(cashier, "POST", f"/api/adjustments/{adjustment_id}/lines/{row['id']}/reset", {})
    assert resets.status_code == 200, resets.content
    assert line_for(resets, product)["state"] == "NOT_COUNTED"

    # Reading the open sheet is every role's, and so is reading a posted one below.
    assert cashier.get(f"/api/adjustments/{adjustment_id}").status_code == 200


@pytest.mark.parametrize("role", (Role.MANAGER.value, Role.ADMIN.value))
def test_a_manager_and_an_admin_start_count_preview_post_and_cancel(role):
    """§7: both privileged roles own the whole flow — the capability is the role, not one person."""
    api = signed_in(make_user(role))
    product = stocked("COLA", qty="12")
    sheet = start_sheet(api, scope={"kind": "ALL"}, cause="BROKEN")
    adjustment_id = sheet.json()["adjustment"]["id"]

    counted = count_line(api, adjustment_id, product, "10")
    assert counted.status_code == 200, counted.content

    preview = call(api, "POST", f"/api/adjustments/{adjustment_id}/preview")
    assert preview.status_code == 200, preview.content
    assert preview.json()["net_qty"] == "-2.000"

    posted = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key=f"{role}-post")
    assert posted.status_code == 200, posted.content
    assert posted.json()["adjustment"]["state"] == "POSTED"

    other = start_sheet(api, scope={"kind": "NONE"})
    assert other.status_code == 201
    cancelled = call(
        api,
        "POST",
        f"/api/adjustments/{other.json()['adjustment']['id']}/cancel",
        {"reason": "mistake"},
    )
    assert cancelled.status_code == 200, cancelled.content
    assert cancelled.json()["adjustment"]["state"] == "CANCELLED"


# ------------------------------------------------------------------------ refusals §4, §6, §9


def test_a_blocked_post_is_422_against_its_rows_and_leaves_the_sheet_open():
    """§9 Refusal: the shortfall is listed against the line; nothing is written or numbered."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    product = stocked("OIL 5L", qty="12")

    sheet = start_sheet(api, scope={"kind": "NONE"}, cause="MISSING")
    adjustment_id = sheet.json()["adjustment"]["id"]
    count_line(api, adjustment_id, product, "2")

    # Eight units left the shelf after the sheet was counted — the sale is additive, so the
    # measured difference (-10) no longer fits the on-hand the post finds (4).
    services.consume_fifo(product.pk, "8", (Source.SALE, 1), manager)
    product.refresh_from_db()
    assert product.on_hand_qty == 4

    refused = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="blocked-post")
    assert refused.status_code == 422, refused.content
    error = error_of(refused)
    assert error["code"] == "adjustment_blocked"
    blockers = error["fields"]["lines"]
    assert len(blockers) == 1
    blocker = blockers[0]
    assert blocker["code"] == "insufficient_stock"
    assert blocker["product_id"] == product.pk
    assert blocker["counted_qty"] == "2.000"
    assert blocker["on_hand_qty"] == "4.000"
    assert blocker["delta"] == "-10.000"
    assert blocker["product"] == f"{product.sku} OIL 5L"

    detail = api.get(f"/api/adjustments/{adjustment_id}")
    assert detail.json()["adjustment"]["state"] == "OPEN"
    assert movements(adjustment_id) == []
    assert NumberSequence.objects.get(name="adjustment").next_value == 0
    assert api.get("/api/adjustments/report").json()["count"] == 0

    # The remedy the PRD names: reset the line, re-count the shelf, post — the first number.
    row = line_for(detail, product)
    call(api, "POST", f"/api/adjustments/{adjustment_id}/lines/{row['id']}/reset", {})
    count_line(api, adjustment_id, product, "4")
    posted = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="fixed-post")
    assert posted.status_code == 200, posted.content
    assert posted.json()["adjustment"]["reference"] == "ADJ-000001"


def test_a_gain_needs_the_cost_the_manager_states_and_a_missing_one_blocks():
    """§9 Cost / Opening-stock: a gain without a cost is a blocker; the typed cost is stored."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    priced = stocked("COLA", qty="12", cost="1.00")
    unpriced = stocked("CRISPS", qty="3", cost="1.00")

    sheet = start_sheet(api, scope={"kind": "NONE"}, cause="COUNT ERROR")
    adjustment_id = sheet.json()["adjustment"]["id"]
    count_line(api, adjustment_id, priced, "15", unit_cost="2.50")
    count_line(api, adjustment_id, unpriced, "5")

    preview = call(api, "POST", f"/api/adjustments/{adjustment_id}/preview")
    assert preview.status_code == 200, preview.content
    preview_rows = {row["product_id"]: row for row in preview.json()["lines"]}
    assert preview_rows[priced.pk]["unit_cost"] == "2.50"
    assert preview_rows[priced.pk]["value"] == "7.50"
    assert [blocker["code"] for blocker in preview_rows[unpriced.pk]["blockers"]] == [
        "cost_required"
    ]
    assert preview_rows[priced.pk]["blockers"] == []

    refused = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="costless-post")
    assert refused.status_code == 422, refused.content
    assert error_of(refused)["fields"]["lines"][0]["code"] == "cost_required"
    assert api.get(f"/api/adjustments/{adjustment_id}").json()["adjustment"]["state"] == "OPEN"

    count_line(api, adjustment_id, unpriced, "5", unit_cost="1.25")
    posted = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="costed-post")
    assert posted.status_code == 200, posted.content
    rows = {line["product_id"]: line for line in posted.json()["lines"]}
    assert rows[priced.pk]["unit_cost"] == "2.50"
    assert rows[unpriced.pk]["unit_cost"] == "1.25"
    assert rows[priced.pk]["difference_qty"] == "3.000"

    priced.refresh_from_db()
    unpriced.refresh_from_db()
    assert (priced.on_hand_qty, unpriced.on_hand_qty) == (15, 5)
    assert FifoLayer.objects.get(product=priced, source_type=Source.ADJUSTMENT).unit_cost == 2.50


def test_a_gain_on_a_product_with_no_layers_is_refused_toward_opening_stock():
    """§9 Opening-stock boundary: stock this ledger never held enters through Opening Stock."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    ghost = make_product("GHOST", on_hand_qty="0")

    sheet = start_sheet(api, scope={"kind": "NONE"}, cause="COUNT ERROR")
    adjustment_id = sheet.json()["adjustment"]["id"]
    count_line(api, adjustment_id, ghost, "3", unit_cost="1.00")

    preview = call(api, "POST", f"/api/adjustments/{adjustment_id}/preview")
    assert preview.status_code == 200, preview.content
    blocker = preview.json()["lines"][0]["blockers"][0]
    assert blocker["code"] == "opening_stock_required"
    assert "Opening Stock" in blocker["message"]

    refused = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="ghost-post")
    assert refused.status_code == 422, refused.content
    lines = error_of(refused)["fields"]["lines"]
    assert [entry["code"] for entry in lines] == ["opening_stock_required"]
    assert api.get(f"/api/adjustments/{adjustment_id}").json()["adjustment"]["state"] == "OPEN"


# -------------------------------------------------------------------- posting §4, §9 Idempotency


def test_posting_reveals_the_figures_writes_one_movement_per_layer_and_replays_once():
    """§9 Posted document / Movement shape / Idempotency, driven entirely over HTTP."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    product = make_product("COLA", on_hand_qty="12")
    now = timezone.now()
    add_layer(product, "7", "1.00", received_at=now - timedelta(days=2))
    add_layer(product, "5", "2.00", received_at=now - timedelta(days=1))

    sheet = start_sheet(api, scope={"kind": "NONE"}, cause="BROKEN")
    adjustment_id = sheet.json()["adjustment"]["id"]
    count_line(api, adjustment_id, product, "9")

    posted = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="post-once")
    assert posted.status_code == 200, posted.content
    body = posted.json()
    header = body["adjustment"]
    assert header["state"] == "POSTED"
    assert header["reference"] == "ADJ-000001"
    assert header["posted_by_id"] == manager.pk
    assert header["posted_at"] is not None
    row = line_for(posted, product)
    assert row["expected_qty"] == "12.000"
    assert row["counted_qty"] == "9.000"
    assert row["difference_qty"] == "-3.000"
    assert "unit_cost" in row and row["unit_cost"] is None
    assert row["cause_code"] == "BROKEN"

    written = movements(adjustment_id)
    assert len(written) == 1
    assert written[0].qty_delta == -3
    assert written[0].source_type == Source.ADJUSTMENT
    product.refresh_from_db()
    assert product.on_hand_qty == 9

    replay = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="post-once")
    assert replay.status_code == 200, replay.content
    assert replay.json()["adjustment"]["reference"] == "ADJ-000001"
    assert replay.json()["adjustment"]["id"] == adjustment_id
    assert len(movements(adjustment_id)) == 1
    assert NumberSequence.objects.get(name="adjustment").next_value == 1

    # A second post under a fresh key is not a replay: the sheet is final and says so.
    again = call(api, "POST", f"/api/adjustments/{adjustment_id}/post", key="post-twice")
    assert again.status_code == 409, again.content
    assert error_of(again)["code"] == "not_open"


def test_a_posted_document_is_readable_by_every_role_and_immutable():
    """§9 Immutability: posted documents read for all; no edit, no delete, no re-post."""
    manager = make_user(Role.MANAGER.value)
    product = stocked("COLA", qty="12")
    sheet = start_sheet(signed_in(manager), scope={"kind": "NONE"}, cause="BROKEN")
    adjustment_id = sheet.json()["adjustment"]["id"]
    count_line(signed_in(manager), adjustment_id, product, "10")
    assert (
        call(signed_in(manager), "POST", f"/api/adjustments/{adjustment_id}/post").status_code
        == 200
    )

    for role in ROLES:
        api = signed_in(make_user(role))
        detail = api.get(f"/api/adjustments/{adjustment_id}")
        assert detail.status_code == 200, detail.content
        assert detail.json()["adjustment"]["state"] == "POSTED"
        assert line_for(detail, product)["expected_qty"] == "12.000"
        assert api.get("/api/adjustments/report").status_code == 200

    # Every write the API exposes to a final document refuses: a count is a state conflict, a
    # cancel or a post is the same conflict for a manager and a role refusal for a cashier, and
    # there is no edit or delete route at all.
    lines_path = f"/api/adjustments/{adjustment_id}/lines"
    cancel_path = f"/api/adjustments/{adjustment_id}/cancel"
    body = {"product_id": product.pk, "counted_qty": "1"}
    for api, role in (
        (signed_in(make_user(Role.CASHIER.value)), "cashier"),
        (signed_in(manager), "manager"),
    ):
        counted = call(api, "POST", lines_path, body)
        assert counted.status_code == 409, f"{role} counted a posted sheet"
        assert error_of(counted)["code"] == "not_open"
        patched = call(api, "PATCH", f"/api/adjustments/{adjustment_id}", {"note": "x"})
        assert patched.status_code == 405
        deleted = call(api, "DELETE", f"/api/adjustments/{adjustment_id}", None)
        assert deleted.status_code == 405

    cashier = signed_in(make_user(Role.CASHIER.value))
    refused = call(cashier, "POST", cancel_path, {"reason": "late"})
    assert refused.status_code == 403
    manager_refused = call(signed_in(manager), "POST", cancel_path, {"reason": "late"})
    assert manager_refused.status_code == 409
    assert error_of(manager_refused)["code"] == "not_open"


def test_cancelling_keeps_the_lines_final_and_out_of_the_report():
    """§9 Cancel: manager-only (proved above), lines kept, final, excluded from the report."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    product = stocked("COLA", qty="12")
    sheet = start_sheet(api, scope={"kind": "ALL"}, cause="BROKEN")
    adjustment_id = sheet.json()["adjustment"]["id"]
    count_line(api, adjustment_id, product, "10")

    cancelled = call(
        api, "POST", f"/api/adjustments/{adjustment_id}/cancel", {"reason": "wrong shelf"}
    )
    assert cancelled.status_code == 200, cancelled.content
    body = cancelled.json()
    assert body["adjustment"]["state"] == "CANCELLED"
    assert body["adjustment"]["cancel_reason"] == "WRONG SHELF"
    assert body["adjustment"]["cancelled_by_id"] == manager.pk
    assert body["adjustment"]["cancelled_at"] is not None
    row = line_for(cancelled, product)
    assert row["state"] == "COUNTED"
    assert row["counted_qty"] == "10.000"
    assert row["expected_qty"] == "12.000", "a cancelled sheet is final, so it is not blind"
    assert row["difference_qty"] == "-2.000"

    assert api.get("/api/adjustments/report").json()["count"] == 0
    assert movements(adjustment_id) == []
    refused = call(api, "POST", f"/api/adjustments/{adjustment_id}/cancel", {"reason": "again"})
    assert refused.status_code == 409
    assert error_of(refused)["code"] == "not_open"
    refused_count = count_line(api, adjustment_id, product, "11")
    assert refused_count.status_code == 409
    assert error_of(refused_count)["code"] == "not_open"


# ------------------------------------------------------------------------ list and report §6, §9


def _posted_document(manager: User, number: int, *, started_at=None, posted_at=None):
    """A posted document inserted straight into the table: scenery for the list and report."""
    return StockAdjustment.objects.create(
        number=number,
        state=AdjustmentState.POSTED,
        started_by=manager,
        started_at=started_at or timezone.now(),
        scope_kind="NONE",
        default_cause="OTHER",
        posted_by=manager,
        posted_at=posted_at or timezone.now(),
    )


def test_the_list_paginates_pins_the_open_sheet_and_filters():
    """§6 list: 25/page, the open sheet first, filters on state, range and both operators."""
    manager = make_user(Role.MANAGER.value)
    other = make_user(Role.ADMIN.value)
    api = signed_in(manager)
    now = timezone.now()
    # Three posted sheets, started three, two and one day ago — the list is started-newest.
    older = _posted_document(manager, 1, started_at=now - timedelta(days=3))
    foreign = _posted_document(other, 2, started_at=now - timedelta(days=2))
    newer = _posted_document(manager, 3, started_at=now - timedelta(days=1))

    def listing(query: str = "") -> dict:
        response = api.get(f"/api/adjustments{query}")
        assert response.status_code == 200, response.content
        return response.json()

    first_page = listing("?page_size=2")
    assert (first_page["count"], first_page["page"], first_page["page_size"]) == (3, 1, 2)
    assert first_page["pages"] == 2
    assert [row["id"] for row in first_page["results"]] == [newer.pk, foreign.pk]
    assert listing()["page_size"] == 25, "the list defaults to 25 rows per page (README §6)"

    sheet = start_sheet(api, scope={"kind": "NONE"})
    assert sheet.status_code == 201
    open_id = sheet.json()["adjustment"]["id"]
    # A sheet carried across days is legitimate (PRD §1.4), so the open one is made the oldest:
    # pinning has to come from its state, not from it happening to have been started last.
    StockAdjustment.objects.filter(pk=open_id).update(started_at=now - timedelta(days=4))

    pinned = listing("?page_size=4")
    assert pinned["count"] == 4
    assert pinned["results"][0]["id"] == open_id, "the open sheet is pinned first"
    assert pinned["results"][0]["state"] == "OPEN"
    assert [row["id"] for row in pinned["results"][1:]] == [newer.pk, foreign.pk, older.pk]

    assert listing("?state=POSTED")["count"] == 3
    assert listing("?state=OPEN")["count"] == 1
    assert listing(f"?started_by={manager.pk}")["count"] == 3
    assert listing(f"?posted_by={other.pk}")["count"] == 1
    four_days = f"?from={_days_ago(4)}&to={_days_ago(1)}"
    assert listing(four_days)["count"] == 4
    last_day = f"?from={_days_ago(1)}&to={_days_ago(0)}"
    assert listing(last_day)["count"] == 1, "only the sheet started yesterday"

    second_page = listing("?page_size=2&page=2")
    assert [row["id"] for row in second_page["results"]] == [foreign.pk, older.pk]

    for query in ("?state=SIDEWAYS", "?started_by=abc", "?posted_by=abc", "?from=yesterday"):
        response = api.get(f"/api/adjustments{query}")
        assert response.status_code == 400, query
        assert error_of(response)["code"] == "validation_error"


def test_the_report_publishes_its_summary_and_line_shape_and_filters():
    """§9 Report: summary by cause equals its lines' sum; the page carries the ledger value."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    lost_product = stocked("OIL 5L", qty="12")
    found_product = stocked("COLA", qty="12")

    loss_sheet = start_sheet(api, scope={"kind": "NONE"}, cause="MISSING")
    loss_id = loss_sheet.json()["adjustment"]["id"]
    count_line(api, loss_id, lost_product, "9")
    assert call(api, "POST", f"/api/adjustments/{loss_id}/post", key="loss").status_code == 200

    gain_sheet = start_sheet(api, scope={"kind": "NONE"}, cause="COUNT ERROR")
    gain_id = gain_sheet.json()["adjustment"]["id"]
    count_line(api, gain_id, found_product, "14", unit_cost="2.50")
    assert call(api, "POST", f"/api/adjustments/{gain_id}/post", key="gain").status_code == 200

    cashier = signed_in(make_user(Role.CASHIER.value))
    response = cashier.get(f"/api/adjustments/report?from={today()}&to={today()}")
    assert response.status_code == 200, response.content
    body = response.json()
    summary = body["summary"]
    assert summary["lost"] == {"qty": "3.000", "value": "3.00"}
    assert summary["found"] == {"qty": "2.000", "value": "5.00"}
    assert summary["net"] == {"qty": "-1.000", "value": "2.00"}
    causes = {row["cause_code"]: row for row in summary["causes"]}
    assert set(causes) == {"BROKEN", "MISSING", "EXPIRED", "SAMPLE", "COUNT ERROR", "OTHER"}
    assert causes["MISSING"]["qty"] == "-3.000"
    assert causes["COUNT ERROR"]["value"] == "5.00"

    assert (body["count"], body["page"], body["page_size"], body["pages"]) == (2, 1, 25, 1)
    assert len(body["results"]) == 2
    first = body["results"][0]
    assert first["reference"] == "ADJ-000001"
    assert first["product_id"] == lost_product.pk
    assert first["difference_qty"] == "-3.000"
    assert first["value"] == "-3.00"
    assert first["operator_id"] == manager.pk
    # README §4: the timestamp carries the shop offset, so the screen never converts.
    assert first["posted_at"].endswith(timezone.now().astimezone(shop_tz()).isoformat()[-6:])

    assert api.get("/api/adjustments/report?cause=MISSING").json()["count"] == 1
    assert api.get("/api/adjustments/report?direction=LOSS").json()["count"] == 1
    assert api.get("/api/adjustments/report?direction=GAIN").json()["count"] == 1
    assert api.get(f"/api/adjustments/report?product={found_product.pk}").json()["count"] == 1
    assert (
        api.get("/api/adjustments/report?page_size=1&page=2").json()["results"][0]["product_id"]
        == found_product.pk
    )

    bad = api.get("/api/adjustments/report?direction=SIDEWAYS")
    assert bad.status_code == 400
    assert error_of(bad)["code"] == "validation_error"


# ---------------------------------------------------------------------------- 404s and validation


def test_unknown_documents_lines_and_foreign_lines_are_404():
    """§6: a missing document or line is the envelope's 404, never a 500 or another sheet's line."""
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    product = stocked("COLA", qty="12")

    missing = api.get("/api/adjustments/999999")
    assert missing.status_code == 404
    assert error_of(missing)["code"] == "not_found"
    missing_line = call(
        api, "POST", "/api/adjustments/999999/lines", {"product_id": product.pk, "counted_qty": "1"}
    )
    assert missing_line.status_code == 404

    first = start_sheet(api, scope={"kind": "NONE"})
    first_id = first.json()["adjustment"]["id"]
    counted = count_line(api, first_id, product, "9")
    first_line_id = line_for(counted, product)["id"]
    assert call(api, "POST", f"/api/adjustments/{first_id}/cancel", {}).status_code == 200
    second = start_sheet(api, scope={"kind": "NONE"})
    second_id = second.json()["adjustment"]["id"]

    unknown_line = call(api, "POST", f"/api/adjustments/{second_id}/lines/999999/reset", {})
    assert unknown_line.status_code == 404
    foreign_line = call(
        api, "POST", f"/api/adjustments/{second_id}/lines/{first_line_id}/reset", {}
    )
    assert foreign_line.status_code == 404
    assert error_of(foreign_line)["code"] == "not_found"


def test_start_validation_is_a_field_error_and_creates_nothing():
    """§6: the start dialog's refusals are 400s with the field named, and no sheet is created."""
    api = signed_in(make_user(Role.MANAGER.value))
    bad_cause = call(
        api, "POST", "/api/adjustments", {"scope": {"kind": "NONE"}, "default_cause": "BROKENISH"}
    )
    assert bad_cause.status_code == 400
    assert "default_cause" in error_of(bad_cause)["fields"]

    bad_scope = call(
        api, "POST", "/api/adjustments", {"scope": {"kind": "SOME"}, "default_cause": "OTHER"}
    )
    assert bad_scope.status_code == 400
    assert "scope" in error_of(bad_scope)["fields"]

    category_without_id = call(
        api, "POST", "/api/adjustments", {"scope": {"kind": "CATEGORY"}, "default_cause": "OTHER"}
    )
    assert category_without_id.status_code == 400
    assert "scope_category" in error_of(category_without_id)["fields"]

    assert StockAdjustment.objects.count() == 0
