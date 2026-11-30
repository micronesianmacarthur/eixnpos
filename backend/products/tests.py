from django.test import TestCase, SimpleTestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from decimal import Decimal
from suppliers.models import Supplier
from products.models import Product, Category
from products.pricing import price_from_cost
from inventory.models import StockMovement, CostLayer, Receipt, ReceiptLine

User = get_user_model()


class InventoryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='tester', password='pass', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = Supplier.objects.create(name='Acme')
        self.product = Product.objects.create(name='Widget', price=10, min_stock=5)

    def test_quantity_aggregation(self):
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=10)
        StockMovement.objects.create(product=self.product, movement_type='sale', quantity=-3)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 7)

    def test_receive_endpoint(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 4, 'note': 'delivery', 'unit_cost': '7.50',
                'supplier': self.supplier.id,
            },
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data['quantity'], 4)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 4)
        self.assertTrue(StockMovement.objects.filter(product=self.product, movement_type='receive').exists())

    def test_receive_creates_cost_layer(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 10, 'unit_cost': '7.00', 'supplier': self.supplier.id},
        )
        self.assertEqual(res.status_code, 201)
        layer = CostLayer.objects.get(product=self.product)
        self.assertEqual(layer.quantity, 10)
        self.assertEqual(layer.remaining, 10)
        self.assertEqual(layer.unit_cost, Decimal('7.00'))
        self.assertIsNotNone(layer.received_at)
        # layer source reference falls back to note when absent
        self.assertEqual(layer.source_reference, '')
        # stock quantity and cost-layer quantity stay in step for the receive
        m = StockMovement.objects.get(product=self.product, movement_type='receive')
        self.assertEqual(m.quantity, layer.quantity)
        # The layer is the product's receiving lot and traces to its line.
        self.assertIsNotNone(layer.receipt_line)
        self.assertEqual(layer.receipt_line.quantity, 10)

    def test_receive_source_reference_from_note(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 3, 'unit_cost': '5.00', 'note': 'PO-1234',
                'supplier': self.supplier.id,
            },
        )
        self.assertEqual(res.status_code, 201)
        layer = CostLayer.objects.get(product=self.product)
        self.assertEqual(layer.source_reference, 'PO-1234')

    def test_receive_explicit_source_reference(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 3, 'unit_cost': '5.00', 'source_reference': 'INV-99',
                'supplier': self.supplier.id,
            },
        )
        self.assertEqual(res.status_code, 201)
        layer = CostLayer.objects.get(product=self.product)
        self.assertEqual(layer.source_reference, 'INV-99')

    def test_receive_explicit_reference(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 2, 'unit_cost': '5.00', 'reference': 'PO-2026-07',
                'supplier': self.supplier.id,
            },
        )
        self.assertEqual(res.status_code, 201)
        receipt = Receipt.objects.get(pk=res.data['receipt_id'])
        self.assertEqual(receipt.reference, 'PO-2026-07')
        self.assertEqual(res.data['reference'], 'PO-2026-07')

    def test_receive_captures_lot_identity_received_date_and_supplier(self):
        received_at = '2026-05-04T09:30:00+11:00'
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 12,
                'unit_cost': '4.20',
                'supplier': self.supplier.id,
                'received_at': received_at,
                'reference': 'DN-5521',
                'lot_number': 'LOT-A17',
                'note': 'chilled delivery',
            },
            format='json',
        )
        self.assertEqual(res.status_code, 201)

        receipt = Receipt.objects.get(pk=res.data['receipt_id'])
        self.assertEqual(receipt.supplier, self.supplier)
        self.assertEqual(receipt.operator, self.user)
        self.assertEqual(receipt.reference, 'DN-5521')
        self.assertEqual(receipt.note, 'chilled delivery')
        self.assertEqual(receipt.received_at.isoformat(), '2026-05-03T22:30:00+00:00')

        line = ReceiptLine.objects.get(pk=res.data['receipt_line_id'])
        self.assertEqual(line.lot_number, 'LOT-A17')
        self.assertEqual(line.lot_identity, 'LOT-A17')
        self.assertEqual(line.quantity, 12)
        self.assertEqual(line.unit_cost, Decimal('4.20'))
        self.assertEqual(line.received_at, receipt.received_at)

        layer = CostLayer.objects.get(pk=res.data['cost_layer_id'])
        self.assertEqual(layer.receipt_line, line)
        self.assertEqual(layer.quantity, 12)
        self.assertEqual(layer.remaining, 12)
        self.assertEqual(layer.received_at, receipt.received_at)
        self.assertEqual(res.data['lot_identity'], 'LOT-A17')

    def test_receive_without_lot_number_derives_lot_identity(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '1.00', 'supplier': self.supplier.id},
        )
        self.assertEqual(res.status_code, 201)
        line = ReceiptLine.objects.get(pk=res.data['receipt_line_id'])
        self.assertEqual(line.lot_number, '')
        self.assertEqual(line.lot_identity, f'L{line.pk}')
        self.assertEqual(res.data['lot_identity'], f'L{line.pk}')

    def test_receive_creates_receipt_and_receipt_line(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 4, 'unit_cost': '7.50', 'note': 'PO-77',
                'supplier': self.supplier.id,
            },
        )
        self.assertEqual(res.status_code, 201)
        self.assertIn('receipt_id', res.data)
        self.assertIn('receipt_line_id', res.data)
        self.assertIn('movement_id', res.data)

        receipt = Receipt.objects.get(pk=res.data['receipt_id'])
        self.assertEqual(receipt.supplier, self.supplier)
        self.assertEqual(receipt.operator, self.user)
        self.assertIsNotNone(receipt.received_at)
        self.assertEqual(receipt.reference, 'PO-77')  # falls back to note
        self.assertEqual(receipt.note, 'PO-77')

        line = ReceiptLine.objects.get(pk=res.data['receipt_line_id'])
        self.assertEqual(line.receipt, receipt)
        self.assertEqual(line.product, self.product)
        self.assertEqual(line.quantity, 4)
        self.assertEqual(line.unit_cost, Decimal('7.50'))
        self.assertEqual(receipt.lines.count(), 1)

    def test_receive_records_the_supplier_per_transaction(self):
        other = Supplier.objects.create(name='Beta Supplies')
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '3.00', 'supplier': other.id},
        )
        self.assertEqual(res.status_code, 201)
        receipt = Receipt.objects.get(pk=res.data['receipt_id'])
        self.assertEqual(receipt.supplier, other)
        # The catalog carries no supplier: the transaction is the only record.
        self.assertFalse(hasattr(self.product, 'supplier'))

    def test_receive_rejects_missing_supplier(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '3.00'},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('supplier', res.data)
        self.assertEqual(Receipt.objects.count(), 0)

    def test_receive_rejects_nonexistent_supplier(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '3.00', 'supplier': 999999},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('Supplier does not exist', str(res.data['supplier']))
        self.assertEqual(Receipt.objects.count(), 0)

    def test_receive_rejects_missing_unit_cost(self):
        # Every received batch needs a cost basis; there is no product-level
        # cost to fall back to once the catalog is decoupled.
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'supplier': self.supplier.id},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('unit_cost', res.data)
        self.assertEqual(CostLayer.objects.count(), 0)

    def test_receive_rejects_invalid_received_at(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 2, 'unit_cost': '3.00',
                'supplier': self.supplier.id, 'received_at': 'not-a-date',
            },
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('received_at', res.data)
        self.assertEqual(Receipt.objects.count(), 0)

    def test_receive_rejects_non_numeric_quantity(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 'abc', 'unit_cost': '5.00', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('quantity', res.data)
        self.assertEqual(self.product.quantity, 0)
        self.assertFalse(StockMovement.objects.filter(product=self.product).exists())

    def test_receive_rejects_zero_or_negative_quantity(self):
        for bad in [0, -3]:
            res = self.client.post(
                f'/api/products/{self.product.id}/receive/',
                {'quantity': bad, 'unit_cost': '5.00', 'supplier': self.supplier.id},
                format='json',
            )
            self.assertEqual(res.status_code, 400, f'quantity={bad}')
            self.assertIn('quantity', res.data)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 0)
        self.assertEqual(CostLayer.objects.filter(product=self.product).count(), 0)

    def test_receive_rejects_non_numeric_unit_cost(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': 'abc', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('unit_cost', res.data)
        self.assertEqual(self.product.quantity, 0)
        self.assertFalse(StockMovement.objects.filter(product=self.product).exists())

    def test_receive_rejects_negative_unit_cost(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '-5', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('unit_cost', res.data)
        self.assertEqual(self.product.quantity, 0)

    def test_receive_accepts_zero_unit_cost(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '0.00', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 2)
        self.assertEqual(self.product.cost, Decimal('0.00'))
        self.assertEqual(self.product.price, Decimal('0.00'))

    def test_receive_unit_cost_is_persisted_to_cost_basis(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '7.50', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        self.product.refresh_from_db()
        self.assertEqual(self.product.cost, Decimal('7.50'))

    def test_receive_derives_retail_price_from_margin(self):
        # markup_margin 25% on a 8.00 unit cost -> 8.00 / 0.75 = 10.666...
        self.product.markup_margin = Decimal('25.00')
        self.product.save(update_fields=['markup_margin'])
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '8.00', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        self.product.refresh_from_db()
        self.assertEqual(self.product.cost, Decimal('8.00'))
        self.assertEqual(self.product.price, Decimal('10.67'))

    def test_receive_response_reports_the_persisted_retail_price(self):
        self.product.markup_margin = Decimal('15.00')
        self.product.save(update_fields=['markup_margin'])
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 3, 'unit_cost': '100.00', 'supplier': self.supplier.id},
            format='json',
        )

        self.assertEqual(res.status_code, 201)
        # 100.00 / (1 - 0.15) = 117.647... -> 117.65, rounded half-up to cents.
        self.assertEqual(res.data['price'], '117.65')
        self.assertEqual(res.data['cost'], '100.00')
        self.assertEqual(res.data['markup_margin'], '15.00')
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal('117.65'))

    def test_receive_persists_a_typed_retail_price_unchanged(self):
        # A manager-typed selling price is stored verbatim on the receipt line
        # and becomes the product's price; nothing derives or clamps it.
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 2,
                'unit_cost': '8.00',
                'supplier': self.supplier.id,
                'price': '12.34',
            },
            format='json',
        )

        self.assertEqual(res.status_code, 201, res.data)
        line = ReceiptLine.objects.get(product=self.product)
        self.assertEqual(line.retail_price, Decimal('12.34'))
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal('12.34'))
        self.assertEqual(res.data['price'], '12.34')

    def test_receive_accepts_a_typed_price_of_zero_and_below_cost(self):
        # 0 and prices below the unit cost are valid: no min tied to the cost.
        for typed, expected in (('0', Decimal('0.00')), ('0.01', Decimal('0.01'))):
            with self.subTest(price=typed):
                res = self.client.post(
                    f'/api/products/{self.product.id}/receive/',
                    {
                        'quantity': 1,
                        'unit_cost': '10.00',
                        'supplier': self.supplier.id,
                        'price': typed,
                    },
                    format='json',
                )
                self.assertEqual(res.status_code, 201, res.data)
                line = ReceiptLine.objects.filter(product=self.product).latest('id')
                self.assertEqual(line.retail_price, expected)
                self.product.refresh_from_db()
                self.assertEqual(self.product.price, expected)

    def test_receive_with_a_null_price_keeps_the_derived_price(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 1,
                'unit_cost': '10.00',
                'supplier': self.supplier.id,
                'price': None,
            },
            format='json',
        )

        self.assertEqual(res.status_code, 201, res.data)
        line = ReceiptLine.objects.get(product=self.product)
        self.assertIsNone(line.retail_price)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal('11.11'))  # 10% default margin
        self.assertEqual(res.data['price'], '11.11')

    def test_receive_rejects_a_negative_retail_price(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {
                'quantity': 1,
                'unit_cost': '10.00',
                'supplier': self.supplier.id,
                'price': '-1.00',
            },
            format='json',
        )

        self.assertEqual(res.status_code, 400)
        self.assertIn('price', res.data)
        self.assertEqual(Receipt.objects.count(), 0)
        self.assertEqual(ReceiptLine.objects.count(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal('10.00'))

    def test_receive_rejects_unit_cost_with_more_than_two_decimals(self):
        res = self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 1, 'unit_cost': '8.001', 'supplier': self.supplier.id},
            format='json',
        )

        self.assertEqual(res.status_code, 400)
        self.assertIn('unit_cost', res.data)
        self.assertEqual(CostLayer.objects.filter(product=self.product).count(), 0)

    def test_updating_margin_re_derives_price(self):
        self.client.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 2, 'unit_cost': '10.00', 'supplier': self.supplier.id},
            format='json',
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal('11.11'))  # 10% default margin

        res = self.client.patch(
            f'/api/products/{self.product.id}/',
            {'markup_margin': '50.00'},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal('20.00'))

    def test_low_stock(self):
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=3)
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_low_stock())

    def test_quantity_is_zero_without_movements(self):
        self.assertEqual(self.product.quantity, 0)

    def test_quantity_sums_all_movement_types(self):
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=10)
        StockMovement.objects.create(product=self.product, movement_type='sale', quantity=-4)
        StockMovement.objects.create(product=self.product, movement_type='damage', quantity=-1)
        StockMovement.objects.create(product=self.product, movement_type='adjustment', quantity=2)

        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 7)

    def test_low_stock_is_inclusive_of_minimum(self):
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=5)
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_low_stock())

    def test_not_low_stock_above_minimum(self):
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=6)
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_low_stock())

    def test_receive_requires_authentication(self):
        anonymous = APIClient()

        response = anonymous.post(
            f'/api/products/{self.product.id}/receive/',
            {'quantity': 1},
            format='json',
        )

        self.assertIn(response.status_code, (401, 403))


class ReceiveBoundsTests(TestCase):
    """BLOCKER B1: receive must bound and type-check quantity/unit_cost.

    1_000_000 is valid; above the bound, non-integral and boolean quantities,
    and NaN/Infinity/absurd-precision unit_cost values, must all be a clean
    400, never a 500 or a silent truncation.
    """

    def setUp(self):
        self.user = User.objects.create_user(username='recv', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.supplier = Supplier.objects.create(name='Acme')

    def _product(self):
        return Product.objects.create(name='Widget', price='10.00')

    def test_receive_accepts_upper_bound(self):
        product = self._product()
        response = self.client.post(
            f'/api/products/{product.id}/receive/',
            {'quantity': 1_000_000, 'unit_cost': '7.50', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['quantity'], 1_000_000)

    def test_receive_rejects_above_bound(self):
        product = self._product()
        for quantity in (1_000_001, 2 ** 63 - 1, 2 ** 63, 10 ** 25):
            response = self.client.post(
                f'/api/products/{product.id}/receive/',
                {'quantity': quantity, 'unit_cost': '7.50', 'supplier': self.supplier.id},
                format='json',
            )
            self.assertEqual(response.status_code, 400, f'quantity={quantity}')
            self.assertIn('quantity', response.data)

    def test_receive_rejects_non_integral_and_boolean(self):
        product = self._product()
        for quantity in (1.9, True):
            response = self.client.post(
                f'/api/products/{product.id}/receive/',
                {'quantity': quantity, 'unit_cost': '7.50', 'supplier': self.supplier.id},
                format='json',
            )
            self.assertEqual(response.status_code, 400, f'quantity={quantity!r}')
            self.assertIn('quantity', response.data)

    def test_receive_rejects_nan_infinity_and_absurd_precision_unit_cost(self):
        product = self._product()
        for unit_cost in ('NaN', 'Infinity', '1' * 60):
            response = self.client.post(
                f'/api/products/{product.id}/receive/',
                {'quantity': 1, 'unit_cost': unit_cost, 'supplier': self.supplier.id},
                format='json',
            )
            self.assertEqual(response.status_code, 400, f'unit_cost={unit_cost!r}')
            self.assertIn('unit_cost', response.data)

    def test_receive_stamps_the_operator(self):
        product = self._product()
        response = self.client.post(
            f'/api/products/{product.id}/receive/',
            {'quantity': 3, 'unit_cost': '7.50', 'supplier': self.supplier.id},
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        movement = StockMovement.objects.get(product=product, movement_type='receive')
        self.assertEqual(movement.adjusted_by, self.user)



class CatalogReceivingDecouplingTests(TestCase):
    """The catalog defines a product; receiving captures supplier/cost/date/lot."""

    def setUp(self):
        self.user = User.objects.create_user(username='catalog', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.supplier = Supplier.objects.create(name='Acme')
        self.category = Category.objects.create(name='Drinks')

    def _create_product(self, **extra):
        payload = {'name': 'Widget', 'category': self.category.id}
        payload.update(extra)
        return self.client.post('/api/products/', payload, format='json')

    def test_create_product_without_supplier_cost_or_price_succeeds(self):
        res = self._create_product()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['cost'], '0.00')
        self.assertEqual(res.data['price'], '0.00')
        self.assertNotIn('supplier', res.data)
        self.assertNotIn('supplier_name', res.data)

    def test_price_and_cost_are_not_catalog_writable(self):
        res = self._create_product(price='99.00', cost='42.00')
        self.assertEqual(res.status_code, 201, res.data)
        product = Product.objects.get(pk=res.data['id'])
        self.assertEqual(product.price, Decimal('0.00'))
        self.assertEqual(product.cost, Decimal('0.00'))

        # A PATCH cannot write them either: the only cost input is a receipt.
        patch = self.client.patch(
            f'/api/products/{product.id}/',
            {'price': '12.00', 'cost': '3.00'},
            format='json',
        )
        self.assertEqual(patch.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.price, Decimal('0.00'))
        self.assertEqual(product.cost, Decimal('0.00'))

    def test_lots_endpoint_returns_receive_lots_in_fifo_order(self):
        product = Product.objects.create(
            name='Widget', category=self.category, markup_margin=Decimal('25.00')
        )
        late = self.client.post(
            f'/api/products/{product.id}/receive/',
            {
                'quantity': 4, 'unit_cost': '9.00', 'supplier': self.supplier.id,
                'received_at': '2026-06-02T10:00:00+10:00',
                'reference': 'PO-2', 'lot_number': 'LOT-2',
            },
            format='json',
        )
        early = self.client.post(
            f'/api/products/{product.id}/receive/',
            {
                'quantity': 6, 'unit_cost': '5.00', 'supplier': self.supplier.id,
                'received_at': '2026-06-01T10:00:00+10:00',
                'reference': 'PO-1', 'lot_number': 'LOT-1',
            },
            format='json',
        )
        self.assertEqual(late.status_code, 201)
        self.assertEqual(early.status_code, 201)

        res = self.client.get(f'/api/products/{product.id}/lots/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual([lot['lot_number'] for lot in res.data], ['LOT-1', 'LOT-2'])
        first = res.data[0]
        self.assertEqual(first['quantity'], 6)
        self.assertEqual(first['remaining'], 6)
        self.assertEqual(first['unit_cost'], '5.00')
        self.assertEqual(first['reference'], 'PO-1')
        self.assertEqual(first['receipt_id'], early.data['receipt_id'])
        self.assertEqual(first['receipt_line_id'], early.data['receipt_line_id'])
        self.assertEqual(first['supplier_name'], 'Acme')

    def test_lots_endpoint_is_empty_for_a_product_never_received(self):
        product = Product.objects.create(name='Widget', category=self.category)
        res = self.client.get(f'/api/products/{product.id}/lots/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, [])

    def test_lots_endpoint_requires_authentication(self):
        product = Product.objects.create(name='Widget', category=self.category)
        response = APIClient().get(f'/api/products/{product.id}/lots/')
        self.assertIn(response.status_code, (401, 403))


class PriceFromCostTests(SimpleTestCase):
    def test_derives_price_from_gross_margin(self):
        self.assertEqual(price_from_cost('8.00', '25.00'), Decimal('10.67'))
        self.assertEqual(price_from_cost('10.00', '10.00'), Decimal('11.11'))
        self.assertEqual(price_from_cost('100', '15'), Decimal('117.65'))

    def test_zero_margin_returns_cost(self):
        self.assertEqual(price_from_cost('7.25', '0'), Decimal('7.25'))

    def test_zero_cost_returns_zero(self):
        self.assertEqual(price_from_cost('0', '20'), Decimal('0.00'))

    def test_unusable_margin_falls_back_to_cost(self):
        for margin in ('100', '150', '-10'):
            self.assertEqual(price_from_cost('12.00', margin), Decimal('12.00'))

    def test_rounds_half_up_to_cents(self):
        # 1.00 / (1 - 12.5/100) = 1.142857... -> 1.14
        self.assertEqual(price_from_cost('1.00', '12.50'), Decimal('1.14'))
