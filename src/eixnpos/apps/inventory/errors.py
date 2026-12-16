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
SETTLEMENT_EXCEEDS_REMAINING = "settlement_exceeds_remaining"
SETTLEMENT_EXCEEDS_OWNER_BALANCE = "settlement_exceeds_owner_balance"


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


def category_exists(category_id: int, name: str) -> BusinessRule:
    """409: the category name is already taken (PRD §1.6, spec §7).

    ``existing`` is in ``error.fields`` because **+ Category**'s **Use this category** action
    needs the id, not only the message: the dialog closes and selects it without a second
    request (spec §8). The friendly pre-check and the unique-index race answer the same shape.
    """
    return BusinessRule(
        CATEGORY_EXISTS,
        "A category with this name already exists.",
        fields={"existing": {"id": category_id, "name": name}},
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


# ---------------------------------------------------------------------------------- settlement


def settlement_exceeds_remaining(amount: Decimal, remaining: Decimal) -> BusinessRule:
    """422: a settlement cannot apply more than the contribution still carries (§7, PRD §6.4).

    The contribution's own remainder is inventory's number, so the ceiling that belongs to this
    table is refused here; the owner-balance ceiling belongs to the customer row and is refused
    by `customers.services.apply_settlement_credit` under that row's lock.
    """
    return BusinessRule(
        SETTLEMENT_EXCEEDS_REMAINING,
        f"The contribution has {remaining:.2f} left unapplied; {amount:.2f} requested.",
        fields={"amount": str(amount), "remaining": str(remaining)},
    )


def settlement_exceeds_owner_balance(amount: Decimal, balance: Decimal) -> BusinessRule:
    """422: a settlement cannot apply more than the owner currently owes (§7, PRD §6.4).

    The route's early refusal and the locked refusal inside the customers service answer this
    same stable code, the way both apps already share `version_conflict`: one rule, one code,
    whichever side finds it first. The locked one is authoritative — this check exists so a
    hopeless request does not take the customer row's lock to discover it.
    """
    return BusinessRule(
        SETTLEMENT_EXCEEDS_OWNER_BALANCE,
        f"The owner charge balance is {balance:.2f}; {amount:.2f} cannot be applied.",
        fields={"amount": str(amount), "owner_charge_balance": str(balance)},
    )


# --------------------------------------------------------------------------------- adjustments

OPEN_ADJUSTMENT_EXISTS = "open_adjustment_exists"
NOT_OPEN = "not_open"
NOTHING_COUNTED = "nothing_counted"
CAUSE_REQUIRED = "cause_required"
CAUSE_DIRECTION = "cause_direction"
COST_REQUIRED = "cost_required"
OPENING_STOCK_REQUIRED = "opening_stock_required"
OPENING_STOCK_INVALID = "opening_stock_invalid"
ADJUSTMENT_BLOCKED = "adjustment_blocked"


def open_adjustment_exists(adjustment: Any) -> BusinessRule:
    """409: only one sheet may be open, and this one is (ADR 0025 §2).

    The refusal names the sheet, who started it and when, because the manager's remedy is to
    cancel that one — and the AP-visible id is what the resume link needs.
    """
    return BusinessRule(
        OPEN_ADJUSTMENT_EXISTS,
        f"An open stock adjustment already exists — started by "
        f"{adjustment.started_by.display_name} on "
        f"{adjustment.started_at.strftime('%Y-%m-%d %H:%M')} UTC. Cancel it before starting "
        "another.",
        fields={
            "adjustment_id": adjustment.pk,
            "started_by": adjustment.started_by.display_name,
            "started_at": adjustment.started_at.isoformat(),
        },
        status_code=status.HTTP_409_CONFLICT,
    )


def adjustment_not_found() -> BusinessRule:
    """404: the document the caller named is not in the table."""
    return BusinessRule(
        "not_found",
        "That stock adjustment does not exist.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def adjustment_line_not_found() -> BusinessRule:
    """404: the line the caller named is not on any sheet."""
    return BusinessRule(
        "not_found",
        "That adjustment line does not exist.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def not_open(adjustment: Any) -> BusinessRule:
    """409: a posted or cancelled sheet is final — nothing may be counted, reset or posted."""
    return BusinessRule(
        NOT_OPEN,
        f"This stock adjustment is {adjustment.state.lower()}; only an open sheet can change.",
        status_code=status.HTTP_409_CONFLICT,
        fields={"adjustment_id": adjustment.pk, "state": adjustment.state},
    )


def nothing_counted() -> BusinessRule:
    """422: an untouched sheet is not a count, so it cannot post (decision A6)."""
    return BusinessRule(
        NOTHING_COUNTED,
        "Count at least one line before posting; an untouched sheet is not a count.",
    )


def cause_required(product: Any) -> BusinessRule:
    """422: every line with a difference carries a cause code (ADR 0022 §2)."""
    return BusinessRule(
        CAUSE_REQUIRED,
        f"{_label(product)} has a difference but no cause code; give the line a cause.",
        fields={"product_id": product.pk},
    )


def cause_direction(product: Any, cause: str) -> BusinessRule:
    """422: a leaving-only cause cannot explain stock appearing (PRD §5)."""
    return BusinessRule(
        CAUSE_DIRECTION,
        f"{_label(product)} gains stock, but the cause {cause} describes stock leaving; "
        "choose COUNT ERROR or OTHER.",
        fields={"product_id": product.pk, "cause_code": cause},
    )


def cost_required(product: Any) -> BusinessRule:
    """422: found stock enters at a stated cost, never an implicit zero (ADR 0020 §4)."""
    return BusinessRule(
        COST_REQUIRED,
        f"{_label(product)} gains stock but carries no unit cost; enter the cost of the found "
        "stock.",
        fields={"product_id": product.pk},
    )


def opening_stock_required(product: Any) -> BusinessRule:
    """422: stock this ledger never held enters through Opening Stock, not a count (PRD §3)."""
    return BusinessRule(
        OPENING_STOCK_REQUIRED,
        f"{_label(product)} has no FIFO layers; stock this ledger has never held enters through "
        "Opening Stock, not through a count.",
        fields={"product_id": product.pk},
    )


class OpeningStockInvalid(BusinessRule):
    """422: the file has rows the import refuses, so nothing was written (PRD §5, decision I4).

    Carries the preview itself — `rows`, `ok_count`, `error_count` and the `new_categories` the
    file would have added — so the screen keeps the table it showed instead of losing it to a
    bare refusal, and `manage.py` can name the first bad row without validating the file a second
    time.
    """

    def __init__(
        self,
        rows: list[dict[str, Any]],
        ok_count: int,
        error_count: int,
        new_categories: list[dict[str, Any]] | None = None,
    ) -> None:
        self.rows = list(rows)
        self.ok_count = ok_count
        self.error_count = error_count
        self.new_categories = list(new_categories or [])
        super().__init__(
            OPENING_STOCK_INVALID,
            f"{error_count} of {len(self.rows)} rows cannot be imported; nothing was written.",
            fields={
                "rows": self.rows,
                "new_categories": self.new_categories,
                "ok_count": ok_count,
                "error_count": error_count,
            },
        )

    def first_refusal(self) -> tuple[int, str | None, str]:
        """The first refused row as ``(line, field, message)`` — the terminal's one-line summary."""
        for row in self.rows:
            if row["errors"]:
                first = row["errors"][0]
                return row["line"], first["field"], first["message"]
        raise RuntimeError("an opening-stock refusal without a refused row")


def opening_stock_invalid(
    rows: list[dict[str, Any]],
    ok_count: int,
    error_count: int,
    *,
    new_categories: list[dict[str, Any]] | None = None,
) -> BusinessRule:
    """422: at least one CSV row cannot be imported, so the file commits nothing (PRD §5, I4).

    `rows` is the same per-row verdict the dry run answers — row number, the columns as typed
    and the failing field of each error — so the screen keeps the preview it already showed
    instead of losing it to a bare refusal. `new_categories` is the preview's own list, carried
    so the states the file would have added stay named beside the errors. The preview and this
    refusal come from one validation pass, which is why the commit cannot fail for a reason the
    preview left out.
    """
    return OpeningStockInvalid(rows, ok_count, error_count, new_categories)


def adjustment_blocked(blockers: list[dict[str, Any]]) -> BusinessRule:
    """422: every blocker the post found, collected before any write (§4 step 5).

    The list is the ``details.lines[]`` the post's refusal carries: one entry per offending
    line, a state blocker with product, counted quantity, current on-hand and the delta that
    cannot be applied, or a rule blocker with the code the API branches on.
    """
    return BusinessRule(
        ADJUSTMENT_BLOCKED,
        "This adjustment cannot post; correct the listed lines and post again.",
        fields={"lines": list(blockers)},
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


class OpeningStockCsvError(ValueError):
    """The file as a whole is unusable: not UTF-8, wrong header, ragged rows, no data.

    A row-level refusal is `OpeningStockImportError`; this one has no row to name, because the
    fault is the file's shape. The command renders it as a `CommandError` and the import route
    answers ``400`` on its `file` field — the same detail either way.
    """


__all__ = [
    "ADJUSTMENT_BLOCKED",
    "CATEGORY_ALREADY_ARCHIVED",
    "CATEGORY_ARCHIVED",
    "CATEGORY_EXISTS",
    "CAUSE_DIRECTION",
    "CAUSE_REQUIRED",
    "COST_REQUIRED",
    "INSUFFICIENT_STOCK",
    "NOTHING_COUNTED",
    "NOT_OPEN",
    "OPENING_STOCK_INVALID",
    "OPENING_STOCK_REQUIRED",
    "OPEN_ADJUSTMENT_EXISTS",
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
    "OpeningStockCsvError",
    "OpeningStockImportError",
    "OpeningStockInvalid",
    "StockBelowZero",
    "adjustment_blocked",
    "adjustment_line_not_found",
    "adjustment_not_found",
    "category_already_archived",
    "category_archived",
    "category_exists",
    "cause_direction",
    "cause_required",
    "cost_required",
    "insufficient_stock",
    "not_open",
    "nothing_counted",
    "open_adjustment_exists",
    "opening_stock_invalid",
    "opening_stock_required",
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
