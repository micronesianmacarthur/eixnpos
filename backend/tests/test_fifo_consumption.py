"""FIFO inventory consumption: lot order, partial lots, COGS and valuation.

Covers the acceptance criteria for the FIFO lot work:

* issues consume the oldest remaining lot first, ordered by received date and
  then insertion id, and may split one issue across lots;
* partial consumption leaves the right remaining quantities and no lot ever
  goes negative;
* COGS/valuation come from the lots' unit costs, oldest first (the weighted
  cost is snapshotted on the sale line and the stock movement, and each lot's
  contribution is recorded as a ``CostConsumption`` row);
* legacy stock without lot coverage still sells, valued at its cost snapshot;
* adjustments, repacks and refunds move lots consistently.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from inventory.fifo import (
    FIFOError,
    add_lot,
    allocate_fifo,
    apply_fifo,
    consume_fifo,
    inventory_value,
    plan_from_layers,
)
from inventory.models import CostConsumption, CostLayer, StockMovement
from inventory.services import perform_repack
from products.models import Product
from sales.models import Sale, SaleLine
from sales.services import TransactionError, complete_sale_stock

User = get_user_model()


class PlanFromLayersTests(SimpleTestCase):
    """The pure FIFO allocation core: order, partial lots and weighting."""

    def setUp(self):
        self.product = Product(name='Widget', cost=Decimal('9.00'))

    def _layer(self, remaining, unit_cost, pk):
        layer = CostLayer(
            product_id=1,
            quantity=remaining,
            remaining=remaining,
            unit_cost=Decimal(unit_cost),
        )
        layer.pk = pk
        return layer

    def test_consumes_the_oldest_layer_first(self):
        old = self._layer(4, '5.00', pk=1)
        new = self._layer(6, '9.00', pk=2)

        allocation = plan_from_layers(self.product, 3, [old, new])

        self.assertEqual([(t.layer.pk, t.quantity) for t in allocation.takes], [(1, 3)])
        self.assertEqual(allocation.unit_cost, Decimal('5.00'))
        self.assertEqual(allocation.total_value, Decimal('15.00'))
        self.assertFalse(allocation.used_fallback)

    def test_splits_an_issue_across_lots_and_weights_the_cost(self):
        old = self._layer(4, '5.00', pk=1)
        new = self._layer(6, '9.00', pk=2)

        allocation = plan_from_layers(self.product, 5, [old, new])

        self.assertEqual(
            [(t.layer.pk, t.quantity) for t in allocation.takes], [(1, 4), (2, 1)]
        )
        # (4 x 5.00) + (1 x 9.00) = 29.00 over 5 units = 5.80
        self.assertEqual(allocation.total_value, Decimal('29.00'))
        self.assertEqual(allocation.unit_cost, Decimal('5.80'))

    def test_exact_boundary_does_not_touch_the_next_lot(self):
        old = self._layer(4, '5.00', pk=1)
        new = self._layer(6, '9.00', pk=2)

        allocation = plan_from_layers(self.product, 4, [old, new])

        self.assertEqual([(t.layer.pk, t.quantity) for t in allocation.takes], [(1, 4)])
        self.assertEqual(allocation.unit_cost, Decimal('5.00'))

    def test_depleted_lots_are_skipped(self):
        drained = self._layer(0, '2.00', pk=1)
        old = self._layer(2, '5.00', pk=2)
        new = self._layer(2, '9.00', pk=3)

        allocation = plan_from_layers(self.product, 2, [drained, old, new])

        self.assertEqual([(t.layer.pk, t.quantity) for t in allocation.takes], [(2, 2)])

    def test_no_lots_falls_back_to_the_product_cost(self):
        allocation = plan_from_layers(self.product, 3, [])

        self.assertEqual(allocation.takes, ())
        self.assertEqual(allocation.unit_cost, Decimal('9.00'))
        self.assertEqual(allocation.total_value, Decimal('27.00'))
        self.assertEqual(allocation.uncovered_quantity, 3)
        self.assertTrue(allocation.used_fallback)

    def test_explicit_fallback_cost_wins_over_product_cost(self):
        allocation = plan_from_layers(
            self.product, 2, [], fallback_cost=Decimal('4.25')
        )

        self.assertEqual(allocation.unit_cost, Decimal('4.25'))
        self.assertEqual(allocation.total_value, Decimal('8.50'))

    def test_partial_lot_coverage_values_the_rest_at_the_fallback_cost(self):
        old = self._layer(2, '5.00', pk=1)

        allocation = plan_from_layers(self.product, 3, [old])

        # 2 x 5.00 from the lot + 1 x 9.00 uncovered = 19.00 / 3 = 6.33
        self.assertEqual(allocation.takes[0].quantity, 2)
        self.assertEqual(allocation.uncovered_quantity, 1)
        self.assertEqual(allocation.total_value, Decimal('19.00'))
        self.assertEqual(allocation.unit_cost, Decimal('6.33'))
        self.assertTrue(allocation.used_fallback)

    def test_weighted_cost_rounds_half_up_to_cents(self):
        one = self._layer(2, '1.00', pk=1)
        two = self._layer(1, '2.00', pk=2)

        allocation = plan_from_layers(self.product, 3, [one, two])

        self.assertEqual(allocation.unit_cost, Decimal('1.33'))

    def test_zero_quantity_allocates_nothing(self):
        allocation = plan_from_layers(self.product, 0, [])

        self.assertEqual(allocation.quantity, 0)
        self.assertEqual(allocation.unit_cost, Decimal('0.00'))
        self.assertEqual(allocation.takes, ())

    def test_negative_quantity_is_rejected(self):
        with self.assertRaises(FIFOError):
            plan_from_layers(self.product, -1, [])


class LotConsumptionModelTests(TestCase):
    """Database side: remaining quantities, lineage rows, no negative lots."""

    def setUp(self):
        self.product = Product.objects.create(name='Widget', cost=Decimal('9.00'))
        self.old = CostLayer.objects.create(
            product=self.product, quantity=4, unit_cost=Decimal('5.00'),
            received_at=timezone.now() - timedelta(days=2),
        )
        self.new = CostLayer.objects.create(
            product=self.product, quantity=6, unit_cost=Decimal('9.00'),
            received_at=timezone.now() - timedelta(days=1),
        )

    def test_consume_decrements_only_the_oldest_lot_for_a_small_issue(self):
        allocation = consume_fifo(self.product, 3)
        self.old.refresh_from_db()
        self.new.refresh_from_db()

        self.assertEqual(self.old.remaining, 1)
        self.assertEqual(self.new.remaining, 6)
        self.assertEqual(allocation.unit_cost, Decimal('5.00'))

    def test_consume_splits_across_lots_and_records_each_contribution(self):
        StockMovement.objects.create(
            product=self.product, movement_type='receive', quantity=5,
        )
        movement = StockMovement.objects.create(
            product=self.product, movement_type='sale', quantity=-5,
        )
        allocation = allocate_fifo(self.product, 5)
        apply_fifo(allocation, movement=movement)

        self.old.refresh_from_db()
        self.new.refresh_from_db()
        self.assertEqual((self.old.remaining, self.new.remaining), (0, 5))
        rows = CostConsumption.objects.order_by('id')
        self.assertEqual(
            [(r.layer_id, r.quantity, r.unit_cost) for r in rows],
            [(self.old.id, 4, Decimal('5.00')), (self.new.id, 1, Decimal('9.00'))],
        )
        self.assertTrue(all(r.movement_id == movement.id for r in rows))

    def test_remaining_can_never_go_negative_in_the_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CostLayer.objects.filter(pk=self.old.pk).update(remaining=-1)

    def test_remaining_can_never_exceed_the_received_quantity(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CostLayer.objects.filter(pk=self.old.pk).update(remaining=5)

    def test_inventory_value_sums_the_remaining_lots(self):
        self.assertEqual(inventory_value(self.product), Decimal('74.00'))  # 4x5 + 6x9

        consume_fifo(self.product, 5)

        # 5 units sold at 5.80 = 29.00; 5 units of the 9.00 lot remain = 45.00
        self.assertEqual(inventory_value(self.product), Decimal('45.00'))

    def test_add_lot_starts_fully_remaining(self):
        layer = add_lot(self.product, 3, Decimal('2.50'), reference='count')

        self.assertEqual(layer.quantity, 3)
        self.assertEqual(layer.remaining, 3)
        self.assertEqual(layer.source_reference, 'count')


class SaleFIFOTests(TestCase):
    """Sale completion issues stock FIFO and books COGS from the oldest costs."""

    def setUp(self):
        self.cashier = User.objects.create_user(
            username='cashier', password='pw', role='cashier'
        )
        self.product = Product.objects.create(
            name='Widget', price=Decimal('10.00'), cost=Decimal('9.00'),
        )

    def _receive(self, quantity, unit_cost, days_ago=0):
        StockMovement.objects.create(
            product=self.product, movement_type='receive', quantity=quantity,
        )
        return CostLayer.objects.create(
            product=self.product,
            quantity=quantity,
            unit_cost=Decimal(unit_cost),
            received_at=timezone.now() - timedelta(days=days_ago),
            source_reference=f'PO-{unit_cost}',
        )

    def _sale(self, quantity, unit_price=Decimal('10.00')):
        sale = Sale.objects.create(cashier=self.cashier)
        SaleLine.objects.create(
            sale=sale, product=self.product, quantity=quantity,
            unit_price=unit_price,
        )
        sale.recompute()
        return sale

    def _complete(self, sale):
        with transaction.atomic():
            complete_sale_stock(sale, reference=f'sale:{sale.number}')

    def test_sale_consumes_the_oldest_lot_first_and_books_weighted_cost(self):
        old = self._receive(4, '5.00', days_ago=2)
        new = self._receive(6, '9.00', days_ago=1)
        sale = self._sale(5)

        self._complete(sale)

        sale.refresh_from_db()
        old.refresh_from_db()
        new.refresh_from_db()
        line = sale.lines.get()
        self.assertEqual(line.unit_cost, Decimal('5.80'))
        self.assertEqual((old.remaining, new.remaining), (0, 5))
        movement = StockMovement.objects.get(movement_type='sale')
        self.assertEqual(movement.cost, Decimal('5.80'))
        self.assertEqual(line.line_total, Decimal('50.00'))
        # COGS = 29.00, remaining valuation = 5 x 9.00 = 45.00
        self.assertEqual(inventory_value(self.product), Decimal('45.00'))
        self.assertEqual(
            list(CostConsumption.objects.order_by('id').values_list(
                'layer_id', 'quantity', 'unit_cost'
            )),
            [(old.id, 4, Decimal('5.00')), (new.id, 1, Decimal('9.00'))],
        )

    def test_partial_consumption_leaves_the_rest_of_the_lot(self):
        old = self._receive(4, '5.00', days_ago=2)
        new = self._receive(6, '9.00', days_ago=1)
        sale = self._sale(3)

        self._complete(sale)

        old.refresh_from_db()
        new.refresh_from_db()
        self.assertEqual((old.remaining, new.remaining), (1, 6))
        line = sale.lines.get()
        self.assertEqual(line.unit_cost, Decimal('5.00'))
        self.assertEqual(len(line.cost_consumptions.all()), 1)

    def test_a_second_sale_moves_on_to_the_next_lot(self):
        self._receive(4, '5.00', days_ago=2)
        self._receive(6, '9.00', days_ago=1)
        self._complete(self._sale(4))
        second = self._sale(2)

        self._complete(second)

        self.assertEqual(second.lines.get().unit_cost, Decimal('9.00'))

    def test_overselling_is_rejected_and_no_lot_is_touched(self):
        old = self._receive(4, '5.00', days_ago=2)
        new = self._receive(6, '9.00', days_ago=1)
        sale = self._sale(11)

        with self.assertRaises(TransactionError):
            self._complete(sale)

        old.refresh_from_db()
        new.refresh_from_db()
        self.assertEqual((old.remaining, new.remaining), (4, 6))
        self.assertFalse(StockMovement.objects.filter(movement_type='sale').exists())
        self.assertEqual(CostConsumption.objects.count(), 0)

    def test_legacy_stock_without_lots_keeps_the_line_cost_snapshot(self):
        self.product.cost = Decimal('7.00')
        self.product.save()
        StockMovement.objects.create(
            product=self.product, movement_type='receive', quantity=10,
        )
        sale = self._sale(2)  # snapshots Product.cost = 7.00
        self.assertEqual(sale.lines.get().unit_cost, Decimal('7.00'))

        self._complete(sale)

        line = sale.lines.get()
        self.assertEqual(line.unit_cost, Decimal('7.00'))
        movement = StockMovement.objects.get(movement_type='sale')
        self.assertEqual(movement.cost, Decimal('7.00'))
        self.assertEqual(CostConsumption.objects.count(), 0)

    def test_lots_endpoint_reports_fifo_remaining_and_value(self):
        user = User.objects.create_user(
            username='admin', password='pw', role='admin'
        )
        # Receiving needs the full document; use the API for this one.
        from suppliers.models import Supplier
        supplier = Supplier.objects.create(name='Acme')
        client = APIClient()
        client.force_authenticate(user)
        for quantity, unit_cost, when in (
            (4, '5.00', '2026-01-01T09:00:00+11:00'),
            (6, '9.00', '2026-01-02T09:00:00+11:00'),
        ):
            response = client.post(
                f'/api/products/{self.product.id}/receive/',
                {
                    'quantity': quantity, 'unit_cost': unit_cost,
                    'supplier': supplier.id, 'received_at': when,
                },
                format='json',
            )
            self.assertEqual(response.status_code, 201, response.data)
        self._complete(self._sale(5))

        response = client.get(f'/api/products/{self.product.id}/lots/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(lot['unit_cost'], lot['remaining'], lot['remaining_value'])
             for lot in response.data],
            [('5.00', 0, '0.00'), ('9.00', 5, '45.00')],
        )


class AdjustmentFIFOTests(TestCase):
    """Damage / count corrections issue and open lots the FIFO way."""

    def setUp(self):
        self.manager = User.objects.create_user(
            username='manager', password='pw', role='manager'
        )
        self.client = APIClient()
        self.client.force_authenticate(self.manager)
        self.product = Product.objects.create(
            name='Widget', price=Decimal('10.00'), cost=Decimal('4.00'),
        )
        StockMovement.objects.create(
            product=self.product, movement_type='receive', quantity=10,
        )
        self.layer = CostLayer.objects.create(
            product=self.product, quantity=10, unit_cost=Decimal('3.00'),
            received_at=timezone.now() - timedelta(days=1),
        )

    def test_damage_consumes_the_oldest_lot_and_books_its_cost(self):
        response = self.client.post(
            '/api/inventory/damage/',
            {'product': self.product.id, 'quantity': 3, 'note': 'dropped'},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.layer.refresh_from_db()
        self.assertEqual(self.layer.remaining, 7)
        movement = StockMovement.objects.get(movement_type='damage')
        self.assertEqual(movement.cost, Decimal('3.00'))
        consumptions = CostConsumption.objects.get()
        self.assertEqual(consumptions.layer_id, self.layer.id)
        self.assertEqual(consumptions.quantity, 3)
        self.assertEqual(consumptions.movement_id, movement.id)

    def test_positive_count_correction_opens_a_new_lot_at_product_cost(self):
        response = self.client.post(
            '/api/inventory/adjust/',
            {'product': self.product.id, 'quantity': 5, 'note': 'found extra'},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        new_layer = CostLayer.objects.exclude(pk=self.layer.pk).get()
        self.assertEqual(new_layer.quantity, 5)
        self.assertEqual(new_layer.remaining, 5)
        self.assertEqual(new_layer.unit_cost, Decimal('4.00'))
        movement = StockMovement.objects.get(movement_type='adjustment')
        self.assertEqual(movement.cost, Decimal('4.00'))
        self.assertEqual(inventory_value(self.product), Decimal('50.00'))  # 30 + 20

    def test_legacy_stock_without_lots_is_valued_at_product_cost(self):
        legacy = Product.objects.create(
            name='Legacy', price=Decimal('10.00'), cost=Decimal('4.00'),
        )
        StockMovement.objects.create(
            product=legacy, movement_type='receive', quantity=5,
        )

        response = self.client.post(
            '/api/inventory/damage/',
            {'product': legacy.id, 'quantity': 2, 'note': 'broken'},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        movement = StockMovement.objects.get(
            product=legacy, movement_type='damage'
        )
        self.assertEqual(movement.cost, Decimal('4.00'))
        self.assertFalse(CostConsumption.objects.filter(movement=movement).exists())


class RepackFIFOTests(TestCase):
    """A split consumes the source lots FIFO and opens a valued target lot."""

    def setUp(self):
        self.manager = User.objects.create_user(
            username='manager', password='pw', role='manager'
        )
        self.child = Product.objects.create(
            name='Single', sku='UNIT-1', price=Decimal('1.00'),
            cost=Decimal('2.50'),
        )
        self.parent = Product.objects.create(
            name='Pack', sku='PACK-1', price=Decimal('10.00'),
            cost=Decimal('2.00'), unit_product=self.child, units_per_pack=12,
        )
        StockMovement.objects.create(
            product=self.parent, movement_type='receive', quantity=5,
        )
        self.old = CostLayer.objects.create(
            product=self.parent, quantity=2, unit_cost=Decimal('2.00'),
            received_at=timezone.now() - timedelta(days=2),
        )
        self.new = CostLayer.objects.create(
            product=self.parent, quantity=3, unit_cost=Decimal('4.00'),
            received_at=timezone.now() - timedelta(days=1),
        )

    def test_split_consumes_oldest_packs_and_values_the_units_lot(self):
        repack = perform_repack(
            source_product=self.parent, target_product=self.child,
            source_quantity=3, note='', user=self.manager,
        )

        self.old.refresh_from_db()
        self.new.refresh_from_db()
        self.assertEqual((self.old.remaining, self.new.remaining), (0, 2))
        target_lot = CostLayer.objects.get(product=self.child)
        self.assertEqual(target_lot.quantity, 36)
        self.assertEqual(target_lot.remaining, 36)
        # 2 packs @ 2.00 + 1 pack @ 4.00 = 8.00 over 36 units -> 0.2222 -> 0.22
        self.assertEqual(target_lot.unit_cost, Decimal('0.22'))
        self.assertEqual(repack.source_movement.cost, Decimal('2.67'))  # 8.00 / 3
        self.assertEqual(repack.target_movement.cost, Decimal('0.22'))
        consumptions = CostConsumption.objects.filter(
            movement=repack.source_movement
        )
        self.assertEqual(
            [(row.layer_id, row.quantity) for row in consumptions],
            [(self.old.id, 2), (self.new.id, 1)],
        )


class RefundRestockFIFOTests(TestCase):
    """A refund opens a fresh lot valued at the FIFO cost that was booked."""

    def setUp(self):
        self.cashier = User.objects.create_user(
            username='cashier', password='pw', role='cashier'
        )
        self.manager = User.objects.create_user(
            username='manager', password='pw', role='manager'
        )
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)
        self.product = Product.objects.create(
            name='Widget', price=Decimal('10.00'), cost=Decimal('9.00'),
        )
        StockMovement.objects.create(
            product=self.product, movement_type='receive', quantity=10,
        )
        self.layer = CostLayer.objects.create(
            product=self.product, quantity=10, unit_cost=Decimal('5.00'),
            received_at=timezone.now() - timedelta(days=1),
        )
        self.sale = Sale.objects.create(cashier=self.cashier)
        self.line = SaleLine.objects.create(
            sale=self.sale, product=self.product, quantity=2,
            unit_price=Decimal('10.00'),
        )
        self.sale.recompute()

    def test_refund_restocks_a_new_lot_at_the_reversed_fifo_cost(self):
        completed = self.client.post(f'/api/sales/{self.sale.id}/complete/')
        self.assertEqual(completed.status_code, 200, completed.data)
        self.line.refresh_from_db()
        self.layer.refresh_from_db()
        self.assertEqual(self.line.unit_cost, Decimal('5.00'))
        self.assertEqual(self.layer.remaining, 8)

        self.client.force_authenticate(self.manager)
        refunded = self.client.post(
            f'/api/sales/{self.sale.id}/refund/',
            {'reason': 'customer return'},
            format='json',
        )

        self.assertEqual(refunded.status_code, 200, refunded.data)
        restored = CostLayer.objects.exclude(pk=self.layer.pk).get(
            product=self.product
        )
        self.assertEqual(restored.quantity, 2)
        self.assertEqual(restored.remaining, 2)
        self.assertEqual(restored.unit_cost, Decimal('5.00'))
        movement = StockMovement.objects.get(movement_type='adjustment')
        self.assertEqual(movement.cost, Decimal('5.00'))
        self.assertEqual(inventory_value(self.product), Decimal('50.00'))  # 8+2 @ 5.00

