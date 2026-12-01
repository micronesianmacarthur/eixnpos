from django.db import migrations

DEFAULT_ON_ACCOUNT_LIMIT_KEY = 'default_on_account_limit'
DEFAULT_ON_ACCOUNT_LIMIT = '0'


def seed_customer_defaults(apps, schema_editor):
    """Give fresh installs an explicit default On Account Limit row.

    The service also falls back to 0 when the row is missing, but seeding it
    makes the value visible/editable from day one instead of appearing only
    after the first save.
    """
    AppSetting = apps.get_model('business', 'AppSetting')
    AppSetting.objects.get_or_create(
        key=DEFAULT_ON_ACCOUNT_LIMIT_KEY,
        defaults={'value': DEFAULT_ON_ACCOUNT_LIMIT},
    )


def unseed_customer_defaults(apps, schema_editor):
    AppSetting = apps.get_model('business', 'AppSetting')
    AppSetting.objects.filter(key=DEFAULT_ON_ACCOUNT_LIMIT_KEY).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('business', '0004_appsetting'),
    ]

    operations = [
        migrations.RunPython(seed_customer_defaults, unseed_customer_defaults),
    ]
