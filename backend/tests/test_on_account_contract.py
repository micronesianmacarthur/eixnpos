"""QE contract tests for the on-account customer controls (T19).

Covers the seams the sibling implementation tasks left thin:

* PATCH toggle edges — re-enabling charging after it was disabled (the stored
  limit was cleared to 0, so a bare ``allow_on_account_charge: true`` PATCH
  resolves the limit from stored state and must not 400), and enabling with an
  explicit limit.
* Response-shape regression for existing customers — ``balance``,
  ``allow_on_account_charge`` and ``on_account_limit`` are always returned and
  the retired ``credit_limit`` key never is.
* Cross-stack payload contract — the keys the New Customer form submits are a
  subset of the fields the serializer accepts, and the "On Account Limit"
  terminology used by the UI matches the backend validation copy.

The form/API behaviors themselves are covered by ``customers/tests.py``
(backend) and ``frontend/tests/unit/customersPage.test.tsx`` (frontend); this
module tests the edges and the contract *between* the two stacks.
"""
from decimal import Decimal
from pathlib import Path
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from customers.models import Customer

User = get_user_model()

CUSTOMERS_URL = '/api/customers/'
REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_FORM = REPO_ROOT / 'frontend' / 'src' / 'CustomersPage.tsx'


class OnAccountTogglePatchEdgeTests(TestCase):
    """PATCH toggle transitions, including the disable->re-enable round trip."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='onacct-admin', password='***', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def _create_disabled_customer(self, name='Re-enabled'):
        response = self.client.post(
            CUSTOMERS_URL, {'name': name}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return Customer.objects.get(name=name)

    def test_reenabling_after_disable_resolves_limit_from_stored_zero(self):
        # Disabling clears the stored limit to 0 (contract: "ignored or
        # cleared"). Re-enabling with no limit supplied therefore resolves to
        # the stored 0, which is accepted (non-negative) rather than rejected
        # as missing — otherwise a previously-revoked customer could never be
        # re-enabled without also re-entering a limit.
        customer = self._create_disabled_customer()

        off = self.client.patch(
            f'{CUSTOMERS_URL}{customer.id}/',
            {'allow_on_account_charge': False}, format='json')
        self.assertEqual(off.status_code, 200, off.data)

        on = self.client.patch(
            f'{CUSTOMERS_URL}{customer.id}/',
            {'allow_on_account_charge': True}, format='json')

        self.assertEqual(on.status_code, 200, on.data)
        customer.refresh_from_db()
        self.assertTrue(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('0.00'))

    def test_enabling_with_an_explicit_limit_persists_it(self):
        customer = self._create_disabled_customer()

        response = self.client.patch(
            f'{CUSTOMERS_URL}{customer.id}/',
            {'allow_on_account_charge': True, 'on_account_limit': '300.50'},
            format='json')

        self.assertEqual(response.status_code, 200, response.data)
        customer.refresh_from_db()
        self.assertTrue(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('300.50'))

    def test_negative_limit_rejected_on_patch_even_when_disabling(self):
        customer = Customer.objects.create(
            name='Patch Negative', allow_on_account_charge=True,
            on_account_limit=Decimal('50.00'))

        response = self.client.patch(
            f'{CUSTOMERS_URL}{customer.id}/',
            {'allow_on_account_charge': False, 'on_account_limit': '-1'},
            format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('on_account_limit', response.data)
        customer.refresh_from_db()
        # The failed PATCH must not have half-applied: still allowed, limit
        # untouched.
        self.assertTrue(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('50.00'))


class OnAccountResponseRegressionTests(TestCase):
    """Existing customer reads keep their shape; retired keys stay retired."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='onacct-read', password='***', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.customer = Customer.objects.create(
            name='Legacy Trader', phone='555-0100',
            allow_on_account_charge=True, on_account_limit=Decimal('120.00'))

    def test_detail_returns_controls_and_balance_without_credit_limit(self):
        response = self.client.get(f'{CUSTOMERS_URL}{self.customer.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Decimal(response.data['balance']), Decimal('0.00'))
        self.assertTrue(response.data['allow_on_account_charge'])
        self.assertEqual(
            Decimal(response.data['on_account_limit']), Decimal('120.00'))
        self.assertNotIn('credit_limit', response.data)

    def test_list_rows_carry_the_same_contract(self):
        response = self.client.get(CUSTOMERS_URL)

        self.assertEqual(response.status_code, 200)
        rows = response.data['results'] if isinstance(response.data, dict) \
            else response.data
        row = next(r for r in rows if r['name'] == 'Legacy Trader')
        for key in ('balance', 'allow_on_account_charge', 'on_account_limit'):
            self.assertIn(key, row)
        self.assertNotIn('credit_limit', row)


class OnAccountCrossStackContractTests(TestCase):
    """The New Customer form payload and terminology match the API contract."""

    def test_form_payload_keys_are_api_writable_fields(self):
        source = FRONTEND_FORM.read_text(encoding='utf-8')
        # The submit block builds the create/update payload; every key it sends
        # must be writable through the serializer (balance is read-only,
        # credit_limit no longer exists).
        match = re.search(
            r'(?:const\s+)?payload[^=]*=\s*\{(.*?)\}', source, re.S)
        self.assertIsNotNone(match, 'Could not locate the submit payload')
        block = re.sub(r'//[^\n]*', '', match.group(1))  # drop JS comments
        payload_keys = set(re.findall(r'(\w+):', block))
        writable = {
            'name', 'phone', 'allow_on_account_charge',
            'on_account_limit', 'notes',
        }
        self.assertLessEqual(
            payload_keys, writable,
            f'Form payload sends keys the API does not accept: '
            f'{sorted(payload_keys - writable)}')

    def test_on_account_limit_terminology_matches_across_stacks(self):
        frontend = FRONTEND_FORM.read_text(encoding='utf-8')
        self.assertIn('On Account Limit', frontend)
        self.assertNotIn('Credit limit', frontend)
        self.assertNotIn('Credit Limit', frontend)

        backend_source = (
            (REPO_ROOT / 'backend' / 'customers' / 'views.py')
            .read_text(encoding='utf-8'))
        self.assertIn('On account limit', backend_source)
        self.assertNotIn('Credit limit', backend_source)
