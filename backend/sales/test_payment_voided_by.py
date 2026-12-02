"""Audit trail for removing a recorded payment: ``Payment.voided_by``.

``voided``/``voided_at`` always existed on the Payment row, but the operator was
recorded only on the reversing ledger entry (invoice tenders) or nowhere at all
(cash/card). These tests pin the new nullable ``voided_by`` ForeignKey:

- the service stores whoever removed the payment, defaulting to the sale's
  cashier when the caller does not name an operator;
- the read path (``PaymentSerializer``) exposes the operator id and username;
- the ``DELETE /api/sales/<id>/payments/<payment_id>/`` endpoint attributes the
  removal to the authenticated user;
- rows that predate the column (voided without an operator) still serialise.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from products.models import Product
from sales.models import Payment, Sale, SaleLine
from sales.serializers import PaymentSerializer
from sales.services import TransactionService

User = get_user_model()


class PaymentVoidedByTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(
            username='cashier', password='pw', role='cashier',
        )
        self.manager = User.objects.create_user(
            username='manager', password='pw', role='manager',
        )
        self.product = Product.objects.create(
            name='AuditWidget', price=Decimal('10.00'), quantity=10,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.cashier)
        self.sale = Sale.objects.create(cashier=self.cashier)
        SaleLine.objects.create(
            sale=self.sale, product=self.product,
            quantity=1, unit_price=Decimal('10.00'),
        )
        self.sale.recompute()
        self.sale.refresh_from_db()

    def record_payment(self):
        response = self.client.post(
            f'/api/sales/{self.sale.id}/set_payment/',
            {'method': 'cash', 'amount': '10.00', 'tendered': '10.00'},
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
        return Payment.objects.get(pk=response.data['id'])

    def void(self, payment, actor=None):
        service = TransactionService()
        service._current_sale = self.sale
        return service.void_payment(payment.id, by=actor)

    def test_void_payment_records_explicit_operator(self):
        payment = self.record_payment()

        self.void(payment, actor=self.manager)

        payment.refresh_from_db()
        self.assertTrue(payment.voided)
        self.assertEqual(payment.voided_by_id, self.manager.id)

    def test_void_payment_defaults_operator_to_sale_cashier(self):
        payment = self.record_payment()

        self.void(payment, actor=None)

        payment.refresh_from_db()
        self.assertEqual(payment.voided_by_id, self.cashier.id)

    def test_remove_endpoint_attributes_removal_to_request_user(self):
        # A manager acting on a cashier's sale is recorded, not the cashier.
        payment = self.record_payment()
        self.client.force_authenticate(self.manager)

        response = self.client.delete(
            f'/api/sales/{self.sale.id}/payments/{payment.id}/',
        )

        self.assertEqual(response.status_code, 200, response.data)
        payment.refresh_from_db()
        self.assertEqual(payment.voided_by_id, self.manager.id)
        row = {p['id']: p for p in response.data['payments']}[payment.id]
        self.assertEqual(row['voided_by'], self.manager.id)
        self.assertEqual(row['voided_by_username'], 'manager')

    def test_serializer_returns_null_operator_for_live_payment(self):
        payment = self.record_payment()

        data = PaymentSerializer(payment).data

        self.assertFalse(data['voided'])
        self.assertIsNone(data['voided_by'])
        self.assertIsNone(data['voided_by_username'])

    def test_voided_by_is_nullable_for_pre_migration_rows(self):
        field = Payment._meta.get_field('voided_by')
        self.assertTrue(field.null)
        self.assertTrue(field.blank)
        self.assertEqual(field.related_model, User)

    def test_legacy_voided_row_without_operator_serialises(self):
        # Simulates a payment voided before the column shipped: voided_at is
        # set, voided_by is NULL, and the read path must not fail on it.
        payment = Payment.objects.create(
            sale=self.sale, method=Payment.METHOD_CASH,
            amount=Decimal('10.00'), voided=True,
            voided_at=timezone.now(), voided_by=None,
        )

        data = PaymentSerializer(payment).data

        self.assertTrue(data['voided'])
        self.assertIsNone(data['voided_by'])
        self.assertIsNone(data['voided_by_username'])
