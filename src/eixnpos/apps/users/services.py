"""Staff-account services: roles, capabilities, credentials and sign-in (users.md §2).

One place decides who may act on whom. Every caller — an API view, a management command or
another app's service — goes through these functions, so authority is not re-implemented in a
view and cannot drift from the capability matrix (ADR 0002, core.md §6). `require_role` proves
the actor is signed in and active; `users.validation` owns the field rules and the authority
comparisons, and `users.errors` owns the codes and statuses, so a refusal reads the same
wherever it is raised.

Views call services; services call `require_role` and validation. An archived account is
read-only: every master-change function refuses it, and `authenticate` refuses it before
checking a credential. Each write runs in one transaction with its audit rows, so history and
state agree or neither moved.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.sessions.models import Session
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from eixnpos.core import idempotency
from eixnpos.core.auth import require_role
from eixnpos.core.errors import BusinessRule

from . import errors, validation
from .audit import record_auth_event, record_master_change
from .models import Role, User, UserAction

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_DURATION = timedelta(minutes=10)

#: Idempotency scopes (spec/README §6). The create scope is named by users.md §2; the reset
#: procedure's scope follows the same `<app>.<operation>` shape.
CREATE_SCOPE = "users.create"
RESET_CREDENTIALS_SCOPE = "users.reset_credentials"

AUTH_OK = "ok"
AUTH_INVALID = "invalid_credentials"
AUTH_LOCKED = "locked"
AUTH_ARCHIVED = "archived"


# --------------------------------------------------------------------------- public services


def create_user(
    actor: User,
    *,
    username: str,
    display_name: str,
    password: str,
    pin: str,
    role: str = Role.CASHIER,
    email: str = "",
    phone: str = "",
    idempotency_key: str | None = None,
) -> User:
    """Create an active account; the creator's authority bounds the role (spec §2, PRD §1.2).

    The initial password is chosen by someone else, so the account starts with
    `must_change_password` set. The role is the only identity attribute the caller supplies;
    `is_staff`/`is_superuser` are derived from it in the same insert (ADR 0001).

    A submission carrying an `Idempotency-Key` runs once (spec §2; spec/README §6): a retry
    returns the account the first submission created, and the same key with a different body is
    `409 idempotency_key_reused`. The claim commits with the insert, so a refused creation
    leaves no key behind and the corrected retry works.
    """
    require_role(actor)
    if idempotency_key is None:
        return _create_user(
            actor,
            username=username,
            display_name=display_name,
            password=password,
            pin=pin,
            role=role,
            email=email,
            phone=phone,
        )
    proof = idempotency.fingerprint(
        actor=actor,
        payload={
            "username": username,
            "display_name": display_name,
            "email": email,
            "phone": phone,
            "role": role,
            "password": password,
            "pin": pin,
        },
    )
    with idempotency.guard(CREATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return claim.result(User)
        user = _create_user(
            actor,
            username=username,
            display_name=display_name,
            password=password,
            pin=pin,
            role=role,
            email=email,
            phone=phone,
        )
        claim.complete(user)
    return user


def _create_user(
    actor: User,
    *,
    username: str,
    display_name: str,
    password: str,
    pin: str,
    role: str,
    email: str,
    phone: str,
) -> User:
    """The insert `create_user` guards; the field rules run here, inside the claim."""
    role = validation.clean_role(role)
    validation.assert_can_assign_role(actor, role)
    username = validation.clean_username(username)
    display_name = validation.clean_display_name(display_name)
    email = validation.clean_email(email)
    phone = validation.clean_phone(phone)
    validation.clean_password(password, username=username)
    validation.clean_pin(pin)
    validation.assert_username_available(username)
    fingerprint = pin_fingerprint(pin)
    validation.assert_pin_available(fingerprint)

    try:
        with transaction.atomic():
            user = User(
                username=username,
                display_name=display_name,
                email=email,
                phone=phone,
                role=role,
                password=make_password(password),
                pin_hash=make_password(pin),
                pin_fingerprint=fingerprint,
                must_change_password=True,
                is_staff=role == Role.ADMIN,
                is_superuser=role == Role.ADMIN,
            )
            user.save()
            record_master_change(actor, user, UserAction.CREATED)
    except IntegrityError:
        # A concurrent writer beat the pre-checks; re-run them to raise the friendly 400/409
        # rather than leaking an IntegrityError, or re-raise if it was another constraint.
        validation.assert_username_available(username)
        validation.assert_pin_available(fingerprint)
        raise
    return user


def update_user(
    actor: User,
    user: User,
    *,
    version: int,
    username: str | None = None,
    display_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    reason: str | None = None,
) -> User:
    """Edit an account's identity fields, refusing a stale form (PRD §1.3, §9).

    Only display name, email and phone are editable here; the username is immutable and a role
    change has its own service because it needs a reason, the authority matrix and the
    last-active-admin lock (`set_role`). `username` is accepted solely so a submitted one can
    be refused with a field error rather than silently ignored.

    `version` is the optimistic-locking token the form loaded: the row is locked and the token
    compared before anything is written, so two operators editing the same account cannot both
    save — the second gets `409 version_conflict` and reloads (PRD §9). One audit row is
    written per field that actually changed; a save that changes nothing is a no-op and does
    not bump the version.
    """
    require_role(actor)
    reason = validation.clean_reason(reason, required=False)

    with transaction.atomic():
        target = _locked(user)
        validation.assert_can_manage_account(actor, target)
        validation.assert_active(target)
        if target.version != version:
            raise errors.version_conflict()
        validation.assert_username_unmodified(target, username)

        changes: dict[str, tuple[object, object]] = {}
        if display_name is not None:
            new_display_name = validation.clean_display_name(display_name)
            if new_display_name != target.display_name:
                changes["display_name"] = (target.display_name, new_display_name)
                target.display_name = new_display_name
        if email is not None:
            new_email = validation.clean_email(email)
            if new_email != target.email:
                changes["email"] = (target.email, new_email)
                target.email = new_email
        if phone is not None:
            new_phone = validation.clean_phone(phone)
            if new_phone != target.phone:
                changes["phone"] = (target.phone, new_phone)
                target.phone = new_phone

        if not changes:
            return target
        target.version += 1
        target.save(update_fields=[*changes, "version"])
        record_master_change(actor, target, UserAction.UPDATED, changes, reason=reason)
    return target


def set_role(actor: User, user: User, role: str, *, reason: str | None = None) -> User:
    """Change an account's role, flipping the derived Django flags in the same transaction.

    Refuses an actor acting above their own authority (403), demoting the last active admin
    (409) and a self-change (403). The admin rows are locked before the count, so two
    concurrent demotions cannot both see two admins and both succeed (PRD §2.5).
    """
    require_role(actor)
    role = validation.clean_role(role)
    reason = validation.clean_reason(reason)
    validation.assert_can_assign_role(actor, role)

    with transaction.atomic():
        target, admins = _lock_target_and_admins(user)
        validation.assert_can_manage_account(actor, target)
        validation.assert_active(target)
        if target.role == role:
            return target
        # The last-admin rule is checked before the self rule: a sole admin demoting itself is
        # both "your own role" and "the last active admin", and the specific 409 names the
        # action that actually unblocks it (promote another admin first).
        if target.role == Role.ADMIN:
            _refuse_last_admin(target, admins, new_role=role)
        validation.assert_not_self_role_change(actor, target)

        old_role = target.role
        target.role = role
        target.is_staff = role == Role.ADMIN
        target.is_superuser = role == Role.ADMIN
        target.version += 1
        target.save(update_fields=["role", "is_staff", "is_superuser", "version"])
        record_master_change(
            actor, target, UserAction.ROLE_CHANGED, {"role": (old_role, role)}, reason=reason
        )
    return target


def archive_user(actor: User, user: User, reason: str | None = None) -> User:
    """Archive an account: keep every row, free the PIN, kill its live sessions (PRD §1.5).

    A manager may archive a cashier or another manager, never an admin. Archiving sets
    `is_active = False`; the generated `active_pin` column then becomes `NULL`, releasing the
    PIN while the username stays reserved by the row. Session rows are deleted in the same
    transaction — the middleware also re-checks `is_active`, this makes the till stop at the
    next click even before that.
    """
    require_role(actor)
    reason = validation.clean_reason(reason)

    with transaction.atomic():
        target, admins = _lock_target_and_admins(user)
        validation.assert_can_manage_account(actor, target)
        validation.assert_active(target)
        if target.role == Role.ADMIN:
            # As in set_role: report the last-admin conflict before the self-archive refusal.
            _refuse_last_admin(target, admins)
        validation.assert_not_self_archive(actor, target)

        target.is_active = False
        target.version += 1
        target.save(update_fields=["is_active", "version"])
        _delete_user_sessions(target)
        record_master_change(actor, target, UserAction.ARCHIVED, reason=reason)
    return target


def restore_user(actor: User, user: User, reason: str | None = None) -> User:
    """Reactivate an archived account with its role and history unchanged (PRD §1.6).

    Restoring an account that is already active is a no-op: the UI only offers restore on an
    archived row, so reaching here with an active one means a replayed request, not a change.
    """
    require_role(actor)
    reason = validation.clean_reason(reason)

    with transaction.atomic():
        target = _locked(user)
        validation.assert_can_manage_account(actor, target)
        if target.is_active:
            return target
        try:
            target.is_active = True
            target.version += 1
            target.save(update_fields=["is_active", "version"])
        except IntegrityError as exc:
            # The PIN may have been taken by another active account while this row was
            # archived; the unique index is the arbiter, and restoration leaves the PIN as
            # stored rather than silently inventing one.
            raise errors.pin_in_use() from exc
        record_master_change(actor, target, UserAction.RESTORED, reason=reason)
    return target


def update_user(
    actor: User,
    user: User,
    *,
    version: int,
    display_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    reason: str | None = None,
) -> User:
    """Edit identity fields with the optimistic-locking token the form loaded (PRD §1.3, §9).

    Usernames and credentials are never editable here: a rename is forbidden (PRD §1.4) and
    credentials move through the reset actions or My account. The target row is locked, so two
    concurrent saves are serialised; the second sees the bumped `version` and is refused with
    `409 version_conflict` instead of silently overwriting the first (PRD §9). Only named
    fields are considered, and only changed ones are audited — one row per field (PRD §7).
    """
    require_role(actor)
    reason = validation.clean_reason(reason, required=False)

    with transaction.atomic():
        target = _locked(user)
        validation.assert_can_manage_account(actor, target)
        validation.assert_active(target)
        if target.version != version:
            raise errors.version_conflict()

        changes: dict[str, tuple[object, object]] = {}
        if display_name is not None:
            cleaned_name = validation.clean_display_name(display_name)
            if cleaned_name != target.display_name:
                changes["display_name"] = (target.display_name, cleaned_name)
        if email is not None:
            cleaned_email = validation.clean_email(email)
            if cleaned_email != target.email:
                changes["email"] = (target.email, cleaned_email)
        if phone is not None:
            cleaned_phone = validation.clean_phone(phone)
            if cleaned_phone != target.phone:
                changes["phone"] = (target.phone, cleaned_phone)
        if not changes:
            return target

        for field, (_, new_value) in changes.items():
            setattr(target, field, new_value)
        target.version += 1
        target.save(update_fields=[*changes, "version"])
        record_master_change(actor, target, UserAction.UPDATED, changes, reason=reason or None)
    return target


def reset_credentials(
    actor: User,
    user: User,
    kind: str,
    value: str,
    *,
    reason: str | None = None,
    idempotency_key: str | None = None,
) -> User:
    """Reset another account's password or PIN within the actor's authority (spec §2).

    A password reset sets `must_change_password`; a PIN reset does not. The value is never
    returned and never audited — the row records that a reset happened, not what it was.

    A submission carrying an `Idempotency-Key` runs once (spec §2; spec/README §6): a retry
    returns the target account without touching the credential again. The key is claimed and
    released in the reset's own transaction, and the fingerprint is an HMAC, so the table never
    holds a credential the body carried.
    """
    require_role(actor)
    if idempotency_key is None:
        return _reset_credentials(actor, user, kind, value, reason=reason)
    proof = idempotency.fingerprint(
        actor=actor,
        payload={"target": user.pk, "kind": kind, "value": value, "reason": reason},
    )
    with idempotency.guard(RESET_CREDENTIALS_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return claim.result(User)
        target = _reset_credentials(actor, user, kind, value, reason=reason)
        claim.complete(target)
    return target


def _reset_credentials(
    actor: User,
    user: User,
    kind: str,
    value: str,
    *,
    reason: str | None = None,
) -> User:
    """The reset `reset_credentials` guards; the authority and policy checks run here."""
    reason = validation.clean_reason(reason)
    if kind not in {"password", "pin"}:
        raise ValidationError({"kind": ["Kind must be 'password' or 'pin'."]})

    try:
        with transaction.atomic():
            target = _locked(user)
            validation.assert_can_manage_account(actor, target)
            validation.assert_active(target)
            if actor.pk == target.pk:
                # PRD §2.4: a credential is reset on yourself only through My account, which
                # requires the current password; the staff reset path never bypasses it.
                raise BusinessRule(
                    errors.SELF_ACTION_FORBIDDEN,
                    "Use My account to change your own password or PIN.",
                    status_code=status.HTTP_403_FORBIDDEN,
                )

            if kind == "password":
                validation.clean_password(value, username=target.username)
                if check_password(value, target.password):
                    raise ValidationError(
                        {"password": ["A password cannot be the previous password."]}
                    )
                target.password = make_password(value)
                target.must_change_password = True
                target.version += 1
                target.save(update_fields=["password", "must_change_password", "version"])
                record_master_change(actor, target, UserAction.PASSWORD_RESET, reason=reason)
            else:
                validation.clean_pin(value)
                fingerprint = pin_fingerprint(value)
                validation.assert_pin_available(fingerprint, exclude_pk=target.pk)
                target.pin_hash = make_password(value)
                target.pin_fingerprint = fingerprint
                target.version += 1
                target.save(update_fields=["pin_hash", "pin_fingerprint", "version"])
                record_master_change(actor, target, UserAction.PIN_RESET, reason=reason)
    except IntegrityError as exc:
        raise errors.pin_in_use() from exc
    return target


def change_own_password(user: User, current: str, new: str) -> User:
    """Change the signed-in user's own password after proving the current one (PRD §3.7).

    The trail distinguishes the two reasons the owner sets a password: a change made while the
    forced-change flag is set is that forced change being completed (PRD §3.6), and a voluntary
    one is a self-change (PRD §3.7). One event, one row, named for what actually happened.
    """
    require_role(user)

    with transaction.atomic():
        target = _locked(user)
        if not check_password(current or "", target.password):
            raise ValidationError({"current": ["The current password is incorrect."]})
        forced = target.must_change_password
        validation.clean_password(new, username=target.username, previous=current, field="new")
        target.password = make_password(new)
        target.must_change_password = False
        target.version += 1
        target.save(update_fields=["password", "must_change_password", "version"])
        action = (
            UserAction.FORCED_PASSWORD_CHANGE_COMPLETED
            if forced
            else UserAction.SELF_PASSWORD_CHANGE
        )
        record_master_change(target, target, action)
    return target


def change_own_pin(user: User, current_password: str, new_pin: str) -> User:
    """Change the signed-in user's own PIN; confirmation is the password, not the PIN (§2)."""
    require_role(user)

    with transaction.atomic():
        target = _locked(user)
        if not check_password(current_password or "", target.password):
            raise ValidationError({"current_password": ["The current password is incorrect."]})
        validation.clean_pin(new_pin)
        if check_password(new_pin, target.pin_hash):
            raise ValidationError({"new_pin": ["The new PIN must differ from the current PIN."]})
        fingerprint = pin_fingerprint(new_pin)
        try:
            validation.assert_pin_available(fingerprint, exclude_pk=target.pk)
            target.pin_hash = make_password(new_pin)
            target.pin_fingerprint = fingerprint
            target.version += 1
            target.save(update_fields=["pin_hash", "pin_fingerprint", "version"])
        except IntegrityError as exc:
            raise errors.pin_in_use() from exc
        record_master_change(target, target, UserAction.SELF_PIN_CHANGE)
    return target


def authenticate(
    username: str, secret: str, *, client_ip: str | None = None
) -> tuple[User | None, str]:
    """Check one sign-in attempt and return `(user, reason)` (spec §2, PRD §3.2/§3.3).

    Usernames match case-insensitively. The password is tried first; the PIN is tried only for
    non-admin accounts, because an admin PIN exists solely for the approval modal (ADR 0003).
    A failure of both is one failed attempt. Five consecutive failures lock the account for ten
    minutes; every attempt while locked is refused without touching the counter. A success
    clears the counter and records the sign-in. `reason` is one of `AUTH_*`; the caller decides
    which response shape it maps to, and the generic sign-in message hides the distinction.
    """
    username = (username or "").strip()
    if not username or not secret:
        return None, AUTH_INVALID

    user = User.objects.filter(username__iexact=username).first()
    if user is None:
        return None, AUTH_INVALID

    now = timezone.now()
    if user.locked_until and user.locked_until > now:
        return user, AUTH_LOCKED
    if _clear_expired_lock(user, client_ip=client_ip):
        return user, AUTH_LOCKED

    if not user.is_active:
        record_auth_event(user, UserAction.SIGN_IN_FAILED, client_ip=client_ip)
        return user, AUTH_ARCHIVED

    valid = check_password(secret, user.password)
    if not valid and user.role != Role.ADMIN:
        valid = check_password(secret, user.pin_hash)

    if valid:
        User.objects.filter(pk=user.pk).update(
            failed_attempts=0, locked_until=None, last_sign_in=now
        )
        user.refresh_from_db(fields=["failed_attempts", "locked_until", "last_sign_in"])
        record_auth_event(user, UserAction.SIGN_IN, client_ip=client_ip)
        return user, AUTH_OK

    if _register_credential_failure(user, client_ip=client_ip):
        return user, AUTH_LOCKED
    record_auth_event(user, UserAction.SIGN_IN_FAILED, client_ip=client_ip)
    return user, AUTH_INVALID


def verify_approver(actor: User, username: str, pin: str, *, client_ip: str | None = None) -> User:
    """Re-authenticate a supervisor for one override and return the approver (PRD §4.2-§4.6).

    The modal collects the approver's username and PIN, never a password, so the approval takes
    seconds at the counter; an admin PIN is accepted here and nowhere else (ADR 0003). The
    approver must be an active manager or admin and a different account from the actor —
    `validation.assert_approver_eligible` owns that rule and its messages. A wrong PIN counts
    on the *approver's* counter, the same `failed_attempts` a sign-in increments, and the same
    ten-minute lock follows; the operator who asked for approval is never locked or charged.

    Success clears the counter and audits `approval_granted` with the approver as the actor and
    the operator as the subject, so the operator's trail names who authorised the action. Every
    refusal is audited as `approval_rejected` where the approver resolved; an unknown username
    has no account to attach a row to, exactly like a failed sign-in.

    Nothing here creates, touches or destroys a session — the operator stays signed in and the
    approver never becomes one. The immutable `Approval` row itself (§4.4) is the sales app's
    table (spec README §2), so it is written by the caller inside its own transaction; this
    function is the eligibility and re-authentication half of the contract.
    """
    username = (username or "").strip()
    if not username or not pin:
        raise errors.approver_credentials()

    approver = User.objects.filter(username__iexact=username).first()
    if approver is None:
        raise errors.approver_credentials()

    if approver.locked_until and approver.locked_until > timezone.now():
        raise errors.locked(approver.locked_until)
    if _clear_expired_lock(approver, client_ip=client_ip):
        raise errors.locked(approver.locked_until)

    try:
        validation.assert_approver_eligible(actor, approver)
    except BusinessRule as refusal:
        record_auth_event(actor, UserAction.APPROVAL_REJECTED, actor=approver, client_ip=client_ip)
        raise refusal from None

    if check_password(pin, approver.pin_hash):
        with transaction.atomic():
            User.objects.filter(pk=approver.pk).update(failed_attempts=0, locked_until=None)
            record_auth_event(
                actor, UserAction.APPROVAL_GRANTED, actor=approver, client_ip=client_ip
            )
        approver.refresh_from_db(fields=["failed_attempts", "locked_until"])
        return approver

    with transaction.atomic():
        locked = _register_credential_failure(approver, client_ip=client_ip)
        if not locked:
            record_auth_event(
                actor, UserAction.APPROVAL_REJECTED, actor=approver, client_ip=client_ip
            )
    if locked:
        raise errors.locked(approver.locked_until)
    raise errors.approver_credentials()


# ---------------------------------------------------------------------------------- helpers


def pin_fingerprint(pin: str) -> str:
    """`HMAC-SHA256(SECRET_KEY, pin)` as hex — uniqueness without storing the PIN (§8, U1)."""
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"), pin.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _clear_expired_lock(user: User, *, client_ip: str | None) -> bool:
    """Clear a lock whose window has passed; `True` when a live lock remains.

    The clear is an audited event (PRD §3.3) and is conditional on the row still carrying the
    expired instant: a lock a parallel attempt installed a moment ago must survive, which is
    why this reads back after the update instead of trusting the instance it was handed.
    """
    if user.locked_until is None:
        return False
    now = timezone.now()
    if user.locked_until > now:
        return True
    cleared = User.objects.filter(
        pk=user.pk, locked_until__isnull=False, locked_until__lte=now
    ).update(locked_until=None, failed_attempts=0)
    user.refresh_from_db(fields=["locked_until", "failed_attempts"])
    if cleared:
        record_auth_event(user, UserAction.LOCKOUT_CLEARED, client_ip=client_ip)
    return bool(user.locked_until and user.locked_until > now)


def _register_credential_failure(user: User, *, client_ip: str | None) -> bool:
    """Count one failed credential and lock at the threshold; `True` when the account is locked.

    One counter per account counts password failures and PIN failures alike, at sign-in and in
    the approval modal (PRD §3.3, §4.6). The row is locked for the read-increment-check, so
    parallel failures cannot lose an increment, cannot pass the threshold without locking, and
    cannot start a second lockout window after one has been installed (PRD §9). A racing
    attempt that only discovers the lock here is refused without touching the counter, exactly
    like one that saw `locked_until` before it arrived.

    The lock start is audited here rather than by the caller because it belongs to the account
    that was locked, not to whoever was checking the credential.
    """
    now = timezone.now()
    with transaction.atomic():
        row = _locked(user)
        if row.locked_until and row.locked_until > now:
            user.refresh_from_db(fields=["failed_attempts", "locked_until"])
            return True
        row.failed_attempts += 1
        if row.failed_attempts >= MAX_FAILED_ATTEMPTS:
            row.failed_attempts = 0
            row.locked_until = now + LOCKOUT_DURATION
            row.save(update_fields=["failed_attempts", "locked_until"])
            user.refresh_from_db(fields=["failed_attempts", "locked_until"])
            record_auth_event(row, UserAction.LOCKOUT_STARTED, client_ip=client_ip)
            return True
        row.save(update_fields=["failed_attempts"])
    user.refresh_from_db(fields=["failed_attempts", "locked_until"])
    return False


def _locked(user: User) -> User:
    """Re-read the target under a row lock; the passed instance may already be stale."""
    return User.objects.select_for_update().get(pk=user.pk)


def _lock_target_and_admins(user: User) -> tuple[User, list[User]]:
    """Lock the target and every admin row in one ordered statement (PRD §2.5, §9).

    A role change or archive locks both the target and the admin set, because the last-active-
    admin check must not race a second demotion. One statement ordered by `pk` gives every
    transaction the same lock order, so two concurrent demotions cannot deadlock each other.
    """
    rows = list(
        User.objects.select_for_update().filter(Q(pk=user.pk) | Q(role=Role.ADMIN)).order_by("pk")
    )
    target = next(row for row in rows if row.pk == user.pk)
    admins = [row for row in rows if row.role == Role.ADMIN and row.is_active]
    return target, admins


def _refuse_last_admin(target: User, admins: list[User], *, new_role: str | None = None) -> None:
    """Refuse when the change would leave no active admin (PRD §2.5).

    The set was locked by `_lock_target_and_admins`, so counting it here is safe; `new_role`
    keeps "promote the admin to admin" a no-op rather than a refusal.
    """
    if new_role == Role.ADMIN:
        return
    if len(admins) == 1 and admins[0].pk == target.pk:
        raise errors.last_active_admin()


def _delete_user_sessions(user: User) -> None:
    """Delete the user's server-side sessions in the caller's transaction (spec §2)."""
    doomed = [
        session.pk
        for session in Session.objects.all()
        if session.get_decoded().get("_auth_user_id") == str(user.pk)
    ]
    if doomed:
        Session.objects.filter(pk__in=doomed).delete()
