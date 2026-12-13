"""App Settings services: the one place every setting is read and changed (spec §2, PRD §9).

Everything else in the project reads this app through these functions. No view, serializer or
template re-implements a rule here: the tab validation, the reason requirements, the audit trail,
the versioned tax lookup and the shop timezone all live in one module, so "what timezone is the
shop in" cannot have two answers (docs/spec/README.md §2, §4).

The module imports its own models, the shared kernel and ``settings.AUTH_USER_MODEL`` only — no
other app's models or tables (spec §2, coupling row "Coupling" in §7). Tax categories and rates
are owned here; Inventory reads them through `tax_rate_for`, and Sales snapshots the rate
`tax_rate_for` returns.

Writes are transactional and audited: each changed field is one `AppSettingsAuditEntry` row, in
the same transaction as the change, and every write bumps `StoreSettings.version` so the
request-scoped cache cannot serve a pre-write row (PRD §9, spec §1 "version").
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.signals import request_finished, request_started
from django.db import IntegrityError, transaction
from django.db.models.signals import post_delete, post_save
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.core import idempotency

from . import errors, fixtures, validation
from .models import (
    AppSettingsAuditEntry,
    ShortcutAction,
    ShortcutBinding,
    StoreSettings,
    TaxCategory,
    TaxRate,
)

#: The singleton is a schema fact (`CHECK (id = 1)`); callers never choose the row (spec §1).
SINGLETON_PK = 1

#: Idempotency scopes are `<app>.<operation>` (spec/README §6). `update` is named by spec §2.
UPDATE_SCOPE = "app_settings.update"
LOGO_SCOPE = "app_settings.set_logo"
LOGO_REMOVE_SCOPE = "app_settings.remove_logo"
TAX_CATEGORY_CREATE_SCOPE = "app_settings.tax_category_create"
TAX_RATE_ADD_SCOPE = "app_settings.tax_rate_add"
TAX_CATEGORY_ARCHIVE_SCOPE = "app_settings.tax_category_archive"
SHORTCUT_RESET_SCOPE = "app_settings.shortcuts_reset"
FIRST_RUN_SKIP_SCOPE = "app_settings.first_run_skip"

#: The code defaults the till falls back to when an action has no stored binding (spec §1, §8
#: A5). The values are the shortcut table of `docs/prd/sales.md` §11. `MOVE_BETWEEN_LINES` is
#: bound to one canonical direction: the table writes the pair as `Alt+↑/↓`, but a binding is a
#: single combination, and the till's help overlay reads this map.
DEFAULT_SHORTCUTS: dict[str, str] = {
    ShortcutAction.FOCUS_PRODUCT_SEARCH: "F1",
    ShortcutAction.FOCUS_CUSTOMER_SEARCH: "F2",
    ShortcutAction.FOCUS_CART: "F3",
    ShortcutAction.OPEN_TENDER_PANEL: "F4",
    ShortcutAction.CONFIRM: "Enter",
    ShortcutAction.CANCEL: "Esc",
    ShortcutAction.ADD_LINE: "Alt+N",
    ShortcutAction.MOVE_BETWEEN_LINES: "Alt+ArrowDown",
    ShortcutAction.REMOVE_LINE: "Delete",
    ShortcutAction.COMPLETE_SALE: "Ctrl+Enter",
    ShortcutAction.SHORTCUT_HELP: "?",
}

#: The one receiver this app connects to `core.events.session_posted` (core.md §4: one in v1).
RECEIVER_DISPATCH_UID = "app_settings.freeze_localisation"

#: The tabs that save through one PATCH (spec §5). Tax has dedicated operations.
_TAB_FIELDS: dict[str, frozenset[str]] = {
    AppSettingsAuditEntry.Tab.BUSINESS: frozenset(
        {"business_name", "phone", "email", "website", "version"}
    ),
    AppSettingsAuditEntry.Tab.LOCALISATION: frozenset({"timezone", "currency", "version"}),
    AppSettingsAuditEntry.Tab.DEFAULTS: frozenset(
        {"default_margin", "default_credit_limit", "version"}
    ),
    AppSettingsAuditEntry.Tab.INTERFACE: frozenset({"theme_default", "shortcuts", "version"}),
    AppSettingsAuditEntry.Tab.SECURITY: frozenset({"idle_timeout_minutes", "version"}),
}

#: PRD §9: a reason is required for exactly these fields, and nowhere else.
_REASON_REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    AppSettingsAuditEntry.Tab.LOCALISATION: frozenset({"timezone", "currency"}),
    AppSettingsAuditEntry.Tab.DEFAULTS: frozenset({"default_margin", "default_credit_limit"}),
    AppSettingsAuditEntry.Tab.SECURITY: frozenset({"idle_timeout_minutes"}),
}

_MISSING = object()

#: Request-scoped cache. Outside a request (management commands, tests) every read is fresh; inside
#: one, repeated reads return the same row until a write clears it (spec §2 `get()`).
_request_cache: ContextVar[StoreSettings | None] = ContextVar(
    "app_settings_store_settings", default=None
)
_in_request: ContextVar[bool] = ContextVar("app_settings_in_request", default=False)


# ------------------------------------------------------------------------------------- reading


def get() -> StoreSettings:
    """The settings singleton, cached for the request and cleared by any write (spec §2).

    The row is created by migration, so "settings do not exist" is not a state a caller handles
    (spec §1). The cache is per request rather than process-wide: one worker changing a setting
    must not leave another serving the old timezone forever.
    """
    if not _in_request.get():
        return StoreSettings.objects.get(pk=SINGLETON_PK)
    cached = _request_cache.get()
    if cached is None:
        cached = StoreSettings.objects.get(pk=SINGLETON_PK)
        _request_cache.set(cached)
    return cached


def timezone_choices() -> list[dict[str, str]]:
    """The committed `{id, label}` zone list; no runtime tzdata parsing (spec §4)."""
    return [dict(zone) for zone in fixtures.timezone_choices()]


def currency_choices() -> list[dict[str, str]]:
    """The committed `{code, symbol}` list the localisation options endpoint serves (spec §4)."""
    return [dict(currency) for currency in fixtures.currency_choices()]


def effective_shortcuts() -> list[dict[str, object]]:
    """Every bindable action with the combination the till will actually use (PRD §5).

    Storage is sparse (spec §8 A5), so the answer is the stored row where one exists and
    `DEFAULT_SHORTCUTS[action]` otherwise. `is_default` tells the Interface tab whether the
    effective combination is the code default, which is what enables "Reset to default"
    meaningfully after an operator has saved the default value back into a row.
    """
    stored = dict(ShortcutBinding.objects.values_list("action", "combo"))
    rows: list[dict[str, object]] = []
    for action in ShortcutAction.values:
        default = DEFAULT_SHORTCUTS[action]
        combo = stored.get(action, default)
        rows.append(
            {
                "action": action,
                "label": ShortcutAction(action).label,
                "combo": combo,
                "default": default,
                "is_default": combo == default,
            }
        )
    return rows


def shop_tz() -> ZoneInfo:
    """The configured shop timezone; every date bucket in the project is computed in it."""
    return ZoneInfo(str(get().timezone))


def shop_day_bounds(day: date) -> tuple[datetime, datetime]:
    """The half-open UTC range of one shop-local day: ``[start, end)`` (spec/README §4).

    A DST day is 23 or 25 hours long and this returns exactly that, because the range is built
    from local midnights and converted, never by adding 24 hours to a UTC instant. Callers use
    the two endpoints with ``__gte``/``__lt``; no report may bucket on a UTC ``DATE()`` instead.
    """
    if isinstance(day, datetime):
        day = day.date()
    tz = shop_tz()
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    return start, end


# ------------------------------------------------------------------------------------- writing


def update(
    tab: str,
    actor: Any,
    data: Mapping[str, Any],
    reason: str | None = None,
    *,
    idempotency_key: str | None = None,
) -> StoreSettings:
    """Validate and save one tab's fields, auditing one row per changed field (spec §2, PRD §9).

    ``tab`` is one of the tabs with a PATCH route in spec §5 (Business, Localisation, Defaults,
    Interface, Security); Tax uses the dedicated category and rate operations. The whole save is
    one transaction: the singleton is locked, the submitted ``version`` (when present) is checked,
    every field is validated, the reason rule is applied to the fields that actually changed, and
    the audit rows commit with the row they describe.

    A missing reason is refused here, not in the view (spec §2): a manager editing the margin from
    a script, a shell or a test gets the same refusal as one using the screen. An
    ``Idempotency-Key`` makes the submission run once under ``app_settings.update``
    (spec/README §6); a replay returns the settings row the first submission left behind.
    """
    tab = _clean_tab_name(tab)
    if tab not in _TAB_FIELDS:
        raise ValueError(f"{tab!r} has no PATCH tab; use the tax operations (spec §5)")
    if not isinstance(data, Mapping):
        raise TypeError("data must be a mapping of field names to values")
    if idempotency_key is None:
        return _update(tab, actor, data, reason)

    proof = idempotency.fingerprint(
        actor=actor, payload={"tab": tab, "data": dict(data), "reason": reason}
    )
    with idempotency.guard(UPDATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return get()
        store = _update(tab, actor, data, reason)
        claim.complete(store)
    return store


def set_logo(file: Any, actor: Any, *, idempotency_key: str | None = None) -> StoreSettings:
    """Store a PNG/JPEG/WebP logo atomically, deleting the file it replaces (spec §2, §7 "Logo").

    The type is decided by magic bytes, never the filename, so an SVG renamed ``logo.png`` is
    refused (spec §8 A4). The bytes go to a temporary file in the destination directory and are
    moved into place with ``os.replace``, so a page loading mid-upload sees either the old logo or
    the new one, never a half-written file (PRD §1). The old file is deleted only after the row
    that points at the new one commits.
    """
    content = _read_logo(file)
    if idempotency_key is None:
        return _set_logo(content, actor)

    proof = idempotency.fingerprint(
        actor=actor,
        payload={"logo_sha256": hashlib.sha256(content).hexdigest()},
    )
    with idempotency.guard(LOGO_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return get()
        store = _set_logo(content, actor)
        claim.complete(store)
    return store


def remove_logo(actor: Any, *, idempotency_key: str | None = None) -> StoreSettings:
    """Remove the uploaded logo, leaving the business name to stand alone (PRD §1).

    The PRD renders the business name alone when no logo exists and never a broken placeholder,
    so removal is a real state of the tab, not an empty upload. The file is deleted only after
    the row that stops pointing at it commits, exactly as a replacement does (spec §2).
    """
    if idempotency_key is None:
        return _remove_logo(actor)

    proof = idempotency.fingerprint(actor=actor, payload={})
    with idempotency.guard(LOGO_REMOVE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return get()
        store = _remove_logo(actor)
        claim.complete(store)
    return store


def create_tax_category(
    actor: Any,
    name: str,
    reason: str | None,
    *,
    idempotency_key: str | None = None,
) -> TaxCategory:
    """Create a tax category, stored uppercased and unique (spec §2, PRD §3, §9).

    A category change requires a reason, so this refuses a missing one before writing anything.
    The name is canonicalised here rather than only by the page, because the same rule has to
    hold for a script or a test.
    """
    if idempotency_key is None:
        return _create_tax_category(actor, name, reason)

    proof = idempotency.fingerprint(actor=actor, payload={"name": name, "reason": reason})
    with idempotency.guard(TAX_CATEGORY_CREATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(TaxCategory, claim.result(TaxCategory))
        category = _create_tax_category(actor, name, reason)
        claim.complete(category)
    return category


def add_tax_rate(
    category: TaxCategory | int | str,
    actor: Any,
    rate: Any,
    reason: str | None,
    *,
    idempotency_key: str | None = None,
) -> TaxRate:
    """Add a rate version effective today; past versions are never edited or back-dated (PRD §3).

    The effective date is the shop's local today and is not a parameter, which is what makes
    back-dating impossible rather than merely discouraged. A sale that snapshotted an older rate
    still resolves that row: this inserts, it does not update (spec §7 "Tax versioning").
    """
    if idempotency_key is None:
        return _add_tax_rate(category, actor, rate, reason)

    proof = idempotency.fingerprint(
        actor=actor,
        payload={
            "category": _category_key(category),
            "rate": str(rate),
            "reason": reason,
        },
    )
    with idempotency.guard(TAX_RATE_ADD_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(TaxRate, claim.result(TaxRate))
        row = _add_tax_rate(category, actor, rate, reason)
        claim.complete(row)
    return row


def archive_tax_category(
    category: TaxCategory | int | str,
    actor: Any,
    reason: str | None,
    *,
    idempotency_key: str | None = None,
) -> TaxCategory:
    """Archive a category with a reason; history keeps resolving it (spec §2, §7 "Tax archive").

    Archiving is not deleting: `tax_rate_for` ignores `is_archived`, so a posted sale's old rate
    still resolves. The warning's active-product count is Inventory's fact and the screen renders
    it from the product list it already reads (`GET /api/products?tax_category=…&status=active`);
    this app stores no product aggregate of its own.
    """
    if idempotency_key is None:
        return _archive_tax_category(category, actor, reason)

    proof = idempotency.fingerprint(
        actor=actor, payload={"category": _category_key(category), "reason": reason}
    )
    with idempotency.guard(TAX_CATEGORY_ARCHIVE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(TaxCategory, claim.result(TaxCategory))
        archived = _archive_tax_category(category, actor, reason)
        claim.complete(archived)
    return archived


# ----------------------------------------------------------------------------- denominations

#: The audit `field` a denomination change records. The audit's subject is the settings
#: singleton (its only FK), so the row names the coin or note in `old_value`/`new_value` instead
#: of writing one row per column against a table this app does not own (PRD §7, §9).
DENOMINATION_FIELD = "denomination"


def record_denomination_change(
    actor: Any,
    action: str,
    changes: Mapping[str, tuple[Any, Any]],
    reason: str | None,
) -> list[AppSettingsAuditEntry]:
    """Write one DENOMINATIONS history row and bump the singleton (PRD §7, §9).

    `close` owns the table, so the editor's history is written here, in the caller's transaction
    — the relay calls this inside the same `atomic()` block as the insert or the retirement. The
    version bump is the shared "a write clears the request cache" rule (spec §1); it also keeps
    the two tabs' writes ordered in one history.
    """
    with transaction.atomic():
        store = _locked_store()
        _bump(store)
        return AppSettingsAuditEntry.record(
            actor,
            action,
            store,
            changes,
            reason=reason,
            tab=AppSettingsAuditEntry.Tab.DENOMINATIONS,
        )


# ------------------------------------------------------------------------------------ the freeze


def on_session_posted(sender: Any, session: Any, **kwargs: Any) -> None:
    """Freeze localisation on the first posted session (spec §2, §3, PRD §2.3).

    Connected to `eixnpos.core.events.session_posted`, so it runs inside the posting transaction
    and its write commits or rolls back with the post (core.md §4, ADR 0007). The receiver knows
    the fact, never the sender: it reads the live session's attributes and imports no other app,
    which is why `close` can freeze settings without importing this module.

    The freeze is a one-way fact, not a counter: a second emission finds the timestamp set under
    the row lock and returns without touching it or writing a second history row. The session
    reference and the day it closed are recorded in the same `AppSettingsAuditEntry` row the 409
    is built from, so refusing a later edit can name the session without querying Sales.
    """
    number = _session_number(session)
    closed_on = _session_close_date(session)
    actor = _session_actor(session)

    with transaction.atomic():
        store = _locked_store()
        if store.localisation_frozen_at is not None:
            return
        reference = f"{number} closed {closed_on.isoformat()}"
        store.localisation_frozen_at = timezone.now()
        store.version += 1
        store.save(update_fields=["localisation_frozen_at", "version"])
        AppSettingsAuditEntry.record(
            actor,
            "frozen",
            store,
            {"localisation_frozen_at": (None, reference)},
            tab=AppSettingsAuditEntry.Tab.LOCALISATION,
        )


def reset_shortcuts(
    actor: Any,
    action: str | None = None,
    *,
    idempotency_key: str | None = None,
) -> StoreSettings:
    """Restore the code defaults: one action, or every action when ``action`` is None (PRD §5).

    Bindings are stored sparsely (spec §8 A5), so resetting is deleting the row; the till falls
    back to the sales.md §11 default. The deletion is audited per action, like every other
    interface change.
    """
    if idempotency_key is None:
        return _reset_shortcuts(actor, action)

    proof = idempotency.fingerprint(actor=actor, payload={"action": action})
    with idempotency.guard(SHORTCUT_RESET_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return get()
        store = _reset_shortcuts(actor, action)
        claim.complete(store)
    return store


def skip_first_run(
    actor: Any,
    *,
    idempotency_key: str | None = None,
) -> StoreSettings:
    """Dismiss the first-run Business info card by stamping `first_run_completed_at` (PRD §8).

    Skipping leaves every default in place: no business field, timezone, currency or logo is
    touched, and the dashboard banner keeps rendering while the business name is still the
    seeded placeholder. The timestamp is written once; a repeated skip is a no-op, so the
    SPA can retry safely.
    """
    if idempotency_key is None:
        return _skip_first_run(actor)

    proof = idempotency.fingerprint(actor=actor, payload={})
    with idempotency.guard(FIRST_RUN_SKIP_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return get()
        store = _skip_first_run(actor)
        claim.complete(store)
    return store


# ---------------------------------------------------------------------------------- tax lookup


def tax_category_id(category: int | str | None) -> int | None:
    """The primary key of a tax category by name or id, or ``None`` when it does not exist.

    The reference-side read for a caller that stores the FK without importing this app's models
    (docs/spec/README.md §2.1: inventory → app_settings is a declared read). Inventory creates a
    product with the seeded ``STANDARD`` band and has no other way to turn a band's name into the
    id its ``Product.tax_category`` column needs. Archived categories resolve: an old product
    keeps pointing at the band it was taxed under (PRD §3).
    """
    if isinstance(category, bool):
        return None
    if isinstance(category, int):
        return TaxCategory.objects.filter(pk=category).values_list("id", flat=True).first()
    name = "" if category is None else str(category).strip()
    if not name:
        return None
    return TaxCategory.objects.filter(name__iexact=name).values_list("id", flat=True).first()


def current_tax_rate(
    category: TaxCategory | int | str,
    on_date: date | None = None,
) -> TaxRate | None:
    """The rate in force on ``on_date`` (default: the shop's local today), or ``None``.

    The read-side counterpart of `tax_rate_for`, used by the Tax tab so a category created
    without a first rate displays as "no rate" instead of refusing to render. Sales must use
    `tax_rate_for`, which raises rather than taxing a line at nothing (spec §2).
    """
    if on_date is None:
        on_date = timezone.localdate(timezone=shop_tz())
    if isinstance(on_date, datetime):
        on_date = on_date.date()
    resolved = _resolve_category(category)
    return (
        resolved.rates.filter(effective_from__lte=on_date)
        .order_by("-effective_from", "-pk")
        .first()
    )


def tax_rate_for(category: TaxCategory | int | str, on_date: date) -> TaxRate:
    """The rate in force on ``on_date``: the newest version with ``effective_from <= date``.

    Raises the documented business error instead of returning ``None`` when a category has no
    version that early (spec §2): a sale must never silently tax at zero because a lookup missed.
    Archived categories still resolve — that is what keeps old sales readable (PRD §3).
    """
    resolved = _resolve_category(category)
    row = current_tax_rate(resolved, on_date)
    if row is None:
        raise errors.tax_rate_missing(str(resolved.name), on_date)
    return row


# -------------------------------------------------------------------------------- update core


def _update(tab: str, actor: Any, data: Mapping[str, Any], reason: str | None) -> StoreSettings:
    with transaction.atomic():
        store = _locked_store()
        _assert_version(store, data)

        # The freeze is a state fact, not a field rule: a frozen tab refuses the PATCH even when
        # the submitted values are unchanged (spec §3). The row lock above is what makes a close
        # that wins the race visible to this check.
        if (
            tab == AppSettingsAuditEntry.Tab.LOCALISATION
            and store.localisation_frozen_at is not None
        ):
            raise errors.localisation_frozen(freeze_reference())

        updates = _clean_tab(tab, data)
        changes: dict[str, tuple[Any, Any]] = {
            field: (getattr(store, field), new)
            for field, new in updates.items()
            if getattr(store, field) != new
        }

        shortcut_plan: list[tuple[str, str, ShortcutBinding | None]] = []
        if tab == AppSettingsAuditEntry.Tab.INTERFACE and "shortcuts" in data:
            shortcut_plan = _plan_shortcuts(data["shortcuts"])
            for action, combo, existing in shortcut_plan:
                old_combo = existing.combo if existing is not None else None
                if old_combo != (combo or None):
                    changes[f"shortcut.{action}"] = (old_combo, combo or None)

        if not changes:
            return store

        required = bool(_REASON_REQUIRED_FIELDS.get(tab, frozenset()) & set(changes))
        reason_value = validation.clean_reason(reason, required=required)

        for action, combo, existing in shortcut_plan:
            if combo == "":
                if existing is not None:
                    existing.delete()
            elif existing is None:
                ShortcutBinding.objects.create(action=action, combo=combo, updated_by=actor)
            else:
                existing.combo = combo
                existing.updated_by = actor
                existing.save(update_fields=["combo", "updated_by"])

        for field, new in updates.items():
            setattr(store, field, new)
        store.version += 1
        changed_fields = [field for field in updates if field in changes]
        store.save(update_fields=[*changed_fields, "version"])

        AppSettingsAuditEntry.record(actor, "updated", store, changes, reason=reason_value, tab=tab)
        return store


def _clean_tab(tab: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one tab's payload into model field values, refusing unknown fields.

    Returning values rather than writing keeps "what changed" a pure comparison in `_update`;
    the audit rows are then exactly the fields whose value differs from the locked row.
    """
    allowed = _TAB_FIELDS[tab]
    unknown = set(data) - allowed
    if unknown:
        field = sorted(unknown)[0]
        raise ValidationError({field: [f"{field} is not a field of this tab."]})

    values: dict[str, Any] = {}
    if tab == AppSettingsAuditEntry.Tab.BUSINESS:
        if "business_name" in data:
            values["business_name"] = validation.clean_business_name(data["business_name"])
        if "phone" in data:
            values["phone"] = validation.clean_phone(data["phone"])
        if "email" in data:
            values["email"] = validation.clean_optional_email(data["email"])
        if "website" in data:
            values["website"] = validation.clean_optional_website(data["website"])
    elif tab == AppSettingsAuditEntry.Tab.LOCALISATION:
        if "timezone" in data:
            values["timezone"] = validation.clean_timezone(data["timezone"])
        if "currency" in data:
            values["currency"] = validation.clean_currency(data["currency"])
    elif tab == AppSettingsAuditEntry.Tab.DEFAULTS:
        if "default_margin" in data:
            values["default_margin"] = validation.clean_percentage(
                data["default_margin"], "default_margin"
            )
        if "default_credit_limit" in data:
            values["default_credit_limit"] = validation.clean_positive_money(
                data["default_credit_limit"], "default_credit_limit"
            )
    elif tab == AppSettingsAuditEntry.Tab.INTERFACE:
        if "theme_default" in data:
            values["theme_default"] = validation.clean_theme(data["theme_default"])
    elif tab == AppSettingsAuditEntry.Tab.SECURITY:
        if "idle_timeout_minutes" in data:
            values["idle_timeout_minutes"] = validation.clean_idle_timeout(
                data["idle_timeout_minutes"]
            )
    return values


def _plan_shortcuts(
    raw: Any,
) -> list[tuple[str, str, ShortcutBinding | None]]:
    """Validate a shortcut payload against the rows it will replace, before writing any of it.

    The final map — untouched rows plus the proposed ones — is checked for duplicates, so two
    actions swapping combinations in one save are not mistaken for a conflict. Every row is
    locked for the duration of the save.
    """
    proposed = validation.clean_shortcuts(raw)
    existing = {
        binding.action: binding
        for binding in ShortcutBinding.objects.select_for_update().order_by("action")
    }
    # Start from the code defaults so a proposed combo cannot collide with an action the
    # operator has not touched: "F2" belongs to customer search even while it has no row.
    final: dict[str, str] = dict(DEFAULT_SHORTCUTS)
    for action, binding in existing.items():
        final[action] = binding.combo
    final.update({action: combo for action, combo in proposed.items() if combo})

    owners: dict[str, str] = {}
    for action in sorted(final):
        combo = final[action]
        if combo in owners:
            raise errors.shortcut_duplicate(
                combo,
                ShortcutAction(owners[combo]).label,
                ShortcutAction(action).label,
            )
        owners[combo] = action

    return [
        (action, combo, existing.get(action))
        for action, combo in proposed.items()
        if (existing[action].combo if action in existing else None) != (combo or None)
    ]


def _reset_shortcuts(actor: Any, action: str | None) -> StoreSettings:
    with transaction.atomic():
        store = _locked_store()
        bindings = ShortcutBinding.objects.select_for_update().order_by("action")
        if action is not None:
            bindings = bindings.filter(action=validation.clean_action(action))
        bindings = list(bindings)
        if not bindings:
            return store

        changes = {f"shortcut.{binding.action}": (binding.combo, None) for binding in bindings}
        for binding in bindings:
            binding.delete()
        store.version += 1
        store.save(update_fields=["version"])
        AppSettingsAuditEntry.record(
            actor,
            "shortcuts_reset",
            store,
            changes,
            tab=AppSettingsAuditEntry.Tab.INTERFACE,
        )
        return store


def _skip_first_run(actor: Any) -> StoreSettings:
    """Write the completion timestamp once, under the singleton lock (PRD §8)."""
    with transaction.atomic():
        store = _locked_store()
        if store.first_run_completed_at is not None:
            return store
        store.first_run_completed_at = timezone.now()
        store.version += 1
        store.save(update_fields=["first_run_completed_at", "version"])
        AppSettingsAuditEntry.record(
            actor,
            "first_run_skipped",
            store,
            {"first_run_completed_at": (None, store.first_run_completed_at.isoformat())},
            tab=AppSettingsAuditEntry.Tab.BUSINESS,
        )
        return store


def _assert_version(store: StoreSettings, data: Mapping[str, Any]) -> None:
    """Refuse a stale tab form when it carries the version it loaded (spec §1 "version")."""
    if "version" not in data:
        return
    submitted = data["version"]
    if isinstance(submitted, bool) or not isinstance(submitted, int):
        raise ValidationError({"version": ["The version must be a whole number."]})
    if submitted != store.version:
        raise errors.version_conflict()


def _locked_store() -> StoreSettings:
    """The singleton, locked for the caller's transaction (spec §3, §1 A1)."""
    return StoreSettings.objects.select_for_update().get(pk=SINGLETON_PK)


# ---------------------------------------------------------------------------------- logo write


def _read_logo(file: Any) -> bytes:
    """Read at most 5 MB + 1 byte, so a 6 MB upload is refused without buffering all of it."""
    if file is None or not hasattr(file, "read"):
        raise ValidationError({"logo": ["Choose an image file."]})
    content = file.read(validation.LOGO_MAX_BYTES + 1)
    if not isinstance(content, bytes):
        content = bytes(content)
    if len(content) > validation.LOGO_MAX_BYTES:
        raise ValidationError({"logo": ["The logo must be 5 MB or smaller."]})
    if not content:
        raise ValidationError({"logo": ["Choose an image file."]})
    return content


def _set_logo(content: bytes, actor: Any) -> StoreSettings:
    extension = validation.image_extension(content)
    media_root = Path(settings.MEDIA_ROOT)
    logos_dir = media_root / "logos"
    logos_dir.mkdir(parents=True, exist_ok=True)
    name = f"logos/logo.{extension}"
    target = media_root / name

    descriptor, temporary = tempfile.mkstemp(dir=logos_dir, prefix=".logo-", suffix=".part")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    try:
        with transaction.atomic():
            store = _locked_store()
            old_name = store.logo.name if store.logo else None
            store.logo.name = name
            store.version += 1
            store.save(update_fields=["logo", "version"])
            AppSettingsAuditEntry.record(
                actor,
                "updated",
                store,
                {"logo": (old_name, name)},
                tab=AppSettingsAuditEntry.Tab.BUSINESS,
            )
            if old_name and old_name != name:
                transaction.on_commit(lambda: _delete_media(old_name))
            return store
    except BaseException:
        # The row still points at the old logo; leaving an unreferenced new file behind would be
        # litter, but deleting a file the row does reference would be worse.
        with transaction.atomic():
            current = StoreSettings.objects.get(pk=SINGLETON_PK)
            if current.logo.name != name:
                _delete_media(name)
        raise


def _delete_media(name: str) -> None:
    """Remove a file under MEDIA_ROOT, refusing a path that escapes it."""
    media_root = Path(settings.MEDIA_ROOT).resolve()
    path = (media_root / name).resolve()
    if media_root not in path.parents:
        raise ValueError(f"refusing to delete a file outside MEDIA_ROOT: {name!r}")
    path.unlink(missing_ok=True)


def _remove_logo(actor: Any) -> StoreSettings:
    """Clear the logo column and retire the file, audited as one BUSINESS change."""
    with transaction.atomic():
        store = _locked_store()
        old_name = store.logo.name if store.logo else None
        if not old_name:
            return store
        store.logo = ""
        store.version += 1
        store.save(update_fields=["logo", "version"])
        AppSettingsAuditEntry.record(
            actor,
            "updated",
            store,
            {"logo": (old_name, None)},
            tab=AppSettingsAuditEntry.Tab.BUSINESS,
        )
        transaction.on_commit(lambda: _delete_media(old_name))
        return store


# ------------------------------------------------------------------------------- tax writes


def _create_tax_category(actor: Any, name: str, reason: str | None) -> TaxCategory:
    with transaction.atomic():
        clean_name = validation.clean_category_name(name)
        reason_value = validation.clean_reason(reason)
        if TaxCategory.objects.filter(name__iexact=clean_name).exists():
            raise ValidationError({"name": ["A tax category with this name already exists."]})
        store = _locked_store()
        category = TaxCategory.objects.create(name=clean_name)
        _bump(store)
        AppSettingsAuditEntry.record(
            actor,
            "created",
            store,
            {"name": (None, category.name)},
            reason=reason_value,
            tab=AppSettingsAuditEntry.Tab.TAX,
        )
        return category


def _add_tax_rate(
    category: TaxCategory | int | str,
    actor: Any,
    rate: Any,
    reason: str | None,
) -> TaxRate:
    with transaction.atomic():
        resolved = _resolve_category(category, lock=True)
        if resolved.is_archived:
            raise errors.tax_category_archived(str(resolved.name))
        clean_rate = validation.clean_percentage(rate, "rate")
        reason_value = validation.clean_reason(reason)
        effective_from = timezone.localdate(timezone=shop_tz())
        previous = resolved.rates.order_by("-effective_from", "-pk").first()
        try:
            with transaction.atomic():
                row = TaxRate.objects.create(
                    category=resolved,
                    rate=clean_rate,
                    effective_from=effective_from,
                    created_by=actor,
                    reason=reason_value,
                )
        except IntegrityError:
            raise errors.tax_rate_effective_today(str(resolved.name), effective_from) from None

        store = _locked_store()
        _bump(store)
        AppSettingsAuditEntry.record(
            actor,
            "rate_added",
            store,
            {
                "rate": (None if previous is None else previous.rate, clean_rate),
                "effective_from": (None, effective_from),
            },
            reason=reason_value,
            tab=AppSettingsAuditEntry.Tab.TAX,
        )
        return row


def _archive_tax_category(
    category: TaxCategory | int | str,
    actor: Any,
    reason: str | None,
) -> TaxCategory:
    with transaction.atomic():
        resolved = _resolve_category(category, lock=True)
        reason_value = validation.clean_reason(reason)
        if resolved.is_archived:
            return resolved
        resolved.is_archived = True
        resolved.save(update_fields=["is_archived"])
        store = _locked_store()
        _bump(store)
        AppSettingsAuditEntry.record(
            actor,
            "archived",
            store,
            {"is_archived": (False, True)},
            reason=reason_value,
            tab=AppSettingsAuditEntry.Tab.TAX,
        )
        return resolved


def _bump(store: StoreSettings) -> None:
    """Advance the singleton version so the request cache cannot serve a pre-write row."""
    store.version += 1
    store.save(update_fields=["version"])


def _resolve_category(
    category: TaxCategory | int | str,
    *,
    lock: bool = False,
) -> TaxCategory:
    """Accept a row, a pk or a name; lock it when the caller is about to write."""
    if isinstance(category, TaxCategory):
        manager = TaxCategory.objects
        return manager.select_for_update().get(pk=category.pk) if lock else category
    if isinstance(category, int) and not isinstance(category, bool):
        manager = TaxCategory.objects
        return manager.select_for_update().get(pk=category) if lock else manager.get(pk=category)
    name = str(category).strip().upper()
    manager = TaxCategory.objects
    queryset = manager.select_for_update() if lock else manager
    return queryset.get(name=name)


def _category_key(category: TaxCategory | int | str) -> str:
    if isinstance(category, TaxCategory):
        return f"pk:{category.pk}"
    if isinstance(category, int) and not isinstance(category, bool):
        return f"pk:{category}"
    return str(category).strip().upper()


# ------------------------------------------------------------------------------------- helpers


def _clean_tab_name(tab: Any) -> str:
    name = "" if tab is None else str(tab).strip().upper()
    if name not in AppSettingsAuditEntry.Tab.values:
        raise ValueError(f"unknown App Settings tab {tab!r} (spec §1)")
    return name


def freeze_reference() -> str | None:
    """The newest freeze row's session reference, written by the §3 receiver.

    Public because the Localisation tab shows the same "session S-000001 closed …" text the
    409 carries: the screen renders the fact from the row the refusal is built from, so the
    two can never disagree (spec §3, §6).
    """
    entry = (
        AppSettingsAuditEntry.objects.filter(
            tab=AppSettingsAuditEntry.Tab.LOCALISATION, action="frozen"
        )
        .order_by("-at", "-pk")
        .first()
    )
    return None if entry is None else entry.new_value


def _session_number(session: Any) -> str:
    """The session's displayed number, read off the live object without touching Sales.

    `TradingSession.number` is the `S-000012` reference the PRD's message names (sales.md §1).
    A payload without one is not a session this receiver can describe, so the post is refused
    rather than frozen with an unreadable reference (core.md K3).
    """
    number = getattr(session, "number", None)
    if number in (None, ""):
        number = getattr(session, "pk", None)
    if number in (None, ""):
        raise ValueError("session_posted carried no session number to record the freeze against")
    return str(number)


def _session_close_date(session: Any) -> date:
    """The shop-local day the session closed, from whichever timestamp the payload carries.

    The documented attribute is `posted_at` (sales.md §1, close.md §4); `closed_at` is accepted
    as a fallback. A bare date is used as given, a naive datetime is read as UTC, and a payload
    with neither is treated as closing today — the post is happening now.
    """
    stamp = getattr(session, "posted_at", None)
    if stamp is None:
        stamp = getattr(session, "closed_at", None)
    if stamp is None:
        return timezone.localdate(timezone=shop_tz())
    if isinstance(stamp, datetime):
        if timezone.is_naive(stamp):
            stamp = timezone.make_aware(stamp, UTC)
        return timezone.localtime(stamp, shop_tz()).date()
    return stamp


def _session_actor(session: Any) -> Any:
    """The account that posted the session, which is the actor of the freeze row.

    `posted_by` is set before the signal is emitted (close.md §4 step 6); `opened_by` is the
    fallback. There is no anonymous post, so a payload carrying neither cannot be audited and
    the post is refused (core.md K3).
    """
    actor = getattr(session, "posted_by", None)
    if actor is None:
        actor = getattr(session, "opened_by", None)
    if actor is None:
        raise ValueError("session_posted carried no posting account to audit the freeze against")
    return actor


# ------------------------------------------------------------------------------- cache wiring


def _begin_request(**kwargs: Any) -> None:
    _in_request.set(True)
    _request_cache.set(None)


def _end_request(**kwargs: Any) -> None:
    _request_cache.set(None)
    _in_request.set(False)


def _invalidate(**kwargs: Any) -> None:
    _request_cache.set(None)


request_started.connect(_begin_request, dispatch_uid="app_settings.services.request_started")
request_finished.connect(_end_request, dispatch_uid="app_settings.services.request_finished")
post_save.connect(
    _invalidate, sender=StoreSettings, dispatch_uid="app_settings.services.store_saved"
)
post_delete.connect(
    _invalidate, sender=StoreSettings, dispatch_uid="app_settings.services.store_deleted"
)

__all__ = [
    "DEFAULT_SHORTCUTS",
    "DENOMINATION_FIELD",
    "add_tax_rate",
    "archive_tax_category",
    "create_tax_category",
    "currency_choices",
    "current_tax_rate",
    "effective_shortcuts",
    "freeze_reference",
    "get",
    "on_session_posted",
    "record_denomination_change",
    "remove_logo",
    "reset_shortcuts",
    "set_logo",
    "shop_day_bounds",
    "shop_tz",
    "skip_first_run",
    "tax_category_id",
    "tax_rate_for",
    "timezone_choices",
    "update",
]
