"""`inventory-adjustments` §9's acceptance table, one row at a time, through the real stack.

The table is the requirement (spec/README §8: a criterion with no test is a missing test, not a
satisfied one). Most rows are already proved by tests that quote them in the parent suites; this
module maps every row to the test that proves it — verified by reading each test, not assumed —
and closes the gaps itself, so an unproved row would be visible here rather than silently
satisfied. The rows the mapping names are quoted in the proving test's docstring.

Row → proving test:

- Start scope — `test_inventory_adjustments_services.py::test_start_seeds_the_scope_it_was_given`
  (ALL seeds every active stocked product and excludes the archived and the non-stock one;
  CATEGORY seeds only that category; NONE seeds nothing) and at the wire
  `test_inventory_adjustments_api.py::test_start_seeds_the_scope_it_was_given_and_a_second_start_is_409_naming_it`
  (the gift card and the archived product are absent from the wire payload).
- One open sheet — services `…::test_a_second_start_is_refused_naming_the_open_sheet`, the wire
  second-start 409 naming the open sheet, and
  `test_inventory_adjustments_concurrency.py::test_two_concurrent_starts_leave_exactly_one_open_sheet`
  (two simultaneous starts on two connections: exactly one wins, the loser names the winner).
- Authority — services `…::test_authority_is_enforced_in_the_service_not_only_the_view` and the
  wire `…::test_a_cashier_cannot_start_preview_post_or_cancel_but_counts_and_resets` (403 on
  start/preview/post/cancel, including a malformed body refused before it is parsed; count and
  reset 200), plus `…::test_an_archived_or_signed_out_account_cannot_count`.
- Open sheet is inert — services `…::test_counting_an_open_sheet_changes_no_stock_figure`
  (on-hand, FIFO valuation, low stock, the ledger and the layer unchanged through count and
  reset). The dashboard half of the row is deferred: the dashboard app is not built (spec/README
  layout), so there is no dashboard figure to keep unchanged yet.
- Blind payload — services `…::test_the_open_sheet_read_omits_the_blind_figures` and the wire
  `…::test_an_open_sheet_is_blind_for_every_role_and_shows_coverage_counts_only` (no
  `expected_qty`, `difference_qty` or `unit_cost` on the detail or the list row, for cashier,
  manager and admin; the preview is the one reveal, manager-only).
- Expected snapshot — services
  `…::test_expected_is_captured_on_the_first_count_and_kept_on_a_re_save` (the first
  measurement survives a later edit and a sale that moved on-hand underneath the sheet;
  `reset` clears it and the next count re-measures at the new on-hand). The 10:00/14:00 wording
  of the row is proved by the sale standing in for the clock: what must be kept is the
  measurement, not a wall-clock label.
- Measured difference — services
  `…::test_post_applies_the_measured_difference_not_the_counted_quantity`
  (counted 9 against 12, three sales in between, post ⇒ on-hand 6; the three sale movements are
  untouched and on-hand still equals the ledger's sum).
- Refusal — services `…::test_post_refuses_a_difference_larger_than_the_stock_on_hand` and the
  wire `…::test_a_blocked_post_is_422_against_its_rows_and_leaves_the_sheet_open` (422 listing
  the line with its counted quantity and current on-hand; sheet still `OPEN`, no movement, no
  number consumed), plus services `…::test_a_blocker_on_one_line_names_every_blocked_line`.
- Cost — services `…::test_preview_prefills_the_newest_layer_and_the_stored_cost_is_the_one_typed`
  (the hint is the newest remaining layer's cost, the layer uses the typed cost) and the wire
  `…::test_a_gain_needs_the_cost_the_manager_states_and_a_missing_one_blocks` (a costless gain
  cannot post; the sheet stays `OPEN`).
- Opening-stock boundary — services
  `…::test_a_gain_on_a_product_with_no_layers_asks_for_opening_stock`
  and the wire `…::test_a_gain_on_a_product_with_no_layers_is_refused_toward_opening_stock`
  (422 `opening_stock_required` naming Opening Stock).
- Cause — services `…::test_the_sheet_default_is_inherited_and_may_be_overridden`,
  `…::test_a_missing_cause_blocks_the_post`, `…::test_a_leaving_cause_cannot_explain_a_gain`
  (BROKEN on a gain blocks; COUNT ERROR may go either way) and
  `…::test_a_zero_difference_line_carries_no_cause`.
- Posted document — services
  `…::test_a_posted_document_keeps_every_line_and_moves_only_the_differences`
  (every line appears, `NOT COUNTED` included; zero-difference and not-counted lines add no
  movement) and, for the wire shape the screen renders, this module's
  `test_the_posted_wire_document_carries_every_line_and_moves_only_the_differences` below.
- Movement shape — services `…::test_a_loss_spanning_two_layers_writes_one_movement_per_layer`
  (two movements, both `source_type = ADJUSTMENT` with the document's id) and, for the second
  layer of the row — what a reader of the ledger actually sees — this module's
  `test_a_two_layer_loss_reads_as_two_movements_in_the_product_ledger` below.
- Immutability — services
  `…::test_a_posted_document_cannot_be_counted_reset_cancelled_or_posted_again`,
  the wire `…::test_a_posted_document_is_readable_by_every_role_and_immutable` (no edit or
  delete route, re-post and re-count 409) and the admin half in
  `test_inventory_adjustments_model.py::test_both_models_are_registered_read_only_in_the_admin`
  (add/change/delete all refuse; every field read-only), with the model refusing save/delete
  again in `…::test_a_posted_adjustment_refuses_save_and_delete`.
- Numbering — services `…::test_numbering_is_gapless_across_a_cancelled_sheet` (first post
  `ADJ-000001`; a cancelled sheet consumes no number) and
  `test_inventory_adjustments_concurrency.py::test_two_concurrent_posts_of_one_sheet_issue_one_number`.
  "Concurrent posts get distinct numbers" collapses to that test: the one-open-sheet rule
  (proven above) means two different sheets can never be open at once, so the only posts that
  can race are two posts of the same sheet, and those must consume exactly one number — which
  is the distinctness the row asks for.
- Cancel — services `…::test_cancel_keeps_the_lines_posts_nothing_and_is_final` and the wire
  `…::test_cancelling_keeps_the_lines_final_and_out_of_the_report` (manager-only; lines kept;
  final; excluded from the report).
- Report — services `…::test_the_report_sums_by_cause_over_the_filtered_period` (summary by
  cause equals the sum of its lines; an open and a cancelled sheet appear nowhere) and the wire
  `…::test_the_report_publishes_its_summary_and_line_shape_and_filters`; the 23:40 local post
  is `…::test_a_late_evening_post_lands_in_its_local_day` (a 2026-12-10T04:40Z post filed under
  the New York day of the 9th).
- Idempotency — services
  `…::test_a_replayed_post_returns_the_first_document_and_writes_no_second_movement`
  and `…::test_the_post_idempotency_key_cannot_be_reused_for_a_different_document`, and at the
  wire the replay inside
  `…::test_posting_reveals_the_figures_writes_one_movement_per_layer_and_replays_once`.
- Concurrency —
  `test_inventory_adjustments_concurrency.py::test_a_sale_and_a_post_serialise_and_neither_leaves_stock_negative`
  (one writer wins, `on_hand_qty` never negative, and the loser leaves the sheet `OPEN` with no
  movement and no number consumed).
- Coupling — services
  `…::test_importing_adjustments_in_a_clean_interpreter_imports_no_other_apps_models`
  (a real subprocess), `…::test_adjustments_imports_only_its_own_services_and_the_kernel` and
  the report reading `POSTED` rows only, pinned inside
  `…::test_the_report_sums_by_cause_over_the_filtered_period` and
  `…::test_cancel_keeps_the_lines_posts_nothing_and_is_final`.

Deferred to the SPA build (no `web/` tree exists; the screens land with `frontend.md`): every
§8 screen — the open sheet (add products, counted quantities, causes, notes, reset, blind
payload) and the variance report screen (summary strip, line list, cause rows, date range) —
and the dashboard half of the "Open sheet is inert" row until the dashboard app exists.
"""

from __future__ import annotations

from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory.models import (
    FifoLayer,
    Product,
    Source,
    StockMovement,
)
from eixnpos.apps.users.models import Role, User
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
PRODUCT_SEQUENCE = count(1)


@pytest.fixture(autouse=True)
def adjustment_sequence():
    """The `adjustment` counter at zero, so the numbers here are the ones the tests drew."""
    NumberSequence.objects.update_or_create(name="adjustment", defaults={"next_value": 0})


def make_user(role: str) -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"adjacc{number}",
        display_name=f"ACCEPTANCE ADJUSTER {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def make_product(name: str, **overrides) -> Product:
    values = {
        "sku": f"adj-acc-{next(PRODUCT_SEQUENCE):04d}",
        "name": name,
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
        "cost_price": "1.00",
        "retail_price": "2.00",
    }
    values.update(overrides)
    return Product.objects.create(**values)


def stocked(name: str, qty: str, cost: str = "1.00", **overrides) -> Product:
    """A stocked product backed by one layer, so a count against it can post."""
    product = make_product(name, on_hand_qty=qty, **overrides)
    FifoLayer.objects.create(
        product=product,
        qty_received=qty,
        qty_remaining=qty,
        unit_cost=cost,
        source_type=Source.RECEIVE,
    )
    return product


def count_line(api: APIClient, adjustment_id: int, product: Product, qty: str, **extra):
    """One count on the open sheet, the way the sheet's table submits it."""
    payload = {"product_id": product.pk, "counted_qty": qty}
    payload.update(extra)
    return api.post(f"/api/adjustments/{adjustment_id}/lines", payload, format="json")


def post(api: APIClient, adjustment_id: int):
    response = api.post(f"/api/adjustments/{adjustment_id}/post", {}, format="json")
    assert response.status_code == 200, response.content
    return response


def line_of(response, product: Product) -> dict:
    return next(row for row in response.json()["lines"] if row["product_id"] == product.pk)


def test_the_posted_wire_document_carries_every_line_and_moves_only_the_differences():
    """§9 "Posted document": every sheet line appears on the posted wire payload, `NOT COUNTED`
    included, and a zero-difference line and a not-counted line add no movement — read through
    the same GET the document screen will open, not through the ORM alone.
    """
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    matched = stocked("MATCHED", "5.000")
    differing = stocked("LOST", "5.000")
    skipped = stocked("SKIPPED", "5.000")

    sheet = api.post(
        "/api/adjustments",
        {"scope": {"kind": "ALL"}, "default_cause": "MISSING"},
        format="json",
    )
    assert sheet.status_code == 201, sheet.content
    adjustment_id = sheet.json()["adjustment"]["id"]
    assert count_line(api, adjustment_id, matched, "5").status_code == 200
    assert count_line(api, adjustment_id, differing, "3").status_code == 200

    detail = api.get(f"/api/adjustments/{adjustment_id}")
    assert detail.status_code == 200
    payload = detail.json()
    lines = {row["product_id"]: row for row in payload["lines"]}
    assert set(lines) == {matched.pk, differing.pk, skipped.pk}
    assert lines[skipped.pk]["state"] == "NOT_COUNTED"
    assert lines[skipped.pk]["counted_qty"] is None
    assert "difference_qty" not in lines[matched.pk], "the open sheet stays blind"
    assert "difference_qty" not in lines[differing.pk], "blind means absent, not null"
    assert payload["adjustment"]["not_counted"] == 1

    posted = post(api, adjustment_id)
    posted_lines = {row["product_id"]: row for row in posted.json()["lines"]}
    assert posted_lines[skipped.pk]["state"] == "NOT_COUNTED"
    assert posted_lines[skipped.pk]["counted_qty"] is None
    assert posted_lines[skipped.pk]["difference_qty"] is None
    assert posted_lines[skipped.pk]["expected_qty"] is None, "a line never counted has no snapshot"
    assert posted_lines[matched.pk]["difference_qty"] == "0.000"
    assert posted_lines[differing.pk]["difference_qty"] == "-2.000"
    assert posted.json()["adjustment"]["reference"] == "ADJ-000001"

    assert StockMovement.objects.filter(source_type=Source.ADJUSTMENT).count() == 1
    movement = StockMovement.objects.get(source_type=Source.ADJUSTMENT)
    assert movement.product_id == differing.pk
    assert movement.qty_delta == -2
    for product in (matched, skipped):
        product.refresh_from_db()
        assert product.on_hand_qty == 5, f"{product.name} was counted without a difference"


def test_a_two_layer_loss_reads_as_one_line_with_two_movements_in_the_product_ledger():
    """§9 "Movement grouping": a loss spanning two layers is one document line at `-8`, and the
    two layers it took are its nested movements — both `source_type = ADJUSTMENT` with the
    document's id — read through the product ledger route the shop will actually open.
    """
    manager = make_user(Role.MANAGER.value)
    api = signed_in(manager)
    product = make_product("TWO LAYER OIL", on_hand_qty="15.000")
    for qty, cost in (("5.000", "1.00"), ("10.000", "2.50")):
        FifoLayer.objects.create(
            product=product,
            qty_received=qty,
            qty_remaining=qty,
            unit_cost=cost,
            source_type=Source.RECEIVE,
        )

    sheet = api.post(
        "/api/adjustments",
        {"scope": {"kind": "NONE"}, "default_cause": "MISSING"},
        format="json",
    )
    adjustment_id = sheet.json()["adjustment"]["id"]
    counted = count_line(api, adjustment_id, product, "7", note="case fell")
    assert counted.status_code == 200, counted.content

    posted = post(api, adjustment_id)
    document_id = posted.json()["adjustment"]["id"]

    ledger = api.get(f"/api/products/{product.pk}/movements")
    assert ledger.status_code == 200, ledger.content
    rows = [row for row in ledger.json()["results"] if row["source_type"] == "ADJUSTMENT"]
    assert len(rows) == 1, "one row per source document, not one per FIFO layer"
    document = rows[0]
    # Two costs, so the document has no single unit cost: the screen prints "mixed".
    assert (document["qty_delta"], document["unit_cost"]) == ("-8.000", None)
    assert document["source_id"] == document_id
    assert document["operator_id"] == manager.pk
    assert document["note"] == "MISSING — CASE FELL"
    assert document["on_hand_after"] == "7.000"
    assert [(layer["qty_delta"], layer["unit_cost"]) for layer in document["movements"]] == [
        ("-5.000", "1.00"),  # the older layer is consumed first (§3 FIFO)
        ("-3.000", "2.50"),
    ]
    assert [layer["on_hand_after"] for layer in document["movements"]] == ["10.000", "7.000"]
    product.refresh_from_db()
    assert product.on_hand_qty == 7
