from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .models import AppSetting
from .services import (
    DEFAULT_ON_ACCOUNT_LIMIT,
    DEFAULT_ON_ACCOUNT_LIMIT_KEY,
    get_default_on_account_limit,
    normalize_on_account_limit,
    set_default_on_account_limit,
)

User = get_user_model()

URL = '/api/settings/customers/'
KEY = DEFAULT_ON_ACCOUNT_LIMIT_KEY


class DefaultOnAccountLimitServiceTests(TestCase):
    def test_fresh_install_returns_zero(self):
        # The migration seeds the row, and the service reports 0 on a fresh DB.
        self.assertEqual(get_default_on_account_limit(), Decimal('0'))
        self.assertEqual(AppSetting.objects.get(key=KEY).value, '0')

    def test_missing_row_falls_back_to_zero(self):
        AppSetting.objects.filter(key=KEY).delete()

        self.assertEqual(get_default_on_account_limit(), Decimal('0'))

    def test_corrupt_stored_value_falls_back_to_zero(self):
        AppSetting.objects.update_or_create(key=KEY, defaults={'value': 'not-a-number'})

        self.assertEqual(get_default_on_account_limit(), Decimal('0'))

    def test_out_of_range_stored_value_falls_back_to_zero(self):
        AppSetting.objects.update_or_create(key=KEY, defaults={'value': '10000000000'})

        self.assertEqual(get_default_on_account_limit(), Decimal('0'))

    def test_default_constant_is_zero(self):
        # The whole feature leans on 0 being one number in one place.
        self.assertEqual(DEFAULT_ON_ACCOUNT_LIMIT, 0)

    def test_set_persists_and_reads_back(self):
        value = set_default_on_account_limit('1250.50')

        self.assertEqual(value, Decimal('1250.50'))
        self.assertEqual(get_default_on_account_limit(), Decimal('1250.50'))

        # A fresh query sees the persisted row, not just in-memory state.
        self.assertEqual(AppSetting.objects.get(key=KEY).value, '1250.5')

    def test_set_normalizes_trailing_zeros(self):
        set_default_on_account_limit('500.00')

        self.assertEqual(AppSetting.objects.get(key=KEY).value, '500')

    def test_normalize_rejects_non_numeric_out_of_range_and_imprecise(self):
        invalid = [
            None,
            True,
            False,
            '',
            '   ',
            'abc',
            'NaN',
            'Infinity',
            [],
            {},
            -0.01,
            '-5',
            10000000000,
            '9999999999.991',
            '12.345',
        ]

        for raw in invalid:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    normalize_on_account_limit(raw)

    def test_normalize_accepts_bounds_and_numeric_strings(self):
        self.assertEqual(normalize_on_account_limit(0), Decimal('0'))
        self.assertEqual(normalize_on_account_limit('0.00'), Decimal('0'))
        self.assertEqual(normalize_on_account_limit(500), Decimal('500'))
        self.assertEqual(normalize_on_account_limit('1250.5'), Decimal('1250.5'))
        self.assertEqual(
            normalize_on_account_limit('9999999999.99'), Decimal('9999999999.99')
        )

    def test_negative_and_precision_errors_are_distinct_messages(self):
        with self.assertRaisesMessage(
            ValueError, 'Enter an amount between 0 and 9999999999.99.'
        ):
            normalize_on_account_limit('-1')
        with self.assertRaisesMessage(
            ValueError, 'Enter an amount with at most 2 decimal places.'
        ):
            normalize_on_account_limit('12.345')


class CustomerSettingsApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='owner', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_get_returns_default_zero(self):
        response = self.client.get(URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {KEY: 0})

    def test_get_falls_back_to_zero_without_a_stored_row(self):
        AppSetting.objects.filter(key=KEY).delete()

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {KEY: 0})

    def test_patch_updates_persists_and_is_returned_by_later_reads(self):
        response = self.client.patch(URL, {KEY: 500}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {KEY: 500})
        self.assertEqual(AppSetting.objects.get(key=KEY).value, '500')

        # A new client (fresh request cycle) still sees the persisted value.
        later = APIClient()
        later.force_authenticate(self.user)
        self.assertEqual(later.get(URL).data, {KEY: 500})

    def test_put_updates_the_value(self):
        response = self.client.put(URL, {KEY: 1250.5}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {KEY: 1250.5})
        self.assertEqual(get_default_on_account_limit(), Decimal('1250.5'))

    def test_patch_accepts_numeric_strings(self):
        response = self.client.patch(URL, {KEY: '750.25'}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {KEY: 750.25})
        self.assertEqual(AppSetting.objects.get(key=KEY).value, '750.25')

    def test_patch_accepts_range_boundaries(self):
        for value in (0, 9999999999.99):
            with self.subTest(value=value):
                response = self.client.patch(URL, {KEY: value}, format='json')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, {KEY: value})

    def test_zero_is_stored_as_zero_not_treated_as_unset(self):
        response = self.client.patch(URL, {KEY: 0}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(AppSetting.objects.get(key=KEY).value, '0')
        self.assertEqual(get_default_on_account_limit(), Decimal('0'))

    def test_invalid_values_are_rejected_and_do_not_change_the_setting(self):
        self.client.patch(URL, {KEY: 250}, format='json')
        invalid = [None, True, '', 'abc', -1, '-0.01', 10000000000, 12.345, '12.345']

        for value in invalid:
            with self.subTest(value=value):
                response = self.client.patch(URL, {KEY: value}, format='json')

                self.assertEqual(response.status_code, 400)
                self.assertIn(KEY, response.data)
                self.assertTrue(response.data[KEY])
                self.assertEqual(get_default_on_account_limit(), Decimal('250'))

    def test_missing_field_is_rejected(self):
        response = self.client.patch(URL, {}, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn(KEY, response.data)

    def test_unknown_key_is_rejected(self):
        response = self.client.patch(URL, {KEY: 500, 'surprise': 1}, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(get_default_on_account_limit(), DEFAULT_ON_ACCOUNT_LIMIT)

    def test_non_object_body_is_rejected(self):
        response = self.client.patch(URL, [KEY], format='json')

        self.assertEqual(response.status_code, 400)

    def test_requires_authentication(self):
        anonymous = APIClient()

        self.assertIn(anonymous.get(URL).status_code, (401, 403))
        self.assertIn(anonymous.patch(URL, {KEY: 500}, format='json').status_code, (401, 403))

    def test_pricing_endpoint_is_unaffected(self):
        # The new route must not shadow the existing /api/settings/pricing/.
        response = self.client.get('/api/settings/pricing/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {'default_target_margin_percent': 15})


class CustomerSettingsAuthorizationTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username='cashier', password='pw', role='cashier')
        self.manager = User.objects.create_user(username='manager', password='pw', role='manager')

    def test_cashier_can_read_the_default(self):
        client = APIClient()
        client.force_authenticate(self.cashier)

        response = client.get(URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {KEY: 0})

    def test_cashier_cannot_update_the_default(self):
        client = APIClient()
        client.force_authenticate(self.cashier)

        response = client.patch(URL, {KEY: 999}, format='json')

        self.assertEqual(response.status_code, 403)
        self.assertEqual(get_default_on_account_limit(), DEFAULT_ON_ACCOUNT_LIMIT)

    def test_manager_can_update_the_default(self):
        client = APIClient()
        client.force_authenticate(self.manager)

        response = client.patch(URL, {KEY: 300}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {KEY: 300})
        self.assertEqual(get_default_on_account_limit(), Decimal('300'))
