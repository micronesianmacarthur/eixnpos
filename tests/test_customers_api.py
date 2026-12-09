"""The Customers API contract through the real URL stack, middleware and role helper (spec §4, §6).

Every route of `docs/spec/customers.md` §4 is exercised at the wire, including the two rows this
branch adds: the manager/admin audit trail and the owner panel. The role matrix is asserted as a
matrix — a cashier reads the list, a detail, payments, the ledger, the owner panel and the till's
search and records a payment, and is refused every write, the audit trail and a settlement;
manager and admin do all of it.

The rest of the acceptance list lives here rather than in the services suite because it is about
the payload the screen receives: 25 rows a page, name-only active-only capped search, an archived
customer absent from search yet resolvable by id, a stale PATCH answered `409 version_conflict`,
a replayed `Idempotency-Key` answering the first payment, and a ledger whose rows are
chronological with the balance each movement left behind.

`GET /api/customers/{id}/purchases` is deferred with the sales app (spec §4) and is named, not
stubbed; the `§5` screens wait on the SPA build, which does not exist yet.
"""

from __future__ import annotations

from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

from eixnpos.apps.customers import services as customer_services
from eixnpos.apps.customers.models import Customer, CustomerPayment
from eixnpos.apps.inventory import services as inventory_services
from eixnpos.apps.inventory.models import OwnerContribution, ReceivingRecord
from eixnpos.apps.suppliers.models import Supplier
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
NAME_SEQUENCE = count(1)


def make_user(role: str) -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"custapi{number}",
        display_name=f"CUSTOMER API {number}",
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


def make_customer(name: str | None = None, **overrides) -> Customer:
    values = {"name": name or f"CUSTOMER {next(NAME_SEQUENCE):02d}"}
    values.update(overrides)
    return Customer.objects.create(**values)


def make_credit_customer(
    name: str = "OWNER", *, balance: str = "0.00", limit: str = "1000.00", owner: bool = True
):
    """A customer with a live credit profile; `owner=True` makes it the single owner account."""
    return make_customer(
        name,
        credit_enabled=True,
        credit_limit=Decimal(limit),
        credit_balance=Decimal(balance),
        is_owner=owner,
    )


def make_contribution(operator: User, amount: str = "500.00") -> OwnerContribution:
    """An owner-funded receiving, written straight into inventory's tables for the fixture."""
    supplier = Supplier.objects.create(name=f"SUPPLIER {next(NAME_SEQUENCE):02d}")
    record = ReceivingRecord.objects.create(
        supplier=supplier, operator=operator, supplier_ref=f"INV-{next(NAME_SEQUENCE):03d}"
    )
    return OwnerContribution.objects.create(
        record=record, amount=Decimal(amount), remaining=Decimal(amount)
    )


def call(api: APIClient, method: str, path: str, data=None, *, key: str = ""):
    """One request, with the submission key a state-changing verb carries (README §6)."""
    kwargs = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    handler = getattr(api, method.lower())
    if data is None:
        return handler(path, **kwargs)
    return handler(path, data, format="json", **kwargs)


# ----------------------------------------------------------------------------------- role matrix


def test_a_cashier_reads_every_screen_and_records_a_payment():
    """§6 Authority — a cashier records a payment and reads everything, and cannot edit,
    archive, restore, set the owner flag, read the audit trail or settle."""
    cashier = make_user(Role.CASHIER.value)
    owner = make_credit_customer("OWNER", balance="100.00")
    contribution = make_contribution(cashier, "500.00")
    api = signed_in(cashier)

    assert api.get("/api/customers").status_code == 200
    assert api.get("/api/customers?status=all&owner=true&credit=true").status_code == 200
    assert api.get(f"/api/customers/{owner.pk}").status_code == 200
    assert api.get(f"/api/customers/{owner.pk}/payments").status_code == 200
    assert api.get(f"/api/customers/{owner.pk}/activity").status_code == 200
    assert api.get(f"/api/customers/{owner.pk}/owner").status_code == 200
    assert api.get("/api/customers/search?q=own").status_code == 200

    paid = call(
        api,
        "POST",
        f"/api/customers/{owner.pk}/payments",
        {"amount": "10.00", "method": "CASH"},
        key="cashier-pay-1",
    )
    assert paid.status_code == 201
    assert paid.json()["reference"] == "PAY-000001"

    refused: list[tuple[str, str, dict | None]] = [
        ("PATCH", f"/api/customers/{owner.pk}", {"name": "RENAMED", "version": owner.version}),
        ("POST", f"/api/customers/{owner.pk}/archive", {"reason": "x"}),
        ("POST", f"/api/customers/{owner.pk}/restore", {"reason": "x"}),
        ("POST", f"/api/customers/{owner.pk}/owner", {"owner": False}),
        ("GET", f"/api/customers/{owner.pk}/audit", None),
        ("POST", f"/api/contributions/{contribution.pk}/settle", {"amount": "10.00"}),
    ]
    for method, path, data in refused:
        response = call(api, method, path, data)
        assert response.status_code == 403, (method, path, response.json())
        assert response.json()["error"]["code"] == "permission_denied"


@pytest.mark.parametrize("role", [Role.MANAGER.value, Role.ADMIN.value])
def test_manager_and_admin_do_everything(role):
    actor = make_user(role)
    api = signed_in(actor)

    created = call(api, "POST", "/api/customers", {"name": "New Customer"}, key=f"create-{role}")
    assert created.status_code == 201
    customer_id = created.json()["id"]
    assert created.json()["duplicate_warning"] is None

    patched = call(
        api,
        "PATCH",
        f"/api/customers/{customer_id}",
        {"email": "new@example.test", "version": created.json()["version"]},
    )
    assert patched.status_code == 200
    assert patched.json()["email"] == "new@example.test"

    assert call(api, "GET", f"/api/customers/{customer_id}/audit").status_code == 200
    archived = call(api, "POST", f"/api/customers/{customer_id}/archive", {"reason": "closing"})
    assert archived.status_code == 200
    restored = call(api, "POST", f"/api/customers/{customer_id}/restore", {"reason": "reopening"})
    assert restored.status_code == 200

    flagged = call(
        api,
        "POST",
        f"/api/customers/{customer_id}/owner",
        {"owner": True, "reason": "the shop's owner"},
    )
    assert flagged.status_code == 200
    assert flagged.json()["is_owner"] is True
    assert flagged.json()["credit_enabled"] is True

    cleared = call(
        api,
        "POST",
        f"/api/customers/{customer_id}/owner",
        {"owner": False, "reason": "handed over"},
    )
    assert cleared.status_code == 200
    assert cleared.json()["is_owner"] is False

    owner = make_credit_customer("OWNER", balance="100.00")
    paid = call(
        api,
        "POST",
        f"/api/customers/{owner.pk}/payments",
        {"amount": "25.00", "method": "CHEQUE"},
        key=f"cheque-{role}",
    )
    assert paid.status_code == 201
    assert paid.json()["method"] == "CHEQUE"

    contribution = make_contribution(actor, "500.00")
    settled = call(
        api,
        "POST",
        f"/api/contributions/{contribution.pk}/settle",
        {"amount": "50.00"},
        key=f"settle-{role}",
    )
    assert settled.status_code == 200
    assert settled.json()["amount"] == "50.00"


# ----------------------------------------------------------------------------------------- list


def test_the_list_paginates_twenty_five_per_page():
    api = signed_in(make_user(Role.MANAGER.value))
    for index in range(30):
        make_customer(f"PAGED {index:02d}")

    first = api.get("/api/customers").json()
    assert first["count"] == 30
    assert first["page"] == 1
    assert first["page_size"] == 25
    assert first["pages"] == 2
    assert len(first["results"]) == 25

    second = api.get("/api/customers?page=2").json()
    assert len(second["results"]) == 5


def test_the_list_filters_by_status_owner_and_credit_and_sorts():
    api = signed_in(make_user(Role.MANAGER.value))
    owner = make_credit_customer("AARON OWNER", balance="50.00")
    debtor = make_credit_customer("ZOE DEBTOR", balance="20.00", owner=False)
    archived = make_customer("MARY ARCHIVED", is_active=False)
    bob = make_customer("BOB PLAIN")

    everything = api.get("/api/customers?status=all").json()
    assert everything["count"] == 4
    assert [row["name"] for row in everything["results"]] == [
        "AARON OWNER",
        "BOB PLAIN",
        "MARY ARCHIVED",
        "ZOE DEBTOR",
    ]

    active = api.get("/api/customers").json()
    assert {row["id"] for row in active["results"]} == {owner.pk, debtor.pk, bob.pk}
    assert active["results"][0]["status"] == "ACTIVE"

    archived_only = api.get("/api/customers?status=archived").json()
    assert [row["id"] for row in archived_only["results"]] == [archived.pk]
    assert archived_only["results"][0]["status"] == "ARCHIVED"

    only_owner = api.get("/api/customers?owner=true").json()
    assert [row["id"] for row in only_owner["results"]] == [owner.pk]

    with_credit = api.get("/api/customers?credit=true&sort=balance").json()
    assert [row["id"] for row in with_credit["results"]] == [owner.pk, debtor.pk]
    assert with_credit["results"][0]["credit_balance"] == "50.00"
    assert with_credit["results"][0]["available_credit"] == "950.00"

    searched = api.get("/api/customers?search=deb").json()
    assert [row["id"] for row in searched["results"]] == [debtor.pk]


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("status=gone", "status"),
        ("sort=price", "sort"),
        ("owner=maybe", "owner"),
        ("credit=perhaps", "credit"),
    ],
)
def test_list_filters_refuse_unknown_values(query: str, field: str):
    api = signed_in(make_user(Role.MANAGER.value))
    response = api.get(f"/api/customers?{query}")
    assert response.status_code == 400
    assert field in response.json()["error"]["fields"]


# --------------------------------------------------------------------------------------- search


def test_search_is_name_only_active_only_and_capped():
    for index in range(25):
        make_customer(f"SMITH {index:02d}")
    archived = make_customer("SMITH ARCHIVED", is_active=False)
    credit = make_credit_customer("SMITH CREDIT", balance="40.00", owner=False)
    credit.email = "smith@example.test"
    credit.save(update_fields=["email"])

    api = signed_in(make_user(Role.CASHIER.value))

    capped = api.get("/api/customers/search?q=smith").json()
    assert len(capped) == 20
    assert archived.pk not in {row["id"] for row in capped}

    assert api.get("/api/customers/search?q=").json() == []

    exact = api.get("/api/customers/search?q=smith cre").json()
    assert len(exact) == 1
    assert exact[0]["id"] == credit.pk
    assert exact[0]["credit_enabled"] is True
    assert exact[0]["credit_balance"] == "40.00"
    assert exact[0]["available_credit"] == "960.00"


def test_an_archived_customer_is_absent_from_search_yet_resolves_by_id():
    archived = make_customer("OLD CUSTOMER", is_active=False)
    api = signed_in(make_user(Role.CASHIER.value))

    assert api.get("/api/customers/search?q=old").json() == []

    detail = api.get(f"/api/customers/{archived.pk}")
    assert detail.status_code == 200
    assert detail.json()["is_active"] is False
    assert detail.json()["status"] == "ARCHIVED"


# -------------------------------------------------------------------------------------- editing


def test_a_stale_patch_answers_409_version_conflict():
    manager = make_user(Role.MANAGER.value)
    customer = make_customer("ACME")

    response = call(
        signed_in(manager),
        "PATCH",
        f"/api/customers/{customer.pk}",
        {"name": "OTHER", "version": customer.version - 1},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "version_conflict"
    assert Customer.objects.get(pk=customer.pk).name == "ACME"


def test_an_archived_customer_refuses_an_edit():
    manager = make_user(Role.MANAGER.value)
    archived = make_customer("GONE", is_active=False)

    response = call(
        signed_in(manager),
        "PATCH",
        f"/api/customers/{archived.pk}",
        {"name": "BACK", "version": archived.version},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "customer_archived"


def test_an_owner_action_without_a_boolean_is_a_field_error():
    manager = make_user(Role.MANAGER.value)
    customer = make_customer("ACME")
    api = signed_in(manager)

    missing = call(api, "POST", f"/api/customers/{customer.pk}/owner", {})
    assert missing.status_code == 400
    assert "owner" in missing.json()["error"]["fields"]

    wrong = call(api, "POST", f"/api/customers/{customer.pk}/owner", {"owner": "sometimes"})
    assert wrong.status_code == 400
    assert "owner" in wrong.json()["error"]["fields"]


def test_an_unknown_contribution_settlement_is_a_404():
    api = signed_in(make_user(Role.MANAGER.value))
    make_credit_customer("OWNER", balance="100.00")

    response = call(api, "POST", "/api/contributions/999999/settle", {"amount": "10.00"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_an_unknown_customer_is_a_404():
    api = signed_in(make_user(Role.MANAGER.value))
    response = api.get("/api/customers/999999")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


# ------------------------------------------------------------------------------------- payments


def test_a_replayed_payment_key_returns_the_first_payment():
    cashier = make_user(Role.CASHIER.value)
    customer = make_credit_customer("DEBTOR", balance="100.00", owner=False)
    api = signed_in(cashier)
    payload = {"amount": "30.00", "method": "CARD"}
    path = f"/api/customers/{customer.pk}/payments"

    first = call(api, "POST", path, payload, key="the-same-key")
    second = call(api, "POST", path, payload, key="the-same-key")

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["reference"] == second.json()["reference"] == "PAY-000001"
    assert CustomerPayment.objects.filter(customer_id=customer.pk).count() == 1
    assert Customer.objects.get(pk=customer.pk).credit_balance == Decimal("70.00")


def test_a_payment_is_bounded_by_the_balance_and_the_method():
    cashier = make_user(Role.CASHIER.value)
    customer = make_credit_customer("DEBTOR", balance="25.00", owner=False)
    api = signed_in(cashier)
    path = f"/api/customers/{customer.pk}/payments"

    too_much = call(api, "POST", path, {"amount": "30.00", "method": "CASH"})
    assert too_much.status_code == 422
    assert too_much.json()["error"]["code"] == "payment_exceeds_balance"

    zero = call(api, "POST", path, {"amount": "0.00", "method": "CASH"})
    assert zero.status_code == 400
    assert "amount" in zero.json()["error"]["fields"]

    cheque = call(api, "POST", path, {"amount": "5.00", "method": "CHEQUE"})
    assert cheque.status_code == 403
    assert Customer.objects.get(pk=customer.pk).credit_balance == Decimal("25.00")


def test_an_archived_customer_takes_no_payment():
    cashier = make_user(Role.CASHIER.value)
    customer = make_credit_customer("DEBTOR", balance="25.00", owner=False)
    customer.is_active = False
    customer.save(update_fields=["is_active"])

    response = call(
        signed_in(cashier),
        "POST",
        f"/api/customers/{customer.pk}/payments",
        {"amount": "5.00", "method": "CASH"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "customer_archived"


# -------------------------------------------------------------------------------------- activity


def test_the_activity_list_is_chronological_with_a_running_balance():
    manager = make_user(Role.MANAGER.value)
    owner = make_credit_customer("OWNER", balance="0.00", limit="500.00")

    customer_services.charge_account(owner.pk, "100.00", sale_number="SALE-0001")
    customer_services.record_payment(manager, owner.pk, "40.00", "CASH")
    contribution = make_contribution(manager, "80.00")
    inventory_services.settle_contribution(manager, contribution.pk, "30.00")

    api = signed_in(make_user(Role.CASHIER.value))
    body = api.get(f"/api/customers/{owner.pk}/activity?order=asc").json()

    rows = body["results"]
    assert [row["kind"] for row in rows] == ["CHARGE", "PAYMENT", "SETTLEMENT"]
    assert [row["amount"] for row in rows] == ["100.00", "40.00", "30.00"]
    assert [row["direction"] for row in rows] == ["DEBIT", "CREDIT", "CREDIT"]
    assert [row["running_balance"] for row in rows] == ["100.00", "60.00", "30.00"]
    assert rows[0]["reference"] == "SALE-0001"
    assert rows[0]["sale_id"] is None
    assert rows[1]["payment_reference"] == "PAY-000001"
    assert rows[1]["payment_id"] is not None
    assert rows[2]["reference"] == f"CONTRIB-{contribution.pk:06d}"
    assert rows[2]["payment_id"] is None

    newest_first = api.get(f"/api/customers/{owner.pk}/activity").json()["results"]
    assert [row["kind"] for row in newest_first] == ["SETTLEMENT", "PAYMENT", "CHARGE"]
    assert newest_first[0]["running_balance"] == "30.00"


def test_the_activity_order_parameter_is_validated():
    customer = make_customer("ACME")
    response = signed_in(make_user(Role.CASHIER.value)).get(
        f"/api/customers/{customer.pk}/activity?order=sideways"
    )
    assert response.status_code == 400
    assert "order" in response.json()["error"]["fields"]


# ----------------------------------------------------------------------------------- owner panel


def test_the_owner_panel_renders_contributions_and_settlements():
    """§6 Owner panel — contributions and settlements render; settlement is manager/admin only
    (the cashier's 403 on `POST /api/contributions/{id}/settle` is asserted in the role matrix)."""
    manager = make_user(Role.MANAGER.value)
    owner = make_credit_customer("OWNER", balance="120.00")
    contribution = make_contribution(manager, "500.00")

    settled = call(
        signed_in(manager),
        "POST",
        f"/api/contributions/{contribution.pk}/settle",
        {"amount": "20.00"},
        key="panel-settle",
    )
    assert settled.status_code == 200

    body = signed_in(make_user(Role.CASHIER.value)).get(f"/api/customers/{owner.pk}/owner").json()

    assert body["owner_charge_balance"] == "100.00"
    assert body["unapplied_contribution_total"] == "480.00"
    assert len(body["contributions"]) == 1
    row = body["contributions"][0]
    assert row["reference"] == f"CONTRIB-{contribution.pk:06d}"
    assert row["amount"] == "500.00"
    assert row["remaining"] == "480.00"
    assert row["receiving_id"] == contribution.record_id
    assert row["receiving_reference"] == contribution.record.supplier_ref
    assert row["operator_name"] == manager.display_name
    assert len(body["settlements"]) == 1
    application = body["settlements"][0]
    assert application["contribution_reference"] == row["reference"]
    assert application["amount"] == "20.00"
    assert application["operator_name"] == manager.display_name


def test_a_non_owner_reads_an_empty_owner_panel():
    customer = make_customer("PLAIN")
    api = signed_in(make_user(Role.CASHIER.value))
    body = api.get(f"/api/customers/{customer.pk}/owner").json()

    assert body["customer"]["is_owner"] is False
    assert body["owner_charge_balance"] == "0.00"
    assert body["unapplied_contribution_total"] == "0.00"
    assert body["contributions"] == []
    assert body["settlements"] == []


# ------------------------------------------------------------------------------------ duplicate


def test_a_duplicate_name_is_a_warning_not_a_refusal():
    """PRD row the §6 table does not name — the duplicate-name warning is non-blocking and
    create-anyway works: 201, the warning text, two rows."""
    api = signed_in(make_user(Role.MANAGER.value))
    make_customer("SAME NAME")

    created = call(api, "POST", "/api/customers", {"name": "same name"}, key="dup-1")
    assert created.status_code == 201
    assert created.json()["duplicate_warning"] == "A customer named 'SAME NAME' already exists."
    assert Customer.objects.filter(name="SAME NAME").count() == 2
