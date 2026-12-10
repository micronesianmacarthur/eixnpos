"""The Sales domain's stable refusals (spec §3, §6; PRD §1.2, §7, §12).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Two sentences are the PRD's own and are written once here so every caller reads the same text:
the already-open refusal (PRD §1.2) and the session-posted-during-tender refusal (PRD §7). The
rest are completion's refusals — the ones a sale cannot be written through (spec §3).

Codes are API surface: snake_case, stable, never reused for a different rule.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import status

from eixnpos.core.errors import BusinessRule

ALREADY_OPEN = "already_open"
NO_OPEN_SESSION = "no_open_session"
SESSION_POSTED = "session_posted"
ZERO_TOTAL = "zero_total"
TENDER_MISMATCH = "tender_mismatch"
PRODUCT_ARCHIVED = "product_archived"
ON_ACCOUNT_NEEDS_CUSTOMER = "on_account_needs_customer"
CREDIT_NOT_ENABLED = "credit_not_enabled"
CUSTOMER_ARCHIVED = "customer_archived"
APPROVAL_REQUIRED = "approval_required"

#: How each override reads in a refusal (users PRD §4.1 names the three).
APPROVAL_LABELS = {
    "PRICE_OVERRIDE": "the price override",
    "LINE_DISCOUNT": "the line discount",
    "CREDIT_OVERRIDE": "the credit override",
}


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


def no_open_session() -> BusinessRule:
    """409: the store has never opened a session, so there is nothing to sell into (PRD §1.5)."""
    return BusinessRule(
        NO_OPEN_SESSION,
        "No trading session is open. Open one to start selling.",
        status_code=status.HTTP_409_CONFLICT,
    )


def session_posted(session: Any) -> BusinessRule:
    """409: the register was closed while the cart was open — the PRD's sentence, to the letter.

    The distinction from `no_open_session` is which session the till was selling into: a store
    with recorded sessions but none open has posted its batch (PRD §1.5, §7), while a store with
    no session at all has never started trading.
    """
    reference = session_reference(session)
    return BusinessRule(
        SESSION_POSTED,
        "The session was just posted — this sale was not completed.",
        fields={"session": reference},
        status_code=status.HTTP_409_CONFLICT,
    )


def zero_total() -> BusinessRule:
    """422: a sale of nothing is not a sale; zero-total sales are excluded (PRD §7)."""
    return BusinessRule(ZERO_TOTAL, "A sale cannot total zero.")


def tender_mismatch(tendered: Decimal, total: Decimal) -> BusinessRule:
    """422: the tenders do not settle the sale — the amount due is not zero (PRD §6.2).

    Both numbers are in ``fields`` because the till shows the shortfall or the change as it
    refuses, and neither is derivable from the other by a client that only sees one.
    """
    return BusinessRule(
        TENDER_MISMATCH,
        f"Tenders add up to {_money(tendered)}, but the sale total is {_money(total)}.",
        fields={"tendered": str(_money(tendered)), "total": str(_money(total))},
    )


def product_archived(product: Any) -> BusinessRule:
    """422: an archived product cannot be sold; it has left the catalogue (PRD §12)."""
    label = f"{product.sku} {product.name}"
    return BusinessRule(
        PRODUCT_ARCHIVED,
        f"{label} is archived — it cannot be sold.",
        fields={"product_id": product.id},
    )


def on_account_needs_customer() -> BusinessRule:
    """422: an On Account tender charges a customer's balance, so one must be attached (§5)."""
    return BusinessRule(
        ON_ACCOUNT_NEEDS_CUSTOMER,
        "An On Account tender needs a customer attached to the sale.",
    )


def credit_not_enabled(customer: Any) -> BusinessRule:
    """422: the attached customer has no credit profile to charge (customers PRD §2.4, §7)."""
    return BusinessRule(
        CREDIT_NOT_ENABLED,
        f"{customer.name} has no credit profile — the On Account tender is unavailable.",
        fields={"customer_id": customer.id},
    )


def customer_archived(customer: Any) -> BusinessRule:
    """422: an archived customer cannot be attached to a new sale (customers PRD §8).

    The sentence is the one that PRD gives the till: it tells the operator what to do instead,
    which is either pick an active customer or sell it as a walk-in.
    """
    return BusinessRule(
        CUSTOMER_ARCHIVED,
        "Customer is archived — select an active customer or use Walk-in.",
        fields={"customer_id": customer.id},
    )


def approval_required(action: str) -> BusinessRule:
    """403: a cashier cannot perform this override without a supervisor (users PRD §4.1, §4.5).

    403 rather than 422 because the sale is refused for who is asking, not for what is in the
    cart: with a manager's approval the same body completes (users PRD §4.1).
    """
    label = APPROVAL_LABELS.get(action, action)
    return BusinessRule(
        APPROVAL_REQUIRED,
        f"{label.capitalize()} needs a manager's approval.",
        fields={"action": action},
        status_code=status.HTTP_403_FORBIDDEN,
    )


def _money(value: Decimal) -> str:
    """Money as the 2dp string every message and every API boundary uses (ADR 0013)."""
    return f"{value:.2f}"
