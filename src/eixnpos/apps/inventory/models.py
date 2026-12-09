"""The inventory tables: catalogue, FIFO layers, the movement ledger and receiving.

§1 of docs/spec/inventory.md fixes these columns; the conventions they inherit are in
docs/spec/README.md §3 (money `DECIMAL(12,2)`, quantities `DECIMAL(10,3)`), §4 (every timestamp
is UTC; `default=timezone.now` writes one) and §7 (the audit table). This app owns every table
below and imports no other app's models: `suppliers.Supplier`, `app_settings.TaxCategory` and the
signed-in account are **string references** to tables other apps own, never imports.

Three shapes of mutability, all enforced in this module rather than left to a service:

- `Product` and `Category` are editable master data (audited by `InventoryAuditEntry`).
  `RepackMapping` is editable too — the card's §1 rule, and the only reason a mapping's ratio can
  be corrected without a new table.
- Everything else is a posted record: `ImmutableRecord` refuses `save()` on an existing row and
  refuses `delete()` and `QuerySet.update()`/`delete()` outright.
- `FifoLayer` is the one posted table with a moving column. A service may decrement
  `qty_remaining`; nothing else about a layer may change, and the column may never grow — a
  restore writes a new layer at the captured cost (decision I3).

`Product.on_hand_qty` is the denormalised current state (decision I2). Its
`CHECK (on_hand_qty >= 0)` is the guard, so no service, view or shell can take a stocked product
below zero — the message on a violation is MySQL's, not a business error the service forgot.

Three columns are nullable where §1's table is silent, and the reason is the same each time: the
value is genuinely absent rather than zero. `Category` is optional on a product (PRD §1.2 calls
it recommended, and §1.5 defines the SKU fallback for a product that has none), `unit_cost` on a
movement is "cost impact where applicable" (PRD §3.4), and `source_id` names a document id that
the opening-stock import does not have — that flow has no header table in this spec (§6).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from eixnpos.core.audit import AuditBase
from eixnpos.core.money import quantize_money


#: One vocabulary of stock-event sources for both the ledger and the FIFO layers, so a service
#: that writes a movement and a layer names the same thing twice with the same word. PRD §3.4
#: lists the minimum set; `ADJUSTMENT` is the count/adjustment flow's single code
#: (docs/spec/inventory-adjustments.md §4, decision A4).
class Source(models.TextChoices):
    RECEIVE = "RECEIVE", "Receiving"
    OPENING_STOCK = "OPENING_STOCK", "Opening stock"
    REPACK_CONSUME = "REPACK_CONSUME", "Repack — consumed"
    REPACK_CREATE = "REPACK_CREATE", "Repack — created"
    SALE = "SALE", "Sale"
    SALE_VOID = "SALE_VOID", "Sale voided"
    RETURN = "RETURN", "Customer return"
    ADJUSTMENT = "ADJUSTMENT", "Stock adjustment"


class Direction(models.TextChoices):
    """The two ways one repack mapping runs (PRD §4.3, §4.4); no column stores it.

    Forward consumes the parent and creates the child; reverse is the mirror image. The value is
    the vocabulary the preview, the execution and the history share, and a movement's product —
    parent or child — tells the same story, which is how the history recovers it after the fact.
    """

    FORWARD = "FORWARD", "Open a pack"
    REVERSE = "REVERSE", "Assemble packs"


class InventoryRecordImmutable(RuntimeError):
    """A posted inventory record is append-only; a write to one is a programming error.

    Not a validation error: nothing an operator types can make a receiving record editable, so a
    caller that hits this has a bug, not bad input.
    """


class ImmutableQuerySet(models.QuerySet):
    """A queryset that can read and insert but never rewrite a posted record.

    `save()` guards an existing instance, and `QuerySet.update()`, `bulk_update()` and `delete()`
    would change rows without ever calling it — so they raise here too. Creation is untouched.
    """

    def update(self, **kwargs: Any) -> int:
        raise InventoryRecordImmutable(
            "posted inventory records are append-only: QuerySet.update() is refused"
        )

    def bulk_update(self, objs: Any, fields: Any, batch_size: int | None = None) -> int:
        raise InventoryRecordImmutable(
            "posted inventory records are append-only: bulk_update() is refused"
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise InventoryRecordImmutable(
            "posted inventory records are append-only: QuerySet.delete() is refused"
        )


class ImmutableRecord(models.Model):
    """A table written once: insert is allowed, update and delete are not (§1).

    Abstract; the concrete tables below add their own columns. The FIFO layer overrides `save()`
    because its `qty_remaining` column moves, and only that column.
    """

    objects = ImmutableQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert a new row; refuse to update a written one. A correction is a new record."""
        if not self._state.adding:
            raise InventoryRecordImmutable(
                f"{type(self).__name__} is append-only: save() cannot update a written row"
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """Refuse: there is no delete path for a posted record."""
        raise InventoryRecordImmutable(f"{type(self).__name__} is append-only: delete() is refused")


class Category(models.Model):
    """A product category: the organisation axis and the SKU's first letter (§2).

    The name is unique and stored uppercased (base.md: every text input except username,
    password, email and website is). Renaming is allowed and never rewrites a produced SKU
    (PRD §1.6): the SKU is assigned once, from the name the category had at creation.
    """

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="The category name; trimmed and uppercased on save.",
    )
    is_archived = models.BooleanField(
        default=False,
        help_text="False while selectable; archived categories stay resolvable by old records.",
    )

    class Meta:
        verbose_name = "category"
        verbose_name_plural = "categories"

    def __str__(self) -> str:
        return self.name

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Store the name in the canonical form every screen displays (base.md convention)."""
        self.name = self.name.strip().upper()
        super().save(*args, **kwargs)


class Product(models.Model):
    """A catalogue record: stocked (tracked stock and FIFO layers) or non-stock (§1, PRD §1).

    `sku` is assigned once with `inventory.services.sku()` (§2) and never rewritten; it is unique
    in the database, so a retry cannot create a second record for the same code. `on_hand_qty` is
    a denormalised copy of the ledger's effect — the movement ledger stays authoritative (PRD
    §3.4) — and the check constraint below is the hard floor at zero (decision I2).

    `supplier` is a `PROTECT` reference to the suppliers app, nullable because most catalogue
    rows are not tied to one vendor (decision I5: suppliers are archived, never deleted, so a
    product can always name the supplier it last came from). `category` is likewise nullable and
    `PROTECT`; `tax_category` is required — the service defaults it to the seeded `STANDARD`
    band, but the column itself may not be blank (PRD §1.2).
    """

    class Kind(models.TextChoices):
        STOCKED = "STOCKED", "Stocked"
        NON_STOCK = "NON_STOCK", "Non-stock"

    sku = models.CharField(
        max_length=32,
        unique=True,
        help_text="Generated once at creation from the category and the id (§2); never edited.",
    )
    name = models.CharField(
        max_length=200,
        help_text="The product name as displayed; trimmed and uppercased on save.",
    )
    kind = models.CharField(
        max_length=16,
        choices=Kind.choices,
        help_text="Stocked products track on-hand and FIFO layers; non-stock products do not.",
    )
    is_pass_through = models.BooleanField(
        default=False,
        help_text="Pass-through token flag, meaningful only on a non-stock product (PRD §1.1).",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="products",
        help_text="Optional: PRD §1.2 recommends one, §1.5 defines the SKU fallback without it.",
    )
    supplier = models.ForeignKey(
        "suppliers.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="products",
        help_text="The default/last-known supplier; archived suppliers resolve (decision I5).",
    )
    tax_category = models.ForeignKey(
        "app_settings.TaxCategory",
        on_delete=models.PROTECT,
        related_name="products",
        help_text="The tax band Sales consumes; the service defaults it to STANDARD (PRD §1.2).",
    )
    cost_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Money, 2dp; optional for non-stock and draft catalogue records (PRD §1.2).",
    )
    retail_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Money, 2dp; the selling price, optional only where the PRD allows a draft.",
    )
    min_stock_level = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Quantity, 3dp; low stock is `on_hand_qty <= min_stock_level` (PRD §1.7).",
    )
    on_hand_qty = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        default=Decimal("0"),
        help_text="Denormalised current stock, 3dp; the ledger is authoritative (decision I2).",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="False once archived; excluded from picking and receiving, still resolvable.",
    )
    version = models.IntegerField(default=1, help_text="Optimistic-locking token for edits.")

    class Meta:
        verbose_name = "product"
        verbose_name_plural = "products"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # Decision I2: the database refuses negative stock, not a service comment.
            models.CheckConstraint(
                condition=models.Q(on_hand_qty__gte=0),
                name="inventory_product_on_hand_qty_ck",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.sku} {self.name}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Store the name in the canonical form every screen displays (base.md convention)."""
        self.name = self.name.strip().upper()
        super().save(*args, **kwargs)


class FifoLayer(ImmutableRecord):
    """One cost layer: a quantity of a product received at one unit cost (§1, §3).

    Layers are consumed oldest first (`received_at`, then `id`) and only by decrementing
    `qty_remaining`. The other columns are frozen at insert; a restore writes a **new** layer at
    the captured cost rather than growing an old one (decision I3), and this class refuses an
    increase so that rule cannot be broken by a stray assignment.
    """

    #: The frozen columns: everything a written layer may never change.
    FROZEN_COLUMNS = (
        "product_id",
        "qty_received",
        "unit_cost",
        "received_at",
        "source_type",
        "source_id",
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="fifo_layers",
        help_text="The stocked product this layer belongs to.",
    )
    qty_received = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        help_text="Quantity, 3dp, as received; never edited.",
    )
    qty_remaining = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        help_text="Quantity, 3dp, still on this layer; the one column consumption moves.",
    )
    unit_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: the cost this quantity was received at.",
    )
    received_at = models.DateTimeField(
        default=timezone.now,
        help_text="When the layer entered stock, UTC; the FIFO order's first key.",
    )
    source_type = models.CharField(
        max_length=32,
        choices=Source.choices,
        help_text="What created the layer: receiving, opening stock, repack, return or a gain.",
    )
    source_id = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="The creating document's id; null only for the opening-stock import (§6).",
    )

    class Meta:
        verbose_name = "FIFO layer"
        verbose_name_plural = "FIFO layers"

    def __str__(self) -> str:
        return f"{self.product_id} {self.qty_remaining}/{self.qty_received} @ {self.unit_cost}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Allow the insert and a `qty_remaining` decrement; refuse every other write (I3)."""
        if self._state.adding:
            super().save(*args, **kwargs)
            return
        self._assert_only_remaining_decreased()
        # `ImmutableRecord.save` is the rule this override is an exception to, so the write goes
        # straight to Django's implementation rather than through the base guard.
        models.Model.save(self, *args, **kwargs)

    def _assert_only_remaining_decreased(self) -> None:
        """Raise unless the only change is a smaller `qty_remaining`."""
        stored = (
            type(self)
            .objects.filter(pk=self.pk)
            .values(*self.FROZEN_COLUMNS, "qty_remaining")
            .first()
        )
        if stored is None:
            raise InventoryRecordImmutable(f"FIFO layer {self.pk} no longer exists")

        changed = [
            column for column in self.FROZEN_COLUMNS if getattr(self, column) != stored[column]
        ]
        if changed:
            raise InventoryRecordImmutable(
                f"FIFO layer columns are frozen at insert; changed: {', '.join(changed)}"
            )
        if self.qty_remaining > stored["qty_remaining"]:
            raise InventoryRecordImmutable(
                "qty_remaining only decreases; a restore writes a new layer at the captured cost "
                "(decision I3)"
            )
        if self.qty_remaining > self.qty_received:
            raise InventoryRecordImmutable("qty_remaining cannot exceed qty_received")


class StockMovement(ImmutableRecord):
    """One line of the authoritative `why is stock this number` ledger (§1, PRD §3.4).

    Written once, by the operation that moved the stock; never edited. `qty_delta` is signed,
    `on_hand_after` is the product's value at the same instant, and the source pair links the
    movement to the document and, through `FifoLayer.source_*`, to the layer it consumed.
    """

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="movements",
        help_text="The product whose stock moved.",
    )
    qty_delta = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        help_text="Signed quantity, 3dp: positive into stock, negative out of it.",
    )
    source_type = models.CharField(
        max_length=32,
        choices=Source.choices,
        help_text="The kind of operation that moved the stock.",
    )
    source_id = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="The operation's document id; null only for the opening-stock import (§6).",
    )
    unit_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Money, 2dp, where the movement carries a cost impact (PRD §3.4).",
    )
    on_hand_after = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        help_text="The product's on-hand quantity after this movement, 3dp.",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The signed-in account that caused the movement.",
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it happened, UTC.")
    note = models.CharField(  # noqa: DJ001 - "no note" is not an empty note
        max_length=500,
        null=True,
        blank=True,
        help_text="Free text; repack rounding remainders are recorded here (PRD §3.3).",
    )

    class Meta:
        verbose_name = "stock movement"
        verbose_name_plural = "stock movements"

    def __str__(self) -> str:
        return f"{self.at:%Y-%m-%d %H:%M} {self.product_id} {self.qty_delta:+}"


class ReceivingRecord(ImmutableRecord):
    """One posted delivery from one supplier, with its lines (§1, PRD §2).

    Append-only in v1 (PRD §2.2): no edit, void or delete. `owner_contribution_amount` is the
    amount the owner personally funded on this delivery, null when the purchase was shop-funded;
    the settled part lives in `OwnerContribution`/`SettlementApplication` (PRD §6).
    """

    supplier = models.ForeignKey(
        "suppliers.Supplier",
        on_delete=models.PROTECT,
        related_name="receiving_records",
        help_text="The supplier the goods came from; archived suppliers still resolve.",
    )
    supplier_ref = models.CharField(  # noqa: DJ001 - "no reference" is not an empty reference
        max_length=100,
        null=True,
        blank=True,
        help_text="The supplier's own invoice/delivery number, stored as entered (PRD §2.6).",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The signed-in account that posted the record.",
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it was posted, UTC.")
    owner_contribution_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Money, 2dp, when the owner funded part of this purchase; null otherwise.",
    )

    class Meta:
        verbose_name = "receiving record"
        verbose_name_plural = "receiving records"

    def __str__(self) -> str:
        return f"receiving {self.at:%Y-%m-%d %H:%M} supplier {self.supplier_id}"


class ReceivingLine(ImmutableRecord):
    """One immutable snapshot of a received product (§1, PRD §2.4).

    The line stores what was received and what it cost at that moment, never a pointer to the
    product's current master values: editing a product does not rewrite history (PRD §1.3,
    §2.4). `update_master` records the operator's explicit choice to write the master prices and
    supplier from this line inside the receiving transaction (PRD §2.7).
    """

    record = models.ForeignKey(
        ReceivingRecord,
        on_delete=models.CASCADE,
        related_name="lines",
        help_text="The receiving record this line belongs to.",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="receiving_lines",
        help_text="The stocked product received; archived products still resolve.",
    )
    qty = models.DecimalField(max_digits=10, decimal_places=3, help_text="Quantity, 3dp.")
    unit_cost = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp, the cost at receiving."
    )
    retail_price = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp, the retail price at receiving."
    )
    update_master = models.BooleanField(
        default=True,
        help_text="The operator ticked 'Update master' for this line (PRD §2.7).",
    )

    class Meta:
        verbose_name = "receiving line"
        verbose_name_plural = "receiving lines"

    def __str__(self) -> str:
        return f"{self.qty} x {self.product_id} @ {self.unit_cost}"

    @property
    def line_cost(self) -> Decimal:
        """`qty x unit_cost`, 2dp, half-up — the system-computed line cost (PRD §2.4)."""
        return quantize_money(self.qty * self.unit_cost)


class RepackMapping(models.Model):
    """A conversion rule between one parent product and one child product (§1, PRD §4.2).

    One row per `(parent, child)` pair. The v1 business rules — a child has at most one parent,
    and no cycles — are checked by the service when a mapping is defined (§5); this table only
    refuses the duplicate pair. Unlike the posted records, a mapping may be edited.
    """

    parent = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="repack_mappings_as_parent",
        help_text="The product consumed by a forward repack.",
    )
    child = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="repack_mappings_as_child",
        help_text="The product created by a forward repack.",
    )
    ratio = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        help_text="Child quantity produced per one parent unit, 3dp (PRD §4.6).",
    )

    class Meta:
        verbose_name = "repack mapping"
        verbose_name_plural = "repack mappings"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=("parent", "child"),
                name="inventory_repackmapping_parent_child_uq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.parent_id} -> {self.child_id} x {self.ratio}"


class OwnerContribution(ImmutableRecord):
    """Owner-funded money on one receiving record, with its unapplied remainder (§1, PRD §6.3).

    Recording it does not settle anything (PRD §6.3); each settlement is a separate
    `SettlementApplication`. `remaining` starts equal to `amount` and only an application
    reduces it, through the settlement service.
    """

    record = models.ForeignKey(
        ReceivingRecord,
        on_delete=models.PROTECT,
        related_name="contributions",
        help_text="The receiving record the owner funded.",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, help_text="Money, 2dp, funded.")
    remaining = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp, not yet applied to a charge."
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it was recorded, UTC.")

    class Meta:
        verbose_name = "owner contribution"
        verbose_name_plural = "owner contributions"

    def __str__(self) -> str:
        return f"contribution {self.amount} ({self.remaining} left)"


class SettlementApplication(ImmutableRecord):
    """One explicit application of a contribution against the owner charge balance (§1, PRD §6.4).

    Immutable once written; `(contribution, at)` is unique so one instant cannot carry two
    applications that a retry could have produced.
    """

    contribution = models.ForeignKey(
        OwnerContribution,
        on_delete=models.PROTECT,
        related_name="applications",
        help_text="The contribution being applied.",
    )
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp, applied by this settlement."
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The signed-in account that applied the settlement.",
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it was applied, UTC.")

    class Meta:
        verbose_name = "settlement application"
        verbose_name_plural = "settlement applications"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=("contribution", "at"),
                name="inventory_settlementapplication_contribution_at_uq",
            ),
        ]

    def __str__(self) -> str:
        return f"settlement {self.amount} of contribution {self.contribution_id}"


class InventoryAuditEntry(AuditBase):
    """One immutable line of product-master and category history (§1; README §7, PRD §1.3).

    `AuditBase` supplies actor, timestamp, action, changed field, old/new text and reason — one
    row per changed field. This table adds the `PROTECT` subject FK to `Product`, so a product
    with history cannot be hard-deleted behind its trail; archiving is the retirement path. The
    subject is a reference to this app's own model, not an import of anybody else's.
    """

    subject = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The product this entry is about.",
    )
