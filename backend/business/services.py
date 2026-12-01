"""Application settings service.

Settings are persisted as key/value rows (``AppSetting``) and parsed here so the
storage format never leaks into callers. Each known setting gets a small typed
accessor plus the validation that makes its value safe to use.
"""

from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import AppSetting

#: Key under which the default target margin percentage is stored.
DEFAULT_TARGET_MARGIN_PERCENT_KEY = 'default_target_margin_percent'

#: Used on a fresh install (and whenever a stored value is missing/corrupt).
DEFAULT_TARGET_MARGIN_PERCENT = Decimal('15')

#: Inclusive bounds for a target margin percentage.
MIN_TARGET_MARGIN_PERCENT = Decimal('0')
MAX_TARGET_MARGIN_PERCENT = Decimal('100')

#: Maximum fraction digits accepted for the margin percentage.
TARGET_MARGIN_PERCENT_DECIMAL_PLACES = 2

_MARGIN_ERROR = 'Enter a number between 0 and 100.'


def _canonical(value):
    """Render a Decimal without exponent notation or trailing zeros."""
    text = format(value, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text or '0'


def normalize_target_margin_percent(raw):
    """Validate *raw* and return it as a Decimal in the 0-100 range.

    Accepts ints, finite floats and numeric strings. Rejects booleans, ``None``,
    non-numeric text, NaN/Infinity, out-of-range values and more than two
    fraction digits. Raises ``ValueError`` with a user-facing message.
    """
    if raw is None or isinstance(raw, bool):
        raise ValueError(_MARGIN_ERROR)

    # Reject blank/whitespace strings explicitly: Decimal('') would raise, but
    # the message should be about the value, not a parsing detail.
    if isinstance(raw, str) and not raw.strip():
        raise ValueError(_MARGIN_ERROR)

    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(_MARGIN_ERROR)

    if not value.is_finite():
        raise ValueError(_MARGIN_ERROR)
    if value < MIN_TARGET_MARGIN_PERCENT or value > MAX_TARGET_MARGIN_PERCENT:
        raise ValueError(_MARGIN_ERROR)
    if value != value.quantize(Decimal('0.01')):
        raise ValueError(
            'Enter a percentage with at most {} decimal places.'.format(
                TARGET_MARGIN_PERCENT_DECIMAL_PLACES
            )
        )

    return value


#: User-facing message for a timezone that is not a resolvable IANA name.
_TIMEZONE_ERROR = 'Enter a valid IANA timezone name, or leave blank for UTC.'


def normalize_timezone(raw):
    """Validate *raw* as an IANA timezone name and return the canonical string.

    Accepts ``''`` (the documented "UTC / not yet set" state) and any name
    resolvable by :mod:`zoneinfo`. Surrounding whitespace is trimmed from a
    real name; a whitespace-only string is rejected so a stray space cannot
    silently clear the setting. Raises ``ValueError`` with a user-facing
    message for non-strings, blank-but-not-empty values and unknown zones.

    The name is stored exactly as given (IANA names are case-sensitive), so
    the value round-trips unchanged through the API.
    """
    if not isinstance(raw, str):
        raise ValueError(_TIMEZONE_ERROR)

    name = raw.strip()
    if not name:
        if raw == '':
            return ''
        raise ValueError(_TIMEZONE_ERROR)

    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(_TIMEZONE_ERROR)

    return name


def get_default_target_margin_percent():
    """Return the configured margin, falling back to 15 when unusable."""
    stored = (
        AppSetting.objects
        .filter(key=DEFAULT_TARGET_MARGIN_PERCENT_KEY)
        .values_list('value', flat=True)
        .first()
    )
    if stored is None:
        return DEFAULT_TARGET_MARGIN_PERCENT
    try:
        return normalize_target_margin_percent(stored)
    except ValueError:
        # A corrupt row (for example hand-edited in the DB) must not break
        # pricing; the documented fallback is the fresh-install default.
        return DEFAULT_TARGET_MARGIN_PERCENT


def set_default_target_margin_percent(raw):
    """Validate and persist *raw*, returning the stored Decimal value."""
    value = normalize_target_margin_percent(raw)
    AppSetting.objects.update_or_create(
        key=DEFAULT_TARGET_MARGIN_PERCENT_KEY,
        defaults={'value': _canonical(value)},
    )
    return value


#: Key under which the global On Account Limit default is stored.
DEFAULT_ON_ACCOUNT_LIMIT_KEY = 'default_on_account_limit'

#: Used on a fresh install (and whenever a stored value is missing/corrupt).
DEFAULT_ON_ACCOUNT_LIMIT = Decimal('0')

#: Inclusive bounds for the default credit ceiling. The maximum matches
#: ``Customer.credit_limit`` (``DecimalField(max_digits=12, decimal_places=2)``)
#: so a stored default can always be copied onto a customer row.
MIN_ON_ACCOUNT_LIMIT = Decimal('0')
MAX_ON_ACCOUNT_LIMIT = Decimal('9999999999.99')

#: Maximum fraction digits accepted for a currency amount.
ON_ACCOUNT_LIMIT_DECIMAL_PLACES = 2

_ACCOUNT_LIMIT_ERROR = 'Enter an amount between 0 and 9999999999.99.'

_ACCOUNT_LIMIT_PRECISION_ERROR = 'Enter an amount with at most 2 decimal places.'


def normalize_on_account_limit(raw):
    """Validate *raw* as a currency amount and return it as a Decimal.

    Accepts ints, finite floats and numeric strings. Rejects booleans,
    ``None``, blank/non-numeric text, NaN/Infinity, negative values, more
    than two fraction digits and values above the customer credit-limit
    maximum. Raises ``ValueError`` with a user-facing message.
    """
    if raw is None or isinstance(raw, bool):
        raise ValueError(_ACCOUNT_LIMIT_ERROR)

    # Reject blank/whitespace strings explicitly: Decimal('') would raise, but
    # the message should be about the value, not a parsing detail.
    if isinstance(raw, str) and not raw.strip():
        raise ValueError(_ACCOUNT_LIMIT_ERROR)

    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(_ACCOUNT_LIMIT_ERROR)

    if not value.is_finite():
        raise ValueError(_ACCOUNT_LIMIT_ERROR)
    if value < MIN_ON_ACCOUNT_LIMIT or value > MAX_ON_ACCOUNT_LIMIT:
        raise ValueError(_ACCOUNT_LIMIT_ERROR)
    if value != value.quantize(Decimal('0.01')):
        raise ValueError(_ACCOUNT_LIMIT_PRECISION_ERROR)

    return value


def get_default_on_account_limit():
    """Return the configured On Account Limit default, falling back to 0.

    A missing row and a corrupt row both yield the documented default of 0
    (new customers get no credit until the store raises the limit), matching
    the margin setting's fallback behaviour.
    """
    stored = (
        AppSetting.objects
        .filter(key=DEFAULT_ON_ACCOUNT_LIMIT_KEY)
        .values_list('value', flat=True)
        .first()
    )
    if stored is None:
        return DEFAULT_ON_ACCOUNT_LIMIT
    try:
        return normalize_on_account_limit(stored)
    except ValueError:
        # A corrupt row (for example hand-edited in the DB) must not break
        # customer creation; the documented fallback is the fresh-install
        # default.
        return DEFAULT_ON_ACCOUNT_LIMIT


def set_default_on_account_limit(raw):
    """Validate and persist *raw*, returning the stored Decimal value."""
    value = normalize_on_account_limit(raw)
    AppSetting.objects.update_or_create(
        key=DEFAULT_ON_ACCOUNT_LIMIT_KEY,
        defaults={'value': _canonical(value)},
    )
    return value
