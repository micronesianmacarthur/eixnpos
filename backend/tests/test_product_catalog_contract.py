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

User = get_user_model()

PRODUCTS_URL = '/api/products/'


class ProductCatalogContractTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='catalog-admin', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.category = Category.objects.create(name='General')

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
        # Not required, and not part of the creation payload: receiving owns it.

        self.assertEqual(product.cost, Decimal('0'))
        self.assertEqual(product.price, Decimal('0'))

    def test_create_ignores_submitted_supplier_cost_and_price(self):
        """Removed fields must not be accepted as catalog definition."""
        response = self.client.post(
            PRODUCTS_URL,
            {
                'name': 'Wireless Mouse',
                'category': self.category.id,
                'supplier': 999,
                'cost': '8.00',
                'price': '15.00',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertEqual(product.cost, Decimal('0'))
        self.assertEqual(product.price, Decimal('0'))
        self.assertFalse(
            hasattr(product, 'supplier'),
            'Product.supplier was dropped; catalog must not reference it',
        )

    def test_patch_does_not_change_cost_or_price(self):
        product = Product.objects.create(
            name='Legacy Widget',
            category=self.category,
            cost=Decimal('4.00'),
            price=Decimal('10.00'),
        )

        response = self.client.patch(
            f'{PRODUCTS_URL}{product.id}/',
            {'cost': '9.99', 'price': '19.99', 'name': 'Renamed'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.name, 'Renamed')
        self.assertEqual(product.cost, Decimal('4.00'))
        self.assertEqual(product.price, Decimal('10.00'))

    def test_existing_record_stays_readable_with_derived_cost_and_price(self):
        """Backward compatibility: catalog records still return cost/price."""
        product = Product.objects.create(
            name='Legacy Coffee',
            category=self.category,
            cost=Decimal('4.25'),
            price=Decimal('9.50'),
        )

        response = self.client.get(f'{PRODUCTS_URL}{product.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['cost'], '4.25')
        self.assertEqual(response.data['price'], '9.50')

    def test_create_requires_only_name_and_category(self):
        response = self.client.post(
            PRODUCTS_URL, {'name': 'Minimal Item', 'category': self.category.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)

    def test_no_initial_stock_receive_on_create(self):
        """Creating a product must not post a receive or open a lot."""
        from inventory.models import CostLayer

        response = self.client.post(
            PRODUCTS_URL,
            {'name': 'No Stock Yet', 'category': self.category.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertFalse(CostLayer.objects.filter(product=product).exists())


class NonStockPricingContractTests(TestCase):
    """A non-stock product is priced through the product API (T23).

    Non-stock products have no receiving flow, so the catalog is the only place
    their unit cost and selling price can come from. ``cost`` is optional
    (blank -> NULL, distinct from an explicit 0.00) and ``price`` is always
    concrete (blank -> 0.00). Stock products keep derived, read-only pricing.
    """

    def setUp(self):
        self.user = User.objects.create_user(
            username='pricing-admin', password='***', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.category = Category.objects.create(name='Utilities')

    def _create(self, **payload):
        data = {
            'name': 'Utility Token',
            'category': self.category.id,
            'non_stock': True,
        }
        data.update(payload)
        return self.client.post(PRODUCTS_URL, data, format='json')

    def test_create_non_stock_persists_unit_cost_and_selling_price(self):
        response = self._create(cost='5.00', price='5.00')

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertTrue(product.non_stock)
        self.assertEqual(product.cost, Decimal('5.00'))
        self.assertEqual(product.price, Decimal('5.00'))

    def test_blank_unit_cost_is_null_not_zero(self):
        """A blank cost means "no cost recorded"; 0.00 means "free to source"."""
        response = self._create(cost=None, price='1.00')

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertIsNone(product.cost)
        self.assertEqual(product.price, Decimal('1.00'))

        detail = self.client.get(f'{PRODUCTS_URL}{product.id}/')
        self.assertEqual(detail.status_code, 200)
        self.assertIsNone(detail.data['cost'])
        self.assertEqual(detail.data['price'], '1.00')

    def test_omitted_unit_cost_is_null(self):
        response = self._create(price='1.00')

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertIsNone(product.cost)

    def test_explicit_zero_cost_and_price_are_kept_as_zero(self):
        response = self._create(cost='0.00', price='0.00')

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertIsNotNone(product.cost)
        self.assertEqual(product.cost, Decimal('0.00'))
        self.assertEqual(product.price, Decimal('0.00'))

    def test_blank_selling_price_is_stored_as_zero(self):
        response = self._create(cost='2.00', price=None)

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertEqual(product.price, Decimal('0.00'))
        self.assertEqual(product.cost, Decimal('2.00'))

    def test_empty_string_inputs_are_treated_as_blank(self):
        """A form spells "left empty" as ``""``; that is blank, not invalid."""
        response = self._create(cost='', price='')

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertIsNone(product.cost)
        self.assertEqual(product.price, Decimal('0.00'))

    def test_patch_updates_non_stock_pricing_verbatim(self):
        product = Product.objects.create(
            name='Utility Token', category=self.category, non_stock=True,
            cost=Decimal('5.00'), price=Decimal('5.00'),
        )

        response = self.client.patch(
            f'{PRODUCTS_URL}{product.id}/',
            {'cost': '7.25', 'price': '9.99'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.cost, Decimal('7.25'))
        self.assertEqual(product.price, Decimal('9.99'))

        # Clearing the cost back to blank keeps the explicit price untouched.
        cleared = self.client.patch(
            f'{PRODUCTS_URL}{product.id}/', {'cost': None}, format='json')
        self.assertEqual(cleared.status_code, 200, cleared.data)
        product.refresh_from_db()
        self.assertIsNone(product.cost)
        self.assertEqual(product.price, Decimal('9.99'))

    def test_markup_margin_does_not_derive_a_non_stock_price(self):
        product = Product.objects.create(
            name='Utility Token', category=self.category, non_stock=True,
            cost=Decimal('5.00'), price=Decimal('5.00'),
        )

        response = self.client.patch(
            f'{PRODUCTS_URL}{product.id}/', {'markup_margin': '50'}, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.price, Decimal('5.00'))

    def test_selling_price_below_cost_is_allowed(self):
        """No cost/price relation is enforced: negative gross profit is legal."""
        response = self._create(cost='5.00', price='3.00')

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertEqual(product.price, Decimal('3.00'))

    def test_invalid_pricing_is_rejected_with_a_field_error(self):
        cases = [
            ({'cost': '-1.00'}, 'cost'),
            ({'price': '-0.01'}, 'price'),
            ({'cost': '1.005'}, 'cost'),
            ({'price': '1.005'}, 'price'),
            ({'cost': '10000000000.00'}, 'cost'),
            ({'price': '10000000000.00'}, 'price'),
            ({'cost': 'free'}, 'cost'),
        ]

        for payload, field in cases:
            with self.subTest(payload=payload):
                data = {'price': '5.00'}
                data.update(payload)
                response = self._create(**data)

                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn(field, response.data)
                self.assertFalse(
                    Product.objects.filter(name='Utility Token').exists(),
                    'an invalid price must write nothing',
                )

    def test_stock_product_still_ignores_submitted_pricing(self):
        """Stock pricing stays derived, even when a value would not parse."""
        response = self.client.post(
            PRODUCTS_URL,
            {
                'name': 'Stock Mug',
                'category': self.category.id,
                'cost': 'not-a-number',
                'price': '-5.00',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertFalse(product.non_stock)
        self.assertEqual(product.cost, Decimal('0'))
        self.assertEqual(product.price, Decimal('0'))

    def test_priced_non_stock_create_has_no_inventory_side_effects(self):
        from inventory.models import CostLayer, Receipt

        response = self._create(cost='5.00', price='5.00')

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertFalse(CostLayer.objects.filter(product=product).exists())
        self.assertFalse(Receipt.objects.exists())

        # Pricing through the catalog does not open a receiving path.
        receive = self.client.post(
            f'{PRODUCTS_URL}{product.id}/receive/', {}, format='json')
        self.assertEqual(receive.status_code, 400, receive.data)

    def test_non_stock_pricing_reaches_the_sale_line_snapshot(self):
        """The line snapshot reads the catalog pricing (cost may be null)."""
        from sales.models import Sale
        from sales.services import CartService

        priced = Product.objects.create(
            name='Utility Token', category=self.category, non_stock=True,
            cost=Decimal('5.00'), price=Decimal('5.00'),
        )
        service_fee = Product.objects.create(
            name='Service Fee', category=self.category, non_stock=True,
            cost=None, price=Decimal('1.00'),
        )
        sale = Sale.objects.create(cashier=self.user)
        cart = CartService(sale)

        priced_line = cart.add_item(priced, quantity=2)
        fee_line = cart.add_item(service_fee, quantity=1)

        self.assertEqual(priced_line.unit_price, Decimal('5.00'))
        self.assertEqual(priced_line.unit_cost, Decimal('5.00'))
        self.assertEqual(fee_line.unit_price, Decimal('1.00'))
        self.assertIsNone(fee_line.unit_cost)

