"""Cross-stack contract between the repack dialog prefill and the server default.

The repack dialog prefills Child unit cost and Child selling price from the
parent product's last-known ``cost`` (parent cost / units_per_pack) and the
*target* product's margin, with the price ceiled to the next nickel
(wt/t_226a7502). The server derives the *default* from the consumed FIFO
value instead (wt/t_f3898687). Two things must hold for those stacks to be
compatible (spec R4.2, docs/requirements-summary-repack-child-cost-price.md):

* when the parent's last-known cost still describes its FIFO lots, the server
  default and the UI prefill agree exactly — the operator sees what will be
  stored;
* when they disagree (a multi-lot parent whose weighted FIFO cost drifted
  from the last-known cost), a submitted prefill is a real operator override:
  it is stored verbatim and never replaced by the FIFO derivation.

The dialogue was deliberately resolved this way (R4.2); these tests pin that
decision so neither stack can silently change it.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from inventory.models import CostLayer, Repack, StockMovement
from products.models import Product

REPACK_URL = '/api/inventory/repack/'

RATIO = Decimal('6')
PARENT_LAST_KNOWN_COST = Decimal('10.55')
CHILD_MARGIN = Decimal('15')


def ui_prefill(parent_cost, ratio, margin):
    """Mirror of the dialog's prefill math (repackMath.ts / retailPrice.ts).

    Cost: parent cost divided by the pack ratio, quantized to cents half-up
    (``deriveRetailPrice``/``formatCents``). Price: ``deriveNickelPrice`` —
    ``ceil(raw / 0.05) * 0.05`` in one step from the *unrounded* margin price,
    in integer cents.
    """
    cost = (Decimal(parent_cost) / Decimal(ratio)).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP)
    margin_bp = int((Decimal(margin) * 100).to_integral_value())
    cost_cents = int((cost * 100).to_integral_exact())
    if margin_bp < 0 or margin_bp >= 10000:
        steps = (cost_cents + 4) // 5
        return cost, Decimal(f'{steps * 5}e-2')
    denominator = 10000 - margin_bp
    # ceil(numerator / (5 * denominator)) with true integer flooring.
    steps = -(-cost_cents * 10000 // (5 * denominator))
    return cost, Decimal(f'{steps * 5}e-2')


class RepackUiContractBase(TestCase):
    """Fixtures: parent pack (one receive) split into a single-unit child."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='op', password='pw', role='cashier',
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self._n = 0

    def make_pair(self, parent_cost, child_price='0.00', ratio=RATIO,
                  margin=CHILD_MARGIN):
        self._n += 1
        child = Product.objects.create(
            name='Single', sku=f'UI-CHILD-{self._n}', price=Decimal(child_price),
            cost=Decimal('0.00'), markup_margin=Decimal(margin),
        )
        parent = Product.objects.create(
            name='Pack', sku=f'UI-PACK-{self._n}', price=Decimal('0.00'),
            cost=Decimal(parent_cost), unit_product=child,
            units_per_pack=Decimal(ratio),
        )
        return parent, child

    def give_parent_one_lot(self, parent, quantity, unit_cost):
        StockMovement.objects.create(
            product=parent, movement_type='receive', quantity=quantity,
        )
        return CostLayer.objects.create(
            product=parent, quantity=quantity, unit_cost=Decimal(unit_cost),
            received_at=timezone.now(),
        )

    def split(self, parent, child, quantity=1, **extra):
        payload = {
            'source_product': parent.id,
            'target_product': child.id,
            'source_quantity': quantity,
        }
        payload.update(extra)
        return self.client.post(REPACK_URL, payload, format='json')


class PrefillParityTests(RepackUiContractBase):
    """UI prefill == server default whenever the last-known cost is truthful."""

    def test_server_default_equals_dialog_prefill(self):
        # Parent cost 10.55, ratio 6: prefill cost 1.76 (10.55/6 = 1.7583
        # half-up), price 2.05 (1.76 / 0.85 = 2.0705... ceil to nickel).
        parent, child = self.make_pair(parent_cost=PARENT_LAST_KNOWN_COST)
        self.give_parent_one_lot(parent, 12, PARENT_LAST_KNOWN_COST)
        expected_cost, expected_price = ui_prefill(
            PARENT_LAST_KNOWN_COST, RATIO, CHILD_MARGIN,
        )
        self.assertEqual(expected_cost, Decimal('1.76'))
        self.assertEqual(expected_price, Decimal('2.10'))

        response = self.split(parent, child)

        self.assertEqual(response.status_code, 201)
        lot = CostLayer.objects.get(product=child)
        self.assertEqual(lot.unit_cost, expected_cost, response.data)
        self.assertEqual(lot.retail_price, expected_price, response.data)
        self.assertEqual(response.data['child_unit_cost'], str(expected_cost))
        self.assertEqual(
            response.data['child_selling_price'], str(expected_price))

    def test_server_default_equals_prefill_across_rounding_edges(self):
        # Every case is chosen so half-up cent rounding and the nickel
        # ceiling actually bite; parity must hold on both.
        cases = [
            ('10.55', '6', '15'),   # cost rounds up (1.7583 -> 1.76)
            ('9.00', '4', '50'),    # price exactly on the nickel (0.50)
            ('3.33', '3', '15'),    # cost exact (1.11), price bumps (1.31)
            ('0.25', '2', '15'),    # cost half-up bump (0.125 -> 0.13)
        ]
        for parent_cost, ratio, margin in cases:
            with self.subTest(parent_cost=parent_cost, ratio=ratio,
                              margin=margin):
                parent, child = self.make_pair(
                    parent_cost=parent_cost, ratio=ratio, margin=margin)
                self.give_parent_one_lot(parent, 1, parent_cost)

                response = self.split(parent, child)

                self.assertEqual(response.status_code, 201)
                expected_cost, expected_price = ui_prefill(
                    parent_cost, ratio, margin)
                lot = CostLayer.objects.get(product=child)
                self.assertEqual(lot.unit_cost, expected_cost)
                self.assertEqual(lot.retail_price, expected_price)


class SubmittedPrefillIsAnOverrideTests(RepackUiContractBase):
    """A submitted prefill is honored verbatim, even when FIFO lots differ."""

    def test_drifted_prefill_is_stored_verbatim(self):
        # Last-known parent cost 10.55 -> UI prefill 1.76/2.10, but the FIFO
        # lots are actually worth 5.00 + 6.25 over 5 packs; the server default
        # would be (5 x 5.00 + 1 x 6.25) / 30 = 1.04 (half-up) -> price 1.25.
        # R4.2: an untouched prefill is an explicit override, so the operator
        # sees 1.76/2.10 in the dialog and that is exactly what must be stored.
        parent, child = self.make_pair(parent_cost=PARENT_LAST_KNOWN_COST)
        self.give_parent_one_lot(parent, 4, '5.00')
        self.give_parent_one_lot(parent, 1, '6.25')

        response = self.split(
            parent, child, child_unit_cost='1.76', child_selling_price='2.10')

        self.assertEqual(response.status_code, 201)
        lot = CostLayer.objects.get(product=child)
        self.assertEqual(lot.unit_cost, Decimal('1.76'))
        self.assertEqual(lot.retail_price, Decimal('2.10'))
        self.assertEqual(response.data['child_unit_cost'], '1.76')
        self.assertEqual(response.data['child_selling_price'], '2.10')
        child.refresh_from_db()
        self.assertEqual(child.cost, Decimal('1.76'))
        self.assertEqual(child.price, Decimal('2.10'))
        repack = Repack.objects.get(reference=response.data['reference'])
        self.assertEqual(repack.target_movement.cost, Decimal('1.76'))

    def test_supplied_cost_only_rederives_the_price(self):
        # Supplying only the cost: the price still derives from the *supplied*
        # cost with the target margin, not from the FIFO default.
        parent, child = self.make_pair(parent_cost=PARENT_LAST_KNOWN_COST)
        self.give_parent_one_lot(parent, 4, '5.00')
        self.give_parent_one_lot(parent, 1, '6.25')

        response = self.split(parent, child, child_unit_cost='1.76')

        self.assertEqual(response.status_code, 201)
        lot = CostLayer.objects.get(product=child)
        self.assertEqual(lot.unit_cost, Decimal('1.76'))
        self.assertEqual(lot.retail_price, Decimal('2.10'))
        self.assertEqual(response.data['child_selling_price'], '2.10')
