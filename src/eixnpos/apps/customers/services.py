"""The Customers kernel: master data, the credit balance and the payment path (spec §2, §3).

Views check the caller's role and shape a response; they never decide what a valid name is, when
a version is stale, whether a customer may be archived, what a credit limit may be, or whether a
charge fits. That split is what lets a script, a sale and a test receive the same refusal as the
screen (AGENTS.md §2).

What this module imports is the coupling budget of docs/spec/README.md §2.1 and nothing more:

- this app's own `models` and the shared kernel (`core.money`, `core.sequences`,
  `core.idempotency`, `core.auth`);
- `app_settings.services` for the global default credit limit (function-local: it belongs to
  another app and this module must not load its models when imported);
- `inventory.services` for the owner's contribution rows, settlement history and unapplied
  remainder (function-local; the owner panel and `clear_owner`). That is the
  `inventory ↔ customers` edge, README §2.1 rule 6: the writers on the other side lock the
  contribution row first, so this side locks the customer row first and only then reads the
  remainder — a settlement in flight still makes the read see an unapplied amount, so the flag
  cannot slip away from it.

The balance is only ever moved here, under `select_for_update`, and each movement appends to the
immutable ledger (`CustomerAccountActivity`) in the same transaction. `version` increments with
every change, including a balance change, so an edit form loaded before a sale charged the
account answers `409 version_conflict` instead of overwriting the new balance (PRD §11).

`payment_reference` is the only place `PAY-` is rendered (decision C2). The stored value is the
integer the shared sequence handed out; the prefix and padding are display, never data.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.core import idempotency, pagination
from eixnpos.core.auth import require_role
from eixnpos.core.money import quantize_money
from eixnpos.core.sequences import next_number

from . import errors, validation
from .models import (
    ActivityDirection,
    ActivityKind,
    Customer,
    CustomerAccountActivity,
    CustomerAuditEntry,
    CustomerPayment,
    PaymentMethod,
)

#: Submission scopes, `<app>.<operation>` (spec/README §6).
CREATE_SCOPE = "customers.create"
PAYMENT_SCOPE = "customers.payment"

#: The roles that may change master data, the credit profile or the owner flag (PRD §"Users").
MANAGER_ROLES = ("MANAGER", "ADMIN")

#: PRD §7: the till's F2 modal caps its answer at about this many active hits.
SEARCH_RESULT_LIMIT = 20

#: The list filters' three values; the default is the PRD's active view (PRD §5).
STATUS_FILTERS = ("active", "archived", "all")

#: PRD §5's sort choices: name A-Z (default), last updated, balance.
SORT_FIELDS = {
    "name": ("name", "pk"),
    "updated": ("-updated_at", "-pk"),
    "balance": ("-credit_balance", "name", "pk"),
}

#: The two orders `/activity` accepts; newest first is the PRD's display order (§6.4).
ACTIVITY_ORDERS = {"asc": ("at", "pk"), "desc": ("-at", "-pk")}

#: `PAY-` + six digits; the only rendering of a payment number (decision C2, spec §3).
REFERENCE_PREFIX = "PAY-"
REFERENCE_DIGITS = 6

#: The fields a create may write. Status is lifecycle; the balance is an initial value only.
_CREATE_FIELDS = frozenset(
    {
        "name",
        "email",
        "phone",
        "address",
        "credit_enabled",
        "credit_limit",
        "initial_balance",
    }
)

#: An edit adds the optional reason and the optimistic-locking token (PRD §9, §11).
_EDIT_FIELDS = _CREATE_FIELDS - {"initial_balance"} | {"reason", "version"}

#: The two fields whose change makes a reason mandatory (PRD §9).
_CREDIT_FIELDS = frozenset({"credit_enabled", "credit_limit"})

#: Fields that exist on the row but can never be written through `update` (PRD §2.3).
_NEVER_EDITABLE = {
    "credit_balance": "The credit balance changes only through a charge, payment or settlement.",
    "initial_balance_set_at": "The initial balance is accepted only at creation.",
    "is_owner": "Use the owner action to set or clear the owner flag.",
    "is_active": "Status cannot be edited directly; archive or restore the customer.",
}

#: `data.get` cannot distinguish "absent" from "explicitly null"; a limit needs that difference.
_MISSING = object()


@dataclass(frozen=True, slots=True)
class CustomerDTO:
    """A customer as a caller reads it: identity, credit profile and the owner flag (spec §3).

    ``duplicate_warning`` is create/edit courtesy, not stored state: the exact normalised name
    among active customers makes the save say so without refusing it (PRD §1.3). Money is a
    2dp `Decimal`; the serializer renders the string (ADR 0013).
    """

    id: int
    name: str
    email: str | None
    phone: str | None
    address: str | None
    credit_enabled: bool
    credit_limit: Decimal
    credit_balance: Decimal
    available_credit: Decimal
    initial_balance_set_at: datetime | None
    is_owner: bool
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime
    duplicate_warning: str | None = None


@dataclass(frozen=True, slots=True)
class PaymentDTO:
    """A recorded payment and its display reference (spec §2, PRD §4.4).

    ``reference`` is `PAY-NNNNNN`; ``balance_after`` is the snapshot the receipt shows and the
    row keeps forever (PRD §4.2, §14). ``operator_name`` is the display name the payment list
    and the receipt render; a caller reading it never touches the users app.
    """

    id: int
    number: int
    reference: str
    customer_id: int
    customer_name: str
    amount: Decimal
    method: str
    note: str | None
    operator_id: int
    at: datetime
    balance_after: Decimal
    operator_name: str = ""


@dataclass(frozen=True, slots=True)
class ActivityDTO:
    """One row of a credit customer's ledger, with the running balance the screen shows (§4).

    ``running_balance`` is the balance immediately after this movement — the stored
    ``balance_after`` — so a page of rows reconciles against the header balance without the
    client recomputing a single charge (PRD §6.4, acceptance #12). The amount is always
    positive and ``direction`` carries the sign; ``payment_reference`` is the `PAY-` number the
    receipt link opens, null for a charge or a settlement.
    """

    id: int
    at: datetime
    kind: str
    amount: Decimal
    direction: str
    balance_after: Decimal
    running_balance: Decimal
    reference: str | None
    payment_id: int | None
    payment_reference: str | None
    sale_id: int | None


@dataclass(frozen=True, slots=True)
class CustomerSearchHit:
    """One row of the till's F2 customer search (PRD §7).

    Name only, active only, about twenty hits: ``contact`` is the phone or, failing that, the
    email, and the two credit figures are the hint the sale screen needs before it offers On
    Account. Money is 2dp `Decimal`; the serializer renders the string (ADR 0013).
    """

    id: int
    name: str
    contact: str | None
    credit_enabled: bool
    credit_balance: Decimal
    available_credit: Decimal


@dataclass(frozen=True, slots=True)
class OwnerPanel:
    """The owner account panel: the charge balance plus inventory's contributions and history.

    ``customer`` is the owner as the detail header renders it; ``contributions`` and
    ``settlements`` are inventory's DTOs relayed unchanged (README §2.1 rule 2 — this app never
    joins that table), and ``unapplied_contribution_total`` is its aggregate. The panel stays
    readable for a customer that is **not** the owner: the flag is false and the inventory
    figures are empty/zero, because contributions belong to the single owner account and not to
    whichever customer the screen happens to be showing (PRD §3.5).
    """

    customer: CustomerDTO
    owner_charge_balance: Decimal
    unapplied_contribution_total: Decimal
    contributions: tuple[Any, ...]
    settlements: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class AuditDTO:
    """One customer master-history row as the trail screen renders it (PRD §6.6, §9).

    One row per changed field, values as text because history is evidence, and the actor as
    identity plus display name so the trail stays readable after an account is archived.
    """

    id: int
    at: datetime
    actor_id: int
    actor_name: str
    action: str
    field: str | None
    old_value: str | None
    new_value: str | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class CashPaymentsInSession:
    """Cash paid against accounts inside one half-open window — the Close coupling read (§2).

    `close` adds `total` to the drawer's expected cash and reports `count` beside it; a card or
    cheque payment never touches the drawer, so it never appears here (PRD §4.5).
    """

    count: int
    total: Decimal


# --------------------------------------------------------------------------------------- reads


def get(customer: Customer | CustomerDTO | int) -> CustomerDTO:
    """One customer as a DTO, for a caller reading the record rather than changing it.

    Raises `Customer.DoesNotExist`, the model's own lookup miss; a view turns that into the
    API's 404 (spec/README §6) and no HTTP status leaks into the service (AGENTS.md §2).
    """
    return _dto(Customer.objects.get(pk=_pk(customer)))


def available_credit(customer: Customer | CustomerDTO) -> Decimal:
    """`credit_limit - credit_balance`, never negative (PRD §2.4)."""
    limit = customer.credit_limit
    balance = customer.credit_balance
    return quantize_money(max(limit - balance, Decimal("0.00")))


def payment_reference(number: int) -> str:
    """Render a payment number as `PAY-000001`; the only place the format lives (decision C2)."""
    return f"{REFERENCE_PREFIX}{int(number):0{REFERENCE_DIGITS}d}"


def customer_page(
    *,
    search: Any = None,
    status: Any = None,
    owner: Any = None,
    credit: Any = None,
    sort: Any = None,
    page: int = 1,
    page_size: int = pagination.DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of the customer list, filtered and ordered as PRD §5 asks (spec §4).

    The default view is active customers by name (PRD §5); `status` accepts active/archived/all,
    `owner` and `credit` are tri-state flags (absent means "any"), search is a partial,
    case-insensitive name match, and the three sorts are the PRD's. The page is the shared
    `{count, page, page_size, pages, results[]}` shape with `CustomerDTO` rows, so the view only
    shapes them.
    """
    customers = Customer.objects.all()

    text = "" if search is None else str(search).strip()
    if text:
        customers = customers.filter(name__icontains=text)

    wanted = "active" if status is None or not str(status).strip() else str(status).strip().lower()
    if wanted not in STATUS_FILTERS:
        raise ValidationError({"status": ["Choose active, archived or all."]})
    if wanted != "all":
        customers = customers.filter(is_active=wanted == "active")

    owner_flag = _flag_filter("owner", owner)
    if owner_flag is not None:
        customers = customers.filter(is_owner=owner_flag)
    credit_flag = _flag_filter("credit", credit)
    if credit_flag is not None:
        customers = customers.filter(credit_enabled=credit_flag)

    ordering = SORT_FIELDS.get("name" if sort is None else str(sort).strip().lower())
    if ordering is None:
        raise ValidationError({"sort": ["Choose name, updated or balance."]})

    return pagination.paginate(
        customers.order_by(*ordering),
        page=page,
        page_size=page_size,
        serialize=_dto,
    )


def search(query: Any, limit: int = SEARCH_RESULT_LIMIT) -> list[CustomerSearchHit]:
    """The till's F2 search: name only, active only, capped (PRD §7, spec §4).

    A blank query answers nothing — an empty box must not list the whole shop — and the cap is
    applied in SQL so a one-letter term cannot drag a large catalogue into the modal. Archived
    customers never appear: they cannot be attached to a new sale (PRD §7).
    """
    text = "" if query is None else str(query).strip()
    if not text:
        return []
    rows = Customer.objects.filter(is_active=True, name__icontains=text).order_by("name", "pk")[
        : max(1, int(limit))
    ]
    return [_search_hit(row) for row in rows]


def payments_page(
    customer_id: Customer | CustomerDTO | int,
    *,
    page: int = 1,
    page_size: int = pagination.DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of a customer's payments, newest first (spec §4, PRD §4.4).

    The rows are the immutable receipt records, each carrying its `PAY-` reference and the
    balance it left behind; a payment can be re-read here forever, which is what the receipt
    drill-through opens.
    """
    rows = CustomerPayment.objects.filter(customer_id=_pk(customer_id)).select_related(
        "customer", "operator"
    )
    return pagination.paginate(
        rows.order_by("-at", "-pk"),
        page=page,
        page_size=page_size,
        serialize=_payment_dto,
    )


def activity_page(
    customer_id: Customer | CustomerDTO | int,
    *,
    page: int = 1,
    page_size: int = pagination.DEFAULT_PAGE_SIZE,
    order: Any = None,
) -> dict[str, Any]:
    """One page of the account ledger with each row's running balance (spec §4, PRD §6.4).

    `order=desc` (the default) is the PRD's newest-first screen; `order=asc` is chronological,
    which is how a reconciliation reads. Either way every row carries the balance immediately
    after it, stored when the row was written (acceptance #12) — the running balance is not
    recomputed from today's data, so history stays true after a later settlement.
    """
    wanted = "desc" if order is None or not str(order).strip() else str(order).strip().lower()
    ordering = ACTIVITY_ORDERS.get(wanted)
    if ordering is None:
        raise ValidationError({"order": ["Choose asc or desc."]})
    rows = CustomerAccountActivity.objects.filter(customer_id=_pk(customer_id)).select_related(
        "payment"
    )
    return pagination.paginate(
        rows.order_by(*ordering),
        page=page,
        page_size=page_size,
        serialize=_activity_dto,
    )


def audit_page(
    customer_id: Customer | CustomerDTO | int,
    *,
    page: int = 1,
    page_size: int = pagination.DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of the append-only customer master history, newest first (PRD §6.6, §9).

    The route is manager/admin only; this read answers the rows, one per changed field, as the
    audit trail screen renders them. An archived customer keeps its trail (README §7).
    """
    rows = CustomerAuditEntry.objects.filter(subject_id=_pk(customer_id)).select_related("actor")
    return pagination.paginate(
        rows.order_by("-at", "-pk"),
        page=page,
        page_size=page_size,
        serialize=_audit_dto,
    )


def owner_balance(customer: Customer | CustomerDTO | int | None = None) -> Decimal:
    """The flagged owner's charge balance, read without locking (PRD §3.5, spec §2).

    The settlement path uses this as its pre-check; the authoritative ceiling is re-read under
    the owner row's lock inside `apply_settlement_credit`, so a concurrent payment cannot let a
    settlement through a bound that no longer holds. Pass a customer to read that record's own
    balance instead of the flagged owner's.
    """
    if customer is not None:
        return quantize_money(Customer.objects.get(pk=_pk(customer)).credit_balance)
    owner = Customer.objects.filter(is_owner=True, is_active=True).order_by("pk").first()
    if owner is None:
        raise errors.no_owner_account()
    return quantize_money(owner.credit_balance)


def owner_panel(customer: Customer | CustomerDTO | int) -> OwnerPanel:
    """The owner account panel: charge balance, remainder, contributions and settlements (§4).

    Charge balance is this app's; the contribution rows, their unapplied total and the
    settlement history are inventory's and arrive as DTOs through its named reads — this
    function never joins that table (README §2.1 rules 2 and 6). A customer that is not the
    flagged owner answers an empty panel with `is_owner` false, because contributions belong to
    the single owner account (PRD §3.5).
    """
    customer_dto = get(customer)
    if not customer_dto.is_owner:
        return OwnerPanel(
            customer=customer_dto,
            owner_charge_balance=Decimal("0.00"),
            unapplied_contribution_total=Decimal("0.00"),
            contributions=(),
            settlements=(),
        )

    from eixnpos.apps.inventory.services import (  # function-local: README §2.1 rule 2
        owner_contributions,
        owner_settlements,
        unapplied_contribution_total,
    )

    return OwnerPanel(
        customer=customer_dto,
        owner_charge_balance=customer_dto.credit_balance,
        unapplied_contribution_total=quantize_money(unapplied_contribution_total()),
        contributions=tuple(owner_contributions()),
        settlements=tuple(owner_settlements()),
    )


def cash_payments_in_session(start: datetime, end: datetime) -> CashPaymentsInSession:
    """Cash paid against accounts in `[start, end)` — the `close → customers` read (README §2.1).

    Close adds the total to the drawer's expected cash and lists the payments received as their
    own line, separate from sales takings (PRD §4.5). Only `CASH` counts: card and cheque money
    never entered the drawer. The window is half-open so two adjacent sessions cannot both
    claim the instant a session closed (README §4).
    """
    window = CustomerPayment.objects.filter(method=PaymentMethod.CASH, at__gte=start, at__lt=end)
    total = window.aggregate(total=Sum("amount"))["total"]
    return CashPaymentsInSession(
        count=window.count(),
        total=quantize_money(total or Decimal("0.00")),
    )


# ------------------------------------------------------------------------------------- writing


def create(
    actor: Any,
    data: Mapping[str, Any],
    idempotency_key: str | None = None,
) -> CustomerDTO:
    """Create an active customer, audit every written field and return it (spec §2, PRD §1.2).

    The name is required and trimmed; blank optional fields are stored as NULL, the schema's
    "not set". Enabling credit requires a limit above zero, prefilled from the global default
    when the caller gives none (PRD §2.2). An initial balance is accepted **only here**, must sit
    inside `0 .. limit`, and stamps `initial_balance_set_at` (PRD §2.3). An exact normalised
    name among active customers is a **warning**, never a refusal (PRD §1.3).

    An `Idempotency-Key` makes the submission run once under `customers.create`; a replay returns
    the customer the first submission created.
    """
    require_role(actor, *MANAGER_ROLES)
    values = _clean_create(data)
    if idempotency_key is None:
        customer = _create(actor, values)
        return _dto(customer, duplicate_warning=_duplicate_warning(customer.name, customer.pk))

    proof = idempotency.fingerprint(actor=actor, payload=dict(values))
    with idempotency.guard(CREATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return _dto(cast(Customer, claim.result(Customer)))
        customer = _create(actor, values)
        claim.complete(customer)
    return _dto(customer, duplicate_warning=_duplicate_warning(customer.name, customer.pk))


def update(
    actor: Any,
    customer: Customer | CustomerDTO | int,
    data: Mapping[str, Any],
    reason: str | None = None,
    version: int | None = None,
) -> CustomerDTO:
    """Edit identity, contact detail or the credit profile under optimistic locking (spec §2).

    Only submitted fields are considered and only changed ones are written and audited. A reason
    is required when the credit profile changes and optional for name/contact edits (PRD §9).
    The row lock plus the stored `version` make a stale form a `409 version_conflict` instead of
    a silent overwrite (PRD §11). `credit_balance` and `initial_balance_set_at` are never
    writable here (PRD §2.3); the owner flag has its own actions (PRD §3.2, §3.3). An archived
    customer is read-only (PRD §1.4).

    Credit rules, in the PRD's words: enabling needs a limit above zero (prefilled from the
    current global default); a limit below the current balance is refused; zero while enabling
    is refused; disabling is allowed only at balance zero and clears the stored limit; re-enabling
    prefills the current global default (PRD §2.5).
    """
    require_role(actor, *MANAGER_ROLES)
    _assert_edit_fields(data)
    expected = validation.clean_version(version if version is not None else data.get("version"))
    reason = validation.clean_optional_reason(reason if reason is not None else data.get("reason"))
    values = _clean_edit(data)
    pk = _pk(customer)

    with transaction.atomic():
        locked = Customer.objects.select_for_update().get(pk=pk)
        if not locked.is_active:
            raise errors.customer_archived()
        if locked.version != expected:
            raise errors.version_conflict()

        changes = _apply_edit(locked, values, reason)
        if changes:
            locked.version += 1
            locked.save(update_fields=[*changes, "version", "updated_at"])
            CustomerAuditEntry.record(actor, "updated", locked, changes, reason=reason)

    warning = _duplicate_warning(locked.name, locked.pk) if "name" in values else None
    return _dto(locked, duplicate_warning=warning)


def archive(
    actor: Any,
    customer: Customer | CustomerDTO | int,
    reason: str | None,
) -> CustomerDTO:
    """Archive a customer, never delete it, and audit the reason (spec §2, PRD §1.4).

    Refused while the balance is non-zero with the PRD's exact sentence, and refused for the
    flagged owner: the sequence is settle, clear the flag, archive (PRD §3.4). Archiving an
    already-archived customer is the PRD's rejection, not a no-op.
    """
    require_role(actor, *MANAGER_ROLES)
    reason = validation.clean_reason(reason, action="archive")
    pk = _pk(customer)

    with transaction.atomic():
        locked = Customer.objects.select_for_update().get(pk=pk)
        if not locked.is_active:
            raise errors.already_archived()
        if locked.credit_balance != 0:
            raise errors.archive_balance_outstanding(locked.credit_balance)
        if locked.is_owner:
            raise errors.owner_archive_blocked(locked.name)
        locked.is_active = False
        locked.version += 1
        locked.save(update_fields=["is_active", "version", "updated_at"])
        CustomerAuditEntry.record(actor, "archived", locked, reason=reason)

    return _dto(locked)


def restore(
    actor: Any,
    customer: Customer | CustomerDTO | int,
    reason: str | None,
) -> CustomerDTO:
    """Reactivate an archived customer, with a reason and an audit row (spec §2, PRD §1.4).

    The owner flag is never restored: it is cleared before archiving, and this writes it false
    anyway, so a restore can never create a second active owner (PRD §1.4, decision C1's index
    stays the backstop).
    """
    require_role(actor, *MANAGER_ROLES)
    reason = validation.clean_reason(reason, action="restore")
    pk = _pk(customer)

    with transaction.atomic():
        locked = Customer.objects.select_for_update().get(pk=pk)
        if locked.is_active:
            raise errors.not_archived()
        changes: dict[str, tuple[Any, Any]] = {}
        if locked.is_owner:
            changes["is_owner"] = (True, False)
            locked.is_owner = False
        locked.is_active = True
        locked.version += 1
        locked.save(update_fields=[*changes, "is_active", "version", "updated_at"])
        CustomerAuditEntry.record(actor, "restored", locked, changes or None, reason=reason)

    return _dto(locked)


def set_owner(
    actor: Any,
    customer: Customer | CustomerDTO | int,
    reason: str | None = None,
) -> CustomerDTO:
    """Make this customer the single owner account (spec §2, PRD §3.2).

    A second active owner is **refused**, naming the current one, with no auto-reassignment:
    "A is already the owner account; clear that flag first." (PRD §3.2, acceptance #6 — the
    spec's older "clears the previous owner" row was corrected to this in the same change).

    Setting the flag atomically enables the credit profile: a disabled profile gets the current
    global default limit and keeps its zero balance; an enabled one keeps its limit and balance.
    The generated owner marker's unique index is the backstop for two concurrent attempts, and
    the `IntegrityError` is translated into the same named refusal.
    """
    require_role(actor, *MANAGER_ROLES)
    reason = validation.clean_optional_reason(reason)
    pk = _pk(customer)

    with transaction.atomic():
        locked = Customer.objects.select_for_update().get(pk=pk)
        if not locked.is_active:
            raise errors.customer_archived()
        if locked.is_owner:
            raise errors.already_owner(locked.name)

        current = (
            Customer.objects.filter(is_owner=True, is_active=True)
            .exclude(pk=locked.pk)
            .order_by("pk")
            .first()
        )
        if current is not None:
            raise errors.owner_exists(current.name)

        changes: dict[str, tuple[Any, Any]] = {}
        if not locked.credit_enabled:
            limit = _default_credit_limit()
            changes["credit_enabled"] = (False, True)
            changes["credit_limit"] = (locked.credit_limit, limit)
            locked.credit_enabled = True
            locked.credit_limit = limit
        changes["is_owner"] = (False, True)
        locked.is_owner = True
        locked.version += 1
        try:
            # A savepoint: a lost race leaves the outer transaction usable for the lookup that
            # names the winner (decision C1's index is the arbiter).
            with transaction.atomic():
                locked.save(update_fields=[*changes, "version", "updated_at"])
        except IntegrityError:
            winner = Customer.objects.get(is_owner=True, is_active=True)
            raise errors.owner_exists(winner.name) from None
        CustomerAuditEntry.record(actor, "owner_set", locked, changes, reason=reason)

    return _dto(locked)


def clear_owner(
    actor: Any,
    customer: Customer | CustomerDTO | int,
    reason: str | None = None,
) -> CustomerDTO:
    """Clear the owner flag once the owner is fully settled (spec §2, PRD §3.3).

    Refused while the owner charge balance is non-zero, and refused while any owner contribution
    has an unapplied remainder: contributions and settlements belong to the single owner account,
    so the flag cannot move until both are settled (PRD §3.3).

    Lock order (README §2.1 rule 6): this side takes the **customer** row first, then asks
    inventory for the remainder. The settlement side takes the contribution row first and then
    re-reads the owner, so a settlement already in flight cannot slip past a cleared flag — this
    read either sees the remainder (the settlement has not committed) and refuses, or the
    settlement sees the cleared flag and refuses.
    """
    require_role(actor, *MANAGER_ROLES)
    reason = validation.clean_optional_reason(reason)
    pk = _pk(customer)

    with transaction.atomic():
        locked = Customer.objects.select_for_update().get(pk=pk)
        if not locked.is_active:
            raise errors.customer_archived()
        if not locked.is_owner:
            raise errors.not_owner(locked.name)
        if locked.credit_balance != 0:
            raise errors.owner_balance_outstanding(locked.credit_balance)

        remainder = _unapplied_contribution_total()
        if remainder != 0:
            raise errors.owner_contributions_unapplied(remainder)

        locked.is_owner = False
        locked.version += 1
        locked.save(update_fields=["is_owner", "version", "updated_at"])
        CustomerAuditEntry.record(
            actor, "owner_cleared", locked, {"is_owner": (True, False)}, reason=reason
        )

    return _dto(locked)


def charge_account(
    customer_id: Customer | CustomerDTO | int,
    amount: Any,
    sale: Any = None,
    *,
    sale_number: str | None = None,
) -> Decimal:
    """Charge a sale to the account and return the new balance (spec §2, PRD §2.4, §7).

    The function Sales calls **inside its own transaction**: the customer row is locked here, the
    charge is refused when `available < amount` (stable code `credit_limit_exceeded`), the balance
    is incremented and one `CHARGE` activity row references the sale. `sale` is any object with
    `pk` and `number`; a caller that already holds the number text passes `sale_number` instead.

    An archived customer cannot take an On Account sale (PRD §8), and a disabled profile has no
    available credit, so both are refused by the same ceiling.
    """
    value = validation.clean_positive_money("amount", amount)
    reference, sale_pk = _sale_reference(sale, sale_number)

    with transaction.atomic():
        customer = Customer.objects.select_for_update().get(pk=_pk(customer_id))
        if not customer.is_active:
            raise errors.customer_archived()
        available = customer.credit_limit - customer.credit_balance
        if available < value:
            raise errors.credit_limit_exceeded(customer, value, available)
        customer.credit_balance = quantize_money(customer.credit_balance + value)
        customer.version += 1
        customer.save(update_fields=["credit_balance", "version", "updated_at"])
        _record_activity(
            customer,
            ActivityKind.CHARGE,
            value,
            ActivityDirection.DEBIT,
            reference=reference,
            sale_id=sale_pk,
        )
        return quantize_money(customer.credit_balance)


def release_credit(
    customer_id: Customer | CustomerDTO | int,
    amount: Any,
    reversal: Any = None,
) -> tuple[Decimal, Decimal]:
    """Reverse up to the outstanding balance; return `(credited, remainder_to_cash)` (spec §2).

    The only function Sales calls during a void or return (decision C3). It never drives the
    balance below zero: the credited part is capped at what is owed, the remainder is the
    caller's to pay in cash, and one `REVERSAL` activity row is written when anything was
    credited (PRD §9.4, §10.4).
    """
    value = validation.clean_positive_money("amount", amount)
    reference = _document_reference(reversal)

    with transaction.atomic():
        customer = Customer.objects.select_for_update().get(pk=_pk(customer_id))
        credited = min(value, customer.credit_balance)
        remainder = value - credited
        if credited > 0:
            customer.credit_balance = quantize_money(customer.credit_balance - credited)
            customer.version += 1
            customer.save(update_fields=["credit_balance", "version", "updated_at"])
            _record_activity(
                customer,
                ActivityKind.REVERSAL,
                credited,
                ActivityDirection.CREDIT,
                reference=reference,
            )
        return quantize_money(credited), quantize_money(remainder)


def record_payment(
    actor: Any,
    customer_id: Customer | CustomerDTO | int,
    amount: Any,
    method: Any,
    note: Any = None,
    idempotency_key: str | None = None,
) -> PaymentDTO:
    """Record a "Pay on account" payment and return its receipt DTO (spec §2, PRD §4.3).

    Both roles may pay down debt (PRD §"Users"); `CHEQUE` stays manager/admin-only, the same gate
    the sale screen applies. `0 < amount <= balance` — no overpayment (PRD §4.2, §14) — and the
    balance is reduced under a row lock, so two payments on one customer serialise. The `PAY-`
    number is allocated from the shared sequence inside this transaction, tagged with the
    `Idempotency-Key` scope `customers.payment`, and one immutable payment plus one `PAYMENT`
    activity row are written. An archived customer takes no payment (PRD §4.1).
    """
    require_role(actor)
    value = validation.clean_positive_money("amount", amount)
    method = validation.clean_payment_method(method)
    if method == PaymentMethod.CHEQUE:
        require_role(actor, *MANAGER_ROLES)
    note = validation.clean_optional_text("note", note)
    pk = _pk(customer_id)

    if idempotency_key is None:
        return _record_payment(actor, pk, value, method, note)

    proof = idempotency.fingerprint(
        actor=actor,
        payload={"customer_id": pk, "amount": str(value), "method": method, "note": note},
    )
    with idempotency.guard(PAYMENT_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return _payment_dto(cast(CustomerPayment, claim.result(CustomerPayment)))
        dto = _record_payment(actor, pk, value, method, note)
        claim.complete(CustomerPayment.objects.get(pk=dto.id))
    return dto


# ------------------------------------------------------------------------------------ internals


def apply_settlement_credit(
    amount: Any,
    reference: str | None,
    operator: Any,
) -> Decimal:
    """Apply an owner contribution settlement to the owner's charge balance (spec §2, §7).

    Called by `inventory.services.settle_contribution` **inside its transaction, after it has
    locked the contribution row** (README §2.1 rule 6's lock order: inventory row first, then
    the customer row this function locks). Manager/admin only — the panel's Apply action is
    theirs (PRD §3.5) — and `0 < amount <= credit_balance`; the ceiling is checked here, under
    the row lock, because the balance is this app's number and an unlocked pre-check could pass
    against a balance a concurrent payment then reduced.

    The balance falls, `version` moves so a stale edit form answers `409 version_conflict`, and
    one immutable `SETTLEMENT` activity row references the contribution. There is no cash-out:
    an unapplied remainder simply stays on the contribution for a later charge (PRD §3.6).
    """
    require_role(operator, *MANAGER_ROLES)
    value = validation.clean_positive_money("amount", amount)
    reference_text = "" if reference is None else str(reference).strip()

    with transaction.atomic():
        owner = (
            Customer.objects.select_for_update()
            .filter(is_owner=True, is_active=True)
            .order_by("pk")
            .first()
        )
        if owner is None:
            raise errors.no_owner_account()
        if value > owner.credit_balance:
            raise errors.settlement_exceeds_owner_balance(value, owner.credit_balance)
        owner.credit_balance = quantize_money(owner.credit_balance - value)
        owner.version += 1
        owner.save(update_fields=["credit_balance", "version", "updated_at"])
        _record_activity(
            owner,
            ActivityKind.SETTLEMENT,
            value,
            ActivityDirection.CREDIT,
            reference=reference_text or None,
        )
        return quantize_money(owner.credit_balance)


def _flag_filter(field: str, value: Any) -> bool | None:
    """An optional list filter: absent means "either", otherwise true or false (PRD §5)."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text in ("true", "1"):
        return True
    if text in ("false", "0"):
        return False
    raise ValidationError({field: ["Enter true or false."]})


def _search_hit(customer: Customer) -> CustomerSearchHit:
    """One F2 result: the name, one contact hint and the credit figures (PRD §7)."""
    return CustomerSearchHit(
        id=customer.pk,
        name=customer.name,
        contact=customer.phone or customer.email,
        credit_enabled=customer.credit_enabled,
        credit_balance=quantize_money(customer.credit_balance),
        available_credit=available_credit(customer),
    )


def _activity_dto(activity: CustomerAccountActivity) -> ActivityDTO:
    """One ledger row with its stored balance-after as the running balance (acceptance #12)."""
    balance = quantize_money(activity.balance_after)
    return ActivityDTO(
        id=activity.pk,
        at=activity.at,
        kind=activity.kind,
        amount=quantize_money(activity.amount),
        direction=activity.direction,
        balance_after=balance,
        running_balance=balance,
        reference=activity.reference,
        payment_id=activity.payment_id,
        payment_reference=(
            None if activity.payment_id is None else payment_reference(activity.payment.number)
        ),
        sale_id=activity.sale_id,
    )


def _audit_dto(entry: CustomerAuditEntry) -> AuditDTO:
    """One audit row as text values and an actor identity pair (README §7)."""
    return AuditDTO(
        id=entry.pk,
        at=entry.at,
        actor_id=entry.actor_id,
        actor_name=entry.actor.display_name,
        action=entry.action,
        field=entry.field,
        old_value=entry.old_value,
        new_value=entry.new_value,
        reason=entry.reason,
    )


def _create(actor: Any, values: dict[str, Any]) -> Customer:
    """The insert plus its per-field audit rows, inside one transaction."""
    with transaction.atomic():
        customer = Customer(**values)
        customer.save()
        CustomerAuditEntry.record(actor, "created", customer, _creation_changes(customer))
    return customer


def _record_payment(
    actor: Any,
    customer_id: int,
    amount: Decimal,
    method: str,
    note: str | None,
) -> PaymentDTO:
    """The payment write itself: lock, number, snapshot, ledger row, receipt DTO."""
    with transaction.atomic():
        customer = Customer.objects.select_for_update().get(pk=customer_id)
        if not customer.is_active:
            raise errors.customer_archived_payment()
        if amount > customer.credit_balance:
            raise errors.payment_exceeds_balance(customer.credit_balance)
        number = next_number("payment")
        customer.credit_balance = quantize_money(customer.credit_balance - amount)
        customer.version += 1
        customer.save(update_fields=["credit_balance", "version", "updated_at"])
        payment = CustomerPayment.objects.create(
            number=number,
            customer=customer,
            amount=amount,
            method=method,
            note=note,
            operator=actor,
            at=timezone.now(),
            balance_after=customer.credit_balance,
        )
        _record_activity(
            customer,
            ActivityKind.PAYMENT,
            amount,
            ActivityDirection.CREDIT,
            reference=payment_reference(number),
            payment=payment,
        )
    return _payment_dto(payment)


def _record_activity(
    customer: Customer,
    kind: str,
    amount: Decimal,
    direction: str,
    *,
    reference: str | None = None,
    payment: CustomerPayment | None = None,
    sale_id: int | None = None,
) -> CustomerAccountActivity:
    """Append one ledger row; `balance_after` is the balance the customer now has."""
    return CustomerAccountActivity.objects.create(
        customer=customer,
        kind=kind,
        amount=amount,
        direction=direction,
        balance_after=customer.credit_balance,
        reference=reference,
        payment=payment,
        sale_id=sale_id,
    )


def _clean_create(data: Mapping[str, Any]) -> dict[str, Any]:
    """Clean and cross-check every create field, returning exactly what the row stores."""
    _assert_fields(data, _CREATE_FIELDS)
    name = validation.clean_name(data.get("name"))
    email = validation.clean_email(data.get("email"))
    phone = validation.clean_optional_text("phone", data.get("phone"))
    address = validation.clean_optional_text("address", data.get("address"))

    enabled = validation.clean_bool("credit_enabled", data.get("credit_enabled"), default=False)
    limit = validation.clean_money("credit_limit", data.get("credit_limit"))
    initial = validation.clean_money("initial_balance", data.get("initial_balance"))

    if enabled:
        limit = _default_credit_limit() if limit is None else limit
        if limit <= 0:
            raise ValidationError({"credit_limit": ["Enter a credit limit greater than zero."]})
    else:
        if limit not in (None, Decimal("0.00")):
            raise ValidationError(
                {"credit_limit": ["Enable the credit profile to set a credit limit."]}
            )
        limit = Decimal("0.00")

    balance = Decimal("0.00") if initial is None else initial
    if balance < 0:
        raise ValidationError({"initial_balance": ["The initial balance cannot be negative."]})
    if balance > 0 and not enabled:
        raise ValidationError(
            {"initial_balance": ["An initial balance requires the credit profile."]}
        )
    if balance > limit:
        raise ValidationError(
            {"initial_balance": ["The initial balance cannot exceed the credit limit."]}
        )

    return {
        "name": name,
        "email": email,
        "phone": phone,
        "address": address,
        "credit_enabled": enabled,
        "credit_limit": limit,
        "credit_balance": balance,
        "initial_balance_set_at": timezone.now() if balance > 0 else None,
    }


def _clean_edit(data: Mapping[str, Any]) -> dict[str, Any]:
    """Clean only the submitted editable fields; an absent key is not a value."""
    values: dict[str, Any] = {}
    if "name" in data:
        values["name"] = validation.clean_name(data.get("name"))
    if "email" in data:
        values["email"] = validation.clean_email(data.get("email"))
    for field in ("phone", "address"):
        if field in data:
            values[field] = validation.clean_optional_text(field, data.get(field))
    if "credit_enabled" in data:
        values["credit_enabled"] = validation.clean_bool(
            "credit_enabled", data.get("credit_enabled")
        )
    if "credit_limit" in data:
        limit = validation.clean_money("credit_limit", data.get("credit_limit"))
        values["credit_limit"] = _MISSING if limit is None else limit
    return values


def _apply_edit(
    customer: Customer,
    values: dict[str, Any],
    reason: str | None,
) -> dict[str, tuple[Any, Any]]:
    """Mutate `customer` for the submitted values and return the changed fields.

    The credit branch is the PRD §2.5 state machine: enable → prefill, disable only at zero and
    clear the stored limit, lower never below the balance. A change to either credit field needs
    a reason (PRD §9), which is checked here because "submitted" is not "changed".
    """
    changes: dict[str, tuple[Any, Any]] = {}

    if "name" in values:
        new_name = values["name"].upper()
        if new_name != customer.name:
            changes["name"] = (customer.name, new_name)
            customer.name = new_name
    for field in ("email", "phone", "address"):
        if field in values and values[field] != getattr(customer, field):
            changes[field] = (getattr(customer, field), values[field])
            setattr(customer, field, values[field])

    enabled = values.get("credit_enabled", customer.credit_enabled)
    limit = values.get("credit_limit", _MISSING)

    if enabled and not customer.credit_enabled:
        new_limit = _default_credit_limit() if limit is _MISSING else limit
        if new_limit <= 0:
            raise ValidationError({"credit_limit": ["Enter a credit limit greater than zero."]})
        changes["credit_enabled"] = (False, True)
        changes["credit_limit"] = (customer.credit_limit, new_limit)
        customer.credit_enabled = True
        customer.credit_limit = new_limit
    elif not enabled and customer.credit_enabled:
        if customer.credit_balance != 0:
            raise errors.credit_disable_balance_outstanding(customer.credit_balance)
        if limit is not _MISSING and limit != 0:
            raise ValidationError(
                {"credit_limit": ["Disabling the credit profile clears the credit limit."]}
            )
        changes["credit_enabled"] = (True, False)
        changes["credit_limit"] = (customer.credit_limit, Decimal("0.00"))
        customer.credit_enabled = False
        customer.credit_limit = Decimal("0.00")
    elif limit is not _MISSING:
        if not customer.credit_enabled:
            if limit != 0:
                raise ValidationError(
                    {"credit_limit": ["Enable the credit profile to set a credit limit."]}
                )
        else:
            if limit <= 0:
                raise ValidationError({"credit_limit": ["Enter a credit limit greater than zero."]})
            if limit < customer.credit_balance:
                raise errors.credit_limit_below_balance(customer.credit_balance)
            if limit != customer.credit_limit:
                changes["credit_limit"] = (customer.credit_limit, limit)
                customer.credit_limit = limit

    if _CREDIT_FIELDS.intersection(changes) and not reason:
        raise ValidationError({"reason": ["A reason is required to change the credit profile."]})
    return changes


def _creation_changes(customer: Customer) -> dict[str, tuple[Any, Any]]:
    """One `(None, value)` pair per field the create actually wrote (README §7)."""
    changes: dict[str, tuple[Any, Any]] = {}
    for field in ("name", "email", "phone", "address"):
        value = getattr(customer, field)
        if value not in (None, ""):
            changes[field] = (None, value)
    if customer.credit_enabled:
        changes["credit_enabled"] = (None, True)
    if customer.credit_limit:
        changes["credit_limit"] = (None, customer.credit_limit)
    if customer.credit_balance:
        changes["credit_balance"] = (None, customer.credit_balance)
    return changes


def _duplicate_warning(name: str, exclude_pk: int | None) -> str | None:
    """The PRD §1.3 non-blocking warning: an exact normalised name among active customers.

    Never a refusal and never a hard constraint — two real customers may share a name. The
    comparison is trimmed (done by the caller) and case-insensitive.
    """
    query = Customer.objects.filter(is_active=True, name__iexact=name)
    if exclude_pk is not None:
        query = query.exclude(pk=exclude_pk)
    other = query.order_by("pk").first()
    if other is None:
        return None
    return f"A customer named '{other.name}' already exists."


def _default_credit_limit() -> Decimal:
    """The App Settings global default, read through its service (function-local, README §2.1)."""
    from eixnpos.apps.app_settings.services import get

    return quantize_money(get().default_credit_limit)


def _unapplied_contribution_total() -> Decimal:
    """The owner's unapplied remainder, read through inventory's named service (README §2.1).

    The import is function-local: inventory imports nothing from this app's models, but the
    coupling table names the edge and a module-level import would load another app on import.
    """
    from eixnpos.apps.inventory.services import unapplied_contribution_total

    return quantize_money(unapplied_contribution_total())


def _assert_fields(data: Mapping[str, Any], allowed: frozenset[str]) -> None:
    """Refuse keys the service does not write, instead of dropping them silently."""
    if not isinstance(data, Mapping):
        raise TypeError("data must be a mapping of field names to values")
    unknown = sorted(set(data) - allowed)
    if not unknown:
        return
    field = unknown[0]
    message = _NEVER_EDITABLE.get(field, "This field cannot be edited.")
    raise ValidationError({field: [message]})


def _assert_edit_fields(data: Mapping[str, Any]) -> None:
    """`update` writes the identity/contact/credit fields plus reason and version only."""
    _assert_fields(data, _EDIT_FIELDS)


def _sale_reference(sale: Any, sale_number: str | None) -> tuple[str | None, int | None]:
    """The activity reference and sale id from a sale object, or from its number text."""
    if sale is None:
        text = "" if sale_number is None else str(sale_number).strip()
        return (text or None), None
    reference = str(getattr(sale, "number", "")).strip()
    return (reference or None), getattr(sale, "pk", None)


def _document_reference(reversal: Any) -> str | None:
    """The activity reference for a reversal: its document number when it has one."""
    if reversal is None:
        return None
    number = getattr(reversal, "number", None)
    if number is None:
        return None
    return str(number)


def _dto(customer: Customer, *, duplicate_warning: str | None = None) -> CustomerDTO:
    limit = quantize_money(customer.credit_limit)
    balance = quantize_money(customer.credit_balance)
    return CustomerDTO(
        id=customer.pk,
        name=customer.name,
        email=customer.email,
        phone=customer.phone,
        address=customer.address,
        credit_enabled=customer.credit_enabled,
        credit_limit=limit,
        credit_balance=balance,
        available_credit=quantize_money(max(limit - balance, Decimal("0.00"))),
        initial_balance_set_at=customer.initial_balance_set_at,
        is_owner=customer.is_owner,
        is_active=customer.is_active,
        version=customer.version,
        created_at=customer.created_at,
        updated_at=customer.updated_at,
        duplicate_warning=duplicate_warning,
    )


def _payment_dto(payment: CustomerPayment) -> PaymentDTO:
    return PaymentDTO(
        id=payment.pk,
        number=payment.number,
        reference=payment_reference(payment.number),
        customer_id=payment.customer_id,
        customer_name=payment.customer.name,
        amount=quantize_money(payment.amount),
        method=payment.method,
        note=payment.note,
        operator_id=payment.operator_id,
        at=payment.at,
        balance_after=quantize_money(payment.balance_after),
        operator_name=payment.operator.display_name,
    )


def _pk(customer: Customer | CustomerDTO | int) -> int:
    if isinstance(customer, int):
        return customer
    pk = getattr(customer, "pk", None)
    return customer.id if pk is None else pk


__all__ = [
    "ACTIVITY_ORDERS",
    "CREATE_SCOPE",
    "MANAGER_ROLES",
    "PAYMENT_SCOPE",
    "SEARCH_RESULT_LIMIT",
    "SORT_FIELDS",
    "STATUS_FILTERS",
    "ActivityDTO",
    "AuditDTO",
    "CashPaymentsInSession",
    "CustomerDTO",
    "CustomerSearchHit",
    "OwnerPanel",
    "PaymentDTO",
    "activity_page",
    "apply_settlement_credit",
    "archive",
    "audit_page",
    "available_credit",
    "cash_payments_in_session",
    "charge_account",
    "clear_owner",
    "create",
    "customer_page",
    "get",
    "owner_balance",
    "owner_panel",
    "payment_reference",
    "payments_page",
    "record_payment",
    "release_credit",
    "restore",
    "search",
    "set_owner",
    "update",
]
