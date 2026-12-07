"""The append-only audit base every app builds its own history table on (docs/spec/core.md §5).

One concrete subclass per app (`InventoryAuditEntry`, `SaleAuditEntry`, …) because the subject
is a real foreign key and MySQL will not let one table point at five owners. The columns and
the append-only rule are shared here; the subject FK is declared by the subclass, next to the
model it describes.

Values are stored as text ([`README.md`](README.md) §7, K4): an audit row must still read
correctly after the audited column changes type, and an old price is evidence, not a number
anything recalculates. One row per changed field, so the history reads as a list of facts
rather than a diff blob — `field` is null when the action is row-level (`created`, `archived`).
"""

from collections.abc import Mapping
from typing import Any, Self

from django.conf import settings
from django.contrib import admin
from django.db import models
from django.utils import timezone


class AuditEntryImmutable(RuntimeError):
    """An audit row is append-only; updating or deleting one is a programming error.

    Raised by the instance and queryset write paths. It is not a validation error: nothing a
    user types can make an audit row editable, so a caller that hits this has a bug, not bad
    input.
    """


class AuditQuerySet(models.QuerySet):
    """A queryset that can read and insert but never rewrite history.

    `save()` guards an existing instance; `QuerySet.update()` and `bulk_update()` would edit
    rows without ever calling it, so they raise here too. `delete()` is blocked for the same
    reason — a cascading delete of the audited row must fail loudly against a `PROTECT`
    subject FK, not quietly take its history with it.
    """

    def update(self, **kwargs: Any) -> int:
        raise AuditEntryImmutable("audit rows are append-only: QuerySet.update() is refused")

    def bulk_update(self, objs: Any, fields: Any, batch_size: int | None = None) -> int:
        raise AuditEntryImmutable("audit rows are append-only: bulk_update() is refused")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AuditEntryImmutable("audit rows are append-only: QuerySet.delete() is refused")


class AuditBase(models.Model):
    """One audit row: who did what, to which field, from what value to what value, and why.

    Abstract; a concrete subclass adds the `subject` FK. Nothing in this class knows which app
    it belongs to, which is what keeps `eixnpos.core` free of app imports.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The signed-in account that performed the action.",
    )
    at = models.DateTimeField(default=timezone.now, help_text="When it happened, UTC.")
    action = models.CharField(
        max_length=64,
        help_text="Stable snake_case verb: created, updated, archived, posted, …",
    )
    # `null` is the domain meaning in these four columns, not an empty string: "no value"
    # and "cleared" are different facts from "", so DJ001 is suppressed deliberately
    # (core.md §5 column table).
    field = models.CharField(  # noqa: DJ001
        max_length=100,
        null=True,
        help_text="The changed field; null for row-level actions.",
    )
    old_value = models.TextField(  # noqa: DJ001
        null=True, help_text="The value before the change, as text; null when absent."
    )
    new_value = models.TextField(  # noqa: DJ001
        null=True, help_text="The value after the change, as text; null when cleared."
    )
    reason = models.CharField(  # noqa: DJ001
        max_length=500,
        null=True,
        help_text="Required by the service where the PRD demands a reason.",
    )

    objects = AuditQuerySet.as_manager()

    class Meta:
        abstract = True

    def __str__(self) -> str:
        target = f"{self.field} " if self.field else ""
        return f"{self.action} {target}{self.at:%Y-%m-%d %H:%M}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert a new row; refuse to update an existing one.

        This is the append-only rule at the model boundary, so it holds for the admin, a
        management command and a service alike. A correction to history is a new row.
        """
        if not self._state.adding:
            raise AuditEntryImmutable(
                "audit rows are append-only: save() cannot update an existing row"
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """Refuse: there is no delete path for history, including the Django admin."""
        raise AuditEntryImmutable("audit rows are append-only: delete() is refused")

    @classmethod
    def record(
        cls,
        actor: Any,
        action: str,
        subject: models.Model,
        changes: Mapping[str, tuple[Any, Any]] | None = None,
        reason: str | None = None,
    ) -> list[Self]:
        """Write the audit history of one action, inside the caller's transaction.

        `changes` maps a field name to `(old_value, new_value)`; one row is written per entry,
        all sharing `actor`, `action`, `at` and `reason`. An empty or omitted mapping records
        the action itself — `created`, `archived`, `posted` — as a single row with `field`,
        `old_value` and `new_value` null.

        The concrete subclass is the receiver of this class method, so the call site names the
        audit table it writes to and the subject FK is the one that subclass declared::

            SaleAuditEntry.record(actor, "updated", sale, {"note": (old, new)}, reason="fix")

        There is no `transaction.atomic()` here on purpose: the rows must commit or roll back
        with the change they describe, and that decision belongs to the caller.
        """
        if changes:
            entries = [
                cls(
                    actor=actor,
                    action=action,
                    subject=subject,
                    field=field,
                    old_value=_as_text(old),
                    new_value=_as_text(new),
                    reason=reason,
                )
                for field, (old, new) in changes.items()
            ]
        else:
            entries = [
                cls(
                    actor=actor,
                    action=action,
                    subject=subject,
                    field=None,
                    old_value=None,
                    new_value=None,
                    reason=reason,
                )
            ]
        for entry in entries:
            entry.save()
        return entries


def _as_text(value: Any) -> str | None:
    """Store a value as text, preserving "no value" as null rather than the string "None"."""
    return None if value is None else str(value)


class AuditAdmin(admin.ModelAdmin):
    """The read-only admin every concrete audit model is registered with (core.md §5).

    Register the subclass in the app's `admin.py`::

        admin.site.register(SaleAuditEntry, AuditAdmin)

    Reading the history is allowed; adding is refused (rows are written by services only), and
    change and delete are refused so the append-only rule holds in the admin as it does in the
    model. The fields are also marked read-only, so a subclass that re-enables the detail page
    still cannot edit a value.
    """

    list_display = ("at", "actor", "action", "field", "reason")
    list_filter = ("action",)
    search_fields = ("field",)
    date_hierarchy = "at"
    ordering = ("-at", "-pk")

    def has_add_permission(self, request: Any) -> bool:
        return False

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def get_readonly_fields(self, request: Any, obj: Any = None) -> list[str]:
        return [field.name for field in self.model._meta.fields]
