from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from sessions.models import business_tzinfo

from .models import BusinessInfo

User = get_user_model()


class BusinessInfoModelTests(TestCase):
    def test_get_returns_a_singleton(self):
        first = BusinessInfo.get()
        second = BusinessInfo.get()

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(BusinessInfo.objects.count(), 1)

    def test_is_complete_requires_name_phone_and_email(self):
        business = BusinessInfo.get()
        self.assertFalse(business.is_complete())

        business.company_name = 'Corner Shop'
        business.phone = '555-0100'
        self.assertFalse(business.is_complete())

        business.email = 'shop@example.com'
        self.assertTrue(business.is_complete())


class BusinessApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='owner', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_get_returns_business_info(self):
        business = BusinessInfo.get()
        business.company_name = 'Corner Shop'
        business.save()

        response = self.client.get('/api/business/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['company_name'], 'Corner Shop')

    def test_patch_updates_only_provided_fields(self):
        business = BusinessInfo.get()
        business.company_name = 'Corner Shop'
        business.phone = '555-0100'
        business.save()

        response = self.client.patch(
            '/api/business/',
            {'email': 'shop@example.com'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        business.refresh_from_db()
        self.assertEqual(business.company_name, 'Corner Shop')
        self.assertEqual(business.phone, '555-0100')
        self.assertEqual(business.email, 'shop@example.com')

    def test_business_api_requires_authentication(self):
        anonymous = APIClient()

        response = anonymous.get('/api/business/')

        self.assertIn(response.status_code, (401, 403))


class BusinessApiAuthorizationTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username='cashier', password='pw', role='cashier')
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)

    def test_cashier_can_get_business_info(self):
        response = self.client.get('/api/business/')

        self.assertEqual(response.status_code, 200)

    def test_cashier_cannot_patch_business_info(self):
        response = self.client.patch(
            '/api/business/',
            {'company_name': 'Hacked'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_cashier_cannot_post_business_info(self):
        response = self.client.post(
            '/api/business/',
            {'company_name': 'Hacked'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_cashier_cannot_change_backup_path(self):
        response = self.client.patch(
            '/api/business/',
            {'backup_path': '/tmp/evil'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_cashier_cannot_change_timezone(self):
        response = self.client.patch(
            '/api/business/',
            {'timezone': 'Asia/Tokyo'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(BusinessInfo.get().timezone, '')


class BusinessTimezoneApiTests(TestCase):
    """Read/write contract for the business timezone (IANA name)."""

    def setUp(self):
        self.user = User.objects.create_user(username='owner', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _store_timezone(self, value):
        business = BusinessInfo.get()
        business.timezone = value
        business.save()
        return business

    def test_timezone_defaults_to_blank_which_means_utc(self):
        response = self.client.get('/api/business/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], '')
        self.assertEqual(BusinessInfo.get().timezone, '')
        self.assertEqual(str(business_tzinfo()), 'UTC')

    def test_patch_persists_valid_timezone_and_get_returns_it(self):
        response = self.client.patch(
            '/api/business/',
            {'timezone': 'America/Los_Angeles'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], 'America/Los_Angeles')
        self.assertEqual(BusinessInfo.get().timezone, 'America/Los_Angeles')
        self.assertEqual(
            self.client.get('/api/business/').data['timezone'],
            'America/Los_Angeles',
        )

    def test_patch_trims_surrounding_whitespace_from_valid_zone(self):
        response = self.client.patch(
            '/api/business/',
            {'timezone': '  Europe/Berlin \n'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], 'Europe/Berlin')
        self.assertEqual(BusinessInfo.get().timezone, 'Europe/Berlin')

    def test_patch_with_empty_string_clears_to_utc(self):
        self._store_timezone('Asia/Tokyo')

        response = self.client.patch('/api/business/', {'timezone': ''}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], '')
        self.assertEqual(BusinessInfo.get().timezone, '')
        self.assertEqual(str(business_tzinfo()), 'UTC')

    def test_patch_rejects_invalid_timezones_without_changing_stored_value(self):
        self._store_timezone('Europe/Berlin')
        invalid_values = [
            'America/Chikago',
            'PST',
            'Sydney',
            '   ',
            'x' * 51,
            12345,
            None,
            ['America/Los_Angeles'],
            {'zone': 'UTC'},
        ]

        for value in invalid_values:
            with self.subTest(value=value):
                response = self.client.patch(
                    '/api/business/',
                    {'timezone': value},
                    format='json',
                )

                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn('timezone', response.data)
                self.assertEqual(BusinessInfo.get().timezone, 'Europe/Berlin')

    def test_partial_patch_without_timezone_leaves_it_untouched(self):
        self._store_timezone('Asia/Singapore')

        response = self.client.patch(
            '/api/business/',
            {'company_name': 'Corner Shop'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['timezone'], 'Asia/Singapore')
        self.assertEqual(BusinessInfo.get().timezone, 'Asia/Singapore')

    def test_invalid_stored_timezone_falls_back_to_utc(self):
        self._store_timezone('America/Chikago')
        self.assertEqual(str(business_tzinfo()), 'UTC')

        self._store_timezone('America/New_York')
        self.assertEqual(str(business_tzinfo()), 'America/New_York')
