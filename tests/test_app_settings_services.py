"""The App Settings services (docs/spec/app-settings.md §2, §7).

Each test names the row of §7 it proves or the rule of PRD §9 it enforces. The tax-versioning
test is the one that matters most: a new rate must leave the already-snapshotted version exactly
as it was, because that row is what a posted sale's tax line points at. The logo tests prove the
refusal is by content, not by filename, and that a replacement does not leave the old file
behind. The audit tests count rows, not endpoints: one row per changed field with old and new.
"""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from itertools import count
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings import errors, services
from eixnpos.apps.app_settings.models import (
    AppSettingsAuditEntry,
    ShortcutAction,
    ShortcutBinding,
    StoreSettings,
    TaxCategory,
    TaxRate,
    Theme,
)
from eixnpos.apps.users.models import Role, User
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF" + (36).to_bytes(4, "little") + b"WEBP" + b"\x00" * 32

BUSINESS = AppSettingsAuditEntry.Tab.BUSINESS
LOCALISATION = AppSettingsAuditEntry.Tab.LOCALISATION
TAX = AppSettingsAuditEntry.Tab.TAX
DEFAULTS = AppSettingsAuditEntry.Tab.DEFAULTS
INTERFACE = AppSettingsAuditEntry.Tab.INTERFACE
SECURITY = AppSettingsAuditEntry.Tab.SECURITY

ACTOR_SEQUENCE = count(1)


def make_actor(username: str | None = None, role: str = Role.ADMIN) -> User:
    """An account written straight to the ORM; the services are what is under test."""
    username = username or f"actor{next(ACTOR_SEQUENCE)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def audit_rows(tab: str | None = None, action: str | None = None):
    rows = AppSettingsAuditEntry.objects.all()
    if tab is not None:
        rows = rows.filter(tab=tab)
    if action is not None:
        rows = rows.filter(action=action)
    return rows


def changes_by_field(rows) -> dict[str, AppSettingsAuditEntry]:
    return {row.field: row for row in rows}


def upload(content: bytes, name: str = "logo.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="image/png")


# ---------------------------------------------------------------------------------------- get


def test_get_returns_the_singleton_row():
    """The migration guarantees the row, so `get()` has no "missing" branch (spec §2)."""
    store = services.get()

    assert store.pk == services.SINGLETON_PK
    assert store.business_name == "MY STORE"


def test_get_is_cached_within_one_request_and_a_write_clears_it():
    """§2: request-scoped cache; a write bumps `version` and the next read sees it.

    The receivers are called directly rather than by sending `request_started`: Django's own
    receiver closes database connections, which would break the test's transaction. These are the
    same two hooks the real signals run.
    """
    services._begin_request()
    try:
        first = services.get()
        second = services.get()
        assert first is second, "the singleton should be read once per request"

        services.update(BUSINESS, make_actor("writer"), {"business_name": "ACME"})

        third = services.get()
        assert third.business_name == "ACME"
        assert third.version == first.version + 1
    finally:
        services._end_request()


def test_get_outside_a_request_never_serves_a_stale_process_wide_row():
    """A management command or a test gets the database's answer, not a worker's memory."""
    assert services.get().business_name == "MY STORE"

    # QuerySet.update() bypasses save(), so only "no process-wide cache" can make this pass.
    StoreSettings.objects.filter(pk=1).update(business_name="UPDATED ELSEWHERE")

    assert services.get().business_name == "UPDATED ELSEWHERE"


# ------------------------------------------------------------------------------------ update


def test_business_update_audits_one_row_per_changed_field_with_old_and_new():
    """§7 Audit: every changed field has an entry with old and new (PRD §9)."""
    actor = make_actor("owner")

    store = services.update(
        BUSINESS,
        actor,
        {"business_name": "  Acme Store  ", "phone": "555-0100", "email": "", "website": None},
    )

    store.refresh_from_db()
    assert store.business_name == "Acme Store"
    assert store.phone == "555-0100"
    assert store.email is None and store.website is None

    rows = changes_by_field(audit_rows(BUSINESS, "updated"))
    assert set(rows) == {"business_name", "phone"}, "only the fields that changed are audited"
    assert (rows["business_name"].old_value, rows["business_name"].new_value) == (
        "MY STORE",
        "Acme Store",
    )
    assert (rows["phone"].old_value, rows["phone"].new_value) == ("—", "555-0100")
    assert all(row.actor_id == actor.pk for row in rows.values())
    assert all(row.reason is None for row in rows.values())


def test_a_no_op_save_neither_bumps_the_version_nor_writes_audit():
    actor = make_actor()
    before = services.get().version

    services.update(BUSINESS, actor, {"business_name": "MY STORE"})

    assert services.get().version == before
    assert audit_rows().count() == 0


def test_update_refuses_an_unknown_field():
    with pytest.raises(ValidationError) as raised:
        services.update(BUSINESS, make_actor(), {"timezone": "UTC"})
    assert "timezone" in raised.value.detail


def test_update_refuses_a_tab_without_a_patch_route():
    with pytest.raises(ValueError):
        services.update(TAX, make_actor(), {"name": "X"})


def test_update_refuses_a_stale_version():
    """Spec §1: `version` is optimistic locking for the tabs."""
    store = services.get()

    with pytest.raises(BusinessRule) as raised:
        services.update(
            BUSINESS, make_actor(), {"business_name": "ACME", "version": store.version + 1}
        )

    assert raised.value.code == errors.VERSION_CONFLICT
    assert raised.value.status_code == status.HTTP_409_CONFLICT


def test_email_and_website_are_validated_and_blank_clears_them():
    actor = make_actor()
    services.update(
        BUSINESS,
        actor,
        {"email": "Owner@Example.com", "website": "https://example.com/shop"},
    )
    store = services.get()
    assert store.email == "Owner@Example.com"
    assert store.website == "https://example.com/shop"

    for field, bad in (("email", "not-an-email"), ("website", "not a url")):
        with pytest.raises(ValidationError):
            services.update(BUSINESS, actor, {field: bad})

    services.update(BUSINESS, actor, {"email": "", "website": ""})
    store.refresh_from_db()
    assert store.email is None and store.website is None


# ------------------------------------------------------------------------------- reason rules


def test_default_margin_requires_a_reason_and_records_it():
    """PRD §9: default margin and default credit limit require a reason."""
    actor = make_actor()

    with pytest.raises(ValidationError) as raised:
        services.update(DEFAULTS, actor, {"default_margin": "35"})
    assert "reason" in raised.value.detail

    store = services.update(
        DEFAULTS, actor, {"default_margin": "35"}, reason="Owner raised the shelf margin."
    )
    assert store.default_margin == Decimal("35.00")

    (row,) = audit_rows(DEFAULTS, "updated")
    assert row.field == "default_margin"
    assert (row.old_value, row.new_value) == ("30.00", "35.00")
    assert row.reason == "Owner raised the shelf margin."


@pytest.mark.parametrize("amount", ["0", "-5"])
def test_the_credit_limit_must_be_greater_than_zero(amount):
    """PRD §4: a credit limit is money, 2dp, > 0."""
    with pytest.raises(ValidationError):
        services.update(
            DEFAULTS,
            make_actor(),
            {"default_credit_limit": amount},
            reason="change",
        )


@pytest.mark.parametrize("amount", ["-0.01", "100.01"])
def test_the_default_margin_is_a_percentage_between_zero_and_one_hundred(amount):
    with pytest.raises(ValidationError):
        services.update(DEFAULTS, make_actor(), {"default_margin": amount}, reason="change")


def test_defaults_are_stored_as_two_decimal_places_never_a_float():
    store = services.update(
        DEFAULTS,
        make_actor(),
        {"default_margin": "33.333", "default_credit_limit": "500"},
        reason="Owner set the defaults.",
    )
    store.refresh_from_db()
    assert store.default_margin == Decimal("33.33")
    assert store.default_credit_limit == Decimal("500.00")


# ----------------------------------------------------------------------------------- idle time


@pytest.mark.parametrize("minutes", [0, -5, 121])
def test_the_idle_timeout_refuses_zero_negative_and_above_the_ceiling(minutes):
    """§7 Idle: 0, -5 and 121 are rejected; the 12-hour cap stays fixed (ADR 0012)."""
    with pytest.raises(ValidationError) as raised:
        services.update(
            SECURITY,
            make_actor(),
            {"idle_timeout_minutes": minutes},
            reason="change",
        )
    assert "idle_timeout_minutes" in raised.value.detail


def test_the_idle_timeout_is_one_to_one_hundred_and_twenty_and_needs_a_reason():
    actor = make_actor()

    with pytest.raises(ValidationError) as raised:
        services.update(SECURITY, actor, {"idle_timeout_minutes": 120})
    assert "reason" in raised.value.detail

    store = services.update(
        SECURITY, actor, {"idle_timeout_minutes": 120}, reason="Longer shift on the dock."
    )
    assert store.idle_timeout_minutes == 120
    (row,) = audit_rows(SECURITY, "updated")
    assert (row.old_value, row.new_value) == ("15", "120")


# --------------------------------------------------------------------------------- localisation


def test_the_timezone_must_come_from_the_generated_list():
    """PRD §2.1: the same server-side list rejects an unknown or legacy name."""
    with pytest.raises(ValidationError) as raised:
        services.update(
            LOCALISATION,
            make_actor(),
            {"timezone": "Pacific/Ponape"},
            reason="change",
        )
    assert "timezone" in raised.value.detail

    store = services.update(
        LOCALISATION,
        make_actor(),
        {"timezone": "America/New_York"},
        reason="The shop moved.",
    )
    assert store.timezone == "America/New_York"


def test_timezone_and_currency_changes_require_a_reason_while_unfrozen():
    """ "Exactly where PRD §9 lists them": localisation needs one only on a real change."""
    actor = make_actor()

    with pytest.raises(ValidationError) as raised:
        services.update(LOCALISATION, actor, {"currency": "EUR"})
    assert "reason" in raised.value.detail

    store = services.update(
        LOCALISATION, actor, {"currency": "eur"}, reason="The shop now trades in euros."
    )
    assert store.currency == "EUR"
    (row,) = audit_rows(LOCALISATION, "updated")
    assert (row.old_value, row.new_value) == ("USD", "EUR")


def test_a_frozen_localisation_tab_refuses_the_patch_even_with_a_reason():
    """Spec §3: once a session is posted the tab is read-only for everyone."""
    StoreSettings.objects.filter(pk=1).update(localisation_frozen_at=timezone.now())

    with pytest.raises(BusinessRule) as raised:
        services.update(LOCALISATION, make_actor(), {"timezone": "UTC"}, reason="Please")

    assert raised.value.code == errors.LOCALISATION_FROZEN
    assert raised.value.status_code == status.HTTP_409_CONFLICT
    assert services.get().timezone == "Pacific/Pohnpei"


def test_the_frozen_message_carries_the_session_reference():
    actor = make_actor()
    store = StoreSettings.objects.get(pk=1)
    StoreSettings.objects.filter(pk=1).update(localisation_frozen_at=timezone.now())
    # The §3 receiver writes the session reference as the freeze row's new value.
    AppSettingsAuditEntry.record(
        actor,
        "frozen",
        store,
        {"localisation_frozen_at": (None, "S-000001 closed 2026-12-06")},
        tab=LOCALISATION,
    )

    with pytest.raises(BusinessRule) as raised:
        services.update(LOCALISATION, actor, {"timezone": "UTC"}, reason="Please")

    assert "S-000001 closed 2026-12-06" in raised.value.message


# ----------------------------------------------------------------------------------- interface


def test_the_theme_default_needs_no_reason_and_accepts_only_the_two_themes():
    actor = make_actor()

    store = services.update(INTERFACE, actor, {"theme_default": "dark"})
    assert store.theme_default == Theme.DARK
    (row,) = audit_rows(INTERFACE, "updated")
    assert (row.old_value, row.new_value) == ("LIGHT", "DARK")

    with pytest.raises(ValidationError):
        services.update(INTERFACE, actor, {"theme_default": "SEPIA"})


# ----------------------------------------------------------------------------------- shortcuts


def test_a_duplicate_shortcut_is_refused_naming_both_actions():
    """§7 Shortcuts: duplicate combo → 422 naming both actions."""
    actor = make_actor()
    ShortcutBinding.objects.create(
        action=ShortcutAction.FOCUS_PRODUCT_SEARCH, combo="F1", updated_by=actor
    )

    with pytest.raises(BusinessRule) as raised:
        services.update(
            INTERFACE,
            actor,
            {"shortcuts": {ShortcutAction.FOCUS_CUSTOMER_SEARCH: "F1"}},
        )

    assert raised.value.code == errors.SHORTCUT_DUPLICATE
    assert raised.value.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    message = raised.value.message
    assert "Focus product search" in message
    assert "Focus customer search" in message
    assert ShortcutBinding.objects.count() == 1


@pytest.mark.parametrize("combo", ["Ctrl+W", "F5", "Ctrl+Shift+I"])
def test_a_browser_reserved_shortcut_is_refused(combo):
    """§7 Shortcuts: browser-reserved combo → 422 (PRD §5)."""
    with pytest.raises(BusinessRule) as raised:
        services.update(INTERFACE, make_actor(), {"shortcuts": {ShortcutAction.CONFIRM: combo}})

    assert raised.value.code == errors.SHORTCUT_RESERVED
    assert raised.value.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    assert ShortcutBinding.objects.count() == 0


def test_a_binding_is_normalised_stored_and_audited():
    actor = make_actor()

    services.update(
        INTERFACE,
        actor,
        {"shortcuts": {ShortcutAction.FOCUS_CART: "ctrl + shift + k"}},
    )

    binding = ShortcutBinding.objects.get()
    assert binding.action == ShortcutAction.FOCUS_CART
    assert binding.combo == "Ctrl+Shift+K"
    assert binding.updated_by_id == actor.pk
    (row,) = audit_rows(INTERFACE, "updated")
    assert row.field == f"shortcut.{ShortcutAction.FOCUS_CART}"
    assert (row.old_value, row.new_value) == (None, "Ctrl+Shift+K")


def test_an_empty_combo_unbinds_the_action_and_is_audited():
    actor = make_actor()
    ShortcutBinding.objects.create(action=ShortcutAction.ADD_LINE, combo="Alt+N", updated_by=actor)

    services.update(INTERFACE, actor, {"shortcuts": {ShortcutAction.ADD_LINE: ""}})

    assert not ShortcutBinding.objects.exists()
    (row,) = audit_rows(INTERFACE, "updated")
    assert (row.old_value, row.new_value) == ("Alt+N", None)


def test_an_unknown_shortcut_action_is_refused():
    with pytest.raises(ValidationError):
        services.update(INTERFACE, make_actor(), {"shortcuts": {"format_hard_drive": "F9"}})


def test_reset_restores_one_action_or_all_of_them():
    """PRD §5: reset-to-default is a delete because storage is sparse (spec §8 A5)."""
    actor = make_actor()
    for action, combo in (
        (ShortcutAction.CONFIRM, "Ctrl+Enter"),
        (ShortcutAction.ADD_LINE, "Alt+N"),
    ):
        ShortcutBinding.objects.create(action=action, combo=combo, updated_by=actor)

    services.reset_shortcuts(actor, ShortcutAction.CONFIRM)
    assert list(ShortcutBinding.objects.values_list("action", flat=True)) == [
        ShortcutAction.ADD_LINE
    ]

    services.reset_shortcuts(actor)
    assert not ShortcutBinding.objects.exists()
    assert audit_rows(INTERFACE, "shortcuts_reset").count() == 2


# ---------------------------------------------------------------------------------- tax lookup


def test_tax_rate_for_picks_the_newest_version_on_or_before_the_date():
    standard = TaxCategory.objects.get(name="STANDARD")
    TaxRate.objects.create(
        category=standard,
        rate=Decimal("5"),
        effective_from=date(2026, 1, 1),
        reason="First change.",
    )
    TaxRate.objects.create(
        category=standard,
        rate=Decimal("12"),
        effective_from=date(2026, 6, 1),
        reason="Second change.",
    )

    assert services.tax_rate_for(standard, date(2025, 12, 31)).rate == Decimal("0.00")
    assert services.tax_rate_for(standard, date(2026, 5, 31)).rate == Decimal("5.00")
    assert services.tax_rate_for(standard, date(2026, 6, 1)).rate == Decimal("12.00")
    # The lookup accepts the row, its pk or its name.
    assert services.tax_rate_for("STANDARD", date(2026, 6, 1)).rate == Decimal("12.00")
    assert services.tax_rate_for(standard.pk, date(2026, 6, 1)).rate == Decimal("12.00")


def test_tax_rate_for_raises_the_documented_error_instead_of_returning_none():
    """Spec §2: a category with no rate on that date raises, never returns None."""
    category = TaxCategory.objects.create(name="ZERO-RATED")

    with pytest.raises(BusinessRule) as raised:
        services.tax_rate_for(category, date(2026, 1, 1))

    assert raised.value.code == errors.TAX_RATE_MISSING
    assert raised.value.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


def test_adding_a_rate_leaves_the_already_snapshotted_version_untouched():
    """§7 Tax versioning: adding 12% leaves an existing sale's tax line unchanged.

    Sales owns the sale-line snapshot; this proves the half App Settings owns: the version the
    snapshot points at keeps its value, and the new row is a new date rather than an edit.
    """
    standard = TaxCategory.objects.get(name="STANDARD")
    snapshot = services.tax_rate_for(standard, date(2025, 12, 1))
    snapshotted = str(snapshot.rate)

    added = services.add_tax_rate(standard, make_actor(), "12", "A sales tax now applies.")

    assert added.rate == Decimal("12.00")

    snapshot.refresh_from_db()
    assert str(snapshot.rate) == snapshotted == "0.00"
    assert services.tax_rate_for(standard, date(2025, 12, 1)).pk == snapshot.pk
    assert TaxRate.objects.filter(category=standard).count() == 2


# -------------------------------------------------------------------------------- tax writes


def test_category_names_are_uppercased_unique_and_audited():
    actor = make_actor()

    category = services.create_tax_category(actor, "  wholesale  ", "A new rate band.")

    assert category.name == "WHOLESALE"
    (row,) = audit_rows(TAX, "created")
    assert row.field == "name" and row.new_value == "WHOLESALE"
    assert row.reason == "A new rate band."

    with pytest.raises(ValidationError):
        services.create_tax_category(actor, "standard", "Duplicate.")


def test_a_category_change_without_a_reason_is_refused():
    with pytest.raises(ValidationError) as raised:
        services.create_tax_category(make_actor(), "WHOLESALE", None)
    assert "reason" in raised.value.detail
    assert not TaxCategory.objects.filter(name="WHOLESALE").exists()


def test_a_new_rate_takes_effect_today_and_cannot_be_backdated():
    """PRD §3: `effective_from = today`; there is no parameter for any other day."""
    before = timezone.localdate(timezone=services.shop_tz())

    row = services.add_tax_rate("STANDARD", make_actor(), "12", "Tax introduced.")

    assert row.effective_from == before
    assert row.created_by is not None
    assert row.reason == "Tax introduced."
    rows = changes_by_field(audit_rows(TAX, "rate_added"))
    assert (rows["rate"].old_value, rows["rate"].new_value) == ("0.00", "12.00")
    assert rows["effective_from"].new_value == before.isoformat()


def test_a_second_rate_on_the_same_day_is_a_conflict_not_an_edit():
    actor = make_actor()
    services.add_tax_rate("STANDARD", actor, "12", "First.")

    with pytest.raises(BusinessRule) as raised:
        services.add_tax_rate("STANDARD", actor, "15", "Second.")

    assert raised.value.code == errors.TAX_RATE_EFFECTIVE_TODAY
    assert raised.value.status_code == status.HTTP_409_CONFLICT
    assert TaxRate.objects.filter(category__name="STANDARD").count() == 2


@pytest.mark.parametrize("rate", ["-1", "100.01"])
def test_a_rate_is_a_percentage_between_zero_and_one_hundred(rate):
    with pytest.raises(ValidationError):
        services.add_tax_rate("STANDARD", make_actor(), rate, "range")


def test_archiving_a_category_needs_a_reason_and_keeps_old_rates_resolving():
    """§7 Tax archive: an archived category still resolves on old sales."""
    actor = make_actor()
    standard = TaxCategory.objects.get(name="STANDARD")

    with pytest.raises(ValidationError):
        services.archive_tax_category(standard, actor, None)

    services.archive_tax_category(standard, actor, "Replaced by the new tax.")
    standard.refresh_from_db()
    assert standard.is_archived is True
    assert services.tax_rate_for(standard, date(2025, 12, 1)).rate == Decimal("0.00")

    with pytest.raises(BusinessRule) as raised:
        services.add_tax_rate(standard, actor, "12", "Too late.")
    assert raised.value.code == errors.TAX_CATEGORY_ARCHIVED


def test_the_archive_warning_counts_no_products_until_inventory_owns_them():
    """Spec §7: the active-product count is Inventory's query, not a fake one here."""
    assert services.active_product_count(TaxCategory.objects.get(name="STANDARD")) == 0


# ------------------------------------------------------------------------------- options data


def test_timezone_choices_are_the_committed_list_without_legacy_links():
    """§7 Zone list: Pohnpei present, Ponape absent (the §4 fixture's contract)."""
    choices = services.timezone_choices()
    ids = {zone["id"] for zone in choices}

    assert "Pacific/Pohnpei" in ids
    assert "Pacific/Ponape" not in ids
    assert all("id" in zone and "label" in zone for zone in choices)

    # A caller cannot mutate the cached fixture through the returned list.
    choices.clear()
    assert services.timezone_choices()


def test_currency_choices_are_the_committed_iso_list():
    codes = {currency["code"] for currency in services.currency_choices()}
    assert {"USD", "EUR", "GBP", "JPY"} <= codes


# ----------------------------------------------------------------------------------- time zone


def test_shop_tz_is_the_configured_zone():
    assert services.shop_tz() == ZoneInfo("Pacific/Pohnpei")


def test_shop_day_bounds_is_a_half_open_utc_range():
    """Spec/README §4: `[start, end)` in UTC, computed from the shop's local midnight."""
    start, end = services.shop_day_bounds(date(2026, 12, 9))

    assert start == datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 9, 13, 0, tzinfo=UTC)
    assert start.tzinfo is UTC and end.tzinfo is UTC
    assert (start, end) != (start, start)


def test_shop_day_bounds_keeps_a_dst_day_twenty_three_hours_long():
    services.update(
        LOCALISATION,
        make_actor(),
        {"timezone": "America/New_York"},
        reason="The shop moved.",
    )

    start, end = services.shop_day_bounds(date(2026, 3, 8))

    assert start == datetime(2026, 3, 8, 5, 0, tzinfo=UTC)
    assert end == datetime(2026, 3, 9, 4, 0, tzinfo=UTC)
    assert end - start == datetime(2026, 3, 9, 4, 0, tzinfo=UTC) - datetime(
        2026, 3, 8, 5, 0, tzinfo=UTC
    )
    assert (end - start).total_seconds() == 23 * 3600


# ---------------------------------------------------------------------------------------- logo


def test_a_png_logo_is_stored_under_a_stable_name_and_audited(settings, tmp_path):
    """§7 Logo: PNG accepted; the file lands where the row points."""
    settings.MEDIA_ROOT = tmp_path
    actor = make_actor()

    store = services.set_logo(upload(PNG), actor)

    assert store.logo.name == "logos/logo.png"
    assert (tmp_path / "logos" / "logo.png").read_bytes() == PNG
    (row,) = audit_rows(BUSINESS, "updated")
    assert row.field == "logo"
    assert (row.old_value, row.new_value) == (None, "logos/logo.png")
    assert store.version == 2


def test_a_six_megabyte_file_is_refused(settings, tmp_path):
    """§7 Logo: 6 MB rejected before anything is written."""
    settings.MEDIA_ROOT = tmp_path
    huge = PNG + b"\x00" * (6 * 1024 * 1024)

    with pytest.raises(ValidationError) as raised:
        services.set_logo(upload(huge), make_actor())

    assert "logo" in raised.value.detail
    assert not (tmp_path / "logos").exists()
    assert services.get().logo.name in (None, "")


def test_an_svg_named_png_is_refused_by_magic_bytes(settings, tmp_path):
    """§7 Logo: SVG rejected, even with a `.png` name (spec §8 A4)."""
    settings.MEDIA_ROOT = tmp_path
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'

    with pytest.raises(ValidationError) as raised:
        services.set_logo(upload(svg, "logo.png"), make_actor())

    assert "logo" in raised.value.detail
    assert not (tmp_path / "logos").exists()


@pytest.mark.parametrize(("content", "suffix"), [(JPEG, "jpg"), (WEBP, "webp")])
def test_jpeg_and_webp_are_accepted(settings, tmp_path, content, suffix):
    settings.MEDIA_ROOT = tmp_path

    store = services.set_logo(upload(content, f"logo.{suffix}"), make_actor())

    assert store.logo.name == f"logos/logo.{suffix}"
    assert (tmp_path / "logos" / f"logo.{suffix}").read_bytes() == content


def test_replacing_a_logo_deletes_the_previous_file(
    settings, tmp_path, django_capture_on_commit_callbacks
):
    """§7 Logo: replacing deletes the old file."""
    settings.MEDIA_ROOT = tmp_path
    actor = make_actor()
    services.set_logo(upload(PNG), actor)
    old_path = tmp_path / "logos" / "logo.png"

    with django_capture_on_commit_callbacks(execute=True):
        services.set_logo(upload(JPEG, "logo.jpg"), actor)

    assert not old_path.exists(), "the replaced PNG must not be left behind"
    assert (tmp_path / "logos" / "logo.jpg").read_bytes() == JPEG
    assert services.get().logo.name == "logos/logo.jpg"


def test_an_uploaded_file_object_is_read_from_the_start(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    stream = BytesIO(PNG)

    services.set_logo(stream, make_actor())

    assert (tmp_path / "logos" / "logo.png").exists()


# --------------------------------------------------------------------------------- idempotency


def test_update_replays_the_first_submission_for_the_same_key_and_body():
    """Spec/README §6 and spec §2: `app_settings.update` runs once."""
    actor = make_actor()
    payload = {"business_name": "ACME"}

    first = services.update(BUSINESS, actor, payload, idempotency_key="key-1")
    second = services.update(BUSINESS, actor, payload, idempotency_key="key-1")

    assert second.pk == first.pk
    assert audit_rows(BUSINESS, "updated").count() == 1
    assert services.get().version == 2


def test_a_reused_key_with_a_different_body_is_a_conflict():
    actor = make_actor()
    services.update(BUSINESS, actor, {"business_name": "ACME"}, idempotency_key="key-2")

    with pytest.raises(BusinessRule) as raised:
        services.update(BUSINESS, actor, {"business_name": "OTHER"}, idempotency_key="key-2")

    assert raised.value.code == "idempotency_key_reused"
    assert raised.value.status_code == status.HTTP_409_CONFLICT
    assert services.get().business_name == "ACME"


def test_tax_and_logo_writes_accept_an_idempotency_key(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    actor = make_actor()

    category = services.create_tax_category(
        actor, "WHOLESALE", "New band.", idempotency_key="cat-1"
    )
    assert (
        services.create_tax_category(actor, "WHOLESALE", "New band.", idempotency_key="cat-1").pk
        == category.pk
    )
    assert TaxCategory.objects.filter(name="WHOLESALE").count() == 1

    services.set_logo(upload(PNG), actor, idempotency_key="logo-1")
    services.set_logo(upload(PNG), actor, idempotency_key="logo-1")
    assert audit_rows(BUSINESS, "updated").filter(field="logo").count() == 1


# ------------------------------------------------------------------------------------ coupling


def test_the_module_imports_no_other_apps_models():
    """Spec §7 Coupling: services imports its own models, the kernel and nothing else."""
    tree = ast.parse(Path(services.__file__).read_text(encoding="utf-8"))
    imported = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    }
    other_apps = {
        module
        for module in imported
        if module.startswith("eixnpos.apps.") and not module.startswith("eixnpos.apps.app_settings")
    }
    assert not other_apps, f"app_settings.services must not import another app: {other_apps}"
