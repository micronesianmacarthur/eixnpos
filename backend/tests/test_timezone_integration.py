"""Integration: business timezone configuration drives localization end to end.

These tests walk the API surface the way the frontend does — first-launch
Business Information setup, then a Settings change — and assert that the
configured IANA zone actually changes what localized output is produced:

* ``/api/business/`` GET/POST/PATCH read, create and persist the zone;
* ``/api/auth/me/`` and ``/api/auth/business-info/`` echo the resolved zone
  (``business_timezone`` is what ``frontend/src/datetime.ts`` consumes);
* ``/api/dashboard/sales/today/`` buckets and renders in the business zone
  (``business_timezone`` + ``generated_at`` offset);
* ``local_date_of`` — the business-day boundary used by sessions and the
  dashboard — follows the configured zone, not UTC.

Failure of any of these means a timezone configuration or localization
regression: either the zone cannot be set, or it is set but timestamps and
day boundaries still use UTC.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone as dj_timezone
from rest_framework.test import APIClient

from business.models import BusinessInfo
from sessions.models import local_date_of

User = get_user_model()

#: UTC instant whose business-local date differs across the zones used here.
#: 2026-01-01 23:30 UTC is still Jan 1 in UTC, but Jan 2 in Tokyo (+09:00)
#: and Pohnpei (+11:00), and Jan 1 in New York (UTC-05:00).
BOUNDARY_UTC = datetime(2026, 1, 1, 23, 30, tzinfo=ZoneInfo('UTC'))


def _offset_suffix(iso: str) -> str:
    """'2026-01-02T08:30:00+09:00' -> '+09:00'."""
    return iso[iso.rindex('+') if '+' in iso else iso.rindex('-'):]


class TimezoneIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='owner', password='pw123456', role='admin',
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    # -- helpers ------------------------------------------------------------

    def _me_tz(self):
        response = self.client.get('/api/auth/me/')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data['business_timezone']

    def _today_payload(self):
        response = self.client.get('/api/dashboard/sales/today/')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def _assert_localized_to(self, expected_zone, expected_offset):
        """The whole localization chain reports and renders *expected_zone*."""
        self.assertEqual(self._me_tz(), expected_zone)
        payload = self._today_payload()
        self.assertEqual(payload['business_timezone'], expected_zone)
        self.assertEqual(_offset_suffix(payload['generated_at']), expected_offset)
        self.assertEqual(str(local_date_of(BOUNDARY_UTC).year), '2026')

    # -- default value ------------------------------------------------------

    def test_fresh_install_reports_utc_everywhere(self):
        self.assertEqual(BusinessInfo.get().timezone, '')

        response = self.client.get('/api/business/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], '')

        self._assert_localized_to('UTC', '+00:00')

    # -- first-launch onboarding --------------------------------------------

    def test_onboarding_sets_timezone_and_localization_follows(self):
        """First launch: the Business Information form POSTs the zone."""
        response = self.client.post('/api/business/', {
            'company_name': 'Corner Shop',
            'phone': '555-0100',
            'email': 'shop@example.com',
            'timezone': 'Asia/Tokyo',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['timezone'], 'Asia/Tokyo')

        # Persisted, echoed by every read surface, and used for rendering.
        self.assertEqual(BusinessInfo.get().timezone, 'Asia/Tokyo')
        self._assert_localized_to('Asia/Tokyo', '+09:00')

    # -- changing the zone in settings ---------------------------------------

    def test_settings_change_updates_localization(self):
        self.client.patch('/api/business/', {'timezone': 'Asia/Tokyo'}, format='json')

        response = self.client.patch(
            '/api/business/', {'timezone': 'Pacific/Pohnpei'}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], 'Pacific/Pohnpei')

        # +11:00 — the same UTC instant now renders a day ahead of UTC.
        self._assert_localized_to('Pacific/Pohnpei', '+11:00')
        self.assertEqual(
            local_date_of(BOUNDARY_UTC).isoformat(), '2026-01-02',
        )

    def test_negative_offset_zone_localizes_behind_utc(self):
        self.client.patch(
            '/api/business/', {'timezone': 'America/New_York'}, format='json',
        )
        self._assert_localized_to('America/New_York', '-05:00')
        self.assertEqual(
            local_date_of(BOUNDARY_UTC).isoformat(), '2026-01-01',
        )

    def test_clearing_to_utc_via_patch_restores_utc_localization(self):
        self.client.patch('/api/business/', {'timezone': 'Asia/Tokyo'}, format='json')

        response = self.client.patch('/api/business/', {'timezone': ''}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], '')

        self._assert_localized_to('UTC', '+00:00')
        self.assertEqual(
            local_date_of(BOUNDARY_UTC).isoformat(), '2026-01-01',
        )

    # -- failure paths --------------------------------------------------------

    def test_invalid_patch_is_rejected_and_localization_unchanged(self):
        self.client.patch('/api/business/', {'timezone': 'Asia/Tokyo'}, format='json')

        for value in ['Mars/Olympus', 'PST', '   ', 123]:
            with self.subTest(value=value):
                response = self.client.patch(
                    '/api/business/', {'timezone': value}, format='json',
                )
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn('timezone', response.data)

        # Stored value and every downstream localization surface are intact.
        self.assertEqual(BusinessInfo.get().timezone, 'Asia/Tokyo')
        self._assert_localized_to('Asia/Tokyo', '+09:00')

    def test_invalid_stored_zone_degrades_to_utc_localization(self):
        """A corrupted stored zone must never break rendering — it means UTC."""
        business = BusinessInfo.get()
        business.timezone = 'America/Chikago'  # typo that bypassed validation
        business.save()

        self._assert_localized_to('UTC', '+00:00')

    def test_business_info_endpoint_reports_configured_timezone(self):
        self.client.patch('/api/business/', {'timezone': 'Asia/Tokyo'}, format='json')

        response = self.client.get('/api/auth/business-info/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], 'Asia/Tokyo')
