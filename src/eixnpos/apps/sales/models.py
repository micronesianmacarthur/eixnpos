"""The sales tables: the session, the sale, the one reversal document, approvals (§1).

`docs/spec/sales.md` §1 fixes these columns and `docs/spec/sales-manager.md` §4.4 fixes the
indexes, because the read-only ledger that second spec describes is built on this app's tables.
The conventions they inherit are docs/spec/README.md §3 (money `DECIMAL(12,2)`, quantity
`DECIMAL(10,3)`, percentage `DECIMAL(5,2)`), §4 (timestamps UTC) and §7 (the audit tables).

Three shapes of mutability, enforced here rather than left to a service to remember:

- `TradingSession` moves `OPEN → POSTED` once, through the close register
  ([`close.md`](close.md) §4); after that it refuses every write. One open session per store
  is `open_guard`, a stored generated column carrying `1` only while the row is `OPEN`, with a
  unique index over it — MySQL has no partial unique index (README §1). Repeated `NULL`s do not
  collide, so any number of posted sessions coexist with at most one open one.
- `Sale` moves `COMPLETED → VOIDED` once, through the void service, and only while its session
  is `OPEN`; a sale is never deleted, because it is evidence of money taken (ADR 0006 §2).
- `SaleLine`, `TenderLine`, `Reversal`, `ReversalLine`, `RefundLine` and `Approval` are written
  once by a service and never edited or deleted (ADR 0006 §6, PRD "Immutability begins at session
  post"). Each refuses `save()` on an existing row, `delete()`, and the queryset writes
  (`update`, `bulk_update`, `delete`) that would skip both.

Nothing here imports another app's models: `customers.Customer`, `inventory.Product` and the
signed-in account are string references, and a reference is data, not behaviour (README §2.1
rule 1). `tax_category_id` on a sale line is a plain integer for the same reason the line keeps
`sku_snapshot` and `name_snapshot` — it records what the sale was taxed at, not a pointer to a
category that may be archived later (app-settings.md §2 owns the rate `tax_rate_for` returns).

`NumberSequence` is not a sales model: the counter is `eixnpos.core.sequences` (§2), so
`customers` allocates a `PAY-` number without importing this app.
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from eixnpos.core.audit import AuditBase


class SessionState(models.TextChoices):
    """A session's two states; the POSTED one is final (PRD §1.3, ADR 0005 §5)."""

    OPEN = "OPEN", "Open"
    POSTED = "POSTED", "Posted"


class SaleState(models.TextChoices):
    """Sale statuses. There is no `DRAFT`: a row exists only once a sale completes (ADR 0006 §2)."""

    COMPLETED = "COMPLETED", "Completed"
    VOIDED = "VOIDED", "Voided"


class ReversalKind(models.TextChoices):
    """The one reversal document, in its two uses (ADR 0006 §3)."""

    VOID = "VOID", "Void"
    RETURN = "RETURN", "Return"


class TenderMethod(models.TextChoices):
    """How the money moved; a refund line reuses the same vocabulary (PRD §8, §11)."""

    CASH = "CASH", "Cash"
    CARD = "CARD", "Card"
    CHEQUE = "CHEQUE", "Cheque"
    ON_ACCOUNT = "ON_ACCOUNT", "On account"


class ReturnState(models.TextChoices):
    """What a sale shows once its reversals are counted — **computed, never stored** (§5, D3).

    `Sale.state` holds `COMPLETED`/`VOIDED` and nothing else; "returned" is a reading of the
    reversal documents, so the posted sale is never written to by a return (PRD §10.5, §17).
    The four values are the ones `sales-manager` §4.2 filters and §5.1 renders by name, which is
    why they are spelled here rather than in that app: one vocabulary, one owner.
    """

    COMPLETED = "COMPLETED", "Completed"
    PARTIALLY_RETURNED = "PARTIALLY RETURNED", "Partially returned"
    RETURNED = "RETURNED", "Returned"
    VOIDED = "VOIDED", "Voided"


class ApprovalAction(models.TextChoices):
    """The three supervisor-authorized actions a sale may record (users.md PRD §4.1)."""

    PRICE_OVERRIDE = "PRICE_OVERRIDE", "Price override"
    LINE_DISCOUNT = "LINE_DISCOUNT", "Line discount"
    CREDIT_OVERRIDE = "CREDIT_OVERRIDE", "Credit override"


class SalesRecordImmutable(RuntimeError):
    """A written sales row is append-only; a write to one is a programming error.

    Not a validation error: nothing an operator types can make a completed sale line editable, so
    a caller that hits this has a bug, not bad input (ADR 0006, PRD §1.3).
    """


class SalesImmutableQuerySet(models.QuerySet):
    """A queryset that can read and insert but never rewrite a written document.

    `save()` guards an existing instance, and `update()`, `bulk_update()` and `delete()` would
    change rows without ever calling it, so they raise here too. Creation is untouched, so
    `create()` and `bulk_create()` still work.
    """

    def update(self, **kwargs: Any) -> int:
        raise SalesRecordImmutable("sales rows are append-only: QuerySet.update() is refused")

    def bulk_update(self, objs: Any, fields: Any, batch_size: int | None = None) -> int:
        raise SalesRecordImmutable("sales rows are append-only: bulk_update() is refused")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise SalesRecordImmutable("sales rows are append-only: QuerySet.delete() is refused")


class ImmutableSalesRecord(models.Model):
    """A table written once: insert is allowed, update and delete are not (§1)."""

    objects = SalesImmutableQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert a new row; refuse to update a written one. A correction is a new document."""
        if not self._state.adding:
            raise SalesRecordImmutable(
                f"{type(self).__name__} is append-only: save() cannot update a written row"
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """Refuse: there is no delete path for a written sales row."""
        raise SalesRecordImmutable(f"{type(self).__name__} is append-only: delete() is refused")


def _stored_row(instance: models.Model) -> dict[str, Any] | None:
    """The stored row as `{attname: value}`, so a foreign key compares by id and not by object."""
    names = [field.attname for field in instance._meta.concrete_fields]
    return type(instance)._default_manager.filter(pk=instance.pk).values(*names).first()


def _changed_columns(
    instance: models.Model, stored: dict[str, Any], *, ignore: tuple[str, ...] = ()
) -> list[str]:
    """The columns whose in-memory value differs from the stored row; generated columns skipped.

    `stored` is a `_stored_row()` dict, keyed by `attname`, so the comparison is a plain value
    comparison whether or not the column is a foreign key.
    """
    changed: list[str] = []
    for field in instance._meta.concrete_fields:
        if field.name == "id" or field.name in ignore or getattr(field, "generated", False):
            continue
        if stored[field.attname] != getattr(instance, field.attname):
            changed.append(field.name)
    return changed


class TradingSession(models.Model):
    """The store's trading batch: the thing a day's sales are counted and posted against (§1).

    `number` is the integer from `core.sequences.next_number("session")`; `S-` and the zero
    padding are the reader's job (§2), so numbering continues past six digits. At most one
    session is `OPEN`: `open_guard` is `1` only while the row is `OPEN` and `NULL` otherwise, and
    the unique index over it is what refuses the second one (decision S1's one-open rule, README
    §1). Posting stamps `posted_by`/`posted_at` and is the only change this row ever accepts
    (PRD §1.3).

    The opening float is declared when the session opens; the prefill from the previous close's
    kept float is the close register's read, not a column here.
    """

    number = models.IntegerField(
        unique=True,
        help_text="The `session` sequence value; `S-` and the padding are the reader's job (§2).",
    )
    state = models.CharField(
        max_length=16,
        choices=SessionState.choices,
        default=SessionState.OPEN,
        help_text="`OPEN` until the close register posts the session; `POSTED` is final.",
    )
    open_guard = models.GeneratedField(
        expression=models.Case(
            models.When(state=SessionState.OPEN, then=models.Value(1)),
            default=models.Value(None, output_field=models.IntegerField(null=True)),
            output_field=models.IntegerField(null=True),
        ),
        output_field=models.IntegerField(null=True),
        db_persist=True,
        help_text=(
            "1 while `OPEN`, NULL otherwise — the unique index behind the one-open rule (§1)."
        ),
    )
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The signed-in account that opened the session (PRD §1.2).",
    )
    opened_at = models.DateTimeField(default=timezone.now, help_text="When it was opened, UTC.")
    opening_float = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the cash already in the drawer when the session opened (PRD §1.2).",
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="The account that posted it through the close register; set once.",
    )
    posted_at = models.DateTimeField(
        null=True, blank=True, help_text="When it was posted, UTC; set once."
    )

    objects = SalesImmutableQuerySet.as_manager()

    class Meta:
        verbose_name = "trading session"
        verbose_name_plural = "trading sessions"
        ordering = ("-number",)
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # §1, README §1: one `OPEN` session at a time, enforced by the database.
            models.UniqueConstraint(
                fields=["open_guard"],
                name="sales_session_open_guard_uq",
            ),
        ]

    def __str__(self) -> str:
        return f"S-{self.number:06d}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Allow `OPEN → POSTED` once, with who and when; refuse every other write (§1)."""
        if not self._state.adding:
            stored = _stored_row(self)
            if stored is None:
                raise SalesRecordImmutable(f"trading session {self.pk} no longer exists")
            if stored["state"] == SessionState.POSTED:
                raise SalesRecordImmutable(
                    f"trading session {self} is POSTED: it cannot be changed or re-posted"
                )
            if self.state != SessionState.POSTED:
                raise SalesRecordImmutable(
                    f"trading session {self} may only move OPEN → POSTED; "
                    f"it is already {self.state}"
                )
            if self.posted_by_id is None or self.posted_at is None:
                raise SalesRecordImmutable(
                    f"posting trading session {self} must stamp who and when"
                )
            changed = _changed_columns(self, stored, ignore=("state", "posted_by", "posted_at"))
            if changed:
                raise SalesRecordImmutable(
                    f"posting trading session {self} may not change: {', '.join(changed)}"
                )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """Refuse: a session is the batch every sale is counted against, and is never deleted."""
        raise SalesRecordImmutable(
            f"trading session {self.pk} cannot be deleted; sessions are posted, never removed"
        )


class Sale(models.Model):
    """One completed sale: the header whose lines, tenders and reversals are the rest (§1).

    There is no draft state (ADR 0006 §2): a row exists only after completion, with the `session`
    that was open at the time, and `number` from the `sale` sequence. `total` is what was tendered
    and `subtotal`/`discount_total`/`tax_total` explain it, all `DECIMAL(12,2)`.

    Once written, the only permitted change is `COMPLETED → VOIDED`, and only while the sale's
    session is `OPEN` — after the session posts, the row is immutable (PRD §1.3). A void is final,
    so a stored `VOIDED` sale refuses the second one. `idempotency_key` is unique when present:
    a replayed completion finds the sale it already wrote (spec §3, decision S4).
    """

    number = models.IntegerField(
        unique=True, help_text="The `sale` sequence value; the padding is the reader's job (§2)."
    )
    session = models.ForeignKey(
        TradingSession,
        on_delete=models.PROTECT,
        related_name="sales",
        help_text="The session that was open at completion (ADR 0005 §2).",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="sales",
        help_text="The attached customer; null for a walk-in sale.",
    )
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The signed-in account that rang the sale.",
    )
    state = models.CharField(
        max_length=16,
        choices=SaleState.choices,
        default=SaleState.COMPLETED,
        help_text="`COMPLETED`, or `VOIDED` once the void service reversed it (ADR 0006 §2).",
    )
    subtotal = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the net of tax, `total - tax_total` (spec §3).",
    )
    discount_total = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: every line discount, summed."
    )
    tax_total = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the tax included in `total`."
    )
    total = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: what the tenders add up to."
    )
    completed_at = models.DateTimeField(
        default=timezone.now, help_text="When the sale completed, UTC; the ledger sorts by it."
    )
    idempotency_key = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        unique=True,
        help_text="The completion's `Idempotency-Key`; unique when present (spec §3).",
    )

    objects = SalesImmutableQuerySet.as_manager()

    class Meta:
        verbose_name = "sale"
        verbose_name_plural = "sales"
        ordering = ("-completed_at", "-id")
        indexes: ClassVar[list[models.Index]] = [
            # sales-manager §4.4: the ledger's default order, `occurred_at DESC, id`. The FK
            # columns (`session`, `customer`, `cashier`) carry Django's own index for a foreign
            # key, so they are not redeclared here.
            models.Index(fields=["completed_at", "id"], name="sales_sale_completed_at_id"),
            models.Index(fields=["state"], name="sales_sale_state_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.number:06d}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert the sale; afterwards only `COMPLETED → VOIDED` is possible (ADR 0006 §2)."""
        if not self._state.adding:
            stored = _stored_row(self)
            if stored is None:
                raise SalesRecordImmutable(f"sale {self.pk} no longer exists")
            session_state = (
                TradingSession.objects.filter(pk=stored["session_id"])
                .values_list("state", flat=True)
                .first()
            )
            if session_state == SessionState.POSTED:
                raise SalesRecordImmutable(
                    f"sale {self.number:06d} is in a POSTED session: it cannot be changed"
                )
            if stored["state"] != SaleState.COMPLETED or self.state != SaleState.VOIDED:
                raise SalesRecordImmutable(
                    f"sale {self.number:06d} may only move COMPLETED → VOIDED; it is {self.state}"
                )
            changed = _changed_columns(self, stored, ignore=("state",))
            if changed:
                raise SalesRecordImmutable(
                    f"sale {self.number:06d} may only change state: "
                    f"{', '.join(changed)} cannot be written"
                )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """Refuse: a sale is voided, never deleted — it is the record of money taken."""
        raise SalesRecordImmutable(f"sale {self.pk} cannot be deleted; void it instead")


class SaleLine(ImmutableSalesRecord):
    """One item on a sale, frozen with the values the receipt showed (§1).

    `sku_snapshot` and `name_snapshot` are what the customer saw at the till, not a join: a product
    renamed or archived later must not rewrite history. `unit_price` includes tax, `discount_pct`
    is the percentage discount (null when none) and `discount_amount` the money it removed;
    `line_total` is the line after its discount. `tax_category_id` is a plain integer and
    `tax_rate_applied` the rate in force that day, so changing a rate never reprices a sale
    (spec §8 "Tax snapshot"). `unit_cost` is the captured FIFO cost a void or return restores at.
    """

    sale = models.ForeignKey(
        Sale,
        on_delete=models.PROTECT,
        related_name="lines",
        help_text="The sale this line belongs to.",
    )
    product = models.ForeignKey(
        "inventory.Product",
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The product sold; archived products still resolve (PRD §1.4).",
    )
    sku_snapshot = models.CharField(
        max_length=32, help_text="The product's SKU as it was at completion."
    )
    name_snapshot = models.CharField(
        max_length=200, help_text="The product's name as it was on the receipt."
    )
    qty = models.DecimalField(
        max_digits=10, decimal_places=3, help_text="Quantity, 3dp; always positive (spec §3)."
    )
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the price charged per unit."
    )
    discount_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Percentage, 2dp: the line discount; null when the line has no percentage one.",
    )
    discount_amount = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: what the discount removed."
    )
    line_total = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: qty x unit price - discount."
    )
    tax_category_id = models.IntegerField(
        help_text="The tax category the line was priced under; data, not a foreign key (§1)."
    )
    tax_rate_applied = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        help_text="Percentage, 2dp: the rate in force at completion (spec §8).",
    )
    unit_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the captured cost a void or return restores stock at (spec §4).",
    )

    class Meta:
        verbose_name = "sale line"
        verbose_name_plural = "sale lines"
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.qty} x {self.sku_snapshot}"


class TenderLine(ImmutableSalesRecord):
    """One payment against a sale: the money, how it arrived, who took it and when (§1).

    `change_due` belongs to cash only — card and cheque tender the exact amount — which the table
    CHECK enforces instead of leaving to the receipt renderer.
    """

    sale = models.ForeignKey(
        Sale,
        on_delete=models.PROTECT,
        related_name="tenders",
        help_text="The sale this payment settled.",
    )
    method = models.CharField(
        max_length=16, choices=TenderMethod.choices, help_text="How the money arrived."
    )
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the amount tendered."
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it was taken, UTC.")
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The account that took this payment.",
    )
    change_due = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Money, 2dp: cash only, the change handed back; null for other methods.",
    )

    class Meta:
        verbose_name = "tender line"
        verbose_name_plural = "tender lines"
        ordering = ("at", "id")
        indexes: ClassVar[list[models.Index]] = [
            # sales-manager §4.4: the `payment` filter asks "any tender of this sale by method".
            models.Index(fields=["sale", "method"], name="sales_tenderline_sale_method"),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(change_due__isnull=True) | models.Q(method=TenderMethod.CASH),
                name="sales_tenderline_change_due_cash_ck",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.amount}"


class Reversal(ImmutableSalesRecord):
    """The one reversal document behind both a void and a return (§1, ADR 0006 §3).

    `number` is null for a void, which is not a document of its own — it reverses the sale in the
    session it was rung in — and the `return` sequence value for a return, rendered `RET-000123`.
    The CHECK keeps the two apart at the database. `original_sale` is `PROTECT`: the sale a
    reversal names cannot disappear, and the sale itself is never written by a return (spec §5).
    `session` is the session the reversal was posted into, which for a return is the *current* one,
    not the original sale's.
    """

    kind = models.CharField(
        max_length=16, choices=ReversalKind.choices, help_text="`VOID` or `RETURN` (ADR 0006 §3)."
    )
    number = models.IntegerField(
        null=True,
        blank=True,
        unique=True,
        help_text="The `return` sequence value for a return; null for a void.",
    )
    original_sale = models.ForeignKey(
        Sale,
        on_delete=models.PROTECT,
        related_name="reversals",
        help_text="The sale this document reverses; never modified by it.",
    )
    session = models.ForeignKey(
        TradingSession,
        on_delete=models.PROTECT,
        related_name="reversals",
        help_text="The session the reversal was posted into (the current one, for a return).",
    )
    reason = models.CharField(max_length=500, help_text="Why the reversal was made; required.")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The signed-in account that performed the reversal.",
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text=(
            "The manager/admin who approved the reversal — the acting user for a return, which "
            "only manager/admin may perform (PRD §10.2); null for a void, which any role may do."
        ),
    )
    refund_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the refunded value; zero for a void of an unpaid tender mix.",
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it was made, UTC.")

    class Meta:
        verbose_name = "reversal"
        verbose_name_plural = "reversals"
        ordering = ("-at", "-id")
        indexes: ClassVar[list[models.Index]] = [
            # sales-manager §4.4: the return side of the ledger union sorts by `posted_at`.
            models.Index(fields=["at"], name="sales_reversal_at_idx"),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # §1: a void carries no number; only a return is a numbered document.
            models.CheckConstraint(
                condition=models.Q(number__isnull=True) | models.Q(kind=ReversalKind.RETURN),
                name="sales_reversal_number_return_ck",
            ),
        ]

    def __str__(self) -> str:
        label = "void" if self.number is None else f"RET-{self.number:06d}"
        return f"{label} of {self.original_sale_id}"


class ReversalLine(ImmutableSalesRecord):
    """One returned or voided quantity of a sale line, at the cost it was sold with (§1).

    `restock` is the operator's tick: a returned item that goes back on the shelf restores stock
    and a damaged one does not, but both are refunded (spec §5 step 3).
    """

    reversal = models.ForeignKey(
        Reversal,
        on_delete=models.PROTECT,
        related_name="lines",
        help_text="The reversal document this line belongs to.",
    )
    sale_line = models.ForeignKey(
        SaleLine,
        on_delete=models.PROTECT,
        related_name="reversal_lines",
        help_text="The sale line being reversed; its remaining quantity is what caps this.",
    )
    qty = models.DecimalField(
        max_digits=10, decimal_places=3, help_text="Quantity, 3dp: how much of the line came back."
    )
    unit_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the captured cost the stock is restored at (spec §5).",
    )
    restock = models.BooleanField(
        default=True, help_text="Whether the quantity goes back on the shelf (spec §5 step 3)."
    )

    class Meta:
        verbose_name = "reversal line"
        verbose_name_plural = "reversal lines"
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.qty} of line {self.sale_line_id}"


class RefundLine(ImmutableSalesRecord):
    """One refund against a reversal, by the method the money goes back through (§1)."""

    reversal = models.ForeignKey(
        Reversal,
        on_delete=models.PROTECT,
        related_name="refunds",
        help_text="The reversal document this refund belongs to.",
    )
    method = models.CharField(
        max_length=16,
        choices=TenderMethod.choices,
        help_text="How the money is returned; on-account releases credit instead (spec §5).",
    )
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the amount refunded."
    )
    note = models.CharField(  # noqa: DJ001 - "no note" is not the empty string
        max_length=500,
        null=True,
        blank=True,
        help_text=(
            "Why this line is refunded the way it is — the explanation shown when an on-account "
            "portion exceeds the outstanding balance and is paid out in cash (PRD §10.4)."
        ),
    )

    class Meta:
        verbose_name = "refund line"
        verbose_name_plural = "refund lines"
        ordering = ("id",)
        indexes: ClassVar[list[models.Index]] = [
            # sales-manager §4.4: the `payment` filter on the return side.
            models.Index(fields=["reversal", "method"], name="sales_refundline_rev_method"),
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.amount}"


class Approval(ImmutableSalesRecord):
    """One supervisor approval authorising an action on a sale (§1, decision S2).

    The row references the **sale**, not a line (decision S2): the modal authorises an action, and
    the per-line detail lives in `old_value`/`new_value` as text, the way the audit tables keep a
    value that must still read correctly after its column changes type. `approver` is required and
    is always a different account from `actor` (users PRD §4.2); the reason is required (§4.4).
    """

    sale = models.ForeignKey(
        Sale,
        on_delete=models.PROTECT,
        related_name="approvals",
        help_text="The sale the approved action belongs to (decision S2).",
    )
    action = models.CharField(
        max_length=32,
        choices=ApprovalAction.choices,
        help_text="What the approver authorised (users PRD §4.1).",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The account performing the action.",
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The manager/admin who re-authenticated for it.",
    )
    reason = models.CharField(max_length=500, help_text="Why it was approved; required.")
    old_value = models.TextField(  # noqa: DJ001 - "no value" is not the empty string
        null=True, help_text="The value before the action, as text."
    )
    new_value = models.TextField(  # noqa: DJ001 - "no value" is not the empty string
        null=True, help_text="The value the approval permits, as text."
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it was approved, UTC.")

    class Meta:
        verbose_name = "approval"
        verbose_name_plural = "approvals"
        ordering = ("-at", "-id")

    def __str__(self) -> str:
        return f"{self.action} approved by {self.approver_id}"


class SaleAuditEntry(AuditBase):
    """One immutable line of a sale's history (README §7, spec §1).

    `AuditBase` supplies actor, timestamp, action, changed field, old/new text and reason — one
    row per changed field. This table adds the subject FK, `PROTECT` so a sale with history cannot
    be hard-deleted.
    """

    subject = models.ForeignKey(
        Sale,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The sale this entry is about.",
    )

    class Meta:
        verbose_name = "sale audit entry"
        verbose_name_plural = "sale audit entries"
        ordering = ("-at", "-pk")


class TradingSessionAuditEntry(AuditBase):
    """One immutable line of a session's history — opening is audited (PRD §1.2, spec §1).

    The row §1 did not list, added by the card that built the tables: PRD §1.2 makes opening a
    session audited and §1.3 makes posting audited, so the session needs its own append-only
    history table, exactly like every other audited record in the project (README §7).
    """

    subject = models.ForeignKey(
        TradingSession,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The trading session this entry is about.",
    )

    class Meta:
        verbose_name = "trading session audit entry"
        verbose_name_plural = "trading session audit entries"
        ordering = ("-at", "-pk")
