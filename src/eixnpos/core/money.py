"""Money, quantities and percentages (docs/spec/core.md §2, ADR 0013).

An amount is an exact `Decimal` here, never a float. A shop has one currency, so an amount
carries no currency of its own: the ISO 4217 code lives in App Settings and is applied when a
value is rendered, while this module only owns the precision and the rounding.
"""

from decimal import ROUND_HALF_UP, Decimal

from rest_framework import serializers

MONEY_MAX_DIGITS = 12
MONEY_DECIMAL_PLACES = 2
QUANTITY_DECIMAL_PLACES = 3
PERCENTAGE_DECIMAL_PLACES = 2


def _decimal(value: object) -> Decimal:
    """Return `value` when it is already a `Decimal`, refuse it otherwise.

    Money never starts as a `float`: `Decimal(2.675)` is 2.674999999999999822, which rounds to
    the wrong cent, so callers parse from a string (`Decimal("2.675")`) and this guard keeps the
    binary float out of the kernel.
    """
    if not isinstance(value, Decimal):
        raise TypeError(
            f"expected Decimal, got {type(value).__name__}: "
            'build the value from a string (Decimal("1234.50")), never from float(...)'
        )
    return value


def _places(places: object) -> int:
    """Return `places` as a non-negative `int`, refuse anything that is not one."""
    if isinstance(places, bool) or not isinstance(places, int):
        raise TypeError(f"places must be an int, got {type(places).__name__}")
    if places < 0:
        raise ValueError(f"places must not be negative, got {places}")
    return places


def round_half_up(value: Decimal, places: int = 2) -> Decimal:
    """Quantise `value` to `places` decimal places, halves away from zero.

    The only rounding helper in the project (docs/spec/core.md §2); it is `quantize(...,
    ROUND_HALF_UP)`, so `Decimal("0.005")` becomes `Decimal("0.01")` and `Decimal("-0.005")`
    becomes `Decimal("-0.01")`.
    """
    decimal_value = _decimal(value)
    quantum = Decimal(1).scaleb(-_places(places))
    return decimal_value.quantize(quantum, rounding=ROUND_HALF_UP)


def quantize_money(value: Decimal) -> Decimal:
    """The 2dp money boundary: where an amount is stored or serialised."""
    return round_half_up(value, MONEY_DECIMAL_PLACES)


def quantize_quantity(value: Decimal) -> Decimal:
    """The 3dp quantity boundary (`DECIMAL(10,3)`)."""
    return round_half_up(value, QUANTITY_DECIMAL_PLACES)


def quantize_percentage(value: Decimal) -> Decimal:
    """The 2dp percentage boundary (`DECIMAL(5,2)`)."""
    return round_half_up(value, PERCENTAGE_DECIMAL_PLACES)


class MoneyField(serializers.DecimalField):
    """`DECIMAL(12,2)` money that the API emits as a 2dp string (ADR 0013).

    Input is DRF's own: a string from the request, parsed with `Decimal` and validated against
    12,2. Output is always `str(quantize_money(value))` — a JSON number for money is a defect,
    so neither `coerce_to_string=False` nor a serializer setting can produce one. A missing
    amount stays `null`: it is not zero and it is not an empty string.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("max_digits", MONEY_MAX_DIGITS)
        kwargs.setdefault("decimal_places", MONEY_DECIMAL_PLACES)
        kwargs.setdefault("rounding", ROUND_HALF_UP)
        super().__init__(**kwargs)

    def to_representation(self, value):
        if value is None:
            return None
        return str(quantize_money(value))
