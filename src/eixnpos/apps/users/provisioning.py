"""Account provisioning outside the staff screens (PRD users.md §6, spec §5).

Two paths create an account without a signed-in actor: `bootstrap-admin` makes the first admin
on a fresh deployment, and `seed_dev` makes the three development accounts. Neither has an
actor whose authority `require_role` could check, so both live here instead of in
`services.create_user`; everything else about the account is the same work — the input rules
come from `users.validation`, the PIN fingerprint from `users.services`, and creation writes the
same `created` audit row the staff screens write (PRD §7).

The rules this module owns are the PRD's, not a command's convenience:

* `bootstrap_admin` refuses when any active admin already exists (PRD §6.1). An archived admin
  does not count — a deployment whose only admin was archived still needs a way back in.
* `seed_dev` is idempotent: an existing account is left untouched unless `--reset-password`
  was passed, in which case only its two credentials return to the documented values
  (PRD §6.2). The seed passwords are deliberately shorter than the §3.6 policy; they exist so a
  developer can sign in, and the command is gated on `DEBUG` (or `--force`) for that reason.

No credential is read from the environment, a compose file or an image layer (PRD §6.1), and
neither command is invoked by a migration (PRD §6.2).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction

from . import validation
from .audit import record_master_change
from .models import Role, User, UserAction
from .services import pin_fingerprint


class ProvisioningRefused(RuntimeError):
    """A provisioning precondition is not met; the command prints this line and stops.

    It is not an API error: nothing that reaches an endpoint can trigger it, so it deliberately
    stays out of the `users.errors` catalogue the SPA branches on.
    """


@dataclass(frozen=True)
class SeedAccount:
    """One row of the PRD §6.2 table: the credentials and role a developer gets."""

    username: str
    password: str
    pin: str
    role: str
    display_name: str


SEED_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount("admin", "admin", "0000", Role.ADMIN, "Administrator"),
    SeedAccount("manager", "manager", "1111", Role.MANAGER, "Manager"),
    SeedAccount("cashier", "cashier", "2222", Role.CASHIER, "Cashier"),
)
"""The three accounts of PRD §6.2, in the order the command reports them."""


@dataclass(frozen=True)
class SeedResult:
    """What `seed_dev` did to one account: `created`, `kept` or `reset`."""

    account: SeedAccount
    action: str


def active_admin_exists() -> bool:
    """Whether this deployment already has an admin who can sign in (PRD §6.1)."""
    return User.objects.filter(role=Role.ADMIN, is_active=True).exists()


def bootstrap_admin(
    *,
    username: str,
    display_name: str,
    password: str,
    pin: str,
    email: str = "",
    phone: str = "",
) -> User:
    """Create the first admin account on a new deployment (PRD §6.1).

    The username, display name and password are the §1.1 policy's; the PIN is required by §1.1
    too. The account is active, `must_change_password` stays off because the operator chose the
    credential themselves (PRD §3.6), and `is_staff`/`is_superuser` follow the role (ADR 0001).
    Refuses when an active admin already exists, and a taken username is reported by the
    validation layer rather than leaking an `IntegrityError`.
    """
    username = validation.clean_username(username)
    display_name = validation.clean_display_name(display_name)
    email = validation.clean_email(email)
    phone = validation.clean_phone(phone)
    validation.clean_password(password, username=username)
    validation.clean_pin(pin)
    fingerprint = pin_fingerprint(pin)

    try:
        with transaction.atomic():
            if active_admin_exists():
                raise ProvisioningRefused(
                    "An active admin already exists — this deployment has been bootstrapped."
                )
            validation.assert_username_available(username)
            validation.assert_pin_available(fingerprint)
            user = _create_account(
                username=username,
                display_name=display_name,
                password=password,
                pin=pin,
                role=Role.ADMIN,
                email=email,
                phone=phone,
                must_change_password=False,
            )
            # There is no signed-in operator yet: the account is the only actor that exists,
            # and an account creation without a history row would contradict PRD §7.
            record_master_change(user, user, UserAction.CREATED)
    except IntegrityError as exc:
        # The pre-checks passed but a concurrent writer took the username or PIN; report the
        # clean refusal the operator can act on instead of a database traceback.
        raise ProvisioningRefused(
            "The account could not be created — the username or PIN was taken concurrently."
        ) from exc
    return user


def seed_dev(*, reset_password: bool = False) -> list[SeedResult]:
    """Create the three development accounts; safe to run repeatedly (PRD §6.2).

    A missing account is created with its documented password, PIN, role and display name. An
    existing one is reported `kept` and left exactly as it is — including its role, display name
    and any password a developer changed by hand. With `reset_password` only the password and
    PIN return to the documented values; nothing else about the account moves.
    """
    results: list[SeedResult] = []
    try:
        with transaction.atomic():
            for spec in SEED_ACCOUNTS:
                existing = User.objects.filter(username__iexact=spec.username).first()
                if existing is None:
                    validation.assert_pin_available(pin_fingerprint(spec.pin))
                    user = _create_account(
                        username=spec.username,
                        display_name=spec.display_name,
                        password=spec.password,
                        pin=spec.pin,
                        role=spec.role,
                        must_change_password=False,
                    )
                    record_master_change(user, user, UserAction.CREATED)
                    results.append(SeedResult(spec, "created"))
                elif reset_password:
                    _reset_dev_credentials(existing, spec)
                    results.append(SeedResult(spec, "reset"))
                else:
                    results.append(SeedResult(spec, "kept"))
    except IntegrityError as exc:
        raise ProvisioningRefused(
            "The seed accounts could not be created — a username or PIN was taken concurrently."
        ) from exc
    return results


def _create_account(
    *,
    username: str,
    display_name: str,
    password: str,
    pin: str,
    role: str,
    email: str = "",
    phone: str = "",
    must_change_password: bool,
) -> User:
    """Insert one account with the hashes and derived flags every creation path needs.

    The caller has already validated the input — or, for the development seed, deliberately
    skipped the password policy. `is_staff`/`is_superuser` are derived from the role here so a
    provisioned admin reaches `/admin` and a provisioned cashier does not (ADR 0001).
    """
    return User.objects.create(
        username=username,
        display_name=display_name,
        email=email,
        phone=phone,
        role=role,
        password=make_password(password),
        pin_hash=make_password(pin),
        pin_fingerprint=pin_fingerprint(pin),
        must_change_password=must_change_password,
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def _reset_dev_credentials(user: User, spec: SeedAccount) -> None:
    """Return one existing seed account's password and PIN to the documented values.

    The PIN is still checked for uniqueness among active accounts, excluding the account being
    reset; the role, display name, status and every audit row are untouched.
    """
    fingerprint = pin_fingerprint(spec.pin)
    validation.assert_pin_available(fingerprint, exclude_pk=user.pk)
    user.password = make_password(spec.password)
    user.pin_hash = make_password(spec.pin)
    user.pin_fingerprint = fingerprint
    user.must_change_password = False
    user.version += 1
    user.save(
        update_fields=[
            "password",
            "pin_hash",
            "pin_fingerprint",
            "must_change_password",
            "version",
        ]
    )
    reason = "seed_dev --reset-password"
    record_master_change(user, user, UserAction.PASSWORD_RESET, reason=reason)
    record_master_change(user, user, UserAction.PIN_RESET, reason=reason)
