"""Field and format validation for Customers (spec §2, PRD §1.1, §2, §4.2, §10).

Every rule that is a field bound or a format check lives here, so `services` owns the ordering
and the transactions while the refusal wording has one home. The service raises these as DRF
`ValidationError`s, which `eixnpos.core.errors.exception_handler` renders as the one envelope's
``error.fields`` (spec/README §6):

* name — required, non-empty after trimming, bounded by its column (PRD §1.1);
* email — validated when present, case preserved;
* phone and address — optional free text, each bounded by its column;
* money — a 2dp `Decimal` built from a string, never a float (ADR 0013);
* payment method — one of the three the model accepts (PRD §4.2);
* reason — required where the PRD requires one, bounded by the audit column.

`clean_positive_money` is the payment and charge amount rule; `clean_money` is the limit and
initial-balance rule. The difference is wording and the zero bound, not the parser.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.exceptions import ValidationError

from eixnpos.core.money import quantize_money

from .models import PaymentMethod

NAME_MAX = 150
EMAIL_MAX = 254
PHONE_MAX = 50
ADDRESS_MAX = 500
NOTE_MAX = 500
REASON_MAX = 500

#: The largest amount `DECIMAL(12,2)` can hold; anything above it is a field error, not a crash.
MONEY_MAX = Decimal("9999999999.99")

#: The optional free-text fields and the column bound each one enforces.
TEXT_MAX: dict[str, int] = {
    "phone": PHONE_MAX,
    "address": ADDRESS_MAX,
    "note": NOTE_MAX,
}

#: The display label each bound uses in its message.
TEXT_LABEL: dict[str, str] = {
    "phone": "Phone",
    "address": "Address",
    "note": "Note",
}

__all__ = [
    "ADDRESS_MAX",
    "EMAIL_MAX",
    "MONEY_MAX",
    "NAME_MAX",
    "NOTE_MAX",
    "PHONE_MAX",
    "REASON_MAX",
    "TEXT_LABEL",
    "TEXT_MAX",
    "clean_bool",
    "clean_email",
    "clean_money",
    "clean_name",
    "clean_optional_reason",
    "clean_optional_text",
    "clean_payment_method",
    "clean_positive_money",
    "clean_reason",
    "clean_version",
]


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


def clean_name(value: Any) -> str:
    """The customer's display name: required, non-empty after trimming (PRD §1.1).

    Internal spacing is kept — the name is not a key (PRD §1.3) — and the model upper-cases the
    display value on save (base.md's input convention).
    """
    name = "" if value is None else str(value).strip()
    if not name:
        raise _invalid("name", "Name is required.")
    if len(name) > NAME_MAX:
        raise _invalid("name", f"Name must be {NAME_MAX} characters or fewer.")
    return name


def clean_optional_text(field: str, value: Any, max_length: int | None = None) -> str | None:
    """An optional free-text field: trimmed, blank means "not set", bounded by its column.

    A blank submission clears the value (``None``), which is what lets a PATCH remove a phone
    number; the service compares that ``None`` with the stored value and audits the change.
    """
    limit = TEXT_MAX.get(field, max_length) if max_length is None else max_length
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if limit is not None and len(text) > limit:
        label = TEXT_LABEL.get(field, field.replace("_", " ").capitalize())
        raise _invalid(field, f"{label} must be {limit} characters or fewer.")
    return text


def clean_email(value: Any) -> str | None:
    """Optional email: validated when present, case preserved; blank clears it (PRD §1.1)."""
    if value is None:
        return None
    email = str(value).strip()
    if not email:
        return None
    if len(email) > EMAIL_MAX:
        raise _invalid("email", f"An email address must be {EMAIL_MAX} characters or fewer.")
    try:
        validate_email(email)
    except DjangoValidationError as exc:
        raise _invalid("email", "Enter a valid email address.") from exc
    return email


def clean_bool(field: str, value: Any, *, default: bool = False) -> bool:
    """A flag from a JSON body or a form: a real boolean, the two words, or 0/1.

    A missing value takes ``default``. Anything else is a field error rather than a truthy
    surprise — ``"false"`` is not ``True`` (the same strictness `app_settings` uses for flags).
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1"):
            return True
        if text in ("false", "0"):
            return False
    raise _invalid(field, "Enter true or false.")


def clean_money(field: str, value: Any) -> Decimal | None:
    """Money from a string or a Decimal, quantised half-up to 2dp; `None` stays `None`.

    A float is refused: `Decimal(2.675)` is 2.674999999999999822, which rounds to the wrong
    cent, so the API boundary parses from a string and the kernel never sees a binary float
    (ADR 0013, `core.money`).
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise _invalid(field, "Enter a valid amount.")
    text = str(value).strip()
    if not text:
        return None
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise _invalid(field, "Enter a valid amount.") from exc
    if not amount.is_finite():
        raise _invalid(field, "Enter a valid amount.")
    amount = quantize_money(amount)
    if abs(amount) > MONEY_MAX:
        raise _invalid(field, "Enter a smaller amount.")
    return amount


def clean_positive_money(field: str, value: Any) -> Decimal:
    """An amount that must be greater than zero (PRD §4.2's payment rule, a charge)."""
    amount = clean_money(field, value)
    if amount is None or amount <= 0:
        raise _invalid(field, "Enter an amount greater than zero.")
    return amount


def clean_payment_method(value: Any) -> str:
    """One of the payment methods the model accepts (PRD §4.2): cash, card or cheque."""
    method = "" if value is None else str(value).strip().upper()
    if method not in PaymentMethod.values:
        raise _invalid("method", "Choose cash, card or cheque.")
    return method


def clean_reason(value: Any, *, action: str) -> str:
    """A reason is required where the PRD requires one and bounded by the audit column.

    ``action`` is the verb the message names — "archive", "restore" — so the wording stays the
    PRD's rather than a generic one.
    """
    reason = "" if value is None else str(value).strip()
    if not reason:
        raise _invalid("reason", f"A reason is required to {action} a customer.")
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason


def clean_optional_reason(value: Any) -> str | None:
    """An optional reason on a non-destructive change, bounded by the audit column."""
    if value is None:
        return None
    reason = str(value).strip()
    if not reason:
        return None
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason


def clean_version(value: Any) -> int:
    """The optimistic-locking token the form loaded; a missing or non-integer one is a 400."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid("version", "The version must be a whole number.")
    return value
