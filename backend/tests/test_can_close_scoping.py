"""Regression: the dashboard ``can_close`` flag equals the close API's rule.

``current_session_payload`` tags every open shift with ``can_close``, derived
from the same register-access rule the close endpoint enforces
(``SessionViewSet._register_access``: a register whose ``cashiers`` M2M is
empty, or which lists the caller). These tests pin that the two cannot drift:

* a manager who is not a listed cashier sees an excluded-register shift with
  ``can_close: False`` and an empty-cashiers-register shift with
  ``can_close: True``;
* whatever the dashboard advertises as closable, the sessions API actually
  serves and closes for the same caller — and whatever it marks not closable,
  the API refuses (404, no default-register fallback, shift stays open).

Mirror of the t_3cd817da property for *today's* shifts: a manager never gets
a close affordance for a session the close API will refuse.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from sessions.models import Register, Session, local_date_of

User = get_user_model()


class CanCloseScopingTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(
            username='manager', password='pw', role='manager',
        )
        self.cashier = User.objects.create_user(
            username='cashier', password='pw', role='cashier',
        )
        self.client = APIClient()
        self.today = local_date_of(timezone.now())
        # Seeded register with an empty cashiers M2M: operable by everyone.
        self.shared = (
            Register.objects.order_by('id').first()
            or Register.objects.create(name='Shared')
        )
        # A register whose explicit cashier list excludes the manager.
        self.excluded = Register.objects.create(name='Excluded', identifier='EXC')
        self.excluded.cashiers.set([self.cashier])

    def _open(self, register, **kwargs):
        kwargs.setdefault('cashier', self.cashier)
        kwargs.setdefault('register', register)
        kwargs.setdefault('business_day', self.today)
        return Session.objects.create(**kwargs)

    def _current(self):
        return self.client.get('/api/dashboard/sessions/current/').json()

    def test_manager_can_close_flag_differs_by_register_access(self):
        """Manager not in the cashiers M2M: ``can_close`` is False for a shift
        on the excluded register and True for one on the empty-cashiers
        register — while both shifts remain visible to them."""
        excluded_shift = self._open(self.excluded)
        shared_shift = self._open(self.shared)

        self.client.force_authenticate(self.manager)
        data = self._current()
        by_id = {s['session_id']: s for s in data['sessions']}
        self.assertEqual(set(by_id), {excluded_shift.id, shared_shift.id})
        self.assertIs(by_id[excluded_shift.id]['can_close'], False)
        self.assertIs(by_id[shared_shift.id]['can_close'], True)
        # The legacy single-object accessor carries the same flag as its
        # entry in the parallel list (it mirrors the FIRST open session).
        self.assertIs(
            data['session']['can_close'],
            by_id[data['session']['session_id']]['can_close'],
        )

    def test_listed_cashier_can_close_assigned_register_shift(self):
        """A caller listed in the register's cashiers M2M gets can_close True."""
        self._open(self.excluded)
        self.client.force_authenticate(self.cashier)
        self.assertIs(self._current()['sessions'][0]['can_close'], True)

    def test_advertised_close_link_matches_close_api_for_same_caller(self):
        """For a closable shift, GET /api/sessions/<id>/ is 200 and POST
        .../close/ is 200; for a non-closable shift both are refused (404 —
        the session must not silently resolve to the caller's default
        register) and the shift stays open."""
        excluded_shift = self._open(self.excluded)
        shared_shift = self._open(self.shared)

        self.client.force_authenticate(self.manager)
        data = self._current()
        by_id = {s['session_id']: s['can_close'] for s in data['sessions']}
        self.assertIs(by_id[excluded_shift.id], False)
        self.assertIs(by_id[shared_shift.id], True)

        # Closable: retrievable and closeable by the same caller.
        self.assertEqual(
            self.client.get(f'/api/sessions/{shared_shift.id}/').status_code, 200,
        )
        closed = self.client.post(
            f'/api/sessions/{shared_shift.id}/close/', {'counts': {}},
            format='json',
        )
        self.assertEqual(closed.status_code, 200)
        self.shared.refresh_from_db()
        self.assertEqual(
            Session.objects.get(pk=shared_shift.id).status,
            Session.STATUS_CLOSED,
        )

        # Not closable: the API refuses with 404 both times (never 200 by
        # falling back to the caller's default accessible register) and the
        # shift stays open.
        self.assertEqual(
            self.client.get(f'/api/sessions/{excluded_shift.id}/').status_code, 404,
        )
        refused = self.client.post(
            f'/api/sessions/{excluded_shift.id}/close/', {'counts': {}},
            format='json',
        )
        self.assertEqual(refused.status_code, 404)
        self.assertTrue(
            Session.objects.filter(
                pk=excluded_shift.id, status=Session.STATUS_OPEN,
            ).exists(),
        )
        # And exactly the advertised-closable shift was closed — not the
        # excluded one standing in for it.
        self.assertNotEqual(
            Session.objects.get(pk=shared_shift.id).status,
            Session.STATUS_OPEN,
        )
