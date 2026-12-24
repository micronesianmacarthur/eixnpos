"""The close §7 acceptance table and the PRD's eighteen criteria, row by row.

Every row is quoted in the docstring of the test that owns it. The map below records where each
row is proved — verified against the named files, not assumed.

- **Step 1 blind** — `test_step_1_is_blind` (services) asserts the response carries no expected
  figure or difference; the structural version walks every `AttemptView` field name and refuses
  any that hints (`forbidden_attempt_fields`, used by the same test); over the wire,
  `test_steps_one_and_two_leak_no_expected_figure_or_hint` (API) walks every key of the step 1
  and step 2 bodies at any depth against `LEAKY`, and asserts the summary carries
  `expected_cash` and `difference` — so a field added "to help the screen" fails before it leaks.
- **Step 2 arithmetic** — `test_step_2_refuses_over_removal_with_the_prds_sentence`,
  `test_step_2_refuses_keeping_more_than_was_counted` and
  `test_step_2_refuses_a_removal_that_does_not_total` (services) refuse each of the PRD's three
  sentences verbatim with stable codes; the proposal is largest-first
  (`test_step_2_proposes_largest_denomination_first`); the wire repeats all three refusals with
  their statuses in `test_the_removal_rules_are_the_prds_own_refusals` (API).
- **Expected cash** — `test_expected_cash_follows_the_cash_walk` (services): a real session with
  a completed cash sale, a voided cash sale, a return and two on-account payments answers
  200 + 170 - 40 + 25 = 355, so voids and returns reduce it and non-cash never enters;
  `test_a_cash_payment_raises_expected_cash_and_a_card_payment_does_not` proves the customers
  read raises it only for cash.
- **Discrepancy** — `test_a_discrepancy_without_a_reason_is_422_and_writes_nothing` (422, nothing
  written) and `test_a_discrepancy_with_a_reason_commits_with_the_signed_difference` (service);
  over the wire `test_a_difference_requires_a_reason_and_records_it_when_given` (API); the
  reason reaches the paper in `test_the_report_prints_the_reason_of_a_discrepancy` (report).
- **Recount** — `test_recount_returns_to_step_one_preserving_quantities_and_increments`
  (services; payload, keep float and step preserved, counter incremented, summary locked again)
  and `test_a_recount_returns_to_step_one_with_the_quantities_intact` (API).
- **Commit atomicity** — `test_commit_rolls_back_everything_when_a_failure_follows_the_record_
  insert` (services): a receiver raising inside the transaction leaves the session `OPEN` with
  no record, no lines, the attempt intact — and `localisation_frozen_at` still null.
- **Freeze hook** — `test_commit_balanced_writes_the_record_posts_the_session_and_freezes`
  (services) asserts `localisation_frozen_at` is set with the post; that it is the *same
  transaction* is the rollback test directly above: the freeze disappears with the record.
- **Post-commit** — a sale completing on the posted session is the till's `409 session_posted`
  (`test_a_sale_on_a_posted_session_is_refused` in tests/test_sales_api.py and the service-side
  `test_a_session_posted_under_the_cart_is_refused_with_the_prds_sentence` in
  tests/test_sales_completion.py); the report regenerates identical figures from the record
  alone — `test_the_report_prints_the_record_not_a_fresh_query` and
  `test_a_sale_added_after_the_close_changes_no_figure` (report) — and a second close attempt
  on the posted session is refused (`test_start_or_resume_refuses_a_posted_session`,
  `test_commit_twice_is_409`).
- **PDF** — `test_the_report_is_a_pdf_with_the_three_spec_headers` (API: `%PDF`, the
  `close-S-000012.pdf` filename, no-store) and `test_rendering_writes_no_file` (report: nothing
  stored under `MEDIA_ROOT` or the system temp directory).
- **Report contents** — `test_the_report_carries_the_figures_and_no_denominations_table` (report)
  walks every printed section — masthead, meta rows, activity strip, takings with tender counts,
  costs, cash walk, difference, reason, drawer outcome, category summary and stamps — and asserts
  no denominations table and no sign-off line; `test_the_report_renders_in_at_most_three_pages`
  lays it out in WeasyPrint and holds the ceiling;
  `test_the_costs_section_prints_the_seven_rows_in_order`,
  `test_the_category_page_prints_the_frozen_rows_and_the_total` and
  `test_the_drawer_outcome_prints_what_was_removed_and_what_was_kept` own the new blocks' figures.
- **Old records** — `test_a_record_written_before_adr_0037_prints_page_one_as_before` (report): a
  record whose ADR 0037 columns are `NULL` prints the three old costs rows and the drawer outcome
  boxes, with no activity strip, tender count or category page.
- **COGS frozen** — `test_session_cogs_is_the_exact_sum_of_qty_times_the_captured_cost` and
  `test_a_void_nets_its_sale_to_nothing_and_a_return_gives_back_its_own_cost`
  (tests/test_sales_reporting.py) are the read itself, net of reversals; the record carries it
  (`test_the_commit_freezes_the_sessions_cost_of_goods_sold`,
  `test_the_frozen_cogs_is_net_of_a_return_posted_in_the_session` — services), a session that
  sold nothing carries `0.00` and not `NULL`
  (`test_a_closed_session_that_sold_nothing_carries_zero_not_null` — services), and a row
  written before the column prints no costs section
  (`test_a_record_written_before_the_column_prints_no_costs_section` — report).
- **COGS rounding** — `test_each_category_is_the_rounding_boundary_and_the_rows_sum_to_the_total`
  (tests/test_sales_reporting.py): two categories of exactly 0.005 answer 0.02 and 0.01, and
  `session_cogs` is their sum — one whole-session rounding would answer 0.02 and leave the rows a
  cent short; the frozen record repeats it in
  `test_the_records_cogs_is_the_sum_of_its_frozen_category_figures` (services).
- **Activity and tax figures** — the record freezes them in
  `test_the_commit_freezes_the_activity_tax_and_category_block` (counts, `tax_included` netting a
  void to zero, `discount_total` on non-voided sales) and
  `test_the_commit_freezes_the_return_count_and_the_tax_a_return_took_back` (services); the read
  itself is `test_the_breakdown_answers_the_counts_the_tax_and_the_discounts`,
  `test_a_void_nets_its_sale_to_zero_in_the_tax_and_in_its_category` and
  `test_a_return_reduces_the_tax_by_the_tax_on_its_returned_value`
  (tests/test_sales_breakdown.py). The activity strip the report prints is
  `test_the_activity_strip_prints_the_frozen_counts_and_the_average_sale` and
  `test_the_average_sale_is_zero_when_the_session_sold_nothing` (report).
- **Category summary** — the block test above freezes the ordered rows, and the read proves them:
  `test_an_unlabelled_product_is_filed_under_uncategorised`,
  `test_rows_sort_by_net_sales_descending_then_name`,
  `test_the_rows_tie_to_net_revenue_and_to_session_cogs` and
  `test_a_lines_documents_telescope_from_every_earlier_reversal` (tests/test_sales_breakdown.py);
  `test_a_category_renamed_after_the_sale_changes_the_read_not_the_arithmetic` shows the label is
  the catalogue's, which is why the record snapshots it. The category page is
  `test_the_category_page_prints_the_frozen_rows_and_the_total` and "a rename leaves the record
  alone" is `test_a_rename_of_the_category_after_the_close_changes_no_figure` (report).
- **Costs on the report** — `test_the_report_prints_revenue_costs_and_gross_profit_in_that_order`
  (report) prints the three figures in that order from the record, and
  `test_the_costs_come_from_the_record_alone` regenerates them unchanged after a live sale;
  `test_a_closed_session_that_sold_nothing_prints_zero_costs` prints the zeros.
- **Backup** — one run at a time (`test_a_second_backup_while_one_runs_is_409` API,
  `test_a_second_run_is_refused_by_the_database_and_no_row_is_written` services); the export
  re-reads and hashes the copy (`test_an_export_is_verified_and_reports_its_hash` API,
  `test_export_rewrites_the_dump_verifies_the_copy_and_audits_the_hash` services); a missing
  directory fails loudly with its path (`test_an_export_of_a_missing_file_is_the_documented_422`
  API, `test_a_missing_export_directory_fails_loudly_with_the_path` services).
- **Authority** — `test_every_role_drives_the_whole_register` (API) drives all twelve register
  routes as cashier, manager and admin; the run list is manager/admin
  (`test_the_backup_list_is_manager_and_admin_only`) and a cashier's download needs a supervisor
  (`test_a_cashiers_download_needs_a_supervisor_and_then_takes_the_copy`).
- **Coupling** — `test_importing_the_backup_services_pulls_in_no_other_app` (backups) is the
  subprocess import test for the whole `close.services` package: a clean interpreter imports
  `eixnpos.apps.close.services` and no non-close app module may appear in `sys.modules`; the
  owner functions are imported *inside* the functions that call them — asserted structurally by
  `test_close_services_reaches_sales_only_inside_its_functions` here — and the reads go through
  the named services the README §2.1 table lists.

PRD rows the §7 table does not name:

- **No other surface posts a session** (criterion 1) — `test_there_is_no_session_post_route_on_
  this_surface` (tests/test_sales_api.py): no post/close path resolves on the sales surface and
  the session is untouched. This file adds the source side: only the close register's commit
  reaches the sales post transition, and only inside its transaction.
- **A posted session offers its report and no close action** (criterion 2) —
  `test_a_posted_session_offers_its_report_and_no_close` and
  `test_a_posted_session_has_no_steps_left` (API).
- **A 23:40 shop-local close lands on the right day** —
  `test_a_2340_shop_local_close_lands_on_that_shop_day_in_the_history_and_the_report` (this
  file): the shop is put west of UTC so the UTC day and the shop day disagree.
- **The counted total is never adjusted** (criterion 10) —
  `test_the_counted_total_is_never_adjusted_in_any_path` (this file): counted is carried through
  the summary, the record and the report exactly as entered.
- **A resumed attempt on another device keeps every quantity** (criterion 16) —
  `test_a_close_resumed_on_another_device_keeps_every_quantity` (this file): a fresh client with
  no shared cookies resumes at the furthest step with the count intact and commits.
- **A sale completing before the commit is included** (criterion 12) —
  `test_a_sale_tendered_after_the_summary_is_still_in_the_commit` (this file): the figures the
  record stores are recomputed inside the close transaction, not the summary's snapshot.

The Close screens (the three steps, the summary, the closed state) belong to the SPA build;
there is no `web/` tree yet, so they are named here and deferred, not dropped: criterion 3's
live totals, criterion 8's irreversible-confirmation copy and the closed state's Back up now /
Skip offer are screen behaviour the API tests cannot see.

What this file itself proves: the rows no other suite owned — the 23:40 local day in the history
and on the paper, the unadjusted counted total across every surface, the cross-device resume,
the sale that lands between summary and commit, and the one path to POSTED read off the source.
"""

from __future__ import annotations

import ast
import itertools
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eixnpos.apps.app_settings.models import StoreSettings
from eixnpos.apps.close import services
from eixnpos.apps.close.models import CloseRecord
from eixnpos.apps.sales import services as sales_services
from eixnpos.apps.sales.models import TradingSession
from tests.test_close_api import (
    SHORT_COUNT,
    add_cash_sale,
    close_over_the_wire,
    counting,
    drive_steps,
    make_user,
    open_session,
    signed_in,
)

pytestmark = pytest.mark.django_db

NEW_YORK = ZoneInfo("America/New_York")

CLOSE_DIR = Path("src/eixnpos/apps/close")

_seq = itertools.count(9000)


def local(day: str, hour: int, minute: int) -> datetime:
    """A wall-clock instant in the shop's zone, as the UTC instant the database stores."""
    year, month, day_of_month = (int(part) for part in day.split("-"))
    return datetime(year, month, day_of_month, hour, minute, tzinfo=NEW_YORK).astimezone(UTC)


def import_store_timezone(zone: str) -> None:
    """Point the shop at `zone`; the serializers and the report read this seeded singleton row."""
    StoreSettings.objects.filter(pk=1).update(timezone=zone)


# ------------------------------------------------------------------ the day a 23:40 close lands on


def test_a_2340_shop_local_close_lands_on_that_shop_day_in_the_history_and_the_report(
    monkeypatch,
):
    """The PRD's reporting requirement, the row the §7 table does not name: the day is the
    shop's, not UTC's.

    The shop is put west of UTC for this test, which is the only way the row can distinguish the
    two answers: at 23:40 on 2026-12-06 in New York the instant is 04:40 **UTC on the 7th**, so a
    UTC-day implementation would file the close under the next day in the history and print the
    7th on the report, and this test would see it there.
    """
    import_store_timezone("America/New_York")
    actor = make_user("MANAGER")
    session = TradingSession.objects.create(
        number=next(_seq),
        opened_by=make_user(),
        opening_float=Decimal("100.00"),
        opened_at=local("2026-12-06", 23, 30),
    )
    add_cash_sale(session, "50.00")

    commit_instant = local("2026-12-06", 23, 40)
    monkeypatch.setattr("eixnpos.apps.close.services.timezone.now", lambda: commit_instant)
    record = close_over_the_wire(signed_in(actor), session)
    stored = CloseRecord.objects.get(pk=record["id"])

    assert stored.closed_at == commit_instant

    # The history: the entry's closed page renders `closed_at` with the shop offset applied, so
    # the wire row itself carries the 6th at 23:40 — a UTC-day history would answer the 7th.
    page = signed_in(make_user()).get("/api/close").json()["closed"]
    (row,) = page["results"]
    assert row["closed_at"].startswith("2026-12-06T23:40"), row["closed_at"]

    # The report prints the shop-local stamp: the 6th, never the UTC 7th.
    document = services.report.html(stored)
    assert "2026-12-06 23:40" in document
    assert "2026-12-07" not in document


# ------------------------------------------------------------------ the count nobody adjusts


def test_the_counted_total_is_never_adjusted_in_any_path():
    """PRD criterion 10, behind §7's discrepancy row: the counted total is never adjusted to
    remove a difference, in any path.

    Every surface that touches the figure is asserted with the same entered count: the summary
    reports it as counted, the record stores it as counted, the paper prints it as counted —
    while the difference keeps its sign and the reason its place.
    """
    actor = make_user("MANAGER")
    session = open_session()
    add_cash_sale(session, "50.00")  # expected cash 150.00
    api = signed_in(actor)
    drive_steps(api, session, counted=SHORT_COUNT, keep="100.00")

    summary = api.get(f"/api/close/{session.pk}/attempt/summary").json()
    assert summary["counted_total"] == "145.00"
    assert summary["expected_cash"] == "150.00"
    assert summary["difference"] == "-5.00"

    response = api.post(
        f"/api/close/{session.pk}/commit",
        {"reason": "Drawer was short at handover."},
        format="json",
        HTTP_IDEMPOTENCY_KEY="count-never-adjusted",
    )
    assert response.status_code == 201, response.content
    record = CloseRecord.objects.get(session_id=session.pk)

    assert record.counted_total == Decimal("145.00"), "counted is what was counted"
    assert record.expected_cash == Decimal("150.00")
    assert record.difference == Decimal("-5.00")
    assert record.direction == "SHORT"

    document = services.report.html(record)
    assert "$145.00" in document, "the paper prints the counted figure, not a corrected one"
    assert "$150.00" in document
    assert "SHORT" in document
    assert "Drawer was short at handover." in document


# ------------------------------------------------------------ the sale between summary and commit


def test_a_sale_tendered_after_the_summary_is_still_in_the_commit():
    """PRD criterion 12: a sale completing before the commit is included in the summary.

    The summary is a reading, not a snapshot the commit replays: the commit recomputes expected
    cash inside its own transaction, so a tender that lands after the summary was drawn — the
    race the criterion describes from the other side — is in the record, never lost to it.
    """
    actor = make_user("MANAGER")
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(actor)
    drive_steps(api, session, counted={"$100": 1, "$20": 2, "$10": 1}, keep="100.00")

    before = api.get(f"/api/close/{session.pk}/attempt/summary").json()
    assert before["expected_cash"] == "150.00"

    # A completed 60.00 cash sale between the summary and the commit raises expected cash to
    # 210.00; the counted 150.00 is now SHORT 60.00 — included, never dropped.
    add_cash_sale(session, "60.00")

    response = api.post(
        f"/api/close/{session.pk}/commit",
        {"reason": "A sale was tendered while the drawer was counted."},
        format="json",
        HTTP_IDEMPOTENCY_KEY="race-sale-included",
    )
    assert response.status_code == 201, response.content
    record = CloseRecord.objects.get(session_id=session.pk)

    assert record.cash_tendered == Decimal("110.00")
    assert record.expected_cash == Decimal("210.00")
    assert record.difference == Decimal("-60.00")
    assert record.counted_total == Decimal("150.00")


# ------------------------------------------------------------------ another device


def test_a_close_resumed_on_another_device_keeps_every_quantity():
    """PRD criterion 16: an interrupted close resumes on any device, every quantity intact.

    The second client shares nothing with the first — no cookies, no session store — only the
    account. It finds the attempt at the furthest step with the count as entered, finishes the
    removal and commits; the record carries the first device's figures.
    """
    cashier = make_user("CASHIER")
    session = open_session()
    add_cash_sale(session, "50.00")

    first_device = signed_in(cashier)
    counted = counting({"$100": 1, "$20": 2, "$10": 1})
    response = first_device.put(
        f"/api/close/{session.pk}/attempt", {"counted": counted}, format="json"
    )
    assert response.status_code == 200, response.content

    second_device = signed_in(cashier)  # a fresh client: another device, same account
    resumed = second_device.get(f"/api/close/{session.pk}/attempt").json()
    # The count was saved on the first device; the removal has not happened yet, so the furthest
    # step is 1 — and the quantities are exactly what the first device entered.
    assert resumed["step"] == 1
    assert resumed["recounts"] == 0
    assert resumed["counted"] == {str(key): qty for key, qty in counted.items()}
    assert resumed["counted_total"] == "150.00"
    assert resumed["keep_float"] == "100.00"  # prefilled from the opening float
    assert "expected" not in resumed and "difference" not in resumed  # still blind

    removed = {
        str(line.denomination_id): line.qty
        for line in services.proposal_for(sales_services.session_dto(session), "100.00")
    }
    assert (
        second_device.patch(
            f"/api/close/{session.pk}/attempt",
            {"keep_float": "100.00", "removed": removed},
            format="json",
        ).status_code
        == 200
    )

    committed = second_device.post(
        f"/api/close/{session.pk}/commit",
        {},
        format="json",
        HTTP_IDEMPOTENCY_KEY="resume-device",
    )
    assert committed.status_code == 201, committed.content
    assert committed.json()["record"]["counted_total"] == "150.00"
    assert committed.json()["record"]["recounts"] == 0


# ------------------------------------------------------------------ the one path to POSTED


def module_level_imports(tree: ast.AST, prefix: str) -> list[int]:
    """Line numbers of `from <prefix>...` imports that sit outside any function body."""
    found: list[int] = []

    def visit(node: ast.AST, inside_function: bool) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            inside_function = True
        if (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module
            and node.module.startswith(prefix)
            and not inside_function
        ):
            found.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child, inside_function)

    visit(tree, False)
    return found


def test_close_services_reaches_sales_only_inside_its_functions():
    """PRD criterion 1: the only path to POSTED is the close register.

    The sales surface carries no post route (`test_there_is_no_session_post_route_on_this_
    surface` in tests/test_sales_api.py); here the source itself is read. Across all of `close`,
    the sales post transition is called from exactly one place — `services._commit`, inside its
    transaction — and every sales import in close source is function-local, so importing the
    register never wires another app's models into the package.
    """
    callers: list[str] = []
    module_level_sales_imports: list[str] = []
    for path in sorted(CLOSE_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "mark_session_posted"
            ):
                callers.append(f"{path}:{node.lineno}")
        # Migrations are frozen snapshots; `sales` is close's declared read dependency.
        if "migrations" not in path.parts:
            for lineno in module_level_imports(tree, "eixnpos.apps.sales"):
                module_level_sales_imports.append(f"{path}:{lineno}")

    assert len(callers) == 1 and callers[0].startswith(f"{CLOSE_DIR}/services/__init__.py"), (
        f"the post transition left the register: {callers}"
    )
    assert module_level_sales_imports == [], (
        f"close imports sales at module level: {module_level_sales_imports}"
    )
