"""Django-admin write path for the coupled on-account rule.

The API serializer coerces ``on_account_limit`` to 0 when
``allow_on_account_charge`` is off. The admin used to bypass that rule, so an
admin form could persist a limit-without-permission row. These tests exercise
the actual ``CustomerAdmin`` form, not a hand-built equivalent.
"""

from decimal import Decimal

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from .admin import CustomerAdmin
from .models import Customer

User = get_user_model()


class CustomerAdminOnAccountTests(TestCase):

    def setUp(self):
        self.model_admin = CustomerAdmin(Customer, AdminSite())
        request = RequestFactory().get('/admin/customers/customer/add/')
        request.user = User.objects.create_user(
            username='admin-form', password='pw', role='admin', is_superuser=True,
        )
        self.form_class = self.model_admin.get_form(request)

    def _form(self, **overrides):
        data = {'name': 'Admin Customer', 'phone': '', 'notes': ''}
        data.update(overrides)
        return self.form_class(data=data)

    def test_toggle_off_clears_the_limit(self):
        form = self._form(on_account_limit='500.00')

        self.assertTrue(form.is_valid(), form.errors)
        customer = form.save()
        customer.refresh_from_db()
        self.assertFalse(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('0.00'))

    def test_negative_limit_fails_validation_not_the_db_constraint(self):
        form = self._form(
            allow_on_account_charge='on', on_account_limit='-5.00',
        )

        self.assertFalse(form.is_valid())
        self.assertIn('on_account_limit', form.errors)
        self.assertFalse(Customer.objects.exists())

    def test_toggle_on_keeps_a_valid_limit(self):
        form = self._form(
            allow_on_account_charge='on', on_account_limit='250.00',
        )

        self.assertTrue(form.is_valid(), form.errors)
        customer = form.save()
        self.assertTrue(customer.allow_on_account_charge)
        self.assertEqual(customer.on_account_limit, Decimal('250.00'))

    def test_direct_orm_save_cannot_persist_limit_without_permission(self):
        customer = Customer.objects.create(
            name='ORM Customer',
            allow_on_account_charge=False,
            on_account_limit=Decimal('500.00'),
        )

        self.assertEqual(customer.on_account_limit, Decimal('0.00'))
        customer.refresh_from_db()
        self.assertEqual(customer.on_account_limit, Decimal('0.00'))
