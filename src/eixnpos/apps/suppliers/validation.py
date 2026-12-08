"""Server-side validation for Suppliers (spec §1, PRD §6).

Email is the one field whose rule is a format check rather than a column bound: the model keeps
a plain `CharField` so the service can return the field-level error envelope (spec/README §6)
instead of a Django `full_clean` error. The remaining bounds belong with the service that
writes them; this module owns the format rules.

`normalise` is re-exported here so a service validating a payload shares the model's single
definition of the key; `models` is still the only place it is defined.
"""

from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.exceptions import ValidationError

from .models import normalise

EMAIL_MAX = 254

__all__ = ["EMAIL_MAX", "clean_email", "normalise"]


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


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
