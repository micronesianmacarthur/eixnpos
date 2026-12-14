"""Inventory §9's acceptance table, one row at a time, through the real stack (spec §9).

The table is the requirement. Most rows are already proved by tests that quote them in the
parent suites; this module maps every row to the test that proves it — verified by reading
each test, not assumed — and closes the gaps itself, so a criterion with no test would be
visible here rather than silently satisfied (spec/README §8).

Row → proving test (each row quoted in that test's docstring; verified by reading the
tests, not assumed):

- SKU — `test_inventory_services.py::test_sku_is_the_first_letter_and_the_next_two_consonants`
  quotes the row and proves `BEVERAGES #42 -> bvr-0042`, `OIL -> olx-…`, one letter ->
  `bxx-…`; the 10 000 widening is
  `…::test_sku_widens_past_four_digits_instead_of_truncating`
  (`sku(10_000, "OIL") == "olx-10000"`).
- FIFO order —
  `test_inventory_fifo.py::test_consume_takes_the_oldest_layer_first_and_splits_across_layers`
  and `…::test_consume_orders_layers_by_received_at_then_id`.
- Insufficient stock —
  `test_inventory_fifo.py::test_insufficient_stock_is_refused_before_any_row_is_written`.
- Negative stock —
  `test_inventory_model.py::test_a_direct_decrement_below_zero_fails_the_check_constraint`;
  raw SQL too, in `…::test_raw_sql_cannot_take_on_hand_below_zero_either`.
- Restore —
  `test_inventory_fifo.py::test_restore_creates_a_new_layer_at_the_captured_cost_and_leaves_the_old_one`.
- Receiving atomicity —
  `test_inventory_receiving.py::test_a_failing_line_leaves_no_record_no_layer_and_no_movement`.
- Update master —
  `test_inventory_receiving.py::test_update_master_rewrites_a_ticked_product_and_leaves_an_unticked_one`
  (ticked, unticked, and both audited).
- Repack — `test_inventory_repack.py::test_the_rounding_remainder_is_recorded_not_dropped`,
  `…::test_the_child_unit_cost_rounds_half_up`,
  `…::test_a_mapping_cycle_is_refused_but_a_chain_is_allowed`.
- Concurrency —
  `test_inventory_receiving_concurrency.py::test_two_concurrent_receivings_of_one_product_both_commit_correct_on_hand`.
- Archived product —
  `test_inventory_services.py::test_an_archived_product_still_resolves_on_the_records_that_name_it`;
  excluded from the picker in
  `test_inventory_api.py::test_the_receive_search_is_capped_at_fifteen_active_hits_and_needs_two_characters`.
- Coupling —
  `test_inventory_coupling.py::test_importing_inventory_services_in_a_clean_interpreter_imports_no_other_app`
  (a real subprocess).
- Receive layout (server half) —
  `test_a_failed_receiving_post_returns_the_field_errors_addressed_at_the_submitted_rows`, below.
- Repack preview (server half) —
  `test_inventory_api.py::test_the_preview_is_server_computed_with_no_editable_cost` and
  `test_inventory_repack.py::test_preview_switching_direction_swaps_which_side_is_consumed`.
- Category duplicate (server half) — the 409 names the existing id in
  `test_inventory_api.py::test_a_duplicate_category_through_the_route_carries_the_existing_id`,
  and a rename collision answers the same shape in
  `…::test_a_rename_onto_an_existing_name_answers_the_same_category_exists_shape`; **Use this
  category** selecting it is the SPA half.
- Category lookup —
  `test_inventory_api.py::test_the_category_lookup_trims_and_uppercases_and_a_miss_has_no_id`
  (trims, uppercases, and a miss carries no id), with the rule itself in
  `test_inventory_services.py::test_category_lookup_applies_the_trimmed_uppercased_rule_and_misses_without_a_row`.

Deferred to the SPA build (no `web/` tree exists; the screens land with `frontend.md`):
the frontend halves of the last rows — the three stacked receive cards, the debounced
product search wired to the capped endpoint, the `+ Category` dialog, the repack two-column
layout with its `DirectionSwitch` and read-only cost — and every §8 screen.
"""

from __future__ import annotations

from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory.models import (
    FifoLayer,
    Product,
    ReceivingRecord,
    StockMovement,
)
from eixnpos.apps.suppliers.models import Supplier
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
LINE_SEQUENCE = count(1)


def make_manager() -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"invacc{number}",
        display_name=f"ACCEPTANCE {number}",
        role=Role.MANAGER.value,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def make_product(name: str = "TEST PRODUCT", **overrides) -> Product:
    values = {
        "sku": f"gen-{next(LINE_SEQUENCE):04d}",
        "name": name,
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
        "cost_price": "1.00",
        "retail_price": "2.00",
    }
    values.update(overrides)
    return Product.objects.create(**values)


def test_a_failed_receiving_post_returns_the_field_errors_addressed_at_the_submitted_rows():
    """§9 "Receive layout" (server half) and spec §8: a failed post returns the submitted rows'
    field errors, addressed at `lines[i].<field>` in the order the client submitted them, so
    the form rehydrates rather than resets; the delivery itself writes nothing.
    """
    manager = make_manager()
    supplier = Supplier.objects.create(name="ACME")
    good = make_product("GOOD OIL")
    api = signed_in(manager)

    response = api.post(
        "/api/receivings",
        {
            "supplier": supplier.pk,
            "supplier_ref": "INV-9",
            "lines": [
                {"product": good.pk, "qty": "0", "unit_cost": "2.50", "retail_price": "4.00"},
                {"product": good.pk, "qty": "1", "unit_cost": "2.50", "retail_price": "4.00"},
            ],
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    # The error is addressed at the row that carries it, by the position the client sent.
    assert set(error["fields"]) == {"lines[0].qty"}, error
    assert error["fields"]["lines[0].qty"]
    assert ReceivingRecord.objects.count() == 0
    assert FifoLayer.objects.filter(product=good).count() == 0
    assert StockMovement.objects.filter(product=good).count() == 0
    good.refresh_from_db()
    assert good.on_hand_qty == Decimal("0.000"), "a failed post never touches on-hand"

    later = api.post(
        "/api/receivings",
        {
            "supplier": supplier.pk,
            "lines": [
                {"product": good.pk, "qty": "1", "unit_cost": "2.50", "retail_price": "4.00"},
                {"product": good.pk, "qty": "1", "unit_cost": "-0.01", "retail_price": "4.00"},
            ],
        },
        format="json",
    )

    assert later.status_code == 400, later.content
    assert set(later.json()["error"]["fields"]) == {"lines[1].unit_cost"}, later.json()
    assert ReceivingRecord.objects.count() == 0


def test_a_failed_receiving_post_addresses_a_header_error_at_the_header_field():
    """§9 "Receive layout" (server half): a header mistake is a field error on the header,
    not a bare message, so the form can put the error next to the supplier combobox.
    """
    api = signed_in(make_manager())

    response = api.post(
        "/api/receivings",
        {
            "supplier": "",
            "lines": [
                {"product": make_product().pk, "qty": "1", "unit_cost": "1", "retail_price": "2"},
            ],
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert "supplier" in error["fields"], error
    assert ReceivingRecord.objects.count() == 0
