from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from .models import Supplier
from .views import DUPLICATE_NAME_ERROR, SupplierSerializer

User = get_user_model()


class SupplierApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='owner', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_create_update_and_delete_supplier(self):
        create_response = self.client.post(
            '/api/suppliers/',
            {'name': 'Acme', 'contact_name': 'Jane', 'phone': '555-0100'},
            format='json',
        )

        self.assertEqual(create_response.status_code, 201)
        supplier_id = create_response.data['id']

        update_response = self.client.patch(
            f'/api/suppliers/{supplier_id}/',
            {'phone': '555-0199'},
            format='json',
        )

        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(update_response.data['phone'], '555-0199')

        delete_response = self.client.delete(f'/api/suppliers/{supplier_id}/')

        self.assertEqual(delete_response.status_code, 204)
        self.assertFalse(Supplier.objects.filter(pk=supplier_id).exists())

    def test_supplier_api_requires_authentication(self):
        anonymous = APIClient()

        response = anonymous.get('/api/suppliers/')

        self.assertIn(response.status_code, (401, 403))


class SupplierCreationApiTests(TestCase):
    """The inline create modal on the receive dialog submits only ``name``."""

    def setUp(self):
        self.user = User.objects.create_user(username='owner', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _create(self, **payload):
        return self.client.post('/api/suppliers/', payload, format='json')

    def test_create_returns_the_full_supplier_the_ui_needs(self):
        response = self._create(name='Acme Supplies')

        self.assertEqual(response.status_code, 201)
        self.assertIsInstance(response.data['id'], int)
        self.assertEqual(response.data['name'], 'Acme Supplies')
        self.assertEqual(response.data['contact_name'], '')
        self.assertEqual(response.data['email'], '')
        self.assertEqual(response.data['phone'], '')
        self.assertEqual(response.data['address'], '')
        self.assertEqual(response.data['notes'], '')
        self.assertIs(response.data['active'], True)
        self.assertIn('created_at', response.data)

    def test_create_trims_the_name_before_storing_it(self):
        response = self._create(name='  Acme Supplies  ')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['name'], 'Acme Supplies')
        self.assertEqual(Supplier.objects.get().name, 'Acme Supplies')

    def test_create_without_a_name_returns_an_actionable_name_error(self):
        response = self._create(phone='555-0100')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['name'], ['Supplier name is required.'])
        self.assertFalse(Supplier.objects.exists())

    def test_create_rejects_a_whitespace_only_name(self):
        response = self._create(name='   ')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['name'], ['Supplier name is required.'])
        self.assertFalse(Supplier.objects.exists())

    def test_create_rejects_a_duplicate_name_case_insensitively(self):
        Supplier.objects.create(name='Acme Supplies')

        response = self._create(name='acme supplies')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['name'], [DUPLICATE_NAME_ERROR])
        self.assertEqual(Supplier.objects.count(), 1)

    def test_create_rejects_a_duplicate_after_trimming(self):
        Supplier.objects.create(name='Acme Supplies')

        response = self._create(name='  ACME SUPPLIES ')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['name'], [DUPLICATE_NAME_ERROR])

    def test_create_rejects_a_name_longer_than_200_characters(self):
        response = self._create(name='x' * 201)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data['name'], ['Supplier name must be 200 characters or fewer.']
        )
        self.assertFalse(Supplier.objects.exists())

    def test_create_rejects_a_malformed_email(self):
        response = self._create(name='Acme Supplies', email='not-an-email')

        self.assertEqual(response.status_code, 400)
        self.assertIn('email', response.data)
        self.assertFalse(Supplier.objects.exists())

    def test_create_requires_authentication(self):
        anonymous = APIClient()

        response = anonymous.post('/api/suppliers/', {'name': 'Acme'}, format='json')

        self.assertIn(response.status_code, (401, 403))
        self.assertFalse(Supplier.objects.exists())

    def test_list_returns_a_plain_array(self):
        Supplier.objects.create(name='Acme')
        Supplier.objects.create(name='Beta')

        response = self.client.get('/api/suppliers/')

        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data, list)
        self.assertEqual([row['name'] for row in response.data], ['Acme', 'Beta'])

    def test_rename_to_an_existing_name_is_rejected(self):
        Supplier.objects.create(name='Acme')
        other = Supplier.objects.create(name='Beta')

        response = self.client.patch(
            f'/api/suppliers/{other.id}/', {'name': 'ACME'}, format='json'
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['name'], [DUPLICATE_NAME_ERROR])
        other.refresh_from_db()
        self.assertEqual(other.name, 'Beta')

    def test_case_only_rename_of_the_same_supplier_is_allowed(self):
        supplier = Supplier.objects.create(name='Acme')

        response = self.client.patch(
            f'/api/suppliers/{supplier.id}/', {'name': 'acme'}, format='json'
        )

        self.assertEqual(response.status_code, 200)
        supplier.refresh_from_db()
        self.assertEqual(supplier.name, 'acme')

    def test_database_rejects_a_case_insensitive_duplicate(self):
        Supplier.objects.create(name='Acme')

        with self.assertRaises(IntegrityError), transaction.atomic():
            Supplier.objects.create(name='ACME')

    def test_create_race_falls_back_to_a_field_error(self):
        """Two creates that both pass validation still yield a 400, not a 500."""
        Supplier.objects.create(name='Acme')

        with mock.patch.object(
            SupplierSerializer, 'validate_name', lambda self, value: value.strip()
        ):
            response = self._create(name='acme')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['name'], [DUPLICATE_NAME_ERROR])
        self.assertEqual(Supplier.objects.count(), 1)
