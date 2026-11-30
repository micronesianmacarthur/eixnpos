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
"""

from decimal import Decimal, ROUND_HALF_UP

CENTS = Decimal('0.01')
HUNDRED = Decimal('100')


def price_from_cost(unit_cost, markup_margin) -> Decimal:
    """Return the derived retail price for ``unit_cost`` at ``markup_margin``.

    Both arguments accept ``Decimal``, ``int`` or numeric strings. ``None`` is
    treated as zero. The result is quantized to two decimal places.
    """
    cost = unit_cost if isinstance(unit_cost, Decimal) else Decimal(str(unit_cost or 0))
    margin = (
        markup_margin
        if isinstance(markup_margin, Decimal)
        else Decimal(str(markup_margin or 0))
    )
    if margin < 0 or margin >= HUNDRED:
        return cost.quantize(CENTS, rounding=ROUND_HALF_UP)
    price = cost / (Decimal('1') - margin / HUNDRED)
    return price.quantize(CENTS, rounding=ROUND_HALF_UP)
