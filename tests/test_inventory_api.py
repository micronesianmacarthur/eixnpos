"""The inventory API contract through the real URL stack, middleware and role helper (spec §7).

Every route in §7's table is exercised at the wire: the role matrix (a cashier reads every list,
the preview and history, and executes a repack, but writes nothing; manager and admin write), a
stale PATCH is `409 version_conflict`, a replayed `Idempotency-Key` answers the first document,
the shared pagination envelope and the PRD's filters, money as 2dp strings, and the §8 payloads
the screens will rely on — the capped server search, the server-computed repack preview with no
editable cost, and the retail prefill hint.

The tests seed rows through the ORM where the row is scenery (a catalogue product, a layer) and
through the API or the service where the call is the subject. Nothing here recomputes a service
number: an expected total is read from the same service the screen reads.
"""

from __future__ import annotations

from itertools import count
from types import SimpleNamespace

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import services
from eixnpos.apps.inventory.models import (
    Category,
    FifoLayer,
    Product,
    ReceivingRecord,
    RepackMapping,
    Source,
)
from eixnpos.apps.suppliers.models import Supplier
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
PRODUCT_SEQUENCE = count(1)
MANAGER = (Role.MANAGER.value,)
ADMIN = (Role.ADMIN.value,)


# ------------------------------------------------------------------------------- fixtures/helpers


def make_user(role: str) -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"invapi{number}",
        display_name=f"INVENTORY {number}",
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
        "sku": f"gen-{next(PRODUCT_SEQUENCE):04d}",
        "name": name,
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
        "cost_price": "1.00",
        "retail_price": "2.00",
    }
    values.update(overrides)
    return Product.objects.create(**values)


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


def make_supplier(name: str = "ACME") -> Supplier:
    return Supplier.objects.create(name=name)


def two_line_delivery(api: APIClient, supplier: Supplier, product: Product, key: str = ""):
    """Post one two-line delivery through the API, returning the response."""
    return call(
        api,
        "POST",
        "/api/receivings",
        {
            "supplier": supplier.pk,
            "supplier_ref": "INV-77",
            "lines": [
                {
                    "product": product.pk,
                    "qty": "2",
                    "unit_cost": "2.50",
                    "retail_price": "4.00",
                },
                {
                    "name": "NEW WIDGET",
                    "category": make_category().pk,
                    "qty": "1",
                    "unit_cost": "5.00",
                    "retail_price": "9.00",
                },
            ],
        },
        key=key,
    )


@pytest.fixture
def workshop():
    """One manager, a supplier, a category, a stocked parent/child pair and a posted delivery."""
    manager = make_user(Role.MANAGER.value)
    supplier = make_supplier("ACME")
    category = make_category("BEVERAGES")
    parent = make_product(
        "COLA PACK",
        category=category,
        supplier=supplier,
        on_hand_qty="10",
        min_stock_level="20",
    )
    child = make_product("COLA PIECE", category=category)
    add_layer(parent, "10", "1.00")
    mapping = RepackMapping.objects.create(parent=parent, child=child, ratio="10")
    record = services.post_receiving(
        manager,
        {"supplier": supplier.pk},
        [{"product": parent.pk, "qty": "1", "unit_cost": "1.00", "retail_price": "2.00"}],
    )
    return SimpleNamespace(
        manager=manager,
        supplier=supplier,
        category=category,
        parent=parent,
        child=child,
        mapping=mapping,
        record=record,
    )


# ----------------------------------------------------------------------------------- role matrix


def test_a_cashier_reads_every_list_and_executes_a_repack_but_writes_nothing(workshop):
    api = signed_in(make_user(Role.CASHIER.value))
    reads = [
        "/api/products",
        f"/api/products/{workshop.parent.pk}",
        "/api/products/search?search=COLA",
        "/api/products/low-stock",
        "/api/products/retail-prefill?cost=10",
        f"/api/products/{workshop.parent.pk}/movements",
        "/api/categories",
        "/api/receivings",
        f"/api/receivings/{workshop.record.pk}",
        "/api/repacks",
        f"/api/repacks/mappings?product={workshop.parent.pk}",
        "/api/inventory/valuation",
    ]
    for path in reads:
        assert api.get(path).status_code == 200, f"GET {path}"

    preview = api.post(
        "/api/repacks/preview",
        {"mapping_id": workshop.mapping.pk, "qty": "1", "direction": "FORWARD"},
        format="json",
    )
    assert preview.status_code == 200, preview.content

    executed = call(
        api,
        "POST",
        "/api/repacks/execute",
        {"mapping_id": workshop.mapping.pk, "qty": "1", "direction": "FORWARD"},
        key="cashier-repack",
    )
    assert executed.status_code == 200, executed.content

    refused: list[tuple[str, str, dict | None]] = [
        ("POST", "/api/products", {"name": "BETA", "kind": "STOCKED"}),
        (
            "PATCH",
            f"/api/products/{workshop.parent.pk}",
            {"name": "BETA", "version": 1},
        ),
        ("POST", f"/api/products/{workshop.parent.pk}/archive", {"reason": "x"}),
        ("POST", f"/api/products/{workshop.parent.pk}/restore", {"reason": "x"}),
        (
            "POST",
            f"/api/products/{workshop.parent.pk}/opening-stock",
            {"qty": "1", "unit_cost": "1.00"},
        ),
        ("POST", "/api/categories", {"name": "SNACKS"}),
        ("PATCH", f"/api/categories/{workshop.category.pk}", {"name": "SNACKS"}),
        ("POST", f"/api/categories/{workshop.category.pk}/archive", {}),
        (
            "POST",
            "/api/receivings",
            {
                "supplier": workshop.supplier.pk,
                "lines": [
                    {
                        "product": workshop.parent.pk,
                        "qty": "1",
                        "unit_cost": "1.00",
                        "retail_price": "2.00",
                    }
                ],
            },
        ),
        (
            "POST",
            "/api/repacks/mappings",
            {"parent": workshop.parent.pk, "ratio": "5", "child_id": workshop.child.pk},
        ),
    ]
    for method, path, data in refused:
        response = call(api, method, path, data)
        assert response.status_code == 403, f"{method} {path} answered {response.status_code}"

    # The category lookup exists only to serve **+ Category**, so it is not a cashier read.
    assert api.get("/api/categories/lookup?name=ANY").status_code == 403


@pytest.mark.parametrize("role", MANAGER + ADMIN)
def test_manager_and_admin_write_the_catalogue_categories_receiving_and_mappings(role):
    api = signed_in(make_user(role))
    supplier = make_supplier()
    category = make_category()

    created = call(
        api,
        "POST",
        "/api/products",
        {"name": "GREEN TEA", "kind": "STOCKED", "category": category.pk, "supplier": supplier.pk},
        key=f"{role}-product",
    )
    assert created.status_code == 201, created.content
    product = created.json()
    assert product["name"] == "GREEN TEA"
    assert product["sku"].endswith(f"-{product['id']:04d}")
    assert product["status"] == "ACTIVE"
    assert product["version"] == 1

    patched = api.patch(
        f"/api/products/{product['id']}", {"retail_price": "3.50", "version": 1}, format="json"
    )
    assert patched.status_code == 200, patched.content
    assert patched.json()["retail_price"] == "3.50"
    assert patched.json()["version"] == 2

    archived = api.post(
        f"/api/products/{product['id']}/archive", {"reason": "Stopped"}, format="json"
    )
    assert archived.status_code == 200, archived.content
    assert archived.json()["status"] == "ARCHIVED"
    restored = api.post(f"/api/products/{product['id']}/restore", {"reason": "Back"}, format="json")
    assert restored.status_code == 200, restored.content
    assert restored.json()["status"] == "ACTIVE"

    opening = call(
        api,
        "POST",
        f"/api/products/{product['id']}/opening-stock",
        {"qty": "2.5", "unit_cost": "1.25"},
        key=f"{role}-opening",
    )
    assert opening.status_code == 201, opening.content
    assert opening.json()["product"]["on_hand_qty"] == "2.500"

    new_category = call(
        api, "POST", "/api/categories", {"name": f"SNACKS {role}"}, key=f"{role}-category"
    )
    assert new_category.status_code == 201, new_category.content
    renamed = api.patch(
        f"/api/categories/{new_category.json()['id']}", {"name": f"TREATS {role}"}, format="json"
    )
    assert renamed.status_code == 200, renamed.content
    assert renamed.json()["name"] == f"TREATS {role}"
    archived_category = api.post(
        f"/api/categories/{new_category.json()['id']}/archive", {}, format="json"
    )
    assert archived_category.status_code == 200, archived_category.content
    assert archived_category.json()["is_archived"] is True

    delivered = two_line_delivery(
        api, supplier, Product.objects.get(pk=product["id"]), key=f"{role}-receive"
    )
    assert delivered.status_code == 201, delivered.content
    assert delivered.json()["total_cost"] == "10.00"

    child = make_product("MAPPED CHILD")
    mapping = call(
        api,
        "POST",
        "/api/repacks/mappings",
        {"parent": product["id"], "ratio": "12", "child_id": child.pk},
        key=f"{role}-mapping",
    )
    assert mapping.status_code == 201, mapping.content
    assert mapping.json()["forward_label"] == "1 GREEN TEA = 12 MAPPED CHILD"
    assert mapping.json()["reverse_label"] == "12 MAPPED CHILD = 1 GREEN TEA"


# -------------------------------------------------------------------------------- edit conflicts


def test_a_stale_patch_is_409_and_leaves_the_row_unchanged(workshop):
    api = signed_in(workshop.manager)
    response = api.patch(
        f"/api/products/{workshop.parent.pk}", {"name": "RENAMED", "version": 99}, format="json"
    )
    assert response.status_code == 409, response.content
    assert response.json()["error"]["code"] == "version_conflict"
    workshop.parent.refresh_from_db()
    assert workshop.parent.name == "COLA PACK"
    assert workshop.parent.version == 1


def test_a_patch_without_a_version_is_a_400(workshop):
    api = signed_in(workshop.manager)
    response = api.patch(f"/api/products/{workshop.parent.pk}", {"name": "RENAMED"}, format="json")
    assert response.status_code == 400
    assert "version" in response.json()["error"]["fields"]


# ------------------------------------------------------------------------------------ idempotency


def test_a_replayed_idempotency_key_returns_the_first_product_and_the_first_delivery(workshop):
    api = signed_in(workshop.manager)
    payload = {"name": "IDEMPOTENT TEA", "kind": "STOCKED"}

    first = call(api, "POST", "/api/products", payload, key="product-1")
    replay = call(api, "POST", "/api/products", payload, key="product-1")
    assert first.status_code == 201, first.content
    assert replay.status_code == 201, replay.content
    assert replay.json()["id"] == first.json()["id"]
    assert Product.objects.filter(name="IDEMPOTENT TEA").count() == 1

    reused = call(api, "POST", "/api/products", {**payload, "name": "OTHER"}, key="product-1")
    assert reused.status_code == 409, reused.content
    assert reused.json()["error"]["code"] == "idempotency_key_reused"

    before = ReceivingRecord.objects.count()
    delivery = {
        "supplier": workshop.supplier.pk,
        "lines": [
            {
                "product": workshop.parent.pk,
                "qty": "1",
                "unit_cost": "1.00",
                "retail_price": "2.00",
            }
        ],
    }
    posted = call(api, "POST", "/api/receivings", delivery, key="receiving-1")
    posted_again = call(api, "POST", "/api/receivings", delivery, key="receiving-1")
    assert posted.status_code == 201, posted.content
    assert posted_again.status_code == 201, posted_again.content
    assert posted_again.json()["id"] == posted.json()["id"]
    assert ReceivingRecord.objects.count() == before + 1


def test_a_replayed_archive_and_mapping_definition_return_the_first_document(workshop):
    api = signed_in(workshop.manager)

    target = make_product("ARCHIVED BY KEY")
    first = call(api, "POST", f"/api/products/{target.pk}/archive", {"reason": "x"}, key="arch-1")
    replay = call(api, "POST", f"/api/products/{target.pk}/archive", {"reason": "x"}, key="arch-1")
    assert first.status_code == 200, first.content
    assert replay.status_code == 200, replay.content
    assert replay.json()["status"] == "ARCHIVED"
    assert replay.json()["version"] == first.json()["version"]
    without_key = api.post(f"/api/products/{target.pk}/archive", {"reason": "x"}, format="json")
    assert without_key.status_code == 422

    child = make_product("KEYED CHILD")
    payload = {"parent": workshop.parent.pk, "ratio": "6", "child_id": child.pk}
    defined = call(api, "POST", "/api/repacks/mappings", payload, key="map-1")
    again = call(api, "POST", "/api/repacks/mappings", payload, key="map-1")
    assert defined.status_code == 201, defined.content
    assert again.status_code == 201, again.content
    assert again.json()["id"] == defined.json()["id"]
    assert RepackMapping.objects.filter(parent=workshop.parent, child=child).count() == 1


# -------------------------------------------------------------------------- list, filters, paging


def test_the_product_list_paginates_by_name_and_filters_like_the_prd():
    api = signed_in(make_user(Role.MANAGER.value))
    category = make_category("BEVERAGES")
    other_category = make_category("SNACKS")
    supplier = make_supplier()
    for number in range(26):
        make_product(f"ITEM {number:02d}", category=category, supplier=supplier, on_hand_qty="10")
    make_product("ARCHIVED ITEM", is_active=False)
    make_product("NON STOCK ITEM", kind=Product.Kind.NON_STOCK, category=other_category)
    short = make_product("SHORT ITEM", category=category, on_hand_qty="1", min_stock_level="2")

    body = api.get("/api/products").json()
    assert body["count"] == 28
    assert body["page"] == 1
    assert body["page_size"] == 25
    assert body["pages"] == 2
    assert [row["name"] for row in body["results"]][:2] == ["ITEM 00", "ITEM 01"]

    assert api.get("/api/products?status=archived").json()["results"][0]["name"] == (
        "ARCHIVED ITEM"
    )
    assert api.get("/api/products?status=all").json()["count"] == 29
    assert api.get(f"/api/products?category={category.pk}").json()["count"] == 27
    assert api.get(f"/api/products?supplier={supplier.pk}").json()["count"] == 26
    assert api.get("/api/products?kind=NON_STOCK").json()["results"][0]["name"] == (
        "NON STOCK ITEM"
    )

    low = api.get("/api/products?low_stock=true").json()
    assert [row["name"] for row in low["results"]] == ["SHORT ITEM"]
    assert api.get("/api/products/low-stock").json()["results"][0]["id"] == short.pk
    assert low["results"][0]["is_low_stock"] is True

    assert api.get("/api/products?status=nonsense").status_code == 400
    assert api.get("/api/products?low_stock=maybe").status_code == 400


def test_the_product_list_filters_by_tax_category_for_the_settings_warning():
    """The App Settings archive warning's read (app-settings PRD §3, spec §7).

    The count is this list's `count`, read with the category and `status=active`; an archived
    product of the same band is not in it. A category id that is not an integer is the list's
    field error, so the screen never counts a mistyped filter.
    """
    api = signed_in(make_user(Role.MANAGER.value))
    standard = TaxCategory.objects.get(name="STANDARD")
    exempt = TaxCategory.objects.get(name="EXEMPT")
    for number in range(2):
        make_product(f"STANDARD ITEM {number}", tax_category=standard)
    make_product("EXEMPT ITEM", tax_category=exempt)
    make_product("ARCHIVED STANDARD", tax_category=standard, is_active=False)

    body = api.get(f"/api/products?tax_category={standard.pk}&status=active").json()

    assert body["count"] == 2
    assert {row["tax_category"] for row in body["results"]} == {standard.pk}
    assert api.get("/api/products?tax_category=not-a-number").status_code == 400


def test_the_low_stock_list_is_the_authoritative_predicate():
    api = signed_in(make_user(Role.CASHIER.value))
    short = make_product("SHORT ITEM", on_hand_qty="1", min_stock_level="2")
    make_product("ARCHIVED SHORT", is_active=False, on_hand_qty="0", min_stock_level="2")
    make_product("SERVICE", kind=Product.Kind.NON_STOCK, min_stock_level="2")
    empty = make_product("NO MINIMUM", min_stock_level=None)
    make_product("PLENTY", on_hand_qty="10", min_stock_level="2")

    body = api.get("/api/products/low-stock").json()
    assert [row["id"] for row in body["results"]] == [short.pk]
    assert body["count"] == 1
    assert body["results"][0]["stock_status"] == "LOW"

    alias = api.get("/api/products?low_stock=true").json()
    assert alias["count"] == 2
    assert {row["id"] for row in alias["results"]} == {short.pk, empty.pk}
    assert {row["stock_status"] for row in alias["results"]} == {"LOW", "OUT"}


def test_the_stock_filter_names_each_level_and_composes_with_the_other_filters():
    """Spec §9 "Stock level": `stock=` names each state, composes, and reads through to the chip."""
    api = signed_in(make_user(Role.CASHIER.value))
    category = make_category("BEVERAGES")
    make_product("OUT ITEM", category=category, on_hand_qty="0", min_stock_level=None)
    make_product("LOW ITEM", category=category, on_hand_qty="1", min_stock_level="2")
    make_product("OK ITEM", category=category, on_hand_qty="10", min_stock_level="2")
    make_product("NO MINIMUM ITEM", on_hand_qty="5", min_stock_level=None)
    make_product("SERVICE ITEM", kind=Product.Kind.NON_STOCK, on_hand_qty="0")
    make_product("ARCHIVED ITEM", is_active=False, on_hand_qty="0", min_stock_level="2")

    def names(query: str) -> list[str]:
        body = api.get(f"/api/products?{query}").json()
        return [row["name"] for row in body["results"]]

    assert names("stock=out") == ["OUT ITEM"]
    assert names("stock=low") == ["LOW ITEM"]
    assert names("stock=ok") == ["NO MINIMUM ITEM", "OK ITEM"]
    assert names(f"stock=low&category={category.pk}") == ["LOW ITEM"]
    assert names("stock=out&status=all") == ["OUT ITEM"]

    row = api.get("/api/products?stock=out").json()["results"][0]
    assert row["stock_status"] == "OUT"
    assert row["is_low_stock"] is False
    assert api.get("/api/products?stock=low").json()["results"][0]["is_low_stock"] is True

    archived = api.get("/api/products?status=archived").json()["results"][0]
    assert archived["stock_status"] == "NA"
    assert archived["is_low_stock"] is False
    service = api.get("/api/products?kind=NON_STOCK").json()["results"][0]
    assert service["stock_status"] == "NA"

    out_count = api.get("/api/products?stock=out").json()["count"]
    low_count = api.get("/api/products?stock=low").json()["count"]
    alias = api.get("/api/products?low_stock=true").json()
    assert alias["count"] == out_count + low_count == 2
    assert {row["stock_status"] for row in alias["results"]} == {"OUT", "LOW"}

    assert api.get("/api/products?stock=maybe").status_code == 400


def test_the_product_list_searches_name_and_sku():
    api = signed_in(make_user(Role.CASHIER.value))
    product = make_product("GREEN TEA")
    make_product("COFFEE")

    assert [row["id"] for row in api.get("/api/products?search=tea").json()["results"]] == [
        product.pk
    ]
    assert [
        row["id"] for row in api.get(f"/api/products?search={product.sku}").json()["results"]
    ] == [product.pk]


def test_the_receive_search_is_capped_at_fifteen_active_hits_and_needs_two_characters():
    """§9 "Receive layout" (server half): per-line search capped at 15; §9 "Archived
    product": the picker sees active rows only, while history still resolves the row.
    """
    api = signed_in(make_user(Role.CASHIER.value))
    for number in range(20):
        make_product(f"WIDGET {number:02d}")
    archived = make_product("WIDGET ARCHIVED", is_active=False)

    body = api.get("/api/products/search?search=WIDGET").json()
    assert len(body) == services.SEARCH_RESULT_LIMIT == 15
    assert archived.sku not in {row["sku"] for row in body}
    assert [row["name"] for row in body][:2] == ["WIDGET 00", "WIDGET 01"]
    assert api.get("/api/products/search?search=w").json() == []
    assert api.get("/api/products/search?search=wid").status_code == 200


def test_the_receiving_history_paginates_and_filters_by_supplier_operator_and_product(workshop):
    api = signed_in(workshop.manager)
    second = make_supplier("BETA")
    other_product = make_product("OTHER PRODUCT")
    services.post_receiving(
        workshop.manager,
        {"supplier": second.pk},
        [{"product": other_product.pk, "qty": "1", "unit_cost": "1.00", "retail_price": "2.00"}],
    )

    body = api.get("/api/receivings").json()
    assert body["count"] == 2
    assert body["page_size"] == 25
    assert body["results"][0]["supplier_name"] == "BETA"

    mine = api.get(f"/api/receivings?supplier={workshop.supplier.pk}").json()
    assert [row["id"] for row in mine["results"]] == [workshop.record.pk]
    assert mine["results"][0]["total_cost"] == "1.00"

    assert api.get(f"/api/receivings?product={other_product.pk}").json()["count"] == 1
    assert api.get(f"/api/receivings?operator={workshop.manager.pk}").json()["count"] == 2
    assert api.get("/api/receivings?since=not-a-date").status_code == 400

    one = api.get("/api/receivings?page_size=1&page=2").json()
    assert one["count"] == 2 and one["pages"] == 2 and len(one["results"]) == 1


def test_the_repack_history_paginates_and_filters_by_direction(workshop):
    api = signed_in(make_user(Role.CASHIER.value))
    first = call(
        api,
        "POST",
        "/api/repacks/execute",
        {"mapping_id": workshop.mapping.pk, "qty": "1", "direction": "FORWARD"},
        key="hist-1",
    )
    assert first.status_code == 200, first.content
    second = call(
        api,
        "POST",
        "/api/repacks/execute",
        {"mapping_id": workshop.mapping.pk, "qty": "1", "direction": "REVERSE"},
        key="hist-2",
    )
    assert second.status_code == 200, second.content

    body = api.get("/api/repacks?page_size=1").json()
    assert body["count"] == 2
    assert body["pages"] == 2
    assert body["results"][0]["direction"] == "REVERSE"

    forward = api.get("/api/repacks?direction=FORWARD").json()
    assert [row["id"] for row in forward["results"]] == [first.json()["id"]]


def test_the_categories_list_defaults_to_all_so_an_archived_row_stays_reachable():
    api = signed_in(make_user(Role.MANAGER.value))
    active = make_category("ACTIVE ONE")
    archived = make_category("ARCHIVED ONE")
    api.post(f"/api/categories/{archived.pk}/archive", {}, format="json")

    everything = api.get("/api/categories").json()
    assert [row["name"] for row in everything["results"]] == ["ACTIVE ONE", "ARCHIVED ONE"]
    only_active = api.get("/api/categories?status=active").json()
    assert [row["id"] for row in only_active["results"]] == [active.pk]
    assert api.get("/api/categories?status=archived").json()["results"][0]["is_archived"] is True
    assert api.get("/api/categories?search=ONE").json()["count"] == 2


def test_the_category_lookup_trims_and_uppercases_and_a_miss_has_no_id():
    """Spec §9 "Category lookup": trims and uppercases before comparing; a miss has no id."""
    api = signed_in(make_user(Role.MANAGER.value))
    category = make_category("BEVERAGES")

    hit = api.get("/api/categories/lookup?name=%20beverages%20")

    assert hit.status_code == 200, hit.content
    assert hit.json() == {"exists": True, "id": category.pk, "name": "BEVERAGES"}
    miss = api.get("/api/categories/lookup?name=snacks")
    assert miss.json() == {"exists": False}
    assert "id" not in miss.json(), "a miss must not name a row"
    assert api.get("/api/categories/lookup").json() == {"exists": False}


def test_a_duplicate_category_through_the_route_carries_the_existing_id():
    """Spec §9 "Category duplicate": `BEVERAGES` then `beverages ` → 409 naming the id."""
    api = signed_in(make_user(Role.MANAGER.value))
    created = api.post("/api/categories", {"name": "BEVERAGES"}, format="json")
    assert created.status_code == 201, created.content

    response = api.post("/api/categories", {"name": "beverages "}, format="json")

    assert response.status_code == 409, response.content
    error = response.json()["error"]
    assert error["code"] == "category_exists"
    # **Use this category** selects it from this payload, without a second request.
    assert error["fields"]["existing"] == {"id": created.json()["id"], "name": "BEVERAGES"}
    assert Category.objects.count() == 1


def test_a_rename_onto_an_existing_name_answers_the_same_category_exists_shape():
    """Spec §7: both duplicate paths answer `{existing: {id, name}}` — create and rename."""
    api = signed_in(make_user(Role.MANAGER.value))
    first = make_category("BEVERAGES")
    second = make_category("SNACKS")

    response = api.patch(f"/api/categories/{first.pk}", {"name": " snacks "}, format="json")

    assert response.status_code == 409, response.content
    error = response.json()["error"]
    assert error["code"] == "category_exists"
    assert error["fields"]["existing"] == {"id": second.pk, "name": "SNACKS"}
    assert Category.objects.get(pk=first.pk).name == "BEVERAGES"


# --------------------------------------------------------------------------- money and snapshots


def test_money_crosses_the_boundary_as_a_two_decimal_string(workshop):
    api = signed_in(workshop.manager)
    body = api.get(f"/api/products/{workshop.parent.pk}").json()
    assert body["cost_price"] == "1.00"
    assert body["retail_price"] == "2.00"
    assert isinstance(body["cost_price"], str)
    assert body["on_hand_qty"] == "11.000"

    detail = api.get(f"/api/receivings/{workshop.record.pk}").json()
    assert detail["total_cost"] == "1.00"
    assert detail["lines"][0]["line_cost"] == "1.00"
    assert detail["lines"][0]["unit_cost"] == "1.00"


def test_the_receiving_detail_is_the_immutable_snapshot(workshop):
    api = signed_in(make_user(Role.CASHIER.value))
    detail = api.get(f"/api/receivings/{workshop.record.pk}").json()

    assert detail["id"] == workshop.record.pk
    assert detail["supplier_id"] == workshop.supplier.pk
    assert detail["supplier_name"] == "ACME"
    assert detail["operator_id"] == workshop.manager.pk
    assert detail["operator_name"] == workshop.manager.display_name
    assert detail["at"]
    assert detail["owner_contribution_amount"] is None
    assert detail["lines"][0]["product_id"] == workshop.parent.pk
    assert detail["lines"][0]["sku"] == workshop.parent.sku
    assert detail["lines"][0]["update_master"] is True

    assert api.get("/api/receivings/999999").status_code == 404


def test_the_retail_prefill_hint_is_computed_by_the_server(workshop):
    api = signed_in(make_user(Role.CASHIER.value))
    body = api.get("/api/products/retail-prefill?cost=10").json()

    assert body == services.retail_prefill_hint("10.00")
    assert body["cost"] == "10.00"
    assert body["retail_price"] == str(services.retail_prefill("10.00"))
    assert api.get("/api/products/retail-prefill?cost=abc").status_code == 400


# ---------------------------------------------------------------------------------- opening stock


def test_opening_stock_writes_the_layer_movement_and_on_hand_and_replays(workshop):
    api = signed_in(workshop.manager)
    target = make_product("MISSED ITEM", on_hand_qty="1")

    response = call(
        api,
        "POST",
        f"/api/products/{target.pk}/opening-stock",
        {"qty": "2.5", "unit_cost": "4.00", "note": "migration"},
        key="opening-1",
    )
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["layer"]["source_type"] == "OPENING_STOCK"
    assert body["layer"]["qty"] == "2.500"
    assert body["layer"]["unit_cost"] == "4.00"
    assert body["product"]["on_hand_qty"] == "3.500"

    replay = call(
        api,
        "POST",
        f"/api/products/{target.pk}/opening-stock",
        {"qty": "2.5", "unit_cost": "4.00", "note": "migration"},
        key="opening-1",
    )
    assert replay.status_code == 201
    assert replay.json()["layer"]["id"] == body["layer"]["id"]
    assert FifoLayer.objects.filter(product=target, source_type=Source.OPENING_STOCK).count() == 1

    archived = make_product("ARCHIVED ITEM", is_active=False)
    refused = api.post(
        f"/api/products/{archived.pk}/opening-stock",
        {"qty": "1", "unit_cost": "1.00"},
        format="json",
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "product_archived"

    non_stock = make_product("SERVICE", kind=Product.Kind.NON_STOCK)
    refused = api.post(
        f"/api/products/{non_stock.pk}/opening-stock",
        {"qty": "1", "unit_cost": "1.00"},
        format="json",
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "product_not_stocked"


# ------------------------------------------------------------------------------- repack preview


def test_the_preview_is_server_computed_with_no_editable_cost(workshop):
    """§9 "Repack preview": the numbers are a server response (the same code that will
    execute), the payload carries no editable cost the client could set.
    """
    api = signed_in(make_user(Role.CASHIER.value))
    response = api.post(
        "/api/repacks/preview",
        {"mapping_id": workshop.mapping.pk, "qty": "3", "direction": "FORWARD"},
        format="json",
    )
    assert response.status_code == 200, response.content
    body = response.json()

    assert body["direction"] == "FORWARD"
    assert body["qty_parent"] == "3.000"
    assert body["qty_child"] == "30.000"
    assert [layer["qty"] for layer in body["consumed"]] == ["3.000"]
    assert body["created"] == {"layer_id": None, "qty": "30.000", "unit_cost": "0.10"}
    assert body["consumed_total_cost"] == "3.00"
    assert body["destination_unit_cost"] == "0.10"
    assert body["remainder"] == "0"
    assert body["parent_on_hand_after"] == "8.000"
    assert body["child_on_hand_after"] == "30.000"
    assert body["blockers"] == []


def test_the_preview_reports_each_blocker_instead_of_raising(workshop):
    api = signed_in(make_user(Role.CASHIER.value))

    short = api.post(
        "/api/repacks/preview",
        {"mapping_id": workshop.mapping.pk, "qty": "999", "direction": "FORWARD"},
        format="json",
    ).json()
    assert [blocker["code"] for blocker in short["blockers"]] == ["insufficient_stock"]
    assert short["blockers"][0]["field"] == "qty"

    missing = api.post(
        "/api/repacks/preview",
        {"mapping_id": 999999, "qty": "1", "direction": "FORWARD"},
        format="json",
    ).json()
    assert [blocker["code"] for blocker in missing["blockers"]] == ["repack_no_mapping"]
    assert missing["consumed"] == []
    assert missing["destination_unit_cost"] is None

    zero = api.post(
        "/api/repacks/preview",
        {"mapping_id": workshop.mapping.pk, "qty": "0", "direction": "FORWARD"},
        format="json",
    ).json()
    assert "repack_zero_quantity" in {blocker["code"] for blocker in zero["blockers"]}


# ------------------------------------------------------------------------------ repack execution


def test_execute_returns_the_audit_record_and_the_history_lists_it(workshop):
    api = signed_in(make_user(Role.CASHIER.value))
    response = call(
        api,
        "POST",
        "/api/repacks/execute",
        {"mapping_id": workshop.mapping.pk, "qty": "2", "direction": "FORWARD"},
        key="execute-1",
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["direction"] == "FORWARD"
    assert body["mapping_id"] == workshop.mapping.pk
    assert body["qty_parent"] == "2.000"
    assert body["qty_child"] == "20.000"
    assert body["destination_unit_cost"] == "0.10"
    assert body["operator_name"] == User.objects.get(role=Role.CASHIER.value).display_name

    history = api.get("/api/repacks").json()
    assert [row["id"] for row in history["results"]] == [body["id"]]

    replay = call(
        api,
        "POST",
        "/api/repacks/execute",
        {"mapping_id": workshop.mapping.pk, "qty": "2", "direction": "FORWARD"},
        key="execute-1",
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == body["id"]
    assert api.get("/api/repacks").json()["count"] == 1


def test_execute_refuses_an_unknown_mapping_with_404(workshop):
    api = signed_in(make_user(Role.CASHIER.value))
    response = call(
        api,
        "POST",
        "/api/repacks/execute",
        {"mapping_id": 999999, "qty": "1", "direction": "FORWARD"},
        key="execute-missing",
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repack_mapping_not_found"


# ---------------------------------------------------------------------------------- movements


def test_the_ledger_is_paginated_newest_first(workshop):
    api = signed_in(make_user(Role.CASHIER.value))
    for index in range(3):
        services.add_opening_stock(workshop.manager, workshop.child, "1", "0.10", f"batch {index}")

    body = api.get(f"/api/products/{workshop.child.pk}/movements?page_size=2").json()
    assert body["count"] == 3
    assert body["pages"] == 2
    assert len(body["results"]) == 2
    assert body["results"][0]["note"] == "batch 2"
    assert body["results"][0]["source_type"] == "OPENING_STOCK"
    # The ledger is an audit trail, so it names the person, not only the account id (§3.4).
    assert body["results"][0]["operator_name"] == workshop.manager.display_name

    assert api.get("/api/products/999999/movements").status_code == 404


# ---------------------------------------------------------------------------------- valuation


def test_the_valuation_report_values_stocked_layers_and_excludes_non_stock():
    api = signed_in(make_user(Role.CASHIER.value))
    stocked = make_product("STOCKED ONE")
    add_layer(stocked, "10", "1.00")
    add_layer(stocked, "5", "2.00")
    non_stock = make_product("SERVICE", kind=Product.Kind.NON_STOCK)
    add_layer(non_stock, "4", "100.00")

    body = api.get("/api/inventory/valuation").json()
    assert body["count"] == 1
    assert body["totals"] == {"value": "20.00"}
    assert body["results"] == [
        {"product_id": stocked.pk, "sku": stocked.sku, "qty": "15.000", "value": "20.00"}
    ]

    first = api.get("/api/inventory/valuation?page_size=1").json()
    assert first["count"] == 1 and first["pages"] == 1
    assert first["totals"] == {"value": "20.00"}


def test_the_valuation_report_can_be_narrowed_to_one_product():
    """The product page reads its own FIFO value; `?product=` is that read, not a second report."""
    api = signed_in(make_user(Role.CASHIER.value))
    stocked = make_product("STOCKED ONE")
    add_layer(stocked, "10", "1.00")
    add_layer(stocked, "5", "2.00")
    other = make_product("STOCKED TWO")
    add_layer(other, "2", "3.00")

    body = api.get(f"/api/inventory/valuation?product={stocked.pk}").json()
    assert body["count"] == 1
    assert body["totals"] == {"value": "20.00"}
    assert body["results"] == [
        {"product_id": stocked.pk, "sku": stocked.sku, "qty": "15.000", "value": "20.00"}
    ]

    empty = api.get("/api/inventory/valuation?product=999999").json()
    assert empty["count"] == 0
    assert empty["totals"] == {"value": "0.00"}
    assert empty["results"] == []

    # No filter is still the whole report; a non-number names the parameter instead of a 500.
    assert api.get("/api/inventory/valuation?product=").json()["count"] == 2
    bad = api.get("/api/inventory/valuation?product=nope")
    assert bad.status_code == 400
    assert "product" in bad.json()["error"]["fields"]


# --------------------------------------------------------------------------------------- errors


def test_archive_and_restore_require_a_reason_and_name_the_field(workshop):
    api = signed_in(workshop.manager)
    for action in ("archive", "restore"):
        response = api.post(f"/api/products/{workshop.parent.pk}/{action}", {}, format="json")
        assert response.status_code == 400, action
        assert "reason" in response.json()["error"]["fields"], action
    workshop.parent.refresh_from_db()
    assert workshop.parent.is_active is True

    assert (
        api.post(f"/api/products/{workshop.parent.pk}/opening-stock", {}, format="json").status_code
        == 400
    )


def test_unknown_records_are_the_api_404_envelope():
    api = signed_in(make_user(Role.CASHIER.value))
    for path in ("/api/products/999999", "/api/receivings/999999"):
        response = api.get(path)
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "not_found"


def test_a_category_archive_refuses_a_second_archive(workshop):
    api = signed_in(workshop.manager)
    first = api.post(f"/api/categories/{workshop.category.pk}/archive", {}, format="json")
    assert first.status_code == 200
    again = api.post(f"/api/categories/{workshop.category.pk}/archive", {}, format="json")
    assert again.status_code == 422
    assert again.json()["error"]["code"] == "category_already_archived"
