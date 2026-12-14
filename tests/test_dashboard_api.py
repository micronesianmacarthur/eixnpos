"""`GET /api/dashboard`, end to end: every card of dashboard spec §1 and every row of §7.

The file is organised by the spec's acceptance table, because each row is a different claim
about the same payload:

* **shape** — §1's keys exactly, `as_of` in the shop offset, and no role-dependent field;
* **session** — §2's figures from the sales DTO, the reconciliation, and the no-session band;
* **top 5** — §3's anchored periods, proven on a frozen clock so "Monday" is a real boundary;
* **chart** — §4's 30 local days, the 23:40 bucketing case, the zero-fill and the partial day;
* **low stock and backup** — §5's owner definitions, including the stale `RUNNING` rule (D4);
* **the surface itself** — read-only, no other verb, every role admitted.

Every fixture is written onto the models rather than rung through the till: the subject is the
assembly, and a `completed_at` cannot be edited after insert anyway (the same choice
`tests/test_sales_reporting.py` makes for the reads underneath).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.app_settings.services import shop_day_bounds, shop_tz
from eixnpos.apps.close.models import BackupRun, BackupStatus, CloseRecord, Direction
from eixnpos.apps.dashboard import serializers, services
from eixnpos.apps.inventory import services as inventory_services
from eixnpos.apps.inventory.models import Product
from eixnpos.apps.sales import reporting
from eixnpos.apps.sales.models import (
    RefundLine,
    Reversal,
    ReversalKind,
    ReversalLine,
    Sale,
    SaleLine,
    SaleState,
    SessionState,
    TenderLine,
    TenderMethod,
    TradingSession,
)

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)

ZERO = Decimal("0.00")

ROLES = ("CASHIER", "MANAGER", "ADMIN")


# ------------------------------------------------------------------------------------ fixtures


def make_user(role: str = "CASHIER") -> User:
    """A signed-in account; the dashboard shows every role the same thing (PRD §Permissions)."""
    number = next(_seq)
    return User.objects.create(
        username=f"dashboard{number}",
        display_name=f"DASHBOARD {number}",
        role=role,
        pin_hash=f"hash-{number}",
        pin_fingerprint=f"fingerprint-{number}",
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def open_session(opened_at: datetime | None = None) -> TradingSession:
    """The one open batch a fixture's sales hang from (the database allows only one)."""
    return TradingSession.objects.create(
        number=next(_seq),
        state=SessionState.OPEN,
        opened_by=make_user(),
        opened_at=opened_at or timezone.now(),
        opening_float=Decimal("100.00"),
    )


def posted_session(opened_at: datetime, closed_at: datetime) -> TradingSession:
    """A POSTED session with its close record — the last-closed-session card's source."""
    session = TradingSession.objects.create(
        number=next(_seq),
        state=SessionState.POSTED,
        opened_by=make_user(),
        opened_at=opened_at,
        opening_float=Decimal("100.00"),
    )
    CloseRecord.objects.create(
        session=session,
        opened_at=opened_at,
        opened_by=session.opened_by,
        closed_by=make_user("MANAGER"),
        closed_at=closed_at,
        opening_float=Decimal("100.00"),
        counted_total=Decimal("100.00"),
        kept_float=Decimal("100.00"),
        cash_tendered=ZERO,
        cash_refunded=ZERO,
        payments_received=ZERO,
        expected_cash=Decimal("100.00"),
        difference=ZERO,
        direction=Direction.BALANCED,
        recounts=1,
        denomination_set_version=1,
    )
    return session


def make_product(
    name: str,
    *,
    price: str = "10.00",
    on_hand: str = "0.000",
    minimum: str = "0.000",
    kind: str = Product.Kind.STOCKED,
    active: bool = True,
) -> Product:
    """A catalogue product; only the line snapshots and the low-stock columns matter here."""
    number = next(_seq)
    category = TaxCategory.objects.create(name=f"DASHBOARD CATEGORY {number}")
    return Product.objects.create(
        sku=f"dash-{number:04d}",
        name=name,
        kind=kind,
        tax_category=category,
        cost_price=Decimal("4.00"),
        retail_price=Decimal(price),
        min_stock_level=Decimal(minimum),
        on_hand_qty=Decimal(on_hand),
        is_active=active,
    )


def sell(
    product: Product,
    qty: str,
    at: datetime,
    *,
    session: TradingSession,
    price: str = "10.00",
) -> Sale:
    """One completed sale with one line at the instant the bucket is about."""
    quantity = Decimal(qty)
    unit_price = Decimal(price)
    line_total = quantity * unit_price
    sale = Sale.objects.create(
        number=next(_seq),
        session=session,
        cashier=make_user(),
        state=SaleState.COMPLETED,
        subtotal=line_total,
        discount_total=ZERO,
        tax_total=ZERO,
        total=line_total,
        completed_at=at,
    )
    SaleLine.objects.create(
        sale=sale,
        product=product,
        sku_snapshot=product.sku,
        name_snapshot=product.name,
        qty=quantity,
        unit_price=unit_price,
        discount_amount=ZERO,
        line_total=line_total,
        tax_category_id=product.tax_category_id,
        tax_rate_applied=ZERO,
        unit_cost=Decimal("4.00"),
    )
    return sale


def tender(sale: Sale, method: str, amount: str) -> TenderLine:
    """One tender settling (or part-settling) a sale."""
    return TenderLine.objects.create(
        sale=sale,
        method=method,
        amount=Decimal(amount),
        at=sale.completed_at,
        cashier=sale.cashier,
    )


def void(sale: Sale, at: datetime) -> Reversal:
    """A void of a sale still in the open session, with its cash refund (§4)."""
    actor = make_user("MANAGER")
    reversal = Reversal.objects.create(
        kind=ReversalKind.VOID,
        number=None,
        original_sale=sale,
        session=sale.session,
        reason="Rung the wrong product.",
        actor=actor,
        refund_total=sale.total,
        at=at,
    )
    for line in sale.lines.all():
        ReversalLine.objects.create(
            reversal=reversal,
            sale_line=line,
            qty=line.qty,
            unit_cost=line.unit_cost,
            restock=True,
        )
    RefundLine.objects.create(reversal=reversal, method=TenderMethod.CASH, amount=sale.total)
    sale.state = SaleState.VOIDED
    sale.save()
    return reversal


def returned(sale: Sale, qty: str, at: datetime, *, into: TradingSession, refund: str) -> Reversal:
    """A return of a posted sale, posted into the open session (`into`)."""
    actor = make_user("MANAGER")
    reversal = Reversal.objects.create(
        kind=ReversalKind.RETURN,
        number=next(_seq),
        original_sale=sale,
        session=into,
        reason="Customer changed their mind.",
        actor=actor,
        approver=actor,
        refund_total=Decimal(refund),
        at=at,
    )
    line = sale.lines.get()
    ReversalLine.objects.create(
        reversal=reversal,
        sale_line=line,
        qty=Decimal(qty),
        unit_cost=line.unit_cost,
        restock=True,
    )
    RefundLine.objects.create(reversal=reversal, method=TenderMethod.CASH, amount=Decimal(refund))
    return reversal


def get_dashboard(user: User | None = None) -> dict:
    """One `GET /api/dashboard` as the given account (a cashier when none is named)."""
    return signed_in(user or make_user()).get("/api/dashboard").json()


# ---------------------------------------------------------------------------------- §1 the shape


def test_the_payload_carries_every_card_and_nothing_else():
    """§1: the five top-level cards plus `as_of`, all present with no session or sales."""
    response = signed_in(make_user()).get("/api/dashboard")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "as_of",
        "session",
        "last_session",
        "top5",
        "chart",
        "stock",
        "backup",
    }
    assert body["session"] is None
    assert body["last_session"] is None
    assert body["backup"] is None
    assert body["top5"] == {"today": [], "week": [], "month": []}
    assert body["stock"] == {"out": 0, "low": 0}
    assert len(body["chart"]["points"]) == 30


def test_as_of_is_iso_with_the_shop_offset():
    """§1, README §4: the stamp the screen prints carries the shop's offset, not UTC."""
    body = get_dashboard()
    stamp = datetime.fromisoformat(body["as_of"])

    assert stamp.tzinfo is not None
    assert stamp.utcoffset() == datetime.now(shop_tz()).utcoffset()
    assert body["as_of"] == stamp.isoformat()


def test_every_role_reads_the_same_payload():
    """PRD Permissions, §7: a cashier sees every tile the manager and admin see."""
    bodies = []
    for role in ROLES:
        body = get_dashboard(make_user(role))
        body.pop("as_of")
        bodies.append(body)

    assert bodies[0] == bodies[1] == bodies[2]


def test_an_unauthenticated_caller_is_refused():
    """README §6: an unauthenticated read is the 401, never a payload."""
    response = APIClient().get("/api/dashboard")

    assert response.status_code == 401


# ------------------------------------------------------------------------------- §2 the session


def test_the_session_card_reconciles_and_reports_every_method():
    """§2, §7 Reconciliation: cash + card + cheque + on account == revenue on the DTO."""
    opened_at = timezone.now() - timedelta(hours=2, minutes=1)
    session = open_session(opened_at)
    cash = sell(
        make_product("PAID CASH"),
        "1.000",
        opened_at + timedelta(minutes=5),
        session=session,
        price="20.00",
    )
    tender(cash, TenderMethod.CASH, "20.00")
    card = sell(
        make_product("PAID CARD"),
        "1.000",
        opened_at + timedelta(minutes=6),
        session=session,
        price="30.00",
    )
    tender(card, TenderMethod.CARD, "30.00")
    cheque = sell(
        make_product("PAID CHEQUE"),
        "1.000",
        opened_at + timedelta(minutes=7),
        session=session,
        price="15.00",
    )
    tender(cheque, TenderMethod.CHEQUE, "15.00")
    account = sell(
        make_product("CHARGED"),
        "1.000",
        opened_at + timedelta(minutes=8),
        session=session,
        price="12.00",
    )
    tender(account, TenderMethod.ON_ACCOUNT, "12.00")

    body = get_dashboard()
    card_body = body["session"]

    assert card_body["state"] == "OPEN"
    assert card_body["opened_by"] == session.opened_by.display_name
    assert card_body["revenue"] == "77.00"
    assert card_body["cash"] == "20.00"
    assert card_body["card"] == "30.00"
    assert card_body["on_account"] == {"count": 1, "total": "12.00"}
    assert 7210 <= card_body["age_seconds"] <= 7260

    totals = reporting.session_totals(session.pk)
    assert totals.net(TenderMethod.CHEQUE) == Decimal("15.00")
    assert Decimal(card_body["cash"]) + Decimal(card_body["card"]) + totals.net(
        TenderMethod.CHEQUE
    ) + Decimal(card_body["on_account"]["total"]) == Decimal(card_body["revenue"])


def test_a_void_and_a_return_reduce_the_session_and_the_top_five():
    """§2, §3, §7 Netting: a voided sale and a returned one leave neither revenue nor rank."""
    today_start, _ = shop_day_bounds(timezone.now().astimezone(shop_tz()).date())
    posted = posted_session(today_start - timedelta(hours=20), today_start + timedelta(minutes=30))
    old = sell(
        make_product("RETURNED BEFORE"), "1.000", today_start + timedelta(hours=2), session=posted
    )
    tender(old, TenderMethod.CASH, "10.00")

    session = open_session(today_start + timedelta(hours=3))
    kept = make_product("STILL SOLD")
    kept_sale = sell(kept, "2.000", today_start + timedelta(hours=4), session=session)
    tender(kept_sale, TenderMethod.CASH, "20.00")
    voided_sale = sell(
        make_product("VOIDED"), "1.000", today_start + timedelta(hours=5), session=session
    )
    tender(voided_sale, TenderMethod.CASH, "10.00")
    void(voided_sale, today_start + timedelta(hours=6))
    returned(old, "1.000", today_start + timedelta(hours=7), into=session, refund="10.00")

    body = get_dashboard()
    card_body = body["session"]

    # 30.00 gross less the 10.00 void and the 10.00 return; the voided tender is not a taking,
    # the return's cash refund is.
    assert card_body["revenue"] == "10.00"
    assert card_body["cash"] == "10.00"
    assert [row["name"] for row in body["top5"]["today"]] == ["STILL SOLD"]
    assert body["top5"]["today"][0]["qty"] == "2.000"
    assert body["top5"]["today"][0]["revenue"] == "20.00"


def test_no_session_shows_the_last_posted_session_read_only():
    """§1, §7 Session scope: `session: null` and `last_session` carries the closed band."""
    closed_at = timezone.now() - timedelta(hours=3)
    posted = posted_session(closed_at - timedelta(hours=8), closed_at)
    sale = sell(
        make_product("YESTERDAY'S TRADE"), "2.000", closed_at - timedelta(hours=1), session=posted
    )
    tender(sale, TenderMethod.CASH, "20.00")

    body = get_dashboard()

    assert body["session"] is None
    last = body["last_session"]
    assert last["ref"] == f"S-{posted.number:06d}"
    assert last["closed_by"] == CloseRecord.objects.get(session=posted).closed_by.display_name
    assert datetime.fromisoformat(last["closed_at"]) == closed_at
    assert last["revenue"] == "20.00"


def test_the_open_session_wins_over_the_last_one():
    """§1: with a session open, the band is live and the previous close is not the band."""
    closed_at = timezone.now() - timedelta(hours=5)
    posted_session(closed_at - timedelta(hours=8), closed_at)
    session = open_session(timezone.now() - timedelta(minutes=30))
    sale = sell(
        make_product("LIVE"), "1.000", timezone.now() - timedelta(minutes=10), session=session
    )
    tender(sale, TenderMethod.CASH, "10.00")

    body = get_dashboard()

    assert body["session"]["state"] == "OPEN"
    assert body["session"]["revenue"] == "10.00"
    assert body["last_session"] is not None


# ---------------------------------------------------------------------------------- §3 top five


def test_the_periods_are_today_the_monday_week_and_the_calendar_month():
    """§3, §7 Periods: anchored periods, proven on a frozen clock (a Wednesday in December)."""
    moment = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)  # 11:00 local, Wednesday 9 December
    session = open_session(datetime(2026, 12, 1, 0, 0, tzinfo=UTC))
    monday = date(2026, 12, 7)
    week_start, _ = shop_day_bounds(monday)

    last_month = make_product("NOVEMBER")
    last_week = make_product("LAST WEEK")
    this_week = make_product("THIS WEEK")
    today = make_product("TODAY")
    sell(
        last_month,
        "1.000",
        shop_day_bounds(date(2026, 11, 30))[0] + timedelta(hours=12),
        session=session,
    )
    # One second before Monday 00:00 local: inside the month, outside the week.
    sell(last_week, "4.000", week_start - timedelta(seconds=1), session=session)
    # Exactly Monday 00:00 local: the week's start is inclusive.
    sell(this_week, "3.000", week_start, session=session)
    sell(
        today,
        "2.000",
        shop_day_bounds(moment.astimezone(shop_tz()).date())[0] + timedelta(hours=9),
        session=session,
    )

    payload = serializers.DashboardSerializer(services.build(now=moment)).data
    top5 = payload["top5"]

    assert [row["name"] for row in top5["today"]] == ["TODAY"]
    assert [row["name"] for row in top5["week"]] == ["THIS WEEK", "TODAY"]
    assert [row["name"] for row in top5["month"]] == ["LAST WEEK", "THIS WEEK", "TODAY"]


# ----------------------------------------------------------------------------------- §4 chart


def test_the_chart_is_thirty_local_days_ending_today_zero_filled_and_partial_last():
    """§4, §7 Zero fill: 30 points, consecutive local days, the last one marked partial."""
    moment = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)  # 11:00 local, 9 December
    session = open_session(datetime(2026, 12, 1, 0, 0, tzinfo=UTC))
    product = make_product("SERIES")
    sell(
        product,
        "1.000",
        shop_day_bounds(date(2026, 12, 2))[0] + timedelta(hours=12),
        session=session,
    )

    chart = serializers.DashboardSerializer(services.build(now=moment)).data["chart"]

    assert chart["from"] == "2026-11-10"
    assert chart["to"] == "2026-12-09"
    assert len(chart["points"]) == 30
    days = [date.fromisoformat(point["day"]) for point in chart["points"]]
    assert days == [date(2026, 11, 10) + timedelta(days=offset) for offset in range(30)]
    sold = chart["points"][days.index(date(2026, 12, 2))]
    assert sold["revenue"] == "10.00"
    assert sold["sales"] == 1
    assert "partial" not in sold
    quiet = chart["points"][days.index(date(2026, 12, 3))]
    assert quiet == {"day": "2026-12-03", "revenue": "0.00", "sales": 0}
    assert chart["points"][-1]["day"] == "2026-12-09"
    assert chart["points"][-1]["partial"] is True


def test_a_2340_local_sale_lands_in_that_local_day_not_the_next():
    """§4, §7 Bucketing: a 23:40 local sale is that day's, not tomorrow's."""
    moment = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)  # 11:00 local, 9 December
    session = open_session(datetime(2026, 12, 1, 0, 0, tzinfo=UTC))
    product = make_product("LATE")
    late_shop_day = shop_day_bounds(date(2026, 12, 8))
    sell(product, "1.000", late_shop_day[1] - timedelta(minutes=20), session=session)

    chart = serializers.DashboardSerializer(services.build(now=moment)).data["chart"]
    points = {point["day"]: point for point in chart["points"]}

    assert points["2026-12-08"] == {"day": "2026-12-08", "revenue": "10.00", "sales": 1}
    assert points["2026-12-09"] == {
        "day": "2026-12-09",
        "revenue": "0.00",
        "sales": 0,
        "partial": True,
    }


# ---------------------------------------------------------------------- §5 stock alerts and backup


def test_stock_alerts_are_the_inventory_definitions_not_a_second_copy():
    """§5, §7 Stock alerts: each figure equals the owner's list length, and the two never overlap.

    The fixture gives one row of each state: below and at the minimum are low, above it is not,
    a non-stock and an archived row are neither, and the zero-on-hand row with no minimum is out —
    never low (dashboard PRD "Out of stock").
    """
    make_product("BELOW", on_hand="1.000", minimum="5.000")
    make_product("AT", on_hand="5.000", minimum="5.000")
    make_product("ABOVE", on_hand="6.000", minimum="5.000")
    make_product("NON-STOCK", kind=Product.Kind.NON_STOCK, on_hand="0.000", minimum="5.000")
    make_product("NO MINIMUM", on_hand="0.000", minimum="0.000")
    make_product("ARCHIVED", on_hand="1.000", minimum="5.000", active=False)

    out_count = inventory_services.out_of_stock_count()
    low_count = inventory_services.low_stock_count()
    body = get_dashboard()

    assert (out_count, low_count) == (1, 2)
    assert body["stock"] == {"out": out_count, "low": low_count}
    assert body["stock"]["out"] == len(inventory_services.out_of_stock())
    assert body["stock"]["low"] == len(inventory_services.low_stock())


def test_no_backup_yet_renders_null():
    """§5, §7 Backup: no run is `null`, not a zeroed card."""
    assert get_dashboard()["backup"] is None


def test_the_newest_run_is_at_and_status_with_started_at_as_the_clock():
    """§5: a finished run reduces to `{id, at, status}` and the newest one wins."""
    started = timezone.now() - timedelta(hours=1)
    run = BackupRun.objects.create(
        started_at=started,
        finished_at=started + timedelta(minutes=2),
        status=BackupStatus.SUCCEEDED,
        size_bytes=1024,
        filename="eixnpos-2026.12.11.sql",
        trigger_source="manual",
    )
    older = timezone.now() - timedelta(days=1)
    BackupRun.objects.create(
        started_at=older,
        finished_at=older + timedelta(minutes=1),
        status=BackupStatus.FAILED,
        filename="eixnpos-2026.12.10.sql",
        trigger_source="close",
        error="mysqldump exited 1",
    )

    body = get_dashboard()

    assert body["backup"]["id"] == run.pk
    assert body["backup"]["status"] == "SUCCEEDED"
    assert datetime.fromisoformat(body["backup"]["at"]) == started


def test_a_running_run_older_than_ten_minutes_reads_stale():
    """§5, §7 Backup, D4: `RUNNING` past ten minutes is `STALE` — computed server-side."""
    started = timezone.now() - timedelta(minutes=11)
    run = BackupRun.objects.create(
        started_at=started,
        status=BackupStatus.RUNNING,
        filename="eixnpos-now.sql",
        trigger_source="manual",
    )

    body = get_dashboard()

    assert body["backup"] == {
        "id": run.pk,
        "at": started.astimezone(shop_tz()).isoformat(),
        "status": "STALE",
    }


def test_a_young_running_run_still_reads_running():
    """§5: inside the ten-minute window the card says `Backup running`, not `STALE`."""
    started = timezone.now() - timedelta(minutes=9)
    BackupRun.objects.create(
        started_at=started,
        status=BackupStatus.RUNNING,
        filename="eixnpos-now.sql",
        trigger_source="manual",
    )

    assert get_dashboard()["backup"]["status"] == "RUNNING"


# ------------------------------------------------------------------------------- the surface


def test_post_put_patch_and_delete_are_method_not_allowed():
    """§7 Read-only: only `GET` is routed on the path; every other verb is the 405."""
    api = signed_in(make_user())

    assert api.get("/api/dashboard").status_code == 200
    for verb in ("post", "put", "patch", "delete"):
        response = getattr(api, verb)("/api/dashboard")
        assert response.status_code == 405, f"{verb.upper()} was routed"


def test_get_mutates_nothing():
    """§7 Read-only, PRD §14: the request issues no INSERT, UPDATE or DELETE."""
    session = open_session(timezone.now() - timedelta(hours=1))
    sale = sell(
        make_product("READ ONLY"), "1.000", timezone.now() - timedelta(minutes=20), session=session
    )
    tender(sale, TenderMethod.CASH, "10.00")
    api = signed_in(make_user())

    with CaptureQueriesContext(connection) as captured:
        assert api.get("/api/dashboard").status_code == 200

    writes = [
        query["sql"]
        for query in captured.captured_queries
        if query["sql"].lstrip().lower().startswith(("insert", "update", "delete", "replace"))
    ]
    # The session middleware stamps its own idle bookkeeping; no *business* row may be written.
    assert [sql for sql in writes if "django_session" not in sql] == []
