"""The dashboard app: the landing screen's one read endpoint. It owns no tables (spec §2.1).

`GET /api/dashboard` assembles every card from the apps that own the data — sales for the
session figures and both calendar reads, inventory for the stock counts, close for the
newest backup and the last posted session, app_settings for what a shop-local day is. This
module calls those services and reshapes their DTOs; it runs no query of its own.

The import direction is the coupling budget of `docs/spec/README.md` §2.1, and it is
deliberately function-local: importing `dashboard.services` must load no other feature app, the
same rule `close.services.ledger` follows. `tests/test_dashboard_coupling.py` asserts it in a
clean subprocess and by reading this file's AST.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

#: Zero at the money boundary, so a quiet day in the series is a 2dp `Decimal`, not `0`.
ZERO = Decimal("0.00")

#: The chart is fixed at the 30 local days ending today (PRD §4).
CHART_DAYS = 30

#: The ranking's size (PRD §3: "the five products").
TOP_LIMIT = 5

#: A `RUNNING` backup older than this did not finish; the card says so without the client
#: owning the rule (D4).
STALE_AFTER = timedelta(minutes=10)

#: The three periods the card tabs ask for, in the payload's own keys (PRD §3).
PERIOD_TODAY = "today"
PERIOD_WEEK = "week"
PERIOD_MONTH = "month"
PERIODS = (PERIOD_TODAY, PERIOD_WEEK, PERIOD_MONTH)

#: Tender methods, held as data so this module imports no sales model (README §2.1 rule 1).
CASH = "CASH"
CARD = "CARD"
ON_ACCOUNT = "ON_ACCOUNT"

#: Backup states as the card renders them; `STALE` is this endpoint's reading of a dead run.
RUNNING = "RUNNING"
STALE = "STALE"


@dataclass(frozen=True, slots=True)
class SessionCard:
    """The open session's band: who opened it, how long ago, and its net figures (§1, §2)."""

    reference: str
    opened_at: datetime
    opened_by: str
    age_seconds: int
    state: str
    revenue: Decimal
    cash: Decimal
    card: Decimal
    on_account_count: int
    on_account_total: Decimal


@dataclass(frozen=True, slots=True)
class LastSession:
    """The most recent posted session, shown when none is open (PRD §2, spec §1)."""

    reference: str
    closed_at: datetime
    closed_by: str
    revenue: Decimal


@dataclass(frozen=True, slots=True)
class ChartPoint:
    """One shop-local day of the 30-day series; `partial` is the running day (PRD §4)."""

    day: date
    revenue: Decimal
    sales: int
    partial: bool = False


@dataclass(frozen=True, slots=True)
class Chart:
    """The 30-day series with its inclusive local date range (§1, §4)."""

    start: date
    end: date
    points: tuple[ChartPoint, ...]


@dataclass(frozen=True, slots=True)
class BackupState:
    """The newest run reduced to what the card shows — when it started and how it ended (§5).

    `id` is carried because the card's **Export a copy** addresses that very run
    (`POST /api/backups/{id}/export`, close spec §6); without it the dashboard would have to
    re-read the manager-only run list to name the run it is already showing.
    """

    id: int
    at: datetime
    status: str


@dataclass(frozen=True, slots=True)
class StockCounts:
    """§5's two figures: what is out and what is low, each Inventory's own count.

    The definitions are Inventory's, never a second copy here: `out` counts an active stocked
    product at `on_hand_qty <= 0` whatever its minimum, and `low` is the minimum rule with what is
    out excluded (dashboard PRD "Definitions", inventory spec §7).
    """

    out: int
    low: int


@dataclass(frozen=True, slots=True)
class Dashboard:
    """The whole payload; `top5` holds the sales app's own `TopProduct` rows per period."""

    as_of: datetime
    session: SessionCard | None
    last_session: LastSession | None
    top5: dict[str, tuple[Any, ...]]
    chart: Chart
    stock: StockCounts
    backup: BackupState | None


def build(now: datetime | None = None) -> Dashboard:
    """Every card, one read, computed at `now` (injectable so a test can place the clock).

    The order is the payload's: the clock, the shop's today, the session band, then the
    calendar reads (which do not depend on a session being open), the count and the backup.
    Nothing here writes, locks or emits an event — the dashboard is read-only (PRD
    "Data and audit requirements").
    """
    moment = now or timezone.now()
    today = moment.astimezone(_shop_tz()).date()
    return Dashboard(
        as_of=moment,
        session=_session_card(moment),
        last_session=_last_session(),
        top5={period: _top_products(period, today) for period in PERIODS},
        chart=_chart(today),
        stock=_stock_counts(),
        backup=_backup(moment),
    )


# ------------------------------------------------------------------------------- the session


def _session_card(moment: datetime) -> SessionCard | None:
    """The open session's band, or `None` when the shop is not trading (PRD §2).

    Identity and age come from Sales' `current_session`; every money figure is the sales
    reporting service's `session_totals`, net of voids and returns. This function adds only
    the clock arithmetic the payload spells in seconds (§1: `age_seconds`).
    """
    from eixnpos.apps.sales import services as sales_services

    current = sales_services.current_session(now=moment)
    if current is None:
        return None
    totals = sales_services.reporting.session_totals(current.id)
    return SessionCard(
        reference=current.reference,
        opened_at=current.opened_at,
        opened_by=current.opened_by,
        age_seconds=max(0, int((moment - current.opened_at).total_seconds())),
        state=current.state,
        revenue=totals.revenue,
        cash=totals.net(CASH),
        card=totals.net(CARD),
        on_account_count=totals.on_account_count,
        on_account_total=totals.net(ON_ACCOUNT),
    )


def _last_session() -> LastSession | None:
    """The most recent posted session: the close register's row plus the revenue view (§1).

    Close owns the posted session (its record carries `closed_at` and the closer) and Sales owns
    "what is revenue", so the row is the close history's newest record and the figure is
    `session_totals`' — neither is redefined here. A posted session's sales are final, so the
    live read and the record's snapshot agree.
    """
    from eixnpos.apps.close.services import ledger
    from eixnpos.apps.sales import services as sales_services

    page = ledger.history(raw_page=1, raw_page_size=1)
    if not page["results"]:
        return None
    record = page["results"][0]
    totals = sales_services.reporting.session_totals(record.session_id)
    return LastSession(
        reference=record.reference,
        closed_at=record.closed_at,
        closed_by=record.closed_by,
        revenue=totals.revenue,
    )


# ------------------------------------------------------------------------------- the calendar


def _top_products(period: str, today: date) -> tuple[Any, ...]:
    """One period's top five, from the sales reporting service (§3, D3)."""
    from eixnpos.apps.sales import services as sales_services

    start, end = _period_bounds(period, today)
    return sales_services.reporting.top_products(start, end, limit=TOP_LIMIT)


def _period_bounds(period: str, today: date) -> tuple[datetime, datetime]:
    """The half-open UTC window of one anchored period containing `today` (PRD §3).

    Today is the local day; the week is the Monday-Sunday containing today; the month is the
    calendar month. Each window is built from local midnights through `shop_day_bounds`, never
    by adding 24 hours to a UTC instant, so a DST day keeps its real length (README §4).
    """
    if period == PERIOD_TODAY:
        return _day_bounds(today)
    if period == PERIOD_WEEK:
        monday = today - timedelta(days=today.weekday())
        return _day_bounds(monday)[0], _day_bounds(monday + timedelta(days=7))[0]
    first = today.replace(day=1)
    next_month = (first + timedelta(days=31)).replace(day=1)
    return _day_bounds(first)[0], _day_bounds(next_month)[0]


def _chart(today: date) -> Chart:
    """The 30 local days ending today, zero-filled, newest last and marked partial (§4).

    The bucket arithmetic is this module's because "what is a day" is a shop-timezone question;
    each `[from, to)` pair is passed to the sales reporting service, which owns "what is
    revenue". A day the service does not answer for is a zero point here — the one place a
    quiet day gets its value (`daily_revenue` never invents one).
    """
    from eixnpos.apps.sales import services as sales_services

    days = [today - timedelta(days=offset) for offset in range(CHART_DAYS - 1, -1, -1)]
    found: dict[date, Any] = {}
    for day in days:
        rows = sales_services.reporting.daily_revenue(*_day_bounds(day))
        if rows:
            found[day] = rows[0]
    last = len(days) - 1
    points = tuple(
        ChartPoint(
            day=day,
            revenue=found[day].revenue if day in found else ZERO,
            sales=found[day].sales if day in found else 0,
            partial=index == last,
        )
        for index, day in enumerate(days)
    )
    return Chart(start=days[0], end=days[-1], points=points)


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    """One shop-local day's half-open UTC range, computed by App Settings (README §4)."""
    from eixnpos.apps.app_settings.services import shop_day_bounds

    return shop_day_bounds(day)


def _shop_tz() -> Any:
    """The configured ZoneInfo, read through App Settings' service (README §4)."""
    from eixnpos.apps.app_settings.services import shop_tz

    return shop_tz()


# --------------------------------------------------------------------- the count and the backup


def _stock_counts() -> StockCounts:
    """§5's two figures, each from Inventory's one definition — never a second predicate."""
    from eixnpos.apps.inventory import services as inventory_services

    return StockCounts(
        out=inventory_services.out_of_stock_count(),
        low=inventory_services.low_stock_count(),
    )


def _backup(moment: datetime) -> BackupState | None:
    """The newest backup run reduced to `{at, status}`, with a dead `RUNNING` read as `STALE` (§5).

    `at` is the run's start: the card's "Backup 06 Dec 22:14" is when the dump began, and a
    running row shows the same instant. The ten-minute rule lives here, not in a client (D4):
    a row still `RUNNING` after `STALE_AFTER` reports "did not finish" without the row changing.
    """
    from eixnpos.apps.close.services import backups

    page = backups.list_runs(page=1, page_size=1)
    if not page["results"]:
        return None
    run = page["results"][0]
    stale = run.status == RUNNING and moment - run.started_at > STALE_AFTER
    return BackupState(id=run.id, at=run.started_at, status=STALE if stale else run.status)
