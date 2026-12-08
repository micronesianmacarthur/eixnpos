"""The Supplier table, its normalised key and its audit trail (spec §1, §8; PRD §1, §5, §7).

§1 fixes the columns; §8's "Name uniqueness" row and the PRD's §1.5 require that the *database*
refuses a second row whose normalised name matches, not merely that a service remembers to check
first. The whitespace variants are therefore written through the ORM and, once, through raw SQL
that bypasses `save()` entirely — if the unique index were missing, that test would create a
duplicate instead of failing.

The audit table is the shared `AuditBase` plus the nullable `source` a quick-create names (PRD
§5). The append-only rule itself is proven for the base in `test_core_audit.py`; here the tests
cover the concrete suppliers table, its `PROTECT` subject and the admin registration PRD §7 and
spec/README §7 require.

Email has no rule on the model field on purpose: the service returns the field-level envelope
from `validation.clean_email`, so these tests pin the format rule to that module.
"""

import hashlib

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.validators import EmailValidator
from django.db import IntegrityError, connection, models, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.models import ProtectedError
from rest_framework.exceptions import ValidationError

from eixnpos.apps.suppliers import validation
from eixnpos.apps.suppliers.models import Supplier, SupplierAuditEntry, normalise
from eixnpos.core.audit import AuditAdmin, AuditEntryImmutable

User = get_user_model()

pytestmark = pytest.mark.django_db

TABLE = Supplier._meta.db_table


def make_supplier(name: str = "ACME", **overrides) -> Supplier:
    """A supplier whose only meaningful value is its name, unless a test varies another field."""
    values = {"name": name}
    values.update(overrides)
    return Supplier.objects.create(**values)


def make_actor(username: str = "manager") -> User:
    """A valid account; the PIN fingerprint is derived so two fixtures never collide."""
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=hashlib.sha256(username.encode()).hexdigest(),
    )


def column_types(table: str) -> dict[str, str]:
    """`{column: COLUMN_TYPE}` straight from MySQL — the schema as shipped, not as Django says."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        return dict(cur.fetchall())


# ------------------------------------------------------------------------------- the table


def test_the_supplier_table_is_exactly_the_spec_table():
    """§1: the columns, their nullability and the one business rule — no supplier code."""
    fields = {field.name: field for field in Supplier._meta.fields}

    assert set(fields) == {
        "id",
        "name",
        "name_normalised",
        "contact_person",
        "phone",
        "email",
        "address",
        "notes",
        "is_active",
        "version",
        "created_at",
        "updated_at",
    }
    assert "supplier_code" not in fields

    assert fields["name"].max_length == 150
    assert fields["name"].null is False
    assert fields["name_normalised"].max_length == 150
    assert fields["name_normalised"].unique is True
    assert fields["contact_person"].max_length == 150
    assert fields["phone"].max_length == 50
    assert fields["address"].max_length == 500
    assert fields["notes"].max_length == 1000

    # Optional contact detail is nullable on purpose (spec §1): "never set" is a different fact
    # from an empty string, and the service omits empty optional fields from the detail header.
    for optional in ("contact_person", "phone", "email", "address", "notes"):
        assert fields[optional].null is True, optional

    assert fields["is_active"].default is True
    assert fields["version"].default == 1
    assert fields["created_at"].auto_now_add is True
    assert fields["updated_at"].auto_now is True


def test_the_columns_are_the_types_the_spec_names():
    """§1: `varchar(150)` for both names, the narrower bounds for the contact columns."""
    assert connection.vendor == "mysql", (
        f"the column types are a MySQL fact; this suite ran on {connection.vendor}"
    )

    columns = column_types(TABLE)
    assert columns["name"] == "varchar(150)"
    assert columns["name_normalised"] == "varchar(150)"
    assert columns["contact_person"] == "varchar(150)"
    assert columns["phone"] == "varchar(50)"
    assert columns["address"] == "varchar(500)"
    assert columns["notes"] == "varchar(1000)"
    assert columns["is_active"] == "tinyint(1)"
    assert columns["version"] == "int"


def test_the_normalised_name_carries_a_unique_index_in_the_database():
    """§1: `name_normalised` is unique — an index the database enforces, not a model flag."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s "
            "AND COLUMN_NAME = 'name_normalised'",
            [TABLE],
        )
        rows = cur.fetchall()

    assert rows, "name_normalised has no index at all"
    assert all(non_unique == 0 for _, non_unique, _ in rows), rows


# ---------------------------------------------------------------------------- the key itself


def test_normalise_trims_collapses_internal_whitespace_and_uppercases():
    """§1, PRD §1.5: one definition of the key, and it is the one the column stores."""
    assert normalise("  acme  supplies\t") == "ACME SUPPLIES"
    assert normalise("acme\nsupplies") == "ACME SUPPLIES"
    assert normalise("ACME  LTD") == "ACME LTD"
    assert normalise("acme ") == "ACME"
    assert normalise(" ACME") == "ACME"


def test_save_writes_the_normalised_key_and_stores_the_name_uppercased():
    """§1: the display name is trimmed and uppercased; only the key collapses the spacing."""
    supplier = make_supplier("  acme  supplies ")

    assert supplier.name == "ACME  SUPPLIES"
    assert supplier.name_normalised == "ACME SUPPLIES"

    supplier.refresh_from_db()
    assert supplier.name == "ACME  SUPPLIES"
    assert supplier.name_normalised == "ACME SUPPLIES"


def test_a_partial_save_of_a_rename_moves_the_normalised_key_too():
    """A rename through `save(update_fields=["name"])` must not leave the old name reserved."""
    supplier = make_supplier("ACME")

    supplier.name = "acme  ltd"
    supplier.save(update_fields=["name"])

    supplier.refresh_from_db()
    assert supplier.name == "ACME  LTD"
    assert supplier.name_normalised == "ACME LTD"


def test_whitespace_and_case_variants_collide_on_the_unique_index():
    """§8 "Name uniqueness": `ACME`, `acme ` and ` ACME` are one supplier, not three."""
    make_supplier("ACME")

    for variant in ("acme ", " ACME", "ACME  ", "\tACME\n"):
        with pytest.raises(IntegrityError), transaction.atomic():
            make_supplier(variant)

    assert Supplier.objects.count() == 1


def test_a_doubled_internal_space_is_the_same_name_as_a_single_one():
    """§8's `ACME  LTD`-style variant: collapsing is the point, not trimming only."""
    make_supplier("ACME LTD")

    with pytest.raises(IntegrityError), transaction.atomic():
        make_supplier("ACME  LTD")

    assert Supplier.objects.count() == 1


def test_the_database_refuses_a_duplicate_even_when_save_is_bypassed():
    """The unique index is the real guard: raw SQL never calls `save()` or a service check."""
    make_supplier("ACME")

    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLE} "
                "(name, name_normalised, is_active, version, created_at, updated_at) "
                "VALUES ('ACME', 'ACME', 1, 1, NOW(6), NOW(6))"
            )

    assert Supplier.objects.count() == 1


def test_the_defaults_are_active_version_one_and_timestamps():
    """PRD §1.1: a created record is Active at version 1, with both timestamps written."""
    supplier = make_supplier("ACME")

    assert supplier.is_active is True
    assert supplier.version == 1
    assert supplier.created_at is not None
    assert supplier.updated_at is not None
    assert supplier.email is None
    assert supplier.contact_person is None


# ---------------------------------------------------------------------------- the audit trail


def test_the_audit_entry_is_the_base_plus_the_subject_and_a_nullable_source():
    """PRD §5: the concrete table, its `PROTECT` subject and a source only a quick-create sets."""
    fields = {field.name: field for field in SupplierAuditEntry._meta.fields}

    assert {"actor", "at", "action", "field", "old_value", "new_value", "reason"} <= set(fields)
    assert fields["subject"].remote_field.on_delete is models.PROTECT
    assert fields["subject"].related_model is Supplier
    assert fields["source"].null is True
    assert fields["source"].choices is not None
    assert set(SupplierAuditEntry.Source.values) == {"receiving", "product"}

    # The actor is a reference to AUTH_USER_MODEL, never an import of the users app's models.
    assert fields["actor"].remote_field.model is User


def test_a_quick_create_is_recorded_as_a_create_with_its_source():
    """PRD §5: the same `created` row, tagged `receiving` or `product`; null on the screen."""
    actor = make_actor()
    supplier = make_supplier("ACME")

    (entry,) = SupplierAuditEntry.record(
        actor, "created", supplier, source=SupplierAuditEntry.Source.RECEIVING
    )

    assert entry.action == "created"
    assert entry.field is None
    assert entry.old_value is None
    assert entry.new_value is None
    assert entry.source == "receiving"
    assert list(supplier.audit_entries.all()) == [entry]

    (plain,) = SupplierAuditEntry.record(actor, "created", make_supplier("BETA"))
    assert plain.source is None


def test_an_unknown_source_is_refused_at_the_table_boundary():
    """The trail may only carry the two sources the PRD names."""
    actor = make_actor()
    supplier = make_supplier("ACME")

    with pytest.raises(ValueError):
        SupplierAuditEntry.record(actor, "created", supplier, source="manual")


def test_the_audit_trail_is_one_row_per_changed_field():
    """README §7: field changes are separate rows with old and new as text."""
    actor = make_actor()
    supplier = make_supplier("ACME")

    entries = SupplierAuditEntry.record(
        actor,
        "updated",
        supplier,
        {"name": ("ACME", "ACME LTD"), "phone": (None, "555-0100")},
        reason="Corrected at the counter.",
    )

    assert len(entries) == 2
    by_field = {entry.field: entry for entry in entries}
    assert by_field["name"].old_value == "ACME"
    assert by_field["name"].new_value == "ACME LTD"
    assert by_field["phone"].old_value is None
    assert by_field["phone"].new_value == "555-0100"
    assert all(entry.reason == "Corrected at the counter." for entry in entries)


def test_the_audit_trail_is_append_only_and_the_subject_cannot_be_deleted():
    """README §7: no update or delete path, and the `PROTECT` subject keeps history resolvable."""
    actor = make_actor()
    supplier = make_supplier("ACME")
    (entry,) = SupplierAuditEntry.record(actor, "created", supplier)

    entry.reason = "rewritten"
    with pytest.raises(AuditEntryImmutable):
        entry.save()

    with pytest.raises(AuditEntryImmutable):
        SupplierAuditEntry.objects.filter(pk=entry.pk).update(reason="rewritten")

    with pytest.raises(AuditEntryImmutable):
        entry.delete()

    with pytest.raises(ProtectedError):
        supplier.delete()


def test_the_trail_is_registered_with_the_read_only_audit_admin():
    """README §7: every audit model is registered `AuditAdmin`, never writable."""
    model_admin = admin.site._registry[SupplierAuditEntry]

    assert isinstance(model_admin, AuditAdmin)
    assert "source" in model_admin.list_display
    assert "source" in model_admin.list_filter
    request = None  # permission hooks must not consult the request for an audit model
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False


# ------------------------------------------------------------------------------------ email


def test_email_validation_lives_in_the_validation_module_not_on_the_field():
    """The model keeps a plain `CharField` so the service returns the field-level envelope."""
    field = Supplier._meta.get_field("email")

    assert isinstance(field, models.CharField)
    assert not isinstance(field, models.EmailField)
    assert not any(isinstance(validator, EmailValidator) for validator in field.validators)


def test_clean_email_accepts_case_preserving_valid_addresses_and_blanks():
    """PRD §1.1: validated when provided, case preserved; an empty value clears the field."""
    assert validation.clean_email("  Ops@Example.COM ") == "Ops@Example.COM"
    assert validation.clean_email("") is None
    assert validation.clean_email(None) is None


def test_clean_email_refuses_an_invalid_address_with_the_prds_message():
    """PRD §6: "Enter a valid email address.", under the `email` field."""
    with pytest.raises(ValidationError) as excinfo:
        validation.clean_email("not-an-address")

    assert "email" in excinfo.value.detail
    assert "Enter a valid email address." in str(excinfo.value.detail["email"])


# ----------------------------------------------------------------------------------- migrate


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_the_migrations_build_the_app_from_an_empty_database():
    """Acceptance: `migrate` on an empty database produces the tables and their indexes."""
    head = MigrationLoader(None, ignore_no_migrations=True).graph.leaf_nodes("suppliers")
    assert len(head) == 1, f"suppliers has diverged migrations: {head}"

    MigrationExecutor(connection).migrate([("suppliers", None)])
    remaining = {
        table for table in connection.introspection.table_names() if table.startswith("suppliers_")
    }
    assert remaining == set()

    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    supplier = make_supplier("acme ")
    assert supplier.name_normalised == "ACME"
