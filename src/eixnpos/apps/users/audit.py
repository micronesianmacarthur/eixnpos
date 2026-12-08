"""The users app's audit surface (PRD §7).

Services call these helpers; they never build `UserAuditEntry` rows by hand. The table itself
lives next to `User` in `models.py` because Django discovers models there; this module is the
import a service is allowed to know about, and the one place the PRD's trail policy is named.

The split matters for the coupling rule: `import users.audit` pulls in the users models and the
shared kernel, never another app's models, so `sales` may ask users to record an approval event
without reaching into the users tables itself.
"""

from django.db.models import QuerySet
from rest_framework.exceptions import PermissionDenied

from eixnpos.core.auth import require_role

from .models import Role, User, UserAction, UserAuditEntry


def record_master_change(
    actor: User,
    subject: User,
    action: str,
    changes: dict[str, tuple[object, object]] | None = None,
    reason: str | None = None,
) -> list[UserAuditEntry]:
    """Record an account change: create, edit, role change, archive, restore or a credential reset.

    `changes` maps a field to `(old, new)`; one row is written per entry. A reset passes no
    `changes` — the row names who did it and why, never the credential that was set (PRD §7).
    """
    return UserAuditEntry.record(
        actor,
        action,
        subject,
        changes=changes,
        reason=reason,
        category=UserAuditEntry.Category.MASTER,
    )


def record_auth_event(
    subject: User,
    action: str,
    *,
    actor: User | None = None,
    client_ip: str | None = None,
) -> list[UserAuditEntry]:
    """Record a sign-in, lockout or approval event against an account.

    `actor` defaults to the account the event belongs to: a sign-in attempt, a lockout and a
    self-service change are acts of the account itself. An approval names the approver as the
    actor, which is why the parameter exists. Auth events carry no reason (PRD §7).
    """
    return UserAuditEntry.record(
        subject if actor is None else actor,
        action,
        subject,
        category=UserAuditEntry.Category.AUTH,
        client_ip=client_ip,
    )


def audit_entries_for(actor: User, subject: User, *, category: str | None = None) -> QuerySet:
    """The read side of the trail, newest first, gated by the reader's role (PRD §7, §5.4).

    An admin reads every account's history; a manager reads cashier and manager history only —
    admin accounts are visible in the staff list but their trail is not; a cashier reads none.
    Archived targets stay resolvable: `subject` is an ordinary FK and the user row is never
    deleted. Archived readers are refused by `require_role`, like every other action.
    """
    require_role(actor, Role.ADMIN.value, Role.MANAGER.value)
    if actor.role == Role.MANAGER and subject.role == Role.ADMIN:
        raise PermissionDenied

    entries = UserAuditEntry.objects.filter(subject=subject)
    if category is not None:
        entries = entries.filter(category=category)
    return entries.order_by("-at", "-pk")


#: The master-change actions that prove a password was last set; a reset by someone else and a
#: self-change are different rows but the same fact for the detail screen (PRD §5.2, §7).
PASSWORD_CREDENTIAL_ACTIONS = (
    UserAction.PASSWORD_RESET,
    UserAction.FORCED_PASSWORD_CHANGE_COMPLETED,
    UserAction.SELF_PASSWORD_CHANGE,
)

PIN_CREDENTIAL_ACTIONS = (UserAction.PIN_RESET, UserAction.SELF_PIN_CHANGE)


def credential_summary(subject: User) -> dict[str, UserAuditEntry | None]:
    """When each credential was last set and who set it, from the trail (PRD §5.2).

    The detail screen shows credential *state*, never a value: the trail has never recorded a
    password or PIN (PRD §7), so the newest reset or self-change row is the whole fact. The
    caller reads `entry.at` and `entry.actor`; an account created by `bootstrap-admin` or
    `seed_dev` has no credential row until its first change, and the screen renders "set" from
    the account record instead.
    """
    return {
        "password": _last_credential_change(subject, PASSWORD_CREDENTIAL_ACTIONS),
        "pin": _last_credential_change(subject, PIN_CREDENTIAL_ACTIONS),
    }


def last_master_change_at(subject: User):
    """When the account itself last changed, from the trail — PRD §5.2's "updated".

    The `User` table has no `updated_at` column (spec §1), and the trail is the authoritative
    record of every change anyway: one row per changed field, written in the same transaction.
    Created accounts always have at least their `created` row, so a missing value only means
    the row predates the trail, and the caller falls back to `date_joined`.
    """
    return (
        UserAuditEntry.objects.filter(subject=subject, category=UserAuditEntry.Category.MASTER)
        .order_by("-at", "-pk")
        .values_list("at", flat=True)
        .first()
    )


def _last_credential_change(subject: User, actions: tuple[str, ...]) -> UserAuditEntry | None:
    """The newest master-change row that set one credential; values were never recorded."""
    return (
        UserAuditEntry.objects.filter(
            subject=subject,
            category=UserAuditEntry.Category.MASTER,
            action__in=actions,
        )
        .select_related("actor")
        .order_by("-at", "-pk")
        .first()
    )
