"""The customers §6 acceptance table, row by row, mapped to the test that proves it.

Every row is quoted in the docstring of the test that owns it. The map below records where
each row is proved — verified against the named files, not assumed.

- Balance floor/ceiling — `test_charge_account_refuses_above_available_credit_and_writes_nothing`
  and `test_charge_account_accepts_the_exact_ceiling_and_a_number_text_instead_of_a_sale`
  (credit); the database CHECK is proved by `test_the_database_refuses_a_balance_below_zero_or_
  above_the_limit` (credit) and `test_the_balance_check_refuses_a_negative_or_over_limit_balance`
  (model).
- Archive with balance — `test_archive_refuses_with_the_prds_exact_message_while_a_balance_is_
  outstanding` and `test_archive_refuses_the_flagged_owner_and_allows_zero_balance_customers`
  (services); the exact sentence is asserted verbatim.
- Single owner — `test_set_owner_refuses_a_second_owner_and_names_the_current_one` and
  `test_set_owner_enables_the_credit_profile_in_the_same_transaction` (services); the concurrent
  race is `test_two_concurrent_owner_attempts_leave_exactly_one_owner` (concurrency).
- Payment — `test_record_payment_takes_pay_000001_from_the_shared_sequence` (PAY-000001, balance
  after exact), `test_payment_amount_must_be_positive_and_may_not_exceed_the_balance`,
  `test_a_cashier_can_pay_by_cash_or_card_but_not_by_cheque` (credit); at the wire,
  `test_a_payment_is_bounded_by_the_balance_and_the_method` (API) refuses > balance with 422,
  ≤ 0 with 400 and a cashier's cheque with 403. Immutability is
  `test_a_written_payment_cannot_be_saved_again_or_deleted` (model).
- Credit release — `test_release_credit_caps_at_the_outstanding_balance` (balance 30,
  reversal 50 → credited 30, remainder 20) and the zero/partial companions (credit).
- Initial balance — `test_create_accepts_an_initial_balance_only_inside_the_limit_and_stamps_it`
  and `test_update_never_writes_the_balance_the_stamp_or_the_owner_flag` (services).
- Concurrency — `test_two_payments_on_one_customer_serialise` and
  `test_two_concurrent_charges_cannot_both_pass_the_limit` (concurrency, two real connections).
- Authority — `test_a_cashier_reads_every_screen_and_records_a_payment` and
  `test_manager_and_admin_do_everything` (API), plus the service-layer refusals
  (`test_a_cashier_cannot_edit_a_customer`, `test_a_cashier_cannot_set_or_clear_the_owner_flag`).
- Owner panel — `test_the_owner_panel_renders_contributions_and_settlements` and
  `test_a_non_owner_reads_an_empty_owner_panel` (API); the settled rows are
  `test_the_owner_panel_reads_see_the_settled_rows` (settlement); settlement is manager/admin
  only at the wire (the role matrix's 403 on settle) and at the service
  (`test_a_cashier_cannot_settle`).
- Settlement — `test_a_partial_settlement_reduces_both_sides`,
  `test_an_over_balance_settlement_is_refused_with_neither_side_moved`,
  `test_a_replayed_settlement_key_answers_the_first_application` (settlement). This file adds
  what no single-connection service test proves: a replayed key answered through the route.
- Cash payments for close — `test_cash_payments_in_session_counts_only_cash_inside_the_window`
  and `test_cash_payments_in_session_is_a_half_open_window` (settlement).
- Coupling — `test_the_service_module_imports_no_other_apps_models` (AST),
  `test_cross_app_service_reads_are_function_local` (module-level AST) and
  `test_importing_the_service_in_a_clean_interpreter_imports_no_other_app` (subprocess)
  (services); the inventory settlement call is a function-local import, asserted there.

PRD rows the §6 table does not name:

- the duplicate-name warning is non-blocking and create-anyway works —
  `test_create_warns_about_a_duplicate_normalised_name_without_refusing_it` (services) and
  `test_a_duplicate_name_is_a_warning_not_a_refusal` (API);
- disabling credit at a zero balance clears the stored limit, and re-enabling prefills the
  current global default — `test_disabling_at_zero_clears_the_limit_and_re_enabling_prefills_
  the_current_default` (services);
- clearing the owner flag is refused while an unapplied contribution remainder exists —
  `test_clear_owner_refuses_while_a_contribution_remainder_is_unapplied` (services);
- payments answer `cash_payments_in_session` for close — the settlement file's two
  `cash_payments_in_session` tests above.

What this file itself proves: the settlement row's replayed key at the wire — the route, not
just the service — answers the first application and moves neither side a second time.

Deferred, named rather than dropped (a criterion with no test here is a test owned elsewhere):

- `GET /api/customers/{id}/purchases` — waits on `sales.services` (spec §4);
- the §5 screens — wait on the SPA build; there is no `web/` tree yet.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eixnpos.apps.inventory.models import SettlementApplication
from eixnpos.apps.users.models import Role
from tests.test_customers_api import (
    call,
    make_contribution,
    make_credit_customer,
    make_user,
    signed_in,
)

pytestmark = pytest.mark.django_db


def test_a_replayed_settlement_key_at_the_route_answers_the_first_application():
    """§6 Settlement — a replayed key, sent through `POST /api/contributions/{id}/settle`,
    answers the first application: 200 with the same application, one row, one movement."""
    manager = make_user(Role.MANAGER.value)
    owner = make_credit_customer("OWNER", balance="500.00")
    contribution = make_contribution(manager, "500.00")
    api = signed_in(manager)
    path = f"/api/contributions/{contribution.pk}/settle"

    first = call(api, "POST", path, {"amount": "30.00"}, key="route-settle-once")
    assert first.status_code == 200, first.content
    second = call(api, "POST", path, {"amount": "30.00"}, key="route-settle-once")

    assert second.status_code == 200, second.content
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["amount"] == "30.00"
    assert SettlementApplication.objects.count() == 1

    owner.refresh_from_db()
    contribution.refresh_from_db()
    assert owner.credit_balance == Decimal("470.00"), "the replay moved nothing a second time"
    assert contribution.remaining == Decimal("470.00")


def test_a_settlement_key_reused_with_a_different_body_is_refused_at_the_route():
    """§6 Settlement — the replay contract holds at the wire: a different body under a used
    key is the stable 409, and neither side moves."""
    manager = make_user(Role.MANAGER.value)
    owner = make_credit_customer("OWNER", balance="500.00")
    contribution = make_contribution(manager, "500.00")
    api = signed_in(manager)
    path = f"/api/contributions/{contribution.pk}/settle"

    first = call(api, "POST", path, {"amount": "30.00"}, key="route-settle-dup")
    assert first.status_code == 200, first.content

    replayed = call(api, "POST", path, {"amount": "10.00"}, key="route-settle-dup")

    assert replayed.status_code == 409
    assert replayed.json()["error"]["code"] == "idempotency_key_reused"

    owner.refresh_from_db()
    contribution.refresh_from_db()
    assert owner.credit_balance == Decimal("470.00")
    assert contribution.remaining == Decimal("470.00")
    assert SettlementApplication.objects.count() == 1
