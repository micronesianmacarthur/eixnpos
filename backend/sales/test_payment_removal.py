"""Tests for removing a recorded payment from an open sale.

The cart panel exposes an ``x`` on every recorded-payment row; the backend
neutralises that row through ``DELETE /api/sales/<id>/payments/<payment_id>/``.
These tests pin the contract:

- Cashier, manager and admin can all remove a payment while the sale is open.
- The row is neutralised (``voided``), never deleted: the tender stops counting
  toward the paid total, the cash-up and the receipt, while the audit history
  survives.
- A finalized (completed) sale cannot be edited: removal is refused.
- An invoice payment's receivable is reversed through the ledger; the reversal
  is refused when it would drive the customer's balance negative.
- Removed tenders cannot satisfy the completion coverage check.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from customers.models import Customer
from customers.services import LedgerService
from products.models import Product
from sales.cash import compute_cash_sales
from sales.models import Payment, Sale, SaleLine
from sales.receipt import ReceiptGenerator

User = get_user_model()


class RecordedPaymentRemovalTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username='cashier', password='pw', role='cashier')
        self.manager = User.objects.create_user(username='manager', password='pw', role='manager')
        self.admin = User.objects.create_user(username='admin', password='pw', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)
        self.product = Product.objects.create(
            name='Widget', price=Decimal('10.00'), quantity=50,
        )
        self.customer = Customer.objects.create(
            name='Account Customer',
            balance=Decimal('0.00'),
            allow_on_account_charge=True,
            on_account_limit=Decimal('100.00'),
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

    @staticmethod
    def live_payments(sale):
        return Payment.objects.filter(sale=sale, voided=False)

    # ------------------------------------------------------- roles and the row

    def test_cashier_manager_and_admin_can_all_remove_a_payment(self):
        for role_user in (self.cashier, self.manager, self.admin):
            with self.subTest(role=role_user.role):
                sale = self.make_sale()
                payment = self.record(sale, amount='20.00')

                response = self.remove(sale, payment, as_user=role_user)

                self.assertEqual(response.status_code, 200, response.data)
                payment.refresh_from_db()
                self.assertTrue(payment.voided)
                self.assertIsNotNone(payment.voided_at)
                # The response carries the refreshed sale so the cart can
                # recompute its totals; the row is still present, now voided.
                returned = {p['id']: p for p in response.data['payments']}
                self.assertTrue(returned[payment.id]['voided'])
                self.assertEqual(self.live_payments(sale).count(), 0)

    def test_unauthenticated_removal_is_rejected(self):
        sale = self.make_sale()
        payment = self.record(sale, amount='20.00')

        self.client.force_authenticate(user=None)
        response = self.client.delete(f'/api/sales/{sale.id}/payments/{payment.id}/')

        self.assertIn(response.status_code, (401, 403))
        payment.refresh_from_db()
        self.assertFalse(payment.voided)

    def test_role_outside_pos_roles_cannot_remove_a_payment(self):
        intruder = User.objects.create_user(username='stocky', password='pw')
        User.objects.filter(pk=intruder.pk).update(role='stock')
        intruder.refresh_from_db()
        sale = self.make_sale()
        payment = self.record(sale, amount='20.00')

        response = self.remove(sale, payment, as_user=intruder)

        self.assertEqual(response.status_code, 403)
        payment.refresh_from_db()
        self.assertFalse(payment.voided)

    def test_payment_from_another_sale_is_not_found(self):
        sale = self.make_sale()
        other_sale = self.make_sale()
        foreign = self.record(other_sale, amount='20.00')

        response = self.remove(sale, foreign)

        self.assertEqual(response.status_code, 404)
        foreign.refresh_from_db()
        self.assertFalse(foreign.voided, 'a payment of another sale must be untouched')

    # ------------------------------------------------- multiple payments, totals

    def test_removing_one_of_two_payments_keeps_the_other_and_the_sale_total(self):
        sale = self.make_sale()  # total 20.00
        first = self.record(sale, amount='10.00')
        self.record(sale, amount='10.00')

        response = self.remove(sale, first)

        self.assertEqual(response.status_code, 200, response.data)
        live = self.live_payments(sale)
        self.assertEqual(live.count(), 1)
        self.assertEqual(sum(p.amount for p in live), Decimal('10.00'))
        sale.refresh_from_db()
        self.assertEqual(sale.total, Decimal('20.00'))
        self.assertEqual(sale.status, Sale.STATUS_OPEN)

    def test_removing_every_payment_leaves_no_stale_or_negative_total(self):
        sale = self.make_sale()
        payments = [self.record(sale, amount='10.00') for _ in range(2)]

        for payment in payments:
            response = self.remove(sale, payment)
            self.assertEqual(response.status_code, 200, response.data)

        self.assertEqual(self.live_payments(sale).count(), 0)
        sale.refresh_from_db()
        self.assertEqual(sale.total, Decimal('20.00'))
        self.assertGreaterEqual(sale.total, Decimal('0'))

    def test_second_removal_of_the_same_row_is_a_conflict(self):
        sale = self.make_sale()
        payment = self.record(sale, amount='20.00')

        self.assertEqual(self.remove(sale, payment).status_code, 200)
        second = self.remove(sale, payment)

        self.assertEqual(second.status_code, 409)

    # ------------------------------------------------- removal after completion

    def test_completed_sale_cannot_have_a_payment_removed(self):
        sale = self.make_sale()
        payment = self.record(sale, amount='20.00')
        completed = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )
        self.assertEqual(completed.status_code, 200, completed.data)

        response = self.remove(sale, payment)

        self.assertEqual(response.status_code, 400)
        self.assertIn('finalized', response.data['detail'].lower())
        payment.refresh_from_db()
        self.assertFalse(payment.voided, 'a completed sale is immutable')

    def test_removed_tender_cannot_cover_a_short_sale_at_completion(self):
        sale = self.make_sale()  # total 20.00
        self.record(sale, amount='10.00')
        doomed = self.record(sale, amount='10.00')
        self.assertEqual(self.remove(sale, doomed).status_code, 200)

        response = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('less than sale total', response.data['detail'])
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_OPEN)

    # ----------------------------------------------------- invoice receivable

    def test_removing_an_invoice_payment_reverses_the_receivable(self):
        sale = Sale.objects.create(cashier=self.cashier, customer=self.customer)
        SaleLine.objects.create(
            sale=sale, product=self.product, quantity=2, unit_price=Decimal('10.00'),
        )
        sale.recompute()
        sale.refresh_from_db()
        payment = self.record(
            sale, method='invoice', amount='20.00', customer=self.customer.id,
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('20.00'))

        response = self.remove(sale, payment)

        self.assertEqual(response.status_code, 200, response.data)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('0.00'))
        reversal = self.customer.ledger_entries.get(reference=f'void:payment:{payment.id}')
        self.assertEqual(reversal.direction, 'debit')
        self.assertEqual(reversal.amount, Decimal('20.00'))
        self.assertEqual(reversal.entry_type, 'correction')

    def test_invoice_removal_is_refused_when_the_receivable_was_already_paid_down(self):
        sale = Sale.objects.create(cashier=self.cashier, customer=self.customer)
        SaleLine.objects.create(
            sale=sale, product=self.product, quantity=2, unit_price=Decimal('10.00'),
        )
        sale.recompute()
        sale.refresh_from_db()
        payment = self.record(
            sale, method='invoice', amount='20.00', customer=self.customer.id,
        )
        # The customer already settled most of the invoice; reversing the full
        # receivable now would drive the balance negative.
        LedgerService.record_pay_down_account(
            self.customer, Decimal('15.00'), operator=self.manager,
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('5.00'))

        response = self.remove(sale, payment)

        self.assertEqual(response.status_code, 400)
        payment.refresh_from_db()
        self.assertFalse(payment.voided, 'a refused reversal must leave the row intact')
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('5.00'))

    def test_completion_change_is_recalculated_from_live_tenders_after_removal(self):
        sale = self.make_sale()  # total 20.00
        first = self.record(sale, amount='10.00')
        second = self.record(sale, amount='15.00')
        # The second tender was recorded when only 10.00 was still owed, so its
        # stored snapshot says change 5.00.
        self.assertEqual(second.change_due, Decimal('5.00'))
        self.assertEqual(self.remove(sale, first).status_code, 200)
        # Top the sale back up to exactly 20.00 taken in cash.
        self.record(sale, amount='5.00')

        response = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            Decimal(response.data['change_due']), Decimal('0.00'),
            'change must be recomputed from live tenders, not stale snapshots',
        )

    # ---------------------------------------------------- cash-up / reporting

    def test_removed_tender_is_excluded_from_the_shift_cash_figure(self):
        sale = self.make_sale()  # total 20.00
        removed = self.record(sale, amount='10.00')
        self.record(sale, amount='10.00')
        self.assertEqual(self.remove(sale, removed).status_code, 200)
        # Re-tender the missing half so the sale can complete; the drawer held
        # 20.00 total, not the 30.00 a voided-row-inclusive figure would show.
        self.record(sale, amount='10.00')
        completed = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )
        self.assertEqual(completed.status_code, 200, completed.data)

        window = (timezone.now() - timedelta(hours=1), timezone.now() + timedelta(hours=1))
        cash = compute_cash_sales(window)['by_tender'].get('cash', Decimal('0'))

        self.assertEqual(cash, Decimal('20.00'), 'only live tenders are in the drawer')

    # ---------------------------------------------- stored change vs. receipt

    def test_removal_renormalises_every_live_change_snapshot_and_the_receipt(self):
        """The reviewer's probe: remove an earlier tender, then re-tender.

        Both the existing live row and the new row must store change 0.00, and
        the printed receipt must agree with the completion response — not just
        the response, which was already recomputed from live tenders.
        """
        sale = self.make_sale()  # total 20.00
        first = self.record(sale, amount='10.00')
        second = self.record(sale, amount='15.00')
        self.assertEqual(second.change_due, Decimal('5.00'))

        self.assertEqual(self.remove(sale, first).status_code, 200)
        # Removing the 10.00 tender leaves the remaining 15.00 covering the
        # whole 20.00 sale once topped up: the old snapshot must drop to 0.00.
        second.refresh_from_db()
        self.assertEqual(second.change_due, Decimal('0.00'))

        third = self.record(sale, amount='5.00')
        third.refresh_from_db()
        self.assertEqual(third.change_due, Decimal('0.00'))
        self.assertEqual(second.change_due, Decimal('0.00'))

        response = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data['change_due']), Decimal('0.00'))

        completed_sale = Sale.objects.get(pk=sale.id)
        text = ReceiptGenerator().generate_receipt(completed_sale, format='text')
        change_lines = [line for line in text.splitlines() if 'Change:' in line]
        self.assertEqual(len(change_lines), 2, text)
        for line in change_lines:
            self.assertTrue(
                line.strip().endswith('$0.00'),
                f'stale change printed on receipt: {line!r}',
            )

    def test_remove_all_then_complete_requires_explicit_confirmation(self):
        """Zero live tenders after a removal must not silently become cash.

        The cart disables Complete in this state, but a direct client could
        still POST `complete`; the removed tenders must force an explicit
        `confirm_zero_tender` rather than record money that was never collected.
        """
        sale = self.make_sale()  # total 20.00
        payment = self.record(sale, amount='20.00', tendered='20.00')
        self.assertEqual(self.remove(sale, payment).status_code, 200)
        self.assertEqual(self.live_payments(sale).count(), 0)

        response = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('confirm_zero_tender', response.data['detail'])
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_OPEN)
        self.assertFalse(
            Payment.objects.filter(
                sale=sale, source=Payment.SOURCE_COMPLETE_FLOW,
            ).exists(),
            'no phantom cash tender may be recorded without confirmation',
        )

    def test_complete_with_no_recorded_tender_keeps_legacy_auto_cash(self):
        """Pre-existing backcompat: a sale that never had a tender still settles.

        The guard is scoped to a removed tender history; an older client
        completing a never-tendered sale keeps the old single-cash behaviour.
        """
        sale = self.make_sale()  # total 20.00, no payments ever recorded

        response = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data['change_due']), Decimal('0.00'))
        live = self.live_payments(sale)
        self.assertEqual(
            [(p.method, p.amount) for p in live],
            [('cash', Decimal('20.00'))],
        )

    def test_remove_all_then_complete_backcompat_tender_stores_zero_change(self):
        """The reviewer's second probe: DELETE the only tender, then complete.

        Completion is explicit (confirm_zero_tender) here because the sale's
        only tender was removed; the guard itself is covered above. `complete`
        then records a backward-compat full cash tender, and the voided row must
        not make that tender store (or print) its own full amount as change.
        """
        sale = self.make_sale()  # total 20.00
        payment = self.record(sale, amount='20.00', tendered='20.00')
        self.assertEqual(self.remove(sale, payment).status_code, 200)
        self.assertEqual(self.live_payments(sale).count(), 0)

        response = self.client.post(
            f'/api/sales/{sale.id}/complete/',
            {'confirm_zero_tender': True},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data['change_due']), Decimal('0.00'))

        backcompat = Payment.objects.get(
            sale=sale, source=Payment.SOURCE_COMPLETE_FLOW, voided=False,
        )
        self.assertEqual(backcompat.amount, Decimal('20.00'))
        self.assertEqual(backcompat.change_due, Decimal('0.00'))

        completed_sale = Sale.objects.get(pk=sale.id)
        text = ReceiptGenerator().generate_receipt(completed_sale, format='text')
        change_lines = [line for line in text.splitlines() if 'Change:' in line]
        self.assertEqual(len(change_lines), 1, text)
        self.assertTrue(
            change_lines[0].strip().endswith('$0.00'),
            f'stale change printed on receipt: {change_lines[0]!r}',
        )

    # ------------------------------------------------- idempotency after removal

    def test_retry_with_the_same_key_after_removal_records_a_fresh_tender(self):
        sale = self.make_sale()  # total 20.00
        payload = {
            'method': 'cash', 'amount': '10.00', 'tendered': '10.00',
            'idempotency_key': 'retry-after-removal',
        }
        first_response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertEqual(first_response.status_code, 201, first_response.data)
        original = Payment.objects.get(pk=first_response.data['id'])
        self.assertEqual(original.idempotency_key, 'retry-after-removal')

        self.assertEqual(self.remove(sale, original).status_code, 200)

        # The client retries the same logical tender after the removal: this is
        # a new tender, so it must be recorded — not replay the voided row and
        # report success with no live payment.
        retry = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertEqual(retry.status_code, 201, retry.data)
        self.assertNotEqual(retry.data['id'], original.id)
        fresh = Payment.objects.get(pk=retry.data['id'])
        self.assertFalse(fresh.voided)
        self.assertEqual(fresh.amount, Decimal('10.00'))
        self.assertEqual(self.live_payments(sale).count(), 1)

        original.refresh_from_db()
        self.assertTrue(original.voided, 'the removed row stays for the audit trail')
        self.assertNotEqual(
            original.idempotency_key, 'retry-after-removal',
            'the retired key must be freed for the fresh tender',
        )

        # The key now belongs to the fresh live row: another retry replays it
        # instead of recording a second tender.
        replay = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay.data['id'], fresh.id)
        self.assertEqual(self.live_payments(sale).count(), 1)

    # ------------------------------------- split tender retry after a removal

    @staticmethod
    def split_payload(key):
        return {
            'method': 'split', 'amount': '20.00', 'idempotency_key': key,
            'splits': [
                {'method': 'cash', 'amount': '10.00', 'metadata': {'tendered': '10.00'}},
                {'method': 'card', 'amount': '10.00', 'metadata': {}},
            ],
        }

    def test_split_retry_after_partial_removal_is_a_conflict_not_a_subset_replay(self):
        """A partially removed split key must never replay the survivors.

        Review #309 repro: POST split key K (cash $10 + card $10) -> DELETE the
        cash row -> re-POST the same payload/key. Before the fix this answered
        200 with only the surviving card row, reporting a success the sale can
        never complete against. The key is now refused with 409: replaying the
        subset is false success, and recording a fresh full split would
        double-count the survivor.
        """
        sale = self.make_sale()  # total 20.00
        payload = self.split_payload('split-partial-removal')
        first = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertEqual(first.status_code, 201, first.data)
        cash_row = Payment.objects.get(sale=sale, method='cash')
        card_row = Payment.objects.get(sale=sale, method='card')
        self.assertEqual(self.remove(sale, cash_row).status_code, 200)

        retry = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )

        self.assertEqual(retry.status_code, 409, retry.data)
        self.assertIn('partially removed', retry.data['detail'])
        # Nothing was written and the surviving component is untouched.
        self.assertEqual(Payment.objects.filter(sale=sale).count(), 2)
        self.assertEqual(self.live_payments(sale).count(), 1)
        self.assertEqual(self.live_payments(sale).get().id, card_row.id)
        cash_row.refresh_from_db()
        self.assertTrue(cash_row.voided)

        # Completion still fails closed: the removed cash is money the sale
        # never received, so the surviving $10 cannot settle a $20 sale.
        complete = self.client.post(
            f'/api/sales/{sale.id}/complete/', {}, format='json',
        )
        self.assertEqual(complete.status_code, 400, complete.data)
        self.assertIn('less than sale total', complete.data['detail'])
        sale.refresh_from_db()
        self.assertTrue(sale.is_open())
        self.assertEqual(self.live_payments(sale).count(), 1)

    def test_fully_removed_split_retry_records_a_fresh_set_then_replays_it(self):
        """With no live component the key is releasable: fresh 201, then 200.

        This is the split analogue of the non-split retirement rule. The voided
        generation is detached from the key, so the retry is a genuine new
        tender and a further retry replays the complete fresh set instead of
        misreading the old removal as a partial one.
        """
        sale = self.make_sale()  # total 20.00
        payload = self.split_payload('split-full-removal')
        first = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertEqual(first.status_code, 201, first.data)
        for row in list(Payment.objects.filter(sale=sale)):
            self.assertEqual(self.remove(sale, row).status_code, 200)
        self.assertEqual(self.live_payments(sale).count(), 0)

        retry = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertEqual(retry.status_code, 201, retry.data)
        self.assertEqual(len(retry.data), 2)
        live = self.live_payments(sale)
        self.assertEqual(live.count(), 2)
        self.assertEqual(
            {p.method: p.amount for p in live},
            {'cash': Decimal('10.00'), 'card': Decimal('10.00')},
        )
        self.assertEqual(Payment.objects.filter(sale=sale).count(), 4)

        replay = self.client.post(
            f'/api/sales/{sale.id}/set_payment/', payload, format='json',
        )
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(len(replay.data), 2)
        self.assertEqual(self.live_payments(sale).count(), 2)
