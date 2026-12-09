"""The Customers domain's stable refusals (spec §2, §6; PRD §1.4, §2.5, §3.2, §3.3, §4.2).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Input rules — a missing name, a malformed email, a negative amount, a missing reason — are DRF
`ValidationError`s from `customers.validation` and answer ``400``. The builders here are state
rules: a stale optimistic-locking token answers ``409`` (state moved underneath the caller), and
everything else answers ``422`` because nothing the caller typed is invalid — the world is not
in the shape the operation needed.

Two messages are the PRD's to the character, because acceptance #7 and #5 quote them: the
archive refusal and the disable refusal. The rest are written here once so the screen, a script
and a test read the same sentence.

Codes are API surface: snake_case, stable, never reused for a different rule.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import status

from eixnpos.core.errors import BusinessRule
from eixnpos.core.money import quantize_money

VERSION_CONFLICT = "version_conflict"
CUSTOMER_ARCHIVED = "customer_archived"
CUSTOMER_ALREADY_ARCHIVED = "customer_already_archived"
CUSTOMER_NOT_ARCHIVED = "customer_not_archived"
ARCHIVE_BALANCE_OUTSTANDING = "archive_balance_outstanding"
OWNER_ARCHIVE_BLOCKED = "owner_archive_blocked"
OWNER_EXISTS = "owner_exists"
ALREADY_OWNER = "already_owner"
NOT_OWNER = "not_owner"
OWNER_BALANCE_OUTSTANDING = "owner_balance_outstanding"
OWNER_CONTRIBUTIONS_UNAPPLIED = "owner_contributions_unapplied"
CREDIT_LIMIT_EXCEEDED = "credit_limit_exceeded"
CREDIT_DISABLE_BALANCE_OUTSTANDING = "credit_disable_balance_outstanding"
CREDIT_LIMIT_BELOW_BALANCE = "credit_limit_below_balance"
PAYMENT_EXCEEDS_BALANCE = "payment_exceeds_balance"
NO_OWNER_ACCOUNT = "no_owner_account"
SETTLEMENT_EXCEEDS_OWNER_BALANCE = "settlement_exceeds_owner_balance"


def _money(value: Decimal) -> Decimal:
    """The 2dp rendering every message uses, so a refusal never prints `30.000`."""
    return quantize_money(value)


def version_conflict() -> BusinessRule:
    """409: the edit form was opened before another save changed the customer (PRD §11)."""
    return BusinessRule(
        VERSION_CONFLICT,
        "This customer was updated by someone else — reload and retry.",
        status_code=status.HTTP_409_CONFLICT,
    )


def customer_archived() -> BusinessRule:
    """422: an archived customer is read-only until restored (PRD §1.4)."""
    return BusinessRule(
        CUSTOMER_ARCHIVED,
        "This customer is archived; restore it before making changes.",
    )


def customer_archived_payment() -> BusinessRule:
    """422: no payment may land on an archived customer (PRD §4.1)."""
    return BusinessRule(
        CUSTOMER_ARCHIVED,
        "This customer is archived; no payments can be recorded.",
    )


def already_archived() -> BusinessRule:
    """422: archiving an archived customer is rejected, not a silent no-op (PRD §1.4)."""
    return BusinessRule(CUSTOMER_ALREADY_ARCHIVED, "This customer is already archived.")


def not_archived() -> BusinessRule:
    """422: restoring an active customer is rejected, not a silent no-op (PRD §1.4)."""
    return BusinessRule(CUSTOMER_NOT_ARCHIVED, "This customer is not archived.")


def archive_balance_outstanding(balance: Decimal) -> BusinessRule:
    """422: the PRD's exact archive refusal (PRD §1.4, acceptance #7)."""
    return BusinessRule(
        ARCHIVE_BALANCE_OUTSTANDING,
        f"Cannot archive a customer with an outstanding balance ({_money(balance):.2f}).",
        fields={"credit_balance": str(_money(balance))},
    )


def owner_archive_blocked(name: str) -> BusinessRule:
    """422: the owner account cannot be archived while flagged owner (PRD §3.4)."""
    return BusinessRule(
        OWNER_ARCHIVE_BLOCKED,
        f"{name} is the owner account; clear that flag before archiving it.",
    )


def owner_exists(name: str) -> BusinessRule:
    """422: another active owner exists; the PRD names it and does not auto-reassign (§3.2)."""
    return BusinessRule(
        OWNER_EXISTS,
        f"{name} is already the owner account; clear that flag first.",
    )


def already_owner(name: str) -> BusinessRule:
    """422: setting the flag on the current owner is a state refusal (PRD §3.2)."""
    return BusinessRule(ALREADY_OWNER, f"{name} is already the owner account.")


def not_owner(name: str) -> BusinessRule:
    """422: clearing a flag that is not set is a state refusal (PRD §3.3)."""
    return BusinessRule(NOT_OWNER, f"{name} is not the owner account.")


def owner_balance_outstanding(balance: Decimal) -> BusinessRule:
    """422: the owner must be fully settled before the flag can move (PRD §3.3)."""
    return BusinessRule(
        OWNER_BALANCE_OUTSTANDING,
        "Cannot clear the owner flag while the owner charge balance is outstanding "
        f"({_money(balance):.2f}).",
        fields={"credit_balance": str(_money(balance))},
    )


def owner_contributions_unapplied(total: Decimal) -> BusinessRule:
    """422: an unapplied contribution remainder also blocks clearing the flag (PRD §3.3)."""
    return BusinessRule(
        OWNER_CONTRIBUTIONS_UNAPPLIED,
        "Cannot clear the owner flag while owner contributions have an unapplied remainder "
        f"({_money(total):.2f}).",
        fields={"unapplied_contribution_total": str(_money(total))},
    )


def credit_limit_exceeded(customer: Any, amount: Decimal, available: Decimal) -> BusinessRule:
    """422: the charge is larger than the credit the customer has left (PRD §2.4).

    The id, the requested amount and the available credit are in ``fields`` because the till
    has to name both numbers when it refuses an On Account tender.
    """
    return BusinessRule(
        CREDIT_LIMIT_EXCEEDED,
        f"{customer.name} has {_money(available):.2f} of available credit; "
        f"{_money(amount):.2f} requested.",
        fields={
            "customer_id": customer.pk,
            "amount": str(_money(amount)),
            "available_credit": str(_money(available)),
        },
    )


def credit_disable_balance_outstanding(balance: Decimal) -> BusinessRule:
    """422: the PRD's exact disable refusal (PRD §2.5, acceptance #5)."""
    return BusinessRule(
        CREDIT_DISABLE_BALANCE_OUTSTANDING,
        "Cannot disable credit profile while the balance is outstanding.",
        fields={"credit_balance": str(_money(balance))},
    )


def credit_limit_below_balance(balance: Decimal) -> BusinessRule:
    """422: the PRD's exact lower-limit refusal (PRD §2.5, acceptance #4)."""
    return BusinessRule(
        CREDIT_LIMIT_BELOW_BALANCE,
        f"Credit limit cannot be lower than the current balance ({_money(balance):.2f}).",
        fields={"credit_balance": str(_money(balance))},
    )


def payment_exceeds_balance(balance: Decimal) -> BusinessRule:
    """422: no overpayment in v1 (PRD §4.2, §14)."""
    return BusinessRule(
        PAYMENT_EXCEEDS_BALANCE,
        f"The payment cannot exceed the outstanding balance ({_money(balance):.2f}).",
        fields={"credit_balance": str(_money(balance))},
    )


def no_owner_account() -> BusinessRule:
    """422: a settlement needs the flagged owner to credit (PRD §3.3, §3.6)."""
    return BusinessRule(
        NO_OWNER_ACCOUNT,
        "There is no active owner account to settle a contribution against.",
    )


def settlement_exceeds_owner_balance(amount: Decimal, balance: Decimal) -> BusinessRule:
    """422: a settlement cannot apply more than the owner currently owes (PRD §3.6).

    Raised under the owner row's lock, so the caller's whole transaction rolls back and neither
    the balance nor the contribution's remainder moved. Both numbers are in ``fields`` because
    the settlement dialog shows the ceiling it refused.
    """
    return BusinessRule(
        SETTLEMENT_EXCEEDS_OWNER_BALANCE,
        f"The owner charge balance is {_money(balance):.2f}; "
        f"{_money(amount):.2f} cannot be applied.",
        fields={
            "amount": str(_money(amount)),
            "owner_charge_balance": str(_money(balance)),
        },
    )
