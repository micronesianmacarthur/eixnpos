"""Field and format validation for a completion (spec §3; PRD §4, §6, §7, §12).

Every bound a cart line, a tender or an approval can break lives here, so `services` owns the
ordering and the transaction while the refusal wording has one home — the same split customers
and inventory use. These are DRF `ValidationError`s (README §6: 400, ``error.fields``), never
business rules: a quantity of zero or a tender that names no method is a malformed request, not
a fact about the shop.

The values parsed here are the ones the API sends: JSON numbers or strings. Money and quantities
are built from a string into `Decimal` (ADR 0013), never from a float, and the 3dp/2dp/2dp
columns are quantised here so the arithmetic in `services` works on the precision it stores.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, NamedTuple

from rest_framework.exceptions import ValidationError

from eixnpos.core.money import quantize_money, quantize_percentage, quantize_quantity

from .models import ApprovalAction, TenderMethod

#: The largest amount `DECIMAL(12,2)` can hold; anything above it is a field error, not a crash.
MONEY_MAX = Decimal("9999999999.99")

#: The keys a cart may carry. A bare list of lines means the same as `{"lines": [...]}`.
CART_KEYS = frozenset({"lines", "customer"})

#: The keys one cart line may carry (PRD §4.1: product, qty, unit price, one discount).
LINE_KEYS = frozenset(
    {"product", "product_id", "qty", "unit_price", "discount_pct", "discount_amount"}
)

#: The keys one tender may carry (PRD §6.1, §6.2).
TENDER_KEYS = frozenset({"method", "amount", "change_due"})

#: The keys one return line may carry (PRD §10.3: which line, how much, and back to stock?).
RETURN_LINE_KEYS = frozenset({"line", "line_id", "qty", "restock"})

#: The keys one refund line may carry (PRD §10.4: pro-rata by method, re-allocatable).
REFUND_KEYS = frozenset({"method", "amount"})

#: The keys one approval may carry (users PRD §4.4: action, approver, reason, old and new value).
APPROVAL_KEYS = frozenset({"action", "approver", "pin", "reason", "old_value", "new_value"})

REASON_MAX = 500
TEXT_MAX = 1000


class LineInput(NamedTuple):
    """One cleaned cart line: what was asked for, before a product or a price is resolved."""

    product_id: int
    qty: Decimal
    unit_price: Decimal | None
    discount_pct: Decimal | None
    discount_amount: Decimal | None


class TenderInput(NamedTuple):
    """One cleaned tender: how much arrived, by which method, and the change it produced."""

    method: str
    amount: Decimal
    change_due: Decimal | None


class ApprovalInput(NamedTuple):
    """One cleaned approval entry: what a supervisor is being asked to authorise, and why."""

    action: str
    approver: str
    pin: str
    reason: str
    old_value: str | None
    new_value: str | None


class ReturnLineInput(NamedTuple):
    """One cleaned return line: which sale line, how much of it, and whether it goes back."""

    line_id: int
    qty: Decimal
    restock: bool


class RefundInput(NamedTuple):
    """One cleaned refund line: how the money goes back, and how much of it."""

    method: str
    amount: Decimal


def clean_cart(cart: Any) -> tuple[int | None, list[LineInput]]:
    """Split the submission into the attached customer and its cleaned lines (PRD §4, §5).

    A cart is either a mapping ``{"customer": <id>, "lines": [...]}`` or the bare line sequence,
    which is the same sale with no customer attached — a walk-in. The customer is optional and
    nothing here resolves it: whether it exists, is active or has a credit profile is the
    service's read, because that is a fact about the shop rather than about the request.
    """
    if isinstance(cart, Mapping):
        unknown = sorted(set(cart) - CART_KEYS)
        if unknown:
            raise _invalid("cart", f"Unknown cart field(s): {', '.join(unknown)}.")
        lines = cart.get("lines")
        customer = cart.get("customer")
    else:
        lines = cart
        customer = None

    if lines is None or isinstance(lines, (str, bytes, Mapping)) or not isinstance(lines, Sequence):
        raise _invalid("cart", "Cart must be a list of lines.")
    if len(lines) == 0:
        raise _invalid("cart", "The cart is empty — add a product to sell.")

    return _clean_customer(customer), [
        _clean_line(line, index) for index, line in enumerate(lines, start=1)
    ]


def clean_tenders(tenders: Any) -> list[TenderInput]:
    """Clean the tender lines; one per method, each with a positive amount (PRD §6.2)."""
    if (
        tenders is None
        or isinstance(tenders, (str, bytes, Mapping))
        or not isinstance(tenders, Sequence)
    ):
        raise _invalid("tenders", "Tenders must be a list of tender lines.")
    if len(tenders) == 0:
        raise _invalid("tenders", "A sale needs at least one tender line.")

    cleaned = [_clean_tender(tender, index) for index, tender in enumerate(tenders, start=1)]
    methods = [tender.method for tender in cleaned]
    duplicated = sorted({method for method in methods if methods.count(method) > 1})
    if duplicated:
        raise _invalid(
            "tenders",
            f"One tender line per method: {', '.join(duplicated)} is listed more than once.",
        )
    return cleaned


def clean_approvals(approvals: Any) -> list[ApprovalInput]:
    """Clean the supervisor approvals; an absent list is no approvals at all (users PRD §4.4)."""
    if approvals is None:
        return []
    if isinstance(approvals, (str, bytes, Mapping)) or not isinstance(approvals, Sequence):
        raise _invalid("approvals", "Approvals must be a list of approval entries.")
    cleaned = [_clean_approval(entry, index) for index, entry in enumerate(approvals, start=1)]
    actions = [entry.action for entry in cleaned]
    duplicated = sorted({action for action in actions if actions.count(action) > 1})
    if duplicated:
        raise _invalid(
            "approvals",
            f"One approval per action: {', '.join(duplicated)} is listed more than once.",
        )
    return cleaned


def clean_return_lines(lines: Any) -> list[ReturnLineInput]:
    """Clean the return selection: one entry per sale line, 0..sold-and-unreturned (PRD §10.2).

    A zero quantity is accepted and means "this line is not coming back": the till's form posts
    every line with a quantity, and the default is 0 (PRD §10.3). Whether the line still has any
    quantity left, and whether the selection adds up to anything, are facts about the sale and
    are the service's to check under its lock.
    """
    if lines is None or isinstance(lines, (str, bytes, Mapping)) or not isinstance(lines, Sequence):
        raise _invalid("lines", "Return lines must be a list of return lines.")
    if len(lines) == 0:
        raise _invalid("lines", "Select at least one line to return.")

    cleaned = [_clean_return_line(entry, index) for index, entry in enumerate(lines, start=1)]
    ids = [entry.line_id for entry in cleaned]
    duplicated = sorted({line_id for line_id in ids if ids.count(line_id) > 1})
    if duplicated:
        raise _invalid(
            "lines",
            f"One entry per sale line: {', '.join(str(line_id) for line_id in duplicated)} "
            "is listed more than once.",
        )
    return cleaned


def clean_refunds(refunds: Any) -> list[RefundInput] | None:
    """Clean the refund lines; `None` means "use the suggested split" (decision S3).

    An **empty** list is not the same request: it says the caller wants no refund at all, which
    is only payable when the returned lines are worth nothing, and the service refuses it with
    `422 refund_mismatch` otherwise (PRD §10.4).
    """
    if refunds is None:
        return None
    if isinstance(refunds, (str, bytes, Mapping)) or not isinstance(refunds, Sequence):
        raise _invalid("refunds", "Refunds must be a list of refund lines.")

    cleaned = [_clean_refund(entry, index) for index, entry in enumerate(refunds, start=1)]
    methods = [refund.method for refund in cleaned]
    duplicated = sorted({method for method in methods if methods.count(method) > 1})
    if duplicated:
        raise _invalid(
            "refunds",
            f"One refund line per method: {', '.join(duplicated)} is listed more than once.",
        )
    return cleaned


def clean_quantity(value: Any, field: str = "qty") -> Decimal:
    """A quantity that moves stock: 3dp and strictly greater than zero (PRD §4.3)."""
    quantity = quantize_quantity(_decimal(value, field))
    if quantity <= 0:
        raise _invalid(field, "Enter a quantity greater than zero.")
    return quantity


def clean_money(value: Any, field: str) -> Decimal:
    """Money at the 2dp boundary, not negative, inside its column (README §3)."""
    amount = quantize_money(_decimal(value, field))
    if amount < 0:
        raise _invalid(field, "Enter an amount that is zero or greater.")
    if amount > MONEY_MAX:
        raise _invalid(field, f"Amount must not exceed {MONEY_MAX}.")
    return amount


def clean_percentage(value: Any, field: str = "discount_pct") -> Decimal:
    """A discount percentage: 2dp, between 0 and 100 inclusive (PRD §4.2)."""
    percent = quantize_percentage(_decimal(value, field))
    if percent < 0 or percent > 100:
        raise _invalid(field, "Enter a percentage between 0 and 100.")
    return percent


def clean_reason(value: Any, field: str = "reason") -> str:
    """A reason that is required and fits its column (users PRD §4.4)."""
    text = "" if value is None else str(value).strip()
    if not text:
        raise _invalid(field, "A reason is required.")
    if len(text) > REASON_MAX:
        raise _invalid(field, f"Reason must be {REASON_MAX} characters or fewer.")
    return text


def clean_text(value: Any, field: str) -> str | None:
    """An optional free-text value (an approval's before/after), bounded by its column."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > TEXT_MAX:
        raise _invalid(field, f"Value must be {TEXT_MAX} characters or fewer.")
    return text


# ------------------------------------------------------------------------------------ internals


def _clean_customer(value: Any) -> int | None:
    """The attached customer's id, or `None` for a walk-in (PRD §5)."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, bool):
        raise _invalid("customer", "Select a customer from the search.")
    try:
        customer_id = int(value)
    except TypeError, ValueError:
        raise _invalid("customer", "Select a customer from the search.") from None
    if customer_id <= 0:
        raise _invalid("customer", "Select a customer from the search.")
    return customer_id


def _clean_line(line: Any, index: int) -> LineInput:
    """One cart line: a product, a positive quantity and at most one discount (PRD §4.1, §4.2)."""
    if not isinstance(line, Mapping):
        raise _invalid("cart", f"Line {index} must be an object.")
    unknown = sorted(set(line) - LINE_KEYS)
    if unknown:
        raise _invalid("cart", f"Line {index} has unknown field(s): {', '.join(unknown)}.")

    product_id = _clean_product_id(line, index)
    field = f"cart.lines[{index}]"
    qty = clean_quantity(line.get("qty"), f"{field}.qty")
    unit_price = (
        None
        if line.get("unit_price") is None
        else clean_money(line["unit_price"], f"{field}.unit_price")
    )
    discount_pct = (
        None
        if line.get("discount_pct") is None
        else clean_percentage(line["discount_pct"], f"{field}.discount_pct")
    )
    discount_amount = (
        None
        if line.get("discount_amount") is None
        else clean_money(line["discount_amount"], f"{field}.discount_amount")
    )
    if discount_pct and discount_amount:
        raise _invalid(
            f"{field}.discount_amount",
            "A line carries one discount: a percentage or a fixed amount, not both.",
        )
    return LineInput(
        product_id=product_id,
        qty=qty,
        unit_price=unit_price,
        discount_pct=discount_pct or None,
        discount_amount=discount_amount or None,
    )


def _clean_product_id(line: Mapping[str, Any], index: int) -> int:
    """The line's product id, accepting `product_id` or its `product` alias."""
    raw = line.get("product_id", line.get("product"))
    if raw is None or isinstance(raw, (bool, Mapping)):
        raise _invalid("cart", f"Line {index} must name a product.")
    if isinstance(raw, str) and not raw.strip().isdigit():
        raise _invalid("cart", f"Line {index} must name a product.")
    try:
        product_id = int(raw)
    except TypeError, ValueError:
        raise _invalid("cart", f"Line {index} must name a product.") from None
    if product_id <= 0:
        raise _invalid("cart", f"Line {index} must name a product.")
    return product_id


def _clean_tender(tender: Any, index: int) -> TenderInput:
    """One tender: a known method, a positive amount and cash-only change (PRD §6.1, §6.2)."""
    if not isinstance(tender, Mapping):
        raise _invalid("tenders", f"Tender {index} must be an object.")
    unknown = sorted(set(tender) - TENDER_KEYS)
    if unknown:
        raise _invalid("tenders", f"Tender {index} has unknown field(s): {', '.join(unknown)}.")

    raw_method = "" if tender.get("method") is None else str(tender["method"]).strip().upper()
    if raw_method not in TenderMethod.values:
        raise _invalid("tenders", f"Tender {index} must name a payment method.")

    field = f"tenders[{index}]"
    amount = clean_money(tender.get("amount"), f"{field}.amount")
    if amount <= 0:
        raise _invalid(f"{field}.amount", "Enter an amount greater than zero.")

    change_due = None
    if tender.get("change_due") is not None:
        change_due = clean_money(tender["change_due"], f"{field}.change_due")
        if raw_method != TenderMethod.CASH:
            raise _invalid(f"{field}.change_due", "Only a cash tender can produce change.")
        if change_due > amount:
            raise _invalid(f"{field}.change_due", "Change cannot exceed the amount tendered.")
    return TenderInput(method=raw_method, amount=amount, change_due=change_due)


def _clean_approval(entry: Any, index: int) -> ApprovalInput:
    """One approval entry: the action, the supervisor's credentials, the reason (users PRD §4.4)."""
    if not isinstance(entry, Mapping):
        raise _invalid("approvals", f"Approval {index} must be an object.")
    unknown = sorted(set(entry) - APPROVAL_KEYS)
    if unknown:
        raise _invalid("approvals", f"Approval {index} has unknown field(s): {', '.join(unknown)}.")

    action = "" if entry.get("action") is None else str(entry["action"]).strip().upper()
    if action not in ApprovalAction.values:
        raise _invalid("approvals", f"Approval {index} must name an action.")

    approver = "" if entry.get("approver") is None else str(entry["approver"]).strip()
    if not approver:
        raise _invalid(f"approvals[{index}].approver", "Enter the approver's username.")
    pin = "" if entry.get("pin") is None else str(entry["pin"]).strip()
    if not pin:
        raise _invalid(f"approvals[{index}].pin", "Enter the approver's PIN.")

    return ApprovalInput(
        action=action,
        approver=approver,
        pin=pin,
        reason=clean_reason(entry.get("reason"), f"approvals[{index}].reason"),
        old_value=clean_text(entry.get("old_value"), f"approvals[{index}].old_value"),
        new_value=clean_text(entry.get("new_value"), f"approvals[{index}].new_value"),
    )


def _clean_return_line(entry: Any, index: int) -> ReturnLineInput:
    """One return line: which sale line, how much of it, and whether it goes back (PRD §10.3).

    The quantity is 3dp and may be zero — the form posts every line, with 0 meaning "not
    coming back". It cannot be negative, and `restock` defaults to on, which is the PRD's
    default toggle (§10.3).
    """
    if not isinstance(entry, Mapping):
        raise _invalid("lines", f"Return line {index} must be an object.")
    unknown = sorted(set(entry) - RETURN_LINE_KEYS)
    if unknown:
        raise _invalid("lines", f"Return line {index} has unknown field(s): {', '.join(unknown)}.")

    field = f"lines[{index}]"
    line_id = _clean_return_line_id(entry, index)
    qty = quantize_quantity(_decimal(entry.get("qty"), f"{field}.qty"))
    if qty < 0:
        raise _invalid(f"{field}.qty", "Enter a quantity that is zero or greater.")
    return ReturnLineInput(line_id=line_id, qty=qty, restock=_clean_restock(entry, field))


def _clean_return_line_id(entry: Mapping[str, Any], index: int) -> int:
    """The sale line's id, accepting `line_id` or its `line` alias (a form field, either name)."""
    raw = entry.get("line_id", entry.get("line"))
    if raw is None or isinstance(raw, (bool, Mapping)):
        raise _invalid("lines", f"Return line {index} must name a sale line.")
    if isinstance(raw, str) and not raw.strip().isdigit():
        raise _invalid("lines", f"Return line {index} must name a sale line.")
    try:
        line_id = int(raw)
    except TypeError, ValueError:
        raise _invalid("lines", f"Return line {index} must name a sale line.") from None
    if line_id <= 0:
        raise _invalid("lines", f"Return line {index} must name a sale line.")
    return line_id


def _clean_restock(entry: Mapping[str, Any], field: str) -> bool:
    """The "Return to stock" toggle: a real boolean, on by default (PRD §10.3).

    A string is refused rather than parsed: `"false"` read as a truthy value is how a damaged
    item goes back onto the shelf and the stock ledger starts lying.
    """
    value = entry.get("restock")
    if value is None:
        return True
    if not isinstance(value, bool):
        raise _invalid(f"{field}.restock", "Return to stock must be true or false.")
    return value


def _clean_refund(entry: Any, index: int) -> RefundInput:
    """One refund line: a payment method and the money going back through it (PRD §10.4)."""
    if not isinstance(entry, Mapping):
        raise _invalid("refunds", f"Refund {index} must be an object.")
    unknown = sorted(set(entry) - REFUND_KEYS)
    if unknown:
        raise _invalid("refunds", f"Refund {index} has unknown field(s): {', '.join(unknown)}.")

    raw_method = "" if entry.get("method") is None else str(entry["method"]).strip().upper()
    if raw_method not in TenderMethod.values:
        raise _invalid("refunds", f"Refund {index} must name a payment method.")
    field = f"refunds[{index}].amount"
    amount = clean_money(entry.get("amount"), field)
    if amount <= 0:
        raise _invalid(field, "Enter an amount greater than zero.")
    return RefundInput(method=raw_method, amount=amount)


def _decimal(value: Any, field: str) -> Decimal:
    """Parse a request value as `Decimal`, refusing the binary float ADR 0013 forbids."""
    if isinstance(value, bool) or value is None:
        raise _invalid(field, _PARSE_MESSAGE)
    if isinstance(value, float):
        raise _invalid(field, "Send this value as a string or an integer, never a float.")
    try:
        return Decimal(str(value).strip())
    except InvalidOperation, ValueError:
        raise _invalid(field, _PARSE_MESSAGE) from None


_PARSE_MESSAGE = "Enter a valid number."


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields`` (README §6)."""
    return ValidationError({field: [message]})
