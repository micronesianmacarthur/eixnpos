"""Test the ``0005_on_account_controls`` data migration.

The rename preserves every stored ceiling, and the backfill turns the flag on
exactly for customers who had a positive limit — i.e. the customers who could
already accrue on-account credit. A zero limit was already equivalent to "no
credit", so those customers migrate to the flag off.

Uses the migration executor with a ``TransactionTestCase`` so the rename and
backfill actually run against the test database.
"""

from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class OnAccountControlsMigrationTests(TransactionTestCase):

    migrate_from = [('customers', '0004_alter_ledgerentry_customer')]
    migrate_to = [('customers', '0005_on_account_controls')]

    def setUp(self):
        super().setUp()
        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_from)
        old_apps = self.executor.loader.project_state(self.migrate_from).apps
        self.Customer = old_apps.get_model('customers', 'Customer')

    def tearDown(self):
        # Leave the test database on the latest customers migration so later
        # tests see the current schema (on_account_limit / allow flag).
        MigrationExecutor(connection).migrate(self.migrate_to)
        super().tearDown()

    def _migrate_forward(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        apps = executor.loader.project_state(self.migrate_to).apps
        return apps.get_model('customers', 'Customer')

    def test_positive_limit_becomes_allowed_and_limit_is_preserved(self):
        self.Customer.objects.create(name='trusted', credit_limit=Decimal('250.00'))
        self.Customer.objects.create(name='wide', credit_limit=Decimal('1500.75'))
        self.Customer.objects.create(name='zero', credit_limit=Decimal('0.00'))

        Customer = self._migrate_forward()
        rows = {c.name: c for c in Customer.objects.all()}

        self.assertEqual(rows['trusted'].on_account_limit, Decimal('250.00'))
        self.assertEqual(rows['wide'].on_account_limit, Decimal('1500.75'))
        self.assertTrue(rows['trusted'].allow_on_account_charge)
        self.assertTrue(rows['wide'].allow_on_account_charge)

        self.assertEqual(rows['zero'].on_account_limit, Decimal('0.00'))
        self.assertFalse(rows['zero'].allow_on_account_charge)

    def test_legacy_negative_limit_is_clamped_to_zero_and_migration_reverses(self):
        """A negative ``credit_limit`` was legal before this change.

        The forward migration must not abort on such a row (the non-negative
        CHECK constraint is added after the data step). The documented policy
        is to clamp the stored value to 0 and leave the customer flag-off.
        """
        self.Customer.objects.create(name='legacy-negative', credit_limit=Decimal('-5.00'))

        Customer = self._migrate_forward()
        row = Customer.objects.get(name='legacy-negative')
        self.assertEqual(row.on_account_limit, Decimal('0.00'))
        self.assertFalse(row.allow_on_account_charge)

        # Reversal runs the rename/constraint teardown without error and keeps
        # the clamped value (the original negative is not resurrected).
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        OldCustomer = old_apps.get_model('customers', 'Customer')
        reverted = OldCustomer.objects.get(name='legacy-negative')
        self.assertEqual(reverted.credit_limit, Decimal('0.00'))
