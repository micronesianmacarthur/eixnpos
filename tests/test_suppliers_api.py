"""The suppliers API contract through the real URL stack, middleware and role helper (spec §6).

Every row of the role matrix is exercised end to end: a cashier reads the list and a detail and
is refused on every write, lookup, options, quick-create and the audit trail; manager and admin
do everything. The acceptance list is asserted here at the wire — a normalised duplicate answers
`409 supplier_exists` with the existing id, quick-create never silently merges, a stale PATCH is
`409 version_conflict` with the row unchanged, archive returns the affected count and writes the
reason, and `/options` drops an archived supplier immediately.

Detail answers inventory's three values as `0`/`null`/`[]` through the late import until that app
lands (spec §5); serializers own the shape, the service owns the numbers.
"""

from __future__ import annotations

from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import StoreSettings, TaxCategory
from eixnpos.apps.inventory.models import Product, ReceivingRecord
from eixnpos.apps.suppliers.models import Supplier, SupplierAuditEntry
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
CASHIER = (Role.CASHIER.value,)
MANAGER = (Role.MANAGER.value,)
ADMIN = (Role.ADMIN.value,)


@pytest.fixture(autouse=True)
def clear_options_cache():
    cache.clear()
    yield
    cache.clear()


def make_user(role: str) -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"api{number}",
        display_name=f"API {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def make_supplier(name: str = "ACME", **overrides) -> Supplier:
    values = {"name": name}
    values.update(overrides)
    return Supplier.objects.create(**values)


def call(api: APIClient, method: str, path: str, data=None, *, key: str = ""):
    """One request, with the submission key a state-changing verb carries (README §6)."""
    kwargs = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    handler = getattr(api, method.lower())
    if data is None:
        return handler(path, **kwargs)
    return handler(path, data, format="json", **kwargs)


# ----------------------------------------------------------------------------------- role matrix


def test_a_cashier_reads_the_list_and_a_detail_but_writes_nothing():
    supplier = make_supplier("ACME")
    api = signed_in(make_user(Role.CASHIER.value))

    assert api.get("/api/suppliers").status_code == 200
    assert api.get(f"/api/suppliers/{supplier.pk}").status_code == 200

    refused: list[tuple[str, str, dict | None]] = [
        ("POST", "/api/suppliers", {"name": "BETA"}),
        ("PATCH", f"/api/suppliers/{supplier.pk}", {"name": "BETA", "version": 1}),
        ("POST", f"/api/suppliers/{supplier.pk}/archive", {"reason": "x"}),
        ("POST", f"/api/suppliers/{supplier.pk}/restore", {"reason": "x"}),
        ("POST", "/api/suppliers/quick", {"name": "BETA"}),
        ("GET", "/api/suppliers/lookup?name=ACME", None),
        ("GET", "/api/suppliers/options", None),
        ("GET", f"/api/suppliers/{supplier.pk}/audit", None),
    ]
    for method, path, data in refused:
        response = call(api, method, path, data)
        assert response.status_code == 403, f"{method} {path} answered {response.status_code}"

    assert Supplier.objects.count() == 1


@pytest.mark.parametrize("role", MANAGER + ADMIN)
def test_manager_and_admin_can_do_everything(role):
    api = signed_in(make_user(role))

    created = api.post("/api/suppliers", {"name": "ACME", "phone": "111"}, format="json")
    assert created.status_code == 201, created.content
    supplier = created.json()

    assert call(api, "GET", "/api/suppliers/lookup?name=acme").status_code == 200
    assert call(api, "GET", "/api/suppliers/options").status_code == 200
    assert call(api, "GET", f"/api/suppliers/{supplier['id']}/audit").status_code == 200

    patched = api.patch(
        f"/api/suppliers/{supplier['id']}",
        {"name": "ACME LTD", "version": supplier["version"]},
        format="json",
    )
    assert patched.status_code == 200, patched.content

    archived = api.post(
        f"/api/suppliers/{supplier['id']}/archive", {"reason": "Stopped"}, format="json"
    )
    assert archived.status_code == 200, archived.content
    restored = api.post(
        f"/api/suppliers/{supplier['id']}/restore", {"reason": "Back"}, format="json"
    )
    assert restored.status_code == 200, restored.content

    quick = api.post("/api/suppliers/quick", {"name": "BETA"}, format="json")
    assert quick.status_code == 201, quick.content


# ------------------------------------------------------------------------------------- the list


def test_the_list_defaults_to_active_suppliers_sorted_by_name_25_per_page():
    for number in range(26):
        make_supplier(f"SUPPLIER {number:02d}")
    make_supplier("ARCHIVED ONE", is_active=False)

    response = signed_in(make_user(Role.MANAGER.value)).get("/api/suppliers")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 26
    assert body["page"] == 1
    assert body["page_size"] == 25
    assert body["pages"] == 2
    assert len(body["results"]) == 25
    assert [row["name"] for row in body["results"]][:2] == ["SUPPLIER 00", "SUPPLIER 01"]
    assert all(row["status"] == "ACTIVE" for row in body["results"])


def test_the_list_filters_archived_and_all():
    make_supplier("ACME")
    make_supplier("BETA", is_active=False)
    api = signed_in(make_user(Role.MANAGER.value))

    archived = api.get("/api/suppliers?status=archived").json()
    assert [row["name"] for row in archived["results"]] == ["BETA"]
    assert archived["results"][0]["display_name"] == "BETA (archived)"

    everything = api.get("/api/suppliers?status=all").json()
    assert [row["name"] for row in everything["results"]] == ["ACME", "BETA"]

    assert api.get("/api/suppliers?status=nonsense").status_code == 400


def test_the_list_searches_name_contact_person_and_phone():
    make_supplier("ACME", contact_person="Bob Smith", phone="555 0100")
    make_supplier("BETA", contact_person="Alice", phone="555 0200")
    api = signed_in(make_user(Role.MANAGER.value))

    def names(query: str) -> list[str]:
        body = api.get(f"/api/suppliers?search={query}").json()
        return [row["name"] for row in body["results"]]

    assert names("acme") == ["ACME"]
    assert names("bob") == ["ACME"]
    assert names("0200") == ["BETA"]


# ---------------------------------------------------------------------------------- create/lookup


def test_post_creates_returns_the_detail_and_replays_an_idempotency_key():
    api = signed_in(make_user(Role.MANAGER.value))

    first = api.post(
        "/api/suppliers",
        {"name": "  acme  supplies ", "email": "Sales@Acme.test"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="create-1",
    )
    assert first.status_code == 201, first.content
    body = first.json()
    assert body["name"] == "ACME  SUPPLIES"
    assert body["display_name"] == "ACME  SUPPLIES"
    assert body["status"] == "ACTIVE"
    assert body["version"] == 1
    assert body["active_product_count"] == 0
    assert body["last_receiving_at"] is None
    assert body["recent_receivings"] == []

    replay = api.post(
        "/api/suppliers",
        {"name": "  acme  supplies ", "email": "Sales@Acme.test"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="create-1",
    )
    assert replay.status_code == 201
    assert replay.json()["id"] == body["id"]
    assert Supplier.objects.count() == 1
    assert SupplierAuditEntry.objects.filter(action="created").count() == 1


def test_a_normalised_duplicate_post_is_409_with_the_existing_id():
    api = signed_in(make_user(Role.MANAGER.value))
    existing = make_supplier("ACME SUPPLIES")

    response = api.post("/api/suppliers", {"name": "acme supplies"}, format="json")

    assert response.status_code == 409, response.content
    error = response.json()["error"]
    assert error["code"] == "supplier_exists"
    assert error["fields"]["existing"] == {"id": existing.pk, "name": "ACME SUPPLIES"}
    assert Supplier.objects.count() == 1


def test_lookup_reports_existence_and_the_archived_display_name():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME")
    make_supplier("BETA", is_active=False)

    assert api.get("/api/suppliers/lookup?name=acme").json() == {
        "exists": True,
        "id": supplier.pk,
        "display_name": "ACME",
    }
    assert api.get("/api/suppliers/lookup?name=beta").json() == {
        "exists": True,
        "id": Supplier.objects.get(name="BETA").pk,
        "display_name": "BETA (archived)",
    }
    assert api.get("/api/suppliers/lookup?name=missing").json() == {"exists": False}


# ---------------------------------------------------------------------------------- quick-create


def test_quick_create_returns_201_and_records_the_source():
    api = signed_in(make_user(Role.MANAGER.value))

    response = api.post(
        "/api/suppliers/quick",
        {"name": "ACME", "source": "receiving"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="quick-1",
    )

    assert response.status_code == 201, response.content
    supplier = Supplier.objects.get()
    assert response.json()["supplier"]["id"] == supplier.pk
    assert SupplierAuditEntry.objects.get(subject=supplier).source == "receiving"


def test_quick_create_of_an_existing_name_is_409_and_creates_nothing():
    api = signed_in(make_user(Role.MANAGER.value))
    existing = make_supplier("ACME")

    response = api.post("/api/suppliers/quick", {"name": " acme "}, format="json")

    assert response.status_code == 409, response.content
    error = response.json()["error"]
    assert error["code"] == "supplier_exists"
    assert error["fields"]["existing"]["id"] == existing.pk, "Use this supplier needs the id"
    assert Supplier.objects.count() == 1


def test_quick_create_refuses_an_unknown_source():
    api = signed_in(make_user(Role.MANAGER.value))
    response = api.post("/api/suppliers/quick", {"name": "ACME", "source": "fax"}, format="json")
    assert response.status_code == 400
    assert response.json()["error"]["fields"]["source"] == "Choose receiving or product."


# -------------------------------------------------------------------------------------- detail


def test_detail_carries_inventory_defaults_until_inventory_lands():
    supplier = make_supplier("ACME", contact_person="Bob", phone="555", email="a@b.test")
    body = signed_in(make_user(Role.CASHIER.value)).get(f"/api/suppliers/{supplier.pk}").json()

    assert body["id"] == supplier.pk
    assert body["name"] == "ACME"
    assert body["contact_person"] == "Bob"
    assert body["phone"] == "555"
    assert body["email"] == "a@b.test"
    assert body["address"] is None
    assert body["notes"] is None
    assert body["active_product_count"] == 0
    assert body["last_receiving_at"] is None
    assert body["recent_receivings"] == []
    assert body["products"] == []
    assert body["created_at"] and body["updated_at"]


def test_the_detail_lists_the_active_products_that_default_to_the_supplier():
    """PRD §4.2 card 2: the products card is one read with the identity, each row linkable.

    The list is the current default-supplier view (ADR 0004), not "everything ever supplied", so
    an archived product keeps its reference but is not on the card, and another supplier's
    product is not on it either. The card's rows and its count share one predicate.
    """
    actor = make_user(Role.CASHIER.value)
    supplier = make_supplier("ACME")
    other = make_supplier("OTHER")
    standard = TaxCategory.objects.get(name="STANDARD")

    def product(sku: str, name: str, **overrides) -> Product:
        values = {
            "sku": sku,
            "name": name,
            "kind": Product.Kind.STOCKED,
            "tax_category": standard,
            "supplier": supplier,
            "on_hand_qty": "0.000",
        }
        values.update(overrides)
        return Product.objects.create(**values)

    oil = product("acme-0001", "OIL 5L", on_hand_qty="4.500")
    product("acme-0002", "RETIRED OIL", is_active=False)
    product("other-0001", "SOAP", supplier=other)

    body = signed_in(actor).get(f"/api/suppliers/{supplier.pk}").json()

    assert body["active_product_count"] == 1
    assert body["products"] == [
        {"id": oil.pk, "sku": "acme-0001", "name": "OIL 5L", "on_hand_qty": "4.500"}
    ]


def test_an_unknown_detail_is_a_404():
    api = signed_in(make_user(Role.CASHIER.value))
    assert api.get("/api/suppliers/999999").status_code == 404


def test_the_detail_timestamps_carry_the_shop_offset():
    """README §4 / frontend §5: the SPA renders these as-is, so the shop offset must be applied.

    The shop is put on a half-hour zone so UTC and the shop's clock cannot coincide; a plain DRF
    `DateTimeField` answers `…Z`, which is the mismatch this pins.
    """
    StoreSettings.objects.filter(pk=1).update(timezone="Asia/Kolkata")
    actor = make_user(Role.CASHIER.value)
    supplier = make_supplier("ACME")
    ReceivingRecord.objects.create(supplier=supplier, operator=actor, at=timezone.now())

    body = signed_in(actor).get(f"/api/suppliers/{supplier.pk}").json()

    for stamp in ("created_at", "updated_at", "last_receiving_at"):
        assert body[stamp].endswith("+05:30"), f"{stamp} is not the shop's offset: {body[stamp]}"
    assert body["recent_receivings"][0]["at"] == body["last_receiving_at"]


# --------------------------------------------------------------------------------------- edit


def test_patch_edits_and_audits_every_changed_field():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME", phone="111")

    response = api.patch(
        f"/api/suppliers/{supplier.pk}",
        {"name": "Acme Ltd", "phone": "222", "version": 1},
        format="json",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["name"] == "ACME LTD"
    assert body["phone"] == "222"
    assert body["version"] == 2
    assert set(
        SupplierAuditEntry.objects.filter(action="updated").values_list("field", flat=True)
    ) == {"name", "phone"}


def test_a_stale_patch_is_409_and_leaves_the_row_unchanged():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME", phone="111")

    response = api.patch(
        f"/api/suppliers/{supplier.pk}", {"phone": "999", "version": 99}, format="json"
    )

    assert response.status_code == 409, response.content
    assert response.json()["error"]["code"] == "version_conflict"
    supplier.refresh_from_db()
    assert supplier.phone == "111"
    assert supplier.version == 1


def test_patch_without_a_version_is_a_400():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME")
    response = api.patch(f"/api/suppliers/{supplier.pk}", {"phone": "999"}, format="json")
    assert response.status_code == 400
    assert "version" in response.json()["error"]["fields"]


# -------------------------------------------------------------------------- archive and restore


def test_archive_returns_the_affected_count_and_writes_the_reason():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME")

    response = api.post(
        f"/api/suppliers/{supplier.pk}/archive",
        {"reason": "Stopped trading"},
        format="json",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["active_product_count"] == 0
    assert body["supplier"]["status"] == "ARCHIVED"
    assert body["supplier"]["display_name"] == "ACME (archived)"
    row = SupplierAuditEntry.objects.get(action="archived")
    assert row.reason == "Stopped trading"
    assert row.field == "active_product_count"


def test_archive_without_a_reason_is_a_400():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME")
    response = api.post(f"/api/suppliers/{supplier.pk}/archive", {}, format="json")
    assert response.status_code == 400
    assert (
        response.json()["error"]["fields"]["reason"]
        == "A reason is required to archive a supplier."
    )
    supplier.refresh_from_db()
    assert supplier.is_active is True


def test_restore_reactivates_and_refuses_an_active_supplier():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME", is_active=False)

    restored = api.post(
        f"/api/suppliers/{supplier.pk}/restore", {"reason": "Trading again"}, format="json"
    )
    assert restored.status_code == 200, restored.content
    assert restored.json()["supplier"]["status"] == "ACTIVE"

    again = api.post(
        f"/api/suppliers/{supplier.pk}/restore", {"reason": "Trading again"}, format="json"
    )
    assert again.status_code == 422
    assert again.json()["error"]["code"] == "supplier_not_archived"


# ------------------------------------------------------------------------------------ options


def test_options_offers_active_rows_only_and_archive_invalidates_it():
    api = signed_in(make_user(Role.MANAGER.value))
    acme = make_supplier("ACME")
    beta = make_supplier("BETA")

    first = api.get("/api/suppliers/options").json()
    assert first == [{"id": acme.pk, "name": "ACME"}, {"id": beta.pk, "name": "BETA"}]

    api.post(f"/api/suppliers/{beta.pk}/archive", {"reason": "Stopped"}, format="json")

    assert api.get("/api/suppliers/options").json() == [{"id": acme.pk, "name": "ACME"}]


def test_a_quick_created_supplier_is_offered_on_the_very_next_options_read():
    """Spec §8 "Quick-create visibility", decision P4: no 30 s stale picker after a create."""
    api = signed_in(make_user(Role.MANAGER.value))
    acme = make_supplier("ACME")
    assert api.get("/api/suppliers/options").json() == [{"id": acme.pk, "name": "ACME"}]

    quick = api.post("/api/suppliers/quick", {"name": "FRESH FARM"}, format="json")
    assert quick.status_code == 201, quick.content

    assert api.get("/api/suppliers/options").json() == [
        {"id": acme.pk, "name": "ACME"},
        {"id": quick.json()["supplier"]["id"], "name": "FRESH FARM"},
    ]


# -------------------------------------------------------------------------------------- audit


def test_the_audit_trail_is_readable_by_a_manager_with_actor_and_reason():
    api = signed_in(make_user(Role.MANAGER.value))
    supplier = make_supplier("ACME")
    api.patch(
        f"/api/suppliers/{supplier.pk}",
        {"phone": "111", "version": 1},
        format="json",
    )
    api.post(f"/api/suppliers/{supplier.pk}/archive", {"reason": "Stopped"}, format="json")

    response = api.get(f"/api/suppliers/{supplier.pk}/audit")

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["count"] == 2
    actions = {row["action"] for row in body["results"]}
    assert actions == {"updated", "archived"}
    archived = next(row for row in body["results"] if row["action"] == "archived")
    assert archived["reason"] == "Stopped"
    manager = User.objects.get(role=Role.MANAGER.value)
    assert archived["actor"]["display_name"] == manager.display_name


def test_the_audit_trail_of_an_unknown_supplier_is_a_404():
    api = signed_in(make_user(Role.MANAGER.value))
    assert api.get("/api/suppliers/999999/audit").status_code == 404


def test_detail_relays_receiving_totals_as_money_strings():
    """base.md: money crosses the API as a 2dp string.

    A bare `Decimal` in the relayed row reached the client as a JSON number, and the supplier
    page's `<Money>` called `.trim()` on it — the whole screen went white. This pins the wire
    format rather than the serializer's internals.
    """
    from eixnpos.apps.inventory.models import ReceivingLine

    actor = make_user(Role.CASHIER.value)
    supplier = make_supplier("BAZAAR")
    standard = TaxCategory.objects.get(name="STANDARD")
    product = Product.objects.create(
        sku="baz-0001",
        name="RICE 5KG",
        kind=Product.Kind.STOCKED,
        tax_category=standard,
        supplier=supplier,
        on_hand_qty="0.000",
    )
    record = ReceivingRecord.objects.create(supplier=supplier, operator=actor)
    ReceivingLine.objects.create(
        record=record,
        product=product,
        qty="2.000",
        unit_cost="3.50",
        retail_price="5.00",
        update_master=False,
    )

    body = signed_in(actor).get(f"/api/suppliers/{supplier.pk}").json()

    row = body["recent_receivings"][0]
    assert isinstance(row["total_cost"], str), (
        f"total_cost is {type(row['total_cost'])}: {row['total_cost']}"
    )
    assert row["total_cost"] == "7.00"
