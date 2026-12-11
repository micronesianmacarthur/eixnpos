"""The register's `/api` surface, end to end: every route of close spec §3-§6 and every role.

The card's acceptance notes are the test names below:

- **the role matrix** — cashier, manager and admin each drive the whole register (entry, prefill,
  detail, the three steps, commit, report, history) and each may trigger a backup; the backup list
  is manager/admin; a cashier's copy is the approval rule. One parametrized test per matrix so a
  new role or a new route is a failing test rather than a guess.
- **the blind count** — steps 1 and 2 are asserted by *body shape*, not by one spot check: every
  key in the PUT and PATCH responses is walked and none may name the expected figure, the
  difference or a direction, while the summary is proved to carry them (or the assertion would be
  vacuous).
- **a second commit is 409** — a new submission on a posted session is the service's refusal, and
  a retried `Idempotency-Key` returns the first record instead.
- **the PDF headers** are exactly `application/pdf`, the inline `close-S-000012.pdf` and
  `no-store`; a session that has not closed has no report.

Backups are exercised without a MySQL client: the run's row and its file are the surface, so a
finished run is written directly, and starting a run patches the command spawn the same way
`test_close_backups.py` does. Nothing here runs `mysqldump`.
"""

from __future__ import annotations

import hashlib
import itertools
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.close import errors, services
from eixnpos.apps.close.models import (
    BackupRun,
    BackupStatus,
    CloseAttempt,
    CloseRecord,
    Denomination,
    Direction,
)
from eixnpos.apps.close.services import backups
from eixnpos.apps.sales import services as sales_services
from eixnpos.apps.sales.models import (
    Sale,
    SaleState,
    TenderLine,
    TenderMethod,
    TradingSession,
)
from eixnpos.apps.users.services import pin_fingerprint

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1)
_pins = itertools.count(7000)

ROLES = ("CASHIER", "MANAGER", "ADMIN")

MONEY = re.compile(r"^-?\d+\.\d{2}$")

#: 1 x $100 + 2 x $20 + 1 x $10 = 150.00 — the fixture's expected cash (float 100 + a 50 sale).
BALANCED_COUNT = {"$100": 1, "$20": 2, "$10": 1}

#: 1 x $100 + 2 x $20 + 1 x $5 = 145.00, against the same 150.00: SHORT 5.00.
SHORT_COUNT = {"$100": 1, "$20": 2, "$5": 1}

DUMP_TEXT = "-- MySQL dump 10.13\nCREATE TABLE `sale` (id bigint);\n"
DUMP_BYTES = DUMP_TEXT.encode()


# ------------------------------------------------------------------------------------ fixtures


def make_user(role: str = "CASHIER") -> User:
    """An account with a real PIN hash, so an approval can be given by it when a test needs one."""
    number = next(_seq)
    pin = str(next(_pins))
    user = User.objects.create(
        username=f"register{number}",
        display_name=f"REGISTER {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password(pin),
        pin_fingerprint=pin_fingerprint(pin),
        is_staff=role == "ADMIN",
        is_superuser=role == "ADMIN",
    )
    user.pin = pin
    return user


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def open_session(opening_float: str = "100.00") -> TradingSession:
    return TradingSession.objects.create(
        number=next(_seq),
        opened_by=make_user(),
        opening_float=Decimal(opening_float),
        opened_at=datetime(2026, 12, 11, 1, 30, tzinfo=UTC),
    )


def denomination(label: str) -> Denomination:
    return Denomination.objects.get(label=label)


def counting(quantities: dict[str, int]) -> dict[int, int]:
    """`{"$20": 3}` → `{denomination_id: 3}`, the shape the sheet posts."""
    return {denomination(label).pk: qty for label, qty in quantities.items()}


def add_cash_sale(session: TradingSession, amount: str) -> Sale:
    value = Decimal(amount)
    sale = Sale.objects.create(
        number=next(_seq),
        session=session,
        cashier=make_user(),
        state=SaleState.COMPLETED,
        subtotal=value,
        discount_total=Decimal("0.00"),
        tax_total=Decimal("0.00"),
        total=value,
    )
    TenderLine.objects.create(
        sale=sale,
        method=TenderMethod.CASH,
        amount=value,
        cashier=sale.cashier,
        change_due=Decimal("0.00"),
    )
    return sale


def drive_steps(
    api: APIClient,
    session: TradingSession,
    *,
    counted: dict[str, int] | None = None,
    keep: str = "100.00",
) -> None:
    """Steps 1 and 2 over the wire: the counted sheet, then the proposal's removal."""
    counted_body = counting(counted or BALANCED_COUNT)
    assert (
        api.put(
            f"/api/close/{session.pk}/attempt", {"counted": counted_body}, format="json"
        ).status_code
        == 200
    )
    proposal = services.proposal_for(sales_services.session_dto(session), keep)
    removed = {str(line.denomination_id): line.qty for line in proposal}
    assert (
        api.patch(
            f"/api/close/{session.pk}/attempt",
            {"keep_float": keep, "removed": removed},
            format="json",
        ).status_code
        == 200
    )


def close_over_the_wire(
    api: APIClient,
    session: TradingSession,
    *,
    counted: dict[str, int] | None = None,
    keep: str = "100.00",
    reason: str | None = None,
    key: str = "close-key",
) -> dict[str, Any]:
    """The whole flow through the API and back: commit's record body."""
    drive_steps(api, session, counted=counted, keep=keep)
    response = api.post(
        f"/api/close/{session.pk}/commit",
        {} if reason is None else {"reason": reason},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )
    assert response.status_code == 201, response.content
    return response.json()["record"]


def closed_session(
    *,
    counted: dict[str, int] | None = None,
    keep: str = "100.00",
    reason: str | None = None,
    cash: str = "50.00",
) -> CloseRecord:
    """A posted session and its record, built through the services (never a hand-made row)."""
    actor = make_user("MANAGER")
    session = open_session()
    add_cash_sale(session, cash)
    view = sales_services.session_dto(session)
    services.start_or_resume(view, actor)
    counted_view = services.save_count(view, actor, counting(counted or BALANCED_COUNT))
    proposal = services.proposal_for(view, keep)
    removed = {line.denomination_id: line.qty for line in proposal}
    reached = sum(
        (Denomination.objects.get(pk=pk).value * qty for pk, qty in removed.items()),
        Decimal("0"),
    )
    assert reached == counted_view.counted_total - Decimal(keep), "the fixture's removal must reach"
    services.save_removal(view, actor, Decimal(keep), removed)
    return services.commit(view, actor, reason=reason)


def keys_of(body: Any) -> list[str]:
    """Every key in a JSON body, at any depth — the body-shape walk the blind test needs."""
    found: list[str] = []
    if isinstance(body, dict):
        for key, value in body.items():
            found.append(str(key))
            found.extend(keys_of(value))
    elif isinstance(body, (list, tuple)):
        for item in body:
            found.extend(keys_of(item))
    return found


#: Words that would name the expected figure, the difference or its direction — a hint counts.
LEAKY = re.compile(r"expected|difference|direction|over|short|variance")


# ----------------------------------------------------------------------------------- the entry


def test_the_register_lists_the_open_session_the_sheet_and_the_closed_page():
    """PRD §1: reference, opener, open time, age, float, sales so far — plus the sheet's rows."""
    session = open_session()
    add_cash_sale(session, "50.00")

    body = signed_in(make_user()).get("/api/close").json()

    row = body["open"]
    assert row["id"] == session.pk
    assert row["ref"] == f"S-{session.number:06d}"
    assert row["state"] == "OPEN"
    assert row["opened_by"] == session.opened_by.display_name
    assert isinstance(row["age_minutes"], int) and row["age_minutes"] >= 0
    assert row["opening_float"] == "100.00"
    assert (row["sales_count"], row["revenue"]) == (1, "50.00")
    assert datetime.fromisoformat(row["opened_at"]).tzinfo is not None

    sheet = body["denominations"]
    assert [row["kind"] for row in sheet] == sorted(
        (row["kind"] for row in sheet), key=lambda kind: kind != "COIN"
    )
    assert len(sheet) == Denomination.objects.filter(is_active=True).count()
    assert all(MONEY.match(row["value"]) for row in sheet)
    assert [row["label"] for row in sheet][:2] == ["1¢", "5¢"]

    assert body["closed"] == {"count": 0, "page": 1, "page_size": 25, "pages": 0, "results": []}


def test_with_no_session_open_the_entry_answers_open_null():
    """PRD §1: "no trading session is open" is a blocking state, not a 404."""
    response = signed_in(make_user()).get("/api/close")

    assert response.status_code == 200
    assert response.json()["open"] is None
    assert response["Cache-Control"] == "no-store"


def test_the_closed_page_is_newest_first_and_paginated():
    """README §6: the shared page shape, newest close first, over the close records alone."""
    oldest = closed_session()
    newest = closed_session()

    body = signed_in(make_user()).get("/api/close?page=1&page_size=1").json()

    page = body["closed"]
    assert (page["count"], page["page"], page["page_size"], page["pages"]) == (2, 1, 1, 2)
    assert [row["id"] for row in page["results"]] == [newest.pk]
    second = signed_in(make_user()).get("/api/close?page=2&page_size=1").json()["closed"]
    assert [row["id"] for row in second["results"]] == [oldest.pk]


# ------------------------------------------------------------------------------- the prefill


def test_the_suggested_float_is_zero_before_the_first_close():
    """PRD §1.2: nothing to carry forward is 0.00, a declared float rather than a missing one."""
    body = signed_in(make_user()).get("/api/close/suggested-float").json()

    assert body == {"suggested_float": "0.00"}


def test_the_suggested_float_is_the_newest_close_kept_float():
    """The last close's kept float becomes tomorrow's opening float (PRD §1.2, §Cross-PRD)."""
    older = closed_session()
    newest = closed_session()
    assert (older.kept_float, newest.kept_float) == (Decimal("100.00"), Decimal("100.00"))

    body = signed_in(make_user()).get("/api/close/suggested-float").json()

    assert body == {"suggested_float": str(newest.kept_float)}


# --------------------------------------------------------------------------- one session


def test_the_detail_of_an_open_session_offers_the_close_and_its_draft_step():
    """PRD §8: the detail says whose attempt is in progress and does not offer a second one."""
    session = open_session()
    api = signed_in(make_user())
    api.put(
        f"/api/close/{session.pk}/attempt", {"counted": counting(BALANCED_COUNT)}, format="json"
    )

    body = api.get(f"/api/close/{session.pk}").json()

    assert body["can_close"] is True
    assert body["record"] is None
    assert body["attempt"]["step"] == 1
    assert body["attempt"]["started_by"] == CloseAttempt.objects.get().started_by.display_name


def test_a_posted_session_offers_its_report_and_no_close():
    """PRD acceptance 2: the closed state has the report, never a Close action."""
    record = closed_session()

    body = signed_in(make_user()).get(f"/api/close/{record.session_id}").json()

    assert body["can_close"] is False
    assert body["attempt"] is None
    assert body["record"]["id"] == record.pk
    assert body["record"]["report_filename"] == f"close-S-{record.session.number:06d}.pdf"
    assert body["record"]["direction"] == Direction.BALANCED
    assert body["session"]["state"] == "POSTED"
    assert body["session"]["age_minutes"] is None


def test_an_unknown_session_is_the_documented_404():
    """An id the shop never opened is `session_not_found`, not an empty detail."""
    response = signed_in(make_user()).get("/api/close/999999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == errors.SESSION_NOT_FOUND


# ------------------------------------------------------------------------------------ the steps


def test_the_three_steps_and_the_summary_over_the_wire():
    """Spec §3: count, remove, then the reveal — each step's own numbers, blind until step 3."""
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(make_user())

    counted = api.put(
        f"/api/close/{session.pk}/attempt",
        {"counted": counting(BALANCED_COUNT)},
        format="json",
    ).json()
    assert counted["step"] == 1
    assert counted["counted_total"] == "150.00"
    assert counted["keep_float"] == "100.00"  # prefilled from the opening float (PRD §3)

    removed = api.patch(
        f"/api/close/{session.pk}/attempt",
        {
            "keep_float": "100.00",
            "removed": {str(denomination("$20").pk): 2, str(denomination("$10").pk): 1},
        },
        format="json",
    ).json()
    assert removed["step"] == 2
    assert (removed["removed_total"], removed["kept_total"]) == ("50.00", "100.00")
    assert sum(Decimal(line["amount"]) for line in removed["proposal"]) == Decimal("50.00")

    resumed = api.get(f"/api/close/{session.pk}/attempt").json()
    assert resumed["step"] == 2
    assert resumed["counted"] == {str(pk): qty for pk, qty in counting(BALANCED_COUNT).items()}

    summary = api.get(f"/api/close/{session.pk}/attempt/summary").json()
    assert summary["expected_cash"] == "150.00"
    assert summary["counted_total"] == "150.00"
    assert (summary["difference"], summary["direction"]) == ("0.00", Direction.BALANCED)
    assert summary["payments_received"] == "0.00"
    assert [row["method"] for row in summary["takings"]] == [
        "CASH",
        "CARD",
        "CHEQUE",
        "ON_ACCOUNT",
    ]
    kept = {row["label"]: row["kept_qty"] for row in summary["denominations"]}
    assert (kept["$100"], kept["$20"], kept["$10"]) == (1, 0, 0)


def test_steps_one_and_two_leak_no_expected_figure_or_hint():
    """PRD §2, §UI: the blind count is absolute — asserted over the whole body shape."""
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(make_user())

    counted = api.put(
        f"/api/close/{session.pk}/attempt",
        {"counted": counting(BALANCED_COUNT)},
        format="json",
    )
    removed = api.patch(
        f"/api/close/{session.pk}/attempt",
        {
            "keep_float": "100.00",
            "removed": {str(denomination("$20").pk): 2, str(denomination("$10").pk): 1},
        },
        format="json",
    )

    for label, response in (("step 1", counted), ("step 2", removed)):
        leaked = [key for key in keys_of(response.json()) if LEAKY.search(key.lower())]
        assert leaked == [], f"{label} leaked {leaked}"

    summary = api.get(f"/api/close/{session.pk}/attempt/summary").json()
    assert "expected_cash" in summary and "difference" in summary


def test_the_removal_rules_are_the_prds_own_refusals():
    """PRD §3: over-removal, over-keep and a total that does not add up, each with its code."""
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(make_user())
    api.put(
        f"/api/close/{session.pk}/attempt", {"counted": counting(BALANCED_COUNT)}, format="json"
    )
    five, ten = denomination("$5").pk, denomination("$10").pk

    over_remove = api.patch(
        f"/api/close/{session.pk}/attempt",
        {"keep_float": "100.00", "removed": {str(five): 1}},
        format="json",
    )
    too_much_keep = api.patch(
        f"/api/close/{session.pk}/attempt",
        {"keep_float": "200.00", "removed": {}},
        format="json",
    )
    mismatch = api.patch(
        f"/api/close/{session.pk}/attempt",
        {"keep_float": "100.00", "removed": {str(ten): 1}},
        format="json",
    )

    assert (over_remove.status_code, over_remove.json()["error"]["code"]) == (
        422,
        errors.REMOVAL_EXCEEDS_COUNT,
    )
    assert (too_much_keep.status_code, too_much_keep.json()["error"]["code"]) == (
        422,
        errors.KEEP_EXCEEDS_COUNT,
    )
    assert (mismatch.status_code, mismatch.json()["error"]["code"]) == (
        422,
        errors.REMOVAL_MISMATCH,
    )
    assert "still unaccounted" in mismatch.json()["error"]["message"]


def test_the_summary_waits_for_step_two_and_the_count_waits_for_a_recount():
    """PRD §UI "no skipping" and PRD §4.3: the two order refusals, both 409."""
    session = open_session()
    api = signed_in(make_user())
    api.put(
        f"/api/close/{session.pk}/attempt", {"counted": counting(BALANCED_COUNT)}, format="json"
    )

    early = api.get(f"/api/close/{session.pk}/attempt/summary")
    assert (early.status_code, early.json()["error"]["code"]) == (409, errors.STEP_NOT_REACHED)

    api.patch(
        f"/api/close/{session.pk}/attempt",
        {
            "keep_float": "100.00",
            "removed": {str(denomination("$20").pk): 2, str(denomination("$10").pk): 1},
        },
        format="json",
    )
    late = api.put(
        f"/api/close/{session.pk}/attempt", {"counted": counting(BALANCED_COUNT)}, format="json"
    )
    assert (late.status_code, late.json()["error"]["code"]) == (409, errors.RECOUNT_REQUIRED)


def test_a_recount_returns_to_step_one_with_the_quantities_intact():
    """PRD §4.3: Recount preserves the entered quantities and increments the counter only."""
    session = open_session()
    api = signed_in(make_user())
    drive_steps(api, session)

    recounted = api.post(f"/api/close/{session.pk}/attempt/recount")

    body = recounted.json()
    assert recounted.status_code == 200
    assert (body["step"], body["recounts"]) == (1, 1)
    assert body["counted"] == {str(pk): qty for pk, qty in counting(BALANCED_COUNT).items()}


def test_a_discard_deletes_the_draft_and_leaves_the_session_sellable():
    """PRD §8: discarding the attempt changes nothing about the session."""
    session = open_session()
    api = signed_in(make_user())
    api.put(
        f"/api/close/{session.pk}/attempt", {"counted": counting(BALANCED_COUNT)}, format="json"
    )

    discarded = api.post(f"/api/close/{session.pk}/attempt/discard")

    assert discarded.status_code == 204
    assert not CloseAttempt.objects.exists()
    assert TradingSession.objects.get(pk=session.pk).state == "OPEN"


def test_a_posted_session_has_no_steps_left():
    """PRD §1: an already-posted session has nothing to count — `409 session_posted`."""
    record = closed_session()

    response = signed_in(make_user()).get(f"/api/close/{record.session_id}/attempt")

    assert (response.status_code, response.json()["error"]["code"]) == (409, errors.SESSION_POSTED)


# -------------------------------------------------------------------------------------- commit


def test_a_balanced_close_posts_the_session_and_writes_its_record():
    """PRD §4.4, §11: the record, the post and the emptied draft, in one go."""
    session = open_session()
    add_cash_sale(session, "50.00")
    actor = make_user("CASHIER")
    api = signed_in(actor)
    drive_steps(api, session)

    response = api.post(
        f"/api/close/{session.pk}/commit", {}, format="json", HTTP_IDEMPOTENCY_KEY="balanced"
    )

    assert response.status_code == 201
    record = response.json()["record"]
    assert (record["counted_total"], record["expected_cash"], record["difference"]) == (
        "150.00",
        "150.00",
        "0.00",
    )
    assert (record["direction"], record["reason"], record["recounts"]) == (
        Direction.BALANCED,
        None,
        0,
    )
    assert record["closed_by"] == actor.display_name
    session.refresh_from_db()
    assert session.state == "POSTED" and session.posted_at is not None
    assert not CloseAttempt.objects.exists()


def test_a_difference_requires_a_reason_and_records_it_when_given():
    """PRD §4.3: `422 reason_required` without one; with one the close commits and keeps it."""
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(make_user())
    drive_steps(api, session, counted=SHORT_COUNT)

    refused = api.post(f"/api/close/{session.pk}/commit", {}, format="json")
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == errors.REASON_REQUIRED
    assert refused.json()["error"]["fields"]["difference"] == "-5.00"

    accepted = api.post(
        f"/api/close/{session.pk}/commit",
        {"reason": "Dropped a note at the till."},
        format="json",
        HTTP_IDEMPOTENCY_KEY="short",
    )
    body = accepted.json()["record"]
    assert (body["difference"], body["direction"]) == ("-5.00", Direction.SHORT)
    assert body["reason"] == "Dropped a note at the till."
    # The counted total is never adjusted towards the expected figure (PRD §10).
    assert body["counted_total"] == "145.00"


def test_a_second_commit_is_409_and_a_retried_key_returns_the_first_record():
    """README §6, spec §4: one post per session, one record for a replayed submission."""
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(make_user())
    drive_steps(api, session)

    first = api.post(
        f"/api/close/{session.pk}/commit", {}, format="json", HTTP_IDEMPOTENCY_KEY="one"
    )
    replay = api.post(
        f"/api/close/{session.pk}/commit", {}, format="json", HTTP_IDEMPOTENCY_KEY="one"
    )
    another = api.post(
        f"/api/close/{session.pk}/commit", {}, format="json", HTTP_IDEMPOTENCY_KEY="two"
    )
    bare = api.post(f"/api/close/{session.pk}/commit", {}, format="json")

    assert first.status_code == replay.status_code == 201
    assert replay.json()["record"]["id"] == first.json()["record"]["id"]
    for response in (another, bare):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == errors.SESSION_POSTED
    assert CloseRecord.objects.count() == 1


def test_a_commit_without_a_key_still_posts_once():
    """README §6: the key is accepted, not required; without one the session still posts once."""
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(make_user())
    drive_steps(api, session)

    first = api.post(f"/api/close/{session.pk}/commit", {}, format="json")
    second = api.post(f"/api/close/{session.pk}/commit", {}, format="json")

    assert first.status_code == 201
    assert (second.status_code, second.json()["error"]["code"]) == (409, errors.SESSION_POSTED)


# -------------------------------------------------------------------------------------- report


def test_the_report_is_a_pdf_with_the_three_spec_headers():
    """Spec §5: the bytes begin `%PDF`, the name is `close-S-000012.pdf`, nothing is cached."""
    record = closed_session()

    response = signed_in(make_user()).get(f"/api/close/{record.session_id}/report.pdf")

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == (
        f'inline; filename="close-S-{record.session.number:06d}.pdf"'
    )
    assert response["Cache-Control"] == "no-store"
    assert response.content.startswith(b"%PDF")
    assert CloseRecord.objects.filter(pk=record.pk).exists()  # rendered, never stored or replaced


def test_an_open_session_has_no_report():
    """PRD §6: the report exists once the session is closed — before that, a 404."""
    session = open_session()

    response = signed_in(make_user()).get(f"/api/close/{session.pk}/report.pdf")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == errors.REPORT_NOT_FOUND


def test_a_renderer_failure_is_the_documented_500_and_never_a_blank_pdf(monkeypatch):
    """Spec §5: the renderer's failure is `500 pdf_render_failed`, not a 4xx or an empty file."""
    record = closed_session()

    def refused(record):
        raise errors.pdf_render_failed()

    monkeypatch.setattr(services.report, "render", refused)

    response = signed_in(make_user()).get(f"/api/close/{record.session_id}/report.pdf")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == errors.PDF_RENDER_FAILED


# ------------------------------------------------------------------------------------- history


def test_the_history_rows_carry_the_prds_reporting_figures():
    """PRD "Reporting requirements": times, closer, counted, expected and difference."""
    record = closed_session(counted=SHORT_COUNT, reason="A note was short.")

    body = signed_in(make_user()).get("/api/close/history").json()

    assert (body["count"], body["page"], body["page_size"], body["pages"]) == (1, 1, 25, 1)
    row = body["results"][0]
    assert row["ref"] == f"S-{record.session.number:06d}"
    assert row["closed_by"] == record.closed_by.display_name
    assert row["opened_at"] and row["closed_at"]
    assert (row["counted_total"], row["expected_cash"], row["difference"]) == (
        "145.00",
        "150.00",
        "-5.00",
    )
    assert row["direction"] == Direction.SHORT
    assert row["reason"] == "A note was short."
    assert row["report_filename"] == f"close-S-{record.session.number:06d}.pdf"


# -------------------------------------------------------------------------------------- backups


@pytest.fixture
def export_dir(tmp_path, settings):
    """A directory the export can prove itself against, with no MySQL client anywhere."""
    directory = tmp_path / "export"
    directory.mkdir()
    settings.BACKUP_EXPORT_DIR = str(directory)
    settings.MYSQLDUMP_BIN = str(tmp_path / "no-such-mysqldump")
    return directory


def finished_run(export_dir, *, status: str = BackupStatus.SUCCEEDED) -> BackupRun:
    """A finished run plus its file on disk — the state export and download find."""
    values: dict[str, Any] = {
        "filename": "eixnpos-20261211-220000.sql",
        "trigger_source": "CLOSE",
        "status": status,
        "finished_at": timezone.now(),
    }
    if status == BackupStatus.SUCCEEDED:
        (export_dir / values["filename"]).write_bytes(DUMP_BYTES)
        values["size_bytes"] = len(DUMP_BYTES)
    return BackupRun.objects.create(**values)


def test_starting_a_backup_writes_the_run_and_hands_it_to_the_command(monkeypatch):
    """Spec §6: the API writes the `RUNNING` row; the dump itself is the command's."""
    spawned: list[int] = []
    monkeypatch.setattr(backups, "_spawn_command", lambda run: spawned.append(run.pk))
    actor = make_user("CASHIER")

    response = signed_in(actor).post("/api/backups", {"source": "CLOSE"}, format="json")

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == BackupStatus.RUNNING
    assert body["trigger_source"] == "CLOSE"
    stored = BackupRun.objects.get(pk=body["id"])
    assert stored.triggered_by_id == actor.pk
    assert body["triggered_by"] == actor.display_name
    assert spawned == [stored.pk]


def test_a_second_backup_while_one_runs_is_409(monkeypatch):
    """Decision K4: one run at a time is the database's index, surfaced as the documented 409."""
    monkeypatch.setattr(backups, "_spawn_command", lambda run: None)
    api = signed_in(make_user())
    assert api.post("/api/backups", {"source": "CLOSE"}, format="json").status_code == 201

    second = api.post("/api/backups", {"source": "DASHBOARD"}, format="json")

    assert second.status_code == 409
    assert second.json()["error"]["code"] == errors.BACKUP_ALREADY_RUNNING
    assert BackupRun.objects.count() == 1


def test_a_backup_needs_a_source():
    """`POST /api/backups` without `{source}` is the field error of the 400 envelope."""
    response = signed_in(make_user()).post("/api/backups", {}, format="json")

    assert response.status_code == 400
    assert "source" in response.json()["error"]["fields"]


def test_an_export_is_verified_and_reports_its_hash(export_dir):
    """Decision K5: the copy is re-read and hashed; the response names what was proven."""
    run = finished_run(export_dir)

    response = signed_in(make_user("ADMIN")).post(
        f"/api/backups/{run.pk}/export", {}, format="json"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["run_id"] == run.pk
    assert body["filename"] == run.filename
    assert body["size_bytes"] == len(DUMP_BYTES)
    assert body["sha256"] == hashlib.sha256(DUMP_BYTES).hexdigest()


def test_an_export_of_a_missing_file_is_the_documented_422(export_dir):
    """Spec §6: a run whose bytes are gone cannot be exported, and says so."""
    run = finished_run(export_dir)
    (export_dir / run.filename).unlink()

    response = signed_in(make_user("MANAGER")).post(
        f"/api/backups/{run.pk}/export", {}, format="json"
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == errors.EXPORT_UNVERIFIED


def test_a_manager_downloads_the_file_and_an_unknown_run_is_404(export_dir):
    """Spec §6: a supervisor's copy streams; an id that names nothing is `backup_not_found`."""
    run = finished_run(export_dir)
    api = signed_in(make_user("MANAGER"))

    response = api.get(f"/api/backups/{run.pk}/download")

    assert response.status_code == 200
    assert b"".join(response.streaming_content) == DUMP_BYTES
    assert run.filename in response["Content-Disposition"]
    assert response["Cache-Control"] == "no-store"

    missing = api.get("/api/backups/999999/download")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == errors.BACKUP_NOT_FOUND


def test_a_cashiers_download_needs_a_supervisor_and_then_takes_the_copy(export_dir):
    """Spec §6, §7 "Authority": the cashier's copy is the approval rule, audited either way."""
    run = finished_run(export_dir)
    cashier = make_user("CASHIER")
    manager = make_user("MANAGER")
    api = signed_in(cashier)

    refused = api.get(f"/api/backups/{run.pk}/download")
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == errors.APPROVAL_REQUIRED

    approved = api.get(
        f"/api/backups/{run.pk}/download"
        f"?approver_username={manager.username}&approver_pin={manager.pin}"
    )
    assert approved.status_code == 200
    assert b"".join(approved.streaming_content) == DUMP_BYTES


# ---------------------------------------------------------------------------------- role matrix


@pytest.mark.parametrize("role", ROLES)
def test_every_role_drives_the_whole_register(role):
    """PRD §Users and permissions: every role opens, counts, removes, closes and reads (§17)."""
    actor = make_user(role)
    api = signed_in(actor)
    session = open_session()
    add_cash_sale(session, "50.00")

    entry = api.get("/api/close")
    assert entry.status_code == 200 and entry.json()["open"]["id"] == session.pk
    assert api.get("/api/close/suggested-float").status_code == 200
    assert api.get(f"/api/close/{session.pk}").status_code == 200
    assert api.get(f"/api/close/{session.pk}/attempt").status_code == 200
    # Discarding is a route of its own and every role may take it (PRD §8); the draft is
    # recreated by the count below, so the rest of the flow is unchanged.
    assert api.post(f"/api/close/{session.pk}/attempt/discard").status_code == 204
    assert (
        api.put(
            f"/api/close/{session.pk}/attempt", {"counted": counting(BALANCED_COUNT)}, format="json"
        ).status_code
        == 200
    )
    assert (
        api.patch(
            f"/api/close/{session.pk}/attempt",
            {
                "keep_float": "100.00",
                "removed": {str(denomination("$20").pk): 2, str(denomination("$10").pk): 1},
            },
            format="json",
        ).status_code
        == 200
    )
    assert api.get(f"/api/close/{session.pk}/attempt/summary").status_code == 200
    assert api.post(f"/api/close/{session.pk}/attempt/recount").status_code == 200
    assert (
        api.put(
            f"/api/close/{session.pk}/attempt", {"counted": counting(BALANCED_COUNT)}, format="json"
        ).status_code
        == 200
    )
    assert (
        api.patch(
            f"/api/close/{session.pk}/attempt",
            {
                "keep_float": "100.00",
                "removed": {str(denomination("$20").pk): 2, str(denomination("$10").pk): 1},
            },
            format="json",
        ).status_code
        == 200
    )
    committed = api.post(
        f"/api/close/{session.pk}/commit",
        {},
        format="json",
        HTTP_IDEMPOTENCY_KEY=f"matrix-{role}",
    )
    assert committed.status_code == 201
    assert committed.json()["record"]["closed_by"] == actor.display_name
    record = committed.json()["record"]
    assert api.get(f"/api/close/{record['session_id']}").json()["can_close"] is False
    assert api.get(f"/api/close/{record['session_id']}/report.pdf").status_code == 200
    assert api.get("/api/close/history").json()["count"] == 1


@pytest.mark.parametrize("role", ROLES)
def test_every_role_may_trigger_a_backup(role, monkeypatch):
    """PRD §Users and permissions: every role triggers a backup (§7's prompt)."""
    monkeypatch.setattr(backups, "_spawn_command", lambda run: None)

    response = signed_in(make_user(role)).post("/api/backups", {"source": "CLOSE"}, format="json")

    assert response.status_code == 201


@pytest.mark.parametrize(
    ("role", "expected"),
    [("CASHIER", 403), ("MANAGER", 200), ("ADMIN", 200)],
)
def test_the_backup_list_is_manager_and_admin_only(role, expected):
    """App-settings §6.1, close spec §7: the operational list is the supervisors' read."""
    response = signed_in(make_user(role)).get("/api/backups")

    assert response.status_code == expected
    if expected == 200:
        assert response.json()["results"] == []
    else:
        assert response.json()["error"]["code"] == "permission_denied"


@pytest.mark.parametrize(
    ("role", "expected"),
    [("CASHIER", 403), ("MANAGER", 200), ("ADMIN", 200)],
)
def test_a_copy_is_a_supervisors_act_or_an_approved_one(role, expected, export_dir):
    """Spec §6 "Authority": managers and admins copy directly; a cashier needs approval."""
    run = finished_run(export_dir)

    response = signed_in(make_user(role)).get(f"/api/backups/{run.pk}/download")

    assert response.status_code == expected
    if expected == 403:
        assert response.json()["error"]["code"] == errors.APPROVAL_REQUIRED
    else:
        assert b"".join(response.streaming_content) == DUMP_BYTES
