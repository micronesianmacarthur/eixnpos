"""API contract for catalog-only product creation.

Product creation defines catalog items only: name, category, markup margin,
min stock, pack mapping, active and non-stock. Supplier, cost and price arrive
with stock receiving (or are derived from it), so they are readable but not
writable through the product endpoints. See
``docs/designs/catalog-receiving-fifo-design.md``.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from products.models import Category, Product
from suppliers.models import Supplier

User = get_user_model()

PRODUCTS_URL = '/api/products/'


class ProductCatalogContractTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='catalog-admin', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.category = Category.objects.create(name='General')
        self.supplier = Supplier.objects.create(name='Acme')

    def test_create_accepts_only_catalog_fields(self):
        response = self.client.post(
            PRODUCTS_URL,
            {
                'name': 'Blue Mug',
                'category': self.category.id,
                'markup_margin': '20',
                'min_stock': 3,
                'active': True,
                'non_stock': False,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertEqual(product.name, 'Blue Mug')
        self.assertEqual(product.markup_margin, Decimal('20'))
        self.assertEqual(product.min_stock, 3)
        # Not required, and not part of the creation payload.
        self.assertIsNone(product.supplier)
        self.assertEqual(product.cost, Decimal('0'))
        self.assertEqual(product.price, Decimal('0'))

    def test_create_ignores_submitted_supplier_cost_and_price(self):
        """Removed fields must not be accepted as catalog definition."""
        response = self.client.post(
            PRODUCTS_URL,
            {
                'name': 'Wireless Mouse',
                'category': self.category.id,
                'supplier': self.supplier.id,
                'cost': '8.00',
                'price': '15.00',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertIsNone(product.supplier)
        self.assertEqual(product.cost, Decimal('0'))
        self.assertEqual(product.price, Decimal('0'))

    def test_patch_does_not_change_supplier_cost_or_price(self):
        product = Product.objects.create(
            name='Legacy Widget',
            category=self.category,
            supplier=self.supplier,
            cost=Decimal('4.00'),
            price=Decimal('10.00'),
        )

        response = self.client.patch(
            f'{PRODUCTS_URL}{product.id}/',
            {'supplier': None, 'cost': '9.99', 'price': '19.99', 'name': 'Renamed'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.name, 'Renamed')
        self.assertEqual(product.supplier_id, self.supplier.id)
        self.assertEqual(product.cost, Decimal('4.00'))
        self.assertEqual(product.price, Decimal('10.00'))

    def test_existing_record_stays_readable_with_cost_price_and_supplier(self):
        """Backward compatibility: old catalog records keep returning values."""
        product = Product.objects.create(
            name='Legacy Coffee',
            category=self.category,
            supplier=self.supplier,
            cost=Decimal('4.25'),
            price=Decimal('9.50'),
        )

        response = self.client.get(f'{PRODUCTS_URL}{product.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['cost'], '4.25')
        self.assertEqual(response.data['price'], '9.50')
        self.assertEqual(response.data['supplier'], self.supplier.id)
        self.assertEqual(response.data['supplier_name'], 'Acme')

    def test_create_requires_only_name_and_category(self):
        response = self.client.post(
            PRODUCTS_URL, {'name': 'Minimal Item', 'category': self.category.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
