"""Backend contract for the repack child unit cost & selling price (T17).

Spec: ``docs/requirements-summary-repack-child-cost-price.md``.

What is pinned here:

* the auto cost default is the consumed FIFO value divided by the produced
  quantity, quantized 2-dp half-up (R1.1/R1.3);
* the auto price default is the margin-derived price of that cost, rounded *up*
  to the next nickel (R2.1/R2.2);
* an operator-supplied cost/price overrides the default, the price verbatim and
  never nickel-rounded (R2.3/R4.2);
* the effective values land on the target ``CostLayer`` (``unit_cost`` /
  ``retail_price``), on the ``repack_in`` movement, and on
  ``Product.cost``/``Product.price`` (R4.4/§7);
* invalid amounts are field-level 400s that write nothing (R5.1/R5.2/R5.4);
* the create response and history echo the effective values (AC-10).
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from inventory.models import CostLayer, Repack, StockMovement
from inventory.services import RepackError, perform_repack
from products.models import Product
from products.pricing import (
    price_from_cost,
    round_up_to_nickel,
    suggested_price_from_cost,
)

REPACK_URL = '/api/inventory/repack/'
REPACKS_URL = '/api/inventory/repacks/'

User = get_user_model()


class NickelRoundingTests(TestCase):
    """The rounding helpers the defaults are built from (AC-3)."""

    def test_round_up_to_nickel_rounds_up_only_when_needed(self):
        self.assertEqual(round_up_to_nickel(Decimal('0.247')), Decimal('0.25'))
        self.assertEqual(round_up_to_nickel(Decimal('3.422')), Decimal('3.45'))
        # An exact multiple is not pushed to the next step.
        self.assertEqual(round_up_to_nickel(Decimal('0.25')), Decimal('0.25'))
        self.assertEqual(round_up_to_nickel(Decimal('1.00')), Decimal('1.00'))
        # Any positive amount below one step becomes that step.
        self.assertEqual(round_up_to_nickel(Decimal('0.01')), Decimal('0.05'))
        self.assertEqual(round_up_to_nickel(Decimal('0.00')), Decimal('0.00'))

    def test_suggested_price_uses_the_child_margin_then_the_nickel(self):
        # 0.21 / (1 - 15/100) = 0.2470... -> 0.25
        self.assertEqual(
            suggested_price_from_cost(Decimal('0.21'), Decimal('15')),
            Decimal('0.25'),
        )
        # 3.08 / (1 - 10/100) = 3.4222... -> 3.45
        self.assertEqual(
            suggested_price_from_cost(Decimal('3.08'), Decimal('10')),
            Decimal('3.45'),
        )
        # The plain receiving derivation still rounds to the nearest cent.
        self.assertEqual(price_from_cost(Decimal('3.08'), Decimal('10')),
                         Decimal('3.42'))

    def test_suggested_price_falls_back_to_cost_when_margin_is_unusable(self):
        # margin >= 100 and negative margins mean "no markup" (price = cost),
        # then the nickel ceiling still applies.
        self.assertEqual(
            suggested_price_from_cost(Decimal('0.21'), Decimal('100')),
            Decimal('0.25'),
        )
        self.assertEqual(
            suggested_price_from_cost(Decimal('0.21'), Decimal('-5')),
            Decimal('0.25'),
        )


class RepackChildAmountBase(TestCase):
    """Fixture: a 12-unit pack pair with FIFO lots on the parent."""

    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user(
            username='manager', password='***', role='manager',
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.manager)

    def make_pair(self, *, ratio=12, parent_cost='2.50', child_margin='15',
                  pack_qty=7, child_price='0.00'):
        child = Product.objects.create(
            name='Single', sku='CC-0009', price=Decimal(child_price),
            cost=Decimal('0.00'), markup_margin=Decimal(child_margin),
        )
        parent = Product.objects.create(
            name='Pack', sku='CC-0005', price=Decimal('10.00'),
            cost=Decimal(parent_cost), unit_product=child, units_per_pack=ratio,
        )
        if pack_qty:
            StockMovement.objects.create(
                product=parent, movement_type='receive', quantity=pack_qty,
            )
        return parent, child

    def add_parent_lots(self, parent, *lots):
        """``lots`` is a sequence of ``(quantity, unit_cost, age_days)``."""
        created = []
        for quantity, unit_cost, age_days in lots:
            created.append(CostLayer.objects.create(
                product=parent, quantity=quantity,
                unit_cost=Decimal(unit_cost),
                received_at=timezone.now() - timedelta(days=age_days),
            ))
        return created

    def split(self, parent, child, quantity=3, **extra):
        payload = {
            'source_product': parent.id,
            'target_product': child.id,
            'source_quantity': quantity,
        }
        payload.update(extra)
        return self.client.post(REPACK_URL, payload, format='json')

    def target_lot(self, child):
        return CostLayer.objects.get(product=child)


class RepackChildDefaultsTests(RepackChildAmountBase):
    """Omitted amounts are auto-populated (R1.1, R2.1, AC-1, AC-2)."""

    def test_split_defaults_cost_from_fifo_value_and_price_up_to_the_nickel(self):
        parent, child = self.make_pair()
        self.add_parent_lots(parent, (2, '2.00', 2), (3, '4.00', 1))

        response = self.split(parent, child, quantity=3)

        self.assertEqual(response.status_code, 201)
        # 2 x 2.00 + 1 x 4.00 = 8.00 over 36 units -> 0.2222 -> 0.22
        self.assertEqual(self.target_lot(child).unit_cost, Decimal('0.22'))
        # 0.22 / (1 - 15/100) = 0.2588... -> round up to 0.30
        self.assertEqual(self.target_lot(child).retail_price, Decimal('0.30'))
        child.refresh_from_db()
        self.assertEqual(child.cost, Decimal('0.22'))
        self.assertEqual(child.price, Decimal('0.30'))
        repack = Repack.objects.get(reference=response.data['reference'])
        self.assertEqual(repack.target_movement.cost, Decimal('0.22'))
        self.assertEqual(response.data['child_unit_cost'], '0.22')
        self.assertEqual(response.data['child_selling_price'], '0.30')

    def test_split_keeps_quantity_fifo_consumption_and_parent_link(self):
        parent, child = self.make_pair()
        old, new = self.add_parent_lots(parent, (2, '2.00', 2), (3, '4.00', 1))

        response = self.split(parent, child, quantity=3)

        self.assertEqual(response.status_code, 201)
        old.refresh_from_db()
        new.refresh_from_db()
        self.assertEqual((old.remaining, new.remaining), (0, 2))
        lot = self.target_lot(child)
        self.assertEqual((lot.quantity, lot.remaining), (36, 36))
        parent.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual((parent.quantity, child.quantity), (4, 36))
        repack = Repack.objects.get(reference=response.data['reference'])
        self.assertEqual(repack.source_product, parent)
        self.assertEqual(repack.target_product, child)
        self.assertEqual(repack.direction, Repack.Direction.SPLIT)

    def test_zero_parent_cost_derives_zero_cost_and_price(self):
        parent, child = self.make_pair(parent_cost='0.00', child_margin='15')

        response = self.split(parent, child, quantity=1)

        self.assertEqual(response.status_code, 201)
        lot = self.target_lot(child)
        self.assertEqual(lot.unit_cost, Decimal('0.00'))
        self.assertEqual(lot.retail_price, Decimal('0.00'))
        child.refresh_from_db()
        self.assertEqual((child.cost, child.price), (Decimal('0.00'), Decimal('0.00')))

    def test_blank_amounts_fall_back_to_the_defaults(self):
        parent, child = self.make_pair()

        response = self.split(
            parent, child, quantity=1,
            child_unit_cost='', child_selling_price=None,
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.target_lot(child).unit_cost, Decimal('0.21'))
        self.assertEqual(self.target_lot(child).retail_price, Decimal('0.25'))

    def test_merge_defaults_from_the_consumed_units_and_the_pack_margin(self):
        parent, child = self.make_pair()
        # Produce 36 child units at 0.21 (7 packs fall back to the 2.50 cost),
        # then rebuild one pack out of 12 of them.
        self.assertEqual(self.split(parent, child, quantity=3).status_code, 201)

        response = self.client.post(REPACK_URL, {
            'source_product': child.id,
            'target_product': parent.id,
            'source_quantity': 12,
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['direction'], Repack.Direction.MERGE)
        lot = CostLayer.objects.get(
            product=parent, source_reference=response.data['reference'],
        )
        # 12 x 0.21 = 2.52 over 1 unit -> 2.52; 2.52 / 0.9 = 2.80 -> 2.80
        self.assertEqual(lot.unit_cost, Decimal('2.52'))
        self.assertEqual(lot.retail_price, Decimal('2.80'))
        parent.refresh_from_db()
        self.assertEqual((parent.cost, parent.price),
                         (Decimal('2.52'), Decimal('2.80')))
        self.assertEqual(response.data['child_unit_cost'], '2.52')
        self.assertEqual(response.data['child_selling_price'], '2.80')


class RepackChildOverrideTests(RepackChildAmountBase):
    """Explicit values win (R2.3, R4.2, AC-4, AC-5)."""

    def test_supplied_cost_replaces_the_default_and_rederives_the_price(self):
        parent, child = self.make_pair(child_margin='10')

        response = self.split(parent, child, quantity=1, child_unit_cost='1.00')

        self.assertEqual(response.status_code, 201)
        lot = self.target_lot(child)
        self.assertEqual(lot.unit_cost, Decimal('1.00'))
        # 1.00 / (1 - 10/100) = 1.1111... -> 1.15
        self.assertEqual(lot.retail_price, Decimal('1.15'))
        child.refresh_from_db()
        self.assertEqual((child.cost, child.price),
                         (Decimal('1.00'), Decimal('1.15')))
        self.assertEqual(response.data['child_unit_cost'], '1.00')
        self.assertEqual(response.data['child_selling_price'], '1.15')

    def test_supplied_price_is_stored_verbatim_not_nickel_rounded(self):
        parent, child = self.make_pair()

        response = self.split(parent, child, quantity=1, child_selling_price='0.99')

        self.assertEqual(response.status_code, 201)
        lot = self.target_lot(child)
        self.assertEqual(lot.unit_cost, Decimal('0.21'))   # cost still derived
        self.assertEqual(lot.retail_price, Decimal('0.99'))
        child.refresh_from_db()
        self.assertEqual(child.price, Decimal('0.99'))
        self.assertEqual(response.data['child_selling_price'], '0.99')

    def test_both_supplied_values_are_persisted(self):
        parent, child = self.make_pair()

        response = self.split(
            parent, child, quantity=1,
            child_unit_cost='2.00', child_selling_price='3.33',
        )

        self.assertEqual(response.status_code, 201)
        lot = self.target_lot(child)
        self.assertEqual((lot.unit_cost, lot.retail_price),
                         (Decimal('2.00'), Decimal('3.33')))
        child.refresh_from_db()
        self.assertEqual((child.cost, child.price),
                         (Decimal('2.00'), Decimal('3.33')))

    def test_explicit_zero_amounts_are_respected(self):
        parent, child = self.make_pair()

        response = self.split(
            parent, child, quantity=1,
            child_unit_cost='0.00', child_selling_price='0.00',
        )

        self.assertEqual(response.status_code, 201)
        lot = self.target_lot(child)
        self.assertEqual((lot.unit_cost, lot.retail_price),
                         (Decimal('0.00'), Decimal('0.00')))


class RepackChildValidationTests(RepackChildAmountBase):
    """Bad amounts are field-level 400s that write nothing (R5.1/R5.2/R5.4)."""

    def assert_rejected(self, payload, field):
        parent, child = self.make_pair()
        self.add_parent_lots(parent, (7, '2.50', 1))
        movements_before = StockMovement.objects.count()
        child.refresh_from_db()
        before = (child.cost, child.price)

        response = self.split(parent, child, quantity=1, **payload)

        self.assertEqual(response.status_code, 400)
        self.assertIn(field, response.data)
        self.assertEqual(Repack.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), movements_before)
        self.assertFalse(CostLayer.objects.filter(product=child).exists())
        child.refresh_from_db()
        self.assertEqual((child.cost, child.price), before)
        parent.refresh_from_db()
        self.assertEqual(parent.quantity, 7)

    def test_negative_cost_is_rejected(self):
        self.assert_rejected({'child_unit_cost': '-0.01'}, 'child_unit_cost')

    def test_negative_price_is_rejected(self):
        self.assert_rejected({'child_selling_price': '-5.00'}, 'child_selling_price')

    def test_cost_with_more_than_two_decimals_is_rejected(self):
        self.assert_rejected({'child_unit_cost': '1.005'}, 'child_unit_cost')

    def test_price_with_more_than_two_decimals_is_rejected(self):
        self.assert_rejected({'child_selling_price': '1.005'}, 'child_selling_price')

    def test_non_numeric_cost_is_rejected(self):
        self.assert_rejected({'child_unit_cost': 'abc'}, 'child_unit_cost')

    def test_non_numeric_price_is_rejected(self):
        self.assert_rejected({'child_selling_price': 'abc'}, 'child_selling_price')

    def test_boolean_cost_is_rejected(self):
        self.assert_rejected({'child_unit_cost': True}, 'child_unit_cost')

    def test_overflowing_cost_is_rejected(self):
        self.assert_rejected({'child_unit_cost': '10000000000.00'}, 'child_unit_cost')

    def test_overflowing_price_is_rejected(self):
        self.assert_rejected(
            {'child_selling_price': '10000000000.00'}, 'child_selling_price'
        )


class RepackChildServiceValidationTests(RepackChildAmountBase):
    """The service is a domain entry point and re-checks the amounts itself."""

    def test_service_rejects_an_invalid_amount_without_writing(self):
        parent, child = self.make_pair()

        for bad in (Decimal('-0.01'), Decimal('1.005'), 'abc', Decimal('NaN')):
            with self.subTest(value=bad):
                with self.assertRaises(RepackError) as raised:
                    perform_repack(
                        source_product=parent, target_product=child,
                        source_quantity=1, note='', user=self.manager,
                        child_unit_cost=bad,
                    )
                self.assertEqual(raised.exception.field, 'child_unit_cost')
        self.assertEqual(Repack.objects.count(), 0)
        self.assertFalse(CostLayer.objects.filter(product=child).exists())


class RepackChildHistoryTests(RepackChildAmountBase):
    """History echoes the values each repack actually persisted (AC-10)."""

    def test_history_reports_each_repacks_own_effective_values(self):
        parent, child = self.make_pair()
        first = self.split(parent, child, quantity=1)  # 0.21 / 0.25 auto
        second = self.split(
            parent, child, quantity=1,
            child_unit_cost='2.00', child_selling_price='3.33',
        )
        self.assertEqual((first.status_code, second.status_code), (201, 201))

        response = self.client.get(REPACKS_URL)

        self.assertEqual(response.status_code, 200)
        by_reference = {row['reference']: row for row in response.data}
        auto = by_reference[first.data['reference']]
        manual = by_reference[second.data['reference']]
        self.assertEqual(
            (auto['child_unit_cost'], auto['child_selling_price']),
            ('0.21', '0.25'),
        )
        self.assertEqual(
            (manual['child_unit_cost'], manual['child_selling_price']),
            ('2.00', '3.33'),
        )
