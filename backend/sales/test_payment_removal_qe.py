"""QE gap tests for removing a recorded payment (complements test_payment_removal).

Where the implementation's own module pins the core contract, these tests
cover the seams it leaves open:

- one component of a split tender can be removed; the remaining components
  still count and the completion coverage re-checks what is left;
- the receipt omits a removed tender (no ghost money on the printed slip);
- the session payment-method summary excludes removed tenders;
- cross-cashier access: a second cashier can remove a payment on another
  cashier's *open* sale (the queryset admits open sales to every cashier) —
  pinned as current behaviour and flagged for the coder to confirm.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from products.models import Product
from sessions.models import Register, Session
from sales.models import Payment, Sale, SaleLine
from sales.receipt import ReceiptGenerator, get_receipt_config_from_business
from sales.summary import compute_session_summary
from sessions.models import Session

User = get_user_model()


class PaymentRemovalSeamTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username='cashier', password='pw', role='cashier')
        self.other_cashier = User.objects.create_user(username='cashier2', password='pw', role='cashier')
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)
        self.product = Product.objects.create(
            name='SeamWidget', price=Decimal('10.00'), quantity=50,
        )

    # ------------------------------------------------------------------ helpers

    def make_sale(self, quantity=2):
        sale = Sale.objects.create(cashier=self.cashier)
        SaleLine.objects.create(
            sale=sale, product=self.product,
            quantity=quantity, unit_price=Decimal('10.00'),
        )
        sale.recompute()
        sale.refresh_from_db()
        return sale

    def record_split(self, sale, first='cash', second='card', amount='10.00'):
        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {
                'method': 'split',
                'amount': '20.00',
                'splits': [
                    {'method': first, 'amount': amount,
                     'metadata': {'tendered': amount} if first == 'cash' else {'card_token': 'tok_qe'}},
                    {'method': second, 'amount': amount,
                     'metadata': {'tendered': amount} if second == 'cash' else {'card_token': 'tok_qe'}},
                ],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
        rows = {p['method']: p for p in response.data}
        return rows

    def record(self, sale, method='cash', amount='10.00', **extra):
        payload = {'method': method, 'amount': amount, **extra}
        if method == 'cash':
            payload.setdefault('tendered', amount)
        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertIn(response.status_code, (200, 201), response.data)
        return Payment.objects.get(pk=response.data['id'])

    def remove(self, sale, payment, as_user=None):
        if as_user is not None:
            self.client.force_authenticate(as_user)
        return self.client.delete(
            f'/api/sales/{sale.id}/payments/{payment.id}/', format='json',
        )

    def complete(self, sale):
        return self.client.post(f'/api/sales/{sale.id}/complete/', {}, format='json')

    # ------------------------------------------------------------ split tenders

    def test_one_split_component_can_be_removed_and_the_other_still_counts(self):
        sale = self.make_sale()  # total 20.00
        rows = self.record_split(sale)
        card = Payment.objects.get(pk=rows['card']['id'])

        response = self.remove(sale, card)

        self.assertEqual(response.status_code, 200, response.data)
        card.refresh_from_db()
        self.assertTrue(card.voided)
        live = Payment.objects.filter(sale=sale, voided=False)
        self.assertEqual({p.method for p in live}, {'cash'})
        self.assertEqual(sum(p.amount for p in live), Decimal('10.00'))

        # With the card half gone the sale is only half covered.
        short = self.complete(sale)
        self.assertEqual(short.status_code, 400)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_OPEN)

        # Topping the sale back up makes it completable again.
        self.record(sale, amount='10.00')
        done = self.complete(sale)
        self.assertEqual(done.status_code, 200, done.data)

    def test_removing_both_split_components_leaves_nothing_counted(self):
        sale = self.make_sale()
        rows = self.record_split(sale)
        for method in ('cash', 'card'):
            payment = Payment.objects.get(pk=rows[method]['id'])
            self.assertEqual(self.remove(sale, payment).status_code, 200)

        self.assertEqual(Payment.objects.filter(sale=sale, voided=False).count(), 0)
        sale.refresh_from_db()
        self.assertEqual(sale.total, Decimal('20.00'), 'the sale total never moves')
        # Zero live tenders after a removal no longer records cash silently: the
        # complete endpoint refuses without an explicit confirmation, so the
        # cart's disabled Complete cannot be bypassed by a direct client.
        refused = self.complete(sale)
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn('confirm_zero_tender', refused.data['detail'])
        self.assertEqual(Payment.objects.filter(sale=sale, voided=False).count(), 0)

        # An explicit confirmation still allows the back-compatible cash tender
        # (the same full-total row the old path recorded, now deliberate).
        done = self.client.post(
            f'/api/sales/{sale.id}/complete/',
            {'confirm_zero_tender': True},
            format='json',
        )
        self.assertEqual(done.status_code, 200, done.data)
        live = Payment.objects.filter(sale=sale, voided=False)
        self.assertEqual([(p.method, p.amount) for p in live],
                         [('cash', Decimal('20.00'))])

    # ------------------------------------------------------------------ receipt

    def test_receipt_omits_the_removed_tender(self):
        sale = self.make_sale(quantity=1)  # total 10.00
        card = self.record(sale, method='card', amount='10.00')
        self.assertEqual(self.remove(sale, card).status_code, 200)
        self.record(sale, method='cash', amount='10.00', tendered='10.00')
        self.assertEqual(self.complete(sale).status_code, 200)

        receipt = ReceiptGenerator(get_receipt_config_from_business()).generate_receipt(
            sale, format='text',
        )

        self.assertNotIn('Card', receipt)
        self.assertIn('Cash', receipt)

    # ---------------------------------------------------------- session summary

    def test_removed_tender_is_excluded_from_the_session_method_summary(self):
        session = Session.objects.create(
            cashier=self.cashier,
            starting_cash=Decimal('50.00'),
            register=Register.objects.order_by('id').first()
            or Register.objects.create(name='QE Register'),
            business_day=date.today(),
        )
        sale = self.make_sale()  # total 20.00
        card = self.record(sale, method='card', amount='10.00')
        self.assertEqual(self.remove(sale, card).status_code, 200)
        self.record(sale, method='cash', amount='10.00', tendered='10.00')
        self.record(sale, method='cash', amount='10.00', tendered='10.00')
        self.assertEqual(self.complete(sale).status_code, 200)

        summary = compute_session_summary(session.id)

        by_payment = summary['summary']['by_payment']
        self.assertEqual(by_payment.get('card', '0.00'), '0.00',
                         'a removed tender must not inflate the shift totals')
        self.assertEqual(by_payment.get('cash', '0.00'), '20.00')

    # ------------------------------------------------------------ cross-cashier

    def test_a_second_cashier_can_remove_a_payment_on_another_cashiers_open_sale(self):
        """Pins current behaviour, flagged for coder review.

        The sale queryset admits *open* sales to every cashier, so nothing
        scopes payment removal to the sale's own cashier. If the intended
        policy is "only the sale's own cashier (or manager/admin)", this test
        and backend/sales/views.py should change together.
        """
        sale = self.make_sale()  # owned by self.cashier
        payment = self.record(sale, amount='20.00')

        response = self.remove(sale, payment, as_user=self.other_cashier)

        self.assertEqual(response.status_code, 200, response.data)
        payment.refresh_from_db()
        self.assertTrue(payment.voided)
