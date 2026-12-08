"""The Supplier master record and its append-only audit trail (spec §1, PRD §1-§5, §7).

`Supplier` is the table this app owns (docs/spec/README.md §2). Uniqueness is decided on a
stored, normalised copy of the name: `name_normalised` is a real `unique` column, written by
`save()` through the single `normalise()` helper, so the database — not a service check — is the
guard. Two rows that differ only in surrounding or repeated whitespace, or in case, cannot both
exist, and the service re-checks the same value to turn that constraint into a friendly 409.

There is no `supplier_code` and no other business identifier: the primary key is internal and
the operator-facing identity is the name.

`SupplierAuditEntry` is the app's audit table (PRD §5, §7): the shared `AuditBase` plus the
`source` that says where a quick-create came from. The subject FK is `PROTECT`, so a supplier
with history can never be hard-deleted behind its trail; archiving is the retirement path.

Nothing here imports another app's models. The actor column names `settings.AUTH_USER_MODEL`,
which is a reference, not an import.
"""

import re
from collections.abc import Mapping
from typing import Any

from django.db import models

from eixnpos.core.audit import AuditBase

#: `\s+` covers spaces, tabs, newlines and the Unicode whitespace Python and MySQL agree on.
_WHITESPACE_RE = re.compile(r"\s+")


def normalise(value: str) -> str:
    """Return the single definition of a supplier's uniqueness key.

    Trim the ends, collapse every run of whitespace to one space, and uppercase. This is the
    only place the key is defined: `Supplier.save()` writes it, and the services' duplicate
    checks call this same function, so the friendly 409 and the unique index can never disagree
    about what "the same name" means. The display `name` is trimmed and uppercased by `save()`
    but keeps its internal spacing — only the key collapses it.
    """
    return _WHITESPACE_RE.sub(" ", value.strip()).upper()


class Supplier(models.Model):
    """A business the shop buys stock from: the supplier master record.

    Names are the one thing that must not drift into two readable records, so the normalised
    column is unique and is maintained on every `save()` — create, update, admin and test alike.
    Every other column is contact detail and is never a key.

    The record is archived, never deleted: `is_active` is the lifecycle flag and the subject FK
    of the audit table is `PROTECT`, so a supplier with history cannot disappear out from under
    the receiving records that point at it (PRD §1.4, decision P2).
    """

    name = models.CharField(
        max_length=150,
        help_text="The name as displayed; trimmed and uppercased on save (base.md convention).",
    )
    name_normalised = models.CharField(
        max_length=150,
        unique=True,
        help_text="The uniqueness key: trimmed, whitespace-collapsed, uppercased; never edited.",
    )
    contact_person = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=150,
        null=True,
        blank=True,
        help_text="The person to ring, if there is one.",
    )
    phone = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=50,
        null=True,
        blank=True,
        help_text="A contact number, free text.",
    )
    email = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=254,
        null=True,
        blank=True,
        help_text="Contact email, case preserved; validation.clean_email owns the format rule.",
    )
    address = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=500,
        null=True,
        blank=True,
        help_text="Free-text address, up to 500 characters.",
    )
    notes = models.CharField(  # noqa: DJ001 - "never set" is not the empty string
        max_length=1000,
        null=True,
        blank=True,
        help_text="Free-text notes: delivery days, payment habits, return policy.",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="False once archived; never selectable on a new record, still resolvable.",
    )
    version = models.IntegerField(default=1, help_text="Optimistic-locking token for edits.")
    created_at = models.DateTimeField(auto_now_add=True, help_text="When the row was created, UTC.")
    updated_at = models.DateTimeField(auto_now=True, help_text="When the row last changed, UTC.")

    class Meta:
        verbose_name = "supplier"
        verbose_name_plural = "suppliers"

    def __str__(self) -> str:
        return self.name

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Keep the name and its key in step with every write.

        The service re-checks availability for the friendly 409; this is the write itself.
        `name` follows the app-wide trim-and-uppercase convention, and `name_normalised` is
        derived from it through `normalise()`, so a rename moves the key in the same statement
        as the row. Nothing outside `save()` is allowed to set `name_normalised`.
        """
        self.name = self.name.strip().upper()
        self.name_normalised = normalise(self.name)
        if kwargs.get("update_fields") is not None:
            # A partial save that renames must persist the derived key too, or the old value
            # would keep the name reserved forever.
            kwargs["update_fields"] = {*kwargs["update_fields"], "name", "name_normalised"}
        super().save(*args, **kwargs)


class SupplierAuditEntry(AuditBase):
    """One immutable line of a supplier's history (PRD §5, §7).

    `AuditBase` supplies the actor, timestamp, action, changed field, old/new text and reason —
    one row per changed field. This table adds the `source` a quick-create needs: the same create
    is recorded as a `created` row, but the trail must say whether it came from the receive
    header (`receiving`) or the product form (`product`). A supplier created on the Suppliers
    screen passes nothing and the column stays null. The subject FK is `PROTECT`, so a supplier
    with history cannot be hard-deleted; archiving is the retirement path.
    """

    class Source(models.TextChoices):
        RECEIVING = "receiving", "Receiving quick-create"
        PRODUCT = "product", "Product form quick-create"

    subject = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The supplier this entry is about.",
    )
    source = models.CharField(  # noqa: DJ001 - "not a quick-create" is not the empty string
        max_length=32,
        null=True,
        blank=True,
        choices=Source.choices,
        help_text="Where a quick-create came from; null for a supplier created on its own screen.",
    )

    @classmethod
    def record(  # type: ignore[override]
        cls,
        actor: Any,
        action: str,
        subject: Supplier,
        changes: Mapping[str, tuple[Any, Any]] | None = None,
        reason: str | None = None,
        *,
        source: str | None = None,
    ) -> list[SupplierAuditEntry]:
        """Write the history of one supplier action, tagging a quick-create's source (PRD §5).

        `AuditBase.record` owns the row-per-changed-field rule, the text rendering of values and
        the append-only boundary. This subclass only adds `source`, and checks it here at the
        table boundary so no caller can write a value the trail does not know.
        """
        if source is not None and source not in cls.Source.values:
            raise ValueError(f"unknown supplier audit source {source!r} (PRD §5)")

        if changes:
            entries: list[SupplierAuditEntry] = [
                cls(
                    actor=actor,
                    action=action,
                    subject=subject,
                    field=field,
                    old_value=None if old is None else str(old),
                    new_value=None if new is None else str(new),
                    reason=reason,
                    source=source,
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
                    source=source,
                )
            ]
        for entry in entries:
            entry.save()
        return entries
