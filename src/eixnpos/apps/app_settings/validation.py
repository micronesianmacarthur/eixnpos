"""Server-side validation for App Settings (spec §2, PRD §9).

Two kinds of rule, failing differently on purpose:

* **Input rules** raise DRF ``ValidationError`` with the offending field, so the shared handler
  answers ``400 validation_error`` and the SPA can put the message beside the input (spec/README
  §6). Client-side validation may mirror the wording; this module is the control.
* **State rules** live in `app_settings.errors` and are raised by the services once they have
  looked at the database — a duplicate tax name, a frozen localisation tab, a shortcut that
  another action already holds (``422``/``409``).

Nothing here writes and nothing here imports another app. The reference lists are the committed
§4 fixtures, not tzdata, so a legacy link such as `Pacific/Ponape` fails here exactly as the PRD
requires (PRD §2.1).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator, validate_email
from rest_framework.exceptions import ValidationError

from . import errors, fixtures
from .models import ShortcutAction, Theme

REASON_MAX = 500
BUSINESS_NAME_MAX = 100
PHONE_MAX = 50
CATEGORY_NAME_MAX = 50
IDLE_TIMEOUT_MIN = 1
IDLE_TIMEOUT_MAX = 120
LOGO_MAX_BYTES = 5 * 1024 * 1024

#: The dimensions a percentage column carries on MySQL (spec/README §3).
PERCENT = Decimal("0.01")


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


# --------------------------------------------------------------------------------- identity


def clean_business_name(value: Any) -> str:
    """Required, 1-100 characters, trimmed and case-preserved (PRD §1, spec §1)."""
    if value is None:
        raise _invalid("business_name", "Enter the business name.")
    name = str(value).strip()
    if not name:
        raise _invalid("business_name", "Enter the business name.")
    if len(name) > BUSINESS_NAME_MAX:
        raise _invalid(
            "business_name", f"The business name must be {BUSINESS_NAME_MAX} characters or fewer."
        )
    return name


def clean_phone(value: Any) -> str:
    """Required free text, up to 50 characters, trimmed (PRD §1)."""
    if value is None:
        raise _invalid("phone", "Enter a phone number.")
    phone = str(value).strip()
    if not phone:
        raise _invalid("phone", "Enter a phone number.")
    if len(phone) > PHONE_MAX:
        raise _invalid("phone", f"A phone number must be {PHONE_MAX} characters or fewer.")
    return phone


def clean_optional_email(value: Any) -> str | None:
    """Optional email, validated when present, case preserved; blank clears it (PRD §1, §9)."""
    if value is None:
        return None
    email = str(value).strip()
    if not email:
        return None
    try:
        validate_email(email)
    except DjangoValidationError as exc:
        raise _invalid("email", "Enter a valid email address.") from exc
    return email


def clean_optional_website(value: Any) -> str | None:
    """Optional URL, validated when present, case preserved; blank clears it (PRD §1, §9)."""
    if value is None:
        return None
    website = str(value).strip()
    if not website:
        return None
    try:
        URLValidator()(website)
    except DjangoValidationError as exc:
        raise _invalid("website", "Enter a valid URL, including https://.") from exc
    return website


# ------------------------------------------------------------------------------ localisation


def clean_timezone(value: Any) -> str:
    """An IANA zone id from the server's generated list; a legacy link is refused (PRD §2.1)."""
    name = "" if value is None else str(value).strip()
    if name not in fixtures.timezone_ids():
        raise _invalid("timezone", "Choose a timezone from the list.")
    return name


def clean_currency(value: Any) -> str:
    """An ISO 4217 code from the fixed list, uppercased; one currency per install (PRD §2.2)."""
    code = "" if value is None else str(value).strip().upper()
    if code not in fixtures.currency_codes():
        raise _invalid("currency", "Choose a currency from the list.")
    return code


# ---------------------------------------------------------------------------------- numbers


def clean_percentage(value: Any, field: str) -> Decimal:
    """A percentage stored as 2dp `Decimal`, 0-100 (spec §1, §3; PRD §4)."""
    amount = _to_decimal(value, field)
    if not Decimal("0") <= amount <= Decimal("100"):
        raise _invalid(field, "The percentage must be between 0 and 100.")
    return amount.quantize(PERCENT)


def clean_positive_money(value: Any, field: str) -> Decimal:
    """Money stored as 2dp `Decimal`, strictly greater than zero (PRD §4)."""
    amount = _to_decimal(value, field)
    if amount <= Decimal("0"):
        raise _invalid(field, "The amount must be greater than zero.")
    return amount.quantize(PERCENT)


# ------------------------------------------------------------------------------ denominations

#: The two kinds the count sheet draws. Spelled as values of `close.DenominationKind`, which is
#: data this app validates against, not a model it imports (app-settings spec §7 "Coupling").
DENOMINATION_KINDS = frozenset({"COIN", "BILL"})
DENOMINATION_LABEL_MAX = 32
#: The largest amount `DECIMAL(12,2)` holds; a value above it cannot be stored (spec §1).
DENOMINATION_VALUE_MAX = Decimal("9999999999.99")


def clean_denomination_value(value: Any) -> Decimal:
    """A coin's or note's face: money at 2dp, strictly greater than zero (PRD §7, spec §7)."""
    amount = _to_decimal(value, "value")
    try:
        rounded = amount.quantize(PERCENT)
    except InvalidOperation:
        raise _invalid("value", "Enter an amount with at most two decimal places.") from None
    if rounded != amount:
        raise _invalid("value", "Enter an amount with at most two decimal places.")
    if rounded <= Decimal("0"):
        raise _invalid("value", "The value must be greater than zero.")
    if rounded > DENOMINATION_VALUE_MAX:
        raise _invalid("value", "The value is too large for a denomination.")
    return rounded


def clean_denomination_label(value: Any) -> str:
    """How the row reads on the sheet, e.g. `25¢`; required, 1-32 characters (PRD §7)."""
    label = "" if value is None else str(value).strip()
    if not label:
        raise _invalid("label", "Enter a label for the denomination.")
    if len(label) > DENOMINATION_LABEL_MAX:
        raise _invalid("label", f"A label must be {DENOMINATION_LABEL_MAX} characters or fewer.")
    return label


def clean_denomination_kind(value: Any) -> str:
    """Exactly one of the two rows the sheet draws (PRD §7)."""
    kind = "" if value is None else str(value).strip().upper()
    if kind not in DENOMINATION_KINDS:
        raise _invalid("kind", "Choose Coin or Bill.")
    return kind


def _to_decimal(value: Any, field: str) -> Decimal:
    """Parse a decimal without accepting a binary float — money is never a float (README §3)."""
    if isinstance(value, bool) or isinstance(value, float):
        raise _invalid(field, "Enter a decimal number with at most two decimal places.")
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise _invalid(field, "Enter a decimal number with at most two decimal places.") from exc
    if not amount.is_finite():
        raise _invalid(field, "Enter a decimal number with at most two decimal places.")
    return amount


def clean_idle_timeout(value: Any) -> int:
    """1-120 whole minutes; there is no "never" (ADR 0012, PRD §5, spec §7 "Idle")."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid(
            "idle_timeout_minutes", "The idle timeout must be a whole number of minutes."
        )
    if not IDLE_TIMEOUT_MIN <= value <= IDLE_TIMEOUT_MAX:
        raise _invalid(
            "idle_timeout_minutes",
            f"The idle timeout must be between {IDLE_TIMEOUT_MIN} and {IDLE_TIMEOUT_MAX} minutes.",
        )
    return value


# ----------------------------------------------------------------------------------- tax


def clean_category_name(value: Any) -> str:
    """A category name is stored uppercased, 1-50 characters (spec §1, PRD §3)."""
    name = "" if value is None else str(value).strip().upper()
    if not name:
        raise _invalid("name", "Enter a category name.")
    if len(name) > CATEGORY_NAME_MAX:
        raise _invalid("name", f"A category name must be {CATEGORY_NAME_MAX} characters or fewer.")
    return name


def clean_theme(value: Any) -> str:
    """Exactly one of the two themes (PRD §5, spec §1)."""
    theme = "" if value is None else str(value).strip().upper()
    if theme not in Theme.values:
        raise _invalid("theme_default", "Choose Light or Dark.")
    return theme


# ------------------------------------------------------------------------------- shortcuts

#: Browser shortcuts the till cannot intercept. The PRD names three; the rest are the same
#: family (tab/window/zoom/refresh/devtools) and are refused for the same reason (PRD §5).
RESERVED_COMBOS = frozenset(
    {
        "Ctrl+W",
        "Ctrl+T",
        "Ctrl+N",
        "Ctrl+R",
        "Ctrl+L",
        "Ctrl+Tab",
        "Ctrl+Shift+Tab",
        "Ctrl+Shift+I",
        "Ctrl+Shift+J",
        "Ctrl+Shift+C",
        "Ctrl+Plus",
        "Ctrl+Minus",
        "Ctrl+0",
        "F5",
        "F11",
        "F12",
        "Alt+Tab",
        "Alt+F4",
        "Meta+Tab",
        "Meta+L",
    }
)

_MODIFIERS: dict[str, str] = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "option": "Alt",
    "shift": "Shift",
    "meta": "Meta",
    "cmd": "Meta",
    "command": "Meta",
    "win": "Meta",
    "super": "Meta",
}
_MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Meta")
_KEY_ALIASES = {
    "↑": "ArrowUp",
    "↓": "ArrowDown",
    "←": "ArrowLeft",
    "→": "ArrowRight",
    "arrowup": "ArrowUp",
    "arrowdown": "ArrowDown",
    "arrowleft": "ArrowLeft",
    "arrowright": "ArrowRight",
    "esc": "Esc",
    "escape": "Esc",
    "del": "Delete",
    "return": "Enter",
}
_SPACE_RE = re.compile(r"\s+")


def normalise_combo(value: Any) -> str:
    """Canonicalise a key combination so one shortcut has one stored spelling.

    Modifiers are CamelCase in a fixed order (``Ctrl+Shift+I``), single letters are uppercase and
    arrow symbols become ``ArrowUp``-style names. An empty value is the documented "unbound"
    state and returns ``""`` (PRD §5).
    """
    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    parts = [part.strip() for part in text.split("+") if part.strip()]
    if not parts:
        return ""
    *modifier_parts, key_part = parts
    modifiers: set[str] = set()
    for part in modifier_parts:
        modifier = _MODIFIERS.get(part.lower())
        if modifier is None:
            raise _invalid("combo", f"{part} is not a modifier.")
        modifiers.add(modifier)
    key = _KEY_ALIASES.get(key_part.lower(), _SPACE_RE.sub("", key_part))
    if not key or key.lower() in _MODIFIERS:
        raise _invalid("combo", "A shortcut needs a key, not only a modifier.")
    if len(key) == 1 and key.isalpha():
        key = key.upper()
    ordered = [modifier for modifier in _MODIFIER_ORDER if modifier in modifiers]
    return "+".join([*ordered, key])


def clean_action(value: Any) -> str:
    """Only the documented till actions are bindable (sales.md §11, PRD §5)."""
    action = "" if value is None else str(value).strip()
    if action not in ShortcutAction.values:
        raise _invalid("shortcuts", f"{action!r} is not a bindable till action.")
    return action


def clean_shortcuts(value: Any) -> dict[str, str]:
    """Normalise a ``{action: combo}`` or ``[{action, combo}]`` payload and refuse reserved keys.

    Duplicates *inside the payload* are a 422 here, naming both actions (spec §7 "Shortcuts");
    a duplicate against an existing row needs the database and is the service's check. An empty
    combo is kept: it is the operator unbinding the action, and the service deletes the row.
    """
    if value is None:
        return {}
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, list):
        items = []
        for row in value:
            if not isinstance(row, dict) or "action" not in row:
                raise _invalid("shortcuts", "Each shortcut needs an action and a combo.")
            items.append((row["action"], row.get("combo")))
    else:
        raise _invalid("shortcuts", "Send the shortcuts as an object or a list.")

    prepared: dict[str, str] = {}
    owners: dict[str, str] = {}
    for raw_action, raw_combo in items:
        action = clean_action(raw_action)
        combo = normalise_combo(raw_combo)
        if combo in RESERVED_COMBOS:
            raise errors.shortcut_reserved(combo)
        if combo:
            if combo in owners:
                existing = ShortcutAction(owners[combo]).label
                requested = ShortcutAction(action).label
                raise errors.shortcut_duplicate(combo, existing, requested)
            owners[combo] = action
        prepared[action] = combo
    return prepared


# ------------------------------------------------------------------------------------ logo


def image_extension(content: bytes) -> str:
    """The image type by magic bytes, or a 400 — an SVG renamed `.png` is still refused.

    The PRD rejects SVG because an uploaded logo is served from the app's own origin and a
    scriptable image there is stored XSS; a filename is therefore never evidence (spec §8 A4).
    """
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    raise _invalid("logo", "Upload a PNG, JPEG or WebP image.")


# ---------------------------------------------------------------------------------- reason


def clean_reason(value: Any, *, required: bool = True) -> str | None:
    """A reason is stored on the audit row, bounded by its column (PRD §9).

    The service decides *whether* one is required for the change in front of it; this only
    enforces that a supplied reason is usable and that a required one is present.
    """
    reason = "" if value is None else str(value).strip()
    if not reason:
        if required:
            raise _invalid("reason", "A reason is required for this change.")
        return None
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason
