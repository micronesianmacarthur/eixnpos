"""Shared console output for the users provisioning commands (PRD §6).

A management command must fail with one actionable line, not a traceback and never a credential
value. `as_command_error` turns the refusals the validation and provisioning layers raise into
`CommandError`, keeping the message the field rule already wrote.
"""

from __future__ import annotations

from django.core.management.base import CommandError
from rest_framework.exceptions import ValidationError

from eixnpos.core.errors import BusinessRule


def as_command_error(exc: Exception) -> CommandError:
    """The one line a command prints for a refused input."""
    if isinstance(exc, ValidationError):
        return CommandError(_first_message(exc.detail))
    if isinstance(exc, BusinessRule):
        return CommandError(exc.message)
    return CommandError(str(exc))


def _first_message(detail: object) -> str:
    """The first message of a DRF validation detail, whether keyed by field or a list."""
    if isinstance(detail, dict):
        for messages in detail.values():
            return _first_message(messages)
        return "The request is invalid."
    if isinstance(detail, (list, tuple)):
        return str(detail[0]) if detail else "The request is invalid."
    return str(detail)
