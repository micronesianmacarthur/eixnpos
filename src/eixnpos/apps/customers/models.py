"""The customer master record, its two append-only ledgers and its audit trail (§1).

`Customer` is the table this app owns (docs/spec/README.md §2). Its three database rules are
here and not in a service comment: the balance stays between zero and the limit, an enabled
credit profile always has a positive limit, and at most one active owner exists — the last is a
stored generated column with a unique index over it because MySQL has no partial index
(decision C1). `save()` holds the one write convention the record has: the name is trimmed and
uppercased (base.md), and the name is deliberately **not** unique (PRD §1.3).

`CustomerPayment` and `CustomerAccountActivity` are written once and never edited or deleted:
payments are evidence of money received (PRD §13, §14), and the activity rows are the running
ledger the account-activity screen reads (PRD §6.4). A correction is a new row; `REVERSAL` is
one of the activity kinds for exactly that reason. The activity table has no number of its own —
it references the sale number, the `PAY-` number or the contribution reference in `reference`,
and keeps `sale_id` as a plain data reference because the sales app lands later.

`CustomerAuditEntry` is the shared `AuditBase` plus the `PROTECT` subject FK. Nothing in this
module imports another app's models: the actor and operator columns name
`settings.AUTH_USER_MODEL`, which is a reference, not an import (README §2.1 rule 1).
"""

from decimal import Decimal
from typing import Any, ClassVar

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from eixnpos.core.audit import AuditBase


class CustomerRecordImmutable(RuntimeError):
    """A written payment or activity row is append-only; a write to one is a programming bug.

    Not a validation error: nothing an operator types can make a payment editable, so a caller
    that hits this has a bug, not bad input (PRD §13, §14).
    """


class CustomerImmutableQuerySet(models.QuerySet):
    """A queryset that can read and insert but never rewrite a written ledger row.

    `save()` guards an existing instance, and `QuerySet.update()`, `bulk_update()` and `delete()`
    would change rows without ever calling it, so they raise here too. Creation is untouched.
    """

    def update(self, **kwargs: Any) -> int:
        raise CustomerRecordImmutable(
            "customer ledger rows are append-only: QuerySet.update() is refused"
        )

    def bulk_update(self, objs: Any, fields: Any, batch_size: int | None = None) -> int:
        raise CustomerRecordImmutable(
            "customer ledger rows are append-only: bulk_update() is refused"
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise CustomerRecordImmutable(
            "customer ledger rows are append-only: QuerySet.delete() is refused"
        )


class CustomerImmutableRecord(models.Model):
    """A ledger table written once: insert is allowed, update and delete are not (§1).

    Abstract; the concrete tables below add their own columns.
    """

    objects = CustomerImmutableQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert a new row; refuse to update a written one. A correction is a new record."""
        if not self._state.adding:
            raise CustomerRecordImmutable(
                f"{type(self).__name__} is append-only: save() cannot update a written row"
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """Refuse: there is no delete path for a payment or an activity row."""
        raise CustomerRecordImmutable(f"{type(self).__name__} is append-only: delete() is refused")


class PaymentMethod(models.TextChoices):
    """How the money reached the drawer (PRD §6.3); the till records one of these."""

    CASH = "CASH", "Cash"
    CARD = "CARD", "Card"
    CHEQUE = "CHEQUE", "Cheque"


class ActivityKind(models.TextChoices):
    """Why the balance moved (PRD §6.4): a sale charge, payment, owner settlement or reversal."""

    CHARGE = "CHARGE", "On-account charge"
    PAYMENT = "PAYMENT", "Pay on account"
    SETTLEMENT = "SETTLEMENT", "Owner contribution settlement"
    REVERSAL = "REVERSAL", "Sale reversal"


class ActivityDirection(models.TextChoices):
    """Which side of the account the row sits on; the running balance follows the direction."""

    DEBIT = "DEBIT", "Debit (balance up)"
    CREDIT = "CREDIT", "Credit (balance down)"


class Customer(models.Model):
    """A shop customer: identity, contact detail, credit profile and the owner flag (§1).

    `credit_balance` is the amount the customer owes, so the ceiling is the limit and the floor
    is zero; the database refuses both an over-limit and a negative balance (PRD §2, decision
    C4). A disabled credit profile stores a zero limit, which the second CHECK makes meaningful:
    `NOT credit_enabled OR credit_limit > 0`.

    `is_owner` marks the single owner account. "At most one active owner" is a database fact:
    `owner_marker` is `1` only while the row is both owner and active and `NULL` otherwise, and
    the unique index over it refuses a second one. Repeated `NULL`s do not collide, so archiving
    the current owner releases the marker without deleting anything (decision C1).

    The record is archived, never deleted (decision C4): `is_active` is the lifecycle flag,
    payment and activity rows point at it with `PROTECT`, and the audit subject FK is `PROTECT`
    too, so a customer with history cannot disappear.
    """

    name = models.CharField(
        max_length=150,
        help_text="The name as displayed; trimmed and uppercased on save (base.md convention).",
    )
    email = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=254,
        null=True,
        blank=True,
        help_text="Contact email, case preserved; the service validates the format.",
    )
    phone = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=50,
        null=True,
        blank=True,
        help_text="A contact number, free text.",
    )
    address = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=500,
        null=True,
        blank=True,
        help_text="Free-text address, up to 500 characters.",
    )
    credit_enabled = models.BooleanField(
        default=False,
        help_text="False until a credit profile is enabled (PRD §2.1).",
    )
    credit_limit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Money, 2dp; zero while credit is disabled, positive once enabled.",
    )
    credit_balance = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Money, 2dp owed; always `0 <= balance <= credit_limit` (PRD §2).",
    )
    initial_balance_set_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the opening balance was accepted; set only at creation (PRD §2.3).",
    )
    is_owner = models.BooleanField(
        default=False,
        help_text="The owner account flag; at most one active row carries it (decision C1).",
    )
    owner_marker = models.GeneratedField(
        expression=models.Case(
            models.When(
                condition=Q(is_owner=True, is_active=True),
                then=models.Value(1),
            ),
            default=models.Value(None, output_field=models.IntegerField(null=True)),
            output_field=models.IntegerField(null=True),
        ),
        output_field=models.IntegerField(null=True),
        db_persist=True,
        help_text=(
            "1 while the row is owner and active, NULL otherwise — the unique index behind the "
            "single-owner rule (C1)."
        ),
    )
    is_active = models.BooleanField(
        default=True,
        help_text="False once archived; never selectable on a new sale, still resolvable.",
    )
    version = models.IntegerField(default=1, help_text="Optimistic-locking token for edits.")
    created_at = models.DateTimeField(auto_now_add=True, help_text="When the row was created, UTC.")
    updated_at = models.DateTimeField(auto_now=True, help_text="When the row last changed, UTC.")

    class Meta:
        verbose_name = "customer"
        verbose_name_plural = "customers"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # PRD §2: the database, not a service comment, refuses an impossible balance.
            models.CheckConstraint(
                condition=Q(credit_balance__gte=0, credit_balance__lte=F("credit_limit")),
                name="customers_customer_credit_balance_ck",
            ),
            # PRD §2.1: an enabled profile always states a positive limit.
            models.CheckConstraint(
                condition=Q(credit_enabled=False) | Q(credit_limit__gt=0),
                name="customers_customer_credit_limit_ck",
            ),
            # C1: one active owner, because a partial unique index does not exist in MySQL.
            models.UniqueConstraint(
                fields=["owner_marker"],
                name="customers_customer_owner_marker_uq",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Keep the display name in the app-wide case convention (base.md).

        The name is not a key — two customers may share one (PRD §1.3) — so this normalises it
        for display and nothing else. Email keeps its case because the input convention exempts
        it (base.md).
        """
        self.name = self.name.strip().upper()
        super().save(*args, **kwargs)


class CustomerPayment(CustomerImmutableRecord):
    """One receipt for money paid against a customer's balance (§1, PRD §6.3).

    `number` is the integer value from `core.sequences.next_number("payment")`, allocated inside
    the payment transaction; the `PAY-` prefix and the zero padding are the reader's job
    (decision C2). It is unique and not null because a payment only exists once it is written.

    The row is immutable once written (§1): no reversal or correction path exists in v1
    (PRD §14), so `balance_after` is the permanent snapshot of the balance the receipt showed.
    """

    number = models.IntegerField(
        unique=True,
        help_text="The `PAY-` sequence value, rendered by the reader (decision C2).",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="payments",
        help_text="The customer whose balance this payment reduced.",
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp paid; `0 < amount <= balance` at the time it was recorded.",
    )
    method = models.CharField(
        max_length=16,
        choices=PaymentMethod.choices,
        help_text="How the money was received.",
    )
    note = models.CharField(  # noqa: DJ001 - "no note" is not an empty note
        max_length=500,
        null=True,
        blank=True,
        help_text="The optional note printed on the receipt.",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The account that recorded the payment.",
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it was recorded, UTC.")
    balance_after = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the customer's balance immediately after this payment.",
    )

    class Meta:
        verbose_name = "customer payment"
        verbose_name_plural = "customer payments"
        ordering = ("-at", "-pk")

    def __str__(self) -> str:
        return f"PAY-{self.number:06d}"


class CustomerAccountActivity(CustomerImmutableRecord):
    """One row of a credit customer's running ledger (§1; PRD §6.4, §12).

    The spec's §1 lists no activity table, but §2's `charge_account` writes one and §4 exposes
    `/activity` with a running balance, so the table is declared here as the mechanism behind
    those requirements. Each row records why the balance moved (`kind`), on which side
    (`direction`), the amount (positive; the direction carries the sign), the balance the
    customer saw afterwards, and a human reference — the sale number, the `PAY-` number or the
    contribution reference. `payment` is a real FK when the row came from a payment; `sale_id`
    is a plain integer because the sales app owns its table and lands later (README §2.1).

    Rows are immutable (§1) and indexed `(customer, at)`, the way the screen reads them newest
    first.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="activity",
        help_text="The customer whose balance moved.",
    )
    at = models.DateTimeField(default=timezone.now, help_text="When the movement happened, UTC.")
    kind = models.CharField(
        max_length=16,
        choices=ActivityKind.choices,
        help_text="Why the balance moved.",
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp, always positive; `direction` carries the sign.",
    )
    direction = models.CharField(
        max_length=16,
        choices=ActivityDirection.choices,
        help_text="`DEBIT` raises the balance, `CREDIT` lowers it.",
    )
    balance_after = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the balance immediately after this movement.",
    )
    reference = models.CharField(  # noqa: DJ001 - "no reference" is not an empty reference
        max_length=64,
        null=True,
        blank=True,
        help_text="Sale number, `PAY-` number or contribution reference; null when there is none.",
    )
    payment = models.ForeignKey(
        CustomerPayment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="The payment this row describes; null for charges and settlements.",
    )
    sale_id = models.IntegerField(
        null=True,
        blank=True,
        help_text="The sales app's sale id as data; the FK waits for that app to land.",
    )

    class Meta:
        verbose_name = "customer account activity"
        verbose_name_plural = "customer account activity"
        ordering = ("-at", "-pk")
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["customer", "at"],
                name="customers_activity_customer_at",
            ),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # §1: the amount is positive; the direction, not the sign, says which way it moved.
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="customers_accountactivity_amount_ck",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount} ({self.direction})"


class CustomerAuditEntry(AuditBase):
    """One immutable line of a customer's history (README §7, spec §1, PRD §9).

    `AuditBase` supplies actor, timestamp, action, changed field, old/new text and reason — one
    row per changed field. This table adds the subject FK, which is `PROTECT` so a customer with
    history cannot be hard-deleted; archiving is the only exit (decision C4).
    """

    subject = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The customer this entry is about.",
    )

    class Meta:
        verbose_name = "customer audit entry"
        verbose_name_plural = "customer audit entries"
        ordering = ("-at", "-pk")
