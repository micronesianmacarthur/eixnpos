"""The Sales domain's stable refusals (spec §3-§6; PRD §1.2, §7, §9, §10, §12).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Two sentences are the PRD's own and are written once here so every caller reads the same text:
the already-open refusal (PRD §1.2) and the session-posted-during-tender refusal (PRD §7). The
rest are completion's refusals — the ones a sale cannot be written through (spec §3) — and the
reversals' (spec §4-§5): a sale that may not be voided or returned, a quantity that is more than
what is left, a refund total that is not the returned value.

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
USE_RETURN = "use_return"
USE_VOID = "use_void"
ALREADY_VOIDED = "already_voided"
OVER_RETURN = "over_return"
REFUND_MISMATCH = "refund_mismatch"

#: How each override reads in a refusal (users PRD §4.1 names the three).
APPROVAL_LABELS = {
    "PRICE_OVERRIDE": "the price override",
    "LINE_DISCOUNT": "the line discount",
    "CREDIT_OVERRIDE": "the credit override",
}


def session_reference(session: Any) -> str:
    """Render a session's public number: `S-` and six digits, past six digits unchanged (§2)."""
    return f"S-{session.number:06d}"


def sale_reference(number: int) -> str:
    """Render a sale's public number: zero-padded to six digits, past six unchanged (§2).

    Here rather than in `services` because the ledger, the receipt and the refusal messages all
    spell it, and one of them must not import another to get the format.
    """
    return f"{int(number):06d}"


def return_reference(number: int) -> str:
    """Render a return's public number: `RET-` and six digits, past six unchanged (§2)."""
    return f"RET-{int(number):06d}"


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


def use_return(sale: Any) -> BusinessRule:
    """409: this sale is in a posted session, so it is returned, never voided (§4; PRD §9.2).

    The sentence is `sales-manager` §5.5's hand-off wording, so the refusal the till receives
    and the one the list shows name the same action (decision S5 of that spec: one eligibility
    rule, two screens).
    """
    reference = f"{sale.number:06d}"
    return BusinessRule(
        USE_RETURN,
        "This sale's session was posted — use Return instead.",
        fields={"sale": reference},
        status_code=status.HTTP_409_CONFLICT,
    )


def use_void(sale: Any) -> BusinessRule:
    """409: this sale is still in the open session, so it is voided, never returned (§5; PRD §10.2).

    A return reverses takings that have already been counted; a sale the register has not posted
    is undone in place instead, which is cheaper and leaves no second document.
    """
    reference = f"{sale.number:06d}"
    return BusinessRule(
        USE_VOID,
        "This sale's session is still open — void it instead.",
        fields={"sale": reference},
        status_code=status.HTTP_409_CONFLICT,
    )


def already_voided(sale: Any) -> BusinessRule:
    """409: void is final, and a voided sale has no money left to give back (PRD §9.2, §12).

    The same refusal answers a second void and a return against a voided sale: both would pay
    out a value that the void has already reversed.
    """
    reference = f"{sale.number:06d}"
    return BusinessRule(
        ALREADY_VOIDED,
        f"Sale {reference} is already voided.",
        fields={"sale": reference},
        status_code=status.HTTP_409_CONFLICT,
    )


def no_open_session_for_return() -> BusinessRule:
    """409: a return posts into the current session, so one must be open (PRD §10.2, §13).

    The PRD gives this flow its own sentence — a return is not a sale, and "Open one to start
    selling" would send the operator to the wrong place.
    """
    return BusinessRule(
        NO_OPEN_SESSION,
        "Open a trading session to record a return.",
        status_code=status.HTTP_409_CONFLICT,
    )


def over_return(label: str, line_id: int, remaining: Decimal, requested: Decimal) -> BusinessRule:
    """409: more of a line came back than was sold less what already came back (§5 step 2).

    409 and not 422 because the same request can be corrected against the new figure the message
    carries — the concurrency case is exactly this refusal (PRD §10.5, §14).
    """
    return BusinessRule(
        OVER_RETURN,
        f"{label} has {remaining:.3f} left to return; {requested:.3f} was requested.",
        fields={
            "line_id": line_id,
            "remaining": str(remaining),
            "requested": str(requested),
        },
        status_code=status.HTTP_409_CONFLICT,
    )


def refund_mismatch(refunds: Decimal, returned_value: Decimal) -> BusinessRule:
    """422: the refunds must pay back exactly the returned lines' value (PRD §10.4).

    There is no change due and no over-refund on a return, so the only successful total is the
    returned value itself; both figures are in ``fields`` because the panel shows the difference.
    """
    return BusinessRule(
        REFUND_MISMATCH,
        f"Refunds add up to {_money(refunds)}, but the returned lines are worth "
        f"{_money(returned_value)}.",
        fields={"refunds": str(_money(refunds)), "returned_value": str(_money(returned_value))},
    )


def _money(value: Decimal) -> str:
    """Money as the 2dp string every message and every API boundary uses (ADR 0013)."""
    return f"{value:.2f}"
