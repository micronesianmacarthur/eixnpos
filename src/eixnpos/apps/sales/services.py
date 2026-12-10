"""The Sales kernel: opening the trading session (spec §1, §6; PRD §1.2).

Views check the caller's role and shape a response; they never decide whether a session may be
opened or what its number is. That split is what lets a script and a test receive the same refusal
as the sale screen (AGENTS.md §2). Completion, void and return are §3-§5 and land in the same
module when their cards do.

What this module imports is the coupling budget of docs/spec/README.md §2.1 and nothing more: this
app's own `models` and `errors`, and the shared kernel (`core.money`, `core.sequences`).

The session's opening float is declared when the session opens. The prefill with the previous
close's kept float is a read of the close register's last `CloseRecord` and belongs to the `close`
app's service — it is named here so nobody improvises a stored copy of it on this table.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from eixnpos.core.money import quantize_money
from eixnpos.core.sequences import next_number

from . import errors
from .models import SessionState, TradingSession, TradingSessionAuditEntry

#: The largest amount `DECIMAL(12,2)` can hold; anything above it is a field error, not a crash.
MONEY_MAX = Decimal("9999999999.99")


def open_session(actor: Any, opening_float: Any) -> TradingSession:
    """Open the store's trading session, declaring the cash already in the drawer (§6, PRD §1.2).

    One transaction: the `session` sequence, the row, and its audit entry, so an audit trail can
    never describe a session that does not exist. Any signed-in user may open (PRD §1.2), so the
    role gate is the view's authentication and not this function.

    The one-open rule is checked **and** enforced by the generated column's unique index: two
    simultaneous opens both pass the read, one insert wins, and the loser re-reads the winner and
    answers the `409 already_open` naming it. The refusal leaves nothing behind — the sequence
    increment rolls back with the failed transaction, so no number is burnt (spec §2).
    """
    amount = _clean_opening_float(opening_float)

    with transaction.atomic():
        already_open = TradingSession.objects.filter(state=SessionState.OPEN).first()
        if already_open is not None:
            raise errors.already_open(already_open)

        number = next_number("session")
        try:
            with transaction.atomic():
                session = TradingSession.objects.create(
                    number=number,
                    opened_by=actor,
                    opening_float=amount,
                )
        except IntegrityError:
            # Two opens raced past the read; the unique index over `open_guard` is the arbiter.
            raise errors.already_open(_current_open_session()) from None

        TradingSessionAuditEntry.record(actor, "opened", session)
    return session


def session_reference(session: TradingSession) -> str:
    """Render a session's public number: `S-` and six digits, past six digits unchanged (§2)."""
    return errors.session_reference(session)


def _clean_opening_float(value: Any) -> Decimal:
    """The opening float as `DECIMAL(12,2)`: required, not negative, never a binary float.

    The float is cash that exists, so a negative declaration is a field error rather than a
    business rule — nothing about the world is in the way, the number typed is impossible
    (README §6: 400 for validation).
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        raise _invalid("opening_float", "Opening float is required.")
    if isinstance(value, float):
        raise _invalid("opening_float", "Opening float must be a decimal amount, not a float.")
    try:
        amount = quantize_money(Decimal(str(value).strip()))
    except InvalidOperation, ValueError:
        raise _invalid("opening_float", "Opening float must be a valid amount.") from None
    if amount < 0:
        raise _invalid("opening_float", "Opening float cannot be negative.")
    if amount > MONEY_MAX:
        raise _invalid("opening_float", f"Opening float must not exceed {MONEY_MAX}.")
    return amount


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields`` (README §6)."""
    return ValidationError({field: [message]})


def _current_open_session() -> TradingSession:
    """Re-read the winning session after a lost insert race, under a locking read (§6).

    A locking read sees the latest committed row even under REPEATABLE READ, which a plain read
    would not once this transaction's snapshot was taken before the winner committed.
    """
    session = TradingSession.objects.select_for_update().filter(state=SessionState.OPEN).first()
    if session is None:
        raise RuntimeError("the one-open unique index fired but no open session is visible")
    return session
