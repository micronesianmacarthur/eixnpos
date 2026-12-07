"""Contract tests for `eixnpos.core.money` (docs/spec/core.md §2 and §7).

core.md §2 pins the whole money surface: one rounding helper (`round_half_up`, half-up), three
quantisers (money 2dp, quantity 3dp, percentage 2dp) that take a `Decimal` and refuse a float,
and `MoneyField`, which writes a 2dp string so the API never emits a number for money
(ADR 0013). A shop has one currency, so an amount is a bare decimal and the ISO code is a
setting rather than part of the value.
"""

from decimal import ROUND_HALF_UP, Decimal

import pytest
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from eixnpos.core.money import (
    MoneyField,
    quantize_money,
    quantize_percentage,
    quantize_quantity,
    round_half_up,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.005", "0.01"),  # the spec's floor case: halves go up, not to even
        ("2.675", "2.68"),  # only exact from a string; Decimal(2.675) is below the half
        ("1.004", "1.00"),
        ("1.005", "1.01"),
        ("-0.005", "-0.01"),  # half-up is away from zero, not toward positive infinity
        ("-2.675", "-2.68"),
        ("0", "0.00"),
    ],
)
def test_round_half_up_rounds_halves_away_from_zero(value, expected):
    assert str(round_half_up(Decimal(value))) == expected


def test_round_half_up_defaults_to_two_places():
    assert str(round_half_up(Decimal("1.239"))) == "1.24"


def test_round_half_up_honours_places():
    assert str(round_half_up(Decimal("1.23456"), places=3)) == "1.235"
    assert str(round_half_up(Decimal("1.5"), places=0)) == "2"


def test_round_half_up_refuses_negative_places():
    with pytest.raises(ValueError):
        round_half_up(Decimal("1.5"), places=-1)


def test_round_half_up_refuses_non_integer_places():
    with pytest.raises(TypeError):
        round_half_up(Decimal("1.5"), places=2.0)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [1.5, 2.675, 0.1])
def test_round_half_up_refuses_a_float(value):
    with pytest.raises(TypeError):
        round_half_up(value)


def test_round_half_up_refuses_a_string():
    with pytest.raises(TypeError):
        round_half_up("1.50")  # type: ignore[arg-type]


def test_quantize_money_is_two_places_half_up():
    assert str(quantize_money(Decimal("1.005"))) == "1.01"
    assert str(quantize_money(Decimal("1234.5"))) == "1234.50"
    assert quantize_money(Decimal("1234.5")).as_tuple().exponent == -2


def test_quantize_quantity_is_three_places_half_up():
    assert str(quantize_quantity(Decimal("0.0005"))) == "0.001"
    assert str(quantize_quantity(Decimal("1.23456"))) == "1.235"
    assert str(quantize_quantity(Decimal("1"))) == "1.000"


def test_quantize_percentage_is_two_places_half_up():
    assert str(quantize_percentage(Decimal("0.125"))) == "0.13"
    assert str(quantize_percentage(Decimal("8.5"))) == "8.50"


def test_quantizing_an_already_quantized_value_changes_nothing():
    once = quantize_money(Decimal("1.005"))
    assert quantize_money(once) == once


@pytest.mark.parametrize("quantize", [quantize_money, quantize_quantity, quantize_percentage])
@pytest.mark.parametrize("value", [1.5, 0.1])
def test_quantisers_refuse_a_float(quantize, value):
    with pytest.raises(TypeError):
        quantize(value)


def test_caller_arithmetic_stays_exact_until_the_money_boundary():
    price, quantity, tax_rate = Decimal("19.99"), Decimal("3"), Decimal("0.0825")
    total = round_half_up(price * quantity * (1 + tax_rate))

    assert str(total) == "64.92"
    assert total > price * quantity


def test_money_field_is_a_decimal_field_pinned_to_the_column():
    field = MoneyField()

    assert isinstance(field, serializers.DecimalField)
    assert (field.max_digits, field.decimal_places, field.rounding) == (12, 2, ROUND_HALF_UP)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1.5", "1.50"), ("2.675", "2.68"), ("1234", "1234.00"), ("-0.005", "-0.01")],
)
def test_money_field_writes_a_two_place_string(value, expected):
    assert MoneyField().to_representation(Decimal(value)) == expected


def test_money_field_never_writes_a_number():
    assert isinstance(MoneyField().to_representation(Decimal("1.5")), str)


def test_money_field_writes_a_string_even_when_coerced_to_a_number():
    field = MoneyField(coerce_to_string=False)

    assert field.to_representation(Decimal("1.5")) == "1.50"


def test_money_field_renders_null_as_null():
    assert MoneyField(allow_null=True).to_representation(None) is None


def test_money_field_refuses_a_float_on_output():
    with pytest.raises(TypeError):
        MoneyField().to_representation(1.5)


def test_money_field_reads_a_request_string_as_an_exact_decimal():
    assert MoneyField().to_internal_value("1234.50") == Decimal("1234.50")


def test_money_field_accepts_the_largest_value_the_column_holds():
    assert MoneyField().to_internal_value("9999999999.99") == Decimal("9999999999.99")


def test_money_field_rejects_overflow_past_twelve_digits():
    with pytest.raises(ValidationError):
        MoneyField().to_internal_value("10000000000.00")


def test_money_field_rejects_more_than_two_decimal_places():
    with pytest.raises(ValidationError):
        MoneyField().to_internal_value("1.005")


def test_money_field_rejects_a_non_number():
    with pytest.raises(ValidationError):
        MoneyField().to_internal_value("twelve dollars")
