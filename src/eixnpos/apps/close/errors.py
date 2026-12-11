"""The Close domain's stable refusals (close spec §3, §4; PRD §3, §4.3, §10).

Every error builder here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Three sentences are the PRD's own and are written once here so the sheet, the test and the
report cannot spell the same rule three ways: the two removal rules of PRD §3 and the
"cannot keep more than was counted" rule beside them. They are the sentences the operator reads
while standing at the drawer, so their wording is surface, not decoration.

Codes are API surface: snake_case, stable, never reused for a different rule. `session_posted`
is the same code Sales answers with (sales/errors.py): one state conflict, one code, whichever
app the caller asked.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import status

from eixnpos.core.errors import BusinessRule

ATTEMPT_NOT_FOUND = "attempt_not_found"
STEP_NOT_REACHED = "step_not_reached"
RECOUNT_REQUIRED = "recount_required"
REMOVAL_EXCEEDS_COUNT = "removal_exceeds_count"
REMOVAL_MISMATCH = "removal_mismatch"
KEEP_EXCEEDS_COUNT = "keep_exceeds_count"
REASON_REQUIRED = "reason_required"
SESSION_POSTED = "session_posted"
PDF_RENDER_FAILED = "pdf_render_failed"

#: The reason column's width (close spec §1); a longer reason cannot be stored (`DECIMAL` no —
#: `VARCHAR(500)`), so it is refused rather than silently cut.
REASON_MAX_LENGTH = 500


def session_reference(session: Any) -> str | None:
    """The session's public reference when the caller already carries one (`S-000012`)."""
    reference = getattr(session, "reference", None)
    if reference:
        return str(reference)
    number = getattr(session, "number", None)
    return None if number is None else f"S-{int(number):06d}"


def session_posted(session: Any) -> BusinessRule:
    """409: the session is already `POSTED`, so there is nothing left to close (PRD §1, §4.4).

    Sales' own lock raises this condition with the till's sentence ("this sale was not
    completed"); the register's caller gets the same code with a sentence that reads correctly on
    the close screen. The code is shared on purpose — one state conflict, one code.
    """
    reference = session_reference(session)
    fields = {"session": reference} if reference else None
    return BusinessRule(
        SESSION_POSTED,
        "This session is already posted — a closed session has no further close.",
        fields=fields,
        status_code=status.HTTP_409_CONFLICT,
    )


def attempt_not_found() -> BusinessRule:
    """404: the session has no saved cash count, so the named step has nothing to act on."""
    return BusinessRule(
        ATTEMPT_NOT_FOUND,
        "No cash count is saved for this session.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def step_not_reached() -> BusinessRule:
    """409: the caller asked for a step the attempt has not reached (PRD §UI "no skipping")."""
    return BusinessRule(
        STEP_NOT_REACHED,
        "Complete the cash removal step before reconciling.",
        status_code=status.HTTP_409_CONFLICT,
    )


def recount_required() -> BusinessRule:
    """409: the count is saved at a later step; only Recount returns to step 1 (PRD §4.3).

    Saving a fresh count on top of a removal would silently leave a breakdown that no longer adds
    up, so the documented way back — Recount, which increments the counter — is the only one.
    """
    return BusinessRule(
        RECOUNT_REQUIRED,
        "The count is saved — recount to change the quantities.",
        status_code=status.HTTP_409_CONFLICT,
    )


def removal_exceeds_count(denomination: Any, counted_qty: int, removed_qty: int) -> BusinessRule:
    """422: one denomination removes more than was counted — PRD §3's sentence, to the letter.

    The denomination's label and kind pick the noun, so the message reads `$5 bills` or `25¢
    coins` from the reference row rather than from a hard-coded list (PRD §18).
    """
    noun = "coins" if getattr(denomination, "kind", "") == "COIN" else "bills"
    return BusinessRule(
        REMOVAL_EXCEEDS_COUNT,
        f"You cannot remove more {denomination.label} {noun} than were counted.",
        fields={
            "denomination_id": denomination.pk,
            "counted_qty": counted_qty,
            "removed_qty": removed_qty,
        },
    )


def removal_mismatch(target: Decimal, remaining: Decimal) -> BusinessRule:
    """422: the removal does not total `counted - kept` — PRD §3's sentence.

    `remaining` is `target - sum(removed)`, which is what the operator still has to assign. A
    negative figure means the breakdown totals too much; the PRD's sentence only describes the
    unaccounted direction, so that case says "too much" rather than printing a minus sign the
    operator has to interpret.
    """
    if remaining < 0:
        message = f"Removal must total {target} — {abs(remaining)} too much."
    else:
        message = f"Removal must total {target} — {remaining} still unaccounted."
    return BusinessRule(
        REMOVAL_MISMATCH,
        message,
        fields={"target": str(target), "remaining": str(remaining)},
    )


def keep_exceeds_count(counted_total: Decimal, keep_float: Decimal) -> BusinessRule:
    """422: the kept float is larger than the drawer — PRD §3's sentence.

    Checked against the denominations, not the expected figure, so the blind count stays blind.
    """
    return BusinessRule(
        KEEP_EXCEEDS_COUNT,
        "You cannot keep more cash than was counted.",
        fields={"counted_total": str(counted_total), "keep_float": str(keep_float)},
    )


def reason_required(difference: Decimal | None = None) -> BusinessRule:
    """422: a non-zero difference needs a written reason before it can be accepted (PRD §4.3).

    `difference` is carried in `fields` because the dialog states the amount being accepted; the
    client does not have to re-read the summary to render the sentence.
    """
    return BusinessRule(
        REASON_REQUIRED,
        "Enter a reason for the difference before closing.",
        fields=None if difference is None else {"difference": str(difference)},
    )


def reason_too_long() -> BusinessRule:
    """422: the reason is longer than the column and the PRD's 500-character limit.

    The same code as a missing reason: from the operator's side it is one field failing one rule
    ("write a reason, up to 500 characters"), and the message says which half failed.
    """
    return BusinessRule(
        REASON_REQUIRED,
        f"A reason must be {REASON_MAX_LENGTH} characters or fewer.",
    )


def pdf_render_failed() -> BusinessRule:
    """500: the report renderer raised, so there is no PDF to serve (close spec §5).

    A 500 rather than a 4xx because nothing the operator did caused it and nothing they retype
    fixes it; the exception is logged by `close.services.report.render`, never put in the body —
    a template path or a system-library traceback is not the operator's error message.
    """
    return BusinessRule(
        PDF_RENDER_FAILED,
        "The close report could not be generated. Try again or contact an administrator.",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
