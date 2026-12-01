"""On-account charging controls.

Renames the stored ceiling ``credit_limit`` -> ``on_account_limit`` (values
preserved) and adds the explicit ``allow_on_account_charge`` permission flag.
Existing customers whose limit was positive are marked as allowed, because a
positive ceiling is exactly what made them invoiceable before; customers with a
zero limit were already unable to accrue credit, so they migrate to the flag
off with the equivalent zero limit.

Policy for legacy negative limits: the pre-change model, serializer and admin
placed no non-negative validation on ``credit_limit``, so a negative stored
value is legal legacy data. The forward migration deliberately clamps those
rows to ``0`` before the non-negative CHECK constraint is added, instead of
aborting the deployment. ``0`` is the safe equivalent of "no on-account
credit": the row stays flag-off (a negative ceiling never granted usable
credit) and can be corrected by an admin afterwards. Reversal restores
``credit_limit`` with the clamped value; the original negative number is
intentionally not recoverable.
"""

from decimal import Decimal

from django.db import migrations, models


def backfill_allow_on_account_charge(apps, schema_editor):
    Customer = apps.get_model('customers', 'Customer')
    # Legacy negatives predate validation, so they are legal stored data. Clamp
    # them to 0 before the CHECK constraint below runs, otherwise the AddConstraint
    # operation would abort the whole migration on an existing production row.
    Customer.objects.filter(on_account_limit__lt=Decimal('0')).update(
        on_account_limit=Decimal('0')
    )
    Customer.objects.filter(on_account_limit__gt=Decimal('0')).update(
        allow_on_account_charge=True
    )
    Customer.objects.filter(on_account_limit__lte=Decimal('0')).update(
        allow_on_account_charge=False
    )


def unbackfill_allow_on_account_charge(apps, schema_editor):
    """No-op: the flag column is dropped on reverse, the limit is restored."""


class Migration(migrations.Migration):

    dependencies = [
        ('customers', '0004_alter_ledgerentry_customer'),
    ]

    operations = [
        migrations.RenameField(
            model_name='customer',
            old_name='credit_limit',
            new_name='on_account_limit',
        ),
        migrations.AddField(
            model_name='customer',
            name='allow_on_account_charge',
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(
            backfill_allow_on_account_charge,
            unbackfill_allow_on_account_charge,
        ),
        migrations.AddConstraint(
            model_name='customer',
            constraint=models.CheckConstraint(
                condition=models.Q(('on_account_limit__gte', Decimal('0'))),
                name='customer_on_account_limit_nonnegative',
            ),
        ),
        # Terminology cleanup for the permission label only (the codename is
        # unchanged, so existing grants keep working).
        migrations.AlterModelOptions(
            name='ledgerentry',
            options={
                'ordering': ['created_at', 'id'],
                'permissions': [
                    (
                        'can_override_credit',
                        'Can approve a ledger entry that exceeds the on-account '
                        'limit or drives the balance negative',
                    ),
                ],
            },
        ),
    ]
