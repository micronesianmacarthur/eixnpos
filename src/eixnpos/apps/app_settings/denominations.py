"""The Denominations tab: the one seam between App Settings and Close (PRD §7, spec §5).

`Denomination` is Close's table and this area edits it (PRD §4, §Data). The read that the tab
renders and the two writes it now offers all relay through this module, and `close.services` is
imported **inside** each function — exactly like the read always was — so importing
`app_settings.services` still pulls in no other app's models (spec §7 "Coupling"). Keeping the
relay outside `services` is what makes that possible: the static coupling check reads
`services.py`, and a function-local import there would still be a cross-app import.

The rules that do not need the other app stay where every other tab's rules live:
`app_settings.validation` refuses a non-2dp value, a missing reason and an unknown kind with the
field errors the form renders. The history row is written by
`app_settings.services.record_denomination_change`, inside the same transaction as the write, so
a denomination cannot be added or retired without its audit entry.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction

from . import services, validation

#: The audit `field` both writes record; `services.DENOMINATION_FIELD` names the same row.
FIELD = services.DENOMINATION_FIELD


def denomination_set() -> list[dict[str, Any]]:
    """Every row the editor lists, active first, retired still readable (PRD §7)."""
    from eixnpos.apps.close.services import denomination_set as close_denomination_set

    return close_denomination_set()


def create_denomination(
    actor: Any,
    value: Any,
    label: Any,
    kind: Any,
    reason: Any,
    *,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Add a coin or note after the last of its kind, with one audit row (PRD §7, §9).

    The value is money at 2dp and must be positive, the label is required and the pair
    `(value, kind)` is the table's identity. Validation runs before the other app is touched, so
    a rejected form never opens a transaction against Close's table.
    """
    clean_value = validation.clean_denomination_value(value)
    clean_label = validation.clean_denomination_label(label)
    clean_kind = validation.clean_denomination_kind(kind)
    reason_value = validation.clean_reason(reason)

    from eixnpos.apps.close.services import create_denomination as close_create

    with transaction.atomic():
        write = close_create(
            clean_value,
            clean_label,
            clean_kind,
            actor=actor,
            reason=reason_value,
            idempotency_key=idempotency_key,
        )
        if not write.replayed:
            services.record_denomination_change(
                actor,
                "created",
                {FIELD: (None, _describe(write.row))},
                reason_value,
            )
    return write.row


def retire_denomination(
    actor: Any,
    denomination_id: int,
    reason: Any,
    *,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Deactivate one row with a reason; never delete it (PRD §7, criterion 15).

    Retirement is a flag, so the row a historical close was counted against stays readable. A
    row that is already retired is left alone: the state the operator asked for already holds,
    and a second audit row would say nothing happened when nothing did.
    """
    reason_value = validation.clean_reason(reason)

    from eixnpos.apps.close.services import retire_denomination as close_retire

    with transaction.atomic():
        write = close_retire(
            denomination_id,
            actor=actor,
            reason=reason_value,
            idempotency_key=idempotency_key,
        )
        if write.changed and not write.replayed:
            services.record_denomination_change(
                actor,
                "retired",
                {FIELD: (_describe(write.row), None)},
                reason_value,
            )
    return write.row


def _describe(row: dict[str, Any]) -> str:
    """`$3 (BILL 3.00)` — what the history row records about the coin or note.

    The audit's subject is the settings singleton, so this string is the only place the history
    can say *which* denomination changed; the label alone would not distinguish a $1 coin from a
    $1 bill, and the value and kind cannot be looked up once the row's face is edited in admin.
    """
    return f"{row['label']} ({row['kind']} {row['value']})"
