"""The supplier services: uniqueness, audit, archive/restore, selectors and the late inventory read.

These are the spec §8 rows that live in a service rather than the schema: normalised duplicates
answer `409 supplier_exists` with the existing id, quick-create records its source, a rename is
one audit row with old and new, a stale edit is `409 version_conflict` and leaves the row alone,
archive/restore are state-checked and audited with the reason, and `options()` is cached and
invalidated by the three writes that can change it. The last section pins spec §5's circular
constraint: this module imports inventory only inside a function, and would work against a present
inventory exactly as it does against the absent one.
"""

from __future__ import annotations

import hashlib
import sys
import types
from datetime import UTC, datetime
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework import status
from rest_framework.exceptions import ValidationError

from eixnpos.apps.suppliers import errors, services
from eixnpos.apps.suppliers.models import Supplier, SupplierAuditEntry
from eixnpos.core.errors import BusinessRule

User = get_user_model()

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)


@pytest.fixture(autouse=True)
def clear_options_cache():
    """The selector cache is process-wide; no test may inherit another test's list."""
    cache.clear()
    yield
    cache.clear()


def make_actor(role: str = "MANAGER") -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"suppliers{number}",
        display_name=f"SUPPLIERS {number}",
        role=role,
        pin_hash=f"hash-{number}",
        pin_fingerprint=hashlib.sha256(str(number).encode()).hexdigest(),
    )


def make_supplier(name: str = "ACME", **overrides) -> Supplier:
    values = {"name": name}
    values.update(overrides)
    return Supplier.objects.create(**values)


def audit_rows(supplier: Supplier, action: str | None = None):
    rows = SupplierAuditEntry.objects.filter(subject=supplier)
    return rows.filter(action=action) if action else rows


def refused(callable_) -> BusinessRule:
    with pytest.raises(BusinessRule) as info:
        callable_()
    return info.value


# -------------------------------------------------------------------------------------- create


def test_create_stores_uppercased_display_and_the_collapsed_key():
    actor = make_actor()
    supplier = services.create(actor, {"name": "  acme  supplies "})

    assert supplier.name == "ACME  SUPPLIES", "display keeps internal spacing (PRD §1.1)"
    assert supplier.name_normalised == "ACME SUPPLIES", "key collapses whitespace (PRD §1.5)"
    assert supplier.is_active is True
    assert supplier.version == 1

    created = audit_rows(supplier, "created").get()
    assert created.actor == actor
    assert created.field is None
    assert created.source is None


def test_create_cleans_optional_fields_and_keeps_email_case():
    supplier = services.create(
        make_actor(),
        {
            "name": "ACME",
            "contact_person": "  Bob Smith  ",
            "phone": "  555 0100 ",
            "email": "Sales@Acme.test",
            "address": " 1 Mill Road ",
            "notes": "  Deliveries Tuesday  ",
        },
    )

    assert supplier.contact_person == "Bob Smith"
    assert supplier.phone == "555 0100"
    assert supplier.email == "Sales@Acme.test"
    assert supplier.address == "1 Mill Road"
    assert supplier.notes == "Deliveries Tuesday"


def test_create_turns_blank_optional_text_into_null():
    supplier = services.create(make_actor(), {"name": "ACME", "phone": "   ", "email": ""})
    assert supplier.phone is None
    assert supplier.email is None


@pytest.mark.parametrize(
    ("name", "message"),
    [
        (None, "Name is required."),
        ("", "Name is required."),
        ("   ", "Name is required."),
        ("A", "Name must be at least 2 characters."),
        ("A" * 151, "Name must be 150 characters or fewer."),
    ],
)
def test_create_refuses_a_missing_or_out_of_bounds_name(name, message):
    with pytest.raises(ValidationError) as info:
        services.create(make_actor(), {"name": name})
    assert info.value.detail["name"][0] == message
    assert Supplier.objects.count() == 0


def test_create_refuses_an_invalid_email():
    with pytest.raises(ValidationError) as info:
        services.create(make_actor(), {"name": "ACME", "email": "not-an-email"})
    assert info.value.detail["email"][0] == "Enter a valid email address."
    assert Supplier.objects.count() == 0


def test_create_refuses_a_normalised_duplicate_with_the_existing_id():
    actor = make_actor()
    first = services.create(actor, {"name": "ACME SUPPLIES"})

    for variant in ("acme supplies", "  ACME   SUPPLIES  ", "Acme Supplies"):
        error = refused(lambda variant=variant: services.create(actor, {"name": variant}))
        assert error.code == errors.SUPPLIER_EXISTS
        assert error.status_code == status.HTTP_409_CONFLICT
        assert error.fields["existing"] == {"id": first.pk, "name": "ACME SUPPLIES"}

    assert Supplier.objects.count() == 1
    assert audit_rows(first, "created").count() == 1


def test_create_records_the_quick_create_source():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME"}, source="receiving")
    created = audit_rows(supplier, "created").get()
    assert created.source == SupplierAuditEntry.Source.RECEIVING


def test_create_refuses_an_unknown_source():
    with pytest.raises(ValidationError) as info:
        services.create(make_actor(), {"name": "ACME"}, source="fax")
    assert info.value.detail["source"][0] == "Choose receiving or product."


def test_create_replays_an_idempotent_submission_once():
    actor = make_actor()
    first = services.create(actor, {"name": "ACME"}, idempotency_key="create-1")
    second = services.create(actor, {"name": "ACME"}, idempotency_key="create-1")

    assert second.pk == first.pk
    assert Supplier.objects.count() == 1
    assert audit_rows(first, "created").count() == 1


def test_create_reusing_a_key_for_a_different_name_is_a_409():
    actor = make_actor()
    services.create(actor, {"name": "ACME"}, idempotency_key="create-1")

    error = refused(lambda: services.create(actor, {"name": "OTHER"}, idempotency_key="create-1"))
    assert error.code == "idempotency_key_reused"
    assert error.status_code == status.HTTP_409_CONFLICT
    assert Supplier.objects.count() == 1


# -------------------------------------------------------------------------------------- update


def test_update_writes_one_audit_row_per_changed_field_with_old_and_new():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111"})

    updated = services.update(
        actor,
        supplier,
        {"name": "Acme Ltd", "phone": "222", "contact_person": "Bob"},
        1,
    )

    assert updated.name == "ACME LTD"
    assert updated.phone == "222"
    assert updated.contact_person == "Bob"
    assert updated.version == 2
    rows = {row.field: row for row in audit_rows(supplier, "updated")}
    assert set(rows) == {"name", "phone", "contact_person"}
    assert (rows["name"].old_value, rows["name"].new_value) == ("ACME", "ACME LTD")
    assert (rows["phone"].old_value, rows["phone"].new_value) == ("111", "222")
    assert (rows["contact_person"].old_value, rows["contact_person"].new_value) == (None, "Bob")


def test_update_records_an_optional_reason_on_each_field_row():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111"})

    services.update(
        actor,
        supplier,
        {"name": "ACME LTD", "phone": "222", "reason": "Corrected the trading name"},
        1,
    )

    reasons = set(audit_rows(supplier, "updated").values_list("reason", flat=True))
    assert reasons == {"Corrected the trading name"}


def test_update_ignores_unchanged_fields_and_does_not_bump_the_version():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111"})

    updated = services.update(actor, supplier, {"name": "acme", "phone": "111"}, 1)

    assert updated.version == 1
    assert updated.phone == "111"
    assert audit_rows(supplier, "updated").count() == 0


def test_update_clears_an_optional_field_and_audits_the_null():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111"})

    services.update(actor, supplier, {"phone": ""}, 1)

    supplier.refresh_from_db()
    assert supplier.phone is None
    row = audit_rows(supplier, "updated").get()
    assert (row.old_value, row.new_value) == ("111", None)


def test_update_refuses_a_stale_version_and_leaves_the_row_unchanged():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111"})

    error = refused(lambda: services.update(actor, supplier, {"phone": "999"}, 2))

    assert error.code == errors.VERSION_CONFLICT
    assert error.status_code == status.HTTP_409_CONFLICT
    supplier.refresh_from_db()
    assert supplier.phone == "111"
    assert supplier.version == 1
    assert audit_rows(supplier, "updated").count() == 0


def test_update_requires_the_version_the_form_loaded():
    supplier = services.create(make_actor(), {"name": "ACME"})
    with pytest.raises(ValidationError) as info:
        services.update(make_actor(), supplier, {"phone": "111"}, None)
    assert info.value.detail["version"][0] == "The version must be a whole number."


def test_update_refuses_status_as_an_editable_field():
    supplier = services.create(make_actor(), {"name": "ACME"})
    with pytest.raises(ValidationError) as info:
        services.update(make_actor(), supplier, {"is_active": False}, 1)
    assert "archive or restore" in info.value.detail["is_active"][0]


def test_rename_refuses_another_suppliers_normalised_name():
    actor = make_actor()
    taken = services.create(actor, {"name": "ACME"})
    other = services.create(actor, {"name": "BETA"})

    error = refused(lambda: services.update(actor, other, {"name": " acme "}, 1))

    assert error.code == errors.SUPPLIER_EXISTS
    assert error.fields["existing"]["id"] == taken.pk
    other.refresh_from_db()
    assert other.name == "BETA"


# ------------------------------------------------------------------------ archive and restore


def test_archive_deactivates_audits_the_reason_and_returns_the_count():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME"})

    result = services.archive(actor, supplier, "Stopped trading")

    assert result.active_product_count == 0, "inventory is absent, so the honest count is zero"
    assert result.supplier.is_active is False
    assert result.supplier.version == 2
    row = audit_rows(supplier, "archived").get()
    assert row.reason == "Stopped trading"
    assert row.field == "active_product_count"
    assert (row.old_value, row.new_value) == (None, "0")


def test_archive_requires_a_reason():
    supplier = services.create(make_actor(), {"name": "ACME"})
    with pytest.raises(ValidationError) as info:
        services.archive(make_actor(), supplier, "   ")
    assert info.value.detail["reason"][0] == "A reason is required to archive a supplier."
    supplier.refresh_from_db()
    assert supplier.is_active is True


def test_archive_refuses_an_already_archived_supplier():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME"})
    services.archive(actor, supplier, "Stopped trading")
    supplier.refresh_from_db()

    error = refused(lambda: services.archive(actor, supplier, "Again"))

    assert error.code == errors.SUPPLIER_ALREADY_ARCHIVED
    assert error.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    supplier.refresh_from_db()
    assert supplier.version == 2


def test_restore_reactivates_audits_the_reason_and_keeps_details():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111"})
    services.archive(actor, supplier, "Stopped trading")

    restored = services.restore(actor, supplier, "Trading again")

    assert restored.is_active is True
    assert restored.name == "ACME"
    assert restored.phone == "111"
    row = audit_rows(supplier, "restored").get()
    assert row.reason == "Trading again"
    assert row.field is None


def test_restore_refuses_an_active_supplier():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME"})

    error = refused(lambda: services.restore(actor, supplier, "Nothing to do"))

    assert error.code == errors.SUPPLIER_NOT_ARCHIVED
    assert error.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


def test_restore_requires_a_reason():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME"})
    services.archive(actor, supplier, "Stopped trading")

    with pytest.raises(ValidationError) as info:
        services.restore(actor, supplier, None)
    assert info.value.detail["reason"][0] == "A reason is required to restore a supplier."


# ------------------------------------------------------------------------------ inventory reads


def test_inventory_reads_answer_zero_null_and_empty_while_the_app_is_absent():
    supplier = services.create(make_actor(), {"name": "ACME"})

    assert services.active_product_count(supplier) == 0
    assert services.last_receiving_at(supplier) is None
    assert services.recent_receivings(supplier) == []


def test_inventory_reads_relay_the_owners_service_when_it_exists(monkeypatch):
    seen: dict[str, object] = {}
    package = types.ModuleType("eixnpos.apps.inventory")
    package.__path__ = []  # type: ignore[attr-defined]
    inventory = types.ModuleType("eixnpos.apps.inventory.services")
    at = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)

    def count_for_supplier(pk: int) -> int:
        seen["count_pk"] = pk
        return 4

    def history_for_supplier(pk: int, limit: int):
        seen["history"] = (pk, limit)
        return [{"at": at, "supplier_ref": "RC-1"}]

    inventory.active_product_count_for_supplier = count_for_supplier  # type: ignore[attr-defined]
    inventory.receiving_history_for_supplier = history_for_supplier  # type: ignore[attr-defined]
    package.services = inventory  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eixnpos.apps.inventory", package)
    monkeypatch.setitem(sys.modules, "eixnpos.apps.inventory.services", inventory)

    supplier = make_supplier("ACME")

    assert services.active_product_count(supplier) == 4
    assert seen["count_pk"] == supplier.pk
    assert services.recent_receivings(supplier) == [{"at": at, "supplier_ref": "RC-1"}]
    assert seen["history"] == (supplier.pk, 10)
    assert services.last_receiving_at(supplier) == at


# --------------------------------------------------------------------------- DTOs and selectors


def test_get_returns_a_dto_with_the_archived_display_name():
    supplier = services.create(make_actor(), {"name": "ACME", "phone": "111"})
    dto = services.get(supplier.pk)

    assert dto.id == supplier.pk
    assert dto.name == "ACME"
    assert dto.display_name == "ACME"
    assert dto.phone == "111"
    assert dto.version == 1

    services.archive(make_actor(), supplier, "Stopped trading")
    assert services.get(supplier.pk).display_name == "ACME (archived)"


def test_get_raises_the_models_lookup_miss():
    with pytest.raises(Supplier.DoesNotExist):
        services.get(999_999)


def test_display_names_marks_archived_rows_and_omits_unknown_ids():
    actor = make_actor()
    active = services.create(actor, {"name": "ACME"})
    archived = services.create(actor, {"name": "BETA"})
    services.archive(actor, archived, "Stopped trading")

    names = services.display_names([active.pk, archived.pk, 999_999])

    assert names == {active.pk: "ACME", archived.pk: "BETA (archived)"}


def test_lookup_matches_exactly_on_the_normalised_name_including_archived():
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME SUPPLIES"})

    assert services.lookup("  acme   supplies ").id == supplier.pk
    assert services.lookup("ACME") is None
    assert services.lookup(None) is None
    assert services.lookup("   ") is None

    services.archive(actor, supplier, "Stopped trading")
    archived = services.lookup("acme supplies")
    assert archived.id == supplier.pk
    assert archived.display_name == "ACME SUPPLIES (archived)"


def test_options_offers_only_active_suppliers_as_pairs():
    actor = make_actor()
    beta = services.create(actor, {"name": "BETA"})
    acme = services.create(actor, {"name": "ACME"})
    services.archive(actor, beta, "Stopped trading")

    assert services.options() == [(acme.pk, "ACME")]


def test_options_is_cached_until_a_write_invalidates_it():
    actor = make_actor()
    acme = services.create(actor, {"name": "ACME"})
    assert services.options() == [(acme.pk, "ACME")]

    # A direct ORM insert bypasses the service, so only the 30 s cache explains the stale list.
    fresh = make_supplier("FRESH")
    assert services.options() == [(acme.pk, "ACME")], "the 30 s cache still answers"

    services.archive(actor, acme, "Stopped trading")
    assert services.options() == [(fresh.pk, "FRESH")], "archive invalidates the cache"


def test_a_rename_invalidates_the_options_cache():
    actor = make_actor()
    acme = services.create(actor, {"name": "ACME"})
    assert services.options() == [(acme.pk, "ACME")]

    services.update(actor, acme, {"name": "ACME SUPPLIES"}, 1)

    assert services.options() == [(acme.pk, "ACME SUPPLIES")]


def test_a_create_invalidates_the_options_cache():
    """Spec §8 "Quick-create visibility": the very next read includes the new supplier."""
    actor = make_actor()
    acme = services.create(actor, {"name": "ACME"})
    assert services.options() == [(acme.pk, "ACME")]

    # A direct ORM insert bypasses the service, so only the cache explains the stale list.
    direct = make_supplier("DIRECT")
    assert services.options() == [(acme.pk, "ACME")], "the 30 s cache still answers"

    fresh = services.create(actor, {"name": "FRESH"})

    assert services.options() == [
        (acme.pk, "ACME"),
        (direct.pk, "DIRECT"),
        (fresh.pk, "FRESH"),
    ], "create invalidates the cache"


def test_assert_active_returns_an_active_supplier_and_refuses_an_archived_one():
    """README §2.1: inventory's `assert_active` edge returns the DTO or a stable refusal."""
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111"})

    active = services.assert_active(supplier)
    assert active.id == supplier.pk
    assert active.phone == "111"
    assert services.assert_active(supplier.pk).id == supplier.pk

    services.archive(actor, supplier, "Stopped trading")
    error = refused(lambda: services.assert_active(supplier.pk))

    assert error.code == errors.SUPPLIER_INACTIVE
    assert error.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    assert "archived" in error.message
    with pytest.raises(Supplier.DoesNotExist):
        services.assert_active(999_999)
