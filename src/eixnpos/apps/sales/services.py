"""The Sales kernel: the trading session and the only write path that creates a sale (§1-§3).

Views check the caller's role and shape a response; they never decide whether a session may be
opened, what a sale's number is or what it totals. That split is what lets a script and a test
receive the same refusal as the sale screen (AGENTS.md §2). Void and return are §4-§5 and land in
the same module when their cards do.

What this module imports is the coupling budget of docs/spec/README.md §2.1 and nothing more: this
app's own `models`, `errors` and `validation`, the shared kernel (`core.money`, `core.sequences`,
`core.idempotency`, `core.auth`), and the four declared service partners — `inventory.services`
(`assert_stockable`, `consume_fifo`, `get_product`), `customers.services` (`charge_account`),
`app_settings.services` (`tax_rate_for`, `shop_tz`) and `users.services` (`verify_approver`). No
other app's **models** are imported: every cross-app read is a DTO or a function call (README §2.1
rule 1).

Completion is one transaction, and the order is the one spec §3 fixes: the session lock, the cart
and tender validation, the tax extraction, the stock pre-check, the overrides, and only then the
documents — number, sale, lines, tenders, approvals, the credit charge and the audit. The lock
order is session → sale sequence → product and FIFO layers → customer, which keeps the inventory →
customers order README §2.1 rule 6 names. Two mechanism points §3 left silent are settled in the
docstrings below and written back into the spec in this branch: the order in which tax is
extracted from a tax-inclusive price, and the unit cost a line spanning several FIFO layers
captures.

The session's opening float is declared when the session opens. The prefill with the previous
close's kept float is a read of the close register's last `CloseRecord` and belongs to the `close`
app's service — it is named here so nobody improvises a stored copy of it on this table.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings.services import shop_tz, tax_rate_for
from eixnpos.apps.customers.services import charge_account
from eixnpos.apps.customers.services import get as get_customer
from eixnpos.apps.inventory.services import (
    ProductDTO,
    assert_stockable,
    consume_fifo,
    get_product,
)
from eixnpos.apps.users.services import verify_approver
from eixnpos.core.auth import require_role
from eixnpos.core.idempotency import fingerprint
from eixnpos.core.idempotency import guard as idempotency_guard
from eixnpos.core.money import quantize_money, round_half_up
from eixnpos.core.sequences import next_number

from . import errors, validation
from .models import (
    Approval,
    ApprovalAction,
    Sale,
    SaleAuditEntry,
    SaleLine,
    SessionState,
    TenderLine,
    TenderMethod,
    TradingSession,
    TradingSessionAuditEntry,
)

#: The largest amount `DECIMAL(12,2)` can hold; anything above it is a field error, not a crash.
MONEY_MAX = Decimal("9999999999.99")

#: The completion's idempotency scope (README §6: `<app>.<operation>`).
SALE_SCOPE = "sales.complete"

#: The two roles that may override, refund and take a cheque without a second signature
#: (users PRD §4.2, sales PRD §"Users and permissions"). Role strings, not an imported enum:
#: `users.models` is another app's model module (README §2.1 rule 1).
MANAGER_ROLES = ("MANAGER", "ADMIN")

#: `inventory.models.Source.SALE` and `Product.Kind.STOCKED`, by value: a reference, not a model
#: import. The ledger names the sale a movement belongs to, and only a stocked product has layers.
SALE_SOURCE = "SALE"
STOCKED_KIND = "STOCKED"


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
    overrides a cashier may not perform alone (users PRD §4); a manager or admin needs none.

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
    """Render a sale's public number: zero-padded to six digits, past six unchanged (§2)."""
    return f"{int(number):06d}"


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

    A manager or admin performs all three actions themselves and needs no second signature
    (users PRD §4.2). A cashier's price override, line discount or credit override is refused
    unless a supervisor's username and PIN verify — the verification is `users.services
    .verify_approver`, which owns eligibility, the lockout counter and the auth trail, and here
    inside the completion's transaction a refusal rolls the whole sale back with it.

    Supply an approval only for an action the sale performs: one for an action that is not
    happening (or for a manager's sale) is a malformed request, because the row would claim
    somebody authorised something nobody did (decision S2 records the sale, not a line).
    """
    required = _required_actions(actor, plan, tenders)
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


def _required_actions(
    actor: Any, plan: list[_PlannedLine], tenders: list[validation.TenderInput]
) -> list[str]:
    """The approval actions this sale performs, which a cashier may not do alone (PRD §20).

    A credit override is the authorisation a **cashier** needs to charge a customer's account:
    extending credit is a manager's capability, and the customer's own limit is still the hard
    ceiling afterwards (customers PRD §2.4). A manager or admin charge needs no signature.
    """
    if actor.role in MANAGER_ROLES:
        return []
    actions: list[str] = []
    if any(line.price_overridden for line in plan):
        actions.append(ApprovalAction.PRICE_OVERRIDE)
    if any(line.discount_amount for line in plan):
        actions.append(ApprovalAction.LINE_DISCOUNT)
    if any(tender.method == TenderMethod.ON_ACCOUNT for tender in tenders):
        actions.append(ApprovalAction.CREDIT_OVERRIDE)
    return actions


def _approval_values(
    action: str,
    plan: list[_PlannedLine],
    customer: Any,
    tenders: list[validation.TenderInput],
) -> tuple[str | None, str | None]:
    """The `(old, new)` text an approval records when the caller named neither (users §4.4).

    Decision S2 attaches the row to the sale, so the per-line detail lives in these two columns:
    the price or discount each affected line had and what it was changed to, or the credit the
    customer had and the charge being made.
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
