"""The Sales kernel: the trading session, the only write path that creates a sale, and the two
reversals (§1-§5).

Views check the caller's role and shape a response; they never decide whether a session may be
opened, what a sale's number is, what it totals, or whether a sale may still be voided. That split
is what lets a script and a test receive the same refusal as the sale screen (AGENTS.md §2).

What this module imports is the coupling budget of docs/spec/README.md §2.1 and nothing more: this
app's own `models`, `errors` and `validation`, the shared kernel (`core.money`, `core.sequences`,
`core.idempotency`, `core.auth`), and the four declared service partners — `inventory.services`
(`assert_stockable`, `consume_fifo`, `get_product`, `restore_stock`), `customers.services`
(`charge_account`, `release_credit`, `get`), `app_settings.services` (`tax_rate_for`, `shop_tz`)
and `users.services` (`verify_approver`). No other app's **models** are imported: every cross-app
read is a DTO or a function call (README §2.1 rule 1).

Completion is one transaction, and the order is the one spec §3 fixes: the session lock, the cart
and tender validation, the tax extraction, the stock pre-check, the overrides a cashier needs a
second signature for (a price override or a line discount — an On Account tender is not one,
decision S6), and only then the documents — number, sale, lines, tenders, approvals, the credit
charge and the audit. A void (§4) and a return (§5) are the same shape: the sale's row lock first,
so a second reversal of the same units waits and is then refused on the quantities it can see. The
lock order is sale → session → reversal lines → product and FIFO layers → customer, which keeps the
inventory → customers order README §2.1 rule 6 names.

Four mechanism points the spec left silent are settled in the docstrings below and written back
into §4/§5 in this branch: the order in which tax is extracted from a tax-inclusive price, the
unit cost a line spanning several FIFO layers captures (§3), the value of a partially returned
line and the pro-rata split's rounding rule, and what a reversal does with an on-account portion
the customer's balance cannot absorb (§5).

The session's opening float is declared when the session opens. The prefill with the previous
close's kept float is a read of the close register's last `CloseRecord` and belongs to the `close`
app's service — it is named here so nobody improvises a stored copy of it on this table.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings.services import shop_tz, tax_rate_for
from eixnpos.apps.customers.services import charge_account, release_credit
from eixnpos.apps.customers.services import get as get_customer
from eixnpos.apps.inventory.services import (
    ProductDTO,
    assert_stockable,
    consume_fifo,
    get_product,
    restore_stock,
)
from eixnpos.apps.users.services import verify_approver
from eixnpos.core.auth import require_role
from eixnpos.core.idempotency import fingerprint
from eixnpos.core.idempotency import guard as idempotency_guard
from eixnpos.core.money import quantize_money, quantize_quantity, round_half_up
from eixnpos.core.pagination import DEFAULT_PAGE_SIZE
from eixnpos.core.sequences import next_number

from . import (
    errors,
    ledger,
    reporting,  # noqa: F401 - `sales.services.reporting` is the documented path (§2.1)
    validation,
)
from .models import (
    Approval,
    ApprovalAction,
    RefundLine,
    ReturnState,
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleAuditEntry,
    SaleLine,
    SaleState,
    SessionState,
    TenderLine,
    TenderMethod,
    TradingSession,
    TradingSessionAuditEntry,
)

#: The largest amount `DECIMAL(12,2)` can hold; anything above it is a field error, not a crash.
MONEY_MAX = Decimal("9999999999.99")

#: Zero at the money and quantity boundaries, so a sum of nothing is still a 2dp `Decimal`.
ZERO = Decimal("0.00")

#: The idempotency scopes (README §6: `<app>.<operation>`).
SALE_SCOPE = "sales.complete"
VOID_SCOPE = "sales.void"
RETURN_SCOPE = "sales.return"

#: The two roles that may override, refund and take a cheque without a second signature
#: (users PRD §4.2, sales PRD §"Users and permissions"). Role strings, not an imported enum:
#: `users.models` is another app's model module (README §2.1 rule 1).
MANAGER_ROLES = ("MANAGER", "ADMIN")

#: `inventory.models.Source.SALE`, `SALE_VOID` and `RETURN`, and `Product.Kind.STOCKED`, by
#: value: a reference, not a model import. The ledger names the operation that moved the stock —
#: inventory's vocabulary is the one stored, so a restore is never a third spelling of a void.
SALE_SOURCE = "SALE"
VOID_SOURCE = "SALE_VOID"
RETURN_SOURCE = "RETURN"
STOCKED_KIND = "STOCKED"

#: The explanation a refund line carries when credit could not absorb a returned on-account
#: portion and the money went back in cash — PRD §10.4's sentence, written once (§5 step 5).
NO_BALANCE_NOTE = "Customer has no outstanding balance — this portion is refunded in cash."

#: The two document titles PRD §8.1 fixes: money paid at the counter is a `RECEIPT`, any part
#: charged to an account is an `INVOICE`. Constants because the till's completion response, the
#: receipt route and Sales Manager's re-display must spell them the same way.
RECEIPT_TITLE = "RECEIPT"
INVOICE_TITLE = "INVOICE"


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


@dataclass(frozen=True, slots=True)
class SessionDTO:
    """The session bar's row (PRD §1.2, §1.4; spec §6).

    `age_minutes` is the visible evidence that a session was left open (PRD §1.4): computed from
    the shop's clock on every read rather than stored, so nothing has to keep it true.
    """

    id: int
    number: int
    reference: str
    state: str
    opened_by_id: int
    opened_by: str
    opened_at: Any
    age_minutes: int
    opening_float: Decimal


def current_session(now: Any = None) -> SessionDTO | None:
    """The store's open session, or `None` when none is open (PRD §1.2, §1.4; spec §6).

    Read-only, and deliberately so: an old session is **shown**, never closed, because no timer,
    schedule or threshold opens or posts one (PRD §1.4). `now` is injectable so a test can age a
    session without waiting for one.
    """
    session = (
        TradingSession.objects.filter(state=SessionState.OPEN).select_related("opened_by").first()
    )
    if session is None:
        return None
    return session_dto(session, now=now)


def session_dto(session: TradingSession, now: Any = None) -> SessionDTO:
    """Shape one session for the session bar — the same row after an open and after a poll."""
    moment = now or timezone.now()
    age = moment - session.opened_at
    return SessionDTO(
        id=session.pk,
        number=session.number,
        reference=session_reference(session),
        state=session.state,
        opened_by_id=session.opened_by_id,
        opened_by=session.opened_by.display_name,
        opened_at=session.opened_at,
        age_minutes=max(0, int(age.total_seconds() // 60)),
        opening_float=quantize_money(session.opening_float),
    )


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


# ---------------------------------------------------------------------------------- posting


def lock_session_for_post(session: Any) -> TradingSession:
    """Lock the session the close register is about to post, refusing anything not `OPEN`.

    The close register never issues `SELECT … FOR UPDATE` against a sales table (README §2.1
    rule 2, close spec §4 step 1): it calls this, inside its commit transaction, and receives the
    locked row. A session another transaction posted while this one waited is caught here with
    the PRD's `session_posted` refusal (409), which is the same code `complete_sale()` answers
    after the post — one state conflict, one code.

    A row that no longer exists is not a state conflict, so it raises `DoesNotExist` rather than
    pretending the session was posted.
    """
    locked = TradingSession.objects.select_for_update().get(pk=_session_pk(session))
    if locked.state != SessionState.OPEN:
        raise errors.session_posted(locked)
    return locked


def mark_session_posted(session: Any, actor: Any, at: Any = None) -> TradingSession:
    """Move the session `OPEN → POSTED`, stamping who and when, and write its audit row (§4.6).

    Called by the close register **inside** its commit transaction, after the close record and
    its lines are written, so a session cannot be posted without its record (PRD "Data and
    audit requirements"). The row is re-read under a lock, so a second close that got past its
    own read is refused with `session_posted` rather than posting twice.

    The `session_posted` **event is deliberately not emitted here** (close spec §4 step 7): the
    register emits it after this call, still inside the same transaction, because the event's
    contract is "the close has committed its record" and this function only knows about the
    session. Emitting here would let a future caller fire the freeze without a close record.

    The audit row is Sales' own trail (`TradingSessionAuditEntry`): `state` is the field that
    changed, one row, `posted_at` the instant stored on it.
    """
    moment = at or timezone.now()
    with transaction.atomic():
        entity = TradingSession.objects.select_for_update().get(pk=_session_pk(session))
        if entity.state != SessionState.OPEN:
            raise errors.session_posted(entity)
        entity.state = SessionState.POSTED
        entity.posted_by = actor
        entity.posted_at = moment
        entity.save()
        TradingSessionAuditEntry.record(
            actor,
            "posted",
            entity,
            {
                "state": (SessionState.OPEN, SessionState.POSTED),
                "posted_at": (None, moment),
            },
        )
    return entity


def _session_pk(session: Any) -> int:
    """The pk of a session given as an instance or as its id — both are the caller's call."""
    if isinstance(session, bool):
        raise TypeError(f"expected a TradingSession or its id, got {type(session).__name__}")
    if isinstance(session, int):
        return session
    pk = getattr(session, "pk", None)
    if pk is None:
        raise TypeError(f"expected a TradingSession or its id, got {type(session).__name__}")
    return int(pk)


# ------------------------------------------------------------------------------ completion (§3)


@dataclass(frozen=True, slots=True)
class SaleLineDTO:
    """One line of a completed sale, as the receipt and the ledger read it (spec §1).

    The snapshots are the ones stored, not a join: the rate that was applied, the SKU and the name
    the customer saw, and the cost a void or return restores at.
    """

    id: int
    product_id: int
    sku: str
    name: str
    qty: Decimal
    unit_price: Decimal
    discount_pct: Decimal | None
    discount_amount: Decimal
    line_total: Decimal
    tax_category_id: int
    tax_rate_applied: Decimal
    unit_cost: Decimal


@dataclass(frozen=True, slots=True)
class SaleTenderDTO:
    """One payment against the sale: how much, by which method, and the change it produced."""

    id: int
    method: str
    amount: Decimal
    change_due: Decimal | None
    at: Any
    cashier_id: int


@dataclass(frozen=True, slots=True)
class SaleApprovalDTO:
    """One supervisor approval recorded on the sale (decision S2, users PRD §4.4)."""

    id: int
    action: str
    actor_id: int
    approver_id: int
    reason: str
    old_value: str | None
    new_value: str | None
    at: Any


@dataclass(frozen=True, slots=True)
class SaleDTO:
    """A completed sale as its caller receives it: the header, its lines and its payments."""

    id: int
    number: int
    reference: str
    session_id: int
    session_reference: str
    customer_id: int | None
    cashier_id: int
    state: str
    subtotal: Decimal
    discount_total: Decimal
    tax_total: Decimal
    total: Decimal
    completed_at: Any
    lines: tuple[SaleLineDTO, ...]
    tenders: tuple[SaleTenderDTO, ...]
    approvals: tuple[SaleApprovalDTO, ...]


@dataclass(frozen=True, slots=True)
class _PlannedLine:
    """A cart line with its product resolved, its money computed and its tax extracted (§3)."""

    product: ProductDTO
    qty: Decimal
    unit_price: Decimal
    catalog_price: Decimal | None
    discount_pct: Decimal | None
    discount_amount: Decimal
    gross: Decimal
    line_total: Decimal
    tax_rate: Decimal
    tax_amount: Decimal

    @property
    def price_overridden(self) -> bool:
        """Whether the charged price differs from the catalogue's — a price override (PRD §4.2)."""
        return self.catalog_price is not None and self.unit_price != self.catalog_price

    @property
    def stocked(self) -> bool:
        """Whether this line moves stock; a non-stock product moves money only (PRD §1)."""
        return self.product.kind == STOCKED_KIND


@dataclass(frozen=True, slots=True)
class _AuthorisedApproval:
    """One approval that was granted, with the values the `Approval` row and the audit carry."""

    action: str
    approver: Any
    reason: str
    old_value: str | None
    new_value: str | None


def complete_sale(
    actor: Any,
    cart: Any,
    tenders: Any,
    approvals: Any = None,
    idempotency_key: str | None = None,
) -> SaleDTO:
    """Complete a sale: the one write path that creates one (spec §3, ADR 0006).

    `cart` is either `{"customer": <id>, "lines": [...]}` or the bare line list — the same sale
    with no customer attached, which is a walk-in (PRD §5). Each line names a product, a quantity
    and, optionally, a price and one discount; `tenders` is the money, one line per method, with
    `change_due` on cash only (PRD §6). `approvals` carries a supervisor's authorisation for the
    overrides a cashier may not perform alone — a price override or a line discount (users PRD §4);
    a manager or admin needs none, and an On Account tender is never an approval (decision S6).

    Everything happens in one transaction and in §3's order: the session is locked, the cart and
    the tenders are validated, each line's tax is extracted, every stocked line is checked against
    its layers before anything is written, the overrides are authorised, and only then the sale —
    its number, its lines, its tenders, its approvals, the credit charge and the audit. A refusal
    anywhere leaves no sale, no burnt number and no tender behind: the caller sees one error and the
    till's state is unchanged (spec §8 "Atomicity").

    `idempotency_key` claims the `sales.complete` scope for the caller's transaction: a replay
    returns the sale the first submission wrote, while a key reused with a different body is a
    `409` (README §6). A replay reads the sale back, so the caller cannot tell the two apart.
    """
    require_role(actor)

    customer_id, lines = validation.clean_cart(cart)
    tender_inputs = validation.clean_tenders(tenders)
    approval_inputs = validation.clean_approvals(approvals)

    if idempotency_key is None:
        return _complete(actor, customer_id, lines, tender_inputs, approval_inputs, None)

    proof = fingerprint(
        actor=actor,
        payload=_fingerprint_payload(customer_id, lines, tender_inputs, approval_inputs),
    )
    with idempotency_guard(SALE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return _sale_dto(cast(Sale, claim.result(Sale)))
        dto = _complete(actor, customer_id, lines, tender_inputs, approval_inputs, idempotency_key)
        claim.complete(Sale.objects.get(pk=dto.id))
    return dto


def sale_reference(number: int) -> str:
    """Render a sale's public number: zero-padded to six digits, past six unchanged (§2).

    The format itself lives in `errors` beside the session's, so the ledger and a refusal cannot
    spell the same document two ways.
    """
    return errors.sale_reference(number)


def _complete(
    actor: Any,
    customer_id: int | None,
    lines: list[validation.LineInput],
    tenders: list[validation.TenderInput],
    approvals: list[validation.ApprovalInput],
    idempotency_key: str | None,
) -> SaleDTO:
    """The transaction itself: §3's steps in §3's order (see `complete_sale`)."""
    with transaction.atomic():
        session = _lock_open_session()
        on_date = timezone.localdate(timezone=shop_tz())
        plan = [_plan_line(line, on_date) for line in lines]
        total, discount_total, tax_total = _totals(plan)

        _assert_tenders(tenders, total, actor)
        customer = _attached_customer(customer_id)
        _assert_on_account(tenders, customer)

        # §3 step 3: every line's availability is proved before the first write, so a shortfall on
        # the last line leaves the earlier ones — and the number — untouched (spec §8).
        assert_stockable([(line.product.id, line.qty) for line in plan if line.stocked])

        # §3 step 4: the overrides, which a cashier may not perform alone (users PRD §4).
        authorised = _authorise(actor, plan, tenders, approvals, customer)

        # §3 step 5: the document itself. The header is written before the consumption so each
        # movement's `source_id` names the sale it belongs to; one transaction, so a refusal in
        # the loop below takes the header and its number with it.
        number = next_number("sale")
        sale = Sale.objects.create(
            number=number,
            session=session,
            customer_id=customer_id,
            cashier=actor,
            subtotal=quantize_money(total - tax_total),
            discount_total=discount_total,
            tax_total=tax_total,
            total=total,
            idempotency_key=idempotency_key,
        )

        for line in plan:
            unit_cost = _consume(line, sale, actor)
            _write_line(sale, line, unit_cost)

        _write_tenders(sale, tenders, actor)
        _write_approvals(sale, actor, authorised)
        _charge_on_account(sale, tenders, customer)

        SaleAuditEntry.record(actor, "completed", sale)
        for granted in authorised:
            SaleAuditEntry.record(
                actor,
                "override",
                sale,
                {granted.action: (granted.old_value, granted.new_value)},
                reason=granted.reason,
            )

    return _sale_dto(sale)


def _lock_open_session() -> TradingSession:
    """Lock the store's open session, or refuse the completion before anything is written (§3.1).

    A locking read sees the latest committed row, so a session posted while this transaction
    waited for the lock is caught here with the PRD's own sentence (PRD §7). The tie-break when
    nothing is open: a store that has never opened a session answers `no_open_session` (there is
    nothing to sell into — PRD §1.5), while recorded sessions with none open mean the batch was
    posted under the cart, which is `session_posted`.
    """
    session = TradingSession.objects.select_for_update().filter(state=SessionState.OPEN).first()
    if session is not None:
        return session

    latest = TradingSession.objects.order_by("-number").first()
    if latest is None:
        raise errors.no_open_session()
    raise errors.session_posted(latest)


def _plan_line(line: validation.LineInput, on_date: Any) -> _PlannedLine:
    """Resolve one cart line: product, price, discount, its tax rate and the tax it includes.

    **The tax extraction order** (spec §3, written back in this branch): the catalogue price
    includes tax, so the line's money is settled first — gross `qty x unit_price`, less the one
    discount — and only then is the tax pulled **out of** that net line total::

        tax = round_half_up(line_total x rate / (100 + rate))

    Rounded per line, half-up, at the 2dp money boundary; `tax_total` is the sum of those figures
    and `subtotal` is `total - tax_total`, so the net is derived once from the gross and never
    recomputed from anything else (two roundings of one figure can disagree by a cent).
    """
    product = get_product(line.product_id)
    if not product.is_active:
        raise errors.product_archived(product)

    catalog = None if product.retail_price is None else quantize_money(product.retail_price)
    unit_price = catalog if line.unit_price is None else line.unit_price
    if unit_price is None:
        raise _invalid("cart", f"{product.sku} {product.name} has no retail price — set one first.")

    gross = quantize_money(line.qty * unit_price)
    discount_amount = _discount_amount(line, gross, product)

    rate = tax_rate_for(product.tax_category_id, on_date).rate
    line_total = quantize_money(gross - discount_amount)
    tax_amount = round_half_up(line_total * rate / (Decimal(100) + rate))

    return _PlannedLine(
        product=product,
        qty=line.qty,
        unit_price=unit_price,
        catalog_price=catalog,
        discount_pct=line.discount_pct,
        discount_amount=discount_amount,
        gross=gross,
        line_total=line_total,
        tax_rate=rate,
        tax_amount=tax_amount,
    )


def _discount_amount(line: validation.LineInput, gross: Decimal, product: ProductDTO) -> Decimal:
    """The money one line's discount removes: a percentage of the gross, or a fixed amount."""
    if line.discount_pct is not None:
        return quantize_money(gross * line.discount_pct / Decimal(100))
    if line.discount_amount is not None:
        if line.discount_amount > gross:
            raise _invalid(
                "cart",
                f"{product.sku} {product.name}: the discount is more than the line is worth.",
            )
        return line.discount_amount
    return Decimal("0.00")


def _totals(lines: list[_PlannedLine]) -> tuple[Decimal, Decimal, Decimal]:
    """`(total, discount_total, tax_total)`, each a 2dp sum of the planned lines (§3)."""
    total = quantize_money(sum((line.line_total for line in lines), Decimal("0.00")))
    discount_total = quantize_money(sum((line.discount_amount for line in lines), Decimal("0.00")))
    tax_total = quantize_money(sum((line.tax_amount for line in lines), Decimal("0.00")))

    if total > MONEY_MAX:
        raise _invalid("cart", f"A sale must not exceed {MONEY_MAX}.")
    if total == 0:
        raise errors.zero_total()
    return total, discount_total, tax_total


def _assert_tenders(tenders: list[validation.TenderInput], total: Decimal, actor: Any) -> None:
    """The tenders must settle the sale exactly, and a cheque is a manager's to take (PRD §6.1).

    Cash may over-tender, and the change it produces is what makes the arithmetic settle: the
    sale is paid when `sum(amount) - sum(change_due) == total`. Card and cheque tender the exact
    amount, and their change is refused by the field validation before this runs.
    """
    for tender in tenders:
        if tender.method == TenderMethod.CHEQUE:
            require_role(actor, *MANAGER_ROLES)

    tendered = quantize_money(sum((tender.amount for tender in tenders), Decimal("0.00")))
    change = quantize_money(
        sum((tender.change_due or Decimal("0.00") for tender in tenders), Decimal("0.00"))
    )
    settled = quantize_money(tendered - change)
    if settled != total:
        raise errors.tender_mismatch(settled, total)


def _attached_customer(customer_id: int | None) -> Any:
    """The customer attached to the sale, or `None` for a walk-in (PRD §5, customers PRD §8)."""
    if customer_id is None:
        return None
    customer = get_customer(customer_id)
    if not customer.is_active:
        raise errors.customer_archived(customer)
    return customer


def _assert_on_account(tenders: list[validation.TenderInput], customer: Any) -> None:
    """An On Account tender needs a customer with a credit profile to charge (PRD §5, §6.1).

    Whether the customer has the *credit* left is not decided here: `customers.services
    .charge_account` owns that ceiling, checks it under the customer's row lock, and names both
    the requested amount and the available credit when it refuses — so the till reads one
    refusal for one rule instead of two that could disagree.
    """
    if not any(tender.method == TenderMethod.ON_ACCOUNT for tender in tenders):
        return
    if customer is None:
        raise errors.on_account_needs_customer()
    if not customer.credit_enabled:
        raise errors.credit_not_enabled(customer)


def _authorise(
    actor: Any,
    plan: list[_PlannedLine],
    tenders: list[validation.TenderInput],
    approvals: list[validation.ApprovalInput],
    customer: Any,
) -> list[_AuthorisedApproval]:
    """Authorise this sale's overrides and return the approvals to record (users PRD §4).

    A manager or admin performs the gated actions themselves and needs no second signature
    (users PRD §4.2). A cashier's price override or line discount is refused unless a supervisor's
    username and PIN verify — the verification is `users.services.verify_approver`, which owns
    eligibility, the lockout counter and the auth trail, and here inside the completion's
    transaction a refusal rolls the whole sale back with it.

    An On Account tender is **not** one of these actions (decision S6): `charge_account` holds the
    customer's available credit as the ceiling for every role, so there is nothing for a second
    signature to authorise.

    Supply an approval only for an action the sale performs: one for an action that is not
    happening (or for a manager's sale) is a malformed request, because the row would claim
    somebody authorised something nobody did (decision S2 records the sale, not a line).
    """
    required = _required_actions(actor, plan)
    supplied = {entry.action: entry for entry in approvals}

    unexpected = sorted(set(supplied) - set(required))
    if unexpected:
        raise _invalid(
            "approvals",
            f"This sale performs no action that {', '.join(unexpected)} would authorise.",
        )
    missing = [action for action in required if action not in supplied]
    if missing:
        raise errors.approval_required(missing[0])

    authorised: list[_AuthorisedApproval] = []
    for action in required:
        entry = supplied[action]
        approver = verify_approver(actor, entry.approver, entry.pin)
        old_value, new_value = _approval_values(action, plan, customer, tenders)
        authorised.append(
            _AuthorisedApproval(
                action=action,
                approver=approver,
                reason=entry.reason,
                old_value=entry.old_value if entry.old_value is not None else old_value,
                new_value=entry.new_value if entry.new_value is not None else new_value,
            )
        )
    return authorised


def _required_actions(actor: Any, plan: list[_PlannedLine]) -> list[str]:
    """The approval actions this sale performs, which a cashier may not do alone (PRD §20).

    Only a price override and a line discount are gated. An On Account tender is **not** an
    approval action (decision S6): the capability matrix lists Pay on account as a cashier's, the
    till sells to the customer's available credit, and `charge_account` refuses the amount above
    it for every role (customers PRD §2.4) — so there is nothing for a supervisor to authorise.
    """
    if actor.role in MANAGER_ROLES:
        return []
    actions: list[str] = []
    if any(line.price_overridden for line in plan):
        actions.append(ApprovalAction.PRICE_OVERRIDE)
    if any(line.discount_amount for line in plan):
        actions.append(ApprovalAction.LINE_DISCOUNT)
    return actions


def _approval_values(
    action: str,
    plan: list[_PlannedLine],
    customer: Any,
    tenders: list[validation.TenderInput],
) -> tuple[str | None, str | None]:
    """The `(old, new)` text an approval records when the caller named neither (users §4.4).

    Decision S2 attaches the row to the sale, so the per-line detail lives in these two columns:
    the price or discount each affected line had and what it was changed to, or — for a
    `CREDIT_OVERRIDE` row written before decision S6 overturned that gate — the credit the
    customer had and the charge that was made. Nothing new produces the last case; it stays so an
    old sale's row can still be rendered.
    """
    if action == ApprovalAction.PRICE_OVERRIDE:
        changed = [line for line in plan if line.price_overridden]
        return (
            ", ".join(f"{line.product.sku} {line.catalog_price:.2f}" for line in changed),
            ", ".join(f"{line.product.sku} {line.unit_price:.2f}" for line in changed),
        )
    if action == ApprovalAction.LINE_DISCOUNT:
        changed = [line for line in plan if line.discount_amount]
        return (
            "no discount",
            ", ".join(f"{line.product.sku} -{line.discount_amount:.2f}" for line in changed),
        )
    if action == ApprovalAction.CREDIT_OVERRIDE:
        charged = quantize_money(
            sum(
                (tender.amount for tender in tenders if tender.method == TenderMethod.ON_ACCOUNT),
                Decimal("0.00"),
            )
        )
        name = customer.name if customer is not None else "walk-in"
        available = customer.available_credit if customer is not None else Decimal("0.00")
        return (
            f"{name} {available:.2f} available credit",
            f"{charged:.2f} charged to account",
        )
    return None, None


def _consume(line: _PlannedLine, sale: Sale, actor: Any) -> Decimal:
    """Take the line's quantity from the oldest layers and return the cost it captured (§3.5).

    **The unit cost of a line spanning several layers** (spec §3, written back in this branch):
    the quantity is taken oldest-first — that is `inventory.services.consume_fifo`'s job — and the
    cost the line stores is the **weighted average of the layers actually consumed**::

        unit_cost = round_half_up(sum(qty_taken x layer_cost) / sum(qty_taken))

    quantised half-up to the 2dp the column holds, so a line of 2.000 bought at 1.00 and 1.000 at
    4.00 captures 2.00 rather than whichever layer happened to be taken last. `restore_stock`
    later reverses the line at exactly this figure (PRD §9.4), which is why it is the weighted
    cost and not a layer pointer: the void or return may land after the layers have been consumed
    downstream.

    A non-stock product has no layers to take from and captures its catalogue cost instead, or
    zero when it has none; the line still moves money (PRD §10.5).
    """
    if not line.stocked:
        return quantize_money(line.product.cost_price or Decimal("0.00"))

    layers = consume_fifo(line.product.id, line.qty, (SALE_SOURCE, sale.pk), actor)
    taken = sum((layer.qty for layer in layers), Decimal("0"))
    if taken == 0:
        return Decimal("0.00")
    value = sum((layer.qty * layer.unit_cost for layer in layers), Decimal("0"))
    return quantize_money(value / taken)


def _write_line(sale: Sale, line: _PlannedLine, unit_cost: Decimal) -> SaleLine:
    """Insert the line with the snapshots the receipt and every later reversal read (§1)."""
    return SaleLine.objects.create(
        sale=sale,
        product_id=line.product.id,
        sku_snapshot=line.product.sku,
        name_snapshot=line.product.name,
        qty=line.qty,
        unit_price=line.unit_price,
        discount_pct=line.discount_pct,
        discount_amount=line.discount_amount,
        line_total=line.line_total,
        tax_category_id=line.product.tax_category_id,
        tax_rate_applied=line.tax_rate,
        unit_cost=unit_cost,
    )


def _write_tenders(sale: Sale, tenders: list[validation.TenderInput], actor: Any) -> None:
    """Insert one tender line per method, stamped with who took the money and when (PRD §6.2)."""
    for tender in tenders:
        TenderLine.objects.create(
            sale=sale,
            method=tender.method,
            amount=tender.amount,
            cashier=actor,
            change_due=tender.change_due,
        )


def _write_approvals(sale: Sale, actor: Any, authorised: list[_AuthorisedApproval]) -> None:
    """Record one immutable `Approval` row per authorised override (decision S2, PRD §4.4)."""
    for granted in authorised:
        Approval.objects.create(
            sale=sale,
            action=granted.action,
            actor=actor,
            approver=granted.approver,
            reason=granted.reason,
            old_value=granted.old_value,
            new_value=granted.new_value,
        )


def _charge_on_account(sale: Sale, tenders: list[validation.TenderInput], customer: Any) -> None:
    """Charge each on-account tender to the customer, inside this transaction (README §2.1)."""
    for tender in tenders:
        if tender.method == TenderMethod.ON_ACCOUNT:
            charge_account(customer.id, tender.amount, sale)


def _fingerprint_payload(
    customer_id: int | None,
    lines: list[validation.LineInput],
    tenders: list[validation.TenderInput],
    approvals: list[validation.ApprovalInput],
) -> dict[str, Any]:
    """The completed body as a stable mapping, so a replay and a reuse are told apart (§6).

    Built from the cleaned values, not from the raw submission: `"5"` and `"5.00"` are the same
    request, and a replay must not answer `409` because the client re-serialised a number.
    """
    return {
        "customer": customer_id,
        "lines": [
            {
                "product_id": line.product_id,
                "qty": str(line.qty),
                "unit_price": None if line.unit_price is None else str(line.unit_price),
                "discount_pct": None if line.discount_pct is None else str(line.discount_pct),
                "discount_amount": (
                    None if line.discount_amount is None else str(line.discount_amount)
                ),
            }
            for line in lines
        ],
        "tenders": [
            {
                "method": tender.method,
                "amount": str(tender.amount),
                "change_due": None if tender.change_due is None else str(tender.change_due),
            }
            for tender in tenders
        ],
        "approvals": [
            {
                "action": entry.action,
                "approver": entry.approver,
                "pin": entry.pin,
                "reason": entry.reason,
                "old_value": entry.old_value,
                "new_value": entry.new_value,
            }
            for entry in approvals
        ],
    }


def _sale_dto(sale: Sale) -> SaleDTO:
    """Read a written sale back as its DTO — the same shape for a completion and for a replay."""
    return SaleDTO(
        id=sale.pk,
        number=sale.number,
        reference=sale_reference(sale.number),
        session_id=sale.session_id,
        session_reference=errors.session_reference(sale.session),
        customer_id=sale.customer_id,
        cashier_id=sale.cashier_id,
        state=sale.state,
        subtotal=sale.subtotal,
        discount_total=sale.discount_total,
        tax_total=sale.tax_total,
        total=sale.total,
        completed_at=sale.completed_at,
        lines=tuple(
            SaleLineDTO(
                id=line.pk,
                product_id=line.product_id,
                sku=line.sku_snapshot,
                name=line.name_snapshot,
                qty=line.qty,
                unit_price=line.unit_price,
                discount_pct=line.discount_pct,
                discount_amount=line.discount_amount,
                line_total=line.line_total,
                tax_category_id=line.tax_category_id,
                tax_rate_applied=line.tax_rate_applied,
                unit_cost=line.unit_cost,
            )
            for line in SaleLine.objects.filter(sale=sale).order_by("pk")
        ),
        tenders=tuple(
            SaleTenderDTO(
                id=tender.pk,
                method=tender.method,
                amount=tender.amount,
                change_due=tender.change_due,
                at=tender.at,
                cashier_id=tender.cashier_id,
            )
            for tender in TenderLine.objects.filter(sale=sale).order_by("pk")
        ),
        approvals=tuple(
            SaleApprovalDTO(
                id=approval.pk,
                action=approval.action,
                actor_id=approval.actor_id,
                approver_id=approval.approver_id,
                reason=approval.reason,
                old_value=approval.old_value,
                new_value=approval.new_value,
                at=approval.at,
            )
            for approval in Approval.objects.filter(sale=sale).order_by("pk")
        ),
    )


# ----------------------------------------------------------------------------------- receipt (§6)


@dataclass(frozen=True, slots=True)
class ReceiptLineDTO:
    """One itemised line of a receipt, at the snapshots the sale captured (PRD §8.1)."""

    sku: str
    name: str
    qty: Decimal
    unit_price: Decimal
    discount: Decimal
    line_total: Decimal


@dataclass(frozen=True, slots=True)
class ReceiptTenderDTO:
    """One tender as the receipt prints it: how, how much, and the change it produced."""

    method: str
    label: str
    amount: Decimal
    change_due: Decimal | None


@dataclass(frozen=True, slots=True)
class ReceiptDocumentDTO:
    """One document a sale prints: the `RECEIPT` for money taken, the `INVOICE` for credit.

    A mixed sale renders both under one sale number (PRD §8.1): each entry carries the figure
    that document totals, so neither the till nor Sales Manager has to split a tender mix itself.
    """

    title: str
    total: Decimal


@dataclass(frozen=True, slots=True)
class ReceiptVoidDTO:
    """The marker a voided sale carries: when, by whom and why (PRD §9.4, §8.1)."""

    at: Any
    by: str
    reason: str


@dataclass(frozen=True, slots=True)
class ReceiptDTO:
    """The one receipt payload the till and Sales Manager both render (PRD §8.1; spec §6).

    `title` is `INVOICE` when any tender was on account and `RECEIPT` otherwise, and `documents`
    carries the tender mix as one entry per document a mixed sale prints — the money taken and the
    amount charged to the account — under the one sale number.
    """

    number: str
    at: Any
    session_reference: str
    cashier: str
    customer: str | None
    title: str
    lines: tuple[ReceiptLineDTO, ...]
    subtotal: Decimal
    tax_included: Decimal
    discounts: Decimal
    total: Decimal
    tenders: tuple[ReceiptTenderDTO, ...]
    change_due: Decimal
    documents: tuple[ReceiptDocumentDTO, ...]
    voided: ReceiptVoidDTO | None


def get_sale(reference: Any) -> Sale:
    """The sale a till route names by its number (spec §2, §6).

    The path carries the number the receipt prints — `123` or its padded `000123` — so the lookup
    is by `Sale.number` and never by primary key; a sale number is the sale's single public
    identifier (PRD "Definitions"). An unknown or malformed number raises `Sale.DoesNotExist`,
    which the view turns into the API's 404 rather than a 500 (README §6).

    The row is returned, not a DTO, because every caller hands it straight back to a service:
    `receipt`, `void_sale`, `return_preview`, `return_sale`. The rules stay in those functions.
    """
    try:
        number = int(str(reference).strip())
    except TypeError, ValueError:
        raise Sale.DoesNotExist(f"no sale is numbered {reference!r}") from None
    return Sale.objects.select_related("session", "cashier", "customer").get(number=number)


def receipt(sale: Any) -> ReceiptDTO:
    """The shared receipt payload for one sale (PRD §8.1; spec §6).

    Read-only and identifier-driven: the till renders it beside the completion response and
    re-reads it at `/api/sales/{number}/receipt`, and Sales Manager renders the same shape for a
    past sale, so the title, the tax line and the change-due line cannot drift between screens.
    `sale` is a `Sale` or its id.

    The title flips to `INVOICE` when any tender was on account (PRD §8.1, acceptance #9). Each
    document's figure is the sum of the tenders **net of their change**, because money handed back
    at the counter was never the shop's (decision S11); the tenders themselves are still printed
    as they were taken, change included.
    """
    entity = Sale.objects.select_related("session", "cashier", "customer").get(pk=_sale_pk(sale))
    tenders = list(TenderLine.objects.filter(sale=entity).order_by("pk"))

    paid = quantize_money(
        sum((_net_amount(row) for row in tenders if row.method != TenderMethod.ON_ACCOUNT), ZERO)
    )
    credit = quantize_money(
        sum((_net_amount(row) for row in tenders if row.method == TenderMethod.ON_ACCOUNT), ZERO)
    )
    documents: list[ReceiptDocumentDTO] = []
    if paid > 0:
        documents.append(ReceiptDocumentDTO(title=RECEIPT_TITLE, total=paid))
    if credit > 0:
        documents.append(ReceiptDocumentDTO(title=INVOICE_TITLE, total=credit))

    on_account = any(row.method == TenderMethod.ON_ACCOUNT for row in tenders)
    return ReceiptDTO(
        number=sale_reference(entity.number),
        at=entity.completed_at,
        session_reference=errors.session_reference(entity.session),
        cashier=entity.cashier.display_name,
        customer=None if entity.customer_id is None else entity.customer.name,
        title=INVOICE_TITLE if on_account else RECEIPT_TITLE,
        lines=tuple(
            ReceiptLineDTO(
                sku=line.sku_snapshot,
                name=line.name_snapshot,
                qty=line.qty,
                unit_price=line.unit_price,
                discount=line.discount_amount,
                line_total=line.line_total,
            )
            for line in SaleLine.objects.filter(sale=entity).order_by("pk")
        ),
        subtotal=entity.subtotal,
        tax_included=entity.tax_total,
        discounts=entity.discount_total,
        total=entity.total,
        tenders=tuple(
            ReceiptTenderDTO(
                method=row.method,
                label=TenderMethod(row.method).label,
                amount=row.amount,
                change_due=row.change_due,
            )
            for row in tenders
        ),
        change_due=quantize_money(sum((row.change_due or ZERO for row in tenders), ZERO)),
        documents=tuple(documents),
        voided=_void_info(entity),
    )


def _void_info(sale: Sale) -> ReceiptVoidDTO | None:
    """The `voided` marker, or `None` for a sale that was not voided (PRD §9.4).

    The reversal is the document that holds the reason, so the marker reads it rather than
    storing a copy on the sale: a void is final, and the sale row keeps only its number, its
    lines and its tenders (PRD §9.4).
    """
    if sale.state != SaleState.VOIDED:
        return None
    reversal = (
        Reversal.objects.filter(original_sale=sale, kind=ReversalKind.VOID)
        .select_related("actor")
        .order_by("pk")
        .first()
    )
    if reversal is None:
        return None
    return ReceiptVoidDTO(at=reversal.at, by=reversal.actor.display_name, reason=reversal.reason)


# --------------------------------------------------------------------------------- reversal (§4-§5)


@dataclass(frozen=True, slots=True)
class ReversalLineDTO:
    """One reversed quantity of a sale line, at the cost the sale captured (spec §4-§5)."""

    id: int
    sale_line_id: int
    product_id: int
    sku: str
    name: str
    qty: Decimal
    unit_cost: Decimal
    restock: bool


@dataclass(frozen=True, slots=True)
class RefundDTO:
    """One refund line: how the money went back, how much, and why it went that way."""

    id: int
    method: str
    amount: Decimal
    note: str | None


@dataclass(frozen=True, slots=True)
class ReversalDTO:
    """A written reversal as its caller receives it — the void's or the return's document.

    `number`/`reference` are null for a void, which is not a document of its own (§1), and the
    `RET-` number for a return. `refund_total` is the value given back, which is the sum of the
    refund lines by construction, so a mixed credit-and-cash refund still adds up to one figure.
    """

    id: int
    kind: str
    number: int | None
    reference: str | None
    original_sale_id: int
    original_sale_reference: str
    session_id: int
    session_reference: str
    reason: str
    actor_id: int
    approver_id: int | None
    refund_total: Decimal
    at: Any
    lines: tuple[ReversalLineDTO, ...]
    refunds: tuple[RefundDTO, ...]


@dataclass(frozen=True, slots=True)
class RefundSuggestion:
    """One suggested refund line of the preview: the method and the money's share of it."""

    method: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class ReturnLinePreview:
    """One line of a returnable sale: what was sold, what has come back, what is left (§10.3).

    `remaining_value` is the money still unreturned on that line, at the price and discount the
    sale captured — the figure the refund panel starts from, not a recomputation at today's price.
    """

    line_id: int
    product_id: int
    sku: str
    name: str
    qty_sold: Decimal
    qty_returned: Decimal
    qty_remaining: Decimal
    unit_price: Decimal
    unit_cost: Decimal
    remaining_value: Decimal


@dataclass(frozen=True, slots=True)
class ReturnPreviewDTO:
    """What the return mode renders before the operator types a quantity (PRD §10.3).

    `returnable_value` is everything still on the sale, and `suggested_refunds` is that figure
    split over the original tenders — the default the operator may re-allocate (§10.4, decision
    S3). The session is the one the return would post into, which is the current open session and
    not the sale's (PRD §10.2).
    """

    sale_id: int
    sale_reference: str
    session_id: int
    session_reference: str
    lines: tuple[ReturnLinePreview, ...]
    returnable_value: Decimal
    suggested_refunds: tuple[RefundSuggestion, ...]


@dataclass(frozen=True, slots=True)
class _PlannedReturnLine:
    """One selected return line with its money resolved under the sale's lock (§5)."""

    line: SaleLine
    qty: Decimal
    restock: bool
    stocked: bool
    value: Decimal


def return_reference(number: int) -> str:
    """Render a return's public number: `RET-` and six digits, past six unchanged (§2)."""
    return errors.return_reference(number)


def void_sale(
    actor: Any,
    sale: Any,
    reason: Any,
    idempotency_key: str | None = None,
) -> ReversalDTO:
    """Void a sale that is still in the open session (spec §4, PRD §9).

    The reversal is a document of its own — `Reversal(kind=VOID)` with no number — so the sale
    keeps its number and its tender lines and a re-display can show what was taken and what was
    given back (PRD §9.4). In one transaction:

    1. the sale's row is locked; an already `VOIDED` sale is refused, because void is final and
       there is no un-void (PRD §9.2);
    2. its session is locked and must still be `OPEN` — a posted sale answers `409 use_return`,
       which names the action that *is* available (PRD §9.2, §10.2);
    3. every line is written to the reversal at the cost the sale captured, and each **stocked**
       line restores that quantity as a new FIFO layer at that cost, not at today's (PRD §9.4);
    4. the tenders are reversed: cash, card and cheque become refund lines, and an on-account
       tender calls `customers.services.release_credit`, which credits up to the balance owed and
       returns the rest to be paid in cash — the customer's balance is never driven negative
       (customers PRD §2.4, §9.4);
    5. the sale moves `COMPLETED → VOIDED` and the audit records the state change and the reason.

    A cash tender's refund is what stayed in the till, `amount - change_due`: the change was
    handed back at the counter and giving it back a second time would pay the customer twice.

    Any signed-in account may void (PRD §9.2), so the role gate is authentication only. The
    `sales.void` idempotency scope makes a double submit return the first reversal instead of
    failing on the second `already_voided`.
    """
    require_role(actor)
    text = validation.clean_reason(reason)
    pk = _sale_pk(sale)

    if idempotency_key is None:
        return _void(actor, pk, text)

    proof = fingerprint(actor=actor, payload={"sale": pk, "reason": text})
    with idempotency_guard(VOID_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return _reversal_dto(cast(Reversal, claim.result(Reversal)))
        dto = _void(actor, pk, text)
        claim.complete(Reversal.objects.get(pk=dto.id))
    return dto


def _void(actor: Any, sale_pk: int, reason: str) -> ReversalDTO:
    """The void's transaction: §4's steps in §4's order (see `void_sale`)."""
    with transaction.atomic():
        sale = Sale.objects.select_for_update().get(pk=sale_pk)
        if sale.state == SaleState.VOIDED:
            raise errors.already_voided(sale)

        session = TradingSession.objects.select_for_update().get(pk=sale.session_id)
        if session.state != SessionState.OPEN:
            raise errors.use_return(sale)

        lines = list(SaleLine.objects.filter(sale=sale).order_by("pk"))
        tenders = list(TenderLine.objects.filter(sale=sale).order_by("pk"))
        refund_total = quantize_money(sum((_net_amount(t) for t in tenders), ZERO))

        reversal = Reversal.objects.create(
            kind=ReversalKind.VOID,
            number=None,
            original_sale=sale,
            session=session,
            reason=reason,
            actor=actor,
            approver=None,
            refund_total=refund_total,
        )

        for line in lines:
            ReversalLine.objects.create(
                reversal=reversal,
                sale_line=line,
                qty=line.qty,
                unit_cost=line.unit_cost,
                restock=True,
            )
            if _stocked(line.product_id):
                restore_stock(
                    line.product_id,
                    line.qty,
                    line.unit_cost,
                    (VOID_SOURCE, reversal.pk),
                    actor,
                )

        for tender in tenders:
            _write_reversal_refund(reversal, sale, tender.method, _net_amount(tender))

        sale.state = SaleState.VOIDED
        sale.save()
        SaleAuditEntry.record(
            actor,
            "voided",
            sale,
            {"state": (SaleState.COMPLETED, SaleState.VOIDED)},
            reason=reason,
        )

    return _reversal_dto(reversal)


def return_preview(actor: Any, sale: Any) -> ReturnPreviewDTO:
    """What may still come back, and how the money would go back (spec §5, PRD §10.3).

    Manager/admin only, because a return pays money back against takings that have already been
    counted (PRD §"Users and permissions"). Read-only: nothing here locks a row, writes an audit
    entry or reserves a quantity — `return_sale` re-reads everything under its locks, so the
    preview is a convenience and never the control (decision S5 of `sales-manager`).

    Eligibility is the pair PRD §10.2 fixes: the sale's session must be `POSTED` (`409 use_void`
    when the sale is still in the open session) and a session must be open to post the return
    into (`409 no_open_session`, in the PRD's own return wording).

    The suggested split is the default of PRD §10.4 — the returnable value spread over the
    sale's tenders in proportion to what each took — and it is computed for the *whole* remaining
    value: it is the answer to "if everything left came back, this is how it would be paid".
    """
    require_role(actor, *MANAGER_ROLES)
    entity = _load_sale(sale)
    if entity.state == SaleState.VOIDED:
        raise errors.already_voided(entity)
    if _session_state(entity.session_id) != SessionState.POSTED:
        raise errors.use_void(entity)

    session = TradingSession.objects.filter(state=SessionState.OPEN).first()
    if session is None:
        raise errors.no_open_session_for_return()

    returned = _returned_quantities(entity.pk)
    lines: list[ReturnLinePreview] = []
    for line in SaleLine.objects.filter(sale=entity).order_by("pk"):
        already = returned.get(line.pk, ZERO)
        lines.append(
            ReturnLinePreview(
                line_id=line.pk,
                product_id=line.product_id,
                sku=line.sku_snapshot,
                name=line.name_snapshot,
                qty_sold=line.qty,
                qty_returned=already,
                qty_remaining=quantize_quantity(line.qty - already),
                unit_price=line.unit_price,
                unit_cost=line.unit_cost,
                remaining_value=quantize_money(line.line_total - _line_value(line, already)),
            )
        )

    returnable = quantize_money(sum((entry.remaining_value for entry in lines), ZERO))
    return ReturnPreviewDTO(
        sale_id=entity.pk,
        sale_reference=sale_reference(entity.number),
        session_id=session.pk,
        session_reference=errors.session_reference(session),
        lines=tuple(lines),
        returnable_value=returnable,
        suggested_refunds=tuple(
            RefundSuggestion(method=refund.method, amount=refund.amount)
            for refund in _suggested_refunds(entity, returnable)
        ),
    )


def return_sale(
    actor: Any,
    sale: Any,
    lines: Any,
    refunds: Any = None,
    reason: Any = None,
    idempotency_key: str | None = None,
) -> ReversalDTO:
    """Return all or part of a posted sale into the current open session (spec §5, PRD §10).

    `lines` is one entry per sale line — `{"line_id": …, "qty": …, "restock": true|false}` — where
    a quantity of 0 means the line is not coming back; `refunds` is the refund panel and is
    **omitted** (null) to accept the suggested split. `reason` is required (PRD §10.2).

    One transaction, under §5's locks and in §5's order:

    1. the sale's row is locked, then the current open session, then the sale's existing
       `ReversalLine`s. Two operators returning the same units therefore serialise on those
       rows: the second one waits, then reads the first one's quantities under its own locking
       read and is refused `409 over_return` — the quantities are cumulative across returns,
       enforced server-side (PRD §10.5, §14);
    2. each line is checked `0 <= qty <= sold - already returned`; the sold and already-returned
       figures are the locked ones, never the client's;
    3. **a returned quantity is worth the difference of the line's pro-rata values at the
       cumulative quantity before and after it** — `round_half_up(line_total x q / sold)`, 2dp
       half-up — so instalments telescope and a line returned in pieces refunds exactly its
       `line_total` in total, with no cent lost or invented between documents;
    4. restocked lines call `inventory.services.restore_stock` at the line's captured `unit_cost`
       and unticked ones move no stock at all, while both are refunded (PRD §10.5);
    5. the refunds default to the suggested split — the returned value spread over the original
       tenders pro-rata, each share rounded half-up and **the residual cent given to the largest
       line**, so the split always sums to the figure it splits — and any amount the caller
       re-allocated is honoured (PRD §10.4, decision S3);
    6. an on-account refund releases credit only up to the customer's outstanding balance; the
       excess is refused by nothing and quietly becomes a **cash** refund line carrying the
       PRD's explanation, so the total is unchanged and the balance never goes negative
       (customers PRD §2.4, decision C3);
    7. the total refunds must equal the returned value exactly — there is no change due and no
       over-refund (`422 refund_mismatch`) — and only then is the `RET-` document written: its
       number, the reversal, its lines and its refunds, with the acting manager recorded as the
       approver (PRD §10.2).

    The original sale is never written to: its "returned" state is a reading of these documents
    (`return_state`). The `sales.return` idempotency scope makes a double submit return the first
    document.
    """
    require_role(actor, *MANAGER_ROLES)
    text = validation.clean_reason(reason)
    selection = validation.clean_return_lines(lines)
    refund_inputs = validation.clean_refunds(refunds)
    pk = _sale_pk(sale)

    if idempotency_key is None:
        return _return(actor, pk, selection, refund_inputs, text)

    proof = fingerprint(
        actor=actor,
        payload={
            "sale": pk,
            "lines": [
                {"line_id": entry.line_id, "qty": str(entry.qty), "restock": entry.restock}
                for entry in selection
            ],
            "refunds": (
                None
                if refund_inputs is None
                else [{"method": r.method, "amount": str(r.amount)} for r in refund_inputs]
            ),
            "reason": text,
        },
    )
    with idempotency_guard(RETURN_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return _reversal_dto(cast(Reversal, claim.result(Reversal)))
        dto = _return(actor, pk, selection, refund_inputs, text)
        claim.complete(Reversal.objects.get(pk=dto.id))
    return dto


def _return(
    actor: Any,
    sale_pk: int,
    selection: list[validation.ReturnLineInput],
    refund_inputs: list[validation.RefundInput] | None,
    reason: str,
) -> ReversalDTO:
    """The return's transaction: §5's seven steps in §5's order (see `return_sale`)."""
    with transaction.atomic():
        sale = Sale.objects.select_for_update().get(pk=sale_pk)
        if sale.state == SaleState.VOIDED:
            raise errors.already_voided(sale)

        session = _lock_open_session_for_return()
        # A plain read is safe here and needs no lock: POSTED is final, so the only thing that can
        # go wrong is reading OPEN for a session that has just been posted, which refuses a
        # legitimate return rather than writing a wrong one.
        if _session_state(sale.session_id) != SessionState.POSTED:
            raise errors.use_void(sale)

        sale_lines = {line.pk: line for line in SaleLine.objects.filter(sale=sale)}
        returned = _lock_returned_quantities(sale.pk)
        plan = _plan_return(selection, sale_lines, returned)
        if not plan:
            raise _invalid("lines", "Select at least one line to return.")

        returned_value = quantize_money(sum((entry.value for entry in plan), ZERO))
        refunds = (
            _suggested_refunds(sale, returned_value) if refund_inputs is None else refund_inputs
        )
        _assert_refund_total(refunds, returned_value)
        _assert_refundable_credit(sale, refunds)

        before = return_state(sale)
        reversal = Reversal.objects.create(
            kind=ReversalKind.RETURN,
            number=next_number("return"),
            original_sale=sale,
            session=session,
            reason=reason,
            actor=actor,
            approver=actor,
            refund_total=returned_value,
        )

        for entry in plan:
            ReversalLine.objects.create(
                reversal=reversal,
                sale_line=entry.line,
                qty=entry.qty,
                unit_cost=entry.line.unit_cost,
                restock=entry.restock,
            )
            if entry.restock and entry.stocked:
                restore_stock(
                    entry.line.product_id,
                    entry.qty,
                    entry.line.unit_cost,
                    (RETURN_SOURCE, reversal.pk),
                    actor,
                )

        for refund in refunds:
            _write_reversal_refund(reversal, sale, refund.method, refund.amount)

        SaleAuditEntry.record(
            actor,
            "returned",
            sale,
            {
                "return_state": (before, return_state(sale)),
                "refund_total": (None, returned_value),
            },
            reason=reason,
        )

    return _reversal_dto(reversal)


def return_state(sale: Any) -> str:
    """What this sale shows now that its returns are counted — computed, never stored (§5, D3).

    `VOIDED` overrides everything (a void is not a return and the money is already back), then
    `RETURNED` when no line has any quantity left, `PARTIALLY RETURNED` when some has come back,
    and `COMPLETED` when none has. The posted sale row itself is untouched by a return, which is
    why the answer is a reading of the reversal documents (PRD §10.5, §17).

    The state is read from the stored row rather than trusted from the instance handed in: this
    is the answer a list or a receipt renders, and a sale that was voided in another tab must not
    read as `COMPLETED` because the caller's copy is old.
    """
    pk = _sale_pk(sale)
    states = return_states([pk])
    if pk not in states:
        raise Sale.DoesNotExist(f"Sale {pk} no longer exists")
    return states[pk]


def return_states(sale_ids: Any) -> dict[int, str]:
    """`return_state` for many sales in three queries — the ledger's page must not be N+1.

    The rule is the same one `return_state` documents: a void wins, then a sale with nothing left
    to return is `RETURNED`, one with something returned is `PARTIALLY RETURNED`, and the rest are
    `COMPLETED`. Only ids that still exist appear in the answer; a caller that needs a miss to be
    an error raises for it (`return_state` does).
    """
    ids = [int(pk) for pk in sale_ids]
    if not ids:
        return {}
    stored = dict(Sale.objects.filter(pk__in=ids).values_list("pk", "state"))

    returned: dict[int, Decimal] = {}
    totals: dict[int, Decimal] = {}
    rows = (
        ReversalLine.objects.filter(
            reversal__original_sale_id__in=ids,
            reversal__kind=ReversalKind.RETURN,
        )
        .values("reversal__original_sale_id", "sale_line_id")
        .annotate(returned=Sum("qty"))
    )
    for row in rows:
        sale_id = row["reversal__original_sale_id"]
        returned[row["sale_line_id"]] = row["returned"]
        totals[sale_id] = totals.get(sale_id, ZERO) + row["returned"]

    remaining: dict[int, bool] = {}
    for sale_id, line_pk, qty in SaleLine.objects.filter(sale_id__in=ids).values_list(
        "sale_id", "pk", "qty"
    ):
        if qty - returned.get(line_pk, ZERO) > 0:
            remaining[sale_id] = True
        else:
            remaining.setdefault(sale_id, False)

    states: dict[int, str] = {}
    for pk, state in stored.items():
        if state == SaleState.VOIDED:
            states[pk] = str(ReturnState.VOIDED)
        elif pk not in totals:
            states[pk] = str(ReturnState.COMPLETED)
        elif remaining.get(pk, False):
            states[pk] = str(ReturnState.PARTIALLY_RETURNED)
        else:
            states[pk] = str(ReturnState.RETURNED)
    return states


def _sale_pk(sale: Any) -> int:
    """The primary key of a sale given as an instance or as its id — both are the caller's call."""
    if isinstance(sale, bool):
        raise TypeError(f"expected a Sale or its id, got {type(sale).__name__}")
    if isinstance(sale, int):
        return sale
    pk = getattr(sale, "pk", None)
    if pk is None:
        raise TypeError(f"expected a Sale or its id, got {type(sale).__name__}")
    return int(pk)


def _load_sale(sale: Any) -> Sale:
    """A read-only sale: the instance handed in, or the stored one for an id."""
    return sale if isinstance(sale, Sale) else Sale.objects.get(pk=_sale_pk(sale))


def _session_state(session_id: int) -> str | None:
    """A session's state by id, without loading the row (the reversal's eligibility reads)."""
    return TradingSession.objects.filter(pk=session_id).values_list("state", flat=True).first()


def _lock_open_session_for_return() -> TradingSession:
    """Lock the session a return posts into, or refuse it in the PRD's return wording (§5.1).

    A blocking read sees the latest committed row, so a session posted while this transaction was
    waiting is caught here instead of being written into (PRD §10.2, §13).
    """
    session = TradingSession.objects.select_for_update().filter(state=SessionState.OPEN).first()
    if session is None:
        raise errors.no_open_session_for_return()
    return session


def _returned_quantities(sale_id: int) -> dict[int, Decimal]:
    """How much of each sale line has already come back, from the return documents (§5, D3)."""
    rows = (
        ReversalLine.objects.filter(
            reversal__original_sale_id=sale_id,
            reversal__kind=ReversalKind.RETURN,
        )
        .values("sale_line_id")
        .annotate(returned=Sum("qty"))
    )
    return {row["sale_line_id"]: row["returned"] for row in rows}


def _lock_returned_quantities(sale_id: int) -> dict[int, Decimal]:
    """`_returned_quantities` under a lock: the figure two concurrent returns cannot both use.

    A locking read sees the latest committed rows however old this transaction's snapshot is, so
    the second return of the same units reads the first one's quantities — not the empty snapshot
    it took when it started — and refuses the excess (PRD §10.5). The sale's row and the current
    session are locked before this, which is what makes the two calls serialise at all; this read
    is the one that decides the quantity.
    """
    returned: dict[int, Decimal] = {}
    rows = ReversalLine.objects.select_for_update().filter(
        reversal__original_sale_id=sale_id,
        reversal__kind=ReversalKind.RETURN,
    )
    for row in rows.only("sale_line_id", "qty"):
        returned[row.sale_line_id] = returned.get(row.sale_line_id, ZERO) + row.qty
    return {line_id: quantize_quantity(qty) for line_id, qty in returned.items()}


def _plan_return(
    selection: list[validation.ReturnLineInput],
    sale_lines: dict[int, SaleLine],
    returned: dict[int, Decimal],
) -> list[_PlannedReturnLine]:
    """Check the selection against the locked quantities and price each line (§5 steps 2-3).

    The value of a returned quantity is the **difference of the line's pro-rata values at the
    cumulative quantity before and after it**, each rounded half-up at 2dp::

        value = round_half_up(line_total x after / sold) - round_half_up(line_total x before / sold)

    Two instalments of a 10.00 line sold in three pieces therefore refund 3.33, 3.33 and 3.34 —
    the line totals exactly 10.00 across the documents, instead of losing a cent per instalment
    to rounding each part from zero. A line returned once is simply its pro-rata share.
    """
    plan: list[_PlannedReturnLine] = []
    for entry in selection:
        line = sale_lines.get(entry.line_id)
        if line is None:
            raise _invalid("lines", f"Line {entry.line_id} is not on this sale.")
        already = returned.get(line.pk, ZERO)
        remaining = quantize_quantity(line.qty - already)
        if entry.qty > remaining:
            raise errors.over_return(_line_label(line), line.pk, remaining, entry.qty)
        if entry.qty == 0:
            continue
        plan.append(
            _PlannedReturnLine(
                line=line,
                qty=entry.qty,
                restock=entry.restock,
                stocked=_stocked(line.product_id),
                value=quantize_money(
                    _line_value(line, already + entry.qty) - _line_value(line, already)
                ),
            )
        )
    return plan


def _line_value(line: SaleLine, qty: Decimal) -> Decimal:
    """`qty` of a sale line at the price and discount the sale captured, 2dp half-up (§5)."""
    if line.qty == 0:
        return ZERO
    return quantize_money(line.line_total * qty / line.qty)


def _suggested_refunds(sale: Sale, value: Decimal) -> list[validation.RefundInput]:
    """The default refund split: `value` over the sale's tenders, pro-rata (§5 step 5).

    Each share is `round_half_up(value x tender / total)`, and the residual cent — the difference
    between the sum of the rounded shares and `value` — is given to the **largest** share, so the
    split always sums to the figure it splits. Tenders are net of the change they produced: the
    change was handed back at the counter and is not money the shop holds (decision S3, PRD
    §10.4).
    """
    tenders = list(TenderLine.objects.filter(sale=sale).order_by("pk"))
    weights = [_net_amount(tender) for tender in tenders]
    parts = _pro_rata(value, weights)
    return [
        validation.RefundInput(method=tender.method, amount=part)
        for tender, part in zip(tenders, parts, strict=True)
        if part > 0
    ]


def _pro_rata(value: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Split `value` over `weights` in proportion, half-up, residual cent to the largest.

    `weights` must sum to what `value` is a share of — the sale's tenders sum to its total by
    construction (§3 step 2). A weight of zero gets nothing and can never take the residual; the
    first index wins a tie, which keeps the split deterministic for the same sale.
    """
    total = sum(weights, ZERO)
    if not weights or total == 0:
        return [ZERO for _ in weights]

    parts = [quantize_money(value * weight / total) for weight in weights]
    residual = quantize_money(value - sum(parts, ZERO))
    if residual != 0:
        largest = max(range(len(weights)), key=lambda index: weights[index])
        parts[largest] = quantize_money(parts[largest] + residual)
    return parts


def _assert_refund_total(refunds: list[validation.RefundInput], returned_value: Decimal) -> None:
    """The refunds must pay back exactly the returned value — no change due, no over-refund.

    422 rather than 409: the operator's arithmetic is wrong, not the shop's state, and the same
    quantities with a corrected panel post fine (decision S4, PRD §10.4).
    """
    total = quantize_money(sum((refund.amount for refund in refunds), ZERO))
    if total != returned_value:
        raise errors.refund_mismatch(total, returned_value)


def _assert_refundable_credit(sale: Sale, refunds: list[validation.RefundInput]) -> None:
    """An on-account refund needs a customer whose credit can be released (customers PRD §9.4)."""
    if sale.customer_id is not None:
        return
    if any(refund.method == TenderMethod.ON_ACCOUNT for refund in refunds):
        raise _invalid("refunds", "This sale has no customer whose credit could be released.")


def _write_reversal_refund(
    reversal: Reversal,
    sale: Sale,
    method: str,
    amount: Decimal,
) -> None:
    """Write one refund line, splitting an on-account one at the customer's balance (§5 step 6).

    `customers.services.release_credit` is the only function Sales calls to reverse credit
    (customers spec §2, decision C3): it credits up to the outstanding balance under the
    customer's row lock and returns `(credited, remainder)`. The remainder is money the customer
    is owed in cash, so it becomes a cash refund line carrying the PRD's explanation — one line,
    separate from any cash the operator asked for, so the requested split and the substitution
    are both still legible on the document (PRD §10.4).
    """
    if amount <= 0:
        return
    if method != TenderMethod.ON_ACCOUNT:
        RefundLine.objects.create(reversal=reversal, method=method, amount=amount)
        return

    credited, remainder = release_credit(sale.customer_id, amount, reversal)
    if credited > 0:
        RefundLine.objects.create(
            reversal=reversal, method=TenderMethod.ON_ACCOUNT, amount=credited
        )
    if remainder > 0:
        RefundLine.objects.create(
            reversal=reversal,
            method=TenderMethod.CASH,
            amount=remainder,
            note=NO_BALANCE_NOTE,
        )


def _net_amount(tender: TenderLine) -> Decimal:
    """What a tender actually left in the shop: the amount less the change it produced (§4)."""
    return quantize_money(tender.amount - (tender.change_due or ZERO))


def _stocked(product_id: int) -> bool:
    """Whether a line's product has FIFO layers to restore; a non-stock line moves money only."""
    return get_product(product_id).kind == STOCKED_KIND


def _line_label(line: SaleLine) -> str:
    """A sale line as the operator knows it: the SKU and name the receipt showed."""
    return f"{line.sku_snapshot} {line.name_snapshot}"


def _reversal_dto(reversal: Reversal) -> ReversalDTO:
    """Read a written reversal back as its DTO — the same shape after a write and after a replay."""
    return ReversalDTO(
        id=reversal.pk,
        kind=reversal.kind,
        number=reversal.number,
        reference=None if reversal.number is None else return_reference(reversal.number),
        original_sale_id=reversal.original_sale_id,
        original_sale_reference=sale_reference(reversal.original_sale.number),
        session_id=reversal.session_id,
        session_reference=errors.session_reference(reversal.session),
        reason=reversal.reason,
        actor_id=reversal.actor_id,
        approver_id=reversal.approver_id,
        refund_total=reversal.refund_total,
        at=reversal.at,
        lines=tuple(
            ReversalLineDTO(
                id=row.pk,
                sale_line_id=row.sale_line_id,
                product_id=row.sale_line.product_id,
                sku=row.sale_line.sku_snapshot,
                name=row.sale_line.name_snapshot,
                qty=row.qty,
                unit_cost=row.unit_cost,
                restock=row.restock,
            )
            for row in ReversalLine.objects.filter(reversal=reversal)
            .select_related("sale_line")
            .order_by("pk")
        ),
        refunds=tuple(
            RefundDTO(id=row.pk, method=row.method, amount=row.amount, note=row.note)
            for row in RefundLine.objects.filter(reversal=reversal).order_by("pk")
        ),
    )


# ------------------------------------------------------------------ the ledger's public reads (§5)

#: The two actions the hand-off can offer. Values, not an enum, because they are the payload's own
#: vocabulary (`sales-manager` §5.5) and the till screen reads them by name.
HANDOFF_VOID = "VOID"
HANDOFF_RETURN = "RETURN"


@dataclass(frozen=True, slots=True)
class HandoffDTO:
    """What the till will be asked to do, where, or why neither action is available (§5.5)."""

    action: str | None
    url: str | None
    reason: str | None


def handoff(actor: Any, sale: Any, action: Any = None) -> HandoffDTO:
    """Which till action a sale may be handed to, validated against its session now (§5.5, S5).

    A bare read (`action` absent) answers the action the row should show: `VOID` while the sale's
    session is open, `RETURN` for a posted sale to a manager or admin, and otherwise no action
    with the sentence that explains it — a cashier never sees Return, and a posted sale with no
    session open says so rather than offering an action the till would refuse (PRD §7).

    `action` is the race guard of PRD §7 and `sales-manager` §9 row 12: the screen that showed
    Void sends the action it is about to take, and if the session was posted in between, the
    answer is the till's own ``409 use_return`` — "This sale's session was posted — use Return
    instead." — never a silent navigation into a void the till will refuse. Asking for `RETURN`
    as a cashier is the 403 decision S5 puts on this route, and asking to return a sale that is
    still open is the mirror refusal, ``409 use_void``.

    Nothing is written: this is a validated navigation, not a state change (decision D4).
    """
    require_role(actor)
    entity = Sale.objects.select_related("session").get(pk=_sale_pk(sale))
    reference = sale_reference(entity.number)
    requested = "" if action is None else str(action).strip().upper()

    if not requested:
        return _handoff_probe(actor, entity, reference)

    if requested == HANDOFF_VOID:
        if entity.state == SaleState.VOIDED:
            raise errors.already_voided(entity)
        if entity.session.state != SessionState.OPEN:
            raise errors.use_return(entity)
        return HandoffDTO(action=HANDOFF_VOID, url=f"/sale?mode=void&sale={reference}", reason=None)

    if requested == HANDOFF_RETURN:
        require_role(actor, *MANAGER_ROLES)
        if entity.state == SaleState.VOIDED:
            raise errors.already_voided(entity)
        if entity.session.state != SessionState.POSTED:
            raise errors.use_void(entity)
        if not TradingSession.objects.filter(state=SessionState.OPEN).exists():
            raise errors.no_open_session_for_return()
        return HandoffDTO(
            action=HANDOFF_RETURN, url=f"/sale?mode=return&sale={reference}", reason=None
        )

    raise _invalid("action", "Choose VOID or RETURN.")


def _handoff_probe(actor: Any, sale: Sale, reference: str) -> HandoffDTO:
    """The action a row shows when the screen has not chosen one yet (PRD §7).

    The one absence that is not a refusal: a cashier on a posted sale gets no action rather than a
    disabled Return, because the button is handed to them by the same payload (spec §6).
    """
    if sale.state == SaleState.VOIDED:
        return HandoffDTO(action=None, url=None, reason=f"Sale {reference} is already voided.")
    if sale.session.state == SessionState.OPEN:
        return HandoffDTO(action=HANDOFF_VOID, url=f"/sale?mode=void&sale={reference}", reason=None)
    if getattr(actor, "role", None) not in MANAGER_ROLES:
        return HandoffDTO(
            action=None, url=None, reason="Returns are recorded by a manager or an admin."
        )
    if not TradingSession.objects.filter(state=SessionState.OPEN).exists():
        return HandoffDTO(
            action=None, url=None, reason="Open a trading session to record a return."
        )
    return HandoffDTO(action=HANDOFF_RETURN, url=f"/sale?mode=return&sale={reference}", reason=None)


def purchases_for_customer(
    customer_id: int, *, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE
) -> ledger.PurchasePage:
    """A customer's completed sales, newest first — the customers detail's history.

    The query lives in `sales.services.ledger` like every read on this surface, and the history is
    served here rather than from `customers` so the one dependency between the two apps stays the
    declared sales → customers direction; a read exposed from the app that owns the sales tables
    adds no second edge (README §2.1 rule 6, customers spec §4).
    """
    return ledger.purchases_for_customer(customer_id, page=page, page_size=page_size)
