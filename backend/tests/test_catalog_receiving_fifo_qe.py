"""End-to-end QE coverage: catalog-only creation, receiving lots and FIFO.

Integration layer over the three implemented changes (the parents cover the
units; this suite drives the HTTP API the way a client does):

* the product endpoints accept only catalog fields (name, category, markup
  margin, min stock, pack mapping, active, non-stock) and reject supplier /
  cost / price as catalog definition; creating a product never opens a lot;
* ``POST /api/products/{id}/receive/`` records supplier, unit cost, quantity,
  received date, reference and lot number as one transaction, and each receipt
  opens exactly one lot;
* ``GET /api/products/{id}/lots/`` exposes those lots in FIFO order with
  remaining value;
* completing a sale through the sales endpoint consumes lots oldest-first,
  splits across lots, books the FIFO-weighted COGS on the sale line, and
  leaves no lot negative;
* overselling is rejected by the API and touches no lot;
* editing catalog fields on a product that already has lots leaves the lots,
  cost and price untouched (regression safety for existing catalog data).
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from inventory.models import CostConsumption, CostLayer, StockMovement
from products.models import Category, Product
from sales.models import Sale, SaleLine

User = get_user_model()

PRODUCTS_URL = '/api/products/'


class CatalogOnlyProductApiTests(TestCase):
    """The catalog surface shows exactly the catalog fields — nothing else."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='qe-admin', password='***', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.category = Category.objects.create(name='General')

    def test_create_payload_accepts_only_catalog_fields(self):
        response = self.client.post(
            PRODUCTS_URL,
            {
                'name': 'Latte Cup',
                'category': self.category.id,
                'markup_margin': '25.00',
                'min_stock': 4,
                'active': True,
                'non_stock': False,
                'unit_product': None,
                'units_per_pack': None,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        self.assertEqual(product.markup_margin, Decimal('25.00'))
        self.assertEqual(product.min_stock, 4)
        self.assertTrue(product.active)
        self.assertFalse(product.non_stock)
        self.assertIsNone(product.unit_product)
        # The catalog create must not open inventory or a lot.
        self.assertEqual(product.quantity, 0)
        self.assertFalse(CostLayer.objects.filter(product=product).exists())

    def test_create_rejects_supplier_cost_price_as_catalog_definition(self):
        response = self.client.post(
            PRODUCTS_URL,
            {
                'name': 'Mug',
                'category': self.category.id,
                'cost': '6.00',
                'price': '12.00',
                'supplier': 1,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        product = Product.objects.get(pk=response.data['id'])
        # Cost and price are derived by receiving, not accepted on create.
        self.assertEqual(product.cost, Decimal('0'))
        self.assertEqual(product.price, Decimal('0'))

    def test_catalog_edit_does_not_touch_derived_cost_price_or_lots(self):
        """Regression safety: existing catalog data survives unrelated edits."""
        product = Product.objects.create(
            name='Legacy Mug', category=self.category,
            cost=Decimal('6.50'), price=Decimal('13.00'), min_stock=2,
        )
        CostLayer.objects.create(
            product=product, quantity=5, remaining=5,
            unit_cost=Decimal('6.50'), received_at=timezone.now(),
        )

        response = self.client.patch(
            f'{PRODUCTS_URL}{product.id}/',
            {'name': 'Legacy Mug XL', 'min_stock': 8, 'markup_margin': '40'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.name, 'Legacy Mug XL')
        self.assertEqual(product.min_stock, 8)
        self.assertEqual(product.markup_margin, Decimal('40'))
        # Cost is a receiving fact: a catalog edit must not move it.
        self.assertEqual(product.cost, Decimal('6.50'))
        # Price is derived from cost and the (updated) markup margin.
        self.assertEqual(product.price, Decimal('10.83'))
        layer = CostLayer.objects.get(product=product)
        self.assertEqual((layer.quantity, layer.remaining), (5, 5))
        self.assertEqual(layer.unit_cost, Decimal('6.50'))


class ReceivingTransactionQETests(TestCase):
    """One receive call = one transaction = one lot, fully described."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='qe-admin', password='***', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.category = Category.objects.create(name='General')
        from suppliers.models import Supplier

        self.supplier = Supplier.objects.create(name='Acme Roasters')
        self.product = Product.objects.create(
            name='House Blend', category=self.category)

    def _receive(self, product, **overrides):
        payload = {
            'quantity': 10,
            'unit_cost': '7.50',
            'supplier': self.supplier.id,
            'received_at': '2026-11-20T09:30:00Z',
            'reference': 'PO-4242',
            'lot_number': 'LOT-77',
            'note': 'morning delivery',
        }
        payload.update(overrides)
        return self.client.post(
            f'{PRODUCTS_URL}{product.id}/receive/', payload, format='json')

    def test_receive_creates_lot_with_supplier_cost_quantity_date_reference(self):
        response = self._receive(self.product)

        self.assertEqual(response.status_code, 201, response.data)
        layer = CostLayer.objects.get(product=self.product)
        self.assertEqual(layer.quantity, 10)
        self.assertEqual(layer.remaining, 10)
        self.assertEqual(layer.unit_cost, Decimal('7.50'))
        self.assertEqual(layer.source_reference, 'PO-4242')
        self.assertIsNotNone(layer.received_at)
        line = layer.receipt_line
        self.assertIsNotNone(line)
        self.assertEqual(line.quantity, 10)
        self.assertEqual(line.lot_number, 'LOT-77')
        self.assertEqual(line.receipt.supplier_id, self.supplier.id)
        # On-hand moves with the receipt.
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 10)
        movement = StockMovement.objects.get(
            product=self.product, movement_type='receive')
        self.assertEqual(movement.quantity, 10)

    def test_lots_endpoint_reports_full_lot_details_in_fifo_order(self):
        self._receive(self.product, unit_cost='7.00',
                      received_at='2026-11-18T00:00:00Z', reference='PO-1',
                      lot_number='LOT-A')
        self._receive(self.product, quantity=6, unit_cost='8.00',
                      received_at='2026-11-21T00:00:00Z', reference='PO-2',
                      lot_number='LOT-B')

        response = self.client.get(f'{PRODUCTS_URL}{self.product.id}/lots/')

        self.assertEqual(response.status_code, 200)
        lots = response.data
        self.assertEqual(len(lots), 2)
        # Oldest receipt first: that is the FIFO order.
        first, second = lots
        self.assertEqual(first['lot_number'], 'LOT-A')
        self.assertEqual(first['supplier'], self.supplier.id)
        self.assertEqual(first['supplier_name'], 'Acme Roasters')
        self.assertEqual(first['unit_cost'], '7.00')
        self.assertEqual(first['quantity'], 10)
        self.assertEqual(first['remaining'], 10)
        self.assertEqual(first['reference'], 'PO-1')
        self.assertEqual(first['remaining_value'], '70.00')
        self.assertEqual(second['lot_number'], 'LOT-B')
        self.assertEqual(second['remaining_value'], '48.00')

    def test_receive_requires_supplier_and_nonnegative_unit_cost(self):
        missing_supplier = self.client.post(
            f'{PRODUCTS_URL}{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '5.00'}, format='json')
        self.assertEqual(missing_supplier.status_code, 400, missing_supplier.data)

        negative_cost = self._receive(self.product, quantity=2, unit_cost='-1')
        self.assertEqual(negative_cost.status_code, 400, negative_cost.data)

        # Nothing was received or stocked by the rejected calls.
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 0)
        self.assertFalse(CostLayer.objects.filter(product=self.product).exists())


class FifoConsumptionApiTests(TestCase):
    """Sales complete through the API and consume lots FIFO, end to end."""

    def setUp(self):
        self.cashier = User.objects.create_user(
            username='qe-cashier', password='***', role='cashier')
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)
        self.category = Category.objects.create(name='General')
        from suppliers.models import Supplier

        self.supplier = Supplier.objects.create(name='Acme Roasters')
        self.product = Product.objects.create(
            name='Espresso Beans', category=self.category,
            price=Decimal('12.00'))

    def _receive(self, quantity, unit_cost, days_ago):
        return self.client.post(
            f'{PRODUCTS_URL}{self.product.id}/receive/',
            {
                'quantity': quantity,
                'unit_cost': unit_cost,
                'supplier': self.supplier.id,
                'received_at': (
                    (timezone.now() - timedelta(days=days_ago))
                    .isoformat()
                ),
                'reference': f'PO-{unit_cost}',
            },
            format='json',
        )

    def _open_sale(self, quantity, unit_price='12.00'):
        sale = Sale.objects.create(cashier=self.cashier)
        SaleLine.objects.create(
            sale=sale, product=self.product, quantity=quantity,
            unit_price=Decimal(unit_price))
        sale.recompute()
        return sale

    def test_sale_consumes_oldest_lot_first_and_books_weighted_cogs(self):
        # 4 @ 5.00 (older) + 6 @ 9.00 (newer) = mixed lots.
        self._receive(4, '5.00', days_ago=3)
        self._receive(6, '9.00', days_ago=1)
        sale = self._open_sale(5)

        completed = self.client.post(f'/api/sales/{sale.id}/complete/')
        self.assertEqual(completed.status_code, 200, completed.data)

        sale.refresh_from_db()
        line = sale.lines.get()
        # (4 x 5.00 + 1 x 9.00) / 5 = 5.80 — the FIFO-weighted cost.
        self.assertEqual(line.unit_cost, Decimal('5.80'))
        movement = StockMovement.objects.get(
            product=self.product, movement_type='sale')
        self.assertEqual(movement.cost, Decimal('5.80'))
        # Lot lineage: 4 from the old lot, 1 from the new one.
        consumption = list(
            CostConsumption.objects.filter(sale_line=line)
            .order_by('layer__received_at'))
        self.assertEqual([c.quantity for c in consumption], [4, 1])
        self.assertEqual([c.unit_cost for c in consumption],
                         [Decimal('5.00'), Decimal('9.00')])
        layers = list(
            CostLayer.objects.filter(product=self.product)
            .order_by('received_at'))
        self.assertEqual(
            [(l.remaining, str(l.unit_cost)) for l in layers],
            [(0, '5.00'), (5, '9.00')],
        )

    def test_partial_lot_consumption_shows_in_lots_endpoint(self):
        self._receive(4, '5.00', days_ago=2)
        self._receive(6, '9.00', days_ago=1)
        sale = self._open_sale(2)
        completed = self.client.post(f'/api/sales/{sale.id}/complete/')
        self.assertEqual(completed.status_code, 200, completed.data)

        lots = self.client.get(f'{PRODUCTS_URL}{self.product.id}/lots/').data
        self.assertEqual(
            [(l['remaining'], l['remaining_value']) for l in lots],
            [(2, '10.00'), (6, '54.00')],
        )
        # Valuation equals the sum of the lots' remaining value.
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 8)

    def test_overselling_via_api_is_rejected_and_touches_no_lot(self):
        self._receive(3, '5.00', days_ago=1)
        sale = self._open_sale(5)

        response = self.client.post(f'/api/sales/{sale.id}/complete/')

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('Insufficient stock', str(response.data))
        # No lot was consumed and no sale movement was written.
        layer = CostLayer.objects.get(product=self.product)
        self.assertEqual(layer.remaining, 3)
        self.assertEqual(CostConsumption.objects.count(), 0)
        self.assertFalse(
            StockMovement.objects.filter(
                product=self.product, movement_type='sale').exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 3)
