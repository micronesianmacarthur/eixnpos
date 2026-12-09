"""The customer tables of docs/spec/customers.md §1, proved at the database.

§1's columns and its three schema rules are facts about the shipped MySQL schema, not service
conventions: the balance stays inside `0 .. credit_limit`, an enabled credit profile has a
positive limit, and at most one active owner exists (decision C1) — the last through a stored
generated column with a unique index over it, because MySQL has no partial index.
`CustomerPayment` and `CustomerAccountActivity` are append-only once written (PRD §13, §14);
each rule is tried as an illegal write here, so a constraint that only lives in the model and
not in the database would show up as a passing duplicate instead of a failure.

The activity table is the mechanism §1 did not name (the card adds the row): `charge_account`
writes one and §4 exposes `/activity` with a running balance, so this file pins its columns,
its positive-amount CHECK and its `(customer, at)` read index.

Nothing here imports another app's models, and the static check at the bottom keeps it that way
(README §2.1 rule 1).
"""

import ast
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, models, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from eixnpos.apps.customers.models import (
    ActivityDirection,
    ActivityKind,
    Customer,
    CustomerAccountActivity,
    CustomerAuditEntry,
    CustomerPayment,
    CustomerRecordImmutable,
    PaymentMethod,
)
from eixnpos.core.audit import AuditAdmin, AuditEntryImmutable

User = get_user_model()

pytestmark = pytest.mark.django_db

MODELS_PATH = Path("src/eixnpos/apps/customers/models.py")


def make_actor(username: str = "manager", role: str = "MANAGER") -> User:
    """A valid account; the PIN fingerprint is derived so two fixtures never collide."""
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_customer(name: str = "ADA LOVELACE", **overrides) -> Customer:
    values = {"name": name}
    values.update(overrides)
    return Customer.objects.create(**values)


def make_payment(customer: Customer, operator: User, **overrides) -> CustomerPayment:
    values = {
        "number": 1,
        "customer": customer,
        "amount": Decimal("10.00"),
        "method": PaymentMethod.CASH,
        "operator": operator,
        "balance_after": Decimal("0.00"),
    }
    values.update(overrides)
    return CustomerPayment.objects.create(**values)


def make_activity(customer: Customer, **overrides) -> CustomerAccountActivity:
    values = {
        "customer": customer,
        "at": timezone.now(),
        "kind": ActivityKind.CHARGE,
        "amount": Decimal("10.00"),
        "direction": ActivityDirection.DEBIT,
        "balance_after": Decimal("10.00"),
    }
    values.update(overrides)
    return CustomerAccountActivity.objects.create(**values)


def column_types(table: str) -> dict[str, str]:
    """`{column: COLUMN_TYPE}` straight from MySQL — the schema as shipped, not as Django says."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        return dict(cur.fetchall())


def field_names(model: type[models.Model]) -> set[str]:
    return {field.name for field in model._meta.fields}


# ------------------------------------------------------------------------------- the customer


def test_the_customer_table_is_exactly_the_spec_table():
    """§1: the columns, their types and nullability, read from the shipped MySQL schema."""
    assert field_names(Customer) == {
        "id",
        "name",
        "email",
        "phone",
        "address",
        "credit_enabled",
        "credit_limit",
        "credit_balance",
        "initial_balance_set_at",
        "is_owner",
        "owner_marker",
        "is_active",
        "version",
        "created_at",
        "updated_at",
    }

    assert column_types("customers_customer") == {
        "id": "bigint",
        "name": "varchar(150)",
        "email": "varchar(254)",
        "phone": "varchar(50)",
        "address": "varchar(500)",
        "credit_enabled": "tinyint(1)",
        "credit_limit": "decimal(12,2)",
        "credit_balance": "decimal(12,2)",
        "initial_balance_set_at": "datetime(6)",
        "is_owner": "tinyint(1)",
        "owner_marker": "int",
        "is_active": "tinyint(1)",
        "version": "int",
        "created_at": "datetime(6)",
        "updated_at": "datetime(6)",
    }

    fields = {field.name: field for field in Customer._meta.fields}
    assert fields["name"].unique is False
    assert fields["credit_balance"].default == Decimal("0.00")
    assert fields["credit_limit"].default == Decimal("0.00")
    assert fields["credit_enabled"].default is False
    assert fields["is_owner"].default is False
    assert fields["is_active"].default is True
    assert fields["version"].default == 1
    for nullable in ("email", "phone", "address", "initial_balance_set_at"):
        assert fields[nullable].null is True


def test_a_new_customer_starts_with_no_credit_and_no_owner_flag():
    """§1 defaults: credit off, both money columns zero, active, version 1, no owner marker."""
    customer = make_customer()

    assert customer.credit_enabled is False
    assert customer.credit_limit == Decimal("0.00")
    assert customer.credit_balance == Decimal("0.00")
    assert customer.is_owner is False
    assert customer.is_active is True
    assert customer.version == 1
    assert customer.initial_balance_set_at is None
    assert customer.owner_marker is None


def test_the_name_is_trimmed_and_uppercased_but_is_not_unique():
    """base.md's case convention applies to the display name; PRD §1.3 forbids uniqueness."""
    first = make_customer(name="  ada lovelace ")
    second = make_customer(name="Ada Lovelace")

    assert first.name == "ADA LOVELACE"
    assert second.name == "ADA LOVELACE"
    assert Customer.objects.filter(name="ADA LOVELACE").count() == 2


def test_the_balance_check_refuses_a_negative_or_over_limit_balance():
    """§1: `0 <= credit_balance <= credit_limit`, refused by MySQL rather than a service."""
    make_customer(
        name="AT LIMIT",
        credit_enabled=True,
        credit_limit=Decimal("50.00"),
        credit_balance=Decimal("50.00"),
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        make_customer(
            name="NEGATIVE",
            credit_enabled=True,
            credit_limit=Decimal("50.00"),
            credit_balance=Decimal("-0.01"),
        )

    with pytest.raises(IntegrityError), transaction.atomic():
        make_customer(
            name="OVER LIMIT",
            credit_enabled=True,
            credit_limit=Decimal("50.00"),
            credit_balance=Decimal("50.01"),
        )


def test_the_credit_limit_check_requires_a_positive_limit_only_when_enabled():
    """§1: `NOT credit_enabled OR credit_limit > 0`; a disabled profile stores zero."""
    make_customer(name="DISABLED", credit_enabled=False, credit_limit=Decimal("0.00"))

    with pytest.raises(IntegrityError), transaction.atomic():
        make_customer(name="ENABLED ZERO", credit_enabled=True, credit_limit=Decimal("0.00"))

    with pytest.raises(IntegrityError), transaction.atomic():
        make_customer(name="ENABLED NEGATIVE", credit_enabled=True, credit_limit=Decimal("-5.00"))


def test_the_owner_marker_is_a_stored_generated_column_with_a_unique_index():
    """C1: MySQL has no partial index, so the owner state is a generated column + unique index."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT EXTRA, GENERATION_EXPRESSION FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'customers_customer' "
            "AND COLUMN_NAME = 'owner_marker'"
        )
        extra, expression = cur.fetchone()

    assert "STORED GENERATED" in extra
    assert "is_owner" in expression
    assert "is_active" in expression

    with connection.cursor() as cur:
        cur.execute(
            "SHOW INDEX FROM customers_customer "
            "WHERE Key_name = 'customers_customer_owner_marker_uq'"
        )
        rows = cur.fetchall()
    assert len(rows) == 1
    assert rows[0][1] == 0  # non_unique = 0: the index is unique


def test_only_one_active_owner_is_allowed_and_archiving_releases_the_marker():
    """C1: a second active owner is refused; an archived owner plus an active one is allowed."""
    owner = make_customer(name="OWNER", is_owner=True)
    assert Customer.objects.get(pk=owner.pk).owner_marker == 1

    with pytest.raises(IntegrityError), transaction.atomic():
        make_customer(name="SECOND OWNER", is_owner=True)

    # Archiving keeps the flag but clears the stored marker, because the row is no longer active.
    owner.is_active = False
    owner.save()
    assert Customer.objects.get(pk=owner.pk).owner_marker is None

    successor = make_customer(name="SECOND OWNER", is_owner=True)
    assert successor.owner_marker == 1

    # Non-owners do not carry the marker and may be active in any number.
    make_customer(name="REGULAR ONE")
    make_customer(name="REGULAR TWO")


# ---------------------------------------------------------------- the payment ledger


def test_the_payment_table_is_exactly_the_spec_table():
    """§1: the payment columns and their types — integer number, 2dp money, method vocabulary."""
    assert field_names(CustomerPayment) == {
        "id",
        "number",
        "customer",
        "amount",
        "method",
        "note",
        "operator",
        "at",
        "balance_after",
    }

    assert column_types("customers_customerpayment") == {
        "id": "bigint",
        "number": "int",
        "amount": "decimal(12,2)",
        "method": "varchar(16)",
        "note": "varchar(500)",
        "at": "datetime(6)",
        "balance_after": "decimal(12,2)",
        "customer_id": "bigint",
        "operator_id": "bigint",
    }

    fields = {field.name: field for field in CustomerPayment._meta.fields}
    assert fields["number"].unique is True
    assert fields["number"].null is False
    assert fields["method"].choices == PaymentMethod.choices
    assert fields["customer"].remote_field.on_delete is models.PROTECT
    assert fields["operator"].remote_field.on_delete is models.PROTECT
    assert {PaymentMethod.CASH, PaymentMethod.CARD, PaymentMethod.CHEQUE} == set(
        PaymentMethod.values
    )


def test_the_payment_number_is_unique():
    """§3: one `PAY-` value per payment, enforced by the unique index."""
    customer = make_customer()
    operator = make_actor()
    make_payment(customer, operator, number=1)

    with pytest.raises(IntegrityError), transaction.atomic():
        make_payment(customer, operator, number=1)


def test_a_written_payment_cannot_be_saved_again_or_deleted():
    """PRD §14: payments are immutable evidence — no correction path in v1."""
    payment = make_payment(make_customer(), make_actor())

    payment.note = "EDITED"
    with pytest.raises(CustomerRecordImmutable):
        payment.save()

    with pytest.raises(CustomerRecordImmutable):
        payment.delete()

    with pytest.raises(CustomerRecordImmutable):
        CustomerPayment.objects.filter(pk=payment.pk).update(amount=Decimal("1.00"))

    with pytest.raises(CustomerRecordImmutable):
        CustomerPayment.objects.filter(pk=payment.pk).delete()


def test_a_customer_with_payments_cannot_be_deleted():
    """§1: the customer FK is `PROTECT`, so a payment keeps its customer resolvable."""
    payment = make_payment(make_customer(), make_actor())

    with pytest.raises(ProtectedError):
        payment.customer.delete()


# ---------------------------------------------------------------- the account activity ledger


def test_the_activity_table_is_exactly_the_spec_row_the_card_adds():
    """§1 (card row): the running-ledger columns, the data-only sale reference, 2dp money."""
    assert field_names(CustomerAccountActivity) == {
        "id",
        "customer",
        "at",
        "kind",
        "amount",
        "direction",
        "balance_after",
        "reference",
        "payment",
        "sale_id",
    }

    assert column_types("customers_customeraccountactivity") == {
        "id": "bigint",
        "at": "datetime(6)",
        "kind": "varchar(16)",
        "amount": "decimal(12,2)",
        "direction": "varchar(16)",
        "balance_after": "decimal(12,2)",
        "reference": "varchar(64)",
        "sale_id": "int",
        "customer_id": "bigint",
        "payment_id": "bigint",
    }

    fields = {field.name: field for field in CustomerAccountActivity._meta.fields}
    assert fields["kind"].choices == ActivityKind.choices
    assert fields["direction"].choices == ActivityDirection.choices
    assert fields["customer"].remote_field.on_delete is models.PROTECT
    assert fields["payment"].remote_field.on_delete is models.PROTECT
    assert fields["payment"].null is True
    assert fields["sale_id"].null is True
    assert fields["reference"].null is True
    assert set(ActivityKind.values) == {"CHARGE", "PAYMENT", "SETTLEMENT", "REVERSAL"}
    assert set(ActivityDirection.values) == {"DEBIT", "CREDIT"}


def test_the_activity_amount_is_positive():
    """§1 (card row): the direction, not the sign, says which way the balance moved."""
    customer = make_customer()

    with pytest.raises(IntegrityError), transaction.atomic():
        make_activity(customer, amount=Decimal("0.00"))

    with pytest.raises(IntegrityError), transaction.atomic():
        make_activity(customer, amount=Decimal("-1.00"))


def test_a_written_activity_row_cannot_be_saved_again_or_deleted():
    """PRD §6.4/§12: the ledger is append-only; a correction is a new REVERSAL row."""
    activity = make_activity(make_customer())

    activity.reference = "PAY-000009"
    with pytest.raises(CustomerRecordImmutable):
        activity.save()

    with pytest.raises(CustomerRecordImmutable):
        activity.delete()

    with pytest.raises(CustomerRecordImmutable):
        CustomerAccountActivity.objects.filter(pk=activity.pk).update(amount=Decimal("1.00"))

    with pytest.raises(CustomerRecordImmutable):
        CustomerAccountActivity.objects.filter(pk=activity.pk).delete()


def test_the_activity_table_is_indexed_by_customer_and_time():
    """§1 (card row): `(customer, at)`, the order the account-activity screen reads."""
    with connection.cursor() as cur:
        cur.execute(
            "SHOW INDEX FROM customers_customeraccountactivity "
            "WHERE Key_name = 'customers_activity_customer_at'"
        )
        rows = sorted(cur.fetchall(), key=lambda row: row[3])  # Seq_in_index is column 4

    assert [row[4] for row in rows] == ["customer_id", "at"]


# ---------------------------------------------------------------------------------- the audit


def test_the_audit_entry_is_the_shared_base_with_a_protected_subject():
    """README §7: one concrete audit table per app, subject FK `PROTECT`, append-only."""
    assert field_names(CustomerAuditEntry) == {
        "id",
        "at",
        "action",
        "field",
        "old_value",
        "new_value",
        "reason",
        "actor",
        "subject",
    }
    fields = {field.name: field for field in CustomerAuditEntry._meta.fields}
    assert fields["subject"].remote_field.model is Customer
    assert fields["subject"].remote_field.on_delete is models.PROTECT


def test_the_audit_trail_is_registered_read_only():
    """§1: registered with `core.audit.AuditAdmin`, as suppliers does."""
    model_admin = admin.site._registry[CustomerAuditEntry]

    assert isinstance(model_admin, AuditAdmin)
    assert model_admin.has_add_permission(None) is False
    assert model_admin.has_change_permission(None) is False
    assert model_admin.has_delete_permission(None) is False


def test_a_written_audit_row_cannot_change_and_its_customer_cannot_be_deleted():
    """README §7: append-only in the model, and the subject FK protects the trail."""
    customer = make_customer()
    actor = make_actor()
    (entry,) = CustomerAuditEntry.record(actor, "created", customer)

    entry.reason = "EDITED"
    with pytest.raises(AuditEntryImmutable):
        entry.save()

    with pytest.raises(ProtectedError):
        customer.delete()


# -------------------------------------------------------------------------------- the coupling


def test_the_models_module_imports_no_other_app():
    """README §2.1 rule 1: the only cross-app reference is `AUTH_USER_MODEL`."""
    tree = ast.parse(MODELS_PATH.read_text(encoding="utf-8"))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        for name in names:
            if name.startswith("eixnpos.apps."):
                assert name.startswith("eixnpos.apps.customers"), (
                    f"{MODELS_PATH} imports {name} — a cross-app read goes through the owner's"
                    " named service, never its models"
                )


def test_the_actor_and_operator_columns_point_at_the_swappable_user_model():
    """AUTH_USER_MODEL is a reference, not an import: the columns name the users app's model."""
    assert CustomerPayment._meta.get_field("operator").related_model is User
    assert CustomerAuditEntry._meta.get_field("actor").related_model is User
