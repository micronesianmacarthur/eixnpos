"""Server-side validation for Inventory (docs/spec/inventory.md §2, §3; PRD §1, §3.3).

Every rule that is a field bound, a type or a format check lives here, so `services` owns the
ordering and the transactions while the refusal wording has one home. These raise DRF
`ValidationError`s, which `eixnpos.core.errors.exception_handler` renders as the one envelope's
``error.fields`` (spec/README §6); the state rules — a stale version, an archived category, an
insufficient layer total — live in `inventory.errors`.

Money and quantities are `Decimal` here and never a float: `Decimal(2.675)` is
2.674999999999999822 and would store the wrong cent (ADR 0013). A caller that hands this module
a float has a bug, so that is a `TypeError`, not a field error a form could show.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from rest_framework.exceptions import ValidationError

from eixnpos.core.money import quantize_money, quantize_quantity

from .models import Direction, Product, Source

NAME_MAX = 200
CATEGORY_NAME_MAX = 100
REASON_MAX = 500
NOTE_MAX = 500
SUPPLIER_REF_MAX = 100

__all__ = [
    "CATEGORY_NAME_MAX",
    "NAME_MAX",
    "NOTE_MAX",
    "REASON_MAX",
    "SUPPLIER_REF_MAX",
    "clean_category_name",
    "clean_day",
    "clean_direction",
    "clean_edit_reason",
    "clean_expected_version",
    "clean_flag",
    "clean_kind",
    "clean_money",
    "clean_note",
    "clean_page",
    "clean_positive_money",
    "clean_positive_quantity",
    "clean_quantity",
    "clean_ratio",
    "clean_reason",
    "clean_signed_quantity",
    "clean_source",
    "clean_supplier_ref",
]


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


def _decimal(value: Any, field: str) -> Decimal:
    """Parse a number without ever letting a binary float in, and refuse NaN and infinity."""
    if isinstance(value, bool):
        raise _invalid(field, "Enter a number.")
    if isinstance(value, float):
        raise TypeError(
            f"{field} must be a Decimal or a string, never a float: "
            'build it with Decimal("1.25") (ADR 0013)'
        )
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    else:
        try:
            number = Decimal(str(value).strip())
        except InvalidOperation, ValueError:
            raise _invalid(field, "Enter a number.") from None
    if not number.is_finite():
        raise _invalid(field, "Enter a number.")
    return number


# ---------------------------------------------------------------------------------- catalogue


def clean_name(value: Any) -> str:
    """The product's display name: required, 1-200 characters after trimming (PRD §1.2).

    Internal spacing is kept; the model upper-cases the stored value on save (base.md).
    """
    name = "" if value is None else str(value).strip()
    if not name:
        raise _invalid("name", "Name is required.")
    if len(name) > NAME_MAX:
        raise _invalid("name", f"Name must be {NAME_MAX} characters or fewer.")
    return name


def clean_kind(value: Any) -> str:
    """`STOCKED` or `NON_STOCK`, the two kinds the catalogue supports (PRD §1.1)."""
    kind = "" if value is None else str(value).strip().upper()
    if not kind:
        raise _invalid("kind", "Choose stocked or non-stock.")
    if kind not in Product.Kind.values:
        raise _invalid("kind", "Choose stocked or non-stock.")
    return kind


def clean_flag(value: Any, field: str) -> bool:
    """A boolean field from a serializer or a script; anything else is a field error."""
    if value is None:
        return False
    if not isinstance(value, bool):
        raise _invalid(field, "Enter true or false.")
    return value


def clean_money(value: Any, field: str, *, required: bool) -> Decimal | None:
    """Money, 2dp, zero or more (PRD §1.2, §3.3). An omitted amount stays `None`, not zero.

    PRD §1.3 lets a product be created with cost and/or price omitted for a non-stock item or a
    child product awaiting a mapping, so the service, not this helper, decides when one is
    required; whenever a value is present it is a money amount at the 2dp boundary.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise _invalid(field, "This amount is required.")
        return None
    amount = quantize_money(_decimal(value, field))
    if amount < 0:
        raise _invalid(field, "Enter zero or more.")
    return amount


def clean_quantity(value: Any, field: str, *, required: bool) -> Decimal | None:
    """A quantity, 3dp, zero or more; an omitted value stays `None` (README §3)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise _invalid(field, "This quantity is required.")
        return None
    quantity = quantize_quantity(_decimal(value, field))
    if quantity < 0:
        raise _invalid(field, "Enter zero or more.")
    return quantity


def clean_positive_quantity(value: Any, field: str = "qty") -> Decimal:
    """A quantity that must move stock: 3dp and strictly greater than zero (§3)."""
    quantity = quantize_quantity(_decimal(value, field))
    if quantity <= 0:
        raise _invalid(field, "Enter a quantity greater than zero.")
    return quantity


def clean_positive_money(value: Any, field: str = "amount") -> Decimal:
    """Money that must move: 2dp and strictly greater than zero (§7 settlement, PRD §6.4)."""
    amount = quantize_money(_decimal(value, field))
    if amount <= 0:
        raise _invalid(field, "Enter an amount greater than zero.")
    return amount


def clean_signed_quantity(value: Any, field: str = "delta") -> Decimal:
    """A signed quantity delta, 3dp; zero is a no-op the caller may ask for (A3)."""
    return quantize_quantity(_decimal(value, field))


def clean_ratio(value: Any) -> Decimal:
    """A mapping ratio: child units per one parent unit, 3dp and strictly positive (PRD §4.6).

    Stored canonically on the mapping (`DECIMAL(10,3)`), so the screen can always render both
    directions — `1 pack = 20 pieces` and `20 pieces = 1 pack` — from the one number rather than
    keeping two that could disagree.
    """
    ratio = quantize_quantity(_decimal(value, "ratio"))
    if ratio <= 0:
        raise _invalid("ratio", "Enter a ratio greater than zero.")
    return ratio


def clean_direction(value: Any) -> str:
    """`FORWARD` or `REVERSE`, case-insensitively (PRD §4.3, §4.4).

    The two words are the whole vocabulary: forward consumes the parent, reverse the child. A
    third value is refused here rather than reaching a branch that would treat it as forward.
    """
    direction = "" if value is None else str(value).strip().upper()
    if direction not in Direction.values:
        raise _invalid("direction", "Choose forward or reverse.")
    return direction


def clean_category_name(value: Any) -> str:
    """The category name: required, 1-100 characters after trimming (PRD §1.6, §1 table)."""
    name = "" if value is None else str(value).strip()
    if not name:
        raise _invalid("name", "Name is required.")
    if len(name) > CATEGORY_NAME_MAX:
        raise _invalid("name", f"Name must be {CATEGORY_NAME_MAX} characters or fewer.")
    return name


# ------------------------------------------------------------------------------ stock / reason


def clean_reason(value: Any, *, action: str) -> str:
    """A reason is required for archive and restore and bounded by the audit column (PRD §5).

    ``action`` is the verb the message names, so the wording stays the PRD's "A reason is
    required to archive a product." rather than a generic one.
    """
    reason = "" if value is None else str(value).strip()
    if not reason:
        raise _invalid("reason", f"A reason is required to {action} a product.")
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason


def clean_edit_reason(value: Any) -> str | None:
    """An optional reason on a field edit, bounded by the audit column (PRD §5)."""
    if value is None:
        return None
    reason = str(value).strip()
    if not reason:
        return None
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason


def clean_note(value: Any) -> str | None:
    """The free-text note an opening-stock movement carries, bounded by its column (§6).

    "No note" is `None`, not an empty string: a movement either has a reason recorded or it does
    not, and the ledger column is nullable for exactly that distinction.
    """
    if value is None:
        return None
    note = str(value).strip()
    if not note:
        return None
    if len(note) > NOTE_MAX:
        raise _invalid("note", f"A note must be {NOTE_MAX} characters or fewer.")
    return note


def clean_supplier_ref(value: Any) -> str | None:
    """The supplier's own invoice/delivery number, ≤100 characters, or absent (PRD §2.6).

    The system never generates one: a blank field stays `None` rather than becoming a placeholder
    the supplier would not recognise.
    """
    if value is None:
        return None
    reference = str(value).strip()
    if not reference:
        return None
    if len(reference) > SUPPLIER_REF_MAX:
        raise _invalid(
            "supplier_ref",
            f"The supplier reference must be {SUPPLIER_REF_MAX} characters or fewer.",
        )
    return reference


def clean_source(source: Any) -> tuple[str, int | None]:
    """The `(source_type, source_id)` pair a layer and its movements carry (§3, PRD §3.4).

    The pair is the caller's document: a sale, a receiving record, a repack execution, an
    adjustment. `source_type` is one of `inventory.models.Source` and `source_id` is that
    document's id — `None` only for the opening-stock import, which has no header table (§6).
    The values themselves are the owning app's to name; this checks the shape, so a tuple
    mistake is a `TypeError` rather than a varchar(32) truncation in the ledger.
    """
    if not isinstance(source, (tuple, list)) or len(source) != 2:
        raise TypeError(f"source must be a (source_type, source_id) pair, got {source!r}")
    source_type, source_id = source
    kind = "" if source_type is None else str(source_type).strip()
    if not kind:
        raise TypeError("source_type must name the operation that moved the stock")
    if source_id is not None:
        if isinstance(source_id, bool) or not isinstance(source_id, int):
            raise TypeError(f"source_id must be an int or None, got {type(source_id).__name__}")
    return kind, source_id


def clean_expected_version(value: Any) -> int:
    """The optimistic-locking token the edit form was rendered with (PRD §7)."""
    if isinstance(value, bool):
        raise _invalid("version", "Enter a whole number.")
    try:
        version = int(value)
    except TypeError, ValueError:
        raise _invalid("version", "Enter a whole number.") from None
    if version < 1:
        raise _invalid("version", "Enter a whole number.")
    return version


def clean_day(value: Any, field: str) -> date:
    """One `YYYY-MM-DD` filter as a shop-local day (README §4, §6).

    The day is a *shop* day, not a UTC one: the route converts it with
    `app_settings.services.shop_day_bounds` so a filter never buckets on a UTC date.
    """
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except TypeError, ValueError:
        raise _invalid(field, "Enter a date as YYYY-MM-DD.") from None


def clean_page(value: Any) -> int:
    """A ledger page number: 1-based, like every list in the API (README §6)."""
    if isinstance(value, bool):
        raise _invalid("page", "Page must be 1 or greater.")
    try:
        page = int(value)
    except TypeError, ValueError:
        raise _invalid("page", "Enter a whole number.") from None
    if page < 1:
        raise _invalid("page", "Page must be 1 or greater.")
    return page


#: The vocabulary the ledger and layers share; re-exported so a caller can name a source without
#: importing the model module.
SOURCE_VALUES = Source.values
