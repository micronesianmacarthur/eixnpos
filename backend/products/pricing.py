"""Derived retail pricing.

The catalog no longer stores a user-entered retail price. A product's price is
derived from the unit cost of the stock most recently received and the
product's gross-margin percentage:

    price = unit_cost / (1 - markup_margin / 100)

A margin of 100% or more cannot produce a finite price (the denominator is zero
or negative), so those values fall back to the cost itself (zero markup) rather
than raising on a receive. Negative margins are treated the same way. Results
are rounded to the currency minor unit (two decimal places, half away from
zero).

Two consumers derive a price from a cost:

* receiving writes :func:`price_from_cost` (nearest cent, half-up);
* a repack auto-populates the child price with :func:`suggested_price_from_cost`
  (the same margin formula, but rounded *up* to the next nickel so the posted
  shelf price is payable with the coin denominations the till actually has).

An operator-supplied price is never re-rounded: it is stored verbatim.
"""

from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

CENTS = Decimal('0.01')
HUNDRED = Decimal('100')
#: Smallest coin denomination; the repack price suggestion rounds up to it.
NICKEL = Decimal('0.05')


def _as_decimal(value):
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value if value is not None else 0))


def _raw_price(unit_cost, markup_margin) -> Decimal:
    """Unrounded ``unit_cost / (1 - margin/100)``, with the zero-markup fallback."""
    cost = _as_decimal(unit_cost)
    margin = _as_decimal(markup_margin)
    if margin < 0 or margin >= HUNDRED:
        return cost
    return cost / (Decimal('1') - margin / HUNDRED)


def price_from_cost(unit_cost, markup_margin) -> Decimal:
    """Return the derived retail price for ``unit_cost`` at ``markup_margin``.

    Both arguments accept ``Decimal``, ``int`` or numeric strings. ``None`` is
    treated as zero. The result is quantized to two decimal places.
    """
    return _raw_price(unit_cost, markup_margin).quantize(
        CENTS, rounding=ROUND_HALF_UP
    )


def round_up_to_nickel(price, step=NICKEL) -> Decimal:
    """Round ``price`` up to the next multiple of ``step`` (the nickel by default).

    An amount that is already an exact multiple is returned unchanged, so
    ``0.25`` stays ``0.25`` rather than becoming ``0.30``. Zero and negative
    amounts are returned as zero: a negative price is not a valid shelf price
    and ``-0.00`` is avoided.
    """
    value = _as_decimal(price)
    if value <= 0:
        return Decimal('0.00')
    increments = (value / _as_decimal(step)).to_integral_value(
        rounding=ROUND_CEILING
    )
    return (increments * _as_decimal(step)).quantize(CENTS, rounding=ROUND_HALF_UP)


def suggested_price_from_cost(unit_cost, markup_margin) -> Decimal:
    """Suggested shelf price: the margin-derived price, rounded up to the nickel.

    Used where the operator may accept a suggestion instead of typing a price
    (the repack child selling price). The rounding is applied once, to the
    unrounded margin result, so a price is never rounded down past the next
    nickel boundary by an intermediate cent rounding.
    """
    return round_up_to_nickel(_raw_price(unit_cost, markup_margin))
