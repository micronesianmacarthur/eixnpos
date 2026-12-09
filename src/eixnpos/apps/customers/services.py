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
- `inventory.services.unapplied_contribution_total` for the owner's unapplied remainder
  (function-local, and only from `clear_owner`). That is the `inventory ↔ customers` edge,
  README §2.1 rule 6: the writers on the other side lock the contribution row first, so this
  side locks the customer row first and only then reads the remainder — a settlement in flight
  still makes the read see an unapplied amount, so the flag cannot slip away from it.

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
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.core import idempotency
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
    row keeps forever (PRD §4.2, §14).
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
    )


def _pk(customer: Customer | CustomerDTO | int) -> int:
    if isinstance(customer, int):
        return customer
    pk = getattr(customer, "pk", None)
    return customer.id if pk is None else pk


__all__ = [
    "CREATE_SCOPE",
    "MANAGER_ROLES",
    "PAYMENT_SCOPE",
    "CustomerDTO",
    "PaymentDTO",
    "archive",
    "available_credit",
    "charge_account",
    "clear_owner",
    "create",
    "get",
    "payment_reference",
    "record_payment",
    "release_credit",
    "restore",
    "set_owner",
    "update",
]
