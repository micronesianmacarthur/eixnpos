"""The Customers master-data services of docs/spec/customers.md §2 and §6.

Every test drives `customers.services` — the same door the routes, a script and a test use — and
asserts on the row and the audit trail, not on the return value alone. The §6 rows this file owns
are Archive with balance, Single owner, Initial balance, Authority and Coupling; the balance
kernel rows (Balance floor/ceiling, Payment, Credit release) live in
`tests/test_customers_credit.py`, and the two rows that need a second connection live in
`tests/test_customers_concurrency.py`.

The one place this file deliberately reaches past a service is `StoreSettings`' default credit
limit, because "re-enabling prefills the *current* global default" (PRD §2.5) is a rule about a
change made in another app; the read the service itself uses is `app_settings.services.get()`.
"""

import ast
import subprocess
import sys
from decimal import Decimal
from itertools import count
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from rest_framework.exceptions import PermissionDenied, ValidationError

from eixnpos.apps.app_settings.models import StoreSettings
from eixnpos.apps.customers import services
from eixnpos.apps.customers.models import Customer, CustomerAuditEntry
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)

SERVICE_PATH = Path("src/eixnpos/apps/customers/services.py")
CUSTOMERS_PREFIX = "eixnpos.apps.customers"


def make_actor(role: str = "MANAGER") -> User:
    """A valid account; the PIN fingerprint is derived so two fixtures never collide."""
    username = f"cust{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_customer(name: str | None = None, **overrides) -> Customer:
    values = {"name": name or f"CUSTOMER {next(_seq)}"}
    values.update(overrides)
    return Customer.objects.create(**values)


def set_global_credit_limit(value: str) -> None:
    """Change the App Settings default the way the settings screen would (PRD §2.2)."""
    StoreSettings.objects.update(default_credit_limit=Decimal(value))


def error_code(exc: BusinessRule) -> str:
    return exc.code


# --------------------------------------------------------------------------------------- create


def test_create_trims_and_uppercases_the_name_and_stores_blanks_as_null():
    """PRD §1.1, acceptance #1: trimmed name, blank optionals persist empty, no customer code."""
    actor = make_actor()

    dto = services.create(
        actor,
        {"name": "  Ada Lovelace ", "email": "", "phone": "   ", "address": ""},
    )

    assert dto.name == "ADA LOVELACE"
    customer = Customer.objects.get(pk=dto.id)
    assert customer.name == "ADA LOVELACE"
    assert customer.email is None
    assert customer.phone is None
    assert customer.address is None
    assert customer.credit_enabled is False
    assert customer.credit_limit == Decimal("0.00")
    assert customer.credit_balance == Decimal("0.00")
    assert customer.is_active is True
    assert customer.version == 1


def test_create_requires_a_name_and_a_valid_email():
    """PRD §1.1, §10: name required; email validated when present."""
    actor = make_actor()

    with pytest.raises(ValidationError) as missing:
        services.create(actor, {"name": "   "})
    assert "name" in missing.value.detail

    with pytest.raises(ValidationError) as malformed:
        services.create(actor, {"name": "ADA", "email": "not-an-email"})
    assert "email" in malformed.value.detail


def test_create_enables_credit_with_the_global_default_limit():
    """PRD §2.2: new customers inherit the global default when no limit is given."""
    actor = make_actor()
    set_global_credit_limit("100.00")

    dto = services.create(actor, {"name": "ADA", "credit_enabled": True})

    assert dto.credit_enabled is True
    assert dto.credit_limit == Decimal("100.00")
    assert dto.credit_balance == Decimal("0.00")
    assert dto.initial_balance_set_at is None


def test_create_enabling_credit_requires_a_limit_above_zero():
    """PRD §2.2, §2.5: enabling requires limit > 0; the default is only a prefill."""
    actor = make_actor()

    for limit in ("0", "-5.00"):
        with pytest.raises(ValidationError) as excinfo:
            services.create(actor, {"name": "ADA", "credit_enabled": True, "credit_limit": limit})
        assert "credit_limit" in excinfo.value.detail

    with pytest.raises(ValidationError) as refused:
        services.create(actor, {"name": "ADA", "credit_limit": "10.00"})
    assert "credit_limit" in refused.value.detail, (
        "a limit without the flag is refused, not ignored"
    )


def test_create_accepts_an_initial_balance_only_inside_the_limit_and_stamps_it():
    """§6 Initial balance — accepted only at creation; a later PATCH cannot set it.

    PRD §2.3, acceptance #3: `0 <= initial_balance <= limit`, at creation only."""
    actor = make_actor()

    dto = services.create(
        actor,
        {
            "name": "ADA",
            "credit_enabled": True,
            "credit_limit": "250.00",
            "initial_balance": "40.00",
        },
    )

    assert dto.credit_balance == Decimal("40.00")
    assert dto.initial_balance_set_at is not None
    assert Customer.objects.get(pk=dto.id).credit_balance == Decimal("40.00")

    with pytest.raises(ValidationError) as too_high:
        services.create(
            actor,
            {
                "name": "GRACE",
                "credit_enabled": True,
                "credit_limit": "10.00",
                "initial_balance": "10.01",
            },
        )
    assert "initial_balance" in too_high.value.detail

    with pytest.raises(ValidationError) as negative:
        services.create(
            actor,
            {
                "name": "GRACE",
                "credit_enabled": True,
                "credit_limit": "10.00",
                "initial_balance": "-1.00",
            },
        )
    assert "initial_balance" in negative.value.detail

    with pytest.raises(ValidationError) as no_profile:
        services.create(actor, {"name": "GRACE", "initial_balance": "1.00"})
    assert "initial_balance" in no_profile.value.detail


def test_create_warns_about_a_duplicate_normalised_name_without_refusing_it():
    """PRD §1.3, acceptance #2: a non-blocking warning, never a hard constraint."""
    actor = make_actor()
    first = make_customer("ADA LOVELACE")

    dto = services.create(actor, {"name": "  ada lovelace  "})

    assert dto.id != first.pk
    assert Customer.objects.filter(name__iexact="ada lovelace").count() == 2
    assert dto.duplicate_warning == "A customer named 'ADA LOVELACE' already exists."


def test_a_duplicate_among_archived_customers_is_not_a_warning():
    """PRD §1.3: the check is among **active** customers only."""
    actor = make_actor()
    archived = make_customer("ADA LOVELACE")
    services.archive(actor, archived.pk, "gone")

    dto = services.create(actor, {"name": "ADA LOVELACE"})

    assert dto.duplicate_warning is None


def test_create_writes_one_audit_row_per_written_field():
    """README §7, PRD §9: one entry per changed field, `created` as the action."""
    actor = make_actor()

    dto = services.create(
        actor,
        {
            "name": "Ada",
            "email": "ada@example.com",
            "phone": "555-0100",
            "address": "1 Analytical Way",
            "credit_enabled": True,
            "credit_limit": "250.00",
            "initial_balance": "40.00",
        },
    )

    entries = CustomerAuditEntry.objects.filter(subject_id=dto.id)
    assert {entry.field for entry in entries} == {
        "name",
        "email",
        "phone",
        "address",
        "credit_enabled",
        "credit_limit",
        "credit_balance",
    }
    assert {entry.action for entry in entries} == {"created"}
    assert all(entry.old_value is None for entry in entries)
    balance_row = entries.get(field="credit_balance")
    assert balance_row.new_value == "40.00"


def test_create_is_idempotent_under_one_key():
    """PRD §11, spec/README §6: a replay returns the first record; a reused key is a 409."""
    actor = make_actor()
    data = {"name": "ADA", "email": "ada@example.com"}

    first = services.create(actor, data, idempotency_key="create-1")
    second = services.create(actor, data, idempotency_key="create-1")

    assert second.id == first.id
    assert Customer.objects.count() == 1

    with pytest.raises(BusinessRule) as reused:
        services.create(actor, {**data, "name": "GRACE"}, idempotency_key="create-1")
    assert reused.value.code == "idempotency_key_reused"
    assert reused.value.status_code == 409


def test_a_cashier_cannot_create_a_customer():
    """§6 Authority, PRD §"Users": create/edit/archive are manager/admin only."""
    actor = make_actor("CASHIER")

    with pytest.raises(PermissionDenied):
        services.create(actor, {"name": "ADA"})


# --------------------------------------------------------------------------------------- update


def test_update_rejects_a_stale_version_without_writing():
    """PRD §11, acceptance #19: a stale form answers 409, never a silent overwrite."""
    actor = make_actor()
    created = services.create(actor, {"name": "ADA"})

    services.update(actor, created.id, {"phone": "555-0100"}, None, created.version)

    with pytest.raises(BusinessRule) as stale:
        services.update(actor, created.id, {"name": "GRACE"}, None, created.version)
    assert stale.value.code == "version_conflict"
    assert stale.value.status_code == 409

    customer = Customer.objects.get(pk=created.id)
    assert customer.name == "ADA"
    assert customer.version == 2


def test_update_requires_a_reason_for_credit_profile_changes_and_not_for_a_rename():
    """PRD §9: a reason is required for credit/limit changes, optional for identity edits."""
    actor = make_actor()
    created = services.create(actor, {"name": "ADA"})

    with pytest.raises(ValidationError) as missing:
        services.update(actor, created.id, {"credit_enabled": True}, None, created.version)
    assert "reason" in missing.value.detail

    renamed = services.update(actor, created.id, {"name": "GRACE"}, None, created.version)
    assert renamed.name == "GRACE"

    enabled = services.update(
        actor,
        created.id,
        {"credit_enabled": True},
        "Open a credit account",
        renamed.version,
    )
    assert enabled.credit_enabled is True
    assert enabled.credit_limit == Decimal("100.00")


def test_update_refuses_a_limit_below_the_current_balance():
    """PRD §2.4, §2.5, acceptance #4: the PRD's exact sentence, and nothing written."""
    actor = make_actor()
    created = services.create(
        actor,
        {
            "name": "ADA",
            "credit_enabled": True,
            "credit_limit": "100.00",
            "initial_balance": "40.00",
        },
    )

    with pytest.raises(BusinessRule) as refused:
        services.update(
            actor, created.id, {"credit_limit": "30.00"}, "Tighten the limit", created.version
        )

    assert refused.value.code == "credit_limit_below_balance"
    assert refused.value.message == "Credit limit cannot be lower than the current balance (40.00)."
    customer = Customer.objects.get(pk=created.id)
    assert customer.credit_limit == Decimal("100.00")
    assert customer.version == created.version


def test_update_refuses_a_zero_limit_while_enabled_and_disabling_with_a_balance():
    """PRD §2.5, acceptance #5: the exact disable sentence, and the zero-limit rule."""
    actor = make_actor()
    created = services.create(
        actor,
        {
            "name": "ADA",
            "credit_enabled": True,
            "credit_limit": "100.00",
            "initial_balance": "40.00",
        },
    )

    with pytest.raises(ValidationError) as zero:
        services.update(actor, created.id, {"credit_limit": "0"}, "Zero it", created.version)
    assert "credit_limit" in zero.value.detail

    with pytest.raises(BusinessRule) as disable:
        services.update(
            actor, created.id, {"credit_enabled": False}, "Close the profile", created.version
        )
    assert disable.value.code == "credit_disable_balance_outstanding"
    assert disable.value.message == (
        "Cannot disable credit profile while the balance is outstanding."
    )
    assert Customer.objects.get(pk=created.id).credit_enabled is True


def test_disabling_at_zero_clears_the_limit_and_re_enabling_prefills_the_current_default():
    """PRD row the §6 table does not name — disabling credit at a zero balance clears the
    stored limit, and re-enabling prefills the current global default (PRD §2.5, acceptance #5)."""
    actor = make_actor()
    created = services.create(
        actor, {"name": "ADA", "credit_enabled": True, "credit_limit": "250.00"}
    )

    disabled = services.update(
        actor, created.id, {"credit_enabled": False}, "No credit for now", created.version
    )

    assert disabled.credit_enabled is False
    assert disabled.credit_limit == Decimal("0.00")
    customer = Customer.objects.get(pk=created.id)
    assert customer.credit_limit == Decimal("0.00")

    set_global_credit_limit("333.00")
    enabled = services.update(
        actor, created.id, {"credit_enabled": True}, "Credit again", disabled.version
    )

    assert enabled.credit_enabled is True
    assert enabled.credit_limit == Decimal("333.00"), (
        "the *current* global default, not the old one"
    )


def test_update_never_writes_the_balance_the_stamp_or_the_owner_flag():
    """PRD §2.3, §3.2: those are not editable fields, and they are refused, not dropped."""
    actor = make_actor()
    created = services.create(
        actor,
        {
            "name": "ADA",
            "credit_enabled": True,
            "credit_limit": "100.00",
            "initial_balance": "10.00",
        },
    )

    for field, value in (
        ("credit_balance", "0"),
        ("initial_balance_set_at", None),
        ("is_owner", True),
        ("is_active", False),
    ):
        with pytest.raises(ValidationError) as refused:
            services.update(actor, created.id, {field: value}, "nope", created.version)
        assert field in refused.value.detail, f"{field} must be refused explicitly"

    customer = Customer.objects.get(pk=created.id)
    assert customer.credit_balance == Decimal("10.00")
    assert customer.is_owner is False
    assert customer.is_active is True


def test_update_audits_each_changed_field_and_only_those():
    """PRD §9: one row per changed field, with the reason on every row."""
    actor = make_actor()
    created = services.create(actor, {"name": "ADA", "email": "ada@example.com"})

    services.update(
        actor,
        created.id,
        {"name": "Grace", "phone": "555-0100"},
        "Corrected the record",
        created.version,
    )

    entries = CustomerAuditEntry.objects.filter(subject_id=created.id, action="updated")
    assert {entry.field for entry in entries} == {"name", "phone"}
    by_field = {entry.field: entry for entry in entries}
    assert by_field["name"].old_value == "ADA"
    assert by_field["name"].new_value == "GRACE"
    assert by_field["phone"].old_value is None
    assert by_field["phone"].new_value == "555-0100"
    assert {entry.reason for entry in entries} == {"Corrected the record"}
    assert not CustomerAuditEntry.objects.filter(
        subject_id=created.id, action="updated", field="email"
    ).exists()


def test_a_cashier_cannot_edit_a_customer():
    """§6 Authority: cashiers read, they do not edit."""
    created = make_customer()
    cashier = make_actor("CASHIER")

    with pytest.raises(PermissionDenied):
        services.update(cashier, created.pk, {"phone": "555-0100"}, None, created.version)


def test_a_cashier_can_read_a_customer_but_cannot_archive_one():
    """§6 Authority: the read is open to both roles; archive is manager/admin only."""
    created = make_customer("ADA")
    cashier = make_actor("CASHIER")

    dto = services.get(created.pk)
    assert dto.id == created.pk
    assert dto.name == "ADA"

    with pytest.raises(PermissionDenied):
        services.archive(cashier, created.pk, "Nope")
    assert Customer.objects.get(pk=created.pk).is_active is True


# ------------------------------------------------------------------------------ archive/restore


def test_archive_refuses_with_the_prds_exact_message_while_a_balance_is_outstanding():
    """§6 Archive with balance, PRD §1.4 acceptance #7: the exact sentence, nothing archived."""
    actor = make_actor()
    created = services.create(
        actor,
        {
            "name": "ADA",
            "credit_enabled": True,
            "credit_limit": "100.00",
            "initial_balance": "30.00",
        },
    )

    with pytest.raises(BusinessRule) as refused:
        services.archive(actor, created.id, "No longer a customer")

    assert refused.value.code == "archive_balance_outstanding"
    assert refused.value.message == (
        "Cannot archive a customer with an outstanding balance (30.00)."
    )
    assert Customer.objects.get(pk=created.id).is_active is True


def test_archive_refuses_the_flagged_owner_and_allows_zero_balance_customers():
    """PRD §3.4, §1.4: the owner cannot be archived while flagged; a zero balance can."""
    actor = make_actor()
    owner = make_customer("OWNER")
    services.set_owner(actor, owner.pk, "The owner account")

    with pytest.raises(BusinessRule) as refused:
        services.archive(actor, owner.pk, "Retire it")
    assert refused.value.code == "owner_archive_blocked"
    assert Customer.objects.get(pk=owner.pk).is_active is True

    plain = make_customer("PLAIN")
    archived = services.archive(actor, plain.pk, "Left the shop")

    assert archived.is_active is False
    row = CustomerAuditEntry.objects.get(subject_id=plain.pk, action="archived")
    assert row.reason == "Left the shop"


def test_archive_and_restore_require_a_reason_and_refuse_the_wrong_state():
    """PRD §1.4: archive/restore are confirmed, audited and reject a no-op."""
    actor = make_actor()
    created = make_customer()

    with pytest.raises(ValidationError):
        services.archive(actor, created.pk, "  ")

    services.archive(actor, created.pk, "Gone")
    with pytest.raises(BusinessRule) as already:
        services.archive(actor, created.pk, "Gone again")
    assert already.value.code == "customer_already_archived"

    restored = services.restore(actor, created.pk, "Came back")
    assert restored.is_active is True
    assert CustomerAuditEntry.objects.filter(subject_id=created.pk, action="restored").exists()

    with pytest.raises(BusinessRule) as active:
        services.restore(actor, created.pk, "Still here")
    assert active.value.code == "customer_not_archived"


def test_an_archived_customer_is_read_only():
    """PRD §1.4, acceptance #8: no edits, no second archive, restore is the only exit."""
    actor = make_actor()
    created = make_customer()
    services.archive(actor, created.pk, "Gone")

    with pytest.raises(BusinessRule) as read_only:
        services.update(actor, created.pk, {"phone": "555-0100"}, None, created.version)
    assert read_only.value.code == "customer_archived"


def test_restore_never_creates_a_second_owner():
    """PRD §1.4: the flag is cleared before archiving, and restore cannot reintroduce it."""
    actor = make_actor()
    stale = Customer.objects.create(name="STALE OWNER", is_owner=True, is_active=False)
    active_owner = make_customer("ACTIVE OWNER")
    services.set_owner(actor, active_owner.pk, "The current owner")

    restored = services.restore(actor, stale.pk, "Bring it back")

    assert restored.is_active is True
    assert restored.is_owner is False
    assert Customer.objects.filter(is_owner=True, is_active=True).count() == 1


# ----------------------------------------------------------------------------------- owner flag


def test_set_owner_refuses_a_second_owner_and_names_the_current_one():
    """§6 Single owner, PRD §3.2, acceptance #6: refused by name, no auto-reassignment."""
    actor = make_actor()
    first = make_customer("ALPHA")
    second = make_customer("BETA")
    services.set_owner(actor, first.pk, "The owner account")

    with pytest.raises(BusinessRule) as refused:
        services.set_owner(actor, second.pk, "Try to take over")

    assert refused.value.code == "owner_exists"
    assert refused.value.message == ("ALPHA is already the owner account; clear that flag first.")
    assert Customer.objects.get(pk=first.pk).is_owner is True
    assert Customer.objects.get(pk=second.pk).is_owner is False
    assert Customer.objects.filter(is_owner=True, is_active=True).count() == 1


def test_set_owner_enables_the_credit_profile_in_the_same_transaction():
    """§6 Single owner — the flag enables the credit profile in one transaction; PRD §3.2."""
    actor = make_actor()
    plain = make_customer("PLAIN")

    owned = services.set_owner(actor, plain.pk, "The owner account")

    assert owned.is_owner is True
    assert owned.credit_enabled is True
    assert owned.credit_limit == Decimal("100.00")
    assert owned.credit_balance == Decimal("0.00")
    entries = CustomerAuditEntry.objects.filter(subject_id=plain.pk, action="owner_set")
    assert {entry.field for entry in entries} == {
        "is_owner",
        "credit_enabled",
        "credit_limit",
    }


def test_set_owner_keeps_an_existing_credit_profile_untouched():
    """PRD §3.2: if the profile was already on, its limit and balance stay."""
    actor = make_actor()
    existing = services.create(
        actor,
        {
            "name": "ADA",
            "credit_enabled": True,
            "credit_limit": "250.00",
            "initial_balance": "20.00",
        },
    )

    owned = services.set_owner(actor, existing.id, "The owner account")

    assert owned.credit_limit == Decimal("250.00")
    assert owned.credit_balance == Decimal("20.00")


def test_clear_owner_refuses_while_the_owner_balance_is_outstanding():
    """PRD §3.3, acceptance #6: the charge balance blocks the flag from moving."""
    actor = make_actor()
    created = services.create(
        actor,
        {
            "name": "ALPHA",
            "credit_enabled": True,
            "credit_limit": "100.00",
            "initial_balance": "50.00",
        },
    )
    services.set_owner(actor, created.id, "The owner account")

    with pytest.raises(BusinessRule) as refused:
        services.clear_owner(actor, created.id, "Move the flag")

    assert refused.value.code == "owner_balance_outstanding"
    assert "50.00" in refused.value.message
    assert Customer.objects.get(pk=created.id).is_owner is True


def test_clear_owner_refuses_while_a_contribution_remainder_is_unapplied():
    """PRD row the §6 table does not name — clearing the owner flag is refused while an
    unapplied contribution remainder exists (PRD §3.3)."""
    from eixnpos.apps.inventory.models import OwnerContribution, ReceivingRecord
    from eixnpos.apps.suppliers.models import Supplier

    actor = make_actor()
    owner = make_customer("ALPHA")
    services.set_owner(actor, owner.pk, "The owner account")
    record = ReceivingRecord.objects.create(
        supplier=Supplier.objects.create(name="SUPPLIER ONE"), operator=actor
    )
    OwnerContribution.objects.create(
        record=record, amount=Decimal("12.00"), remaining=Decimal("12.00")
    )

    with pytest.raises(BusinessRule) as refused:
        services.clear_owner(actor, owner.pk, "Move the flag")

    assert refused.value.code == "owner_contributions_unapplied"
    assert "12.00" in refused.value.message
    assert Customer.objects.get(pk=owner.pk).is_owner is True


def test_clear_owner_succeeds_once_everything_is_settled_and_is_audited():
    """PRD §3.3: zero balance and no remainder releases the flag, with an audit row."""
    actor = make_actor()
    owner = make_customer("ALPHA")
    services.set_owner(actor, owner.pk, "The owner account")

    cleared = services.clear_owner(actor, owner.pk, "Handing over")

    assert cleared.is_owner is False
    assert Customer.objects.filter(is_owner=True).count() == 0
    row = CustomerAuditEntry.objects.get(subject_id=owner.pk, action="owner_cleared")
    assert row.reason == "Handing over"
    assert row.field == "is_owner"


def test_a_cashier_cannot_set_or_clear_the_owner_flag():
    """§6 Authority: the owner flag is manager/admin only."""
    actor = make_actor()
    cashier = make_actor("CASHIER")
    created = make_customer()
    services.set_owner(actor, created.pk, "The owner account")

    with pytest.raises(PermissionDenied):
        services.set_owner(cashier, make_customer().pk, "Nope")
    with pytest.raises(PermissionDenied):
        services.clear_owner(cashier, created.pk, "Nope")


# -------------------------------------------------------------------------------------- coupling


def test_the_service_module_imports_no_other_apps_models():
    """§6 Coupling, README §2.1 rule 1: no cross-app model import, statically."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))

    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            if name.startswith("eixnpos.apps.") and not name.startswith(CUSTOMERS_PREFIX):
                assert name.endswith(".services"), (
                    f"{SERVICE_PATH} imports {name} — cross-app reads go through a named service"
                )


def test_cross_app_service_reads_are_function_local():
    """README §2.1 rule 6: importing this module loads no other app's module."""
    tree = ast.parse(SERVICE_PATH.read_text(encoding="utf-8"))
    module_level = {id(node) for node in tree.body}

    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            if name.startswith("eixnpos.apps.") and not name.startswith(CUSTOMERS_PREFIX):
                assert id(node) not in module_level, (
                    f"{SERVICE_PATH} imports {name} at module level — it must be function-local"
                )


def test_importing_the_service_in_a_clean_interpreter_imports_no_other_app():
    """§6 Coupling, runtime direction: `import customers.services` drags in no app module."""
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import importlib",
            "import json",
            "baseline = set(sys.modules)",
            "importlib.import_module('eixnpos.apps.customers.services')",
            "leaks = sorted(",
            "    m for m in sys.modules",
            "    if m.startswith('eixnpos.apps.') and m not in baseline",
            f"    and not m.startswith({CUSTOMERS_PREFIX!r})",
            ")",
            "print(json.dumps(leaks))",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path.home()),
            "PYTHONPATH": "src",
            "DJANGO_SETTINGS_MODULE": "eixnpos.settings.dev",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "[]", f"customers.services imported other apps: {proc.stdout}"
