"""Regression tests: manual-only session lifecycle + multi-day carryover.

T14 acceptance coverage on top of the implementation branches:

* **No scheduled/background close at UTC midnight or business day-end** —
  a shift opened in a business timezone far from UTC stays open across UTC
  midnight rollovers and across local midnights; only an explicit
  ``POST /api/sessions/<id>/close/`` moves it to ``closed``. The UTC
  boundary is exercised with a real fixed-offset business timezone
  (``Pacific/Kiritimati``, UTC+14, no DST) so "UTC midnight" and "local
  midnight" are provably different instants inside the same business day.
* **Dashboard prompts do not auto-close** — every dashboard read endpoint
  (today KPIs, session payload, composite) may *report* an earlier-day
  shift and offer a close link, but serving those payloads must never
  mutate the shift.
* **Manual close still works** — after all of the above traffic, the
  explicit close endpoint reconciles and records the closer.
* **Multi-day carryover with correct balances/state** — one unclosed
  ``Session`` row carries across day 2 AND day 3: ``current/`` keeps
  reporting it (``carriedOver: true``), its opener/float/business day never
  change, sales from every day it spanned link to it, and a day-4 close
  reconciles the whole span against the single starting float.
* **Reporting and date attribution remain correct** — dashboard KPIs bucket
  by *sale* business day (a day-2 sale made under a carried day-1 shift
  counts on day 2), while the shift's own summary/Z-figures span every day
  it stayed open.

RED-proof (old behaviour = base ``ac2508f`` before multi-day carryover):
``git stash``/``git checkout ac2508f`` + this file → the carryover,
close-attribution and UTC-boundary classes fail (next-day sales go
``session=NULL``, ``current/`` reports ``open: False``); at HEAD they pass.

Run (from ``backend/``)::

    uv run python manage.py test tests.test_session_no_autoclose_regression -v 1
"""
from datetime import date, datetime, time as dtime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from business.models import BusinessInfo
from sales.models import Payment, Sale
from sessions.models import (
    Register,
    Session,
    business_tzinfo,
    local_date_of,
    resolve_open_session,
)

User = get_user_model()

# Fixed UTC+14, no daylight saving: local midnight and UTC midnight can never
# coincide, which is exactly the property the UTC-boundary tests need.
FAR_TZ_NAME = 'Pacific/Kiritimati'


class CarryoverTestBase(TestCase):
    """Shared plumbing: far-east business timezone, manager, register."""

    @classmethod
    def setUpTestData(cls):
        # BusinessInfo.get() is a singleton lookup; give the whole class run a
        # business timezone that is a fixed +14 from UTC.
        BusinessInfo.objects.create(singleton=True, timezone=FAR_TZ_NAME)

    def setUp(self):
        self.manager = User.objects.create_user(
            username='manager', password='***', role='manager'
        )
        self.api = APIClient()
        self.api.force_authenticate(self.manager)
        self.register = (
            Register.objects.order_by('id').first()
            or Register.objects.create(name='Test Register')
        )
        self.tz = business_tzinfo()
        self.assertEqual(str(self.tz), FAR_TZ_NAME)
        # Work in the *past* relative to real wall-clock time so every pinned
        # moment (day1..day4) is strictly before "now": no code path should be
        # able to tell the difference, and nothing time-dependent in the app
        # can trip over future timestamps.
        self.day1 = local_date_of(timezone.now()) - timedelta(days=4)
        self.day2 = self.day1 + timedelta(days=1)
        self.day3 = self.day2 + timedelta(days=1)
        self.day4 = self.day3 + timedelta(days=1)

    def _at(self, day, hour, minute):
        """An aware datetime at ``hour:minute`` on business-local ``day``."""
        return datetime.combine(day, dtime(hour, minute), tzinfo=self.tz)

    def _utc_date(self, moment):
        return moment.astimezone(dt_timezone.utc).date()

    def _open_session(self, starting_cash='100.00', day=None, hour=8):
        day = day or self.day1
        with patch('django.utils.timezone.now',
                   return_value=self._at(day, hour, 0)):
            response = self.api.post(
                '/api/sessions/',
                {'register': self.register.id, 'starting_cash': starting_cash},
                format='json',
            )
        self.assertEqual(response.status_code, 201, response.data)
        session = Session.objects.get(pk=response.data['id'])
        self.assertEqual(session.business_day, day)
        self.assertEqual(session.status, Session.STATUS_OPEN)
        return session

    def _make_cash_sale(self, total, at, session='auto'):
        """A completed cash sale attributed the way a live sale would be."""
        if session == 'auto':
            session = resolve_open_session(self.manager, at=at)
        sale = Sale.objects.create(
            cashier=self.manager, status=Sale.STATUS_COMPLETED,
            subtotal=total, total=total, session=session,
        )
        Payment.objects.create(sale=sale, method='cash', amount=total)
        # auto_now_add stamps real wall-clock time; pin the sale to ``at``.
        Sale.objects.filter(pk=sale.pk).update(created_at=at)
        return sale

    def _assert_untouched(self, session, snapshot=None):
        session.refresh_from_db()
        self.assertEqual(session.status, Session.STATUS_OPEN)
        self.assertIsNone(session.closed_at)
        self.assertIsNone(session.closed_by)
        if snapshot:
            self.assertEqual(session.business_day, snapshot['business_day'])
            self.assertEqual(session.starting_cash, snapshot['starting_cash'])
            self.assertEqual(session.cashier, snapshot['cashier'])
            self.assertEqual(session.opened_at, snapshot['opened_at'])
            self.assertEqual(session.counted_cash, snapshot['counted_cash'])
            self.assertEqual(session.expected_cash, snapshot['expected_cash'])


class UtcMidnightDoesNotCloseTests(CarryoverTestBase):
    """UTC midnight rolls over mid-business-day; it must close nothing.

    With a UTC+14 business timezone, the UTC date rolls over at 14:00 local —
    in the middle of the trading day. A naive "close at UTC midnight"
    implementation would end every shift mid-afternoon; these tests would
    catch that.
    """

    def _read_traffic_moments(self):
        # 13:30 local is still the previous UTC date; 14:30 local is already
        # the next UTC date. Same business day, different UTC dates.
        return (
            self._at(self.day1, 13, 30),
            self._at(self.day1, 14, 30),
            self._at(self.day1, 23, 59),   # just before local midnight
            self._at(self.day2, 0, 1),     # just after local midnight
        )

    def test_utc_midnight_rollover_leaves_the_session_open(self):
        session = self._open_session()
        self._make_cash_sale(Decimal('25.00'), at=self._at(self.day1, 12, 0))
        snapshot = {
            'business_day': session.business_day,
            'starting_cash': session.starting_cash,
            'cashier': session.cashier,
            'opened_at': session.opened_at,
            'counted_cash': session.counted_cash,
            'expected_cash': session.expected_cash,
        }

        moments = self._read_traffic_moments()
        # Guard the premise: the UTC date actually flips mid-business-day.
        self.assertEqual(
            self._utc_date(moments[0]), self._utc_date(moments[1]) - timedelta(days=1)
        )
        self.assertEqual(local_date_of(moments[0]), self.day1)
        self.assertEqual(local_date_of(moments[3]), self.day2)

        for moment in moments:
            with self.subTest(moment=moment.isoformat()), patch(
                'django.utils.timezone.now', return_value=moment
            ):
                for url in (
                    '/api/sessions/',
                    f'/api/sessions/{session.id}/',
                    f'/api/sessions/current/?register={self.register.id}',
                    f'/api/sessions/{session.id}/summary/',
                    '/api/dashboard/sales/today/',
                    '/api/dashboard/sessions/current/',
                    '/api/dashboard/',
                ):
                    response = self.api.get(url)
                    self.assertEqual(response.status_code, 200, (url, response.data))
            self._assert_untouched(session, snapshot)

    def test_close_after_utc_rollover_keeps_the_original_business_day(self):
        """A close performed when the UTC date differs from the shift's
        business day must not rewrite the day: ``business_day`` is captured
        at open and stays put, and ``closed_at`` records the real UTC
        instant."""
        session = self._open_session()
        self._make_cash_sale(Decimal('50.00'), at=self._at(self.day1, 12, 0))
        closing_moment = self._at(self.day2, 9, 0)
        # Premise guard: at the closing moment the UTC date (day1, because
        # local is +14) differs from the local business day (day2) and from
        # the shift's business_day (day1). If that stops holding, the test's
        # premise — not the app — has changed.
        self.assertEqual(self._utc_date(closing_moment), self.day1)
        self.assertEqual(local_date_of(closing_moment), self.day2)

        with patch('django.utils.timezone.now', return_value=closing_moment):
            response = self.api.post(
                f'/api/sessions/{session.id}/close/',
                {'counts': {'hundreds': 1, 'fifties': 1}},
                format='json',
            )

        self.assertEqual(response.status_code, 200, response.data)
        session.refresh_from_db()
        self.assertEqual(session.status, Session.STATUS_CLOSED)
        self.assertEqual(session.business_day, self.day1)   # never rewritten
        self.assertEqual(session.sales_total, Decimal('50.00'))
        self.assertEqual(session.expected_cash, Decimal('150.00'))
        self.assertEqual(session.counted_cash, Decimal('150.00'))
        self.assertIsNotNone(session.closed_at)
        self.assertEqual(
            self._utc_date(session.closed_at), self._utc_date(closing_moment)
        )


class DashboardPromptNeverClosesTests(CarryoverTestBase):
    """The dashboard's earlier-day notice is read-only, and only the explicit
    close endpoint ever closes a shift."""

    def _carried_state(self):
        session = self._open_session()
        self._make_cash_sale(Decimal('20.00'), at=self._at(self.day1, 10, 0))
        return session

    def test_dashboard_reads_report_the_carryover_and_close_nothing(self):
        session = self._carried_state()

        with patch('django.utils.timezone.now',
                   return_value=self._at(self.day2, 9, 0)):
            session_payload = self.api.get('/api/dashboard/sessions/current/')
            self.assertEqual(session_payload.status_code, 200, session_payload.data)
            data = session_payload.json()
            # Today's list is empty (the shift started yesterday), but the
            # shift is still OPEN — the same answer Sales and Close get from
            # /api/sessions/current/. This state historically produced the
            # contradictory "No open shift" + close-link dashboard card.
            self.assertIs(data['open'], True)
            self.assertEqual(data['previous_day_count'], 1)
            carried = data['previous_day_sessions'][0]
            self.assertEqual(carried['session_id'], session.id)
            self.assertEqual(carried['business_day'], self.day1.isoformat())
            self.assertIs(carried['can_close'], True)  # a link, not an action

            for url in ('/api/dashboard/sales/today/', '/api/dashboard/'):
                self.assertEqual(self.api.get(url).status_code, 200)

        self._assert_untouched(session)

    def test_repeated_dashboard_traffic_never_closes_the_carried_shift(self):
        session = self._carried_state()
        with patch('django.utils.timezone.now',
                   return_value=self._at(self.day2, 12, 0)):
            for _ in range(3):
                self.api.get('/api/dashboard/sessions/current/')
                self.api.get('/api/dashboard/')
        self._assert_untouched(session)

    def test_the_close_link_the_dashboard_shows_actually_closes(self):
        """The manual path the dashboard advertises still works end to end."""
        session = self._carried_state()
        with patch('django.utils.timezone.now',
                   return_value=self._at(self.day2, 15, 0)):
            response = self.api.post(
                f'/api/sessions/{session.id}/close/',
                {'counts': {'twenties': 6}},  # 100 float + 20 sales = 120
                format='json',
            )
        self.assertEqual(response.status_code, 200, response.data)
        session.refresh_from_db()
        self.assertEqual(session.status, Session.STATUS_CLOSED)
        self.assertEqual(session.expected_cash, Decimal('120.00'))
        self.assertEqual(session.counted_cash, Decimal('120.00'))
        self.assertEqual(session.closed_by, self.manager)


class MultiDayCarryoverStateTests(CarryoverTestBase):
    """One unclosed shift carries across TWO midnights with intact state."""

    def test_current_reports_the_same_shift_on_day2_and_day3(self):
        session = self._open_session(starting_cash='100.00')
        snapshot = {
            'business_day': session.business_day,
            'starting_cash': session.starting_cash,
            'cashier': session.cashier,
            'opened_at': session.opened_at,
            'counted_cash': session.counted_cash,
            'expected_cash': session.expected_cash,
        }

        for day in (self.day2, self.day3):
            with self.subTest(day=day), patch(
                'django.utils.timezone.now', return_value=self._at(day, 9, 0)
            ):
                response = self.api.get(
                    f'/api/sessions/current/?register={self.register.id}'
                )
                self.assertEqual(response.status_code, 200, response.data)
                self.assertIs(response.data['open'], True)
                self.assertIs(response.data['carriedOver'], True)
                self.assertEqual(response.data['sessionId'], str(session.id))
                self.assertEqual(response.data['day'], self.day1.isoformat())
            self._assert_untouched(session, snapshot)

    def test_sales_from_three_days_all_reconcile_on_a_day4_close(self):
        session = self._open_session(starting_cash='100.00')
        self._make_cash_sale(Decimal('25.00'), at=self._at(self.day1, 10, 0))
        self._make_cash_sale(Decimal('15.00'), at=self._at(self.day2, 10, 0))
        self._make_cash_sale(Decimal('10.00'), at=self._at(self.day3, 10, 0))

        # Every sale, from all three days, belongs to the one carried row.
        for sale in Sale.objects.order_by('pk'):
            self.assertEqual(sale.session, session)

        with patch('django.utils.timezone.now',
                   return_value=self._at(self.day4, 9, 0)):
            response = self.api.post(
                f'/api/sessions/{session.id}/close/',
                {'counts': {'hundreds': 1, 'fifties': 1}},  # 100 + 50
                format='json',
            )
        self.assertEqual(response.status_code, 200, response.data)
        session.refresh_from_db()
        self.assertEqual(session.status, Session.STATUS_CLOSED)
        self.assertEqual(session.sales_total, Decimal('50.00'))
        self.assertEqual(session.expected_cash, Decimal('150.00'))
        self.assertEqual(session.counted_cash, Decimal('150.00'))
        self.assertEqual(session.variance, Decimal('0.00'))
        self.assertEqual(session.business_day, self.day1)   # day never rewritten
        self.assertEqual(session.cashier, self.manager)     # ownership carried

    def test_no_session_row_is_created_during_carryover(self):
        """Carryover reuses the one row: no second open session may appear
        across the rollovers (the register stays single-shift)."""
        session = self._open_session()
        for day in (self.day2, self.day3):
            with patch('django.utils.timezone.now',
                       return_value=self._at(day, 9, 0)):
                resolve_open_session(self.manager)
            self.assertEqual(
                Session.objects.filter(register=self.register).count(), 1
            )
            self.assertEqual(
                Session.objects.filter(status=Session.STATUS_OPEN).get().pk,
                session.pk,
            )


class DashboardDateAttributionTests(CarryoverTestBase):
    """Dashboard KPIs bucket by SALE business day; the shift summary spans
    every day the carried shift stayed open."""

    def test_day2_sale_counts_on_day2_not_on_the_carryover_day(self):
        self._open_session()
        self._make_cash_sale(Decimal('25.00'), at=self._at(self.day1, 10, 0))
        self._make_cash_sale(Decimal('40.00'), at=self._at(self.day2, 10, 0))

        with patch('django.utils.timezone.now',
                   return_value=self._at(self.day2, 12, 0)):
            today = self.api.get('/api/dashboard/sales/today/').json()
            self.assertEqual(today['business_day'], self.day2.isoformat())
            # Only the day-2 sale is in "today"; the day-1 sale stays on day 1
            # even though both belong to the same carried-open shift.
            self.assertEqual(Decimal(today['today']['revenue']), Decimal('40.00'))
            self.assertEqual(today['today']['sales_count'], 1)

            period = self.api.get(
                f'/api/dashboard/sales/period/'
                f'?start={self.day1.isoformat()}'
                f'&end={(self.day2 + timedelta(days=1)).isoformat()}'
            ).json()
            self.assertEqual(Decimal(period['revenue']), Decimal('65.00'))
            self.assertEqual(period['sales_count'], 2)

        # The carried shift's own figures span both days it stayed open.
        from sales.summary import compute_session_summary
        summary = compute_session_summary(
            Session.objects.filter(status=Session.STATUS_OPEN).get().id
        )['summary']
        self.assertEqual(Decimal(summary['revenue']), Decimal('65.00'))
        self.assertEqual(summary['sale_count'], 2)
