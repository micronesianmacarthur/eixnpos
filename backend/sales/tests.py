from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from unittest.mock import patch
from django.utils import timezone
from rest_framework.test import APIClient

from customers.models import Customer
from customers.services import LedgerService, LedgerError
from inventory.models import StockMovement
from products.models import Product
from suppliers.models import Supplier

from .cash_count import calculate_removal, calculate_totals
from .models import Payment, Sale, SaleLine, Refund, SaleNumberSequence
from .services import TransactionService, TransactionError

User = get_user_model()


class SaleModelTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username='cashier', password='pw', role='cashier')
        self.product = Product.objects.create(name='Widget', price=Decimal('10.00'))

    def test_sale_numbers_are_sequential(self):
        first = Sale.objects.create(cashier=self.cashier)
        second = Sale.objects.create(cashier=self.cashier)

        self.assertEqual(first.number, 1)
        self.assertEqual(second.number, 2)

    def test_missing_counter_row_falls_back_to_max_plus_one(self):
        # A TransactionTestCase flush (or a DB that never ran the seed
        # migration) can delete the singleton pk=1 counter row. Sale.save()
        # must recreate it race-safely from MAX(number)+1 instead of 500ing
        # with DoesNotExist on every sale creation.
        _a = Sale.objects.create(cashier=self.cashier)          # number 1
        _b = Sale.objects.create(cashier=self.cashier)          # number 2
        max_before = Sale.objects.order_by('-number').values_list('number', flat=True).first()
        self.assertEqual(max_before, 2)

        # Delete the singleton row to force the fallback path.
        SaleNumberSequence.objects.get(pk=1).delete()

        recreated = Sale.objects.create(cashier=self.cashier)
        self.assertEqual(recreated.number, max_before + 1)      # 3
        # No duplicate: the previous two keep their numbers and the new one
        # is the next in the sequence.
        numbers = sorted(Sale.objects.values_list('number', flat=True))
        self.assertEqual(numbers, [1, 2, 3])
        self.assertEqual(len(numbers), len(set(numbers)))

        # No later reuse: the counter row persists and next sale is 4.
        after = Sale.objects.create(cashier=self.cashier)
        self.assertEqual(after.number, 4)
        self.assertEqual(
            SaleNumberSequence.objects.get(pk=1).last_value, 4,
        )

    def test_recompute_sums_lines_and_applies_discounts(self):
        sale = Sale.objects.create(cashier=self.cashier)
        discounted = SaleLine.objects.create(
            sale=sale,
            product=self.product,
            quantity=2,
            unit_price=Decimal('10.00'),
            discount_type=SaleLine.DISCOUNT_FIXED,
            discount_value=Decimal('3.00'),
            discount_amount=Decimal('3.00'),
        )
        full_price = SaleLine.objects.create(
            sale=sale,
            product=self.product,
            quantity=1,
            unit_price=Decimal('5.00'),
        )

        sale.recompute()
        sale.refresh_from_db()
        discounted.refresh_from_db()
        full_price.refresh_from_db()

        self.assertEqual(discounted.line_total, Decimal('17.00'))
        self.assertEqual(full_price.line_total, Decimal('5.00'))
        self.assertEqual(sale.subtotal, Decimal('25.00'))
        self.assertEqual(sale.discount_total, Decimal('3.00'))
        self.assertEqual(sale.total, Decimal('22.00'))

    def test_recompute_without_lines_resets_totals_to_zero(self):
        sale = Sale.objects.create(cashier=self.cashier, subtotal=Decimal('5.00'), total=Decimal('5.00'))

        sale.recompute()
        sale.refresh_from_db()

        self.assertEqual(sale.subtotal, Decimal('0.00'))
        self.assertEqual(sale.discount_total, Decimal('0.00'))
        self.assertEqual(sale.total, Decimal('0.00'))


class SaleApiTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username='cashier', password='pw', role='cashier')
        self.manager = User.objects.create_user(username='manager', password='pw', role='manager')
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)

        supplier = Supplier.objects.create(name='Acme')
        self.product = Product.objects.create(
            name='Widget',
            price=Decimal('10.00'),
            cost=Decimal('4.00'),
            min_stock=5,
        )
        self.customer = Customer.objects.create(
            name='Account Customer',
            balance=Decimal('0.00'),
            allow_on_account_charge=True,
            on_account_limit=Decimal('25.00'),
        )

    def make_sale(self, **kwargs):
        return Sale.objects.create(cashier=self.cashier, **kwargs)

    def make_sale_with_line(self, quantity=2, unit_price=Decimal('10.00')):
        sale = self.make_sale()
        SaleLine.objects.create(
            sale=sale,
            product=self.product,
            quantity=quantity,
            unit_price=unit_price,
        )
        sale.recompute()
        sale.refresh_from_db()
        return sale

    def test_create_sale_uses_authenticated_cashier(self):
        response = self.client.post(
            '/api/sales/',
            {'cashier': self.manager.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        sale = Sale.objects.get(pk=response.data['id'])
        self.assertEqual(sale.cashier, self.cashier)
        self.assertEqual(sale.status, Sale.STATUS_OPEN)

    def test_manager_can_reassign_open_sale_cashier(self):
        self.client.force_authenticate(self.manager)
        target = User.objects.create_user(
            username='newcashier', password='pw', role='cashier'
        )
        sale = self.make_sale()  # open by default, cashier=self.cashier

        response = self.client.patch(
            f'/api/sales/{sale.id}/',
            {'cashier': target.id},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        self.assertEqual(sale.cashier, target)
        self.assertEqual(response.data['cashier'], target.id)

    def test_manager_can_reassign_to_a_manager_tier_target(self):
        # The serializer validates the target holds cashier/manager authority,
        # so a manager-tier target is also an acceptable assignee.
        self.client.force_authenticate(self.manager)
        target = User.objects.create_user(
            username='senior', password='pw', role='manager'
        )
        sale = self.make_sale()

        response = self.client.patch(
            f'/api/sales/{sale.id}/',
            {'cashier': target.id},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        self.assertEqual(sale.cashier, target)

    def test_cashier_cannot_reassign_sale(self):
        # setUp authenticates as a cashier; reassigning requires manager tier.
        target = User.objects.create_user(
            username='othercashier', password='pw', role='cashier'
        )
        sale = self.make_sale()

        response = self.client.patch(
            f'/api/sales/{sale.id}/',
            {'cashier': target.id},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        sale.refresh_from_db()
        self.assertEqual(sale.cashier, self.cashier)

    def test_reassign_rejects_completed_sale(self):
        self.client.force_authenticate(self.manager)
        target = User.objects.create_user(
            username='othercashier', password='pw', role='cashier'
        )
        sale = self.make_sale(status=Sale.STATUS_COMPLETED)

        response = self.client.patch(
            f'/api/sales/{sale.id}/',
            {'cashier': target.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        sale.refresh_from_db()
        self.assertEqual(sale.cashier, self.cashier)

    def test_add_line_uses_product_price_and_updates_totals(self):
        sale = self.make_sale()

        response = self.client.post(
            f'/api/sales/{sale.id}/add_line/',
            {'product': self.product.id, 'quantity': 2},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        sale.refresh_from_db()
        self.assertEqual(sale.subtotal, Decimal('20.00'))
        self.assertEqual(sale.total, Decimal('20.00'))
        line = sale.lines.get()
        self.assertEqual(line.unit_price, Decimal('10.00'))
        self.assertEqual(line.line_total, Decimal('20.00'))

    def test_add_line_rejects_non_positive_quantity(self):
        sale = self.make_sale()

        response = self.client.post(
            f'/api/sales/{sale.id}/add_line/',
            {'product': self.product.id, 'quantity': 0},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(sale.lines.exists())

    def test_add_line_rejects_unknown_product(self):
        sale = self.make_sale()

        response = self.client.post(
            f'/api/sales/{sale.id}/add_line/',
            {'product': 9999, 'quantity': 1},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(sale.lines.exists())

    def test_add_line_rejects_completed_sale(self):
        sale = self.make_sale(status=Sale.STATUS_COMPLETED)

        response = self.client.post(
            f'/api/sales/{sale.id}/add_line/',
            {'product': self.product.id, 'quantity': 1},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(sale.lines.exists())

    def test_update_line_quantity_recomputes_sale(self):
        sale = self.make_sale_with_line(quantity=1)
        line = sale.lines.get()

        response = self.client.patch(
            f'/api/sales/{sale.id}/lines/{line.id}/',
            {'quantity': 3},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(line.quantity, 3)
        self.assertEqual(line.line_total, Decimal('30.00'))
        self.assertEqual(sale.total, Decimal('30.00'))

    def test_update_line_rejects_non_positive_quantity(self):
        sale = self.make_sale_with_line(quantity=1)
        line = sale.lines.get()

        response = self.client.patch(
            f'/api/sales/{sale.id}/lines/{line.id}/',
            {'quantity': -1},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        line.refresh_from_db()
        self.assertEqual(line.quantity, 1)

    def test_update_line_rejects_completed_sale(self):
        sale = self.make_sale_with_line(quantity=1)
        sale.status = Sale.STATUS_COMPLETED
        sale.save(update_fields=['status'])
        line = sale.lines.get()

        response = self.client.patch(
            f'/api/sales/{sale.id}/lines/{line.id}/',
            {'quantity': 5},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        line.refresh_from_db()
        self.assertEqual(line.quantity, 1)

    def test_remove_line_recomputes_sale(self):
        sale = self.make_sale_with_line(quantity=2)
        line = sale.lines.get()

        response = self.client.delete(f'/api/sales/{sale.id}/lines/{line.id}/')

        self.assertEqual(response.status_code, 204)
        sale.refresh_from_db()
        self.assertFalse(sale.lines.exists())
        self.assertEqual(sale.total, Decimal('0.00'))

    def test_remove_line_rejects_completed_sale(self):
        sale = self.make_sale_with_line(quantity=2)
        sale.status = Sale.STATUS_COMPLETED
        sale.save(update_fields=['status'])
        line = sale.lines.get()

        response = self.client.delete(f'/api/sales/{sale.id}/lines/{line.id}/')

        self.assertEqual(response.status_code, 400)
        self.assertTrue(sale.lines.filter(pk=line.pk).exists())

    def test_discount_requires_manager(self):
        sale = self.make_sale_with_line(quantity=2)
        line = sale.lines.get()

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {'discount_type': 'percent', 'discount_value': '10'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        line.refresh_from_db()
        self.assertEqual(line.discount_amount, Decimal('0.00'))

    def test_manager_can_apply_percent_discount(self):
        sale = self.make_sale_with_line(quantity=2)
        line = sale.lines.get()
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {'discount_type': 'percent', 'discount_value': '10'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(line.discount_amount, Decimal('2.00'))
        self.assertEqual(line.discount_authorizer, self.manager)
        self.assertEqual(sale.discount_total, Decimal('2.00'))
        self.assertEqual(sale.total, Decimal('18.00'))

    def test_cashier_can_apply_fixed_discount_with_manager_credentials(self):
        sale = self.make_sale_with_line(quantity=2)
        line = sale.lines.get()

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {
                'discount_type': 'fixed',
                'discount_value': '3',
                'manager_username': 'manager',
                'manager_password': 'pw',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(line.discount_amount, Decimal('3.00'))
        self.assertEqual(line.discount_authorizer, self.manager)
        self.assertEqual(sale.total, Decimal('17.00'))

    def test_discount_rejects_wrong_manager_credentials(self):
        sale = self.make_sale_with_line(quantity=2)
        line = sale.lines.get()

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {
                'discount_type': 'percent',
                'discount_value': '10',
                'manager_username': 'manager',
                'manager_password': 'wrong',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_discount_rejects_invalid_type(self):
        sale = self.make_sale_with_line(quantity=2)
        line = sale.lines.get()
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {'discount_type': 'bogus', 'discount_value': '1'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        line.refresh_from_db()
        self.assertEqual(line.discount_amount, Decimal('0.00'))

    def test_discount_rejects_negative_value(self):
        sale = self.make_sale_with_line(quantity=2)
        line = sale.lines.get()
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {'discount_type': 'fixed', 'discount_value': '-5'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        line.refresh_from_db()
        self.assertEqual(line.discount_amount, Decimal('0.00'))

    def test_discount_cannot_exceed_line_total(self):
        sale = self.make_sale_with_line(quantity=1)
        line = sale.lines.get()
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {'discount_type': 'fixed', 'discount_value': '11'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        sale.refresh_from_db()
        self.assertEqual(sale.total, Decimal('10.00'))

    def test_discount_rejects_completed_sale(self):
        sale = self.make_sale_with_line(quantity=2)
        sale.status = Sale.STATUS_COMPLETED
        sale.save(update_fields=['status'])
        line = sale.lines.get()
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/lines/{line.id}/discount/',
            {'discount_type': 'percent', 'discount_value': '10'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_cash_payment_records_change_due(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'cash', 'amount': '20.00', 'tendered': '50.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        payment = Payment.objects.get(sale=sale)
        self.assertEqual(payment.change_due, Decimal('30.00'))
        self.assertFalse(payment.manager_approved)
        self.assertEqual(Decimal(response.data['change_due']), Decimal('30.00'))

    def test_cash_payment_rejects_short_tender(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'cash', 'amount': '20.00', 'tendered': '10.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())

    def test_payment_rejects_unknown_method(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'bitcoin', 'amount': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())

    def test_payment_rejects_non_positive_amount(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'card', 'amount': '0'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())

    def test_card_payment_is_recorded(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'card', 'amount': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Payment.objects.get(sale=sale).method, 'card')

    def test_split_payment_stores_per_method_rows(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {
                'method': 'split',
                'amount': '20.00',
                'splits': [
                    {'method': 'cash', 'amount': '10.00', 'metadata': {'tendered': '10.00'}},
                    {'method': 'card', 'amount': '10.00', 'metadata': {'card_token': 'tok_test'}},
                ],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        rows = {p.method: p for p in Payment.objects.filter(sale=sale)}
        self.assertEqual(set(rows), {'cash', 'card'})
        self.assertEqual(rows['cash'].amount, Decimal('10.00'))
        self.assertEqual(rows['card'].amount, Decimal('10.00'))
        # Each component is one top-level Payment row with its own unique
        # idempotency key, all grouped under a shared correlation_id.
        self.assertIsNotNone(rows['cash'].idempotency_key)
        self.assertIsNotNone(rows['cash'].correlation_id)
        self.assertEqual(rows['cash'].correlation_id, rows['card'].correlation_id)
        self.assertNotEqual(rows['cash'].idempotency_key, rows['card'].idempotency_key)

    def test_split_cash_component_visible_to_cash_up_after_complete(self):
        # Proves a split's cash portion becomes a method='cash' Payment row on
        # the completed sale, so the cash-up close aggregation
        # (method='cash', sale__status='completed') totals it correctly.
        sale = self.make_sale_with_line(quantity=2)
        # The receipt/inventory branch enforces non-negative on-hand at
        # completion, so give the product stock before completing.
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=10)

        set_response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {
                'method': 'split',
                'amount': '20.00',
                'splits': [
                    {'method': 'cash', 'amount': '10.00', 'metadata': {'tendered': '10.00'}},
                    {'method': 'card', 'amount': '10.00', 'metadata': {'card_token': 'tok_test'}},
                ],
            },
            format='json',
        )
        self.assertEqual(set_response.status_code, 201)

        complete = self.client.post(f'/api/sales/{sale.id}/complete/')
        self.assertEqual(complete.status_code, 200)

        from django.db.models import Sum
        cash = Payment.objects.filter(
            method='cash', sale__status='completed', sale=sale,
        ).aggregate(s=Sum('amount'))['s'] or Decimal('0')
        self.assertEqual(cash, Decimal('10.00'))

    def test_split_requires_splits_list(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'split', 'amount': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())

    def test_set_payment_duplicate_post_is_idempotent(self):
        sale = self.make_sale_with_line(quantity=2)

        # Duplicate POSTs share a client-supplied nonce; idempotency is
        # expressed through the key (B1 option b — keyless POSTs are
        # non-idempotent).
        key = "dup-nonce"
        first = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'cash', 'amount': '20.00', 'tendered': '20.00', 'idempotency_key': key},
            format='json',
        )
        second = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'cash', 'amount': '20.00', 'tendered': '20.00', 'idempotency_key': key},
            format='json',
        )

        self.assertEqual(first.status_code, 201)
        # A retried identical POST is a no-op returning the existing row (200).
        self.assertEqual(second.status_code, 200)
        rows = Payment.objects.filter(sale=sale)
        self.assertEqual(rows.count(), 1)
        total_recorded = sum((p.amount for p in rows), Decimal('0'))
        self.assertEqual(total_recorded, sale.total)

    def test_set_payment_distinct_client_keys_record_distinct_tenders(self):
        sale = self.make_sale_with_line(quantity=2)

        a = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'cash', 'amount': '10.00', 'tendered': '10.00', 'idempotency_key': 'uuid-a'},
            format='json',
        )
        b = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'cash', 'amount': '10.00', 'tendered': '10.00', 'idempotency_key': 'uuid-b'},
            format='json',
        )

        self.assertEqual(a.status_code, 201)
        self.assertEqual(b.status_code, 201)
        self.assertEqual(Payment.objects.filter(sale=sale).count(), 2)

    def test_manager_payment_is_flagged_as_approved(self):
        sale = self.make_sale_with_line(quantity=2)
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'cash', 'amount': '20.00', 'tendered': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(Payment.objects.get(sale=sale).manager_approved)

    def test_payment_on_completed_sale_is_rejected(self):
        sale = self.make_sale_with_line(quantity=2)
        sale.status = Sale.STATUS_COMPLETED
        sale.save(update_fields=['status'])

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'card', 'amount': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())

    def test_invoice_payment_requires_customer(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())

    def test_cashier_can_invoice_registered_customer_without_approval(self):
        # B1: a cashier invoices a registered customer on account by policy,
        # with no manager/admin PIN. The invoice is flagged policy_authorized
        # (not manager_approved) so the audit trail records the approval bypass.
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '20.00', 'customer': self.customer.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        payment = Payment.objects.get(sale=sale)
        self.assertTrue(payment.policy_authorized)
        self.assertFalse(payment.manager_approved)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('20.00'))
        entry = self.customer.ledger_entries.get()
        self.assertEqual(entry.operator, self.cashier)

    def test_cashier_cannot_invoice_walk_in_customer(self):
        # Walk-in / unregistered (customer=None) still 400s; nothing is written.
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('0.00'))

    def test_unauthenticated_user_cannot_invoice(self):
        # An unauthenticated/ineligible actor is still blocked even though the
        # manager gate is gone.
        sale = self.make_sale_with_line(quantity=2)
        self.client.force_authenticate(
            User.objects.create_user(username='inactive', password='pw',
                                     role='cashier', is_active=False)
        )

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '20.00', 'customer': self.customer.id},
            format='json',
        )

        # The request never reaches the policy predicate for an inactive actor
        # (IsAuthenticated already rejects via login); nothing is written.
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('0.00'))

    def test_invoice_exceeding_outstanding_balance_is_rejected(self):
        # B5: an invoice cannot exceed the outstanding balance on the sale.
        sale = self.make_sale_with_line(quantity=2)  # total 20.00
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '25.00', 'customer': self.customer.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Payment.objects.filter(sale=sale).exists())
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('0.00'))
        self.assertEqual(self.customer.ledger_entries.count(), 0)

    def test_customer_swap_after_invoice_is_rejected(self):
        # B4: once a payment exists, the customer is frozen even on an open
        # sale — swapping would split the receivable from the sale/ledger.
        sale = self.make_sale_with_line(quantity=2)
        resp = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '20.00', 'customer': self.customer.id},
            format='json',
        )
        self.assertEqual(resp.status_code, 201)
        other = Customer.objects.create(
            name='Other', balance=Decimal('0.00'),
            allow_on_account_charge=True, on_account_limit=Decimal('25.00'))

        resp2 = self.client.patch(
            f'/api/sales/{sale.id}/',
            {'customer': other.id},
            format='json',
        )

        self.assertEqual(resp2.status_code, 400)
        sale.refresh_from_db()
        self.assertEqual(sale.customer, self.customer)
        other.refresh_from_db()
        self.assertEqual(other.balance, Decimal('0.00'))

    def test_invoice_payment_with_manager_credentials_charges_customer(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {
                'method': 'invoice',
                'amount': '20.00',
                'customer': self.customer.id,
                'manager_username': 'manager',
                'manager_password': 'pw',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        sale.refresh_from_db()
        self.customer.refresh_from_db()
        self.assertEqual(sale.customer, self.customer)
        self.assertEqual(self.customer.balance, Decimal('20.00'))
        self.assertTrue(Payment.objects.get(sale=sale).manager_approved)

    def test_manager_approval_does_not_override_on_account_limit(self):
        """Manager approval authorizes the invoice sale itself; breaching the
        customer's credit ceiling requires a separate account exception
        (can_override_credit), which a manager does not hold."""
        sale = self.make_sale_with_line(quantity=2)
        self.customer.on_account_limit = Decimal('5.00')
        self.customer.save(update_fields=['on_account_limit'])
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '20.00', 'customer': self.customer.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('0.00'))
        self.assertEqual(self.customer.ledger_entries.count(), 0)

    def test_admin_account_exception_overrides_on_account_limit(self):
        sale = self.make_sale_with_line(quantity=2)
        self.customer.on_account_limit = Decimal('5.00')
        self.customer.save(update_fields=['on_account_limit'])
        admin = User.objects.create_user(username='adm-cred', password='pw',
                                         role='admin', is_superuser=True)
        self.client.force_authenticate(admin)

        response = self.client.post(
            f'/api/sales/{sale.id}/set_payment/',
            {'method': 'invoice', 'amount': '20.00', 'customer': self.customer.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.balance, Decimal('20.00'))
        entry = self.customer.ledger_entries.get()
        self.assertTrue(entry.approved)

    def test_complete_marks_sale_and_moves_stock(self):
        sale = self.make_sale_with_line(quantity=2)
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=10)

        response = self.client.post(f'/api/sales/{sale.id}/complete/')

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_COMPLETED)
        self.assertIsNotNone(sale.completed_at)
        movement = StockMovement.objects.get(movement_type='sale')
        self.assertEqual(movement.quantity, -2)
        self.assertEqual(movement.reference, f'sale:{sale.number}')
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 8)

    def test_complete_twice_is_rejected_without_duplicate_movements(self):
        sale = self.make_sale_with_line(quantity=2)
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=10)
        self.client.post(f'/api/sales/{sale.id}/complete/')
        movement_count = StockMovement.objects.filter(movement_type='sale').count()

        response = self.client.post(f'/api/sales/{sale.id}/complete/')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(StockMovement.objects.filter(movement_type='sale').count(), movement_count)

    def test_complete_rejects_selling_more_than_on_hand(self):
        sale = self.make_sale_with_line(quantity=5)
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=2)

        response = self.client.post(f'/api/sales/{sale.id}/complete/')

        self.assertEqual(response.status_code, 400)
        self.assertIn('Insufficient stock', response.data.get('detail', ''))
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_OPEN)
        self.product.refresh_from_db()
        self.assertEqual(self.product.quantity, 2)
        self.assertFalse(StockMovement.objects.filter(movement_type='sale').exists())

    def test_void_open_sale_has_no_stock_side_effects(self):
        sale = self.make_sale_with_line(quantity=2)
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            f'/api/sales/{sale.id}/void/',
            {'reason': 'duplicate entry'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_VOIDED)
        self.assertIsNotNone(sale.voided_by)
        self.assertIsNotNone(sale.voided_at)
        self.assertFalse(StockMovement.objects.filter(movement_type='sale').exists())

    def test_cashier_cannot_void_a_sale(self):
        sale = self.make_sale_with_line(quantity=2)

        response = self.client.post(f'/api/sales/{sale.id}/void/')

        self.assertEqual(response.status_code, 403)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_OPEN)

    def test_void_completed_sale_is_rejected(self):
        sale = self.make_sale(status=Sale.STATUS_COMPLETED)
        self.client.force_authenticate(self.manager)

        response = self.client.post(f'/api/sales/{sale.id}/void/')

        self.assertEqual(response.status_code, 400)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_COMPLETED)

    def test_manager_cannot_void_a_completed_sale(self):
        # A completed sale is corrected with a refund; void is open/pending
        # only (the sanctioned transition whitelist refuses completed->voided).
        sale = self.make_sale(status=Sale.STATUS_COMPLETED)
        client = APIClient()
        client.force_authenticate(self.manager)

        response = client.post(f'/api/sales/{sale.id}/void/')

        self.assertEqual(response.status_code, 400)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_COMPLETED)

    def test_cashier_refund_of_completed_sale_is_403(self):
        # Refund carries the manager gate; a cashier gets 403 (B2 parity).
        sale = self.make_sale()
        line = SaleLine.objects.create(
            sale=sale, product=self.product, quantity=1, unit_price=self.product.price,
        )
        sale.recompute()
        sale.status = Sale.STATUS_COMPLETED
        sale.completed_at = timezone.now()
        sale.save(update_fields=['status', 'completed_at'])

        response = self.client.post(
            f'/api/sales/{sale.id}/refund/', {'items': []}, format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Refund.objects.filter(sale=sale).exists())

    def test_refund_empty_items_is_400(self):
        sale = self.make_sale()
        SaleLine.objects.create(
            sale=sale, product=self.product, quantity=1, unit_price=self.product.price,
        )
        sale.recompute()
        sale.status = Sale.STATUS_COMPLETED
        sale.completed_at = timezone.now()
        sale.save(update_fields=['status', 'completed_at'])
        client = APIClient()
        client.force_authenticate(self.manager)

        response = client.post(
            f'/api/sales/{sale.id}/refund/', {'items': []}, format='json',
        )

        # B3: an item-less refund is a silent no-op; reject it as 400.
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Refund.objects.filter(sale=sale).exists())

    def test_refund_over_capacity_is_400(self):
        sale = self.make_sale()
        line = SaleLine.objects.create(
            sale=sale, product=self.product, quantity=1, unit_price=self.product.price,
        )
        sale.recompute()
        sale.status = Sale.STATUS_COMPLETED
        sale.completed_at = timezone.now()
        sale.save(update_fields=['status', 'completed_at'])
        Payment.objects.create(sale=sale, method='cash', amount=Decimal('10.00'))
        client = APIClient()
        client.force_authenticate(self.manager)

        response = client.post(
            f'/api/sales/{sale.id}/refund/',
            {'items': [{'line_id': line.id, 'quantity': 1, 'amount': '99.00'}]},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Refund.objects.filter(sale=sale).exists())

    def test_refund_with_voided_payment_is_409(self):
        # A completed sale whose tender was already neutralised cannot be
        # refunded; the capacity guard raises 409 (RefundConflictError).
        sale = self.make_sale()
        SaleLine.objects.create(
            sale=sale, product=self.product, quantity=1, unit_price=self.product.price,
        )
        sale.recompute()
        sale.status = Sale.STATUS_COMPLETED
        sale.completed_at = timezone.now()
        sale.save(update_fields=['status', 'completed_at'])
        payment = Payment.objects.create(sale=sale, method='cash', amount=Decimal('10.00'))
        payment.voided = True
        payment.voided_at = timezone.now()
        payment.save(update_fields=['voided', 'voided_at'])
        client = APIClient()
        client.force_authenticate(self.manager)

        response = client.post(f'/api/sales/{sale.id}/refund/', {}, format='json')

        self.assertEqual(response.status_code, 409)
        self.assertFalse(Refund.objects.filter(sale=sale).exists())

    def test_void_refunded_sale_is_409_over_http(self):
        sale = self.make_sale()
        SaleLine.objects.create(
            sale=sale, product=self.product, quantity=1, unit_price=self.product.price,
        )
        sale.recompute()
        sale.status = Sale.STATUS_COMPLETED
        sale.completed_at = timezone.now()
        sale.save(update_fields=['status', 'completed_at'])
        Payment.objects.create(sale=sale, method='cash', amount=Decimal('10.00'))
        client = APIClient()
        client.force_authenticate(self.manager)
        # Full refund (no items) flips the sale to refunded.
        client.post(f'/api/sales/{sale.id}/refund/', {}, format='json')
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_REFUNDED)

        response = client.post(f'/api/sales/{sale.id}/void/')

        self.assertEqual(response.status_code, 409)

    def test_sales_api_requires_authentication(self):
        anonymous = APIClient()

        response = anonymous.get('/api/sales/')

        self.assertIn(response.status_code, (401, 403))

    def test_cashier_cannot_delete_a_sale(self):
        sale = self.make_sale_with_line()

        response = self.client.delete(f'/api/sales/{sale.id}/')

        self.assertEqual(response.status_code, 403)
        self.assertTrue(Sale.objects.filter(pk=sale.pk).exists())

    def test_admin_can_delete_an_open_sale(self):
        admin = User.objects.create_user(
            username='administrator', password='pw', role='admin'
        )
        sale = self.make_sale_with_line()
        self.client.force_authenticate(admin)

        response = self.client.delete(f'/api/sales/{sale.id}/')

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Sale.objects.filter(pk=sale.pk).exists())

    def test_completed_sale_cannot_be_deleted(self):
        admin = User.objects.create_user(
            username='administrator', password='pw', role='admin'
        )
        sale = self.make_sale(status=Sale.STATUS_COMPLETED)
        self.client.force_authenticate(admin)

        response = self.client.delete(f'/api/sales/{sale.id}/')

        self.assertEqual(response.status_code, 400)
        self.assertTrue(Sale.objects.filter(pk=sale.pk).exists())

    def test_customer_immutable_on_completed_sale(self):
        sale = self.make_sale(status=Sale.STATUS_COMPLETED)

        response = self.client.patch(
            f'/api/sales/{sale.id}/',
            {'customer': self.customer.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        sale.refresh_from_db()
        self.assertIsNone(sale.customer)

    def test_customer_immutable_on_voided_sale(self):
        sale = self.make_sale()
        sale.transition_to(Sale.STATUS_VOIDED, by=self.manager, reason='test')
        sale.save(update_fields=['status', 'voided_by', 'voided_at', 'void_reason'])
        sale.refresh_from_db()

        response = self.client.patch(
            f'/api/sales/{sale.id}/',
            {'customer': self.customer.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        sale.refresh_from_db()
        self.assertIsNone(sale.customer)

    def test_refund_records_refunded_by_and_reverses_stock(self):
        manager = User.objects.create_user(
            username='refundmgr', password='pw', role='manager'
        )
        sale = self.make_sale_with_line(quantity=2)
        StockMovement.objects.create(
            product=self.product, movement_type='receive', quantity=10
        )
        # Complete the sale to create a sale movement.
        self.client.force_authenticate(manager)
        self.client.post(f'/api/sales/{sale.id}/complete/')
        self.assertEqual(
            StockMovement.objects.filter(movement_type='sale').count(), 1
        )

        response = self.client.post(
            f'/api/sales/{sale.id}/refund/',
            {'reason': 'customer return'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_REFUNDED)
        self.assertEqual(sale.refunded_by, manager)
        # Reverse stock movement written.
        self.assertEqual(
            StockMovement.objects.filter(movement_type='adjustment').count(), 1
        )


class CashCountTests(SimpleTestCase):
    def test_empty_counts_produce_zero_total(self):
        totals = calculate_totals({})

        self.assertEqual(totals['bills'], Decimal('0'))
        self.assertEqual(totals['coins'], Decimal('0'))
        self.assertEqual(totals['grand_total'], Decimal('0'))
        self.assertEqual(len(totals['breakdown']), 14)

    def test_totals_split_bills_and_coins(self):
        totals = calculate_totals({
            'pennies': 3,
            'quarters': 2,
            'ones': 5,
            'twenties': 2,
        })

        self.assertEqual(totals['coins'], Decimal('0.53'))
        self.assertEqual(totals['bills'], Decimal('45.00'))
        self.assertEqual(totals['grand_total'], Decimal('45.53'))
        breakdown = {item['key']: item for item in totals['breakdown']}
        self.assertEqual(breakdown['quarters']['amount'], Decimal('0.50'))
        self.assertEqual(breakdown['twenties']['amount'], Decimal('40.00'))
        self.assertEqual(breakdown['twenties']['category'], 'bills')

    def test_unknown_count_keys_are_ignored(self):
        totals = calculate_totals({'doubloons': 100})

        self.assertEqual(totals['grand_total'], Decimal('0'))

    def test_removal_uses_largest_denominations_first(self):
        result = calculate_removal(
            Decimal('130.00'),
            {'hundreds': 1, 'twenties': 2, 'tens': 1},
        )

        self.assertEqual(result['counts']['hundreds'], 1)
        self.assertEqual(result['counts']['twenties'], 1)
        self.assertEqual(result['counts']['tens'], 1)
        self.assertEqual(result['total_removed'], Decimal('130.00'))
        self.assertEqual(result['remaining'], Decimal('0'))

    def test_removal_respects_available_counts(self):
        result = calculate_removal(Decimal('30.00'), {'twenties': 1})

        self.assertEqual(result['counts']['twenties'], 1)
        self.assertEqual(result['total_removed'], Decimal('20.00'))
        self.assertEqual(result['remaining'], Decimal('10.00'))

    def test_removal_returns_full_amount_when_nothing_available(self):
        result = calculate_removal(Decimal('12.50'), {})

        self.assertEqual(result['total_removed'], Decimal('0'))
        self.assertEqual(result['remaining'], Decimal('12.50'))

    def test_removal_handles_coins(self):
        result = calculate_removal(
            Decimal('0.30'),
            {'quarters': 1, 'dimes': 2, 'nickels': 1, 'pennies': 5},
        )

        self.assertEqual(result['counts']['quarters'], 1)
        self.assertEqual(result['counts']['nickels'], 1)
        self.assertEqual(result['total_removed'], Decimal('0.30'))
        self.assertEqual(result['remaining'], Decimal('0'))
        self.assertEqual(result['category_totals']['coins'], Decimal('0.30'))


class ZeroValueSaleTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username='zerocashier', password='pw', role='cashier')
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)
        self.product = Product.objects.create(name='Repack Item', price=Decimal('0.00'))

    def _create_zero_sale(self):
        # Zero-value repack sales legitimately consume one unit of the stock
        # product, so seed that unit (an out-of-stock repack item must not
        # drive on_hand negative — the stock guard rejects it).
        StockMovement.objects.create(product=self.product, movement_type='receive', quantity=1)
        sale = Sale.objects.create(cashier=self.cashier)
        SaleLine.objects.create(
            sale=sale,
            product=self.product,
            quantity=1,
            unit_price=Decimal('0.00'),
            line_total=Decimal('0.00'),
        )
        sale.recompute()
        return sale

    def test_zero_sale_requires_note(self):
        sale = self._create_zero_sale()
        response = self.client.post(f'/api/sales/{sale.id}/complete/', {}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_zero_sale_completes_without_payment_and_is_flagged(self):
        sale = self._create_zero_sale()
        response = self.client.post(
            f'/api/sales/{sale.id}/complete/',
            {'note': 'Repack case into packets'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(sale.payments.exists())
        self.assertTrue(response.data['needs_review'])
        self.assertEqual(response.data['note'], 'Repack case into packets')
        sale.refresh_from_db()
        self.assertTrue(sale.needs_review)
        self.assertEqual(sale.note, 'Repack case into packets')

    def test_receipt_includes_note(self):
        sale = self._create_zero_sale()
        sale.note = 'Repack case into packets'
        sale.save(update_fields=['note'])
        from .receipt import get_receipt_config_from_business, ReceiptGenerator
        config = get_receipt_config_from_business()
        receipt = ReceiptGenerator(config).generate_receipt(sale, format='text')
        self.assertIn('Repack case into packets', receipt)

class CompleteSaleAtomicTests(TestCase):
    """S4: the Payment row is created *inside* the same atomic block as the
    sale completion and the ledger write, so a failed sale rolls everything
    back together — no orphan Payment is left behind."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username='atom-admin', password='pw', role='admin'
        )
        self.product = Product.objects.create(name='AtomWidget', price=Decimal('10.00'))
        StockMovement.objects.create(
            product=self.product, quantity=100, movement_type='receive'
        )
        self.customer = Customer.objects.create(
            name='AtomicCust', balance=Decimal('0.00'),
            allow_on_account_charge=True, on_account_limit=Decimal('50.00')
        )

    def test_failed_invoice_sale_rolls_back_payment_and_sale(self):
        # A credit that breaches the ceiling cannot be granted without an
        # account exception; force the ledger write (inside the atomic block,
        # after Payment.objects.create) to fail and confirm nothing persists.
        service = TransactionService(require_payment_tokens=False)
        sale = service.start_sale(self.admin, customer=self.customer)
        service.add_item(self.product, quantity=1)  # 10.00, within a 50.00 limit

        with patch.object(
            LedgerService, 'record_invoice_payment',
            side_effect=LedgerError('forced ledger failure'),
        ):
            with self.assertRaises(TransactionError):
                service.complete_sale(
                    'invoice', Decimal('10.00'), manager_approved=True
                )

        # The 'one atomic block' invariant: the Payment created inside the
        # block must have been rolled back with the failed ledger write.
        self.assertEqual(Payment.objects.count(), 0)
        sale.refresh_from_db()
        self.assertNotEqual(sale.status, Sale.STATUS_COMPLETED)
        self.assertEqual(self.customer.ledger_entries.count(), 0)
        self.assertEqual(self.customer.balance, Decimal('0.00'))
