"""The Sales domain's stable refusals (spec §6, PRD §1.2).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Only the session rules live here so far; completion, void and return land with their own
services and their own errors. The one message the PRD quotes to the character is the
already-open refusal (PRD §1.2), so it is written once here and every caller reads the same
sentence.

Codes are API surface: snake_case, stable, never reused for a different rule.
"""

from __future__ import annotations

from typing import Any

from rest_framework import status

from eixnpos.core.errors import BusinessRule

ALREADY_OPEN = "already_open"


def session_reference(session: Any) -> str:
    """Render a session's public number: `S-` and six digits, past six digits unchanged (§2)."""
    return f"S-{session.number:06d}"


def already_open(session: Any) -> BusinessRule:
    """409: a session is already open, so the store cannot start a second batch (PRD §1.2).

    The open session is named because the operator needs it to post the one that is in the way;
    `fields.session` carries the same reference for a client that wants to act on it.
    """
    reference = session_reference(session)
    return BusinessRule(
        ALREADY_OPEN,
        f"Session {reference} is already open — it must be posted before a new one can start.",
        fields={"session": reference},
        status_code=status.HTTP_409_CONFLICT,
    )
