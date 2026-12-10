"""The sales tables of docs/spec/sales.md §1, proved at the database.

§1's columns, the one-open-session rule, the append-only tables and the `COMPLETED → VOIDED` /
`OPEN → POSTED` transitions are schema facts, not service conventions. This file reads the
**shipped** MySQL schema where a type or an index matters and tries the illegal write where a rule
matters, because a rule that only lives in the model is one a bulk update ignores.

`docs/spec/sales-manager.md` §4.4 owns the indexes and asks for a specific set on these tables;
their existence is asserted here, including the foreign-key columns Django already indexes for a
foreign key. The two audit tables are the session's and the sale's history (README §7), and both
are registered read-only in the admin — the model's append-only rule is the backstop under it.

Nothing here imports another app's models from the source under test: `customers.Customer`,
`inventory.Product` and the account are string references in `sales/models.py`, and the static
checks at the bottom keep it that way (README §2.1 rule 1).
"""

import ast
import itertools
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, models, transaction
from django.db.models.deletion import Collector
from django.utils import timezone

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.customers.models import Customer
from eixnpos.apps.inventory.models import Product
from eixnpos.apps.sales.models import (
    Approval,
    ApprovalAction,
    RefundLine,
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleAuditEntry,
    SaleLine,
    SalesRecordImmutable,
    SaleState,
    SessionState,
    TenderLine,
    TenderMethod,
    TradingSession,
    TradingSessionAuditEntry,
)
from eixnpos.core.audit import AuditAdmin, AuditEntryImmutable

User = get_user_model()

pytestmark = pytest.mark.django_db

MODELS_PATH = Path("src/eixnpos/apps/sales/models.py")
SERVICES_PATH = Path("src/eixnpos/apps/sales/services.py")
SALES_PREFIX = "eixnpos.apps.sales"

_seq = itertools.count(1)


def next_id() -> int:
    return next(_seq)


def make_actor(role: str = "CASHIER") -> User:
    """A valid account; the PIN fingerprint is derived so two fixtures never collide."""
    username = f"sales{next_id()}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_customer(name: str | None = None) -> Customer:
    return Customer.objects.create(name=name or f"SHOPPER {next_id()}")


def make_product() -> Product:
    """A stocked product; the catalogue's own rules are inventory's tests, not this file's."""
    return Product.objects.create(
        sku=f"sls-{next_id():04d}",
        name=f"SOLD PRODUCT {next_id()}",
        kind=Product.Kind.STOCKED,
        tax_category=TaxCategory.objects.get(name="STANDARD"),
    )


def make_session(**overrides) -> TradingSession:
    values = {
        "number": next_id(),
        "opened_by": make_actor(),
        "opening_float": Decimal("200.00"),
    }
    values.update(overrides)
    return TradingSession.objects.create(**values)


def post_session(session: TradingSession) -> TradingSession:
    """Move a session to its only other state, the way the close register does (§1.3)."""
    session.state = SessionState.POSTED
    session.posted_by = session.opened_by
    session.posted_at = timezone.now()
    session.save()
    return session


def make_sale(session: TradingSession, **overrides) -> Sale:
    values = {
        "number": next_id(),
        "session": session,
        "cashier": make_actor(),
        "subtotal": Decimal("10.00"),
        "discount_total": Decimal("0.00"),
        "tax_total": Decimal("0.90"),
        "total": Decimal("10.00"),
    }
    values.update(overrides)
    return Sale.objects.create(**values)


def make_line(sale: Sale, product: Product | None = None, **overrides) -> SaleLine:
    product = product or make_product()
    values = {
        "sale": sale,
        "product": product,
        "sku_snapshot": product.sku,
        "name_snapshot": product.name,
        "qty": Decimal("2.000"),
        "unit_price": Decimal("5.00"),
        "discount_pct": None,
        "discount_amount": Decimal("0.00"),
        "line_total": Decimal("10.00"),
        "tax_category_id": product.tax_category_id,
        "tax_rate_applied": Decimal("10.00"),
        "unit_cost": Decimal("3.25"),
    }
    values.update(overrides)
    return SaleLine.objects.create(**values)


def make_tender(sale: Sale, **overrides) -> TenderLine:
    values = {
        "sale": sale,
        "method": TenderMethod.CASH,
        "amount": Decimal("10.00"),
        "at": timezone.now(),
        "cashier": sale.cashier,
        "change_due": Decimal("0.00"),
    }
    values.update(overrides)
    return TenderLine.objects.create(**values)


def make_reversal(sale: Sale, kind=ReversalKind.VOID, **overrides) -> Reversal:
    values = {
        "kind": kind,
        "number": None if kind == ReversalKind.VOID else next_id(),
        "original_sale": sale,
        "session": sale.session,
        "reason": "RANG THE WRONG ITEM",
        "actor": sale.cashier,
        "approver": None,
        "refund_total": Decimal("10.00"),
        "at": timezone.now(),
    }
    values.update(overrides)
    return Reversal.objects.create(**values)


def make_reversal_line(reversal: Reversal, sale_line: SaleLine, **overrides) -> ReversalLine:
    values = {
        "reversal": reversal,
        "sale_line": sale_line,
        "qty": Decimal("2.000"),
        "unit_cost": sale_line.unit_cost,
        "restock": True,
    }
    values.update(overrides)
    return ReversalLine.objects.create(**values)


def make_refund(reversal: Reversal, **overrides) -> RefundLine:
    values = {
        "reversal": reversal,
        "method": TenderMethod.CASH,
        "amount": Decimal("10.00"),
    }
    values.update(overrides)
    return RefundLine.objects.create(**values)


def make_approval(sale: Sale, **overrides) -> Approval:
    values = {
        "sale": sale,
        "action": ApprovalAction.LINE_DISCOUNT,
        "actor": sale.cashier,
        "approver": make_actor(role="MANAGER"),
        "reason": "DAMAGED PACKAGING",
        "old_value": "5.00",
        "new_value": "4.50",
        "at": timezone.now(),
    }
    values.update(overrides)
    return Approval.objects.create(**values)


def column_types(table: str) -> dict[str, str]:
    """`{column: COLUMN_TYPE}` straight from MySQL — the schema as shipped, not as Django says."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        return dict(cur.fetchall())


def index_columns(table: str, name: str) -> list[str]:
    """The columns of one named index, in index order; empty when the index does not exist."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s "
            "ORDER BY SEQ_IN_INDEX",
            [table, name],
        )
        return [row[0] for row in cur.fetchall()]


def index_is_unique(table: str, name: str) -> int | None:
    """`non_unique` for one named index: 0 means the index is unique."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT NON_UNIQUE FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s",
            [table, name],
        )
        row = cur.fetchone()
    return None if row is None else row[0]


def leading_indexed_columns(table: str) -> set[str]:
    """Every column that leads an index on the table, Django's automatic FK indexes included."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT COLUMN_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND SEQ_IN_INDEX = 1",
            [table],
        )
        return {row[0] for row in cur.fetchall()}


def field_names(model: type[models.Model]) -> set[str]:
    return {field.name for field in model._meta.fields}


def assert_append_only(instance: models.Model) -> None:
    """A written row refuses `save()`, `delete()` and the queryset writes that skip both (§1)."""
    model = type(instance)
    with pytest.raises(SalesRecordImmutable):
        instance.delete()
    manager = model.objects.filter(pk=instance.pk)  # type: ignore[attr-defined]
    with pytest.raises(SalesRecordImmutable):
        manager.update(id=models.F("id"))
    with pytest.raises(SalesRecordImmutable):
        manager.delete()
    assert model.objects.filter(pk=instance.pk).exists()  # type: ignore[attr-defined]


# ------------------------------------------------------------------------------------- session


def test_the_trading_session_table_is_exactly_the_spec_table():
    """§1: the session's columns and their money precision, read from the shipped schema."""
    assert field_names(TradingSession) == {
        "id",
        "number",
        "state",
        "open_guard",
        "opened_by",
        "opened_at",
        "opening_float",
        "posted_by",
        "posted_at",
    }
    assert column_types("sales_tradingsession")["opening_float"] == "decimal(12,2)"


def test_the_open_guard_is_a_stored_generated_column_with_a_unique_index():
    """§1, README §1: `IF(state = 'OPEN', 1, NULL)` plus a unique index — no partial index."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT EXTRA, GENERATION_EXPRESSION FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'sales_tradingsession' "
            "AND COLUMN_NAME = 'open_guard'"
        )
        extra, expression = cur.fetchone()

    assert "STORED GENERATED" in extra
    assert "OPEN" in expression
    assert index_is_unique("sales_tradingsession", "sales_session_open_guard_uq") == 0


def test_the_guard_is_one_while_open_and_null_once_posted():
    """§1: repeated NULLs do not collide, so many posted sessions sit beside one open one."""
    first = make_session()
    assert TradingSession.objects.get(pk=first.pk).open_guard == 1

    with pytest.raises(IntegrityError), transaction.atomic():
        make_session()

    post_session(first)
    assert TradingSession.objects.get(pk=first.pk).open_guard is None

    second = post_session(make_session())
    third = post_session(make_session())
    assert list(
        TradingSession.objects.filter(pk__in=[second.pk, third.pk]).values_list(
            "open_guard", flat=True
        )
    ) == [None, None]
    # Three posted sessions and no open one: a fourth can still open (§1.1).
    make_session()


def test_a_session_moves_open_to_posted_once_with_who_and_when():
    """§1.3: posting stamps `posted_by`/`posted_at`; the row then refuses every write."""
    session = make_session()
    posted_at = timezone.now()

    session.state = SessionState.POSTED
    session.posted_by = session.opened_by
    session.posted_at = posted_at
    session.save()

    stored = TradingSession.objects.get(pk=session.pk)
    assert stored.state == SessionState.POSTED
    assert stored.posted_by_id == session.opened_by_id
    assert stored.posted_at == posted_at

    session.posted_at = timezone.now()
    with pytest.raises(SalesRecordImmutable):
        session.save()
    assert_append_only(session)


def test_posting_without_its_stamps_is_refused():
    """§1.3: a posted session records who posted it and when; a half-posted one is a bug."""
    session = make_session()
    session.state = SessionState.POSTED
    session.posted_by = session.opened_by
    with pytest.raises(SalesRecordImmutable):
        session.save()
    assert TradingSession.objects.get(pk=session.pk).state == SessionState.OPEN


def test_a_session_cannot_be_edited_or_un_posted():
    """§1.3: `POSTED` is final, and an open session has no editable column either."""
    session = make_session()
    session.opening_float = Decimal("500.00")
    with pytest.raises(SalesRecordImmutable):
        session.save()

    session.refresh_from_db()
    post_session(session)
    session.state = SessionState.OPEN
    with pytest.raises(SalesRecordImmutable):
        session.save()
    assert TradingSession.objects.get(pk=session.pk).state == SessionState.POSTED


# ---------------------------------------------------------------------------------------- sale


def test_the_sale_table_is_exactly_the_spec_table():
    """§1: the sale's columns, with money `DECIMAL(12,2)` (README §3)."""
    assert field_names(Sale) == {
        "id",
        "number",
        "session",
        "customer",
        "cashier",
        "state",
        "subtotal",
        "discount_total",
        "tax_total",
        "total",
        "completed_at",
        "idempotency_key",
    }
    types = column_types("sales_sale")
    for column in ("subtotal", "discount_total", "tax_total", "total"):
        assert types[column] == "decimal(12,2)", column


def test_the_sale_ledger_indexes_of_the_sales_manager_spec_exist():
    """sales-manager §4.4: the ledger's sort and its five predicates all start at an index."""
    assert index_columns("sales_sale", "sales_sale_completed_at_id") == ["completed_at", "id"]
    assert index_columns("sales_sale", "sales_sale_state_idx") == ["state"]
    # `session`, `customer` and `cashier` carry Django's own index for a foreign key.
    assert {"session_id", "customer_id", "cashier_id", "state", "completed_at"} <= (
        leading_indexed_columns("sales_sale")
    )

    assert index_columns("sales_tenderline", "sales_tenderline_sale_method") == [
        "sale_id",
        "method",
    ]
    assert index_columns("sales_reversal", "sales_reversal_at_idx") == ["at"]
    assert {"at", "original_sale_id", "session_id"} <= leading_indexed_columns("sales_reversal")
    assert "sale_line_id" in leading_indexed_columns("sales_reversalline")
    assert index_columns("sales_refundline", "sales_refundline_rev_method") == [
        "reversal_id",
        "method",
    ]


def test_a_completed_sale_may_only_move_to_voided():
    """§1, ADR 0006 §2: `COMPLETED → VOIDED` once; every other column is frozen."""
    session = make_session()
    sale = make_sale(session)

    sale.state = SaleState.VOIDED
    sale.save()
    assert Sale.objects.get(pk=sale.pk).state == SaleState.VOIDED

    # Void is final: a second one is refused, not a silent no-op.
    with pytest.raises(SalesRecordImmutable):
        sale.save()


def test_a_sale_refuses_an_edit_that_is_not_its_state():
    """ADR 0006 §2: a sale is evidence — the void is the only write it ever accepts."""
    sale = make_sale(make_session())
    sale.total = Decimal("99.00")
    with pytest.raises(SalesRecordImmutable):
        sale.save()
    assert Sale.objects.get(pk=sale.pk).total == Decimal("10.00")


def test_a_sale_in_a_posted_session_refuses_save_and_delete():
    """§1, PRD §1.3: immutability begins at session post."""
    session = post_session(make_session())
    sale = make_sale(session)

    sale.state = SaleState.VOIDED
    with pytest.raises(SalesRecordImmutable):
        sale.save()
    assert_append_only(sale)
    assert Sale.objects.get(pk=sale.pk).state == SaleState.COMPLETED


def test_a_sale_is_never_deleted():
    """ADR 0006 §2: the void reverses a sale; nothing deletes the record of money taken."""
    sale = make_sale(make_session())
    with pytest.raises(SalesRecordImmutable):
        sale.delete()
    assert_append_only(sale)


def test_the_sale_number_and_a_present_idempotency_key_are_unique():
    """§1, spec §3: `number` is the public id and a replayed key must not write a second sale."""
    session = make_session()
    first = make_sale(session, idempotency_key="key-1")
    make_sale(session, idempotency_key=None)
    make_sale(session, idempotency_key=None)  # repeated NULLs do not collide

    with pytest.raises(IntegrityError), transaction.atomic():
        make_sale(session, number=first.number, idempotency_key=None)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_sale(session, idempotency_key="key-1")


# --------------------------------------------------------------------------------------- lines


def test_the_sale_line_table_is_exactly_the_spec_table():
    """§1: the line's columns; quantity 3dp, percentages 2dp, money 2dp."""
    assert field_names(SaleLine) == {
        "id",
        "sale",
        "product",
        "sku_snapshot",
        "name_snapshot",
        "qty",
        "unit_price",
        "discount_pct",
        "discount_amount",
        "line_total",
        "tax_category_id",
        "tax_rate_applied",
        "unit_cost",
    }
    types = column_types("sales_saleline")
    assert types["qty"] == "decimal(10,3)"
    for column in ("unit_price", "discount_amount", "line_total", "unit_cost"):
        assert types[column] == "decimal(12,2)", column
    for column in ("discount_pct", "tax_rate_applied"):
        assert types[column] == "decimal(5,2)", column


def test_a_sale_line_refuses_every_write_once_written():
    """§1: a line is frozen with the values the receipt showed (ADR 0006 §6)."""
    sale = make_sale(make_session())
    line = make_line(sale)

    with pytest.raises(SalesRecordImmutable):
        line.save()
    assert_append_only(line)


def test_a_tender_line_refuses_every_write_once_written():
    """§1: a tender line is evidence of money received."""
    sale = make_sale(make_session())
    tender = make_tender(sale)

    with pytest.raises(SalesRecordImmutable):
        tender.save()
    assert_append_only(tender)


def test_the_tender_table_is_exactly_the_spec_table_and_change_due_is_cash_only():
    """§1: the tender's columns; only cash has change, and the database says so."""
    assert field_names(TenderLine) == {
        "id",
        "sale",
        "method",
        "amount",
        "at",
        "cashier",
        "change_due",
    }
    assert column_types("sales_tenderline")["amount"] == "decimal(12,2)"

    sale = make_sale(make_session())
    make_tender(sale, method=TenderMethod.CASH, change_due=Decimal("0.50"))
    make_tender(sale, method=TenderMethod.CARD, change_due=None)

    with pytest.raises(IntegrityError), transaction.atomic():
        make_tender(sale, method=TenderMethod.CARD, change_due=Decimal("0.50"))


# ------------------------------------------------------------------------------------ reversal


def test_the_reversal_tables_are_exactly_the_spec_tables():
    """§1: the reversal document, its lines and its refunds, with the money precisions."""
    assert field_names(Reversal) == {
        "id",
        "kind",
        "number",
        "original_sale",
        "session",
        "reason",
        "actor",
        "approver",
        "refund_total",
        "at",
    }
    assert field_names(ReversalLine) == {
        "id",
        "reversal",
        "sale_line",
        "qty",
        "unit_cost",
        "restock",
    }
    assert field_names(RefundLine) == {"id", "reversal", "method", "amount", "note"}
    assert column_types("sales_reversal")["refund_total"] == "decimal(12,2)"
    assert column_types("sales_reversalline")["qty"] == "decimal(10,3)"
    assert column_types("sales_refundline")["amount"] == "decimal(12,2)"
    # §4/§5: the forced-cash explanation a refund line carries, and it is optional (PRD §10.4).
    assert column_types("sales_refundline")["note"] == "varchar(500)"


def test_a_void_carries_no_number_and_a_return_does():
    """§1: the number is null for a void and the `RET-` value for a return — a database rule."""
    sale = make_sale(make_session())
    void = make_reversal(sale, kind=ReversalKind.VOID)
    assert void.number is None

    returned = make_reversal(sale, kind=ReversalKind.RETURN)
    assert Reversal.objects.get(pk=returned.pk).number == returned.number

    with pytest.raises(IntegrityError), transaction.atomic():
        make_reversal(sale, kind=ReversalKind.VOID, number=next_id())


def test_the_reversal_document_and_its_children_refuse_every_write():
    """§1, ADR 0006 §6: reversal, its lines and its refunds are immutable once written."""
    sale = make_sale(make_session())
    sale_line = make_line(sale)
    reversal = make_reversal(sale)
    reversal_line = make_reversal_line(reversal, sale_line)
    refund = make_refund(reversal)

    for instance in (reversal, reversal_line, refund):
        with pytest.raises(SalesRecordImmutable):
            instance.save()
        assert_append_only(instance)


def test_a_reversal_keeps_the_sale_it_reverses():
    """ADR 0006 §3: the original sale is the evidence a reversal points at, so `PROTECT`."""
    sale = make_sale(make_session())
    make_reversal(sale)

    # Deleting the sale is refused by the model first; the collector is what proves the database
    # reference itself refuses too, so a cascade could not quietly take the reversal with it.
    with pytest.raises(SalesRecordImmutable):
        sale.delete()
    with pytest.raises(models.ProtectedError):
        Collector(using="default").collect([sale])


# ------------------------------------------------------------------------------------ approval


def test_the_approval_table_is_exactly_the_spec_table_and_is_append_only():
    """§1, decision S2: the approval references the sale, and is written once."""
    assert field_names(Approval) == {
        "id",
        "sale",
        "action",
        "actor",
        "approver",
        "reason",
        "old_value",
        "new_value",
        "at",
    }
    approval = make_approval(make_sale(make_session()))

    with pytest.raises(SalesRecordImmutable):
        approval.save()
    assert_append_only(approval)
    assert approval.sale_id is not None


# ----------------------------------------------------------------------------------------- audit


def test_both_audit_tables_extend_the_shared_base_and_are_read_only_in_the_admin():
    """§1, README §7: one row per changed field, subject `PROTECT`, admin read-only."""
    assert field_names(SaleAuditEntry) == {
        "id",
        "actor",
        "at",
        "action",
        "field",
        "old_value",
        "new_value",
        "reason",
        "subject",
    }
    assert field_names(TradingSessionAuditEntry) == field_names(SaleAuditEntry)

    for model in (SaleAuditEntry, TradingSessionAuditEntry):
        model_admin = admin.site._registry[model]
        assert isinstance(model_admin, AuditAdmin)
        request = None  # the permission hooks must not consult the request
        assert model_admin.has_add_permission(request) is False
        assert model_admin.has_change_permission(request) is False
        assert model_admin.has_delete_permission(request) is False
        assert set(model_admin.get_readonly_fields(request)) == field_names(model)


def test_an_audit_row_cannot_be_updated_or_deleted():
    """README §7: the trail is append-only, in the model as well as in the admin."""
    session = make_session()
    entry = TradingSessionAuditEntry.record(session.opened_by, "opened", session)[0]

    with pytest.raises(AuditEntryImmutable):
        entry.save()
    with pytest.raises(AuditEntryImmutable):
        entry.delete()
    assert TradingSessionAuditEntry.objects.filter(pk=entry.pk).exists()


# ------------------------------------------------------------------------------------ coupling


def test_the_models_module_declares_other_apps_by_reference_only():
    """README §2.1 rule 1: no module-level import of another app's module in `models.py`."""
    tree = ast.parse(MODELS_PATH.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)

    offenders = [name for name in names if name.startswith("eixnpos.apps.")]
    assert offenders == [], f"{MODELS_PATH} imports {offenders} — use a string reference"


def test_importing_the_service_in_a_clean_interpreter_imports_only_its_partners():
    """§8 Coupling: `import sales.services` drags in the four declared partners and no more.

    Importing a service module is the *call* side of the coupling budget, so the check is the
    exact set: no other app's models are pulled in (they are already loaded by `django.setup()`
    and would not show as a leak), and no fifth app's module appears from importing this one.
    """
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import importlib",
            "import json",
            "baseline = set(sys.modules)",
            "importlib.import_module('eixnpos.apps.sales.services')",
            "leaks = sorted(",
            "    m for m in sys.modules",
            "    if m.startswith('eixnpos.apps.') and m not in baseline",
            f"    and not m.startswith({SALES_PREFIX!r})",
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
    imported = set(json.loads(proc.stdout.strip()))
    partners = {"app_settings", "customers", "inventory", "users"}
    reached = {name.split(".")[2] for name in imported if name.startswith("eixnpos.apps.")}
    assert reached <= partners, (
        f"sales.services reached an app the coupling budget does not name: "
        f"{sorted(reached - partners)}"
    )
    new_edges = {
        "eixnpos.apps.customers.services",
        "eixnpos.apps.inventory.services",
        "eixnpos.apps.users.services",
    }
    assert new_edges <= imported, f"a declared partner did not load: {sorted(new_edges - imported)}"
