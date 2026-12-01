"""Reversal coverage for the ``0005_on_account_controls`` migration.

The parent implementation handoff claims the migration is reversible; nothing
verified it. If 0005 can be un-applied cleanly, ``on_account_limit`` maps back
to ``credit_limit`` and the allow flag's data is dropped by design (the flag
did not exist before 0005) — the test pins exactly that contract so an
accidental loss of limit values during a rollback is caught.
"""

from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class OnAccountControlsMigrationReversalTests(TransactionTestCase):

    migrate_from = [('customers', '0004_alter_ledgerentry_customer')]
    migrate_to = [('customers', '0005_on_account_controls')]

    def setUp(self):
        super().setUp()
        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_from)
        old_apps = self.executor.loader.project_state(self.migrate_from).apps
        self.OldCustomer = old_apps.get_model('customers', 'Customer')

    def tearDown(self):
        MigrationExecutor(connection).migrate(self.migrate_to)
        super().tearDown()

    def _migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def test_reversing_0005_restores_credit_limit_with_values_preserved(self):
        self.OldCustomer.objects.create(name='kept', credit_limit=Decimal('250.00'))
        self.OldCustomer.objects.create(name='zero', credit_limit=Decimal('0.00'))

        apps_forward = self._migrate(self.migrate_to)
        Customer = apps_forward.get_model('customers', 'Customer')
        Customer.objects.create(
            name='new-style', allow_on_account_charge=True,
            on_account_limit=Decimal('77.00'))

        # Roll back to the pre-0005 schema.
        old_apps = self._migrate(self.migrate_from)
        LegacyCustomer = old_apps.get_model('customers', 'Customer')
        rows = {c.name: c for c in LegacyCustomer.objects.all()}

        # Limits survive the round trip through the rename; the flag (which
        # had no pre-0005 representation) is gone by design.
        self.assertEqual(rows['kept'].credit_limit, Decimal('250.00'))
        self.assertEqual(rows['zero'].credit_limit, Decimal('0.00'))
        self.assertEqual(rows['new-style'].credit_limit, Decimal('77.00'))
        # Re-applying 0005 again must be idempotent in effect: values still
        # preserved and the backfill re-derives the flag from limit > 0.
        apps_again = self._migrate(self.migrate_to)
        CustomerAgain = apps_again.get_model('customers', 'Customer')
        again = {c.name: c for c in CustomerAgain.objects.all()}
        self.assertTrue(again['kept'].allow_on_account_charge)
        self.assertEqual(again['kept'].on_account_limit, Decimal('250.00'))
        self.assertFalse(again['zero'].allow_on_account_charge)
        self.assertTrue(again['new-style'].allow_on_account_charge)
        self.assertEqual(again['new-style'].on_account_limit, Decimal('77.00'))
