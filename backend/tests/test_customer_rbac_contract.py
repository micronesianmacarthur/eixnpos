"""Cross-stack contract tests for Manager-tier customer permissions.

Parents (wt/t_ade5b77a backend, wt/t_a780a116 frontend) widened customer
create/update to manager-tier roles while keeping DELETE admin-only, and added
role gating to the customer UI. This module pins the union of both stacks:

* the explicit permission matrix — admin allowed, manager allowed, cashier
  denied — for customer creation and for enabling Allow On Account Charge plus
  setting On Account Limit (the parent suite covers manager/cashier in depth;
  an explicit admin *create* row was missing);
* boundary coverage for ``on_account_limit`` (max_digits, three-decimal input,
  negative value on PATCH — the parent only exercised the negative value on
  POST);
* a file-level contract that the frontend role mirror
  (``frontend/src/roles.ts``) and the CustomersPage gating stay in sync with
  the authoritative backend role model (``backend/accounts/roles.py``) and the
  viewset guards, so neither stack can silently drift.
"""

import re
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounts import roles as backend_roles
from customers.models import Customer

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES_TS = REPO_ROOT / 'frontend' / 'src' / 'roles.ts'
CUSTOMERS_PAGE = REPO_ROOT / 'frontend' / 'src' / 'CustomersPage.tsx'
CUSTOMERS_VIEWS = REPO_ROOT / 'backend' / 'customers' / 'views.py'

User = get_user_model()

CUSTOMER_URL = '/api/customers/'

# DecimalField: max_digits=12, decimal_places=2 → 10 integer digits max.
MAX_STORED_LIMIT = Decimal('9999999999.99')


class CustomerPermissionMatrixTests(TestCase):
    """API matrix: admin allowed, manager allowed, cashier denied."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='matrix-admin', password='***', role='admin'
        )
        self.manager = User.objects.create_user(
            username='matrix-manager', password='***', role='manager'
        )
        self.cashier = User.objects.create_user(
            username='matrix-cashier', password='***', role='cashier'
        )
        self.client = APIClient()

    def _create_payload(self, name):
        return {
            'name': name,
            'phone': '555-0400',
            'allow_on_account_charge': True,
            'on_account_limit': '300.00',
        }

    def test_admin_can_create_customer_with_on_account_controls(self):
        """Admin row of the matrix: create + toggle + limit still allowed."""
        self.client.force_authenticate(self.admin)
        resp = self.client.post(CUSTOMER_URL, self._create_payload('Admin Row'),
                                format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        customer = Customer.objects.get(name='Admin Row')
        self.assertTrue(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('300.00'))
        self.assertEqual(customer.balance, Decimal('0.00'))

    def test_manager_can_create_customer_with_on_account_controls(self):
        """Manager row of the matrix: the widened permission actually holds."""
        self.client.force_authenticate(self.manager)
        resp = self.client.post(CUSTOMER_URL, self._create_payload('Manager Row'),
                                format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        customer = Customer.objects.get(name='Manager Row')
        self.assertTrue(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('300.00'))

    def test_cashier_cannot_create_customer(self):
        """Denied row of the matrix: no creation, no partial write."""
        self.client.force_authenticate(self.cashier)
        resp = self.client.post(CUSTOMER_URL,
                                self._create_payload('Cashier Row'), format='json')
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(Customer.objects.filter(name='Cashier Row').exists())

    def test_cashier_cannot_enable_on_account_or_set_limit(self):
        """Denied row of the matrix: PATCH of the on-account controls."""
        customer = Customer.objects.create(name='Cashier Target')
        self.client.force_authenticate(self.cashier)
        resp = self.client.patch(
            f'{CUSTOMER_URL}{customer.id}/',
            {'allow_on_account_charge': True, 'on_account_limit': '500.00'},
            format='json',
        )
        self.assertEqual(resp.status_code, 403)
        customer.refresh_from_db()
        self.assertFalse(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('0.00'))

    def test_manager_can_enable_on_account_and_set_limit(self):
        """Manager row of the matrix: PATCH toggle + limit succeeds."""
        customer = Customer.objects.create(name='Manager Target')
        self.client.force_authenticate(self.manager)
        resp = self.client.patch(
            f'{CUSTOMER_URL}{customer.id}/',
            {'allow_on_account_charge': True, 'on_account_limit': '500.00'},
            format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        customer.refresh_from_db()
        self.assertTrue(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('500.00'))


class OnAccountLimitBoundaryTests(TestCase):
    """Validation/boundary coverage for on_account_limit (manager writes)."""

    def setUp(self):
        self.manager = User.objects.create_user(
            username='limit-manager', password='***', role='manager'
        )
        self.client = APIClient()
        self.client.force_authenticate(self.manager)

    def test_limit_at_max_digits_is_accepted(self):
        """9999999999.99 (12 digits, 2 dp) is exactly at the DecimalField cap."""
        resp = self.client.post(
            CUSTOMER_URL,
            {'name': 'Max Limit', 'allow_on_account_charge': True,
             'on_account_limit': str(MAX_STORED_LIMIT)},
            format='json',
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        customer = Customer.objects.get(name='Max Limit')
        self.assertEqual(customer.on_account_limit, MAX_STORED_LIMIT)

    def test_limit_beyond_max_digits_is_rejected(self):
        """One more integer digit overflows max_digits=12 → field error, 400."""
        resp = self.client.post(
            CUSTOMER_URL,
            {'name': 'Overflow Limit', 'allow_on_account_charge': True,
             'on_account_limit': '99999999999.99'},
            format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('on_account_limit', resp.data)
        self.assertFalse(Customer.objects.filter(name='Overflow Limit').exists())

    def test_three_decimal_limit_is_rejected(self):
        """decimal_places=2: '100.005' must not be silently rounded."""
        resp = self.client.post(
            CUSTOMER_URL,
            {'name': 'Fraction Limit', 'allow_on_account_charge': True,
             'on_account_limit': '100.005'},
            format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('on_account_limit', resp.data)

    def test_negative_limit_via_patch_is_rejected(self):
        """The parent suite covers the negative value on POST; pin PATCH too."""
        customer = Customer.objects.create(name='Negative Patch')
        resp = self.client.patch(
            f'{CUSTOMER_URL}{customer.id}/',
            {'allow_on_account_charge': True, 'on_account_limit': '-1.00'},
            format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('on_account_limit', resp.data)
        customer.refresh_from_db()
        self.assertFalse(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('0.00'))


class FrontendBackendRoleContractTests(TestCase):
    """File-level parity between the frontend role mirror and the backend."""

    def read(self, path):
        return path.read_text(encoding='utf-8')

    def test_frontend_manager_roles_match_backend(self):
        """roles.ts MANAGER_ROLES must mirror accounts/roles.py MANAGER_ROLES."""
        ts = self.read(ROLES_TS)
        match = re.search(r"MANAGER_ROLES:\s*readonly Role\[\]\s*=\s*\[([^\]]*)\]",
                          ts)
        self.assertIsNotNone(match,
                             'frontend/src/roles.ts no longer declares '
                             'MANAGER_ROLES; the backend mirror broke')
        ts_roles = {r.strip().strip("'\"") for r in match.group(1).split(',')}
        self.assertEqual(ts_roles, set(backend_roles.MANAGER_ROLES))
        # The backend must actually contain every role the UI offers.
        self.assertIn('manager', ts_roles)
        self.assertIn('admin', ts_roles)

    def test_frontend_admin_role_matches_backend(self):
        ts = self.read(ROLES_TS)
        match = re.search(r"ADMIN_ROLE:\s*Role\s*=\s*'([^']+)'", ts)
        self.assertIsNotNone(match, 'frontend/src/roles.ts ADMIN_ROLE missing')
        self.assertEqual(match.group(1), backend_roles.ADMIN_ROLE)

    def test_viewset_gates_create_update_on_manager_role(self):
        """The backend guard must be manager-tier (not the old admin-only one)."""
        views = self.read(CUSTOMERS_VIEWS)
        self.assertIn('def perform_create(self, serializer):', views)
        self.assertIn('def perform_update(self, serializer):', views)
        perform_create = views.split('def perform_create(self, serializer):')[1]
        perform_update = views.split('def perform_update(self, serializer):')[1]
        self.assertIn('_assert_manager()', perform_create,
                      'customer create no longer gated on manager-tier roles')
        self.assertIn('_assert_manager()', perform_update,
                      'customer update no longer gated on manager-tier roles')
        # DELETE must stay admin-only — the widen must not leak to destroy.
        destroy = views.split('def destroy(self, request')[1]
        self.assertIn('_assert_admin()', destroy)

    def test_customers_page_gates_via_shared_predicates(self):
        """The UI must use hasManagerRole/hasAdminRole, not inline comparisons."""
        page = self.read(CUSTOMERS_PAGE)
        self.assertIn("from './roles'", page,
                      'CustomersPage must import the shared role predicates')
        self.assertNotRegex(
            page, r"role\s*===\s*'(manager|admin)'",
            'inline role comparison crept back into CustomersPage; use roles.ts',
        )
        self.assertIn('hasManagerRole', page)
        self.assertIn('hasAdminRole', page)
