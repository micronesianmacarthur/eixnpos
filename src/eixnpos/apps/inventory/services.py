"""The Inventory kernel: the SKU rule, FIFO consumption/restore and the catalogue services.

§2 and §3 of docs/spec/inventory.md put every rule about a product's code, a cost layer and a
stock movement here; the catalogue lifecycle (§1's mutable Product and Category) is here too.
Views check the caller's role and shape a response; they never decide what a valid SKU is, which
layer a sale takes, or whether a product may be archived. That split is what lets a script or a
test receive the same refusal as the screen (AGENTS.md §2).

What this module imports is the coupling budget of docs/spec/README.md §2.1 and nothing more:

- this app's own `models` and the shared kernel (`eixnpos.core.money`, `core.pagination`);
- `app_settings.services` for the seeded tax band, **function-locally**. App Settings imports its
  own models at module level, and the §9 "Coupling" row is that importing this module loads no
  other app's models — so the read is a call, not an import edge at load time.

Reads other apps consume return dataclasses, never a model of this app: a sale gets a `ProductDTO`
or a `MovementDTO`, and `suppliers.services.active_product_count` late-imports
`active_product_count_for_supplier` exactly as its own module documents.

Two things the spec's shorthand leaves to this implementation, both stated where they live:

- a `StockMovement` carries `operator` (§1's ledger, NOT NULL), so the three stock writers take
  the acting account as their last argument. Every caller — a sale, a void, a repack, an
  adjustment — already holds that account; a movement with no attribution is not a movement.
- `apply_stock_delta` is the guarded `UPDATE … WHERE on_hand_qty + :delta >= 0` of
  inventory-adjustments §4 (decision A3): the one statement that moves the denormalised quantity
  under the floor check. A **gain** also writes its single movement at the stated cost; a
  **loss** writes none there, because `consume_fifo` records one movement per layer consumed.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, NamedTuple

from django.db import IntegrityError, transaction
from django.db.models import DecimalField, F, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.core.money import quantize_money, quantize_quantity
from eixnpos.core.pagination import DEFAULT_PAGE_SIZE, paginate

from . import errors, validation
from .models import (
    Category,
    FifoLayer,
    InventoryAuditEntry,
    Product,
    StockMovement,
)

#: The fields a create may write. Stock and lifecycle are not among them: `on_hand_qty` comes
#: from receiving/opening stock, and `is_active` changes only through archive and restore.
_CREATE_FIELDS = frozenset(
    {
        "name",
        "kind",
        "is_pass_through",
        "category",
        "supplier",
        "tax_category",
        "cost_price",
        "retail_price",
        "min_stock_level",
    }
)

#: An edit adds the optional reason copied onto each changed field's audit row (PRD §5).
_UPDATE_FIELDS = _CREATE_FIELDS | {"reason"}

#: The SKU's alphabet: a "consonant" is a letter that is not one of these (PRD §1.5).
_VOWELS = frozenset("AEIOU")

#: The width `Product.sku` allows. A temporary value fits so the insert can learn its id.
_PENDING_PREFIX = "pending-"


# --------------------------------------------------------------------------------------- reads


@dataclass(frozen=True, slots=True)
class ProductDTO:
    """A product as another app reads it: identity, pricing and current stock, no model import.

    `category_name` is resolved here so a caller that only holds the FK id can render the row;
    `tax_category_id` is the reference Sales snapshots the rate from. Money is `Decimal` at 2dp,
    quantities at 3dp — serializers decide presentation (README §3).
    """

    id: int
    sku: str
    name: str
    kind: str
    is_pass_through: bool
    category_id: int | None
    category_name: str | None
    supplier_id: int | None
    tax_category_id: int
    cost_price: Decimal | None
    retail_price: Decimal | None
    min_stock_level: Decimal | None
    on_hand_qty: Decimal
    is_active: bool
    version: int


@dataclass(frozen=True, slots=True)
class MovementDTO:
    """One ledger line as the product-detail screen and the dashboard read it (PRD §3.4)."""

    id: int
    at: datetime
    qty_delta: Decimal
    source_type: str
    source_id: int | None
    unit_cost: Decimal | None
    on_hand_after: Decimal
    operator_id: int
    note: str | None


@dataclass(frozen=True, slots=True)
class FifoValuation:
    """What is left in a product's layers and what it is worth, oldest cost included (§3)."""

    product_id: int
    sku: str
    qty: Decimal
    value: Decimal


def get_product(product_id: int | Product) -> ProductDTO:
    """One product as a DTO. A missing id is the model's own `DoesNotExist` (README §6)."""
    product = Product.objects.select_related("category").get(pk=_pk(product_id))
    return _product_dto(product)


def low_stock() -> list[ProductDTO]:
    """The authoritative low-stock list every screen and the dashboard count (PRD §1.7).

    Low stock is a **stocked, active** product with a positive minimum whose on-hand has reached
    it: `min_stock_level > 0 AND on_hand_qty <= min_stock_level`. Archived products are excluded
    — they cannot be received, so alerting on one every day would train the operator to ignore
    the list. Non-stock products carry no stock and never appear.
    """
    rows = (
        Product.objects.filter(
            kind=Product.Kind.STOCKED,
            is_active=True,
            min_stock_level__gt=0,
            on_hand_qty__lte=F("min_stock_level"),
        )
        .select_related("category")
        .order_by("name", "pk")
    )
    return [_product_dto(row) for row in rows]


def product_movements(product_id: int | Product, page: int = 1) -> dict[str, Any]:
    """One page of a product's movement ledger, newest first (spec §7, README §6).

    The shape is the one every list endpoint shares — ``{count, page, page_size, pages,
    results}`` — because the product detail screen and the movement report must not each learn a
    different pager. `results` holds `MovementDTO`s, not this app's models.
    """
    page_number = validation.clean_page(page)
    rows = StockMovement.objects.filter(product_id=_pk(product_id)).order_by("-at", "-pk")
    return paginate(
        rows,
        page=page_number,
        page_size=DEFAULT_PAGE_SIZE,
        serialize=_movement_dto,
    )


def fifo_valuation(product_id: int | Product | None = None) -> list[FifoValuation]:
    """Remaining layer quantity and value per product, or for one product (§3, PRD §3.1).

    Value is `Σ qty_remaining x unit_cost` at the 2dp money boundary. A product with no layer
    left is simply absent: zero stock is the absence of value, not a row of nothing.
    """
    layers = FifoLayer.objects.filter(qty_remaining__gt=0)
    if product_id is not None:
        layers = layers.filter(product_id=_pk(product_id))
    rows = (
        layers.values("product_id", "product__sku")
        .annotate(
            qty=Sum("qty_remaining"),
            value=Sum(
                F("qty_remaining") * F("unit_cost"),
                output_field=DecimalField(max_digits=20, decimal_places=6),
            ),
        )
        .order_by("product_id")
    )
    return [
        FifoValuation(
            product_id=row["product_id"],
            sku=row["product__sku"],
            qty=quantize_quantity(row["qty"]),
            value=quantize_money(row["value"]),
        )
        for row in rows
    ]


def active_product_count_for_supplier(supplier_id: int) -> int:
    """Active products defaulting to this supplier — the read `suppliers.services` relays.

    Archived products are not counted: the supplier archive warning asks what a manager would
    lose by retiring the vendor, and history does not count (PRD §1.4).
    """
    return Product.objects.filter(supplier_id=supplier_id, is_active=True).count()


# ----------------------------------------------------------------------------------------- SKU


def sku(product_id: int, category_name: str | None) -> str:
    """The one SKU rule (§2; PRD §1.5): first letter + next two consonants + ``-`` + the id.

    ``BEVERAGES`` → ``bvr-0042``; ``OIL`` → ``olx-0042`` (one consonant, one ``X``); ``B`` →
    ``bxx-0042``. The 4-digit id is unique, so the code is deterministic with no uniqueness
    retry until ids pass 9 999 — then the number widens rather than truncating, and a test pins
    that (§2).

    `category_name` is the category's stored name, or the product name when it has no category
    (PRD §1.5). A source with no letter at all is the PRD's `gen` fallback. Only letters count as
    consonants: the spec's list comprehension as written would treat a space or a digit as one,
    and PRD §1.5 says "consonants", so the alphabetic filter is the PRD's word.
    """
    source = "" if category_name is None else str(category_name).strip().upper()
    letters = [character for character in source if character.isalpha()]
    if not letters:
        return f"gen-{product_id:04d}"
    first = letters[0]
    two = "".join(character for character in letters[1:] if character not in _VOWELS)[:2]
    return f"{first}{two.ljust(2, 'X')}-{product_id:04d}".lower()


# ----------------------------------------------------------------------------------- catalogue


def create_product(actor: Any, data: Mapping[str, Any]) -> Product:
    """Insert an active product, assign its SKU once and audit the create (PRD §1.3, §1.5).

    The SKU is derived from the row's own id, so the insert writes a temporary unique value,
    learns the id it was given, and rewrites the column — all inside one transaction, which is
    the only moment the code is assignable. ``tax_category`` defaults to the seeded ``STANDARD``
    band (PRD §1.2). Cost, retail and minimum are optional: PRD §1.3 lets a non-stock item and a
    child product awaiting a mapping be created without prices.
    """
    _assert_fields(data, _CREATE_FIELDS)
    values = _clean_product(data)
    if values["is_pass_through"] and values["kind"] != Product.Kind.NON_STOCK:
        raise errors.pass_through_requires_non_stock()
    with transaction.atomic():
        product = Product(sku=_pending_sku(), **values)
        try:
            with transaction.atomic():
                product.save()
        except IntegrityError:
            # The SKU column is unique; the temporary value colliding means a retry of the same
            # insert rather than bad input, so the client is told to retry, not to fix a field.
            raise errors.sku_conflict() from None
        source_name = values["category"].name if values["category"] else values["name"]
        product.sku = sku(product.pk, source_name)
        product.save(update_fields=["sku"])
        InventoryAuditEntry.record(actor, "created", product)
    return product


def update_product(
    actor: Any,
    product: Product | ProductDTO | int,
    data: Mapping[str, Any],
    expected_version: int,
) -> Product:
    """Edit the product master under optimistic locking, one audit row per changed field.

    The row is locked and `expected_version` is compared with the stored one (PRD §1.3): a stale
    form is ``409 version_conflict`` rather than a silent overwrite (PRD §7). Only changed fields
    are written and audited. SKU is never editable (PRD §1.5), and a stocked product holding
    quantity cannot become non-stock — its layers and on-hand would be orphaned (PRD §3.5).
    """
    version = validation.clean_expected_version(expected_version)
    _assert_fields(data, _UPDATE_FIELDS)
    reason = validation.clean_edit_reason(data.get("reason"))
    pk = _pk(product)

    with transaction.atomic():
        locked = Product.objects.select_for_update().select_related("category").get(pk=pk)
        if locked.version != version:
            raise errors.version_conflict()

        changes: dict[str, tuple[Any, Any]] = {}
        _change_name(locked, data, changes)
        _change_kind(locked, data, changes)
        _change_flag(locked, data, changes)
        _change_category(locked, data, changes)
        _change_supplier(locked, data, changes)
        _change_tax_category(locked, data, changes)
        for field in ("cost_price", "retail_price"):
            _change_money(locked, data, field, changes)
        _change_quantity(locked, data, "min_stock_level", changes)

        if locked.is_pass_through and locked.kind != Product.Kind.NON_STOCK:
            raise errors.pass_through_requires_non_stock()

        if not changes:
            return locked

        locked.version += 1
        locked.save(update_fields=[*changes, "version"])
        InventoryAuditEntry.record(actor, "updated", locked, changes, reason=reason)
    return locked


def archive_product(actor: Any, product: Product | ProductDTO | int, reason: str | None) -> Product:
    """Archive a product, never delete it, with a reason on its audit row (PRD §1.4, §5).

    Archived products stay resolvable by every posted record that names them; they disappear
    from picking, receiving and low-stock lists. Archiving an already-archived product is the
    PRD's rejection, not a no-op, and the row lock serialises this with a concurrent edit.
    """
    reason = validation.clean_reason(reason, action="archive")
    pk = _pk(product)
    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=pk)
        if not locked.is_active:
            raise errors.product_already_archived()
        locked.is_active = False
        locked.version += 1
        locked.save(update_fields=["is_active", "version"])
        InventoryAuditEntry.record(actor, "archived", locked, reason=reason)
    return locked


def restore_product(actor: Any, product: Product | ProductDTO | int, reason: str | None) -> Product:
    """Reactivate an archived product with a reason (PRD §1.4, §5).

    Restoring an active product is the PRD's rejection, not a silent no-op. The SKU is untouched:
    it was assigned once and history already refers to it (PRD §1.6).
    """
    reason = validation.clean_reason(reason, action="restore")
    pk = _pk(product)
    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=pk)
        if locked.is_active:
            raise errors.product_not_archived()
        locked.is_active = True
        locked.version += 1
        locked.save(update_fields=["is_active", "version"])
        InventoryAuditEntry.record(actor, "restored", locked, reason=reason)
    return locked


# ---------------------------------------------------------------------------------- categories


def create_category(name: Any) -> Category:
    """Create a category, uppercased by the model, refusing a duplicate name (PRD §1.6).

    A category has no audit table of its own — `InventoryAuditEntry`'s subject is a product — so
    there is no actor to record; the name and its uniqueness are the whole rule.
    """
    cleaned = validation.clean_category_name(name)
    with transaction.atomic():
        if Category.objects.filter(name__iexact=cleaned).exists():
            raise errors.category_exists(cleaned)
        try:
            with transaction.atomic():
                return Category.objects.create(name=cleaned)
        except IntegrityError:
            # Two creates raced past the friendly check; the unique index is the arbiter.
            raise errors.category_exists(cleaned) from None


def rename_category(category: Category | int, name: Any) -> Category:
    """Rename a category. Existing SKUs keep the letters they were minted with (PRD §1.6).

    The rename is a display change only: a produced SKU embeds the *old* name's consonants and
    is never rewritten (§2), so this service touches no product.
    """
    cleaned = validation.clean_category_name(name)
    pk = _pk(category)
    with transaction.atomic():
        locked = Category.objects.select_for_update().get(pk=pk)
        if locked.name == cleaned.upper():
            return locked
        other = Category.objects.filter(name__iexact=cleaned).exclude(pk=locked.pk).first()
        if other is not None:
            raise errors.category_exists(other.name)
        locked.name = cleaned
        try:
            with transaction.atomic():
                locked.save(update_fields=["name"])
        except IntegrityError:
            raise errors.category_exists(cleaned) from None
    return locked


def archive_category(category: Category | int) -> Category:
    """Archive a category, never delete it (spec §7: archive only; PRD §1.6).

    Archived categories stay resolvable by the products that reference them; they are refused as
    the category of a *new* product. Archiving an archived category is rejected, not a no-op.
    """
    pk = _pk(category)
    with transaction.atomic():
        locked = Category.objects.select_for_update().get(pk=pk)
        if locked.is_archived:
            raise errors.category_already_archived()
        locked.is_archived = True
        locked.save(update_fields=["is_archived"])
    return locked


# ------------------------------------------------------------------------------ stock: consume


class ConsumedLayer(NamedTuple):
    """One layer's contribution to a consumption: the id, the quantity and the frozen cost.

    A `NamedTuple`, so a caller that only needs the total cost can unpack it as the spec writes
    it — `[(layer_id, qty, unit_cost)]` (§3) — while a reader sees named fields.
    """

    layer_id: int
    qty: Decimal
    unit_cost: Decimal


def consume_fifo(
    product_id: int | Product,
    qty: Any,
    source: tuple[str, int | None],
    operator: Any,
) -> list[ConsumedLayer]:
    """Take ``qty`` from the oldest layers first, or refuse before writing anything (§3).

    The lock is on the layers, not the product: `SELECT … FOR UPDATE` over ``qty_remaining > 0``
    ordered by ``(received_at, id)`` makes two concurrent consumers of one product serialise, so
    the same unit cannot be allocated twice (the §9 "Concurrency" row). The shortfall is totalled
    **before** the first write and raises `insufficient_stock`, naming the product and the
    shortfall — a rolled-back transaction would write nothing anyway, but a caller that catches
    the refusal must not find a half-consumed product.

    Each consumed layer writes one movement (decision: one per layer, so the ledger links layer to
    movement) and `on_hand_qty` falls by ``qty``. The ``operator`` is the movement's required
    attribution (§1); ``source`` is the caller's `(source_type, source_id)` document pair.
    """
    wanted = validation.clean_positive_quantity(qty)
    source_type, source_id = validation.clean_source(source)
    pk = _pk(product_id)

    with transaction.atomic():
        # The product row is locked for the duration: `on_hand_after` on each movement must be
        # the figure this transaction produced, not a value another writer moved underneath it.
        product = Product.objects.select_for_update().get(pk=pk)
        layers = list(
            FifoLayer.objects.select_for_update()
            .filter(product_id=product.pk, qty_remaining__gt=0)
            .order_by("received_at", "pk")
        )
        available = sum((layer.qty_remaining for layer in layers), Decimal("0"))
        if available < wanted:
            raise errors.insufficient_stock(product, wanted, available)

        plan: list[tuple[FifoLayer, Decimal]] = []
        needed = wanted
        for layer in layers:
            if needed <= 0:
                break
            take = min(layer.qty_remaining, needed)
            plan.append((layer, take))
            needed -= take

        on_hand = product.on_hand_qty
        consumed: list[ConsumedLayer] = []
        for layer, take in plan:
            layer.qty_remaining -= take
            layer.save(update_fields=["qty_remaining"])
            on_hand -= take
            StockMovement.objects.create(
                product=product,
                qty_delta=-take,
                source_type=source_type,
                source_id=source_id,
                unit_cost=layer.unit_cost,
                on_hand_after=on_hand,
                operator=operator,
            )
            consumed.append(ConsumedLayer(layer.pk, take, layer.unit_cost))

        Product.objects.filter(pk=product.pk).update(on_hand_qty=F("on_hand_qty") - wanted)
    return consumed


# ------------------------------------------------------------------------------- stock: restore


def restore_stock(
    product_id: int | Product,
    qty: Any,
    unit_cost: Any,
    source: tuple[str, int | None],
    operator: Any,
) -> FifoLayer:
    """Put stock back as a **new** layer at the captured cost (decision I3, PRD §3.2).

    A void or a return restores the quantity it took at the exact unit cost the sale line
    captured. The old layer may already have been consumed downstream, so re-incrementing it
    would invent stock that has since been sold; a new layer at the supplied cost is the only
    honest record. One movement and an on-hand increment accompany it.
    """
    quantity = validation.clean_positive_quantity(qty)
    cost = validation.clean_money(unit_cost, "unit_cost", required=True)
    source_type, source_id = validation.clean_source(source)
    pk = _pk(product_id)

    with transaction.atomic():
        product = Product.objects.select_for_update().get(pk=pk)
        layer = FifoLayer.objects.create(
            product=product,
            qty_received=quantity,
            qty_remaining=quantity,
            unit_cost=cost,
            received_at=timezone.now(),
            source_type=source_type,
            source_id=source_id,
        )
        on_hand = product.on_hand_qty + quantity
        StockMovement.objects.create(
            product=product,
            qty_delta=quantity,
            source_type=source_type,
            source_id=source_id,
            unit_cost=cost,
            on_hand_after=on_hand,
            operator=operator,
        )
        Product.objects.filter(pk=product.pk).update(on_hand_qty=F("on_hand_qty") + quantity)
    return layer


# -------------------------------------------------------------------------- stock: guarded delta


def apply_stock_delta(
    product_id: int | Product,
    delta: Any,
    source: tuple[str, int | None],
    unit_cost: Any = None,
    *,
    operator: Any,
) -> Product:
    """Move on-hand by ``delta`` with the floor check and the write in one statement (A3).

    The guard is the compare-and-set of inventory-adjustments §4::

        UPDATE product SET on_hand_qty = on_hand_qty + :delta, version = version + 1
         WHERE id = :id AND on_hand_qty + :delta >= 0;

    so the check cannot race a concurrent sale's decrement and cannot deadlock against the
    `FifoLayer` locks `consume_fifo` takes. A zero-row update is `errors.StockBelowZero` carrying
    the product, the on-hand it saw and the delta — the adjustment post collects those as one
    blocked line rather than aborting on the first (its §4).

    A **gain** writes its one movement here at ``unit_cost``; a **loss** writes none, because
    `consume_fifo` records one movement per layer it consumed. This function never creates a
    layer: that is the caller's (the adjustment's positive line), so stock cannot be invented by
    a quantity update.
    """
    amount = validation.clean_signed_quantity(delta)
    source_type, source_id = validation.clean_source(source)
    pk = _pk(product_id)

    with transaction.atomic():
        if amount == 0:
            # A zero delta is a no-op, not a version bump: the adjustment skips such lines.
            return Product.objects.get(pk=pk)

        if amount < 0:
            updated = Product.objects.filter(pk=pk, on_hand_qty__gte=-amount).update(
                on_hand_qty=F("on_hand_qty") + amount,
                version=F("version") + 1,
            )
            if not updated:
                # A missing product raises its own DoesNotExist here; an existing one that
                # failed the floor is the documented blocker.
                product = Product.objects.get(pk=pk)
                raise errors.StockBelowZero(product, amount)
            return Product.objects.get(pk=pk)

        updated = Product.objects.filter(pk=pk).update(
            on_hand_qty=F("on_hand_qty") + amount,
            version=F("version") + 1,
        )
        if not updated:
            raise Product.DoesNotExist(f"Product {pk} no longer exists")
        product = Product.objects.get(pk=pk)

        cost = validation.clean_money(unit_cost, "unit_cost", required=False)
        StockMovement.objects.create(
            product=product,
            qty_delta=amount,
            source_type=source_type,
            source_id=source_id,
            unit_cost=cost,
            on_hand_after=product.on_hand_qty,
            operator=operator,
        )
    return product


# ------------------------------------------------------------------------------------ internals


def _pending_sku() -> str:
    """A unique placeholder that fits ``Product.sku`` until the insert yields the real id."""
    return f"{_PENDING_PREFIX}{uuid.uuid4().hex}"[:32]


def _product_dto(product: Product) -> ProductDTO:
    return ProductDTO(
        id=product.pk,
        sku=product.sku,
        name=product.name,
        kind=product.kind,
        is_pass_through=product.is_pass_through,
        category_id=product.category_id,
        category_name=product.category.name if product.category_id else None,
        supplier_id=product.supplier_id,
        tax_category_id=product.tax_category_id,
        cost_price=product.cost_price,
        retail_price=product.retail_price,
        min_stock_level=product.min_stock_level,
        on_hand_qty=product.on_hand_qty,
        is_active=product.is_active,
        version=product.version,
    )


def _movement_dto(movement: StockMovement) -> MovementDTO:
    return MovementDTO(
        id=movement.pk,
        at=movement.at,
        qty_delta=movement.qty_delta,
        source_type=movement.source_type,
        source_id=movement.source_id,
        unit_cost=movement.unit_cost,
        on_hand_after=movement.on_hand_after,
        operator_id=movement.operator_id,
        note=movement.note,
    )


def _pk(target: Any) -> int:
    """The id of a model instance or a DTO, or an int passed straight through."""
    if isinstance(target, int) and not isinstance(target, bool):
        return target
    pk = getattr(target, "pk", None)
    if pk is None:
        pk = target.id
    return int(pk)


def _clean_product(data: Mapping[str, Any]) -> dict[str, Any]:
    """Clean every writable catalogue field for a create (an edit cleans only what it submits)."""
    values: dict[str, Any] = {
        "name": validation.clean_name(data.get("name")),
        "kind": validation.clean_kind(data.get("kind")),
        "is_pass_through": validation.clean_flag(data.get("is_pass_through"), "is_pass_through"),
        "category": _resolve_category(data.get("category")),
        "supplier_id": _resolve_supplier_id(data.get("supplier")),
        "tax_category_id": _resolve_tax_category(data.get("tax_category")),
    }
    for field in ("cost_price", "retail_price"):
        values[field] = validation.clean_money(data.get(field), field, required=False)
    values["min_stock_level"] = validation.clean_quantity(
        data.get("min_stock_level"), "min_stock_level", required=False
    )
    return values


def _resolve_category(value: Any, *, current_id: int | None = None) -> Category | None:
    """The category a payload names, or `None`; an archived one cannot take a new product."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    raw = getattr(value, "pk", value)
    try:
        pk = int(raw)
    except TypeError, ValueError:
        raise _field_error("category", "Select a category that exists.") from None
    category = Category.objects.filter(pk=pk).first()
    if category is None:
        raise _field_error("category", "Select a category that exists.")
    if category.is_archived and category.pk != current_id:
        raise errors.category_archived(category.name)
    return category


def _resolve_supplier_id(value: Any) -> int | None:
    """The supplier id a payload names, or `None`.

    Suppliers are another app's table, so this cannot check that the id exists without reaching
    into it: the `PROTECT` FK is the guard, and the serializer validates the selector it offered.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    raw = getattr(value, "pk", value)
    try:
        return int(raw)
    except TypeError, ValueError:
        raise _field_error("supplier", "Select a supplier that exists.") from None


def _resolve_tax_category(value: Any) -> int:
    """Resolve a tax band by name or id, defaulting a create to the seeded `STANDARD` band.

    The read is `app_settings.services.tax_category_id`, function-local on purpose: importing
    App Settings at module level would load another app's models with this module, which
    docs/spec/inventory.md §9's "Coupling" row forbids (README §2.1 rule 1).
    """
    from eixnpos.apps.app_settings.services import tax_category_id

    raw = "STANDARD" if value is None else getattr(value, "pk", value)
    resolved = tax_category_id(raw)
    if resolved is None:
        raise errors.unknown_tax_category()
    return resolved


def _field_error(field: str, message: str) -> ValidationError:
    """A one-field DRF refusal in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


def _assert_fields(data: Mapping[str, Any], allowed: frozenset[str]) -> None:
    """Refuse a key the service does not write, instead of dropping it silently."""
    if not isinstance(data, Mapping):
        raise TypeError("data must be a mapping of field names to values")
    unknown = sorted(set(data) - allowed)
    if not unknown:
        return
    field = unknown[0]
    if field == "sku":
        raise _field_error("sku", "The SKU is generated at creation and never edited.")
    if field == "on_hand_qty":
        raise _field_error("on_hand_qty", "Stock changes through receiving and adjustments.")
    if field == "is_active":
        raise _field_error(
            "is_active", "Status cannot be edited directly; archive or restore the product."
        )
    raise _field_error(field, "This field cannot be set here.")


# The per-field change helpers keep `update_product` readable: each sets the value, records the
# audit pair when it actually moved, and never writes an unchanged column.


def _change_name(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "name" not in data:
        return
    name = validation.clean_name(data["name"]).upper()
    if name != locked.name:
        changes["name"] = (locked.name, name)
        locked.name = name


def _change_kind(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "kind" not in data:
        return
    kind = validation.clean_kind(data["kind"])
    if kind == locked.kind:
        return
    if kind == Product.Kind.NON_STOCK and locked.on_hand_qty != 0:
        raise errors.product_in_stock(locked.on_hand_qty)
    changes["kind"] = (locked.kind, kind)
    locked.kind = kind


def _change_flag(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "is_pass_through" not in data:
        return
    flag = validation.clean_flag(data["is_pass_through"], "is_pass_through")
    if flag != locked.is_pass_through:
        changes["is_pass_through"] = (locked.is_pass_through, flag)
        locked.is_pass_through = flag


def _change_category(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "category" not in data:
        return
    category = _resolve_category(data["category"], current_id=locked.category_id)
    new_id = category.pk if category is not None else None
    if new_id == locked.category_id:
        return
    old_name = locked.category.name if locked.category_id else None
    changes["category"] = (old_name, category.name if category is not None else None)
    locked.category = category


def _change_supplier(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "supplier" not in data:
        return
    supplier_id = _resolve_supplier_id(data["supplier"])
    if supplier_id != locked.supplier_id:
        changes["supplier"] = (locked.supplier_id, supplier_id)
        locked.supplier_id = supplier_id


def _change_tax_category(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "tax_category" not in data:
        return
    tax_category_id = _resolve_tax_category(data["tax_category"])
    if tax_category_id != locked.tax_category_id:
        changes["tax_category"] = (locked.tax_category_id, tax_category_id)
        locked.tax_category_id = tax_category_id


def _change_money(locked: Product, data: Mapping[str, Any], field: str, changes: dict) -> None:
    if field not in data:
        return
    value = validation.clean_money(data.get(field), field, required=False)
    if value != getattr(locked, field):
        changes[field] = (getattr(locked, field), value)
        setattr(locked, field, value)


def _change_quantity(locked: Product, data: Mapping[str, Any], field: str, changes: dict) -> None:
    if field not in data:
        return
    value = validation.clean_quantity(data.get(field), field, required=False)
    if value != getattr(locked, field):
        changes[field] = (getattr(locked, field), value)
        setattr(locked, field, value)


__all__ = [
    "ConsumedLayer",
    "FifoValuation",
    "MovementDTO",
    "ProductDTO",
    "active_product_count_for_supplier",
    "apply_stock_delta",
    "archive_category",
    "archive_product",
    "consume_fifo",
    "create_category",
    "create_product",
    "fifo_valuation",
    "get_product",
    "low_stock",
    "product_movements",
    "rename_category",
    "restore_product",
    "restore_stock",
    "sku",
    "update_product",
]
