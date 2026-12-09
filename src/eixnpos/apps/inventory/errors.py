"""The Inventory domain's stable refusals (docs/spec/inventory.md §2, §3, §4; PRD §1, §3.5).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Input rules — a missing name, a negative price, a malformed source pair — are DRF
`ValidationError`s from `inventory.validation` and answer ``400``. The builders here are state
rules: a stale optimistic-locking token is ``409`` (state moved underneath the caller), a
duplicate category name is ``409``, and a stock refusal is ``422`` — nothing the caller typed is
invalid, the world is not in the shape the operation needed.

Codes are API surface: snake_case, stable, never reused for a different rule.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import status

from eixnpos.core.errors import BusinessRule

INSUFFICIENT_STOCK = "insufficient_stock"
VERSION_CONFLICT = "version_conflict"
PRODUCT_ALREADY_ARCHIVED = "product_already_archived"
PRODUCT_NOT_ARCHIVED = "product_not_archived"
PRODUCT_IN_STOCK = "product_in_stock"
PRODUCT_ARCHIVED = "product_archived"
PRODUCT_NOT_STOCKED = "product_not_stocked"
PASS_THROUGH_REQUIRES_NON_STOCK = "pass_through_requires_non_stock"
SKU_CONFLICT = "sku_conflict"
CATEGORY_EXISTS = "category_exists"
CATEGORY_ALREADY_ARCHIVED = "category_already_archived"
CATEGORY_ARCHIVED = "category_archived"
UNKNOWN_TAX_CATEGORY = "unknown_tax_category"
REPACK_MAPPING_EXISTS = "repack_mapping_exists"
REPACK_CHILD_ALREADY_MAPPED = "repack_child_already_mapped"
REPACK_CYCLE = "repack_cycle"
REPACK_MAPPING_NOT_FOUND = "repack_mapping_not_found"
REPACK_NO_MAPPING = "repack_no_mapping"
REPACK_ZERO_QUANTITY = "repack_zero_quantity"
REPACK_QTY_TOO_SMALL = "repack_qty_too_small"


def insufficient_stock(product: Any, requested: Decimal, available: Decimal) -> BusinessRule:
    """422: the FIFO layers cannot cover the quantity, and nothing has been written (§3).

    The product and the shortfall are both in the message and in ``fields`` — the till has to
    name what ran out, and the shortfall is the number the operator acts on (README §6's example
    envelope for this code).
    """
    shortfall = requested - available
    label = f"{product.sku} {product.name}"
    return BusinessRule(
        INSUFFICIENT_STOCK,
        f"{label} has {available} on hand; {shortfall} short of the {requested} requested.",
        fields={
            "product_id": product.pk,
            "qty": str(requested),
            "on_hand_qty": str(available),
            "shortfall": str(shortfall),
        },
    )


class StockBelowZero(BusinessRule):
    """422: a guarded on-hand update matched no row because the product would go negative (A3).

    A subclass rather than a builder because the adjustment post collects these as *blockers*
    and needs the figures on the exception, not only in the message: it answers
    ``422 adjustment_blocked`` with ``details.lines[]`` after trying every line
    (docs/spec/inventory-adjustments.md §4).
    """

    def __init__(self, product: Any, delta: Decimal) -> None:
        self.product_id = product.pk
        self.on_hand_qty = product.on_hand_qty
        self.delta = delta
        super().__init__(
            INSUFFICIENT_STOCK,
            f"{product.sku} {product.name} has {product.on_hand_qty} on hand; cannot apply "
            f"{delta}.",
            fields={
                "product_id": product.pk,
                "on_hand_qty": str(product.on_hand_qty),
                "delta": str(delta),
            },
        )


def version_conflict() -> BusinessRule:
    """409: the edit form was opened before another save changed the same product (PRD §7)."""
    return BusinessRule(
        VERSION_CONFLICT,
        "This product was updated by someone else — reload and retry.",
        status_code=status.HTTP_409_CONFLICT,
    )


def product_already_archived() -> BusinessRule:
    """422: archiving an archived product is rejected, not a silent no-op (PRD §1.4)."""
    return BusinessRule(PRODUCT_ALREADY_ARCHIVED, "This product is already archived.")


def product_not_archived() -> BusinessRule:
    """422: restoring an active product is rejected, not a silent no-op (PRD §1.4)."""
    return BusinessRule(PRODUCT_NOT_ARCHIVED, "This product is not archived.")


def product_in_stock(on_hand_qty: Decimal) -> BusinessRule:
    """422: a product holding stock cannot become non-stock; its layers would be orphaned."""
    return BusinessRule(
        PRODUCT_IN_STOCK,
        f"This product still has {on_hand_qty} on hand; it cannot become non-stock.",
        fields={"on_hand_qty": str(on_hand_qty)},
    )


def product_archived(product: Any) -> BusinessRule:
    """422: an archived product cannot be received or given opening stock (PRD §1.4, §2.8).

    Archived products stay resolvable on the records that already name them — receiving lines,
    layers and movements — but they are out of every flow that would add stock to them. The SKU
    and name are in the message because the operator has to find the row in the catalogue.
    """
    return BusinessRule(
        PRODUCT_ARCHIVED,
        f"{product.sku} {product.name} is archived; restore it before adding stock.",
    )


def product_not_stocked(product: Any) -> BusinessRule:
    """422: only a stocked product has layers and on-hand, so it cannot receive stock (PRD §2.4).

    A service or token has no inventory to add to; the refusal names the row rather than leaving
    the operator to guess why the product picker accepted it.
    """
    return BusinessRule(
        PRODUCT_NOT_STOCKED,
        f"{product.sku} {product.name} is not a stocked product; it cannot hold stock.",
    )


def pass_through_requires_non_stock() -> BusinessRule:
    """422: the pass-through token flag is meaningful only on a non-stock product (PRD §1.1)."""
    return BusinessRule(
        PASS_THROUGH_REQUIRES_NON_STOCK,
        "Only a non-stock product can be a pass-through token.",
        fields={"is_pass_through": "Only a non-stock product can be a pass-through token."},
    )


def sku_conflict() -> BusinessRule:
    """409: the unique SKU index refused an insert; a generated code collided (§2)."""
    return BusinessRule(
        SKU_CONFLICT,
        "A product with this generated SKU already exists — retry the create.",
        status_code=status.HTTP_409_CONFLICT,
    )


def category_exists(name: str) -> BusinessRule:
    """409: the category name is already taken (PRD §1.6)."""
    return BusinessRule(
        CATEGORY_EXISTS,
        "A category with this name already exists.",
        fields={"existing": {"name": name}},
        status_code=status.HTTP_409_CONFLICT,
    )


def category_already_archived() -> BusinessRule:
    """422: archiving an archived category is rejected (PRD §1.6)."""
    return BusinessRule(CATEGORY_ALREADY_ARCHIVED, "This category is already archived.")


def category_archived(name: str) -> BusinessRule:
    """422: an archived category cannot take new products; restore is a display change only."""
    return BusinessRule(
        CATEGORY_ARCHIVED,
        f"The category {name} is archived; choose an active one.",
    )


def unknown_tax_category() -> BusinessRule:
    """422: the tax category the create/edit named does not exist (PRD §1.2)."""
    return BusinessRule(
        UNKNOWN_TAX_CATEGORY,
        "Select a tax category that exists.",
        fields={"tax_category": "Select a tax category that exists."},
    )


# --------------------------------------------------------------------------------------- repack


def _label(product: Any) -> str:
    """`SKU NAME`, the way every refusal names a product so the operator can find the row."""
    return f"{product.sku} {product.name}"


def repack_mapping_exists(parent: Any, child: Any) -> BusinessRule:
    """409: this parent and child are already mapped; one row per pair (spec §1, PRD §4.2)."""
    return BusinessRule(
        REPACK_MAPPING_EXISTS,
        f"{_label(parent)} is already mapped to {_label(child)}.",
        status_code=status.HTTP_409_CONFLICT,
    )


def repack_child_already_mapped(child: Any, current_parent: Any) -> BusinessRule:
    """422: a child has at most one parent in v1, checked under the child's row lock (PRD §4.2)."""
    return BusinessRule(
        REPACK_CHILD_ALREADY_MAPPED,
        f"{_label(child)} is already mapped as the child of {_label(current_parent)}.",
        fields={"child_id": child.pk, "parent_id": current_parent.pk},
    )


def repack_cycle(parent: Any, child: Any) -> BusinessRule:
    """422: the new edge would close a loop, which v1 forbids even though chains are allowed."""
    return BusinessRule(
        REPACK_CYCLE,
        f"Mapping {_label(parent)} to {_label(child)} would create a repack cycle.",
        fields={"parent_id": parent.pk, "child_id": child.pk},
    )


def repack_mapping_not_found() -> BusinessRule:
    """404: the mapping an execution named is not in the table."""
    return BusinessRule(
        REPACK_MAPPING_NOT_FOUND,
        "That repack mapping does not exist.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def repack_no_mapping(product: Any | None = None) -> BusinessRule:
    """422: a parent may not be repacked until it is mapped to a child (PRD §4.2)."""
    subject = "This product has" if product is not None else "Choose a product that has"
    return BusinessRule(
        REPACK_NO_MAPPING,
        f"{subject} no repack mapping; define one before repacking.",
    )


def repack_zero_quantity() -> BusinessRule:
    """422: a zero quantity moves nothing, so the preview reports it and Confirm stays disabled."""
    return BusinessRule(REPACK_ZERO_QUANTITY, "Enter a quantity greater than zero.")


def repack_qty_too_small(ratio: Decimal) -> BusinessRule:
    """422: the ratio turns the quantity into less than 0.001 of the other side (3dp stock)."""
    return BusinessRule(
        REPACK_QTY_TOO_SMALL,
        f"A ratio of {ratio} produces less than 0.001 of the other product at this quantity.",
        fields={"ratio": str(ratio)},
    )


class OpeningStockImportError(ValueError):
    """One opening-stock CSV row cannot be imported; the command renders it as a refusal.

    Not a `BusinessRule`: the importer runs from `manage.py`, not an endpoint, and the operator
    editing a spreadsheet needs the row number, which an API envelope has no place for. `row` is
    the 1-based data row (the header is line 1); `field` is the column at fault when there is one.
    """

    def __init__(self, row: int, message: str, field: str | None = None) -> None:
        self.row = row
        self.field = field
        self.message = message
        super().__init__(f"row {row}: {message}")


__all__ = [
    "CATEGORY_ALREADY_ARCHIVED",
    "CATEGORY_ARCHIVED",
    "CATEGORY_EXISTS",
    "INSUFFICIENT_STOCK",
    "PASS_THROUGH_REQUIRES_NON_STOCK",
    "PRODUCT_ALREADY_ARCHIVED",
    "PRODUCT_ARCHIVED",
    "PRODUCT_IN_STOCK",
    "PRODUCT_NOT_ARCHIVED",
    "PRODUCT_NOT_STOCKED",
    "REPACK_CHILD_ALREADY_MAPPED",
    "REPACK_CYCLE",
    "REPACK_MAPPING_EXISTS",
    "REPACK_MAPPING_NOT_FOUND",
    "REPACK_NO_MAPPING",
    "REPACK_QTY_TOO_SMALL",
    "REPACK_ZERO_QUANTITY",
    "SKU_CONFLICT",
    "UNKNOWN_TAX_CATEGORY",
    "VERSION_CONFLICT",
    "OpeningStockImportError",
    "StockBelowZero",
    "category_already_archived",
    "category_archived",
    "category_exists",
    "insufficient_stock",
    "pass_through_requires_non_stock",
    "product_already_archived",
    "product_archived",
    "product_in_stock",
    "product_not_archived",
    "product_not_stocked",
    "repack_child_already_mapped",
    "repack_cycle",
    "repack_mapping_exists",
    "repack_mapping_not_found",
    "repack_no_mapping",
    "repack_qty_too_small",
    "repack_zero_quantity",
    "sku_conflict",
    "unknown_tax_category",
    "version_conflict",
]
