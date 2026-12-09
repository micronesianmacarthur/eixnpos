"""Server-side validation for Suppliers (spec §1, §2, PRD §1.1, §6).

Every rule that is a field bound or a format check lives here, so `services` owns the ordering
and the transactions while the refusal wording has one home. The service raises these as DRF
`ValidationError`s, which `eixnpos.core.errors.exception_handler` renders as the one envelope's
``error.fields`` (spec/README §6):

* name — required, 2-150 characters after trimming (PRD §1.1, §6);
* contact person, phone, address and notes — optional free text, each bounded by its column;
* email — validated when present, case preserved;
* reason — required for archive and restore, bounded by the audit column (PRD §5).

`normalise` is re-exported here so a service validating a payload shares the model's single
definition of the key; `models` is still the only place it is defined.
"""

from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.exceptions import ValidationError

from .models import SupplierAuditEntry, normalise

EMAIL_MAX = 254
NAME_MIN = 2
NAME_MAX = 150
REASON_MAX = 500

#: The optional free-text fields and the column bound each one enforces.
TEXT_MAX: dict[str, int] = {
    "contact_person": 150,
    "phone": 50,
    "address": 500,
    "notes": 1000,
}

#: The display label each bound uses in its message (PRD §6 wording is name/email only).
TEXT_LABEL: dict[str, str] = {
    "contact_person": "Contact person",
    "phone": "Phone",
    "address": "Address",
    "notes": "Notes",
}

__all__ = [
    "EMAIL_MAX",
    "NAME_MAX",
    "NAME_MIN",
    "REASON_MAX",
    "TEXT_MAX",
    "clean_edit_reason",
    "clean_email",
    "clean_name",
    "clean_optional_text",
    "clean_reason",
    "clean_source",
    "normalise",
]


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


def clean_name(value: Any) -> str:
    """The supplier's display name: required, 2-150 characters after trimming (PRD §1.1, §6).

    Internal spacing is kept here — only `normalise()` collapses it for the uniqueness key —
    and the model upper-cases the display value on save (base.md's input convention).
    """
    name = "" if value is None else str(value).strip()
    if not name:
        raise _invalid("name", "Name is required.")
    if len(name) < NAME_MIN:
        raise _invalid("name", f"Name must be at least {NAME_MIN} characters.")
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
    """Optional email: validated when present, case preserved; blank clears it (PRD §1.1, §6)."""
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


def clean_reason(value: Any, *, action: str) -> str:
    """A reason is required for archive and restore and bounded by the audit column (PRD §5).

    ``action`` is the verb the message names — "archive" or "restore" — so the wording stays
    the PRD's "A reason is required to archive a supplier." rather than a generic one.
    """
    reason = "" if value is None else str(value).strip()
    if not reason:
        raise _invalid("reason", f"A reason is required to {action} a supplier.")
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason


def clean_edit_reason(value: Any) -> str | None:
    """An optional reason on a field edit, bounded by the audit column (PRD §5).

    PRD §5 makes a reason optional for edits and required only for archive and restore; when one
    is supplied it is stored on each field's audit row, so a rename can say why.
    """
    if value is None:
        return None
    reason = str(value).strip()
    if not reason:
        return None
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason


def clean_source(value: Any) -> str | None:
    """Where a quick-create came from: ``receiving`` or ``product``, or nothing at all.

    The audit table checks the same values at its boundary; this check turns a typo into the
    form's field error instead of a server error (PRD §5).
    """
    if value is None:
        return None
    source = str(value).strip()
    if not source:
        return None
    if source not in SupplierAuditEntry.Source.values:
        raise _invalid("source", "Choose receiving or product.")
    return source
