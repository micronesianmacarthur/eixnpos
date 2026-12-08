"""The App Settings tables (docs/spec/app-settings.md §1, PRD §1-§9).

This app is the single owner of every value the rest of the shop reads: the business identity,
the localisation every date bucket and every amount depends on, the tax categories and their
versioned rates, the shop-wide keyboard map, and its own append-only audit trail
(docs/spec/README.md §2).

The singleton is a real row created by migration, so no screen ever has to handle "settings do
not exist yet" (PRD "Data and audit requirements"). `pk = 1` is a schema fact, not a convention:
the `CHECK (id = 1)` constraint means a second row is refused by MySQL even when a service check
is bypassed (spec §1, decision A1).

Money and percentages are `DECIMAL` (spec/README §3): `DECIMAL(5,2)` percentages and
`DECIMAL(12,2)` money, never a float. Timestamps are UTC (`USE_TZ = True`).

Nothing here imports another app's models. The actor columns name `settings.AUTH_USER_MODEL`,
which is a reference, not an import (spec/README §1).
"""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar

from django.conf import settings
from django.db import models

from eixnpos.core.audit import AuditBase

#: The seed the migration writes, named once so the migration and its tests agree (spec §1).
SEED_BUSINESS_NAME = "MY STORE"
SEED_PHONE = "—"
SEED_TIMEZONE = "Pacific/Pohnpei"
SEED_CURRENCY = "USD"
SEED_TAX_CATEGORIES = ("STANDARD", "EXEMPT")


class CurrencyField(models.CharField):
    """The spec's `char(3)` ISO 4217 code on MySQL (spec §1).

    `CharField` ships `varchar(3)`; a currency code is fixed width, so the column is too, in the
    same way the users app's fingerprint column is a real `char(64)`.
    """

    def db_type(self, connection):
        if connection.vendor != "mysql":
            return super().db_type(connection)
        return f"char({self.max_length})"


class Theme(models.TextChoices):
    """The shop-wide theme default a device without its own choice renders with (PRD §5)."""

    LIGHT = "LIGHT", "Light"
    DARK = "DARK", "Dark"


class ThemeField(models.CharField):
    """The spec's `enum(LIGHT,DARK)` column on MySQL (spec §1).

    The closed set is a schema fact: a value outside the two themes is rejected by the database,
    not only by the form that renders the radio group.
    """

    def db_type(self, connection):
        if connection.vendor != "mysql":
            return super().db_type(connection)
        values = ", ".join(f"'{value}'" for value in Theme.values)
        return f"enum({values})"


class StoreSettings(models.Model):
    """The shop's one settings row: identity, localisation, defaults, interface, security.

    Created by the seed migration with the neutral defaults below, then edited through the tabs
    of App Settings (PRD §1-§5). `localisation_frozen_at` and `first_run_completed_at` are null
    until the facts they record happen: the first posted session and the completed first-run
    card respectively.
    """

    # The singleton pk is a plain column, not an `AutoField`: MySQL refuses a CHECK constraint
    # that refers to an auto-increment column (error 3818), and `CHECK (id = 1)` is the spec's
    # guard (spec §1, decision A1). A caller therefore names pk 1 — the seed migration does.
    id = models.PositiveSmallIntegerField(
        primary_key=True,
        editable=False,
        help_text="Always 1; the singleton CHECK constraint is the rule.",
    )
    business_name = models.CharField(
        max_length=100,
        help_text="The only name printed on a document; the project name never appears.",
    )
    phone = models.CharField(max_length=50, help_text="Free text, up to 50 characters.")
    email = models.EmailField(  # noqa: DJ001 - "never set" is not the empty string
        null=True,
        blank=True,
        help_text="Validated when provided; stored as typed.",
    )
    website = models.URLField(  # noqa: DJ001 - as email: null means never set
        null=True,
        blank=True,
        help_text="Validated URL when provided; stored as typed and rendered as a link.",
    )
    logo = models.FileField(
        upload_to="logos/",
        null=True,
        blank=True,
        help_text="PNG, JPEG or WebP up to 5 MB; served by the app so it renders offline.",
    )
    timezone = models.CharField(
        max_length=64,
        default=SEED_TIMEZONE,
        help_text="IANA canonical zone; every date bucket is computed in it.",
    )
    currency = CurrencyField(
        max_length=3,
        default=SEED_CURRENCY,
        help_text="ISO 4217 code; one currency per install, never converted.",
    )
    default_margin = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("30"),
        help_text="Percentage prefill for a proposed retail price (0-100).",
    )
    default_credit_limit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("100"),
        help_text="Money prefill for a new customer's credit profile (> 0).",
    )
    idle_timeout_minutes = models.SmallIntegerField(
        default=15,
        help_text="Sign-in idle window in minutes (1-120); the 12-hour cap is not configurable.",
    )
    theme_default = ThemeField(
        max_length=5,
        choices=Theme.choices,
        default=Theme.LIGHT,
        help_text="Applied to new accounts and devices that have not chosen.",
    )
    localisation_frozen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Set once, by the close transaction that posts the first session.",
    )
    first_run_completed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Drives the Business info card and its banner until it is set.",
    )
    version = models.IntegerField(default=1, help_text="Optimistic locking for the tabs.")

    class Meta:
        verbose_name_plural = "store settings"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # The singleton is the schema's job, not the service's (spec §1, decision A1).
            models.CheckConstraint(
                condition=models.Q(id=1),
                name="app_settings_storesettings_singleton_ck",
            ),
        ]

    def __str__(self) -> str:
        return self.business_name


class TaxCategory(models.Model):
    """A named rate band a product references and a sale line snapshots (PRD §3).

    Names are stored uppercased so `STANDARD` and `standard` cannot become two categories that
    read the same on screen; the table's case-insensitive collation already refuses the
    duplicate, this keeps the stored form canonical too. A category is archived, never deleted —
    products and posted sales must keep resolving it (PRD §3).
    """

    name = models.CharField(max_length=50, unique=True)
    is_archived = models.BooleanField(default=False)

    class Meta:
        verbose_name_plural = "tax categories"

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        """Store the name uppercased, whichever path (service, admin, test) writes the row."""
        self.name = self.name.strip().upper()
        super().save(*args, **kwargs)


class TaxRate(models.Model):
    """One version of a category's rate: an amount and the date it took effect (PRD §3).

    A rate change inserts a row; there is no in-place edit and no back-dating, so a posted sale's
    `tax_rate_applied` snapshot still matches the row that produced it. The rate in force for a
    date is the newest row whose `effective_from` is on or before it.

    `created_by` is null only for the rows the seed migration writes: a fresh install has no
    account yet, and the seeded 0% rates are the shop's real rate, not somebody's edit.
    """

    category = models.ForeignKey(
        TaxCategory,
        on_delete=models.PROTECT,
        related_name="rates",
        help_text="The band this rate belongs to.",
    )
    rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        help_text="Percent, 0-100, 2dp.",
    )
    effective_from = models.DateField(help_text="The day this version takes effect.")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="Who set the rate; null for the rows the seed migration wrote.",
    )
    reason = models.CharField(max_length=500, help_text="Required: why the rate exists.")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # One version per effective date, so "the rate on 3 Dec" has exactly one answer.
            models.UniqueConstraint(
                fields=["category", "effective_from"],
                name="app_settings_taxrate_category_effective_uq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.category.name} {self.rate}% from {self.effective_from}"


class ShortcutAction(models.TextChoices):
    """The closed set of bindable actions: the shortcut table of `docs/prd/sales.md` §11.

    No action outside this enum may be stored as a binding (PRD §5), and no member is invented
    here — each one is a row of that table. The default combo per action lives in code with the
    interface service; a missing `ShortcutBinding` row means "use the default", which is what
    makes reset-to-default a delete (spec §8, decision A5).
    """

    FOCUS_PRODUCT_SEARCH = "focus_product_search", "Focus product search"
    FOCUS_CUSTOMER_SEARCH = "focus_customer_search", "Focus customer search (modal)"
    FOCUS_CART = "focus_cart", "Focus cart (first line)"
    OPEN_TENDER_PANEL = "open_tender_panel", "Open tender panel"
    CONFIRM = "confirm", "Confirm / add focused result / confirm qty edit"
    CANCEL = "cancel", "Cancel current edit, close modal, or leave void/return mode"
    ADD_LINE = "add_line", "Add line"
    MOVE_BETWEEN_LINES = "move_between_lines", "Move between cart lines"
    REMOVE_LINE = "remove_line", "Remove focused line (with confirm)"
    COMPLETE_SALE = "complete_sale", "Complete sale (or post the reversal, in void/return mode)"
    SHORTCUT_HELP = "shortcut_help", "Shortcut help overlay"


class ShortcutBinding(models.Model):
    """A shop-wide shortcut that differs from the code's default (PRD §5, spec §8 A5).

    Stored sparsely: a row exists only where an operator rebound an action, so the table stays
    small and a new action ships with a working default instead of a migration. `combo` is unique
    because an action has at most one shortcut and two actions may not share one; the 422 that
    names the conflict is the interface service's job, this is the backstop.
    """

    action = models.CharField(
        max_length=40,
        unique=True,
        choices=ShortcutAction.choices,
        help_text="One of the documented till actions (sales.md §11).",
    )
    combo = models.CharField(max_length=50, unique=True, help_text="Normalised key combination.")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The account that last changed the binding.",
    )

    def __str__(self) -> str:
        return f"{self.get_action_display()} → {self.combo}"


class AppSettingsAuditEntry(AuditBase):
    """One immutable line of the settings history, tagged with the tab it belongs to (PRD §9).

    `AuditBase` supplies actor, at, action, field, old and new value and reason — one row per
    changed field. This table adds the subject (always the singleton row) and the `tab`, which is
    what the history view filters by. Append-only at every layer, including the admin, where it is
    registered read-only (spec/README §7).
    """

    class Tab(models.TextChoices):
        BUSINESS = "BUSINESS", "Business info"
        LOCALISATION = "LOCALISATION", "Localisation"
        TAX = "TAX", "Tax"
        DEFAULTS = "DEFAULTS", "Defaults"
        INTERFACE = "INTERFACE", "Interface"
        SECURITY = "SECURITY", "Security"
        BACKUPS = "BACKUPS", "Backups"
        DENOMINATIONS = "DENOMINATIONS", "Denominations"

    subject = models.ForeignKey(
        StoreSettings,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The settings row this entry describes.",
    )
    tab = models.CharField(
        max_length=20,
        choices=Tab.choices,
        help_text="The App Settings tab the change was made on.",
    )

    @classmethod
    def record(  # type: ignore[override]
        cls,
        actor,
        action: str,
        subject: models.Model,
        changes: Mapping[str, tuple[Any, Any]] | None = None,
        reason: str | None = None,
        *,
        tab: str = "",
    ) -> list[AppSettingsAuditEntry]:
        """Write the history of one settings change, tagged with its tab (PRD §9).

        `AuditBase.record` already owns the row-per-changed-field rule, the text rendering of
        values and the append-only boundary. This subclass only adds the non-null `tab`: a row
        without one could not be found by the history view's filter, so the check happens at
        the table boundary rather than being trusted to every caller.
        """
        if tab not in cls.Tab.values:
            raise ValueError(f"unknown App Settings tab {tab!r} (spec §1)")
        if changes:
            entries: list[AppSettingsAuditEntry] = [
                cls(
                    actor=actor,
                    action=action,
                    subject=subject,
                    tab=tab,
                    field=field,
                    old_value=None if old is None else str(old),
                    new_value=None if new is None else str(new),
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
                    tab=tab,
                    field=None,
                    old_value=None,
                    new_value=None,
                    reason=reason,
                )
            ]
        for entry in entries:
            entry.save()
        return entries
