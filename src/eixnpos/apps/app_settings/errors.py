"""The App Settings domain's stable refusals (docs/spec/app-settings.md §2, §7).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Input rules — a malformed timezone name, a 6 MB logo, a rate outside 0-100 — are DRF
`ValidationError`s raised by `app_settings.validation` and answer ``400``. The builders in this
module are state rules: they answer ``422`` (a business rule) or ``409`` (state moved
underneath the caller), which is what lets the SPA branch without reading the message.
"""

from __future__ import annotations

from datetime import date

from rest_framework import status

from eixnpos.core.errors import BusinessRule

# Codes are API surface: snake_case, stable, never reused for a different rule.
TAX_RATE_MISSING = "tax_rate_missing"
TAX_CATEGORY_ARCHIVED = "tax_category_archived"
TAX_RATE_EFFECTIVE_TODAY = "tax_rate_effective_today"
LOCALISATION_FROZEN = "localisation_frozen"
VERSION_CONFLICT = "version_conflict"
SHORTCUT_DUPLICATE = "shortcut_duplicate"
SHORTCUT_RESERVED = "shortcut_reserved"


def tax_rate_missing(category_name: str, on_date: date) -> BusinessRule:
    """422: a category has no rate version on or before the requested date.

    The spec says this raises rather than returning ``None`` (spec §2): a sale cannot tax a
    line at "no rate", and a caller that receives ``None`` would either crash later or silently
    charge zero. The message names the category and the day so the defect is fixable from the
    error alone.
    """
    return BusinessRule(
        TAX_RATE_MISSING,
        f"{category_name} has no tax rate effective on or before {on_date.isoformat()}.",
    )


def tax_category_archived(category_name: str) -> BusinessRule:
    """422: an archived category cannot receive a new rate version (PRD §3).

    Archiving retires the band for new work; history keeps resolving it through
    `tax_rate_for`. Adding a rate to it would make the archive reversible by accident.
    """
    return BusinessRule(
        TAX_CATEGORY_ARCHIVED,
        f"{category_name} is archived; restore it before adding a rate.",
    )


def tax_rate_effective_today(category_name: str, on_date: date) -> BusinessRule:
    """409: the category already has a version for today.

    `effective_from = today` plus the table's unique `(category, effective_from)` is what makes
    "the rate on 3 Dec" have one answer (spec §1). A second change on the same day is refused
    rather than edited in place (PRD §3).
    """
    return BusinessRule(
        TAX_RATE_EFFECTIVE_TODAY,
        f"{category_name} already has a rate effective {on_date.isoformat()}.",
        status_code=status.HTTP_409_CONFLICT,
    )


def localisation_frozen(reference: str | None = None) -> BusinessRule:
    """409: a session has been posted, so timezone and currency are locked (PRD §2.3).

    ``reference`` is the session number and close date the freeze recorded; the §3 card writes
    it as an audit row, and the message carries it so the operator knows which post locked the
    tab. Without one (a pre-existing frozen row from a data operation) the message still states
    the rule.
    """
    detail = (
        f"Localisation is locked: session {reference}. "
        "Changing the timezone or currency now would reinterpret every past report."
    )
    if reference is None:
        detail = (
            "Localisation is locked: a session has been posted. "
            "Changing the timezone or currency now would reinterpret every past report."
        )
    return BusinessRule(
        LOCALISATION_FROZEN,
        detail,
        status_code=status.HTTP_409_CONFLICT,
    )


def version_conflict() -> BusinessRule:
    """409: the tab form was opened before another save changed the same settings row."""
    return BusinessRule(
        VERSION_CONFLICT,
        "These settings were updated by someone else — reload and retry.",
        status_code=status.HTTP_409_CONFLICT,
    )


def shortcut_duplicate(
    combo: str,
    existing_action: str,
    requested_action: str,
) -> BusinessRule:
    """422: two actions may not share one shortcut (PRD §5, spec §7).

    Both action display names are in the message because the PRD says the rejection names the
    conflicting action; naming the requested one too makes a stale form readable without a diff.
    """
    return BusinessRule(
        SHORTCUT_DUPLICATE,
        f"{combo} is already bound to {existing_action}; {requested_action} cannot use it.",
    )


def shortcut_reserved(combo: str) -> BusinessRule:
    """422: the browser owns this combination, so the till cannot prevent its default (PRD §5)."""
    return BusinessRule(
        SHORTCUT_RESERVED,
        f"{combo} is reserved by the browser and cannot be used as a shortcut.",
    )
